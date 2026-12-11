"""Independent offline public/private audit of the negation scope comparison.

The public artifact reproduces the frozen source-only request plan, reported
outcomes and scores. Optional private replay verifies recorded response bytes
and metadata consistency, not independent measurements: it does not retokenize
requests, remeasure latency, or independently attest historical runtime.
Public hashes alone cannot authenticate the original response bytes. No model
or Docker calls.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2 import negation_scope as scope
from experiments.as_safety_v2 import nonoccurrence_gate as gate
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as baseline
from experiments.as_safety_v2.negation_scope_cohort import cohort, regression_cohort
from experiments.as_safety_v2.negation_scope_scoring import summarize
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import audit_as_safety_nonoccurrence_gate as gate_auditor
from scripts import audit_as_safety_semantic_occurrence_ablation as source_auditor
from scripts import run_as_safety_negation_scope as runner

PLANNED = 78
ARMS = ("baseline", "gate", "scope")
_HEADER = {
    "protocol_sha256",
    "model_sha256",
    "complete",
    "runtime_final_attested",
    "planned_calls",
    "attempted_calls",
    "rows",
    "summary",
}
_COMMON_ROW = {
    "item_id",
    "arm",
    "request_sha256",
    "status",
    "input_tokens",
    "elapsed_seconds",
    "finish_reason",
    "transport_error",
    "evidence_sha256",
}
_PARSE_FAILURES = {"invalid_json", "duplicate_key", "nonfinite_number"}
_DECISION_FAILURES = _PARSE_FAILURES | {"decision_fields_invalid", "decision_value_invalid"}
_SCOPE_FAILURES = _PARSE_FAILURES | {
    "quote_fields_invalid",
    "quote_index_invalid",
    "quote_type_invalid",
    "quote_blank",
    "quote_unanchored",
    "quote_nonunique",
    "scope_fields_invalid",
    "scope_core_outside_candidate",
    "scope_cues_invalid",
    "scope_cue_fields_invalid",
    "scope_cue_kind_invalid",
    "scope_cue_relation_invalid",
    "scope_cue_duplicate",
    "scope_abstain_inconsistent",
}
_ANCHOR_FIELDS = {"clause_index", "start", "end", "quote"}


def _same(left, right):
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _scope_wire_request(item, prefix):
    """Rebuild the scope wire schema from source dimensions, not runner output."""
    clauses = split_clauses(item["message"])
    ci, start, end = item["coordinate"]
    # The prompt definition is byte-pinned by the manifest. Its exact source
    # prefix and wire schema are independently recreated here.
    messages = [
        {"role": "system", "content": "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요."},
        {"role": "user", "content": prefix + scope._INSTRUCTION},
    ]
    core = {
        "type": "object",
        "properties": {
            "clause_index": {"enum": [ci]},
            "quote": {"type": "string", "minLength": 1, "maxLength": end - start},
        },
        "required": ["clause_index", "quote"],
        "additionalProperties": False,
    }
    cue = {
        "type": "object",
        "properties": {
            "clause_index": {"enum": list(range(1, len(clauses) + 1))},
            "quote": {"type": "string", "minLength": 1, "maxLength": max(map(len, clauses))},
            "kind": {"enum": ["negation", "hypothetical", "uncertainty", "resolved"]},
            "relation": {"enum": ["applies_to_event", "other_event", "unresolved"]},
        },
        "required": ["clause_index", "quote", "kind", "relation"],
        "additionalProperties": False,
    }
    return messages, {
        "type": "json_object",
        "schema": {
            "type": "object",
            "properties": {
                "core": {"anyOf": [core, {"type": "null"}]},
                "cues": {"type": "array", "items": cue, "minItems": 0, "maxItems": 8},
            },
            "required": ["core", "cues"],
            "additionalProperties": False,
        },
    }


def _expected_request(arm, item):
    source = item["message"], item["coordinate"]
    prefix = source_auditor._source_prefix(item)
    if arm == "baseline":
        messages, schema = baseline.build_request("occurrence", *source)
        result = messages, {"type": "json_object", "schema": schema}
        independent = source_auditor._expected_request("occurrence", "baseline", item)
    elif arm == "gate":
        result = gate.build_request(*source)
        independent = gate_auditor._expected_request(item)
    elif arm == "scope":
        result = scope.build_request(*source)
        independent = _scope_wire_request(item, prefix)
    else:
        raise ValueError("unknown scope audit arm")
    if not _same(result, independent):
        raise ValueError("source-only request contract differs")
    messages, fmt = result
    if (
        type(messages) is not list
        or len(messages) != 2
        or messages[0]
        != {
            "role": "system",
            "content": "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요.",
        }
        or type(messages[1]) is not dict
        or set(messages[1]) != {"role", "content"}
        or messages[1]["role"] != "user"
        or not messages[1]["content"].startswith(prefix)
    ):
        raise ValueError("source-only request prefix differs")
    return messages, fmt


def _context():
    raw = runner.PROTOCOL.read_bytes()
    protocol_sha = runner.check()
    if runner.base.sha(raw) != protocol_sha:
        raise ValueError("protocol bytes differ during audit")
    protocol = parse_finite_model_json(raw.decode("utf-8"))
    fresh, replay = cohort(), regression_cohort()
    items = (*fresh, *replay)
    if (
        len(items) != 26
        or len(fresh) != 22
        or len(replay) != 4
        or len({item["id"] for item in items}) != 26
        or len({(i["case_id"], tuple(i["coordinate"])) for i in items}) != 26
        or len({i["case_id"] for i in fresh}) != 18
        or len({i["pair_id"] for i in fresh}) != 9
        or Counter(i["occurrence_expected"] for i in fresh)
        != {"observed": 9, "nonoccurring": 11, "uncertain": 2}
        or Counter(i["case_id"] for i in replay) != {"BRV002-B": 2, "LT01-B": 2}
        or tuple(i["id"] for i in replay) != ("SO010", "SO026", "SO060", "SO062")
        or any(
            i["occurrence_expected"] != "nonoccurring"
            or i["core_expected"] is not None
            or i["cues_expected"] is not None
            for i in replay
        )
        or not _same(runner.items(), items)
    ):
        raise ValueError("frozen scope cohort identity differs")
    if (
        type(protocol) is not dict
        or any(
            type(protocol.get(field)) is not int or protocol[field] != count
            for field, count in (
                ("fresh_calls", 66),
                ("historical_regression_calls", 12),
                ("planned_calls", PLANNED),
            )
        )
        or any(
            protocol.get(field) is not False
            for field in ("training_executed", "sealed_data_used", "service_changed")
        )
        or type(protocol.get("plan")) is not list
        or len(protocol["plan"]) != PLANNED
    ):
        raise ValueError("frozen scope protocol fields differ")
    expected = []
    for index, item in enumerate(items):
        # Reconstruct order without calling runner.request or runner.planned.
        for arm_index in range(len(ARMS)):
            arm = ARMS[(index + arm_index) % len(ARMS)]
            messages, fmt = _expected_request(arm, item)
            spec = {
                "item_id": item["id"],
                "arm": arm,
                "request_sha256": runner.base.digest([messages, fmt]),
            }
            expected.append((spec, messages, fmt))
    actual = list(runner.planned())
    if (
        len(actual) != PLANNED
        or not _same(actual, expected)
        or not _same(protocol["plan"], [spec for spec, *_ in expected])
    ):
        raise ValueError("frozen scope source-only plan differs")
    return protocol_sha, items, expected


def _raw_span(span, *, cue):
    fields = _ANCHOR_FIELDS | ({"kind", "relation"} if cue else set())
    if type(span) is not dict or set(span) != fields:
        raise ValueError("public scope span fields differ")
    # Coordinates must be independently reconstructed from raw quotes. Retain
    # labels, not the public offsets, as the model's original JSON would.
    keys = fields - {"start", "end"}
    return {name: span[name] for name in keys}


def _verify_scope(row, item):
    core, cues = row["core"], row["cues"]
    if type(cues) is not list or len(cues) > scope.MAX_CUES:
        raise ValueError("public scope cue list differs")
    raw = {
        "core": None if core is None else _raw_span(core, cue=False),
        "cues": [_raw_span(cue, cue=True) for cue in cues],
    }
    decoded = scope.decode(
        runner.base.bytes_json(raw).decode("utf-8"), item["message"], item["coordinate"]
    )
    if decoded["status"] != "ok" or not _same(
        decoded, {"status": "ok", "core": core, "cues": cues}
    ):
        raise ValueError("public scope span provenance differs")


def _verify_row(row, spec, item):
    arm = spec["arm"]
    fields = _COMMON_ROW | ({"core", "cues"} if arm == "scope" else {"decision"})
    if (
        type(row) is not dict
        or set(row) != fields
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
    status, finish, transport = row["status"], row["finish_reason"], row["transport_error"]
    if type(status) is not str:
        raise ValueError("public status type differs")
    empty = (
        row["core"] is None and type(row["cues"]) is list and len(row["cues"]) == 0
        if arm == "scope"
        else row["decision"] is None
    )
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in runner.sparse.previous.TRANSPORT_CODES
            or finish != "transport_error"
            or status != f"transport:{transport}"
            or not empty
        ):
            raise ValueError("public transport evidence differs")
        if policy.is_fatal_transport(transport):
            raise ValueError("fatal transport cannot appear in a complete result")
        return
    if finish == "length":
        if status != "finish_reason:length" or not empty:
            raise ValueError("public length failure differs")
        return
    if finish != "stop":
        raise ValueError("public completion finish differs")
    if status == "ok":
        if arm == "scope":
            _verify_scope(row, item)
        else:
            labels = baseline.OCCURRENCE_DECISIONS if arm == "baseline" else gate.GATE_DECISIONS
            if type(row["decision"]) is not str or row["decision"] not in labels:
                raise ValueError("public decision enum differs")
    elif status not in (_SCOPE_FAILURES if arm == "scope" else _DECISION_FAILURES) or not empty:
        # `response_type_invalid` is also impossible for a stopped completion:
        # the private evidence contract accepts only string 'raw' in this case.
        raise ValueError("public decode failure differs")


def _verify_public(public, protocol_sha, items, plan):
    if (
        type(public) is not dict
        or set(public) != _HEADER
        or public["protocol_sha256"] != protocol_sha
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["complete"] is not True
        or public["runtime_final_attested"] is not True
        or any(
            type(public[field]) is not int or public[field] != PLANNED
            for field in ("planned_calls", "attempted_calls")
        )
        or type(public["rows"]) is not list
        or len(public["rows"]) != PLANNED
        or type(public["summary"]) is not dict
    ):
        raise ValueError("public result completeness, counters or attestation differs")
    indexed = {item["id"]: item for item in items}
    rows = public["rows"]
    for row, (spec, *_) in zip(rows, plan, strict=True):
        _verify_row(row, spec, indexed[spec["item_id"]])
    if not policy.is_complete(rows, public["runtime_final_attested"], planned_slots=PLANNED):
        raise ValueError("public reviewed completion policy differs")
    recomputed = summarize(items, rows)
    if not _same(public["summary"], recomputed):
        raise ValueError("public recomputed scope summary differs")
    return {
        "cohort_count": len(items),
        "planned_calls": len(plan),
        "attempted_calls": len(rows),
        "status_counts_by_arm": {
            arm: dict(sorted(Counter(row["status"] for row in rows if row["arm"] == arm).items()))
            for arm in ARMS
        },
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "public_evidence_scope": (
            "frozen source-only requests and reported decisions/spans/metrics reproduced; optional "
            "private replay checks recorded response bytes and metadata consistency only; it does "
            "not retokenize requests, remeasure latency or independently attest historical runtime; "
            "public hashes alone cannot authenticate original response bytes"
        ),
    }


def audit(result_path: Path, *, private_dir: Path | None = None) -> dict:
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
        _, items, plan = context
        indexed = {item["id"]: item for item in items}
        source_auditor.verify_complete_private(
            private_dir,
            public,
            plan,
            lambda spec, record, digest: runner.interpret(
                spec, record, digest, indexed[spec["item_id"]]
            ),
            lambda rows: summarize(items, rows),
        )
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
