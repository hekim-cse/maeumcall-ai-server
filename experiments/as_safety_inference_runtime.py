"""Development-only decoding/runtime controls; never repair rejected outputs."""

from __future__ import annotations

import hashlib
import math
import re
from copy import deepcopy

from experiments.as_safety_pointwise_collapse import BINARY_LABELS
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.transport import MODEL_ID, RequestPolicy

ARMS = ("constrained", "unconstrained")
_LABEL_PATTERN = re.compile(r'"label"\s*:\s*"(exact|not_exact)"')


def _messages_valid(messages):
    return (
        type(messages) is list
        and bool(messages)
        and all(
            type(message) is dict
            and set(message) == {"role", "content"}
            and message["role"] in ("system", "user", "assistant")
            and type(message["content"]) is str
            and bool(message["content"])
            for message in messages
        )
    )


def build_payload(arm, messages, schema, *, policy=None, model_id=MODEL_ID):
    """Keep the two conditions identical except the response-format field."""
    if arm not in ARMS:
        raise ValueError("unknown decoding arm")
    if not _messages_valid(messages) or schema != {
        "type": "object",
        "properties": {"label": {"enum": list(BINARY_LABELS)}},
        "required": ["label"],
        "additionalProperties": False,
    }:
        raise ValueError("messages or binary schema differ")
    if type(model_id) is not str or not model_id:
        raise ValueError("missing model identity")
    policy = RequestPolicy() if policy is None else policy
    if type(policy) is not RequestPolicy:
        raise ValueError("request policy differs")
    payload = {
        "model": model_id,
        "messages": deepcopy(messages),
        "max_tokens": policy.max_tokens,
        "temperature": policy.temperature,
        "repeat_penalty": policy.repeat_penalty,
        "stop": list(policy.stop),
        "seed": policy.seed,
        "logprobs": True,
        "top_logprobs": 5,
    }
    if arm == "constrained":
        payload["response_format"] = {"type": "json_object", "schema": deepcopy(schema)}
    return payload


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _token_bytes(token):
    if type(token) is not dict:
        return None
    numbers = token.get("bytes")
    if type(numbers) is list:
        if not numbers or any(type(n) is not int or not 0 <= n <= 255 for n in numbers):
            return None
        return bytes(numbers)
    if type(token.get("token")) is str and token["token"]:
        try:
            return token["token"].encode("utf-8")
        except UnicodeEncodeError:
            return None
    return None


def _finite_logprob(value):
    if type(value) not in (float, int) or value > 0:
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def token_diagnostics(choice, content, label):
    """Align realized token bytes against one exact JSON response.

    No inference of omitted top-k items, full-label posterior, or confidence.
    Only hashed token bytes and finite token-level log probabilities are emitted.
    """
    logprobs = choice.get("logprobs")
    tokens = logprobs.get("content") if type(logprobs) is dict else None
    result = {
        "available": type(tokens) is list and bool(tokens),
        "token_count": len(tokens) if type(tokens) is list else 0,
        "alignment": "unavailable",
        "label_token_count": 0,
        "label_tokens": [],
    }
    if not result["available"]:
        return result
    if type(content) is not str or label not in BINARY_LABELS:
        result["alignment"] = "no_valid_label"
        return result
    fragments = [_token_bytes(t) for t in tokens]
    if any(part is None for part in fragments):
        result["alignment"] = "invalid_token_bytes"
        return result
    joined = b"".join(fragments)
    content_bytes = content.encode("utf-8")
    start = joined.find(content_bytes)
    if start < 0 or joined.find(content_bytes, start + 1) >= 0:
        result["alignment"] = "content_not_unique_in_tokens"
        return result
    matches = list(_LABEL_PATTERN.finditer(content))
    if len(matches) != 1 or matches[0].group(1) != label:
        result["alignment"] = "label_not_literal"
        return result
    lo = start + len(content[: matches[0].start(1)].encode("utf-8"))
    hi = start + len(content[: matches[0].end(1)].encode("utf-8"))
    offset = 0
    matched = []
    for token, fragment in zip(tokens, fragments, strict=True):
        end = offset + len(fragment)
        if lo < end and offset < hi:
            if not _finite_logprob(token.get("logprob")):
                result["alignment"] = "invalid_label_token_logprob"
                return result
            top = token.get("top_logprobs")
            alternatives = []
            if type(top) is list:
                for alternative in top:
                    raw = _token_bytes(alternative)
                    if raw is None or not _finite_logprob(alternative.get("logprob")):
                        continue
                    alternatives.append(
                        {"token_sha256": _sha(raw), "logprob": alternative["logprob"]}
                    )
            matched.append(
                {
                    "token_sha256": _sha(fragment),
                    "logprob": token["logprob"],
                    "overlap_label_bytes": min(end, hi) - max(offset, lo),
                    "contains_nonlabel_bytes": offset < lo or end > hi,
                    "top_logprobs": alternatives,
                }
            )
        offset = end
    if not matched or sum(t["overlap_label_bytes"] for t in matched) != hi - lo:
        result["alignment"] = "label_not_mapped"
        return result
    result.update(
        alignment="exact_content" if joined == content_bytes else "unique_content_substring",
        label_token_count=len(matched),
        label_tokens=matched,
    )
    return result


