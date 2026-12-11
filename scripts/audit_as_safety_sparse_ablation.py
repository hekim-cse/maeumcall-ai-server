"""Offline audit of the frozen sparse-selection 2x2 development experiment.

A public audit verifies the cohort, planned/dynamic requests, dependency chain,
record shapes, candidate geometry, both approval contracts and recomputed
summary. A public digest is only a claimed hash of an unavailable response;
actual model text, timing and tokenization cannot be authenticated from public
coordinates alone. Optional private replay compares every reconstructed public
byte. This module never calls a model, Docker or service route.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.sparse_event_scoring import summarize
from experiments.as_safety_v2.sparse_event_scoring_v2 import summarize as summarize_reviewed
from experiments.as_safety_v2.sparse_event_selection import (
    GATE_DECISIONS,
    SELECTION_DECISIONS,
    build_gate_request,
    build_selection_request,
)
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path, private_bytes
from experiments.as_safety_v2.staged_grouping import group_candidates
from experiments.as_safety_v4.contract import MAX_EVENTS, OCCURRENCES
from scripts import as_safety_sparse_replay_v2 as replay_reviewed
from scripts import run_as_safety_sparse_ablation as runner

HEADER_FIELDS = frozenset(
    {
        "protocol_sha256",
        "model_sha256",
        "runtime_final_attested",
        "complete",
        "attempted_slots",
        "completion_calls",
        "planned_slots",
        "stages",
        "rows",
        "summary",
    }
)
META_FIELDS = frozenset(
    {
        "kind",
        "skip_reason",
        "request_sha256",
        "input_tokens",
        "dependency_sha256",
        "evidence_sha256",
        "finish_reason",
        "transport_error",
        "elapsed_seconds",
        "allowed_groups",
    }
)
SELECT_FIELDS = frozenset(
    {"status", "predictions", "raw_coordinates", "decision", "abstained", "selection_valid"}
)
GATE_FIELDS = frozenset({"status", "decisions"})
PREDICTION_FIELDS = frozenset({"clause_index", "start", "end", "occurrence"})
PARSE_FAILURES = frozenset({"invalid_json", "duplicate_key", "nonfinite_number"})
GATE_FAILURES = PARSE_FAILURES | {"gate_fields_invalid", "gate_decision_invalid"}
SPARSE_FAILURES = PARSE_FAILURES | {
    "selection_fields_invalid",
    "selection_decision_invalid",
    "selection_count_invalid",
    "selection_decision_conflict",
    "event_fields_invalid",
    "candidate_id_invalid",
    "candidate_group_excluded",
    "occurrence_invalid",
    "selection_group_duplicate",
    "selection_order_invalid",
}
# These checks occur only after the array-size check in decode_selection.
# If every raw ID resolves, a reported over-limit array cannot have failed
# first at one of these later checks. Earlier fields/decision errors remain
# possible even for an over-limit array.
POST_COUNT_FAILURES = frozenset(
    {
        "selection_decision_conflict",
        "event_fields_invalid",
        "candidate_id_invalid",
        "candidate_group_excluded",
        "occurrence_invalid",
        "selection_group_duplicate",
        "selection_order_invalid",
    }
)


def _same(left, right):
    # Byte equality rejects reordered keys and conflation of bool with integer.
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _is_sha(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _position(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _coordinate(item, allowed):
    if type(item) is not list or len(item) != 3 or not all(type(v) is int for v in item):
        raise ValueError("public coordinate type differs")
    coord = tuple(item)
    if coord not in allowed:
        raise ValueError("public coordinate outside frozen visible/retained candidates")
    return coord


def _geometry(groups):
    return {_position(candidate): group.id for group in groups for candidate in group.candidates}


def _overlaps_ordered(positions):
    return any(
        (right[0], right[1]) < (left[0], left[2])
        for left, right in zip(positions[:-1], positions[1:], strict=True)
    )


def _bounded_time(value):
    return type(value) in (int, float) and 0 <= value <= runner.MAX_SECONDS and math.isfinite(value)


def _context():
    protocol_sha = runner.check()
    protocol = parse_finite_model_json(runner.PROTOCOL.read_text(encoding="utf-8"))
    plan = list(runner.plan())
    cases, lattices, semantic = runner.previous.inputs()
    case_ids = [case["id"] for case in cases]
    if (
        len(set(case_ids)) != len(case_ids)
        or len(cases) != 36
        or len(plan) != 180
        or protocol["planned_slots"] != 180
        or protocol["max_completion_calls"] != 180
        or len(protocol["plan"]) != 180
        or set(lattices) != set(case_ids)
    ):
        raise ValueError("frozen sparse cohort/plan differs")
    observed = set()
    for index, (spec, message, lattice) in enumerate(plan):
        case_id, stage = spec["case_id"], spec["stage"]
        case_index, offset = divmod(index, 5)
        expected_stage = "gate" if offset == 0 else runner.ARMS[(case_index + offset - 1) % 4]
        groups = group_candidates(lattice)
        if (
            case_id != case_ids[case_index]
            or stage != expected_stage
            or message != cases[case_index]["user_message"]
            or lattice != lattices[case_id]
            or spec["candidate_count"] != len(lattice.candidates)
            or spec["group_count"] != len(groups)
            or len(_geometry(groups)) != len(lattice.candidates)
        ):
            raise ValueError("frozen request/group/candidate order differs")
        observed.add((case_id, stage))
        if stage.startswith("filtered_"):
            request_sha, dependency = None, "same-case gate"
        else:
            if stage == "gate":
                messages, schema = build_gate_request(message, lattice)
            elif stage in runner.ARMS:
                messages, schema = build_selection_request(
                    message, lattice, capped=stage.endswith("_capped")
                )
            else:
                raise ValueError("unexpected frozen stage")
            request_sha, dependency = runner.base.digest([messages, schema]), None
        if not _same(
            protocol["plan"][index],
            {**spec, "request_sha256": request_sha, "dependency": dependency},
        ):
            raise ValueError("frozen planned request digest or dependency differs")
    expected = {(cid, stage) for cid in case_ids for stage in ("gate", *runner.ARMS)}
    if observed != expected:
        raise ValueError("frozen stage coverage differs")
    return protocol_sha, plan, cases, lattices, semantic


def _request_metadata(spec, message, lattice, groups, gate):
    """Derive from the same frozen builders, independently of runner.request_for."""
    stage = spec["stage"]
    if stage == "gate":
        messages, schema = build_gate_request(message, lattice)
        return runner.base.digest([messages, schema]), None, None, None
    allowed = None
    dependency = None
    if stage.startswith("filtered_"):
        if gate is None or gate["case_id"] != spec["case_id"]:
            raise ValueError("filtered slot lacks same-case gate")
        dependency = gate["evidence_sha256"]
        if gate["status"] != "ok":
            return None, [], dependency, "gate_error"
        allowed = [group.id for group in groups if gate["decisions"][group.id] != "ordinary"]
        if not allowed:
            return None, [], dependency, "all_groups_ordinary"
    messages, schema = build_selection_request(
        message, lattice, allowed_groups=allowed, capped=stage.endswith("_capped")
    )
    return runner.base.digest([messages, schema]), allowed, dependency, None


def _verify_skip(row, skip, gate, dependency):
    record = {"kind": "skip", "dependency_sha256": dependency, "reason": skip}
    if (
        row["kind"] != "skip"
        or row["skip_reason"] != skip
        or row["input_tokens"] is not None
        or row["finish_reason"] is not None
        or row["transport_error"] is not None
        or not _same(row["elapsed_seconds"], 0.0)
        or row["evidence_sha256"] != runner.base.sha(private_bytes(record))
    ):
        raise ValueError("public skip record differs")
    expected = {
        "status": "ok" if skip == "all_groups_ordinary" else "gate:" + gate["status"],
        "predictions": [],
        "raw_coordinates": [],
        "decision": "no_event" if skip == "all_groups_ordinary" else None,
        "abstained": False if skip == "all_groups_ordinary" else None,
        "selection_valid": skip == "all_groups_ordinary",
    }
    # Object construction order is not relevant here; scalar types are.
    if not _same({k: row[k] for k in expected}, expected):
        raise ValueError("public skipped selection decision differs")


def _verify_completion(row):
    """Return transport/length status or None for a fully received completion."""
    if (
        row["kind"] != "call"
        or row["skip_reason"] is not None
        or type(row["input_tokens"]) is not int
        or not 0 < row["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
    ):
        raise ValueError("public completion/preflight differs")
    transport, finish = row["transport_error"], row["finish_reason"]
    if type(finish) is not str:
        raise ValueError("public finish reason type differs")
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in runner.previous.TRANSPORT_CODES
            or finish != "transport_error"
            # This reviewed audit certifies only completed results with no
            # fatal transport at ANY slot. The historical runner's final-slot
            # exception remains pinned but is not a valid reviewed completion.
            or transport not in runner.previous.CONTINUABLE_TRANSPORT
        ):
            raise ValueError("public transport or stop policy differs")
        expected = "transport:" + transport
    elif finish == "length":
        expected = "finish_reason:length"
    elif finish == "stop":
        return None
    else:
        raise ValueError("public completion finish differs")
    if row["status"] != expected:
        raise ValueError("public completion failure status differs")
    return expected


def _verify_gate(row, groups, completion_error):
    decisions = row["decisions"]
    if completion_error is not None or row["status"] != "ok":
        if not _same(decisions, {}) or (
            completion_error is None and row["status"] not in GATE_FAILURES
        ):
            raise ValueError("public gate failure/decision differs")
        return
    # decode_gate always canonicalizes keys by geometry group order.
    ids = [group.id for group in groups]
    if (
        type(decisions) is not dict
        or list(decisions) != ids
        or any(type(v) is not str or v not in GATE_DECISIONS for v in decisions.values())
    ):
        raise ValueError("public gate choices differ from frozen groups")


def _verify_selection(row, groups, allowed_groups, completion_error):
    all_coords = _geometry(groups)
    eligible_groups = set(allowed_groups) if allowed_groups is not None else {g.id for g in groups}
    eligible = {coord: gid for coord, gid in all_coords.items() if gid in eligible_groups}
    maximum = (
        min(MAX_EVENTS, len(eligible_groups))
        if row["stage"].endswith("_capped")
        else len(eligible_groups)
    )
    status, selection_valid = row["status"], row["selection_valid"]
    decision, abstained = row["decision"], row["abstained"]
    if type(selection_valid) is not bool or (abstained is not None and type(abstained) is not bool):
        raise ValueError("public selection/abstention type differs")
    if type(row["raw_coordinates"]) is not list or type(row["predictions"]) is not list:
        raise ValueError("public coordinate list differs")
    raw = [_coordinate(coord, all_coords) for coord in row["raw_coordinates"]]
    approved = []
    for item in row["predictions"]:
        if (
            type(item) is not dict
            or set(item) != PREDICTION_FIELDS
            or type(item["occurrence"]) is not str
            or item["occurrence"] not in OCCURRENCES
        ):
            raise ValueError("public prediction fields differ")
        approved.append(_coordinate([item[k] for k in ("clause_index", "start", "end")], eligible))

    if completion_error is not None:
        if raw or approved or decision is not None or abstained is not None or selection_valid:
            raise ValueError("public incomplete completion contains decoded outputs")
        return

    if selection_valid:
        if (
            type(decision) is not str
            or decision not in SELECTION_DECISIONS
            or bool(raw) != (decision == "select")
            or not set(raw) <= set(eligible)
            or len(raw) > maximum
            or len({eligible[c] for c in raw}) != len(raw)
            or raw != sorted(raw)
        ):
            raise ValueError(
                "public sparse-valid decision violates candidate/group/count/order contract"
            )
        # A sparse-valid reply necessarily resolved every ID and occurrence.
        # Historical approval only adds the common 3-event and overlap limits.
        expected = (
            "events_invalid"
            if len(raw) > MAX_EVENTS
            else ("event_order_invalid" if _overlaps_ordered(raw) else "ok")
        )
        if status != expected:
            raise ValueError("public common approval status differs from sparse-valid geometry")
        if expected == "ok":
            if approved != raw or abstained is not (decision == "abstain"):
                raise ValueError("public approved coordinates/abstention differ")
        elif approved or abstained is not None:
            raise ValueError("public rejected completion contains approved decision")
        return

    if approved or decision is not None or abstained is not None or status not in SPARSE_FAILURES:
        raise ValueError("public sparse failure contains approved outputs or unknown status")
    if raw and status in PARSE_FAILURES | {"candidate_id_invalid"}:
        raise ValueError("public parse/invalid candidate failure contains raw geometry")
    # If raw is nonempty, all listed IDs were resolved, enabling partial
    # contradiction detection. If raw is absent, a later invalid ID may hide
    # a preceding duplicate/order/count/excluded-group error; do not invent a
    # predicate on unavailable raw text or certify the first actual error.
    if raw and (
        (status == "selection_count_invalid" and len(raw) <= maximum)
        or (len(raw) > maximum and status in POST_COUNT_FAILURES)
        or (status == "candidate_group_excluded" and set(raw) <= set(eligible))
        or (status == "selection_group_duplicate" and len({all_coords[c] for c in raw}) == len(raw))
        or (status == "selection_order_invalid" and raw == sorted(raw))
    ):
        raise ValueError("public sparse failure contradicts available raw geometry")


def _verify_stage(row, spec, message, lattice, gate):
    groups = group_candidates(lattice)
    gate_stage = spec["stage"] == "gate"
    fields = set(spec) | META_FIELDS | (GATE_FIELDS if gate_stage else SELECT_FIELDS)
    if (
        type(row) is not dict
        or set(row) != fields
        or not _same({k: row[k] for k in spec}, spec)
        or not _is_sha(row["evidence_sha256"])
        or not _bounded_time(row["elapsed_seconds"])
        or type(row["status"]) is not str
    ):
        raise ValueError("public stage fields, identity, digest or latency differs")
    request_sha, allowed, dependency, skip = _request_metadata(spec, message, lattice, groups, gate)
    if (
        row["request_sha256"] != request_sha
        or not _same(row["allowed_groups"], allowed)
        or row["dependency_sha256"] != dependency
    ):
        raise ValueError("public request digest, retained groups or gate dependency differs")
    if skip:
        _verify_skip(row, skip, gate, dependency)
        return
    completion_error = _verify_completion(row)
    if gate_stage:
        _verify_gate(row, groups, completion_error)
    else:
        _verify_selection(row, groups, allowed, completion_error)


def _verify_public(public, protocol_sha, plan, cases, lattices, semantic):
    if (
        type(public) is not dict
        or set(public) != HEADER_FIELDS
        or public["protocol_sha256"] != protocol_sha
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["runtime_final_attested"] is not True
        or public["complete"] is not True
        or any(
            type(public[k]) is not int or public[k] != 180
            for k in ("attempted_slots", "planned_slots")
        )
        or type(public["completion_calls"]) is not int
        or not 108 <= public["completion_calls"] <= 180
    ):
        raise ValueError("public result identity/completion differs")
    stages = public["stages"]
    if type(stages) is not list or len(stages) != len(plan):
        raise ValueError("public stage coverage differs")
    gate = None
    for row, (spec, message, lattice) in zip(stages, plan, strict=True):
        _verify_stage(row, spec, message, lattice, gate)
        if spec["stage"] == "gate":
            gate = row
    if not replay_reviewed.is_complete(
        stages, public["runtime_final_attested"], public["planned_slots"]
    ):
        raise ValueError("reviewed completion policy differs")
    calls = sum(row["kind"] == "call" for row in stages)
    skips = len(stages) - calls
    if public["completion_calls"] != calls:
        raise ValueError("public physical completion/skip count differs")
    rows = runner.compose(stages)
    if len(rows) != 144 or not _same(rows, public["rows"]):
        raise ValueError("public logical arm composition differs")
    scoring_kwargs = {
        "allowed_coordinates": {
            cid: [_position(c) for c in lat.candidates] for cid, lat in lattices.items()
        },
        "group_coordinates": {
            cid: {
                group.id: [_position(c) for c in group.candidates]
                for group in group_candidates(lat)
            }
            for cid, lat in lattices.items()
        },
    }
    recomputed = summarize(cases, semantic, rows, **scoring_kwargs)
    if not _same(recomputed, public["summary"]):
        raise ValueError("public recomputed summary differs")
    reviewed = summarize_reviewed(cases, semantic, rows, **scoring_kwargs)
    if not _same(recomputed, reviewed):
        raise ValueError("reviewed summary differs from the frozen historical result")
    return {
        "case_count": len(cases),
        "reference_count": sum(len(case["references"]) for case in cases),
        "stage_count": len(stages),
        "logical_row_count": len(rows),
        "completion_calls": calls,
        "skipped_slots": skips,
        "skip_reasons": dict(
            sorted(Counter(row["skip_reason"] for row in stages if row["kind"] == "skip").items())
        ),
        "status_counts_by_stage": {
            stage: dict(
                sorted(Counter(row["status"] for row in stages if row["stage"] == stage).items())
            )
            for stage in ("gate", *runner.ARMS)
        },
        "request_contrast_counts": _request_contrasts(stages, cases),
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "reviewed_summary_reproduced": True,
        "public_raw_diagnostics_scope": "reported ID-resolved coordinates and decisions, not authenticated model text; optional private replay checks reconstructed bytes",
    }


def _request_contrasts(stages, cases):
    """Distinguish a changed selection request from identical repeated calls.

    A cap of three cannot change the declared schema when at most three
    eligible groups remain. Filtering cannot change the candidate request
    when it retains every group. A skipped downstream has no request to
    compare. These are request identities, not semantic effect estimates.
    """
    by_key = {(row["case_id"], row["stage"]): row for row in stages}
    contrasts = {}
    for left, right in (
        ("flat_uncapped", "flat_capped"),
        ("filtered_uncapped", "filtered_capped"),
        ("flat_uncapped", "filtered_uncapped"),
        ("flat_capped", "filtered_capped"),
    ):
        counts = dict.fromkeys(
            ("both_called", "one_or_both_skipped", "identical_requests", "distinct_requests"), 0
        )
        for case in cases:
            lhs, rhs = (by_key[(case["id"], arm)] for arm in (left, right))
            if lhs["kind"] != "call" or rhs["kind"] != "call":
                counts["one_or_both_skipped"] += 1
                continue
            counts["both_called"] += 1
            same = lhs["request_sha256"] == rhs["request_sha256"]
            counts["identical_requests" if same else "distinct_requests"] += 1
        contrasts[f"{left}->{right}"] = counts
    return contrasts


def audit(result_path: Path, *, private_dir: Path | None = None):
    result_path = Path(result_path)
    if result_path.is_symlink() or not result_path.is_file():
        raise ValueError("public result must be a regular non-symlink file")
    raw = result_path.read_bytes()
    public = parse_finite_model_json(raw.decode("utf-8"))
    if raw != runner.base.bytes_json(public):
        raise ValueError("public result serialization differs")
    context = _context()
    findings = _verify_public(public, *context)
    if private_dir is not None:
        guard_result_path(private_dir, result_path)
        replay = runner.replay(Path(private_dir))
        if raw != runner.base.bytes_json(replay):
            raise ValueError("private replay and public result bytes differ")
        reviewed_replay = replay_reviewed.replay(Path(private_dir))
        if raw != runner.base.bytes_json(reviewed_replay):
            raise ValueError("reviewed private replay and frozen public result bytes differ")
    return {
        "protocol_sha256": context[0],
        "public_result_sha256": runner.base.sha(raw),
        "private_replay_verified": private_dir is not None,
        "reviewed_private_replay_verified": private_dir is not None,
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
