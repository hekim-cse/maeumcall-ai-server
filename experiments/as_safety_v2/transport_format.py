"""Local-only development transport with explicitly varied JSON response format.

Use one bounded execution path for both enum-schema and JSON-object-only
conditions. Preserve historical transport_v2 and the prior pinned evaluations.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request

from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.transport import (
    ENDPOINT,
    MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES,
    MODEL_ID,
    Completion,
    RequestPolicy,
    TransportError,
    _NoRedirect,
)


def post_json_completion(
    messages: list[dict[str, str]],
    response_format: dict,
    *,
    policy: RequestPolicy | None = None,
    endpoint: str = ENDPOINT,
    model_id: str = MODEL_ID,
) -> Completion:
    """Issue one bounded local request; preserve empty content for contract scoring."""
    if endpoint != ENDPOINT or model_id != MODEL_ID:
        raise ValueError("unexpected local model endpoint or model ID")
    if (
        type(messages) is not list
        or not messages
        or any(
            type(message) is not dict
            or set(message) != {"role", "content"}
            or type(message["role"]) is not str
            or message["role"] not in {"system", "user", "assistant"}
            or type(message["content"]) is not str
            for message in messages
        )
        or type(response_format) is not dict
        or response_format.get("type") != "json_object"
        or set(response_format) not in ({"type"}, {"type", "schema"})
        or ("schema" in response_format and type(response_format["schema"]) is not dict)
    ):
        raise ValueError("request messages or schema differ")
    request_policy = policy if policy is not None else RequestPolicy()
    if type(request_policy) is not RequestPolicy:
        raise ValueError("request policy differs")
    payload = {
        "model": model_id,
        "messages": messages,
        "max_tokens": request_policy.max_tokens,
        "temperature": request_policy.temperature,
        "repeat_penalty": request_policy.repeat_penalty,
        "stop": list(request_policy.stop),
        "seed": request_policy.seed,
        "response_format": response_format,
    }
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_REQUEST_BYTES:
        raise TransportError("request_too_large")
    request = urllib.request.Request(
        endpoint,
        data=encoded,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=request_policy.timeout_seconds) as response:
            if response.status != 200:
                raise TransportError("http_status", response.status)
            raw_body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise TransportError("http_error", error.code) from None
    except urllib.error.URLError:
        raise TransportError("network_error") from None
    except TimeoutError:
        raise TransportError("timeout") from None
    except http.client.HTTPException:
        raise TransportError("network_error") from None
    except OSError:
        raise TransportError("network_error") from None
    if type(raw_body) is not bytes or len(raw_body) > MAX_RESPONSE_BYTES:
        raise TransportError("response_too_large")
    try:
        body = parse_finite_model_json(raw_body.decode("utf-8"))
    except (ValueError, RecursionError):
        raise TransportError("invalid_response_json") from None
    if type(body) is not dict or type(body.get("choices")) is not list or not body["choices"]:
        raise TransportError("response_fields_invalid")
    choice = body["choices"][0]
    if type(choice) is not dict or type(choice.get("message")) is not dict:
        raise TransportError("response_fields_invalid")
    content = choice["message"].get("content")
    finish = choice.get("finish_reason")
    if type(content) is not str or type(finish) is not str or finish not in {"stop", "length"}:
        raise TransportError("response_fields_invalid")
    return Completion(content=content, finish_reason=finish)
