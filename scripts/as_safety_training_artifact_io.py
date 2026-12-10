"""Publish immutable development artifacts without exposing partial writes."""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

LOGGER = logging.getLogger(__name__)


def publish_bytes(path: Path, data: bytes) -> None:
    """Stage in the destination directory and atomically link without overwrite.

    A failed write or link leaves the existing result unchanged and attempts to
    remove the temporary staging file. A cleanup failure is logged separately
    and must not undo a successful publish or mask the original write error. The hard-link operation rejects a preexisting target
    even if another writer published it after staging.
    """
    path = Path(path)
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    with tempfile.NamedTemporaryFile(
        mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
    ) as stream:
        staged = Path(stream.name)
        published = False
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.link(staged, path)
            published = True
        finally:
            try:
                staged.unlink()
            except OSError:
                LOGGER.warning(
                    "Artifact staging cleanup failed (published=%s): %s",
                    published,
                    staged,
                    exc_info=True,
                )
