"""Coordinate-native admission for future fixed-anchor candidate scoring.

The v1 candidate scorer is byte-pinned to a completed development run. Its
internal historical label validator requires globally unique quotes, although
coordinate IDs disambiguate repeated text, and tuple equality alone does not
distinguish bool offsets from integers. This v2 boundary validates each actual
gold and retained coordinate before invoking the original pure metrics.

Because v1's public entrypoints combine admission with report orchestration,
v2 has independent entrypoint orchestration around those same pure helpers;
it never monkeypatches an historical module or rewrites historical evidence.
"""

from __future__ import annotations

import hashlib
from collections import Counter

from experiments.as_safety_v2.negation_scope import CUE_KINDS, CUE_RELATIONS, MAX_CUES, combine
from experiments.as_safety_v2.negation_scope_candidate_scoring import (
    _candidate_distributions,
    _check_row_common,
    _counts,
    _coverage_scope,
    _index_scope_rows,
    _inventory_positions,
    _selection_metric,
    _selection_status,
    _source_matches,
)
from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.negation_scope_scoring import (
    _DECISION_STATUSES,
    ITEM_FIELDS,
    SCOPES,
    _classification,
    _contained,
    _edge_key,
    _maximum_overlap,
    _overlaps,
    _paired,
    _span_key,
)
from experiments.as_safety_v2.negation_scope_scoring_v2 import _require_json_native
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import (
    DECISIONS,
    OCCURRENCE_LABELS,
    _identity,
)
from experiments.as_safety_v2.source_lattice import SourceCandidate
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

_GOLD_FIELDS = {"clause_index", "start", "end", "quote", "quote_sha256"}


def _gold_coordinate(span, clauses, *, cue=False):
    fields = _GOLD_FIELDS | ({"kind", "relation"} if cue else set())
    if type(span) is not dict or set(span) != fields:
        raise ValueError("reviewed ID span fields differ")
    coord, quote = _span_key(span), span["quote"]
    if (
        not _source_matches(*coord, quote, clauses)
        or type(span["quote_sha256"]) is not str
        or span["quote_sha256"] != hashlib.sha256(quote.encode("utf-8")).hexdigest()
    ):
        raise ValueError("reviewed ID span coordinate or digest differs")
    if cue and (
        type(span["kind"]) is not str
        or span["kind"] not in CUE_KINDS
        or type(span["relation"]) is not str
        or span["relation"] not in CUE_RELATIONS
        or span["relation"] == "unresolved"
    ):
        raise ValueError("reviewed ID cue labels differ")
    # There is intentionally no whole-clause quote uniqueness check. Exact
    # source position and hash, not textual uniqueness, define the reference.
    return coord


def _index_items(items):
    if type(items) not in (list, tuple):
        raise ValueError("items must contain JSON-native cohort records")
    index, sources, pair_scopes, coordinates = {}, {}, {}, set()
    for row_number, item in enumerate(items):
        if type(item) is not dict or not ITEM_FIELDS <= set(item):
            raise ValueError("missing scope cohort fields or nonnative item")
        _require_json_native(item, f"items[{row_number}]", set())
        iid, case, pair, scope = (item[key] for key in ("id", "case_id", "pair_id", "scope"))
        if any(not _identity(v) for v in (iid, case, pair, scope)) or iid in index:
            raise ValueError("invalid or duplicate scope identity")
        if type(item["occurrence_expected"]) is not str or (
            scope not in SCOPES or item["occurrence_expected"] not in OCCURRENCE_LABELS
        ):
            raise ValueError("invalid scope cohort or occurrence label")
        if pair in pair_scopes and pair_scopes[pair] != scope:
            raise ValueError("scope pair crosses cohorts")
        pair_scopes[pair] = scope
        message, quote, coordinate = item["message"], item["quote"], item["coordinate"]
        if not _identity(message) or type(coordinate) is not list or len(coordinate) != 3:
            raise ValueError("invalid scope source or candidate")
        clauses = split_clauses(message)
        if not _source_matches(*coordinate, quote, clauses):
            raise ValueError("candidate not anchored")
        anchor = tuple(coordinate)
        if (case, anchor) in coordinates:
            raise ValueError("duplicate candidate coordinate")
        coordinates.add((case, anchor))
        source = (message, pair, scope)
        if case in sources and sources[case] != source:
            raise ValueError("source case lineage differs")
        sources[case] = source
        if scope == "fresh":
            if item["product_relation"] not in ("current", "other"):
                raise ValueError("missing reviewed product relation")
            core = _gold_coordinate(item["core_expected"], clauses)
            if not _contained(core, anchor):
                raise ValueError("reviewed core outside fixed candidate")
            cues = item["cues_expected"]
            if type(cues) is not list or len(cues) > MAX_CUES:
                raise ValueError("reviewed ID cue inventory differs")
            seen = set()
            for cue in cues:
                position = _gold_coordinate(cue, clauses, cue=True)
                if position in seen:
                    raise ValueError("duplicate reviewed ID cue coordinate")
                seen.add(position)
        elif any(
            item[key] is not None for key in ("core_expected", "cues_expected", "product_relation")
        ):
            raise ValueError("historical regression cannot enter structural score")
        index[iid] = item
    if not index or not any(item["scope"] == "fresh" for item in index.values()):
        raise ValueError("empty fresh scope cohort")
    return index


def _inventory_index(indexed, inventories):
    if type(inventories) is not dict or set(inventories) != set(indexed):
        raise ValueError("scope inventory item inventory differs")
    result = {}
    for iid, item in indexed.items():
        inventory = inventories[iid]
        if type(inventory) is not ScopeCandidateInventory:
            raise ValueError("scope inventory type differs")
        # Validate both real tuples, not just generated entries and a
        # permissive dataclass equality check on the retained prefix.
        for name in ("core", "cues", "generated_core", "generated_cues"):
            candidates = getattr(inventory, name)
            if type(candidates) is not tuple:
                raise ValueError("scope candidate tuple differs")
            for candidate in candidates:
                if (
                    type(candidate) is not SourceCandidate
                    or any(
                        type(value) is not int
                        for value in (candidate.clause_index, candidate.start, candidate.end)
                    )
                    or any(
                        type(value) is not str
                        for value in (candidate.id, candidate.quote, candidate.quote_sha256)
                    )
                ):
                    raise ValueError("scope candidate native field types differ")
        # Original pure inventory helper verifies role, source hash, exact
        # coordinates/quote hash, uniqueness and retained prefix geometry.
        result[iid] = _inventory_positions(item, inventory)
    return result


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
