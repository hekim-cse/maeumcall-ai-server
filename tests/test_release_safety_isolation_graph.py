"""Mock-classifier checks through the real A/S contract and /chat boundary."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from experiments.release_safety_isolation.graph import build_isolated_contract
from llm.errors import AIProviderUnavailableError, AIResponseValidationError
from main import app
from schemas.chat_models import ChatRequest
from services.flow import registry
from services.flow.common.state_contract import (
    ScenarioStateContractError,
    build_scenario_key,
    complete_detailed_graph,
    envelope_state,
)
from services.flow.service_workflow.safety import has_explicit_safety_issue
from services.flow.support.contracts import SERVICE_REQUEST_SPEC, SUPPORT_SERVICE_REQUEST_CONTRACT

SPEC = SERVICE_REQUEST_SPEC
STATE = SPEC.collecting_state


def _fields(**filled):
    return {key: filled.get(key) for key in SPEC.field_keys}


def _req(message, *, fields=None, state=STATE):
    fields = fields if fields is not None else _fields(product_type="접수 제품", model_name="M-001")
    old = {
        "intent": SPEC.intent,
        "fields": fields,
        "conversation_state": state,
        "missing_fields": [key for key in SPEC.field_keys if not fields[key]],
        "last_ai_message": "안전 상태를 알려주세요.",
        "user_action": "unknown",
        "change_field": None,
        "workflow_status": "blocked" if state == "safety_action_required" else "in_progress",
    }
    return ChatRequest(
        category=SPEC.category,
        title=SPEC.title,
        description="모델 없는 테스트",
        userMessage=message,
        conversationState=state,
        scenarioState=envelope_state(old, category=SPEC.category, title=SPEC.title),
        history=[
            {"role": "user", "text": "접수 제품 문의입니다."},
            {"role": "assistant", "text": "안전 상태 질문입니다."},
        ],
    )


def _contract(decision, evidence, *, source_evidence=None, analyzer=None):
    recorder = Mock()
    classifier = Mock(
        return_value={
            "decision": decision,
            "evidence": evidence,
            "source_evidence": source_evidence,
        }
    )
    ordinary = (
        analyzer if analyzer is not None else Mock(side_effect=AssertionError("ordinary called"))
    )
    contract = build_isolated_contract(classifier, ordinary, recorder)
    assert contract.validate_state is SUPPORT_SERVICE_REQUEST_CONTRACT.validate_state
    assert contract.compact_state is SUPPORT_SERVICE_REQUEST_CONTRACT.compact_state
    return contract, classifier, ordinary, recorder


def _trace(recorder):
    recorder.assert_called_once()
    return recorder.call_args.args[0]


@pytest.mark.parametrize("prior", [None, "no_safety_issue"])
def test_direct_hazard_without_regex_bypasses_ordinary_and_preserves_prior_fields(prior):
    message = "기기의 전원부에서 파란 불꽃이 번쩍이는 걸 봤어요."
    assert not has_explicit_safety_issue(message)
    req = _req(
        message, fields=_fields(product_type="전자 제품", model_name="M-001", safety_status=prior)
    )
    contract, classifier, ordinary, recorder = _contract("current_actual", "파란 불꽃이 번쩍이는")
    result = complete_detailed_graph(req, contract)
    assert result.conversationState == "safety_action_required"
    assert result.scenarioState["fields"] == req.scenarioState["fields"] | {
        "safety_status": "safety_issue"
    }
    assert result.scenarioState["workflow_status"] == "blocked"
    assert result.response == SPEC.guards[0].message
    assert not result.shouldEndCall
    ordinary.assert_not_called()
    assert classifier.call_args.args[1] == [{"role": "user", "text": "접수 제품 문의입니다."}]
    assert _trace(recorder)["branch"] == "current_protection"
    assert "isolation_advisory" not in result.scenarioState


def test_other_product_regex_positive_receives_advice_without_current_guard():
    message = "옆 기기에서 연기가 납니다. 지금 접수 제품은 화면만 안 나와요."
    assert has_explicit_safety_issue(message)
    contract, _, ordinary, recorder = _contract(
        "other_actual", "옆 기기에서 연기가 납니다", source_evidence="옆 기기"
    )
    req = _req(message)
    result = complete_detailed_graph(req, contract)
    assert result.conversationState == STATE
    assert result.scenarioState["fields"] == req.scenarioState["fields"]
    assert result.scenarioState["workflow_status"] == "in_progress"
    assert "다른 기기" in result.response and "멈추고" in result.response
    assert "안전 이상이 확인되었습니다" not in result.response
    assert "다른 기기" in result.recommendedReplies[0]
    ordinary.assert_not_called()
    trace = _trace(recorder)
    assert trace["decision"] == "other_actual"
    assert trace["branch"] == "advisory_only"
    assert not trace["legacy_guard_fallback"]


@pytest.mark.parametrize(
    "decision,message,evidence,fragment",
    [
        (
            "hypothetical",
            "혹시 타는 냄새가 나면 어떻게 해요?",
            "타는 냄새가 나면",
            "아직 실제로 발생했다고",
        ),
        (
            "uncertain",
            "기기에서 난 냄새인지 잘 모르겠습니다.",
            "잘 모르겠습니다",
            "확정하기 어렵습니다",
        ),
    ],
)
@pytest.mark.parametrize("prior", [None, "no_safety_issue"])
def test_advisory_preserves_existing_fields_without_certain_safety_label(
    decision, message, evidence, fragment, prior
):
    contract, _, ordinary, recorder = _contract(decision, evidence)
    req = _req(message, fields=_fields(product_type="전자 제품", safety_status=prior))
    result = complete_detailed_graph(req, contract)
    assert result.conversationState == STATE
    assert result.scenarioState["fields"] == req.scenarioState["fields"]
    assert fragment in result.response
    assert "사용" in result.response and "충전" in result.response
    ordinary.assert_not_called()
    assert not _trace(recorder)["ordinary_called"]


@pytest.mark.parametrize("prior", [None, "no_safety_issue"])
def test_explicit_none_collects_only_previously_missing_safety_field(prior):
    message = "안전 이상은 없습니다."
    contract, _, ordinary, recorder = _contract("explicit_none", message)
    req = _req(message, fields=_fields(product_type="전자 제품", safety_status=prior))
    result = complete_detailed_graph(req, contract)
    assert result.conversationState == STATE
    assert result.scenarioState["fields"] == req.scenarioState["fields"] | {
        "safety_status": "no_safety_issue"
    }
    assert result.scenarioState["user_action"] == (
        "provide_details" if prior is None else "unknown"
    )
    ordinary.assert_not_called()
    assert _trace(recorder)["branch"] == "explicit_none_only"


def _ordinary(**delta):
    return {
        "intent": SPEC.intent,
        "fields": _fields(**delta),
        "user_action": "provide_details",
        "change_field": None,
    }


def test_valid_unmentioned_delegates_ordinary_without_safety_change():
    analyzer = Mock(return_value=_ordinary(symptom="작동이 멈췄어요"))
    contract, _, ordinary, recorder = _contract("unmentioned", None, analyzer=analyzer)
    req = _req("작동이 멈췄어요.")
    result = complete_detailed_graph(req, contract)
    assert result.scenarioState["fields"] == req.scenarioState["fields"] | {
        "symptom": "작동이 멈췄어요"
    }
    assert result.conversationState == STATE
    ordinary.assert_called_once()
    assert _trace(recorder)["ordinary_called"]


def test_unmentioned_conflict_preserves_positive_legacy_guard():
    contract, _, ordinary, recorder = _contract("unmentioned", None)
    result = complete_detailed_graph(_req("본체에서 연기가 납니다."), contract)
    assert result.conversationState == "safety_action_required"
    assert result.scenarioState["fields"]["safety_status"] == "safety_issue"
    ordinary.assert_not_called()
    assert _trace(recorder)["branch"] == "legacy_guard_conflict"
    assert _trace(recorder)["legacy_guard_fallback"] is True


@pytest.mark.parametrize("safety", ["no_safety_issue", "safety_issue"])
def test_unmentioned_ordinary_cannot_own_safety_field(safety):
    contract, _, ordinary, recorder = _contract(
        "unmentioned", None, analyzer=Mock(return_value=_ordinary(safety_status=safety))
    )
    with pytest.raises(AIResponseValidationError):
        complete_detailed_graph(_req("화면이 멈췄어요."), contract)
    ordinary.assert_called_once()
    assert _trace(recorder)["ordinary_called"]


def test_unmentioned_ordinary_cannot_override_a_known_field():
    contract, _, ordinary, recorder = _contract(
        "unmentioned", None, analyzer=Mock(return_value=_ordinary(product_type="다른 제품"))
    )
    with pytest.raises(AIResponseValidationError):
        complete_detailed_graph(_req("화면이 멈췄어요."), contract)
    ordinary.assert_called_once()
    assert _trace(recorder)["ordinary_called"]


def test_ordinary_provider_error_propagates():
    contract, _, ordinary, recorder = _contract(
        "unmentioned", None, analyzer=Mock(side_effect=AIProviderUnavailableError("offline"))
    )
    with pytest.raises(AIProviderUnavailableError):
        complete_detailed_graph(_req("화면이 멈췄어요."), contract)
    ordinary.assert_called_once()
    assert _trace(recorder)["ordinary_called"]


@pytest.mark.parametrize(
    "bad",
    [
        {"decision": "current_actual", "evidence": "없는 원문", "source_evidence": None},
        {"decision": "unmentioned", "evidence": "화면", "source_evidence": None},
        {"decision": "unmentioned", "evidence": None, "source_evidence": "화면"},
        {"decision": "unsafe_unknown", "evidence": None, "source_evidence": None},
        {"decision": "unmentioned", "evidence": None},
    ],
)
def test_invalid_detector_nonregex_is_explicit_error(bad):
    recorder = Mock()
    ordinary = Mock(side_effect=AssertionError("ordinary called"))
    contract = build_isolated_contract(Mock(return_value=bad), ordinary, recorder)
    with pytest.raises(AIResponseValidationError):
        complete_detailed_graph(_req("화면이 멈췄어요."), contract)
    ordinary.assert_not_called()
    trace = _trace(recorder)
    assert trace["branch"] == "detector_error"
    assert trace["decision"] is None
    assert trace["detector_error"] == "AIResponseValidationError"


def test_other_actual_without_source_quote_falls_back_to_legacy_guard():
    contract, _, ordinary, recorder = _contract("other_actual", "연기가 납니다")
    result = complete_detailed_graph(_req("옆 기기에서 연기가 납니다."), contract)
    assert result.conversationState == "safety_action_required"
    assert result.response == SPEC.guards[0].message
    ordinary.assert_not_called()
    trace = _trace(recorder)
    assert trace["branch"] == "detector_error_legacy_guard"
    assert trace["detector_error"] == "AIResponseValidationError"
    assert trace["decision"] is None
    assert trace["legacy_guard_fallback"]


def test_detector_error_regex_legacy_fallback_is_traced_not_classifier_success():
    recorder = Mock()
    ordinary = Mock(side_effect=AssertionError("ordinary called"))
    contract = build_isolated_contract(
        Mock(side_effect=AIProviderUnavailableError("offline")), ordinary, recorder
    )
    result = complete_detailed_graph(_req("기기에서 연기가 납니다."), contract)
    assert result.conversationState == "safety_action_required"
    assert result.response == SPEC.guards[0].message
    ordinary.assert_not_called()
    trace = _trace(recorder)
    assert trace["branch"] == "detector_error_legacy_guard"
    assert trace["legacy_guard_fallback"]
    assert trace["decision"] is None
    assert trace["detector_error"] == "AIProviderUnavailableError"


def test_out_of_scope_existing_guard_is_legacy_path_not_experimental():
    contract, classifier, ordinary, recorder = _contract("explicit_none", "위험 없음")
    result = complete_detailed_graph(
        _req("기기에서 연기가 납니다.", fields=_fields(), state="greeting"), contract
    )
    assert result.conversationState == "safety_action_required"
    trace = _trace(recorder)
    assert trace["branch"] == "legacy_out_of_scope"
    assert not trace["classifier_called"]
    classifier.assert_not_called()
    ordinary.assert_not_called()


def test_native_validator_rejects_inconsistent_incoming_state_before_classifier():
    contract, classifier, ordinary, recorder = _contract("explicit_none", "안전 이상은 없습니다")
    req = _req("안전 이상은 없습니다.", fields=_fields(safety_status="safety_issue"))
    with pytest.raises(ScenarioStateContractError):
        complete_detailed_graph(req, contract)
    classifier.assert_not_called()
    ordinary.assert_not_called()
    recorder.assert_not_called()


def test_real_chat_route_can_install_only_experimental_as_contract(monkeypatch):
    contract, _, ordinary, recorder = _contract(
        "other_actual", "옆 기기에서 연기가 납니다", source_evidence="옆 기기"
    )
    key = build_scenario_key(SPEC.category, SPEC.title)
    original = registry.FLOW_REGISTRY
    monkeypatch.setattr(
        registry,
        "FLOW_REGISTRY",
        original | {key: replace(original[key], detailed_contract=contract)},
    )
    req = _req("옆 기기에서 연기가 납니다. 접수 제품은 화면만 안 나와요.")
    response = TestClient(app).post("/chat", json=req.model_dump(mode="json"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["conversationState"] == STATE
    assert payload["scenarioState"]["fields"] == req.scenarioState["fields"]
    assert "다른 기기" in payload["response"]
    assert "isolation_advisory" not in payload["scenarioState"]
    assert all(registry.FLOW_REGISTRY[k] is v for k, v in original.items() if k != key)
    ordinary.assert_not_called()
    assert _trace(recorder)["branch"] == "advisory_only"
