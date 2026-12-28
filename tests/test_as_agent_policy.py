from copy import deepcopy

import pytest

from experiments.release_schema_constraint.as_agent_policy import apply_channel, recover_empty
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


@pytest.fixture
def empty():
    return {
        "intent": SPEC.intent,
        "user_action": "provide_details",
        "change_field": None,
        "fields": dict.fromkeys(SPEC.field_keys),
    }


@pytest.mark.parametrize(
    "text",
    [
        "상담원 검토를 요청합니다.",
        "상담원이 직접 검토해 주세요.",
        "상담원 검토로 접수해 주시겠어요?",
        "상담원 검토로 진행할게요.",
        "상담원 검토로 정할게요.",
        "상담원 검토는 지금 신청합니다.",
    ],
)
def test_request(text, empty):
    assert apply_channel(text, empty["fields"])["service_channel"] == "agent_review"


@pytest.mark.parametrize(
    "text",
    [
        "상담원 검토도 가능한가요?",
        "상담원이 검토할 수 있는지 알려 주세요.",
        "상담원 검토는 생각해 볼게요.",
        "상담원 검토를 부탁해요. 검토 요청만 철회할게요.",
        "상담원 검토를 원하지 않아요.",
        "내일 오후에 전화해서 상담원 검토를 받을지 정할게요.",
        "상담원 검토로 할까요?",
    ],
)
def test_no_commitment(text, empty):
    fields = empty["fields"] | {
        "service_channel": "agent_review",
        "preferred_schedule": "내일 오후",
    }
    assert apply_channel(text, fields) == empty["fields"]


@pytest.mark.parametrize(
    "text,mode,schedule",
    [
        (
            "상담원 검토는 받지 않을게요. 화요일 오후에 직접 방문하고 싶어요.",
            "visit",
            "화요일 오후",
        ),
        ("상담원 검토도 되나요? 택배로 접수할게요.", "parcel", None),
        ("택배로 신청할게요. 상담원 검토를 요청합니다.", None, None),
        ("상담원 검토로 신청합니다. 접수를 취소합니다.", None, None),
    ],
)
def test_other_channel(text, mode, schedule, empty):
    assert apply_channel(text, empty["fields"]) == empty["fields"] | {
        "service_channel": mode,
        "preferred_schedule": schedule,
    }


def test_action_only_vs_combined(empty):
    original = deepcopy(empty)
    intro = "전자 사전 수리 접수하려고요. "
    query = intro + "상담원 검토도 가능한가요?"
    order = intro + "상담원 검토를 요청합니다."
    for semantic in (False, True):
        result = recover_empty(empty, query, semantic=semantic)
        assert result["fields"] == empty["fields"] | {"product_type": "전자 사전"}
        order_fields = recover_empty(empty, order, semantic=semantic)["fields"]
        assert order_fields["product_type"] == "전자 사전"
        assert order_fields["service_channel"] == ("agent_review" if semantic else None)
    assert empty == original


def test_no_product(empty):
    query = recover_empty(empty, "수리 접수 방식 중에 상담원 검토가 있나요?", semantic=True)
    assert query == empty | {"user_action": "unknown"}
    order = recover_empty(empty, "수리 접수 방식은 상담원 검토로 정할게요.", semantic=True)
    assert order["fields"] == empty["fields"] | {"service_channel": "agent_review"}


@pytest.mark.parametrize(
    "text",
    [
        "공기청정기 수리 접수할게요. 상담원 검토를 요청합니다. 연기가 나요.",
        "휴대폰 보증 기간을 상담원이 검토해 주세요.",
        "수리 접수를 취소할게요. 상담원 검토를 요청합니다.",
        "전기밥솥 수리 접수합니다.",
    ],
)
def test_scope_and_guard(text, empty):
    assert recover_empty(empty, text, semantic=True) == empty


@pytest.mark.parametrize("action", ["cancel_workflow", "unknown", "end_call"])
def test_control(action, empty):
    data = empty | {"user_action": action}
    assert recover_empty(data, "상담원 검토를 요청합니다.", semantic=True) == data


@pytest.mark.parametrize("delta", [{"model_name": "DT-4"}, {"extra": None}, {"model_name": False}])
def test_malformed_or_nonempty(delta, empty):
    data = empty | {"fields": empty["fields"] | delta}
    assert recover_empty(data, "상담원 검토를 요청합니다.", semantic=True) == data


@pytest.mark.parametrize(
    "text",
    [
        "가능하면 상담원 검토를 요청합니다.",
        "방문 또는 상담원 검토로 진행할게요.",
        "상담원 검토를 신청합니다?",
    ],
)
def test_uncommitted_request(text, empty):
    assert apply_channel(text, empty["fields"]) == empty["fields"]


def test_review_refused_with_alternative(empty):
    assert (
        apply_channel("상담원 검토 말고 택배로 접수할게요.", empty["fields"])["service_channel"]
        == "parcel"
    )


@pytest.mark.parametrize(
    "prefix",
    ["상담원 검토는 받지 않고", "상담원 검토 신청을 취소합니다.", "상담원 검토 신청을 취소하고"],
)
def test_alternative_after_review_withdrawal(empty, prefix):
    result = apply_channel(prefix + " 목요일 오전에 직접 방문하고 싶어요.", empty["fields"])
    assert result["service_channel"] == "visit"
    assert result["preferred_schedule"] == "목요일 오전"


@pytest.mark.parametrize("prefix", ["가능한 경우", "가능하면"])
def test_conditional_review(empty, prefix):
    assert apply_channel(prefix + " 상담원 검토를 요청합니다.", empty["fields"]) == empty["fields"]


def test_cancel_intake_even_after_local_refusal(empty):
    text = "상담원 검토 신청을 취소합니다. 방문을 원해요. 수리 접수를 취소합니다."
    assert apply_channel(text, empty["fields"]) == empty["fields"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("가능하면 방문을 취소하고 상담원 검토를 요청합니다.", None),
        ("방문을 취소하고 상담원 검토를 요청합니다.", "agent_review"),
        ("제 경우에는 상담원 검토로 진행할게요.", "agent_review"),
        ("가능한 경우 상담원 검토로 진행할게요.", None),
        ("가능하면 방문을 취소할게요. 상담원 검토로 진행할게요.", "agent_review"),
    ],
)
def test_condition_scope_across_channel_choice(empty, text, expected):
    assert apply_channel(text, empty["fields"])["service_channel"] == expected


@pytest.mark.parametrize("separator", [", ", ". ", "，"])
def test_independent_contact_request(empty, separator):
    message = "답변은 가능하면 문자로 주세요" + separator + "접수는 상담원 검토로 진행할게요."
    assert apply_channel(message, empty["fields"])["service_channel"] == "agent_review"


def test_unfinished_condition_survives_comma(empty):
    assert apply_channel("가능하면, 상담원 검토를 요청합니다.", empty["fields"]) == empty["fields"]


@pytest.mark.parametrize("prefix", ["가능하면요", "가능한 경우에만요", "가능한 경우에요"])
def test_polite_condition_is_not_a_completed_request(empty, prefix):
    assert apply_channel(prefix + ", 상담원 검토로 진행할게요.", empty["fields"]) == empty["fields"]
