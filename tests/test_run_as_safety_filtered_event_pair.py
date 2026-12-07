import json
from unittest.mock import Mock

import pytest

from experiments.as_safety_hazard_presence_gate import numbered_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_filtered_event_pair as runner
from scripts import run_as_safety_inventory_selection as prior


def fake_records():
    return {
        case["id"]: {
            "labels": dict.fromkeys(numbered_clauses(case["user_message"]), "hazard_mention"),
            "raw_sha256": "mock",
            "latency_ms": 5000,
        }
        for case in prior.fixture()
    }


def test_all_retained_record_is_identical_and_orders_alternate(monkeypatch):
    monkeypatch.setattr(runner, "gate_records", lambda _: fake_records())
    items = list(runner.requests(None))
    assert [runner.call_id(c, arm) for c, arm, _, _, _ in items[:4]] == [
        "ES01-all",
        "ES01-filtered",
        "ES02-filtered",
        "ES02-all",
    ]
    for i in range(0, len(items), 2):
        a, b = items[i], items[i + 1]
        assert a[0]["id"] == b[0]["id"] and a[-1] == b[-1]


def test_summary_only_valid_pairs_counts_omission_and_precision(monkeypatch):
    monkeypatch.setattr(runner, "gate_records", lambda _: fake_records())
    items = list(runner.requests(None))[:4]
    rows = []
    coverages = []
    for case, arm, lattice, record, view in items:
        cov = runner.coverage(case, lattice, view)
        coverages.append(dict(id=case["id"], arm=arm, **cov))
        # valid abstention for ES01, invalid contract on ES02 filtered; unpaired omitted
        raw = json.dumps(dict.fromkeys(view["group_ids"])) if case["id"] == "ES01" else "{}"
        row = runner.score(case, arm, lattice, record, view, raw, "stop")
        row.update(
            latency_ms=100,
            recorded_gate_latency_ms=5000,
            request_sha256=prior.request_digest(view["messages"], view["schema"]),
        )
        rows.append(row)
        if not row["contract_valid"]:
            break
    summary = runner.summarize(coverages, rows)
    assert summary["valid_paired_cases"] == 1
    assert summary["attempted_calls"] == 3
    for arm in runner.ARMS:
        assert summary["arms"][arm]["valid_paired_metrics"]["span_omission_rate"] == 1
        assert summary["arms"][arm]["valid_paired_metrics"]["span_precision"] is None
        assert summary["arms"][arm]["valid_paired_metrics"]["latency_p50_ms"] == 100


@pytest.mark.parametrize("transport_failure", [False, True], ids=["invalid-contract", "transport"])
def test_run_stops_without_extra_call_after_failure(tmp_path, monkeypatch, transport_failure):
    monkeypatch.setattr(runner, "gate_records", lambda _: fake_records())
    items = list(runner.requests(None))[:2]
    monkeypatch.setattr(runner, "requests", lambda _: iter(items))
    monkeypatch.setattr(
        runner,
        "committed_protocol",
        lambda _: {
            "request_sha256": {
                runner.call_id(c, arm): prior.request_digest(view["messages"], view["schema"])
                for c, arm, _, _, view in items
            }
        },
    )
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(runner, "attest", lambda *args: ("identity", "runtime"))
    monkeypatch.setattr(prior, "model_identity", lambda _: "identity")
    monkeypatch.setattr(prior, "_runtime_check", lambda *args: "runtime")
    completion = (
        Mock(side_effect=TransportError("timeout"))
        if transport_failure
        else Mock(return_value=Completion("{}", "stop"))
    )
    monkeypatch.setattr(runner, "post_json_completion", completion)
    raw_dir = tmp_path / "raw"
    result = runner.run(raw_dir, None, tmp_path / "model", "mock")
    assert completion.call_count == 1
    assert result["summary"]["attempted_calls"] == 1
    assert result["summary"]["valid_paired_cases"] == 0
    assert result["summary"]["failed_contract_calls"] == 1
    if transport_failure:
        raw = json.loads((raw_dir / "ES01-all.json").read_bytes())
        assert raw["raw"] is None
        assert raw["finish_reason"] == "transport_error"
        assert raw["transport_error"] == "timeout"
        assert result["rows"][0]["error"] == "transport:timeout"
    assert result == runner.replay(raw_dir, None)
