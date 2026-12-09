"""Publish immutable development artifacts without exposing partial writes."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def publish_bytes(path: Path, data: bytes) -> None:
    """Stage in the destination directory and atomically link without overwrite.

    A failed write or link leaves the existing result unchanged and removes the
    temporary staging file. The hard-link operation rejects a preexisting target
    even if another writer published it after staging.
    """
    path = Path(path)
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    with tempfile.NamedTemporaryFile(
        mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
    ) as stream:
        staged = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.link(staged, path)
        finally:
            staged.unlink()
