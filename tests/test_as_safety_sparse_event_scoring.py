from copy import deepcopy

import pytest

from experiments.as_safety_v2.sparse_event_scoring import ARMS, summarize


def _c(start, end):
    return [1, start, end]


def _prediction(coord, occurrence="observed"):
    ci, start, end = coord
    return dict(clause_index=ci, start=start, end=end, occurrence=occurrence)


def _row(
    cid,
    arm,
    visible,
    *,
    gate=None,
    retained=None,
    raw=None,
    decision="no_event",
    status="ok",
    selection_valid=True,
    occurrence="observed",
    selection_time=2.0,
    gate_time=1.0,
):
    filtered = arm.startswith("filtered_")
    if not filtered:
        gate_time = None
    elapsed = (gate_time or 0) + (selection_time or 0)
    return {
        "case_id": cid,
        "arm": arm,
        "status": status,
        "predictions": [_prediction(c, occurrence) for c in (raw or [])] if status == "ok" else [],
        "raw_coordinates": raw or [],
        "decision": decision,
        "abstained": decision == "abstain" if status == "ok" else None,
        "selection_valid": selection_valid,
        "elapsed_seconds": elapsed,
        "calls": int(gate_time is not None) + int(selection_time is not None),
        "retained_coordinates": visible if retained is None else retained,
        "gate_decisions": gate,
        "gate_elapsed_seconds": gate_time,
        "selection_elapsed_seconds": selection_time,
    }


def _fixture():
    msg = "가나다라마바사아자차카타파하"
    cases = [
        {
            "id": "A",
            "user_message": msg,
            "references": [
                dict(id="A-E1", clause_index=1, start=0, end=2, occurrence_status="nonoccurring")
            ],
        },
        {"id": "B", "user_message": msg, "references": []},
        {
            "id": "C",
            "user_message": msg,
            "references": [
                dict(id="C-E1", clause_index=1, start=0, end=2, occurrence_status="observed")
            ],
        },
    ]
    overlay = [
        {
            "case_id": "A",
            "candidate_id": "A-P02",
            "coordinate": _c(0, 3),
            "reference_id": "A-E1",
            "reference_occurrence": "nonoccurring",
            "prior_strict_boundary_status": "hold",
            "strict_coordinate_label_changed": False,
            "training_eligible": False,
            "adopted_semantic_decision": "semantic_sufficient_alternative",
            "semantic_label": "semantic_sufficient_alternative",
            "review_status": "adopted_semantic_review",
        }
    ]
    allowed = {
        "A": [_c(0, 2), _c(0, 3), _c(2, 4), _c(5, 7), _c(8, 9)],
        "B": [_c(0, 2), _c(1, 3)],
        "C": [_c(0, 2)],
    }
    groups = {
        "A": {
            "G001": allowed["A"][:2],
            "G002": allowed["A"][2:3],
            "G003": allowed["A"][3:4],
            "G004": allowed["A"][4:],
        },
        "B": {"G001": allowed["B"][:1], "G002": allowed["B"][1:]},
        "C": {"G001": allowed["C"]},
    }
    a, b, c = allowed.values()
    gate_a = dict(G001="ordinary", G002="event", G003="ordinary", G004="abstain")
    gate_b = dict(G001="ordinary", G002="ordinary")
    rows = [
        _row("A", ARMS[0], a, raw=[a[0], *a[2:]], decision="select", status="events_invalid"),
        _row("A", ARMS[1], a, raw=[a[1], a[3]], decision="select", occurrence="nonoccurring"),
        _row(
            "A",
            ARMS[2],
            a,
            gate=gate_a,
            retained=[a[2], a[4]],
            raw=[a[0]],
            decision=None,
            status="filtered_id_invalid",
            selection_valid=False,
        ),
        _row("A", ARMS[3], a, gate=gate_a, retained=[a[2], a[4]], decision="abstain"),
        _row("B", ARMS[0], b, raw=b, decision="select", status="event_order_invalid"),
        _row(
            "B",
            ARMS[1],
            b,
            raw=[b[0], b[0]],
            decision=None,
            status="event_id_duplicate",
            selection_valid=False,
        ),
        *[_row("B", arm, b, gate=gate_b, retained=[], selection_time=None) for arm in ARMS[2:]],
        _row("C", ARMS[0], c, raw=c, decision="select"),
        _row("C", ARMS[1], c, raw=c, decision="select"),
        *[
            _row(
                "C",
                arm,
                c,
                gate=None,
                retained=[],
                selection_time=None,
                decision=None,
                status="gate:timeout",
                selection_valid=False,
            )
            for arm in ARMS[2:]
        ],
    ]
    return cases, overlay, rows, allowed, groups


