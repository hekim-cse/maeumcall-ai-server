"""Pruning coverage and normalized group-choice diagnostics (no model calls)."""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.negation_scope_candidates_v2 import generate_scope_candidates
from experiments.as_safety_v2.negation_scope_cohort import cohort, regression_cohort
from experiments.as_safety_v2.negation_scope_pruning import (
    CueGroup,
    PrunedScopeInventory,
    prune_scope_candidates,
)
from experiments.as_safety_v2.negation_scope_pruning_scoring import (
    summarize_pruning,
    summarize_selection_groups,
)
from experiments.as_safety_v2.source_lattice import SourceCandidate


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _candidate(message, quote, identifier):
    start = message.index(quote)
    return SourceCandidate(identifier, 1, start, start + len(quote), quote, _sha(quote))


def _span(candidate):
    return {
        "clause_index": candidate.clause_index,
        "start": candidate.start,
        "end": candidate.end,
        "quote": candidate.quote,
    }


def _gold(candidate, **metadata):
    return {**_span(candidate), "quote_sha256": candidate.quote_sha256, **metadata}


@pytest.fixture
def collision():
    # An artificial reviewed pair of nested cue windows sharing one source
    # pivot. It demonstrates group-capacity loss despite exact retention.
    source = "불꽃이 튄 적이 없었다"
    core = _candidate(source, "불꽃", "E001")
    cue1 = _candidate(source, "튄 적이 없었다", "C001")
    cue2 = _candidate(source, "없었다", "C002")
    group = CueGroup("G001", 1, cue2.start, cue2.end, "cue_pivot", ("negation",))
    anchor = (1, 0, len(source))
    inv = ScopeCandidateInventory(
        _sha(source), anchor, "morphology", (core,), (cue1, cue2), (core,), (cue1, cue2)
    )
    mapping = {"C001": "G001", "C002": "G001"}
    plan = PrunedScopeInventory(inv, mapping, "cue_aware_grouping", 8, 16, (group,), mapping)
    common = {"kind": "negation", "relation": "applies_to_event"}
    other = {**common, "relation": "other_event"}
    item = {
        "id": "test",
        "case_id": "case",
        "pair_id": "pair",
        "scope": "fresh",
        "message": source,
        "coordinate": list(anchor),
        "quote": source,
        "core_expected": _gold(core),
        "cues_expected": [_gold(cue1, **common), _gold(cue2, **other)],
        "occurrence_expected": "nonoccurring",
        "product_relation": "current",
    }
    compact_row = {
        "item_id": "test",
        "status": "ok",
        "group_status": "duplicate_group",
        "core": _span(core),
        "cues": [{**_span(cue1), **common}, {**_span(cue2), **common}],
        "elapsed_seconds": 1.0,
    }
    return item, inv, plan, compact_row


def test_exact_retained_cues_not_equivalent_to_group_feasibility(collision):
    item, inv, plan, _ = collision
    result = summarize_pruning([item], {"wide": {"test": inv}, "compact": {"test": plan}})
    fresh = result["modes"]["compact"]["fresh"]
    assert fresh["cue_instances"]["retained_recall"]["numerator"] == 2
    assert fresh["all_required"]["event"]["retained_all_required"]["numerator"] == 1
    groups = fresh["group_feasibility"]
    assert groups["joint_retained_all_required_group_feasible"]["numerator"] == 0
    assert groups["joint_generated_all_required_group_feasible"]["numerator"] == 0
    assert groups["collision_event_ids"] == ["test"]
    assert groups["retained_collision_excess_cue_count"] == 1
    assert groups["cue_selectable_upper_bound"]["ratio"] == 0.5
    assert groups["per_item"]["test"]["retained"]["gold_group_ids"] == ["G001", "G001"]
    assert result["modes"]["wide"]["fresh"]["group_feasibility"] is None


