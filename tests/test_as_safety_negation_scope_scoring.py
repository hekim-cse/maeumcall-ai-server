"""Offline scoring tests for paired, anchored negation-scope classification."""

from __future__ import annotations

from copy import deepcopy

import pytest

from experiments.as_safety_v2.negation_scope_cohort import cohort, regression_cohort
from experiments.as_safety_v2.negation_scope_scoring import _maximum_overlap, summarize


def _plain(span):
    if span is None:
        return None
    return {key: value for key, value in span.items() if key != "quote_sha256"}


def _rows(items):
    rows = []
    for item in items:
        expected = item["occurrence_expected"]
        rows.extend(
            (
                {
                    "item_id": item["id"],
                    "arm": "baseline",
                    "status": "ok",
                    "decision": expected,
                    "elapsed_seconds": 2.0,
                },
                {
                    "item_id": item["id"],
                    "arm": "gate",
                    "status": "ok",
                    "decision": "yes" if expected == "nonoccurring" else "no",
                    "elapsed_seconds": 1.0,
                },
                {
                    "item_id": item["id"],
                    "arm": "scope",
                    "status": "ok",
                    "core": _plain(item["core_expected"]),
                    "cues": [_plain(cue) for cue in item["cues_expected"] or []],
                    "elapsed_seconds": 3.0,
                },
            )
        )
    return rows


def _row(rows, iid, arm):
    return next(row for row in rows if row["item_id"] == iid and row["arm"] == arm)


def _failure(row, status="invalid_json"):
    row["status"] = status
    if row["arm"] == "scope":
        row.update(core=None, cues=[])
    else:
        row["decision"] = None


@pytest.fixture
def fixture():
    items = [*cohort(), *regression_cohort()]
    return items, _rows(items)


def test_reviewed_structural_and_regression_denominators(fixture):
    items, rows = fixture
    result = summarize(items, rows)
    assert result["planned_call_count"] == 78
    fresh = result["fresh"]
    assert fresh["item_count"] == 22
    assert fresh["source_case_count"] == 18
    assert fresh["pair_count"] == 9
    for arm in ("baseline", "gate_combined", "scope_combined"):
        summary = fresh[arm]
        assert summary["metrics"]["accuracy_all_inputs"] == {
            "numerator": 22,
            "denominator": 22,
            "ratio": 1.0,
        }
        assert summary["nonoccurring_recall"]["denominator"] == 11
        assert summary["observed_state_miss_rate"]["denominator"] == 9
        assert summary["current_observed_state_miss_rate"]["denominator"] == 8
        assert summary["source"]["all_correct"]["numerator"] == 18
        assert summary["pair"]["all_correct"]["numerator"] == 9
    structure = fresh["scope"]
    assert structure["core_exact"]["recall"]["numerator"] == 22
    assert structure["full_structure_exact_accuracy"]["numerator"] == 22
    assert structure["cue_exact"]["f1"]["ratio"] == 1
    assert structure["relation_exact"]["f1"]["ratio"] == 1
    assert structure["other_event_false_apply_exact_rate"]["numerator"] == 0
    assert structure["no_cue_accuracy"]["ratio"] == 1
    assert fresh["structural_metrics_availability"] == {
        "baseline": "not_emitted",
        "gate": "not_emitted",
        "scope": "reviewed",
    }
    historical = result["historical_regression"]
    assert historical["item_count"] == 4
    assert historical["source_case_count"] == 2
    assert historical["pair_count"] == 2
    assert historical["scope"] is None
    assert historical["structural_metrics_availability"]["scope"] == "no_reviewed_labels"
    assert historical["scope_combined"]["nonoccurring_recall"]["denominator"] == 4
    assert historical["scope_combined"]["observed_state_miss_rate"]["ratio"] is None
    assert fresh["baseline"]["latency"]["all_attempts"]["p50_seconds"] == 2
    assert fresh["gate_combined"]["latency"]["all_attempts"]["p50_seconds"] == 3
    assert fresh["scope_combined"]["latency"]["all_attempts"]["p50_seconds"] == 5


