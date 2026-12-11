from copy import deepcopy

import pytest

from experiments.as_safety_v2.staged_scoring import ARMS, summarize


def _prediction(start, end, occurrence="observed"):
    return dict(clause_index=1, start=start, end=end, occurrence=occurrence)


def _row(
    cid,
    arm,
    coordinates=(),
    *,
    status="ok",
    gate="event",
    abstained=None,
    raw=None,
    groups=(),
    elapsed=1.0,
    calls=1,
):
    return {
        "case_id": cid,
        "arm": arm,
        "status": status,
        "predictions": [_prediction(s, e) for s, e in coordinates],
        "raw_coordinates": [[1, s, e] for s, e in coordinates] if raw is None else raw,
        "gate_decision": None if arm == "flat" else gate,
        "abstained": abstained,
        "calls": calls,
        "elapsed_seconds": elapsed,
        "group_choices": list(groups),
    }


def _fixture():
    message = "가나다라마바사아자차"
    cases = [
        {
            "id": "A",
            "user_message": message,
            "references": [
                {
                    "id": "A-E01",
                    "clause_index": 1,
                    "start": 0,
                    "end": 4,
                    "occurrence_status": "observed",
                }
            ],
        },
        {"id": "B", "user_message": message, "references": []},
    ]
    semantic_rows = [
        {
            "case_id": "A",
            "candidate_id": "A-P002",
            "coordinate": {"clause_index": 1, "start": 0, "end": 6},
            "reference_id": "A-E01",
            "reference_occurrence": "observed",
            "prior_strict_boundary_status": "hold",
            "strict_coordinate_label_changed": False,
            "training_eligible": False,
            "adopted_semantic_decision": "semantic_sufficient_alternative",
            "semantic_label": "semantic_sufficient_alternative",
            "review_status": "adopted_semantic_review",
        }
    ]
    rows = [
        _row("A", "flat", [(0, 6), (7, 9)], elapsed=2),
        _row(
            "B",
            "flat",
            status="event_id_duplicate",
            raw=[[1, 0, 4], [1, 0, 4], [1, 2, 5]],
            elapsed=4,
        ),
        _row("A", "gated_flat", [(0, 4)], elapsed=3, calls=2),
        _row("B", "gated_flat", gate="no_event", abstained=False, elapsed=1),
        _row(
            "A",
            "gated_grouped_multi",
            [(0, 4), (0, 6)],
            groups=("selected", "selected"),
            elapsed=4,
            calls=2,
        ),
        _row("B", "gated_grouped_multi", gate="no_event", abstained=False, elapsed=1),
        _row(
            "A",
            "gated_grouped_single",
            [(0, 4)],
            groups=("selected", "implicit_none"),
            elapsed=5,
            calls=2,
        ),
        _row("B", "gated_grouped_single", gate="no_event", abstained=False, elapsed=1),
        _row("A", "gated_explicit", groups=("abstain",), abstained=True, elapsed=5, calls=2),
        _row("B", "gated_explicit", gate="no_event", abstained=False, elapsed=1),
    ]
    allowed = {"A": [[1, 0, 4], [1, 0, 6], [1, 7, 9]], "B": [[1, 0, 4], [1, 2, 5]]}
    return cases, semantic_rows, rows, allowed


def test_complete_cohort_and_raw_diagnostics_remain_separate():
    cases, overlay, rows, allowed = _fixture()
    got = summarize(cases, overlay, rows, allowed_coordinates=allowed)
    assert got["case_count"] == 2
    assert got["reference_count"] == 1
    assert tuple(got["arms"]) == ARMS
    flat = got["arms"]["flat"]
    assert flat["valid_contract_rate"]["ratio"] == 0.5
    assert flat["strict"]["omission_rate"]["ratio"] == 1
    assert flat["semantic"]["matched_reference_count"] == 1
    assert flat["semantic"]["known_prediction_precision"]["ratio"] == 1
    assert flat["semantic"]["all_prediction_credited_f1_lower_bound"]["ratio"] == 2 / 3
    assert flat["semantic"]["unresolved_prediction_count"] == 1
    assert flat["raw"]["repeated_coordinates"] == 1
    assert flat["raw"]["distinct_overlap_pairs"] == 1
    assert flat["raw"]["distinct_overlap_case_rate"]["ratio"] == 0.5
    assert flat["approved"]["distinct_overlap_pairs"] == 0
    assert flat["no_reference"]["raw_nonempty_rate"]["ratio"] == 1
    assert flat["no_reference"]["approved_nonempty_rate"]["ratio"] == 0
    assert flat["abstention"]["deliberate_abstention_rate"]["ratio"] is None


