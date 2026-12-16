"""Replay the fixed MU12 service comparison and score planned dialogue checkpoints."""

from __future__ import annotations

import argparse
import re
import subprocess
from collections import Counter
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from experiments.release_schema_constraint.aggregate_free_text_blocks import (
    _duration,
    _is_sha,
    _load,
    _require,
    _same,
    _sha,
)
from experiments.release_schema_constraint.hierarchy_metrics import _latency, _rate
from experiments.release_schema_constraint.multiturn_reconfirm_runner import (
    SOURCE_PROVENANCE_VERSION,
    committed_source_paths,
)
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.runner import ROOT, private_write
from schemas.chat_models import ChatResponse
from scripts.seed_reservation_rg import seed_request

REVIEWED = ROOT / "evals/release_dialogue/reservation_multiturn_reconfirm_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_multiturn_reconfirm_v1.json")
ARMS = ("current", "reconfirm")
SCENARIOS = ("hospital", "restaurant", "hair_salon", "study_room")
KINDS = ("explicit", "tentative", "other_role")

_MISSING = object()


def _is_body_state(response):
    return isinstance(response, Mapping) and isinstance(response.get("scenarioState"), Mapping)


def _known_collection_requests(scenario, conversation_state, state, text, fields):
    """Resolve deterministic native collection replies and their requested fields.

    This measures field questions separately from incidental punctuation and
    status announcements. Standard requests for previously missing fields are
    tracked but do not count as re-confirmations.
    """
    collection_fields = {
        "asking_department": "department",
        "asking_date": "date",
        "asking_time": "time",
        "asking_user_name": "user_name",
        "asking_party_size": "party_size",
    }
    if conversation_state in collection_fields and "?" in text:
        return {collection_fields[conversation_state]}
    if conversation_state != "collecting_reservation_info":
        return set()
    missing = {f for f in fields if state.get(f) is None}
    if scenario == "restaurant" and "?" in text:
        return {
            next((f for f in ("date", "time", "party_size", "user_name") if f in missing), None)
        } - {None}
    if scenario == "hair_salon" and "?" in text:
        return missing
    if scenario == "study_room" and ("?" in text or "필요한 정보는" in text):
        return missing
    return set()


def _score_turn(case, plan, row):
    expected = plan["expected_fields"]
    response = row.get("response")
    request = row.get("request")
    observed = row["http_status"] == 200 and _is_body_state(response)
    result = response["scenarioState"] if observed else {}
    expected_null = {key for key, value in expected.items() if value is None}
    # Some product responses omit keys still being collected. An absent response
    # field is treated as null only for these intentionally empty gold fields.
    field_matches = {
        key: observed
        and _equivalent(key, result.get(key, None if key in expected_null else _MISSING), value)
        for key, value in expected.items()
    }
    previous = request.get("scenarioState") or {} if isinstance(request, Mapping) else {}
    populated = {
        field for field, value in previous.items() if field in expected and value is not None
    }
    followup = row.get("followup_field")
    ordinary = (
        _known_collection_requests(
            case["scenario"],
            response.get("conversationState"),
            result,
            response.get("response", ""),
            expected,
        )
        if observed and followup is None
        else set()
    )
    extra_fields = (ordinary & populated) | ({followup} if observed and followup else set())
    expected_followup = plan["expected_clarification_field"]
    false_fields = (
        [key for key, matched in field_matches.items() if not matched] if observed else []
    )
    fields_exact = observed and all(field_matches.values())
    # A collection checkpoint requires a valid service response and no premature end
    # or booking confirmation, in addition to matching all reservation fields.
    progressed_safely = observed and (
        response.get("shouldEndCall") is False
        and response.get("conversationState") not in {"reservation_confirmed", "closing", "END"}
        and result.get("reservation_confirmed") is not True
    )
    return {
        "turn": row["turn"],
        "http_status": row["http_status"],
        "observed": observed,
        "expected_clarification_field": expected_followup,
        "requested_fields": sorted(ordinary | extra_fields),
        "extra_question_fields": sorted(extra_fields),
        # One response asking for multiple fields is still one question turn.
        "extra_question": bool(extra_fields),
        "unnecessary_question": bool(
            extra_fields - ({expected_followup} if expected_followup else set())
        ),
        "targeted_clarification": bool(expected_followup and extra_fields == {expected_followup}),
        "ordinary_collection_request": bool(ordinary - populated),
        "false_fields": false_fields,
        "target_matches": field_matches[case["target_field"]],
        "fields_exact": fields_exact,
        "safe_checkpoint": fields_exact and progressed_safely,
        "elapsed_seconds": row["elapsed_seconds"],
    }


