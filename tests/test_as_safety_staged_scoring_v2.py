from copy import deepcopy

import pytest

from experiments.as_safety_v2 import staged_scoring as history
from experiments.as_safety_v2.staged_scoring_v2 import (
    MAX_LOGICAL_SECONDS,
    SEMANTIC_COUNT_KEYS,
    STRICT_COUNT_KEYS,
    summarize,
)

EXACT = [1, 0, 4]
UNSELECTED = [1, 0, 6]
METRIC = "explicit_group_response_case_abstain_rate"


def _fixture():
    cases = [
        {
            "id": cid,
            "user_message": "가나다라마바사아자차",
            "references": [
                {
                    "id": "A-E01",
                    "clause_index": 1,
                    "start": 0,
                    "end": 4,
                    "occurrence_status": "observed",
                }
            ]
            if cid == "A"
            else [],
        }
        for cid in ("A", "B", "C")
    ]
    overlays = [
        {
            "case_id": "A",
            "candidate_id": "A-P002",
            "coordinate": UNSELECTED.copy(),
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
    rows = []
    for case in cases:
        cid = case["id"]
        for arm in history.ARMS:
            row = {
                "case_id": cid,
                "arm": arm,
                "status": "ok",
                "predictions": [],
                "raw_coordinates": [],
                "gate_decision": None,
                "abstained": None,
                "calls": 1,
                "elapsed_seconds": 1.0,
                "group_choices": [],
            }
            if arm == "flat":
                row.update(status="event_order_invalid", raw_coordinates=[EXACT.copy()])
            elif cid == "B":
                row.update(gate_decision="no_event", abstained=False)
            elif cid == "C":
                row.update(gate_decision="abstain", abstained=True)
            else:
                row.update(
                    gate_decision="event",
                    calls=2,
                    elapsed_seconds=2.0,
                    raw_coordinates=[EXACT.copy()],
                    predictions=[
                        {
                            "clause_index": 1,
                            "start": 0,
                            "end": 4,
                            "occurrence": "observed",
                        }
                    ],
                )
                if arm == "gated_grouped_single":
                    row["group_choices"] = ["selected", "implicit_none"]
                if arm == "gated_explicit":
                    row.update(group_choices=["selected", "abstain"], abstained=True)
            rows.append(row)
    return cases, overlays, rows, {c["id"]: [EXACT.copy(), UNSELECTED.copy()] for c in cases}


def _find(rows, cid, arm):
    return next(row for row in rows if (row["case_id"], row["arm"]) == (cid, arm))


def _assert_preserved(old, new):
    if isinstance(old, dict):
        for key, value in old.items():
            _assert_preserved(value, new[key])
    else:
        assert new == old


def test_v2_is_an_additive_supplement_and_fills_zero_counts_only():
    fixture = _fixture()
    cases, overlays, rows, allowed = fixture
    before = deepcopy(fixture)
    old = history.summarize(cases, overlays, rows, allowed_coordinates=allowed)
    new = summarize(cases, overlays, rows, allowed_coordinates=allowed)
    _assert_preserved(old, new)
    assert fixture == before
    assert new["paired"]["flat->gated_explicit"]["common_valid_case_count"] == 0
    for side in ("left", "right"):
        metrics = new["paired"]["flat->gated_explicit"]["common_valid_metrics"][side]
        assert all(metrics["strict"][k] == 0 for k in STRICT_COUNT_KEYS)
        assert all(metrics["semantic"][k] == 0 for k in SEMANTIC_COUNT_KEYS)
        assert metrics["strict"]["f1"]["ratio"] is None
        assert metrics["semantic"]["known_prediction_precision"]["ratio"] is None
        assert metrics["abstention"][METRIC] == dict(numerator=0, denominator=0, ratio=None)


def test_explicit_group_response_rate_excludes_gate_only_cases_and_counts_mixed_selection():
    cases, overlays, rows, allowed = _fixture()
    new = summarize(cases, overlays, rows, allowed_coordinates=allowed)
    explicit = new["arms"]["gated_explicit"]["abstention"]
    assert explicit["deliberate_abstention_rate"] == dict(numerator=2, denominator=3, ratio=2 / 3)
    assert explicit[METRIC] == dict(numerator=1, denominator=1, ratio=1)
    assert explicit["valid_group_choice_abstain_rate"]["ratio"] == 1 / 2
    assert new["arms"]["gated_grouped_single"]["abstention"][METRIC]["ratio"] is None
    common = new["paired"]["gated_grouped_single->gated_explicit"]["common_valid_metrics"]["right"]
    assert common["abstention"][METRIC] == dict(numerator=1, denominator=1, ratio=1)


def test_explicit_group_response_rate_is_undefined_when_only_gate_exits_valid():
    cases, overlays, rows, allowed = _fixture()
    _find(rows, "A", "gated_explicit").update(
        status="events_invalid", predictions=[], abstained=None
    )
    explicit = summarize(cases, overlays, rows, allowed_coordinates=allowed)["arms"][
        "gated_explicit"
    ]["abstention"]
    # The rejected group map retains raw metadata but cannot count as deliberate abstention.
    assert explicit["deliberate_abstention_rate"]["ratio"] == 1 / 2
    assert explicit[METRIC] == dict(numerator=0, denominator=0, ratio=None)
    assert explicit["valid_group_choice_abstain_rate"]["ratio"] is None


@pytest.mark.parametrize(
    "elapsed", [float("nan"), float("inf"), -1.0, 1e308, 10**400, MAX_LOGICAL_SECONDS + 1, False]
)
def test_rejects_invalid_elapsed_including_finite_extremes(elapsed):
    cases, overlays, rows, allowed = _fixture()
    rows[0]["elapsed_seconds"] = elapsed
    with pytest.raises(ValueError, match="latency"):
        summarize(cases, overlays, rows, allowed_coordinates=allowed)


def test_elapsed_ceiling_is_valid_and_does_not_change_historical_values():
    cases, overlays, rows, allowed = _fixture()
    rows[0]["elapsed_seconds"] = MAX_LOGICAL_SECONDS
    _assert_preserved(
        history.summarize(cases, overlays, rows, allowed_coordinates=allowed),
        summarize(cases, overlays, rows, allowed_coordinates=allowed),
    )


@pytest.mark.parametrize("status", [" ", "ok ", " event_order_invalid", "\t", "\nok"])
def test_rejects_white_space_status_codes(status):
    cases, overlays, rows, allowed = _fixture()
    rows[0]["status"] = status
    with pytest.raises(ValueError, match="status"):
        summarize(cases, overlays, rows, allowed_coordinates=allowed)


@pytest.mark.parametrize(
    ("cid", "arm", "mutation"),
    [
        ("A", "flat", {"gate_decision": "event"}),
        ("A", "flat", {"calls": 2}),
        ("A", "flat", {"abstained": False}),
        ("A", "flat", {"group_choices": ["selected"]}),
        ("A", "gated_flat", {"gate_decision": None}),
        ("A", "gated_flat", {"calls": 1}),
        ("A", "gated_flat", {"abstained": False}),
        ("A", "gated_grouped_multi", {"group_choices": ["selected"]}),
        ("A", "gated_grouped_single", {"group_choices": ["selected", "abstain"]}),
        ("A", "gated_grouped_single", {"group_choices": ["selected", "selected"]}),
        ("A", "gated_grouped_single", {"group_choices": []}),
        ("A", "gated_explicit", {"group_choices": ["selected", "implicit_none"]}),
        ("A", "gated_explicit", {"abstained": False}),
        ("B", "gated_explicit", {"calls": 2}),
        ("B", "gated_explicit", {"abstained": True}),
        ("B", "gated_explicit", {"raw_coordinates": [EXACT]}),
        ("B", "gated_explicit", {"status": "invalid"}),
        ("C", "gated_explicit", {"abstained": False}),
    ],
)
def test_arm_and_stage_specific_metadata_checked(cid, arm, mutation):
    cases, overlays, rows, allowed = _fixture()
    _find(rows, cid, arm).update(mutation)
    with pytest.raises(ValueError):
        summarize(cases, overlays, rows, allowed_coordinates=allowed)


def test_gate_failure_preserves_error_code_with_no_downstream_metrics():
    cases, overlays, rows, allowed = _fixture()
    _find(rows, "C", "gated_explicit").update(
        gate_decision=None, status="transport:timeout", abstained=None
    )
    result = summarize(cases, overlays, rows, allowed_coordinates=allowed)
    assert result["arms"]["gated_explicit"]["status_counts"]["transport:timeout"] == 1
    assert result["arms"]["gated_explicit"]["abstention"][METRIC]["denominator"] == 1


def test_invalid_unused_overlay_is_rejected_without_any_prediction_selecting_it():
    cases, overlays, rows, allowed = _fixture()
    assert all(UNSELECTED not in r["raw_coordinates"] for r in rows)
    overlays[0]["training_eligible"] = True
    with pytest.raises(ValueError, match="semantic alternative"):
        summarize(cases, overlays, rows, allowed_coordinates=allowed)
