"""Offline tests for PS field masks and semantic decisions; no model call."""

import json
import unicodedata
from copy import deepcopy
from dataclasses import replace

import pytest

from experiments.release_schema_constraint.candidate_ids import (
    build_candidate_id_plan,
    decode_candidate_analysis,
)
from experiments.release_schema_constraint.free_text_grounding import (
    validate_free_text_quotes,
)
from experiments.release_schema_constraint.schema import build_schema
from experiments.release_schema_constraint.selective_fields import (
    apply_selective_decisions,
    build_selective_proposals,
    finish_selective_delta,
    mask_free_text_fields,
    parse_selective_decisions,
    selective_messages,
    selective_schema,
)
from experiments.release_schema_constraint.semantic_gates import apply_gates

OP = "hair_salon_extraction"
STATE = "collecting_reservation_info"
PRIOR = {
    "date": "2028-12-04",
    "time": "오후 1시",
    "service_type": "앞머리 커트",
    "designer": "이슬",
    "user_name": None,
}
FREE = ("designer", "service_type", "user_name")
TEXT = "동생 이슬은 오후 3시 예약이지만 저는 오후 4시로 갈게요. 시술은 레이어드 커트로 변경하고 담당은 확인 후 알려드릴게요."


def _plan(text=TEXT, action="continue_collecting"):
    return apply_gates(
        build_candidate_id_plan(build_schema(OP, STATE, conditioned=True), text, PRIOR),
        action=action,
    )


def _selection(**fields):
    return {
        "intent": "reservation",
        "user_action": "continue_collecting",
        "date": "K",
        "time": "K",
        "service_type": None,
        "designer": None,
        "user_name": None,
        "selected_time": None,
        **fields,
    }


def _label(plan, field, surface):
    return next(
        c.selection_id for c in plan.candidates if c.field == field and c.surface == surface
    )


def _prepared(text=TEXT):
    plan = _plan(text)
    selection = _selection(
        time=_label(plan, "time", "오후 4시"),
        service_type="레이어드 커트",
        designer="이슬",
        user_name="이슬",
    )
    decoded = decode_candidate_analysis(plan, selection, text)
    masked, rejects = mask_free_text_fields(decoded, text, PRIOR, FREE)
    return plan, selection, decoded, masked, rejects


def test_partial_quote_mask_then_semantics_removes_only_rejected_field():
    plan, selection, decoded, masked, rejects = _prepared()
    before = deepcopy(decoded)
    frozen = deepcopy(masked)
    plan_before = deepcopy(plan)
    assert rejects == {"designer": "unchanged_prior_value"}
    assert masked["designer"] is None
    with pytest.raises(ValueError):
        validate_free_text_quotes(decoded, TEXT, PRIOR, FREE)
    # The exact quote from a different role passes provenance, not semantics.
    assert validate_free_text_quotes(masked, TEXT, PRIOR, FREE) == masked
    proposals = build_selective_proposals(OP, STATE, PRIOR, plan, selection, masked)
    assert set(proposals) == {"service_type", "time", "user_name"}
    assert proposals["time"]["kind"] == "typed"
    assert proposals["time"]["selection_id"] == _label(plan, "time", "오후 4시")
    for field in proposals:
        s = proposals[field]["source"]
        assert TEXT[s["start"] : s["end"]] == s["text"] == proposals[field]["value"]
    assert proposals["user_name"]["kind"] == "free"
    assert proposals["user_name"]["selection_id"] is None
    assert selective_schema(proposals) == {
        "type": "object",
        "properties": {
            field: {"type": "string", "enum": ["A", "R", "H"]}
            for field in ["service_type", "time", "user_name"]
        },
        "required": ["service_type", "time", "user_name"],
        "additionalProperties": False,
    }
    messages = selective_messages(OP, STATE, {**PRIOR, "gold": "DO-NOT-LEAK"}, TEXT, proposals)
    assert [m["role"] for m in messages] == ["system", "user"]
    assert TEXT in messages[1]["content"]
    assert "DO-NOT-LEAK" not in str(messages)
    assert "이번 예약의 담당 디자이너" not in messages[1]["content"]
    assert "이번 예약을 등록할 예약자 명의" in messages[1]["content"]
    choices = parse_selective_decisions(
        '{"service_type":"A","time":"A","user_name":"R"}', proposals
    )
    decided = apply_selective_decisions(masked, proposals, choices)
    final = finish_selective_delta(OP, STATE, decoded, decided)
    assert final == {**decoded, "designer": None, "user_name": None}
    assert final["user_action"] == "continue_collecting"
    assert decoded == before and masked == frozen and plan == plan_before


