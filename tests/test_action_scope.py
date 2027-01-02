import json

import pytest

from llm.errors import AIResponseValidationError
from llm.output_recovery import ActionScope
from llm.structured_output import ActionFieldRule, complete_validated_json, restrict_format_retries
from services.flow.delivery.contracts import DELIVERY_DELAY_SPEC as delay
from services.flow.professor.assignment import llm_structured as assignment
from services.flow.service_workflow.control_turn import explicit_control
from services.flow.support.contracts import NETWORK_CALL_SPEC as network


@pytest.mark.parametrize(
    "action,values",
    [
        ("unknown", {"new": "guess"}),
        ("provide", {"stored": "rewrite", "new": "x"}),
        ("provide", {"new": None}),
        ("provide", {}),
        ("unknown", {"extra": None}),
        ("complete_simulation", {}),
        ([], {}),
    ],
)
def test_scope_fails_closed(action, values):
    scope = ActionScope(
        {
            "unknown": ActionFieldRule(),
            "provide": ActionFieldRule(
                allowed_fields=frozenset({"new", "stored"}), require_any=True
            ),
        },
        frozenset({"new"}),
    )
    with pytest.raises(ValueError):
        scope.restore(action, values, {"new", "stored"})


@pytest.mark.parametrize("invalid", ["{", "[]", "", "{}"])
def test_retry_cannot_grant_consent(invalid):
    responses = iter([invalid, '{"user_action":"complete_simulation"}'])

    def validate(parsed):
        if "user_action" not in parsed:
            raise ValueError("missing user_action")
        return parsed

    with restrict_format_retries(), pytest.raises(AIResponseValidationError):
        complete_validated_json(
            [{"role": "user", "content": "test"}],
            completion=lambda _: next(responses),
            validator=validate,
            operation="test_extraction",
        )


@pytest.mark.parametrize(
    "message,question,valid",
    [
        ("의문이 모두 해결됐습니다. 고맙습니다.", None, True),
        ("의문이 모두 해결됐습니다. 고맙습니다.", "과제", False),
        ("다시 설명해 주세요.", None, False),
        ("의문이 다 풀렸습니다. 감사합니다. 추가 질문이 있어요.", None, False),
    ],
)
def test_missing_field_only_on_grounded_closing(monkeypatch, message, question, valid):
    proposal = assignment.DEFAULT_ASSIGNMENT_STRUCTURED_RESULT | {
        "user_action": "go_closing",
        "question": question,
    }
    del proposal["course_name"]
    calls = []

    def generate(history):
        calls.append(history)
        return json.dumps(proposal)

    monkeypatch.setattr(assignment, "complete_hf_json", generate)

    def run():
        return assignment.analyze_professor_assignment_user_message(
            "answering_assignment_question", message
        )

    if valid:
        result = run()
        assert result["course_name"] is None and result["user_action"] == "go_closing"
        assert len(calls) == 1
    else:
        with pytest.raises(AIResponseValidationError):
            run()
        assert len(calls) == 2


@pytest.mark.parametrize(
    "spec,stage,text,choice,expected",
    [
        (delay, delay.collecting_state, "배달 지연 문의 내용이 맞습니다.", None, "unknown"),
        (delay, delay.confirming_state, "증상과 조치가 맞아요.", None, "unknown"),
        (delay, delay.ready_state, "모의 문의를 시작해 주세요.", None, "complete_simulation"),
        (
            network,
            network.ready_state,
            "모의 진단을 진행해 주세요.",
            "guided_diagnosis",
            "complete_simulation",
        ),
        (network, network.ready_state, "모의 진단을 진행해 주세요.", "agent_handoff", "unknown"),
        (
            network,
            network.ready_state,
            "모의 진단을 진행해 주세요. 취소할게요.",
            "guided_diagnosis",
            None,
        ),
        (
            network,
            network.confirming_state,
            "모의 진단을 진행해 주세요.",
            "guided_diagnosis",
            "unknown",
        ),
    ],
)
def test_explicit_workflow_commands(spec, stage, text, choice, expected):
    assert explicit_control(spec, stage, text, current={"next_action": choice}) == expected


@pytest.mark.parametrize(
    "kind,consent,expected",
    [
        ("contract_expiry", "authenticated_lookup", "complete_simulation"),
        ("billing", "general_guidance", "unknown"),
        ("contract_expiry", None, "unknown"),
        ("contract_expiry", "general_guidance", "unknown"),
    ],
)
def test_simulation_never_grants_its_own_consent(kind, consent, expected):
    from services.flow.support.contracts import PLAN_CONTRACT_SPEC as plan

    fields = {"inquiry_type": kind, "consent_scope": consent}
    assert (
        explicit_control(plan, plan.ready_state, "모의 조회 절차를 시작해 주세요.", current=fields)
        == expected
    )


def test_confirmation_is_independent_of_plan_type():
    from services.flow.support.contracts import PLAN_CONTRACT_SPEC as plan

    assert (
        explicit_control(
            plan,
            plan.confirming_state,
            "약정 상담 내용이 맞습니다.",
            current={"inquiry_type": "discount"},
        )
        == "confirm_details"
    )


def test_retry_policy_resets_on_error():
    def run():
        attempts = iter(["[]", '{"user_action":"confirm"}'])
        return complete_validated_json(
            [{"role": "user", "content": "test"}],
            completion=lambda _: next(attempts),
            validator=lambda p: p,
            operation="test_extraction",
        )

    with pytest.raises(AIResponseValidationError), restrict_format_retries():
        run()
    assert run() == {"user_action": "confirm"}
