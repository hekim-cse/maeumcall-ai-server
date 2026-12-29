"""LR32: first-turn recovery over LF combined."""

import argparse
import sys
from pathlib import Path

from experiments.release_schema_constraint import as_agent_runner as aq
from experiments.release_schema_constraint import as_field_loss_runner as lf
from experiments.release_schema_constraint import as_first_turn_evidence_runner as eg
from experiments.release_schema_constraint import as_recovery_policy as policy

REVIEW = eg.ROOT / "docs/portfolio/as_first_turn_recovery_review.md"
REVIEW_SHA256 = "d343d038710be21eb71bde82fd4083a5496386796af834cc80ecda21ad2f39c0"
ARMS = policy.ARMS


def reviewed_cases():
    return aq.read_labels(REVIEW, REVIEW_SHA256, "LR", count=32)[0]


def reviewed_actions():
    return aq.read_labels(REVIEW, REVIEW_SHA256, "LR", count=32)[1]


def inputs(protocol):
    return eg.build_inputs(protocol, reviewed_cases())


schedule = lf.schedule


def first_turn(client, provider, arm, case):
    if arm not in ARMS:
        raise ValueError("Unknown LR32 arm")
    with policy.apply(arm):
        row = lf.first_turn(client, provider, "ABC", case)
    return {**row, "arm": arm}


def run(output, expected_checkout):
    eg.run_dataset(output, expected_checkout, sys.modules[__name__])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    run(args.output, args.expected_checkout)
