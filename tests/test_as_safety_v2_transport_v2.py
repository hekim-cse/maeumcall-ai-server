"""Future transport adapter preserves raw model content, without network access."""

import json
import urllib.error
import urllib.request

import pytest

from experiments.as_safety_v2 import transport as historical
from experiments.as_safety_v2 import transport_v2 as future
from scripts import run_as_safety_bulk_lattice_pair as runner


class Response:
    status = 200

    def __init__(self, content, finish):
        self.body = json.dumps(
            {"choices": [{"message": {"content": content}, "finish_reason": finish}]}
        ).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, limit):
        return self.body[:limit]


class Opener:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def open(self, request, timeout):
        self.calls.append((request, timeout))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _mock(monkeypatch, outcome):
    opener = Opener(outcome)
    handlers = []

    def factory(*args):
        handlers.extend(args)
        return opener

    monkeypatch.setattr(urllib.request, "build_opener", factory)
    return opener, handlers


@pytest.mark.parametrize("content", ["", "   ", "\n\t"])
@pytest.mark.parametrize("finish", ["stop", "length"])
def test_blank_http_200_future_adapter_preserves_actual_content_and_finish(
    monkeypatch, content, finish
):
    spec, message, lattice, messages, schema = runner.requests(runner._source())[0]
    opener, handlers = _mock(monkeypatch, Response(content, finish))
    completion = future.post_json_completion(messages, schema)
    assert completion.content == content and completion.finish_reason == finish
    assert len(opener.calls) == 1
    request, timeout = opener.calls[0]
    assert (
        request.full_url == historical.ENDPOINT
        and request.get_method() == "POST"
        and timeout == 180
    )
    assert json.loads(request.data)["messages"] == messages
    assert any(type(h) is urllib.request.ProxyHandler and h.proxies == {} for h in handlers)
    assert any(type(h) is historical._NoRedirect for h in handlers)
    # No historical runner connection: simulate only its response classification contract.
    evidence = {
        "request_sha256": spec["request_sha256"],
        "raw": completion.content,
        "finish_reason": completion.finish_reason,
        "transport_error": None,
        "latency_ms": 1.0,
    }
    row = runner.row_for(spec, message, lattice, evidence, "f" * 64)
    assert row["error"] == ("invalid_json" if finish == "stop" else "finish_reason:length")
    assert row["contract_valid"] is False and row["transport_error"] is None


@pytest.mark.parametrize("finish", ["stop", "length"])
def test_historical_actual_transport_path_keeps_old_blank_failure(monkeypatch, finish):
    opener, _ = _mock(monkeypatch, Response("   ", finish))
    spec, _, _, messages, schema = runner.requests(runner._source())[0]
    result = runner._attempt(messages, schema, spec["request_sha256"])
    assert result["transport_error"] == "response_fields_invalid"
    assert result["finish_reason"] == "transport_error" and result["raw"] is None
    assert len(opener.calls) == 1


@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        (TimeoutError("private text"), "timeout"),
        (urllib.error.URLError("private text"), "network_error"),
        (
            urllib.error.HTTPError(historical.ENDPOINT, 503, "private text", None, None),
            "http_error",
        ),
        (Response(None, "stop"), "response_fields_invalid"),
        (Response("", "other"), "response_fields_invalid"),
    ],
)
def test_future_transport_still_rejects_invalid_envelopes_and_errors_once(
    monkeypatch, outcome, error
):
    opener, _ = _mock(monkeypatch, outcome)
    with pytest.raises(historical.TransportError) as caught:
        future.post_json_completion([{"role": "user", "content": "문의"}], {"type": "object"})
    assert caught.value.code == error and "private text" not in str(caught.value)
    assert len(opener.calls) == 1


def test_nonblank_request_is_equivalent_to_historical_transport(monkeypatch):
    messages = [{"role": "user", "content": "문의"}]
    schema = {"type": "object"}
    opener, _ = _mock(monkeypatch, Response('{"events":[]}', "stop"))
    first = historical.post_json_completion(messages, schema)
    second = future.post_json_completion(messages, schema)
    assert first == second
    assert len(opener.calls) == 2
    assert opener.calls[0][0].data == opener.calls[1][0].data
