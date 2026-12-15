"""Checks that RC16 prompt factors retain the same model inputs and labels."""

from copy import deepcopy

import pytest

from experiments.release_schema_constraint.hierarchy_fields import (
    _CRITERIA,
    _STAGE_INSTRUCTIONS,
    fixed_proposals,
    hierarchy_messages,
)
from experiments.release_schema_constraint.role_commitment_fields import role_commitment_messages


@pytest.fixture
def shared_input():
    # One exact span is proposed for two different field roles.
    utterance = "담당자를 다온 선생님으로 바꿔 주세요."
    start = utterance.index("다온")
    prior = {
        "date": "2033-06-18",
        "time": None,
        "service_type": "커트",
        "designer": "이전 담당",
        "user_name": "이전 예약자",
    }
    state = "collecting_reservation_info"
    proposals = fixed_proposals(
        {
            "scenario": "hair_salon",
            "user_message": utterance,
            "prior": {"fields": prior, "conversation_state": state},
            "proposals": [
                {
                    "field": field,
                    "value": "다온",
                    "source": {"text": "다온", "start": start, "end": start + 2},
                    "expected": "GOLD_LABEL_SENTINEL",
                }
                for field in ("designer", "user_name")
            ],
        }
    )
    return "hair_salon_extraction", state, prior, utterance, proposals


@pytest.mark.parametrize("stage", ["fit", "certainty"])
def test_prompt_changes_only_stage_instructions(shared_input, stage):
    original_input = deepcopy(shared_input)
    old = hierarchy_messages(*shared_input, stage)
    baseline = role_commitment_messages(*shared_input, stage, focused=False)
    focused = role_commitment_messages(*shared_input, stage, focused=True)
    assert baseline == old
    assert focused[0] == old[0]
    assert focused[1]["role"] == old[1]["role"] == "user"

    baseline_prefix, baseline_instructions = baseline[1]["content"].rsplit("\n", 1)
    focused_prefix, focused_instructions = focused[1]["content"].rsplit("\n", 1)
    assert focused_prefix == baseline_prefix
    assert focused_prefix.endswith(f"\n{_CRITERIA}")
    assert baseline_instructions.startswith(_STAGE_INSTRUCTIONS[stage])
    assert focused_instructions != baseline_instructions
    assert "GOLD_LABEL_SENTINEL" not in focused[1]["content"]
    assert focused[1]["content"].endswith("제안된 field 키만 가진 JSON 객체로 출력한다.")
    assert shared_input == original_input
