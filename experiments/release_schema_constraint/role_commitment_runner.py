"""Run one fixed offline block of the RC16 role and commitment comparison."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from experiments.release_schema_constraint import hierarchy_runner
from experiments.release_schema_constraint.hierarchy_fields import fixed_proposals
from experiments.release_schema_constraint.role_commitment_fields import role_commitment_messages
from experiments.release_schema_constraint.runner import digest_bytes

ROOT = hierarchy_runner.ROOT
PROTOCOL = Path(__file__).with_name("protocol_reservation_role_commitment_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_role_commitment_reviewed.v1.json"
ARMS = ("baseline", "role_only", "certainty_only", "both")
CHECKPOINTS = tuple(f"RC{i:02d}" for i in range(1, 17))
SOURCE_FILES = {
    "runner_source_sha256": "experiments/release_schema_constraint/role_commitment_runner.py",
    "role_commitment_fields.py_sha256": "experiments/release_schema_constraint/role_commitment_fields.py",
    "hierarchy_runner.py_sha256": "experiments/release_schema_constraint/hierarchy_runner.py",
    "hierarchy_fields.py_sha256": "experiments/release_schema_constraint/hierarchy_fields.py",
    "alphabet_source_sha256": "experiments/release_schema_constraint/alphabet.py",
    "provider_source_sha256": "llm/huggingface_provider.py",
    "config_source_sha256": "core/config.py",
}
_FOCUSED_STAGES = {
    "baseline": frozenset(),
    "role_only": frozenset({"fit"}),
    "certainty_only": frozenset({"certainty"}),
    "both": frozenset({"fit", "certainty"}),
}
_RUNTIME_PINS = (
    "model_name",
    "model_revision",
    "model_weight_sha256",
    "model_artifact_sha256",
    "max_new_tokens",
    "software",
    "runtime",
)


def fixed_schedule(cases, protocol, case_block):
    """Apply the global cyclic order and select the four cases for this process."""
    if (
        tuple(protocol["arms"]) != ARMS
        or tuple(protocol["checkpoints"]) != CHECKPOINTS
        or tuple(case["id"] for case in cases) != CHECKPOINTS
        or protocol["block_size"] != 4
        or protocol["block_count"] != 4
        or type(case_block) is not int
        or not 0 <= case_block < 4
    ):
        raise ValueError("Unexpected RC16 frozen cohort or block")
    start = case_block * 4
    return [
        (ARMS[(case_index + arm_position) % len(ARMS)], case)
        for case_index, case in enumerate(cases[start : start + 4], start)
        for arm_position in range(len(ARMS))
    ]


def _validate_reviewed(reviewed, protocol):
    cases = reviewed["cases"]
    if reviewed.get("approval_status") != "approved" or any(
        case.get("approval_status") != "approved" for case in cases
    ):
        raise ValueError("RC16 dataset and all cases must be approved")
    fixed_schedule(cases, protocol, 0)
    counts: Counter[str] = Counter()
    for case in cases:
        fixed_proposals(case)
        expected = dict(case["prior"]["fields"])
        for proposal in case["proposals"]:
            decision = proposal.get("decision")
            if (
                decision not in {"A", "R", "H"}
                or proposal.get("fit") is not (decision != "R")
                or "certainty" not in proposal
                or proposal["certainty"] is not (None if decision == "R" else decision == "A")
            ):
                raise ValueError(f"Inconsistent RC16 gold labels for {case['id']}")
            counts[decision] += 1
            if decision == "A":
                expected[proposal["field"]] = proposal["value"]
        if case.get("expected_fields_if_approved") != expected:
            raise ValueError(f"Inconsistent RC16 state projection for {case['id']}")
    if counts != {"A": 8, "R": 8, "H": 8}:
        raise ValueError("RC16 requires eight approved proposals per decision")
    return cases


def run_case(
    case: dict[str, Any], arm: str, case_block: int, completion: hierarchy_runner.Completion
) -> dict[str, Any]:
    if arm not in _FOCUSED_STAGES:
        raise ValueError("Unknown role and commitment arm")
    focused_stages = _FOCUSED_STAGES[arm]

    def build_messages(operation, state, prior_fields, user_message, proposals, stage):
        return role_commitment_messages(
            operation,
            state,
            prior_fields,
            user_message,
            proposals,
            stage,
            focused=stage in focused_stages,
        )

    row = hierarchy_runner.run_case(
        case, "binary_cascade", case_block, completion, message_builder=build_messages
    )
    row["arm"] = arm
    return row


def run(args: argparse.Namespace) -> None:
    checkout = hierarchy_runner._clean_checkout()
    protocol_path = args.protocol.resolve()
    if protocol_path != PROTOCOL.resolve():
        raise ValueError("Only the frozen RC16 protocol is supported")
    protocol_bytes = protocol_path.read_bytes()
    protocol = json.loads(protocol_bytes)
    reference = json.loads(hierarchy_runner.PROTOCOL.read_bytes())
    if any(protocol.get(key) != reference[key] for key in _RUNTIME_PINS):
        raise ValueError("RC16 model and runtime must match the frozen HB16 reference")
    reviewed_bytes = REVIEWED.read_bytes()
    reviewed_sha = digest_bytes(reviewed_bytes)
    if reviewed_sha != protocol["reviewed_dataset_sha256"]:
        raise ValueError("Reviewed RC16 dataset hash mismatch")
    cases = _validate_reviewed(json.loads(reviewed_bytes), protocol)
    hierarchy_runner._run_frozen_block(
        args,
        protocol,
        fixed_schedule(cases, protocol, args.case_block),
        checkout=checkout,
        source_evidence={
            "protocol_sha256": digest_bytes(protocol_bytes),
            "reviewed_dataset_sha256": reviewed_sha,
            **{key: digest_bytes((ROOT / path).read_bytes()) for key, path in SOURCE_FILES.items()},
        },
        case_runner=run_case,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-block", type=int, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
