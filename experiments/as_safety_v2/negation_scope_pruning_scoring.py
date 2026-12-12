"""Offline pruning coverage, group feasibility and model-selection diagnostics.

A one-cue-per-group policy can exclude two simultaneously reviewed cues even
when both boundaries are retained. Coverage and this group feasibility are
therefore distinct. The labelled NG anchors are exposed development records;
the historical four have occurrence truth only.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from experiments.as_safety_v2.negation_scope_candidate_scoring import _distribution
from experiments.as_safety_v2.negation_scope_candidate_scoring_v2 import (
    _index_items,
    _inventory_index,
    selection_availability,
    summarize_coverage,
)
from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.negation_scope_pruning import (
    CORE_BUDGETS,
    CUE_BUDGETS,
    STRATEGIES,
    CueGroup,
    PrunedScopeInventory,
)
from experiments.as_safety_v2.negation_scope_scoring import (
    _edge_key,
    _maximum_overlap,
    _prf,
    _span_key,
)
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.staged_scoring import _ratio

_GROUP_STATUSES = (
    "ok",
    "duplicate_group",
    "group_id_invalid",
    "cue_group_mismatch",
    "group_fields_invalid",
    "decode_invalid",
    "not_evaluated",
)
_ROLES = ("core", "cues")


def _coord(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _group_map(inventory, groups, stage):
    candidates = getattr(inventory, "generated_cues" if stage == "generated" else "cues")
    return {_coord(candidate): groups[candidate.id] for candidate in candidates}


def _validate_plan(item, plan):
    if type(plan) is ScopeCandidateInventory:
        if len(plan.core) != min(32, len(plan.generated_core)) or len(plan.cues) != min(
            80, len(plan.generated_cues)
        ):
            raise ValueError("wide candidate budget differs")
        return plan
    if (
        type(plan) is not PrunedScopeInventory
        or type(plan.inventory) is not ScopeCandidateInventory
    ):
        raise ValueError("pruning plan type differs")
    inv = plan.inventory
    if (
        type(plan.strategy) is not str
        or plan.strategy not in STRATEGIES
        or type(plan.max_core_candidates) is not int
        or type(plan.max_cue_candidates) is not int
        or plan.max_core_candidates not in CORE_BUDGETS
        or plan.max_cue_candidates not in CUE_BUDGETS
        or len(inv.core) != min(plan.max_core_candidates, len(inv.generated_core))
        or len(inv.cues) != min(plan.max_cue_candidates, len(inv.generated_cues))
        or type(plan.group_metadata) is not tuple
    ):
        raise ValueError("pruning strategy or budget differs")
    clauses = split_clauses(item["message"])
    groups = {}
    for group in plan.group_metadata:
        if type(group) is not CueGroup:
            raise ValueError("pruning group metadata type differs")
        if (
            type(group.id) is not str
            or not group.id
            or group.id != group.id.strip()
            or group.id in groups
            or any(type(v) is not int for v in (group.clause_index, group.start, group.end))
            or not 1 <= group.clause_index <= len(clauses)
            or not 0 <= group.start < group.end <= len(clauses[group.clause_index - 1])
            or group.origin not in ("cue_pivot", "terminal_token")
            or type(group.origin) is not str
            or type(group.signals) is not tuple
            or any(type(s) is not str or not s.strip() for s in group.signals)
            or tuple(sorted(set(group.signals))) != group.signals
        ):
            raise ValueError("pruning group metadata identity differs")
        groups[group.id] = group
    for candidates, mapping in (
        (inv.generated_cues, plan.generated_cue_groups),
        (inv.cues, plan.cue_groups),
    ):
        if (
            type(mapping) is not dict
            or any(type(cid) is not str or type(gid) is not str for cid, gid in mapping.items())
            or set(mapping) != {candidate.id for candidate in candidates}
            or not set(mapping.values()) <= set(groups)
        ):
            raise ValueError("pruning cue-to-group membership differs")
        for candidate in candidates:
            group = groups[mapping[candidate.id]]
            if candidate.clause_index != group.clause_index or max(
                candidate.start, group.start
            ) >= min(candidate.end, group.end):
                raise ValueError("pruning cue does not overlap source group")
    if plan.cue_groups != {
        candidate.id: plan.generated_cue_groups[candidate.id] for candidate in inv.cues
    }:
        raise ValueError("retained cue group differs from generated group")
    return inv


def _configuration(index, plans):
    if type(plans) is not dict or set(plans) != set(index):
        raise ValueError("pruning plan item inventory differs")
    inventories = {}
    for iid, plan in plans.items():
        if type(plan) is ScopeCandidateInventory:
            inventories[iid] = plan
        elif type(plan) is PrunedScopeInventory and type(plan.inventory) is ScopeCandidateInventory:
            inventories[iid] = plan.inventory
        else:
            raise ValueError("pruning plan type differs")
    # Validate actual retained and generated coordinates, not merely group IDs.
    _inventory_index(index, inventories)
    for iid, item in index.items():
        _validate_plan(item, plans[iid])
    config = {
        (
            ("wide", None, None)
            if type(plan) is ScopeCandidateInventory
            else (plan.strategy, plan.max_core_candidates, plan.max_cue_candidates)
        )
        for plan in plans.values()
    }
    if len(config) != 1:
        raise ValueError("mixed pruning strategies or budgets in one configuration")
    return inventories, next(iter(config))


def _compare_generation(wide, current):
    # Candidate rank IDs can change across strategies. Exact source geometry
    # must be identical before pruning, otherwise generation and pruning are
    # confounded. The v2 coordinate validator already validated quote hashes.
    for iid in wide:
        for role in _ROLES:
            a = {_coord(candidate) for candidate in getattr(wide[iid], f"generated_{role}")}
            b = {_coord(candidate) for candidate in getattr(current[iid], f"generated_{role}")}
            if a != b:
                raise ValueError("pruning configuration changes generated coordinates")


def _group_counts(items, plans):
    visible_counts, total_counts, max_members = [], [], []
    no_cue_visible = []
    for item in items:
        plan = plans[item["id"]]
        visible = Counter(plan.cue_groups.values())
        total = Counter(plan.generated_cue_groups.values())
        visible_counts.append(len(visible))
        total_counts.append(len(total))
        max_members.append(max(visible.values(), default=0))
        if item["cues_expected"] == []:
            no_cue_visible.append(len(visible))
    return {
        "retained_groups_per_request": _distribution(visible_counts),
        "generated_groups_per_request": _distribution(total_counts),
        "largest_retained_group_per_request": _distribution(max_members),
        "no_cue_retained_groups_per_request": _distribution(no_cue_visible),
    }


def _group_feasibility(items, plans):
    by_item = {}
    collision_ids = []
    for item in items:
        plan = plans[item["id"]]
        gold_core = _span_key(item["core_expected"])
        gold_cues = [_span_key(cue) for cue in item["cues_expected"]]
        report = {}
        for stage in ("generated", "retained"):
            inv = plan.inventory
            mapping = _group_map(
                inv,
                plan.generated_cue_groups if stage == "generated" else plan.cue_groups,
                stage,
            )
            core_coords = {
                _coord(candidate)
                for candidate in getattr(inv, "generated_core" if stage == "generated" else "core")
            }
            visible = [mapping[cue] for cue in gold_cues if cue in mapping]
            group_counts = Counter(visible)
            collision = [gid for gid, count in sorted(group_counts.items()) if count > 1]
            if stage == "retained" and collision:
                collision_ids.append(item["id"])
            report[stage] = {
                "core_available": gold_core in core_coords,
                "cue_reference_count": len(gold_cues),
                "cue_available_count": len(visible),
                "cue_selectable_upper_count": len(group_counts),
                "gold_group_ids": [mapping.get(cue) for cue in gold_cues],
                "collision_groups": collision,
                "collision_excess_cue_count": len(visible) - len(group_counts),
                "all_cues_group_feasible": len(group_counts) == len(gold_cues),
                "joint_group_feasible": gold_core in core_coords
                and len(group_counts) == len(gold_cues),
            }
        by_item[item["id"]] = report

    result = {"collision_event_ids": collision_ids, "per_item": by_item}
    for stage in ("generated", "retained"):
        selected = [row[stage] for row in by_item.values()]
        count = len(selected)
        result[f"joint_{stage}_all_required_group_feasible"] = _ratio(
            sum(row["joint_group_feasible"] for row in selected), count
        )
        result[f"all_cues_{stage}_group_feasible"] = _ratio(
            sum(row["all_cues_group_feasible"] for row in selected), count
        )
        result[f"{stage}_cue_selectable_upper_bound"] = _ratio(
            sum(row["cue_selectable_upper_count"] for row in selected),
            sum(row["cue_reference_count"] for row in selected),
        )
        result[f"{stage}_collision_event_ids"] = [
            iid for iid, row in by_item.items() if row[stage]["collision_groups"]
        ]
        result[f"{stage}_collision_excess_cue_count"] = sum(
            row["collision_excess_cue_count"] for row in selected
        )
        for key, label in (("case_id", "source_case"), ("pair_id", "pair")):
            grouped = defaultdict(list)
            for item in items:
                grouped[item[key]].append(by_item[item["id"]][stage]["joint_group_feasible"])
            result[f"joint_{stage}_group_feasible_{label}"] = _ratio(
                sum(all(values) for values in grouped.values()), len(grouped)
            )
    # The ranking selection criterion is retained feasibility; give succinct
    # stable aliases in addition to the explicit generated/retained variants.
    result["cue_selectable_upper_bound"] = result["retained_cue_selectable_upper_bound"]
    result["joint_feasible_source_case"] = result["joint_retained_group_feasible_source_case"]
    result["joint_feasible_pair"] = result["joint_retained_group_feasible_pair"]
    return result


def _retained_reduction(wide, other):
    left, right = (side["candidate_counts"]["per_event_request"] for side in (wide, other))
    result = {}
    for role in (*_ROLES, "total"):
        if role == "total":
            a = sum(left[r]["retained"]["total"] for r in _ROLES)
            b = sum(right[r]["retained"]["total"] for r in _ROLES)
        else:
            a, b = left[role]["retained"]["total"], right[role]["retained"]["total"]
        result[role] = {
            "wide_count": a,
            "retained_count": b,
            "reduction_count": a - b,
            "reduction_ratio": _ratio(a - b, a),
        }
    return result


def summarize_pruning(items, plans_by_config):
    """Compare exact source coverage and group feasibility separately."""
    index = _index_items(items)
    if (
        type(plans_by_config) is not dict
        or not plans_by_config
        or any(type(name) is not str or not name.strip() for name in plans_by_config)
    ):
        raise ValueError("invalid pruning configuration names")
    configs = {name: _configuration(index, plans) for name, plans in plans_by_config.items()}
    wide_names = [name for name, (_, params) in configs.items() if params[0] == "wide"]
    if len(wide_names) != 1:
        raise ValueError("exactly one plain wide configuration is required")
    wide = wide_names[0]
    for name, (inventories, _) in configs.items():
        if name != wide:
            _compare_generation(configs[wide][0], inventories)
    compact_names = [name for name in configs if name != wide]
    for name in compact_names[1:]:
        for iid in index:
            reference = plans_by_config[compact_names[0]][iid]
            current = plans_by_config[name][iid]
            if reference.group_metadata != current.group_metadata or _group_map(
                reference.inventory, reference.generated_cue_groups, "generated"
            ) != _group_map(current.inventory, current.generated_cue_groups, "generated"):
                raise ValueError("pruning configuration changes source group assignment")
    coverage = summarize_coverage(items, {name: inv for name, (inv, _) in configs.items()})
    scopes = {
        scope: [item for item in index.values() if item["scope"] == scope]
        for scope in ("fresh", "historical_regression")
    }
    result = {}
    for name, (_, params) in configs.items():
        mode = coverage["modes"][name]
        result[name] = {
            "strategy": params[0],
            "max_core_candidates": params[1],
            "max_cue_candidates": params[2],
        }
        for scope, cohort in scopes.items():
            existing = mode[scope]
            if existing is None:
                result[name][scope] = None
                continue
            plan = plans_by_config[name]
            result[name][scope] = {
                **existing,
                "group_feasibility": _group_feasibility(cohort, plan)
                if name != wide and scope == "fresh"
                else None,
                "candidate_group_counts": _group_counts(cohort, plan) if name != wide else None,
                "candidate_reduction_vs_wide": _retained_reduction(
                    coverage["modes"][wide][scope], existing
                ),
            }
    return {
        "wide_config": wide,
        "modes": result,
        "scope_note": (
            "Exact generated coordinates are identical across compared configurations; "
            "retained coverage diagnoses pruning only. Group feasibility is an oracle "
            "capacity upper bound assuming one cue per group, not predicted correctness. "
            "Multiple gold cues sharing one group can make a fully retained item infeasible. "
            "Unused groups/extra candidates are burden, not selected false positives. "
            "Historical regression has occurrence labels only."
        ),
    }


def _other_edge_metrics(items, rows):
    correct, predicted, gold = 0, 0, 0
    false_apply_exact, false_apply_overlap = 0, 0
    for item in items:
        actual = rows[item["id"]]["cues"]
        expected_other = {
            _edge_key(cue) for cue in item["cues_expected"] if cue["relation"] == "other_event"
        }
        actual_other = {_edge_key(cue) for cue in actual if cue["relation"] == "other_event"}
        actual_applies = {_span_key(cue) for cue in actual if cue["relation"] == "applies_to_event"}
        expected_coords = {tuple(edge[:3]) for edge in expected_other}
        correct += len(expected_other & actual_other)
        predicted += len(actual_other)
        gold += len(expected_other)
        false_apply_exact += len(actual_applies & expected_coords)
        false_apply_overlap += _maximum_overlap(actual_applies, expected_coords)
    return {
        "exact_other_event_edges": _prf(correct, predicted, gold),
        "other_event_false_apply_exact_rate": _ratio(false_apply_exact, gold),
        "other_event_false_apply_overlap_rate": _ratio(false_apply_overlap, gold),
    }


def _selection_diagnostics(items, plans, rows, *, enforce_groups, wide):
    count_values, valid_count_values, no_cue_counts = [], [], []
    normalized_conflicts, normalized_duplicate_excess = [], 0
    per_item = {}
    statuses, group_statuses = Counter(), Counter()
    for item in items:
        iid = item["id"]
        plan, row = plans[iid], rows[iid]
        status, group_status = row["status"], row.get("group_status")
        statuses[status] += 1
        count_values.append(len(row["cues"]))
        if status == "ok":
            valid_count_values.append(len(row["cues"]))
        if wide:
            if group_status is not None:
                raise ValueError("wide result must not claim a group contract")
            selected_groups, extra = None, None
        else:
            if type(group_status) is not str or group_status not in _GROUP_STATUSES:
                raise ValueError("invalid group outcome status")
            group_statuses[group_status] += 1
            mapping = _group_map(plan.inventory, plan.cue_groups, "retained")
            selected_groups = [mapping[_span_key(cue)] for cue in row["cues"]]
            extra = len(selected_groups) - len(set(selected_groups))
            if status == "ok":
                if group_status != ("duplicate_group" if extra else "ok"):
                    raise ValueError("group outcome status disagrees with selected groups")
                if enforce_groups and extra:
                    raise ValueError("grouped successful output repeats selected group")
            elif group_status == "ok":
                raise ValueError("invalid result claims group outcome ok")
            elif (
                group_status
                in (
                    "duplicate_group",
                    "group_id_invalid",
                    "cue_group_mismatch",
                    "group_fields_invalid",
                )
                and status
                != {
                    "duplicate_group": "scope_cue_duplicate",
                    "group_id_invalid": "scope_cue_id_invalid",
                    "cue_group_mismatch": "scope_cue_id_invalid",
                    "group_fields_invalid": "scope_cue_fields_invalid",
                }[group_status]
            ):
                raise ValueError("group conflict status differs from decoder failure")
            if extra:
                normalized_conflicts.append(iid)
                normalized_duplicate_excess += extra
        if item["cues_expected"] == []:
            no_cue_counts.append(len(row["cues"]))
        per_item[iid] = {
            "status": status,
            "group_status": group_status,
            "normalized_cue_count": len(row["cues"]),
            "normalized_group_ids": selected_groups,
            "normalized_duplicate_group_excess": extra,
        }
    return {
        "item_count": len(items),
        "status_counts": dict(sorted(statuses.items())),
        "normalized_selected_cue_counts": _distribution(count_values),
        "valid_normalized_selected_cue_counts": _distribution(valid_count_values),
        "normalized_no_cue_control_counts": _distribution(no_cue_counts),
        "group_status_counts": dict(sorted(group_statuses.items())) if not wide else None,
        "duplicate_group_attempt_rows": group_statuses["duplicate_group"] if not wide else None,
        # Historical scope_cue_duplicate may denote repeated IDs; grouped
        # contract also uses it for a group conflict. Do not infer raw count.
        "duplicate_cue_or_group_rejected_rows": statuses["scope_cue_duplicate"],
        "normalized_duplicate_group_ids": normalized_conflicts if not wide else None,
        "normalized_duplicate_group_excess_count": normalized_duplicate_excess
        if not wide
        else None,
        "other_event": _other_edge_metrics(items, rows)
        if items and items[0]["scope"] == "fresh"
        else None,
        "per_item": per_item,
        "attempt_note": (
            "Attempt diagnostics count decoder-status rows, not raw attempted cue quantities. "
            "Rejected responses normalize to empty outputs; normalized counts are separate."
        ),
    }


def summarize_selection_groups(items, plans, rows, *, enforce_groups=False):
    """Score normalized candidate selections and group-status attempts."""
    if type(enforce_groups) is not bool:
        raise ValueError("group enforcement must be boolean")
    if type(rows) not in (list, tuple):
        raise ValueError("group selection rows must be a list or tuple")
    index = _index_items(items)
    inventories, params = _configuration(index, plans)
    wide = params[0] == "wide"
    if wide and enforce_groups:
        raise ValueError("wide configuration has no groups")
    # V2 checks selected coordinates, availability, result identity and types.
    selection = selection_availability(items, inventories, rows)
    indexed_rows = {row["item_id"]: row for row in rows}
    result = {"selection": selection}
    for scope in ("fresh", "historical_regression"):
        eligible = [item for item in index.values() if item["scope"] == scope]
        result[scope] = (
            _selection_diagnostics(
                eligible, plans, indexed_rows, enforce_groups=enforce_groups, wide=wide
            )
            if eligible
            else None
        )
    return result