def test_group_conflict_attempt_vs_valid_normalized_selections(collision):
    item, _, plan, row = collision
    compact = summarize_selection_groups([item], {"test": plan}, [row])
    fresh = compact["fresh"]
    assert fresh["duplicate_group_attempt_rows"] == 1
    assert fresh["normalized_duplicate_group_excess_count"] == 1
    assert fresh["normalized_selected_cue_counts"]["total"] == 2
    assert fresh["other_event"]["exact_other_event_edges"]["recall"]["numerator"] == 0
    assert fresh["other_event"]["other_event_false_apply_exact_rate"]["numerator"] == 1
    assert (
        compact["selection"]["fresh"]["cue_instances"]["unconditional_exact"]["true_positive"] == 2
    )
    assert compact["selection"]["fresh"]["typed_edges"]["unconditional_exact"]["true_positive"] == 1
    with pytest.raises(ValueError, match="successful output repeats"):
        summarize_selection_groups([item], {"test": plan}, [row], enforce_groups=True)
    invalid = {
        **row,
        "status": "scope_cue_duplicate",
        "core": None,
        "cues": [],
    }
    grouped = summarize_selection_groups([item], {"test": plan}, [invalid], enforce_groups=True)
    assert grouped["fresh"]["duplicate_group_attempt_rows"] == 1
    assert grouped["fresh"]["duplicate_cue_or_group_rejected_rows"] == 1
    assert grouped["fresh"]["normalized_duplicate_group_excess_count"] == 0
    assert grouped["fresh"]["normalized_selected_cue_counts"]["total"] == 0
    assert grouped["selection"]["fresh"]["cue_instances"]["status_counts"]["available_invalid"] == 2


def test_other_event_exact_requires_coordinate_kind_and_relation(collision):
    item, _, plan, row = collision
    row["cues"] = [dict(row["cues"][1], relation="other_event")]
    row["group_status"] = "ok"
    result = summarize_selection_groups([item], {"test": plan}, [row], enforce_groups=True)
    metric = result["fresh"]["other_event"]["exact_other_event_edges"]
    assert metric["precision"]["ratio"] == metric["recall"]["ratio"] == 1
    row["cues"][0]["kind"] = "uncertainty"
    result = summarize_selection_groups([item], {"test": plan}, [row], enforce_groups=True)
    assert result["fresh"]["other_event"]["exact_other_event_edges"]["true_positive"] == 0


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("missing_mapping", "membership differs"),
        ("retained_mapping_differs", "retained cue group differs"),
        ("bad_group_coordinate", "metadata identity differs"),
        ("candidate_does_not_overlap", "does not overlap"),
        ("bad_budget", "strategy or budget differs"),
        ("generation_changed", "changes generated coordinates"),
    ],
)
def test_invalid_pruning_inputs_fail_closed(collision, mutation, error):
    item, inv, plan, _ = collision
    if mutation == "missing_mapping":
        plan = replace(plan, cue_groups={"C001": "G001"})
    elif mutation == "retained_mapping_differs":
        extra = replace(plan.group_metadata[0], id="G002")
        plan = replace(
            plan,
            cue_groups={"C001": "G001", "C002": "G002"},
            group_metadata=(*plan.group_metadata, extra),
        )
    elif mutation == "bad_group_coordinate":
        plan = replace(plan, group_metadata=(replace(plan.group_metadata[0], clause_index=True),))
    elif mutation == "candidate_does_not_overlap":
        plan = replace(plan, group_metadata=(replace(plan.group_metadata[0], start=0, end=1),))
    elif mutation == "bad_budget":
        plan = replace(plan, max_core_candidates=True)
    elif mutation == "generation_changed":
        plan = replace(
            plan,
            inventory=replace(inv, cues=inv.cues[:1], generated_cues=inv.cues[:1]),
            cue_groups={"C001": "G001"},
            generated_cue_groups={"C001": "G001"},
        )
    with pytest.raises(ValueError, match=error):
        summarize_pruning([item], {"wide": {"test": inv}, "compact": {"test": plan}})


def test_group_status_rejects_forged_diagnostics(collision):
    item, _, plan, row = collision
    with pytest.raises(ValueError, match="disagrees"):
        summarize_selection_groups([item], {"test": plan}, [dict(row, group_status="ok")])
    invalid = dict(row, status="invalid_json", core=None, cues=[], group_status="duplicate_group")
    with pytest.raises(ValueError, match="status differs"):
        summarize_selection_groups([item], {"test": plan}, [invalid], enforce_groups=True)


