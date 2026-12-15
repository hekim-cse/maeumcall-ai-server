"""Mocked RC16 journals exercise the same replay used for local inference."""

import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint import role_commitment_aggregate as replay
from experiments.release_schema_constraint import role_commitment_runner as runner


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")


def _load_rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def _write_rows(path, rows):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _relink(path):
    receipt = path.with_name("result.json")
    result = json.loads(receipt.read_bytes())
    result[f"{path.stem}_sha256"] = replay._sha(path.read_bytes())
    _write_json(receipt, result)


def _mock_completion(case, arm, failures):
    truth = {item["field"]: item["decision"] for item in case["proposals"]}

    def complete(messages, schema, record):
        failure = failures.get((arm, case["id"], record["stage"]))
        if failure == "provider_error":
            raise RuntimeError("mocked pre-generation failure")
        record.update(
            input_tokens=100,
            output_tokens=6,
            generation_seconds=0,
            generator_entries=1,
        )
        if failure is not None:
            return failure
        if record["stage"] == "fit":
            reject = "R" if arm in {"role_only", "both"} else None
        else:
            reject = "H" if arm in {"certainty_only", "both"} else None
        return json.dumps(
            {field: "0" if truth[field] == reject else "1" for field in record["fields"]}
        )

    return complete


@pytest.fixture
def blocks(tmp_path, monkeypatch, request):
    failures = getattr(request, "param", {})
    protocol_bytes, review_bytes = runner.PROTOCOL.read_bytes(), runner.REVIEWED.read_bytes()
    protocol, review = json.loads(protocol_bytes), json.loads(review_bytes)
    # Use actual runner source identities without assuming its files have been
    # committed already (the test runs locally before the experiment freeze).
    source_hashes = {
        key: replay._sha((runner.ROOT / path).read_bytes())
        for key, path in runner.SOURCE_FILES.items()
    }
    monkeypatch.setattr(replay, "_committed_sources", lambda checkout: source_hashes)
    for block in range(4):
        directory = tmp_path / f"block-{block}"
        directory.mkdir()
        schedule = runner.fixed_schedule(review["cases"], protocol, block)
        manifest = {
            "protocol_sha256": replay._sha(protocol_bytes),
            "reviewed_dataset_sha256": replay._sha(review_bytes),
            "scope": protocol["scope"],
            "model_name": protocol["model_name"],
            "model_revision": protocol["model_revision"],
            "weights_sha256": protocol["model_weight_sha256"],
            "model_artifact_sha256": protocol["model_artifact_sha256"],
            "software": protocol["software"],
            "arms": list(runner.ARMS),
            "external_api_calls": 0,
            "case_block": block,
            "fixed_cases": list(runner.CHECKPOINTS[block * 4 : (block + 1) * 4]),
            "request_schedule": [[arm, case["id"]] for arm, case in schedule],
            "checkout": "a" * 40,
            "source_provenance_version": 2,
            "source_worktree_clean": True,
            "local_verified_snapshot": True,
            "model_snapshot_path": "/private/mock/rc16-snapshot",
            "platform": "mock",
            **source_hashes,
        }
        runtime = {
            **protocol["runtime"],
            "generation_budget": protocol["max_new_tokens"],
            "ready_seconds": block + 1,
            "tokenizer_constraint_setup_seconds": 0.25,
        }
        rows = []
        for arm, case in schedule:
            row = runner.run_case(case, arm, block, _mock_completion(case, arm, failures))
            row["elapsed_seconds"] = int(case["id"][-2:]) / 10
            rows.append(row)
        _write_json(directory / "manifest.json", manifest)
        _write_json(directory / "runtime.json", runtime)
        _write_rows(directory / "raw.jsonl", rows)
        calls = [call for row in rows for call in row["calls"]]
        _write_json(
            directory / "result.json",
            {
                **{
                    f"{Path(name).stem}_sha256": replay._sha((directory / name).read_bytes())
                    for name in ("manifest.json", "runtime.json", "raw.jsonl")
                },
                "completed": True,
                "requests": 16,
                "calls": len(calls),
                "stage_attempts": len(calls),
                "generator_entries": sum(call["generator_entries"] for call in calls),
                "external_api_calls": 0,
            },
        )
    return tmp_path


def test_replay_scores_paired_effects_with_fixed_denominators(blocks):
    result = replay.aggregate(blocks)
    assert result["requests"] == 64
    arms = result["arms"]
    assert [a["classification"]["wrong_approvals"] for a in arms.values()] == [16, 8, 8, 0]
    assert [a["classification"]["holds"] for a in arms.values()] == [0, 0, 8, 8]
    assert [a["classification"]["correct_approvals"] for a in arms.values()] == [8] * 4
    assert result["stage_attempts"] == result["generator_entries"] == 120
    for arm in arms.values():
        rates = arm["classification"]["rates"]
        assert rates["wrong_approval_rate_negative"]["denominator"] == 16
        assert rates["approval_recall"]["denominator"] == 8
        assert rates["explicit_hold_rate"]["denominator"] == 24
        assert rates["H_recall"]["denominator"] == 8
        assert arm["gate_request_latency"]["p50_seconds"] == pytest.approx(0.85)
        assert arm["gate_request_latency"]["p95_seconds"] == pytest.approx(1.6)
    contrast = result["paired_contrasts"]["combined_vs_baseline"]
    assert contrast["final_exact_transitions"] == {
        "both_correct": 8,
        "gained": 16,
        "lost": 0,
        "neither_correct": 0,
    }
    assert contrast["fit_R_reject_delta"] == 8
    certainty = contrast["certainty_matched_gold_fit"]
    assert (certainty["before"]["correct"], certainty["after"]["correct"]) == (8, 16)


