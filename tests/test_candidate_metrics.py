from copy import deepcopy

import pytest

from experiments.release_schema_constraint.candidate_metrics import score, summarize


@pytest.fixture
def example():
    utterance = "두 명에서 네 명으로 바꾸고 오후 6시로 잡아 주세요."

    def source(surface):
        return {
            "text": surface,
            "start": utterance.index(surface),
            "end": utterance.index(surface) + len(surface),
        }

    prior = {
        "date": "2028년 10월 6일",
        "party_size": "두 명",
        "time": None,
        "user_name": "한가람",
        "selected_time": None,
    }
    gold = {
        "id": "RG06",
        "user_message": utterance,
        "prior": {"intent": "reservation", "fields": prior, "availability_fields": {}},
        "expected": {
            "user_action": "continue_collecting",
            "conversation_state": "confirming_info",
            "selected_time": None,
            "typed_fields": {
                "date": {
                    "operation": "K",
                    "prior_normalized_value": "2028-10-06",
                    "normalized_value": "2028-10-06",
                    "source": None,
                    "current_delta_normalized": None,
                },
                "party_size": {
                    "operation": "C",
                    "prior_normalized_value": 2,
                    "normalized_value": 4,
                    "source": source("네 명"),
                    "current_delta_normalized": 4,
                },
                "time": {
                    "operation": "N",
                    "prior_normalized_value": None,
                    "normalized_value": "18:00",
                    "source": source("오후 6시"),
                    "current_delta_normalized": "18:00",
                },
            },
            "free_text_delta": {"user_name": None},
            "free_text_after": {"user_name": "한가람"},
        },
    }
    labels = {"user_action": "continue_collecting", "date": "K", "party_size": "C02", "time": "N01"}
    row = {
        "case_id": "RG06",
        "user_message": utterance,
        "http_status": 200,
        "scenario_state": prior,
        "response": {
            "conversationState": "confirming_info",
            "shouldEndCall": False,
            "scenarioState": {
                **prior,
                "time": "18:00",
                "party_size": "4명",
                "intent": "reservation",
                "user_action": "continue_collecting",
            },
        },
        "candidate_rows": [
            {
                "field": field,
                "surface": surface,
                "start": source(surface)["start"],
                "end": source(surface)["end"],
                "selection_id": label,
            }
            for field, surface, label in (
                ("party_size", "두 명", None),
                ("party_size", "네 명", "C02"),
                ("time", "오후 6시", "N01"),
            )
        ],
        "attempts": [
            {
                "validator_status": "valid",
                "candidate_selection": labels,
                "native_delta": {
                    "user_action": "continue_collecting",
                    "party_size": "네 명",
                    "date": None,
                    "time": "오후 6시",
                    "user_name": None,
                },
            }
        ],
    }
    return deepcopy(row), deepcopy(gold)


def test_source_inclusion_selection_and_delivered_fidelity(example):
    row, gold = example
    result = score(row, gold)
    assert result["exact"]
    assert all(result["field_checks"].values())
    for op in ("N", "C", "K"):
        assert result["breakdown"][f"{op}_planned"] == 1
        assert result["breakdown"][f"{op}_semantic_correct"] == 1
        assert result["breakdown"][f"{op}_native_delta_correct"] == 1
    c = result["candidate"]
    assert c["source_planned"] == c["source_included"] == c["source_eligible"] == 2
    assert (
        c["first_exact_selected"]
        == c["accepted_exact_selected"]
        == c["delivered_exact_selected"]
        == 2
    )
    assert c["K_accepted_explicit_keep"] == 1


