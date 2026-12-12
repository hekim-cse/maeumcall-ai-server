"""Synthetic presence ablation scoring; no model access or fixture mutation."""

from __future__ import annotations

from copy import deepcopy

import pytest

from experiments.as_safety_v2.negation_scope_anchor_ablation_scoring import (
    summarize_anchor_ablation,
)


def _candidate(cid, kind=None, relation=None):
    return {
        "id": cid,
        "presence": "cue" if kind else "not_cue",
        "kind": kind,
        "relation": relation,
    }


def _item(iid, case, pair, *candidates):
    return {"item_id": iid, "case_id": case, "pair_id": pair, "candidates": list(candidates)}


def _row(iid, arm, labels, seconds, status="ok"):
    return {
        "item_id": iid,
        "arm": arm,
        "labels": labels,
        "elapsed_seconds": seconds,
        "status": status,
    }


@pytest.fixture
def fixture():
    # Two events belong to the same source and four events form two contrast
    # pairs. Candidate IDs are intentionally reused across event anchors.
    items = [
        _item(
            "E1",
            "case1",
            "pair1",
            _candidate("C001", "negation", "other_event"),
            _candidate("C002"),
        ),
        _item(
            "E2",
            "case1",
            "pair1",
            _candidate("C001", "negation", "applies_to_event"),
            _candidate("C002"),
        ),
        _item("NG14-E1", "case2", "pair2", _candidate("C001"), _candidate("C002")),
        _item(
            "E3",
            "case3",
            "pair2",
            _candidate("C001", "uncertainty", "applies_to_event"),
            _candidate("C002"),
        ),
    ]
    rows = [
        _row("E1", "anchor_present", {"C001": "not_cue", "C002": "not_cue"}, 2),
        _row("E1", "anchor_absent", {"C001": "cue", "C002": "cue"}, 1),
        _row("E2", "anchor_present", {"C001": "cue", "C002": "not_cue"}, 3),
        _row("E2", "anchor_absent", {"C001": "not_cue", "C002": "not_cue"}, 4),
        _row("NG14-E1", "anchor_present", {"C001": "cue", "C002": "cue"}, 5),
        _row("NG14-E1", "anchor_absent", {"C001": "not_cue", "C002": "not_cue"}, 2),
        _row("E3", "anchor_present", {"C001": "cue", "C002": "not_cue"}, 7),
        _row("E3", "anchor_absent", {}, 8, status="transport:timeout"),
    ]
    return items, rows


def test_fixed_denominators_and_invalid_not_true_negative(fixture):
    result = summarize_anchor_ablation(*fixture)
    assert result["cohort"] == {
        "event_count": 4,
        "source_count": 3,
        "contrast_pair_count": 2,
        "candidate_count": 8,
        "positive_candidate_count": 3,
        "negative_candidate_count": 5,
        "attempted_model_calls": 8,
    }
    p, a = (result["arms"][arm] for arm in ("anchor_present", "anchor_absent"))
    assert p["counts"] == {
        "tp": 2,
        "fp": 2,
        "fn": 1,
        "tn": 3,
        "invalid_positive": 0,
        "invalid_negative": 0,
    }
    assert a["counts"] == {
        "tp": 1,
        "fp": 1,
        "fn": 2,
        "tn": 3,
        "invalid_positive": 1,
        "invalid_negative": 1,
    }
    assert p["presence"]["accuracy"]["ratio"] == 5 / 8
    assert a["presence"]["accuracy"]["ratio"] == 4 / 8
    assert a["presence"]["valid_prediction_rate"]["ratio"] == 6 / 8
    assert a["presence"]["confusion"] == {
        "cue": {"cue": 1, "not_cue": 1, "invalid": 1},
        "not_cue": {"cue": 1, "not_cue": 3, "invalid": 1},
    }
    assert p["presence"]["per_label"]["cue"]["precision"]["ratio"] == 2 / 4
    assert p["presence"]["per_label"]["cue"]["recall"]["ratio"] == 2 / 3
    assert p["presence"]["per_label"]["cue"]["f1"]["ratio"] == 4 / 7
    assert a["presence"]["per_label"]["cue"]["precision"]["ratio"] == 1 / 2
    assert a["presence"]["per_label"]["cue"]["recall"]["ratio"] == 1 / 3
    assert a["presence"]["per_label"]["cue"]["f1"]["ratio"] == 2 / 5
    assert a["negative_false_approval_rate"]["ratio"] == 1 / 5
    assert a["negative_incorrect_rate"]["ratio"] == 2 / 5
    assert a["negative_invalid_candidates"] == [["E3", "C002"]]


