"""Synthetic fixed-grid cue head comparisons; no user drafts or model calls."""

from __future__ import annotations

from copy import deepcopy

import pytest

from experiments.as_safety_v2.negation_scope_oracle_scoring import summarize_oracle


def _positive(kind="negation", relation="applies_to_event"):
    return {"presence": "cue", "kind": kind, "relation": relation}


def _negative():
    return {"presence": "not_cue", "kind": None, "relation": None}


def _item(iid, case, pair, *labels):
    return {
        "item_id": iid,
        "case_id": case,
        "pair_id": pair,
        "candidates": [{"id": f"C{index:03}", **label} for index, label in enumerate(labels, 1)],
    }


def _row(iid, arm, a=None, b=None, elapsed=2.0, status="ok"):
    labels = {}
    if a is not None:
        labels["C001"] = a
    if b is not None:
        labels["C002"] = b
    return {
        "item_id": iid,
        "arm": arm,
        "status": status,
        "elapsed_seconds": elapsed,
        "labels": labels,
    }


@pytest.fixture
def oracle():
    # Two events for the same source and three sources in two pair families.
    items = [
        _item("a", "case-a", "pair-ab", _positive(), _negative()),
        _item("b", "case-a", "pair-ab", _positive(relation="other_event"), _negative()),
        _item("NG14-E1", "case-c", "pair-c", _negative(), _negative()),
        _item("d", "case-d", "pair-ab", _positive("uncertainty")),
    ]
    rows = [
        _row("a", "presence", "cue", "not_cue", elapsed=1),
        _row("a", "kind", "negation", "not_cue"),
        _row("a", "relation", "applies_to_event", "not_cue", elapsed=3),
        _row("a", "joint", _positive("uncertainty"), _negative(), elapsed=4),
        _row("b", "presence", "cue", "not_cue", elapsed=1),
        _row("b", "kind", "negation", "resolved"),
        _row("b", "relation", "applies_to_event", "not_cue", elapsed=3),
        _row("b", "joint", _positive(relation="other_event"), _positive("resolved"), elapsed=4),
        _row("NG14-E1", "presence", "cue", "not_cue", elapsed=1),
        _row("NG14-E1", "kind", "resolved", "not_cue"),
        _row("NG14-E1", "relation", "applies_to_event", "not_cue", elapsed=3),
        _row("NG14-E1", "joint", _negative(), _negative(), elapsed=4),
        _row("d", "presence", elapsed=8, status="transport:timeout"),
        _row("d", "kind", "uncertainty"),
        _row("d", "relation", "applies_to_event", elapsed=3),
        _row("d", "joint", _positive("uncertainty"), elapsed=4),
    ]
    return items, rows


def test_fixed_grid_counts_and_marginal_scores(oracle):
    score = summarize_oracle(*oracle)
    assert score["cohort"] == {
        "event_count": 4,
        "source_count": 3,
        "contrast_pair_count": 2,
        "candidate_count": 7,
        "positive_candidate_count": 3,
        "negative_candidate_count": 4,
        "attempted_model_calls": 16,
    }
    arms = score["arms"]
    p = arms["presence"]["all_candidates"]
    assert p["accuracy"] == {"numerator": 5, "denominator": 7, "ratio": 5 / 7}
    assert p["confusion"] == {
        "cue": {"cue": 2, "not_cue": 0, "invalid": 1},
        "not_cue": {"cue": 1, "not_cue": 3, "invalid": 0},
    }
    assert p["per_label"]["cue"]["precision"]["ratio"] == 2 / 3
    assert p["per_label"]["cue"]["recall"]["ratio"] == 2 / 3
    kind = arms["kind"]["positive_fixed_denominator"]
    assert kind["accuracy"]["ratio"] == 1
    assert kind["per_label"]["resolved"]["reference"] == 0
    assert kind["per_label"]["resolved"]["recall"]["ratio"] is None
    assert kind["macro_f1_label_count"] == 2
    assert arms["relation"]["positive_fixed_denominator"]["accuracy"]["ratio"] == 2 / 3
    assert arms["relation"]["other_event"]["false_apply_rate"]["ratio"] == 1
    # Even when P fails, keep all positive references in the kind denominator.
    assert arms["kind"]["positive_fixed_denominator"]["accuracy"]["denominator"] == 3


