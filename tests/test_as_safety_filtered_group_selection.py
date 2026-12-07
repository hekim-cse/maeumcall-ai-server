import hashlib
import json
from dataclasses import replace

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_filtered_group_selection import (
    build_filtered_request,
    retained_clause_indices,
    validate_filtered_events,
)
from experiments.as_safety_grouped_event_selection import (
    group_event_candidates,
    grouped_event_messages,
    grouped_event_schema,
    validate_grouped_events,
)
from experiments.as_safety_inventory_selection import MAX_CANDIDATES, build_event_lattice
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice

MESSAGE = "전기포트를 접수해요. 연기가 났어요. 상태를 확인해주세요."
LABELS = {"C001": "ordinary", "C002": "ordinary", "C003": "ordinary"}


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi()


def test_union_keeps_lexical_mention_model_uncertain_and_model_mention():
    assert retained_clause_indices(MESSAGE, dict(LABELS, C003="uncertain")) == {2, 3}
    assert retained_clause_indices(MESSAGE, dict(LABELS, C001="hazard_mention")) == {1, 2}


def test_view_is_stable_strict_subset_with_original_ids_and_group_api(kiwi):
    baseline = build_event_lattice(MESSAGE, kiwi)
    view = build_filtered_request(MESSAGE, baseline, LABELS)
    assert view is not None
    assert view == build_filtered_request(MESSAGE, baseline, dict(reversed(list(LABELS.items()))))
    expected = tuple(c.id for c in baseline.candidates if c.clause_index == 2)
    groups = tuple(g for g in group_event_candidates(baseline) if g.clause_index == 2)
    assert view["candidate_ids"] == expected
    assert len(expected) < len(baseline.candidates)
    assert view["group_ids"] == tuple(g.id for g in groups)
    schema = grouped_event_schema(baseline)
    assert view["schema"]["required"] == [g.id for g in groups]
    assert view["schema"]["properties"] == {g.id: schema["properties"][g.id] for g in groups}
    content = view["messages"][1]["content"]
    assert "전기포트를 접수해요." in content  # Raw context remains.
    assert "[문장 1, 끝" not in content
    assert "[문장 3, 끝" not in content
    group, candidate = next(
        (g, c) for g in groups for c in g.candidates if c.quote == "연기가 났어요"
    )
    payload = {g.id: None for g in groups}
    payload[group.id] = f"{candidate.id}:observed"
    checked = validate_filtered_events(json.dumps(payload), MESSAGE, baseline, LABELS)
    expanded = {g.id: payload.get(g.id) for g in group_event_candidates(baseline)}
    reference = validate_grouped_events(json.dumps(expanded), MESSAGE, baseline)
    assert checked == dict(reference, group_count=len(groups))
    span = checked["events"][0]["event_span"]
    assert (span["clause_index"], span["start"], span["end"], span["quote_sha256"]) == (
        candidate.clause_index,
        candidate.start,
        candidate.end,
        candidate.quote_sha256,
    )


def test_full_retained_request_is_identical_to_control(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    labels = dict.fromkeys(LABELS, "uncertain")
    view = build_filtered_request(MESSAGE, lattice, labels)
    assert view is not None
    assert view["messages"] == grouped_event_messages(MESSAGE, lattice)
    assert view["schema"] == grouped_event_schema(lattice)
    assert view["candidate_ids"] == tuple(c.id for c in lattice.candidates)


def test_excluded_keys_or_candidates_are_rejected(kiwi):
    lattice = build_event_lattice(MESSAGE, kiwi)
    view = build_filtered_request(MESSAGE, lattice, LABELS)
    assert view is not None
    answer = dict.fromkeys(view["group_ids"])
    excluded = next(g for g in group_event_candidates(lattice) if g.id not in answer)
    with pytest.raises(ValidationError, match="group_fields_invalid"):
        validate_filtered_events(
            json.dumps(dict(answer, **{excluded.id: None})), MESSAGE, lattice, LABELS
        )
    answer[view["group_ids"][0]] = f"{excluded.candidates[0].id}:observed"
    with pytest.raises(ValidationError, match="group_selection_invalid"):
        validate_filtered_events(json.dumps(answer), MESSAGE, lattice, LABELS)


def test_empty_view_returns_explicit_abstention(kiwi):
    message = "전기포트를 접수해요. 상태를 확인해주세요."
    baseline = build_event_lattice(message, kiwi)
    labels = {"C001": "ordinary", "C002": "ordinary"}
    assert build_filtered_request(message, baseline, labels) is None
    with pytest.raises(ValidationError, match="filtered_groups_empty"):
        validate_filtered_events("{}", message, baseline, labels)


@pytest.mark.parametrize(
    "labels,code",
    [
        ({"C001": "ordinary", "C002": "ordinary"}, "clause_fields_invalid"),
        (dict(LABELS, C004="ordinary"), "clause_fields_invalid"),
        (dict(LABELS, C003=" ordinary"), "clause_status_invalid"),
        (dict(LABELS, C003=True), "clause_status_invalid"),
    ],
)
def test_malformed_or_padded_gate_never_becomes_abstention(labels, code):
    with pytest.raises(ValidationError, match=code):
        retained_clause_indices(MESSAGE, labels)


def test_source_and_generated_tail_are_verified_before_filtering(kiwi):
    baseline = build_event_lattice(MESSAGE, kiwi)
    with pytest.raises(ValidationError, match="lattice_mismatch"):
        build_filtered_request(MESSAGE.replace("포트", "밥솥"), baseline, LABELS)
    corrupt = replace(baseline.generated[0], quote="조작")
    generated = (corrupt, *baseline.generated[1:])
    forged = replace(baseline, generated=generated, candidates=generated[:MAX_CANDIDATES])
    with pytest.raises(ValidationError, match="candidate_invalid"):
        build_filtered_request(MESSAGE, forged, LABELS)


def test_no_replenishment_from_truncated_tail():
    message = "가" * MAX_CANDIDATES + ". 연기가 났어요."
    clauses = split_clauses(message)
    positions = [(1, i, i + 1) for i in range(MAX_CANDIDATES)] + [(2, 0, len(clauses[1]) - 1)]
    generated = tuple(
        SourceCandidate(
            id=f"P{i:03}",
            clause_index=clause,
            start=start,
            end=end,
            quote=clauses[clause - 1][start:end],
            quote_sha256=hashlib.sha256(clauses[clause - 1][start:end].encode()).hexdigest(),
        )
        for i, (clause, start, end) in enumerate(positions, 1)
    )
    baseline = SourceLattice(
        hashlib.sha256(message.encode()).hexdigest(), generated[:MAX_CANDIDATES], generated
    )
    assert baseline.truncated
    labels = {"C001": "ordinary", "C002": "ordinary"}
    assert retained_clause_indices(message, labels) == {2}
    assert build_filtered_request(message, baseline, labels) is None
    forged_tail = (*generated[:-1], replace(generated[-1], quote_sha256="0" * 64))
    forged = replace(baseline, generated=forged_tail)
    with pytest.raises(ValidationError, match="candidate_invalid"):
        build_filtered_request(message, forged, labels)
