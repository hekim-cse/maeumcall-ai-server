import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.release_schema_constraint import multiturn_reconfirm_aggregate as scoring
from scripts.seed_reservation_rg import seed_request

_TRACKED_SOURCE = "llm/huggingface_provider.py"


def _body(state, fields, *, ended=False):
    return {
        "response": "예약에 필요한 정보를 확인해 주세요.",
        "etiquetteTip": None,
        "recommendedReplies": [],
        "conversationState": state,
        "shouldEndCall": ended,
        "scenarioState": {
            **fields,
            "conversation_state": state,
            "intent": "reservation",
            "user_action": "continue_collecting",
        },
        "simulation": {"mode": "simulation", "externalEffect": False},
    }


def _turn(case, arm, index, prior, history):
    plan = case["turns"][index]
    request = seed_request(case["scenario"], plan["user_message"])
    request.update(
        conversationState=prior["conversationState"],
        scenarioState=prior["scenarioState"],
        history=deepcopy(history),
    )
    response = _body(case["initial"]["conversation_state"], plan["expected_fields"])
    extra = plan["expected_clarification_field"] if arm == "reconfirm" else None
    if extra:
        response["scenarioState"]["last_ai_message"] = response["response"]
    return {
        "case_id": case["id"],
        "scenario": case["scenario"],
        "arm": arm,
        "turn": index + 1,
        "request": request,
        "http_status": 200,
        "response": response,
        "elapsed_seconds": 1.5 if arm == "reconfirm" else 1.0,
        "followup_field": extra,
        "followup_question": response["response"] if extra else None,
        "model_calls": [],
    }


def _write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return scoring._sha(path.read_bytes())


@pytest.fixture(scope="module")
def expected_checkout():
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=scoring.ROOT, text=True
    ).strip()


@pytest.fixture(scope="module")
def frozen_source_hashes(expected_checkout):
    hashes = {}
    for path in scoring.committed_source_paths(expected_checkout):
        blob = subprocess.check_output(
            ["git", "cat-file", "blob", f"{expected_checkout}:{path}"], cwd=scoring.ROOT
        )
        hashes[path] = scoring._sha(blob)
    return hashes


@pytest.fixture
def blocks(tmp_path, expected_checkout, frozen_source_hashes):
    protocol = scoring._load(scoring.PROTOCOL.read_bytes())
    cases = scoring._load(scoring.REVIEWED.read_bytes())["cases"]
    for index in range(4):
        start = index * 3
        directory = tmp_path / f"block-{index}"
        directory.mkdir()
        group = cases[start : start + 3]
        seeds = {
            case["id"]: {
                "request": seed_request(case["scenario"], case["seed_utterance"]),
                "response": _body(case["initial"]["conversation_state"], case["initial"]["fields"]),
                "http_status": 200,
            }
            for case in group
        }
        planned = scoring._planned_turns(group, start)
        rows = []
        for arm, case, number in planned:
            seed = seeds[case["id"]]["response"]
            history = [
                {"role": "user", "text": case["seed_utterance"]},
                {"role": "assistant", "text": seed["response"]},
            ]
            previous = seed
            if number == 2:
                previous = rows[-1]["response"]
                history.extend(
                    [
                        {"role": "user", "text": case["turns"][0]["user_message"]},
                        {"role": "assistant", "text": previous["response"]},
                    ]
                )
            row = _turn(case, arm, number - 1, previous, history)
            if arm == "current" and case["id"] == "MU02" and number == 1:
                row["response"]["scenarioState"][case["target_field"]] = "틀린 진료과"
            rows.append(row)
        manifest = {
            "case_block": index,
            "arms": list(scoring.ARMS),
            "schedule": [[arm, case["id"], turn] for arm, case, turn in planned],
            "source_worktree_clean": True,
            "checkout": expected_checkout,
            "source_provenance_version": scoring.SOURCE_PROVENANCE_VERSION,
            "source_sha256": frozen_source_hashes,
            "reviewed_dataset_sha256": scoring._sha(scoring.REVIEWED.read_bytes()),
            "protocol_sha256": scoring._sha(scoring.PROTOCOL.read_bytes()),
            "model_name": protocol["model_name"],
            "model_revision": protocol["model_revision"],
            "weights_sha256": protocol["model_weight_sha256"],
            "model_artifact_sha256": protocol["model_artifact_sha256"],
            "software": protocol["software"],
        }
        raw = directory / "raw.jsonl"
        raw.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8"
        )
        _write(
            directory / "result.json",
            {
                "manifest_sha256": _write(directory / "manifest.json", manifest),
                "runtime_sha256": _write(directory / "runtime.json", protocol["runtime"]),
                "seeds_sha256": _write(directory / "seeds.json", seeds),
                "raw_sha256": scoring._sha(raw.read_bytes()),
                "requests": len(rows),
                "observed_requests": len(rows),
                "http_errors": 0,
                "model_calls": 0,
            },
        )
    return tmp_path


