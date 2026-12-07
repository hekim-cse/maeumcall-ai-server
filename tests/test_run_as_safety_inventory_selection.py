import json

import pytest
from kiwipiepy import Kiwi

from scripts.run_as_safety_inventory_selection import (
    coverage,
    evaluate_prediction,
    fixture,
    gold_items,
    request,
    span_key,
    summarize,
)


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi()


def test_coverage_selection_and_abstention_are_separate(kiwi):
    case = fixture()[0]
    lattice, _, _ = request(case, "target", kiwi)
    gold = gold_items(case, "target")[0][0]
    correct_id = next(c.id for c in lattice.candidates if (c.clause_index, c.start, c.end) == gold)
    hit = evaluate_prediction(
        case, "target", lattice, json.dumps({"target_id": correct_id}), "stop"
    )
    miss = evaluate_prediction(case, "target", lattice, '{"target_id":null}', "stop")
    invalid = evaluate_prediction(case, "target", lattice, '{"target_id":"BAD"}', "stop")
    covered = coverage(case, "target", lattice)
    assert hit["span_correct"] == 1 and hit["complete_exact"]
    assert miss["contract_valid"] and miss["abstained"] and not miss["complete_exact"]
    assert not invalid["contract_valid"] and invalid["span_correct"] == 0
    summary = summarize([covered], [miss])
    assert summary["included"] == 1
    assert summary["included_but_not_selected"] == 1
    assert summary["span_correct"] == 0


def test_occurrence_and_span_scoring_are_separate(kiwi):
    case = fixture()[0]
    lattice, _, _ = request(case, "events", kiwi)
    gold, label = gold_items(case, "events")[0]
    correct_id = next(c.id for c in lattice.candidates if (c.clause_index, c.start, c.end) == gold)
    alternate = "uncertain" if label != "uncertain" else "observed"
    raw = json.dumps(
        {"events": [{"event_id": correct_id, "occurrence": alternate}], "overflow": False}
    )
    row = evaluate_prediction(case, "events", lattice, raw, "stop")
    assert row["span_correct"] == 1
    assert row["occurrence_correct"] == 0
    assert not row["complete_exact"]


def test_transport_failure_counts_as_attempt_not_absence(kiwi):
    case = fixture()[0]
    lattice, _, _ = request(case, "target", kiwi)
    row = evaluate_prediction(case, "target", lattice, None, "transport_error", "timeout")
    summary = summarize([coverage(case, "target", lattice)], [row])
    assert not row["contract_valid"]
    assert row["error"] == "transport:timeout"
    assert summary["attempted_cases"] == 1
    assert summary["attempted_included"] == 1
    assert not summary["complete"]


def test_exact_offsets_not_just_text():
    assert span_key({"clause_index": 1, "start": 0, "end": 3}) != span_key(
        {"clause_index": 1, "start": 4, "end": 7}
    )


@pytest.mark.parametrize(
    "first",
    [
        '{"target_id":"BAD"}',
        '{"target_id":null,"extra":1}',
        '{"target_id":" "}',
        "transport",
    ],
)
def test_run_stage_stops_at_first_failure(tmp_path, monkeypatch, kiwi, first):
    from unittest.mock import Mock

    from experiments.as_safety_v2.transport import Completion, TransportError
    from scripts import run_as_safety_inventory_selection as runner

    cases = runner.fixture()[:2]
    monkeypatch.setattr(runner, "fixture", lambda: cases)
    monkeypatch.setattr(
        runner,
        "committed_protocol",
        lambda: {
            "request_sha256": {
                "target": {
                    c["id"]: runner.request_digest(*runner.request(c, "target", kiwi)[1:])
                    for c in cases
                }
            }
        },
    )
    monkeypatch.setattr(runner, "model_digest", lambda path: runner.MODEL_SHA)
    monkeypatch.setattr(runner, "model_identity", lambda path: "fixed")
    monkeypatch.setattr(runner, "_runtime_check", lambda *args: ("id", "start"))
    docker = Mock()
    docker.output.return_value = f"{runner.MODEL_SHA} /models/kanana.gguf"
    monkeypatch.setattr(runner, "local_docker", lambda: docker)
    completion = (
        Mock(side_effect=TransportError("timeout"))
        if first == "transport"
        else Mock(return_value=Completion(first, "stop"))
    )
    monkeypatch.setattr(runner, "post_json_completion", completion)
    raw = tmp_path / "raw"
    result = runner.run_stage("target", raw, model_path=tmp_path / "model", container="mock")
    assert completion.call_count == 1
    assert result["summary"]["attempted_cases"] == 1
    assert result["summary"]["contract_valid_cases"] == 0
    assert len(result["rows"]) == 1
    assert (raw / "ES01.json").is_file()
    assert not (raw / "ES02.json").exists()


def test_run_stage_advances_after_valid_response(tmp_path, monkeypatch, kiwi):
    from unittest.mock import Mock

    from experiments.as_safety_v2.transport import Completion
    from scripts import run_as_safety_inventory_selection as runner

    cases = runner.fixture()[:2]
    monkeypatch.setattr(runner, "fixture", lambda: cases)
    monkeypatch.setattr(
        runner,
        "committed_protocol",
        lambda: {
            "request_sha256": {
                "target": {
                    c["id"]: runner.request_digest(*runner.request(c, "target", kiwi)[1:])
                    for c in cases
                }
            }
        },
    )
    monkeypatch.setattr(runner, "model_digest", lambda path: runner.MODEL_SHA)
    monkeypatch.setattr(runner, "model_identity", lambda path: "fixed")
    monkeypatch.setattr(runner, "_runtime_check", lambda *args: ("id", "start"))
    docker = Mock()
    docker.output.return_value = f"{runner.MODEL_SHA} /models/kanana.gguf"
    monkeypatch.setattr(runner, "local_docker", lambda: docker)
    completion = Mock(
        side_effect=[
            Completion('{"target_id":null}', "stop"),
            Completion('{"target_id":"BAD"}', "stop"),
        ]
    )
    monkeypatch.setattr(runner, "post_json_completion", completion)
    result = runner.run_stage(
        "target", tmp_path / "raw", model_path=tmp_path / "model", container="mock"
    )
    assert completion.call_count == 2
    assert result["summary"]["attempted_cases"] == 2
    assert result["summary"]["contract_valid_cases"] == 1
