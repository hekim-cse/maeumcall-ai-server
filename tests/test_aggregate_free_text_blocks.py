"""Offline block-integrity tests with synthetic mixed-result /chat rows."""

import copy
import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint import aggregate_free_text_blocks as agg
from experiments.release_schema_constraint.candidate_metrics import score
from experiments.release_schema_constraint.runner import scheduled_requests


def _dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")


def _read(path):
    return json.loads(path.read_bytes())


def _rewrite_raw(directory, rows):
    raw = directory / "raw.jsonl"
    raw.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    result = _read(directory / "result.json")
    result["raw_sha256"] = agg._sha(raw.read_bytes())
    _dump(directory / "result.json", result)


def _rewrite_linked(directory, name, key, update):
    path = directory / name
    value = _read(path)
    value.update(update)
    _dump(path, value)
    result = _read(directory / "result.json")
    result[key] = agg._sha(path.read_bytes())
    _dump(directory / "result.json", result)


def _synthetic_span(message, surface, candidate_id):
    start = message.index(surface)
    return {
        "id": candidate_id,
        "start": start,
        "end": start + len(surface),
        "surface": surface,
    }


def _add_success_rows(row):
    """FT01 exact; FT17 correct state and typed quantity, wrong free-text role.

    These are literal, invented test observations, not model runs or generated
    labels. Placing them in different shards exercises non-zero aggregation.
    """
    case_id, message = row["case_id"], row["user_message"]
    if case_id == "FT01":
        native_delta = {
            "user_action": "continue_collecting",
            "intent": "reservation",
            "date": None,
            "time": None,
            "department": "이비인후과",
            "user_name": "남궁서림",
        }
        updates = {"department": "이비인후과", "user_name": "남궁서림"}
        typed_choices = {"date": "K", "time": "K"}
        free_choices = dict.fromkeys(("department", "user_name"), ("K", "NF001", "NF002", "U"))
        free_selected = {"department": "NF001", "user_name": "NF002"}
        free_spans = [
            _synthetic_span(message, "이비인후과", "F001"),
            _synthetic_span(message, "남궁서림", "F002"),
        ]
    elif case_id == "FT17":
        native_delta = {
            "user_action": "continue_collecting",
            "intent": "reservation",
            "date": None,
            "start_time": None,
            "duration": None,
            "party_size": "세 명",
            "user_name": "팀장",
        }
        updates = {"party_size": "세 명", "user_name": "팀장"}
        typed_choices = {"date": "K", "start_time": "K", "duration": "K", "party_size": "N01"}
        row["candidate_rows"] = [
            {
                "field": "party_size",
                "start": 36,
                "end": 39,
                "surface": "세 명",
                "canonical": 3,
                "candidate_id": "01",
                "selection_id": "N01",
            }
        ]
        free_choices = {"user_name": ("CF001", "CF002", "K", "U")}
        free_selected = {"user_name": "CF001"}  # Deliberately wrong role.
        free_spans = [
            _synthetic_span(message, "팀장", "F001"),
            _synthetic_span(message, "선우지호", "F002"),
        ]
    else:
        return

    row.update(
        http_status=200,
        response={
            "conversationState": "confirming_info",
            "shouldEndCall": False,
            "scenarioState": {
                **row["scenario_state"],
                **updates,
                "conversation_state": "confirming_info",
                "user_action": "continue_collecting",
            },
        },
        scope_gate_action="continue_collecting",
        post_gate_rows=copy.deepcopy(row["candidate_rows"]),
        gate_attempts=[{"stage": "scope", "validator_status": "valid"}],
        attempts=[
            {
                "validator_status": "valid",
                "native_delta": native_delta,
                "decoded_delta": native_delta,
                "candidate_selection": {**native_delta, **typed_choices},
                "input_tokens": 100,
                "output_tokens": 10,
                "generation_seconds": 0.25,
            }
        ],
    )
    if row["arm"].endswith("_free_ids"):
        row.update(
            free_source_generated=[
                {**{k: v for k, v in span.items() if k != "id"}, "candidate_id": span["id"]}
                for span in free_spans
            ],
            free_source_rows=free_spans,
            free_field_choices=free_choices,
        )
        row["attempts"][0]["free_text_selection"] = {
            **native_delta,
            **typed_choices,
            **free_selected,
        }


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    protocol = _read(agg.PROTOCOL)
    protocol_file = tmp_path / "protocol.json"
    _dump(protocol_file, protocol)
    monkeypatch.setattr(agg, "PROTOCOL", protocol_file)
    reviewed, seed = _read(agg.REVIEW), _read(agg.SEED)
    gold = {row["id"]: row for row in reviewed["cases"]}
    base = tmp_path / "blocks"
    base.mkdir()
    schedule = scheduled_requests(protocol["arms"], seed["requests"], counterbalanced=True)
    shared_manifest = {
        "protocol_sha256": agg._sha(protocol_file.read_bytes()),
        "checkout": "0" * 40,
        "platform": "test-platform",
        "weights_sha256": protocol["model_weight_sha256"],
        "model_revision": protocol["model_revision"],
        "schema_source_sha256": "1" * 64,
        "alphabet_source_sha256": "2" * 64,
        "runner_source_sha256": "3" * 64,
        "software": {
            "torch": "test",
            "transformers": "test",
            "lm-format-enforcer": "0.11.3",
            "interegular": "test",
            "fastapi": "test",
            "kiwipiepy": protocol["kiwi_version"],
            "kiwipiepy_model": protocol["kiwi_model_version"],
        },
        "arms": protocol["arms"],
        "scope": protocol["scope"],
        "external_api_calls": 0,
        **{
            name + "_sha256": agg._sha(Path(agg.__file__).with_name(name).read_bytes())
            for name in agg.SOURCE_MODULES
        },
    }
    for index in range(4):
        directory = base / f"block-{index}"
        directory.mkdir()
        block_schedule = schedule[20 * index : 20 * (index + 1)]
        manifest = {
            **shared_manifest,
            "case_block": index,
            "fixed_cases": protocol["checkpoints"][5 * index : 5 * (index + 1)],
            "request_schedule": [[arm, row["case_id"], row["turn"]] for arm, row in block_schedule],
        }
        runtime = {
            "device": "test",
            "dtype": "test",
            "torch_cpu_threads": 1,
            "chat_template_sha256": "4" * 64,
            "generation_budget": protocol["max_new_tokens"],
            "warmup_on_startup": True,
            "kiwi_warmup_seconds": float(index),
        }
        rows = []
        for arm, request in block_schedule:
            row = {
                "arm": arm,
                "case_id": request["case_id"],
                "turn": request["turn"],
                "user_message": request["request"]["userMessage"],
                "scenario_state": request["request"]["scenarioState"],
                "http_status": 502,
                "response": {"detail": "synthetic"},
                "elapsed_seconds": index + 0.5,
                "attempts": [],
                "candidate_rows": [],
            }
            _add_success_rows(row)
            row["score"] = score(row, gold[row["case_id"]])
            rows.append(row)
        _dump(directory / "manifest.json", manifest)
        _dump(directory / "runtime.json", runtime)
        raw = directory / "raw.jsonl"
        raw.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
        _dump(
            directory / "result.json",
            {
                "manifest_sha256": agg._sha((directory / "manifest.json").read_bytes()),
                "raw_sha256": agg._sha(raw.read_bytes()),
                "runtime_sha256": agg._sha((directory / "runtime.json").read_bytes()),
                "external_api_calls": 0,
                "local_cost": "unmeasured",
                "scope": protocol["scope"],
                "tokenizer_constraint_cache_setup_seconds": index + 0.1,
                "arms": agg._arm_summaries(rows, protocol["arms"], gold),
            },
        )
    return base


