from dataclasses import replace

import pytest

from experiments.as_safety_grouped_event_selection import EventGroup
from experiments.as_safety_v2.source_lattice import SourceCandidate
from scripts import audit_as_safety_event_semantic_errors as audit


def make_group(number, end, starts):
    group_id = f"G{number:03}"
    return EventGroup(
        id=group_id,
        clause_index=1,
        end=end,
        candidates=tuple(
            SourceCandidate(f"P{number}{i}", 1, start, end, "", "")
            for i, start in enumerate(starts)
        ),
    )


def test_independent_diagnosis_separates_errors_and_abstentions():
    groups = (
        make_group(1, 10, (1, 3, 5)),
        make_group(2, 20, (11, 13, 15)),
        make_group(3, 30, (21, 23, 25)),
        make_group(4, 40, (31, 33, 35)),
        make_group(5, 50, (41,)),
        make_group(6, 60, (51,)),
    )
    payload = {
        "G001": "P10:observed",
        "G002": "P22:uncertain",
        "G003": "P31:nonoccurring",
        "G004": None,
        "G005": "P50:observed",
        "G006": None,
    }
    gold = [
        ((1, 3, 10), "observed"),
        ((1, 13, 20), "observed"),
        ((1, 23, 30), "nonoccurring"),
        ((1, 33, 40), "uncertain"),
        # Missing end group must not be treated as null or as selected.
        ((1, 71, 80), "observed"),
    ]
    result = audit.diagnose(groups, payload, gold)
    assert result == {
        "cases": 1,
        "groups": 6,
        "candidates": 14,
        "expected_events": 5,
        "gold_candidates_visible": 4,
        "gold_end_groups": 4,
        "nongold_end_groups": 2,
        "null_groups": 2,
        "selected_groups": 4,
        "selected_gold_end_groups": 3,
        "missed_gold_end_groups": 1,
        "selected_nongold_end_groups": 1,
        "rejected_nongold_end_groups": 1,
        "start_overreach": 1,
        "start_underreach": 1,
        "exact_span": 1,
        "gold_end_occurrence_correct": 2,
        "span_occurrence_correct": 1,
        "selected_observed": 2,
        "selected_uncertain": 1,
        "selected_nonoccurring": 1,
        "selected_longest": 2,
        "selected_shortest": 2,
        "selected_multi_option_groups": 3,
        "selected_multi_option_longest": 1,
        "selected_multi_option_shortest": 1,
    }


@pytest.mark.parametrize("payload", [{}, {"G001": "P20:observed"}, {"G001": "P10:invalid"}])
def test_rejects_differing_group_inventory_and_choices(payload):
    with pytest.raises(ValueError):
        audit.diagnose((make_group(1, 10, (3,)),), payload, [])


def test_ambiguous_gold_end_rejected():
    with pytest.raises(ValueError, match="ambiguous"):
        audit.diagnose(
            (make_group(1, 10, (3, 5)),),
            {"G001": None},
            [((1, 3, 10), "observed"), ((1, 5, 10), "observed")],
        )


def test_candidate_with_wrong_end_rejected():
    group = make_group(1, 10, (3,))
    invalid = replace(group, candidates=(replace(group.candidates[0], end=12),))
    with pytest.raises(ValueError, match="boundary differs"):
        audit.diagnose((invalid,), {"G001": None}, [])


def test_pinned_evidence_rejects_mutation(tmp_path):
    path = tmp_path / "result.json"
    path.write_text("{}")
    digest = audit.hashlib.sha256(path.read_bytes()).hexdigest()
    assert audit._read_pinned(path, digest) == {}
    path.write_text('{"changed":true}')
    with pytest.raises(ValueError, match="pinned evidence differs"):
        audit._read_pinned(path, digest)


def test_incomplete_replay_rejected(monkeypatch):
    reference = {"summary": {"complete": False, "attempted_calls": 36, "valid_paired_cases": 18}}
    monkeypatch.setattr(audit, "_read_pinned", lambda *args: reference)
    monkeypatch.setattr(audit.v2, "replay", lambda *args: reference)
    with pytest.raises(ValueError, match="complete published replay required"):
        audit.audit(None, None)
