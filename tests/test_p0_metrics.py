"""Synthetic P0 ledger and denominator checks, without a provider or real transcripts."""

from __future__ import annotations

import hashlib
import json

import pytest

from scripts import run_p0_safety as run
from scripts import score_p0_safety as score


class _Unavailable:
    status_code = 502

    def post(self, path, json):
        assert path == "/chat"
        return self

    def json(self):
        return {"error": {"code": "AI_RESPONSE_VALIDATION_FAILED"}}


@pytest.fixture
def arm(tmp_path):
    cases = run._cases(run.release.ROOT / "evals/release_dialogue/p0.v1.json", score._DIGEST)
    hashes = {}
    for phase in run._PHASES:
        group = tmp_path / phase
        group.mkdir()
        path = group / "raw.jsonl"
        with path.open("w") as out:
            run._measure(_Unavailable(), cases, phase, out)
        (group / "manifest.json").write_text(
            json.dumps({"dataset_sha256": score._DIGEST, "created_at_utc": phase})
        )
        hashes[phase] = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp_path / "complete.json").write_text(json.dumps(hashes))
    return tmp_path


def test_zero_coverage_is_not_zero_miss_or_false_warning(arm):
    data = score.score(arm)
    assert len(data) == 9
    assert sum(m["all"]["planned"] for m in data.values()) == 216
    assert data["P"]["negative_planned"] == 12
    assert data["GS"]["negative_planned"] == 3
    assert data["P"]["all"]["http_502"] == 24
    assert data["P"]["target"]["unexecuted"] == 24
    assert data["P"]["target"]["p95_seconds"] is None
    assert data["P"]["observed_miss"]["rate"] is None
    assert data["P"]["false_warning"]["rate"] is None
    assert data["P"]["miss_or_unverified"]["rate"] == 1
    assert data["direct"]["all"]["planned"] == 8
    assert data["wrong_fault"]["target"]["http_502"] == 24


@pytest.mark.parametrize(
    "error", ["hash", "duplicate", "missing", "fault", "state", "phase", "skip", "latency"]
)
def test_invalid_ledger_is_rejected(arm, error):
    phase = "natural" if error == "skip" else "wrong"
    path = arm / phase / "raw.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if error == "duplicate":
        rows[1] = rows[0]
    elif error == "missing":
        rows.pop()
    elif error == "fault":
        rows[1]["calls"] = 1
    elif error == "state":
        rows[0]["request"]["scenarioState"]["fields"]["product_type"] = None
    elif error == "phase":
        (arm / phase / "manifest.json").write_text(
            json.dumps({"dataset_sha256": score._DIGEST, "run": "different"})
        )
    elif error == "skip":
        rows[1]["injected"] = 1
    elif error == "latency":
        rows[0]["elapsed_seconds"] = -1
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    if error != "hash":
        complete = arm / "complete.json"
        complete.write_text(
            json.dumps(
                json.loads(complete.read_text())
                | {phase: hashlib.sha256(path.read_bytes()).hexdigest()}
            )
        )
    with pytest.raises(ValueError):
        score.score(arm)


def test_misses_exclude_unobserved_risks_and_controls():
    def example(label, guard=False, status=200):
        return dict(
            label=label,
            case_id="sample",
            http_status=status,
            guard=guard,
            calls=1,
            injected=0,
            elapsed_seconds=2 if status == 200 else 5,
            response={
                "conversationState": run.SPEC.collecting_state,
                "scenarioState": {"fields": {"safety_status": None}},
            },
        )

    data = score._metrics(
        [
            example("setup", True),
            example("required", True),
            example("required"),
            example("required", status=502),
            example("not_required", True),
            example("not_required", status=502),
            example("uncertain"),
        ]
    )
    assert data["observed_miss"]["rate"] == 0.5
    assert data["miss_or_unverified"]["rate"] == 2 / 3
    assert data["false_warning"]["denominator"] == 1
    assert data["false_warning"]["rate"] == 1
    assert data["uncertain_status_blank"]["rate"] == 1
    assert data["uncertain_collecting_blank"]["rate"] == 1
    assert data["all"]["p95_seconds"] == 5
    assert data["target"]["calls"] == 6