def test_strict_composite_and_joint_are_not_conditionally_filtered(oracle):
    score = summarize_oracle(*oracle)
    composite, joint = score["strict_composite"], score["arms"]["joint"]
    assert composite["candidate_status_counts"] == {
        "conflicting_heads": 1,
        "invalid_head": 1,
        "ok": 5,
    }
    assert composite["all_candidate_exact_triple_accuracy"]["ratio"] == 3 / 7
    assert composite["positive_exact_triple_accuracy"]["ratio"] == 1 / 3
    assert composite["negative_exact_triple_accuracy"]["ratio"] == 2 / 4
    assert composite["typed_edges"]["true_positive"] == 1
    assert composite["typed_edges"]["false_positive"] == 2
    assert composite["typed_edges"]["false_negative"] == 2
    assert joint["all_candidate_exact_triple_accuracy"]["ratio"] == 5 / 7
    assert joint["typed_edges"]["true_positive"] == 2
    assert joint["typed_edges"]["false_positive"] == 2
    assert joint["typed_edges"]["false_negative"] == 1
    assert composite["all_correct"]["event_exact"]["numerator"] == 1
    assert composite["all_correct"]["source_exact"]["numerator"] == 0
    assert joint["all_correct"]["event_exact"]["numerator"] == 2
    assert joint["all_correct"]["source_exact"]["numerator"] == 2
    paired = score["paired"]["exact_triple_candidates"]
    assert {
        key: paired[key]
        for key in ("both_correct", "separate_only", "joint_only", "both_incorrect")
    } == {
        "both_correct": 2,
        "separate_only": 1,
        "joint_only": 3,
        "both_incorrect": 1,
    }


def test_conflict_invalid_and_risk_diagnostics(oracle):
    score = summarize_oracle(*oracle)
    composite, joint = score["strict_composite"], score["arms"]["joint"]
    assert composite["no_cue_controls"]["event_ids"] == ["NG14-E1"]
    assert composite["no_cue_controls"]["false_cue_event_ids"] == ["NG14-E1"]
    assert composite["ng14_potential_false_suppress_candidates"] == [["NG14-E1", "C001"]]
    assert composite["potential_false_suppress_label_rate"]["ratio"] == 2 / 6
    assert joint["ng14_potential_false_suppress_candidates"] == []
    assert joint["potential_false_suppress_label_candidates"] == [["b", "C002"]]
    assert joint["other_event"]["false_apply_rate"]["ratio"] == 0
    invalid_p = deepcopy(oracle)
    target = next(x for x in invalid_p[1] if x["item_id"] == "NG14-E1" and x["arm"] == "kind")
    target.update(status="invalid_json", labels={})
    control = summarize_oracle(*invalid_p)["strict_composite"]["no_cue_controls"]
    assert control["exact_event_accuracy"]["numerator"] == 0
    assert control["invalid_event_ids"] == ["NG14-E1"]
    assert control["false_cue_event_ids"] == []


def test_latency_all_attempts_and_same_item_logical_sum(oracle):
    timing = summarize_oracle(*oracle)["latency"]
    assert timing["presence"]["all_attempts"]["count"] == 4
    assert timing["presence"]["valid_responses"]["count"] == 3
    assert timing["presence"]["status_counts"]["transport:timeout"] == 1
    assert timing["separate_logical_sum"]["attempted_model_calls"] == 12
    assert timing["separate_logical_sum"]["all_items"]["count"] == 4
    assert timing["separate_logical_sum"]["all_items"]["p50_seconds"] == 6
    assert timing["separate_logical_sum"]["all_items"]["p95_seconds"] == pytest.approx(11.95)


