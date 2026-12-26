"""Compare prompt and server handling of offered reservation times with local Kanana."""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from experiments.release_schema_constraint.reservation_correction_honorific_runner import (
    _variant_hook,
)
from experiments.release_schema_constraint.reservation_cross_sentence_runner import (
    run_dialogue_with_hook,
)
from experiments.release_schema_constraint.reservation_time_contract_runner import (
    PROTOCOL as MODEL_REFERENCE,
)
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from experiments.release_schema_constraint.reservation_transition_runner import run_frozen_block
from experiments.release_schema_constraint.runner import ROOT, digest_bytes
from services.flow.reservation.common.structured_contract import (
    HOSPITAL_ALTERNATIVE_SELECTION_STATES,
    STANDARD_ALTERNATIVE_SELECTION_STATES,
)

PROTOCOL = Path(__file__).with_name("protocol_reservation_alternative_selection_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_alternative_selection_reviewed.v1.json"
ARMS = ("baseline", "prompt_only", "recovery_only", "combined")
BLOCK_SIZE = 6
BLOCK_COUNT = 4
_GUIDANCE = (
    "\n현재 서버 대안 중 하나를 사용자가 명시적으로 확정한 경우에만 "
    "user_action=select_alternative_time과 해당 서버 대안의 원래 문자열을 selected_time에 써라. "
    "같은 시각의 24시간제나 한글 수 표기는 목록의 시각과 대조하라. "
    "목록에 없는 시각을 물으면 ask_other_time, 방금 시간 선택을 철회하거나 보류하면 unknown이다. "
    "이 세 행동에서 intent는 reservation, 목록 선택 외에는 selected_time은 null이며 "
    "time, start_time, 날짜, 예약자 등 나머지 필드는 모두 null이다."
)


def scheduled_dialogues(cases, block):
    if type(block) is not int or not 0 <= block < BLOCK_COUNT:
        raise ValueError("AT case block must be 0 through 3")
    start = block * BLOCK_SIZE
    return [
        (ARMS[(index + offset) % len(ARMS)], case)
        for index, case in enumerate(cases[start : start + BLOCK_SIZE], start)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed, encoded, protocol):
    from experiments.release_schema_constraint.reservation_alternative_selection_aggregate import (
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


def _at_hook(module, arm, record, *, additional_recovery=None, hold_guard=None, precheck=None):
    from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
        adapt_alternative_selection,
    )

    request = record["request"]
    options = request["scenarioState"].get("alternative_times", [])
    use_server = arm in {"recovery_only", "combined"}

    def adapt(operation, state, utterance, raw, error=None):
        if precheck is not None:
            candidate = precheck(operation, state, utterance, options, raw, error)
            if candidate is not None:
                return candidate
        if error is None and hold_guard is not None:
            guarded = hold_guard(operation, state, utterance, options, raw)
            if guarded is not None:
                return guarded
        adjusted = adapt_alternative_selection(
            operation, state, utterance, options, raw, error=error
        )
        if adjusted is None and error is not None and additional_recovery is not None:
            adjusted = additional_recovery(operation, state, utterance, options, raw, error)
        if adjusted is not None and hold_guard is not None:
            guarded = hold_guard(operation, state, utterance, options, adjusted[0])
            if guarded is not None:
                return guarded
        return adjusted

    hook = _variant_hook(
        module,
        "combined",
        record,
        proven_recovery=adapt if use_server else None,
        native_guard=adapt if use_server else None,
    )
    if arm not in {"prompt_only", "combined"}:
        return hook

    def complete(messages, *, operation, **kwargs):
        states = (
            HOSPITAL_ALTERNATIVE_SELECTION_STATES
            if operation == "hospital_extraction"
            else STANDARD_ALTERNATIVE_SELECTION_STATES
        )
        if request["conversationState"] in states:
            if not messages or messages[0]["role"] != "system":
                raise ValueError("AT prompt condition requires a native system message")
            messages = [
                {**messages[0], "content": messages[0]["content"] + _GUIDANCE},
                *messages[1:],
            ]
        return hook(messages, operation=operation, **kwargs)

    return complete


def run_dialogue(client, provider, arm, case, seed):
    if arm not in ARMS:
        raise ValueError(f"Unsupported AT condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _at_hook)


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
