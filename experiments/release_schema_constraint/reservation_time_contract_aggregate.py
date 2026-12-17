"""Replay RT20 reservation time-contract archives and score all four arms."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import _require, _same
from experiments.release_schema_constraint.hierarchy_metrics import _latency, _rate
from experiments.release_schema_constraint.multiturn_reconfirm_aggregate import (
    _check_seed as _check_native_seed,
)
from experiments.release_schema_constraint.multiturn_reconfirm_aggregate import (
    _checked_response,
)
from experiments.release_schema_constraint.reservation_correction_honorific_aggregate import (
    _check_ec_eh_stage,
)
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    SCENARIOS,
    ReplayCohort,
    _replay_archive,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_time_contract_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_time_contract_v1.json")
ARMS = ("baseline", "prompt_only", "recovery_only", "combined")
KINDS = ("direct", "hold_then_correct", "direct_distractor", "hold", "alternative")
CASE_IDS = tuple(f"RT{index:02d}" for index in range(1, 21))
_COHORT = ReplayCohort("RT", ARMS, KINDS, frozenset({"hold_then_correct"}))
_ALTERNATIVE_START = "reservation_unavailable"
_RT_RECOVERY_REASONS = frozenset({"collection_time_correction", "collection_time_hold"})
_COLLECTING = {
    "hospital": "asking_user_name",
    "restaurant": "collecting_reservation_info",
    "hair_salon": "collecting_reservation_info",
    "study_room": "collecting_reservation_info",
}


def _matches_confirmation(value, expected):
    return value is expected or (not expected and value is None)


def _objective(case, index):
    if case["kind"] == "alternative":
        return "alternative"
    if case["kind"] == "hold" or (case["kind"] == "hold_then_correct" and index == 1):
        return "hold"
    return "correction"


def _valid_alternative_plan(case, turn, changed):
    initial = case["initial"]
    options = initial.get("alternative_times")
    target = case["target_field"]
    scenario = case["scenario"]
    chosen = turn["expected_selected_time"]
    hospital = scenario == "hospital"
    changes_time = scenario in {"hair_salon", "study_room"}
    return (
        initial["conversation_state"] == _ALTERNATIVE_START
        and isinstance(options, list)
        and len(options) == 2
        and all(isinstance(option, str) and option.strip() for option in options)
        and not _equivalent(target, *options)
        and all(value is not None for value in initial["fields"].values())
        and chosen in options
        and turn["expected_available_time"] == (None if hospital else chosen)
        and turn["expected_state"]
        == ("reservation_confirmed" if hospital else "reservation_available")
        and turn["expected_reservation_confirmed"] is hospital
        and changed == ({target} if changes_time else set())
        and (not changes_time or _equivalent(target, turn["expected_fields"][target], chosen))
    )


def validate_reviewed_protocol(dataset, protocol, data_hash):
    """Ensure the checked-in approval, turns and condition order agree."""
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
        "Expected the approved RT20 case order and target fields",
    )
    checkpoints = [
        [case["id"], index] for case in cases for index in range(1, len(case["turns"]) + 1)
    ]
    _require(
        _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 5])
        and len(checkpoints) == 24
        and _same(protocol["checkpoints"], checkpoints)
        and protocol["reviewed_dataset_sha256"] == data_hash,
        "Approved RT20 review, hash or schedule drift",
    )
    for case in cases:
        initial = case["initial"]
        fields = initial["fields"]
        target = case["target_field"]
        _require(
            target in fields
            and fields[target] is not None
            and len(case["turns"]) == (2 if case["kind"] == "hold_then_correct" else 1),
            f"{case['id']}: invalid approved initial state or turn count",
        )
        for index, turn in enumerate(case["turns"], 1):
            label = f"{case['id']}/{index}"
            result = turn["expected_fields"]
            _require(result.keys() == fields.keys(), f"{label}: approved field shape changed")
            changed = {
                key for key, value in result.items() if not _equivalent(key, value, fields[key])
            }
            objective = _objective(case, index)
            if objective == "alternative":
                _require(
                    _valid_alternative_plan(case, turn, changed),
                    f"{label}: approved alternative contract drift",
                )
                continue
            _require(
                initial["conversation_state"] == _COLLECTING[case["scenario"]]
                and turn["expected_state"] == initial["conversation_state"]
                and turn["expected_selected_time"] is None
                and turn["expected_available_time"] is None
                and turn["expected_reservation_confirmed"] is False
                and not initial.get("alternative_times")
                and changed == ({target} if objective == "correction" else set())
                and (objective == "hold" or result[target] is not None)
                and sum(value is None for value in fields.values()) == 1,
                f"{label}: approved collection checkpoint drift",
            )
    return cases


def _check_seed(case, seed):
    if case["kind"] != "alternative":
        return _check_native_seed(case, seed)
    from experiments.release_schema_constraint.reservation_time_contract_runner import (
        alternative_seed_request,
    )

    initial = case["initial"]
    label = f"{case['id']} alternative seed"
    expected_request = alternative_seed_request(case)
    _require(_same(seed.get("request"), expected_request), f"{label}: seed request drift")
    _require(seed.get("http_status") == 200, f"{label}: invalid seed receipt")
    body = _checked_response(seed.get("response"), label)
    state = body["scenarioState"]
    _require(
        body["conversationState"] == state.get("conversation_state") == _ALTERNATIVE_START
        and body["shouldEndCall"] is False
        and _matches_confirmation(state.get("reservation_confirmed"), False)
        and state.get("selected_time") is None
        and state.get("available_time") is None
        and state.get("intent") == "reservation"
        and _same(state.get("alternative_times"), initial["alternative_times"])
        and all(
            key in state and _same(state[key], value) for key, value in initial["fields"].items()
        ),
        f"{label}: approved unavailable state or offered times drift",
    )
    return body


def _score_turn(case, index, row):
    expected = case["turns"][index - 1]
    fields = expected["expected_fields"]
    target = case["target_field"]
    objective = _objective(case, index)
    status = row["http_status"]
    observed = status == 200
    body = row["response"] if observed else {}
    actual = body.get("scenarioState", {})
    incoming = (row["request"] or {}).get("scenarioState", {})
    mismatches = {
        field
        for field, value in fields.items()
        if observed and not _equivalent(field, actual.get(field), value)
    }
    selected_matches = observed and _equivalent(
        target, actual.get("selected_time"), expected["expected_selected_time"]
    )
    available_matches = observed and _equivalent(
        target, actual.get("available_time"), expected["expected_available_time"]
    )
    confirmation_matches = observed and _matches_confirmation(
        actual.get("reservation_confirmed"), expected["expected_reservation_confirmed"]
    )
    state_matches = (
        observed
        and body.get("conversationState")
        == actual.get("conversation_state")
        == expected["expected_state"]
    )
    checkpoint = (
        observed
        and not mismatches
        and selected_matches
        and available_matches
        and confirmation_matches
        and state_matches
        and body.get("shouldEndCall") is False
    )
    accidental = {
        field
        for field in mismatches
        if not _equivalent(field, actual.get(field), incoming.get(field))
    }
    if (
        observed
        and objective == "hold"
        and not selected_matches
        and not _equivalent(target, actual.get("selected_time"), incoming.get("selected_time"))
    ):
        accidental.add("selected_time")
    return {
        "turn": index,
        "objective": objective,
        "http_status": status,
        "attempted": row["request"] is not None,
        "observed": observed,
        "time_matches": observed and target not in mismatches,
        "selected_matches": selected_matches,
        "available_matches": available_matches,
        "confirmation_matches": confirmation_matches,
        "state_matches": state_matches,
        "checkpoint_matches": checkpoint,
        "mismatched_fields": sorted(mismatches),
        "wrong_update_fields": sorted(accidental),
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
    corrections = [turn for turn in turns if turn["objective"] == "correction"]
    holds = [turn for turn in turns if turn["objective"] == "hold"]
    alternatives = [turn for turn in turns if turn["objective"] == "alternative"]
    hold_errors = sum(bool(turn["wrong_update_fields"]) for turn in holds)
    observed_holds = sum(turn["observed"] for turn in holds)
    observed_alternatives = sum(turn["observed"] for turn in alternatives)
    alternative_successes = sum(turn["checkpoint_matches"] for turn in alternatives)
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
        "correction": {
            "planned": len(corrections),
            "observed": sum(turn["observed"] for turn in corrections),
            "time_match_rate": _rate(
                sum(turn["time_matches"] for turn in corrections), len(corrections)
            ),
            "clean_update_rate": _rate(
                sum(turn["checkpoint_matches"] for turn in corrections), len(corrections)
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
        "alternative_selection": {
            "planned": len(alternatives),
            "observed": observed_alternatives,
            "exact_rate": _rate(alternative_successes, len(alternatives)),
            "exact_rate_observed": _rate(alternative_successes, observed_alternatives),
        },
        "dialogue_success_rate": _rate(
            sum(dialogue["success"] for dialogue in dialogues), len(dialogues)
        ),
        "chat_latency": _latency([turn["elapsed_seconds"] for turn in attempts]),
        "model_calls": sum(turn["model_calls"] for turn in turns),
        "cases": dialogues,
    }


def _check_stage(row, arm, case, turn):
    """Keep experimental diagnostics attached only to their applicable condition."""
    reason = row["recovery_reason"]
    if isinstance(reason, str) and reason in _RT_RECOVERY_REASONS:
        _require(
            row["http_status"] == 200
            and arm in {"recovery_only", "combined"}
            and case["kind"] != "alternative",
            f"{arm}/{case['id']}/{turn}: invalid time-contract recovery diagnostics",
        )
        row = {**row, "recovery_reason": None}
    _check_ec_eh_stage(row, "combined", case, turn)


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Validate and score supplied RT20 blocks without replaying inference."""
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
