"""Run the frozen EC/EH reservation ablation with the existing local Kanana."""

from __future__ import annotations

import argparse
from copy import deepcopy
from functools import partial
from pathlib import Path

from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    apply_correction_honorific_evidence,
    recover_explicit_correction,
)
from experiments.release_schema_constraint.reservation_cross_sentence_runner import (
    PROTOCOL as MODEL_REFERENCE,
)
from experiments.release_schema_constraint.reservation_cross_sentence_runner import (
    _validator_hook,
    run_dialogue_with_hook,
)
from experiments.release_schema_constraint.reservation_transition_runner import run_frozen_block
from experiments.release_schema_constraint.runner import ROOT, digest_bytes

PROTOCOL = Path(__file__).with_name("protocol_reservation_correction_honorific_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_correction_honorific_reviewed.v1.json"
ARMS = ("baseline", "correction_only", "honorific_only", "combined")
BLOCK_SIZE = 6
BLOCK_COUNT = 4


def scheduled_dialogues(cases, block: int):
    if type(block) is not int or not 0 <= block < BLOCK_COUNT:
        raise ValueError("EC/EH case block must be 0 through 3")
    start = block * BLOCK_SIZE
    return [
        (ARMS[(index + offset) % len(ARMS)], case)
        for index, case in enumerate(cases[start : start + BLOCK_SIZE], start)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed, encoded, protocol):
    from experiments.release_schema_constraint.reservation_correction_honorific_aggregate import (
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


def _variant_hook(module, arm, record, *, proven_recovery=None, native_guard=None):
    if arm == "baseline":
        return _validator_hook(module, "both", record)
    explicit = arm in {"correction_only", "combined"}
    return _validator_hook(
        module,
        "both",
        record,
        proven_recovery=proven_recovery,
        native_guard=native_guard,
        extra_recovery=recover_explicit_correction if explicit else None,
        field_evidence=partial(
            apply_correction_honorific_evidence,
            explicit_correction=explicit,
            normalize_designer=arm in {"honorific_only", "combined"},
        ),
    )


def run_dialogue(client, provider, arm, case, seed):
    if arm not in ARMS:
        raise ValueError(f"Unsupported EC/EH condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _variant_hook)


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
