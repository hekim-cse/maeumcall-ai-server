"""Replay LF24 ABC failures through LR32. No new inference or timing estimates."""

import argparse
import hashlib
import json
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from experiments.release_schema_constraint import as_field_loss_runner as lf
from experiments.release_schema_constraint import as_recovery_runner as lr
from experiments.release_schema_constraint.as_agent_aggregate import _matches
from experiments.release_schema_constraint.as_agent_replay import _SOURCES
from experiments.release_schema_constraint.as_first_turn_evidence_aggregate import _verified_rows
from experiments.release_schema_constraint.as_safety_route_aggregate import _require
from scripts.seed_reservation_rg import no_external_call

IDS = ("LF05", "LF06", "LF13", "LF14", "LF15", "LF16")
CHECKOUT = "a4b2f351bfe0d845ccd8bcfd81a3ed83ecbded89"
RECEIPT = "03debac2395a9bbaec8f973d1b2914e956af26cc8de08d1eb62dc1918291e2ac"
_SOURCE_HASH = "30c7bf7fecdcb9a9804a9da2d03c83f361d84a8fa7c4b6948d50d493dcd2e435"


def _read(folder):
    # The archive stores completions, not prompts. Reconstruct only with the
    # prompt and retry sources from the measured LF24 revision.
    source = b"".join((lf.eg.ROOT / name).read_bytes() for name in _SOURCES)
    _require(
        hashlib.sha256(source).hexdigest() == _SOURCE_HASH,
        "LF24 prompt source drift. Use the LR32 measurement checkout before integration.",
    )
    receipt = (folder / "result.json").read_bytes()
    _require(hashlib.sha256(receipt).hexdigest() == RECEIPT, "Unexpected LF24 receipt")
    rows, _ = _verified_rows(folder, dataset=lf, expected_checkout=CHECKOUT)
    selected = {r["id"]: r for r in rows if r["arm"] == "ABC" and r["id"] in IDS}
    _require(tuple(selected) == IDS, "Unexpected LF24 selection")
    return selected


def _verify_baseline(row, archived):
    for key, value in archived.items():
        if key not in ("arm", "elapsed_seconds"):
            _require(row[key] == value, f"LF24 {key} drift")


def _replay_case(client, case, archived):
    key = case["id"]
    _, expected, state = lf.reviewed_cases()[key]
    action = lf.reviewed_actions()[key]
    calls = archived["model_calls"]
    prompts = []

    def reference(messages):
        index = len(prompts)
        _require(index < len(calls), "LF24 archive exhausted")
        prompts.append(deepcopy(messages))
        return calls[index]["raw"]

    original = lf.first_turn(client, reference, "ABC", case)
    _verify_baseline(original, archived)
    _require(len(prompts) == len(calls) > 0, "Missing LF24 reference call")
    result = {}
    for arm in lr.ARMS:
        used = 0

        def provider(messages):
            nonlocal used
            _require(used < len(prompts) and messages == prompts[used], "LF24 prompt drift")
            raw = calls[used]["raw"]
            used += 1
            return raw

        row = lr.first_turn(client, provider, arm, case)
        _require(row["request"] == archived["request"], "LF24 request drift")
        _require(row["http_status"] in (200, 502), "Unexpected replay status")
        success = row["http_status"] == 200
        _require(used == len(row["model_calls"]) > 0, "Missing replay call")
        # LF06 may stop after its first completion only if recovery succeeds.
        _require(success or used == len(calls), "Incomplete retry trace")
        if arm == "baseline":
            _verify_baseline(row, archived)
        fields = row["response"]["scenarioState"]["fields"] if success else None
        result[arm] = {
            "status": row["http_status"],
            "attempts": used,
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
    cases = {c["id"]: c for c in lf.inputs(json.loads(lf.eg.route.PROTOCOL.read_bytes()))}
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
