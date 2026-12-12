"""Source-coordinate and conditional-head metrics; purely synthetic calls."""

from __future__ import annotations

import copy
import hashlib

import pytest

from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.negation_scope_hierarchy_scoring import (
    cascade_rows,
    summarize_hierarchy,
)
from experiments.as_safety_v2.negation_scope_pruning import CueGroup, PrunedScopeInventory
from experiments.as_safety_v2.source_lattice import SourceCandidate


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _candidate(source, quote, identifier):
    start = source.index(quote)
    return SourceCandidate(identifier, 1, start, start + len(quote), quote, _sha(quote))


def _span(candidate):
    return {
        "clause_index": candidate.clause_index,
        "start": candidate.start,
        "end": candidate.end,
        "quote": candidate.quote,
    }


def _truth(candidate, **labels):
    return {**_span(candidate), "quote_sha256": candidate.quote_sha256, **labels}


def _row(iid, stage, **outcome):
    return {"item_id": iid, "stage": stage, "elapsed_seconds": 2.0, **outcome}


@pytest.fixture
def data():
    message = "불꽃이 나지 않았고 냄새는 없었다"
    core = _candidate(message, "불꽃", "E001")
    c1 = _candidate(message, "나지 않았고", "C001")
    c2 = _candidate(message, "없었다", "C002")
    c3 = _candidate(message, "냄새는", "C003")
    cues = (c1, c2, c3)
    anchor = (1, 0, len(message))
    inv = ScopeCandidateInventory(_sha(message), anchor, "morphology", (core,), cues, (core,), cues)
    groups = {c.id: f"G{i:03}" for i, c in enumerate(cues, 1)}
    metadata = tuple(
        CueGroup(groups[c.id], 1, c.start, c.end, "cue_pivot", ("negation",)) for c in cues
    )
    plan = PrunedScopeInventory(inv, groups, "cue_aware_grouping", 8, 16, metadata, groups)
    relevant = {"kind": "negation", "relation": "applies_to_event"}
    other = {"kind": "negation", "relation": "other_event"}
    gold1 = _truth(c1, **relevant)
    gold2 = _truth(c2, **other)
    items = []
    for iid, gold, state in (
        ("a", [gold1], "nonoccurring"),
        ("b", [gold1, gold2], "observed"),
        ("c", [], "observed"),
        ("d", [], "observed"),
        ("e", [gold1], "nonoccurring"),
        ("h", None, "nonoccurring"),
    ):
        items.append(
            {
                "id": iid,
                "case_id": iid,
                "pair_id": iid,
                "scope": "historical_regression" if iid == "h" else "fresh",
                "message": message,
                "coordinate": list(anchor),
                "quote": message,
                "core_expected": None if iid == "h" else _truth(core),
                "cues_expected": gold,
                "occurrence_expected": state,
                "product_relation": None if iid == "h" else "current",
            }
        )
    plans = {i["id"]: plan for i in items}
    selection = [
        _row(iid, "selection", status=status, core_id=core_id, cue_ids=ids)
        for iid, status, core_id, ids in (
            ("a", "ok", "E001", ["C001"]),
            ("b", "ok", "E001", ["C001", "C003"]),
            ("c", "ok", "E001", []),
            ("d", "invalid_json", None, []),
            ("e", "ok", None, []),
            ("h", "ok", "E001", ["C001"]),
        )
    ]
    kinds = [
        _row("a", "kind", status="ok", labels={"C001": "negation"}),
        _row("b", "kind", status="invalid_json", labels={}),
        _row("h", "kind", status="ok", labels={"C001": "negation"}),
    ]
    relations = [
        _row("a", "relation", status="ok", labels={"C001": "other_event"}),
        _row(
            "b", "relation", status="ok", labels={"C001": "applies_to_event", "C003": "unresolved"}
        ),
        _row("h", "relation", status="ok", labels={"C001": "applies_to_event"}),
    ]
    baseline = [
        {
            "item_id": i["id"],
            "arm": "baseline",
            "status": "ok",
            "decision": "observed",
            "elapsed_seconds": 1.0,
        }
        for i in items
    ]
    previous = []
    for arm in ("compact", "grouped"):
        for i in items:
            iid = i["id"]
            status = "scope_cue_duplicate" if (arm, iid) == ("grouped", "b") else "ok"
            predicted = (
                {
                    "a": [{**_span(c1), "kind": "uncertainty", "relation": "applies_to_event"}],
                    "b": [{**_span(c1), **relevant}, {**_span(c2), **other}],
                    "c": [{**_span(c3), **relevant}],
                    "d": [],
                    "e": [],
                    "h": [{**_span(c1), **relevant}],
                }[iid]
                if status == "ok"
                else []
            )
            previous.append(
                {
                    "item_id": iid,
                    "arm": arm,
                    "status": status,
                    "group_status": "ok" if status == "ok" else "duplicate_group",
                    "core": _span(core) if status == "ok" else None,
                    "cues": predicted,
                    "elapsed_seconds": 4.0,
                }
            )
    return items, plans, selection, kinds, relations, baseline, previous


