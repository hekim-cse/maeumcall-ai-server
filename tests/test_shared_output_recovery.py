import pytest

from services.flow.scenario.graph import _validate_turn_result


@pytest.mark.parametrize("action", ["continue", "end"])
def test_missing_tip_does_not_change_model_decision(action):
    data = {"action": action, "response": "알겠습니다."}
    assert _validate_turn_result(data) == {**data, "etiquette_tip": None}
    assert "etiquette_tip" not in data


@pytest.mark.parametrize(
    "data",
    [
        {"action": "continue"},
        {"response": "네"},
        {"action": "continue", "response": "네", "tip": "오타"},
        {"action": "continue", "response": "네", "etiquette_tip": False},
        {"action": "maybe", "response": "네"},
        {"action": "end", "response": "  "},
    ],
)
def test_missing_tip_never_masks_other_errors(data):
    with pytest.raises(ValueError):
        _validate_turn_result(data)


def test_collection_revalidates_partial_evidence(monkeypatch):
    import json

    from llm.errors import AIResponseValidationError
    from services.flow.delivery.contracts import ORDER_CHANGE_SPEC as spec
    from services.flow.service_workflow import structured

    data = {
        "intent": spec.intent,
        "user_action": "provide_details",
        "fields": {"order_number": "Q-624", "change_type": "menu_option"},
    }
    monkeypatch.setattr(structured, "complete_hf_json", lambda _: json.dumps(data))

    def analyze(**current):
        return structured.analyze_service_workflow_message(
            spec,
            conversation_state=spec.collecting_state,
            current_fields=dict.fromkeys(spec.field_keys) | current,
            user_message="안녕하세요. Q-624의 메뉴 옵션을 변경하고 싶어요.",
        )

    out = analyze(order_number="Q-624")
    assert out["fields"] == dict.fromkeys(spec.field_keys) | {"change_type": "menu_option"}
    with pytest.raises(AIResponseValidationError):
        analyze(order_number="old")
    data["change_field"] = "change_type"
    assert analyze()["change_field"] is None
    data["fields"]["change_type"] = "bogus"
    with pytest.raises(AIResponseValidationError):
        analyze()
    data["fields"]["change_type"] = "menu_option"
    data["fields"]["extra"] = None
    with pytest.raises(AIResponseValidationError):
        analyze()


@pytest.mark.parametrize(
    "message,order,change",
    [
        ("Q-624입니다.", "Q-62", None),
        ("Q-624입니다.", "624", None),
        ("Q.624의 메뉴를", "624", None),
        ("Q/624의 메뉴를", "624", None),
        ("Q.624의 메뉴를", "Q", None),
        ("Q/624의 메뉴를", "Q", None),
        ("Q-624 메뉴 옵션을 변경하지 마세요.", "Q-624", "menu_option"),
        ("Q-624 메뉴 옵션은 안 바꿉니다.", "Q-624", "menu_option"),
        ("Q-624입니다.", "Q-624", "   "),
    ],
)
def test_incomplete_delta_cannot_confirm_ambiguous_input(message, order, change):
    from services.flow.delivery.contracts import ORDER_CHANGE_SPEC as spec
    from services.flow.service_workflow.output_recovery import recover_collection
    from services.flow.service_workflow.structured import _validate_analysis

    data = {
        "intent": spec.intent,
        "user_action": "provide_details",
        "fields": {"order_number": order, "change_type": change},
        "change_field": "change_type" if change else None,
    }
    current = dict.fromkeys(spec.field_keys)
    candidate = recover_collection(spec, data, "greeting", current, message)
    with pytest.raises(ValueError):
        _validate_analysis(spec, candidate, conversation_state="greeting", current_fields=current)


@pytest.mark.parametrize(
    "message",
    [
        "주문번호를 Q-625로 정정해 주세요. 메뉴 옵션을 변경해 주세요.",
        "Q-625로 바꿔 주세요. 메뉴 옵션도요.",
        "Q-624에서 Q-625로 바꿔 주세요. 메뉴 옵션도 변경해 주세요.",
    ],
)
def test_copied_identifier_cannot_mask_edit(message):
    from services.flow.delivery.contracts import ORDER_CHANGE_SPEC as spec
    from services.flow.service_workflow.output_recovery import recover_collection

    current = dict.fromkeys(spec.field_keys) | {"order_number": "Q-624"}
    original = {
        "intent": spec.intent,
        "fields": {"order_number": "Q-624", "change_type": "menu_option"},
        "user_action": "provide_details",
    }
    assert recover_collection(spec, original, spec.collecting_state, current, message) is original


@pytest.mark.parametrize("quantity", ["2개", "2인분", "3세트", "두개"])
def test_quantity_in_partial_order_is_not_an_identifier(quantity):
    from services.flow.delivery.contracts import ORDER_CHANGE_SPEC as spec
    from services.flow.service_workflow.output_recovery import recover_collection
    from services.flow.service_workflow.structured import _validate_analysis

    current = dict.fromkeys(spec.field_keys) | {"order_number": "Q-624"}
    raw = {
        "intent": spec.intent,
        "user_action": "provide_details",
        "fields": {"requested_change": quantity},
    }
    for prefix in ["Q-624의", "Q-624에서 Q-625로 바꾼 후"]:
        candidate = recover_collection(
            spec,
            raw,
            spec.collecting_state,
            current,
            f"{prefix} 수량을 {quantity}로 변경해 주세요.",
        )
        if "Q-625" in prefix:
            assert candidate is raw
        else:
            checked = _validate_analysis(
                spec, candidate, conversation_state=spec.collecting_state, current_fields=current
            )
            assert checked["fields"]["requested_change"] == quantity
