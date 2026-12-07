import json
from copy import deepcopy

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_explicit_abstention import (
    ABSTENTION,
    build_explicit_abstention_request,
    validate_explicit_abstention_events,
)
from experiments.as_safety_filtered_group_selection import (
    build_filtered_request,
    validate_filtered_events,
)
from experiments.as_safety_inventory_selection import build_event_lattice
from experiments.as_safety_v2.json_contract import ValidationError

MESSAGE = "전기포트의 표시가 null입니다. 연기가 났어요. 확인해주세요."
LABELS = {"C001": "ordinary", "C002": "ordinary", "C003": "ordinary"}


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi()


@pytest.fixture(scope="module")
def lattice(kiwi):
    return build_event_lattice(MESSAGE, kiwi)


def test_request_diff_is_only_abstention_literal_and_enum(lattice):
    control = build_filtered_request(MESSAGE, lattice, LABELS)
    explicit = build_explicit_abstention_request(MESSAGE, lattice, LABELS)
    assert control is not None and explicit is not None
    assert explicit["group_ids"] == control["group_ids"]
    assert explicit["candidate_ids"] == control["candidate_ids"]
    assert explicit["messages"][0] == control["messages"][0]
    assert "표시가 null입니다." in explicit["messages"][1]["content"]
    source, instructions = control["messages"][1]["content"].rsplit("\n\n", 1)
    assert explicit["messages"][1]["content"] == (
        source + "\n\n" + instructions.replace("null", '"NONE"')
    )
    restored = deepcopy(explicit["schema"])
    for field in restored["properties"].values():
        assert field["anyOf"][0] == {"enum": [ABSTENTION]}
        field["anyOf"][0] = {"type": "null"}
    assert restored == control["schema"]


def test_adapter_matches_original_exact_span_validation(lattice):
    view = build_explicit_abstention_request(MESSAGE, lattice, LABELS)
    assert view is not None
    explicit = dict.fromkeys(view["group_ids"], ABSTENTION)
    field = view["group_ids"][0]
    explicit[field] = view["schema"]["properties"][field]["anyOf"][1]["enum"][0]
    control = {key: None if value == ABSTENTION else value for key, value in explicit.items()}
    assert validate_explicit_abstention_events(json.dumps(explicit), MESSAGE, lattice, LABELS) == (
        validate_filtered_events(json.dumps(control), MESSAGE, lattice, LABELS)
    )
    all_abstain = dict.fromkeys(view["group_ids"], ABSTENTION)
    outcome = validate_explicit_abstention_events(json.dumps(all_abstain), MESSAGE, lattice, LABELS)
    assert outcome["events"] == []
    assert outcome["group_count"] == len(view["group_ids"])


@pytest.mark.parametrize(
    "invalid",
    [None, True, 1, [], {}, "none", " NONE", "NONE ", "null", "P000:observed", "P001:unexpected"],
)
def test_invalid_value_is_never_silent_abstention(lattice, invalid):
    view = build_explicit_abstention_request(MESSAGE, lattice, LABELS)
    answer = dict.fromkeys(view["group_ids"], ABSTENTION)
    answer[view["group_ids"][0]] = invalid
    with pytest.raises(ValidationError, match="group_selection_invalid"):
        validate_explicit_abstention_events(json.dumps(answer), MESSAGE, lattice, LABELS)


def test_missing_or_unknown_group_and_malformed_json_rejected(lattice):
    view = build_explicit_abstention_request(MESSAGE, lattice, LABELS)
    answer = dict.fromkeys(view["group_ids"], ABSTENTION)
    with pytest.raises(ValidationError, match="group_fields_invalid"):
        validate_explicit_abstention_events(
            json.dumps(dict(answer, G999=ABSTENTION)), MESSAGE, lattice, LABELS
        )
    answer.pop(view["group_ids"][0])
    with pytest.raises(ValidationError, match="group_fields_invalid"):
        validate_explicit_abstention_events(json.dumps(answer), MESSAGE, lattice, LABELS)
    for response, code in [
        ("[]", "group_fields_invalid"),
        ('{"G001":"NONE","G001":"NONE"}', "duplicate_key"),
        ("{", "invalid_json"),
    ]:
        with pytest.raises(ValidationError, match=code):
            validate_explicit_abstention_events(response, MESSAGE, lattice, LABELS)


def test_empty_view_is_not_a_model_request(kiwi):
    message = "전기포트가 작동하지 않아요. 접수해주세요."
    lattice = build_event_lattice(message, kiwi)
    labels = {"C001": "ordinary", "C002": "ordinary"}
    assert build_explicit_abstention_request(message, lattice, labels) is None
    with pytest.raises(ValidationError, match="filtered_groups_empty"):
        validate_explicit_abstention_events("{}", message, lattice, labels)