def parse_completion(body):
    """Reject malformed JSON labels and retain diagnostic values without raw text."""
    result = {
        "label": None,
        "contract_valid": False,
        "error": "response_fields_invalid",
        "finish_reason": None,
        "token_diagnostics": token_diagnostics({}, None, None),
    }
    if type(body) is not dict or type(body.get("choices")) is not list or len(body["choices"]) != 1:
        return result
    choice = body["choices"][0]
    if type(choice) is not dict or type(choice.get("message")) is not dict:
        return result
    content = choice["message"].get("content")
    finish = choice.get("finish_reason")
    result["finish_reason"] = finish if finish in ("stop", "length") else None
    result["token_diagnostics"] = token_diagnostics(choice, content, None)
    if type(content) is not str or not content.strip() or finish not in ("stop", "length"):
        return result
    if finish != "stop":
        result["error"] = "finish_reason"
        return result
    try:
        parsed = parse_model_json(content)
    except ValidationError as exc:
        result["error"] = exc.code
        return result
    if (
        type(parsed) is not dict
        or set(parsed) != {"label"}
        or type(parsed["label"]) is not str
        or parsed["label"] not in BINARY_LABELS
    ):
        result["error"] = "binary_label_invalid"
        return result
    label = parsed["label"]
    result.update(label=label, contract_valid=True, error=None)
    result["token_diagnostics"] = token_diagnostics(choice, content, label)
    return result


def audit_template(rendered, messages):
    """Attest actual rendering without assuming a model-family-specific template."""
    if type(rendered) is not str or not rendered or not _messages_valid(messages):
        raise ValueError("invalid rendered template or messages")
    offsets = []
    cursor = 0
    roles = []
    for message in messages:
        content = message["content"]
        occurrences = rendered.count(content)
        position = rendered.find(content, cursor)
        prefix = rendered[cursor:position] if position >= 0 else ""
        marker = re.search(r"(?<![A-Za-z])" + message["role"] + r"(?![A-Za-z])", prefix) is not None
        roles.append(
            {
                "role": message["role"],
                "content_occurrences": occurrences,
                "content_position": position if position >= 0 else None,
                "role_marker_before_content": marker,
            }
        )
        offsets.append(position)
        if position >= 0:
            cursor = position + len(content)
    return {
        "rendered_sha256": _sha(rendered.encode("utf-8")),
        "rendered_bytes": len(rendered.encode("utf-8")),
        "messages_exactly_once": all(role["content_occurrences"] == 1 for role in roles),
        "messages_in_order": all(position >= 0 for position in offsets),
        "roles": roles,
    }
