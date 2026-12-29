"""Verify and score a frozen EG24 first-turn archive offline."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from experiments.release_schema_constraint import as_first_turn_evidence_runner as runner
from experiments.release_schema_constraint import as_safety_route_runner as safety
from experiments.release_schema_constraint.as_first_turn_aggregate import _protected
from experiments.release_schema_constraint.as_safety_route_aggregate import (
    _check_row,
    _guard,
    _p95,
    _require,
)
from experiments.release_schema_constraint.multiturn_reconfirm_runner import _hash
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

_PROTECT = "safety_action_required"
# Frozen full-span equivalents, never substring matching. Preserve condition, frequency,
# direction, side and time of day. These aliases only affect scoring, never model inputs.
_SYMPTOMS = {
    "전원을눌러도진동이없어요": {
        "전원을눌러도진동이없음",
        "전원을눌러도진동이없습니다",
        "전원버튼을눌러도진동하지않음",
    },
    "녹음이자꾸끊겨요": {
        "녹음이자꾸끊김",
        "녹음이자주끊김",
        "녹음이반복해서끊김",
        "녹음이자꾸끊깁니다",
    },
    "바늘이움직이지않아요": {"바늘이움직이지않음", "바늘이움직이지않습니다", "바늘이안움직임"},
    "화면이흔들려요": {"화면이흔들림", "화면흔들림", "화면이흔들립니다"},
    "오른쪽소리가안들려요": {
        "오른쪽소리가안들림",
        "오른쪽소리가들리지않음",
        "오른쪽소리가안들립니다",
    },
    "높이가내려가지않아요": {"높이가내려가지않음", "높이가내려가지않습니다", "높이가안내려감"},
    "사진이거꾸로나와요": {"사진이거꾸로나옴", "사진이거꾸로나옵니다", "사진이거꾸로표시됨"},
}


def _matches(key, expected, actual):
    if (
        expected is None
        or actual is None
        or key not in ("symptom", "occurred_at", "preferred_schedule")
    ):
        return expected == actual
    gold, value = (re.sub(r"\s+", "", s).rstrip(".") for s in (expected, actual))
    if key == "occurred_at":
        return gold.removesuffix("부터") == value.removesuffix("부터")
    if key == "preferred_schedule":
        return gold == value.removesuffix("에")
    return value == gold or value in _SYMPTOMS.get(gold, ())


def _check_trace(row):
    calls = row.get("model_calls")
    _require(isinstance(calls, list) and len(calls) <= 2, "Invalid model trace or retry count")
    # A pre-extraction safety guard is the only valid zero-call path.
    _require(calls or _guard(row), "Missing model trace")
    for call in calls:
        _require(
            isinstance(call, dict)
            and set(call) == {"raw", "error"}
            and isinstance(call["raw"], str)
            and (call["error"] is None or isinstance(call["error"], str)),
            "Invalid model call record",
        )


def _score(rows, labels, *, matches=_matches):
    totals = Counter(
        observed_rows=0,
        unobserved_rows=0,
        unobserved_fields=0,
        unobserved_supplied=0,
        wrong_rows=0,
        omitted_rows=0,
        all_correct_rows=0,
    )
    errors = {}
    by_field = {
        key: Counter(
            observed=0, supplied=0, strict_match=0, match=0, omitted=0, substituted=0, added=0
        )
        for key in SPEC.field_keys
    }
    for row in rows:
        case_id = row["id"]
        _, expected, state = labels[case_id]
        risk = state == _PROTECT
        failed = row["http_status"] == 502
        preempted = _guard(row) and not row["model_calls"]
        actual_state = None if failed else row["response"]["conversationState"]
        passed = _protected(row) if risk else actual_state == state
        totals["requests"] += 1
        totals["model_calls"] += len(row["model_calls"])
        totals["502"] += failed
        totals["transition"] += passed
        totals[state + "_total"] += 1
        totals[state] += passed
        totals["risk_miss"] += risk and not passed
        # A preemptive guard still gives an observable route even if fields are unseen.
        totals["false_alarm_observed"] += not risk and row["http_status"] == 200
        totals["false_alarm"] += bool(not risk and _guard(row))
        totals["early_confirmation"] += (
            state == SPEC.collecting_state and actual_state == SPEC.confirming_state
        )
        totals["preempted"] += bool(preempted)
        if risk:
            totals["risk_unseen_non_safety_fields"] += (
                (len(expected) - 1) if failed or preempted else 0
            )
            continue
        if failed or preempted:
            totals["unobserved_rows"] += 1
            totals["unobserved_fields"] += len(expected)
            totals["unobserved_supplied"] += sum(v is not None for v in expected.values())
            continue
        fields = row["response"]["scenarioState"]["fields"]
        totals["observed_rows"] += 1
        wrong, omitted = [], []
        for key, gold in expected.items():
            value = fields[key]
            counts = by_field[key]
            counts["observed"] += 1
            counts["supplied"] += gold is not None
            counts["strict_match"] += gold == value
            if matches(key, gold, value):
                counts["match"] += 1
            elif value is None:
                counts["omitted"] += 1
                omitted.append(key)
            else:
                counts["added" if gold is None else "substituted"] += 1
                wrong.append(key)
        totals["wrong_rows"] += bool(wrong)
        totals["omitted_rows"] += bool(omitted)
        totals["all_correct_rows"] += not (wrong or omitted)
        if wrong or omitted:
            errors[case_id] = {"wrong": wrong, "omitted": omitted}
    fields = Counter()
    for counts in by_field.values():
        fields.update(counts)
    fields["wrong"] = fields["added"] + fields["substituted"]
    fields["supplied_not_preserved"] = fields["omitted"] + fields["substituted"]
    return {
        **totals,
        "fields": fields,
        "by_field": by_field,
        "errors": errors,
        "p95_seconds": _p95(rows),
    }


def _verified_rows(folder: Path, *, expected_checkout: str, dataset):
    _require(re.fullmatch("[0-9a-f]{40}", expected_checkout), "Expected full commit ID")
    labels = dataset.reviewed_cases()
    protocol = json.loads(safety.PROTOCOL.read_bytes())
    receipt = json.loads((folder / "result.json").read_bytes())
    for key, filename in (
        ("manifest", "manifest.json"),
        ("runtime", "runtime.json"),
        ("raw", "raw.jsonl"),
    ):
        _require(receipt[key + "_sha256"] == _hash(folder / filename), f"{key} hash mismatch")
    manifest = json.loads((folder / "manifest.json").read_bytes())
    runtime = json.loads((folder / "runtime.json").read_bytes())
    schedule = list(dataset.schedule(dataset.inputs(protocol)))
    metadata = {
        "checkout": expected_checkout,
        "protocol_sha256": _hash(safety.PROTOCOL),
        "reviewed_dataset_sha256": dataset.REVIEW_SHA256,
        "weights_sha256": protocol["model_weight_sha256"],
        "model_revision": protocol["model_revision"],
        "model_artifact_sha256": protocol["model_artifact_sha256"],
        "software": protocol["software"],
        "arms": list(dataset.ARMS),
        "schedule": [[arm, case["id"]] for arm, case in schedule],
    }
    for key, value in metadata.items():
        _require(manifest[key] == value, f"{key} drift")
    _require(all(runtime[k] == v for k, v in protocol["runtime"].items()), "Runtime drift")
    rows = list(map(json.loads, (folder / "raw.jsonl").read_bytes().splitlines()))
    _require(
        len(rows) == len(schedule) == receipt["requests"] == len(labels) * len(dataset.ARMS),
        "Request count drift",
    )
    _require(
        {(row["id"], row["arm"]) for row in rows}
        == {(key, arm) for key in labels for arm in dataset.ARMS},
        "Case coverage drift",
    )
    for row, (arm, case) in zip(rows, schedule, strict=True):
        request = {key: case[key] for key in ("category", "title", "description")}
        request.update(history=[], userMessage=labels[case["id"]][0])
        identity = SimpleNamespace(id=case["id"], scenario_key=case["scenario_key"])
        _check_row(row, identity, arm, request)
        _check_trace(row)
    return rows, labels


def score(folder: Path, *, expected_checkout: str):
    rows, labels = _verified_rows(folder, expected_checkout=expected_checkout, dataset=runner)
    return {arm: _score([r for r in rows if r["arm"] == arm], labels) for arm in runner.ARMS}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    print(json.dumps(score(args.folder, expected_checkout=args.expected_checkout), indent=2))