def _run(fixture):
    cases, overlay, rows, allowed, groups = fixture
    return summarize(cases, overlay, rows, allowed_coordinates=allowed, group_coordinates=groups)


def test_raw_over_selection_common_contract_and_semantic_distinctions():
    report = _run(_fixture())
    assert report["case_count"] == 3
    assert report["reference_count"] == 2
    assert tuple(report["arms"]) == ARMS
    uncapped = report["arms"][ARMS[0]]
    assert uncapped["selection_contract_valid_rate"]["ratio"] == 1
    assert uncapped["valid_contract_rate"]["ratio"] == 1 / 3
    assert uncapped["raw"]["over_cap_cases"] == 1
    assert uncapped["raw"]["excess_selections_above_cap"] == 1
    assert uncapped["raw"]["strict_reference_hits"] == 2
    assert uncapped["strict"]["matched_reference_count"] == 1
    assert uncapped["raw"]["distinct_overlap_pairs"] == 1
    assert uncapped["no_reference"]["raw_nonempty_rate"]["ratio"] == 1
    assert uncapped["no_reference"]["approved_nonempty_rate"]["ratio"] == 0
    capped = report["arms"][ARMS[1]]
    assert capped["raw"]["repeated_coordinates"] == 1
    assert capped["strict"]["f1"]["ratio"] == 2 / 5
    assert capped["semantic"]["matched_reference_count"] == 2
    assert capped["semantic"]["unresolved_prediction_count"] == 1
    assert capped["semantic"]["known_prediction_precision"]["ratio"] == 1
    assert capped["semantic"]["all_prediction_credited_f1_lower_bound"]["ratio"] == 4 / 5
    assert capped["occurrence_strata"]["nonoccurring"]["strict_omission_rate"]["ratio"] == 1
    assert capped["occurrence_strata"]["nonoccurring"]["semantic_uncredited_rate"]["ratio"] == 0