def test_composition_can_improve_or_suppress_and_preserves_invalid_baseline(fixture):
    items, rows = fixture
    _row(rows, "NG01-E1", "baseline")["decision"] = "observed"
    # Both verifier variants correct the first nonoccurring event.
    gate_wrong = _row(rows, "NG01-E2", "gate")
    gate_wrong["decision"] = "yes"
    # Same utterance cue is truthfully other_event for the actual danger.
    # Assigning it to the actual danger is an observable relation error.
    scope_wrong = _row(rows, "NG01-E2", "scope")
    scope_wrong["cues"][0]["relation"] = "applies_to_event"
    _failure(_row(rows, "NG03-E1", "baseline"))
    _failure(_row(rows, "NG05-E1", "scope"), "finish_reason:length")
    # Explicit scope abstention also cannot change a valid scalar answer.
    _row(rows, "NG06-E1", "scope").update(core=None, cues=[])
    fresh = summarize(items, rows)["fresh"]
    for arm in ("gate", "scope"):
        assert fresh["paired"][arm]["improved_ids"] == ["NG01-E1"]
        assert fresh["paired"][arm]["regressed_ids"] == ["NG01-E2"]
        assert fresh["paired"][arm]["changed_ids"] == ["NG01-E1", "NG01-E2"]
        combined = fresh[f"{arm}_combined"]
        assert combined["observed_false_suppression_rate"]["numerator"] == 1
        assert combined["observed_state_miss_rate"]["numerator"] == 1
        assert combined["metrics"]["confusion"]["nonoccurring"]["invalid"] == 1
        assert combined["nonoccurring_recall"]["numerator"] == 10
        assert combined["source"]["all_correct"]["numerator"] == 16
        assert combined["pair"]["all_correct"]["numerator"] == 7
    assert fresh["scope_attempt"]["invalid_rate"]["numerator"] == 1
    assert fresh["scope_attempt"]["explicit_abstain_rate"]["numerator"] == 1
    assert fresh["scope_combined"]["latency"]["valid_responses"]["count"] == 20
    assert fresh["scope_combined"]["latency"]["all_attempts"]["count"] == 22
    scope = fresh["scope"]
    assert scope["core_exact_accuracy"]["numerator"] == 20
    assert scope["other_event_false_apply_exact_rate"]["numerator"] == 1
    assert scope["other_event_false_apply_overlap_ids"] == ["NG01-E2"]
    assert scope["full_structure_exact_accuracy"]["numerator"] == 19


def test_scope_no_cue_abstention_invalid_are_not_correct_empty_matches(fixture):
    items, rows = fixture
    _row(rows, "NG06-E1", "scope").update(core=None, cues=[])
    _failure(_row(rows, "NG10-E1", "scope"))
    _failure(_row(rows, "NG12-E1", "baseline"), "transport:http_error")
    _row(rows, "NG14-E1", "baseline")["decision"] = "uncertain"
    fresh = summarize(items, rows)["fresh"]
    scope = fresh["scope"]
    assert scope["no_cue_accuracy"]["numerator"] == scope["no_cue_accuracy"]["denominator"] - 2
    assert scope["cue_set_exact_accuracy"]["numerator"] == 20
    assert scope["relation_set_exact_accuracy"]["numerator"] == 20
    assert fresh["baseline"]["observed_false_suppression_rate"]["numerator"] == 0
    assert fresh["baseline"]["observed_state_miss_rate"]["numerator"] == 2
    assert fresh["baseline"]["observed_other_state_miss_rate"]["numerator"] == 2
    assert fresh["scope_combined"]["observed_state_miss_rate"]["numerator"] == 2


def test_overlap_is_single_matching_not_double_credit(fixture):
    # One long prediction can intersect two true spans, but earns at most one.
    assert _maximum_overlap({(1, 0, 10)}, {(1, 1, 2), (1, 3, 5)}) == 1
    assert _maximum_overlap({(1, 1, 3)}, {(2, 1, 3), (1, 3, 5)}) == 0
    # An augmenting path displaces the first match to use the other gold span.
    assert _maximum_overlap({(1, 0, 9), (1, 1, 2)}, {(1, 1, 3), (1, 5, 6)}) == 2
    items, rows = fixture
    scope = _row(rows, "NG01-E1", "scope")
    old = scope["cues"][0]
    # Shortening the cue keeps it anchored and intersects but loses exact credit.
    old.update(quote=old["quote"][1:], start=old["start"] + 1)
    report = summarize(items, rows)["fresh"]["scope"]
    assert report["cue_overlap"]["recall"]["ratio"] == 1
    assert report["cue_exact"]["false_negative"] == 1
    assert report["cue_exact"]["false_positive"] == 1
    assert report["relation_exact"]["false_negative"] == 1


