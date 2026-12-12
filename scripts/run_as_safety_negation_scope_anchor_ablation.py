"""Fixed paired anchor-present/absent cue-presence development diagnostic."""

from __future__ import annotations

import argparse
import subprocess
from functools import lru_cache
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_anchor_ablation as contract
from experiments.as_safety_v2.negation_scope_anchor_ablation_scoring import (
    summarize_anchor_ablation,
)
from scripts import as_safety_fixed_evidence_session_v3 as session
from scripts import run_as_safety_negation_scope_oracle as prior
from scripts.as_safety_fixed_execution_cli_v2 import publish_fixed_execution
from scripts.as_safety_training_artifact_io import publish_bytes

base = prior.base
ROOT = base.ROOT
PROTOCOL = base.DATA / "as-safety-negation-scope-anchor-ablation-development-protocol.v1.json"
RESULT = base.BASE / "results/as-safety-negation-scope-anchor-ablation-development.v1.json"
METHOD = ROOT / "docs/portfolio/nlu_safety_negation_scope_anchor_ablation_method.md"
ORACLE_FIXTURE_SHA = "e3a629d79d3fc5e596cf45e86eead2d2f6996e819bb5c12c75c991a371912692"
ORACLE_RESULT_SHA = "f04b7df9a048f71ded58e7f4e18263e795de1b1ae6ceaf21378779f77c1f93da"
ORACLE_PROTOCOL_SHA = "1192fc37108f2bf4a5f7141bf1b1f526d5072453d68bd643aabb6f158f8ae197"
ARMS = ("anchor_present", "anchor_absent")
SOURCES = tuple(
    dict.fromkeys(
        (
            *prior.SOURCES,
            "experiments/as_safety_v2/negation_scope_oracle_v2.py",
            "experiments/as_safety_v2/negation_scope_anchor_ablation.py",
            "experiments/as_safety_v2/negation_scope_anchor_ablation_scoring.py",
            "scripts/as_safety_fixed_execution_cli_v2.py",
            "scripts/run_as_safety_negation_scope_anchor_ablation.py",
            str(METHOD.relative_to(ROOT)),
        )
    )
)


def items():
    if prior.fixture_check() != ORACLE_FIXTURE_SHA:
        raise ValueError("oracle fixture pin differs")
    return prior.items()


@lru_cache(maxsize=1)
def indexed():
    return {i["item_id"]: i for i in items()}


def visible(item):
    return prior.visible(item)


def plan():
    for n, item in enumerate(items()):
        src = visible(item)
        for arm in ARMS if n % 2 == 0 else tuple(reversed(ARMS)):
            messages, fmt = contract.build_request(arm, **src)
            yield (
                {
                    "item_id": item["item_id"],
                    "arm": arm,
                    "inventory_sha256": base.digest(src),
                    "request_sha256": base.digest([messages, fmt]),
                },
                messages,
                fmt,
            )


def _pinned_previous():
    if prior.check(False) != ORACLE_PROTOCOL_SHA or prior.fixture_check() != ORACLE_FIXTURE_SHA:
        raise ValueError("previous oracle protocol or fixture differs")
    r = base._read(prior.RESULT, ORACLE_RESULT_SHA)
    if (
        r["complete"] is not True
        or r["attempted_calls"] != 88
        or r["model_sha256"] != base.MODELS["kanana"]
    ):
        raise ValueError("previous oracle result differs")
    return prior.manifest()


def manifest():
    prev = _pinned_previous()
    specs = [s for s, *_ in plan()]
    if len(specs) != 44 or len(items()) != 22:
        raise ValueError("anchor comparison cohort differs")
    pins = {p: base.sha((ROOT / p).read_bytes()) for p in SOURCES}
    return {
        k: prev[k]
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
        "scope": "exposed_development_oracle_anchor_ablation_only",
        "oracle_fixture_sha256": ORACLE_FIXTURE_SHA,
        "oracle_result_sha256": ORACLE_RESULT_SHA,
        "oracle_protocol_sha256": ORACLE_PROTOCOL_SHA,
        "implementation_pins": pins,
        "planned_calls": 44,
        "reference_count": 43,
        "order_policy": "alternating two arms per fixed item, same source candidates; only event anchor and core context block is removed",
        "failure_policy": "strict same coordinates and exact labels; no retry/repair; incomplete/unattested not scored",
        "training_executed": False,
        "service_changed": False,
        "sealed_data_used": False,
        "plan": specs,
    }


def check(committed=True):
    raw = PROTOCOL.read_bytes()
    if PROTOCOL.is_symlink() or raw != base.bytes_json(manifest()):
        raise ValueError("anchor ablation protocol differs")
    if committed:
        for path in (PROTOCOL, prior.FIXTURE, prior.PROTOCOL):
            if (
                subprocess.check_output(("git", "show", f"HEAD:{path.relative_to(ROOT)}"), cwd=ROOT)
                != path.read_bytes()
            ):
                raise ValueError("anchor protocol or oracle input not committed")
    return base.sha(raw)


def interpret(spec, record, digest):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("anchor record request/token differs")
    item = indexed()[spec["item_id"]]
    src = visible(item)
    if base.digest(src) != spec["inventory_sha256"]:
        raise ValueError("anchor candidate inventory differs")
    evidence = record["evidence"]
    status = session.sparse.evidence_status(evidence)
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
    return summarize_anchor_ablation(items(), rows)


def replay(directory):
    digest = check()
    result = session.replay(directory, digest, tuple(plan()), interpret)
    return {
        "protocol_sha256": digest,
        "model_sha256": base.MODELS["kanana"],
        "oracle_fixture_sha256": ORACLE_FIXTURE_SHA,
        "oracle_result_sha256": ORACLE_RESULT_SHA,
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
    for action in ("freeze", "check", "run", "replay"):
        m.add_argument("--" + action, action="store_true")
    p.add_argument("--private-dir", type=Path)
    p.add_argument("--result", type=Path)
    p.add_argument("--model-path", type=Path)
    p.add_argument("--container")
    a = p.parse_args()
    if a.freeze:
        publish_bytes(PROTOCOL, base.bytes_json(manifest()))
        print(check(False))
        return
    if a.check:
        print(check(False))
        return
    if not a.private_dir or not a.result:
        p.error("private evidence and result paths required")
    if a.run and (not a.model_path or not a.container):
        p.error("model/container required")
    publish_fixed_execution(
        mode="run" if a.run else "replay",
        private_dir=a.private_dir,
        result_path=a.result,
        run=lambda d: run(d, a.model_path, a.container),
        replay=replay,
    )


if __name__ == "__main__":
    main()