def test_gated_single_selection_and_explicit_abstention_and_deltas():
    cases, overlay, rows, allowed = _fixture()
    got = summarize(cases, overlay, rows, allowed_coordinates=allowed)
    single = got["arms"]["gated_grouped_single"]
    multi = got["arms"]["gated_grouped_multi"]
    explicit = got["arms"]["gated_explicit"]
    assert single["strict"]["f1"]["ratio"] == 1
    assert single["strict"]["matched_span_occurrence_rate"]["ratio"] == 1
    assert multi["strict"]["precision"]["ratio"] == 0.5
    assert multi["semantic"]["surplus_approved_coordinate_count"] == 1
    assert multi["semantic"]["known_prediction_precision"]["ratio"] == 0.5
    assert multi["raw"]["distinct_overlap_pairs"] == 1
    assert multi["approved"]["distinct_overlap_pairs"] == 1
    assert single["raw"]["distinct_overlap_pairs"] == 0
    assert single["gate"]["no_reference"]["decisions"]["no_event"] == 1
    assert single["logical_call_count"] == 3
    assert single["latency"]["logical_sum_all_inputs"]["p50_seconds"] == 3
    assert explicit["abstention"]["deliberate_abstention_rate"]["ratio"] == 0.5
    assert explicit["abstention"]["valid_group_choice_abstain_rate"]["ratio"] == 1
    assert explicit["abstention"]["valid_empty_selection_rate"]["ratio"] == 1
    assert explicit["strict"]["omission_rate"]["ratio"] == 1
    pair = got["paired"]["flat->gated_flat"]
    assert pair["common_valid_case_count"] == 1
    assert pair["transitions_all_inputs"]["strict_reference_hits"] == {
        "improved": 1,
        "worsened": 0,
        "unchanged": 1,
    }
    assert pair["logical_latency_delta_all_inputs"]["p50_seconds"] == -1
    assert pair["logical_latency_delta_common_valid"]["p50_seconds"] == 1


@pytest.mark.parametrize(
    "mutation",
    [
        lambda rows: rows.append(rows[0]),
        lambda rows: rows.pop(),
        lambda rows: rows[0].update(case_id="unknown"),
        lambda rows: rows[0].update(arm="unknown"),
        lambda rows: rows[0].update(gate_decision="event"),
        lambda rows: rows[0].update(elapsed_seconds=float("nan")),
        lambda rows: rows[0].update(calls=0),
        lambda rows: rows[0].update(raw_coordinates=[[1, 0, 100]]),
        lambda rows: rows[0].update(raw_coordinates=[[1, 0, 6], [1, 7, 9], [1, 1, 2]]),
        lambda rows: rows[0].update(raw_coordinates=[]),
        lambda rows: rows[1].update(abstained=True),
        lambda rows: rows[2].update(gate_decision="no_event"),
        lambda rows: rows[2].update(group_choices=["unknown"]),
    ],
)
def test_invalid_rows_rejected(mutation):
    cases, overlay, rows, allowed = _fixture()
    mutation(rows)
    with pytest.raises(ValueError):
        summarize(cases, overlay, rows, allowed_coordinates=allowed)


def test_even_unselected_invalid_semantic_labels_are_rejected():
    cases, overlay, rows, allowed = _fixture()
    overlay = deepcopy(overlay)
    overlay[0]["training_eligible"] = True
    with pytest.raises(ValueError, match="semantic alternative"):
        summarize(cases, overlay, rows, allowed_coordinates=allowed)