def test_gate_retention_abstention_and_stage_latency():
    report = _run(_fixture())
    filtered = report["arms"][ARMS[3]]
    assert filtered["gate"]["decoded_group_decision_counts"] == {
        "event": 1,
        "ordinary": 4,
        "abstain": 1,
    }
    assert filtered["gate"]["available_cases"] == 2
    assert filtered["gate"]["unavailable_cases"] == 1
    assert filtered["gate"]["candidate_retention_rate"]["ratio"] == 2 / 8
    assert (
        filtered["occurrence_strata"]["nonoccurring"]["strict_visible_references_not_retained"] == 1
    )
    assert (
        filtered["occurrence_strata"]["nonoccurring"]["strict_visible_excluded_by_valid_gate"] == 1
    )
    assert filtered["occurrence_strata"]["observed"]["strict_visible_unavailable_gate"] == 1
    assert filtered["occurrence_strata"]["observed"]["strict_visible_excluded_by_valid_gate"] == 0
    assert (
        filtered["occurrence_strata"]["nonoccurring"]["strict_visible_reference_survival"]["ratio"]
        == 0
    )
    assert filtered["selection_stage_called_cases"] == 1
    assert filtered["selection_stage_skipped_cases"] == 2
    assert filtered["selection_contract_valid_rate"]["ratio"] == 1
    assert filtered["abstention"]["valid_deliberate_abstention_rate_all_inputs"]["ratio"] == 1 / 3
    assert filtered["abstention"]["valid_deliberate_abstention_rate_valid_only"]["ratio"] == 1 / 2
    assert filtered["abstention"]["valid_selection_response_abstention_rate"]["ratio"] == 1
    assert filtered["abstention"]["valid_all_ordinary_gate_no_event_count"] == 1
    assert filtered["logical_call_count"] == 4
    assert filtered["latency"]["logical_sum_all_inputs"]["p50_seconds"] == 1
    assert filtered["latency"]["stages"]["selection"]["p50_seconds"] == 2
    assert filtered["latency"]["stages"]["gate"]["count"] == 3
    assert report["arms"][ARMS[2]]["raw"]["outside_retained_coordinates"] == 1
    comparison = report["paired"]["flat_uncapped->filtered_uncapped"]
    assert comparison["strict_reference_hits"] == {
        "increased": 0,
        "decreased": 1,
        "unchanged": 2,
        "sum_delta": -1,
    }
    assert comparison["logical_latency_delta_all_inputs"]["p50_seconds"] == -1
    assert comparison["selection_latency_delta_both_executed"]["count"] == 1
    factor = report["factorial_descriptive"]["raw_over_cap_case_rate"]
    assert factor["cap_effect_without_filter"] == -1 / 3
    assert factor["cap_effect_with_filter"] == 0
    assert factor["interaction_difference_of_differences"] == 1 / 3


@pytest.mark.parametrize(
    "mutation",
    [
        lambda rows: rows.append(rows[0]),
        lambda rows: rows.pop(),
        lambda rows: rows[0].update(arm="unknown"),
        lambda rows: rows[0].update(status=" "),
        lambda rows: rows[0].update(elapsed_seconds=1e308),
        lambda rows: rows[0].update(raw_coordinates=[_c(11, 12)]),
        lambda rows: rows[0].update(retained_coordinates=[]),
        lambda rows: rows[0].update(abstained=True),
        lambda rows: rows[1].update(decision="no_event"),
        lambda rows: rows[1].update(predictions=[]),
        lambda rows: rows[1].update(selection_valid=False),
        lambda rows: rows[2].update(gate_decisions={"G001": "ordinary"}),
        lambda rows: rows[3].update(
            gate_decisions={
                "G001": "ordinary",
                "G002": "event",
                "G003": "ordinary",
                "G004": "event",
            }
        ),
        lambda rows: rows[3].update(retained_coordinates=[_c(0, 2)]),
        lambda rows: rows[3].update(calls=1),
        lambda rows: rows[3].update(gate_elapsed_seconds=5),
        lambda rows: rows[6].update(decision="abstain"),
        lambda rows: rows[10].update(decision="no_event"),
    ],
)
def test_invalid_rows_rejected(mutation):
    fixture = _fixture()
    mutation(fixture[2])
    with pytest.raises(ValueError):
        _run(fixture)


def test_group_partition_invalid():
    fixture = _fixture()
    fixture[4]["A"]["G004"] = fixture[4]["A"]["G001"]
    with pytest.raises(ValueError, match="partition"):
        _run(fixture)


def test_unselected_semantic_overlay_is_still_validated():
    fixture = _fixture()
    fixture[1][0]["training_eligible"] = True
    with pytest.raises(ValueError, match="semantic alternative"):
        _run(fixture)


def test_optional_stage_times_omitted_without_fabricating_values():
    fixture = deepcopy(_fixture())
    for row in fixture[2]:
        row.pop("gate_elapsed_seconds")
        row.pop("selection_elapsed_seconds")
    report = _run(fixture)
    assert report["arms"][ARMS[0]]["latency"]["stages"]["selection"]["count"] == 0
    assert report["arms"][ARMS[0]]["latency"]["stages"]["selection"]["p50_seconds"] is None
