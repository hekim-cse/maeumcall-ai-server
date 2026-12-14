"""Frozen FT20 evidence coverage and native state reachability (no real model)."""

from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.free_text_grounding import build_free_text_plan
from experiments.release_schema_constraint.reservation_grounding import normalize_typed_value
from experiments.release_schema_constraint.schema import build_schema
from scripts.seed_reservation_rg import no_external_call, validate_seed_response

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "evals/release_dialogue"
REVIEWED = EVAL_DIR / "reservation_free_text_reviewed.v1.json"
SEED = EVAL_DIR / "reservation_free_text_seed.v1.json"
PROTOCOL = ROOT / "experiments/release_schema_constraint/protocol_reservation_free_text_v1.json"


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _records():
    review = json.loads(REVIEWED.read_bytes())
    seed = json.loads(SEED.read_bytes())
    assert review["approval"]["status"] == "user_adopted_all_20"
    assert all(case["approval_status"] == "user_adopted" for case in review["cases"])
    assert (
        [case["id"] for case in review["cases"]]
        == [row["case_id"] for row in seed["requests"]]
        == [f"FT{i:02d}" for i in range(1, 21)]
    )
    assert seed["dataset_sha256"] == _digest(REVIEWED)
    return zip(review["cases"], seed["requests"], strict=True)


def _span_key(span):
    return span.start, span.end, span.surface


def _reviewed_key(message, source):
    start, end = source["start"], source["end"]
    assert 0 <= start < end <= len(message)
    assert source["text"] == message[start:end]
    return start, end, source["text"]


def test_ft_review_and_seed_manifest_bind_protocol():
    review = json.loads(REVIEWED.read_bytes())
    protocol = json.loads(PROTOCOL.read_bytes())
    assert _digest(REVIEWED) == protocol["reviewed_dataset_sha256"]
    assert _digest(SEED) == protocol["source_journal_sha256"]
    assert _digest(ROOT / review["source_review_path"]) == review["source_review_sha256"]
    counts = Counter()
    for case, record in _records():
        req = record["request"]
        provenance = record["seed"]
        assert record["turn"] == 2
        assert req["userMessage"] == case["user_message"]
        assert provenance["request"]["userMessage"] == case["seed_utterance"]
        assert req["scenarioState"] == provenance["response"]["scenarioState"]
        assert req["conversationState"] == case["prior"]["conversation_state"]
        assert provenance["http_status"] == 200
        assert provenance["completion_calls"] == 1
        assert provenance["availability_lookup_calls"] == 0
        assert provenance["mock_completion"] == {
            **case["prior"]["fields"],
            "intent": case["prior"]["intent"],
            "user_action": case["prior"]["user_action"],
        }
        assert req["history"] == [
            {"role": "user", "text": case["seed_utterance"]},
            {"role": "assistant", "text": provenance["response"]["response"]},
        ]
        validate_seed_response(
            provenance["response"], case["prior"], case["id"], scenario=case["scenario"]
        )
        counts[case["scenario"]] += 1
    assert counts == dict.fromkeys(("hospital", "restaurant", "hair_salon", "study_room"), 5)


