"""Exercise professor-call transitions with unrelated names, dates and synthetic deltas."""

from importlib import import_module

import pytest

from services.flow.professor.appointment import llm_structured
from services.flow.professor.common.evidence import explicit_followup


@pytest.mark.parametrize(
    "kind,opener,initial,detail,added,next_state",
    [
        (
            "appointment",
            "교수님 안녕하세요. 응용수학 전공 한지윤입니다. 진학 계획을 상담하고 싶어요.",
            {"appointment_purpose": "진학 계획"},
            "2028년 2월 29일 오전 11시 반에 상담하고 싶어요.",
            {"date": "2028년 2월 29일", "time": "오전 11시 반"},
            "confirming_info",
        ),
        (
            "assignment",
            "교수님, 안녕하십니까. 예술사 수강생 한지윤입니다. 과제 문의가 있어서 전화드려요.",
            {"course_name": "예술사"},
            "전시 감상문 과제인데, 참고 문헌이 필요한가요?",
            {"assignment_topic": "전시 감상문", "question": "참고 문헌이 필요한가요?"},
            "answering_assignment_question",
        ),
        (
            "absence",
            "행정학 수강생 한지윤입니다. 결석 때문에 연락드려요.",
            {"class_name": "행정학"},
            "2028년 5월 20일에 병원 진료 때문에 수업에 출석하지 못해요.",
            {"absence_date": "2028년 5월 20일", "absence_reason": "병원 진료"},
            "confirming_absence_info",
        ),
    ],
)
def test_intro_only_stores_evidence_and_followup_preserves_it(
    monkeypatch, kind, opener, initial, detail, added, next_state
):
    nodes = import_module(f"services.flow.professor.{kind}.nodes")
    schema = getattr(nodes, f"DEFAULT_{kind.upper()}_STRUCTURED_RESULT")
    extract = getattr(nodes, f"extract_professor_{kind}_info_node")
    decide = getattr(nodes, f"decide_professor_{kind}_state_node")
    model_output = {key: value or "근거 없는 값" for key, value in schema.items()}
    model_output["user_action"] = f"provide_{kind}_info"
    analyzer = f"analyze_professor_{kind}_user_message"
    monkeypatch.setattr(nodes, analyzer, lambda **kw: model_output)
    state = {"user_message": opener, "conversation_state": "greeting"}
    state.update(extract(state))
    state.update(decide(state))
    assert state["conversation_state"] == f"collecting_{kind}_info"
    assert all(state[key] is None for key in added)
    monkeypatch.setattr(nodes, analyzer, lambda **kw: pytest.fail("unexpected model call"))
    turns = [(detail, next_state)]
    if kind != "assignment":
        turns.append(
            ("예, 맞아요!", "absence_noted" if kind == "absence" else "appointment_confirmed")
        )
    turns.extend([("감사합니다. 문의는 이상입니다.", "closing"), ("전화 끊겠습니다.", "END")])
    for message, expected in turns:
        state["user_message"] = message
        state.update(extract(state))
        state.update(decide(state))
        assert state["conversation_state"] == expected
        assert state["user_name"] == "한지윤"
        assert all(state[k] == v for k, v in (initial | added).items())


@pytest.mark.parametrize(
    "message,state,stored",
    [
        ("2027년 2월 29일 오전 11시에 면담하고 싶어요.", "collecting_appointment_info", {}),
        (
            "2028년 2월 29일 오전 11시에 면담하고 싶어요.",
            "collecting_appointment_info",
            {"time": "오후 2시"},
        ),
        ("네, 맞습니다. 시간을 변경할게요.", "confirming_info", {}),
        ("네, 맞습니다.", "collecting_appointment_info", {}),
        ("통화 마치겠습니다.", "appointment_confirmed", {}),
    ],
)
def test_ambiguous_or_wrong_stage_needs_normal_analysis(message, state, stored):
    assert (
        explicit_followup(
            {"user_message": message, "conversation_state": state, **stored},
            llm_structured.DEFAULT_APPOINTMENT_STRUCTURED_RESULT,
            llm_structured._normalize_appointment_analysis_result,
        )
        is None
    )