@pytest.mark.parametrize(
    "value,reason",
    [
        ("", "blank_or_nonliteral_boundary"),
        (" ", "blank_or_nonliteral_boundary"),
        (" 김채온", "blank_or_nonliteral_boundary"),
        ("김채온", "absent_current_source"),
    ],
)
def test_quote_mask_only_invalid_values(value, reason):
    decoded = {
        "intent": "reservation",
        "user_action": "continue_collecting",
        "service_type": "레이어드 커트",
        "designer": None,
        "user_name": value,
    }
    masked, rejects = mask_free_text_fields(decoded, TEXT, PRIOR, FREE)
    assert rejects == {"user_name": reason}
    assert masked == {**decoded, "user_name": None}
    with pytest.raises(ValueError):
        validate_free_text_quotes(decoded, TEXT, PRIOR, FREE)
    assert validate_free_text_quotes(masked, TEXT, PRIOR, FREE) == masked


def test_nfc_equivalent_prior_copy_masks_without_normalizing_current_source():
    old = "김채온"
    nfd = unicodedata.normalize("NFD", old)
    decoded = {"user_action": "continue_collecting", "user_name": nfd}
    assert mask_free_text_fields(decoded, nfd, {"user_name": old}, ["user_name"]) == (
        {**decoded, "user_name": None},
        {"user_name": "unchanged_prior_value"},
    )
    assert mask_free_text_fields(decoded, nfd, {"user_name": None}, ["user_name"]) == (
        decoded,
        {},
    )


@pytest.mark.parametrize("bad", [False, [], 0, {}, ["름"]])
def test_malformed_nonstring_free_field_is_not_masked(bad):
    with pytest.raises(ValueError, match="Malformed free-text"):
        mask_free_text_fields(
            {"user_action": "continue_collecting", "user_name": bad},
            TEXT,
            PRIOR,
            ("user_name",),
        )


def test_unknown_nonnull_cannot_be_disguised_as_selective_hold():
    with pytest.raises(ValueError, match="Unknown action"):
        mask_free_text_fields(
            {"user_action": "unknown", "user_name": "원문 밖"}, TEXT, PRIOR, ["user_name"]
        )
    with pytest.raises(ValueError, match="Missing free-text"):
        mask_free_text_fields({"user_action": "continue_collecting"}, TEXT, PRIOR, ["user_name"])


def test_repeated_free_literal_has_no_fabricated_single_span_but_typed_id_does():
    text = TEXT + " 이슬 선생님 이야기는 따로 전해 주세요. 오후 4시는 확정입니다."
    plan = _plan(text)
    times = [c for c in plan.candidates if c.field == "time" and c.surface == "오후 4시"]
    assert len(times) == 2
    selection = _selection(time=times[-1].selection_id, user_name="이슬")
    decoded = decode_candidate_analysis(plan, selection, text)
    masked, rejects = mask_free_text_fields(decoded, text, PRIOR, FREE)
    assert not rejects
    proposals = build_selective_proposals(OP, STATE, PRIOR, plan, selection, masked)
    name = proposals["user_name"]
    assert name["source"] is None
    assert name["source_matches"] == [
        {"text": "이슬", "start": text.index("이슬"), "end": text.index("이슬") + 2},
        {"text": "이슬", "start": text.rindex("이슬"), "end": text.rindex("이슬") + 2},
    ]
    assert proposals["time"]["source"]["start"] == times[-1].start
    assert proposals["time"]["source_matches"] == [proposals["time"]["source"]]
    assert len(selective_messages(OP, STATE, PRIOR, text, proposals)) == 2


