import json
from itertools import islice
from unittest.mock import Mock, sentinel

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_grouped_event_selection as runner
from scripts.run_as_safety_grouped_event_selection import grouped_coverage, requests, score
from scripts.run_as_safety_inventory_selection import gold_items


def test_grouped_selection_preserves_gold_coverage():
    rows = [grouped_coverage(case, lattice) for case, lattice, _, _ in requests()]
    assert sum(row["included"] for row in rows) == 22
    assert sum(row["group_count"] for row in rows) == 111
    assert not any(row["gold_endpoint_collision"] for row in rows)


def test_grouped_scoring_counts_selection_and_abstention_separately():
    case, lattice, _, _ = next(requests())
    groups = group_event_candidates(lattice)
    gold_span, occurrence = gold_items(case, "events")[0]
    answer = dict.fromkeys(group.id for group in groups)
    for group in groups:
        for candidate in group.candidates:
            if (candidate.clause_index, candidate.start, candidate.end) == gold_span:
                answer[group.id] = f"{candidate.id}:{occurrence}"
    result = score(case, lattice, json.dumps(answer), "stop")
    assert result["complete_exact"] and result["span_correct"] == 1
    result = score(case, lattice, json.dumps(dict.fromkeys(answer)), "stop")
    assert result["contract_valid"] and result["abstained"] and not result["complete_exact"]


@pytest.fixture(scope="module")
def sample_items():
    return tuple(islice(requests(), 3))


def _null_answer(lattice):
    return {group.id: None for group in group_event_candidates(lattice)}


@pytest.mark.parametrize(
    ("failure", "expected_error"),
    (
        ("enum", "group_selection_invalid"),
        ("key", "group_fields_invalid"),
        ("value_whitespace", "group_selection_invalid"),
        ("key_whitespace", "group_fields_invalid"),
        ("length", "finish_reason"),
        ("transport", "transport:timeout"),
    ),
)
def test_score_rejects_invalid_response_without_credit(sample_items, failure, expected_error):
    case, lattice, _, _ = sample_items[0]
    groups = group_event_candidates(lattice)
    group = groups[0]
    answer = _null_answer(lattice)
    finish = "stop"
    error = None
    if failure == "enum":
        answer[group.id] = f"{group.candidates[0].id}:not_a_label"
    elif failure == "key":
        answer["G999"] = None
    elif failure == "value_whitespace":
        answer[group.id] = f"{group.candidates[0].id}:observed "
    elif failure == "key_whitespace":
        del answer[group.id]
        answer[group.id + " "] = None
    elif failure == "length":
        finish = "length"
    elif failure == "transport":
        finish, error = "transport_error", "timeout"
    raw = None if error else json.dumps(answer)
    result = score(case, lattice, raw, finish, error)
    assert result["error"] == expected_error
    assert not result["contract_valid"]
    assert not result["complete_exact"]
    assert not result["abstained"]
    assert result["selected"] == result["span_correct"] == result["occurrence_correct"] == 0
    assert result["expected"] == result["included"] > 0


@pytest.fixture
def mocked_run(monkeypatch, tmp_path, sample_items):
    protocol = {
        "request_sha256": {
            case["id"]: runner.prior.request_digest(messages, schema)
            for case, _, messages, schema in sample_items
        }
    }
    protocol_path = tmp_path / "protocol.json"
    protocol_path.write_text(json.dumps(protocol), encoding="utf-8")
    monkeypatch.setattr(runner, "PROTOCOL", protocol_path)
    monkeypatch.setattr(runner, "committed_protocol", Mock(return_value=protocol))
    monkeypatch.setattr(runner, "requests", lambda: iter(sample_items))
    monkeypatch.setattr(runner, "local_docker", Mock(return_value=sentinel.docker))
    identity, runtime = ("model-identity",), ("container-id", "start")
    monkeypatch.setattr(runner, "_attest", Mock(return_value=(identity, runtime)))
    monkeypatch.setattr(runner.prior, "model_identity", Mock(return_value=identity))
    monkeypatch.setattr(runner.prior, "_runtime_check", Mock(return_value=runtime))
    completion = Mock()
    monkeypatch.setattr(runner, "post_json_completion", completion)
    return tmp_path / "evidence", tmp_path / "model.gguf", completion


@pytest.mark.parametrize("failure", ("contract", "transport", "length"))
def test_run_stops_after_first_invalid_completion(sample_items, mocked_run, failure):
    directory, model, completion = mocked_run
    if failure == "contract":
        completion.side_effect = [Completion('{"G999":null}', "stop")]
        expected = "group_fields_invalid"
    elif failure == "transport":
        completion.side_effect = [TransportError("timeout")]
        expected = "transport:timeout"
    else:
        _, lattice, _, _ = sample_items[0]
        completion.side_effect = [Completion(json.dumps(_null_answer(lattice)), "length")]
        expected = "finish_reason"

    result = runner.run(directory, model, "test-container")
    assert completion.call_count == 1
    case, _, messages, schema = sample_items[0]
    completion.assert_called_once_with(messages, schema, policy=runner.prior.POLICY)
    runner.local_docker.assert_called_once_with()
    assert runner._attest.call_count == 2
    assert runner._attest.call_args.args == ("test-container", model, sentinel.docker)
    [row] = result["rows"]
    assert row["id"] == case["id"]
    assert row["error"] == expected and not row["contract_valid"]
    assert not result["summary"]["complete"]
    assert result["summary"]["coverage_cases"] == len(sample_items)
    assert result["summary"]["attempted_cases"] == 1
    assert {path.name for path in directory.iterdir()} == {
        f"{case['id']}.json",
        f"{case['id']}.summary.json",
        "result.json",
    }
    evidence = json.loads((directory / f"{case['id']}.json").read_bytes())
    if failure == "transport":
        assert evidence["raw"] is None
        assert evidence["transport_error"] == "timeout"
        assert evidence["finish_reason"] == "transport_error"
    assert json.loads((directory / "result.json").read_bytes()) == result


def test_run_valid_then_invalid_completion_stops_before_third(sample_items, mocked_run):
    directory, model, completion = mocked_run
    first, second, _ = sample_items
    completion.side_effect = [
        Completion(json.dumps(_null_answer(first[1])), "stop"),
        Completion('{"G999":null}', "stop"),
    ]
    result = runner.run(directory, model, "test-container")
    assert completion.call_count == 2
    for item, call in zip((first, second), completion.call_args_list, strict=True):
        assert call.args == (item[2], item[3])
        assert call.kwargs == {"policy": runner.prior.POLICY}
    assert [row["id"] for row in result["rows"]] == [first[0]["id"], second[0]["id"]]
    assert result["rows"][0]["contract_valid"] and result["rows"][0]["abstained"]
    assert not result["rows"][1]["contract_valid"]
    assert result["rows"][1]["error"] == "group_fields_invalid"
    assert not result["summary"]["complete"]
    assert result["summary"]["attempted_cases"] == 2
    assert {path.name for path in directory.iterdir()} == {
        name
        for item in (first, second)
        for name in (f"{item[0]['id']}.json", f"{item[0]['id']}.summary.json")
    } | {"result.json"}
