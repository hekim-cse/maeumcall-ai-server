"""Future-protocol evidence primitives for staged event-selection evaluations.

These functions are not wired into historical runners. A subsequent runner
must pin this version before a new model call. Its private evidence uses
ASCII-escaped JSON so even a decoded lone Unicode surrogate is retained.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

LOGGER = logging.getLogger(__name__)


def private_bytes(obj: object) -> bytes:
    """Serialize first, rejecting nonfinite values without opening any file."""
    return (json.dumps(obj, ensure_ascii=True, indent=2, allow_nan=False) + "\n").encode("ascii")


def private_write(directory: Path, name: str, obj: object) -> str:
    """Publish owner-only evidence atomically, without overwriting existing files."""
    directory = Path(directory)
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("expected one evidence filename")
    if (
        directory.is_symlink()
        or not directory.is_dir()
        or directory.stat().st_mode & 0o777 != 0o700
    ):
        raise ValueError("private evidence directory must have mode 0700")

    # A surrogate, unsupported object or nonfinite number must never cause an
    # empty evidence slot to be created. Serialization precedes staging.
    data = private_bytes(obj)
    target = directory / name
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    staged = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=directory, prefix=".evidence-", delete=False
        ) as stream:
            staged = Path(stream.name)
            # mkstemp already creates mode 0600 (subject to umask); make the
            # evidence mode explicit for deterministic replay validation.
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # A competing publication cannot replace the first result. A failed
        # write or link leaves no incomplete evidence under its final name.
        os.link(staged, target)
    finally:
        if staged is not None:
            try:
                staged.unlink()
            except OSError:
                LOGGER.warning("Private evidence staging cleanup failed: %s", staged, exc_info=True)
    return hashlib.sha256(data).hexdigest()


def guard_result_path(private_directory: Path, result_path: Path) -> Path:
    """Reject an output alias within the private evidence tree before execution.

    Resolve both paths, including existing symlink components, with strict
    disabled because the new evidence directory/result may not yet exist.
    Return the verified path; a runner should use it for publication and call
    this guard before any model call and again immediately before publishing.
    """
    private_root = Path(private_directory).resolve()
    result = Path(result_path).resolve()
    if result.is_relative_to(private_root):
        raise ValueError("public result must be outside private evidence directory")
    return result
