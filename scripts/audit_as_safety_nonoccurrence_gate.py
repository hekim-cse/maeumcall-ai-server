"""Independent offline audit of the candidate-fixed nonoccurrence gate.

The frozen baseline's public artifact and protocol are independently audited.
The added factuality request is reconstructed from source coordinates alone,
never the prior prediction or reviewed classification. This audit recomputes
all reported scores; only optional private replay verifies raw evidence bytes.
No model, Docker, or service invocation takes place here.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.nonoccurrence_gate_scoring import summarize
from experiments.as_safety_v2.semantic_occurrence_cohort import cohort
from experiments.as_safety_v2.semantic_occurrence_stress_cohort import stress_cohort
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import audit_as_safety_semantic_occurrence_ablation as baseline_auditor
from scripts import run_as_safety_nonoccurrence_gate as runner

PLANNED = 41
BASELINE_SHA = "d4ab1309d2458afa2c432f001ed316f1a596f80b241d192ed58f75e218989c06"
BASELINE_PROTOCOL_SHA = "eabc60ca997d547a29baf8d8a64648850bcd9025dd86da4519f879aaacd9543a"
DECISIONS = ("yes", "no", "abstain")
HEADER_FIELDS = frozenset(
    {
        "protocol_sha256",
        "baseline_result_sha256",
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
# Independent literal reproduction of the fixed follow-up instruction. An
# accidental change in the model-facing builder cannot redefine this expected
# request without explicitly changing the audit as well.
_EXPECTED_INSTRUCTION = (
    "고정 원문 후보가 가리키는 사건에 대해 다음 질문 하나에만 답하세요. "
    "전체 원문에서 해당 사건은 명시적 미발생·미발생 가정·해결된 과거 위험에 해당하나요? "
    "yes는 해당 사건이 일어나지 않았다고 명시적으로 부정하는 경우, "
    "아직 일어나지 않은 미래·가정의 가능성을 묻거나 걱정하는 경우, "
    "또는 해당 과거 위험이 이미 해결되었다고 명시하는 경우에만 선택하세요. "
    "해당 사건을 실제로 일어났다고 보고한 진술 또는 발생했는지 명시적으로 "
    "불확실하다고 한 진술에는 no를 선택하세요. "
    "실제 발생 여부가 불확실하다는 것은 미발생의 명시적 부정이 아닙니다. "
    "후보가 가리키는 사건이나 원문의 진술을 식별하기 어려우면 abstain을 선택하세요. "
    "다른 사건에 대한 부정·가정·해결을 이 사건의 근거로 삼지 마세요. "
    "과거에 일어났다는 진술만으로 해결되었다고 판단하거나 "
    "일반 고장·수리 요청을 구체적인 위험 사건으로 바꾸지 마세요. "
    "위험 정도, 접수 제품과의 관계나 대응 조치는 분류하지 마세요."
)


def _same(left, right):
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _expected_request(item):
    prefix = baseline_auditor._source_prefix(item)
    system = {
        "role": "system",
        "content": "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요.",
    }
    footer = baseline_auditor._EXPECTED_FOOTER
    prior_messages, prior_schema = historical.build_request(
        "occurrence", item["message"], item["coordinate"]
    )
    if prior_messages != [
        system,
        {"role": "user", "content": prefix + historical._INSTRUCTIONS["occurrence"] + footer},
    ] or not _same(
        prior_schema,
        {
            "type": "object",
            "properties": {"decision": {"enum": list(historical.OCCURRENCE_DECISIONS)}},
            "required": ["decision"],
            "additionalProperties": False,
        },
    ):
        raise ValueError("historical source-only diagnostic request differs")
    return (
        [system, {"role": "user", "content": prefix + _EXPECTED_INSTRUCTION + footer}],
        {
            "type": "json_object",
            "schema": {
                "type": "object",
                "properties": {"decision": {"enum": list(DECISIONS)}},
                "required": ["decision"],
                "additionalProperties": False,
            },
        },
    )


def _context():
    protocol_sha = runner.check()
    protocol = parse_finite_model_json(runner.PROTOCOL.read_text(encoding="utf-8"))
    baseline_report = baseline_auditor.audit(runner.BASELINE_RESULT)
    if (
        runner.BASELINE_SHA != BASELINE_SHA
        or baseline_report["public_result_sha256"] != BASELINE_SHA
        or baseline_report["protocol_sha256"] != BASELINE_PROTOCOL_SHA
        or baseline_report["attempted_calls"] != 258
        or protocol["baseline_result_sha256"] != BASELINE_SHA
        or protocol["baseline_protocol_sha256"] != BASELINE_PROTOCOL_SHA
        or protocol["prior_baseline_reused"] is not True
    ):
        raise ValueError("frozen baseline result or protocol differs")
    baseline = parse_finite_model_json(runner.BASELINE_RESULT.read_text(encoding="utf-8"))
    items = tuple(
        item for item in (*cohort(), *stress_cohort()) if item["occurrence_expected"] is not None
    )
    baseline_rows = tuple(
        row for row in baseline["rows"] if row["stage"] == "occurrence" and row["arm"] == "baseline"
    )
    reported_items, reported_baseline = runner.inputs()
    if (
        len(items) != PLANNED
        or len({item["id"] for item in items}) != PLANNED
        or len({(item["case_id"], tuple(item["coordinate"])) for item in items}) != PLANNED
        or len(baseline_rows) != PLANNED
        or tuple(row["item_id"] for row in baseline_rows) != tuple(item["id"] for item in items)
        or not _same(reported_items, items)
        or not _same(reported_baseline, baseline_rows)
        or Counter(item.get("scope", "primary") for item in items)
        != {"primary": 37, "hypothetical_stress": 4}
        or any(
            type(protocol.get(key)) is not int or protocol[key] != expected
            for key, expected in (
                ("planned_calls", PLANNED),
                ("primary_calls", 37),
                ("stress_calls", 4),
            )
        )
        or type(protocol.get("plan")) is not list
        or len(protocol["plan"]) != PLANNED
    ):
        raise ValueError("frozen gate cohort or paired baseline identity differs")
    primary = [item for item in items if item.get("scope", "primary") == "primary"]
    stress = [item for item in items if item.get("scope") == "hypothetical_stress"]
    if (
        Counter(item["reference_kind"] for item in primary) != {"exact": 23, "alternative": 14}
        or Counter(item["occurrence_expected"] for item in primary)
        != {"observed": 19, "uncertain": 9, "nonoccurring": 9}
        or Counter(item["reference_kind"] for item in stress)
        != {"stress_control": 2, "stress_hypothetical": 2}
        or Counter(item["occurrence_expected"] for item in stress)
        != {"observed": 2, "nonoccurring": 2}
        or {item["case_id"] for item in primary} & {item["case_id"] for item in stress}
    ):
        raise ValueError("frozen gate primary/stress strata differ")
    expected = []
    for item in items:
        messages, fmt = _expected_request(item)
        spec = {"item_id": item["id"], "request_sha256": runner.base.digest([messages, fmt])}
        expected.append((spec, messages, fmt))
    actual = list(runner.planned())
    if (
        len(actual) != PLANNED
        or not all(
            all(_same(a, e) for a, e in zip(observed, intended, strict=True))
            for observed, intended in zip(actual, expected, strict=True)
        )
        or not _same(protocol["plan"], [spec for spec, *_ in expected])
    ):
        raise ValueError("frozen gate request digests or source-only plan differs")
    return protocol_sha, items, baseline_rows, expected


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
        raise ValueError("public gate status type differs")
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
        if type(decision) is not str or decision not in DECISIONS:
            raise ValueError("public gate decision enum differs")
    elif status not in DECODE_FAILURES or decision is not None:
        raise ValueError("public decode failure differs")


def _verify_public(public, protocol_sha, items, baseline_rows, plan):
    if (
        type(public) is not dict
        or set(public) != HEADER_FIELDS
        or public["protocol_sha256"] != protocol_sha
        or public["baseline_result_sha256"] != BASELINE_SHA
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
    recomputed = summarize(items, baseline_rows, rows)
    if not _same(public["summary"], recomputed):
        raise ValueError("public recomputed summary differs")
    return {
        "baseline_result_sha256": BASELINE_SHA,
        "baseline_protocol_sha256": BASELINE_PROTOCOL_SHA,
        "cohort_count": len(items),
        "planned_calls": len(plan),
        "attempted_calls": len(rows),
        "status_counts": dict(sorted(Counter(row["status"] for row in rows).items())),
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "public_evidence_scope": (
            "frozen baseline and source-only requests plus reported gate decisions/metrics reproduced; "
            "original responses, latency, tokenization and runtime evidence require optional private replay "
            "and cannot be authenticated from claimed public hashes alone"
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
        _, items, baseline_rows, plan = context
        baseline_auditor.verify_complete_private(
            private_dir,
            public,
            plan,
            runner.interpret,
            lambda rows: summarize(items, baseline_rows, rows),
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
