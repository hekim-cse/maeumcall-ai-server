"""Offline verification and paired scoring of frozen bulk lattice responses.

Verifies the committed request protocol, public sequential attempt prefix, and
optionally private evidence by read-only replay. No completion calls, Docker
operations, retokenization, training or service changes occur in this module.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from experiments.as_safety_v2.json_contract import parse_model_json
from experiments.as_safety_v2.semantic_experiment_scoring import (
    MODEL_ROW_FIELDS,
    score_model_result,
)
from experiments.as_safety_v2.semantic_span_scoring import score_case
from scripts import run_as_safety_bulk_lattice_pair as runner
from scripts.as_safety_training_artifact_io import publish_bytes

HEADER_FIELDS = frozenset(
    {
        "scope",
        "model_name",
        "model_sha256",
        "protocol_sha256",
        "runtime_final_attested",
        "complete",
        "attempted_calls",
        "planned_calls",
        "rows",
        "training_executed",
        "sealed_data_used",
        "service_changed",
    }
)
SCOPE = "exposed_bulk_development_model_lattice_pair_only"
# Historical producer contract is protocol-pinned; this audit rejects labels
# that its transport could not produce.
FINISH_REASONS = frozenset({"stop", "length"})
TRANSPORT_CODES = frozenset(
    {
        "redirect",
        "request_too_large",
        "http_status",
        "http_error",
        "network_error",
        "timeout",
        "response_too_large",
        "invalid_response_json",
        "response_fields_invalid",
    }
)
CONTINUABLE_TRANSPORT = frozenset({"http_error", "http_status"})
SCORER_PATHS = (
    "experiments/as_safety_v2/semantic_span_scoring.py",
    "experiments/as_safety_v2/semantic_experiment_scoring.py",
)


def _hex_digest(value):
    return (
        isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)
    )


def _public(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("public result must be a regular non-symlink file")
    raw = path.read_bytes()
    return json.loads(raw), runner.sha(raw)


def _context():
    """Bind the actual model-facing candidate maps to the committed protocol."""
    protocol_sha = runner.protocol_check()
    source = runner._source()
    plan = runner.requests(source)
    protocol = json.loads(runner.PROTOCOL.read_bytes())
    if (
        protocol["request_order"] != [spec for spec, *_ in plan]
        or protocol["planned_calls_per_model"] != len(plan)
        or len(plan) != 72
    ):
        raise ValueError("frozen protocol request scope differs")
    cohort = runner.cohort(source)
    cases = [case for case, _, _ in cohort]
    subset = {case["id"]: group for case, group, _ in cohort}
    allowed = {arm: {} for arm in runner.ARMS}
    specs = []
    for spec, message, lattice, messages, schema in plan:
        cid, arm = spec["case_id"], spec["arm"]
        if cid in allowed[arm] or runner.digest([messages, schema]) != spec["request_sha256"]:
            raise ValueError("frozen request candidate or digest differs")
        allowed[arm][cid] = [(c.clause_index, c.start, c.end) for c in lattice.candidates]
        if spec["candidate_count"] != len(allowed[arm][cid]):
            raise ValueError("frozen request candidate count differs")
        if spec["subset"] != subset[cid] or message != next(
            c["user_message"] for c in cases if c["id"] == cid
        ):
            raise ValueError("frozen request case differs")
        specs.append(spec)
    if (
        len(cases) != 36
        or len(subset) != 36
        or any(set(allowed[a]) != set(subset) for a in runner.ARMS)
    ):
        raise ValueError("frozen complete paired case coverage differs")
    semantic = [row for row in source["semantic"]["rows"] if row["case_id"] in subset]
    if len(semantic) != 24:
        raise ValueError("frozen semantic overlay extent differs")
    return protocol_sha, cases, subset, semantic, allowed, specs


def _verify_public(public, protocol_sha, specs):
    if type(public) is not dict or set(public) != HEADER_FIELDS:
        raise ValueError("public result header fields differ")
    model = public["model_name"]
    if (
        public["scope"] != SCOPE
        or not isinstance(model, str)
        or model not in runner.MODELS
        or public["model_sha256"] != runner.MODELS[model]
        or public["protocol_sha256"] != protocol_sha
        or any(
            public[k] is not False
            for k in ("training_executed", "sealed_data_used", "service_changed")
        )
    ):
        raise ValueError("public result identity or scope differs")
    rows = public["rows"]
    if (
        type(rows) is not list
        or type(public["attempted_calls"]) is not int
        or type(public["planned_calls"]) is not int
        or type(public["runtime_final_attested"]) is not bool
        or type(public["complete"]) is not bool
        or public["attempted_calls"] != len(rows)
        or public["planned_calls"] != len(specs)
        or len(rows) > len(specs)
        or public["complete"] != (public["runtime_final_attested"] and len(rows) == len(specs))
    ):
        raise ValueError("public result attempt or completion count differs")
    for index, (row, spec) in enumerate(zip(rows, specs, strict=False)):
        if (
            type(row) is not dict
            or set(row) != MODEL_ROW_FIELDS
            or any(row[k] != value for k, value in spec.items())
            or not _hex_digest(row["raw_sha256"])
        ):
            raise ValueError("public result row/order/request hash differs")
        transport, finish = row["transport_error"], row["finish_reason"]
        if transport is not None:
            if (
                not isinstance(transport, str)
                or transport not in TRANSPORT_CODES
                or finish != "transport_error"
                or row["error"] != f"transport:{transport}"
                or row["contract_valid"] is not False
            ):
                raise ValueError("public result transport failure differs")
            if transport not in CONTINUABLE_TRANSPORT and index != len(rows) - 1:
                raise ValueError("public result continues beyond fatal transport failure")
        elif not isinstance(finish, str) or finish not in FINISH_REASONS:
            raise ValueError("public result finish reason differs")
        elif finish != "stop":
            if row["error"] != f"finish_reason:{finish}" or row["contract_valid"] is not False:
                raise ValueError("public result finish failure differs")
        elif isinstance(row["error"], str) and row["error"].startswith(
            ("transport:", "finish_reason:")
        ):
            raise ValueError("public result contract failure status differs")
    if public["runtime_final_attested"] and len(rows) < len(specs):
        if not rows or rows[-1]["transport_error"] not in TRANSPORT_CODES - CONTINUABLE_TRANSPORT:
            raise ValueError("public finalized partial must end in fatal transport")
    return model


RAW_KEYS = (
    "attempts",
    "raw_response_available",
    "strict_json_parseable",
    "parseable_event_list",
    "all_event_ids_valid",
    "nonempty_all_event_ids_valid",
    "event_slots_all_ids_valid",
    "responses_with_repeated_ids",
    "repeated_event_id_slots",
    "responses_with_distinct_id_overlaps",
    "distinct_id_overlapping_pairs",
    "responses_with_reversed_candidate_order",
    "reversed_order_pairs",
)


PRESENCE_KEYS = (
    "attempts",
    "reference_bearing_attempts",
    "adopted_reference_anchors_in_attempts",
    "no_reference_attempts",
    "id_valid_list_responses",
    "reference_bearing_id_valid_responses",
    "reference_anchors_with_id_valid_response",
    "no_reference_id_valid_responses",
    "no_reference_id_valid_nonempty_responses",
    "no_reference_id_valid_empty_responses",
    "reference_bearing_responses_with_exact_anchor",
    "reference_bearing_responses_with_semantic_credited_anchor",
    "exact_anchors_present_in_raw_list",
    "semantic_credited_anchors_present_in_raw_list",
)


def _presence_summary(counter):
    return {
        **{key: counter[key] for key in PRESENCE_KEYS},
        "raw_presence_unknown_responses": counter["attempts"] - counter["id_valid_list_responses"],
        "reference_bearing_raw_presence_unknown_responses": counter["reference_bearing_attempts"]
        - counter["reference_bearing_id_valid_responses"],
        "anchor_presence_unknown_count": counter["adopted_reference_anchors_in_attempts"]
        - counter["reference_anchors_with_id_valid_response"],
        "no_reference_raw_presence_unknown_responses": counter["no_reference_attempts"]
        - counter["no_reference_id_valid_responses"],
    }


def _raw_diagnostics(directory, public, allowed, cases, semantic):
    """Read only replay-confirmed evidence; no raw response content is returned.

    Diagnostics deliberately inspect event ID order even if a later contract
    rejects the answer. An ID-valid empty list is counted, while malformed or
    unknown IDs are excluded from geometry denominators. Repeated IDs,
    distinct-ID overlaps and reversed source order have separate, nonexclusive
    counts per response.
    """
    counts = {arm: Counter() for arm in runner.ARMS}
    presence = {
        arm: {key: Counter() for key in ("all_attempts", "accepted_contract", "rejected_contract")}
        for arm in runner.ARMS
    }
    case_map = {case["id"]: case for case in cases}
    overlay = {cid: [row for row in semantic if row["case_id"] == cid] for cid in case_map}
    bodies = {}
    for index, row in enumerate(public["rows"], 1):
        cid, arm = row["case_id"], row["arm"]
        c = counts[arm]
        c["attempts"] += 1
        reference_rows = case_map[cid]["references"]
        num_refs = len(reference_rows)
        presence_targets = (
            presence[arm]["all_attempts"],
            presence[arm]["accepted_contract" if row["contract_valid"] else "rejected_contract"],
        )
        for pc in presence_targets:
            pc["attempts"] += 1
            pc["reference_bearing_attempts"] += bool(num_refs)
            pc["adopted_reference_anchors_in_attempts"] += num_refs
            pc["no_reference_attempts"] += not num_refs
        path = directory / f"{index:03}.json"
        if path.is_symlink() or not path.is_file():
            raise ValueError("private diagnostic evidence file differs")
        raw = path.read_bytes()
        if runner.sha(raw) != row["raw_sha256"]:
            raise ValueError("private diagnostic evidence changed after replay")
        content = json.loads(raw)["raw"]
        if type(content) is not str:
            continue
        c["raw_response_available"] += 1
        bodies[(cid, arm)] = runner.sha(content.encode("utf-8"))
        try:
            value = parse_model_json(content)
        except (ValueError, RecursionError):
            # A protocol-recorded length response can contain JSON that
            # exceeds the host decoder limits. Raw presence is unknown; the
            # already replay-verified rejected response remains intact.
            continue
        c["strict_json_parseable"] += 1
        if not isinstance(value, dict) or type(value.get("events")) is not list:
            continue
        c["parseable_event_list"] += 1
        by_id = {f"P{i:03}": pos for i, pos in enumerate(allowed[arm][cid], 1)}
        events = value["events"]
        if any(
            not isinstance(event, dict)
            or type(event.get("event_id")) is not str
            or event["event_id"] not in by_id
            for event in events
        ):
            continue
        c["all_event_ids_valid"] += 1
        c["nonempty_all_event_ids_valid"] += bool(events)
        ids = [event["event_id"] for event in events]
        c["event_slots_all_ids_valid"] += len(ids)
        # Post-hoc candidate presence only: even a rejected output can contain
        # the correct ID somewhere. No span is repaired or accepted here.
        # Duplicates and several approved aliases for a single anchor do not
        # inflate the maximum matching count.
        unique_ids = tuple(dict.fromkeys(ids))
        scores = score_case(
            case_id=cid,
            references=reference_rows,
            predictions=[by_id[pid] for pid in unique_ids],
            semantic_rows=overlay[cid],
        )
        exact_hits = scores["strict"]["matched_reference_count"]
        semantic_hits = scores["semantic"]["matched_reference_count"]
        for pc in presence_targets:
            pc["id_valid_list_responses"] += 1
            pc["reference_bearing_id_valid_responses"] += bool(num_refs)
            pc["reference_anchors_with_id_valid_response"] += num_refs
            pc["no_reference_id_valid_responses"] += not num_refs
            pc["no_reference_id_valid_nonempty_responses"] += not num_refs and bool(ids)
            pc["no_reference_id_valid_empty_responses"] += not num_refs and not ids
            pc["reference_bearing_responses_with_exact_anchor"] += bool(exact_hits)
            pc["reference_bearing_responses_with_semantic_credited_anchor"] += bool(semantic_hits)
            pc["exact_anchors_present_in_raw_list"] += exact_hits
            pc["semantic_credited_anchors_present_in_raw_list"] += semantic_hits
        repeats = len(ids) - len(unique_ids)
        c["responses_with_repeated_ids"] += bool(repeats)
        c["repeated_event_id_slots"] += repeats
        first, last = {}, {}
        for offset, pid in enumerate(ids):
            first.setdefault(pid, offset)
            last[pid] = offset
        distinct_overlap, reversed_order = set(), set()
        for left, right in combinations(unique_ids, 2):
            a, b = by_id[left], by_id[right]
            if a[0] == b[0] and max(a[1], b[1]) < min(a[2], b[2]):
                distinct_overlap.add(tuple(sorted((left, right))))
            # Reverse source order exists iff a later-position candidate's
            # first appearance precedes an earlier-position candidate's last.
            # This captures repeated-slot inversions without quadratic work
            # in the number of raw slots.
            if (a[0], a[1]) > (b[0], b[1]) and first[left] < last[right]:
                reversed_order.add((left, right))
            elif (b[0], b[1]) > (a[0], a[1]) and first[right] < last[left]:
                reversed_order.add((right, left))
        c["responses_with_distinct_id_overlaps"] += bool(distinct_overlap)
        c["distinct_id_overlapping_pairs"] += len(distinct_overlap)
        c["responses_with_reversed_candidate_order"] += bool(reversed_order)
        c["reversed_order_pairs"] += len(reversed_order)
    by_case = {}
    for row in public["rows"]:
        by_case.setdefault(row["case_id"], {})[row["arm"]] = row
    unchanged = comparable = same = 0
    for cid, pair in by_case.items():
        if (
            set(pair) != set(runner.ARMS)
            or pair["v1"]["request_sha256"] != pair["v2"]["request_sha256"]
        ):
            continue
        unchanged += 1
        a, b = bodies.get((cid, "v1")), bodies.get((cid, "v2"))
        if a is not None and b is not None:
            comparable += 1
            same += a == b
    return {
        "by_arm": {arm: {key: value[key] for key in RAW_KEYS} for arm, value in counts.items()},
        "post_hoc_raw_candidate_presence": {
            "by_arm": {
                arm: {key: _presence_summary(value) for key, value in cohorts.items()}
                for arm, cohorts in presence.items()
            },
            "scope": "raw_candidate_ID_presence_not_accepted_selection_or_occurrence_accuracy",
            "conditional_id_valid_list_denominators": True,
            "malformed_or_missing_raw_list_presence_unknown": True,
            "rejected_raw_outputs_never_promoted_to_accepted_scores": True,
            "no_reference_nonempty_not_verified_false_alarm": True,
        },
        "raw_text_repeat_on_unchanged_requests": {
            "unchanged_attempted_pairs": unchanged,
            "both_raw_content_available_pairs": comparable,
            "identical_raw_content_pairs": same,
            "different_raw_content_pairs": comparable - same,
        },
        "all_id_valid_denominator_includes_empty_event_lists": True,
        "overlap_counts_unique_unordered_distinct_id_pairs": True,
        "reverse_order_counts_unique_ordered_distinct_id_pairs_by_clause_and_start": True,
        "geometry_diagnostics_not_accepted_output_metrics": True,
        "raw_content_hash_comparison_excludes_latency_and_envelope": True,
        "raw_content_or_candidate_ids_published": False,
    }


def build(public_results, *, private_evidence=None):
    """Validate real public bytes supplied by path, with optional private replay.

    A public-only verification establishes protocol and contract consistency,
    not authenticity of private raw responses. Private replay is stronger
    evidence and is never silently claimed when the raw directory is absent.
    """
    paths = tuple(public_results)
    private_evidence = {} if private_evidence is None else dict(private_evidence)
    if (
        not paths
        or len(paths) > len(runner.MODELS)
        or not set(private_evidence) <= set(runner.MODELS)
    ):
        raise ValueError("invalid public result/evidence scope")
    protocol_sha, cases, subsets, semantic, allowed, specs = _context()
    results = {}
    for path in paths:
        public, public_sha = _public(Path(path))
        model = _verify_public(public, protocol_sha, specs)
        if model in results:
            raise ValueError("duplicate public result for model")
        replayed = model in private_evidence
        if replayed:
            private = runner.replay(Path(private_evidence[model]))
            # Canonicalized equality includes row contents and raw file hashes,
            # in addition to exact planned prefix, not merely metric equality.
            if runner.digest(private) != runner.digest(public):
                raise ValueError("private replay and normalized public result differ")
        results[model] = {
            "public_result_sha256": public_sha,
            "private_raw_replay_verified": replayed,
            "public_protocol_contract_verified": True,
            "runtime_final_attested_as_recorded": public["runtime_final_attested"],
            "complete_as_recorded": public["complete"],
            "private_raw_geometry_diagnostic": _raw_diagnostics(
                Path(private_evidence[model]), public, allowed, cases, semantic
            )
            if replayed
            else None,
            "scores": score_model_result(
                model_result=public,
                cases=cases,
                semantic_rows=semantic,
                allowed_coordinates=allowed,
                case_subsets=subsets,
            ),
        }
    if not set(private_evidence) <= set(results):
        raise ValueError("private evidence supplied without a matching public model result")
    return {
        "scope": "offline_exposed_bulk_paired_lattice_coordinate_diagnostic",
        "protocol_sha256": protocol_sha,
        "scoring_source_sha256": {
            name: runner.sha((runner.ROOT / name).read_bytes()) for name in SCORER_PATHS
        },
        "case_count": len(cases),
        "planned_calls_per_model": len(specs),
        "models": dict(sorted(results.items())),
        "public_only_check_does_not_authenticate_raw_model_output": True,
        "private_raw_replay_does_not_authenticate_historical_runtime_independently": True,
        "unattempted_calls_not_synthesized": True,
        "raw_sha_is_evidence_file_digest_not_response_content_hash": True,
        "model_comparison_not_service_accuracy_or_independent_test": True,
        "source_independence_established": False,
        "training_authorized": False,
        "training_executed": False,
        "model_invoked_by_audit": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def _evidence(values):
    result = {}
    for item in values:
        model, sep, path = item.partition("=")
        if not sep or model not in runner.MODELS or model in result or not path.strip():
            raise ValueError("invalid model=private-directory evidence")
        result[model] = Path(path)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-result", type=Path, required=True, action="append")
    parser.add_argument("--evidence", default=[], action="append", help="MODEL=PRIVATE_DIRECTORY")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check and args.output is None:
        parser.error("--check requires --output")
    if args.check and args.output.is_symlink():
        raise ValueError("aggregate must not be symlink")
    result = build(args.public_result, private_evidence=_evidence(args.evidence))
    data = runner.bytes_json(result)
    if args.check:
        if args.output.read_bytes() != data:
            raise ValueError("paired lattice result audit differs")
    elif args.output:
        publish_bytes(args.output, data)
    else:
        print(data.decode("utf-8"), end="")
        return
    print(runner.sha(data))


if __name__ == "__main__":
    main()
