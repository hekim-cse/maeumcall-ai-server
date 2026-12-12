"""Independent offline audit of compact and group-aware scope candidate results.

Regenerate bounded candidate plans, verify each source-only request and the
paired selection/occurrence metrics. Optional private replay checks recorded
response bytes and metadata consistency, not independent latency, tokenizer or
historical runtime measurements. No model or Docker calls occur.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_group_ids as group_ids
from experiments.as_safety_v2 import negation_scope_ids as ids
from experiments.as_safety_v2.negation_scope_candidate_scoring_v2 import summarize_id_occurrence
from experiments.as_safety_v2.negation_scope_candidates_v2 import generate_scope_candidates
from experiments.as_safety_v2.negation_scope_cohort import cohort, regression_cohort
from experiments.as_safety_v2.negation_scope_pruning import prune_scope_candidates
from experiments.as_safety_v2.negation_scope_pruning_scoring import (
    summarize_pruning,
    summarize_selection_groups,
)
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import audit_as_safety_negation_scope_ids as wide_auditor
from scripts import audit_as_safety_semantic_occurrence_ablation as source_auditor
from scripts import run_as_safety_negation_scope_pruning as runner

PLANNED = 52
ARMS = ("compact", "grouped")
SELECTED = "cue_aware_grouping_e8_c16"
WIDE_SHA = "da667784842d2b628d751ea92668fa6d087894376c3f4c7553af88c31600c917"
WIDE_PROTOCOL_SHA = "f8ea0adac0f16536c7e45c3a27b81006492bec3494e4fff8d3fbeb510342427a"
SCALAR_SHA = wide_auditor.PREVIOUS_SHA
CONFIGS = {"wide": None} | {
    f"{strategy}_e{e}_c{c}": (strategy, e, c)
    for strategy in ("original_rank", "cue_aware_grouping")
    for e, c in ((8, 16), (16, 32))
}
HEADER = {
    "protocol_sha256",
    "model_sha256",
    "coverage_sha256",
    "previous_wide_result_sha256",
    "previous_scalar_result_sha256",
    "complete",
    "runtime_final_attested",
    "planned_calls",
    "attempted_calls",
    "rows",
    "summary",
}
ROW = {
    "item_id",
    "arm",
    "inventory_sha256",
    "request_sha256",
    "status",
    "core",
    "cues",
    "group_status",
    "input_tokens",
    "elapsed_seconds",
    "finish_reason",
    "transport_error",
    "evidence_sha256",
}
DECODE_FAILURES = wide_auditor.DECODE_FAILURES
_GROUP_ERROR_STATUS = {
    "duplicate_group": "scope_cue_duplicate",
    "group_id_invalid": "scope_cue_id_invalid",
    "cue_group_mismatch": "scope_cue_id_invalid",
    "group_fields_invalid": "scope_cue_fields_invalid",
}


def _same(left, right):
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _objective(config, summary):
    metrics = summary["modes"][config]["fresh"]
    counts = metrics["candidate_counts"]["per_event_request"]
    return (
        metrics["group_feasibility"]["joint_retained_all_required_group_feasible"]["numerator"],
        metrics["all_required"]["event"]["retained_all_required"]["numerator"],
        -(counts["core"]["retained"]["total"] + counts["cues"]["retained"]["total"]),
    )


def _regenerate_coverage(items):
    all_plans = {}
    for config, setting in CONFIGS.items():
        if setting is None:
            plans = {
                item["id"]: generate_scope_candidates(
                    item["message"], item["coordinate"], mode="morphology"
                )
                for item in items
            }
        else:
            strategy, e, c = setting
            plans = {
                item["id"]: prune_scope_candidates(
                    item["message"],
                    item["coordinate"],
                    strategy=strategy,
                    max_core_candidates=e,
                    max_cue_candidates=c,
                )
                for item in items
            }
        all_plans[config] = plans
    summary = summarize_pruning(items, all_plans)
    if max((c for c in CONFIGS if c != "wide"), key=lambda c: _objective(c, summary)) != SELECTED:
        raise ValueError("fixed pruning configuration objective differs")
    expected = {
        "scope": "exposed_development_source_only_no_model_calls",
        "configurations": {k: list(v) if v else None for k, v in CONFIGS.items()},
        "source_pins": {key: sha for key, (_, sha) in runner.wide.prior.PINS.items()},
        "inventory_sha256": {
            config: {iid: runner.base.digest(asdict(plan)) for iid, plan in plans.items()}
            for config, plans in all_plans.items()
        },
        "selected_config": SELECTED,
        "selection_reason": "max group-feasible complete retained exact coverage, then complete retained coverage, then smaller list count; fixed exposed development comparison",
        "summary": summary,
    }
    published, coverage_sha = wide_auditor._canonical_file(runner.COVERAGE)
    if not _same(expected, published):
        raise ValueError("public pruning coverage or inventory digest differs")
    return all_plans[SELECTED], coverage_sha


def _wire_request(arm, item, plan):
    # Use the independent old wire construction for this same compact list.
    messages, fmt = wide_auditor._wire_request(item, plan.inventory)
    if arm == "compact":
        return messages, fmt
    if arm != "grouped":
        raise ValueError("unknown pruning arm")
    membership = defaultdict(list)
    for candidate in plan.inventory.cues:
        membership[plan.cue_groups[candidate.id]].append(candidate)
    ordered = sorted(membership, key=lambda gid: int(gid[1:]))

    def choices(candidates):
        return (
            "\n".join(
                f"{c.id} [{c.clause_index}:{c.start}-{c.end}] "
                + json.dumps(c.quote, ensure_ascii=False)
                for c in candidates
            )
            or "(후보 없음)"
        )

    lines = (
        "\n".join(f"그룹 {gid}:\n" + choices(membership[gid]) for gid in ordered) or "(후보 없음)"
    )
    prefix = source_auditor._source_prefix(item)
    flat_suffix = "cue 객체는 cue_id, kind, relation입니다. 동일 cue_id를 중복 선택하지 마세요."
    if not ids._INSTRUCTION.endswith(flat_suffix):
        raise ValueError("fixed flat instruction suffix differs")
    messages[1]["content"] = (
        prefix
        + "사건 핵심 후보 (ID [문장:시작-끝] 구절):\n"
        + choices(plan.inventory.core)
        + "\n\n전체 원문 단서 그룹 (G ID와 소속 C ID [문장:시작-끝] 구절):\n"
        + lines
        + "\n\n"
        + ids._INSTRUCTION.removesuffix(flat_suffix)
        + group_ids._GROUP_INSTRUCTION
    )
    schema = fmt["schema"]["properties"]["cues"]
    schema["maxItems"] = min(8, len(ordered))
    if ordered:
        cue = schema["items"]
        cue["properties"] = {"group_id": {"enum": ordered}, **cue["properties"]}
        cue["required"] = ["group_id", *cue["required"]]
    return messages, fmt


def _context():
    protocol, protocol_sha = wide_auditor._canonical_file(runner.PROTOCOL)
    if runner.check() != protocol_sha:
        raise ValueError("fixed pruning protocol bytes differ during audit")
    items = (*cohort(), *regression_cohort())
    if (
        len(items) != 26
        or len({item["id"] for item in items}) != 26
        or Counter(item["scope"] for item in items) != {"fresh": 22, "historical_regression": 4}
        or not _same(items, runner.items())
        or runner.CONFIGS != CONFIGS
        or runner.SELECTED != SELECTED
    ):
        raise ValueError("fixed pruning cohort or configuration differs")
    selected, coverage_sha = _regenerate_coverage(items)
    if selected != runner.inventories(SELECTED):
        raise ValueError("fixed selected compact inventory differs")
    wide_result, wide_sha = wide_auditor._canonical_file(runner.WIDE_RESULT)
    wide_report = wide_auditor.audit(runner.WIDE_RESULT)
    scalar, scalar_sha = wide_auditor._canonical_file(runner.wide.PREVIOUS_RESULT)
    if (
        wide_sha != WIDE_SHA
        or wide_report["public_result_sha256"] != WIDE_SHA
        or wide_report["protocol_sha256"] != WIDE_PROTOCOL_SHA
        or wide_report["previous_result_sha256"] != SCALAR_SHA
        or scalar_sha != SCALAR_SHA
        or not _same(wide_result, runner.old_wide_result())
        or not _same(scalar, runner.wide.old_result())
        or protocol.get("coverage_sha256") != coverage_sha
        or protocol.get("previous_wide_result_sha256") != WIDE_SHA
        or protocol.get("previous_wide_protocol_sha256") != WIDE_PROTOCOL_SHA
        or protocol.get("previous_scalar_result_sha256") != SCALAR_SHA
        or protocol.get("selected_config") != SELECTED
        or protocol.get("old_results_reused") is not True
        or any(
            type(protocol.get(key)) is not int or protocol[key] != count
            for key, count in (
                ("planned_calls", 52),
                ("development_calls", 44),
                ("historical_regression_calls", 8),
            )
        )
        or any(
            protocol.get(key) is not False
            for key in ("training_executed", "sealed_data_used", "service_changed")
        )
    ):
        raise ValueError("fixed historical result or protocol counters differ")
    wide_auditor.require_future_dependency_pins(protocol["implementation_pins"])
    baseline = [row for row in scalar["rows"] if row["arm"] == "baseline"]
    if tuple(row["item_id"] for row in baseline) != tuple(item["id"] for item in items):
        raise ValueError("fixed baseline item order differs")
    plan = []
    for index, item in enumerate(items):
        candidate_plan = selected[item["id"]]
        for offset in range(2):
            arm = ARMS[(index + offset) % 2]
            messages, fmt = _wire_request(arm, item, candidate_plan)
            if not _same(
                (messages, fmt),
                group_ids.build_request(
                    arm,
                    item["message"],
                    item["coordinate"],
                    candidate_plan.inventory,
                    candidate_plan.cue_groups,
                ),
            ):
                raise ValueError("source-only pruning wire request differs")
            plan.append(
                (
                    {
                        "item_id": item["id"],
                        "arm": arm,
                        "inventory_sha256": runner.base.digest(asdict(candidate_plan)),
                        "request_sha256": runner.base.digest([messages, fmt]),
                    },
                    messages,
                    fmt,
                )
            )
    if (
        len(plan) != PLANNED
        or not _same(plan, list(runner.planned()))
        or not _same(protocol.get("plan"), [entry[0] for entry in plan])
    ):
        raise ValueError("fixed alternating pruning request plan differs")
    return protocol_sha, coverage_sha, items, selected, baseline, plan


def _verify_scope(row, item, plan):
    inv = plan.inventory
    core, cues = row["core"], row["cues"]
    if type(cues) is not list or len(cues) > min(8, len(inv.cues)):
        raise ValueError("public pruning cue list differs")
    chosen = []
    for cue in cues:
        cid = wide_auditor._visible_id(cue, inv.cues, cue=True)
        payload = {"cue_id": cid, "kind": cue["kind"], "relation": cue["relation"]}
        if row["arm"] == "grouped":
            payload["group_id"] = plan.cue_groups[cid]
        chosen.append(payload)
    raw = {
        "core_id": None if core is None else wide_auditor._visible_id(core, inv.core, cue=False),
        "cues": chosen,
    }
    expected = group_ids.decode(
        row["arm"],
        runner.base.bytes_json(raw).decode("utf-8"),
        item["message"],
        item["coordinate"],
        inv,
        plan.cue_groups,
    )
    if expected["status"] != "ok" or not _same(
        expected, {"status": "ok", "core": core, "cues": cues, "group_status": row["group_status"]}
    ):
        raise ValueError("public pruning span provenance or group status differs")


def _verify_row(row, spec, item, plan):
    if (
        type(row) is not dict
        or set(row) != ROW
        or not _same({key: row[key] for key in spec}, spec)
        or any(
            not wide_auditor._sha(row[key])
            for key in ("request_sha256", "inventory_sha256", "evidence_sha256")
        )
        or type(row["input_tokens"]) is not int
        or not 0 < row["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
    ):
        raise ValueError("public row metadata or request/inventory identity differs")
    elapsed = row["elapsed_seconds"]
    if (
        type(elapsed) not in (int, float)
        or not 0 <= elapsed <= runner.sparse.MAX_SECONDS
        or not math.isfinite(elapsed)
    ):
        raise ValueError("public latency differs")
    status, group_status, finish, transport = (
        row["status"],
        row["group_status"],
        row["finish_reason"],
        row["transport_error"],
    )
    if (
        type(status) is not str
        or type(group_status) is not str
        or group_status not in group_ids.GROUP_STATUSES
    ):
        raise ValueError("public status or group status type differs")
    empty = row["core"] is None and type(row["cues"]) is list and not row["cues"]
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in runner.sparse.previous.TRANSPORT_CODES
            or finish != "transport_error"
            or status != f"transport:{transport}"
            or not empty
            or group_status != "not_evaluated"
        ):
            raise ValueError("public transport evidence differs")
        if policy.is_fatal_transport(transport):
            raise ValueError("fatal transport cannot appear in a complete result")
    elif finish == "length":
        if status != "finish_reason:length" or not empty or group_status != "not_evaluated":
            raise ValueError("public length failure differs")
    elif finish != "stop":
        raise ValueError("public completion finish differs")
    elif status == "ok":
        _verify_scope(row, item, plan)
    else:
        if status not in DECODE_FAILURES or not empty:
            raise ValueError("public decode failure differs")
        if group_status == "decode_invalid":
            # These two grouped failures are uniquely classified earlier by
            # the group decoder, never an ordinary base-decode failure.
            if row["arm"] == "grouped" and status in (
                "scope_cue_duplicate",
                "scope_cue_fields_invalid",
            ):
                raise ValueError("public group decode error detail differs")
        elif row["arm"] != "grouped" or _GROUP_ERROR_STATUS.get(group_status) != status:
            raise ValueError("public group decode error detail differs")


def _summary(items, selected, baseline, rows):
    result = {}
    for arm in ARMS:
        subset = [row for row in rows if row["arm"] == arm]
        result[arm] = {
            "selection_groups": summarize_selection_groups(
                items, selected, subset, enforce_groups=arm == "grouped"
            ),
            "occurrence": summarize_id_occurrence(items, baseline, subset),
        }
    return result


def _verify_public(public, protocol_sha, coverage_sha, items, selected, baseline, plan):
    if (
        type(public) is not dict
        or set(public) != HEADER
        or public["protocol_sha256"] != protocol_sha
        or public["coverage_sha256"] != coverage_sha
        or public["previous_wide_result_sha256"] != WIDE_SHA
        or public["previous_scalar_result_sha256"] != SCALAR_SHA
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["complete"] is not True
        or public["runtime_final_attested"] is not True
        or any(
            type(public[key]) is not int or public[key] != PLANNED
            for key in ("planned_calls", "attempted_calls")
        )
        or type(public["rows"]) is not list
        or len(public["rows"]) != PLANNED
        or type(public["summary"]) is not dict
    ):
        raise ValueError("public completeness, counters or source identities differ")
    indexed = {item["id"]: item for item in items}
    rows = public["rows"]
    for row, (spec, *_) in zip(rows, plan, strict=True):
        iid = spec["item_id"]
        _verify_row(row, spec, indexed[iid], selected[iid])
    if not policy.is_complete(rows, public["runtime_final_attested"], planned_slots=PLANNED):
        raise ValueError("public completion policy differs")
    recomputed = _summary(items, selected, baseline, rows)
    if not _same(public["summary"], recomputed):
        raise ValueError("public recomputed pruning summary differs")
    return {
        "coverage_sha256": coverage_sha,
        "previous_wide_result_sha256": WIDE_SHA,
        "previous_wide_protocol_sha256": WIDE_PROTOCOL_SHA,
        "previous_scalar_result_sha256": SCALAR_SHA,
        "selected_config": SELECTED,
        "cohort_count": len(items),
        "planned_calls": len(plan),
        "attempted_calls": len(rows),
        "status_counts_by_arm": {
            arm: dict(sorted(Counter(r["status"] for r in rows if r["arm"] == arm).items()))
            for arm in ARMS
        },
        "group_status_counts_by_arm": {
            arm: dict(sorted(Counter(r["group_status"] for r in rows if r["arm"] == arm).items()))
            for arm in ARMS
        },
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "public_evidence_scope": (
            "source-only pruning inventories/group mappings and requests plus reported selection/occurrence metrics "
            "reproduced; optional private replay checks recorded response bytes and metadata consistency only; "
            "does not retokenize, remeasure latency or independently attest historical runtime"
        ),
    }


def _interpret_private(spec, record, digest, indexed, selected):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
    ):
        raise ValueError("private pruning record identity/token differs")
    evidence = record["evidence"]
    status = runner.sparse.evidence_status(evidence)
    iid = spec["item_id"]
    item, p = indexed[iid], selected[iid]
    result = (
        group_ids.decode(
            spec["arm"],
            evidence["raw"],
            item["message"],
            item["coordinate"],
            p.inventory,
            p.cue_groups,
        )
        if status == "ok"
        else {"status": status, "core": None, "cues": [], "group_status": "not_evaluated"}
    )
    row = {
        **spec,
        **result,
        "input_tokens": record["input_tokens"],
        "elapsed_seconds": evidence["elapsed_seconds"],
        "finish_reason": evidence["finish_reason"],
        "transport_error": evidence["transport_error"],
        "evidence_sha256": digest,
    }
    _verify_row(row, spec, item, p)
    return row


def audit(result_path: Path, *, private_dir: Path | None = None) -> dict:
    result_path = Path(result_path)
    public, digest = wide_auditor._canonical_file(result_path)
    context = _context()
    details = _verify_public(public, *context)
    if private_dir is not None:
        guard_result_path(private_dir, result_path)
        _, _, items, selected, baseline, plan = context
        indexed = {item["id"]: item for item in items}
        source_auditor.verify_complete_private(
            private_dir,
            public,
            plan,
            lambda spec, record, sha: _interpret_private(spec, record, sha, indexed, selected),
            lambda rows: _summary(items, selected, baseline, rows),
        )
    return {
        "protocol_sha256": context[0],
        "public_result_sha256": digest,
        "private_replay_verified": private_dir is not None,
        **details,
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
