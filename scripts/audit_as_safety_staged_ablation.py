"""Offline audit of the frozen 180-call staged A/S development experiment.

Checks public geometry, stage contracts, logical composition and computed
metrics. Optional private replay checks the underlying raw evidence; public
metadata alone cannot establish the model's original responses or actual
tokenization. This module never runs a model, Docker or service route.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from statistics import median

from experiments.as_safety_v2.json_contract import parse_model_json
from experiments.as_safety_v2.semantic_span_scoring import score_case
from experiments.as_safety_v2.staged_event_ablation import GATE_DECISIONS
from experiments.as_safety_v2.staged_grouping import group_candidates
from experiments.as_safety_v2.staged_scoring import summarize
from experiments.as_safety_v2.staged_scoring_v2 import summarize as summarize_review_v2
from experiments.as_safety_v4.contract import MAX_EVENTS, OCCURRENCES
from scripts import run_as_safety_staged_ablation as runner

HEADER_FIELDS = frozenset(
    {
        "protocol_sha256",
        "model_sha256",
        "complete",
        "attempted_calls",
        "planned_calls",
        "runtime_final_attested",
        "preflight",
        "stages",
        "logical_rows",
        "summary",
    }
)
STAGE_FIELDS = frozenset(
    {
        "predictions",
        "raw_coordinates",
        "gate_decision",
        "abstained",
        "group_choices",
        "status",
        "elapsed_seconds",
        "raw_sha256",
        "finish_reason",
        "transport_error",
    }
)
PREDICTION_FIELDS = frozenset({"clause_index", "start", "end", "occurrence"})
PARSE_FAILURES = frozenset({"invalid_json", "duplicate_key", "nonfinite_number"})
FLAT_FAILURES = frozenset(
    {
        "fields_invalid",
        "events_invalid",
        "overflow_invalid",
        "event_fields_invalid",
        "occurrence_invalid",
        "candidate_id_invalid",
        "event_id_duplicate",
        "event_order_invalid",
    }
)
GROUP_MAP_FAILURES = frozenset({"group_fields_invalid", "group_selection_invalid"})
CANONICAL_GROUP_FAILURES = frozenset({"events_invalid", "overflow_invalid", "event_order_invalid"})


def _same(left, right):
    # Preserve exact key order and number/boolean types in the published JSON.
    # A plain Python equality test would silently equate True with 1.
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _digest(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _position(raw, allowed):
    if type(raw) is not list or len(raw) != 3 or not all(type(n) is int for n in raw):
        raise ValueError("public raw coordinate type differs")
    coord = tuple(raw)
    if coord not in allowed:
        raise ValueError("public coordinate outside frozen visible candidates")
    return coord


def _candidate_position(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _violates_event_order(positions):
    return any(
        (right[0], right[1]) < (left[0], left[2])
        for left, right in zip(positions[:-1], positions[1:], strict=True)
    )


def _context():
    protocol_sha = runner.check()
    protocol = parse_model_json(runner.PROTOCOL.read_text(encoding="utf-8"))
    planned = list(runner.requests())
    cases, lattices, semantic = runner.inputs()
    specs = [spec for spec, *_ in planned]
    scope = {(case["id"], stage) for case in cases for stage in runner.STAGES}
    if (
        not _same(protocol["request_order"], specs)
        or protocol["planned_calls"] != len(planned)
        or len(planned) != 180
        or len(cases) != 36
        or len(scope) != 180
        or {(s["case_id"], s["stage"]) for s in specs} != scope
        or set(lattices) != {case["id"] for case in cases}
    ):
        raise ValueError("frozen stage cohort/order differs")
    for spec, _, lattice, messages, schema in planned:
        if (
            spec["request_sha256"] != runner.base.digest([messages, schema])
            or spec["candidate_count"] != len(lattice.candidates)
            or spec["group_count"] != len(group_candidates(lattice))
            or lattice != lattices[spec["case_id"]]
        ):
            raise ValueError("frozen request/group/candidate identity differs")
    return protocol_sha, planned, cases, lattices, semantic


def _verify_preflight(preflight, planned):
    if type(preflight) is not list or len(preflight) != len(planned):
        raise ValueError("public preflight coverage differs")
    for item, (spec, *_) in zip(preflight, planned, strict=True):
        if (
            type(item) is not dict
            or not _same({k: v for k, v in item.items() if k != "input_tokens"}, spec)
            or type(item.get("input_tokens")) is not int
            or not 0 < item["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
        ):
            raise ValueError("public preflight row identity or token limit differs")


def _verify_stage(row, spec, lattice, *, last):
    if (
        type(row) is not dict
        or set(row) != set(spec) | STAGE_FIELDS
        or not _same({k: row[k] for k in spec}, spec)
        or not _digest(row["raw_sha256"])
        or type(row["elapsed_seconds"]) not in (int, float)
        # Defensive validity bound, not a request timeout. A local stage has
        # a 180s configured timeout; one day allows stalls without overflow.
        or not 0 <= row["elapsed_seconds"] <= 86_400
        or not math.isfinite(row["elapsed_seconds"])
    ):
        raise ValueError("public stage row fields, request or latency differs")
    stage = spec["stage"]
    status = row["status"]
    transport, finish = row["transport_error"], row["finish_reason"]
    if type(status) is not str or type(finish) is not str:
        raise ValueError("public stage status/finish type differs")
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in runner.TRANSPORT_CODES
            or finish != "transport_error"
            or status != "transport:" + transport
            or (transport not in runner.CONTINUABLE_TRANSPORT and not last)
        ):
            raise ValueError("public transport failure or stop policy differs")
    elif finish not in {"stop", "length"} or (
        finish == "length" and status != "finish_reason:length"
    ):
        raise ValueError("public completion finish differs")

    groups = row["group_choices"]
    predictions = row["predictions"]
    raw_coords = row["raw_coordinates"]
    gate, abstained = row["gate_decision"], row["abstained"]
    if any(type(seq) is not list for seq in (groups, predictions, raw_coords)):
        raise ValueError("public stage coordinate/choice sequence differs")
    if abstained is not None and type(abstained) is not bool:
        raise ValueError("public abstention type differs")
    allowed = {_candidate_position(candidate) for candidate in lattice.candidates}
    raw = [_position(coord, allowed) for coord in raw_coords]
    approved = []
    for prediction in predictions:
        if (
            type(prediction) is not dict
            or set(prediction) != PREDICTION_FIELDS
            or type(prediction["occurrence"]) is not str
            or prediction["occurrence"] not in OCCURRENCES
        ):
            raise ValueError("public prediction fields differ")
        approved.append(
            _position([prediction[key] for key in ("clause_index", "start", "end")], allowed)
        )
    if status != "ok" and (approved or gate is not None or abstained is not None):
        raise ValueError("public failed stage contains approved decision")
    if transport is not None or finish == "length":
        if groups or raw:
            raise ValueError("public incomplete completion contains decoded geometry")
        return

    if stage == "gate":
        if approved or raw or groups:
            raise ValueError("public gate contains selection geometry")
        if status == "ok":
            if (
                type(gate) is not str
                or gate not in GATE_DECISIONS
                or abstained is not (gate == "abstain")
            ):
                raise ValueError("public gate decision differs")
        elif status not in PARSE_FAILURES | {"gate_decision_invalid"}:
            raise ValueError("public gate failure code differs")
        return

    if gate is not None:
        raise ValueError("public selection stage contains gate decision")
    if stage in {"flat", "grouped_multi"}:
        if groups or abstained is not None:
            raise ValueError("public flat stage contains group/abstention decision")
        if status not in PARSE_FAILURES | FLAT_FAILURES | {"ok"}:
            raise ValueError("public flat status differs")
        if status in PARSE_FAILURES and raw:
            raise ValueError("public flat parse failure contains raw geometry")
        if status == "candidate_id_invalid" and raw:
            raise ValueError("public invalid candidate ID contains raw geometry")
        # An empty raw-coordinate diagnostic can mean some ID was invalid
        # later in the list; then validation may still have failed on an
        # earlier overlap or duplicate. A nonempty diagnostic is stronger.
        if raw and (
            (status == "event_id_duplicate" and len(set(raw)) == len(raw))
            or (status == "event_order_invalid" and not _violates_event_order(raw))
            or (status == "events_invalid" and len(raw) <= MAX_EVENTS)
        ):
            raise ValueError("public flat failure disagrees with raw geometry")
        expected_approved = raw
    else:
        if status not in PARSE_FAILURES | GROUP_MAP_FAILURES | CANONICAL_GROUP_FAILURES | {"ok"}:
            raise ValueError("public grouped stage status differs")
        proposed_groups = group_candidates(lattice)
        if len(raw) > len(proposed_groups):
            raise ValueError("public grouped raw count exceeds group count")
        if status in PARSE_FAILURES | {"group_fields_invalid"} and raw:
            raise ValueError("public grouped parse/field failure contains raw geometry")
        if status in PARSE_FAILURES | GROUP_MAP_FAILURES:
            if groups:
                raise ValueError("public incomplete group map contains choices")
        else:
            choices = (
                {"selected", "implicit_none"}
                if stage == "grouped_single"
                else {
                    "selected",
                    "no_event",
                    "abstain",
                }
            )
            if (
                len(groups) != len(proposed_groups)
                or any(type(value) is not str or value not in choices for value in groups)
                or groups.count("selected") != len(raw)
            ):
                raise ValueError("public group choices or selection count differs")
            selected_groups = [
                group
                for group, choice in zip(proposed_groups, groups, strict=True)
                if choice == "selected"
            ]
            for coordinate, group in zip(raw, selected_groups, strict=True):
                if coordinate not in {_candidate_position(c) for c in group.candidates}:
                    raise ValueError("public selected coordinate belongs to another group")
        if status == "ok":
            expected_abstain = ("abstain" in groups) if stage == "explicit" else None
            if abstained is not expected_abstain:
                raise ValueError("public group abstention differs")
        expected_approved = sorted(raw)
        if (
            (status == "events_invalid" and len(raw) <= MAX_EVENTS)
            or (status == "overflow_invalid" and len(raw) > MAX_EVENTS)
            or (
                status == "event_order_invalid"
                and (len(raw) > MAX_EVENTS or not _violates_event_order(expected_approved))
            )
        ):
            raise ValueError("public group failure disagrees with raw geometry")

    if status == "ok":
        if (
            approved != expected_approved
            or len(approved) > MAX_EVENTS
            or _violates_event_order(approved)
        ):
            raise ValueError("public approved coordinates violate selection contract")


def _stage_latencies(rows):
    elapsed = sorted(row["elapsed_seconds"] for row in rows)
    rank = (len(elapsed) - 1) * 0.95
    lo, hi = math.floor(rank), math.ceil(rank)
    return {
        "attempts": len(elapsed),
        "p50_seconds": median(elapsed),
        "p95_seconds": elapsed[lo] + (rank - lo) * (elapsed[hi] - elapsed[lo]),
    }


def _standalone_diagnostics(rows, cases, semantic):
    """Post hoc selection/geometry counts before gate composition or approval.

    This measures coordinates from decoded ID-valid lists, which may be
    rejected by the full output contract. Empty raw coordinates may indicate
    no selection OR an unparsable completion, and are never a proxy for a
    deliberate abstention. Semantic sufficiency uses only adopted alternatives.
    """
    by_case = {case["id"]: case for case in cases}
    overlays = defaultdict(list)
    for row in semantic:
        overlays[row["case_id"]].append(row)

    diagnostics = {}
    for stage in runner.STAGES:
        selected_rows = [row for row in rows if row["stage"] == stage]
        summary = {
            "attempt_count": len(selected_rows),
            "status_counts": dict(sorted(Counter(row["status"] for row in selected_rows).items())),
            "http_latency_all_attempts": _stage_latencies(selected_rows),
        }
        if stage == "gate":
            # Gate does not select source coordinates, so raw counts are N/A.
            summary["raw_selection_diagnostics"] = None
            diagnostics[stage] = summary
            continue

        counts = Counter()
        group_choices = Counter()
        for row in selected_rows:
            case = by_case[row["case_id"]]
            raw = [tuple(coordinate) for coordinate in row["raw_coordinates"]]
            unique = set(raw)
            overlaps = sum(
                a[0] == b[0] and max(a[1], b[1]) < min(a[2], b[2])
                for a, b in combinations(sorted(unique), 2)
            )
            scores = score_case(
                case_id=row["case_id"],
                references=case["references"],
                predictions=raw,
                semantic_rows=overlays[row["case_id"]],
            )
            exact_hits = scores["strict"]["matched_reference_count"]
            semantic_hits = scores["semantic"]["matched_reference_count"]
            counts["visible_candidate_count_total"] += row["candidate_count"]
            counts["candidate_group_count_total"] += row["group_count"]
            counts["raw_selected_coordinate_count"] += len(raw)
            counts["raw_nonempty_cases"] += bool(raw)
            counts["raw_repeated_coordinate_cases"] += len(raw) != len(unique)
            counts["raw_repeated_coordinate_count"] += len(raw) - len(unique)
            counts["raw_overlap_cases"] += bool(overlaps)
            counts["raw_distinct_overlap_pairs"] += overlaps
            counts["reference_count"] += len(case["references"])
            counts["raw_exact_reference_hits"] += exact_hits
            counts["raw_reviewed_semantic_reference_hits"] += semantic_hits
            if row["status"] != "ok":
                counts["raw_exact_hits_in_rejected_outputs"] += exact_hits
                counts["raw_reviewed_semantic_hits_in_rejected_outputs"] += semantic_hits
            if not case["references"]:
                counts["no_reference_cases"] += 1
                counts["no_reference_raw_nonempty_cases"] += bool(raw)
            if row["group_choices"]:
                counts["decoded_group_map_cases"] += 1
                group_choices.update(row["group_choices"])
        # Explicitly retain zero-count fields, including rejected matches and
        # absent group maps; group choices are N/A outside grouped-map stages.
        keys = (
            "visible_candidate_count_total",
            "candidate_group_count_total",
            "raw_selected_coordinate_count",
            "raw_nonempty_cases",
            "raw_repeated_coordinate_cases",
            "raw_repeated_coordinate_count",
            "raw_overlap_cases",
            "raw_distinct_overlap_pairs",
            "reference_count",
            "raw_exact_reference_hits",
            "raw_reviewed_semantic_reference_hits",
            "raw_exact_hits_in_rejected_outputs",
            "raw_reviewed_semantic_hits_in_rejected_outputs",
            "no_reference_cases",
            "no_reference_raw_nonempty_cases",
        )
        summary["raw_selection_diagnostics"] = {key: counts[key] for key in keys}
        summary["decoded_group_maps"] = (
            {
                "case_count": counts["decoded_group_map_cases"],
                "choices_including_rejected_outputs": {
                    choice: group_choices[choice]
                    for choice in ("selected", "implicit_none", "no_event", "abstain")
                },
            }
            if stage in {"grouped_single", "explicit"}
            else None
        )
        diagnostics[stage] = summary

    gate_rows = [row for row in rows if row["stage"] == "gate"]
    strata = {}
    for occurrence in ("observed", "uncertain", "nonoccurring", "none"):
        stratum = []
        for row in gate_rows:
            references = by_case[row["case_id"]]["references"]
            if (occurrence == "none" and not references) or any(
                reference["occurrence_status"] == occurrence for reference in references
            ):
                stratum.append(row)
        decisions = Counter(row["gate_decision"] for row in stratum)
        strata[occurrence] = {
            "case_count": len(stratum),
            **{decision: decisions[decision] for decision in GATE_DECISIONS},
            "unavailable": decisions[None],
        }
    return {
        "scope": "post_hoc_raw_stage_diagnostics_not_approved_model_scores",
        "raw_scope": (
            "ID-valid decoded coordinates may be rejected; empty raw geometry can be"
            " missing/unparseable, not deliberate abstention; overlap is not semantic duplication"
        ),
        "gate_strata_scope": "case can contribute to each occurrence state it contains; none means no adopted reference",
        "by_stage": diagnostics,
        "gate_by_reference_occurrence": strata,
    }


def _verify_public(public, protocol_sha, planned, cases, lattices, semantic):
    if (
        type(public) is not dict
        or set(public) != HEADER_FIELDS
        or public["protocol_sha256"] != protocol_sha
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["complete"] is not True
        or public["runtime_final_attested"] is not True
        or any(
            type(public[k]) is not int or public[k] != 180
            for k in ("attempted_calls", "planned_calls")
        )
    ):
        raise ValueError("public result identity/completion differs")
    _verify_preflight(public["preflight"], planned)
    rows = public["stages"]
    if type(rows) is not list or len(rows) != len(planned):
        raise ValueError("public stage coverage differs")
    for index, (row, (spec, _, lattice, *_)) in enumerate(zip(rows, planned, strict=True), 1):
        _verify_stage(row, spec, lattice, last=index == len(planned))
    logical = runner.compose(rows)
    if not _same(logical, public["logical_rows"]):
        raise ValueError("public logical arm composition differs")
    allowed = {
        cid: [_candidate_position(candidate) for candidate in lattice.candidates]
        for cid, lattice in lattices.items()
    }
    recomputed = summarize(cases, semantic, logical, allowed_coordinates=allowed)
    if not _same(recomputed, public["summary"]):
        raise ValueError("public recomputed summary differs")
    # Retain the byte-pinned historic aggregate. The reviewed, versioned
    # supplement adds only stricter metadata, stable empty counts and an
    # explicit downstream-only abstention denominator.
    supplement = summarize_review_v2(cases, semantic, logical, allowed_coordinates=allowed)

    def preserve_original(original, revised):
        if isinstance(original, dict):
            return isinstance(revised, dict) and all(
                k in revised and preserve_original(v, revised[k]) for k, v in original.items()
            )
        if isinstance(original, list):
            return (
                isinstance(revised, list)
                and len(original) == len(revised)
                and all(preserve_original(x, y) for x, y in zip(original, revised, strict=True))
            )
        return type(original) is type(revised) and original == revised

    if not preserve_original(recomputed, supplement):
        raise ValueError("review supplemental scorer changed historic metrics")
    return {
        "case_count": len(cases),
        "reference_count": recomputed["reference_count"],
        "stage_count": len(rows),
        "logical_row_count": len(logical),
        "status_counts_by_stage": {
            stage: dict(
                sorted(Counter(row["status"] for row in rows if row["stage"] == stage).items())
            )
            for stage in runner.STAGES
        },
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "standalone_stage_diagnostics": _standalone_diagnostics(rows, cases, semantic),
        "supplemental_review_metrics": {
            "summary_sha256": runner.base.sha(runner.base.bytes_json(supplement)),
            "explicit_group_response_case_abstain_rate": supplement["arms"]["gated_explicit"][
                "abstention"
            ]["explicit_group_response_case_abstain_rate"],
            "empty_common_valid_counts": {
                pair: {
                    side: {
                        "strict_reference_count": counts["strict"]["reference_count"],
                        "semantic_prediction_count": counts["semantic"]["prediction_count"],
                    }
                    for side, counts in result["common_valid_metrics"].items()
                }
                for pair, result in supplement["paired"].items()
                if result["common_valid_case_count"] == 0
            },
        },
    }


def audit(result_path: Path, *, private_dir: Path | None = None):
    result_path = Path(result_path)
    if result_path.is_symlink() or not result_path.is_file():
        raise ValueError("public result must be a regular non-symlink file")
    raw = result_path.read_bytes()
    public = parse_model_json(raw.decode("utf-8"))
    if raw != runner.base.bytes_json(public):
        raise ValueError("public result serialization differs")
    context = _context()
    findings = _verify_public(public, *context)
    if private_dir is not None:
        replayed = runner.replay(Path(private_dir))
        if raw != runner.base.bytes_json(replayed):
            raise ValueError("private replay and public result bytes differ")
    return {
        "protocol_sha256": context[0],
        "public_result_sha256": runner.base.sha(raw),
        "private_replay_verified": private_dir is not None,
        **findings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-result", "--result", type=Path, required=True)
    parser.add_argument("--private-dir", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            audit(args.public_result, private_dir=args.private_dir), indent=2, allow_nan=False
        )
    )


if __name__ == "__main__":
    main()