def test_full_archive_recomputed_and_preserved(fixture):
    for index in range(4):
        (fixture / f"block-{index}.log").write_bytes(b"synthetic sibling execution log\n")
    before = {p: p.read_bytes() for p in fixture.rglob("*") if p.is_file()}
    result = agg.aggregate(fixture)
    assert len(result["request_schedule"]) == 80
    assert len(result["blocks"]) == 4
    assert result["raw_concatenated_sha256"] == agg._sha(
        b"".join((fixture / f"block-{i}/raw.jsonl").read_bytes() for i in range(4))
    )
    assert "kiwi_warmup_seconds" not in result["common_runtime"]
    for arm in result["arms"].values():
        # FT01 has 14 correct checks; FT17 has 14 of 15 (wrong name).
        assert arm["http_status"] == {"502": 18, "200": 2}
        assert arm["exact_checkpoints"] == 1
        assert arm["state_matches"] == 2
        assert arm["fields_correct"] == 28
        assert arm["fields_total"] == 290
        assert arm["attempts"] == 2
        assert arm["input_tokens"] == 200
        assert arm["output_tokens"] == 20
        assert arm["generation_seconds"] == 0.5
        assert arm["candidate_metrics"]["validator_accepted"] == 2
        assert arm["candidate_metrics"]["native_delta_recorded"] == 2
        assert arm["candidate_metrics"]["candidate"]["source_included"] == 1
        assert arm["candidate_metrics"]["candidate"]["accepted_exact_selected"] == 1
        assert arm["candidate_metrics"]["candidate"]["delivered_exact_selected"] == 1
        assert arm["semantic_gates"]["scope_correct"] == 2
        assert arm["free_text"]["accepted_delta_observed"] == 3
        assert arm["free_text"]["accepted_delta_correct"] == 2
        assert arm["free_text"]["accepted_delta_other_source_value"] == 1
        assert arm["free_text"]["free_state_correct"] == 2
        assert arm["free_text"]["free_fields_observed"] == 3
        assert arm["requests"] == 20
        assert arm["request_seconds"] == 40.0
        assert arm["semantic_gates"]["request_p50_seconds"] == 2.0
        assert arm["semantic_gates"]["request_p95_nearest_rank_seconds"] == 3.5
        assert arm["free_text"]["free_fields_planned"] == 35
    free_ids = result["arms"][agg.FREE_TEXT_ARMS[-1]]["free_text"]
    assert free_ids["source_planned"] == 16
    assert free_ids["source_generated"] == 3
    assert free_ids["source_retained"] == 3
    assert free_ids["source_selectable"] == 3
    assert free_ids["source_exact_first"] == 2
    assert free_ids["source_exact_accepted"] == 2
    assert free_ids["source_exact_delivered"] == 2
    assert free_ids["source_wrong_first"] == 1
    assert free_ids["source_wrong_accepted"] == 1
    assert free_ids["source_unobserved_accepted"] == 13
    assert {p: p.read_bytes() for p in fixture.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize(
    "mutation", ["missing", "duplicate", "wrong_order", "extra", "prior", "score"]
)
def test_relinked_invalid_rows_rejected(fixture, mutation):
    directory = fixture / "block-0"
    rows = [json.loads(line) for line in (directory / "raw.jsonl").read_bytes().splitlines()]
    if mutation == "missing":
        rows.pop()
    elif mutation == "duplicate":
        rows[1] = copy.deepcopy(rows[0])
    elif mutation == "wrong_order":
        rows[0], rows[1] = rows[1], rows[0]
    elif mutation == "extra":
        rows.append(copy.deepcopy(rows[-1]))
    elif mutation == "prior":
        rows[0]["scenario_state"]["test_field"] = "unexpected"
    else:
        rows[0]["score"]["exact"] = not rows[0]["score"]["exact"]
    _rewrite_raw(directory, rows)
    with pytest.raises(ValueError, match="schedule mismatch|prior or utterance mismatch|raw score"):
        agg.aggregate(fixture)


def test_hash_mismatch_rejected(fixture):
    path = fixture / "block-0/raw.jsonl"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="result link hash mismatch"):
        agg.aggregate(fixture)