def test_relation_and_kind_are_reference_strata(fixture):
    result = summarize_anchor_ablation(*fixture)
    present, absent = (result["arms"][arm] for arm in ("anchor_present", "anchor_absent"))
    assert present["other_event"]["miss_rate"]["ratio"] == 1
    assert absent["other_event"]["miss_rate"]["ratio"] == 0
    assert absent["other_event"]["detected_candidates"] == [["E1", "C001"]]
    assert present["applies_to_event"]["recall"]["ratio"] == 1
    assert absent["applies_to_event"]["recall"]["ratio"] == 0
    assert absent["applies_to_event"]["explicit_not_cue_count"] == 1
    assert absent["applies_to_event"]["invalid_count"] == 1
    assert absent["applies_to_event"]["missed_count"] == 2
    assert absent["by_kind"]["uncertainty"]["invalid_candidates"] == [["E3", "C001"]]
    assert absent["by_kind"]["negation"]["recall"]["ratio"] == 1 / 2
    assert absent["by_kind"]["resolved"]["recall"]["ratio"] is None
    assert absent["unresolved"]["recall"]["ratio"] is None


def test_no_cue_controls_and_event_source_pair_exact(fixture):
    result = summarize_anchor_ablation(*fixture)
    p, a = (result["arms"][arm] for arm in ("anchor_present", "anchor_absent"))
    assert p["no_cue_controls"]["false_cue_event_ids"] == ["NG14-E1"]
    assert a["no_cue_controls"]["exact_event_ids"] == ["NG14-E1"]
    assert p["ng14"]["negative_false_approval_rate"]["ratio"] == 1
    assert a["ng14"]["negative_false_approval_rate"]["ratio"] == 0
    assert a["ng14"]["exact_accuracy"]["ratio"] == 1
    assert p["all_correct"]["event_exact"]["ratio"] == 2 / 4
    assert a["all_correct"]["event_exact"]["ratio"] == 1 / 4
    assert p["all_correct"]["source_exact"]["ratio"] == 1 / 3
    assert a["all_correct"]["source_exact"]["ratio"] == 1 / 3
    assert a["all_correct"]["contrast_pair_exact"]["ratio"] == 0


def test_paired_survivors_and_declines(fixture):
    paired = summarize_anchor_ablation(*fixture)["paired"]
    all_pairs = paired["all_candidates"]
    assert [
        all_pairs[key]
        for key in ("both_correct", "anchor_present_only", "anchor_absent_only", "both_incorrect")
    ] == [1, 4, 3, 0]
    assert all_pairs["net_correct_change"] == -1
    assert all_pairs["changed_prediction_count"] == 7
    assert paired["other_event"]["anchor_absent_only"] == 1
    assert paired["applies_to_event"]["anchor_present_only"] == 2
    assert paired["negative_candidates"]["gained_ids"] == [["NG14-E1", "C001"], ["NG14-E1", "C002"]]
    assert paired["positive_candidates"]["lost_ids"] == [["E2", "C001"], ["E3", "C001"]]
    assert paired["exact_events"]["anchor_absent_only"] == 1
    assert paired["exact_events"]["anchor_present_only"] == 2


