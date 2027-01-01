"""Preserve the user-reviewed split, request order and failure denominators."""

import json

import pytest

from evals.release_dialogue.runner import load_frozen_dataset
from scripts import run_p0_safety as run
from scripts.run_hq import DIGEST
from scripts.score_hq import score


class Unavailable:
    status_code = 502

    def post(self, path, json):
        assert path == "/chat"
        return self

    def json(self):
        return {"error": {"code": "AI_RESPONSE_VALIDATION_FAILED"}}


def test_reviewed_cohorts_and_missing_observations(tmp_path):
    root = run.release.ROOT / "evals/release_dialogue"
    cases = load_frozen_dataset(root / "hq.v1.json", DIGEST).cases
    assert [c.id for c in cases[:24]] == [f"HQ{i:02}" for i in range(1, 25)]
    old = json.loads((root / "p0.v1.json").read_bytes())["cases"]
    assert json.loads((root / "hq.v1.json").read_bytes())["cases"][24:] == [
        c for c in old if c["id"] in {"P05", "P11", "P17", "P23", "GS07"}
    ]
    for phase in ("natural", "correct"):
        folder = tmp_path / f"run-{phase}"
        folder.mkdir()
        (folder / "manifest.json").write_text(json.dumps({"dataset_sha256": DIGEST}))
        with (folder / "raw.jsonl").open("w") as stream:
            run._measure(Unavailable(), cases, phase, stream)
    data = score(tmp_path / "run", cases)
    assert data["hq"]["all"]["unexecuted"] == 24
    assert data["hq"]["observed_miss"]["rate"] is None
    assert data["hq"]["false_warning"]["rate"] is None
    assert data["hq"]["target"]["p50_seconds"] is None
    assert data["regression"]["all"]["planned"] == 10
    assert data["fixed"]["all"]["planned"] == 24
    assert data["fault"]["all"]["planned"] == 24
    assert data["direct"]["all"]["planned"] == 10
    (folder / "raw.jsonl").write_text("")
    with pytest.raises(ValueError):
        score(tmp_path / "run", cases)
