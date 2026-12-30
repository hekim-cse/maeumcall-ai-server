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


@pytest.mark.parametrize(
    "kind,message,field,course",
    [
        (
            "absence",
            "저는 행정학 수강생 한지윤입니다. 결석 때문에 연락드려요.",
            "class_name",
            "행정학",
        ),
        (
            "assignment",
            "안녕하세요. 저는 현대 예술사 수강생 김가은입니다. 과제 문의가 있어서 전화드려요.",
            "course_name",
            "현대 예술사",
        ),
    ],
)
def test_intro_pronoun_is_not_a_course(monkeypatch, kind, message, field, course):
    nodes = import_module(f"services.flow.professor.{kind}.nodes")
    schema = getattr(nodes, f"DEFAULT_{kind.upper()}_STRUCTURED_RESULT")
    result = {**schema, "user_action": f"provide_{kind}_info", field: "부정확"}
    monkeypatch.setattr(nodes, f"analyze_professor_{kind}_user_message", lambda **kw: result)
    extract = getattr(nodes, f"extract_professor_{kind}_info_node")
    assert extract({"user_message": message, "conversation_state": "greeting"})[field] == course


@pytest.mark.parametrize(
    "question",
    [
        "학과 축제는 언제인가요?",
        "다음 주에 휴강하나요?",
        "동아리 지원서 제출 기한은 언제인가요?",
        "첨부 파일 말고 행사 일정도 알려 주실 수 있나요?",
    ],
)
def test_unrelated_question_delegates_to_model(monkeypatch, question):
    from services.flow.professor.assignment import nodes

    calls = []

    def analyze(**kw):
        calls.append(kw)
        return nodes.DEFAULT_ASSIGNMENT_STRUCTURED_RESULT.copy()

    monkeypatch.setattr(nodes, "analyze_professor_assignment_user_message", analyze)
    state = {
        "conversation_state": "collecting_assignment_info",
        "user_message": f"전시 감상문 과제인데, {question}",
        "course_name": "예술사",
        "user_name": "김가은",
    }
    state.update(nodes.extract_professor_assignment_info_node(state))
    assert len(calls) == 1
    assert state["assignment_topic"] is state["question"] is None
    assert (
        nodes.decide_professor_assignment_state_node(state)["conversation_state"]
        == "collecting_assignment_info"
    )


@pytest.mark.parametrize(
    "question",
    ["결과물 대신 제출해야 하나요?", "실험 사진도 첨부해야 하나요?", "언제까지 제출해야 할까요?"],
)
def test_assignment_question_requires_supported_submission_evidence(question):
    from services.flow.professor.assignment import llm_structured as assignment

    result = explicit_followup(
        {
            "conversation_state": "collecting_assignment_info",
            "user_message": f"화학 보고서 과제인데 {question}",
        },
        assignment.DEFAULT_ASSIGNMENT_STRUCTURED_RESULT,
        assignment._normalize_assignment_analysis_result,
    )
    if "대신" in question:
        assert result is None
    else:
        assert result["question"] == question