def test_ft_span_coverage_preserves_morphology_misses_and_role_negatives():
    protocol = json.loads(PROTOCOL.read_bytes())
    totals = Counter()
    missing = []
    for case, record in _records():
        req = record["request"]
        message, prior = req["userMessage"], req["scenarioState"]
        typed = build_candidate_id_plan(
            build_schema(
                case["scenario"] + "_extraction", req["conversationState"], prior, conditioned=True
            ),
            message,
            prior,
        )
        # Preflight coverage deliberately before any scope-gate result; never pass
        # reviewed ground truth to the candidate planner or force live selection.
        free = build_free_text_plan(
            typed,
            prior,
            max_candidates=protocol["free_text_max_candidates"],
            max_window_tokens=protocol["free_text_max_window_tokens"],
        )
        expected = case["expected"]
        totals["typed_candidates"] += len(typed.candidates)
        for field, spec in expected["typed_fields"].items():
            op = spec["operation"]
            totals[f"typed_{op}"] += 1
            if op != "K":
                key = _reviewed_key(message, spec["source"])
                matching = [c for c in typed.candidates if c.field == field and _span_key(c) == key]
                assert len(matching) == 1 and matching[0].selection_id.startswith(op)
        generated = {_span_key(span): span for span in free.generated}
        retained = {_span_key(span): span for span in free.candidates}
        assert generated and retained
        assert len(generated) == len(free.generated) and len(retained) == len(free.candidates)
        assert retained.keys() <= generated.keys()
        assert len(retained) == min(len(generated), protocol["free_text_max_candidates"])
        assert all(retained[key] == generated[key] for key in retained)
        assert list(generated) == sorted(generated)
        assert list(retained) == sorted(retained)
        assert [span.candidate_id for span in free.generated] == [
            f"F{i:03d}" for i in range(1, len(generated) + 1)
        ]
        assert all(
            _reviewed_key(message, {"text": span.surface, "start": span.start, "end": span.end})
            == key
            for key, span in generated.items()
        )
        totals["generated"] += len(generated)
        totals["retained"] += len(retained)
        assert free.truncated == (len(retained) < len(generated))
        totals["truncated"] += free.truncated
        for field in free.fields:
            choices = free.field_choices[field]
            assert len(choices) == len(set(choices))
            if choices:
                assert {"K", "U"} <= set(choices)
            allowed_ids = {span.candidate_id for span in free.candidates}
            for choice in set(choices) - {"K", "U"}:
                assert choice[0] == ("N" if prior[field] is None else "C")
                assert choice[1:] in allowed_ids
                selected = next(span for span in free.candidates if span.candidate_id == choice[1:])
                assert selected.surface != prior[field]
        positive_keys = set()
        assert set(free.fields) == set(expected["free_text_fields"])
        for field, spec in expected["free_text_fields"].items():
            op = spec["operation"]
            totals[f"free_{op}"] += 1
            assert spec["prior_value"] == prior[field]
            assert spec["value"] == expected["free_text_after"][field]
            if op == "K":
                assert spec["source"] is None and expected["free_text_delta"][field] is None
                assert spec["value"] == prior[field]
                continue
            key = _reviewed_key(message, spec["source"])
            assert key[2] == expected["free_text_delta"][field] == spec["value"]
            assert (op == "N") == (prior[field] is None)
            positive_keys.add((field, key))
            totals["positive"] += 1
            totals["positive_generated"] += key in generated
            totals["positive_retained"] += key in retained
            selectable = (
                key in retained and op + retained[key].candidate_id in free.field_choices[field]
            )
            totals["positive_selectable"] += selectable
            if key not in generated:
                missing.append((case["id"], field, key[2]))
        negative_keys = set()
        for item in case["free_text_distractors"]:
            field = item["field"]
            label = item["gate_decision"]
            key = _reviewed_key(message, item["source"])
            assert item["select_for_update"] is False
            assert (field, key) not in positive_keys and (field, key) not in negative_keys
            negative_keys.add((field, key))
            totals[label] += 1
            totals[f"{label}_generated"] += key in generated
            totals[f"{label}_retained"] += key in retained
            totals[f"{label}_selectable"] += key in retained and any(
                choice[1:] == retained[key].candidate_id for choice in free.field_choices[field]
            )
    # Gold denominators and the typed candidate contract are independent of Kiwi.
    fixed = {
        "typed_candidates": 6,
        "typed_K": 49,
        "typed_N": 6,
        "free_K": 19,
        "free_N": 11,
        "free_C": 5,
        "positive": 16,
        "R": 31,
        "H": 7,
    }
    assert {key: totals[key] for key in fixed} == fixed
    # Preserve the measured macOS FT preflight as evidence, not as a universal
    # tokenizer output: 373 generated/retained, 13/16 positive coverage,
    # R/H generated 30/7 and selectable 22/7. Linux CI with the same Kiwi/model
    # package versions produced 367 generated/retained and 14/16 positive
    # coverage. The precise source of that host difference is not established.
    # Prevent a recall regression below the measured development baseline;
    # do not require that a different native build miss these same names.
    assert totals["positive_selectable"] >= 13
    assert totals["positive"] - totals["positive_generated"] == len(missing)
    assert 0 <= totals["retained"] <= totals["generated"]
    for label in ("positive", "R", "H"):
        assert (
            0
            <= totals[f"{label}_selectable"]
            <= totals[f"{label}_retained"]
            <= totals[f"{label}_generated"]
            <= totals[label]
        )
    # Reviewed role distractors remain distinguishable from gold, and the
    # extractive candidate pool is intentionally not a semantic role filter.
    assert totals["R_selectable"] > 0 and totals["H_selectable"] > 0


