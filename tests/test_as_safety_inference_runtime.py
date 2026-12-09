import hashlib

import pytest

from experiments.as_safety_inference_runtime import (
    ARMS,
    audit_template,
    build_payload,
    parse_completion,
)
from experiments.as_safety_v2.transport import RequestPolicy

SCHEMA = {
    "type": "object",
    "properties": {"label": {"enum": ["exact", "not_exact"]}},
    "required": ["label"],
    "additionalProperties": False,
}
MESSAGES = [
    {"role": "system", "content": "시스템 문구"},
    {"role": "user", "content": "사용자 문구"},
]


def _token(text, probability=-0.25, top=None):
    return {
        "token": text,
        "bytes": list(text.encode("utf-8")),
        "logprob": probability,
        "top_logprobs": [] if top is None else top,
    }


def _body(content, tokens=None, finish="stop"):
    return {
        "choices": [
            {
                "message": {"content": content},
                "finish_reason": finish,
                "logprobs": {"content": tokens} if tokens is not None else None,
            }
        ]
    }


def test_schema_is_the_only_decoding_difference():
    policy = RequestPolicy()
    constrained = build_payload("constrained", MESSAGES, SCHEMA, policy=policy)
    unconstrained = build_payload("unconstrained", MESSAGES, SCHEMA, policy=policy)
    assert constrained.pop("response_format") == {"type": "json_object", "schema": SCHEMA}
    assert constrained == unconstrained
    assert constrained == {
        "model": "/models/kanana.gguf",
        "messages": MESSAGES,
        "max_tokens": policy.max_tokens,
        "temperature": policy.temperature,
        "repeat_penalty": policy.repeat_penalty,
        "stop": list(policy.stop),
        "seed": policy.seed,
        "logprobs": True,
        "top_logprobs": 5,
    }
    for arm in ARMS:
        payload = build_payload(arm, MESSAGES, SCHEMA, model_id="/models/other.gguf")
        assert payload["model"] == "/models/other.gguf"
        assert payload["messages"] == MESSAGES
    with pytest.raises(ValueError):
        build_payload("invalid", MESSAGES, SCHEMA)
    with pytest.raises(ValueError):
        build_payload("constrained", MESSAGES, {})


@pytest.mark.parametrize("label", ["exact", "not_exact"])
def test_literal_label_and_token_logprobs(label):
    raw = '{"label":"' + label + '"}'
    alternatives = [_token("exact", -0.25), _token("not", -1.45)]
    tokens = [_token('{"label":'), _token('"' + label + '"', -0.125, alternatives), _token("}")]
    parsed = parse_completion(_body(raw, tokens))
    assert parsed["label"] == label and parsed["contract_valid"]
    assert parsed["error"] is None and parsed["finish_reason"] == "stop"
    d = parsed["token_diagnostics"]
    assert d["available"] and d["alignment"] == "exact_content"
    assert d["label_token_count"] == 1
    selected = d["label_tokens"][0]
    assert selected["logprob"] == -0.125
    assert selected["contains_nonlabel_bytes"]
    assert selected["overlap_label_bytes"] == len(label)
    assert selected["token_sha256"] == hashlib.sha256(('"' + label + '"').encode()).hexdigest()
    assert selected["top_logprobs"][1]["logprob"] == -1.45


def test_stripped_wrappers_and_multi_token_label_preserve_alignment():
    raw = '{"label":"not_exact"}'
    tokens = [
        _token("```json\n"),
        _token('{"label":"'),
        _token("not"),
        _token("_exact"),
        _token('"}'),
        _token("\n```"),
    ]
    parsed = parse_completion(_body(raw, tokens))
    assert parsed["contract_valid"]
    diag = parsed["token_diagnostics"]
    assert diag["alignment"] == "unique_content_substring"
    assert [item["overlap_label_bytes"] for item in diag["label_tokens"]] == [3, 6]
    assert not any(item["contains_nonlabel_bytes"] for item in diag["label_tokens"])
    assert not parse_completion(_body("```json\n" + raw + "\n```", tokens))["contract_valid"]


@pytest.mark.parametrize(
    "raw",
    [
        "exact",
        '{"label": " exact "}',
        '{"label":"exact","extra":true}',
        '{"label":"exact","label":"exact"}',
        '{"label":null}',
        '{"label":"yes"}',
        "{",
        "",
        None,
    ],
)
def test_never_repairs_malformed_or_unknown_label(raw):
    parsed = parse_completion(_body(raw))
    assert not parsed["contract_valid"] and parsed["label"] is None and parsed["error"]


def test_unavailable_or_ambiguous_logprobs_not_made_up():
    raw = '{"label":"exact"}'
    no_tokens = parse_completion(_body(raw))
    assert no_tokens["contract_valid"] and not no_tokens["token_diagnostics"]["available"]
    twice = parse_completion(_body(raw, [_token(raw), _token(raw)]))
    assert (
        twice["contract_valid"]
        and twice["token_diagnostics"]["alignment"] == "content_not_unique_in_tokens"
    )
    wrong = parse_completion(_body(raw, [_token("not matching")]))
    assert wrong["contract_valid"] and wrong["token_diagnostics"]["label_tokens"] == []
    missing = parse_completion(_body(raw, [_token(raw, None)]))
    assert missing["token_diagnostics"]["alignment"] == "invalid_label_token_logprob"
    huge = parse_completion(_body(raw, [_token(raw, -(10**1000))]))
    assert huge["token_diagnostics"]["alignment"] == "invalid_label_token_logprob"
    length = parse_completion(_body(raw, [_token(raw)], finish="length"))
    assert not length["contract_valid"] and length["error"] == "finish_reason"


def test_render_audit_exact_content_and_markers_no_plaintext():
    rendered = "<|system|>시스템 문구<|user|>사용자 문구<|assistant|>"
    summary = audit_template(rendered, MESSAGES)
    assert summary["messages_exactly_once"] and summary["messages_in_order"]
    assert all(role["role_marker_before_content"] for role in summary["roles"])
    assert summary["rendered_bytes"] == len(rendered.encode())
    assert summary["rendered_sha256"] == hashlib.sha256(rendered.encode()).hexdigest()
    assert not audit_template("사용자 문구 시스템 문구", MESSAGES)["messages_in_order"]
    assert not audit_template(rendered + "사용자 문구", MESSAGES)["messages_exactly_once"]
