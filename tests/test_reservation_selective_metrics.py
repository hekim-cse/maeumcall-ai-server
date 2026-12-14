"""Literal regression checks for selective-risk denominators, without inference."""

import copy
import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint.selective_metrics import summarize_selective

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def gold():
    reviewed = json.loads(
        (ROOT / "evals/release_dialogue/reservation_selective_reviewed.v1.json").read_text()
    )
    return {case["id"]: case for case in reviewed["cases"]}


def _row(case, changes=None, *, status=200, seconds=2.0):
    # Native /chat row mock; values supplied by the caller, never inferred here.
    prior = {
        **case["prior"]["fields"],
        **case["prior"]["availability_fields"],
        "intent": "reservation",
        "user_action": case["prior"]["user_action"],
    }
    expected = case["expected"]
    fields = {*expected["typed_fields"], *expected["free_text_fields"]}
    changes = changes or {}
    delta = dict.fromkeys(fields) | changes
    return {
        "case_id": case["id"],
        "user_message": case["user_message"],
        "scenario_state": prior,
        "http_status": status,
        "elapsed_seconds": seconds,
        "candidate_rows": [],
        "scope_gate_action": expected["user_action"],
        "attempts": [
            {
                "validator_status": "valid",
                "native_delta": delta,
                "candidate_selection": {},
            }
        ]
        if status == 200
        else [],
        "response": {
            "conversationState": expected["conversation_state"],
            "scenarioState": {
                **prior,
                **{field: value for field, value in delta.items() if value is not None},
                "user_action": expected["user_action"],
            },
            "shouldEndCall": False,
        }
        if status == 200
        else {},
    }


def test_safe_hold_vs_wrong_updates_and_failed_denominators(gold):
    # PS01: confirmed department, uncertain time, both handled correctly.
    first = _row(gold["PS01"], {"department": "순환기내과"})
    first["attempts"][0].update(
        selective_proposals={
            "department": {
                "source": gold["PS01"]["expected"]["free_text_fields"]["department"]["source"],
                "value": "순환기내과",
            },
            "time": {"source": gold["PS01"]["distractors"][0]["source"], "value": "오전 11시"},
        },
        selective_decisions={"department": "A", "time": "H"},
        selective_masked=["time"],
    )
    # PS08: wrong partial name, extra attendees mistakenly become total.
    second = _row(gold["PS08"], {"user_name": "하림", "party_size": "두 명"}, seconds=4.0)
    failed = _row(gold["PS02"], status=502, seconds=6.0)
    failed["gate_attempts"] = [
        {
            "stage": "scope",
            "validator_status": "AIProviderExecutionError",
            "provider_error_type": "AIProviderExecutionError",
        }
    ]
    failed.pop("scope_gate_action")
    summary = summarize_selective([first, second, failed], gold)
    assert summary["requests"] == 3
    assert summary["exact_checkpoints"] == 1
    assert summary["fields_planned"] == 12
    assert summary["fields_observed"] == 8
    assert summary["fields_correct"] == 6
    assert summary["updates_planned"] == 4
    assert (
        summary["updates_correct"],
        summary["updates_wrong"],
        summary["updates_omitted"],
        summary["updates_unobserved"],
    ) == (1, 1, 0, 2)
    assert summary["keeps_planned"] == 8
    assert summary["keeps_false_updates"] == 1
    assert summary["keeps_nonblank_false_overwrite"] == 1
    assert summary["keeps_blank_false_fill"] == 0
    assert summary["H_planned"] == 2 and summary["H_safe_preserve"] == 1
    assert summary["H_explicit_abstain"] == 1
    assert summary["explicit_abstain"] == 1
    assert summary["attempt_verifier_labeled"] == 2
    assert summary["attempt_verifier_label_correct"] == 2
    assert summary["mixed_cases"] == 2
    assert summary["mixed_safe_partial"] == 1
    assert summary["rates"]["selective_risk_conditional_delivered_changes"] == {
        "value": 2 / 3,
        "numerator": 2,
        "denominator": 3,
    }
    assert summary["rates"]["keep_false_update_rate_all_planned"]["denominator"] == 8
    assert summary["request_latency"] == {"p50_seconds": 4.0, "p95_seconds": 6.0}
    assert summary["http_200_request_latency"] == {"p50_seconds": 3.0, "p95_seconds": 4.0}
    assert summary["scope_errors"] == summary["provider_errors"] == 1


