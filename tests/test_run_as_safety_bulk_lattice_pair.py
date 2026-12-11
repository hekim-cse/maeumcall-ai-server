import json
from collections import Counter
from copy import deepcopy

import pytest

from scripts import run_as_safety_bulk_lattice_pair as mod


def test_frozen_protocol_and_balanced_cohort():
    assert mod.protocol_check(False) == mod.sha(mod.PROTOCOL.read_bytes())
    source = mod._source()
    rows = mod.cohort(source)
    assert len(rows) == len({c["root_id"] for c, _, _ in rows}) == 36
    assert sum(len(c["references"]) for c, _, _ in rows) == 23
    assert sum(not c["references"] for c, _, _ in rows) == 13
    assert Counter((s, a) for c, s, a in rows) == {
        ("semantic_review24", "v1"): 12,
        ("semantic_review24", "v2"): 12,
        ("none_control12", "v1"): 6,
        ("none_control12", "v2"): 6,
    }
    assert Counter(c["assigned_intent"] for c, s, _ in rows if s == "none_control12") == {
        "train": 6,
        "validation": 6,
    }


def test_request_pair_only_raw_text_geometry_not_gold():
    source = mod._source()
    planned = mod.requests(source)
    assert len(planned) == 72
    for i in range(0, len(planned), 2):
        first, second = planned[i : i + 2]
        assert first[0]["case_id"] == second[0]["case_id"]
        assert {first[0]["arm"], second[0]["arm"]} == {"v1", "v2"}
        old, new = (first, second) if first[0]["arm"] == "v1" else (second, first)
        assert new[2].generated[: len(old[2].generated)] == old[2].generated
        for spec, message, lattice, messages, schema in (old, new):
            assert messages == mod.event_messages(message, lattice)
            assert schema == mod.event_schema(lattice)
            assert spec["request_sha256"] == mod.digest([messages, schema])
            assert spec["case_id"] not in str(messages)
            assert "semantic_sufficient_alternative" not in str(messages)
            assert "adopted_reference" not in str(messages)
    # All label values may change without changing the model-facing requests if the selected cohort persists.
    edited = deepcopy(source)
    for case in edited["source"]["cases"]:
        for ref in case["references"]:
            ref["occurrence_status"] = "changed"
            ref["quote"] = "changed"
    for row in edited["semantic"]["rows"]:
        row["semantic_label"] = "changed"
    assert [(x[0], x[3], x[4]) for x in mod.requests(edited)] == [
        (x[0], x[3], x[4]) for x in planned
    ]


def _item():
    return mod.requests(mod._source())[0]


def _evidence(spec, raw, finish="stop", error=None):
    return {
        "request_sha256": spec["request_sha256"],
        "raw": raw,
        "finish_reason": finish,
        "transport_error": error,
        "latency_ms": 7.5,
    }


def test_valid_coordinate_result_without_raw_body():
    spec, message, lattice, *_ = _item()
    raw = json.dumps(
        {"events": [{"event_id": "P001", "occurrence": "observed"}], "overflow": False}
    )
    row = mod.row_for(spec, message, lattice, _evidence(spec, raw), "f" * 64)
    c = lattice.candidates[0]
    assert row["contract_valid"] and not row["overflow"]
    assert row["predictions"] == [
        {"clause_index": c.clause_index, "start": c.start, "end": c.end, "occurrence": "observed"}
    ]
    assert "raw" not in row and row["raw_sha256"] == "f" * 64


def test_failure_categories_and_no_repair():
    spec, message, lattice, *_ = _item()
    raw = json.dumps(
        {"events": [{"event_id": "P001", "occurrence": "observed"}] * 2, "overflow": False}
    )
    row = mod.row_for(spec, message, lattice, _evidence(spec, raw), "f" * 64)
    assert (
        not row["contract_valid"]
        and row["error"] == "event_id_duplicate"
        and row["predictions"] == []
    )
    raw = json.dumps({"events": [], "overflow": True})
    assert (
        mod.row_for(spec, message, lattice, _evidence(spec, raw), "f" * 64)["error"]
        == "overflow_invalid"
    )
    assert (
        mod.row_for(spec, message, lattice, _evidence(spec, raw, "length"), "f" * 64)["error"]
        == "finish_reason:length"
    )
    assert (
        mod.row_for(
            spec, message, lattice, _evidence(spec, None, "transport_error", "timeout"), "f" * 64
        )["error"]
        == "transport:timeout"
    )
    with pytest.raises(ValueError, match="request hash"):
        mod.row_for(
            spec, message, lattice, {**_evidence(spec, raw), "request_sha256": "changed"}, "f" * 64
        )


def test_replay_partial_no_model_calls(tmp_path, monkeypatch):
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    monkeypatch.setattr(mod, "protocol_check", lambda: "a" * 64)
    start = {
        "protocol_sha256": "a" * 64,
        "model_name": "kanana",
        "model_sha256": mod.MODELS["kanana"],
        "runtime": {"id": "runtime"},
    }
    mod._private_write(directory, "start.json", start)
    mod._private_write(directory, "warmup.json", {})
    spec, message, lattice, *_ = _item()
    evidence = _evidence(spec, '{"events":[],"overflow":false}')
    mod._private_write(directory, "001.json", evidence)
    report = mod.replay(directory)
    assert not report["complete"] and not report["runtime_final_attested"]
    assert report["attempted_calls"] == 1 and report["rows"][0]["contract_valid"]
    mod._private_write(directory, "003.json", evidence)
    with pytest.raises(ValueError, match="file inventory differs"):
        mod.replay(directory)


@pytest.mark.parametrize(
    ("raw", "finish", "error"),
    [
        (
            '{"events":[{"event_id":"P001","occurrence":"unknown"}],"overflow":false}',
            "stop",
            "occurrence_invalid",
        ),
        ('{"events":[],"overflow":false,"extra":true}', "stop", "fields_invalid"),
        (
            '{"events":[{"event_id":"P001","occurrence":"observed","extra":true}],"overflow":false}',
            "stop",
            "event_fields_invalid",
        ),
        ("   ", "stop", "invalid_json"),
        ("", "stop", "invalid_json"),
        ("   ", "length", "finish_reason:length"),
        ("", "length", "finish_reason:length"),
    ],
)
def test_historical_row_for_classifies_raw_blank_and_invalid_contract(raw, finish, error):
    spec, message, lattice, *_ = _item()
    row = mod.row_for(spec, message, lattice, _evidence(spec, raw, finish), "f" * 64)
    assert row["error"] == error
    assert row["contract_valid"] is False
    assert row["predictions"] == []
    assert row["transport_error"] is None


def test_historical_attempt_calls_transport_only_once(monkeypatch):
    spec, _message, _lattice, messages, schema = _item()
    calls = []

    def timeout(*args, **kwargs):
        calls.append((args, kwargs))
        raise mod.TransportError("timeout")

    monkeypatch.setattr(mod, "post_json_completion", timeout)
    result = mod._attempt(messages, schema, spec["request_sha256"])
    assert len(calls) == 1
    assert result["transport_error"] == "timeout"
    assert result["finish_reason"] == "transport_error"
    assert result["raw"] is None
