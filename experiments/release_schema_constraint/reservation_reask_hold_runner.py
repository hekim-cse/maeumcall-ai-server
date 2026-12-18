"""Measure a hold guard against the existing reservation recovery path."""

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

PROTOCOL = Path(__file__).with_name("protocol_reservation_reask_hold_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_reask_hold_reviewed.v1.json"
ARMS = ("baseline", "hold_guard")


def scheduled_dialogues(cases, block):
    if type(block) is not int or not 0 <= block < 4:
        raise ValueError("QH case block must be 0 through 3")
    start = block * 6
    return [
        (ARMS[(index + offset) % len(ARMS)], case)
        for index, case in enumerate(cases[start : start + 6], start)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed, encoded, protocol):
    from experiments.release_schema_constraint.reservation_reask_hold_aggregate import (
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


def _qh_hook(module, arm, record):
    from experiments.release_schema_constraint.reservation_other_time_intent_policy import (
        recover_other_time_intent,
    )
    from experiments.release_schema_constraint.reservation_reask_hold_policy import (
        guard_reask_hold,
    )

    return _at_hook(
        module,
        "recovery_only",
        record,
        additional_recovery=recover_other_time_intent,
        hold_guard=guard_reask_hold if arm == "hold_guard" else None,
    )


def run_dialogue(client, provider, arm, case, seed):
    if arm not in ARMS:
        raise ValueError(f"Unsupported QH condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _qh_hook)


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
