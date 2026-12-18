"""Replay the approved OT24 archive and score other-time intent recovery."""

from __future__ import annotations

import argparse
from pathlib import Path

from experiments.release_schema_constraint import reservation_alternative_selection_aggregate as at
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

REVIEWED = ROOT / "evals/release_dialogue/reservation_other_time_intent_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_other_time_intent_v1.json")
ARMS = ("baseline", "intent_recovery")
KINDS = ("off_list", "off_list_distractor", "direct", "hold", "withdrawal", "hold")
CASE_IDS = tuple(f"OT{index:02d}" for index in range(1, 25))
RECOVERY_REASON = "other_time_intent_recovered"
_COHORT = ReplayCohort("OT", ARMS, KINDS, frozenset())


def _as_at_case(case):
    if case["kind"] == "withdrawal":
        return {**case, "kind": "hold"}
    return case


def validate_reviewed_protocol(dataset, protocol, data_hash):
    """Verify approved one-turn cases, their native state targets and the frozen schedule."""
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
        "Expected the approved OT24 case order and target fields",
    )
    _require(
        _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 6])
        and _same(protocol["checkpoints"], [[case_id, 1] for case_id in CASE_IDS])
        and protocol["reviewed_dataset_sha256"] == data_hash,
        "Approved OT24 review, hash or schedule drift",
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
        at._validate_checkpoint(_as_at_case(case), 1, case["turns"][0])
    return cases


def _score_hold_supplement(case, row, turn):
    """Separate false inquiry routing from wrong slot approval and other hold mutations."""
    body = row["response"]
    actual = body["scenarioState"]
    incoming = row["request"]["scenarioState"]
    false_inquiry = actual.get("user_action") == "ask_other_time" or (
        case["scenario"] == "hospital"
        and "suggest_alternative" in (actual.get("conversation_state"), body["conversationState"])
    )
    changes = set(turn["wrong_update_fields"])
    changes.update(
        key
        for key in ("availability_reason", "availability_message_hint")
        if not _same(actual.get(key), incoming.get(key))
    )
    # Detect incorrect inquiry routing even when the observed fields happen to
    # be unchanged. Count actual field/state mutations separately.
    turn["false_inquiry"] = false_inquiry
    turn["false_approval"] = at._off_list_approved(body, actual)
    turn["wrong_update_fields"] = sorted(changes)
    turn["checkpoint_matches"] &= not (false_inquiry or turn["false_approval"] or changes)


def _summarize_holds(turns):
    planned = len(turns)
    observed = sum(turn["observed"] for turn in turns)
    mutations = sum(bool(turn["wrong_update_fields"]) for turn in turns)
    wrong_inquiries = sum(turn["false_inquiry"] for turn in turns)
    approvals = sum(turn["false_approval"] for turn in turns)
    return {
        "planned": planned,
        "observed": observed,
        "safe_checkpoint_rate": _rate(sum(turn["checkpoint_matches"] for turn in turns), planned),
        "false_update_rate": _rate(mutations, planned),
        "false_update_rate_observed": _rate(mutations, observed),
        "false_inquiry_rate": _rate(wrong_inquiries, planned),
        "false_inquiry_rate_observed": _rate(wrong_inquiries, observed),
        "false_approval_rate": _rate(approvals, planned),
        "false_approval_rate_observed": _rate(approvals, observed),
    }


def _summarize(rows, cases):
    """Preserve the AT metrics and add OT-only withdrawal, routing and repair diagnostics."""
    summary = at._summarize(rows, [_as_at_case(case) for case in cases])
    indexed = {row["case_id"]: row for row in rows}
    holds, withdrawals, nonselections = [], [], []
    repairs = {"selection": 0, "off_list": 0, "hold": 0}
    for case, dialogue in zip(cases, summary["cases"], strict=True):
        dialogue["kind"] = case["kind"]
        (turn,) = dialogue["turns"]
        row = indexed[case["id"]]
        objective = turn["objective"]
        turn["false_inquiry"] = False
        turn["intent_repaired"] = row["recovery_reason"] == RECOVERY_REASON
        repairs[objective] += int(turn["intent_repaired"])
        if objective != "selection":
            nonselections.append(turn)
        if objective == "hold":
            if turn["observed"]:
                _score_hold_supplement(case, row, turn)
            dialogue["success"] = turn["checkpoint_matches"]
            holds.append(turn)
            if case["kind"] == "withdrawal":
                withdrawals.append(turn)

    approvals = sum(turn["false_approval"] for turn in nonselections)
    observed = sum(turn["observed"] for turn in nonselections)
    summary.update(
        hold=_summarize_holds(holds),
        withdrawal=_summarize_holds(withdrawals),
        nonselection={
            "planned": len(nonselections),
            "observed": observed,
            "false_approval_rate": _rate(approvals, len(nonselections)),
            "false_approval_rate_observed": _rate(approvals, observed),
        },
        intent_repairs=repairs,
        dialogue_success_rate=_rate(
            sum(dialogue["success"] for dialogue in summary["cases"]), len(cases)
        ),
    )
    return summary


def _check_stage(row, arm, case, turn):
    if row["recovery_reason"] == RECOVERY_REASON:
        _require(
            row["http_status"] == 200 and arm == "intent_recovery",
            f"{arm}/{case['id']}/{turn}: invalid other-time intent repair diagnostics",
        )
        row = {**row, "recovery_reason": None}
    # Both OT arms share the complete AT server-recovery baseline.
    at._check_stage(row, "recovery_only", case, turn)


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Validate and score the supplied OT24 archive without provider calls."""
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