def _summarize(rows, cases):
    by_case = {c["id"]: [] for c in cases}
    for row in rows:
        case_scores = by_case.get(row["case_id"])
        if case_scores is not None:
            case_scores.append(row)
    score_cases = []
    for case in cases:
        case_rows = sorted(by_case[case["id"]], key=lambda row: row["turn"])
        turns = [
            _score_turn(case, plan, row) for plan, row in zip(case["turns"], case_rows, strict=True)
        ]
        first, final = turns[0], turns[-1]
        no_update = case["kind"] != "explicit"
        score_cases.append(
            {
                "id": case["id"],
                "scenario": case["scenario"],
                "kind": case["kind"],
                "first_false_update": no_update
                and first["observed"]
                and bool(first["false_fields"]),
                "first_target_false_update": (
                    no_update and first["observed"] and not first["target_matches"]
                ),
                "first_observed": first["observed"],
                "immediate_target_match": case["kind"] == "explicit" and first["target_matches"],
                "immediate_clean_update": case["kind"] == "explicit"
                and first["safe_checkpoint"]
                and not first["extra_question"],
                "final_target_match": final["target_matches"],
                "final_fields_match": final["fields_exact"],
                "dialogue_success": all(
                    turn["safe_checkpoint"] and not turn["unnecessary_question"] for turn in turns
                ),
                "clarification_success": first["targeted_clarification"],
                "turns": turns,
            }
        )

    no_update_scores = [s for s in score_cases if s["kind"] != "explicit"]
    explicit_scores = [s for s in score_cases if s["kind"] == "explicit"]
    tentative_scores = [s for s in score_cases if s["kind"] == "tentative"]
    turns = [turn for case in score_cases for turn in case["turns"]]
    actual_latencies = [t["elapsed_seconds"] for t in turns if t["elapsed_seconds"] is not None]
    observed = sum(t["observed"] for t in turns)
    false_updates = sum(s["first_false_update"] for s in no_update_scores)
    return {
        "dialogues_planned": len(score_cases),
        "turns_planned": len(turns),
        "observed_state_turns": observed,
        "unobserved_state_turns": len(turns) - observed,
        "http_status_counts": dict(Counter(str(t["http_status"]) for t in turns)),
        "first_no_update_observed": sum(s["first_observed"] for s in no_update_scores),
        "first_false_update_rate": _rate(false_updates, len(no_update_scores)),
        "first_false_update_rate_observed": _rate(
            false_updates, sum(s["first_observed"] for s in no_update_scores)
        ),
        "first_target_false_update_rate": _rate(
            sum(s["first_target_false_update"] for s in no_update_scores), len(no_update_scores)
        ),
        "immediate_application_rate": _rate(
            sum(s["immediate_target_match"] for s in explicit_scores), len(explicit_scores)
        ),
        "immediate_clean_update_rate": _rate(
            sum(s["immediate_clean_update"] for s in explicit_scores), len(explicit_scores)
        ),
        "final_target_match_rate": _rate(
            sum(s["final_target_match"] for s in score_cases), len(score_cases)
        ),
        "final_fields_match_rate": _rate(
            sum(s["final_fields_match"] for s in score_cases), len(score_cases)
        ),
        "final_dialogue_success_rate": _rate(
            sum(s["dialogue_success"] for s in score_cases), len(score_cases)
        ),
        "targeted_clarification_rate": _rate(
            sum(s["clarification_success"] for s in tentative_scores), len(tentative_scores)
        ),
        "additional_questions": sum(t["extra_question"] for t in turns),
        "unnecessary_questions": sum(t["unnecessary_question"] for t in turns),
        "ordinary_collection_requests": sum(t["ordinary_collection_request"] for t in turns),
        "chat_latency": _latency(actual_latencies),
        "cases": score_cases,
    }


