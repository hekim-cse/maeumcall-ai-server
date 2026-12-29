"""LF24: cross three first-turn evidence checks on top of AQ combined."""

import argparse
import sys
from pathlib import Path

from experiments.release_schema_constraint import as_agent_runner as aq
from experiments.release_schema_constraint import as_field_loss_policy as policy
from experiments.release_schema_constraint import as_first_turn_evidence_runner as eg

REVIEW = eg.ROOT / "docs/portfolio/as_first_turn_field_loss_review.md"
REVIEW_SHA256 = "7b235e4c5026a46894f238157d30f0b75f7e0ce1ab4520792a036b0e4344e557"
ARMS = policy.ARMS


def reviewed_cases():
    return aq.read_labels(REVIEW, REVIEW_SHA256, "LF")[0]


def reviewed_actions():
    return aq.read_labels(REVIEW, REVIEW_SHA256, "LF")[1]


def inputs(protocol):
    return eg.build_inputs(protocol, reviewed_cases())


def schedule(cases):
    # Williams square: balance position and within-case predecessor, not just rotation.
    for index, case in enumerate(cases):
        for offset in (0, 1, 7, 2, 6, 3, 5, 4):
            yield ARMS[(index + offset) % len(ARMS)], case


def first_turn(client, provider, arm, case):
    if arm not in ARMS:
        raise ValueError("Unknown LF24 arm")
    with policy.apply(arm):
        row = aq.first_turn(client, provider, "combined", case)
    return {**row, "arm": arm}


def run(output, expected_checkout):
    eg.run_dataset(output, expected_checkout, sys.modules[__name__])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    run(args.output, args.expected_checkout)
