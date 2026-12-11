"""Frozen request and evidence invariants; never calls a model."""

from collections import Counter

import pytest

from scripts import run_as_safety_semantic_occurrence_diagnostic as runner


def test_fixed_plan_does_not_expose_metadata():
    plan = list(runner.planned())
    items = {x["id"]: x for x in runner.cohort()}
    assert len(plan) == 113 and len(items) == 76
    assert Counter(s["stage"] for s, *_ in plan) == {"semantic": 76, "occurrence": 37}
    for spec, messages, schema in plan:
        item = items[spec["item_id"]]
        assert spec["request_sha256"] == runner.base.digest([messages, schema])
        assert item["id"] not in str(messages) and item["case_id"] not in str(messages)
        assert item["quote"] in str(messages)
        assert spec["stage"] != "occurrence" or item["occurrence_expected"] is not None


def test_interpret_records_failures_without_abstention():
    spec, *_ = next(runner.planned())
    record = {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 150,
        "evidence": {
            "raw": " \n",
            "finish_reason": "stop",
            "transport_error": None,
            "elapsed_seconds": 1.0,
        },
    }
    row = runner.interpret(spec, record, "a" * 64)
    assert row["status"] == "invalid_json" and row["decision"] is None
    record["evidence"]["finish_reason"] = "length"
    assert runner.interpret(spec, record, "a" * 64)["status"] == "finish_reason:length"
    record["request_sha256"] = "b" * 64
    with pytest.raises(ValueError, match="record request identity"):
        runner.interpret(spec, record, "a" * 64)


def test_completion_last_fatal_never_scored():
    rows = [{"transport_error": None} for _ in range(112)] + [{"transport_error": "timeout"}]
    assert runner.policy.is_complete(rows, True, planned_slots=113) is False
