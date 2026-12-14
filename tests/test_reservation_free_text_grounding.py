"""Offline free-text provenance and ID contracts; no real model invocation."""

import unicodedata
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from experiments.release_schema_constraint.candidate_ids import (
    build_candidate_id_plan,
    decode_candidate_analysis,
)
from experiments.release_schema_constraint.free_text_grounding import (
    build_free_text_plan,
    decode_free_text_analysis,
    free_text_fields,
    free_text_id_instruction,
    free_text_quote_instruction,
    generate_free_text_spans,
    validate_free_text_quotes,
)
from experiments.release_schema_constraint.schema import build_schema
from experiments.release_schema_constraint.semantic_gates import apply_gates

OPERATION = "hair_salon_extraction"
STATE = "collecting_reservation_info"
PRIOR = {
    "date": "2028-12-04",
    "time": None,
    "service_type": "앞머리 커트",
    "designer": "서율",
    "user_name": None,
}
TEXT = "서율 디자이너와 앞머리 커트로 예약했는데 레이어드 커트로 변경해 주세요. 예약자 이름은 김 은하입니다."


def _typed(text=TEXT, *, prior=None, action="continue_collecting"):
    prior = PRIOR if prior is None else prior
    return apply_gates(
        build_candidate_id_plan(build_schema(OPERATION, STATE, conditioned=True), text, prior),
        action=action,
    )


def _plan(text=TEXT, *, prior=None, action="continue_collecting", **kwargs):
    prior = PRIOR if prior is None else prior
    return build_free_text_plan(_typed(text, prior=prior, action=action), prior, **kwargs)


def _id(plan, value):
    matches = [span.candidate_id for span in plan.candidates if span.surface == value]
    assert len(matches) == 1
    return matches[0]


def _response(**changes):
    return {
        "intent": "reservation",
        "user_action": "continue_collecting",
        "date": "K",
        "time": "U",
        "service_type": "K",
        "designer": "K",
        "user_name": "U",
        "selected_time": None,
        **changes,
    }


def test_quote_guard_requires_exact_current_source_not_prior_copy_and_preserves_keys():
    fields = ("service_type", "designer", "user_name")
    native = _response(
        date=None,
        time=None,
        service_type="레이어드 커트",
        designer=None,
        user_name="김 은하",
    )
    assert validate_free_text_quotes(native, TEXT, PRIOR, fields) == native
    # Exact substring is necessary, not a semantic role or completion check.
    for dubious in ("김", "서율", "레이어드 커트"):
        result = {**native, "user_name": dubious}
        assert validate_free_text_quotes(result, TEXT, PRIOR, fields) == result
    invalid_outputs = (
        {**native, "service_type": "앞머리 커트"},
        {**native, "designer": "서율"},
        {**native, "user_name": "김은하"},
        {**native, "user_name": "가상 이름"},
        {**native, "user_name": " 김 은하"},
        {**native, "user_name": ""},
        {**native, "user_name": False},
        {**native, "user_name": []},
        {key: value for key, value in native.items() if key != "user_name"},
    )
    for invalid in invalid_outputs:
        with pytest.raises(ValueError):
            validate_free_text_quotes(invalid, TEXT, PRIOR, fields)
    # No lexical blacklist: a literal code-like value is accepted only if
    # it actually appears in this utterance and differs from the prior.
    assert validate_free_text_quotes({"user_name": "K"}, "이름 K입니다", PRIOR, {"user_name"}) == {
        "user_name": "K"
    }


def test_unicode_prior_equality_only_never_normalizes_source():
    nfd = unicodedata.normalize("NFD", "김은하")
    with pytest.raises(ValueError):
        validate_free_text_quotes({"user_name": nfd}, nfd, {"user_name": "김은하"}, {"user_name"})
    with pytest.raises(ValueError):
        validate_free_text_quotes({"user_name": "김은하"}, nfd, {"user_name": None}, {"user_name"})
    assert validate_free_text_quotes(
        {"user_name": nfd}, nfd, {"user_name": None}, {"user_name"}
    ) == {"user_name": nfd}


def test_shared_morphological_pool_compound_name_and_precise_offsets():
    text = "제 이름은 한이든입니다. 아나스타샤 리는 동행자예요. C컬 펌으로 바꿔 주세요."
    generated, retained = generate_free_text_spans(text)
    values = {span.surface for span in retained}
    assert {"한이든", "아나스타샤 리", "C컬 펌"} <= values
    # Single NNP is not split into arbitrary truncated prefixes.
    assert "한이" not in values
    assert all(text[span.start : span.end] == span.surface for span in generated)
    assert len({(span.start, span.end) for span in generated}) == len(generated)
    assert tuple(sorted(generated, key=lambda span: (span.start, span.end))) == generated
    assert len({span.candidate_id for span in generated}) == len(generated)


def test_prefix_fallback_recovers_nominal_end_after_non_nominal_stem_without_normalizing():
    class SplitTokenizer:
        def tokenize(self, message):
            assert message == "한가람입니다"
            return [
                SimpleNamespace(tag="VV", start=0, len=1),
                SimpleNamespace(tag="NNP", start=1, len=2),
                SimpleNamespace(tag="VCP", start=3, len=1),
                SimpleNamespace(tag="EF", start=3, len=3),
            ]

    generated, retained = generate_free_text_spans("한가람입니다", tokenizer=SplitTokenizer())
    assert {span.surface for span in retained} == {"한가람", "가람"}
    assert all(span.surface == "한가람입니다"[span.start : span.end] for span in generated)