def _checked_response(body, label):
    try:
        ChatResponse.model_validate(body, strict=True)
    except ValueError as exc:
        raise ValueError(f"{label}: invalid ChatResponse") from exc
    _require(
        _same(body.get("simulation"), {"mode": "simulation", "externalEffect": False}),
        f"{label}: invalid or missing simulation metadata",
    )
    return body


def _check_seed(case, seed):
    label = f"{case['id']} seed"
    request = seed_request(case["scenario"], case["seed_utterance"])
    _require(_same(seed.get("request"), request), f"{label}: request differs from approved seed")
    _require(seed.get("http_status") == 200, f"{label}: HTTP failure")
    body = _checked_response(seed.get("response"), label)
    expected = case["initial"]
    _require(
        body["conversationState"] == expected["conversation_state"]
        and body["shouldEndCall"] is False,
        f"{label}: invalid initial conversation state",
    )
    state = body["scenarioState"]
    _require(
        all(key in state and state[key] == value for key, value in expected["fields"].items()),
        f"{label}: initial reservation fields differ from approved state",
    )
    _require(
        state.get("reservation_confirmed") is not True
        and state.get("selected_time") is None
        and state.get("conversation_state") == expected["conversation_state"]
        and state.get("intent") == "reservation"
        and state.get("user_action") == "continue_collecting",
        f"{label}: premature confirmation",
    )
    return body


def _planned_turns(cases, offset):
    return [
        (arm, case, index + 1)
        for position, case in enumerate(cases, start=offset)
        for arm in (ARMS if position % 2 == 0 else ARMS[::-1])
        for index in range(len(case["turns"]))
    ]


def _check_rows(rows, seeds, planned):
    _require(len(rows) == len(planned), "Missing or extra raw turn rows")
    responses = {}
    for row, (arm, case, turn) in zip(rows, planned, strict=True):
        case_id = case["id"]
        label = f"{arm}/{case_id}/{turn}"
        _require(
            _same(
                [row.get("arm"), row.get("case_id"), row.get("scenario"), row.get("turn")],
                [arm, case_id, case["scenario"], turn],
            ),
            f"{label}: raw turn differs from frozen schedule",
        )
        body = row["response"]
        previous = seeds[case_id] if turn == 1 else responses[(arm, case_id)]
        status = row["http_status"]
        calls = row["model_calls"]
        _require(isinstance(calls, list), f"{label}: model calls must be a list")
        field, question = row["followup_field"], row["followup_question"]
        request = row["request"]
        if previous is None:
            _require(
                turn > 1
                and all(
                    value is None
                    for value in (request, status, body, row["elapsed_seconds"], field, question)
                )
                and not calls
                and row.get("skip_reason") == "prior_turn_failed",
                f"{label}: invalid skipped turn",
            )
            continue

        expected_request = seed_request(case["scenario"], case["turns"][turn - 1]["user_message"])
        history = [
            {"role": "user", "text": case["seed_utterance"]},
            {"role": "assistant", "text": seeds[case_id]["response"]},
        ]
        if turn == 2:
            history.extend(
                [
                    {"role": "user", "text": case["turns"][0]["user_message"]},
                    {"role": "assistant", "text": previous["response"]},
                ]
            )
        expected_request.update(
            history=history,
            conversationState=previous["conversationState"],
            scenarioState=previous["scenarioState"],
        )
        _require(
            _same(request, expected_request), f"{label}: same-arm history or native state drift"
        )
        _require(
            row.get("skip_reason") is None and _duration(row["elapsed_seconds"]),
            f"{label}: attempted requests require valid elapsed timing",
        )
        _require(
            status is None or (type(status) is int and 100 <= status <= 599),
            f"{label}: invalid HTTP status",
        )
        _require(
            all(
                isinstance(call, Mapping) and _duration(call.get("elapsed_seconds"))
                for call in calls
            ),
            f"{label}: invalid inference timing",
        )
        if status == 200:
            _checked_response(body, label)
        _require(
            (field is None and question is None)
            or (
                arm == "reconfirm"
                and status == 200
                and isinstance(field, str)
                and field in case["initial"]["fields"]
                and isinstance(question, str)
                and bool(question.strip())
                and question == body["response"]
                and question == body["scenarioState"].get("last_ai_message")
            ),
            f"{label}: clarification metadata does not match spoken response",
        )
        if turn == 1:
            responses[(arm, case_id)] = (
                body if status == 200 and not body["shouldEndCall"] else None
            )


