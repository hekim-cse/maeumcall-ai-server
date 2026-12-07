import json
from unittest.mock import Mock

import pytest

from experiments.as_safety_hazard_presence_gate import numbered_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_hazard_presence_gate as runner
from scripts import run_as_safety_inventory_selection as prior


def test_offline_scope_metrics_distinguish_exhaustive_from_designated():
    es = [{"metrics": runner.offline(c, lattice)} for c, lattice, _, _ in runner.requests("es")]
    relation = [
        {"metrics": runner.offline(c, lattice)} for c, lattice, _, _ in runner.requests("relation")
    ]
    assert runner.aggregate(es, "all")["positive_clauses"] == 20
    assert runner.aggregate(es, "all")["negative_clauses"] == 26
    lexical = runner.aggregate(es, "lexical_mentions")
    assert lexical["retained_gold_events"] == 22
    assert lexical["retained_group_count"] == 50
    stress = runner.aggregate(relation, "lexical_mentions")
    assert stress["retained_designated"] == 28 and stress["designated_clauses"] == 32
    assert stress["first_clause_designated"] == 11
    assert "negative_clauses" not in stress


def test_ordinary_model_output_cannot_override_lexical_mention_in_union():
    case, lattice, _, _ = next(runner.requests())
    labels = dict.fromkeys(numbered_clauses(case["user_message"]), "ordinary")
    result = runner.score(case, lattice, json.dumps(labels), "stop")
    assert result["contract_valid"]
    assert result["metrics"]["model_retained"]["retained_positive"] == 0
    assert result["metrics"]["union_retained"]["retained_positive"] == 1
    labels = dict.fromkeys(labels, "uncertain")
    assert (
        runner.score(case, lattice, json.dumps(labels), "stop")["metrics"]["model_retained"][
            "retained_positive"
        ]
        == 1
    )


@pytest.mark.parametrize("response", ('{"C001":" "}', '{"C001":"invalid"}', "transport", "length"))
def test_run_stops_on_first_contract_or_transport_failure(tmp_path, monkeypatch, response):
    items = list(runner.requests())[:2]
    monkeypatch.setattr(runner, "requests", lambda scope: iter(items))
    monkeypatch.setattr(
        runner,
        "committed_protocol",
        lambda: {
            "request_sha256": {"es": {c["id"]: prior.request_digest(m, s) for c, _, m, s in items}}
        },
    )
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(runner, "attest", lambda *args: ("identity", "runtime"))
    monkeypatch.setattr(prior, "model_identity", lambda path: "identity")
    monkeypatch.setattr(prior, "_runtime_check", lambda *args: "runtime")
    complete = (
        Mock(side_effect=TransportError("timeout"))
        if response == "transport"
        else Mock(return_value=Completion(response, "length" if response == "length" else "stop"))
    )
    monkeypatch.setattr(runner, "post_json_completion", complete)
    result = runner.run(tmp_path / "private", tmp_path / "model", "mock")
    assert complete.call_count == 1
    assert not result["complete"] and result["valid_cases"] == 0 and result["attempted_cases"] == 1