def test_ft03_candidate_pool_respects_supplied_morphology_not_reviewed_roles():
    case, record = next((case, record) for case, record in _records() if case["id"] == "FT03")
    req = record["request"]
    message, prior = req["userMessage"], req["scenarioState"]
    typed = build_candidate_id_plan(
        build_schema("hospital_extraction", req["conversationState"], prior, conditioned=True),
        message,
        prior,
    )

    class FixedTokenizer:
        """Two explicit possible analyses; no claims about another Kiwi build."""

        def __init__(self, nominal_name):
            self.nominal_name = nominal_name

        def tokenize(self, text):
            assert text == message
            name = [("NNP", 24, 2)] if self.nominal_name else [("VCP", 24, 1), ("EC", 25, 1)]
            tokens = [("MM", 3, 1), ("NNG", 4, 2), ("VCP", 6, 1), *name, ("JKB", 26, 2)]
            return [
                SimpleNamespace(tag=tag, start=start, len=length) for tag, start, length in tokens
            ]

    assert message[3:6] == "이가람" and message[24:26] == "이든"
    # The prefix fallback reconstructs 이가람 from a nominal end after MM,
    # although its role is a rejected distractor. It must not synthesize 이든
    # from a VCP+EC analysis with no nominal end.
    missing = build_free_text_plan(typed, prior, tokenizer=FixedTokenizer(False))
    hit = build_free_text_plan(typed, prior, tokenizer=FixedTokenizer(True))
    assert [(s.candidate_id, s.start, s.end, s.surface) for s in missing.generated] == [
        ("F001", 3, 6, "이가람"),
        ("F002", 4, 6, "가람"),
    ]
    assert [(s.candidate_id, s.start, s.end, s.surface) for s in hit.generated] == [
        ("F001", 3, 6, "이가람"),
        ("F002", 4, 6, "가람"),
        ("F003", 24, 26, "이든"),
    ]
    assert missing.field_choices["user_name"] == ("K", "NF001", "NF002", "U")
    assert hit.field_choices["user_name"] == ("K", "NF001", "NF002", "NF003", "U")
    # The fixed cap keeps IDs tied to original source offsets, not rank.
    capped = build_free_text_plan(typed, prior, tokenizer=FixedTokenizer(True), max_candidates=1)
    assert capped.generated == hit.generated
    assert capped.candidates == (hit.generated[0],)
    assert capped.truncated
    assert capped.field_choices["user_name"] == ("K", "NF001", "U")


def test_ft_seed_regenerates_byte_identically(tmp_path):
    output = tmp_path / "ft_seed.json"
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


def _normalized(field, value):
    normalized = normalize_typed_value(field, value)
    if isinstance(normalized, date):
        return normalized.isoformat()
    if isinstance(normalized, tuple):
        return f"{normalized[0]:02d}:{normalized[1]:02d}"
    return normalized


def test_ft_oracle_updates_are_native_reachable_without_model_calls():
    """Test-only oracle stubs expected deltas, separate from the seed/run fixture."""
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
                    assert _normalized(field, state[field]) == spec["normalized_value"]
            for field, value in expected["free_text_after"].items():
                assert state[field] == value, (case["id"], field)
