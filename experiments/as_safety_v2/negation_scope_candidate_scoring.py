"""Source-derived candidate coverage and coordinate-ID selection diagnostics.

Coverage is not a model prediction. Unreviewed generated coordinates are not
labeled false positives. New selection metrics score the exposed NG development
cohort only; historical occurrence-only coordinates retain a separate denominator.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict

from experiments.as_safety_v2.negation_scope import (
    CUE_KINDS,
    CUE_RELATIONS,
    MAX_CUES,
    combine,
)
from experiments.as_safety_v2.negation_scope_candidates import MODES, ScopeCandidateInventory
from experiments.as_safety_v2.negation_scope_scoring import (
    _COMMON_STATUSES,
    _DECISION_STATUSES,
    _classification,
    _contained,
    _edge_key,
    _maximum_overlap,
    _overlaps,
    _paired,
    _prf,
    _span_key,
    _validate_items,
)
from experiments.as_safety_v2.negation_scope_scoring_v2 import _require_json_native
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import DECISIONS, MAX_SECONDS
from experiments.as_safety_v2.source_lattice import SourceCandidate
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

_COVERAGE = ("available", "truncated", "not_generated")
_SELECTION = (
    "selected_exact",
    "available_but_not_chosen",
    "available_invalid",
    "available_abstained",
    "truncated",
    "not_generated",
)
_ROLES = ("core", "cues")
_SPAN_FIELDS = {"clause_index", "start", "end", "quote"}
_ID_SCOPE_STATUSES = _COMMON_STATUSES | {
    "scope_ids_fields_invalid",
    "scope_core_id_invalid",
    "scope_cues_invalid",
    "scope_cue_fields_invalid",
    "scope_cue_id_invalid",
    "scope_cue_kind_invalid",
    "scope_cue_relation_invalid",
    "scope_cue_duplicate",
    "scope_abstain_inconsistent",
}


def _index_items(items):
    if type(items) not in (list, tuple):
        raise ValueError("items must contain JSON-native cohort records")
    for i, item in enumerate(items):
        if type(item) is not dict:
            raise ValueError("item must be a JSON-native object")
        _require_json_native(item, f"items[{i}]", set())
    return _validate_items(items)


def _coord(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _source_matches(ci, start, end, quote, clauses):
    return (
        all(type(v) is int for v in (ci, start, end))
        and 1 <= ci <= len(clauses)
        and 0 <= start < end <= len(clauses[ci - 1])
        and type(quote) is str
        and bool(quote.strip())
        and quote == quote.strip()
        and clauses[ci - 1][start:end] == quote
    )


def _inventory_positions(item, inventory):
    if type(inventory) is not ScopeCandidateInventory:
        raise ValueError("scope inventory type differs")
    message, anchor = item["message"], tuple(item["coordinate"])
    if (
        inventory.source_sha256 != hashlib.sha256(message.encode("utf-8")).hexdigest()
        or type(inventory.coordinate) is not tuple
        or any(type(value) is not int for value in inventory.coordinate)
        or inventory.coordinate != anchor
        or inventory.mode not in MODES
    ):
        raise ValueError("scope inventory source or fixed anchor differs")
    clauses = split_clauses(message)
    result = {}
    for role, prefix in (("core", "E"), ("cues", "C")):
        retained = getattr(inventory, role)
        generated = getattr(inventory, f"generated_{role}")
        if (
            type(retained) is not tuple
            or type(generated) is not tuple
            or retained != generated[: len(retained)]
        ):
            raise ValueError("scope inventory retained prefix differs")
        seen = set()
        for index, candidate in enumerate(generated, 1):
            if (
                type(candidate) is not SourceCandidate
                or candidate.id != f"{prefix}{index:03}"
                or not _source_matches(*_coord(candidate), candidate.quote, clauses)
                or candidate.quote_sha256
                != hashlib.sha256(candidate.quote.encode("utf-8")).hexdigest()
                or _coord(candidate) in seen
                or (role == "core" and not _contained(_coord(candidate), anchor))
            ):
                raise ValueError("scope candidate identity, coordinate or quote differs")
            seen.add(_coord(candidate))
        result[role] = {
            "generated": seen,
            "retained": {_coord(candidate) for candidate in retained},
        }
    return result


def _inventory_index(indexed, inventories):
    if type(inventories) is not dict or set(inventories) != set(indexed):
        raise ValueError("scope inventory item inventory differs")
    return {iid: _inventory_positions(item, inventories[iid]) for iid, item in indexed.items()}


def _refs(item, role):
    return [item["core_expected"]] if role == "core" else item["cues_expected"]


def _status(coord, positions):
    if coord in positions["retained"]:
        return "available"
    if coord in positions["generated"]:
        return "truncated"
    return "not_generated"


def _reference_report(ref, positions):
    coord = _span_key(ref)
    return {
        "reference": ref,
        "status": _status(coord, positions),
        **{
            f"{stage}_{geometry}": any(check(coord, p) for p in positions[stage])
            for stage in ("generated", "retained")
            for geometry, check in (("overlap", _overlaps), ("containing", _contained))
        },
    }


def _coverage_metric(reports):
    counts = Counter(r["status"] for r in reports)
    n = len(reports)
    return {
        "reference_count": n,
        "status_counts": {key: counts[key] for key in _COVERAGE},
        "generated_recall": _ratio(counts["available"] + counts["truncated"], n),
        "retained_recall": _ratio(counts["available"], n),
        **{
            f"{stage}_{geometry}_recall": _ratio(sum(r[f"{stage}_{geometry}"] for r in reports), n)
            for stage in ("generated", "retained")
            for geometry in ("overlap", "containing")
        },
    }


def _unique_cue_metric(reports, *, require_all):
    # Same source coordinate can label multiple target relationships. Retained
    # sets may differ per anchor; report both any and all target availability.
    grouped = defaultdict(list)
    for key, report in reports:
        grouped[key].append(report)
    aggregate = all if require_all else any
    merged = []
    for reports_for_coord in grouped.values():
        generated = aggregate(r["status"] != "not_generated" for r in reports_for_coord)
        visible = aggregate(r["status"] == "available" for r in reports_for_coord)
        merged.append(
            {
                "status": "available" if visible else "truncated" if generated else "not_generated",
                **{
                    k: aggregate(r[k] for r in reports_for_coord)
                    for k in (
                        "generated_overlap",
                        "retained_overlap",
                        "generated_containing",
                        "retained_containing",
                    )
                },
            }
        )
    return _coverage_metric(merged)


def _distribution(values):
    values = list(values)
    stats = _latencies(values)
    return {
        "count": len(values),
        "total": sum(values),
        "min": min(values) if values else None,
        "mean": sum(values) / len(values) if values else None,
        "p50": stats["p50_seconds"],
        "p95": stats["p95_seconds"],
        "max": max(values) if values else None,
    }


def _counts(positions):
    return {
        role: {
            "generated": len(positions[role]["generated"]),
            "retained": len(positions[role]["retained"]),
            "truncated": len(positions[role]["generated"] - positions[role]["retained"]),
        }
        for role in _ROLES
    }


def _candidate_distributions(items, positions):
    counts = [_counts(positions[i["id"]]) for i in items]
    unique = {role: {stage: set() for stage in ("generated", "retained")} for role in _ROLES}
    for item in items:
        for role in _ROLES:
            for stage in ("generated", "retained"):
                unique[role][stage].update(
                    (item["case_id"], coord) for coord in positions[item["id"]][role][stage]
                )
    return {
        "per_event_request": {
            role: {
                stage: _distribution(count[role][stage] for count in counts)
                for stage in ("generated", "retained", "truncated")
            }
            for role in _ROLES
        },
        "unique_source_coordinates": {
            role: {
                "generated": len(unique[role]["generated"]),
                "retained": len(unique[role]["retained"]),
                "truncated_in_all_requests": len(
                    unique[role]["generated"] - unique[role]["retained"]
                ),
            }
            for role in _ROLES
        },
    }


def _all_required(items, per_item, group_key):
    grouped = defaultdict(list)
    for item in items:
        row = per_item[item["id"]]
        grouped[item[group_key]].extend([row["core"], *row["cues"]])
    counts = {
        stage: [
            group
            for group, references in grouped.items()
            if all(
                r["status"] == "available" or (stage == "generated" and r["status"] == "truncated")
                for r in references
            )
        ]
        for stage in ("generated", "retained")
    }
    return {
        "group_count": len(grouped),
        **{
            f"{stage}_all_required": _ratio(len(ids), len(grouped)) for stage, ids in counts.items()
        },
        **{f"{stage}_all_required_ids": ids for stage, ids in counts.items()},
    }


def _coverage_scope(items, positions):
    core, cues, unique, per_item = [], [], [], {}
    by_kind, by_relation = defaultdict(list), defaultdict(list)
    no_cue, overspan_anchor = [], []
    for item in items:
        iid, p = item["id"], positions[item["id"]]
        e = _reference_report(item["core_expected"], p["core"])
        c = [_reference_report(ref, p["cues"]) for ref in item["cues_expected"]]
        core.append(e)
        cues.extend(c)
        for report in c:
            ref = report["reference"]
            by_kind[ref["kind"]].append(report)
            by_relation[ref["relation"]].append(report)
            unique.append(((item["case_id"], _span_key(ref)), report))
        counts = _counts(p)
        anchor = tuple(item["coordinate"])
        if not c:
            no_cue.append(iid)
        if anchor != _span_key(item["core_expected"]) and anchor in p["core"]["retained"]:
            overspan_anchor.append(iid)
        per_item[iid] = {
            "case_id": item["case_id"],
            "pair_id": item["pair_id"],
            "core": e,
            "cues": c,
            "candidate_counts": counts,
        }
    return {
        "item_count": len(items),
        "source_case_count": len({i["case_id"] for i in items}),
        "pair_count": len({i["pair_id"] for i in items}),
        "core": _coverage_metric(core),
        "cue_instances": _coverage_metric(cues),
        "cue_unique_source_any": _unique_cue_metric(unique, require_all=False),
        "cue_unique_source_all": _unique_cue_metric(unique, require_all=True),
        "cue_by_kind": {kind: _coverage_metric(by_kind[kind]) for kind in CUE_KINDS},
        "cue_by_relation": {
            relation: _coverage_metric(by_relation[relation])
            for relation in ("applies_to_event", "other_event")
        },
        "all_required": {
            label: _all_required(items, per_item, group)
            for label, group in (("event", "id"), ("source_case", "case_id"), ("pair", "pair_id"))
        },
        "candidate_counts": _candidate_distributions(items, positions),
        "no_cue_controls": {
            "item_ids": no_cue,
            "retained_cues_counts": _distribution(
                per_item[iid]["candidate_counts"]["cues"]["retained"] for iid in no_cue
            ),
            "empty_retained_cues_count": sum(
                not per_item[iid]["candidate_counts"]["cues"]["retained"] for iid in no_cue
            ),
        },
        "full_anchor_overspan_retained_ids": overspan_anchor,
        "per_item": per_item,
    }


def summarize_coverage(items, inventories_by_mode):
    """Measure generation and truncation without invoking a model."""
    indexed = _index_items(items)
    if (
        type(inventories_by_mode) is not dict
        or not inventories_by_mode
        or any(type(mode) is not str or not mode.strip() for mode in inventories_by_mode)
    ):
        raise ValueError("scope coverage configurations differ")
    fresh = [i for i in indexed.values() if i["scope"] == "fresh"]
    regression = [i for i in indexed.values() if i["scope"] == "historical_regression"]
    modes = {}
    for mode, inventories in inventories_by_mode.items():
        positions = _inventory_index(indexed, inventories)
        modes[mode] = {
            "fresh": _coverage_scope(fresh, positions),
            "historical_regression": {
                "item_count": len(regression),
                "source_case_count": len({i["case_id"] for i in regression}),
                "structural_coverage": None,
                "candidate_counts": _candidate_distributions(regression, positions),
                "per_item": {i["id"]: _counts(positions[i["id"]]) for i in regression},
            }
            if regression
            else None,
        }
    return {
        "modes": modes,
        "scope_note": (
            "Exposed developer-reviewed fixed anchors; no model selection or service recall. "
            "Cue instances may share one source coordinate across targets. Unique-source any/all "
            "counts distinguish availability for any/all corresponding target requests. No-cue "
            "candidate counts measure burden, not false-positive predictions. Historical regression "
            "has no reviewed structural truth and is reported only for candidate count."
        ),
    }


def _check_selected_span(span, item, role, positions=None):
    fields = _SPAN_FIELDS | ({"kind", "relation"} if role == "cues" else set())
    if type(span) is not dict or set(span) != fields:
        raise ValueError("ID scope selected span fields differ")
    coord = _span_key(span)
    if (
        not _source_matches(*coord, span["quote"], split_clauses(item["message"]))
        or (role == "core" and not _contained(coord, tuple(item["coordinate"])))
        or (positions is not None and coord not in positions[role]["retained"])
    ):
        raise ValueError("ID scope selected span not a visible anchored coordinate")
    if role == "cues" and (
        type(span["kind"]) is not str
        or span["kind"] not in CUE_KINDS
        or type(span["relation"]) is not str
        or span["relation"] not in CUE_RELATIONS
    ):
        raise ValueError("ID scope cue labels differ")


def _check_row_common(row, index, statuses):
    if type(row) is not dict:
        raise ValueError("scope result row must be a native JSON object")
    _require_json_native(row, "row", set())
    if not {"item_id", "status", "elapsed_seconds"} <= set(row):
        raise ValueError("ID scope result missing fields")
    iid, status, elapsed = row["item_id"], row["status"], row["elapsed_seconds"]
    if type(iid) is not str or iid not in index:
        raise ValueError("ID scope result item differs")
    if type(status) is not str or status not in statuses:
        raise ValueError("ID scope result status differs")
    if (
        type(elapsed) not in (int, float)
        or not 0 <= elapsed <= MAX_SECONDS
        or not math.isfinite(elapsed)
    ):
        raise ValueError("ID scope elapsed differs")
    return iid


def _index_scope_rows(index, rows, positions=None):
    result = {}
    for row in rows:
        iid = _check_row_common(row, index, _ID_SCOPE_STATUSES)
        if iid in result or not {"core", "cues"} <= set(row) or row.get("decision") is not None:
            raise ValueError("duplicate or malformed ID scope result")
        core, cues = row["core"], row["cues"]
        if (
            type(cues) is not list
            or len(cues) > MAX_CUES
            or (row["status"] != "ok" and (core is not None or cues))
            or (core is None and cues)
        ):
            raise ValueError("ID scope failure/abstention contains evidence")
        if core is not None:
            for role, spans in (("core", [core]), ("cues", cues)):
                seen = set()
                for span in spans:
                    _check_selected_span(
                        span, index[iid], role, positions[iid] if positions else None
                    )
                    coord = _span_key(span)
                    if coord in seen:
                        raise ValueError("ID scope duplicate selected coordinate")
                    seen.add(coord)
        result[iid] = row
    if set(result) != set(index):
        raise ValueError("incomplete ID scope result")
    return result


def _selection_status(ref, role, row, positions, *, typed=False):
    coord = _span_key(ref)
    coverage = _status(coord, positions[role])
    if coverage != "available":
        return coverage
    if row["status"] != "ok":
        return "available_invalid"
    if row["core"] is None:
        return "available_abstained"
    predicted = [row["core"]] if role == "core" else row["cues"]
    key = _edge_key if typed else _span_key
    return (
        "selected_exact" if key(ref) in {key(p) for p in predicted} else "available_but_not_chosen"
    )


def _selection_metric(statuses, predicted, overlap=None):
    counts = Counter(statuses)
    total = len(statuses)
    retained = total - counts["not_generated"] - counts["truncated"]
    result = {
        "status_counts": {key: counts[key] for key in _SELECTION},
        "retained_reference_count": retained,
        "unconditional_exact": _prf(counts["selected_exact"], predicted, total),
        "covered_exact_recall": _ratio(counts["selected_exact"], retained),
    }
    if overlap is not None:
        result["unconditional_overlap"] = _prf(overlap, predicted, total)
    return result


def selection_availability(items, inventories, normalized_scope_rows):
    """Separate absent/truncated truth from ID selection and typed-label error."""
    index = _index_items(items)
    positions = _inventory_index(index, inventories)
    rows = _index_scope_rows(index, normalized_scope_rows, positions)
    fresh = [item for item in index.values() if item["scope"] == "fresh"]
    regression = [item for item in index.values() if item["scope"] == "historical_regression"]
    e, c, edge, per_item = [], [], [], {}
    totals = Counter()
    for item in fresh:
        iid, p = item["id"], positions[item["id"]]
        row = rows[iid]
        gold_core, gold_cues = item["core_expected"], item["cues_expected"]
        predicted_core, predicted_cues = row["core"], row["cues"]
        es = _selection_status(gold_core, "core", row, p)
        cs = [_selection_status(ref, "cues", row, p) for ref in gold_cues]
        links = [_selection_status(ref, "cues", row, p, typed=True) for ref in gold_cues]
        e.append(es)
        c.extend(cs)
        edge.extend(links)
        totals["core_predicted"] += int(predicted_core is not None)
        totals["cue_predicted"] += len(predicted_cues)
        if predicted_core is not None:
            totals["core_overlap"] += _overlaps(_span_key(gold_core), _span_key(predicted_core))
        totals["cue_overlap"] += _maximum_overlap(
            {_span_key(ref) for ref in gold_cues}, {_span_key(cue) for cue in predicted_cues}
        )
        wrong_labels = sum(
            s == "selected_exact" and t != "selected_exact" for s, t in zip(cs, links, strict=True)
        )
        totals["cue_selected_wrong_label"] += wrong_labels
        eligible = row["status"] == "ok" and predicted_core is not None
        full = (
            eligible
            and es == "selected_exact"
            and {_edge_key(ref) for ref in gold_cues} == {_edge_key(ref) for ref in predicted_cues}
        )
        if not gold_cues:
            totals["no_cue_reference"] += 1
            totals["no_cue_correct"] += int(eligible and not predicted_cues)
        totals["full_correct"] += int(full)
        per_item[iid] = {
            "core_status": es,
            "cue_statuses": cs,
            "typed_edge_statuses": links,
            "cue_selected_wrong_label_count": wrong_labels,
            "full_structure_exact": full,
            "row_status": row["status"],
            "abstained": row["status"] == "ok" and predicted_core is None,
        }
    return {
        "fresh": {
            "item_count": len(fresh),
            "source_case_count": len({i["case_id"] for i in fresh}),
            "core": _selection_metric(e, totals["core_predicted"], totals["core_overlap"]),
            "cue_instances": _selection_metric(c, totals["cue_predicted"], totals["cue_overlap"]),
            "typed_edges": _selection_metric(edge, totals["cue_predicted"]),
            "cue_selected_wrong_label_count": totals["cue_selected_wrong_label"],
            "full_structure_exact_accuracy": _ratio(totals["full_correct"], len(fresh)),
            "no_cue_accuracy": _ratio(totals["no_cue_correct"], totals["no_cue_reference"]),
            "invalid_rate": _ratio(sum(rows[i["id"]]["status"] != "ok" for i in fresh), len(fresh)),
            "abstain_rate": _ratio(sum(per_item[i["id"]]["abstained"] for i in fresh), len(fresh)),
            "per_item": per_item,
        },
        "historical_regression": {
            "item_count": len(regression),
            "structural_selection": None,
            "status_counts": dict(
                sorted(Counter(rows[i["id"]]["status"] for i in regression).items())
            ),
        }
        if regression
        else None,
        "scope_note": (
            "Covered recall divides exact selections by all retained gold references, including "
            "invalid and abstained attempts. Typed edges require exact cue coordinate, kind and "
            "relation to the fixed anchor; a selected span with wrong labels remains an edge miss. "
            "Repeated quotes are valid at different source coordinates. Historical regression has "
            "occurrence truth only."
        ),
    }


def summarize_id_occurrence(items, baseline_rows, scope_rows):
    """Compare prior scalar rows with an independent ID-scope composition."""
    index = _index_items(items)
    scope = _index_scope_rows(index, scope_rows)
    baseline = {}
    for row in baseline_rows:
        iid = _check_row_common(row, index, _DECISION_STATUSES)
        if (
            iid in baseline
            or row.get("arm") != "baseline"
            or "decision" not in row
            or (
                row["status"] == "ok"
                and (
                    type(row["decision"]) is not str
                    or row["decision"] not in DECISIONS["occurrence"]
                )
            )
            or (row["status"] != "ok" and row["decision"] is not None)
        ):
            raise ValueError("invalid prior baseline row or duplicate")
        baseline[iid] = row
    if set(baseline) != set(index):
        raise ValueError("incomplete prior baseline")
    summaries = {}
    for cohort_scope in ("fresh", "historical_regression"):
        eligible = [item for item in index.values() if item["scope"] == cohort_scope]
        if not eligible:
            summaries[cohort_scope] = None
            continue
        ids = [item["id"] for item in eligible]
        before = {iid: baseline[iid] for iid in ids}
        after = {
            iid: {
                **combine(baseline[iid], scope[iid]),
                "elapsed_seconds": baseline[iid]["elapsed_seconds"] + scope[iid]["elapsed_seconds"],
            }
            for iid in ids
        }
        result = _classification(eligible, after)
        result["latency"]["valid_responses"] = _latencies(
            r["elapsed_seconds"]
            for iid, r in after.items()
            if baseline[iid]["status"] == scope[iid]["status"] == "ok"
        )
        summaries[cohort_scope] = {
            "item_count": len(eligible),
            "source_case_count": len({item["case_id"] for item in eligible}),
            "baseline": _classification(eligible, before),
            "scope_combined": result,
            "scope_attempt": {
                "latency": {
                    "all_attempts": _latencies(scope[iid]["elapsed_seconds"] for iid in ids),
                    "valid_responses": _latencies(
                        scope[iid]["elapsed_seconds"] for iid in ids if scope[iid]["status"] == "ok"
                    ),
                },
                "status_counts": dict(sorted(Counter(scope[iid]["status"] for iid in ids).items())),
            },
            "paired": _paired(eligible, before, after),
        }
    return {
        **summaries,
        "scope_note": (
            "Historical baseline decisions and latencies reused from the already exposed experiment. "
            "Composition with separately executed ID-scope calls is not a concurrent rerun. "
            "Observed-state misses are conditional on supplied anchors, not service risk recall. "
            "Validate visible membership with selection_availability before reporting."
        ),
        "latency_scope": "Per-row logical sum of independent old and new attempts; not service E2E.",
    }