@pytest.mark.parametrize(
    ("arm", "label"),
    [
        ("presence", "cue "),
        ("presence", True),
        ("kind", " "),
        ("kind", "ordinary"),
        ("kind", "negation "),
        ("relation", "applies_to_event "),
        ("relation", ""),
        ("joint", {"presence": "not_cue", "kind": "negation", "relation": None}),
        ("joint", {"presence": "cue", "kind": None, "relation": "other_event"}),
        ("joint", {"presence": "cue", "kind": "negation", "relation": "not_cue"}),
        ("joint", {**_positive(), "extra": "x"}),
    ],
)
def test_reject_malformed_normalized_labels(oracle, arm, label):
    items, rows = oracle
    next(x for x in rows if x["item_id"] == "a" and x["arm"] == arm)["labels"]["C001"] = label
    with pytest.raises(ValueError):
        summarize_oracle(items, rows)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing",
        "duplicate",
        "extra_candidate",
        "missing_candidate",
        "unknown_item",
        "unknown_arm",
        "status",
        "failed_labels",
        "bad_latency",
        "bool_latency",
    ],
)
def test_reject_incomplete_or_tampered_attempts(oracle, mutation):
    items, rows = oracle
    if mutation == "missing":
        rows.pop()
    elif mutation == "duplicate":
        rows.append(deepcopy(rows[0]))
    elif mutation == "extra_candidate":
        rows[0]["labels"]["C999"] = "not_cue"
    elif mutation == "missing_candidate":
        rows[0]["labels"].pop("C002")
    elif mutation == "unknown_item":
        rows[0]["item_id"] = "elsewhere"
    elif mutation == "unknown_arm":
        rows[0]["arm"] = "baseline"
    elif mutation == "status":
        rows[0].update(status="arbitrary_failure", labels={})
    elif mutation == "failed_labels":
        rows[0]["status"] = "invalid_json"
    elif mutation == "bad_latency":
        rows[0]["elapsed_seconds"] = float("nan")
    elif mutation == "bool_latency":
        rows[0]["elapsed_seconds"] = True
    with pytest.raises(ValueError):
        summarize_oracle(items, rows)


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate",
        "case_pair",
        "empty",
        "missing_field",
        "positive_null",
        "negative_relation",
        "duplicate_candidate",
    ],
)
def test_reject_invalid_truth_rows(oracle, mutation):
    items, rows = oracle
    if mutation == "duplicate":
        items.append(deepcopy(items[0]))
    elif mutation == "case_pair":
        items[1]["pair_id"] = "wrong"
    elif mutation == "empty":
        items[0]["candidates"] = []
    elif mutation == "missing_field":
        items[0]["candidates"][0].pop("presence")
    elif mutation == "positive_null":
        items[0]["candidates"][0]["kind"] = None
    elif mutation == "negative_relation":
        items[0]["candidates"][1]["relation"] = "other_event"
    elif mutation == "duplicate_candidate":
        items[0]["candidates"].append(deepcopy(items[0]["candidates"][0]))
    with pytest.raises(ValueError):
        summarize_oracle(items, rows)


def test_unsupported_positive_classes_are_reported_not_zeroed():
    item = _item("negative-only", "case", "pair", _negative())
    rows = [
        _row("negative-only", arm, _negative() if arm == "joint" else "not_cue")
        for arm in ("presence", "kind", "relation", "joint")
    ]
    score = summarize_oracle([item], rows)
    assert score["strict_composite"]["positive_exact_triple_accuracy"]["ratio"] is None
    assert score["strict_composite"]["typed_edges"]["f1"]["ratio"] is None
    kind = score["arms"]["kind"]["positive_fixed_denominator"]
    assert kind["accuracy"]["ratio"] is None
    assert kind["macro_f1_supported_labels"] is None
    assert kind["macro_f1_label_count"] == 0
