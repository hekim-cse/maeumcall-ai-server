"""Pure development scoring for hierarchical cue selection, type and relation.

Only frozen source coordinates from stage 1 can reach the two label heads.
Conditional label metrics do not credit unreviewed selected spans, and invalid
heads stay in the selected-exact denominator. Historical regressions have no
reviewed structural truth. All stage timings are observed independent HTTP
attempts, not end-to-end service latency.
"""

from __future__ import annotations

from collections import Counter

from experiments.as_safety_v2 import negation_scope_hierarchy as hierarchy
from experiments.as_safety_v2.negation_scope_candidate_scoring import (
    _ID_SCOPE_STATUSES,
    _check_row_common,
)
from experiments.as_safety_v2.negation_scope_candidate_scoring_v2 import (
    _index_items,
    summarize_id_occurrence,
)
from experiments.as_safety_v2.negation_scope_pruning_scoring import (
    _configuration,
    summarize_selection_groups,
)
from experiments.as_safety_v2.negation_scope_scoring import (
    SCOPES,
    _maximum_overlap,
    _overlaps,
    _prf,
    _span_key,
)
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

_STAGES = ("selection", "kind", "relation")
_PREVIOUS = ("compact", "grouped")


def _coord(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _index_stage(index, rows, expected, *, stage):
    if type(rows) not in (list, tuple):
        raise ValueError("hierarchy stage row inventory differs")
    indexed = {}
    fields = {"core_id", "cue_ids"} if stage == "selection" else {"labels"}
    for row in rows:
        iid = _check_row_common(row, index, _ID_SCOPE_STATUSES)
        if iid not in expected or iid in indexed or not fields <= set(row):
            raise ValueError("hierarchy stage item or output fields differ")
        if row.get("stage", stage) != stage:
            raise ValueError("hierarchy stage identity differs")
        indexed[iid] = row
    if set(indexed) != expected:
        raise ValueError("incomplete hierarchy stage rows")
    return indexed


def _selection(row):
    return {key: row[key] for key in ("status", "core_id", "cue_ids")}


def _label(row):
    return {key: row[key] for key in ("status", "labels")} if row is not None else None


def _build(index, plans, selection_rows, kind_rows, relation_rows):
    inventories, config = _configuration(index, plans)
    if config[0] == "wide":
        raise ValueError("hierarchy requires compact cue groups")
    selection = _index_stage(index, selection_rows, set(index), stage="selection")
    eligible = {iid for iid, row in selection.items() if row["status"] == "ok" and row["cue_ids"]}
    kinds = _index_stage(index, kind_rows, eligible, stage="kind")
    relations = _index_stage(index, relation_rows, eligible, stage="relation")
    # Combine validates exact normalized fields, retained IDs, same-group
    # consistency and both label sets independently of reference labels.
    out = {}
    for iid, item in index.items():
        plan = plans[iid]
        row = hierarchy.combine(
            _selection(selection[iid]),
            _label(kinds.get(iid)),
            _label(relations.get(iid)),
            item["message"],
            item["coordinate"],
            inventories[iid],
            plan.cue_groups,
        )
        rows = [stage[iid] for stage in (selection, kinds, relations) if iid in stage]
        out[iid] = {
            "item_id": iid,
            **row,
            "group_status": "ok" if row["status"] == "ok" else "decode_invalid",
            "elapsed_seconds": sum(part["elapsed_seconds"] for part in rows),
        }
    return selection, kinds, relations, out


def cascade_rows(items, plans, selection_rows, kind_rows, relation_rows):
    """Recompose the strict normalized hierarchy with no truth-based repair."""
    return list(
        _build(_index_items(items), plans, selection_rows, kind_rows, relation_rows)[3].values()
    )


def _stage_timing(items, selection, kinds, relations, cascade):
    ids = [item["id"] for item in items]
    timing = {}
    for stage, indexed in zip(_STAGES, (selection, kinds, relations), strict=True):
        rows = [indexed[iid] for iid in ids if iid in indexed]
        timing[stage] = {
            "attempted": len(rows),
            "not_called": len(ids) - len(rows),
            "status_counts": dict(sorted(Counter(r["status"] for r in rows).items())),
            "all_attempts": _latencies(r["elapsed_seconds"] for r in rows),
            "valid_responses": _latencies(
                r["elapsed_seconds"] for r in rows if r["status"] == "ok"
            ),
        }
    timing["cascade_logical_sum"] = {
        "attempted_model_calls": sum(timing[stage]["attempted"] for stage in _STAGES),
        "all_items": _latencies(cascade[iid]["elapsed_seconds"] for iid in ids),
        "valid_responses": _latencies(
            cascade[iid]["elapsed_seconds"] for iid in ids if cascade[iid]["status"] == "ok"
        ),
    }
    return timing


def _selection_coords(row, plan):
    inv = plan.inventory
    core = next((_coord(c) for c in inv.core if c.id == row["core_id"]), None)
    cues = {c.id: _coord(c) for c in inv.cues if c.id in row["cue_ids"]}
    return core, cues


def _miss_reason(coord, selected, row, candidates, generated):
    if coord not in candidates:
        return "truncated" if coord in generated else "not_generated"
    if row["status"] != "ok":
        return "invalid_selection"
    if row["core_id"] is None:
        return "abstained"
    return "selected_exact" if coord in selected else "not_selected"


def _label_status(row, cue_id, truth):
    if row is None or row["status"] != "ok":
        return "invalid"
    return "correct" if row["labels"][cue_id] == truth else "incorrect"


def _paired_head_metrics(common):
    """Same item/coordinate pairs, inclusive of invalid hierarchical heads."""
    result = {"common_gold_coordinates": len(common)}
    for head in ("kind", "relation", "both"):
        old = [row["previous"][head] for row in common]
        new = [row["hierarchy"][head] for row in common]
        result[head] = {
            "previous_correct": _ratio(sum(old), len(common)),
            "hierarchy_correct": _ratio(sum(new), len(common)),
            "improved_count": sum(not a and b for a, b in zip(old, new, strict=True)),
            "regressed_count": sum(a and not b for a, b in zip(old, new, strict=True)),
        }
    return result


def _fresh_structure(items, plans, selection, kinds, relations, cascade, previous):
    totals = Counter()
    miss = {role: Counter() for role in ("core", "cue")}
    labels = {"kind": Counter(), "relation": Counter(), "both": Counter()}
    common = {arm: [] for arm in _PREVIOUS}
    per_item = {}
    for item in items:
        iid = item["id"]
        row, inv = selection[iid], plans[iid].inventory
        core, selected = _selection_coords(row, plans[iid])
        gold_core = _span_key(item["core_expected"])
        gold = {_span_key(cue): cue for cue in item["cues_expected"]}
        match = {cid: gold[pos] for cid, pos in selected.items() if pos in gold}
        false = {cid: pos for cid, pos in selected.items() if pos not in gold}
        core_status = _miss_reason(
            gold_core,
            {core} if core is not None else set(),
            row,
            {_coord(c) for c in inv.core},
            {_coord(c) for c in inv.generated_core},
        )
        cue_status = [
            _miss_reason(
                coord,
                set(selected.values()),
                row,
                {_coord(c) for c in inv.cues},
                {_coord(c) for c in inv.generated_cues},
            )
            for coord in gold
        ]
        miss["core"][core_status] += 1
        miss["cue"].update(cue_status)
        totals["core_predicted"] += core is not None
        totals["core_exact"] += core == gold_core
        totals["core_overlap"] += core is not None and _overlaps(core, gold_core)
        totals["cue_reference"] += len(gold)
        totals["cue_predicted"] += len(selected)
        totals["cue_exact"] += len(match)
        totals["cue_overlap"] += _maximum_overlap(set(selected.values()), set(gold))
        valid_assessment = row["status"] == "ok" and core is not None
        totals["valid_assessment"] += valid_assessment
        totals["presence_reference"] += bool(gold)
        totals["presence_predicted"] += bool(selected)
        totals["presence_tp"] += bool(gold) and bool(selected)
        totals["presence_correct"] += valid_assessment and bool(gold) == bool(selected)
        totals["no_cue_reference"] += not gold
        totals["no_cue_correct"] += valid_assessment and not gold and not selected
        totals["no_cue_selected"] += len(selected) if not gold else 0
        totals["full_boundary_exact"] += (
            valid_assessment and core == gold_core and set(selected.values()) == set(gold)
        )
        totals["invalid_selection"] += row["status"] != "ok"
        totals["abstained"] += row["status"] == "ok" and core is None
        totals["selected_false"] += len(false)
        totals["selected_false_with_valid_kind"] += (
            len(false) if iid in kinds and kinds[iid]["status"] == "ok" else 0
        )
        totals["selected_false_with_valid_relation"] += (
            len(false) if iid in relations and relations[iid]["status"] == "ok" else 0
        )
        details = {}
        previous_by_coord = {
            arm: {_span_key(cue): cue for cue in previous[arm][iid]["cues"]} for arm in _PREVIOUS
        }
        for cid, truth in match.items():
            coord = selected[cid]
            k = _label_status(kinds.get(iid), cid, truth["kind"])
            r = _label_status(relations.get(iid), cid, truth["relation"])
            both = (
                "invalid"
                if "invalid" in (k, r)
                else "correct"
                if k == r == "correct"
                else "incorrect"
            )
            for head, outcome in (("kind", k), ("relation", r), ("both", both)):
                labels[head][outcome] += 1
            details[cid] = {"kind": k, "relation": r, "both": both}
            for arm in _PREVIOUS:
                prev = previous_by_coord[arm].get(coord)
                if prev is not None:
                    ok_kind, ok_rel = (
                        prev["kind"] == truth["kind"],
                        prev["relation"] == truth["relation"],
                    )
                    common[arm].append(
                        {
                            "item_id": iid,
                            "cue_id": cid,
                            "previous": {
                                "kind": ok_kind,
                                "relation": ok_rel,
                                "both": ok_kind and ok_rel,
                            },
                            "hierarchy": {
                                "kind": k == "correct",
                                "relation": r == "correct",
                                "both": both == "correct",
                            },
                        }
                    )
        per_item[iid] = {
            "selection_status": row["status"],
            "core_status": core_status,
            "gold_cue_statuses": cue_status,
            "selected_gold_cue_ids": list(match),
            "selected_nonexact_cue_ids": list(false),
            "selected_without_reference_count": len(selected) if not gold else 0,
            "kind_status": kinds[iid]["status"] if iid in kinds else "not_called",
            "relation_status": relations[iid]["status"] if iid in relations else "not_called",
            "matched_labels": details,
            "cascade_status": cascade[iid]["status"],
        }
    matched, predicted, reference = (
        totals["cue_exact"],
        totals["cue_predicted"],
        totals["cue_reference"],
    )
    n = len(items)
    return {
        "item_count": n,
        "selection": {
            "core_exact": _prf(totals["core_exact"], totals["core_predicted"], n),
            "core_overlap": _prf(totals["core_overlap"], totals["core_predicted"], n),
            "cue_exact": _prf(matched, predicted, reference),
            "cue_overlap": _prf(totals["cue_overlap"], predicted, reference),
            "reference_status_counts": {
                role: dict(sorted(counts.items())) for role, counts in miss.items()
            },
            "presence_positive_prf": _prf(
                totals["presence_tp"], totals["presence_predicted"], totals["presence_reference"]
            ),
            "presence_accuracy": _ratio(totals["presence_correct"], n),
            "presence_valid_assessments": _ratio(totals["valid_assessment"], n),
            "no_cue_accuracy": _ratio(totals["no_cue_correct"], totals["no_cue_reference"]),
            "no_cue_selected_count": totals["no_cue_selected"],
            "full_boundary_exact_accuracy": _ratio(totals["full_boundary_exact"], n),
            "invalid_rate": _ratio(totals["invalid_selection"], n),
            "abstain_rate": _ratio(totals["abstained"], n),
            "selected_nonexact_count": totals["selected_false"],
        },
        "conditional_labels_on_exact_selected_cues": {
            head: {
                "status_counts": {v: counts[v] for v in ("correct", "incorrect", "invalid")},
                "accuracy": _ratio(counts["correct"], matched),
                "valid_only_accuracy": _ratio(counts["correct"], matched - counts["invalid"]),
            }
            for head, counts in labels.items()
        },
        "unreviewed_selected_coordinates": {
            "count": totals["selected_false"],
            "with_valid_kind_assignment": totals["selected_false_with_valid_kind"],
            "with_valid_relation_assignment": totals["selected_false_with_valid_relation"],
            "note": "Exact span false positives have no adjudicated type/relation labels; no conditional label credit.",
        },
        "oracle_label_ceilings_fixed_stage1_selection": {
            "oracle_kind_keep_relation_correct": _prf(
                labels["relation"]["correct"], predicted, reference
            ),
            "oracle_relation_keep_kind_correct": _prf(
                labels["kind"]["correct"], predicted, reference
            ),
            "oracle_both": _prf(matched, predicted, reference),
            "note": "Hypothetical gold labels substituted on exact stage-1 matches only. All stage-1 selections retained, including false positives; no model/inference result, and no production repair. Invalid non-oracle heads earn no correct credit.",
        },
        "paired_head_comparison_common_exact_gold_coordinates": {
            arm: {**_paired_head_metrics(rows), "paired_instances": rows}
            for arm, rows in common.items()
        },
        "per_item": per_item,
    }


def summarize_hierarchy(
    items, plans, selection_rows, kind_rows, relation_rows, baseline_rows, previous_rows
):
    """Score a complete hierarchy and paired historical compact/grouped rows."""
    index = _index_items(items)
    selection, kinds, relations, cascade = _build(
        index, plans, selection_rows, kind_rows, relation_rows
    )
    if type(previous_rows) not in (list, tuple) or any(
        type(row) is not dict or row.get("arm") not in _PREVIOUS for row in previous_rows
    ):
        raise ValueError("previous hierarchy comparison rows differ")
    previous = {arm: [row for row in previous_rows if row["arm"] == arm] for arm in _PREVIOUS}
    result = {
        "strict_cascade": {
            "selection_groups": summarize_selection_groups(
                items, plans, list(cascade.values()), enforce_groups=True
            ),
            "occurrence": summarize_id_occurrence(items, baseline_rows, list(cascade.values())),
        },
        "previous": {
            arm: {
                "selection_groups": summarize_selection_groups(
                    items, plans, rows, enforce_groups=arm == "grouped"
                ),
                "occurrence": summarize_id_occurrence(items, baseline_rows, rows),
            }
            for arm, rows in previous.items()
        },
        "scope_note": "Already exposed fixed-anchor development; historical occurrence-only controls excluded from structural and conditional label scoring. Stages run on the same source candidates, with both follow-up heads conditioned only on the actual selected spans. Common exact-gold matching is post-hoc and conditional, not causal or independent accuracy.",
        "latency_note": "Per-head HTTP latency and per-item logical sums of independently executed calls; previous results and scalar baseline were separate historical sessions; neither end-to-end nor a causal latency estimate.",
    }
    previous_index = {arm: {row["item_id"]: row for row in rows} for arm, rows in previous.items()}
    for scope in SCOPES:
        cohort = [item for item in index.values() if item["scope"] == scope]
        result[scope] = (
            {
                "item_count": len(cohort),
                "stage_timing": _stage_timing(cohort, selection, kinds, relations, cascade),
                "structural_diagnostics": _fresh_structure(
                    cohort, plans, selection, kinds, relations, cascade, previous_index
                )
                if scope == "fresh"
                else None,
            }
            if cohort
            else None
        )
    return result
