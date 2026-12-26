"""Check scoped recovery against native reservation validators."""

import importlib
import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint import reservation_final_scope_policy as policy
from experiments.release_schema_constraint.schema import _FLAT

_STATE = "reservation_unavailable"
_DATA = Path(__file__).resolve().parents[1] / "evals/release_dialogue"


def _cases(name):
    path = _DATA / f"reservation_{name}_reviewed.v1.json"
    return {case["id"]: case for case in json.loads(path.read_bytes())["cases"]}


_FS = _cases("final_scope")
_RQ = _cases("inquiry_recovery")


def _apply(case, raw, *, acceptance=True, scope=True, utterance=None):
    scenario = case["scenario"]
    operation = f"{scenario}_extraction"
    module = importlib.import_module(f"services.flow.reservation.{scenario}.llm_structured")
    normalize = getattr(module, f"_normalize_{scenario}_analysis_result")
    options = case["initial"]["alternative_times"]
    request = {**_FLAT[operation].defaults, "intent": "reservation", **raw}
    error = None
    try:
        normalize(request, conversation_state=_STATE, alternative_times=options)
    except ValueError as exc:
        error = exc
    result = policy.recover_scope(
        operation,
        _STATE,
        utterance or case["turns"][0]["user_message"],
        options,
        request,
        error,
        existing=case["initial"]["fields"],
        acceptance=acceptance,
        scope=scope,
    )
    if result:
        candidate, reason = result
        normalize(candidate, conversation_state=_STATE, alternative_times=options)
        assert candidate["user_action"] == case["turns"][0]["expected_action"]
        assert candidate["selected_time"] == case["turns"][0]["expected_selected_time"]
        return reason
    return None


@pytest.mark.parametrize("case_id", sorted(_FS))
def test_reviewed_scope(case_id):
    case = _FS[case_id]
    expected = case["turns"][0]
    if expected["expected_selected_time"]:
        raw = {"user_action": "confirm", "selected_time": expected["expected_selected_time"]}
        assert _apply(case, raw) in {policy.ACCEPTANCE_REASON, policy.COMBINED_REASON}
        assert _apply(case, raw, acceptance=False) is None
    else:
        raw = {"user_action": "continue_collecting"}
        assert _apply(case, raw) == policy.SCOPE_REASON
        assert _apply(case, raw, scope=False) is None


@pytest.mark.parametrize(
    ("case_id", "raw"),
    [
        (
            "RQ01",
            {
                "intent": _STATE,
                "department": "재활의학과",
                "time": "오전 10시 30분",
                "user_action": "ask_other_time",
            },
        ),
        ("RQ06", {"intent": _STATE, "user_action": "ask_other_time"}),
        (
            "RQ16",
            {
                "time": "오후 5시 35분",
                "service_type": "염색",
                "user_action": "select_alternative_time",
                "selected_time": "오후 5시 35분",
            },
        ),
        (
            "RQ18",
            {
                "date": "오늘",
                "time": "오후 6시 45분",
                "party_size": "3명",
                "user_action": "confirm",
                "selected_time": "오후 6시 45분",
            },
        ),
        *[
            (
                key,
                {
                    "time": "저녁 7시 35분",
                    "party_size": "3명",
                    "user_action": "select_alternative_time",
                    "selected_time": "오후 6시 45분",
                },
            )
            for key in ("RQ19", "RQ20")
        ],
    ],
)
def test_original_failure_recovery(case_id, raw):
    assert _apply(_RQ[case_id], raw)


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 6시 45분으로 네 명 예약할게요.",
        "오후 6시 45분으로 예약해 주세요?",
        "오후 6시 45분으로 예약해 주세요. 저녁 7시 20분에 자리가 있나요?",
        "저녁 7시 20분에 세 명이 앉을 수 있나요? 오후 6시 45분으로 세 명 예약할게요.",
        "저녁 7시 20분에 세 명이 앉을 수 있나요? 그 시간은 확인하지 마시고 내일 오후 6시 45분으로 예약해 주세요.",
        "오후 6시 45분으로 예약하지 말아 주세요.",
        "친구가 오후 6시 45분으로 예약해 주세요.",
    ],
)
def test_ambiguous_or_changed_booking_abstains(utterance):
    assert (
        _apply(
            _FS["FS01"], {"user_action": "confirm", "time": "오후 6시 45분"}, utterance=utterance
        )
        is None
    )


@pytest.mark.parametrize(
    ("utterance", "time"),
    [
        ("오후 6시 45분으로 예약해 주세요. 잠깐만요.", "오후 6시 45분"),
        ("저녁 7시 20분에 세 명이 앉을 수 있나요? 아, 잠깐만요.", "저녁 7시 20분"),
        (_FS["FS09"]["turns"][0]["user_message"], "저녁 7시 20분"),
    ],
)
def test_unresolved_interruption_or_superseded_clock_blocks_recovery(utterance, time):
    raw = {
        "user_action": "select_alternative_time",
        "time": time,
        "selected_time": "오후 6시 45분",
        "party_size": "3명",
    }
    assert _apply(_FS["FS09"], raw, utterance=utterance) is None


def test_replacement_inquiry_accepts_only_current_clock():
    raw = {
        "user_action": "select_alternative_time",
        "time": "저녁 7시 50분",
        "selected_time": "오후 6시 45분",
        "party_size": "3명",
    }
    assert _apply(_FS["FS09"], raw) == policy.SCOPE_REASON
