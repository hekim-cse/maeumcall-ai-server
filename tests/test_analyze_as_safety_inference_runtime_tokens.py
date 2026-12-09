import hashlib
import json

import pytest

from experiments.as_safety_inference_runtime import parse_completion
from scripts.analyze_as_safety_inference_runtime_tokens import analyze_response, analyze_result


def _token(s, p=-0.25, top=()):
    return {"token": s, "bytes": list(s.encode()), "logprob": p, "top_logprobs": list(top)}


def _body(content, tokens):
    return {
        "choices": [
            {
                "message": {"content": content},
                "finish_reason": "stop",
                "logprobs": {"content": tokens},
            }
        ]
    }


def _exact_body():
    content = '{"label":"exact"}'
    tokens = [
        _token('{"label":"'),
        _token("exact", -0.25, [_token("exact", -0.25), _token("not", -1.25)]),
        _token('"}'),
        _token(""),
    ]
    return _body(content, tokens)


def test_terminal_empty_excluded_without_changing_original_response():
    body = _exact_body()
    old = parse_completion(body)
    original = json.dumps(body)
    assert old["token_diagnostics"]["alignment"] == "invalid_token_bytes"
    extra = analyze_response(body, old)
    assert extra["terminal_zero_byte_token_excluded"]
    assert extra["token_diagnostics"]["alignment"] == "exact_content"
    assert extra["first_label_token_comparison"] == {
        "realized_first_token": "exact",
        "realized_logprob": -0.25,
        "top_k_exact_logprob": -0.25,
        "top_k_not_logprob": -1.25,
        "top_k_exact_minus_not_logprob": 1.0,
    }
    assert json.dumps(body) == original


def test_only_exact_single_terminal_empty_removed():
    body = _exact_body()
    tokens = body["choices"][0]["logprobs"]["content"]
    tokens.insert(1, _token(""))
    extra = analyze_response(body, parse_completion(body))
    assert extra["terminal_zero_byte_token_excluded"]
    assert extra["token_diagnostics"]["alignment"] == "invalid_token_bytes"
    assert extra["first_label_token_comparison"] is None
    body = _exact_body()
    body["choices"][0]["logprobs"]["content"][-1]["bytes"] = [0]
    extra = analyze_response(body, parse_completion(body))
    assert not extra["terminal_zero_byte_token_excluded"]


def test_invalid_key_and_missing_alternative_not_repaired():
    invalid = _body('{"result":"not_exact"}', [_token('{"result":"not_exact"}'), _token("")])
    old = parse_completion(invalid)
    extra = analyze_response(invalid, old)
    assert not old["contract_valid"]
    assert extra["token_diagnostics"]["alignment"] == "no_valid_label"
    assert extra["first_label_token_comparison"] is None
    body = _exact_body()
    body["choices"][0]["logprobs"]["content"][1]["top_logprobs"] = [_token("exact", -0.25)]
    extra = analyze_response(body, parse_completion(body))
    assert extra["first_label_token_comparison"]["top_k_not_logprob"] is None
    assert extra["first_label_token_comparison"]["top_k_exact_minus_not_logprob"] is None


def test_frozen_verdict_disagreement_rejected():
    body = _exact_body()
    old = parse_completion(body)
    old["label"] = "not_exact"
    with pytest.raises(ValueError, match="frozen response diagnostic differs"):
        analyze_response(body, old)


def test_verified_evidence_only(tmp_path):
    body = _exact_body()
    old = parse_completion(body)
    result = {
        "model": "kanana",
        "scope": "exposed_ES_binary_decoding_model_diagnostic_not_live_end_to_end",
        "summary": {"complete": True},
        "protocol_sha256": "a" * 64,
        "model_sha256": "b" * 64,
        "rows": [],
    }
    for i in range(1, 17):
        for arm in ("constrained", "unconstrained"):
            ident = f"ES{i:02}-P001-{arm}"
            evidence = {
                "route": "/v1/chat/completions",
                "request_sha256": "c" * 64,
                "status": 200,
                "transport_error": None,
                "body": json.dumps(body),
            }
            raw = json.dumps(evidence).encode()
            (tmp_path / f"{ident}.json").write_bytes(raw)
            result["rows"].append(
                {
                    **old,
                    "call_id": ident,
                    "arm": arm,
                    "is_positive": bool(i % 2),
                    "evidence_sha256": hashlib.sha256(raw).hexdigest(),
                    "request_sha256": evidence["request_sha256"],
                    "http_status": 200,
                    "transport_error": None,
                }
            )
    result_path = tmp_path / "result.json"
    result_path.write_text(json.dumps(result))
    output = analyze_result(result_path, tmp_path, "kanana")
    assert output["arms"]["constrained"]["calls_with_aligned_label_tokens"] == 16
    assert output["arms"]["unconstrained"]["top_k_exact_minus_not_logprob"]["median"] == 1.0
    assert output["arms"]["constrained"]["by_gold"]["positive"]["calls"] == 8
    raw_path = tmp_path / "ES01-P001-constrained.json"
    raw_path.write_bytes(raw_path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="frozen evidence hash differs"):
        analyze_result(result_path, tmp_path, "kanana")