@pytest.mark.parametrize(
    ("file", "link", "update", "match"),
    [
        ("manifest.json", "manifest_sha256", {"case_block": 0}, "case_block"),
        ("manifest.json", "manifest_sha256", {"weights_sha256": "5" * 64}, "weights"),
        ("manifest.json", "manifest_sha256", {"model_revision": "bad"}, "revision"),
        ("manifest.json", "manifest_sha256", {"checkout": "5" * 40}, "manifest drift"),
        ("manifest.json", "manifest_sha256", {"schema_source_sha256": "5" * 64}, "manifest drift"),
        ("runtime.json", "runtime_sha256", {"chat_template_sha256": "5" * 64}, "runtime drift"),
        ("runtime.json", "runtime_sha256", {"generation_budget": 1}, "generation budget"),
    ],
)
def test_relinked_drift_rejected(fixture, file, link, update, match):
    _rewrite_linked(fixture / "block-1", file, link, update)
    with pytest.raises(ValueError, match=match):
        agg.aggregate(fixture)


def test_result_count_inconsistency_rejected(fixture):
    path = fixture / "block-1/result.json"
    result = _read(path)
    result["arms"][agg.FREE_TEXT_ARMS[0]]["exact_checkpoints"] = 1
    _dump(path, result)
    with pytest.raises(ValueError, match="result arms differ"):
        agg.aggregate(fixture)


def test_extra_and_missing_block_rejected(fixture):
    (fixture / "block-3").rename(fixture / "block-4")
    with pytest.raises(ValueError, match="Missing or extra block"):
        agg.aggregate(fixture)


def test_cli_protects_existing_output(fixture, tmp_path, monkeypatch):
    output = tmp_path / "aggregate.json"
    monkeypatch.setattr(
        "sys.argv", ["aggregate", "--blocks-root", str(fixture), "--output", str(output)]
    )
    agg.main()
    assert output.stat().st_mode & 0o777 == 0o600
    before = output.read_bytes()
    with pytest.raises(ValueError, match="new private output"):
        agg.main()
    assert output.read_bytes() == before
