"""Verify and score the QH24 reservation hold experiment archive."""

from __future__ import annotations

import argparse
from pathlib import Path

from experiments.release_schema_constraint import reservation_alternative_selection_aggregate as at
from experiments.release_schema_constraint import reservation_other_time_intent_aggregate as ot
from experiments.release_schema_constraint.aggregate_free_text_blocks import _require, _same
from experiments.release_schema_constraint.hierarchy_metrics import _rate
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    SCENARIOS,
    ReplayCohort,
    _replay_archive,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_reask_hold_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_reask_hold_v1.json")
ARMS = ("baseline", "hold_guard")
KINDS = ("hold", "hold", "withdrawal", "hold", "off_list", "direct")
CASE_IDS = tuple(f"QH{index:02d}" for index in range(1, 25))
_HOLD_REASONS = frozenset(
    {"reask_hold_withdrawal", "reask_hold_offered_check", "reask_hold_third_party"}
)
_INQUIRY_STATES = frozenset({"suggest_alternative", "collecting_reservation_info"})
_COHORT = ReplayCohort("QH", ARMS, KINDS, frozenset())


def validate_reviewed_protocol(dataset, protocol, data_hash):
    """Require the approved QH24 contrasts and their native checkpoints."""
    cases = dataset["cases"]
    allocation = [
        (scenario, kind, "start_time" if scenario == "study_room" else "time")
        for scenario in SCENARIOS
        for kind in KINDS
    ]
    _require(
        dataset["approval_status"] == "approved"
        and all(case["approval_status"] == "approved" for case in cases)
        and tuple(case["id"] for case in cases) == CASE_IDS
        and [(case["scenario"], case["kind"], case["target_field"]) for case in cases]
        == allocation,
        "Expected the approved QH24 allocation and target fields",
    )
    _require(
        _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 6])
        and _same(protocol["checkpoints"], [[case_id, 1] for case_id in CASE_IDS])
        and protocol["reviewed_dataset_sha256"] == data_hash,
        "Approved QH24 review, hash or schedule drift",
    )
    for case in cases:
        initial = case["initial"]
        fields = initial["fields"]
        target = case["target_field"]
        options = initial["alternative_times"]
        _require(
            initial["conversation_state"] == "reservation_unavailable"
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


def _transition_rates(turns):
    observed = sum(turn["observed"] for turn in turns)
    successes = sum(turn["checkpoint_matches"] for turn in turns)
    return {
        "planned": len(turns),
        "observed": observed,
        "normal_rate": _rate(successes, len(turns)),
        "normal_rate_observed": _rate(successes, observed),
    }


def _summarize(rows, cases):
    summary = ot._summarize(rows, cases)
    indexed = {row["case_id"]: row for row in rows}
    turns, holds, withdrawals, positives = [], [], [], []
    guard_interventions = 0
    for case, dialogue in zip(cases, summary["cases"], strict=True):
        (turn,) = dialogue["turns"]
        turns.append(turn)
        row = indexed[case["id"]]
        reason = row["recovery_reason"]
        turn["hold_guard_reason"] = reason if reason in _HOLD_REASONS else None
        guard_interventions += turn["hold_guard_reason"] is not None
        if turn["objective"] != "hold":
            positives.append(turn)
            continue
        if turn["observed"]:
            body = row["response"]
            actual = body["scenarioState"]
            turn["false_inquiry"] |= (
                body["conversationState"] in _INQUIRY_STATES
                or actual.get("conversation_state") in _INQUIRY_STATES
            )
            turn["checkpoint_matches"] &= not turn["false_inquiry"]
        dialogue["success"] = turn["checkpoint_matches"]
        holds.append(turn)
        if case["kind"] == "withdrawal":
            withdrawals.append(turn)
    transition = _transition_rates(turns)
    summary.update(
        transition=transition,
        positive_transition=_transition_rates(positives),
        dialogue_success_rate=transition["normal_rate"],
        hold=ot._summarize_holds(holds),
        withdrawal=ot._summarize_holds(withdrawals),
        hold_guard_interventions=guard_interventions,
        unobserved_turns=len(turns) - transition["observed"],
    )
    return summary


def _check_stage(row, arm, case, turn):
    if row["recovery_reason"] in _HOLD_REASONS:
        _require(
            row["http_status"] == 200 and arm == "hold_guard",
            f"{arm}/{case['id']}/{turn}: invalid hold guard diagnostics",
        )
        row = {**row, "recovery_reason": None}
    # Both QH arms include the OT intent repair and the AT server recovery.
    ot._check_stage(row, "intent_recovery", case, turn)


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Reproduce the whole cohort and each scenario without provider calls."""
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