def test_typed_plan_not_mutated_and_decoding_preserves_exact_native_contract():
    typed = _typed()
    original = deepcopy(typed.schema)
    free = build_free_text_plan(typed, PRIOR)
    assert free.fields == ("designer", "service_type", "user_name")
    assert typed.schema == original
    for key in set(original["properties"]) - set(free.fields):
        assert free.schema["properties"][key] == original["properties"][key]
    raw = _response(
        service_type="C" + _id(free, "레이어드 커트"), user_name="N" + _id(free, "김 은하")
    )
    decoded = decode_free_text_analysis(free, raw, TEXT)
    assert decoded == {
        **raw,
        "service_type": "레이어드 커트",
        "designer": None,
        "user_name": "김 은하",
    }
    assert decode_candidate_analysis(typed, decoded, TEXT) == {
        **decoded,
        "date": None,
        "time": None,
    }
    assert "C" + _id(free, "앞머리 커트") not in free.field_choices["service_type"]
    assert "C" + _id(free, "서율") not in free.field_choices["designer"]
    assert "N" + _id(free, "서율") in free.field_choices["user_name"]
    # A source pool is shared on purpose; it does NOT prove the name role.
    unrelated = _response(user_name="N" + _id(free, "서율"))
    assert decode_free_text_analysis(free, unrelated, TEXT)["user_name"] == "서율"


@pytest.mark.parametrize(
    "invalid",
    [None, "", " ", False, "NF99999", "CF001", "N01", "김 은하"],
)
def test_free_field_rejects_invalid_or_ineligible_id(invalid):
    free = _plan()
    with pytest.raises(ValueError):
        decode_free_text_analysis(free, _response(user_name=invalid), TEXT)


def test_rejects_unchanged_id_wrong_prefix_stale_span_extra_keys_and_prior_drift():
    free = _plan()
    candidate_id = _id(free, "김 은하")
    raw = _response(user_name="N" + candidate_id)
    with pytest.raises(ValueError):
        decode_free_text_analysis(free, _response(designer="N" + candidate_id), TEXT)
    with pytest.raises(ValueError):
        decode_free_text_analysis(free, _response(designer="C" + _id(free, "서율")), TEXT)
    with pytest.raises(ValueError):
        decode_free_text_analysis(free, raw, TEXT + "!")
    with pytest.raises(ValueError):
        decode_free_text_analysis(free, {**raw, "unexpected": None}, TEXT)
    other = replace(
        free,
        candidates=tuple(
            replace(span, end=span.end - 1) if span.candidate_id == candidate_id else span
            for span in free.candidates
        ),
    )
    with pytest.raises(ValueError):
        decode_free_text_analysis(other, raw, TEXT)
    with pytest.raises(ValueError):
        build_free_text_plan(_typed(), {**PRIOR, "date": "2028-12-05"})


def test_unknown_branch_still_has_pool_but_nothing_can_update():
    typed = _typed(action="unknown")
    free = build_free_text_plan(typed, PRIOR)
    assert free.candidates and free.generated
    assert free.fields == free_text_fields(typed.schema)
    assert free.field_choices == {field: () for field in free.fields}
    assert free.schema == typed.schema
    raw = _response(
        user_action="unknown",
        date=None,
        time=None,
        service_type=None,
        designer=None,
        user_name=None,
    )
    assert decode_free_text_analysis(free, raw, TEXT) == raw
    with pytest.raises(ValueError):
        decode_free_text_analysis(free, {**raw, "user_name": "K"}, TEXT)
    with pytest.raises(ValueError):
        decode_free_text_analysis(free, _response(), TEXT)


def test_candidate_cap_records_generated_and_retained_exact_ids():
    full = _plan()
    small = _plan(max_candidates=2)
    assert small.truncated
    assert small.generated == full.generated
    assert len(small.candidates) == 2
    assert set(small.candidates) <= set(full.generated)
    removed = next(span for span in full.candidates if span not in small.candidates)
    with pytest.raises(ValueError):
        decode_free_text_analysis(small, _response(user_name="N" + removed.candidate_id), TEXT)
    for options in ({"max_candidates": True}, {"max_candidates": 0}, {"max_window_tokens": 9}):
        with pytest.raises(ValueError):
            generate_free_text_spans(TEXT, **options)


def test_repeated_surface_has_two_distinct_source_positions_and_no_prompt_pool_duplication():
    text = "김은하는 다른 예약자이고 예약자 이름도 김은하입니다."
    free = _plan(text)
    matching = [span for span in free.candidates if span.surface == "김은하"]
    assert len(matching) == 2
    assert matching[0].start < matching[1].start
    assert matching[0].candidate_id != matching[1].candidate_id
    prompt = free_text_id_instruction(free)
    assert all(prompt.count(f'"id": "{span.candidate_id}"') == 1 for span in free.candidates)
    assert "후보 원문 문자열 자체를 출력하지 말고" in prompt
    assert "unknown이면 업무 필드만 JSON null" in prompt
    quote_prompt = free_text_quote_instruction(free.fields)
    assert "JSON null" in quote_prompt and "타인 정보" in quote_prompt