def test_502_not_counted_as_preservation_or_delivery_even_when_raw_choice_right(example):
    row, gold = example
    row.update(http_status=502, response={})
    row["attempts"][0]["validator_status"] = "ValidationError"
    second = deepcopy(row["attempts"][0])
    second["candidate_selection"]["party_size"] = "C99"
    row["attempts"].append(second)
    result = score(row, gold)
    assert not result["http_ok"] and not result["exact"]
    assert not any(result["field_checks"].values())
    assert result["breakdown"]["http_502"] == 1
    assert result["breakdown"]["attempts"] == 2
    assert result["breakdown"]["validator_rejected"] == 2
    assert result["breakdown"]["validator_accepted"] == 0
    assert result["breakdown"]["K_observed"] == 0
    assert result["breakdown"]["K_false_updates"] == 0
    assert result["breakdown"]["K_semantic_correct"] == 0
    assert result["candidate"]["source_eligible"] == 2
    assert result["candidate"]["first_exact_selected"] == 2
    assert result["candidate"]["accepted_exact_selected"] == 0
    assert result["candidate"]["delivered_exact_selected"] == 0


def test_prior_same_canonical_rewrite_not_keep_delta_and_wrong_state_independent(example):
    row, gold = example
    row["response"]["scenarioState"]["date"] = "2028-10-06"
    row["attempts"][0]["native_delta"]["date"] = "2028-10-06"
    assert score(row, gold)["breakdown"]["K_semantic_correct"] == 1
    assert score(row, gold)["breakdown"]["K_native_delta_correct"] == 0
    assert score(row, gold)["breakdown"]["K_raw_changes"] == 1
    row["response"]["scenarioState"]["date"] = "2028-10-07"
    assert score(row, gold)["breakdown"]["K_false_updates"] == 1
    assert score(row, gold)["breakdown"]["K_prior_nonblank_false_overwrites"] == 1
    row["response"]["scenarioState"]["party_size"] = "두 명"
    assert score(row, gold)["candidate"]["accepted_exact_selected"] == 2
    assert score(row, gold)["candidate"]["delivered_exact_selected"] == 1


def test_selector_uses_exact_span_not_only_wire_id_and_missing_candidate_disjoint(example):
    row, gold = example
    row["candidate_rows"][0]["selection_id"] = "C01"
    row["attempts"][0]["candidate_selection"]["party_size"] = "C01"
    row["candidate_rows"][2]["selection_id"] = None
    result = score(row, gold)["candidate"]
    assert result["source_included"] == 2
    assert result["source_eligible"] == 1
    assert result["first_wrong_source"] == 1
    assert result["first_invalid_id"] == 1
    assert result["first_exact_selected"] == 0
    row["candidate_rows"].pop(2)
    assert score(row, gold)["candidate"]["source_included"] == 1


def test_baseline_has_no_candidate_selection_metrics_and_summary_rejects_duplicate(example):
    row, gold = example
    del row["candidate_rows"]
    del row["attempts"][0]["candidate_selection"]
    assert score(row, gold)["candidate"] is None
    assert summarize([row], {"RG06": gold})["candidate"] is None
    with pytest.raises(ValueError, match="Duplicate"):
        summarize([row, row], {"RG06": gold})


def test_rejects_bad_seed_and_literal_null_not_unparseable(example):
    row, gold = example
    row["scenario_state"] = {**row["scenario_state"], "time": "오후"}
    with pytest.raises(ValueError, match="Frozen prior"):
        score(row, gold)


def test_missing_prior_availability_rejected_even_if_response_also_lacks_key(example):
    row, gold = example
    gold["prior"]["availability_fields"]["availability_status"] = None
    with pytest.raises(
        ValueError, match="Missing frozen prior availability field: availability_status"
    ):
        score(row, gold)


@pytest.mark.parametrize("seed_value", [None, False])
def test_availability_compared_to_actual_seed_not_declared_placeholder(example, seed_value):
    row, gold = example
    gold["prior"]["availability_fields"]["reservation_confirmed"] = None
    row["scenario_state"]["reservation_confirmed"] = seed_value
    response_state = row["response"]["scenarioState"]
    response_state["reservation_confirmed"] = seed_value
    assert score(row, gold)["exact"]
    response_state["reservation_confirmed"] = False if seed_value is None else None
    assert not score(row, gold)["field_checks"]["reservation_confirmed"]
    del response_state["reservation_confirmed"]
    assert not score(row, gold)["field_checks"]["reservation_confirmed"]
