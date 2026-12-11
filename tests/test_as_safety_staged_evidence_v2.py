import hashlib
import json
from pathlib import Path

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import (
    guard_result_path,
    private_bytes,
    private_write,
)


@pytest.fixture()
def directory(tmp_path):
    path = tmp_path / "private"
    path.mkdir(mode=0o700)
    return path


def test_lone_surrogates_and_normal_pair_roundtrip_as_valid_utf8(directory):
    # The outer HTTP-envelope JSON decoder can produce an isolated surrogate;
    # a well-formed pair decodes to a single supplementary Unicode scalar.
    raw = json.loads(r'"\ud800연기\udfff \ud83d\ude00"')
    assert raw == "\ud800연기\udfff 😀"
    value = {"raw": raw, "nested": {"token": "일반적인 한글"}}
    digest = private_write(directory, "001.json", value)
    path = directory / "001.json"
    content = path.read_bytes()
    assert not path.stat().st_mode & 0o077
    assert path.stat().st_mode & 0o777 == 0o600
    assert content == private_bytes(value)
    assert content.isascii()
    assert json.loads(content.decode("utf-8")) == value
    assert hashlib.sha256(content).hexdigest() == digest


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan"), object()])
def test_serialization_failure_creates_no_partial_evidence(directory, value):
    with pytest.raises((TypeError, ValueError)):
        private_write(directory, "001.json", {"raw": value})
    assert list(directory.iterdir()) == []


def test_exclusive_evidence_and_failure_does_not_overwrite(directory):
    private_write(directory, "001.json", {"raw": "first"})
    original = (directory / "001.json").read_bytes()
    with pytest.raises(FileExistsError):
        private_write(directory, "001.json", {"raw": "second"})
    assert (directory / "001.json").read_bytes() == original
    assert list(directory.iterdir()) == [directory / "001.json"]


def test_link_failure_leaves_no_partial_evidence(directory, monkeypatch):
    def fail(*args):
        raise OSError("simulated publish failure")

    monkeypatch.setattr("experiments.as_safety_v2.staged_evidence_v2.os.link", fail)
    with pytest.raises(OSError, match="simulated"):
        private_write(directory, "001.json", {"raw": "first"})
    assert list(directory.iterdir()) == []


@pytest.mark.parametrize("name", ["", ".", "..", "../other", "/absolute", "nested/row"])
def test_evidence_writer_rejects_nonleaf_names(directory, name):
    with pytest.raises(ValueError, match="filename"):
        private_write(directory, name, {"raw": "row"})
    assert list(directory.iterdir()) == []


def test_result_path_guard_checks_nested_and_equal_uncreated_paths(tmp_path):
    directory = tmp_path / "new_private"
    result = tmp_path / "public.json"
    assert guard_result_path(directory, result) == result.resolve()
    for path in (directory, directory / "result.json", directory / "child" / "result.json"):
        with pytest.raises(ValueError, match="outside"):
            guard_result_path(directory, path)
    assert not directory.exists()
    assert guard_result_path(
        directory, tmp_path / "new_private_backup" / "result.json"
    ).is_absolute()


def test_result_path_guard_follows_symlink_components(directory, tmp_path):
    alias = tmp_path / "alias"
    alias.symlink_to(directory, target_is_directory=True)
    file_alias = tmp_path / "file_alias"
    file_alias.symlink_to(directory / "001.json")
    for path in (alias / "nested" / "result.json", file_alias):
        with pytest.raises(ValueError, match="outside"):
            guard_result_path(directory, path)
    assert (
        guard_result_path(alias, Path(tmp_path / "public.json"))
        == (tmp_path / "public.json").resolve()
    )
