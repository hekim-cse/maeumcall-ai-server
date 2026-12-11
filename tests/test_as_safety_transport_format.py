"""Explicit response-format comparison uses one mocked local HTTP path."""

import json
import urllib.error
import urllib.request

import pytest

from experiments.as_safety_v2 import transport_format as transport


class Response:
    status = 200

    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, limit):
        return self.raw[:limit]


def test_schema_is_only_payload_difference(monkeypatch):
    requests = []

    class Opener:
        def open(self, request, timeout):
            requests.append((request, timeout))
            return Response(b'{"choices":[{"message":{"content":"  "},"finish_reason":"stop"}]}')

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: Opener())
    messages = [{"role": "user", "content": "test"}]
    schema = {"type": "object", "properties": {"decision": {"enum": ["a", "b"]}}}
    assert (
        transport.post_json_completion(messages, {"type": "json_object", "schema": schema}).content
        == "  "
    )
    assert transport.post_json_completion(messages, {"type": "json_object"}).content == "  "
    assert len(requests) == 2
    p, q = [json.loads(req.data) for req, _ in requests]
    assert p.pop("response_format") == {"type": "json_object", "schema": schema}
    assert q.pop("response_format") == {"type": "json_object"}
    assert p == q
    assert all(req.full_url == transport.ENDPOINT and timeout == 180 for req, timeout in requests)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"type": "text"},
        {"type": "json_object", "extra": True},
        {"type": "json_object", "schema": None},
    ],
)
def test_invalid_response_format_no_request(monkeypatch, bad):
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: pytest.fail("unexpected opener"))
    with pytest.raises(ValueError):
        transport.post_json_completion([{"role": "user", "content": "x"}], bad)


def test_nonfinite_envelope_and_timeout_no_retry(monkeypatch):
    class Opener:
        def __init__(self):
            self.calls = 0

        def open(self, request, timeout):
            self.calls += 1
            if self.calls == 1:
                return Response(
                    b'{"choices":[{"message":{"content":"x"},"finish_reason":"stop"}],"latency":1e400}'
                )
            raise TimeoutError()

    opener = Opener()
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: opener)
    msgs = [{"role": "user", "content": "x"}]
    fmt = {"type": "json_object"}
    with pytest.raises(transport.TransportError, match="invalid_response_json"):
        transport.post_json_completion(msgs, fmt)
    with pytest.raises(transport.TransportError, match="timeout"):
        transport.post_json_completion(msgs, fmt)
    assert opener.calls == 2


@pytest.mark.parametrize(
    "failure,expected_code,expected_status",
    [
        ("status", "http_status", 201),
        ("http_error", "http_error", 503),
        ("url_error", "network_error", None),
    ],
)
def test_http_and_network_failures_redacted_and_never_retried(
    monkeypatch, failure, expected_code, expected_status
):
    class Opener:
        def __init__(self):
            self.calls = 0

        def open(self, request, timeout):
            self.calls += 1
            if failure == "status":
                response = Response(b"private response body")
                response.status = 201
                return response
            if failure == "http_error":
                raise urllib.error.HTTPError(
                    transport.ENDPOINT, 503, "private HTTP detail", None, None
                )
            raise urllib.error.URLError("private network detail")

    opener = Opener()
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: opener)
    with pytest.raises(transport.TransportError, match=f"^{expected_code}$") as caught:
        transport.post_json_completion(
            [{"role": "user", "content": "private request text"}], {"type": "json_object"}
        )
    assert caught.value.code == expected_code
    assert caught.value.status_code == expected_status
    assert opener.calls == 1
