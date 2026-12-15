"""Mocked EV16 journals exercise the same replay used for local inference."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from experiments.release_schema_constraint import candidate_evidence_aggregate as replay
from experiments.release_schema_constraint import candidate_evidence_runner as runner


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
        if stage not in runner.EVIDENCE_STAGES[arm]:
            return json.dumps(dict.fromkeys(record["fields"], "1"))
        gold_key = "role_unit" if stage == "fit" else "commitment_unit"
        by_field = {proposal["field"]: proposal for proposal in case["proposals"]}
        return json.dumps(
            {
                field: str(by_field[field][gold_key]) if by_field[field][gold_key] else None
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
        "model_snapshot_path": "/private/mock/ev16-snapshot",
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


@pytest.fixture
def real_git_manifest(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=EV16 Test",
                "-c",
                "user.email=ev16@example.invalid",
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
    source_hashes = {}
    for key, relative_path in runner.SOURCE_FILES.items():
        content = (runner.ROOT / relative_path).read_bytes()
        target = tmp_path / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        source_hashes[key] = hashlib.sha256(content).hexdigest()
    git("add", ".")
    git("commit", "-qm", "Freeze EV16 sources")
    checkout = git("rev-parse", "HEAD").decode("ascii").strip()
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    protocol_bytes = runner.PROTOCOL.read_bytes()
    schedule = replay._block_schedule(0)
    manifest = _manifest(protocol_bytes, source_hashes, checkout, 0, schedule)
    return manifest, json.loads(protocol_bytes), schedule


def test_manifest_replays_committed_sources_through_real_git(real_git_manifest):
    manifest, protocol, schedule = real_git_manifest
    identity = replay._manifest_identity(
        manifest, protocol, manifest["protocol_sha256"], 0, schedule
    )
    assert identity["checkout"] == manifest["checkout"]
    assert (
        identity["candidate_evidence_fields.py_sha256"]
        == manifest["candidate_evidence_fields.py_sha256"]
    )


def test_manifest_rejects_missing_checkout_through_real_git(real_git_manifest):
    manifest, protocol, schedule = real_git_manifest
    manifest["checkout"] = "0" * 40
    with pytest.raises(ValueError, match="Frozen EV16 source checkout or blob unavailable"):
        replay._manifest_identity(manifest, protocol, manifest["protocol_sha256"], 0, schedule)


@pytest.mark.parametrize("parser_name", ["candidate_evidence_fields.py", "hierarchy_fields.py"])
def test_manifest_rejects_parser_drift_from_git_checkout(real_git_manifest, parser_name):
    manifest, protocol, schedule = real_git_manifest
    relative_path = next(p for p in runner.SOURCE_FILES.values() if Path(p).name == parser_name)
    parser = replay.ROOT / relative_path
    parser.write_bytes(parser.read_bytes() + b"\n# uncommitted parser edit\n")
    with pytest.raises(ValueError, match="Current EV16 parser/projection differs"):
        replay._manifest_identity(manifest, protocol, manifest["protocol_sha256"], 0, schedule)


def test_replay_preserves_proposal_and_evidence_denominators(blocks):
    result = replay.aggregate(blocks)
    assert result["requests"] == 64
    assert result["generator_entries"] == result["stage_attempts"] == 120
    baseline, role, certainty, both = result["arms"].values()
    assert [x["classification"]["wrong_approvals"] for x in (baseline, role, certainty, both)] == [
        16,
        8,
        0,
        0,
    ]
    assert [x["classification"]["holds"] for x in (baseline, role, certainty, both)] == [
        0,
        0,
        16,
        8,
    ]
    for arm in (baseline, role, certainty, both):
        assert arm["gate_request_latency"]["p50_seconds"] == pytest.approx(0.85)
        assert arm["gate_request_latency"]["p95_seconds"] == pytest.approx(1.6)
        for split, n_requests in (("single", 12), ("mixed", 4)):
            cell = arm["splits"][split]
            assert cell["classification"]["planned"] == 12
            assert (
                cell["classification"]["rates"]["wrong_approval_rate_negative"]["denominator"] == 8
            )
            assert cell["gate_request_latency"]["count"] == n_requests
    assert baseline["evidence"] == {"role": None, "commitment": None}
    assert role["evidence"]["commitment"] is None
    assert certainty["evidence"]["role"] is None
    assert both["evidence"]["role"]["all"]["accuracy_all_planned"] == replay._rate(24, 24)
    assert both["evidence"]["role"]["positive_span"]["accuracy_all_planned"] == replay._rate(16, 16)
    assert both["evidence"]["role"]["null_role"]["accuracy_all_planned"] == replay._rate(8, 8)
    assert both["evidence"]["commitment"]["all_gold_fit"]["accuracy_all_planned"] == replay._rate(
        16, 16
    )
    assert both["evidence"]["commitment"]["routed_gold_fit"][
        "accuracy_all_planned"
    ] == replay._rate(16, 16)
    assert both["evidence"]["commitment"]["positive_span"]["accuracy_all_planned"] == replay._rate(
        8, 8
    )
    assert both["evidence"]["commitment"]["null_commitment"][
        "accuracy_all_planned"
    ] == replay._rate(8, 8)
    assert certainty["evidence"]["commitment"]["misrouted_R"]["selected_null"] == 8
    for split in ("single", "mixed"):
        assert both["splits"][split]["evidence"]["role"]["all"]["correct"] == 12
        assert both["splits"][split]["evidence"]["commitment"]["all_gold_fit"]["correct"] == 8


@pytest.mark.parametrize(
    "blocks",
    [
        {
            ("both", "EV02", "fit"): "provider_error",
            ("both", "EV01", "fit"): '{"user_name":null}',
            ("both", "EV03", "certainty"): '{"user_name":"99"}',
        }
    ],
    indirect=True,
)
def test_missing_routing_and_invalid_selection_differ_from_valid_null(blocks):
    result = replay.aggregate(blocks)
    both = result["arms"]["both"]
    role = both["evidence"]["role"]
    assert (role["all"]["planned"], role["all"]["observed"], role["all"]["correct"]) == (24, 23, 22)
    cert = both["evidence"]["commitment"]
    assert (cert["all_gold_fit"]["planned"], cert["all_gold_fit"]["observed"]) == (16, 14)
    assert cert["routed_gold_fit"]["planned"] == 15
    assert cert["positive_span"]["unobserved"] == cert["null_commitment"]["unobserved"] == 1
    assert both["calls"]["error_calls"] == 2
    assert both["calls"]["stage_attempts"] - both["calls"]["generator_entries"] == 1


@pytest.mark.parametrize(
    "blocks",
    [
        {
            ("both", "EV01", "fit"): '{"user_name":"2"}',
            ("both", "EV01", "certainty"): '{"user_name":"1"}',
            ("both", "EV02", "fit"): '{"user_name":"1"}',
        }
    ],
    indirect=True,
)
def test_valid_ids_can_be_wrong_even_when_final_approval_is_correct(blocks):
    both = replay.aggregate(blocks)["arms"]["both"]
    assert both["calls"]["error_calls"] == 0
    assert both["classification"]["correct_approvals"] == 8
    assert both["evidence"]["role"]["positive_span"]["correct"] == 15
    assert both["evidence"]["role"]["null_role"]["correct"] == 7
    assert both["evidence"]["commitment"]["positive_span"]["correct"] == 7
    assert both["evidence"]["commitment"]["misrouted_R"]["selected_null"] == 1


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda rows: rows.reverse(), "schedule mismatch"),
        (lambda rows: rows[1]["calls"][0].update(evidence={"user_name": "2"}), "evidence differs"),
        (lambda rows: rows[1]["calls"][0].update(generation_seconds=10), "exceeds raw stage"),
        (lambda rows: rows[1]["units"][0].update(start=2), "fixed input: units"),
        (lambda rows: rows[0]["calls"][0].update(evidence={}), "Binary stage"),
    ],
)
def test_relinked_evidence_or_schedule_drift_is_rejected(blocks, mutate, match):
    path = blocks / "block-0" / "raw.jsonl"
    rows = _load_rows(path)
    mutate(rows)
    _write_rows(path, rows)
    _relink(path)
    with pytest.raises(ValueError, match=match):
        replay.aggregate(blocks)