def test_proposal_rejects_tampered_typed_selection_and_prior_and_missing_source():
    plan, selection, decoded, masked, _ = _prepared()
    with pytest.raises(ValueError, match="selected typed source"):
        build_selective_proposals(OP, STATE, PRIOR, plan, {**selection, "time": "K"}, masked)
    with pytest.raises(ValueError, match="differs from selected typed source"):
        build_selective_proposals(OP, STATE, PRIOR, plan, selection, {**masked, "time": "오후 3시"})
    with pytest.raises(ValueError, match="differs from candidate plan"):
        build_selective_proposals(OP, STATE, {**PRIOR, "time": None}, plan, selection, masked)
    # Even if passed a forged span by mistake, the helper rejects it.
    candidates = tuple(
        replace(c, start=0) if c.selection_id == selection["time"] and c.field == "time" else c
        for c in plan.candidates
    )
    with pytest.raises(ValueError, match="differs from selected typed source"):
        build_selective_proposals(
            OP, STATE, PRIOR, replace(plan, candidates=candidates), selection, masked
        )
    with pytest.raises(ValueError, match="Missing exact source"):
        build_selective_proposals(
            OP,
            STATE,
            PRIOR,
            plan,
            {**selection, "user_name": "원문 밖"},
            {**masked, "user_name": "원문 밖"},
        )
    assert decoded["designer"] == "이슬"


@pytest.mark.parametrize(
    "invalid",
    [
        '{"time":"A","time":"R"}',
        '{"time":"A","extra":"A"}',
        '{"time":true}',
        '{"time":null}',
        '{"time":["A"]}',
        '{"time":"approved"}',
        "{}",
        "[]",
        "null",
        '{"time":"A"} trailing',
        '```json\n{"time":"A"}\n```',
    ],
)
def test_semantic_verifier_rejects_malformed_or_unexpected_decisions(invalid):
    with pytest.raises(ValueError):
        parse_selective_decisions(invalid, {"time": {}})


def test_all_mask_changes_collection_action_but_preserves_original_null_action():
    plan, selection, decoded, masked, _ = _prepared()
    proposals = build_selective_proposals(OP, STATE, PRIOR, plan, selection, masked)
    decisions = parse_selective_decisions(
        json.dumps({"service_type": "H", "time": "R", "user_name": "R"}), proposals
    )
    all_masked = apply_selective_decisions(masked, proposals, decisions)
    final = finish_selective_delta(OP, STATE, decoded, all_masked)
    assert final == {**all_masked, "user_action": "unknown"}
    assert final["intent"] == "reservation" and final["selected_time"] is None
    assert all_masked["user_action"] == "continue_collecting"
    assert finish_selective_delta(OP, STATE, all_masked, all_masked) == all_masked
    assert finish_selective_delta(OP, STATE, final, final) == final
    assert selective_schema({}) == {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    }
    assert parse_selective_decisions("{}", {}) == {}
    assert apply_selective_decisions(all_masked, {}, {}) == all_masked


def test_quote_only_mask_changes_action_only_when_preexisting_update_is_dropped():
    plan = _plan()
    selection = _selection(user_name="임의 이름")
    decoded = decode_candidate_analysis(plan, selection, TEXT)
    masked, rejects = mask_free_text_fields(decoded, TEXT, PRIOR, FREE)
    assert rejects == {"user_name": "absent_current_source"}
    assert build_selective_proposals(OP, STATE, PRIOR, plan, selection, masked) == {}
    exact = finish_selective_delta(OP, STATE, decoded, masked)
    assert exact == {**masked, "user_action": "unknown"}
    assert finish_selective_delta(OP, STATE, masked, masked) == masked


@pytest.mark.parametrize(
    "changes",
    [
        {"intent": None},
        {"selected_time": "오후 1시"},
        {"user_action": "unknown"},
        {"user_name": "새로운 값"},
        {"unexpected": None},
    ],
)
def test_finish_rejects_invented_values_metadata_and_action_changes(changes):
    _, _, decoded, masked, _ = _prepared()
    with pytest.raises(ValueError):
        finish_selective_delta(OP, STATE, decoded, {**masked, **changes})


def test_finish_declines_action_downgrade_outside_collection_states():
    _, _, decoded, masked, _ = _prepared()
    with pytest.raises(ValueError, match="collection state"):
        finish_selective_delta(OP, "confirming_info", decoded, masked)
