import pytest

from experiments.release_schema_constraint.as_first_turn_evidence_policy import ground
from services.flow.support.contracts import SERVICE_REQUEST_SPEC


@pytest.fixture
def fields():
    return dict.fromkeys(SERVICE_REQUEST_SPEC.field_keys)


@pytest.mark.parametrize(
    "message",
    [
        "무선 청소기 수리할게요. 주문번호는 GH-42입니다.",
        "무선 청소기 수리할게요. 모델명은 나중에 알려드릴게요.",
        "청소기가 멈추면 어떻게 해야 하나요?",
        "화요일 오전에 다시 연락드릴게요. 내방도 가능할까요?",
        "출장을 원하지 않습니다.",
        "택배로 접수해 주세요. 아니 취소할게요.",
    ],
)
def test_without_evidence(message, fields):
    invented = fields | {
        "model_name": "GH-42",
        "symptom": "청소기가 멈춤",
        "occurred_at": "어제",
        "service_channel": "onsite",
        "preferred_schedule": "화요일 오전",
    }
    assert ground(message, invented) == fields
    assert invented["model_name"] == "GH-42"


def test_role_and_source_spans(fields):
    message = (
        "공기청정기 수리하려고요. 모델명은 AB-250이고 이틀 전부터 화면이 깜빡여요. "
        "지난주에 샀고 다음 주 수요일 오전 10시에 방문하고 싶습니다."
    )
    assert ground(message, fields) == fields | {
        "model_name": "AB-250",
        "symptom": "화면이 깜빡여요",
        "occurred_at": "이틀 전부터",
        "service_channel": "visit",
        "preferred_schedule": "다음 주 수요일 오전 10시",
    }


def test_purchase_and_callback_are_not_service_dates(fields):
    message = "지난 화요일에 구입했고 화면이 안 켜집니다. 내일 연락드릴게요. 출장 수리를 희망해요."
    assert ground(message, fields) == fields | {
        "symptom": "화면이 안 켜집니다",
        "service_channel": "onsite",
    }


def test_conflicting_claims(fields):
    message = "모델은 A-3입니다. 모델은 B-4입니다. 출장 수리를 원해요. 내일 방문하고 싶어요."
    assert ground(message, fields) == fields


@pytest.mark.parametrize("status", [None, "safety_issue", "no_safety_issue"])
def test_fp_fields_independent(fields, status):
    delta = fields | {"product_type": "공기청정기", "safety_status": status}
    assert ground("공기청정기 수리 신청할게요. 수거는 목요일 저녁이 좋아요.", delta) == delta | {
        "service_channel": "parcel",
        "preferred_schedule": "목요일 저녁",
    }


@pytest.mark.parametrize(
    "message", ["안녕하세요", "오류가 없습니다", "다시 알려드릴게요", "동작이 멈추나요"]
)
def test_quote_alone_is_not_a_fault(message, fields):
    assert ground(message, fields | {"symptom": message}) == fields


@pytest.mark.parametrize(
    "message,symptom,onset",
    [
        ("탈수할 때 소음이 심해요.", "탈수할 때 소음이 심해요", None),
        ("작동 중에 냄새가 나요.", "작동 중에 냄새가 나요", None),
        ("리모컨이 먹통이에요.", "리모컨이 먹통이에요", None),
        ("전원이 안 켜져요. 이틀 전부터요.", "전원이 안 켜져요", "이틀 전부터"),
        ("필터 표시등이 어제부터 깜빡여요.", "필터 표시등이 깜빡여요", "어제부터"),
    ],
)
def test_reported_fault_and_onset(message, symptom, onset, fields):
    assert ground(message, fields) == fields | {"symptom": symptom, "occurred_at": onset}


def test_local_refusal_and_corrected_identifier(fields):
    assert ground("모델명은 LP-72입니다. 아니 모델명은 BT-9입니다.", fields) == fields
    request = "내일 오후에 서비스센터에 방문하고 싶어요. "
    assert ground(request + "택배로는 접수하지 않겠습니다.", fields) == fields | {
        "service_channel": "visit",
        "preferred_schedule": "내일 오후",
    }
    assert ground(request + "방문하지 않겠습니다.", fields) == fields


@pytest.mark.parametrize("other,expected", [("WF-5678", "WF-1234"), ("WF-1234", None)])
def test_denial_only_removes_named_model(fields, other, expected):
    message = f"모델명은 WF-1234예요. 모델명은 {other} 아니에요."
    assert ground(message, fields)["model_name"] == expected


@pytest.mark.parametrize(
    "dates,expected",
    [
        ("어제부터요.", "어제부터"),
        ("어제부터요. 이틀 전부터요.", None),
        ("어제부터요. 어제부터요.", "어제부터"),
    ],
)
def test_adjacent_onset_conflicts(fields, dates, expected):
    assert ground("전원이 안 켜져요. " + dates, fields) == fields | {
        "symptom": "전원이 안 켜져요",
        "occurred_at": expected,
    }


@pytest.mark.parametrize(
    "suffix", ["아니면 수리가 불가능한가요?", "아니에요?", "아니면요", "아닌가요?"]
)
def test_conditional_or_question_is_not_a_denial(fields, suffix):
    message = f"모델명은 WF-1234예요. 모델명은 WF-1234 {suffix}"
    assert ground(message, fields)["model_name"] == "WF-1234"


@pytest.mark.parametrize(
    "tail", ["아님을 확인했습니다", "아니에요 다시 확인할게요", "아닙니다 잘못 봤어요"]
)
@pytest.mark.parametrize("prior", ["", "모델명은 WF-1234입니다. "])
def test_denial_with_explanation(fields, prior, tail):
    assert ground(prior + "모델명은 WF-1234 " + tail + ".", fields)["model_name"] is None


@pytest.mark.parametrize(
    "text,expected",
    [
        ("모델명은 WF-1234입니다 감사합니다.", "WF-1234"),
        ("모델명은 WF-1234 또는 모델명은 WF-5678입니다.", None),
        ("모델명은 WF-1234 또는 WF-5678입니다.", None),
        ("모델명은 WF-1234 모델명은 WF-5678입니다.", None),
    ],
)
def test_explicit_model_explanation_and_alternatives(fields, text, expected):
    assert ground(text, fields)["model_name"] == expected
