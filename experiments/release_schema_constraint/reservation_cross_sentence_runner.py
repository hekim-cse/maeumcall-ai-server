"""Run four frozen CS24 reservation conditions through the local /chat route."""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

from experiments.release_schema_constraint.multiturn_reconfirm_runner import (
    ROOT,
    _modules,
    _next_request,
    _post_turn,
)
from experiments.release_schema_constraint.reservation_contract_recovery_policy import (
    recover_contract_delta,
    select_grounded_spans,
)
from experiments.release_schema_constraint.reservation_transition_runner import run_frozen_block
from experiments.release_schema_constraint.runner import digest_bytes
from scripts.seed_reservation_rg import SEED_SCENARIOS

PROTOCOL = Path(__file__).with_name("protocol_reservation_cross_sentence_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_cross_sentence_reviewed.v1.json"
MODEL_REFERENCE = Path(__file__).with_name("protocol_reservation_contract_recovery_v1.json")
ARMS = ("baseline", "reference", "evidence", "both")
CASE_IDS = tuple(f"CS{index:02d}" for index in range(1, 25))


def scheduled_dialogues(cases, block: int):
    if type(block) is not int or not 0 <= block < 4:
        raise ValueError("CS case block must be 0 through 3")
    start = block * 6
    return [
        (ARMS[(index + offset) % len(ARMS)], cases[index])
        for index in range(start, start + 6)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed: dict[str, Any], encoded: bytes, protocol: dict[str, Any]):
    cases = reviewed["cases"]
    checkpoints = [
        [case["id"], turn] for case in cases for turn in range(1, len(case["turns"]) + 1)
    ]
    if (
        reviewed.get("approval_status") != "approved"
        or any(case.get("approval_status") != "approved" for case in cases)
        or tuple(case["id"] for case in cases) != CASE_IDS
        or tuple(case["scenario"] for case in cases)
        != tuple(scenario for scenario in SEED_SCENARIOS for _ in range(6))
        or len(checkpoints) != 28
        or protocol["reviewed_dataset_sha256"] != digest_bytes(encoded)
        or tuple(protocol["arms"]) != ARMS
        or protocol["block_size"] != 6
        or protocol["block_count"] != 4
        or protocol["checkpoints"] != checkpoints
    ):
        raise ValueError("CS dataset and schedule must match the frozen approval")
    for block in range(4):
        if sum(len(case["turns"]) for _, case in scheduled_dialogues(cases, block)) != 28:
            raise ValueError("Each CS block must contain twenty-eight planned requests")
    # Inference receives only utterances and the public setup; gold stays in the scorer.
    return [
        {
            "id": case["id"],
            "scenario": case["scenario"],
            "initial": deepcopy(case["initial"]),
            "seed_utterance": case["seed_utterance"],
            "user_messages": [turn["user_message"] for turn in case["turns"]],
        }
        for case in cases
    ]


def _validator_hook(
    module,
    arm: str,
    record: dict[str, Any],
    *,
    proven_recovery=None,
    native_guard=None,
    extra_recovery=None,
    field_evidence=None,
):
    from experiments.release_schema_constraint.reservation_cross_sentence_policy import (
        apply_context_field_evidence,
        apply_cross_sentence_reference,
        recover_referenced_correction,
    )

    original = module.complete_validated_json
    request = record["request"]
    state = request["conversationState"]
    utterance = request["userMessage"]
    use_reference = arm in {"reference", "both"}
    use_evidence = arm in {"evidence", "both"}
    evidence_validator = field_evidence or apply_context_field_evidence

    def complete(messages, *, completion, validator, operation, **kwargs):
        def accept_proven(proven):
            draft, reason = proven
            native = validator(draft)
            record.update(
                recovery_reason=reason,
                span_statuses={},
                reference_statuses={},
                evidence_statuses={},
            )
            return native

        def validate(parsed):
            recovery_reason = None
            try:
                native = validator(parsed)
            except ValueError as error:
                if proven_recovery is not None:
                    proven = proven_recovery(operation, state, utterance, parsed, error)
                    if proven is not None:
                        try:
                            return accept_proven(proven)
                        except (TypeError, ValueError):
                            raise error from None
                # All conditions use XR recovery first (and its unmodified retry
                # message if recovery fails). Reference-aware recovery is additive.
                repaired = recover_contract_delta(operation, state, utterance, parsed, error)
                if repaired is None and use_reference:
                    repaired = recover_referenced_correction(
                        operation, state, utterance, parsed, error
                    )
                if repaired is None and extra_recovery is not None:
                    repaired = extra_recovery(operation, state, utterance, parsed, error)
                if repaired is None:
                    raise
                draft, recovery_reason = repaired
                try:
                    native = validator(draft)
                except (TypeError, ValueError):
                    raise error from None
            else:
                if native_guard is not None:
                    proved = native_guard(operation, state, utterance, native)
                    if proved is not None:
                        return accept_proven(proved)

            delta, spans = select_grounded_spans(operation, state, utterance, native)
            if delta != native:
                native = validator(delta)

            links = {}
            if use_reference:
                delta, links = apply_cross_sentence_reference(operation, state, utterance, native)
                if delta != native:
                    native = validator(delta)

            evidence = {}
            if use_evidence:
                delta, evidence = evidence_validator(
                    operation, state, utterance, request["scenarioState"], native, links
                )
                if delta != native:
                    native = validator(delta)

            record.update(
                recovery_reason=recovery_reason,
                span_statuses=spans,
                reference_statuses=links,
                evidence_statuses=evidence,
            )
            return native

        return original(
            messages, completion=completion, validator=validate, operation=operation, **kwargs
        )

    return complete


def run_dialogue(client, provider, arm: str, case: dict[str, Any], seed: dict[str, Any]):
    """Evaluate an arm with its own actual native replies and state."""
    if arm not in ARMS:
        raise ValueError(f"Unsupported CS condition {arm}")
    yield from run_dialogue_with_hook(client, provider, arm, case, seed, _validator_hook)


def run_dialogue_with_hook(client, provider, arm, case, seed, hook):
    scenario = case["scenario"]
    module, _ = _modules(scenario)
    previous_request, previous_body = seed["request"], seed["response"]
    continuing = True
    for turn, message in enumerate(case["user_messages"], 1):
        request = _next_request(previous_request, previous_body, message) if continuing else None
        record = {
            "arm": arm,
            "case_id": case["id"],
            "scenario": scenario,
            "turn": turn,
            "request": request,
            "http_status": None,
            "response": None,
            "elapsed_seconds": None,
            "followup_field": None,
            "followup_question": None,
            "model_calls": [],
            "recovery_reason": None,
            "span_statuses": {},
            "reference_statuses": {},
            "evidence_statuses": {},
        }
        if continuing:
            with patch.object(module, "complete_validated_json", hook(module, arm, record)):
                continuing = _post_turn(client, module, provider, arm, record)
            if record["http_status"] != 200:
                record.update(
                    recovery_reason=None,
                    span_statuses={},
                    reference_statuses={},
                    evidence_statuses={},
                )
            previous_request, previous_body = request, record["response"]
        else:
            record["skip_reason"] = "prior_turn_failed"
        yield record


def run(
    output: Path, block: int, protocol_path: Path = PROTOCOL, *, expected_checkout: str
) -> None:
    run_frozen_block(
        output,
        block,
        protocol_path,
        expected_checkout=expected_checkout,
        reviewed_path=REVIEWED,
        model_reference=MODEL_REFERENCE,
        arms=ARMS,
        validate=validate_inputs,
        schedule=scheduled_dialogues,
        dialogue_runner=run_dialogue,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-block", type=int, required=True)
    parser.add_argument("--expected-checkout", required=True)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    args = parser.parse_args()
    run(args.output, args.case_block, args.protocol, expected_checkout=args.expected_checkout)


if __name__ == "__main__":
    main()
