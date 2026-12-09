"""Offline supplemental token alignment; the frozen runtime result is untouched.

Replay only the recorded response bytes, not inference. The sole normalization
is excluding one exact terminal zero-byte token from the token alignment stream.
Its probability is not counted as a label token probability. The original
response text, verdict and aggregate accuracy are never changed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from statistics import median

from experiments import as_safety_inference_runtime as contract

_SCOPE = "exposed_ES_binary_decoding_model_diagnostic_not_live_end_to_end"
_KNOWN = {hashlib.sha256(token.encode()).hexdigest(): token for token in ("exact", "not")}
_CALL_ID = re.compile(r"ES\d+\-P\d+\-(?:constrained|unconstrained)")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _comparison(diag):
    tokens = diag["label_tokens"]
    if not tokens or tokens[0]["contains_nonlabel_bytes"]:
        return None
    first = tokens[0]
    chosen = _KNOWN.get(first["token_sha256"])
    if chosen is None:
        return None
    seen = {}
    for alternative in first["top_logprobs"]:
        name = _KNOWN.get(alternative["token_sha256"])
        if name is None:
            continue
        if name in seen:
            return None  # Ambiguous repeated top-k token, do not guess.
        seen[name] = alternative["logprob"]
    # Realized output logprob and top-k observations remain separate. Do not
    # fill missing alternative values from the selected output probability.
    return {
        "realized_first_token": chosen,
        "realized_logprob": first["logprob"],
        "top_k_exact_logprob": seen.get("exact"),
        "top_k_not_logprob": seen.get("not"),
        "top_k_exact_minus_not_logprob": seen["exact"] - seen["not"]
        if seen.keys() >= {"exact", "not"}
        else None,
    }


def analyze_response(body, original):
    """Verify the original verdict and evaluate a nonempty token byte stream."""
    parsed = contract.parse_completion(body)
    for key in ("label", "contract_valid", "error", "finish_reason", "token_diagnostics"):
        if parsed[key] != original[key]:
            raise ValueError(f"frozen response diagnostic differs: {key}")
    removed = False
    if type(body) is dict and type(body.get("choices")) is list and len(body["choices"]) == 1:
        choice = body["choices"][0]
        if type(choice) is dict:
            logprobs = choice.get("logprobs")
            tokens = logprobs.get("content") if type(logprobs) is dict else None
            if type(tokens) is list and tokens:
                last = tokens[-1]
                if (
                    type(last) is dict
                    and type(last.get("token")) is str
                    and last["token"] == ""
                    and type(last.get("bytes")) is list
                    and last["bytes"] == []
                ):
                    # No other entries are dropped, even another empty entry.
                    choice = {**choice, "logprobs": {**logprobs, "content": tokens[:-1]}}
                    body = {**body, "choices": [choice]}
                    removed = True
    supplemented = contract.parse_completion(body)
    for key in ("label", "contract_valid", "error", "finish_reason"):
        if supplemented[key] != parsed[key]:
            raise ValueError(f"supplement would change frozen verdict: {key}")
    return {
        "terminal_zero_byte_token_excluded": removed,
        "token_diagnostics": supplemented["token_diagnostics"],
        "first_label_token_comparison": _comparison(supplemented["token_diagnostics"]),
    }


def _range(values):
    return (
        {"n": len(values), "min": min(values), "median": median(values), "max": max(values)}
        if values
        else {
            "n": 0,
            "min": None,
            "median": None,
            "max": None,
        }
    )


def _metrics(rows):
    comparisons = [
        r["first_label_token_comparison"] for r in rows if r["first_label_token_comparison"]
    ]
    return {
        "calls": len(rows),
        "terminal_zero_byte_tokens_excluded": sum(
            r["terminal_zero_byte_token_excluded"] for r in rows
        ),
        "alignment_counts": dict(Counter(r["token_diagnostics"]["alignment"] for r in rows)),
        "calls_with_aligned_label_tokens": sum(
            bool(r["token_diagnostics"]["label_tokens"]) for r in rows
        ),
        "realized_label_token_logprob": _range(
            [token["logprob"] for row in rows for token in row["token_diagnostics"]["label_tokens"]]
        ),
        "first_label_token_comparison_calls": len(comparisons),
        "realized_first_token_counts": dict(
            Counter(c["realized_first_token"] for c in comparisons)
        ),
        "realized_first_token_logprob": _range([c["realized_logprob"] for c in comparisons]),
        "top_k_exact_logprob": _range(
            [c["top_k_exact_logprob"] for c in comparisons if c["top_k_exact_logprob"] is not None]
        ),
        "top_k_not_logprob": _range(
            [c["top_k_not_logprob"] for c in comparisons if c["top_k_not_logprob"] is not None]
        ),
        "top_k_exact_minus_not_logprob": _range(
            [
                c["top_k_exact_minus_not_logprob"]
                for c in comparisons
                if c["top_k_exact_minus_not_logprob"] is not None
            ]
        ),
    }


def analyze_result(result_path, directory, expected_model):
    raw = Path(result_path).read_bytes()
    result = json.loads(raw)
    if result["model"] != expected_model or result["scope"] != _SCOPE:
        raise ValueError("unexpected frozen result identity")
    if not result["summary"]["complete"] or len(result["rows"]) != 32:
        raise ValueError("incomplete frozen result")
    rows = []
    seen = set()
    for original in result["rows"]:
        ident = original["call_id"]
        if (
            not _CALL_ID.fullmatch(ident)
            or ident in seen
            or not ident.endswith("-" + original["arm"])
        ):
            raise ValueError("unexpected or repeated frozen call ID")
        seen.add(ident)
        raw_evidence = (Path(directory) / f"{ident}.json").read_bytes()
        digest = _sha(raw_evidence)
        if digest != original["evidence_sha256"]:
            raise ValueError(f"frozen evidence hash differs: {ident}")
        evidence = json.loads(raw_evidence)
        if (
            evidence["route"] != "/v1/chat/completions"
            or evidence["request_sha256"] != original["request_sha256"]
            or evidence["status"] != original["http_status"]
            or evidence["transport_error"] != original["transport_error"]
        ):
            raise ValueError("frozen evidence metadata differs")
        if evidence["transport_error"] is not None or evidence["status"] != 200:
            # The runtime runner overrode errors for HTTP/non-HTTP failure.
            raise ValueError("supplement expects HTTP-success recorded results only")
        try:
            body = json.loads(evidence["body"])
        except (TypeError, ValueError):
            body = None
        rows.append(
            {
                "call_id": ident,
                "arm": original["arm"],
                "is_positive": original["is_positive"],
                "frozen_label": original["label"],
                "frozen_contract_valid": original["contract_valid"],
                "evidence_sha256": digest,
                **analyze_response(body, original),
            }
        )
    return {
        "result_sha256": _sha(raw),
        "model_sha256": result["model_sha256"],
        "protocol_sha256": result["protocol_sha256"],
        "arms": {
            arm: {
                **_metrics([r for r in rows if r["arm"] == arm]),
                "by_gold": {
                    subtype: _metrics(
                        [r for r in rows if r["arm"] == arm and r["is_positive"] == is_positive]
                    )
                    for subtype, is_positive in (("positive", True), ("negative", False))
                },
            }
            for arm in contract.ARMS
        },
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("kanana", "qwen"):
        parser.add_argument(f"--{name}-result", required=True, type=Path)
        parser.add_argument(f"--{name}-evidence", required=True, type=Path)
    args = parser.parse_args()
    models = {
        name: analyze_result(
            getattr(args, name + "_result"), getattr(args, name + "_evidence"), name
        )
        for name in ("kanana", "qwen")
    }
    if len({model["protocol_sha256"] for model in models.values()}) != 1:
        raise ValueError("frozen model protocols differ")
    print(
        json.dumps(
            {
                "scope": "offline_supplemental_realized_label_token_analysis_not_confidence",
                "normalization": "exclude_one_terminal_token_iff_token_empty_and_bytes_empty",
                "first_label_token_policy": "identifiable_realized_first_token_and_observed_top_k_exact_or_not_only",
                "models": models,
            },
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
