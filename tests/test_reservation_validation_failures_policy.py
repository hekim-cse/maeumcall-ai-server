import pytest

from experiments.release_schema_constraint.reservation_validation_failures_policy import (
    COMBINED_REASON,
    FIELD_CONFLICT_REASON,
    INQUIRY_EVIDENCE_REASON,
    recover_validation_failure,
)
from experiments.release_schema_constraint.schema import _FLAT
from services.flow.reservation.hair_salon.llm_structured import (
    _normalize_hair_salon_analysis_result,
)
from services.flow.reservation.hospital.llm_structured import _normalize_hospital_analysis_result

_HOSPITAL = "hospital_extraction"
_SALON = "hair_salon_extraction"
_STATE = "reservation_unavailable"
_OPTIONS = ["오전 10시 15분", "오후 2시 45분"]


def _candidate(operation, utterance, overrides, *, field_conflict, inquiry_evidence):
    normalizer = (
        _normalize_hospital_analysis_result
        if operation == _HOSPITAL
        else _normalize_hair_salon_analysis_result
    )
    raw = {**_FLAT[operation].defaults, **overrides}
    kwargs = {"conversation_state": _STATE, "alternative_times": _OPTIONS}
    with pytest.raises(ValueError) as invalid:
        normalizer(raw, **kwargs)
    result = recover_validation_failure(
        operation,
        _STATE,
        utterance,
        _OPTIONS,
        raw,
        invalid.value,
        field_conflict=field_conflict,
        inquiry_evidence=inquiry_evidence,
    )
    if result:
        normalizer(result[0], **kwargs)
    return result


@pytest.mark.parametrize("enabled", [False, True])
def test_option_readback_with_stray_selection_only_needs_field_repair(enabled):
    result = _candidate(
        _HOSPITAL,
        "오전 10시 15분도 방금 안내해 주신 목록에 있었나요?",
        {"intent": _STATE, "user_action": "ask_other_time", "selected_time": _OPTIONS[0]},
        field_conflict=enabled,
        inquiry_evidence=True,
    )
    if enabled:
        assert result[0]["user_action"] == "unknown"
        assert result[0]["selected_time"] is None
        assert result[1] == FIELD_CONFLICT_REASON
    else:
        assert result is None


@pytest.mark.parametrize(
    ("selected", "field", "evidence", "expected"),
    [
        (None, True, False, None),
        (None, False, True, INQUIRY_EVIDENCE_REASON),
        ("오전 10시 15분", True, False, None),
        ("오전 10시 15분", False, True, None),
        ("오전 10시 15분", True, True, COMBINED_REASON),
    ],
)
def test_new_inquiry_evidence_and_field_repair_have_distinct_effects(
    selected, field, evidence, expected
):
    result = _candidate(
        _HOSPITAL,
        "오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        {"intent": _STATE, "user_action": "ask_other_time", "selected_time": selected},
        field_conflict=field,
        inquiry_evidence=evidence,
    )
    if expected is None:
        assert result is None
    else:
        assert result[1] == expected
        assert result[0]["user_action"] == "ask_other_time"
        assert result[0]["selected_time"] is None


@pytest.mark.parametrize(
    ("utterance", "expected_action", "selected"),
    [
        ("오후 3시 25분에도 커트를 받을 수 있을까요?", "ask_other_time", None),
        (
            "오후 3시 25분에도 커트를 받을 수 있을까요? 그 시각에 시술이 되는지는 따로 확인하지 말아 주세요.",
            "unknown",
            None,
        ),
        (
            "안내해 주신 오전 10시 15분으로 커트 예약 부탁드려요.",
            "select_alternative_time",
            "오전 10시 15분",
        ),
    ],
)
def test_salon_noisy_selection_follows_only_source_supported_action(
    utterance, expected_action, selected
):
    result = _candidate(
        _SALON,
        utterance,
        {
            "intent": "reservation",
            "user_action": "select_alternative_time",
            "selected_time": "오후 3시",
            "service_type": "커트",
        },
        field_conflict=True,
        inquiry_evidence=True,
    )
    assert result[0]["user_action"] == expected_action
    assert result[0]["selected_time"] == selected


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 3시 25분으로 커트 예약 부탁드려요.",
        "오전 10시 15분으로 커트 예약해 주세요. 오후 2시 45분으로 커트 예약해 주세요.",
        "오전 10시 15분으로 커트 예약해 주세요. 그 시각으로 커트 예약해 주세요. 오후 2시 45분으로 커트 예약 부탁드려요.",
        "오후 3시 25분에 커트를 받을 수 있을까요? 그 시각은 더 조회하지 마세요. 오전 10시 15분으로 커트할지는 미정이에요.",
        "안내해 주신 오전 10시 15분보다 30분 뒤로 커트 예약 부탁드려요.",
        "오전 10시 15분에서 30분 뒤로 커트 예약해 주세요.",
        "오전 10시 15분 이후 첫 빈자리로 커트 예약 부탁드려요.",
    ],
)
def test_noisy_selection_never_approves_off_list_or_ambiguous_requested_slot(utterance):
    result = _candidate(
        _SALON,
        utterance,
        {
            "intent": "reservation",
            "user_action": "select_alternative_time",
            "selected_time": "오후 3시",
            "service_type": "커트",
        },
        field_conflict=True,
        inquiry_evidence=True,
    )
    assert result is None or result[0]["user_action"] != "select_alternative_time"


def test_unrelated_field_is_never_discarded_to_recover_inquiry():
    assert (
        _candidate(
            _HOSPITAL,
            "오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
            {
                "intent": _STATE,
                "user_action": "ask_other_time",
                "selected_time": _OPTIONS[0],
                "date": "2040-01-01",
            },
            field_conflict=True,
            inquiry_evidence=True,
        )
        is None
    )


@pytest.mark.parametrize(
    "utterance",
    [
        "예를 들면 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        "예를 들어, 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        "친구가 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        "오후 3시 25분에 외래 진료 빈자리가 남아 있나요? 제 일정이 맞으면요.",
        "오후 3시 25분에 외래 진료 빈자리가 남아 있나요? 친구 진료 문의예요.",
        "오후 3시 25분에 외래 진료 빈자리가 남아 있나요? 이건 예시예요.",
        "오후 3시 25분에 외래 진료 빈자리가 남아 있나요? 그 시간은 더 확인해 주실 필요는 없어요.",
        "제 일정이 맞으면, 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        "제 일정이 맞으면요. 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        "제 일정이 변경 가능하면, 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        "만약 제 일정이 변경 가능하면요. 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        "제 일정은 아직 확인 중이에요. 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
    ],
)
def test_expanded_inquiry_requires_a_current_unconditional_own_request(utterance):
    assert (
        _candidate(
            _HOSPITAL,
            utterance,
            {"intent": _STATE, "user_action": "ask_other_time"},
            field_conflict=True,
            inquiry_evidence=True,
        )
        is None
    )


@pytest.mark.parametrize("remark", ["차는 안 가져가요.", "동행은 못 와요."])
def test_unrelated_negation_does_not_block_an_unconditional_inquiry(remark):
    result = _candidate(
        _HOSPITAL,
        f"{remark} 오후 3시 25분에 외래 진료 빈자리가 남아 있나요?",
        {"intent": _STATE, "user_action": "ask_other_time"},
        field_conflict=False,
        inquiry_evidence=True,
    )
    assert result is not None
    assert result[0]["user_action"] == "ask_other_time"
    assert result[1] == INQUIRY_EVIDENCE_REASON