def test_actual_ng_source_only_pruning_and_historical_scope():
    items = (*cohort(), *regression_cohort())
    wide = {
        i["id"]: generate_scope_candidates(i["message"], i["coordinate"], mode="morphology")
        for i in items
    }
    plans = {"wide": wide}
    for strategy in ("original_rank", "cue_aware_grouping"):
        for e, c in ((8, 16), (16, 32)):
            plans[f"{strategy}_{e}_{c}"] = {
                i["id"]: prune_scope_candidates(
                    i["message"],
                    i["coordinate"],
                    strategy=strategy,
                    max_core_candidates=e,
                    max_cue_candidates=c,
                )
                for i in items
            }
    result = summarize_pruning(items, plans)
    assert result["wide_config"] == "wide"
    wide_report = result["modes"]["wide"]["fresh"]
    assert wide_report["core"]["retained_recall"]["numerator"] == 20
    assert wide_report["cue_instances"]["retained_recall"]["numerator"] == 18
    for mode in (
        "original_rank_8_16",
        "original_rank_16_32",
        "cue_aware_grouping_8_16",
        "cue_aware_grouping_16_32",
    ):
        report = result["modes"][mode]["fresh"]
        assert report["item_count"] == 22
        assert report["source_case_count"] == 18
        assert report["core"]["generated_recall"]["numerator"] == 20
        assert report["cue_instances"]["generated_recall"]["numerator"] == 20
        assert (
            report["group_feasibility"]["joint_retained_all_required_group_feasible"]["denominator"]
            == 22
        )
        assert report["candidate_reduction_vs_wide"]["total"]["reduction_count"] > 0
        assert report["candidate_group_counts"]["no_cue_retained_groups_per_request"]["count"] == 4
        hist = result["modes"][mode]["historical_regression"]
        assert hist["item_count"] == 4
        assert hist["group_feasibility"] is hist["structural_coverage"] is None
    chosen = plans["cue_aware_grouping_8_16"]
    # All model-output entries are synthetic abstentions; no model I/O.
    rows = [
        {
            "item_id": i["id"],
            "status": "ok",
            "group_status": "ok",
            "core": None,
            "cues": [],
            "elapsed_seconds": 1.0,
        }
        for i in items
    ]
    selection = summarize_selection_groups(items, chosen, rows, enforce_groups=True)
    assert selection["fresh"]["normalized_selected_cue_counts"]["total"] == 0
    assert selection["fresh"]["normalized_no_cue_control_counts"]["count"] == 4
    assert selection["selection"]["fresh"]["full_structure_exact_accuracy"]["numerator"] == 0
    assert selection["historical_regression"]["other_event"] is None


@pytest.mark.parametrize(
    "field,value", [("id", " "), ("id", "G001 "), ("signals", (" ",)), ("signals", ("\t\n",))]
)
def test_whitespace_group_metadata_rejected(collision, field, value):
    item, inv, plan, _ = collision
    # The unmodified fixture is valid; changing just one metadata value must
    # be rejected for its own contract failure, not by a later score check.
    assert (
        summarize_pruning([item], {"wide": {"test": inv}, "compact": {"test": plan}})["wide_config"]
        == "wide"
    )
    plan = replace(plan, group_metadata=(replace(plan.group_metadata[0], **{field: value}),))
    with pytest.raises(ValueError, match="metadata identity differs"):
        summarize_pruning([item], {"wide": {"test": inv}, "compact": {"test": plan}})


@pytest.mark.parametrize("group_status", [" ", "\t\n", "duplicate_group "])
def test_whitespace_group_outcome_status_rejected(collision, group_status):
    item, _, plan, row = collision
    assert (
        summarize_selection_groups([item], {"test": plan}, [row])["fresh"][
            "duplicate_group_attempt_rows"
        ]
        == 1
    )
    with pytest.raises(ValueError, match="invalid group outcome status"):
        summarize_selection_groups([item], {"test": plan}, [dict(row, group_status=group_status)])
