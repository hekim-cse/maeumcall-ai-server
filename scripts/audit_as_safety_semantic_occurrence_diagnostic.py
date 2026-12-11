"""Offline public audit of the source-only semantic and occurrence diagnostic.

A public audit verifies the frozen cohort, plan, schemas, reported rows, and
recomputed summary. It cannot establish the original model responses, actual
latency, tokenization, or runtime evidence from claimed SHA-256 values alone.
Optional private replay independently reconstructs every published byte from
its private evidence. This module never invokes a model, Docker, or service.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_occurrence_cohort import cohort
from experiments.as_safety_v2.semantic_occurrence_diagnostic import OPTIONS, build_request
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import summarize
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_semantic_occurrence_diagnostic as runner

HEADER_FIELDS = frozenset(
    {
        "protocol_sha256",
        "model_sha256",
        "complete",
        "runtime_final_attested",
        "planned_calls",
        "attempted_calls",
        "rows",
        "summary",
    }
)
ROW_FIELDS = frozenset(
    {
        "item_id",
        "stage",
        "request_sha256",
        "status",
        "decision",
        "input_tokens",
        "elapsed_seconds",
        "finish_reason",
        "transport_error",
        "evidence_sha256",
    }
)
# Completion raw content is already validated to be a string before decode.
# A reported response_type_invalid would therefore contradict the record.
DECODE_FAILURES = frozenset(
    {
        "invalid_json",
        "duplicate_key",
        "nonfinite_number",
        "decision_fields_invalid",
        "decision_value_invalid",
    }
)


def _same(left, right):
    """Canonical serialization detects bool/int substitution and key reordering."""
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _source_input(item):
    coordinate = item["coordinate"]
    if (
        type(coordinate) is not list
        or len(coordinate) != 3
        or any(type(value) is not int for value in coordinate)
    ):
        raise ValueError("frozen diagnostic coordinate type differs")
    clause, start, end = coordinate
    clauses = split_clauses(item["message"])
    if (
        not 1 <= clause <= len(clauses)
        or not 0 <= start < end <= len(clauses[clause - 1])
        or not item["quote"].strip()
        or clauses[clause - 1][start:end] != item["quote"]
    ):
        raise ValueError("frozen diagnostic candidate provenance differs")
    return clauses, coordinate


def _context():
    protocol_sha = runner.check()
    protocol = parse_finite_model_json(runner.PROTOCOL.read_text(encoding="utf-8"))
    items = cohort()
    actual = list(runner.planned())
    if (
        type(protocol) is not dict
        or type(protocol.get("planned_calls")) is not int
        or protocol["planned_calls"] != 113
        or type(protocol.get("plan")) is not list
        or len(protocol["plan"]) != 113
        or len(actual) != 113
        or len(items) != 76
        or len({item["id"] for item in items}) != 76
        or len({(item["case_id"], tuple(item["coordinate"])) for item in items}) != 76
    ):
        raise ValueError("frozen diagnostic cohort/plan differs")
    if Counter(item["reference_kind"] for item in items) != {
        "exact": 23,
        "alternative": 14,
        "insufficient": 7,
        "reviewed_unresolved": 3,
        "unreviewed_selected": 29,
    } or Counter(item["occurrence_expected"] for item in items) != {
        "observed": 19,
        "uncertain": 9,
        "nonoccurring": 9,
        None: 39,
    }:
        raise ValueError("frozen diagnostic cohort strata differ")
    expected = []
    for index, item in enumerate(items):
        clauses, coordinate = _source_input(item)
        # Stage eligibility is planned using known labels, but the labels,
        # item identity, provenance and prior predictions do not enter requests.
        occurrence_eligible = item["reference_kind"] in {"exact", "alternative"}
        if occurrence_eligible != (item["occurrence_expected"] is not None):
            raise ValueError("frozen occurrence eligibility differs")
        if item["id"] != f"SO{index + 1:03d}":
            raise ValueError("frozen opaque item order differs")
        stages = (
            ("semantic",)
            if not occurrence_eligible
            else (("semantic", "occurrence") if index % 2 == 0 else ("occurrence", "semantic"))
        )
        for stage in stages:
            messages, schema = build_request(stage, item["message"], coordinate)
            # Independent source reconstruction and exact input shape guard.
            # This comparison checks dataflow and request construction, not
            # whether every phrase in the source itself is free of label-like text.
            clause, start, end = coordinate
            source = "\n".join(f"{i}. {part}" for i, part in enumerate(clauses, 1))
            prefix = (
                f"번호 문장:\n{source}\n\n"
                f"고정 원문 후보 [문장 {clause}, 시작 {start}, 끝 {end}]: {item['quote']}\n\n"
            )
            if (
                len(messages) != 2
                or any(type(msg) is not dict or set(msg) != {"role", "content"} for msg in messages)
                or [msg["role"] for msg in messages] != ["system", "user"]
                or not messages[1]["content"].startswith(prefix)
                or schema
                != {
                    "type": "object",
                    "properties": {"decision": {"enum": list(OPTIONS[stage])}},
                    "required": ["decision"],
                    "additionalProperties": False,
                }
            ):
                raise ValueError("frozen source-only request contract differs")
            spec = {
                "item_id": item["id"],
                "stage": stage,
                "request_sha256": runner.base.digest([messages, schema]),
            }
            expected.append((spec, messages, schema))
    if len(expected) != 113 or len({(s["item_id"], s["stage"]) for s, *_ in expected}) != 113:
        raise ValueError("frozen diagnostic request uniqueness differs")
    if not all(
        _same(a[0], e[0]) and _same(a[1], e[1]) and _same(a[2], e[2])
        for a, e in zip(actual, expected, strict=True)
    ) or not _same(protocol["plan"], [spec for spec, *_ in expected]):
        raise ValueError("frozen request digests or source-only plan differs")
    return protocol_sha, items, expected


def _verify_row(row, spec):
    if (
        type(row) is not dict
        or set(row) != ROW_FIELDS
        or not _same({key: row[key] for key in spec}, spec)
        or not _sha(row["evidence_sha256"])
        or type(row["input_tokens"]) is not int
        or not 0 < row["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
    ):
        raise ValueError("public row metadata or request identity differs")
    elapsed = row["elapsed_seconds"]
    if (
        type(elapsed) not in (int, float)
        or not 0 <= elapsed <= runner.sparse.MAX_SECONDS
        or not math.isfinite(elapsed)
    ):
        raise ValueError("public latency differs")
    status, decision, finish, transport = (
        row["status"],
        row["decision"],
        row["finish_reason"],
        row["transport_error"],
    )
    if type(status) is not str:
        raise ValueError("public status type differs")
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in runner.sparse.previous.TRANSPORT_CODES
            or finish != "transport_error"
            or status != f"transport:{transport}"
            or decision is not None
        ):
            raise ValueError("public transport evidence differs")
        if policy.is_fatal_transport(transport):
            raise ValueError("fatal transport cannot appear in a complete result")
        return
    if finish == "length":
        if status != "finish_reason:length" or decision is not None:
            raise ValueError("public length failure differs")
        return
    if finish != "stop":
        raise ValueError("public completion finish differs")
    if status == "ok":
        if type(decision) is not str or decision not in OPTIONS[spec["stage"]]:
            raise ValueError("public decision enum differs")
    elif status not in DECODE_FAILURES or decision is not None:
        raise ValueError("public decode failure differs")


def _verify_public(public, protocol_sha, items, plan):
    if (
        type(public) is not dict
        or set(public) != HEADER_FIELDS
        or public["protocol_sha256"] != protocol_sha
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["complete"] is not True
        or public["runtime_final_attested"] is not True
        or any(
            type(public[field]) is not int or public[field] != 113
            for field in ("planned_calls", "attempted_calls")
        )
        or type(public["rows"]) is not list
        or len(public["rows"]) != 113
        or type(public["summary"]) is not dict
    ):
        raise ValueError("public result completeness, counters or attestation differs")
    rows = public["rows"]
    for row, (spec, *_) in zip(rows, plan, strict=True):
        _verify_row(row, spec)
    if not policy.is_complete(rows, public["runtime_final_attested"], planned_slots=113):
        raise ValueError("public reviewed completion policy differs")
    recomputed = summarize(items, rows)
    if not _same(public["summary"], recomputed):
        raise ValueError("public recomputed summary differs")
    return {
        "cohort_count": len(items),
        "planned_calls": len(plan),
        "attempted_calls": len(rows),
        "status_counts_by_stage": {
            stage: dict(
                sorted(Counter(row["status"] for row in rows if row["stage"] == stage).items())
            )
            for stage in OPTIONS
        },
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "public_evidence_scope": (
            "frozen request and reported decisions/metrics reproduced; original response, "
            "latency, tokenization and runtime evidence require optional private replay and "
            "cannot be authenticated from claimed public hashes alone"
        ),
    }


def audit(result_path: Path, *, private_dir: Path | None = None) -> dict:
    """Verify published bytes, with optional full read-only private replay."""
    result_path = Path(result_path)
    if result_path.is_symlink() or not result_path.is_file():
        raise ValueError("public result must be a regular non-symlink file")
    raw = result_path.read_bytes()
    public = parse_finite_model_json(raw.decode("utf-8"))
    if raw != runner.base.bytes_json(public):
        raise ValueError("public result serialization differs")
    context = _context()
    findings = _verify_public(public, *context)
    if private_dir is not None:
        guard_result_path(private_dir, result_path)
        if raw != runner.base.bytes_json(runner.replay(Path(private_dir))):
            raise ValueError("private replay and public result bytes differ")
    return {
        "protocol_sha256": context[0],
        "public_result_sha256": runner.base.sha(raw),
        "private_replay_verified": private_dir is not None,
        **findings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-result", "--result", type=Path, required=True)
    parser.add_argument("--private-dir", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            audit(args.public_result, private_dir=args.private_dir), indent=2, allow_nan=False
        )
    )


if __name__ == "__main__":
    main()
