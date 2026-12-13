from dataclasses import replace

import pytest

from experiments.release_schema_constraint.candidate_ids import (
    build_candidate_id_plan,
    decode_candidate_analysis,
)
from experiments.release_schema_constraint.schema import build_schema


def plan(text, *, prior=None, reverse_fields=()):
    return build_candidate_id_plan(
        build_schema("study_room_extraction", "collecting_reservation_info", conditioned=True),
        text,
        prior
        or {"date": "2028-12-04", "start_time": "오후 2시", "duration": None, "party_size": None},
        reverse_fields=reverse_fields,
    )


def response(**fields):
    return {
        "intent": "reservation",
        "user_action": "continue_collecting",
        "date": "K",
        "start_time": "K",
        "duration": "U",
        "party_size": "U",
        "user_name": None,
        "selected_time": None,
        **fields,
    }


def test_exact_offsets_and_multiple_mentions_include_prior_and_negative():
    text = "오후 2시는 말고 오후 5시에, 세 명이 한 시간 30분 이용합니다."
    p = plan(text)
    assert [(c.surface, c.selection_id) for c in p.candidates if c.field == "start_time"] == [
        ("오후 2시", None),
        ("오후 5시", "C02"),
    ]
    assert [(c.surface, c.selection_id) for c in p.candidates if c.field == "duration"] == [
        ("한 시간 30분", "N01"),
    ]
    assert all(text[c.start : c.end] == c.surface for c in p.candidates)
    assert decode_candidate_analysis(
        p, response(start_time="C02", duration="N01", party_size="N01"), text
    ) == {
        **response(),
        "date": None,
        "start_time": "오후 5시",
        "duration": "한 시간 30분",
        "party_size": "세 명",
    }


def test_repeat_spans_and_reversal_do_not_reorder_display():
    text = "세 명 또는 네 명, 세 명은 아닙니다."
    p = plan(text)
    q = plan(text, reverse_fields=("party_size",))
    assert (
        [c.surface for c in p.candidates]
        == [c.surface for c in q.candidates]
        == ["세 명", "네 명", "세 명"]
    )
    assert [c.selection_id for c in p.candidates] == ["N01", "N02", "N03"]
    assert [c.selection_id for c in q.candidates] == ["N03", "N02", "N01"]
    assert p.candidates[0].start != p.candidates[2].start


def test_unsupported_loose_date_and_clock_keep_visible_and_not_selectable():
    p = plan("다음 주 오전 10시 또는 11시 30분, 두 시간 이용합니다.")
    assert [(c.surface, c.selection_id) for c in p.candidates if c.field == "date"] == [
        ("다음 주", None)
    ]
    assert [(c.surface, c.selection_id) for c in p.candidates if c.field == "start_time"] == [
        ("오전 10시", "C01"),
        ("11시 30분", None),
    ]
    assert [c.surface for c in p.candidates if c.field == "duration"] == ["두 시간"]


def test_unknown_keeps_native_null_and_rejects_candidate():
    text = "세미나는 네 명이 참석합니다."
    p = plan(text)
    raw = response(
        user_action="unknown", date=None, start_time=None, duration=None, party_size=None
    )
    assert decode_candidate_analysis(p, raw, text) == raw
    with pytest.raises(ValueError):
        decode_candidate_analysis(p, {**raw, "party_size": "N01"}, text)
    with pytest.raises(ValueError):
        decode_candidate_analysis(p, response(date="N01"), text)
    with pytest.raises(ValueError):
        decode_candidate_analysis(p, response(party_size=None), text)
    with pytest.raises(ValueError, match="Candidate label not permitted"):
        decode_candidate_analysis(p, response(party_size=" "), text)
    with pytest.raises(ValueError, match="Candidate response does not match native keys"):
        decode_candidate_analysis(p, {**raw, "unexpected": None}, text)


def test_fails_closed_on_stale_text_invalid_span_or_unparseable_prior():
    text = "오후 3시로 변경해 주세요."
    p = plan(text)
    with pytest.raises(ValueError):
        decode_candidate_analysis(p, response(start_time="C01"), text + "!")
    bad = replace(p, candidates=(replace(p.candidates[0], end=1),))
    with pytest.raises(ValueError):
        decode_candidate_analysis(bad, response(start_time="C01"), text)
    q = plan(text, prior={"date": None, "start_time": "아침", "duration": None, "party_size": None})
    assert q.candidates[0].selection_id is None


def test_noncollection_contract_rejected_and_original_schema_intact():
    text = "두 명"
    schema = build_schema("restaurant_extraction", "confirming_info", conditioned=True)
    with pytest.raises(ValueError):
        build_candidate_id_plan(schema, text, {"date": None, "time": None, "party_size": None})
    native = build_schema("restaurant_extraction", "collecting_reservation_info", conditioned=True)
    p = build_candidate_id_plan(native, text, {"date": None, "time": None, "party_size": None})
    assert native != p.schema
    assert native == build_schema(
        "restaurant_extraction", "collecting_reservation_info", conditioned=True
    )
