import json
from dataclasses import replace

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import (
    MAX_CANDIDATES,
    build_event_lattice,
    build_target_lattice,
    event_messages,
    event_schema,
    target_messages,
    target_schema,
    validate_events,
    validate_target,
)
from experiments.as_safety_v2.json_contract import ValidationError

MESSAGE = "점검받을 제품은 휴대용 프린터입니다. 모터에서 연기가 났어요. 어댑터에서 불꽃이 튀었어요."


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi()


def _candidate(lattice, quote, clause_index):
    return next(
        c for c in lattice.candidates if c.quote == quote and c.clause_index == clause_index
    )


def _raw_events(ids, *, occurrence="observed", overflow=False):
    return json.dumps(
        {
            "events": [{"event_id": i, "occurrence": occurrence} for i in ids],
            "overflow": overflow,
        }
    )


def test_compact_target_keeps_copula_free_compound_and_distractors(kiwi):
    lattice = build_target_lattice(MESSAGE, kiwi)
    target = _candidate(lattice, "휴대용 프린터", 1)
    assert _candidate(lattice, "어댑터", 3)
    assert "휴대용 프린터입니다" not in {c.quote for c in lattice.candidates}
    assert build_target_lattice(MESSAGE, kiwi) == lattice
    resolved = validate_target(json.dumps({"target_id": target.id}), MESSAGE, lattice)
    assert resolved == {
        "clause_index": target.clause_index,
        "quote": target.quote,
        "start": target.start,
        "end": target.end,
        "quote_sha256": target.quote_sha256,
    }


def test_event_pool_keeps_occurrence_endings_without_product_labels(kiwi):
    message = "제품을 접수해 주세요. 연기가 나지 않았어요. 불꽃이 튀었는지 모르겠어요."
    lattice = build_event_lattice(message, kiwi)
    negative = _candidate(lattice, "연기가 나지 않았어요", 2)
    uncertain = _candidate(lattice, "불꽃이 튀었는지 모르겠어요", 3)
    assert not any(c.quote == "연기" for c in lattice.candidates)
    raw = json.dumps(
        {
            "events": [
                {"event_id": negative.id, "occurrence": "nonoccurring"},
                {"event_id": uncertain.id, "occurrence": "uncertain"},
            ],
            "overflow": False,
        }
    )
    events = validate_events(raw, message, lattice)
    assert [item["event_span"]["quote"] for item in events["events"]] == [
        negative.quote,
        uncertain.quote,
    ]
    assert [item["occurrence"] for item in events["events"]] == ["nonoccurring", "uncertain"]


def test_requests_show_exact_visible_ids_without_gold(kiwi):
    target = build_target_lattice(MESSAGE, kiwi)
    event = build_event_lattice(MESSAGE, kiwi)
    target_ids = [c.id for c in target.candidates]
    event_ids = [c.id for c in event.candidates]
    assert target_schema(target)["properties"]["target_id"]["anyOf"][0]["enum"] == target_ids
    properties = event_schema(event)["properties"]["events"]["items"]["properties"]
    assert properties["event_id"]["enum"] == event_ids
    for lattice, messages in (
        (target, target_messages(MESSAGE, target)),
        (event, event_messages(MESSAGE, event)),
    ):
        content = messages[1]["content"]
        for c in lattice.candidates:
            assert f"{c.id} [{c.clause_index}:{c.start}-{c.end}] {c.quote}" in content


def test_target_abstention_and_empty_events_are_no_selection(kiwi):
    target = build_target_lattice(MESSAGE, kiwi)
    event = build_event_lattice(MESSAGE, kiwi)
    assert validate_target('{"target_id":null}', MESSAGE, target) is None
    assert validate_events('{"events":[],"overflow":false}', MESSAGE, event) == {
        "events": [],
        "overflow": False,
    }


@pytest.mark.parametrize(
    "raw",
    (
        '{"target_id":"P9999"}',
        '{"target_id":1}',
        '{"target_id":true}',
        '{"target_id":null,"extra":"P001"}',
        '{"target_id":"P001","target_id":null}',
        '{"target_id":NaN}',
    ),
)
def test_target_rejects_invalid_or_fabricated_ids(kiwi, raw):
    lattice = build_target_lattice(MESSAGE, kiwi)
    with pytest.raises(ValidationError):
        validate_target(raw, MESSAGE, lattice)


