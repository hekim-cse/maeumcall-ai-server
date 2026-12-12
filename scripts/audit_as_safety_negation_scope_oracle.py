"""Offline audit of fixed-span oracle classification on adopted development data.

Reconstruct the positive/negative references and source-only requests independently
of the runner's fixture/orchestration, check public normalized predictions and
recompute scores. Optional private replay verifies recorded bytes, not a second
model invocation, tokenizer measurement, elapsed-time measurement or runtime
attestation. No model, Docker or cloud calls occur.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_oracle as contract
from experiments.as_safety_v2.negation_scope_cohort import cohort
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import audit_as_safety_negation_scope_ids as artifact
from scripts import run_as_safety_negation_scope_oracle as runner
from scripts import run_as_safety_sparse_ablation as sparse

ARMS = ("presence", "kind", "relation", "joint")
PLANNED = 88
_SPAN_FIELDS = ("clause_index", "start", "end", "quote")
_ITEM_FIELDS = {"item_id", "case_id", "pair_id", "message", "coordinate", "core", "candidates"}
_CANDIDATE_FIELDS = {"id", *_SPAN_FIELDS, "presence", "kind", "relation", "review_id"}
_HEADER = {
    "protocol_sha256",
    "model_sha256",
    "review_sha256",
    "fixture_sha256",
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
    "oracle_joint_fields_invalid",
    "oracle_joint_inconsistent",
}
_OH_ROW = re.compile(
    r"(?m)^\| (OH\d{2}) \| (NG\d{2}-E\d) \| C\d+ / \((\d+), (\d+), (\d+)\) "
    r"\| `([^`]+)` \|[^\n]+$"
)


def _same(left, right):
    # Don't rely on Python bool == int or numeric coercion. Order is deliberate.
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _span(value):
    return {key: value[key] for key in _SPAN_FIELDS}


def _span_key(value):
    return tuple(value[key] for key in _SPAN_FIELDS)


def _negative_truth(review):
    negatives = {}
    for match in _OH_ROW.finditer(review):
        rid, iid, clause, start, end, quote = match.groups()
        if rid in negatives:
            raise ValueError("duplicate review negative ID")
        negatives[rid] = (iid, int(clause), int(start), int(end), quote)
    if tuple(negatives) != tuple(f"OH{i:02}" for i in range(1, 24)):
        raise ValueError("review negative inventory differs")
    return negatives


def _verify_cohort(items):
    """Compare fixture contents to the earlier adopted NG cohort and OH table."""
    reference = cohort()
    reviewed_negatives = _negative_truth(runner.REVIEW.read_text(encoding="utf-8"))
    if len(items) != 22 or len(reference) != 22:
        raise ValueError("oracle development cohort extent differs")
    observed_negatives = {}
    all_review_ids = set()
    kind_counts = Counter()
    relation_counts = Counter()
    for item, original in zip(items, reference, strict=True):
        if type(item) is not dict or set(item) != _ITEM_FIELDS:
            raise ValueError("oracle fixture item fields differ")
        if not _same(
            {
                key: item[key]
                for key in ("item_id", "case_id", "pair_id", "message", "coordinate", "core")
            },
            {
                "item_id": original["id"],
                **{key: original[key] for key in ("case_id", "pair_id", "message", "coordinate")},
                "core": _span(original["core_expected"]),
            },
        ):
            raise ValueError("oracle fixture source or core differs")
        if type(item["candidates"]) is not list or not item["candidates"]:
            raise ValueError("oracle fixture candidate list differs")
        positions = [
            tuple(c[k] for k in ("clause_index", "start", "end")) for c in item["candidates"]
        ]
        expected_order = sorted(
            positions,
            key=lambda coord: runner.base.digest(
                ["ng-oracle-fixed-source-order-v1", item["item_id"], *coord]
            ),
        )
        if (
            positions != expected_order
            or len(set(positions)) != len(positions)
            or [c["id"] for c in item["candidates"]]
            != [f"O{n:03}" for n in range(1, len(positions) + 1)]
        ):
            raise ValueError("oracle candidate source-only order or opaque IDs differ")
        positive_keys = Counter()
        for candidate in item["candidates"]:
            if type(candidate) is not dict or set(candidate) != _CANDIDATE_FIELDS:
                raise ValueError("oracle fixture candidate fields differ")
            rid = candidate["review_id"]
            if type(rid) is not str or not rid or rid in all_review_ids:
                raise ValueError("oracle review candidate ID differs")
            all_review_ids.add(rid)
            if candidate["presence"] == "cue":
                positive_keys[
                    (*_span_key(candidate), candidate["kind"], candidate["relation"])
                ] += 1
                kind_counts[candidate["kind"]] += 1
                relation_counts[candidate["relation"]] += 1
            elif candidate["presence"] == "not_cue":
                rid = candidate["review_id"]
                if (
                    candidate["kind"] is not None
                    or candidate["relation"] is not None
                    or rid in observed_negatives
                ):
                    raise ValueError("oracle fixture negative labels differ")
                observed_negatives[rid] = (item["item_id"], *_span_key(candidate))
            else:
                raise ValueError("oracle truth presence differs")
        if positive_keys != Counter(
            (*_span_key(cue), cue["kind"], cue["relation"]) for cue in original["cues_expected"]
        ):
            raise ValueError("oracle fixture previous positive truth differs")
    if observed_negatives != reviewed_negatives:
        raise ValueError("oracle fixture adopted negative truth differs")
    if kind_counts != {
        "negation": 14,
        "hypothetical": 3,
        "uncertainty": 2,
        "resolved": 1,
    } or relation_counts != {
        "applies_to_event": 14,
        "other_event": 6,
    }:
        raise ValueError("oracle truth support differs")


def _projection(item):
    # Deliberately never copy labels, review IDs, prior predictions or selection reasons.
    return {
        "message": item["message"],
        "coordinate": item["coordinate"],
        "core": _span(item["core"]),
        "candidates": [{"id": c["id"], **_span(c)} for c in item["candidates"]],
    }


def _independent_plan(items):
    for index, item in enumerate(items):
        wire = _projection(item)
        inventory_digest = runner.base.digest(wire)
        for offset in range(len(ARMS)):
            arm = ARMS[(index + offset) % len(ARMS)]
            messages, fmt = contract.build_request(arm, **wire)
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
        raise ValueError("public oracle row metadata differs")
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
        raise ValueError("public oracle outcome metadata differs")
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in sparse.previous.TRANSPORT_CODES
            or finish != "transport_error"
            or status != f"transport:{transport}"
            or row["labels"]
            or policy.is_fatal_transport(transport)
        ):
            raise ValueError("public oracle transport differs")
    elif finish == "length":
        if status != "finish_reason:length" or row["labels"]:
            raise ValueError("public oracle length failure differs")
    elif finish != "stop":
        raise ValueError("public oracle finish reason differs")
    elif status == "ok":
        # This round-trip verifies canonical, exact-ID normalized public outcomes;
        # the actual recorded output bytes are only checked by private replay.
        raw = runner.base.bytes_json({"labels": row["labels"]}).decode("utf-8")
        actual = contract.decode(spec["arm"], raw, **_projection(item))
        if actual["status"] != "ok" or not _same(
            actual, {"status": status, "labels": row["labels"]}
        ):
            raise ValueError("public oracle normalized outcome differs")
    elif status not in _DECODE_FAILURES or row["labels"]:
        raise ValueError("public oracle decode failure differs")


def _verify_public(public):
    protocol_sha = runner.check()
    fixture_sha = runner.fixture_check()
    review_sha = runner.base.sha(runner.REVIEW.read_bytes())
    if (
        type(public) is not dict
        or set(public) != _HEADER
        or public["protocol_sha256"] != protocol_sha
        or public["model_sha256"] != runner.base.MODELS["kanana"]
        or public["review_sha256"] != review_sha
        or public["fixture_sha256"] != fixture_sha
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
        raise ValueError("public oracle identity/completeness differs")
    items = runner.items()
    _verify_cohort(items)
    indexed = {item["item_id"]: item for item in items}
    independent = tuple(_independent_plan(items))
    if len(independent) != PLANNED or not _same(independent, tuple(runner.plan())):
        raise ValueError("independently regenerated oracle plan differs")
    for row, (spec, *_) in zip(public["rows"], independent, strict=True):
        _verify_row(row, spec, indexed[spec["item_id"]])
    if len({row["evidence_sha256"] for row in public["rows"]}) != PLANNED:
        raise ValueError("public oracle evidence digest duplicated")
    if not policy.is_complete(
        public["rows"], public["runtime_final_attested"], planned_slots=PLANNED
    ):
        raise ValueError("public oracle completion policy differs")
    if not _same(public["summary"], runner.summarize(public["rows"])):
        raise ValueError("public oracle recomputed summary differs")
    return protocol_sha, fixture_sha, review_sha


def audit(result_path: Path, *, private_dir: Path | None = None) -> dict:
    public, digest = artifact._canonical_file(Path(result_path))
    protocol_sha, fixture_sha, review_sha = _verify_public(public)
    if private_dir is not None:
        guard_result_path(private_dir, result_path)
        if not _same(public, runner.replay(private_dir)):
            raise ValueError("oracle private evidence differs")
    statuses = Counter(row["arm"] + ":" + row["status"] for row in public["rows"])
    return {
        "public_result_sha256": digest,
        "protocol_sha256": protocol_sha,
        "fixture_sha256": fixture_sha,
        "review_sha256": review_sha,
        "private_replay_verified": private_dir is not None,
        "actual_attempted_calls": public["attempted_calls"],
        "status_counts": dict(sorted(statuses.items())),
        "summary_sha256": runner.base.sha(runner.base.bytes_json(public["summary"])),
        "public_evidence_scope": "adopted development references, committed source requests, normalized outputs and summary; private replay checks recorded bytes, not independent model/tokenizer/latency attestation",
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