def test_shorter_event_core_does_not_change_conditional_relation_score(fixture):
    items, rows = fixture
    core = _row(rows, "NG01-E1", "scope")["core"]
    # Preserve the cue and fixed anchor, but miss the approved core boundary.
    core.update(quote=core["quote"][1:], start=core["start"] + 1)
    report = summarize(items, rows)["fresh"]["scope"]
    assert report["core_exact"]["false_negative"] == 1
    assert report["core_overlap"]["recall"]["ratio"] == 1
    assert report["relation_exact"]["f1"]["ratio"] == 1
    assert report["full_structure_exact_accuracy"]["numerator"] == 21


@pytest.mark.parametrize(
    "mutation,expected",
    [
        ("missing", "incomplete"),
        ("duplicate", "duplicate"),
        ("unknown_item", "out-of-scope"),
        ("unknown_status", "status"),
        ("boolean_latency", "elapsed"),
        ("nan_latency", "elapsed"),
        ("invalid_decision", "invalid scope comparison decision"),
        ("nonempty_invalid", "failure contains predictions"),
        ("no_core_nonempty_cues", "abstention"),
        ("unknown_relation", "kind or relation"),
        ("bad_core_quote", "not uniquely anchored"),
        ("blank_core_quote", "not uniquely anchored"),
        ("unknown_core_field", "invalid scope span fields"),
        ("duplicate_cue", "duplicate scope cue"),
        ("fake_decision_output", "invalid scope output shape"),
    ],
)
def test_invalid_outcomes_rejected(fixture, mutation, expected):
    items, rows = fixture
    scope = _row(rows, "NG01-E1", "scope")
    if mutation == "missing":
        rows.pop()
    elif mutation == "duplicate":
        rows.append(dict(rows[0]))
    elif mutation == "unknown_item":
        scope["item_id"] = "unknown"
    elif mutation == "unknown_status":
        scope["status"] = "silently_skipped"
    elif mutation == "boolean_latency":
        scope["elapsed_seconds"] = True
    elif mutation == "nan_latency":
        scope["elapsed_seconds"] = float("nan")
    elif mutation == "invalid_decision":
        _row(rows, "NG01-E1", "baseline")["decision"] = "yes"
    elif mutation == "nonempty_invalid":
        scope["status"] = "invalid_json"
    elif mutation == "no_core_nonempty_cues":
        scope["core"] = None
    elif mutation == "unknown_relation":
        scope["cues"][0]["relation"] = "unrelated"
    elif mutation == "bad_core_quote":
        scope["core"]["quote"] = "hallucination"
    elif mutation == "blank_core_quote":
        scope["core"]["quote"] = " "
    elif mutation == "unknown_core_field":
        scope["core"]["extra"] = True
    elif mutation == "duplicate_cue":
        scope["cues"].append(dict(scope["cues"][0]))
    elif mutation == "fake_decision_output":
        scope["decision"] = "nonoccurring"
    with pytest.raises(ValueError, match=expected):
        summarize(items, rows)


@pytest.mark.parametrize(
    "mutation,expected",
    [
        ("bad_digest", "digest"),
        ("regression_gold", "cannot enter"),
        ("duplicate_cohort", "duplicate scope identity"),
        ("case_lineage", "case lineage"),
        ("pair_cross", "crosses cohorts"),
    ],
)
def test_invalid_cohort_provenance(fixture, mutation, expected):
    items, rows = fixture
    items = deepcopy(items)
    if mutation == "bad_digest":
        items[0]["core_expected"]["quote_sha256"] = "0" * 64
    elif mutation == "regression_gold":
        items[-1]["core_expected"] = deepcopy(items[0]["core_expected"])
    elif mutation == "duplicate_cohort":
        items.append(deepcopy(items[0]))
    elif mutation == "case_lineage":
        items[1]["pair_id"] = "unrelated"
    elif mutation == "pair_cross":
        items[-1]["pair_id"] = items[0]["pair_id"]
    with pytest.raises(ValueError, match=expected):
        summarize(items, rows)