def test_stage1_structure_and_head_failures_are_separate(data):
    result = summarize_hierarchy(*data)
    fresh = result["fresh"]["structural_diagnostics"]
    assert fresh["selection"]["cue_exact"]["true_positive"] == 2
    assert fresh["selection"]["cue_exact"]["false_positive"] == 1
    assert fresh["selection"]["cue_exact"]["false_negative"] == 2
    assert fresh["selection"]["reference_status_counts"]["cue"] == {
        "selected_exact": 2,
        "not_selected": 1,
        "abstained": 1,
    }
    assert fresh["selection"]["presence_accuracy"]["numerator"] == 3
    assert fresh["selection"]["presence_valid_assessments"]["numerator"] == 3
    assert fresh["selection"]["no_cue_accuracy"] == {"numerator": 1, "denominator": 2, "ratio": 0.5}
    heads = fresh["conditional_labels_on_exact_selected_cues"]
    assert heads["kind"]["status_counts"] == {"correct": 1, "incorrect": 0, "invalid": 1}
    assert heads["relation"]["status_counts"] == {"correct": 1, "incorrect": 1, "invalid": 0}
    assert heads["both"]["accuracy"] == {"numerator": 0, "denominator": 2, "ratio": 0.0}
    assert heads["kind"]["valid_only_accuracy"]["ratio"] == 1
    assert fresh["unreviewed_selected_coordinates"]["count"] == 1
    assert fresh["unreviewed_selected_coordinates"]["with_valid_kind_assignment"] == 0
    assert fresh["unreviewed_selected_coordinates"]["with_valid_relation_assignment"] == 1
    final = result["strict_cascade"]["selection_groups"]["selection"]["fresh"]
    assert final["cue_instances"]["unconditional_exact"]["true_positive"] == 1
    assert final["typed_edges"]["unconditional_exact"]["true_positive"] == 0
    assert (
        fresh["oracle_label_ceilings_fixed_stage1_selection"]["oracle_both"]["true_positive"] == 2
    )
    assert (
        fresh["oracle_label_ceilings_fixed_stage1_selection"]["oracle_both"]["false_positive"] == 1
    )
    assert (
        fresh["oracle_label_ceilings_fixed_stage1_selection"]["oracle_kind_keep_relation_correct"][
            "true_positive"
        ]
        == 1
    )


def test_paired_common_coordinates_not_population_claim(data):
    score = summarize_hierarchy(*data)["fresh"]["structural_diagnostics"]
    comparison = score["paired_head_comparison_common_exact_gold_coordinates"]
    compact = comparison["compact"]
    assert compact["common_gold_coordinates"] == 2
    assert compact["kind"]["improved_count"] == 1
    assert compact["kind"]["regressed_count"] == 1
    assert compact["relation"]["regressed_count"] == 1
    assert compact["both"]["previous_correct"]["numerator"] == 1
    assert compact["both"]["hierarchy_correct"]["numerator"] == 0
    assert comparison["grouped"]["common_gold_coordinates"] == 1