def test_paired_rollup_distinguishes_final_fields_and_full_path(blocks, expected_checkout):
    summary = scoring.aggregate(blocks, expected_checkout=expected_checkout)["arms"]
    current = summary["current"]["overall"]
    reconfirm = summary["reconfirm"]["overall"]
    assert current["first_false_update_rate"] == scoring._rate(1, 8)
    assert reconfirm["first_false_update_rate"] == scoring._rate(0, 8)
    assert current["final_fields_match_rate"] == scoring._rate(12, 12)
    assert current["final_dialogue_success_rate"] == scoring._rate(11, 12)
    assert reconfirm["final_dialogue_success_rate"] == scoring._rate(12, 12)
    assert reconfirm["targeted_clarification_rate"] == scoring._rate(4, 4)
    assert reconfirm["additional_questions"] == 4
    assert reconfirm["chat_latency"]["count"] == 20
    assert reconfirm["chat_latency"]["p95_seconds"] == 1.5
    hospital = summary["current"]["by_scenario"]["hospital"]
    assert hospital["first_false_update_rate"] == scoring._rate(1, 2)
    assert hospital["chat_latency"]["count"] == 5


def test_rejects_archive_drift_and_rehashed_history_change(blocks, expected_checkout):
    directory = blocks / "block-0"
    raw = directory / "raw.jsonl"
    rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()]
    rows[3]["request"]["history"][1]["text"] = "다른 응답으로 변경"
    raw.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    with pytest.raises(ValueError, match="archived bytes differ"):
        scoring.aggregate(blocks, expected_checkout=expected_checkout)
    receipt = directory / "result.json"
    values = json.loads(receipt.read_text(encoding="utf-8"))
    values["raw_sha256"] = scoring._sha(raw.read_bytes())
    _write(receipt, values)
    with pytest.raises(ValueError, match="history or native state drift"):
        scoring.aggregate(blocks, expected_checkout=expected_checkout)


def test_skipped_turn_preserves_denominator_and_omits_latency():
    case = scoring._load(scoring.REVIEWED.read_bytes())["cases"][1]
    seed = _body(case["initial"]["conversation_state"], case["initial"]["fields"])
    history = [
        {"role": "user", "text": case["seed_utterance"]},
        {"role": "assistant", "text": seed["response"]},
    ]
    first = _turn(case, "current", 0, seed, history)
    first.update(http_status=503, response={"detail": "Unreachable"})
    second = dict(
        first,
        turn=2,
        http_status=None,
        response=None,
        request=None,
        elapsed_seconds=None,
        skip_reason="prior_turn_failed",
    )
    planned = [("current", case, 1), ("current", case, 2)]
    scoring._check_rows([first, second], {case["id"]: seed}, planned)
    result = scoring._summarize([first, second], [case])
    assert result["unobserved_state_turns"] == 2
    assert result["first_no_update_observed"] == 0
    assert result["final_dialogue_success_rate"] == scoring._rate(0, 1)
    assert result["chat_latency"]["count"] == 1


def test_replay_verifies_committed_sources_without_opening_moving_worktree(
    blocks, expected_checkout, monkeypatch
):
    original_read = Path.read_bytes

    def read_bytes(path):
        if path == scoring.ROOT / _TRACKED_SOURCE:
            return b"changed after inference"
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    summary = scoring.aggregate(blocks, expected_checkout=expected_checkout)
    assert summary["arms"]["current"]["overall"]["dialogues_planned"] == 12

    with pytest.raises(ValueError, match="checkout .* is unavailable"):
        scoring._verify_frozen_sources("0" * 40, {_TRACKED_SOURCE: "0" * 64})


def test_rejects_wrong_independent_checkout(blocks, expected_checkout):
    with pytest.raises(ValueError, match="Expected checkout must be a full"):
        scoring.aggregate(blocks, expected_checkout=expected_checkout[:10])
    with pytest.raises(ValueError, match="checkout differs from expected"):
        scoring.aggregate(blocks, expected_checkout="0" * 40)


def test_rejects_source_omitted_from_every_rehashed_manifest(blocks, expected_checkout):
    for block in blocks.glob("block-*"):
        manifest_path = block / "manifest.json"
        receipt_path = block / "result.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        del manifest["source_sha256"][_TRACKED_SOURCE]
        receipt["manifest_sha256"] = _write(manifest_path, manifest)
        _write(receipt_path, receipt)

    with pytest.raises(ValueError, match=r"Missing .*huggingface_provider\.py"):
        scoring.aggregate(blocks, expected_checkout=expected_checkout)


@pytest.mark.parametrize(
    ("response_patch", "error"),
    [
        ({"simulation": {"mode": "simulation", "externalEffect": True}}, "invalid ChatResponse"),
        ({"simulation": {"mode": "simulation", "externalEffect": 0}}, "simulation metadata"),
        ({"extra": 1}, "invalid ChatResponse"),
        ({"response": "   "}, "invalid ChatResponse"),
    ],
)
def test_rejects_rehashed_malformed_chat_response(blocks, expected_checkout, response_patch, error):
    directory = blocks / "block-0"
    raw = directory / "raw.jsonl"
    receipt_path = directory / "result.json"
    rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()]
    rows[0]["response"].update(response_patch)
    raw.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["raw_sha256"] = scoring._sha(raw.read_bytes())
    _write(receipt_path, receipt)

    with pytest.raises(ValueError, match=error):
        scoring.aggregate(blocks, expected_checkout=expected_checkout)
