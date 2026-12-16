import json
import subprocess
from copy import deepcopy

import pytest

from experiments.release_schema_constraint import reservation_transition_aggregate as scoring
from experiments.release_schema_constraint.multiturn_reconfirm_runner import committed_source_paths
from scripts.seed_reservation_rg import seed_request


def _body(case, fields):
    state = case["initial"]["conversation_state"]
    return {
        "response": "나머지 예약 정보를 말씀해 주세요.",
        "etiquetteTip": None,
        "recommendedReplies": [],
        "conversationState": state,
        "shouldEndCall": False,
        "scenarioState": {
            **fields,
            "conversation_state": state,
            "intent": "reservation",
            "user_action": "continue_collecting",
        },
        "simulation": {"mode": "simulation", "externalEffect": False},
    }


def _row(arm, case, turn, seed, previous):
    case_id = case["id"]
    plan = case["turns"][turn - 1]
    request = response = elapsed = status = None
    if turn == 1 or previous["http_status"] == 200:
        request = seed_request(case["scenario"], plan["user_message"])
        history = [
            {"role": "user", "text": case["seed_utterance"]},
            {"role": "assistant", "text": seed["response"]},
        ]
        incoming = seed if turn == 1 else previous["response"]
        if turn == 2:
            history.extend(
                [
                    {"role": "user", "text": case["turns"][0]["user_message"]},
                    {"role": "assistant", "text": incoming["response"]},
                ]
            )
        request.update(
            history=history,
            conversationState=incoming["conversationState"],
            scenarioState=deepcopy(incoming["scenarioState"]),
        )
        response, elapsed, status = _body(case, plan["expected_fields"]), 1.0, 200
        if arm == "current" and case_id == "TC02":
            response["scenarioState"]["department"] = "피부과"
        if arm == "current" and case_id in {"TC07", "TC08"}:
            response = {"error": {"code": "TEST_ERROR"}}
            status = 502 if case_id == "TC07" else 503
            elapsed = 2.0 if status == 502 else 3.0
    row = {
        "arm": arm,
        "case_id": case_id,
        "scenario": case["scenario"],
        "turn": turn,
        "request": request,
        "response": response,
        "http_status": status,
        "elapsed_seconds": elapsed,
        "model_calls": [],
        "followup_field": None,
        "followup_question": None,
        "transition_field": None,
        "evidence_statuses": {},
    }
    if request is None:
        row["skip_reason"] = "prior_turn_failed"
    return row


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return scoring._sha(path.read_bytes())


@pytest.fixture(scope="module")
def frozen_sources():
    checkout = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    source_hashes = {
        path: scoring._sha(
            subprocess.check_output(["git", "cat-file", "blob", f"{checkout}:{path}"])
        )
        for path in committed_source_paths(checkout)
    }
    return checkout, source_hashes


@pytest.fixture
def blocks(tmp_path, frozen_sources):
    checkout, source_hashes = frozen_sources
    protocol = scoring._load(scoring.PROTOCOL.read_bytes())
    cases = scoring._load(scoring.REVIEWED.read_bytes())["cases"]
    for index in range(4):
        directory = tmp_path / f"block-{index}"
        directory.mkdir()
        offset = 3 * index
        group = cases[offset : offset + 3]
        seeds = {
            case["id"]: {
                "request": seed_request(case["scenario"], case["seed_utterance"]),
                "response": _body(case, case["initial"]["fields"]),
                "http_status": 200,
            }
            for case in group
        }
        planned = scoring._planned_turns(group, offset)
        rows = []
        for arm, case, turn in planned:
            seed = seeds[case["id"]]["response"]
            rows.append(_row(arm, case, turn, seed, rows[-1] if turn == 2 else None))
        manifest = {
            "case_block": index,
            "arms": list(scoring.ARMS),
            "schedule": [[arm, case["id"], turn] for arm, case, turn in planned],
            "source_worktree_clean": True,
            "checkout": checkout,
            "source_provenance_version": scoring.SOURCE_PROVENANCE_VERSION,
            "source_sha256": source_hashes,
            "reviewed_dataset_sha256": scoring._sha(scoring.REVIEWED.read_bytes()),
            "protocol_sha256": scoring._sha(scoring.PROTOCOL.read_bytes()),
            "model_name": protocol["model_name"],
            "model_revision": protocol["model_revision"],
            "weights_sha256": protocol["model_weight_sha256"],
            "model_artifact_sha256": protocol["model_artifact_sha256"],
            "software": protocol["software"],
        }
        raw = directory / "raw.jsonl"
        raw.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        _write(
            directory / "result.json",
            {
                "manifest_sha256": _write(directory / "manifest.json", manifest),
                "runtime_sha256": _write(directory / "runtime.json", protocol["runtime"]),
                "seeds_sha256": _write(directory / "seeds.json", seeds),
                "raw_sha256": scoring._sha(raw.read_bytes()),
                "requests": len(rows),
                "observed_requests": sum(row["http_status"] is not None for row in rows),
                "http_errors": sum(row["http_status"] not in (None, 200) for row in rows),
                "model_calls": 0,
            },
        )
    return tmp_path, checkout


