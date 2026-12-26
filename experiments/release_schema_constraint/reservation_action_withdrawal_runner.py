"""Measure action recovery and inquiry withdrawal scope on the VR24 cohort."""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from experiments.release_schema_constraint.reservation_action_withdrawal_policy import (
    preserve_withdrawn_reservation_inquiry,
    recover_wrong_reservation_action,
)
from experiments.release_schema_constraint.reservation_alternative_selection_runner import (
    PROTOCOL as MODEL_REFERENCE,
)
from experiments.release_schema_constraint.reservation_cross_sentence_runner import (
    run_dialogue_with_hook,
)
from experiments.release_schema_constraint.reservation_inquiry_withdrawal_runner import _hw_hook
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from experiments.release_schema_constraint.reservation_transition_runner import run_frozen_block
from experiments.release_schema_constraint.reservation_validation_failures_policy import (
    recover_validation_failure,
)
from experiments.release_schema_constraint.runner import ROOT, digest_bytes

PROTOCOL = Path(__file__).with_name("protocol_reservation_action_withdrawal_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_action_withdrawal_reviewed.v1.json"
ARMS = ("baseline", "action_recovery", "withdrawal_scope", "combined")


def scheduled_dialogues(cases, block):
    if type(block) is not int or not 0 <= block < 4:
        raise ValueError("VR case block must be 0 through 3")
    start = block * 6
    return [
        (ARMS[(index + offset) % len(ARMS)], case)
        for index, case in enumerate(cases[start : start + 6], start)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed, encoded, protocol):
    from experiments.release_schema_constraint.reservation_action_withdrawal_aggregate import (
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


def _vr_hook(module, arm, record, *, extra_recovery=None, precheck=None):
    withdrawal = arm in {"withdrawal_scope", "combined"}
    action = arm in {"action_recovery", "combined"}

    def fallback(operation, state, utterance, options, raw, error):
        if withdrawal:
            held = preserve_withdrawn_reservation_inquiry(operation, state, utterance, options, raw)
            if held is not None:
                return held
        previous = recover_validation_failure(
            operation,
            state,
            utterance,
            options,
            raw,
            error,
            field_conflict=True,
            inquiry_evidence=True,
        )
        if previous is not None or not action:
            return previous
        recovered = recover_wrong_reservation_action(
            operation,
            state,
            utterance,
            options,
            raw,
            error,
            existing=record["request"]["scenarioState"],
        )
        if recovered is None and extra_recovery is not None:
            return extra_recovery(operation, state, utterance, options, raw, error)
        return recovered

    return _hw_hook(
        module,
        "withdrawal_guard",
        record,
        precheck=precheck,
        fallback=fallback,
        extra_hold_guard=preserve_withdrawn_reservation_inquiry if withdrawal else None,
    )


def run_dialogue(client, provider, arm, case, seed):
    if arm not in ARMS:
        raise ValueError(f"Unsupported VR condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _vr_hook)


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
