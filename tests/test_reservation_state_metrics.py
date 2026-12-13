from experiments.release_schema_constraint.reservation_state_metrics import score_collection
from experiments.release_schema_constraint.runner import reservation_context, select_requests


def test_context_only_copies_actual_reservation_fields_without_modifying_prompt():
    messages = [{"role": "system", "content": "native"}, {"role": "user", "content": "current"}]
    prior = {"date": "2028-05-01", "party_size": "1", "state_version": 2, "unrelated": "omit"}
    enriched = reservation_context(messages, "restaurant_extraction", prior)
    assert messages[-1]["content"] == "current"
    assert enriched[0] == messages[0]
    assert '"party_size": "1"' in enriched[-1]["content"]
    assert "2028-05-01" in enriched[-1]["content"]
    assert "unrelated" not in enriched[-1]["content"]
    assert "state_version" not in enriched[-1]["content"]


def test_fixed_successful_checkpoints_can_be_selected_only_with_expected_status():
    row = {"case_id": "RD01", "turn": 1, "http_status": 200}
    assert select_requests([row], [["RD01", 1]], expected_http_status=200) == [row]


def test_explicit_correction_prior_preservation_and_unsupported_overwrite_are_separate():
    gold = {
        "turns": [
            {
                "expected": {
                    "fields": {
                        "date": ["2027-03-13"],
                        "time": ["오후 8시"],
                        "party_size": [None],
                        "user_name": [None],
                    }
                }
            },
            {
                "expected": {
                    "fields": {
                        "date": ["2027-03-13"],
                        "time": ["오후 8시"],
                        "party_size": ["5명"],
                        "user_name": ["가상 이름"],
                    }
                }
            },
        ]
    }
    prior = {"date": "2027-03-13", "time": "20:00", "party_size": "1"}
    row = {
        "case_id": "R",
        "turn": 2,
        "http_status": 200,
        "scenario_state": prior,
        "response": {
            "scenarioState": {
                "date": "2027-03-14",
                "time": "오후 8시",
                "party_size": "5",
                "user_name": "가상 이름",
            }
        },
        "attempts": [
            {
                "validator_status": "valid",
                "grounding_checks": {
                    "date": "unsupported",
                    "time": "unsupported",
                    "party_size": "supported",
                    "user_name": "unverified",
                },
            }
        ],
    }
    result = score_collection(row, gold)
    assert result["explicit_planned"] == 2 and result["explicit_equivalent"] == 2
    assert result["corrections_planned"] == 1 and result["corrections_equivalent"] == 1
    assert result["prior_planned"] == 2 and result["prior_raw_preserved"] == 0
    assert result["prior_equivalent_preserved"] == 1
    assert result["unsupported_raw_overwrites"] == 2
    assert result["unsupported_semantic_overwrites"] == 1
    failure = score_collection({**row, "http_status": 502, "response": {}}, gold)
    assert failure["prior_observed"] == 0 and failure["prior_planned"] == 2
    assert failure["state_not_returned"] == 1 and failure["explicit_equivalent"] == 0


def test_candidate_recall_is_post_score_and_counts_expected_delta_denominator():
    from experiments.release_schema_constraint.reservation_state_metrics import (
        summarize_candidate_recall,
    )

    gold = {
        "R": {
            "turns": [
                {
                    "expected": {
                        "fields": {"date": ["2028-04-11"], "time": [None], "party_size": [None]}
                    }
                },
                {
                    "expected": {
                        "fields": {
                            "date": ["2028-04-11"],
                            "time": ["오후 2시"],
                            "party_size": ["5명"],
                        }
                    }
                },
            ]
        }
    }
    row = {"case_id": "R", "turn": 2, "user_message": "오후 2시 다섯 명입니다."}
    assert summarize_candidate_recall([row], gold) == {
        "typed_gold_deltas_planned": 2,
        "typed_gold_deltas_included": 2,
        "offered_without_expected_delta": 0,
    }