def test_counts_attempted_errors_and_transient_vs_inherited_wrong_updates(blocks):
    result = scoring.aggregate(blocks[0], expected_checkout=blocks[1])["arms"]
    current = result["current"]["overall"]
    assert current["requests_attempted"] == 19
    assert current["unreached_turns"] == 1
    assert current["state_responses_observed"] == 17
    assert current["http_502_rate"] == scoring._rate(1, 19)
    assert current["other_errors"] == {"503": 1}
    assert current["other_error_rate"] == scoring._rate(1, 19)
    assert current["explicit_correction_rate"] == scoring._rate(10, 12)
    assert current["clean_explicit_correction_rate"] == scoring._rate(9, 12)
    assert current["accidental_update_rate"] == scoring._rate(1, 20)
    assert current["accidental_update_rate_observed"] == scoring._rate(1, 17)
    assert current["protected_field_mismatch_rate"] == scoring._rate(2, 20)
    assert current["dialogue_success_rate"] == scoring._rate(9, 12)
    assert current["chat_latency"]["p95_seconds"] == 3.0
    assert result["both"]["overall"]["dialogue_success_rate"] == scoring._rate(12, 12)
    assert result["current"]["by_scenario"]["hair_salon"][
        "explicit_correction_rate"
    ] == scoring._rate(1, 3)


def test_missed_target_preserves_snapshot_without_new_accidental_update():
    cases = scoring._load(scoring.REVIEWED.read_bytes())["cases"]
    case = cases[0]
    seed = _body(case, case["initial"]["fields"])
    first = _row("current", case, 1, seed, None)
    state = first["response"]["scenarioState"]
    target = case["target_field"]
    state[target] = case["initial"]["fields"][target]
    missed = scoring._score_turn(case, 1, first)
    assert not missed["correction_applied"]
    assert missed["mismatched_fields"] == [target]
    assert missed["accidental_fields"] == []
    assert missed["protected_field_mismatches"] == []

    state[target] = "2036-04-25"
    wrong = scoring._score_turn(case, 1, first)
    assert not wrong["correction_applied"]
    assert wrong["accidental_fields"] == [target]


def test_rejects_rehashed_cross_arm_followup_state(blocks):
    block = blocks[0] / "block-0"
    raw = block / "raw.jsonl"
    receipt_path = block / "result.json"
    rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()]
    continuation = next(
        row
        for row in rows
        if row["case_id"] == "TC02" and row["arm"] == "current" and row["turn"] == 2
    )
    continuation["request"]["scenarioState"]["department"] = "안과"
    raw.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["raw_sha256"] = scoring._sha(raw.read_bytes())
    _write(receipt_path, receipt)

    with pytest.raises(ValueError, match="same-arm history or native state drift"):
        scoring.aggregate(blocks[0], expected_checkout=blocks[1])


def test_rejects_wholly_different_checkout(blocks):
    with pytest.raises(ValueError, match="checkout differs from expected"):
        scoring.aggregate(blocks[0], expected_checkout="0" * 40)


@pytest.mark.parametrize(
    ("arm", "status", "diagnostic"),
    [
        ("transition", 502, {"transition_field": "date"}),
        ("evidence", 502, {"evidence_statuses": {"date": "ungrounded_role"}}),
        ("both", 200, {"evidence_statuses": {"date": "unsupported_test_label"}}),
    ],
)
def test_rejects_rehashed_invalid_stage_diagnostics(blocks, arm, status, diagnostic):
    block = blocks[0] / "block-0"
    raw = block / "raw.jsonl"
    receipt_path = block / "result.json"
    rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()]
    row = next(row for row in rows if row["case_id"] == "TC01" and row["arm"] == arm)
    row.update(diagnostic, http_status=status)
    if status == 502:
        row["response"] = {"error": {"code": "AI_RESPONSE_VALIDATION_FAILED"}}

    raw.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["raw_sha256"] = scoring._sha(raw.read_bytes())
    receipt["http_errors"] = sum(row["http_status"] not in (None, 200) for row in rows)
    _write(receipt_path, receipt)

    with pytest.raises(ValueError, match="invalid stage diagnostics"):
        scoring.aggregate(blocks[0], expected_checkout=blocks[1])
