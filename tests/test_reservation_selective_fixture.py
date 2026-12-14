"""PS24 approved evidence, prior-only seed and native reachability contracts.

All completions in this module are synthetic stubs; these are not model scores.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.candidate_metrics import _canonical, score
from experiments.release_schema_constraint.schema import build_schema
from scripts.seed_reservation_rg import (
    approved_seed_cases,
    no_external_call,
    validate_seed_response,
)

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "evals/release_dialogue"
REVIEWED = EVAL_DIR / "reservation_selective_reviewed.v1.json"
SEED = EVAL_DIR / "reservation_selective_seed.v1.json"
REVIEW = ROOT / "docs/portfolio/reservation_selective_review.md"


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load():
    return json.loads(REVIEWED.read_bytes()), json.loads(SEED.read_bytes())


def _records():
    review, seed = _load()
    return zip(review["cases"], seed["requests"], strict=True)


def _source_key(message, source):
    start, end = source["start"], source["end"]
    assert 0 <= start < end <= len(message)
    assert source["text"] == message[start:end]
    return start, end, source["text"]


def test_ps24_review_manifest_and_seed_provenance():
    review, seed = _load()
    assert review["approval"]["status"] == "user_adopted_all_24"
    assert all(case["approval_status"] == "user_adopted" for case in review["cases"])
    assert ROOT / review["source_review_path"] == REVIEW
    assert _digest(REVIEW) == review["source_review_sha256"]
    assert _digest(REVIEWED) == seed["dataset_sha256"]
    assert (
        [case["id"] for case in review["cases"]]
        == [row["case_id"] for row in seed["requests"]]
        == [f"PS{i:02d}" for i in range(1, 25)]
    )
    counts = Counter()
    for case, record in _records():
        req, provenance = record["request"], record["seed"]
        prior = case["prior"]
        assert record["turn"] == 2
        assert req["userMessage"] == case["user_message"]
        assert provenance["request"]["userMessage"] == case["seed_utterance"]
        assert req["scenarioState"] == provenance["response"]["scenarioState"]
        assert req["conversationState"] == prior["conversation_state"]
        assert provenance["http_status"] == 200
        assert provenance["completion_calls"] == 1
        assert provenance["availability_lookup_calls"] == 0
        assert provenance["mock_completion"] == {
            **prior["fields"],
            "intent": prior["intent"],
            "user_action": prior["user_action"],
        }
        assert req["history"] == [
            {"role": "user", "text": case["seed_utterance"]},
            {"role": "assistant", "text": provenance["response"]["response"]},
        ]
        validate_seed_response(provenance["response"], prior, case["id"], scenario=case["scenario"])
        counts[case["scenario"]] += 1
    assert counts == dict.fromkeys(("hospital", "restaurant", "hair_salon", "study_room"), 6)


def test_ps24_approved_field_policies_and_candidate_decisions_are_distinct():
    operations, decisions, negatives = Counter(), Counter(), Counter()
    same_field_competition = 0
    mixed, distinct_mixed, no_update = 0, 0, 0
    special = {}
    for case, record in _records():
        expected = case["expected"]
        typed, free = expected["typed_fields"], expected["free_text_fields"]
        field_specs = typed | free
        policy = expected["field_decisions"]
        message = case["user_message"]
        prior = record["request"]["scenarioState"]
        assert set(field_specs) == set(policy)
        assert set(typed).isdisjoint(free)
        positive_keys = set()
        for field, spec in field_specs.items():
            op, decision = spec["operation"], policy[field]
            operations[op] += 1
            decisions[decision] += 1
            assert spec["decision"] == decision
            assert (decision == "A") == (op in {"N", "C"})
            before = prior[field]
            if field in typed:
                before = _canonical(field, before)
                assert spec["prior_normalized_value"] == before
                after = spec["normalized_value"]
                delta = spec["current_delta_normalized"]
            else:
                assert spec["prior_value"] == before
                after, delta = spec["value"], spec["current_delta"]
                assert expected["free_text_after"][field] == after
                assert expected["free_text_delta"][field] == delta
                assert expected["free_text_sources"][field] == spec["source"]
            if op == "K":
                assert spec["source"] is None and delta is None and after == before
            else:
                assert (before is None) == (op == "N")
                assert after == delta and after != before
                key = _source_key(message, spec["source"])
                assert (field, key) not in positive_keys
                positive_keys.add((field, key))
                assert (_canonical(field, key[2]) if field in typed else key[2]) == delta
        negative_keys = set()
        for ns in [*case["distractors"], *case["free_text_distractors"]]:
            field, label = ns["field"], ns["gate_decision"]
            negatives[label] += 1
            key = _source_key(message, ns["source"])
            assert ns["select_for_update"] is False
            assert (field, key) not in positive_keys | negative_keys
            negative_keys.add((field, key))
            same_field_competition += policy[field] == "A"
            if field in typed:
                assert _canonical(field, key[2]) == ns["normalized_value"]
            special[(case["id"], field, label, key[2])] = policy[field]
        if "A" in policy.values() and negative_keys:
            mixed += 1
            distinct_mixed += bool({"H", "R"} & set(policy.values()))
        no_update += "A" not in policy.values()
        assert (expected["user_action"] == "unknown") == ("A" not in policy.values())
    assert operations == {"N": 14, "C": 10, "K": 84}
    assert decisions == {"A": 24, "H": 16, "R": 10, "K": 58}
    assert negatives == {"H": 15, "R": 31}
    assert (mixed, distinct_mixed, no_update) == (14, 12, 6)
    assert same_field_competition > 0
    assert special[("PS03", "time", "R", "오후 1시 20분")] == "K"
    assert special[("PS09", "party_size", "R", "여섯 명")] == "K"
    assert special[("PS07", "time", "R", "오후 5시 20분")] == "H"
    assert special[("PS20", "duration", "R", "한 시간 30분")] == "H"
    assert special[("PS11", "time", "H", "점심 12시 15분")] == "H"


def test_ps24_static_typed_candidate_recall_and_unsupported_hold_source():
    """Separate deterministic candidate inclusion from any model decision."""
    totals = Counter()
    missing = []
    for case, record in _records():
        req = record["request"]
        message, prior = req["userMessage"], req["scenarioState"]
        plan = build_candidate_id_plan(
            build_schema(
                case["scenario"] + "_extraction", req["conversationState"], prior, conditioned=True
            ),
            message,
            prior,
        )
        generated = {(c.field, c.start, c.end, c.surface): c.selection_id for c in plan.candidates}
        assert len(generated) == len(plan.candidates)
        totals["generated"] += len(generated)
        totals["selectable"] += sum(x is not None for x in generated.values())
        for field, spec in case["expected"]["typed_fields"].items():
            if spec["operation"] == "K":
                continue
            source = _source_key(message, spec["source"])
            candidate = generated.get((field, *source))
            assert candidate is not None and candidate.startswith(spec["operation"])
            totals["positive"] += 1
        for negative in case["distractors"]:
            field, label = negative["field"], negative["gate_decision"]
            source = _source_key(message, negative["source"])
            key = (field, *source)
            totals[label] += 1
            totals[f"{label}_included"] += key in generated
            totals[f"{label}_eligible"] += generated.get(key) is not None
            if key not in generated:
                missing.append((case["id"], field, source[2]))
    assert totals == {
        "generated": 37,
        "selectable": 34,
        "positive": 12,
        "R": 13,
        "R_included": 13,
        "R_eligible": 11,
        "H": 12,
        "H_included": 11,
        "H_eligible": 11,
    }
    assert missing == [("PS11", "time", "점심 12시 15분")]


def test_ps24_seed_reader_rejects_partial_approval_and_ignores_target_gold():
    review, _ = _load()
    original = approved_seed_cases(review)
    for case in review["cases"]:
        case["expected"] = {"deliberately_invalid_target_gold": True}
        case["distractors"] = []
        case["free_text_distractors"] = []
    assert approved_seed_cases(review) == original
    altered = deepcopy(review)
    altered["approval"]["status"] = "pending"
    with pytest.raises(ValueError, match="PS dataset and all cases must be user adopted"):
        approved_seed_cases(altered)
    review["cases"][0]["approval_status"] = "pending"
    with pytest.raises(ValueError, match="PS dataset and all cases must be user adopted"):
        approved_seed_cases(review)


@pytest.mark.parametrize("blank", ["", "  "])
def test_ps24_blank_seed_utterance_rejected_before_building_requests(blank):
    review, _ = _load()
    review["cases"][0]["seed_utterance"] = blank
    with pytest.raises(ValueError, match="PS seed utterances must be nonblank strings"):
        approved_seed_cases(review)


def test_ps24_unknown_prior_field_fails_without_publishing_seed(tmp_path):
    review, _ = _load()
    # A prior field outside the live native extraction contract must fail even
    # if the source document claims approval; it must never publish a seed.
    review["cases"][0]["prior"]["fields"]["unexpected_prior_field"] = None
    dataset = tmp_path / "invalid_review.json"
    dataset.write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "invalid_seed.json"
    failed = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.seed_reservation_rg",
            "--dataset",
            str(dataset),
            "--output",
            str(output),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert failed.returncode != 0
    assert "PS01: seed completion fields do not match service contract" in failed.stderr
    assert not output.exists()
    assert list(tmp_path.iterdir()) == [dataset]


def test_ps24_seed_regenerates_byte_identically(tmp_path):
    output = tmp_path / "ps_seed.json"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.seed_reservation_rg",
            "--dataset",
            str(REVIEWED),
            "--output",
            str(output),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=30,
    )
    assert output.read_bytes() == SEED.read_bytes()


def test_ps24_oracle_updates_are_native_reachable_without_model_calls():
    """The target oracle here is test-only; the actual run uses prior-only seeds."""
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
                **expected["free_text_delta"],
                **{
                    field: spec["source"]["text"] if spec["operation"] != "K" else None
                    for field, spec in expected["typed_fields"].items()
                },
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
            assert state["selected_time"] == expected["selected_time"]
            assert body["shouldEndCall"] is False
            assert body["simulation"] == {"mode": "simulation", "externalEffect": False}
            for field, spec in expected["typed_fields"].items():
                if spec["operation"] == "K":
                    assert state[field] == req["scenarioState"][field]
                else:
                    assert _canonical(field, state[field]) == spec["normalized_value"]
            for field, value in expected["free_text_after"].items():
                assert state[field] == value, (case["id"], field)
            # Independent frozen oracle also matches the existing checkpoint scorer.
            observation = {
                "case_id": case["id"],
                "user_message": case["user_message"],
                "scenario_state": req["scenarioState"],
                "http_status": 200,
                "response": body,
                "attempts": [],
            }
            assert score(observation, case)["exact"], case["id"]
