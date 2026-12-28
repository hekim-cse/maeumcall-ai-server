"""Replay KC15/16 from the pinned KC24 archive without inference or timing claims."""

import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from experiments.release_schema_constraint import as_agent_runner as aq
from experiments.release_schema_constraint import as_first_turn_contract_runner as kc
from experiments.release_schema_constraint.as_safety_route_aggregate import _require
from scripts.seed_reservation_rg import no_external_call

RECEIPT = "c8f1cbd7a2842d9adeb91ea33e3aaf9557af6b4efb5a29f1a5e4dbc3eaafda61"
IDS = ("KC15", "KC16")


# KC24 archived the raw completions, not the prompts. Pin the prompt and
# retry construction sources from the measured f9eea33 checkout.
_SOURCES = (
    "services/flow/service_workflow/structured.py",
    "services/flow/service_workflow/structured_contract.py",
    "services/flow/service_workflow/contracts.py",
    "services/flow/support/contracts.py",
    "llm/structured_output.py",
)
_SOURCE_HASH = "30c7bf7fecdcb9a9804a9da2d03c83f361d84a8fa7c4b6948d50d493dcd2e435"


def _verify_sources(root):
    digest = hashlib.sha256()
    for name in _SOURCES:
        digest.update((root / name).read_bytes())
    _require(digest.hexdigest() == _SOURCE_HASH, "KC24 prompt source drift")


def _read(folder):
    receipt = (folder / "result.json").read_bytes()
    _require(hashlib.sha256(receipt).hexdigest() == RECEIPT, "Unexpected KC24 receipt")
    data = (folder / "raw.jsonl").read_bytes()
    _require(
        hashlib.sha256(data).hexdigest() == json.loads(receipt)["raw_sha256"], "KC24 raw drift"
    )
    selected = [
        r for r in map(json.loads, data.splitlines()) if r["arm"] == "combined" and r["id"] in IDS
    ]
    _require([r["id"] for r in selected] == list(IDS), "Unexpected KC24 selection")
    return {r["id"]: r for r in selected}


def _replay_case(client, case, archived):
    calls = archived["model_calls"]
    _require(len(calls) == 2 and archived["http_status"] == 502, "Expected exhausted KC24 retries")
    prompts = []
    result = {}
    _, expected, state = kc.reviewed_cases()[case["id"]]

    # Only the request and outputs were archived. Reconstruct prompts using the
    # original KC24 code path, then refuse to reuse an output after prompt drift.
    def reference(messages):
        index = len(prompts)
        _require(index < len(calls), "Reference exceeded archive")
        if index:
            _require(calls[0]["error"] in messages[-1]["content"], "Original retry error drift")
        prompts.append([dict(m) for m in messages])
        return calls[index]["raw"]

    original = kc.first_turn(client, reference, "combined", case)
    for key in ("request", "model_calls", "http_status"):
        _require(original[key] == archived[key], f"KC24 {key} drift")

    for arm in aq.ARMS:
        used = 0

        def provider(messages):
            nonlocal used
            _require(
                used < len(prompts) and messages == prompts[used],
                "Changed prompt cannot reuse KC24 output",
            )
            raw = calls[used]["raw"]
            used += 1
            return raw

        row = aq.first_turn(client, provider, arm, case)
        _require(used == len(row["model_calls"]) and used > 0, "Replay call count drift")
        _require(row["request"] == archived["request"], "KC24 request drift")
        _require(row["http_status"] in (200, 502), "Unexpected replay status")
        if arm == "baseline":
            _require(row["model_calls"] == calls and row["http_status"] == 502, "Baseline drift")
        success = row["http_status"] == 200
        fields = row["response"]["scenarioState"]["fields"] if success else None
        result[arm] = {
            "status": row["http_status"],
            "attempts": used,
            "transition": success and row["response"]["conversationState"] == state,
            "action": row["action"],
            "action_match": success and row["action"] == "provide_details",
            "channel": fields["service_channel"] if success else None,
            "mismatches": [k for k, gold in expected.items() if fields[k] != gold]
            if success
            else None,
        }
    return result


def replay(folder):
    import main
    from llm import client as external

    _verify_sources(kc.eg.ROOT)
    records = _read(folder)
    cases = {c["id"]: c for c in kc.inputs(json.loads(kc.eg.route.PROTOCOL.read_bytes()))}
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