def test_event_rejects_unknown_duplicates_overlap_and_wrong_order(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    first = _candidate(lattice, "연기가 났어요", 2)
    overlapping = _candidate(lattice, "모터에서 연기가 났어요", 2)
    second = _candidate(lattice, "불꽃이 튀었어요", 3)
    for ids in (
        ["P9999"],
        [first.id, first.id],
        [overlapping.id, first.id],
        [second.id, first.id],
    ):
        with pytest.raises(ValidationError):
            validate_events(_raw_events(ids), MESSAGE, lattice)
    assert [
        event["event_span"]["quote"]
        for event in validate_events(_raw_events([first.id, second.id]), MESSAGE, lattice)["events"]
    ] == [first.quote, second.quote]


@pytest.mark.parametrize(
    "raw",
    (
        '{"events":[],"overflow":true}',
        '{"events":[],"overflow":1}',
        '{"events":null,"overflow":false}',
        '{"events":[{"event_id":"P001","occurrence":"unknown"}],"overflow":false}',
        '{"events":[{"event_id":null,"occurrence":"observed"}],"overflow":false}',
        '{"events":[{"event_id":"P001","occurrence":"observed","extra":0}],"overflow":false}',
    ),
)
def test_event_contract_rejects_invalid_shape_and_occurrence(kiwi, raw):
    lattice = build_event_lattice(MESSAGE, kiwi)
    with pytest.raises(ValidationError):
        validate_events(raw, MESSAGE, lattice)


def test_repeated_surface_forms_have_distinct_offsets(kiwi):
    message = "연기가 났고 연기가 났고 전원을 껐어요."
    lattice = build_event_lattice(message, kiwi)
    copies = sorted(
        (c for c in lattice.candidates if c.quote == "연기가 났고"), key=lambda c: c.start
    )
    assert len(copies) == 2
    selected = validate_events(_raw_events([c.id for c in copies]), message, lattice)
    assert [x["event_span"]["start"] for x in selected["events"]] == [c.start for c in copies]


def test_bounded_lattice_rejects_truncated_id(kiwi):
    message = " ".join(f"제품{index}에서 연기가 났어요." for index in range(50))
    lattice = build_event_lattice(message, kiwi)
    assert lattice.truncated
    assert len(lattice.candidates) == MAX_CANDIDATES
    assert lattice.candidates == lattice.generated[:MAX_CANDIDATES]
    hidden = lattice.generated[MAX_CANDIDATES]
    assert hidden.id not in event_messages(message, lattice)[1]["content"]
    with pytest.raises(ValidationError, match="candidate_id_invalid"):
        validate_events(_raw_events([hidden.id]), message, lattice)


def test_lattice_source_and_offsets_are_checked(kiwi):
    lattice = build_target_lattice(MESSAGE, kiwi)
    with pytest.raises(ValidationError, match="lattice_mismatch"):
        target_messages(MESSAGE + " 확인해 주세요.", lattice)
    first = lattice.generated[0]
    corrupt = replace(first, quote=first.quote + "가")
    generated = (corrupt, *lattice.generated[1:])
    forged = replace(lattice, generated=generated, candidates=generated[:MAX_CANDIDATES])
    with pytest.raises(ValidationError, match="candidate_invalid"):
        validate_target(json.dumps({"target_id": first.id}), MESSAGE, forged)


def test_nominal_and_ending_fallbacks_keep_raw_candidates(kiwi):
    target = build_target_lattice("움직여요.", kiwi)
    assert any(c.quote == "움직여요" for c in target.candidates)
    event = build_event_lattice("연기.", kiwi)
    assert any(c.quote == "연기" for c in event.candidates)


@pytest.mark.parametrize("value", (" {id}", "{id} ", "{id}\t", "  "))
def test_target_and_event_ids_reject_whitespace_padding(kiwi, value):
    target = build_target_lattice(MESSAGE, kiwi)
    event = build_event_lattice(MESSAGE, kiwi)
    target_id = value.format(id=target.candidates[0].id)
    event_id = value.format(id=event.candidates[0].id)
    with pytest.raises(ValidationError, match="candidate_id_invalid"):
        validate_target(json.dumps({"target_id": target_id}), MESSAGE, target)
    with pytest.raises(ValidationError, match="candidate_id_invalid"):
        validate_events(_raw_events([event_id]), MESSAGE, event)


@pytest.mark.parametrize("occurrence", (" observed", "observed ", "uncertain\t", "  "))
def test_event_occurrence_rejects_whitespace_padding(kiwi, occurrence):
    lattice = build_event_lattice(MESSAGE, kiwi)
    raw = _raw_events([lattice.candidates[0].id], occurrence=occurrence)
    with pytest.raises(ValidationError, match="occurrence_invalid"):
        validate_events(raw, MESSAGE, lattice)
