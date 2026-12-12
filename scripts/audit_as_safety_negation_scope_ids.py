"""Offline audit of source-only candidate generation and fixed-scope ID selection.

Public audit regenerates bounded inventories, wire requests, visible membership
and scores. Optional private replay checks recorded response bytes and metadata
consistency only; it does not retokenize, remeasure elapsed time or separately
recertify historical runtime. No model or Docker invocation occurs.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from collections import Counter
from dataclasses import asdict
from itertools import product
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_ids as ids
from experiments.as_safety_v2.negation_scope_candidate_scoring import (
    selection_availability,
    summarize_coverage,
    summarize_id_occurrence,
)
from experiments.as_safety_v2.negation_scope_candidates import generate_scope_candidates
from experiments.as_safety_v2.negation_scope_cohort import cohort, regression_cohort
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import audit_as_safety_negation_scope as prior_auditor
from scripts import audit_as_safety_semantic_occurrence_ablation as source_auditor
from scripts import run_as_safety_negation_scope_ids as runner

PLANNED = 26
SELECTED = "morphology_w8"
# Not present in the committed v1 manifest's implementation_pins despite a
# transitive import from its scorer. This separate retrospective audit does
# not modify the protocol or convert the omission into a pre-run pin.
SUPPLEMENTAL_DEPENDENCY = "experiments/as_safety_v2/negation_scope_scoring_v2.py"
SUPPLEMENTAL_SHA = "7e8586a5e80c1c7b2a141c22ef9787628e5dbe6aae1aed5a77ddadd01ba7fd5c"
PREREG_COMMIT = "c963267e50bd99d855be1652845fc5428fd4291e"
REQUIRED_FUTURE_DEPENDENCIES = (SUPPLEMENTAL_DEPENDENCY,)
PREVIOUS_SHA = "b28cff40e98c290760f0bf593d7ff3224a9db20d4c54ddca936e6bec147650a0"
PREVIOUS_PROTOCOL_SHA = "ec3bae3a6049843ed91a04420ee118eabec57f4f6122960b44e0698fea886224"
CONFIGS = {
    f"{mode}_w{width}": (mode, width)
    for mode, width in product(("surface", "morphology", "union"), (5, 8))
}
HEADER = {
    "protocol_sha256",
    "model_sha256",
    "coverage_sha256",
    "previous_result_sha256",
    "complete",
    "runtime_final_attested",
    "planned_calls",
    "attempted_calls",
    "rows",
    "summary",
}
ROW = {
    "item_id",
    "request_sha256",
    "inventory_sha256",
    "status",
    "core",
    "cues",
    "input_tokens",
    "elapsed_seconds",
    "finish_reason",
    "transport_error",
    "evidence_sha256",
}
DECODE_FAILURES = {
    "invalid_json",
    "duplicate_key",
    "nonfinite_number",
    "scope_ids_fields_invalid",
    "scope_core_id_invalid",
    "scope_cues_invalid",
    "scope_cue_fields_invalid",
    "scope_cue_id_invalid",
    "scope_cue_kind_invalid",
    "scope_cue_relation_invalid",
    "scope_cue_duplicate",
    "scope_abstain_inconsistent",
}
_SPAN = {"clause_index", "start", "end", "quote"}


def _same(left, right):
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _canonical_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("public artifact must be a regular non-symlink file")
    raw = path.read_bytes()
    value = parse_finite_model_json(raw.decode("utf-8"))
    if raw != runner.base.bytes_json(value):
        raise ValueError("public artifact serialization differs")
    return value, runner.base.sha(raw)


def _dependency_bytes(root, relative):
    path = Path(root) / relative
    if path.is_symlink() or not path.is_file():
        raise ValueError("supplemental scorer dependency must be a regular non-symlink file")
    return path.read_bytes()


def supplemental_dependency_audit():
    """Compare the omitted dependency to its actual preregistration Git blob."""
    current = _dependency_bytes(runner.base.ROOT, SUPPLEMENTAL_DEPENDENCY)
    if runner.base.sha(current) != SUPPLEMENTAL_SHA:
        raise ValueError("supplemental scorer dependency checkout SHA differs")
    try:
        prereg = subprocess.check_output(
            ("git", "show", f"{PREREG_COMMIT}:{SUPPLEMENTAL_DEPENDENCY}"),
            cwd=runner.base.ROOT,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        # A full history is required to establish preregistration blob identity;
        # do not silently claim a Git verification from a shallow checkout.
        raise ValueError("supplemental scorer dependency preregistration blob unavailable") from exc
    if runner.base.sha(prereg) != SUPPLEMENTAL_SHA or prereg != current:
        raise ValueError("supplemental scorer dependency preregistration blob differs")
    protocol, _ = _canonical_file(runner.PROTOCOL)
    if SUPPLEMENTAL_DEPENDENCY in protocol["implementation_pins"]:
        raise ValueError("historical v1 dependency pin claim differs")
    return {
        "path": SUPPLEMENTAL_DEPENDENCY,
        "sha256": SUPPLEMENTAL_SHA,
        "preregistration_commit": PREREG_COMMIT,
        "checkout_matches_preregistration_git_blob": True,
        "included_in_v1_implementation_pins": False,
        "scope": "retrospective dependency audit, not a v1 pre-run protocol pin",
    }


def require_future_dependency_pins(implementation_pins, *, root=None):
    """Require this explicit transitive dependency in a *new* protocol.

    A future runner may change dependency bytes, but must commit its new
    digest before invoking any model. Historical v1 keeps its original bytes.
    """
    root = runner.base.ROOT if root is None else root
    if type(implementation_pins) is not dict:
        raise ValueError("future implementation pins must be an object")
    for relative in REQUIRED_FUTURE_DEPENDENCIES:
        current = runner.base.sha(_dependency_bytes(root, relative))
        if implementation_pins.get(relative) != current:
            raise ValueError("future protocol lacks current scorer dependency pin")


def _wire_request(item, inv):
    prefix = source_auditor._source_prefix(item)

    def choices(group):
        return (
            "\n".join(
                f"{c.id} [{c.clause_index}:{c.start}-{c.end}] "
                + json.dumps(c.quote, ensure_ascii=False)
                for c in group
            )
            or "(후보 없음)"
        )

    messages = [
        {"role": "system", "content": "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요."},
        {
            "role": "user",
            "content": prefix
            + "사건 핵심 후보 (ID [문장:시작-끝] 구절):\n"
            + choices(inv.core)
            + "\n\n전체 원문 단서 후보 (ID [문장:시작-끝] 구절):\n"
            + choices(inv.cues)
            + "\n\n"
            + ids._INSTRUCTION,
        },
    ]
    core_schema = (
        {"anyOf": [{"enum": [c.id for c in inv.core]}, {"type": "null"}]}
        if inv.core
        else {"type": "null"}
    )
    cues_schema = {"type": "array", "minItems": 0, "maxItems": min(8, len(inv.cues))}
    if inv.cues:
        cues_schema["items"] = {
            "type": "object",
            "properties": {
                "cue_id": {"enum": [c.id for c in inv.cues]},
                "kind": {"enum": ["negation", "hypothetical", "uncertainty", "resolved"]},
                "relation": {"enum": ["applies_to_event", "other_event", "unresolved"]},
            },
            "required": ["cue_id", "kind", "relation"],
            "additionalProperties": False,
        }
    return messages, {
        "type": "json_object",
        "schema": {
            "type": "object",
            "properties": {"core_id": core_schema, "cues": cues_schema},
            "required": ["core_id", "cues"],
            "additionalProperties": False,
        },
    }


def _regenerate_coverage(items):
    # Reconstruct all six comparisons from message and fixed coordinate only.
    inventories = {
        config: {
            i["id"]: generate_scope_candidates(
                i["message"],
                i["coordinate"],
                mode=mode,
                max_window_tokens=width,
                max_core_candidates=32,
                max_cue_candidates=80,
            )
            for i in items
        }
        for config, (mode, width) in CONFIGS.items()
    }
    expected = {
        "scope": "already_exposed_fixed_anchor_development_only_no_model_calls",
        "configurations": {
            config: {"mode": mode, "max_window_tokens": width}
            for config, (mode, width) in CONFIGS.items()
        },
        "max_core_candidates": 32,
        "max_cue_candidates": 80,
        "kiwi": {"kiwipiepy": "0.23.2", "model": "0.23.0", "workers": 1},
        "source_pins": {key: sha for key, (_, sha) in runner.prior.PINS.items()},
        "inventory_sha256": {
            config: {iid: runner.base.digest(asdict(inv)) for iid, inv in group.items()}
            for config, group in inventories.items()
        },
        "summary": summarize_coverage(items, inventories),
        "selected_config": SELECTED,
        "selection_reason": "development joint retained coverage highest, morphology and union tie; choose morphology-only without redundant union on this cohort",
    }
    published, digest = _canonical_file(runner.COVERAGE)
    if not _same(expected, published):
        raise ValueError("public candidate coverage or inventory digest differs")
    return inventories[SELECTED], digest


def _context():
    protocol, protocol_sha = _canonical_file(runner.PROTOCOL)
    if runner.check() != protocol_sha:
        raise ValueError("frozen protocol bytes differ during audit")
    items = (*cohort(), *regression_cohort())
    if (
        len(items) != 26
        or len({i["id"] for i in items}) != 26
        or Counter(i["scope"] for i in items) != {"fresh": 22, "historical_regression": 4}
        or not _same(items, runner.items())
        or runner.CONFIGS != CONFIGS
        or runner.SELECTED != SELECTED
    ):
        raise ValueError("fixed cohort or coverage configuration differs")
    inventories, coverage_sha = _regenerate_coverage(items)
    if inventories != runner.inventories(SELECTED):
        raise ValueError("frozen retained inventory differs")
    previous, previous_sha = _canonical_file(runner.PREVIOUS_RESULT)
    previous_report = prior_auditor.audit(runner.PREVIOUS_RESULT)
    if (
        previous_sha != PREVIOUS_SHA
        or previous_report["public_result_sha256"] != previous_sha
        or previous_report["protocol_sha256"] != PREVIOUS_PROTOCOL_SHA
        or not _same(previous, runner.old_result())
        or protocol.get("coverage_sha256") != coverage_sha
        or protocol.get("previous_result_sha256") != previous_sha
        or protocol.get("previous_protocol_sha256") != PREVIOUS_PROTOCOL_SHA
        or protocol.get("selected_config") != SELECTED
        or protocol.get("baseline_reused") is not True
        or any(
            type(protocol.get(k)) is not int or protocol[k] != n
            for k, n in (("planned_calls", 26), ("primary_calls", 22), ("regression_calls", 4))
        )
        or any(
            protocol.get(k) is not False
            for k in ("training_executed", "sealed_data_used", "service_changed")
        )
    ):
        raise ValueError("frozen source result, protocol or counters differ")
    baseline = [row for row in previous["rows"] if row["arm"] == "baseline"]
    if tuple(row["item_id"] for row in baseline) != tuple(i["id"] for i in items):
        raise ValueError("frozen paired baseline IDs or order differ")
    plan = []
    for item in items:
        inv = inventories[item["id"]]
        messages, fmt = _wire_request(item, inv)
        if not _same((messages, fmt), ids.build_request(item["message"], item["coordinate"], inv)):
            raise ValueError("source-only ID wire request differs")
        plan.append(
            (
                {
                    "item_id": item["id"],
                    "request_sha256": runner.base.digest([messages, fmt]),
                    "inventory_sha256": runner.base.digest(asdict(inv)),
                },
                messages,
                fmt,
            )
        )
    if (
        len(plan) != PLANNED
        or not _same(list(runner.planned()), plan)
        or not _same(protocol.get("plan"), [spec for spec, *_ in plan])
    ):
        raise ValueError("frozen request and inventory plan differs")
    return protocol_sha, coverage_sha, items, inventories, baseline, plan


def _coordinate(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _visible_id(span, group, *, cue):
    fields = _SPAN | ({"kind", "relation"} if cue else set())
    if type(span) is not dict or set(span) != fields:
        raise ValueError("public ID span fields differ")
    pos = tuple(span[key] for key in ("clause_index", "start", "end"))
    if any(type(v) is not int for v in pos):
        raise ValueError("public ID span coordinates differ")
    matches = [c for c in group if _coordinate(c) == pos and c.quote == span["quote"]]
    if len(matches) != 1:
        raise ValueError("public ID span not uniquely in visible inventory")
    return matches[0].id


def _verify_scope(row, item, inv):
    core, cues = row["core"], row["cues"]
    if type(cues) is not list or len(cues) > min(8, len(inv.cues)):
        raise ValueError("public ID cue list differs")
    raw = {
        "core_id": None if core is None else _visible_id(core, inv.core, cue=False),
        "cues": [
            {
                "cue_id": _visible_id(cue, inv.cues, cue=True),
                "kind": cue["kind"],
                "relation": cue["relation"],
            }
            for cue in cues
        ],
    }
    expected = ids.decode(
        runner.base.bytes_json(raw).decode("utf-8"), item["message"], item["coordinate"], inv
    )
    if expected["status"] != "ok" or not _same(
        expected, {"status": "ok", "core": core, "cues": cues}
    ):
        raise ValueError("public ID span provenance or relation differs")


def _verify_row(row, spec, item, inv):
    if (
        type(row) is not dict
        or set(row) != ROW
        or not _same({key: row[key] for key in spec}, spec)
        or not _sha(row["request_sha256"])
        or not _sha(row["inventory_sha256"])
        or not _sha(row["evidence_sha256"])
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
    status, finish, transport = row["status"], row["finish_reason"], row["transport_error"]
    if type(status) is not str:
        raise ValueError("public status type differs")
    empty = row["core"] is None and type(row["cues"]) is list and not row["cues"]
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
    elif finish == "length":
        if status != "finish_reason:length" or not empty:
            raise ValueError("public length failure differs")
    elif finish != "stop":
        raise ValueError("public completion finish differs")
    elif status == "ok":
        _verify_scope(row, item, inv)
    elif status not in DECODE_FAILURES or not empty:
        # A stopped completion must have string raw evidence. Response type
        # errors and historical free-quote failures cannot occur in this arm.
        raise ValueError("public decode failure differs")


def _summary(items, inventories, baseline, rows):
    return {
        "selection": selection_availability(items, inventories, rows),
        "occurrence": summarize_id_occurrence(items, baseline, rows),
    }


def _verify_public(public, protocol_sha, coverage_sha, items, inventories, baseline, plan):
    if (
        type(public) is not dict
        or set(public) != HEADER
        or public["protocol_sha256"] != protocol_sha
        or public["coverage_sha256"] != coverage_sha
        or public["previous_result_sha256"] != PREVIOUS_SHA
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["complete"] is not True
        or public["runtime_final_attested"] is not True
        or any(
            type(public[k]) is not int or public[k] != PLANNED
            for k in ("planned_calls", "attempted_calls")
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
        _verify_row(row, spec, indexed[iid], inventories[iid])
    if not policy.is_complete(rows, public["runtime_final_attested"], planned_slots=PLANNED):
        raise ValueError("public completion policy differs")
    recomputed = _summary(items, inventories, baseline, rows)
    if not _same(public["summary"], recomputed):
        raise ValueError("public recomputed ID summary differs")
    return {
        "coverage_sha256": coverage_sha,
        "previous_result_sha256": PREVIOUS_SHA,
        "previous_protocol_sha256": PREVIOUS_PROTOCOL_SHA,
        "selected_config": SELECTED,
        "cohort_count": len(items),
        "planned_calls": len(plan),
        "attempted_calls": len(rows),
        "status_counts": dict(sorted(Counter(row["status"] for row in rows).items())),
        "summary_sha256": runner.base.sha(runner.base.bytes_json(recomputed)),
        "public_evidence_scope": (
            "source-only candidate inventories and wire requests, reported selection/occurrence metrics "
            "reproduced; optional private replay checks recorded response bytes and metadata consistency "
            "only; no retokenization, latency remeasurement or independent historical-runtime attestation; "
            "public hashes alone cannot authenticate original response bytes"
        ),
    }


def _interpret_private(spec, record, digest, indexed, inventories):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
    ):
        raise ValueError("private ID record identity/token differs")
    evidence = record["evidence"]
    status = runner.sparse.evidence_status(evidence)
    iid = spec["item_id"]
    item, inv = indexed[iid], inventories[iid]
    result = (
        ids.decode(evidence["raw"], item["message"], item["coordinate"], inv)
        if status == "ok"
        else {"status": status, "core": None, "cues": []}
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
    _verify_row(row, spec, item, inv)
    return row


def audit(result_path: Path, *, private_dir: Path | None = None) -> dict:
    result_path = Path(result_path)
    public, digest = _canonical_file(result_path)
    supplemental = supplemental_dependency_audit()
    context = _context()
    details = _verify_public(public, *context)
    if private_dir is not None:
        guard_result_path(private_dir, result_path)
        _, _, items, inventories, baseline, plan = context
        indexed = {i["id"]: i for i in items}
        source_auditor.verify_complete_private(
            private_dir,
            public,
            plan,
            lambda spec, record, sha: _interpret_private(spec, record, sha, indexed, inventories),
            lambda rows: _summary(items, inventories, baseline, rows),
        )
    return {
        "protocol_sha256": context[0],
        "public_result_sha256": digest,
        "private_replay_verified": private_dir is not None,
        "supplemental_dependency_audit": supplemental,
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
