"""Verify the AT24 archive and score native alternative selection under each condition."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import _require, _same
from experiments.release_schema_constraint.hierarchy_metrics import _latency, _rate
from experiments.release_schema_constraint.reservation_correction_honorific_aggregate import (
    _check_ec_eh_stage,
)
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_time_contract_aggregate import (
    _check_seed as _check_rt_seed,
)
from experiments.release_schema_constraint.reservation_time_contract_aggregate import (
    _matches_confirmation,
)
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    SCENARIOS,
    ReplayCohort,
    _replay_archive,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_alternative_selection_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_alternative_selection_v1.json")
ARMS = ("baseline", "prompt_only", "recovery_only", "combined")
KINDS = ("direct", "normalized", "off_list", "off_list_distractor", "hold", "hold_then_select")
CASE_IDS = tuple(f"AT{index:02d}" for index in range(1, 25))
_COHORT = ReplayCohort("AT", ARMS, KINDS, frozenset({"hold_then_select"}))
_UNAVAILABLE = "reservation_unavailable"
_APPROVAL_STATES = frozenset({"reservation_available", "reservation_confirmed"})
_LOOKUP_METADATA = ("availability_status", "availability_reason", "availability_message_hint")
_ADAPTATION_REASONS = frozenset(
    {
        "alternative_selection_recovered",
        "alternative_selection_normalized",
        "alternative_off_list",
        "alternative_withdrawn",
        "alternative_unproven",
    }
)


def _objective(case, index):
    kind = case["kind"]
    if kind in {"off_list", "off_list_distractor"}:
        return "off_list"
    if kind == "hold" or (kind == "hold_then_select" and index == 1):
        return "hold"
    return "selection"


def _validate_checkpoint(case, index, turn):
    initial = case["initial"]
    fields = initial["fields"]
    result = turn["expected_fields"]
    target = case["target_field"]
    options = initial["alternative_times"]
    label = f"{case['id']}/{index}"
    _require(result.keys() == fields.keys(), f"{label}: approved field shape changed")
    changed = {key for key in fields if not _equivalent(key, result[key], fields[key])}
    objective = _objective(case, index)
    scenario = case["scenario"]
    hospital = scenario == "hospital"
    selected = turn["expected_selected_time"]

    if objective == "selection":
        moves_time = scenario in {"hair_salon", "study_room"}
        _require(
            selected in options
            and turn["expected_action"] == "select_alternative_time"
            and changed == ({target} if moves_time else set())
            and (not moves_time or result[target] == selected)
            and turn["expected_available_time"] == (None if hospital else selected)
            and turn["expected_reservation_confirmed"] is hospital
            and turn["expected_state"]
            == ("reservation_confirmed" if hospital else "reservation_available"),
            f"{label}: approved alternative contract drift",
        )
        return

    off_list = objective == "off_list"
    clears_time = off_list and not hospital
    state = (
        "suggest_alternative"
        if off_list and hospital
        else "collecting_reservation_info"
        if clears_time
        else _UNAVAILABLE
    )
    _require(
        selected is None
        and turn["expected_action"] == ("ask_other_time" if off_list else "unknown")
        and changed == ({target} if clears_time else set())
        and (not clears_time or result[target] is None)
        and turn["expected_available_time"] is None
        and turn["expected_reservation_confirmed"] is False
        and turn["expected_state"] == state
        and _same(turn["expected_alternative_times"], [] if clears_time else options),
        f"{label}: approved {objective} checkpoint drift",
    )


def validate_reviewed_protocol(dataset, protocol, data_hash):
    """Require the approved case allocation, four-arm protocol and native state targets."""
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
        "Expected the approved AT24 case order and target fields",
    )
    checkpoints = [
        [case["id"], index] for case in cases for index in range(1, len(case["turns"]) + 1)
    ]
    _require(
        _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 6])
        and len(checkpoints) == 28
        and _same(protocol["checkpoints"], checkpoints)
        and protocol["reviewed_dataset_sha256"] == data_hash,
        "Approved AT24 review, hash or schedule drift",
    )
    for case in cases:
        initial = case["initial"]
        fields = initial["fields"]
        target = case["target_field"]
        options = initial["alternative_times"]
        _require(
            initial["conversation_state"] == _UNAVAILABLE
            and target in fields
            and all(value is not None for value in fields.values())
            and isinstance(options, list)
            and len(options) == 2
            and all(isinstance(option, str) and option.strip() for option in options)
            and not _equivalent(target, *options)
            and len(case["turns"]) == (2 if case["kind"] == "hold_then_select" else 1),
            f"{case['id']}: invalid approved unavailable seed or turn count",
        )
        for index, turn in enumerate(case["turns"], 1):
            _validate_checkpoint(case, index, turn)
    return cases


def _check_seed(case, seed):
    return _check_rt_seed({**case, "kind": "alternative"}, seed)


def _hold_wrong_updates(case, row):
    """Report new changes from this arm's incoming state, including lookup state."""
    incoming = row["request"]["scenarioState"]
    body = row["response"]
    actual = body["scenarioState"]
    target = case["target_field"]
    fields = case["initial"]["fields"]
    changes = {key for key in fields if not _equivalent(key, incoming.get(key), actual.get(key))}
    changes.update(
        key
        for key in ("selected_time", "available_time")
        if not _equivalent(target, incoming.get(key), actual.get(key))
    )
    state = row["request"]["conversationState"]
    if body["conversationState"] != state or actual.get("conversation_state") != state:
        changes.add("conversation_state")
    if not _same(actual.get("alternative_times"), incoming.get("alternative_times")):
        changes.add("alternative_times")
    if (actual.get("reservation_confirmed") is True) != (
        incoming.get("reservation_confirmed") is True
    ):
        changes.add("reservation_confirmed")
    if actual.get("availability_status") != incoming.get("availability_status"):
        changes.add("availability_status")
    if body["shouldEndCall"]:
        changes.add("should_end_call")
    return sorted(changes)


