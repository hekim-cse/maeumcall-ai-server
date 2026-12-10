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


def test_cleanup_failure_after_publish_is_reported_without_failing(tmp_path, monkeypatch, caplog):
    path = tmp_path / "result.json"
    original_unlink = artifact_io.Path.unlink

    def fail_staging_unlink(target, *args, **kwargs):
        if target.suffix == ".tmp":
            raise PermissionError("simulated cleanup failure")
        return original_unlink(target, *args, **kwargs)

    monkeypatch.setattr(artifact_io.Path, "unlink", fail_staging_unlink)
    artifact_io.publish_bytes(path, b"complete")
    assert path.read_bytes() == b"complete"
    assert "published=True" in caplog.text
    assert len(list(tmp_path.glob("*.tmp"))) == 1
    with pytest.raises(FileExistsError):
        artifact_io.publish_bytes(path, b"new")
    assert path.read_bytes() == b"complete"
    monkeypatch.setattr(artifact_io.Path, "unlink", original_unlink)
    for staged in tmp_path.glob("*.tmp"):
        staged.unlink()


def test_cleanup_failure_does_not_mask_original_write_failure(tmp_path, monkeypatch, caplog):
    path = tmp_path / "result.json"
    original_unlink = artifact_io.Path.unlink

    def fail_sync(_fd):
        raise OSError("original write error")

    def fail_unlink(_path):
        raise PermissionError("cleanup error")

    monkeypatch.setattr(artifact_io.os, "fsync", fail_sync)
    monkeypatch.setattr(artifact_io.Path, "unlink", fail_unlink)
    with pytest.raises(OSError, match="original write error"):
        artifact_io.publish_bytes(path, b"partial")
    assert not path.exists()
    assert "published=False" in caplog.text
    monkeypatch.setattr(artifact_io.Path, "unlink", original_unlink)
    for staged in tmp_path.glob("*.tmp"):
        staged.unlink()
