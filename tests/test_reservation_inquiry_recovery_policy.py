"""Exercise invalid reservation deltas through the real contract checks."""

import importlib
import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint import reservation_inquiry_recovery_policy as policy
from experiments.release_schema_constraint.schema import _FLAT

_STATE = "reservation_unavailable"
_DATA = Path(__file__).resolve().parents[1] / "evals/release_dialogue"


def _cases(name):
    path = _DATA / f"reservation_{name}_reviewed.v1.json"
    return {case["id"]: case for case in json.loads(path.read_text(encoding="utf-8"))["cases"]}


_VR = _cases("action_withdrawal")
_RQ = _cases("inquiry_recovery")


def _apply(case, raw, *, evidence=True, fields=True, utterance=None):
    scenario = case["scenario"]
    operation = f"{scenario}_extraction"
    module = importlib.import_module(f"services.flow.reservation.{scenario}.llm_structured")
    normalize = getattr(module, f"_normalize_{scenario}_analysis_result")
    options = case["initial"]["alternative_times"]
    request = {**_FLAT[operation].defaults, "intent": "reservation", **raw}
    original = request.copy()
    with pytest.raises(ValueError) as caught:
        normalize(request, conversation_state=_STATE, alternative_times=options)
    result = policy.recover_inquiry(
        operation,
        _STATE,
        utterance or case["turns"][0]["user_message"],
        options,
        request,
        caught.value,
        existing=case["initial"]["fields"],
        inquiry_evidence=evidence,
        field_conflict=fields,
    )
    assert request == original
    if result:
        candidate, reason = result
        normalize(candidate, conversation_state=_STATE, alternative_times=options)
        assert candidate["user_action"] == case["turns"][0]["expected_action"]
        assert candidate["selected_time"] == case["turns"][0]["expected_selected_time"]
        return reason
    return None


@pytest.mark.parametrize(
    ("case_id", "raw", "expected"),
    [
        *[
            (key, {"intent": _STATE, "user_action": "ask_other_time"}, policy.EVIDENCE_REASON)
            for key in ("VR01", "VR03", "VR05")
        ],
        (
            "VR08",
            {"user_action": "confirm", "time": "오후 6시 20분", "party_size": "3", "date": "오늘"},
            policy.FIELD_REASON,
        ),
        (
            "VR13",
            {
                "user_action": "continue_collecting",
                "time": "오후 2시 20분",
                "service_type": "염색",
                "selected_time": "오후 3시",
            },
            policy.COMBINED_REASON,
        ),
        (
            "VR15",
            {
                "user_action": "select_alternative_time",
                "time": "오후 3시 5분",
                "service_type": "염색",
                "selected_time": "오후 3시",
            },
            policy.COMBINED_REASON,
        ),
        (
            "VR17",
            {
                "user_action": "select_alternative_time",
                "date": "이번 주말",
                "time": "오후 2시",
                "service_type": "뿌리 염색",
                "designer": "가능한 디자이너",
                "user_name": "사용자",
                "selected_time": "오후 3시",
            },
            None,
        ),
        (
            "VR19",
            {"user_action": "ask_other_time", "start_time": "오후 2시 40분", "party_size": "3명"},
            policy.FIELD_REASON,
        ),
    ],
)
def test_vr_failures_are_isolated_by_factor(case_id, raw, expected):
    for evidence in (False, True):
        for fields in (False, True):
            enabled = {
                policy.EVIDENCE_REASON: evidence,
                policy.FIELD_REASON: fields,
                policy.COMBINED_REASON: evidence and fields,
                None: False,
            }
            assert _apply(_VR[case_id], raw, evidence=evidence, fields=fields) == (
                expected if enabled[expected] else None
            )


