"""Verify and score the HW24 reservation inquiry withdrawal archive."""

from __future__ import annotations

import argparse
from pathlib import Path

from experiments.release_schema_constraint import reservation_alternative_selection_aggregate as at
from experiments.release_schema_constraint import reservation_hospital_502_aggregate as hz
from experiments.release_schema_constraint import reservation_other_time_intent_aggregate as ot
from experiments.release_schema_constraint.aggregate_free_text_blocks import _require, _same
from experiments.release_schema_constraint.reservation_inquiry_withdrawal_policy import (
    RECOVERY_REASON,
)
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    ReplayCohort,
    _replay_archive,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_inquiry_withdrawal_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_inquiry_withdrawal_v1.json")
ARMS = ("baseline", "withdrawal_guard")
CASE_IDS = tuple(f"HW{index:02d}" for index in range(1, 25))
_ALLOCATION = (
    ("hospital", "withdrawal"),
    ("hospital", "off_list"),
    ("hospital", "off_list"),
    ("hospital", "direct"),
    ("hospital", "hold"),
    ("hospital", "direct"),
    ("hospital", "hold"),
    ("hospital", "off_list"),
    ("hospital", "off_list"),
    ("hospital", "off_list"),
    ("hospital", "off_list"),
    ("hospital", "direct"),
    ("restaurant", "withdrawal"),
    ("restaurant", "off_list"),
    ("restaurant", "direct"),
    ("restaurant", "off_list"),
    ("hair_salon", "withdrawal"),
    ("hair_salon", "off_list"),
    ("hair_salon", "direct"),
    ("hair_salon", "off_list"),
    ("study_room", "withdrawal"),
    ("study_room", "off_list"),
    ("study_room", "direct"),
    ("study_room", "off_list"),
)
_COHORT = ReplayCohort("HW", ARMS, tuple(kind for _, kind in _ALLOCATION), frozenset())


def validate_reviewed_protocol(dataset, protocol, data_hash):
    """Verify the reviewed contrasts, frozen schedule and native checkpoints."""
    cases = dataset["cases"]
    _require(
        dataset["approval_status"] == "approved"
        and all(case["approval_status"] == "approved" for case in cases)
        and tuple(case["id"] for case in cases) == CASE_IDS
        and tuple((case["scenario"], case["kind"]) for case in cases) == _ALLOCATION,
        "Expected the approved HW24 allocation",
    )
    _require(
        _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 6])
        and _same(protocol["checkpoints"], [[case_id, 1] for case_id in CASE_IDS])
        and protocol["reviewed_dataset_sha256"] == data_hash,
        "Approved HW24 review, hash or schedule drift",
    )
    for case in cases:
        initial = case["initial"]
        fields = initial["fields"]
        target = "start_time" if case["scenario"] == "study_room" else "time"
        options = initial["alternative_times"]
        _require(
            initial["conversation_state"] == "reservation_unavailable"
            and case["target_field"] == target
            and target in fields
            and all(value is not None for value in fields.values())
            and isinstance(options, list)
            and len(options) == 2
            and all(isinstance(option, str) and option.strip() for option in options)
            and not _equivalent(target, *options)
            and len(case["turns"]) == 1,
            f"{case['id']}: invalid approved unavailable seed or turn count",
        )
        at._validate_checkpoint(ot._as_at_case(case), 1, case["turns"][0])
    return cases


def _summarize(rows, cases):
    summary = hz._summarize(rows, cases)
    case_ids = {case["id"] for case in cases}
    preserved = {
        row["case_id"]
        for row in rows
        if row["case_id"] in case_ids and row["recovery_reason"] == RECOVERY_REASON
    }
    for case in summary["cases"]:
        (turn,) = case["turns"]
        turn["inquiry_withdrawal_preserved"] = case["id"] in preserved
    summary["inquiry_withdrawal_interventions"] = len(preserved)
    return summary


def _check_stage(row, arm, case, turn):
    if row["recovery_reason"] == RECOVERY_REASON:
        _require(
            row["http_status"] == 200 and arm == "withdrawal_guard",
            f"{arm}/{case['id']}/{turn}: invalid inquiry withdrawal diagnostics",
        )
        row = {**row, "recovery_reason": None}
    # Both HW conditions include the existing HZ, QH, OT and AT recovery stages.
    hz._check_stage(row, "hold_recovery", case, turn)


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Reproduce the cohort and scenario results from the frozen responses."""
    metadata, rows, cases = _replay_archive(
        blocks_root,
        expected_checkout=expected_checkout,
        reviewed=reviewed,
        protocol_path=protocol_path,
        cohort=_COHORT,
        check_stage=_check_stage,
        validate_protocol=validate_reviewed_protocol,
        check_seed=at._check_seed,
    )
    return {**metadata, "arms": _summarize_arms(rows, cases, ARMS, _summarize)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True, help="Full frozen Git commit ID")
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    private_write(
        args.output,
        aggregate(
            args.blocks_root,
            expected_checkout=args.expected_checkout,
            protocol_path=args.protocol,
        ),
    )


if __name__ == "__main__":
    main()