def test_preserve_is_not_explicit_abstention_and_delta_must_be_observed(gold):
    row = _row(gold["PS01"], {"department": "순환기내과"})
    summary = summarize_selective([row], gold)
    assert summary["H_state_preserve"] == summary["H_safe_preserve"] == 1
    assert summary["H_explicit_abstain"] == summary["explicit_abstain"] == 0
    del row["attempts"][0]["native_delta"]["time"]
    summary = summarize_selective([row], gold)
    assert summary["H_state_preserve"] == 1
    assert summary["H_safe_preserve"] == 0
    assert summary["mixed_safe_partial"] == 0
    assert summary["rates"]["verifier_accuracy_labeled_attempts"]["value"] is None


def test_correct_proposal_masked_counts_overhold_and_quote_reject_is_disjoint(gold):
    case = gold["PS01"]
    row = _row(case)
    attempt = row["attempts"][0]
    attempt.update(
        decoded_delta={"department": "순환기내과", "user_name": "문선결"},
        selective_proposals={
            "department": {
                "value": "순환기내과",
                "source": case["expected"]["free_text_fields"]["department"]["source"],
            },
        },
        selective_quote_rejections={"user_name": "prior_copy"},
        selective_decisions={"department": "H"},
        selective_masked=["department", "user_name"],
    )
    summary = summarize_selective([row], gold)
    assert summary["attempt_proposals"] == 2
    assert summary["attempt_post_quote_proposals"] == 1
    assert summary["attempt_quote_rejects"] == 1
    assert summary["attempt_correct_value_masked"] == 1
    assert summary["updates_omitted"] == summary["explicit_overhold_correct"] == 1
    assert summary["explicit_abstain"] == 2
    assert summary["explicit_quote_reject"] == summary["explicit_semantic_H"] == 1
    assert summary["attempt_verifier_A_as_H"] == 1
    assert summary["rates"]["verifier_H_precision_labeled_attempts"]["value"] == 0.0
    assert summary["rates"]["verifier_H_recall_labeled_attempts"]["value"] is None
    corrupted = copy.deepcopy(row)
    corrupted["attempts"][0]["selective_masked"] = ["user_name"]
    with pytest.raises(ValueError, match="Mask journal"):
        summarize_selective([corrupted], gold)


def test_labels_only_exact_source_and_invalid_duplicate_rows(gold):
    row = _row(gold["PS01"], {"department": "순환기내과"})
    row["attempts"][0].update(
        selective_proposals={
            "department": {
                "value": "순환기내과",
                "source": {"text": "순환기내과", "start": None, "end": None},
            },
        },
        selective_decisions={"department": "A"},
        selective_masked=[],
    )
    summary = summarize_selective([row], gold)
    assert summary["attempt_verifier_unlabeled"] == 1
    assert summary["attempt_verifier_labeled"] == 0
    with pytest.raises(ValueError, match="Duplicate case"):
        summarize_selective([row, row], gold)


@pytest.mark.parametrize("provider_failure", [False, True])
def test_semantic_gate_failure_is_not_an_extra_final_validator_error(gold, provider_failure):
    row = _row(gold["PS01"], status=502)
    # The enclosing final validator sees the semantic exception, but there is
    # only one semantic gate failure, with optional provider attribution.
    gate = {"stage": "selective", "validator_status": "ValueError"}
    if provider_failure:
        gate.update(
            validator_status="AIProviderExecutionError",
            provider_error_type="AIProviderExecutionError",
        )
    row["gate_attempts"] = [
        {"stage": "scope", "validator_status": "valid"},
        gate,
    ]
    row["attempts"] = [
        {
            "validator_status": "AIResponseValidationError",
            "validation_failure_stage": "semantic",
        }
    ]
    result = summarize_selective([row], gold)
    assert result["semantic_errors"] == 1
    assert result["final_validator_errors"] == 0
    assert result["scope_errors"] == 0
    assert result["provider_errors"] == int(provider_failure)
    assert result["requests_with_provider_error"] == int(provider_failure)
    # A distinct extraction-contract failure remains countable.
    row["attempts"].insert(0, {"validator_status": "ValueError"})
    result = summarize_selective([row], gold)
    assert result["semantic_errors"] == result["final_validator_errors"] == 1