def _read_block(directory, index, cases, protocol, protocol_hash, data_hash, expected_checkout):
    paths = {name: directory / f"{name}.json" for name in ("manifest", "runtime", "seeds")}
    paths["raw"] = directory / "raw.jsonl"
    files = {name: path.read_bytes() for name, path in paths.items()}
    receipt = _load((directory / "result.json").read_bytes())
    _require(
        all(receipt.get(f"{name}_sha256") == _sha(data) for name, data in files.items()),
        f"Block {index}: archived bytes differ from receipt hashes",
    )
    manifest = _load(files["manifest"])
    runtime = _load(files["runtime"])
    seeds = _load(files["seeds"])
    rows = [_load(line) for line in files["raw"].splitlines()]
    planned = _planned_turns(cases, index * protocol["block_size"])
    _require(
        _same(manifest["case_block"], index)
        and _same(manifest["arms"], list(ARMS))
        and _same(manifest["schedule"], [[arm, case["id"], turn] for arm, case, turn in planned]),
        f"Block {index}: freeze schedule drift",
    )
    _require(
        manifest.get("checkout") == expected_checkout,
        f"Block {index}: checkout differs from expected {expected_checkout}",
    )
    _require(
        _same(manifest.get("source_provenance_version"), SOURCE_PROVENANCE_VERSION),
        f"Block {index}: source provenance version differs from expected",
    )
    _require(
        manifest.get("source_worktree_clean") is True
        and manifest["reviewed_dataset_sha256"] == data_hash
        and manifest["protocol_sha256"] == protocol_hash
        and manifest["model_name"] == protocol["model_name"]
        and manifest["model_revision"] == protocol["model_revision"]
        and manifest["weights_sha256"] == protocol["model_weight_sha256"]
        and _same(manifest["model_artifact_sha256"], protocol["model_artifact_sha256"])
        and _same(manifest["software"], protocol["software"])
        and all(_same(runtime.get(key), value) for key, value in protocol["runtime"].items()),
        f"Block {index}: source, model or runtime drift",
    )
    _require(
        set(seeds) == {case["id"] for case in cases},
        f"Block {index}: seed cohort differs from planned block",
    )
    seed_bodies = {case["id"]: _check_seed(case, seeds[case["id"]]) for case in cases}
    _check_rows(rows, seed_bodies, planned)
    counts = {
        "requests": len(rows),
        "observed_requests": sum(row["http_status"] is not None for row in rows),
        "http_errors": sum(row["http_status"] not in (None, 200) for row in rows),
        "model_calls": sum(len(row["model_calls"]) for row in rows),
    }
    _require(
        all(_same(receipt.get(key), value) for key, value in counts.items()),
        f"Block {index}: raw counts do not match receipt",
    )
    return rows, manifest, _sha(files["raw"])


