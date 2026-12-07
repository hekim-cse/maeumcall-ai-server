"""Pin experiment inspection to the local Unix Docker endpoint, never a remote host."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PinnedDocker:
    endpoint: str

    def __post_init__(self):
        if not self.endpoint.startswith("unix:///"):
            raise ValueError("Docker endpoint must use a local Unix socket")
        if not Path(self.endpoint.removeprefix("unix://")).is_socket():
            raise ValueError("local Docker socket unavailable")

    def output(self, *args: str) -> str:
        # Explicit host and no conflicting environment override; never consult
        # a later active context for inspection or mounted-file attestation.
        env = {k: v for k, v in os.environ.items() if k not in {"DOCKER_HOST", "DOCKER_CONTEXT"}}
        return subprocess.check_output(
            ("docker", "--host", self.endpoint, *args), env=env, text=True, timeout=120
        )


def local_docker() -> PinnedDocker:
    override = os.environ.get("DOCKER_HOST")
    if override is not None and not override.startswith("unix:///"):
        raise ValueError("Docker host must use a local Unix socket")
    context = subprocess.check_output(("docker", "context", "show"), text=True, timeout=10).strip()
    if not context:
        raise ValueError("Docker context is empty")
    endpoint = subprocess.check_output(
        ("docker", "context", "inspect", context, "--format", "{{.Endpoints.docker.Host}}"),
        text=True,
        timeout=10,
    ).strip()
    if override is not None and override != endpoint:
        raise ValueError("Docker host override differs from active context")
    return PinnedDocker(endpoint)
