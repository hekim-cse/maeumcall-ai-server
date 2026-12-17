"""Evaluate the RT time contract with the frozen local Kanana model."""

from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from experiments.release_schema_constraint.multiturn_reconfirm_runner import (
    SIMULATION,
    _modules,
    seed_dialogue,
)
from experiments.release_schema_constraint.reservation_correction_honorific_runner import (
    PROTOCOL as MODEL_REFERENCE,
)
from experiments.release_schema_constraint.reservation_correction_honorific_runner import (
    _variant_hook,
)
from experiments.release_schema_constraint.reservation_cross_sentence_runner import (
    run_dialogue_with_hook,
)
from experiments.release_schema_constraint.reservation_transition_runner import run_frozen_block
from experiments.release_schema_constraint.runner import ROOT, digest_bytes
from scripts.seed_reservation_rg import seed_request

PROTOCOL = Path(__file__).with_name("protocol_reservation_time_contract_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_time_contract_reviewed.v1.json"
ARMS = ("baseline", "prompt_only", "recovery_only", "combined")
BLOCK_SIZE = 5
BLOCK_COUNT = 4
COLLECTING = frozenset({"collecting_reservation_info", "asking_user_name"})


def scheduled_dialogues(cases, block):
    if type(block) is not int or not 0 <= block < BLOCK_COUNT:
        raise ValueError("RT case block must be 0 through 3")
    start = block * BLOCK_SIZE
    return [
        (ARMS[(index + offset) % len(ARMS)], case)
        for index, case in enumerate(cases[start : start + BLOCK_SIZE], start)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed, encoded, protocol):
    from experiments.release_schema_constraint.reservation_time_contract_aggregate import (
        validate_reviewed_protocol,
    )

    cases = validate_reviewed_protocol(reviewed, protocol, digest_bytes(encoded))
    return [
        {
            "id": case["id"],
            "scenario": case["scenario"],
            "initial": deepcopy(case["initial"]),
            "seed_utterance": case["seed_utterance"],
            "user_messages": [turn["user_message"] for turn in case["turns"]],
        }
        for case in cases
    ]


def alternative_seed_request(case):
    from services.flow.common.state_contract import envelope_state
    from services.flow.registry import get_flow_registration

    request = seed_request(case["scenario"], case["seed_utterance"])
    contract = get_flow_registration(request["category"], request["title"]).detailed_contract
    state = "confirming_info"
    fields = contract.compact_state(
        {
            **contract.defaults,
            **case["initial"]["fields"],
            "conversation_state": state,
            "intent": "reservation",
            "user_action": "continue_collecting",
        }
    )
    return {
        **request,
        "conversationState": state,
        "scenarioState": envelope_state(
            fields,
            category=request["category"],
            title=request["title"],
        ),
    }


def seed_rt_dialogue(client, case):
    if "alternative_times" not in case["initial"]:
        return seed_dialogue(client, case)

    from schemas.chat_models import ChatResponse

    scenario = case["scenario"]
    module, nodes = _modules(scenario)
    default = getattr(module, f"DEFAULT_{scenario.upper()}_STRUCTURED_RESULT")
    payload = {
        **default,
        "intent": "reservation",
        "user_action": "confirm_reservation_info" if scenario == "hospital" else "confirm",
    }
    request = alternative_seed_request(case)
    options = case["initial"]["alternative_times"]
    availability = {
        "availability_status": "unavailable",
        "availability_reason": "requested_time_unavailable",
        "available_time": None,
        "alternative_times": options,
        "availability_message_hint": None,
        "reservation_confirmed": False,
    }
    with (
        patch.object(
            module, "complete_hf_json", return_value=json.dumps(payload, ensure_ascii=False)
        ) as completion,
        patch.object(
            nodes, f"resolve_{scenario}_availability", return_value=availability
        ) as lookup,
    ):
        http = client.post("/chat", json=request)
    if http.status_code != 200 or completion.call_count != 1 or lookup.call_count != 1:
        raise RuntimeError(f"{case['id']}: unavailable seed failed ({http.status_code})")
    body = http.json()
    ChatResponse.model_validate(body)
    state = body["scenarioState"]
    if (
        body["conversationState"] != "reservation_unavailable"
        or body["shouldEndCall"]
        or body["simulation"] != SIMULATION
        or state["alternative_times"] != options
        or state.get("selected_time") is not None
        or state.get("reservation_confirmed") is not False
        or any(state.get(key) != value for key, value in case["initial"]["fields"].items())
    ):
        raise RuntimeError(f"{case['id']}: unavailable seed differs from reviewed input")
    return {
        "request": request,
        "response": body,
        "http_status": http.status_code,
        "mock_completion": payload,
    }


def _rt_hook(module, arm, record):
    from experiments.release_schema_constraint.reservation_time_contract_policy import (
        recover_collection_time_contract,
    )

    use_recovery = arm in {"recovery_only", "combined"}
    hook = _variant_hook(
        module,
        "combined",
        record,
        proven_recovery=recover_collection_time_contract if use_recovery else None,
    )
    if (
        arm not in {"prompt_only", "combined"}
        or record["request"]["conversationState"] not in COLLECTING
    ):
        return hook

    def complete(messages, *, operation, **kwargs):
        target = "start_time" if operation == "study_room_extraction" else "time"
        guidance = (
            "\n현재는 예약 정보 수집 단계다. 사용자가 현재 예약의 시각 하나를 확정적으로 "
            f"정정하면 user_action은 continue_collecting, {target}에 새 시각만 쓴다. "
            "selected_time은 반드시 null이며 change_time 및 change_start_time은 쓰지 않는다. "
            "조건부 후보, 가능 여부 질문이나 철회한 변경에는 시각을 쓰지 않고 "
            "다른 새 예약 정보가 없으면 unknown을 반환한다."
        )
        if not messages or messages[0]["role"] != "system":
            raise ValueError("RT prompt condition requires a native system message")
        updated = [{**messages[0], "content": messages[0]["content"] + guidance}, *messages[1:]]
        return hook(updated, operation=operation, **kwargs)

    return complete


def run_dialogue(client, provider, arm, case, seed):
    if arm not in ARMS:
        raise ValueError(f"Unsupported RT condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _rt_hook)


def run(output, block, protocol_path=PROTOCOL, *, expected_checkout):
    run_frozen_block(
        output,
        block,
        protocol_path,
        expected_checkout=expected_checkout,
        reviewed_path=REVIEWED,
        model_reference=MODEL_REFERENCE,
        arms=ARMS,
        validate=validate_inputs,
        schedule=scheduled_dialogues,
        dialogue_runner=run_dialogue,
        seed_runner=seed_rt_dialogue,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-block", type=int, required=True)
    parser.add_argument("--expected-checkout", required=True)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    args = parser.parse_args()
    run(args.output, args.case_block, args.protocol, expected_checkout=args.expected_checkout)


if __name__ == "__main__":
    main()
