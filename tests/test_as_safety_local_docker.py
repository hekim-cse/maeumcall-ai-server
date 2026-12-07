import pytest

from scripts.as_safety_local_docker import PinnedDocker, local_docker


def test_remote_host_rejected_before_context_inspection(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://example.test:2375")
    with pytest.raises(ValueError, match="local Unix"):
        local_docker()


def test_context_must_match_local_override(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/another.sock")
    answers = iter(("desktop-linux\n", "unix:///tmp/docker.sock\n"))
    monkeypatch.setattr("subprocess.check_output", lambda *a, **kw: next(answers))
    with pytest.raises(ValueError, match="override differs"):
        local_docker()


def test_unix_endpoint_is_pinned_and_overrides_removed(monkeypatch):
    monkeypatch.setattr("pathlib.Path.is_socket", lambda self: True)
    docker = PinnedDocker("unix:///tmp/docker.sock")
    monkeypatch.setenv("DOCKER_HOST", "tcp://elsewhere:2375")
    monkeypatch.setenv("DOCKER_CONTEXT", "other")
    calls = []

    def capture(command, **kwargs):
        calls.append((command, kwargs))
        return "pinned"

    monkeypatch.setattr("subprocess.check_output", capture)
    assert docker.output("inspect", "model") == "pinned"
    command, kwargs = calls[0]
    assert command == ("docker", "--host", docker.endpoint, "inspect", "model")
    assert "DOCKER_HOST" not in kwargs["env"]
    assert "DOCKER_CONTEXT" not in kwargs["env"]


def test_non_socket_endpoint_rejected(tmp_path):
    path = tmp_path / "not-a-socket"
    path.write_text("not socket")
    with pytest.raises(ValueError, match="socket unavailable"):
        PinnedDocker(f"unix://{path}")
