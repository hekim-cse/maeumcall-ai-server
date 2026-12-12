"""Preregistered oracle scope classification over adopted fixed NG mixed spans."""

from __future__ import annotations

import argparse
import re
import subprocess
from collections import Counter
from functools import lru_cache
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_oracle as contract
from experiments.as_safety_v2.negation_scope_cohort import cohort
from experiments.as_safety_v2.negation_scope_oracle_scoring import summarize_oracle
from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_fixed_evidence_session_v3 as session
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_negation_scope_hierarchy as previous
from scripts.as_safety_training_artifact_io import publish_bytes

base = previous.base
ROOT = base.ROOT
REVIEW = ROOT / "docs/portfolio/nlu_safety_negation_scope_oracle_review.md"
METHOD = ROOT / "docs/portfolio/nlu_safety_negation_scope_oracle_method.md"
PROTOCOL = base.DATA / "as-safety-negation-scope-oracle-development-protocol.v1.json"
FIXTURE = base.DATA / "as-safety-negation-scope-oracle-adopted.v1.json"
RESULT = base.BASE / "results/as-safety-negation-scope-oracle-development.v1.json"
PRIOR_SHA = "6dfc5358732fe47508a7a193462a9f88b02a5e22dfaab6661812db65e823d0d8"
ADOPTION = "2026-12-13 (KST) 사용자 OH01–OH23 전부 음성으로 채택."
ARMS = ("presence", "kind", "relation", "joint")
SEED = "ng-oracle-fixed-source-order-v1"
ROW = re.compile(
    r"\| (OH\d{2}) \| (NG\d{2}-E\d) \| (C\d+) / \((\d+), (\d+), (\d+)\) \| `([^`]+)` \| [^|]+ \| [^|]+ \|"
)
SOURCES = tuple(
    dict.fromkeys(
        (
            *previous.SOURCES,
            "experiments/as_safety_v2/negation_scope_oracle.py",
            "experiments/as_safety_v2/negation_scope_oracle_scoring.py",
            "scripts/as_safety_fixed_evidence_session_v3.py",
            "scripts/run_as_safety_negation_scope_hierarchy.py",
            "scripts/run_as_safety_negation_scope_oracle.py",
            str(METHOD.relative_to(ROOT)),
        )
    )
)


def _coord(span):
    return (span["clause_index"], span["start"], span["end"])


def _wire_span(span):
    return {k: span[k] for k in ("clause_index", "start", "end", "quote")}


def _span_checked(item, span):
    c, s, e = _coord(span)
    clauses = split_clauses(item["message"])
    if (
        not 1 <= c <= len(clauses)
        or not 0 <= s < e <= len(clauses[c - 1])
        or clauses[c - 1][s:e] != span["quote"]
    ):
        raise ValueError("review source span differs")
    return _wire_span(span)


def _previous_result():
    if previous.RESULT.is_symlink():
        raise ValueError("prior result symlink")
    return base._read(previous.RESULT, PRIOR_SHA)