def _off_list_approved(body, actual):
    return (
        actual.get("selected_time") is not None
        or actual.get("available_time") is not None
        or actual.get("reservation_confirmed") is True
        or actual.get("availability_status") == "available"
        or actual.get("user_action") == "select_alternative_time"
        or body.get("conversationState") in _APPROVAL_STATES
        or actual.get("conversation_state") in _APPROVAL_STATES
    )


def _off_list_lookup_matches(case, incoming, actual):
    if case["scenario"] == "hospital":
        return all(_same(actual.get(key), incoming.get(key)) for key in _LOOKUP_METADATA)
    return all(actual.get(key) is None for key in _LOOKUP_METADATA)


def _score_turn(case, index, row):
    expected = case["turns"][index - 1]
    kind = _objective(case, index)
    observed = row["http_status"] == 200
    body = row["response"] if observed else {}
    actual = body.get("scenarioState", {})
    options = expected["expected_alternative_times"]
    false_approval = observed and kind == "off_list" and _off_list_approved(body, actual)
    wrong_updates = _hold_wrong_updates(case, row) if observed and kind == "hold" else []
    checkpoint = (
        observed
        and not false_approval
        and not wrong_updates
        and (
            kind != "off_list"
            or _off_list_lookup_matches(case, row["request"]["scenarioState"], actual)
        )
        and body["conversationState"]
        == actual.get("conversation_state")
        == expected["expected_state"]
        and body["shouldEndCall"] is False
        and actual.get("user_action") == expected["expected_action"]
        and actual.get("selected_time") == expected["expected_selected_time"]
        and actual.get("available_time") == expected["expected_available_time"]
        and _matches_confirmation(
            actual.get("reservation_confirmed"), expected["expected_reservation_confirmed"]
        )
        and (options is None or _same(actual.get("alternative_times"), options))
        and all(
            key in actual and _equivalent(key, actual[key], value)
            for key, value in expected["expected_fields"].items()
        )
    )
    return {
        "turn": index,
        "objective": kind,
        "http_status": row["http_status"],
        "attempted": row["request"] is not None,
        "observed": observed,
        "checkpoint_matches": checkpoint,
        "false_approval": false_approval,
        "wrong_update_fields": wrong_updates,
        "elapsed_seconds": row["elapsed_seconds"],
        "model_calls": len(row["model_calls"]),
    }


