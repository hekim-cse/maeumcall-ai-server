import pytest

from experiments.release_schema_constraint import as_field_loss_policy as policy
from experiments.release_schema_constraint import as_first_turn_evidence_policy as evidence
from experiments.release_schema_constraint import as_first_turn_evidence_runner as runner


@pytest.mark.parametrize("arm", policy.ARMS)
def test_independent_interventions(arm):
    text = (
        "주방 저울 수리 맡길게요. 어제부터 표시창이 깜빡여요. "
        "상담원 검토는 받지 않을게요. 안전 이상은 없어요. 월요일 오전에 출장 수리를 원합니다."
    )
    fields = {"product_type": None, "safety_status": None}
    with policy.apply(arm):
        result = runner.ground(text, fields)
    assert result["product_type"] == ("주방 저울" if "A" in arm else None)
    assert result["symptom"] == ("표시창이 깜빡여요" if "B" in arm else None)
    assert result["occurred_at"] == ("어제부터" if "B" in arm else None)
    assert result["safety_status"] == ("no_safety_issue" if "C" in arm else None)
    assert result["service_channel"] == "onsite"
    assert result["preferred_schedule"] == "월요일 오전"
    assert fields == {"product_type": None, "safety_status": None}


@pytest.mark.parametrize(
    "message,original,expected",
    [
        ("목요일 저녁에 출장 수리를 부탁합니다.", "목요일 저녁에 출장", None),
        ("청소기 수리 맡길게요. 사흘 전부터 화면이 멈춰요.", None, "청소기"),
        ("제빙기 수리 신청할게요. 전기포트 수리도 해요. 내일 출장 부탁해요.", None, None),
        ("냉장고 수리 접수합니다.", "냉장고", "냉장고"),
    ],
)
def test_time_is_not_a_product(message, original, expected):
    with policy.apply("A"):
        assert runner.ground(message, {"product_type": original})["product_type"] == expected


def test_actual_negated_fault_and_conflicting_reports():
    text = "오늘부터 전원이 들어오지 않아요. 상담원 검토는 원하지 않습니다."
    with policy.apply("B"):
        fields = runner.ground(text, {})
        assert fields["symptom"] == "전원이 들어오지 않아요"
        assert fields["occurred_at"] == "오늘부터"
        conflicting = runner.ground(text + " 어제부터 화면이 깜빡여요.", {})
        assert conflicting["symptom"] is None
        assert conflicting["occurred_at"] is None


@pytest.mark.parametrize(
    "detail",
    [
        "버튼이 작동하지 않아요.",
        "안전 이상이 없는지는 모르겠어요.",
        "안전 문제는 없어요?",
        "안전 이상이 없으면 택배로 접수할 수 있나요?",
        "다른 기기는 안전 문제가 없어요.",
        "안전 이상은 없어요. 그런데 발열이 있는지는 모르겠어요.",
    ],
)
def test_unsupported_negative_is_removed(detail):
    with policy.apply("C"):
        result = runner.ground(
            "건조기 수리 접수할게요. " + detail, {"safety_status": "no_safety_issue"}
        )
    assert result["safety_status"] is None


@pytest.mark.parametrize(
    "text,prior",
    [
        ("안전 이상은 없어요. 지금 본체에서 연기가 나요.", None),
        ("안전 이상은 없어요.", "safety_issue"),
    ],
)
def test_hazard_cannot_be_downgraded(text, prior):
    with policy.apply("ABC"):
        result = runner.ground("선풍기 수리 접수할게요. " + text, {"safety_status": prior})
    assert result["safety_status"] == "safety_issue"


def test_no_cross_arm_leakage():
    original = runner.ground, evidence._fault
    with pytest.raises(RuntimeError), policy.apply("ABC"):
        raise RuntimeError
    assert (runner.ground, evidence._fault) == original
    with pytest.raises(ValueError), policy.apply("BA"):
        pytest.fail("invalid arm")


@pytest.mark.parametrize(
    "fire", ["불이 붙어요", "불났어요", "불이 납니다", "화재가 발생했어요", "불길이 치솟아요"]
)
@pytest.mark.parametrize("prior", [None, "no_safety_issue"])
def test_fire_conflicts_with_explicit_denial(fire, prior):
    with policy.apply("C"):
        fields = runner.ground(
            f"건조기 수리 접수할게요. 안전 이상은 없어요. {fire}.", {"safety_status": prior}
        )
    assert fields["safety_status"] in (None, "safety_issue")


def test_adjective_does_not_invalidate_explicit_denial():
    with policy.apply("C"):
        result = runner.ground(
            "건조기 수리 접수할게요. 안전 이상은 없어요. 수리비가 비쌀 것 같아 불길한 예감이 들어요.",
            {},
        )
    assert result["safety_status"] == "no_safety_issue"
