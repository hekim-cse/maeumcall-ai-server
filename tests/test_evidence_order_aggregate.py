"""Mocked ON16 journals exercise the same replay used for local inference."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from experiments.release_schema_constraint import evidence_order_aggregate as replay
from experiments.release_schema_constraint import evidence_order_runner as runner
from experiments.release_schema_constraint.evidence_order_fields import NO_EVIDENCE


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
        stage = record["stage"]
        _, explicit_none = runner.ARM_OPTIONS[arm]
        gold_key = "role_unit" if stage == "fit" else "commitment_unit"
        by_field = {proposal["field"]: proposal for proposal in case["proposals"]}
        return json.dumps(
            {
                field: str(by_field[field][gold_key])
                if by_field[field][gold_key]
                else NO_EVIDENCE
                if explicit_none
                else None
                for field in record["fields"]
            }
        )

    return complete


def _manifest(protocol_bytes, source_hashes, checkout, block, schedule):
    protocol = json.loads(protocol_bytes)
    return {
        "protocol_sha256": hashlib.sha256(protocol_bytes).hexdigest(),
        "reviewed_dataset_sha256": protocol["reviewed_dataset_sha256"],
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
        "request_schedule": schedule,
        "checkout": checkout,
        "source_provenance_version": 2,
        "source_worktree_clean": True,
        "local_verified_snapshot": True,
        "model_snapshot_path": "/private/mock/on16-snapshot",
        "platform": "mock",
        **source_hashes,
    }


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
        manifest = _manifest(
            protocol_bytes,
            source_hashes,
            "a" * 40,
            block,
            [[arm, case["id"]] for arm, case in schedule],
        )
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


def test_replay_scores_evidence_and_position_with_frozen_denominators(blocks):
    result = replay.aggregate(blocks)
    assert result["requests"] == 64
    assert result["external_api_calls"] == 0
    for arm in runner.ARMS:
        stats = result["arms"][arm]
        assert stats["classification"]["correct_approvals"] == 8
        assert stats["classification"]["wrong_approvals"] == 0
        assert stats["classification"]["holds"] == 8
        assert stats["evidence"]["role"]["all"]["correct"] == 24
        assert stats["evidence"]["role"]["null_role"]["correct"] == 8
        assert stats["evidence"]["commitment"]["all_gold_fit"]["correct"] == 16
        assert stats["evidence"]["commitment"]["null_commitment"]["correct"] == 8
        assert stats["selection"]["fit"]["numeric_choices"] == 16
        assert stats["selection"]["fit"]["null_all_opportunities"] == replay._rate(8, 24)
        assert stats["selection"]["certainty"]["null_all_opportunities"] == replay._rate(8, 16)
        assert stats["gate_request_latency"]["count"] == 16
        assert stats["gate_request_latency"]["p95_seconds"] == 1.6
        assert stats["splits"]["single"]["gate_request_latency"]["count"] == 12
        assert stats["splits"]["mixed"]["gate_request_latency"]["count"] == 4
    forward = result["arms"]["forward_null"]["selection"]["fit"]
    reverse = result["arms"]["reverse_null"]["selection"]["fit"]
    assert forward["id1_among_numeric"] == reverse["id1_among_numeric"]
    assert forward["id1_among_numeric"] == forward["first_among_numeric"]
    assert forward["first_among_numeric"] != reverse["first_among_numeric"]
    assert result["paired_stage_comparisons"]["order_with_null"]["fit"]["same_numeric_id"] == 16
    assert (
        result["paired_stage_comparisons"]["order_with_null"]["fit"]["changed_id_following_first"]
        == 0
    )
    assert (
        result["paired_stage_comparisons"]["absence_with_forward"]["certainty"]["matched_observed"]
        == 16
    )


def test_replay_rejects_mismatched_evidence_even_after_relink(blocks):
    journal = blocks / "block-0" / "raw.jsonl"
    rows = _load_rows(journal)
    call = rows[0]["calls"][0]
    key = call["fields"][0]
    call["evidence"][key] = "3" if call["evidence"][key] != "3" else "2"
    _write_rows(journal, rows)
    _relink(journal)
    with pytest.raises(ValueError, match="differs from replay"):
        replay.aggregate(blocks)


def test_replay_rejects_wrong_absence_encoding_even_if_relinked(blocks):
    journal = blocks / "block-0" / "raw.jsonl"
    rows = _load_rows(journal)
    row = next(
        row
        for row in rows
        if row["arm"] == "forward_explicit" and None in row["calls"][0]["evidence"].values()
    )
    call = row["calls"][0]
    call["raw"] = call["raw"].replace(json.dumps(NO_EVIDENCE), "null")
    _write_rows(journal, rows)
    _relink(journal)
    with pytest.raises(ValueError, match="validator mismatch"):
        replay.aggregate(blocks)


@pytest.mark.parametrize(
    "blocks", [{("forward_null", "ON01", "fit"): "provider_error"}], indirect=True
)
def test_replay_counts_provider_failure_without_inventing_null_evidence(blocks):
    stats = replay.aggregate(blocks)["arms"]["forward_null"]
    assert stats["selection"]["fit"]["unobserved"] == 1
    assert stats["selection"]["fit"]["null_all_opportunities"] == replay._rate(8, 24)
    assert stats["evidence"]["role"]["all"]["planned"] == 24
    assert stats["evidence"]["role"]["all"]["unobserved"] == 1
    assert stats["evidence"]["commitment"]["all_gold_fit"]["unobserved"] == 1
    assert stats["calls"]["stage_attempts"] == stats["calls"]["generator_entries"] + 1


def test_paired_positions_distinguish_stable_id_and_following_first():
    def row(arm, case_id, role, commitment):
        calls = [{"stage": "fit", "fields": ["time"], "evidence": {"time": role}}]
        if role is not None:
            calls.append(
                {"stage": "certainty", "fields": ["time"], "evidence": {"time": commitment}}
            )
        return {
            "arm": arm,
            "case_id": case_id,
            "units": [{"id": 1}, {"id": 2}, {"id": 3}],
            "calls": calls,
        }

    rows = [
        row("forward_null", "ON01", "1", "1"),
        row("reverse_null", "ON01", "3", "1"),
        row("forward_null", "ON02", "1", "2"),
        row("reverse_null", "ON02", "1", "3"),
        row("forward_null", "ON03", None, None),
        row("reverse_null", "ON03", "3", None),
    ]
    order = replay._paired_stages(rows)["order_with_null"]
    assert order["fit"]["matched_observed"] == 3
    assert order["fit"]["same_numeric_id"] == 1
    assert order["fit"]["changed_id_following_first"] == 1
    assert order["fit"]["none_to_number"] == 1
    assert order["certainty"]["matched_observed"] == 2
    assert order["certainty"]["only_after_opportunities"] == 1


@pytest.mark.parametrize(
    ("source_key", "error"),
    [
        ("evidence_order_fields.py_sha256", "Current ON16 parser/projection differs"),
        ("runner_source_sha256", "Current ON16 runner differs"),
    ],
)
def test_manifest_replays_real_git_and_rejects_missing_or_changed_sources(
    tmp_path, monkeypatch, source_key, error
):
    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=ON16 Test",
                "-c",
                "user.email=on16@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.autocrlf=false",
                *args,
            ],
            cwd=tmp_path,
        )

    git("init", "-q", "--object-format=sha1")
    sources = {}
    for key, relative_path in runner.SOURCE_FILES.items():
        content = (runner.ROOT / relative_path).read_bytes()
        destination = tmp_path / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        sources[key] = hashlib.sha256(content).hexdigest()
    git("add", ".")
    git("commit", "-qm", "Freeze ON16 sources")
    checkout = git("rev-parse", "HEAD").decode("ascii").strip()
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    protocol_bytes = runner.PROTOCOL.read_bytes()
    protocol = json.loads(protocol_bytes)
    schedule = replay._block_schedule(0)
    manifest = _manifest(protocol_bytes, sources, checkout, 0, schedule)

    def identity(candidate):
        return replay._manifest_identity(
            candidate, protocol, manifest["protocol_sha256"], 0, schedule
        )

    assert identity(manifest)[source_key] == sources[source_key]
    with pytest.raises(ValueError, match="Frozen ON16 source checkout or blob unavailable"):
        identity({**manifest, "checkout": "0" * 40})
    source = tmp_path / runner.SOURCE_FILES[source_key]
    source.write_bytes(source.read_bytes() + b"\n# source changed after freezing\n")
    with pytest.raises(ValueError, match=error):
        identity(manifest)
