"""Compare reservation inquiry withdrawal handling with the existing recovery path."""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from experiments.release_schema_constraint.reservation_alternative_selection_runner import (
    PROTOCOL as MODEL_REFERENCE,
)
from experiments.release_schema_constraint.reservation_cross_sentence_runner import (
    run_dialogue_with_hook,
)
from experiments.release_schema_constraint.reservation_hospital_502_runner import _hz_hook
from experiments.release_schema_constraint.reservation_inquiry_withdrawal_policy import (
    RENEWED_LOOKUP,
    guard_with_inquiry_withdrawal,
)
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from experiments.release_schema_constraint.reservation_transition_runner import run_frozen_block
from experiments.release_schema_constraint.runner import ROOT, digest_bytes

PROTOCOL = Path(__file__).with_name("protocol_reservation_inquiry_withdrawal_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_inquiry_withdrawal_reviewed.v1.json"
ARMS = ("baseline", "withdrawal_guard")


def scheduled_dialogues(cases, block):
    if type(block) is not int or not 0 <= block < 4:
        raise ValueError("HW case block must be 0 through 3")
    start = block * 6
    return [
        (ARMS[(index + offset) % len(ARMS)], case)
        for index, case in enumerate(cases[start : start + 6], start)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed, encoded, protocol):
    from experiments.release_schema_constraint.reservation_inquiry_withdrawal_aggregate import (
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


def _hw_hook(module, arm, record, *, fallback=None, extra_hold_guard=None, precheck=None):
    def hold_guard(operation, state, utterance, options, raw):
        if extra_hold_guard is not None:
            held = extra_hold_guard(operation, state, utterance, options, raw)
            if held is not None:
                return held
        return guard_with_inquiry_withdrawal(operation, state, utterance, options, raw)

    return _hz_hook(
        module,
        "hold_recovery",
        record,
        hold_guard=hold_guard if arm == "withdrawal_guard" else None,
        additional_lookup=RENEWED_LOOKUP if arm == "withdrawal_guard" else None,
        precheck=precheck,
        fallback=fallback,
    )


def run_dialogue(client, provider, arm, case, seed):
    if arm not in ARMS:
        raise ValueError(f"Unsupported HW condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _hw_hook)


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
