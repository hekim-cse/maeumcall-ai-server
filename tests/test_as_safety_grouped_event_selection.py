import json
from dataclasses import replace

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_grouped_event_selection import (
    group_event_candidates,
    grouped_event_messages,
    grouped_event_schema,
    validate_grouped_events,
)
from experiments.as_safety_inventory_selection import build_event_lattice
from experiments.as_safety_v2.json_contract import ValidationError

MESSAGE = "전기포트를 접수해요. 연기가 났고 전원이 꺼졌어요."


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi()


def _find(groups, quote, clause_index):
    return next(
        (group, candidate)
        for group in groups
        for candidate in group.candidates
        if candidate.quote == quote and candidate.clause_index == clause_index
    )


def _empty(groups):
    return {group.id: None for group in groups}


def test_same_endpoint_alternatives_share_one_required_schema_field(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    assert group_event_candidates(lattice) == groups
    assert len({(group.clause_index, group.end) for group in groups}) == len(groups)
    assert {c.id for group in groups for c in group.candidates} == {
        c.id for c in lattice.candidates
    }
    full, _ = _find(groups, "연기가 났고", 2)
    short, _ = _find(groups, "났고", 2)
    assert full == short
    schema = grouped_event_schema(lattice)
    assert schema["required"] == [group.id for group in groups]
    assert not schema["additionalProperties"]
    for group in groups:
        choices = schema["properties"][group.id]["anyOf"]
        assert choices[0] == {"type": "null"}
        assert set(choices[1]["enum"]) == {
            f"{c.id}:{occurrence}"
            for c in group.candidates
            for occurrence in ("nonoccurring", "observed", "uncertain")
        }


def test_prompt_contains_only_source_candidates_and_all_group_keys(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    content = grouped_event_messages(MESSAGE, lattice)[1]["content"]
    assert "전기포트를 접수해요." in content
    assert "일반 고장" in content
    for group in groups:
        assert f"{group.id} [문장 {group.clause_index}, 끝 {group.end}]" in content
        for candidate in group.candidates:
            assert f"{candidate.id}={candidate.quote}" in content
    with pytest.raises(ValidationError, match="lattice_mismatch"):
        grouped_event_messages(MESSAGE + " 확인해주세요.", lattice)


def test_all_null_is_valid_abstention_not_a_positive_event(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    checked = validate_grouped_events(json.dumps(_empty(groups)), MESSAGE, lattice)
    assert checked == {
        "events": [],
        "selected_count": 0,
        "group_count": len(groups),
        "overlap_conflicts": [],
    }


def test_valid_separate_events_sorted_even_if_json_keys_reversed(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    first, smoke = _find(groups, "연기가 났고", 2)
    second, power = _find(groups, "전원이 꺼졌어요", 2)
    payload = _empty(reversed(groups))
    payload[first.id] = f"{smoke.id}:observed"
    payload[second.id] = f"{power.id}:uncertain"
    checked = validate_grouped_events(json.dumps(payload), MESSAGE, lattice)
    assert checked["selected_count"] == 2
    assert checked["group_count"] == len(groups)
    assert checked["overlap_conflicts"] == []
    assert [item["event_span"] for item in checked["events"]] == [
        {
            "clause_index": candidate.clause_index,
            "quote": candidate.quote,
            "start": candidate.start,
            "end": candidate.end,
            "quote_sha256": candidate.quote_sha256,
        }
        for candidate in (smoke, power)
    ]
    assert [item["occurrence"] for item in checked["events"]] == ["observed", "uncertain"]


def test_overlap_across_groups_is_semantic_conflict_not_contract_failure(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    first, smoke = _find(groups, "연기가 났고", 2)
    second, overlap = _find(groups, "연기가 났고 전원이 꺼졌어요", 2)
    payload = _empty(groups)
    payload[first.id] = f"{smoke.id}:observed"
    payload[second.id] = f"{overlap.id}:observed"
    checked = validate_grouped_events(json.dumps(payload), MESSAGE, lattice)
    assert checked["selected_count"] == 2
    assert len(checked["events"]) == 2
    assert checked["overlap_conflicts"] == [
        {
            "left_group": first.id,
            "right_group": second.id,
            "left_event_id": smoke.id,
            "right_event_id": overlap.id,
        }
    ]


@pytest.mark.parametrize("value", ["P9999:observed", "P001:bad", 1, True, [], {}, ""])
def test_invalid_selection_values_rejected(kiwi, value):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    payload = _empty(groups)
    payload[groups[0].id] = value
    with pytest.raises(ValidationError, match="group_selection_invalid"):
        validate_grouped_events(json.dumps(payload), MESSAGE, lattice)


def test_rejects_missing_unknown_duplicate_group_and_cross_group_candidate(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    payload = _empty(groups)
    missing = dict(payload)
    del missing[groups[0].id]
    with pytest.raises(ValidationError, match="group_fields_invalid"):
        validate_grouped_events(json.dumps(missing), MESSAGE, lattice)
    with pytest.raises(ValidationError, match="group_fields_invalid"):
        validate_grouped_events(json.dumps(dict(payload, G999=None)), MESSAGE, lattice)
    duplicate = json.dumps(payload)[:-1] + f',"{groups[0].id}":null' + "}"
    with pytest.raises(ValidationError, match="duplicate_key"):
        validate_grouped_events(duplicate, MESSAGE, lattice)
    payload[groups[0].id] = f"{groups[1].candidates[0].id}:observed"
    with pytest.raises(ValidationError, match="group_selection_invalid"):
        validate_grouped_events(json.dumps(payload), MESSAGE, lattice)


def test_selected_count_retains_over_three_and_nonoccurring(kiwi):
    message = "전기포트를 접수해요. 연기가 났어요. 냄새가 났어요. 불꽃이 튀었어요. 녹지 않았어요."
    lattice = build_event_lattice(message, kiwi)
    groups = group_event_candidates(lattice)
    payload = _empty(groups)
    for index, quote in enumerate(
        ("연기가 났어요", "냄새가 났어요", "불꽃이 튀었어요", "녹지 않았어요"),
        2,
    ):
        group, candidate = _find(groups, quote, index)
        occurrence = "nonoccurring" if index == 5 else "observed"
        payload[group.id] = f"{candidate.id}:{occurrence}"
    checked = validate_grouped_events(json.dumps(payload), message, lattice)
    assert checked["selected_count"] == 4
    assert checked["events"][-1]["occurrence"] == "nonoccurring"
    assert checked["overlap_conflicts"] == []


def test_lattice_offset_tampering_is_rejected_even_if_groups_are_valid(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    original = lattice.generated[0]
    corrupted = replace(original, quote=original.quote + "가")
    generated = (corrupted, *lattice.generated[1:])
    forged = replace(lattice, generated=generated, candidates=generated[: len(lattice.candidates)])
    groups = group_event_candidates(forged)
    with pytest.raises(ValidationError, match="candidate_invalid"):
        validate_grouped_events(json.dumps(_empty(groups)), MESSAGE, forged)


@pytest.mark.parametrize(
    "value",
    (
        " {id}:observed",
        "{id} :observed",
        "{id}: observed",
        "{id}:observed ",
        "{id}:nonoccurring\t",
        "   ",
    ),
)
def test_group_selection_rejects_padded_id_or_occurrence(kiwi, value):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    answer = _empty(groups)
    answer[groups[0].id] = value.format(id=groups[0].candidates[0].id)
    with pytest.raises(ValidationError, match="group_selection_invalid"):
        validate_grouped_events(json.dumps(answer), MESSAGE, lattice)


@pytest.mark.parametrize("pattern", (" {key}", "{key} ", "{key}\t"))
def test_group_keys_reject_whitespace_padding(kiwi, pattern):
    lattice = build_event_lattice(MESSAGE, kiwi)
    groups = group_event_candidates(lattice)
    answer = _empty(groups)
    del answer[groups[0].id]
    answer[pattern.format(key=groups[0].id)] = None
    with pytest.raises(ValidationError, match="group_fields_invalid"):
        validate_grouped_events(json.dumps(answer), MESSAGE, lattice)