def test_occurrence_historical_and_latency_scope(data):
    summary = summarize_hierarchy(*data)
    timings = summary["fresh"]["stage_timing"]
    assert timings["selection"]["attempted"] == 5
    assert timings["kind"]["attempted"] == timings["relation"]["attempted"] == 2
    assert timings["kind"]["not_called"] == 3
    assert timings["cascade_logical_sum"]["attempted_model_calls"] == 9
    assert timings["cascade_logical_sum"]["all_items"]["p50_seconds"] == 2
    assert summary["historical_regression"]["structural_diagnostics"] is None
    occurrence = summary["strict_cascade"]["occurrence"]
    assert occurrence["fresh"]["scope_combined"]["observed_state_miss_rate"]["numerator"] == 0
    assert occurrence["historical_regression"]["paired"]["improved_ids"] == ["h"]
    cascade = {row["item_id"]: row for row in cascade_rows(*data[:5])}
    assert cascade["b"]["status"] == "invalid_json"
    assert cascade["b"]["core"] is None and cascade["b"]["cues"] == []
    assert cascade["b"]["elapsed_seconds"] == 6
    assert cascade["c"]["status"] == "ok" and cascade["c"]["cues"] == []


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_head",
        "unexpected_head",
        "duplicate_head",
        "mismatched_stage",
        "omitted_labels",
        "label_substitution",
        "invalid_labels_nonempty",
        "bool_latency",
        "bad_selected_id",
        "bad_previous_arm",
    ],
)
def test_scoring_rejects_inconsistent_stage_evidence(data, mutation):
    items, plans, selection, kind, relation, baseline, prior = copy.deepcopy(data)
    if mutation == "missing_head":
        kind.pop()
    elif mutation == "unexpected_head":
        relation.append(_row("c", "relation", status="ok", labels={}))
    elif mutation == "duplicate_head":
        kind.append(kind[0])
    elif mutation == "mismatched_stage":
        kind[0]["stage"] = "relation"
    elif mutation == "omitted_labels":
        kind[0]["labels"] = {}
    elif mutation == "label_substitution":
        kind[0]["labels"] = {"C002": "uncertainty"}
    elif mutation == "invalid_labels_nonempty":
        kind[1]["labels"] = {"C001": "negation"}
    elif mutation == "bool_latency":
        selection[0]["elapsed_seconds"] = True
    elif mutation == "bad_selected_id":
        selection[0]["cue_ids"] = ["C999"]
    elif mutation == "bad_previous_arm":
        prior[0]["arm"] = "wide"
    with pytest.raises(ValueError):
        summarize_hierarchy(items, plans, selection, kind, relation, baseline, prior)


@pytest.mark.parametrize(
    ("stage", "labels"),
    [
        ("kind", {"C001": "invalid"}),
        ("kind", {"C001": " "}),
        ("kind", {"C001": "negation "}),
        ("kind", {"C999": "negation"}),
        ("kind", {"C001": "negation", "C999": "uncertainty"}),
        ("kind", {"C001": "negation", "C002": "negation"}),
        ("relation", {"C001": "invalid"}),
        ("relation", {"C001": " "}),
        ("relation", {"C001": "applies_to_event "}),
        ("relation", {"C999": "applies_to_event"}),
        ("relation", {"C001": "applies_to_event", "C999": "other_event"}),
        ("relation", {"C001": "applies_to_event", "C002": "other_event"}),
    ],
)
def test_scoring_rejects_invalid_label_maps_even_when_status_ok(data, stage, labels):
    """A claimed successful head cannot bypass enum or exact-ID-set admission."""
    items, plans, selection, kind, relation, baseline, prior = copy.deepcopy(data)
    head = kind if stage == "kind" else relation
    assert head[0]["status"] == "ok"
    head[0]["labels"] = labels
    with pytest.raises(ValueError):
        summarize_hierarchy(items, plans, selection, kind, relation, baseline, prior)
