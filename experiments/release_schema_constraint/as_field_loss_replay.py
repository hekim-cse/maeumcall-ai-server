"""Replay AQ17–19 through LF24 with the archived AQ24 combined answers, without timing."""

import argparse
import hashlib
import json
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from experiments.release_schema_constraint import as_agent_runner as aq
from experiments.release_schema_constraint import as_field_loss_runner as lf
from experiments.release_schema_constraint.as_agent_aggregate import _matches
from experiments.release_schema_constraint.as_agent_replay import _SOURCES
from experiments.release_schema_constraint.as_safety_route_aggregate import _require
from scripts.seed_reservation_rg import no_external_call

IDS = ("AQ17", "AQ18", "AQ19")
RECEIPT = "87494a87e56a2b6ab0958fb3538f9a5af85b31166192a936c6d47a687e7885f2"
# The archived requests have completions, not messages. Pin the prompt sources
# at AQ24 measurement 91ff47d before reconstructing the reference messages.
_SOURCE_HASH = "30c7bf7fecdcb9a9804a9da2d03c83f361d84a8fa7c4b6948d50d493dcd2e435"


def _read(folder):
    source = b"".join((aq.eg.ROOT / name).read_bytes() for name in _SOURCES)
    _require(hashlib.sha256(source).hexdigest() == _SOURCE_HASH, "AQ24 prompt source drift")
    receipt = (folder / "result.json").read_bytes()
    _require(hashlib.sha256(receipt).hexdigest() == RECEIPT, "Unexpected AQ24 receipt")
    data = (folder / "raw.jsonl").read_bytes()
    _require(
        hashlib.sha256(data).hexdigest() == json.loads(receipt)["raw_sha256"], "AQ24 raw drift"
    )
    selected = [
        r for r in map(json.loads, data.splitlines()) if r["arm"] == "combined" and r["id"] in IDS
    ]
    _require([r["id"] for r in selected] == list(IDS), "Unexpected AQ24 selection")
    return {r["id"]: r for r in selected}


def _check_reference(row, archived):
    for key, value in archived.items():
        if key not in ("arm", "elapsed_seconds"):
            _require(row[key] == value, f"AQ24 {key} drift")


def _replay_case(client, case, archived):
    calls = archived["model_calls"]
    _require(len(calls) == 1 and archived["http_status"] == 200, "Expected one AQ24 completion")
    prompts = []

    def reference(messages):
        _require(not prompts, "Reference exceeded AQ24 archive")
        prompts.append(deepcopy(messages))
        return calls[0]["raw"]

    original = aq.first_turn(client, reference, "combined", case)
    _check_reference(original, archived)
    _require(len(prompts) == 1, "AQ24 reference skipped completion")
    _, expected, state = aq.reviewed_cases()[case["id"]]
    action = aq.reviewed_actions()[case["id"]]
    result = {}
    for arm in lf.ARMS:
        used = False

        def provider(messages):
            nonlocal used
            _require(not used and messages == prompts[0], "Changed prompt or extra AQ24 call")
            used = True
            return calls[0]["raw"]

        row = lf.first_turn(client, provider, arm, case)
        _require(used and len(row["model_calls"]) == 1, "Missing AQ24 replay call")
        _require(row["request"] == archived["request"], "AQ24 request drift")
        _require(row["http_status"] in (200, 502), "Unexpected replay status")
        if arm == "baseline":
            _check_reference(row, archived)
        success = row["http_status"] == 200
        fields = row["response"]["scenarioState"]["fields"] if success else None
        result[arm] = {
            "status": row["http_status"],
            "transition": success and row["response"]["conversationState"] == state,
            "action_match": success and row["action"] == action,
            "mismatches": [k for k, gold in expected.items() if not _matches(k, gold, fields[k])]
            if success
            else None,
        }
    return result


def replay(folder):
    import main
    from llm import client as external

    records = _read(folder)
    cases = {c["id"]: c for c in aq.inputs(json.loads(aq.eg.route.PROTOCOL.read_bytes()))}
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
