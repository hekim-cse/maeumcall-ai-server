"""Measure hospital hold intent recovery against the QH24 recovery path."""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from experiments.release_schema_constraint.reservation_alternative_selection_runner import (
    PROTOCOL as MODEL_REFERENCE,
)
from experiments.release_schema_constraint.reservation_alternative_selection_runner import (
    _at_hook,
)
from experiments.release_schema_constraint.reservation_cross_sentence_runner import (
    run_dialogue_with_hook,
)
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from experiments.release_schema_constraint.reservation_transition_runner import run_frozen_block
from experiments.release_schema_constraint.runner import ROOT, digest_bytes

PROTOCOL = Path(__file__).with_name("protocol_reservation_hospital_502_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_hospital_502_reviewed.v1.json"
ARMS = ("baseline", "hold_recovery")


def scheduled_dialogues(cases, block):
    if type(block) is not int or not 0 <= block < 3:
        raise ValueError("HZ case block must be 0 through 2")
    start = block * 6
    return [
        (ARMS[(index + offset) % len(ARMS)], case)
        for index, case in enumerate(cases[start : start + 6], start)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed, encoded, protocol):
    from experiments.release_schema_constraint.reservation_hospital_502_aggregate import (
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


def _hz_hook(
    module, arm, record, *, hold_guard=None, additional_lookup=None, fallback=None, precheck=None
):
    from experiments.release_schema_constraint.reservation_hospital_502_policy import (
        recover_hospital_hold_intent,
    )
    from experiments.release_schema_constraint.reservation_other_time_intent_policy import (
        recover_other_time_intent,
    )
    from experiments.release_schema_constraint.reservation_reask_hold_policy import (
        guard_reask_hold,
    )

    def recover(operation, state, utterance, options, raw, error):
        current = recover_other_time_intent(operation, state, utterance, options, raw, error)
        if current is not None:
            return current
        current = recover_hospital_hold_intent(
            operation, state, utterance, options, raw, error, additional_lookup=additional_lookup
        )
        if current is None and fallback is not None:
            return fallback(operation, state, utterance, options, raw, error)
        return current

    return _at_hook(
        module,
        "recovery_only",
        record,
        precheck=precheck,
        additional_recovery=recover if arm == "hold_recovery" else recover_other_time_intent,
        hold_guard=guard_reask_hold if hold_guard is None else hold_guard,
    )


def run_dialogue(client, provider, arm, case, seed):
    if arm not in ARMS:
        raise ValueError(f"Unsupported HZ condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _hz_hook)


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
