import json

import pytest

from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_v2 import staged_event_ablation as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.staged_event_ablation_v2 import decode, parse_finite_model_json
from experiments.as_safety_v2.staged_grouping import group_candidates

MESSAGE = "연기가 났어요."


@pytest.fixture()
def lattice():
    return _make_lattice(MESSAGE, split_clauses(MESSAGE), [(1, 0, 7), (1, 4, 7)])


def _raw(stage, lattice, overflow):
    if stage in ("flat", "grouped_multi"):
        payload = {"events": [{"event_id": "P001", "occurrence": "observed"}]}
    else:
        payload = {
            group.id: (
                "P001:observed"
                if any(c.id == "P001" for c in group.candidates)
                else ("NO_EVENT" if stage == "explicit" else None)
            )
            for group in group_candidates(lattice)
        }
    # Preserve numeric literal spelling, not Python's float normalization.
    return json.dumps(payload)[:-1] + ',"overflow":' + overflow + "}"


@pytest.mark.parametrize("stage", ["flat", "grouped_multi", "grouped_single", "explicit"])
@pytest.mark.parametrize("overflow", ["1e309", "-1e999", "NaN", "Infinity", "-Infinity"])
def test_nonfinite_overflow_rejected_uniformly(lattice, stage, overflow):
    result = decode(stage, _raw(stage, lattice, overflow), MESSAGE, lattice)
    assert result["status"] == "nonfinite_number"
    assert result["predictions"] == []
    assert result["abstained"] is None


@pytest.mark.parametrize("stage", ["flat", "grouped_multi", "grouped_single", "explicit"])
@pytest.mark.parametrize("overflow", ["false", "true", "0", "1.0", "1e200", "null", '"false"'])
def test_finite_overflow_retains_original_boolean_contract(lattice, stage, overflow):
    raw = _raw(stage, lattice, overflow)
    result = decode(stage, raw, MESSAGE, lattice)
    assert result == historical.decode(stage, raw, MESSAGE, lattice)
    assert result["status"] == ("ok" if overflow == "false" else "overflow_invalid")


def test_parser_rejects_nested_exponent_overflow_and_duplicate_keys():
    assert parse_finite_model_json('{"a":[1.0,1e200,-3]}') == {"a": [1.0, 1e200, -3]}
    with pytest.raises(ValidationError, match="nonfinite_number"):
        parse_finite_model_json('{"a":[1,{"b":-1e999}]}')
    with pytest.raises(ValidationError, match="duplicate_key"):
        parse_finite_model_json('{"a":0,"a":1}')


def test_gate_and_parser_rejections_are_equally_strict(lattice):
    assert decode("gate", '{"decision":1e309}', MESSAGE, lattice)["status"] == "nonfinite_number"
    raw = '{"decision":"event"}'
    assert decode("gate", raw, MESSAGE, lattice) == historical.decode("gate", raw, MESSAGE, lattice)
    assert decode("gate", "  ", MESSAGE, lattice)["status"] == "invalid_json"
