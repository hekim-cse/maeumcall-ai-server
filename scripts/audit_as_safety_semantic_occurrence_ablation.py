"""Offline public audit of the frozen label/format and occurrence ablation.

A public audit reproduces source-only messages, actual response-format hashes,
arm order, metadata and metrics. The original model response, timings, token
counts and runtime attestations are not independently authenticated by claimed
public hashes. Optional private replay reconstructs the exact published bytes.
No model, Docker, or service invocation occurs in this module.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as baseline
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_occurrence_ablation_scoring import summarize
from experiments.as_safety_v2.semantic_occurrence_cohort import cohort
from experiments.as_safety_v2.semantic_occurrence_stress_cohort import stress_cohort
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_semantic_occurrence_ablation as runner

PLANNED = 258
ARMS = {
    "semantic": ("baseline", "wording", "enum_reverse", "json_only"),
    "occurrence": ("baseline", "contrast"),
}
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
        "arm",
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
DECODE_FAILURES = frozenset(
    {
        "invalid_json",
        "duplicate_key",
        "nonfinite_number",
        "decision_fields_invalid",
        "decision_value_invalid",
    }
)
# Independently encode the exact generic addition fixed by the live protocol.
# Request audits must catch a change in the runtime builder, not derive their
# expected suffix from that same builder's current output.
_EXPECTED_CONTRAST = (
    "해당 위험 사건 자체를 실제로 일어났다고 보고한 진술과, "
    "일어나지 않았다고 명시한 부정·발생하지 않은 가정·해결됐다고 명시한 과거 위험을 "
    "구별하세요. 전자는 observed, 후자는 nonoccurring입니다. "
    "과거 발생을 보고했다는 이유만으로 이미 해결된 위험이라고 판단하지 마세요. "
    "해당 사건의 실제 발생 여부가 명시적으로 불확실하면 uncertain이고, "
    "원문에서 해당 사건이나 발생 상태를 확인하기 어려우면 abstain입니다."
)
_EXPECTED_FOOTER = (
    " 새 구절을 만들거나 후보 경계를 수정하지 마세요. "
    'JSON 객체 {"decision": 지정된 분류값}만 반환하세요.'
)


def _same(left, right):
    """Compare serialized objects so bool/int substitutions cannot pass."""
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _source_prefix(item):
    coordinate = item["coordinate"]
    if (
        type(coordinate) is not list
        or len(coordinate) != 3
        or any(type(value) is not int for value in coordinate)
    ):
        raise ValueError("frozen candidate coordinate type differs")
    clause, start, end = coordinate
    clauses = split_clauses(item["message"])
    if (
        not 1 <= clause <= len(clauses)
        or not 0 <= start < end <= len(clauses[clause - 1])
        or not item["quote"].strip()
        or clauses[clause - 1][start:end] != item["quote"]
    ):
        raise ValueError("frozen candidate provenance differs")
    numbered = "\n".join(f"{i}. {part}" for i, part in enumerate(clauses, 1))
    return (
        f"번호 문장:\n{numbered}\n\n"
        f"고정 원문 후보 [문장 {clause}, 시작 {start}, 끝 {end}]: {item['quote']}\n\n"
    )


def _expected_request(stage, arm, item):
    prefix = _source_prefix(item)
    messages, schema = baseline.build_request(stage, item["message"], item["coordinate"])
    system = {
        "role": "system",
        "content": "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요.",
    }
    instruction = baseline._INSTRUCTIONS[stage]
    options = list(baseline.OPTIONS[stage])
    expected_schema = {
        "type": "object",
        "properties": {"decision": {"enum": options}},
        "required": ["decision"],
        "additionalProperties": False,
    }
    if messages != [
        system,
        {"role": "user", "content": prefix + instruction + _EXPECTED_FOOTER},
    ] or not _same(schema, expected_schema):
        raise ValueError("historical source-only diagnostic request differs")
    if arm == "wording":
        # Change exactly the English classification tokens in instruction,
        # not the source quote even if label-like literals occur there.
        instruction = (
            instruction.replace("insufficient", "불충분")
            .replace("sufficient", "충분")
            .replace("abstain", "보류")
        )
        expected_schema["properties"]["decision"]["enum"] = ["충분", "불충분", "보류"]
    elif arm == "enum_reverse":
        expected_schema["properties"]["decision"]["enum"] = list(reversed(options))
    elif arm == "contrast":
        instruction += " " + _EXPECTED_CONTRAST
    expected_messages = [
        system,
        {"role": "user", "content": prefix + instruction + _EXPECTED_FOOTER},
    ]
    fmt = {"type": "json_object"}
    if arm != "json_only":
        fmt["schema"] = expected_schema
    return expected_messages, fmt


def _context():
    protocol_sha = runner.check()
    protocol = parse_finite_model_json(runner.PROTOCOL.read_text(encoding="utf-8"))
    prior, stress = cohort(), stress_cohort()
    items = (*prior, *stress)
    if (
        type(protocol) is not dict
        or type(protocol.get("plan")) is not list
        or len(protocol["plan"]) != PLANNED
        or type(protocol.get("planned_calls")) is not int
        or protocol["planned_calls"] != PLANNED
        or type(protocol.get("primary_calls")) is not int
        or protocol["primary_calls"] != 250
        or type(protocol.get("stress_calls")) is not int
        or protocol["stress_calls"] != 8
        or len(prior) != 76
        or len(stress) != 4
        or len({item["id"] for item in items}) != 80
        or len({(item["case_id"], tuple(item["coordinate"])) for item in items}) != 80
        or not _same(runner.items(), items)
        or runner.planned_count() != PLANNED
    ):
        raise ValueError("frozen ablation cohort/plan differs")
    if (
        Counter(item["reference_kind"] for item in prior)
        != {
            "exact": 23,
            "alternative": 14,
            "insufficient": 7,
            "reviewed_unresolved": 3,
            "unreviewed_selected": 29,
        }
        or Counter(item["semantic_expected"] for item in prior)
        != {"sufficient": 37, "insufficient": 7, "unresolved": 32}
        or Counter(item["occurrence_expected"] for item in prior)
        != {"observed": 19, "uncertain": 9, "nonoccurring": 9, None: 39}
        or Counter(item["reference_kind"] for item in stress)
        != {"stress_control": 2, "stress_hypothetical": 2}
        or Counter(item["occurrence_expected"] for item in stress)
        != {"observed": 2, "nonoccurring": 2}
        or any(
            item["semantic_expected"] != "unresolved"
            or item["scope"] != "hypothetical_stress"
            or item["selected_in"]
            for item in stress
        )
        or {item["case_id"] for item in prior} & {item["case_id"] for item in stress}
    ):
        raise ValueError("frozen primary/stress cohort strata differ")
    expected = []
    stage_index = dict.fromkeys(ARMS, 0)
    for index, item in enumerate(items):
        expected_id = (
            f"SO{index + 1:03d}" if index < len(prior) else f"HS{index - len(prior) + 1:03d}"
        )
        if item["id"] != expected_id:
            raise ValueError("frozen opaque item order differs")
        _source_prefix(item)
        if index < len(prior) and (
            (item["reference_kind"] in {"exact", "alternative"})
            != (item["occurrence_expected"] is not None)
        ):
            raise ValueError("frozen occurrence eligibility differs")
        stages = ("semantic", "occurrence") if index % 2 == 0 else ("occurrence", "semantic")
        for stage in stages:
            if stage == "semantic" and item["semantic_expected"] == "unresolved":
                continue
            if stage == "occurrence" and item["occurrence_expected"] is None:
                continue
            arms = ARMS[stage]
            offset = stage_index[stage] % len(arms)
            stage_index[stage] += 1
            for arm in arms[offset:] + arms[:offset]:
                messages, fmt = _expected_request(stage, arm, item)
                spec = {
                    "item_id": item["id"],
                    "stage": stage,
                    "arm": arm,
                    "request_sha256": runner.base.digest([messages, fmt]),
                }
                expected.append((spec, messages, fmt))
    identity = [(spec["item_id"], spec["stage"], spec["arm"]) for spec, *_ in expected]
    actual = list(runner.planned())
    if (
        len(expected) != PLANNED
        or len(set(identity)) != PLANNED
        or len(actual) != PLANNED
        or Counter((stage, arm) for _, stage, arm in identity)
        != {
            (stage, arm): 44 if stage == "semantic" else 41
            for stage, arms in ARMS.items()
            for arm in arms
        }
        or not all(
            all(_same(a, e) for a, e in zip(observed, intended, strict=True))
            for observed, intended in zip(actual, expected, strict=True)
        )
        or not _same(protocol["plan"], [spec for spec, *_ in expected])
    ):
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
        # Korean wording outputs are already normalized; all published rows
        # must contain only the original stage-specific label vocabulary.
        if type(decision) is not str or decision not in baseline.OPTIONS[spec["stage"]]:
            raise ValueError("public normalized decision enum differs")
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
            type(public[field]) is not int or public[field] != PLANNED
            for field in ("planned_calls", "attempted_calls")
        )
        or type(public["rows"]) is not list
        or len(public["rows"]) != PLANNED
        or type(public["summary"]) is not dict
    ):
        raise ValueError("public result completeness, counters or attestation differs")
    rows = public["rows"]
    for row, (spec, *_) in zip(rows, plan, strict=True):
        _verify_row(row, spec)
    if not policy.is_complete(rows, public["runtime_final_attested"], planned_slots=PLANNED):
        raise ValueError("public reviewed completion policy differs")
    recomputed = summarize(items, rows)
    if not _same(public["summary"], recomputed):
        raise ValueError("public recomputed summary differs")
    return {
        "cohort_count": len(items),
        "planned_calls": len(plan),
        "attempted_calls": len(rows),
        "status_counts_by_stage_arm": {
            stage: {
                arm: dict(
                    sorted(
                        Counter(
                            row["status"]
                            for row in rows
                            if (row["stage"], row["arm"]) == (stage, arm)
                        ).items()
                    )
                )
                for arm in arms
            }
            for stage, arms in ARMS.items()
        },
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "public_evidence_scope": (
            "frozen source-only request and response format plus reported decisions/metrics reproduced; "
            "original response, latency, tokenization and runtime evidence require optional private replay "
            "and cannot be authenticated from claimed public hashes alone"
        ),
    }


def validate_ready_warmup(warmup) -> None:
    """Require a successful neutral readiness answer before an assessed run.

    The historical runners are byte-pinned; their transport-only readiness
    checks are not retroactively rewritten. A future runner must pin and call
    this stricter check after recording warmup and before assessed requests.
    """
    if (
        type(warmup) is not dict
        or set(warmup) != {"request_sha256", "evidence"}
        or warmup["request_sha256"] != runner.base.digest(runner.base._warmup_request())
    ):
        raise ValueError("private warmup identity differs")
    evidence = warmup["evidence"]
    try:
        status = runner.sparse.evidence_status(evidence)
        if status != "ok":
            raise ValueError("warmup must finish successfully")
        ready = parse_finite_model_json(evidence["raw"])
        if type(ready) is not dict or set(ready) != {"ready"} or ready["ready"] is not True:
            raise ValueError("warmup must return the exact ready acknowledgement")
    except (ValueError, RecursionError) as exc:
        raise ValueError("private warmup readiness differs") from exc


def verify_complete_private(directory, public, plan, interpret, summarize_rows) -> None:
    """Reconstruct from one read per evidence file, without historical replay.

    The public result is already structurally validated against ``plan``.
    Hash and parse each numbered record from the *same* byte buffer, then
    verify exact rows and summary. This avoids the old read/hash/read/parse
    race, while preserving the historical record layout and scorer.
    """
    directory = Path(directory)
    count = len(plan)
    expected = {"start.json", "warmup.json", "finish.json"} | {
        f"{i:03}.json" for i in range(1, count + 1)
    }
    policy.validate_evidence_inventory(directory, expected)
    start = parse_finite_model_json((directory / "start.json").read_bytes().decode("utf-8"))
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != public["protocol_sha256"]
        or start["model_sha256"] != public["model_sha256"]
        or not runner.sparse._state_valid(start["runtime"])
    ):
        raise ValueError("private start attestation differs")
    warmup = parse_finite_model_json((directory / "warmup.json").read_bytes().decode("utf-8"))
    validate_ready_warmup(warmup)
    finish = parse_finite_model_json((directory / "finish.json").read_bytes().decode("utf-8"))
    runner.validate_finish(finish, count, start["runtime"], count)
    rows = []
    for i, (spec, *_) in enumerate(plan, 1):
        raw = (directory / f"{i:03}.json").read_bytes()
        record = parse_finite_model_json(raw.decode("utf-8"))
        rows.append(interpret(spec, record, runner.base.sha(raw)))
    if (
        not policy.is_complete(rows, True, planned_slots=count)
        or not _same(rows, public["rows"])
        or not _same(summarize_rows(rows), public["summary"])
    ):
        raise ValueError("private replay and public result bytes differ")


def audit(result_path: Path, *, private_dir: Path | None = None) -> dict:
    """Audit the published bytes and optionally reconstruct from private evidence."""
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
        verify_complete_private(
            private_dir, public, plan, runner.interpret, lambda rows: summarize(items, rows)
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
