"""Run the approved EV16 evidence-selection experiment with the fixed local model."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from experiments.release_schema_constraint import hierarchy_runner
from experiments.release_schema_constraint import role_commitment_runner as reference
from experiments.release_schema_constraint.candidate_evidence_fields import (
    build_messages,
    build_schema,
    parse_response,
    project_units,
)
from experiments.release_schema_constraint.hierarchy_fields import fixed_proposals
from experiments.release_schema_constraint.runner import digest_bytes

ROOT = hierarchy_runner.ROOT
PROTOCOL = Path(__file__).with_name("protocol_reservation_candidate_evidence_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_candidate_evidence_reviewed.v1.json"
ARMS = reference.ARMS
CHECKPOINTS = tuple(f"EV{i:02d}" for i in range(1, 17))
EVIDENCE_STAGES = {
    "baseline": frozenset(),
    "role_only": frozenset({"fit"}),
    "certainty_only": frozenset({"certainty"}),
    "both": frozenset({"fit", "certainty"}),
}
SOURCE_FILES = {
    **reference.SOURCE_FILES,
    "runner_source_sha256": "experiments/release_schema_constraint/candidate_evidence_runner.py",
    "candidate_evidence_fields.py_sha256": "experiments/release_schema_constraint/candidate_evidence_fields.py",
    "reference_protocol_sha256": "experiments/release_schema_constraint/protocol_reservation_role_commitment_v1.json",
    "reference_runner_sha256": "experiments/release_schema_constraint/role_commitment_runner.py",
    "semantic_gates.py_sha256": "experiments/release_schema_constraint/semantic_gates.py",
    "selective_fields.py_sha256": "experiments/release_schema_constraint/selective_fields.py",
    "structured_output.py_sha256": "llm/structured_output.py",
}


def fixed_schedule(cases, protocol, case_block):
    """Rotate arm positions globally, then take four cases per model process."""
    if (
        tuple(protocol["arms"]) != ARMS
        or tuple(protocol["checkpoints"]) != CHECKPOINTS
        or tuple(case["id"] for case in cases) != CHECKPOINTS
        or protocol["block_size"] != 4
        or protocol["block_count"] != 4
        or type(case_block) is not int
        or not 0 <= case_block < 4
    ):
        raise ValueError("Unexpected EV16 frozen cohort or block")
    start = case_block * 4
    return [
        (ARMS[(case_index + position) % len(ARMS)], case)
        for case_index, case in enumerate(cases[start : start + 4], start)
        for position in range(len(ARMS))
    ]


def _source_units(case):
    # Keep integer IDs in the journal and string IDs in the model contract.
    return [
        {**unit, "id": int(unit["id"])}
        for unit in project_units(case.get("units"), case["user_message"])
    ]


def _validate_reviewed(reviewed, protocol):
    cases = reviewed["cases"]
    if reviewed.get("approval_status") != "approved" or any(
        case.get("approval_status") != "approved" for case in cases
    ):
        raise ValueError("EV16 dataset and all cases must be approved")
    fixed_schedule(cases, protocol, 0)
    counts: Counter[tuple[str, str]] = Counter()
    for case in cases:
        units = {unit["id"]: unit for unit in _source_units(case)}
        proposals = fixed_proposals(case)
        if len(proposals) not in (1, 3):
            raise ValueError("EV16 requires single- or three-field cases")
        stratum = "single" if len(proposals) == 1 else "mixed"
        for proposal in case["proposals"]:
            label = proposal.get("decision")
            role_id = proposal.get("role_unit")
            certainty_id = proposal.get("commitment_unit")
            source_id = proposal.get("source_unit")
            source = proposal["source"]
            if (
                label not in {"A", "R", "H"}
                or "role_unit" not in proposal
                or "commitment_unit" not in proposal
                or (role_id is None) != (label == "R")
                or (certainty_id is not None) != (label == "A")
                or any(
                    type(unit_id) is not int or unit_id not in units
                    for unit_id in (role_id, certainty_id)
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
                raise ValueError(f"Inconsistent EV16 evidence gold labels for {case['id']}")
            counts[(stratum, label)] += 1
    if counts != {(stratum, label): 4 for stratum in ("single", "mixed") for label in "ARH"}:
        raise ValueError("EV16 requires four approved proposals per decision and stratum")
    return cases


def run_case(
    case: dict[str, Any], arm: str, case_block: int, completion: hierarchy_runner.Completion
) -> dict[str, Any]:
    if arm not in EVIDENCE_STAGES:
        raise ValueError("Unknown candidate evidence arm")
    selected_stages = EVIDENCE_STAGES[arm]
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
            select=stage in selected_stages,
        )

    def schema(proposals, stage):
        return build_schema(proposals, stage, units=units, select=stage in selected_stages)

    def parse(raw, proposals, stage):
        return parse_response(raw, proposals, stage, units=units, select=stage in selected_stages)

    row = hierarchy_runner.run_case(
        case,
        "binary_cascade",
        case_block,
        completion,
        message_builder=messages,
        schema_builder=schema,
        response_parser=parse,
    )
    return {**row, "arm": arm, "units": units}


def run(args: argparse.Namespace) -> None:
    checkout = hierarchy_runner._clean_checkout()
    protocol_path = args.protocol.resolve()
    if protocol_path != PROTOCOL.resolve():
        raise ValueError("Only the frozen EV16 protocol is supported")
    protocol_bytes = protocol_path.read_bytes()
    protocol = json.loads(protocol_bytes)
    reference_protocol = json.loads(reference.PROTOCOL.read_bytes())
    if any(protocol.get(key) != reference_protocol[key] for key in reference._RUNTIME_PINS):
        raise ValueError("EV16 model and runtime must match the frozen RC16 reference")
    reviewed_bytes = REVIEWED.read_bytes()
    reviewed_sha = digest_bytes(reviewed_bytes)
    if reviewed_sha != protocol["reviewed_dataset_sha256"]:
        raise ValueError("Reviewed EV16 dataset hash mismatch")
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
