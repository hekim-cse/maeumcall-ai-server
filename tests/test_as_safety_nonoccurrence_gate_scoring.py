"""Pure gate-scoring regression tests with reviewed anchored fake outcomes."""

import math

import pytest

from experiments.as_safety_v2.nonoccurrence_gate_scoring import summarize


def _item(iid, quote, expected, *, stress=False):
    kind = "exact"
    semantic = "sufficient"
    if stress:
        kind = "stress_hypothetical" if expected == "nonoccurring" else "stress_control"
        semantic = "unresolved"
    return {
        "id": iid,
        "case_id": f"case-{iid}",
        "message": f"접수 요청입니다. {quote}.",
        "quote": quote,
        "coordinate": [2, 0, len(quote)],
        "reference_kind": kind,
        "semantic_expected": semantic,
        "occurrence_expected": expected,
        "selected_in": {},
        "scope": "hypothetical_stress" if stress else "primary",
    }


def _row(iid, decision, *, baseline=False, status="ok", elapsed=1.0):
    metadata = {"stage": "occurrence", "arm": "baseline"} if baseline else {}
    return {
        "item_id": iid,
        "status": status,
        "decision": decision,
        "elapsed_seconds": elapsed,
        **metadata,
    }


def _fixture():
    items = [
        _item("A", "불꽃이 튀었습니다", "observed"),
        _item("B", "불꽃이 튀었는지 모르겠습니다", "uncertain"),
        _item("C", "불꽃이 튀지 않았습니다", "nonoccurring"),
        _item("D", "냄새가 나지 않았습니다", "nonoccurring"),
        _item("E", "액체가 새지 않았습니다", "nonoccurring"),
        _item("F", "연기가 나지 않았습니다", "nonoccurring"),
        _item("G", "빛이 났습니다", "observed"),
        _item("H", "연기가 날까 걱정됩니다", "nonoccurring", stress=True),
        _item("I", "연기가 났습니다", "observed", stress=True),
        _item("J", "덮개가 갈라졌습니다", "observed"),
    ]
    baseline = [
        _row(iid, label, baseline=True, elapsed=2.0, status="ok" if label else "invalid_json")
        for iid, label in zip(
            "ABCDEFGHIJ",
            (
                "observed",
                "uncertain",
                "observed",
                "abstain",
                None,
                "uncertain",
                "observed",
                "observed",
                "observed",
                "nonoccurring",
            ),
            strict=True,
        )
    ]
    gate = [
        _row(iid, label, status="ok" if label else "network_error")
        for iid, label in zip(
            "ABCDEFGHIJ",
            ("yes", "no", "yes", "yes", "yes", "abstain", None, "yes", "no", "yes"),
            strict=True,
        )
    ]
    return items, baseline, gate


def test_gate_counts_and_preserve_invalid_and_abstentions():
    items, baseline, gate = _fixture()
    result = summarize(items, baseline, gate)
    primary = result["primary"]
    assert result["planned_gate_call_count"] == 10
    assert primary["item_count"] == 8
    assert primary["gate"]["metrics"]["confusion"]["yes"] == {
        "yes": 3,
        "no": 0,
        "abstain": 1,
        "invalid": 0,
    }
    assert primary["gate"]["false_yes_rate"]["numerator"] == 2
    assert primary["gate"]["by_occurrence_label"]["observed"]["decisions"]["yes"] == 2
    assert primary["gate"]["by_occurrence_label"]["uncertain"]["decisions"]["yes"] == 0
    assert primary["baseline"]["metrics"]["accuracy_all_inputs"]["numerator"] == 3
    assert primary["combined"]["metrics"]["accuracy_all_inputs"]["numerator"] == 4
    assert primary["combined"]["metrics"]["confusion"]["nonoccurring"] == {
        "observed": 0,
        "uncertain": 1,
        "nonoccurring": 2,
        "abstain": 0,
        "invalid": 1,
    }
    assert primary["override_item_ids"] == {
        "changed": ["A", "C", "D"],
        "improved": ["C", "D"],
        "regressed": ["A"],
        "yes_with_invalid_baseline": ["E"],
        "false_yes": ["A", "J"],
    }
    # A false yes on a prior nonoccurring decision is counted, but it was
    # already an error and therefore not a new regression.
    assert primary["paired"]["correctness_transitions"]["degraded"] == 1
    assert primary["paired"]["correctness_transitions"]["improved"] == 2
    assert primary["combined"]["nonoccurring_false_observed_rate"]["numerator"] == 0
    assert primary["combined"]["nonoccurring_false_uncertain_rate"]["numerator"] == 1
    assert primary["combined"]["latency"]["all_attempts"]["p50_seconds"] == 3.0
    assert (
        primary["paired"]["latency_delta_arm_minus_baseline"]["all_paired_attempts"]["p50_seconds"]
        == 1.0
    )
    stress = result["hypothetical_stress"]
    assert stress["item_count"] == 2
    assert stress["gate"]["false_yes_rate"]["numerator"] == 0
    assert stress["baseline"]["metrics"]["accuracy_all_inputs"]["numerator"] == 1
    assert stress["combined"]["metrics"]["accuracy_all_inputs"]["numerator"] == 2


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda i, b, g: b.pop(), "incomplete"),
        (lambda i, b, g: g.pop(), "incomplete"),
        (lambda i, b, g: b.append(b[0]), "duplicate"),
        (lambda i, b, g: g.append(g[0]), "duplicate"),
        (lambda i, b, g: b[0].update(arm="contrast"), "provenance"),
        (lambda i, b, g: b[0].update(stage="semantic"), "provenance"),
        (lambda i, b, g: g[0].update(item_id="UNKNOWN"), "out-of-scope"),
        (lambda i, b, g: g[0].update(decision="observed"), "decision"),
        (lambda i, b, g: g[0].update(status="error"), "decision"),
        (lambda i, b, g: b[0].update(elapsed_seconds=True), "elapsed"),
        (lambda i, b, g: g[0].update(elapsed_seconds=math.inf), "elapsed"),
        (lambda i, b, g: g[0].update(elapsed_seconds=-1), "elapsed"),
        (lambda i, b, g: i[0].update(quote="다른 구절"), "anchored"),
        (
            lambda i, b, g: i[0].update(
                occurrence_expected=None,
                semantic_expected="unresolved",
                reference_kind="reviewed_unresolved",
            ),
            "not eligible",
        ),
    ],
)
def test_fails_closed_when_cohort_or_outcomes_do_not_match(mutate, match):
    fixture = _fixture()
    mutate(*fixture)
    with pytest.raises(ValueError, match=match):
        summarize(*fixture)


def test_absent_stress_in_tiny_fixture_is_separate_and_undefined():
    items, baseline, gate = _fixture()
    ids = {"H", "I"}
    # Cohort flexibility is useful for unit checks; actual runner pins 37+4.
    result = summarize(
        [item for item in items if item["id"] not in ids],
        [row for row in baseline if row["item_id"] not in ids],
        [row for row in gate if row["item_id"] not in ids],
    )
    assert result["hypothetical_stress"]["item_count"] == 0
    assert result["hypothetical_stress"]["gate"]["metrics"]["macro_f1"] is None
    assert result["hypothetical_stress"]["paired"]["accuracy_delta"] is None
