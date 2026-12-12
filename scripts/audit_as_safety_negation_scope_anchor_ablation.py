"""Offline audit of a paired, fixed-span presence diagnostic with anchor ablation.

Regenerate both requests, verify the only pairwise prompt difference is the
explicit event anchor/core block, validate normalized outcomes and recompute
fixed-denominator metrics. Optional private replay verifies recorded bytes,
not another model call or independent runtime/latency attestation.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_anchor_ablation as contract
from experiments.as_safety_v2 import negation_scope_oracle as oracle_contract
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import audit_as_safety_negation_scope_ids as artifact
from scripts import audit_as_safety_negation_scope_oracle as oracle_auditor
from scripts import run_as_safety_negation_scope_anchor_ablation as runner
from scripts import run_as_safety_negation_scope_oracle as oracle
from scripts import run_as_safety_sparse_ablation as sparse

ARMS = ("anchor_present", "anchor_absent")
PLANNED = 44
ORACLE_FIXTURE_SHA = "e3a629d79d3fc5e596cf45e86eead2d2f6996e819bb5c12c75c991a371912692"
ORACLE_PROTOCOL_SHA = "1192fc37108f2bf4a5f7141bf1b1f526d5072453d68bd643aabb6f158f8ae197"
ORACLE_RESULT_SHA = "f04b7df9a048f71ded58e7f4e18263e795de1b1ae6ceaf21378779f77c1f93da"
_SPAN_FIELDS = ("clause_index", "start", "end", "quote")
_HEADER = {
    "protocol_sha256",
    "model_sha256",
    "oracle_fixture_sha256",
    "oracle_result_sha256",
    "complete",
    "runtime_final_attested",
    "planned_calls",
    "attempted_calls",
    "attested_calls",
    "unattested_attempt",
    "rows",
    "summary",
}
_META = {"input_tokens", "elapsed_seconds", "finish_reason", "transport_error", "evidence_sha256"}
_DECODE_FAILURES = {
    "invalid_json",
    "duplicate_key",
    "nonfinite_number",
    "response_type_invalid",
    "oracle_labels_fields_invalid",
    "oracle_label_value_invalid",
}


def _same(left, right):
    # Reject bool/int coercion and preserve the intentionally fixed order.
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _verify_cohort(items):
    fixture, fixture_sha = artifact._canonical_file(oracle.FIXTURE)
    _, protocol_sha = artifact._canonical_file(oracle.PROTOCOL)
    _, result_sha = artifact._canonical_file(oracle.RESULT)
    if (fixture_sha, protocol_sha, result_sha) != (
        ORACLE_FIXTURE_SHA,
        ORACLE_PROTOCOL_SHA,
        ORACLE_RESULT_SHA,
    ):
        raise ValueError("anchor ablation prior Oracle artifact differs")
    if not _same(items, fixture["items"]):
        raise ValueError("anchor ablation fixed candidate cohort differs")
    oracle_auditor._verify_cohort(items)
    return fixture_sha, result_sha


def _projection(item):
    return {
        "message": item["message"],
        "coordinate": item["coordinate"],
        "core": {key: item["core"][key] for key in _SPAN_FIELDS},
        "candidates": [
            {"id": cand["id"], **{key: cand[key] for key in _SPAN_FIELDS}}
            for cand in item["candidates"]
        ],
    }


def _line(span):
    return f"[{span['clause_index']}:{span['start']}-{span['end']}] " + json.dumps(
        span["quote"], ensure_ascii=False
    )


def _expected_requests(item):
    """Independently render the controlled deletion using the frozen Oracle question."""
    wire = _projection(item)
    clauses = split_clauses(wire["message"])
    clause, start, end = wire["coordinate"]
    numbered = "\n".join(f"{i}. {part}" for i, part in enumerate(clauses, 1))
    source = f"번호 문장:\n{numbered}\n\n"
    block = (
        f"고정 원문 후보 [문장 {clause}, 시작 {start}, 끝 {end}]: "
        f"{clauses[clause - 1][start:end]}\n\n"
        "지정된 사건 핵심 [문장:시작-끝] 구절:\n"
        f"{_line(wire['core'])}\n\n"
    )
    old_messages, fmt = oracle_contract.build_request("presence", **wire)
    old_content = old_messages[1]["content"]
    expected_start = (
        source
        + block
        + "판별할 원문 후보 (ID [문장:시작-끝] 구절):\n"
        + "\n".join(f"{cand['id']} {_line(cand)}" for cand in wire["candidates"])
        + "\n\n"
    )
    if not old_content.startswith(expected_start):
        raise ValueError("frozen Oracle prompt prefix differs")
    suffix = old_content.removeprefix(source + block)
    old_instruction = "다른 사건이나 별개 고장의 발생 상태를 표현한 실제 단서도 단서입니다."
    if suffix.count(old_instruction) != 1:
        raise ValueError("frozen Oracle prompt instruction differs")
    suffix = suffix.replace(
        old_instruction, "어떤 사건이나 별개 고장의 발생 상태를 표현한 실제 단서도 단서입니다."
    )
    return {
        arm: (
            [
                {
                    "role": "system",
                    "content": "A/S 원문을 읽고 제시된 모든 단서 후보 각각에 대해 지정된 진단만 수행하세요.",
                },
                {
                    "role": "user",
                    "content": source + (block if arm == "anchor_present" else "") + suffix,
                },
            ],
            fmt,
        )
        for arm in ARMS
    }


def _independent_plan(items):
    for index, item in enumerate(items):
        inventory_digest = runner.base.digest(_projection(item))
        expected = _expected_requests(item)
        for offset in range(2):
            arm = ARMS[(index + offset) % 2]
            messages, fmt = expected[arm]
            yield (
                {
                    "item_id": item["item_id"],
                    "arm": arm,
                    "inventory_sha256": inventory_digest,
                    "request_sha256": runner.base.digest([messages, fmt]),
                },
                messages,
                fmt,
            )


def _verify_row(row, spec, item):
    if (
        type(row) is not dict
        or set(row) != set(spec) | _META | {"status", "labels"}
        or not _same({key: row[key] for key in spec}, spec)
        or not all(
            artifact._sha(row[k]) for k in ("inventory_sha256", "request_sha256", "evidence_sha256")
        )
        or type(row["input_tokens"]) is not int
        or not 0 < row["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
    ):
        raise ValueError("public anchor row metadata differs")
    elapsed, status, finish, transport = (
        row["elapsed_seconds"],
        row["status"],
        row["finish_reason"],
        row["transport_error"],
    )
    if (
        type(elapsed) not in (int, float)
        or not 0 <= elapsed <= sparse.MAX_SECONDS
        or not math.isfinite(elapsed)
        or type(status) is not str
        or type(row["labels"]) is not dict
    ):
        raise ValueError("public anchor outcome metadata differs")
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in sparse.previous.TRANSPORT_CODES
            or finish != "transport_error"
            or status != f"transport:{transport}"
            or row["labels"]
            or policy.is_fatal_transport(transport)
        ):
            raise ValueError("public anchor transport differs")
    elif finish == "length":
        if status != "finish_reason:length" or row["labels"]:
            raise ValueError("public anchor length failure differs")
    elif finish != "stop":
        raise ValueError("public anchor finish reason differs")
    elif status == "ok":
        raw = runner.base.bytes_json({"labels": row["labels"]}).decode("utf-8")
        actual = contract.decode(spec["arm"], raw, **_projection(item))
        if actual["status"] != "ok" or not _same(
            actual, {"status": status, "labels": row["labels"]}
        ):
            raise ValueError("public anchor normalized outcome differs")
    elif status not in _DECODE_FAILURES or row["labels"]:
        raise ValueError("public anchor decode failure differs")


def _verify_public(public):
    protocol_sha = runner.check()
    items = runner.items()
    fixture_sha, oracle_result_sha = _verify_cohort(items)
    if (
        type(public) is not dict
        or set(public) != _HEADER
        or public["protocol_sha256"] != protocol_sha
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["oracle_fixture_sha256"] != fixture_sha
        or public["oracle_result_sha256"] != oracle_result_sha
        or public["complete"] is not True
        or public["runtime_final_attested"] is not True
        or public["unattested_attempt"] is not None
        or any(
            type(public[k]) is not int or public[k] != PLANNED
            for k in ("planned_calls", "attempted_calls", "attested_calls")
        )
        or type(public["rows"]) is not list
        or len(public["rows"]) != PLANNED
    ):
        raise ValueError("public anchor identity/completeness differs")
    indexed = {item["item_id"]: item for item in items}
    independent = tuple(_independent_plan(items))
    if len(independent) != PLANNED or not _same(independent, tuple(runner.plan())):
        raise ValueError("independently regenerated anchor plan differs")
    for row, (spec, *_) in zip(public["rows"], independent, strict=True):
        _verify_row(row, spec, indexed[spec["item_id"]])
    if len({row["evidence_sha256"] for row in public["rows"]}) != PLANNED:
        raise ValueError("public anchor evidence digest duplicated")
    if not policy.is_complete(
        public["rows"], public["runtime_final_attested"], planned_slots=PLANNED
    ):
        raise ValueError("public anchor completion policy differs")
    if not _same(public["summary"], runner.summarize(public["rows"])):
        raise ValueError("public anchor recomputed summary differs")
    return protocol_sha, fixture_sha, oracle_result_sha


def audit(result_path: Path, *, private_dir: Path | None = None) -> dict:
    public, digest = artifact._canonical_file(Path(result_path))
    protocol_sha, fixture_sha, oracle_result_sha = _verify_public(public)
    if private_dir is not None:
        guard_result_path(private_dir, result_path)
        if not _same(public, runner.replay(private_dir)):
            raise ValueError("anchor private evidence differs")
    statuses = Counter(row["arm"] + ":" + row["status"] for row in public["rows"])
    return {
        "public_result_sha256": digest,
        "protocol_sha256": protocol_sha,
        "oracle_fixture_sha256": fixture_sha,
        "oracle_result_sha256": oracle_result_sha,
        "private_replay_verified": private_dir is not None,
        "actual_attempted_calls": public["attempted_calls"],
        "status_counts": dict(sorted(statuses.items())),
        "summary_sha256": runner.base.sha(runner.base.bytes_json(public["summary"])),
        "public_evidence_scope": "fixed exposed Oracle cohort, paired controlled anchor/core deletion, normalized outputs and summary; private replay checks recorded bytes, not independent model/tokenizer/latency attestation",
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
