"""EV16's source selection preserves prompt inputs and rejects malformed selections."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.release_schema_constraint.candidate_evidence_fields import (
    build_messages,
    build_schema,
    parse_response,
    project_units,
)
from experiments.release_schema_constraint.hierarchy_fields import _CRITERIA, fixed_proposals
from experiments.release_schema_constraint.role_commitment_fields import role_commitment_messages


@pytest.fixture
def case():
    utterance = "환자 성명은 다온입니다. 그 이름으로 진료 예약을 잡아 주세요."
    first, second = utterance.split(". ", 1)
    first += "."
    start = utterance.index("다온")
    units = [
        {"id": 1, "text": first, "start": 0, "end": len(first), "extra": "UNITS_GOLD_SENTINEL"},
        {"id": 2, "text": second, "start": len(first) + 1, "end": len(utterance)},
    ]
    prior = {"department": "안과", "date": "2035-01-01", "time": "오후 2시", "user_name": None}
    state = "asking_user_name"
    proposals = fixed_proposals(
        {
            "scenario": "hospital",
            "prior": {"fields": prior, "conversation_state": state},
            "user_message": utterance,
            "proposals": [
                {
                    "field": "user_name",
                    "value": "다온",
                    "source": {"text": "다온", "start": start, "end": start + 2},
                    "commitment_unit": "PROPOSAL_GOLD_SENTINEL",
                }
            ],
        }
    )
    return ("hospital_extraction", state, prior, utterance, proposals), units


@pytest.mark.parametrize("stage", ["fit", "certainty"])
def test_shared_prompt_before_current_stage(case, stage):
    data, units = case
    original = deepcopy((data, units))
    enabled = build_messages(*data, stage, units=units, select=True)
    disabled = build_messages(*data, stage, units=units, select=False)
    rc = role_commitment_messages(*data, stage, focused=True)
    prior, selection = enabled[1]["content"].rsplit(f"\n{_CRITERIA}\n", 1)
    control, binary = disabled[1]["content"].rsplit(f"\n{_CRITERIA}\n", 1)
    rc_data, rc_binary = rc[1]["content"].rsplit(f"\n{_CRITERIA}\n", 1)
    assert enabled[0] == disabled[0] == rc[0]
    assert prior == control
    assert prior.startswith(rc_data + "\n")
    assert binary == rc_binary
    assert "번호가 붙은 현재 발화 단위" in prior
    assert '"id": "2"' in prior
    assert "그 이름으로 진료 예약" in prior
    assert "번호를 문자열로" in selection
    assert "null" in selection
    assert "문자열 1을 출력" not in selection
    assert "문자열 0을 출력" not in selection
    assert "GOLD_SENTINEL" not in enabled[1]["content"]
    assert (data, units) == original


@pytest.mark.parametrize("malformed", ["gap", "id", "wrong_text", "incomplete"])
def test_unit_projection_rejects_changed_or_incomplete_source(case, malformed):
    data, units = case
    units = deepcopy(units)
    if malformed == "gap":
        units[0]["end"] -= 1
        units[0]["text"] = units[0]["text"][:-1]
    elif malformed == "id":
        units[1]["id"] = 1
    elif malformed == "wrong_text":
        units[0]["text"] = "다른 발화"
    else:
        units.pop()
    with pytest.raises(ValueError):
        project_units(units, data[3])


def test_null_is_observed_negative_and_later_clause_can_prove_commitment(case):
    data, units = case
    proposals = data[-1]
    assert parse_response('{"user_name":null}', proposals, "fit", units=units, select=True) == (
        {"user_name": "0"},
        {"user_name": None},
    )
    assert parse_response(
        '{"user_name":"2"}', proposals, "certainty", units=units, select=True
    ) == ({"user_name": "1"}, {"user_name": "2"})
    assert parse_response('{"user_name":"0"}', proposals, "fit", units=units, select=False) == (
        {"user_name": "0"},
        None,
    )


@pytest.mark.parametrize(
    "raw",
    [
        '{"user_name":2}',
        '{"user_name":false}',
        '{"user_name":"0"}',
        '{"user_name":"3"}',
        '{"user_name":"null"}',
        '{"user_name":" "}',
        '{"user_name":"1","user_name":null}',
        '{"user_name":null,"other":"1"}',
        "{}",
    ],
)
def test_malformed_selection_never_becomes_negative(case, raw):
    data, units = case
    with pytest.raises(ValueError):
        parse_response(raw, data[-1], "fit", units=units, select=True)


def test_lmfe_selection_schema_supports_real_null_and_only_allowed_ids(case):
    lmfe = pytest.importorskip("lmformatenforcer")
    data, units = case
    schema = build_schema(data[-1], "fit", units=units, select=True)

    def accepts(raw):
        parser = lmfe.JsonSchemaParser(schema)
        for char in raw:
            if char not in parser.get_allowed_characters():
                return False
            parser = parser.add_character(char)
        return parser.can_end()

    for value in ('"1"', '"2"', "null"):
        assert accepts('{"user_name":' + value + "}")
    for value in ('"0"', '"3"', "1", '""', '"null"', "false"):
        assert not accepts('{"user_name":' + value + "}")


@pytest.fixture(scope="module")
def kanana_tokenizer_data():
    pytest.importorskip("lmformatenforcer")
    pytest.importorskip("transformers")
    from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data
    from transformers import AutoTokenizer

    cache = (
        Path.home()
        / ".cache/huggingface/hub/models--kakaocorp--kanana-1.5-2.1b-instruct-2505/snapshots"
        / "7df4bc35ccd610e451809d7106e1c3cf82bfd44c"
    )
    if not (cache / "tokenizer.json").is_file():
        pytest.skip("Pinned local Kanana tokenizer unavailable")
    tokenizer = AutoTokenizer.from_pretrained(str(cache), local_files_only=True)
    return tokenizer, build_token_enforcer_tokenizer_data(tokenizer)


@pytest.mark.parametrize(
    ("case_id", "stage", "result"),
    [
        ("EV01", "certainty", {"user_name": "2"}),
        ("EV03", "certainty", {"user_name": None}),
        ("EV16", "fit", {"date": None, "duration": "3", "start_time": "2"}),
        ("EV16", "certainty", {"duration": "3", "start_time": None}),
    ],
    ids=["single-id", "single-null", "mixed-fit", "mixed-certainty"],
)
def test_real_cached_kanana_tokenizer_allows_evidence_and_eos(
    kanana_tokenizer_data, case_id, stage, result
):
    from experiments.release_schema_constraint.alphabet import build_hangul_complete_prefix_fn
    from experiments.release_schema_constraint.candidate_evidence_runner import REVIEWED

    cases = json.loads(REVIEWED.read_text(encoding="utf-8"))["cases"]
    approved = next(case for case in cases if case["id"] == case_id)
    proposals = fixed_proposals(approved)
    if stage == "certainty":
        # The cascade only routes proposals with positive role evidence.
        proposals = {
            proposal["field"]: proposals[proposal["field"]]
            for proposal in approved["proposals"]
            if proposal["role_unit"] is not None
        }
    schema = build_schema(proposals, stage, units=approved["units"], select=True)
    tokenizer, data = kanana_tokenizer_data
    enforcer = build_hangul_complete_prefix_fn(schema, data).token_enforcer
    sequence = [tokenizer.eos_token_id]
    payload = json.dumps(result, separators=(",", ":"))
    for token in tokenizer.encode(payload, add_special_tokens=False):
        allowed = enforcer.get_allowed_tokens(sequence).allowed_tokens
        assert tokenizer.eos_token_id not in allowed
        assert token in allowed
        sequence.append(token)
    assert tokenizer.eos_token_id in enforcer.get_allowed_tokens(sequence).allowed_tokens
    assert enforcer.prefix_states[tuple(sequence)].parser.can_end()
