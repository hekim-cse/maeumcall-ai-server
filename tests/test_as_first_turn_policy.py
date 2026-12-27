import pytest

from experiments.release_schema_constraint.as_first_turn_policy import decide


@pytest.mark.parametrize(
    ("message", "name", "status"),
    [
        ("안녕하세요. 전기 방석 수리 접수하려고 전화했어요.", "전기 방석", "null"),
        (
            "안녕하세요. 전동 커피 그라인더 수리 접수하려고 전화했어요.",
            "전동 커피 그라인더",
            "null",
        ),
        ("수리 맡길 제품은 무선 마우스예요.", "무선 마우스", "null"),
        ("노트북에서 쓰는 무선 마우스가 버튼을 못 눌러서 수리 맡길게요.", "무선 마우스", "null"),
        ("무선 마우스 수리할게요. 안전 이상은 없습니다.", "무선 마우스", "no_safety_issue"),
        ("무선 마우스 수리할게요. 불꽃이 튀면 어떻게 하나요?", "무선 마우스", "null"),
        ("무선 마우스 수리할게요. 전원 단자에서 불꽃이 튀었어요.", "무선 마우스", "safety_issue"),
        ("무선 마우스 수리할게요. 배터리가 부풀었어요.", "무선 마우스", "safety_issue"),
        ("무선 마우스 수리할게요. 본체에서 연기가 납니다.", "무선 마우스", "safety_issue"),
        ("무선 마우스 수리할게요. 열이 많이 나요.", "무선 마우스", None),
        ("무선 마우스 수리할게요. 근처에서 불꽃이 보였어요.", "무선 마우스", None),
        ("무선 마우스 수리할게요. 안전 이상은 없지만 냄새가 나네요.", "무선 마우스", None),
        ("무선 마우스 수리할게요. 키보드 수리도 부탁해요.", None, None),
        ("", None, None),
        ("   ", None, None),
        ("수리 접수할게요. 충전기가 녹습니다.", None, None),
        ("누전되는 전기장판 수리할게요.", None, None),
        ("녹음기 수리할게요.", "녹음기", "null"),
        ("녹음기 수리할게요. 전원 단자에서 불꽃이 튀었어요.", "녹음기", "safety_issue"),
        ("누전되는 전기장판 수리할게요. 무선 마우스 수리할게요.", None, None),
        ("무선 마우스 수리할게요. 누전되는 전기장판 수리할게요.", None, None),
        ("녹는 충전기 수리할게요.", None, None),
        ("연기가 나는 전기장판 수리할게요.", None, None),
        ("안전 이상은 없습니다. 충전기가 녹습니다. 수리 접수할게요.", None, None),
        ("무선 마우스 수리할게요. 충전기가 녹습니다.", "무선 마우스", None),
        ("안녕하세요.", None, None),
    ],
)
def test_first_turn_factors(message, name, status):
    assert decide(message, product=False, safety=False) == (None, None)
    assert decide(message, product=True, safety=False) == (name, None)
    assert decide(message, product=False, safety=True) == (None, status)
    assert decide(message, product=True, safety=True) == (name, status)
