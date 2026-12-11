"""Mutation regressions for the reviewed sparse scorer validation boundary."""

from copy import deepcopy

import pytest

from experiments.as_safety_v2 import sparse_event_scoring as historical
from experiments.as_safety_v2.sparse_event_scoring_v2 import summarize


def _row(cid, arm, retained, *, gate=None, status="ok", failed=False):
    filtered = arm.startswith("filtered_")
    return {
        "case_id": cid,
        "arm": arm,
        "status": status,
        "predictions": [],
        "raw_coordinates": [],
        "decision": None if failed else "no_event",
        "abstained": None if failed else False,
        "selection_valid": not failed,
        "elapsed_seconds": 1.0 if failed or not filtered else 2.0,
        "calls": 1 if failed or not filtered else 2,
        "gate_elapsed_seconds": 1.0 if filtered else None,
        "selection_elapsed_seconds": None if failed else 1.0,
        "retained_coordinates": retained,
        "gate_decisions": gate,
    }


def _fixture():
    cases = [
        {"id": cid, "user_message": "가나다라마바사아자차", "references": []} for cid in ("A", "B")
    ]
    allowed = {"A": [[1, 0, 2], [1, 3, 5], [1, 6, 8]], "B": [[1, 1, 3]]}
    groups = {
        "A": {"G001": allowed["A"][:1], "G002": allowed["A"][1:2], "G003": allowed["A"][2:]},
        "B": {"G001": allowed["B"]},
    }
    gate = {"G001": "ordinary", "G002": "event", "G003": "abstain"}
    rows = []
    for arm in historical.ARMS:
        if arm.startswith("filtered_"):
            rows.append(_row("A", arm, allowed["A"][1:], gate=gate.copy()))
            rows.append(_row("B", arm, [], status="gate:timeout", failed=True))
        else:
            rows.append(_row("A", arm, allowed["A"]))
            rows.append(_row("B", arm, allowed["B"]))
    return cases, rows, allowed, groups


def _score(fixture, scorer=summarize):
    cases, rows, allowed, groups = fixture
    return scorer(cases, [], rows, allowed_coordinates=allowed, group_coordinates=groups)


def _mutate_both_filtered(fixture, cid, mutation):
    rows = [
        row for row in fixture[1] if row["case_id"] == cid and row["arm"].startswith("filtered_")
    ]
    assert len(rows) == 2
    for row in rows:
        mutation(row)


def test_reviewed_boundary_preserves_all_historical_metrics():
    fixture = _fixture()
    assert _score(fixture) == _score(fixture, historical.summarize)


def test_group_partition_is_mandatory_not_optional():
    cases, rows, allowed, _ = _fixture()
    with pytest.raises(TypeError, match="group_coordinates"):
        summarize(cases, [], rows, allowed_coordinates=allowed)
    # Previously this could bypass group membership and retention validation.
    assert historical.summarize(cases, [], rows, allowed_coordinates=allowed)
    with pytest.raises(ValueError, match="frozen group coordinate mapping is required"):
        summarize(cases, [], rows, allowed_coordinates=allowed, group_coordinates=None)


def test_group_partition_missing_case_is_rejected():
    fixture = _fixture()
    fixture[3].pop("B")
    with pytest.raises(ValueError, match="group cohort differs"):
        _score(fixture)


def test_both_filtered_arms_same_bogus_key_rejected_by_frozen_group_partition():
    fixture = deepcopy(_fixture())

    def mutate(row):
        row["gate_decisions"]["G999"] = row["gate_decisions"].pop("G003")

    _mutate_both_filtered(fixture, "A", mutate)
    # Paired agreement alone does not prove that the keys match the frozen groups.
    cases, rows, allowed, _ = fixture
    assert historical.summarize(cases, [], rows, allowed_coordinates=allowed)
    with pytest.raises(ValueError, match="gate keys differ from frozen groups"):
        _score(fixture)


def test_both_filtered_arms_dropping_abstain_coordinates_is_rejected():
    fixture = deepcopy(_fixture())
    _mutate_both_filtered(fixture, "A", lambda row: row["retained_coordinates"].pop())
    cases, rows, allowed, _ = fixture
    assert historical.summarize(cases, [], rows, allowed_coordinates=allowed)
    with pytest.raises(ValueError, match="retained coordinates differ from nonordinary groups"):
        _score(fixture)


def test_shared_gate_failures_with_same_metadata_and_different_reason_are_rejected():
    fixture = _fixture()
    row = next(r for r in fixture[1] if r["case_id"] == "B" and r["arm"] == "filtered_capped")
    row["status"] = "gate:transport_error"
    # Historical gate signature only compared availability, retention and time.
    assert _score(fixture, historical.summarize)
    with pytest.raises(ValueError, match="same failed gate reason"):
        _score(fixture)