@pytest.mark.parametrize(
    "blocks",
    [
        {
            ("baseline", "RC01", "fit"): "provider_error",
            ("baseline", "RC02", "fit"): '{"date": "unknown"}',
            ("baseline", "RC03", "fit"): '{"date": "1", "unknown_field": "1"}',
            ("baseline", "RC04", "certainty"): " \n",
        }
    ],
    indirect=True,
)
def test_complete_journal_keeps_failed_stages_unobserved_without_retrying(blocks):
    result = replay.aggregate(blocks)
    baseline = result["arms"]["baseline"]
    outcomes = baseline["classification"]
    rates = outcomes["rates"]

    assert (outcomes["planned"], outcomes["observed"], outcomes["unobserved"]) == (24, 18, 6)
    assert rates["accuracy_all_planned"]["denominator"] == 24
    assert rates["accuracy_observed"]["denominator"] == 18
    assert (rates["approval_recall"]["numerator"], rates["approval_recall"]["denominator"]) == (
        6,
        8,
    )
    assert (
        rates["wrong_approval_rate_negative"]["numerator"],
        rates["wrong_approval_rate_negative"]["denominator"],
    ) == (12, 16)
    assert (
        rates["explicit_hold_rate"]["numerator"],
        rates["explicit_hold_rate"]["denominator"],
    ) == (
        0,
        24,
    )
    assert baseline["case_complete"]["numerator"] == 12
    assert baseline["routing"]["gold_fit_routing_unobserved"] == 2

    calls = baseline["calls"]
    assert (calls["stage_attempts"], calls["generator_entries"], calls["error_calls"]) == (
        29,
        28,
        4,
    )
    assert (result["stage_attempts"], result["generator_entries"]) == (117, 116)
    fit = calls["by_stage"]["fit"]
    certainty = calls["by_stage"]["certainty"]
    assert (fit["stage_attempts"], fit["generator_entries"], fit["error_calls"]) == (16, 15, 3)
    assert (
        certainty["stage_attempts"],
        certainty["generator_entries"],
        certainty["error_calls"],
    ) == (
        13,
        13,
        1,
    )

    rows = _load_rows(blocks / "block-0" / "raw.jsonl")
    by_case = {row["case_id"]: row for row in rows if row["arm"] == "baseline"}
    for case_id in ("RC01", "RC02", "RC03"):
        assert [call["stage"] for call in by_case[case_id]["calls"]] == ["fit"]
        assert all(value is None for value in by_case[case_id]["decisions"].values())
    assert [call["stage"] for call in by_case["RC04"]["calls"]] == ["fit", "certainty"]
    assert all(value is None for value in by_case["RC04"]["decisions"].values())
    assert by_case["RC01"]["calls"][0]["validator_status"] == "provider_error"
    assert by_case["RC01"]["calls"][0]["generator_entries"] == 0
    for case_id, stage_index in (("RC02", 0), ("RC03", 0), ("RC04", 1)):
        call = by_case[case_id]["calls"][stage_index]
        assert call["validator_status"] != "valid"
        assert call["generator_entries"] == 1


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda rows: rows.reverse(), "schedule mismatch"),
        (lambda rows: rows[0]["calls"][0].update(raw="{}"), "validator mismatch"),
        (lambda rows: rows[0]["decisions"].update(date="H"), "differs from replay"),
        (lambda rows: rows[0]["calls"].append(rows[0]["calls"][-1]), "Extra unscheduled"),
        (lambda rows: rows[0]["calls"][0].pop("generation_seconds"), "missing measured time"),
    ],
)
def test_relinked_raw_drift_is_still_rejected(blocks, mutate, match):
    path = blocks / "block-0" / "raw.jsonl"
    rows = _load_rows(path)
    mutate(rows)
    _write_rows(path, rows)
    _relink(path)
    with pytest.raises(ValueError, match=match):
        replay.aggregate(blocks)


def test_manifest_rejects_relinked_prompt_hash_drift(blocks):
    path = blocks / "block-1" / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["role_commitment_fields.py_sha256"] = "b" * 64
    _write_json(path, manifest)
    _relink(path)
    with pytest.raises(ValueError, match="role_commitment_fields.py_sha256"):
        replay.aggregate(blocks)


def test_schedule_is_checked_independently_of_runner(blocks):
    first = replay.aggregate(blocks)["request_schedule"][:8]
    assert first == [
        ["baseline", "RC01"],
        ["role_only", "RC01"],
        ["certainty_only", "RC01"],
        ["both", "RC01"],
        ["role_only", "RC02"],
        ["certainty_only", "RC02"],
        ["both", "RC02"],
        ["baseline", "RC02"],
    ]
