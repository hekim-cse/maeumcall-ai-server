import json
from pathlib import Path

import pytest

from experiments.as_safety_hazard_presence_gate import numbered_clauses
from scripts import audit_as_safety_filtered_event_pair_interruption as auditor
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_inventory_selection as prior


def test_published_interruption_is_not_a_completed_run():
    root = Path(__file__).resolve().parents[1]
    result = json.loads(
        (
            root
            / "evals/structured_nlu/results/as-safety-filtered-event-pair-interrupted-development.v1.json"
        ).read_bytes()
    )
    assert result["scope"] == "interrupted_v1_prefix_only_no_final_attestation"
    assert result["termination"]["oom_killed"] and result["termination"]["exit_code"] == 137
    assert not result["final_attestation"]
    assert not result["summary"]["complete"]
    assert result["summary"]["valid_paired_cases"] == 18
    assert result["first_unrecorded_call"] == "ES19-all"
    assert len(result["rows"]) == 36
    assert all(r["contract_valid"] for r in result["rows"])


@pytest.mark.parametrize("prefix_length", [1, 2, 3])
def test_audit_accepts_unpaired_valid_prefix(tmp_path, monkeypatch, prefix_length):
    records = {
        case["id"]: {
            "labels": dict.fromkeys(numbered_clauses(case["user_message"]), "hazard_mention"),
            "latency_ms": 5000,
        }
        for case in prior.fixture()
    }
    monkeypatch.setattr(v1, "gate_records", lambda _: records)
    items = list(v1.requests(None))[:4]
    monkeypatch.setattr(v1, "requests", lambda _: iter(items))
    hashes = {
        v1.call_id(c, arm): prior.request_digest(view["messages"], view["schema"])
        for c, arm, _, _, view in items
    }
    monkeypatch.setattr(v1, "committed_protocol", lambda _: {"request_sha256": hashes})
    directory = tmp_path / "prefix"
    directory.mkdir(mode=0o700)
    for case, arm, lattice, record, view in items[:prefix_length]:
        ident = v1.call_id(case, arm)
        raw = json.dumps(dict.fromkeys(view["group_ids"]))
        path = directory / f"{ident}.json"
        prior.save_new(
            path,
            {
                "raw": raw,
                "finish_reason": "stop",
                "transport_error": None,
                "request_sha256": hashes[ident],
                "latency_ms": 100,
            },
        )
        row = v1.score(case, arm, lattice, record, view, raw, "stop")
        row.update(
            raw_sha256=prior.sha(path),
            request_sha256=hashes[ident],
            latency_ms=100,
            recorded_gate_latency_ms=record["latency_ms"],
        )
        prior.save_new(directory / f"{ident}.summary.json", row)
    result = auditor.audit(
        directory,
        None,
        {
            "status": "exited",
            "oom_killed": True,
            "exit_code": 137,
            "memory_bytes": 4 * 1024**3,
            "restart_count": 0,
        },
    )
    assert result["summary"]["attempted_calls"] == prefix_length
    assert result["summary"]["valid_paired_cases"] == prefix_length // 2
    assert len(result["rows"]) == prefix_length
    assert result["first_unrecorded_call"] == v1.call_id(*items[prefix_length][:2])
    assert not result["summary"]["complete"]
    assert not result["final_attestation"]
    for arm in v1.ARMS:
        assert result["summary"]["arms"][arm]["valid_paired_metrics"]["expected"] == sum(
            row["expected"]
            for row in result["rows"][: 2 * (prefix_length // 2)]
            if row["arm"] == arm
        )
