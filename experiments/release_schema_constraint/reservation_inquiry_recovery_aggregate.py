"""Verify and score the RQ24 inquiry recovery archive."""

from __future__ import annotations

import argparse
from pathlib import Path

from experiments.release_schema_constraint import reservation_action_withdrawal_aggregate as vr
from experiments.release_schema_constraint import reservation_alternative_selection_aggregate as at
from experiments.release_schema_constraint import reservation_other_time_intent_aggregate as ot
from experiments.release_schema_constraint.aggregate_free_text_blocks import _require, _same
from experiments.release_schema_constraint.reservation_inquiry_recovery_policy import (
    COMBINED_REASON,
    EVIDENCE_REASON,
    FIELD_REASON,
)
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    ReplayCohort,
    _replay_archive,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_inquiry_recovery_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_inquiry_recovery_v1.json")
ARMS = ("baseline", "inquiry_evidence", "field_conflict", "combined")
_ALLOWED_ARMS = {
    EVIDENCE_REASON: {"inquiry_evidence", "combined"},
    FIELD_REASON: {"field_conflict", "combined"},
    COMBINED_REASON: {"combined"},
}
CASE_IDS = tuple(f"RQ{index:02d}" for index in range(1, 25))
_FOCUS = (
    "off_list",
    "direct",
    "off_list",
    "withdrawal",
    "off_list",
    "withdrawal",
    "off_list",
    "direct",
)
_CONTROL = _FOCUS[:4]
_ALLOCATION = tuple(
    (scenario, kind)
    for scenario, kinds in (
        ("hospital", _FOCUS),
        ("hair_salon", _FOCUS),
        ("restaurant", _CONTROL),
        ("study_room", _CONTROL),
    )
    for kind in kinds
)
_COHORT = ReplayCohort("RQ", ARMS, tuple(kind for _, kind in _ALLOCATION), frozenset())


def validate_reviewed_protocol(dataset, protocol, data_hash):
    """Verify the reviewed contrasts, frozen schedule and native checkpoints."""
    cases = dataset["cases"]
    _require(
        dataset["approval_status"] == "approved"
        and all(case["approval_status"] == "approved" for case in cases)
        and tuple(case["id"] for case in cases) == CASE_IDS
        and tuple((case["scenario"], case["kind"]) for case in cases) == _ALLOCATION,
        "Expected the approved RQ24 allocation",
    )
    _require(
        _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 6])
        and _same(protocol["checkpoints"], [[case_id, 1] for case_id in CASE_IDS])
        and protocol["reviewed_dataset_sha256"] == data_hash,
        "Approved RQ24 review, hash or schedule drift",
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
    summary = vr._summarize(rows, cases)
    case_ids = {case["id"] for case in cases}
    recovered = {
        row["case_id"]: row["recovery_reason"]
        for row in rows
        if row["case_id"] in case_ids and row["recovery_reason"] in _ALLOWED_ARMS
    }
    for case in summary["cases"]:
        (turn,) = case["turns"]
        turn["inquiry_recovery"] = recovered.get(case["id"])
    summary["inquiry_recoveries"] = {
        reason: list(recovered.values()).count(reason) for reason in _ALLOWED_ARMS
    }
    return summary


def _check_stage(row, arm, case, turn):
    reason = row["recovery_reason"]
    if reason in _ALLOWED_ARMS:
        _require(
            row["http_status"] == 200 and arm in _ALLOWED_ARMS[reason],
            f"{arm}/{case['id']}/{turn}: invalid RQ recovery diagnostics",
        )
        row = {**row, "recovery_reason": None}
    vr._check_stage(row, "combined", case, turn)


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
