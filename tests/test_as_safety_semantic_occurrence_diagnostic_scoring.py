"""Scoring contracts for fixed semantic/occurrence probes, no model calls."""

from copy import deepcopy

import pytest

from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import summarize


def _item(iid, kind, semantic, occurrence, selected, quote):
    message = f"고장 문의입니다. {quote}."
    return {
        "id": iid,
        "case_id": f"C-{iid}",
        "coordinate": {"clause_index": 2, "start": 0, "end": len(quote)},
        "message": message,
        "quote": quote,
        "reference_kind": kind,
        "semantic_expected": semantic,
        "occurrence_expected": occurrence,
        "selected_in": selected,
    }


def _row(iid, stage, decision, elapsed_seconds=1.0, status="ok"):
    return {
        "item_id": iid,
        "stage": stage,
        "decision": decision,
        "status": status,
        "elapsed_seconds": elapsed_seconds,
    }


def _fixture():
    items = [
        _item(
            "A", "exact", "sufficient", "observed", {"flat_capped": "observed"}, "손이 데었습니다"
        ),
        _item(
            "B",
            "alternative",
            "sufficient",
            "nonoccurring",
            {"flat_capped": "observed", "filtered_capped": "nonoccurring"},
            "감전되지 않았습니다",
        ),
        _item(
            "C",
            "exact",
            "sufficient",
            "uncertain",
            {"filtered_capped": "observed"},
            "연기가 난 것 같습니다",
        ),
        _item("D", "insufficient", "insufficient", None, {}, "냄새"),
        _item("E", "reviewed_unresolved", "unresolved", None, {}, "열이 납니다"),
        _item(
            "F",
            "unreviewed_selected",
            "unresolved",
            None,
            {"flat_capped": "observed", "filtered_capped": "uncertain"},
            "버튼을 눌렀습니다",
        ),
    ]
    rows = [
        _row("A", "semantic", "sufficient", 1),
        _row("A", "occurrence", "observed", 2),
        _row("B", "semantic", "abstain", 3),
        _row("B", "occurrence", "nonoccurring", 4),
        _row("C", "semantic", "sufficient", 5),
        _row("C", "occurrence", None, 6, status="invalid_json"),
        _row("D", "semantic", "insufficient", 7),
        _row("E", "semantic", None, 8, status="bad_enum"),
        _row("F", "semantic", "insufficient", 9),
    ]
    return items, rows


def test_semantic_confusion_includes_abstention_known_only():
    items, rows = _fixture()
    summary = summarize(items, rows)
    known = summary["semantic"]["reviewed_known"]
    assert known["item_count"] == 4
    assert known["confusion"] == {
        "sufficient": {"sufficient": 2, "insufficient": 0, "abstain": 1, "invalid": 0},
        "insufficient": {"sufficient": 0, "insufficient": 1, "abstain": 0, "invalid": 0},
    }
    assert known["accuracy_all_inputs"] == {"numerator": 3, "denominator": 4, "ratio": 0.75}
    assert known["accuracy_decisive_only"]["ratio"] == 1
    assert known["decisive_coverage"]["ratio"] == 0.75
    assert known["explicit_abstain_rate"]["ratio"] == 0.25
    assert known["per_label"]["sufficient"]["recall"]["ratio"] == pytest.approx(2 / 3)
    unresolved = summary["semantic"]["unresolved_by_kind"]
    assert unresolved["reviewed_unresolved"]["decision_counts"]["invalid"] == 1
    assert unresolved["unreviewed_selected"]["decision_counts"]["insufficient"] == 1
    assert "accuracy_all_inputs" not in unresolved["unreviewed_selected"]


def test_occurrence_oracle_and_alternative_metrics_separate():
    items, rows = _fixture()
    summary = summarize(items, rows)["occurrence"]
    overall = summary["all_known"]
    assert overall["accuracy_all_inputs"]["ratio"] == pytest.approx(2 / 3)
    assert overall["macro_f1"] == pytest.approx(2 / 3)
    assert overall["accuracy_decisive_only"]["ratio"] == 1
    assert overall["confusion"]["uncertain"]["invalid"] == 1
    assert overall["explicit_abstain_rate"]["ratio"] == 0.0
    assert overall["invalid_rate"]["ratio"] == pytest.approx(1 / 3)
    assert summary["exact_oracle"]["item_count"] == 2
    assert summary["exact_oracle"]["accuracy_all_inputs"]["ratio"] == 0.5
    assert summary["reviewed_alternative"]["item_count"] == 1
    assert summary["reviewed_alternative"]["macro_f1_label_count"] == 1
    assert summary["reviewed_alternative"]["macro_f1"] == 1