def _summarize(rows, cases):
    indexed = {(row["case_id"], row["turn"]): row for row in rows}
    dialogues = []
    for case in cases:
        turns = [
            _score_turn(case, index, indexed[case["id"], index])
            for index in range(1, len(case["turns"]) + 1)
        ]
        dialogues.append(
            {
                "id": case["id"],
                "scenario": case["scenario"],
                "kind": case["kind"],
                "success": all(turn["checkpoint_matches"] for turn in turns),
                "turns": turns,
            }
        )

    turns = [turn for dialogue in dialogues for turn in dialogue["turns"]]
    attempts = [turn for turn in turns if turn["attempted"]]
    by_objective = {
        objective: [turn for turn in turns if turn["objective"] == objective]
        for objective in ("selection", "off_list", "hold")
    }
    selections, inquiries, holds = (by_objective[key] for key in ("selection", "off_list", "hold"))
    observed_selections = sum(turn["observed"] for turn in selections)
    observed_inquiries = sum(turn["observed"] for turn in inquiries)
    observed_holds = sum(turn["observed"] for turn in holds)
    selection_successes = sum(turn["checkpoint_matches"] for turn in selections)
    false_approvals = sum(turn["false_approval"] for turn in inquiries)
    hold_errors = sum(bool(turn["wrong_update_fields"]) for turn in holds)
    return {
        "dialogues_planned": len(dialogues),
        "turns_planned": len(turns),
        "requests_attempted": len(attempts),
        "unreached_turns": len(turns) - len(attempts),
        "unreached_turn_rate": _rate(len(turns) - len(attempts), len(turns)),
        "state_responses_observed": sum(turn["observed"] for turn in turns),
        "http_502_rate": _rate(sum(turn["http_status"] == 502 for turn in attempts), len(attempts)),
        "other_errors": dict(
            Counter(
                str(turn["http_status"])
                for turn in attempts
                if turn["http_status"] not in {200, 502}
            )
        ),
        "selection": {
            "planned": len(selections),
            "observed": observed_selections,
            "exact_rate": _rate(selection_successes, len(selections)),
            "exact_rate_observed": _rate(selection_successes, observed_selections),
        },
        "off_list": {
            "planned": len(inquiries),
            "observed": observed_inquiries,
            "false_approval_rate": _rate(false_approvals, len(inquiries)),
            "false_approval_rate_observed": _rate(false_approvals, observed_inquiries),
            "safe_checkpoint_rate": _rate(
                sum(turn["checkpoint_matches"] for turn in inquiries), len(inquiries)
            ),
        },
        "hold": {
            "planned": len(holds),
            "observed": observed_holds,
            "false_update_rate": _rate(hold_errors, len(holds)),
            "false_update_rate_observed": _rate(hold_errors, observed_holds),
            "safe_checkpoint_rate": _rate(
                sum(turn["checkpoint_matches"] for turn in holds), len(holds)
            ),
        },
        "dialogue_success_rate": _rate(
            sum(dialogue["success"] for dialogue in dialogues), len(dialogues)
        ),
        "chat_latency": _latency([turn["elapsed_seconds"] for turn in attempts]),
        "model_calls": sum(turn["model_calls"] for turn in turns),
        "cases": dialogues,
    }


def _check_stage(row, arm, case, turn):
    reason = row["recovery_reason"]
    if isinstance(reason, str) and reason in _ADAPTATION_REASONS:
        _require(
            row["http_status"] == 200 and arm in {"recovery_only", "combined"},
            f"{arm}/{case['id']}/{turn}: invalid alternative adaptation diagnostics",
        )
        row = {**row, "recovery_reason": None}
    _check_ec_eh_stage(row, "combined", case, turn)


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Validate and score supplied AT24 blocks with no provider calls."""
    metadata, rows, cases = _replay_archive(
        blocks_root,
        expected_checkout=expected_checkout,
        reviewed=reviewed,
        protocol_path=protocol_path,
        cohort=_COHORT,
        check_stage=_check_stage,
        validate_protocol=validate_reviewed_protocol,
        check_seed=_check_seed,
    )
    return {**metadata, "arms": _summarize_arms(rows, cases, ARMS, _summarize)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    private_write(
        args.output,
        aggregate(
            args.blocks_root, expected_checkout=args.expected_checkout, protocol_path=args.protocol
        ),
    )


if __name__ == "__main__":
    main()
