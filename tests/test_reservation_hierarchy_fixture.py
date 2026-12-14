"""Verify HB prior mock states and approved native reachability, not model scores."""

import hashlib
import importlib
import json
import subprocess
import sys
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from experiments.release_schema_constraint.candidate_metrics import _canonical
from scripts.seed_reservation_rg import no_external_call, validate_seed_response

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "evals/release_dialogue/reservation_hierarchy_reviewed.v1.json"
SEED = ROOT / "evals/release_dialogue/reservation_hierarchy_seed.v1.json"
PROTOCOL = ROOT / "experiments/release_schema_constraint/protocol_reservation_hierarchy_v1.json"


def _records():
    dataset, seed = (json.loads(p.read_bytes()) for p in (REVIEW, SEED))
    protocol = json.loads(PROTOCOL.read_bytes())
    assert hashlib.sha256(REVIEW.read_bytes()).hexdigest() == protocol["reviewed_dataset_sha256"]
    assert hashlib.sha256(SEED.read_bytes()).hexdigest() == protocol["source_journal_sha256"]
    assert seed["dataset_sha256"] == protocol["reviewed_dataset_sha256"]
    assert [case["id"] for case in dataset["cases"]] == protocol["checkpoints"]
    return zip(dataset["cases"], seed["requests"], strict=True)


def test_hb_seed_regenerates_and_matches_claimed_prior(tmp_path):
    for case, record in _records():
        assert record["case_id"] == case["id"]
        assert record["request"]["userMessage"] == case["user_message"]
        provenance = record["seed"]
        assert provenance["http_status"] == 200
        assert provenance["completion_calls"] == 1
        assert provenance["availability_lookup_calls"] == 0
        assert record["request"]["scenarioState"] == provenance["response"]["scenarioState"]
        validate_seed_response(
            provenance["response"], case["prior"], case["id"], scenario=case["scenario"]
        )
    output = tmp_path / "hb_seed.json"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.seed_reservation_rg",
            "--dataset",
            str(REVIEW),
            "--output",
            str(output),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=30,
    )
    assert output.read_bytes() == SEED.read_bytes()


def test_hb_expected_updates_reachable_in_native_mock():
    import llm.client as openai_provider
    import llm.huggingface_provider as hf_provider
    import main

    client = TestClient(main.app)
    with ExitStack() as guards:
        guards.callback(client.close)
        for module, name in (
            (main, "load_hf_model"),
            (hf_provider, "load_hf_model"),
            (hf_provider, "_complete_hf_messages"),
            (openai_provider, "_call_openai_sync"),
        ):
            guards.enter_context(patch.object(module, name, side_effect=no_external_call))
        for case, record in _records():
            scenario = case["scenario"]
            expected = case["expected"]
            req = deepcopy(record["request"])
            extraction = importlib.import_module(
                f"services.flow.reservation.{scenario}.llm_structured"
            )
            nodes = importlib.import_module(f"services.flow.reservation.{scenario}.nodes")
            oracle = {
                **getattr(extraction, f"DEFAULT_{scenario.upper()}_STRUCTURED_RESULT"),
                "intent": case["prior"]["intent"],
                "user_action": expected["user_action"],
                **expected["delta"],
            }
            with (
                patch.object(
                    extraction,
                    "complete_hf_json",
                    return_value=json.dumps(oracle, ensure_ascii=False),
                ) as completion,
                patch.object(
                    nodes, f"resolve_{scenario}_availability", side_effect=no_external_call
                ) as lookup,
            ):
                response = client.post("/chat", json=req)
            assert response.status_code == 200, case["id"]
            assert completion.call_count == 1 and lookup.call_count == 0
            body = response.json()
            state = body["scenarioState"]
            assert body["conversationState"] == expected["conversation_state"], case["id"]
            assert state["user_action"] == expected["user_action"]
            assert body["shouldEndCall"] is False
            assert body["simulation"] == {"mode": "simulation", "externalEffect": False}
            for field, value in expected["normalized_after"].items():
                if expected["delta"][field] is None:
                    assert state[field] == req["scenarioState"][field]
                elif field in {"date", "time", "start_time", "duration", "party_size"}:
                    assert _canonical(field, state[field]) == value
                else:
                    assert state[field] == value