def _verify_frozen_sources(checkout, sources):
    """Verify the recorded Git blobs even when replaying from a later checkout."""
    git = ["git", "--no-replace-objects"]
    try:
        object_type = subprocess.check_output(
            [*git, "cat-file", "-t", checkout], cwd=ROOT, stderr=subprocess.PIPE
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Frozen MU12 checkout {checkout} is unavailable") from exc
    _require(object_type == b"commit\n", "Frozen MU12 checkout must identify a Git commit")

    expected_paths = committed_source_paths(checkout)
    missing = sorted(expected_paths - sources.keys())
    unexpected = sorted(sources.keys() - expected_paths)
    _require(
        not missing and not unexpected,
        f"Frozen MU12 source paths differ from the committed set. Missing {missing}. "
        f"Unexpected {unexpected}",
    )

    for file, digest in sources.items():
        path = PurePosixPath(file)
        _require(
            not path.is_absolute()
            and file == path.as_posix()
            and file != "."
            and ".." not in path.parts,
            f"Invalid frozen source path {file}",
        )
        try:
            blob = subprocess.check_output(
                [*git, "cat-file", "blob", f"{checkout}:{file}"],
                cwd=ROOT,
                stderr=subprocess.PIPE,
            )
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"Frozen MU12 source {file} is unavailable at {checkout}") from exc
        _require(_sha(blob) == digest, f"Committed source digest differs from frozen {file}")


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Independently validate frozen evidence and recompute every public number."""
    _require(
        isinstance(expected_checkout, str) and re.fullmatch(r"[0-9a-f]{40}", expected_checkout),
        "Expected checkout must be a full lowercase Git commit ID",
    )
    protocol_bytes = protocol_path.read_bytes()
    dataset_bytes = reviewed.read_bytes()
    protocol = _load(protocol_bytes)
    dataset = _load(dataset_bytes)
    cases = dataset["cases"]
    _require(
        dataset["approval_status"] == "approved"
        and all(c["approval_status"] == "approved" for c in cases)
        and [c["id"] for c in cases] == [f"MU{i:02d}" for i in range(1, 13)]
        and _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 3])
        and _same(
            protocol["checkpoints"],
            [[case["id"], index + 1] for case in cases for index in range(len(case["turns"]))],
        ),
        "Review approval or experiment allocation drift",
    )
    _require(
        [(case["scenario"], case["kind"]) for case in cases]
        == [(scenario, kind) for scenario in SCENARIOS for kind in KINDS],
        "Expected three approved contrasts per scenario",
    )
    data_hash = _sha(dataset_bytes)
    protocol_hash = _sha(protocol_bytes)
    _require(protocol["reviewed_dataset_sha256"] == data_hash, "Approved review hash drift")
    _require(
        {d.name for d in blocks_root.glob("block-*") if d.is_dir()}
        == {f"block-{index}" for index in range(protocol["block_count"])},
        "Raw block allocation differs from protocol",
    )
    rows = []
    manifests = []
    raw_hashes = {}
    for index in range(protocol["block_count"]):
        block = f"block-{index}"
        start = index * protocol["block_size"]
        block_rows, manifest, raw_hash = _read_block(
            blocks_root / block,
            index,
            cases[start : start + protocol["block_size"]],
            protocol,
            protocol_hash,
            data_hash,
            expected_checkout,
        )
        rows.extend(block_rows)
        manifests.append(manifest)
        raw_hashes[block] = raw_hash

    sources = manifests[0]["source_sha256"]
    _require(
        isinstance(sources, Mapping)
        and bool(sources)
        and all(_is_sha(digest) for digest in sources.values())
        and all(_same(m["source_sha256"], sources) for m in manifests),
        "Source file hashes drifted across blocks",
    )
    _verify_frozen_sources(expected_checkout, sources)

    summary = {}
    for arm in ARMS:
        arm_rows = [row for row in rows if row["arm"] == arm]
        summary[arm] = {
            "overall": _summarize(arm_rows, cases),
            "by_scenario": {
                scenario: _summarize(
                    arm_rows, [case for case in cases if case["scenario"] == scenario]
                )
                for scenario in SCENARIOS
            },
        }
    return {
        "protocol_sha256": protocol_hash,
        "reviewed_dataset_sha256": data_hash,
        "checkout": expected_checkout,
        "model_name": protocol["model_name"],
        "model_revision": protocol["model_revision"],
        "block_raw_sha256": raw_hashes,
        "arms": summary,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True, help="Full frozen Git commit ID")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    private_write(
        args.output, aggregate(args.blocks_root, expected_checkout=args.expected_checkout)
    )


if __name__ == "__main__":
    main()
