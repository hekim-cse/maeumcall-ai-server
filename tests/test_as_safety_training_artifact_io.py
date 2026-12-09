import pytest

from scripts import as_safety_training_artifact_io as artifact_io


def test_failed_stage_can_retry_without_partial_destination(tmp_path, monkeypatch):
    path = tmp_path / "ledger.json"
    original_fsync = artifact_io.os.fsync

    def fail(_fd):
        raise OSError("simulated staging failure")

    monkeypatch.setattr(artifact_io.os, "fsync", fail)
    with pytest.raises(OSError, match="staging failure"):
        artifact_io.publish_bytes(path, b"data")
    assert list(tmp_path.iterdir()) == []

    monkeypatch.setattr(artifact_io.os, "fsync", original_fsync)
    artifact_io.publish_bytes(path, b"data")
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == b"data"
    with pytest.raises(FileExistsError):
        artifact_io.publish_bytes(path, b"replacement")
    assert path.read_bytes() == b"data"


def test_concurrent_publish_never_overwrites_existing_target(tmp_path, monkeypatch):
    path = tmp_path / "result.json"
    actual_link = artifact_io.os.link

    def racing_link(src, dst):
        path.write_bytes(b"concurrent result")
        actual_link(src, dst)

    monkeypatch.setattr(artifact_io.os, "link", racing_link)
    with pytest.raises(FileExistsError):
        artifact_io.publish_bytes(path, b"new result")
    assert path.read_bytes() == b"concurrent result"
    assert list(tmp_path.iterdir()) == [path]
