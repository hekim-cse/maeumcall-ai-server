"""Replay three failed EG24 requests from the pinned private archive without inference."""

import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from experiments.release_schema_constraint import as_first_turn_contract_runner as kc
from experiments.release_schema_constraint import as_first_turn_evidence_runner as eg
from experiments.release_schema_constraint.as_first_turn_evidence_aggregate import _matches
from experiments.release_schema_constraint.as_safety_route_aggregate import _require
from scripts.seed_reservation_rg import no_external_call

RECEIPT = "8cc8fbc16b43d906479435016493bc2d3f6ed1ede9a4f9cce2c801b3df733673"
IDS = ("EG04", "EG06", "EG09")


def _read(folder):
    receipt = (folder / "result.json").read_bytes()
    _require(hashlib.sha256(receipt).hexdigest() == RECEIPT, "Unexpected EG24 receipt")
    data = (folder / "raw.jsonl").read_bytes()
    _require(
        hashlib.sha256(data).hexdigest() == json.loads(receipt)["raw_sha256"], "EG24 raw drift"
    )
    return {
        r["id"]: r
        for r in map(json.loads, data.splitlines())
        if r["arm"] == "combined" and r["id"] in IDS
    }


def _replay_case(client, case, archived):
    # The old archive retained validation errors, but not full prompts. Reconstruct
    # the retry context with the baseline, then require equality before each reuse.
    calls = archived["model_calls"]
    _require(len(calls) == 2 and archived["http_status"] == 502, "Expected exhausted EG24 retries")
    prompts = []
    result = {}
    _, expected, state = eg.reviewed_cases()[case["id"]]
    for arm in kc.ARMS:
        used = 0

        def provider(messages, *, baseline=arm == "baseline"):
            nonlocal used
            _require(used < len(calls), "Replay exceeded archive")
            if baseline:
                if used:
                    _require(
                        calls[0]["error"] in messages[-1]["content"], "Original retry error drift"
                    )
                prompts.append([dict(m) for m in messages])
            _require(messages == prompts[used], "Changed prompt cannot reuse EG24 output")
            raw = calls[used]["raw"]
            used += 1
            return raw

        row = kc.first_turn(client, provider, arm, case)
        _require(used == len(row["model_calls"]) and used > 0, "Replay call count drift")
        _require(row["request"] == archived["request"], "EG24 request drift")
        if arm == "baseline":
            _require(row["model_calls"] == calls and row["http_status"] == 502, "Baseline drift")
        _require(row["http_status"] in (200, 502), "Unexpected replay status")
        success = row["http_status"] == 200
        result[arm] = {
            "status": row["http_status"],
            "attempts": used,
            "transition": success and row["response"]["conversationState"] == state,
            "mismatches": [
                key
                for key, gold in expected.items()
                if not _matches(key, gold, row["response"]["scenarioState"]["fields"][key])
            ]
            if success
            else None,
        }
    return result


def replay(folder):
    import main
    from llm import client as external

    records = _read(folder)
    cases = {c["id"]: c for c in eg.inputs(json.loads(eg.route.PROTOCOL.read_bytes()))}
    with (
        patch.object(external, "_call_openai_sync", side_effect=no_external_call) as api,
        closing(TestClient(main.app, raise_server_exceptions=True)) as client,
    ):
        result = {key: _replay_case(client, cases[key], records[key]) for key in IDS}
        _require(not api.call_count, "Unexpected external API attempt")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(replay(parser.parse_args().folder), indent=2))