def fixture_result():
    raw = REVIEW.read_bytes()
    review = raw.decode("utf-8")
    if REVIEW.is_symlink() or ADOPTION not in review:
        raise ValueError("user adoption record differs")
    refs = cohort()
    indexed = {i["id"]: i for i in refs}
    invs = previous.inventories()
    by_item = {i["id"]: [] for i in refs}
    seen = []
    for line in review.splitlines():
        if not line.startswith("| OH"):
            continue
        match = ROW.fullmatch(line)
        if not match:
            raise ValueError("review negative row differs")
        oid, iid, cid, c, s, e, quote = match.groups()
        i = indexed[iid]
        span = {"clause_index": int(c), "start": int(s), "end": int(e), "quote": quote}
        coord = _coord(span)
        _span_checked(i, span)
        found = [
            x
            for x in invs[iid].inventory.cues
            if x.id == cid and (x.clause_index, x.start, x.end) == coord and x.quote == quote
        ]
        if len(found) != 1 or any(
            q["clause_index"] == span["clause_index"]
            and max(q["start"], span["start"]) < min(q["end"], span["end"])
            for q in i["cues_expected"]
        ):
            raise ValueError("adopted negative candidate/positive overlap differs")
        by_item[iid].append(
            {**span, "presence": "not_cue", "kind": None, "relation": None, "review_id": oid}
        )
        seen.append(oid)
    if seen != [f"OH{n:02}" for n in range(1, 24)] or any(
        len(v) != (2 if k == "NG14-E1" else 1) for k, v in by_item.items()
    ):
        raise ValueError("negative cohort differs")
    items = []
    for i in refs:
        iid = i["id"]
        positive = [
            _span_checked(i, c)
            | {
                "presence": "cue",
                "kind": c["kind"],
                "relation": c["relation"],
                "review_id": f"{iid}-P{n:02}",
            }
            for n, c in enumerate(i["cues_expected"], 1)
        ]
        retained = {(c.clause_index, c.start, c.end, c.quote) for c in invs[iid].inventory.cues}
        if any((*_coord(c), c["quote"]) not in retained for c in positive):
            raise ValueError("reference positive absent from fixed compact inventory")
        cands = positive + by_item[iid]
        if len({_coord(c) for c in cands}) != len(cands):
            raise ValueError("duplicate fixed coordinate")
        cands.sort(key=lambda c: base.digest([SEED, iid, *_coord(c)]))
        items.append(
            {
                "item_id": iid,
                "case_id": i["case_id"],
                "pair_id": i["pair_id"],
                "message": i["message"],
                "coordinate": i["coordinate"],
                "core": _span_checked(i, i["core_expected"]),
                "candidates": [{"id": f"O{n:03}", **c} for n, c in enumerate(cands, 1)],
            }
        )
    cs = [c for i in items for c in i["candidates"]]
    if (
        len(items) != 22
        or len({i["case_id"] for i in items}) != 18
        or Counter(c["presence"] for c in cs) != {"cue": 20, "not_cue": 23}
        or Counter(c["kind"] for c in cs if c["presence"] == "cue")
        != {"negation": 14, "hypothetical": 3, "uncertainty": 2, "resolved": 1}
        or Counter(c["relation"] for c in cs if c["presence"] == "cue")
        != {"applies_to_event": 14, "other_event": 6}
    ):
        raise ValueError("oracle reference distribution differs")
    return {
        "scope": "exposed_development_oracle_only",
        "review_sha256": base.sha(raw),
        "prior_result_sha256": PRIOR_SHA,
        "adoption": "OH01–OH23 all not_cue; prior 20 positive unchanged",
        "reference_count": 43,
        "items": items,
    }


def fixture_check():
    raw = FIXTURE.read_bytes()
    if FIXTURE.is_symlink() or raw != base.bytes_json(fixture_result()):
        raise ValueError("fixed adopted oracle fixture differs")
    return base.sha(raw)


@lru_cache(maxsize=1)
def items():
    fixture_check()
    return tuple(fixture_result()["items"])


@lru_cache(maxsize=1)
def indexed():
    return {i["item_id"]: i for i in items()}


def visible(item):
    return {
        "message": item["message"],
        "coordinate": item["coordinate"],
        "core": _wire_span(item["core"]),
        "candidates": [{"id": c["id"], **_wire_span(c)} for c in item["candidates"]],
    }


def plan():
    for n, item in enumerate(items()):
        src = visible(item)
        for arm in (*ARMS[n % len(ARMS) :], *ARMS[: n % len(ARMS)]):
            msgs, fmt = contract.build_request(arm, **src)
            yield (
                {
                    "item_id": item["item_id"],
                    "arm": arm,
                    "inventory_sha256": base.digest(src),
                    "request_sha256": base.digest([msgs, fmt]),
                },
                msgs,
                fmt,
            )


