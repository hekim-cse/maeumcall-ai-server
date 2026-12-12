"""Completion-aware publication boundary for future fixed-evidence CLIs.

A new runner must pin this module and its dependencies, verify its own
committed protocol/fixture, then call ``publish_fixed_execution`` as its
run/replay command's final action. The callbacks must use the supplied private
path and return the verified session result (e.g. execute followed by replay).
This helper does not make model calls independently, check a protocol, change
past result/protocol bytes, or turn an incomplete session into a scored one.

An incomplete live run publishes the unscored partial result for diagnosis and
then exits nonzero. Offline replay can publish the same partial result without
an unsuccessful execution exit status. Path checks are repeated before
publication; they are not an atomic guarantee against concurrent path renames.
"""

from __future__ import annotations

from pathlib import Path

from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts.as_safety_training_artifact_io import publish_bytes


def _guard_paths(private_dir, result_path):
    private = Path(private_dir)
    if private.is_symlink():
        raise ValueError("private evidence directory cannot be a symlink")
    root = private.resolve()
    if root.is_relative_to(base.ROOT.resolve()):
        raise ValueError("private evidence directory must be outside repository")
    output = policy.guard_live_result_path(root, result_path)
    # Resolve handles symlink ancestors; samefile also handles filesystem case
    # aliases on volumes that compare path segments case-insensitively.
    if root.exists() and any(
        parent.exists() and parent.samefile(root) for parent in output.parents
    ):
        raise ValueError("public result must be outside private evidence directory")
    return root, output


def _validate_result(result):
    if (
        type(result) is not dict
        or type(result.get("complete")) is not bool
        or type(result.get("attempted_calls")) is not int
        or result["attempted_calls"] < 0
        or "summary" not in result
    ):
        raise ValueError("fixed execution result metadata differs")
    if result["complete"]:
        if type(result["summary"]) is not dict:
            raise ValueError("complete execution requires a summary object")
    elif result["summary"] is not None:
        raise ValueError("incomplete execution cannot supply a score summary")


def publish_fixed_execution(*, mode, private_dir, result_path, run, replay):
    """Select one verified callback and exclusively publish its result.

    ``run(private_path)`` and ``replay(private_path)`` are supplied by the
    protocol's runner. The initial result path check must happen before either
    callback and the final check uses the same original path arguments after
    serialization. ``complete`` is the callback's verified session boolean;
    it does not mean that every individual model output parsed successfully.

    An incomplete live result, with ``summary=None``, is published unchanged
    before ``SystemExit(1)``. A valid complete result or partial offline replay
    returns normally. Callback, guard, serialization and publication errors
    propagate: no successful exit code is synthesized for those failures.
    """
    if type(mode) is not str or mode not in ("run", "replay"):
        raise ValueError("fixed execution mode differs")
    callback = run if mode == "run" else replay
    if not callable(callback):
        raise ValueError("fixed execution callback is required")

    private, output = _guard_paths(private_dir, result_path)
    result = callback(private)
    _validate_result(result)
    data = base.bytes_json(result)
    if _guard_paths(private_dir, result_path) != (private, output):
        raise ValueError("fixed execution path identity changed")
    publish_bytes(output, data)
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")
    if mode == "run" and not result["complete"]:
        raise SystemExit(1)
    return result
