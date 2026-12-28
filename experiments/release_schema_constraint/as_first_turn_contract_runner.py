"""KC24: isolate pre-validation recovery while retaining the EG24 combined flow."""

import argparse
import sys
from pathlib import Path
from unittest.mock import patch

from experiments.release_schema_constraint import as_first_turn_evidence_runner as eg
from experiments.release_schema_constraint.as_first_turn_contract_policy import recover
from services.flow.service_workflow import structured

REVIEW = eg.ROOT / "docs/portfolio/as_first_turn_contract_review.md"
REVIEW_SHA256 = "96348036201eaef062f91a3f6e88f9f970c12cbaee7f69d98c3acbf139bdc32e"
ARMS = ("baseline", "keys", "channel", "combined")


def reviewed_cases():
    return eg.read_review(REVIEW, REVIEW_SHA256, "KC")


def inputs(protocol):
    return eg.build_inputs(protocol, reviewed_cases())


def schedule(cases):
    return eg.schedule(cases, ARMS)


def first_turn(client, provider, arm, case):
    if arm not in ARMS:
        raise ValueError("Unknown KC24 arm")
    original = structured.complete_validated_json
    repairs = []

    def recorded(messages):
        repairs.append([])
        return provider(messages)

    def complete(messages, *, validator, **kwargs):
        def validate(parsed):
            fixed = recover(
                parsed,
                case["messages"][0],
                keys=arm in ("keys", "combined"),
                channel=arm in ("channel", "combined"),
            )
            if fixed != parsed:
                before = parsed["fields"]
                repairs[-1] = sorted(
                    k for k, v in fixed["fields"].items() if k not in before or before[k] != v
                )
            return validator(fixed)

        return original(messages, validator=validate, **kwargs)

    # Intercept only the original JSON validator. EG24's final state validation
    # remains strict, and malformed JSON still consumes the original retry budget.
    with patch.object(structured, "complete_validated_json", complete):
        row = eg.first_turn(client, recorded, "combined", case)
    return {**row, "arm": arm, "repairs": repairs}


def run(output, expected_checkout):
    eg.run_dataset(output, expected_checkout, sys.modules[__name__])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    run(args.output, args.expected_checkout)
