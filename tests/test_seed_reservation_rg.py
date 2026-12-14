import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from scripts import seed_reservation_rg as seed

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "evals" / "release_dialogue"


@pytest.fixture
def sg_reviewed():
    return json.loads((EVAL_DIR / "reservation_semantic_gate_reviewed.v1.json").read_bytes())


def test_pending_sg_rejected_before_app_import(sg_reviewed):
    sg_reviewed["approval"]["status"] = "pending"
    with pytest.raises(ValueError, match="user adopted"):
        seed.build_requests(sg_reviewed)


def test_partial_sg_approval_and_blank_seed_rejected(sg_reviewed):
    altered = deepcopy(sg_reviewed)
    altered["cases"][0]["approval_status"] = "pending"
    with pytest.raises(ValueError, match="all cases must be user adopted"):
        seed.approved_seed_cases(altered)
    altered = deepcopy(sg_reviewed)
    altered["cases"][0]["seed_utterance"] = " "
    with pytest.raises(ValueError, match="nonblank"):
        seed.approved_seed_cases(altered)


def test_sg_seed_inputs_ignore_target_gold(sg_reviewed):
    original = seed.approved_seed_cases(sg_reviewed)
    for case in sg_reviewed["cases"]:
        case["expected"] = {"deliberately_invalid_target_gold": True}
        case["distractors"] = []
    assert seed.approved_seed_cases(sg_reviewed) == original


@pytest.mark.parametrize("stem", ["reservation_candidate_id", "reservation_semantic_gate"])
def test_regenerated_seed_bytes_match_reviewed_fixture(tmp_path, stem):
    reviewed = EVAL_DIR / f"{stem}_reviewed.v1.json"
    frozen = EVAL_DIR / f"{stem}_seed.v1.json"
    output = tmp_path / "seed.json"
    # Run in a fresh process so app/provider import order cannot be influenced
    # by another test. The CLI mocks all extraction and external calls.
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.seed_reservation_rg",
            "--dataset",
            str(reviewed),
            "--output",
            str(output),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=30,
    )
    assert output.read_bytes() == frozen.read_bytes()


@pytest.fixture
def frozen_seed_cases():
    reviewed = json.loads((EVAL_DIR / "reservation_candidate_id_reviewed.v1.json").read_bytes())
    manifest = json.loads((EVAL_DIR / "reservation_candidate_id_seed.v1.json").read_bytes())
    return {
        case["id"]: (case, row["seed"]["response"])
        for case, row in zip(reviewed["cases"], manifest["requests"], strict=True)
    }


@pytest.mark.parametrize(
    ("case_id", "confirmation"),
    [("RG01", None), ("RG05", False), ("RG09", None), ("RG13", False)],
)
def test_native_seed_confirmation_is_exact(frozen_seed_cases, case_id, confirmation):
    case, body = frozen_seed_cases[case_id]
    assert body["scenarioState"]["reservation_confirmed"] is confirmation
    seed.validate_seed_response(body, case["prior"], case_id, scenario=case["scenario"])
    for wrong in (True, 0, False if confirmation is None else None):
        altered = deepcopy(body)
        altered["scenarioState"]["reservation_confirmed"] = wrong
        with pytest.raises(ValueError, match="native seed reservation_confirmed mismatch"):
            seed.validate_seed_response(altered, case["prior"], case_id, scenario=case["scenario"])


def test_publish_seed_is_complete_exclusive_and_cleans_temporary_file(tmp_path, monkeypatch):
    output = tmp_path / "seed.json"
    encoded = b'{"test":true}\n'
    link = seed.os.link

    def inspect_temporary(temporary, destination):
        assert not output.exists()
        assert temporary.read_bytes() == encoded
        link(temporary, destination)

    with monkeypatch.context() as patch:
        patch.setattr(seed.os, "link", inspect_temporary)
        seed.publish_seed(output, encoded)
    assert output.read_bytes() == encoded
    with pytest.raises(FileExistsError):
        seed.publish_seed(output, b"different")
    assert output.read_bytes() == encoded
    assert list(tmp_path.iterdir()) == [output]


def test_publish_seed_fsync_failure_does_not_publish_partial_file(tmp_path, monkeypatch):
    output = tmp_path / "seed.json"

    def fail(_fd):
        raise OSError("simulated fsync failure")

    with monkeypatch.context() as patch:
        patch.setattr(seed.os, "fsync", fail)
        with pytest.raises(OSError, match="fsync failure"):
            seed.publish_seed(output, b"complete data")
    assert list(tmp_path.iterdir()) == []


def test_publish_seed_preserves_competing_writer(tmp_path, monkeypatch):
    output = tmp_path / "seed.json"
    link = seed.os.link

    def competing_writer(temporary, destination):
        destination.write_bytes(b"competing writer")
        link(temporary, destination)

    with monkeypatch.context() as patch:
        patch.setattr(seed.os, "link", competing_writer)
        with pytest.raises(FileExistsError):
            seed.publish_seed(output, b"complete data")
    assert output.read_bytes() == b"competing writer"
    assert list(tmp_path.iterdir()) == [output]


def test_pending_ft_cohort_rejected_before_seed_calls():
    # Clone existing shape only for a negative unit test; not an approved FT dataset.
    draft = json.loads((EVAL_DIR / "reservation_semantic_gate_reviewed.v1.json").read_bytes())
    draft["approval"]["status"] = "pending"
    for index, row in enumerate(draft["cases"], 1):
        row["id"] = f"FT{index:02d}"
        row["approval_status"] = "pending"
    with pytest.raises(ValueError, match="FT dataset and all cases must be user adopted"):
        seed.approved_seed_cases(draft)