def manifest():
    old = previous.manifest()
    _previous_result()
    specs = [s for s, *_ in plan()]
    if len(specs) != 88:
        raise ValueError("oracle plan extent differs")
    pins = {p: base.sha((ROOT / p).read_bytes()) for p in SOURCES}
    return {
        k: old[k]
        for k in (
            "model_sha256",
            "image_digest",
            "server_args",
            "runtime",
            "request_policy",
            "endpoint",
            "model_alias",
            "warmup_sha256",
            "source_pins",
        )
    } | {
        "scope": "exposed_development_oracle_classification_only",
        "previous_protocol_sha256": previous.check(False),
        "previous_result_sha256": PRIOR_SHA,
        "review_sha256": base.sha(REVIEW.read_bytes()),
        "fixture_sha256": fixture_check(),
        "implementation_pins": pins,
        "planned_calls": 88,
        "reference_count": 43,
        "order_policy": "rotate four arms by source item index; source-only hashed candidate order with same opaque IDs",
        "failure_policy": "same 43 fixed candidate inputs across arms; all calls independent; no retry/repair; incomplete/unattested not scored",
        "scope_note": "reviewed event core and mixed cue coordinates are given intentionally; not selection or production metrics",
        "service_changed": False,
        "sealed_data_used": False,
        "training_executed": False,
        "plan": specs,
    }


def check(committed=True):
    expected = base.bytes_json(manifest())
    raw = PROTOCOL.read_bytes()
    if PROTOCOL.is_symlink() or raw != expected:
        raise ValueError("oracle protocol differs")
    if committed:
        for path in (PROTOCOL, FIXTURE, REVIEW):
            if (
                subprocess.check_output(("git", "show", f"HEAD:{path.relative_to(ROOT)}"), cwd=ROOT)
                != path.read_bytes()
            ):
                raise ValueError("oracle protocol/fixture/review not committed")
    return base.sha(raw)


def interpret(spec, record, digest):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("oracle request/token record differs")
    item = indexed()[spec["item_id"]]
    src = visible(item)
    if base.digest(src) != spec["inventory_sha256"]:
        raise ValueError("oracle visible inventory differs")
    evidence = record["evidence"]
    status = previous.previous.sparse.evidence_status(evidence)
    outcome = (
        contract.decode(spec["arm"], evidence["raw"], **src)
        if status == "ok"
        else {"status": status, "labels": {}}
    )
    return {
        **spec,
        **outcome,
        "input_tokens": record["input_tokens"],
        "elapsed_seconds": evidence["elapsed_seconds"],
        "finish_reason": evidence["finish_reason"],
        "transport_error": evidence["transport_error"],
        "evidence_sha256": digest,
    }


def summarize(rows):
    return summarize_oracle(items(), rows)


def replay(directory):
    digest = check()
    result = session.replay(directory, digest, tuple(plan()), interpret)
    return {
        "protocol_sha256": digest,
        "model_sha256": base.MODELS["kanana"],
        "review_sha256": base.sha(REVIEW.read_bytes()),
        "fixture_sha256": fixture_check(),
        **result,
        "summary": summarize(result["rows"]) if result["complete"] else None,
    }


def run(directory, model_path, container):
    digest = check()
    session.execute(directory, model_path, container, digest, tuple(plan()), interpret)
    return replay(directory)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    m = p.add_mutually_exclusive_group(required=True)
    for action in ("freeze-fixture", "freeze", "check", "run", "replay"):
        m.add_argument("--" + action, action="store_true")
    p.add_argument("--private-dir", type=Path)
    p.add_argument("--result", type=Path)
    p.add_argument("--model-path", type=Path)
    p.add_argument("--container")
    a = p.parse_args()
    if a.freeze_fixture:
        publish_bytes(FIXTURE, base.bytes_json(fixture_result()))
        print(fixture_check())
        return
    if a.freeze:
        publish_bytes(PROTOCOL, base.bytes_json(manifest()))
        print(check(False))
        return
    if a.check:
        print(check(False))
        return
    if not a.private_dir or not a.result:
        p.error("private evidence and result paths required")
    out = policy.guard_live_result_path(a.private_dir, a.result)
    if a.run:
        if not a.model_path or not a.container:
            p.error("model/container required")
        result = run(a.private_dir, a.model_path, a.container)
    else:
        result = replay(a.private_dir)
    publish_bytes(policy.guard_live_result_path(a.private_dir, out), base.bytes_json(result))
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")


if __name__ == "__main__":
    main()