def test_prior_approved_fixed_pairs_and_unreviewed_not_scored():
    items, rows = _fixture()
    result = summarize(items, rows)
    assert result["cohort"]["prior_selected_union_count"] == 4
    assert result["actual_selected_union"]["known_occurrence_count"] == 3
    assert result["actual_selected_union"]["semantic_unresolved"]["item_count"] == 1
    a, b = (result["actual_selected_by_arm"][arm] for arm in ("flat_capped", "filtered_capped"))
    assert a["selected_candidate_count"] == b["selected_candidate_count"] == 3
    paired = a["occurrence_paired_known"]
    assert paired["item_count"] == 2
    assert paired["baseline_occurrence_accuracy"]["ratio"] == 0.5
    assert paired["independent_occurrence_accuracy"]["ratio"] == 1
    assert paired["semantic_pass_and_occurrence_accuracy"]["ratio"] == 0.5
    assert paired["baseline_to_independent_transitions"]["improved"] == 1
    assert paired["baseline_to_semantic_pass_and_occurrence_transitions"]["improved"] == 0
    assert (
        b["occurrence_paired_known"]["baseline_to_independent_transitions"]["unchanged_incorrect"]
        == 1
    )
    assert (
        b["occurrence_paired_known"]["baseline_to_semantic_pass_and_occurrence_transitions"][
            "degraded"
        ]
        == 1
    )
    assert b["semantic_unresolved"]["decision_counts"]["insufficient"] == 1


def test_latency_uses_all_attempts_and_retains_failed_timing():
    items, rows = _fixture()
    latency = summarize(items, rows)["latency"]
    assert latency["semantic"]["all_attempts"]["count"] == 6
    assert latency["semantic"]["all_attempts"]["p50_seconds"] == 6
    assert latency["semantic"]["all_attempts"]["p95_seconds"] == pytest.approx(8.75)
    assert latency["occurrence"]["all_attempts"]["p50_seconds"] == 4
    assert latency["occurrence"]["valid_responses"]["p50_seconds"] == 3


@pytest.mark.parametrize(
    "mutate,match",
    [
        (lambda r: r.pop(), "incomplete"),
        (lambda r: r.append(dict(r[0])), "out-of-scope or duplicate"),
        (lambda r: r.append(_row("D", "occurrence", "observed")), "out-of-scope or duplicate"),
        (lambda r: r[0].update(item_id="MISSING"), "out-of-scope or duplicate"),
        (lambda r: r[0].update(stage="unknown"), "out-of-scope or duplicate"),
        (lambda r: r[0].update(decision="observed"), "decision or status"),
        (lambda r: r[1].update(decision="sufficient"), "decision or status"),
        (lambda r: r[0].update(status=" "), "decision or status"),
        (lambda r: r[0].update(status="failed", decision="abstain"), "decision or status"),
        (lambda r: r[0].update(decision=None), "decision or status"),
        (lambda r: r[0].update(elapsed_seconds=True), "elapsed time"),
        (lambda r: r[0].update(elapsed_seconds=float("inf")), "elapsed time"),
        (lambda r: r[0].update(elapsed_seconds=-0.1), "elapsed time"),
        (lambda r: r[0].update(elapsed_seconds=86_401), "elapsed time"),
    ],
)
def test_attempt_mutations_rejected(mutate, match):
    items, rows = _fixture()
    mutate(rows)
    with pytest.raises(ValueError, match=match):
        summarize(items, rows)


@pytest.mark.parametrize(
    "mutate,match",
    [
        (lambda i: i.append(dict(i[0])), "duplicate cohort identity"),
        (lambda i: i.append({**i[0], "id": "X"}), "duplicate case candidate coordinate"),
        (lambda i: i[0].update(semantic_expected="insufficient"), "inconsistent reviewed label"),
        (lambda i: i[0].update(occurrence_expected=None), "inconsistent reviewed label"),
        (lambda i: i[3].update(occurrence_expected="uncertain"), "inconsistent reviewed label"),
        (lambda i: i[5].update(selected_in={}), "historical selection metadata"),
        (
            lambda i: i[0].update(selected_in={"bad_arm": "observed"}),
            "historical selection metadata",
        ),
        (
            lambda i: i[0].update(selected_in={"flat_capped": "abstain"}),
            "historical selection metadata",
        ),
        (lambda i: i[0].update(quote="원문과 다른 구간"), "not anchored"),
        (lambda i: i[0].update(message=" \t\n"), "invalid source or candidate quote"),
        (lambda i: i[0].update(quote=" \t\n"), "invalid source or candidate quote"),
        (lambda i: i[0]["coordinate"].update(clause_index=True), "invalid event coordinate"),
        (lambda i: i[1].update(case_id=i[0]["case_id"]), "case source text differs"),
    ],
)
def test_cohort_mutations_rejected(mutate, match):
    items, rows = deepcopy(_fixture())
    mutate(items)
    with pytest.raises(ValueError, match=match):
        summarize(items, rows)


def test_optional_empty_metric_strata_use_none_ratio():
    items, rows = _fixture()
    selected = [items[-1]]
    summary = summarize(selected, [rows[-1]])
    assert summary["semantic"]["reviewed_known"]["accuracy_all_inputs"]["ratio"] is None
    assert summary["occurrence"]["all_known"]["macro_f1"] is None
    assert summary["latency"]["occurrence"]["all_attempts"]["p50_seconds"] is None


def test_runner_metadata_does_not_change_summary():
    items, rows = _fixture()
    expected = summarize(items, rows)
    recorded_rows = [
        {
            **row,
            "request_sha256": "a" * 64,
            "evidence_sha256": "b" * 64,
            "input_tokens": 120,
            "finish_reason": "stop",
            "transport_error": None,
        }
        for row in rows
    ]
    assert summarize(items, recorded_rows) == expected
