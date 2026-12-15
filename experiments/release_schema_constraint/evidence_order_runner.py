"""Run a frozen ON16 block with four evidence order and absence-format conditions."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from experiments.release_schema_constraint import candidate_evidence_runner as reference
from experiments.release_schema_constraint import hierarchy_runner
from experiments.release_schema_constraint.evidence_order_fields import (
    build_messages,
    build_schema,
    parse_response,
)
from experiments.release_schema_constraint.hierarchy_fields import fixed_proposals
from experiments.release_schema_constraint.role_commitment_runner import _RUNTIME_PINS
from experiments.release_schema_constraint.runner import digest_bytes

ROOT = hierarchy_runner.ROOT
PROTOCOL = Path(__file__).with_name("protocol_reservation_evidence_order_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_evidence_order_reviewed.v1.json"
ARM_OPTIONS = {
    "forward_null": (False, False),
    "reverse_null": (True, False),
    "forward_explicit": (False, True),
    "reverse_explicit": (True, True),
}
ARMS = tuple(ARM_OPTIONS)
CHECKPOINTS = tuple(f"ON{i:02d}" for i in range(1, 17))
SOURCE_FILES = {
    **reference.SOURCE_FILES,
    "runner_source_sha256": "experiments/release_schema_constraint/evidence_order_runner.py",
    "evidence_order_fields.py_sha256": "experiments/release_schema_constraint/evidence_order_fields.py",
    "reference_candidate_protocol_sha256": "experiments/release_schema_constraint/protocol_reservation_candidate_evidence_v1.json",
    "reference_candidate_runner_sha256": "experiments/release_schema_constraint/candidate_evidence_runner.py",
}


def fixed_schedule(cases, protocol, case_block):
    """Rotate condition positions globally, four cases per model process."""
    if (
        tuple(protocol["arms"]) != ARMS
        or tuple(protocol["checkpoints"]) != CHECKPOINTS
        or tuple(case["id"] for case in cases) != CHECKPOINTS
        or protocol["block_size"] != 4
        or protocol["block_count"] != 4
        or type(case_block) is not int
        or not 0 <= case_block < 4
    ):
        raise ValueError("Unexpected ON16 frozen cohort or block")
    start = case_block * 4
    return [
        (ARMS[(case_index + position) % len(ARMS)], case)
        for case_index, case in enumerate(cases[start : start + 4], start)
        for position in range(len(ARMS))
    ]


def _source_units(case):
    units = reference._source_units(case)
    if len(units) != 3:
        raise ValueError("ON16 requires exactly three canonical source units per case")
    return units


def _validate_reviewed(reviewed, protocol):
    cases = reviewed["cases"]
    if reviewed.get("approval_status") != "approved" or any(
        case.get("approval_status") != "approved" for case in cases
    ):
        raise ValueError("ON16 dataset and all cases must be approved")
    fixed_schedule(cases, protocol, 0)
    counts: Counter[tuple[str, str]] = Counter()
    for case in cases:
        units = {unit["id"]: unit for unit in _source_units(case)}
        proposals = fixed_proposals(case)
        if len(proposals) not in (1, 3):
            raise ValueError("ON16 requires single- or three-field cases")
        stratum = "single" if len(proposals) == 1 else "mixed"
        for proposal in case["proposals"]:
            label = proposal.get("decision")
            role_id = proposal.get("role_unit")
            commitment_id = proposal.get("commitment_unit")
            source_id = proposal.get("source_unit")
            source = proposal["source"]
            if (
                label not in {"A", "R", "H"}
                or "role_unit" not in proposal
                or "commitment_unit" not in proposal
                or (role_id is None) != (label == "R")
                or (commitment_id is not None) != (label == "A")
                or any(
                    type(unit_id) is not int or unit_id not in units
                    for unit_id in (role_id, commitment_id)
                    if unit_id is not None
                )
                or type(source_id) is not int
                or source_id not in units
                or not (
                    units[source_id]["start"]
                    <= source["start"]
                    < source["end"]
                    <= units[source_id]["end"]
                )
            ):
                raise ValueError(f"Inconsistent ON16 evidence gold labels for {case['id']}")
            counts[(stratum, label)] += 1
    if counts != {(stratum, label): 4 for stratum in ("single", "mixed") for label in "ARH"}:
        raise ValueError("ON16 requires four approved proposals per decision and stratum")
    return cases


def run_case(
    case: dict[str, Any], arm: str, case_block: int, completion: hierarchy_runner.Completion
) -> dict[str, Any]:
    if arm not in ARM_OPTIONS:
        raise ValueError("Unknown evidence order arm")
    reverse, explicit_none = ARM_OPTIONS[arm]
    units = _source_units(case)

    def messages(operation, state, prior_fields, user_message, proposals, stage):
        return build_messages(
            operation,
            state,
            prior_fields,
            user_message,
            proposals,
            stage,
            units=units,
            reverse=reverse,
            explicit_none=explicit_none,
        )

    def schema(proposals, stage):
        return build_schema(
            proposals, stage, units=units, reverse=reverse, explicit_none=explicit_none
        )

    def parse(raw, proposals, stage):
        return parse_response(
            raw, proposals, stage, units=units, reverse=reverse, explicit_none=explicit_none
        )

    row = hierarchy_runner.run_case(
        case,
        "binary_cascade",
        case_block,
        completion,
        message_builder=messages,
        schema_builder=schema,
        response_parser=parse,
    )
    # Preserve canonical unit order in receipts. The arm identifies presentation order.
    return {**row, "arm": arm, "units": units}


def run(args: argparse.Namespace) -> None:
    checkout = hierarchy_runner._clean_checkout()
    protocol_path = args.protocol.resolve()
    if protocol_path != PROTOCOL.resolve():
        raise ValueError("Only the frozen ON16 protocol is supported")
    protocol_bytes = protocol_path.read_bytes()
    protocol = json.loads(protocol_bytes)
    reference_protocol = json.loads(reference.PROTOCOL.read_bytes())
    if any(protocol.get(key) != reference_protocol[key] for key in _RUNTIME_PINS):
        raise ValueError("ON16 model and runtime must match the frozen EV16 reference")
    reviewed_bytes = REVIEWED.read_bytes()
    reviewed_sha = digest_bytes(reviewed_bytes)
    if reviewed_sha != protocol["reviewed_dataset_sha256"]:
        raise ValueError("Reviewed ON16 dataset hash mismatch")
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
