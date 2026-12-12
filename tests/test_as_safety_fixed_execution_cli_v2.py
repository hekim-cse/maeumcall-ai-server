"""Synthetic completion-aware CLI publication tests; no model/runtime calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import as_safety_fixed_execution_cli_v2 as cli

COMPLETE = {
    "complete": True,
    "attempted_calls": 2,
    "summary": {"population": 2},
    "rows": [{"status": "ok"}, {"status": "invalid_json"}],
}
PARTIAL = {
    "complete": False,
    "attempted_calls": 1,
    "summary": None,
    "rows": [{"status": "transport:timeout"}],
}


@pytest.fixture
def boundary(tmp_path):
    calls = []
    private = tmp_path / "private"
    public = tmp_path / "result.json"

    def publish(
        mode="run", result=COMPLETE, *, private_dir=private, result_path=public, action=None
    ):
        def callback(selected):
            assert selected == Path(private_dir).resolve()
            calls.append(mode)
            if action is not None:
                action()
            return result

        def unexpected(_):
            pytest.fail("unselected callback invoked")

        return cli.publish_fixed_execution(
            mode=mode,
            private_dir=private_dir,
            result_path=result_path,
            run=callback if mode == "run" else unexpected,
            replay=callback if mode == "replay" else unexpected,
        )

    return private, public, calls, publish


@pytest.mark.parametrize("mode", ["run", "replay"])
def test_complete_result_including_parse_failure_exits_normally(boundary, capsys, mode):
    _, public, calls, publish = boundary
    assert publish(mode) == COMPLETE
    assert json.loads(public.read_bytes()) == COMPLETE
    assert public.read_bytes() == cli.base.bytes_json(COMPLETE)
    assert calls == [mode]
    assert capsys.readouterr().out == "complete=True attempted=2\n"


def test_incomplete_live_publishes_partial_before_nonzero_exit(boundary, capsys):
    _, public, calls, publish = boundary
    with pytest.raises(SystemExit) as error:
        publish("run", PARTIAL)
    assert error.value.code == 1
    assert public.read_bytes() == cli.base.bytes_json(PARTIAL)
    assert calls == ["run"]
    assert capsys.readouterr().out == "complete=False attempted=1\n"


def test_incomplete_offline_replay_publishes_partial_without_nonzero_exit(boundary, capsys):
    _, public, calls, publish = boundary
    assert publish("replay", PARTIAL) == PARTIAL
    assert public.read_bytes() == cli.base.bytes_json(PARTIAL)
    assert calls == ["replay"]
    assert capsys.readouterr().out == "complete=False attempted=1\n"


@pytest.mark.parametrize("mode", ["run", "replay"])
@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"complete": False, "attempted_calls": 1},
        COMPLETE | {"complete": 1},
        PARTIAL | {"complete": 0},
        PARTIAL | {"complete": "false"},
        PARTIAL | {"summary": {}},
        PARTIAL | {"summary": {"scored": 1}},
        COMPLETE | {"summary": None},
        COMPLETE | {"attempted_calls": True},
        PARTIAL | {"attempted_calls": -1},
        PARTIAL | {"attempted_calls": 1.0},
        COMPLETE | {"summary": []},
    ],
)
def test_malformed_result_is_not_published(boundary, mode, bad):
    _, public, calls, publish = boundary
    with pytest.raises(ValueError):
        publish(mode, bad)
    assert not public.exists()
    assert calls == [mode]


@pytest.mark.parametrize("mode", ["run", "replay"])
@pytest.mark.parametrize(
    "path_case", ["existing", "private_tree", "target_symlink", "missing_parent", "private_symlink"]
)
def test_initial_guard_runs_before_selected_callback(boundary, mode, path_case):
    private, public, calls, publish = boundary
    old = b"already-published"
    private_dir, result_path = private, public
    if path_case == "existing":
        public.write_bytes(old)
    elif path_case == "private_tree":
        private.mkdir()
        result_path = private / "nested.json"
    elif path_case == "target_symlink":
        public.symlink_to(public.parent / "missing-target.json")
    elif path_case == "missing_parent":
        result_path = public.parent / "missing" / "result.json"
    elif path_case == "private_symlink":
        private.symlink_to(public.parent / "missing-private")
    with pytest.raises((ValueError, FileExistsError)):
        publish(mode, private_dir=private_dir, result_path=result_path)
    assert not calls
    if path_case == "existing":
        assert public.read_bytes() == old
    elif path_case == "target_symlink":
        assert public.is_symlink()
    else:
        assert not result_path.exists()


def test_final_guard_preserves_competing_writer(boundary):
    _, public, calls, publish = boundary
    with pytest.raises(FileExistsError):
        publish(action=lambda: public.write_bytes(b"competing result"))
    assert calls == ["run"]
    assert public.read_bytes() == b"competing result"


def test_final_guard_uses_original_output_alias(boundary):
    _, public, calls, publish = boundary
    root = public.parent
    outside_a, outside_b = root / "outside-a", root / "outside-b"
    outside_a.mkdir()
    outside_b.mkdir()
    alias = root / "alias"
    alias.symlink_to(outside_a, target_is_directory=True)

    def redirect():
        alias.unlink()
        alias.symlink_to(outside_b, target_is_directory=True)

    with pytest.raises(ValueError, match="path identity changed"):
        publish(result_path=alias / public.name, action=redirect)
    assert calls == ["run"]
    assert not (outside_a / public.name).exists()
    assert not (outside_b / public.name).exists()


def test_final_guard_rejects_output_redirected_inside_evidence(boundary):
    private, public, calls, publish = boundary
    outside = public.parent / "outside"
    outside.mkdir()
    private.mkdir()
    alias = public.parent / "alias"
    alias.symlink_to(outside, target_is_directory=True)

    def redirect():
        alias.unlink()
        alias.symlink_to(private, target_is_directory=True)

    with pytest.raises(ValueError, match="outside private evidence"):
        publish(result_path=alias / public.name, action=redirect)
    assert calls == ["run"]
    assert not (outside / public.name).exists()
    assert not (private / public.name).exists()


def test_final_guard_rejects_private_direct_symlink(boundary):
    private, public, calls, publish = boundary
    with pytest.raises(ValueError, match="cannot be a symlink"):
        publish(action=lambda: private.symlink_to(public.parent / "elsewhere"))
    assert calls == ["run"]
    assert not public.exists()


def test_publication_remains_exclusive_after_second_guard(boundary, monkeypatch):
    _, public, calls, publish = boundary
    original_publish = cli.publish_bytes

    def competing_publish(path, data):
        path.write_bytes(b"race winner")
        original_publish(path, data)

    monkeypatch.setattr(cli, "publish_bytes", competing_publish)
    with pytest.raises(FileExistsError):
        publish("run", PARTIAL)
    assert calls == ["run"]
    assert public.read_bytes() == b"race winner"


def test_callbacks_and_serialization_fail_closed(boundary):
    _, public, calls, publish = boundary

    def fail():
        raise RuntimeError("runtime not attested")

    with pytest.raises(RuntimeError, match="runtime not attested"):
        publish(action=fail)
    assert not public.exists()
    with pytest.raises(ValueError):
        publish(result=COMPLETE | {"summary": {"nonfinite": float("nan")}})
    assert not public.exists()
    assert calls == ["run", "run"]


def test_invalid_mode_or_missing_selected_callback_never_publishes(boundary):
    private, public, calls, publish = boundary
    with pytest.raises(ValueError, match="mode"):
        publish("execute")
    assert not public.exists() and not calls
    with pytest.raises(ValueError, match="callback"):
        cli.publish_fixed_execution(
            mode="run", private_dir=private, result_path=public, run=None, replay=None
        )
    assert not public.exists()
