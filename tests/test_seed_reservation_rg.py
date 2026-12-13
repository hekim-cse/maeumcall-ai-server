import json
from copy import deepcopy
from pathlib import Path

import pytest

from scripts import seed_reservation_rg as seed

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "evals" / "release_dialogue"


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