def test_latency_includes_invalid_and_pairs_same_item(fixture):
    timings = summarize_anchor_ablation(*fixture)["latency"]
    assert timings["anchor_present"]["all_attempts"]["p50_seconds"] == 4
    assert timings["anchor_present"]["all_attempts"]["p95_seconds"] == pytest.approx(6.7)
    assert timings["anchor_absent"]["all_attempts"]["p50_seconds"] == 3
    assert timings["anchor_absent"]["valid_responses"]["count"] == 3
    assert timings["anchor_absent"]["status_counts"] == {"ok": 3, "transport:timeout": 1}
    paired = timings["paired_delta_seconds"]
    assert paired["per_item"] == {"E1": -1, "E2": 1, "NG14-E1": -3, "E3": 1}
    assert paired["all_items"]["count"] == 4
    assert paired["all_items"]["p50_seconds"] == 0
    assert paired["both_valid_items"]["count"] == 3
    assert paired["both_valid_items"]["p50_seconds"] == -1


@pytest.mark.parametrize(
    "mutation",
    [
        "missing",
        "duplicate",
        "extra_candidate",
        "missing_candidate",
        "unknown_item",
        "unknown_arm",
        "unknown_status",
        "invalid_nonempty",
        "invalid_map",
        "blank_label",
        "label_bool",
        "latency_bool",
        "negative_latency",
        "nonfinite_latency",
        "huge_latency",
        "invalid_item",
        "duplicate_item",
        "duplicate_candidate",
        "inconsistent_reference",
        "inconsistent_pair",
    ],
)
def test_reject_malformed_inputs(fixture, mutation):
    items, rows = deepcopy(fixture)
    if mutation == "missing":
        rows.pop()
    elif mutation == "duplicate":
        rows.append(deepcopy(rows[0]))
    elif mutation == "extra_candidate":
        rows[0]["labels"]["C999"] = "cue"
    elif mutation == "missing_candidate":
        rows[0]["labels"].pop("C001")
    elif mutation == "unknown_item":
        rows[0]["item_id"] = "not-an-item"
    elif mutation == "unknown_arm":
        rows[0]["arm"] = "unknown"
    elif mutation == "unknown_status":
        rows[0]["status"] = "new-error"
    elif mutation == "invalid_nonempty":
        rows[0]["status"] = "invalid_json"
    elif mutation == "invalid_map":
        rows[-1]["labels"] = []
    elif mutation == "blank_label":
        rows[0]["labels"]["C001"] = "not_cue "
    elif mutation == "label_bool":
        rows[0]["labels"]["C001"] = False
    elif mutation == "latency_bool":
        rows[0]["elapsed_seconds"] = True
    elif mutation == "negative_latency":
        rows[0]["elapsed_seconds"] = -0.1
    elif mutation == "nonfinite_latency":
        rows[0]["elapsed_seconds"] = float("nan")
    elif mutation == "huge_latency":
        rows[0]["elapsed_seconds"] = 10**309
    elif mutation == "invalid_item":
        items[0]["item_id"] = " "
    elif mutation == "duplicate_item":
        items.append(deepcopy(items[0]))
    elif mutation == "duplicate_candidate":
        items[0]["candidates"].append(deepcopy(items[0]["candidates"][0]))
    elif mutation == "inconsistent_reference":
        items[0]["candidates"][0]["presence"] = "not_cue"
    elif mutation == "inconsistent_pair":
        items[1]["pair_id"] = "other-pair"
    with pytest.raises(ValueError):
        summarize_anchor_ablation(items, rows)


def test_unrepresented_negative_denominator_is_undefined():
    items = [_item("a", "case", "pair", _candidate("C001", "negation", "unresolved"))]
    rows = [
        _row("a", "anchor_present", {}, 1, status="invalid_json"),
        _row("a", "anchor_absent", {}, 2, status="invalid_json"),
    ]
    result = summarize_anchor_ablation(items, rows)
    for arm in result["arms"].values():
        assert arm["presence"]["accuracy"]["ratio"] == 0
        assert arm["presence"]["per_label"]["cue"]["precision"]["ratio"] is None
        assert arm["negative_false_approval_rate"]["ratio"] is None
        assert arm["ng14"]["exact_accuracy"]["ratio"] is None
    assert result["paired"]["all_candidates"]["both_incorrect"] == 1
    assert result["latency"]["paired_delta_seconds"]["both_valid_items"]["count"] == 0