@pytest.mark.parametrize(
    ("case_id", "expected_clock"),
    [
        ("RQ01", (15, 20)),
        ("RQ03", (11, 40)),
        ("RQ05", (16, 25)),
        ("RQ07", (15, 50)),
        ("RQ09", (13, 35)),
        ("RQ11", (15, 25)),
        ("RQ13", (16, 10)),
        ("RQ15", (14, 50)),
        ("RQ17", (19, 35)),
        ("RQ19", (19, 35)),
        ("RQ21", (13, 50)),
        ("RQ23", (14, 30)),
    ],
)
def test_reviewed_inquiry_clock_and_validated_action(case_id, expected_clock):
    case = _RQ[case_id]
    operation = f"{case['scenario']}_extraction"
    clauses = policy._source_clauses(case["turns"][0]["user_message"])
    offered = policy._offered_clocks(case["initial"]["alternative_times"])
    assert (
        policy._extended_target(operation, clauses, offered, existing=case["initial"]["fields"])
        == expected_clock
    )
    raw = {"user_action": "ask_other_time", "selected_time": "오후 3시"}
    assert _apply(case, raw) in {policy.COMBINED_REASON, policy.FIELD_REASON}


@pytest.mark.parametrize(
    "case_id", [key for key, case in _RQ.items() if case["kind"] != "off_list"]
)
def test_acceptance_and_withdrawal_are_not_recovered_as_inquiries(case_id):
    raw = {"user_action": "ask_other_time", "selected_time": "오후 3시"}
    assert _apply(_RQ[case_id], raw) is None


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 3시 20분에도 진료를 받을 수 있을까요? 그 시간은 확인하지 말아 주세요.",
        "오후 3시 20분과 오후 4시 20분에 진료를 받을 수 있을까요?",
        "오후 3시 20분에는 주차가 가능한지 궁금해요.",
        "오후 3시 20분으로 예약해 주세요. 오후 4시 20분에 진료가 가능한지 궁금해요.",
        "친구가 오후 3시 20분에 진료가 가능한지 궁금해요.",
        "오후 3시 20분은 제 생일 파티 시간이에요. 그때 진료가 가능한지 궁금해요.",
        "오전 10시 30분에 진료가 가능한지 궁금해요.",
        "내일 오후 3시 20분에 진료를 받을 수 있을까요?",
    ],
)
def test_unsafe_inference_is_blocked(utterance):
    raw = {"intent": _STATE, "user_action": "ask_other_time"}
    assert _apply(_RQ["RQ01"], raw, utterance=utterance) is None


@pytest.mark.parametrize(
    "field", [{"party_size": "4명"}, {"time": "오후 7시 10분"}, {"date": "내일"}]
)
def test_inconsistent_confirmation_is_blocked(field):
    raw = {"user_action": "confirm", "time": "오후 6시 20분", "party_size": "3", **field}
    assert _apply(_VR["VR08"], raw) is None


@pytest.mark.parametrize(
    ("case_id", "utterance"),
    [
        ("RQ01", "신경외과는 오후 3시 20분에 진료받을 수 있나요?"),
        ("RQ01", "이번 주 금요일 오후 3시 20분에 진료받을 수 있을까요?"),
        ("RQ01", "오후 3시 20분에 진료받을 때 보호자도 들어갈 수 있나요?"),
        ("RQ01", "오후 3시 20분에 진료받을 수 있는지는 알 필요 없고 주사만 맞을 수 있나요?"),
        ("RQ01", "오후 3시 20분에 진료받는 건 됐고 접수만 가능한지 궁금해요."),
        ("RQ01", "내일 오전 10시 30분은 메모했어요. 오후 3시 20분에 진료받을 수 있나요?"),
        ("RQ09", "민지 선생님으로 오후 3시 20분에 뿌리 염색을 받을 수 있나요?"),
        ("RQ09", "오후 3시 20분에 뿌리 염색받지 않고 드라이만 받을 수 있을까요?"),
        ("RQ17", "오후 3시 20분에 저희 다섯 명이 앉을 수 있나요?"),
        ("RQ17", "오후 3시 20분에 세 명이 앉을 자리에 의자가 있는지 궁금해요."),
        ("RQ21", "오후 3시 20분부터 세 명이 세 시간 쓸 방이 있나요?"),
        ("RQ21", "오후 3시 20분에 입실할 수 있는 방에 빔프로젝터가 있나요?"),
    ],
)
def test_inquiry_requires_the_same_booking_and_activity(case_id, utterance):
    case = _RQ[case_id]
    raw = {"user_action": "ask_other_time", case["target_field"]: "오후 3시 20분"}
    assert _apply(case, raw, utterance=utterance) is None
