"""Score KC24 independently of inference; compare field errors at matched coverage."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from experiments.release_schema_constraint import as_first_turn_contract_runner as runner
from experiments.release_schema_constraint import as_first_turn_evidence_aggregate as eg
from experiments.release_schema_constraint.as_first_turn_contract_policy import recover
from experiments.release_schema_constraint.as_safety_route_aggregate import _guard, _require
from services.flow.service_workflow.structured import _validate_analysis
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

# Predeclared semantic alternatives apply to scoring only, not to the recovery policy.
_EQUIVALENTS = {
    "숫자가계속깜빡여요": {"숫자가계속깜빡임", "숫자가계속깜빡입니다"},
    "종이가중간에멈춰요": {"종이가중간에멈춤", "종이가중간에멈춥니다"},
    "왼쪽건반이먹통이에요": {"왼쪽건반이먹통", "왼쪽건반이작동하지않음"},
    "필름이안들어가요": {"필름이안들어감", "필름이들어가지않음"},
    "레버가움직이지않아요": {"레버가움직이지않음", "레버가안움직임"},
    "화면이내려가지않아요": {"화면이내려가지않음", "화면이안내려감"},
    "소리가자꾸끊겨요": {"소리가자꾸끊김", "소리가반복해서끊김"},
    "화면이거꾸로나와요": {"화면이거꾸로나옴", "화면이거꾸로표시됨"},
}
_CHANNELS = {o.value for f in SPEC.fields if f.key == "service_channel" for o in f.options}


def _matches(key, expected, actual):
    if key != "symptom" or actual is None or expected is None:
        return eg._matches(key, expected, actual)
    gold, value = (re.sub(r"\s+", "", v).rstrip(".") for v in (expected, actual))
    return gold == value or value in _EQUIVALENTS.get(gold, ())


def _diagnose(raw, message, arm):
    """Reconstruct the unmodified failure and the changes for one model attempt."""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return "invalid_json", []
    if not isinstance(parsed, dict) or not isinstance(parsed.get("fields"), dict):
        return "invalid_shape", []
    fields = parsed["fields"]
    missing = bool(set(SPEC.field_keys) - fields.keys())
    channel = fields.get("service_channel")
    invalid = isinstance(channel, str) and channel.strip() not in _CHANNELS | {""}
    if missing and invalid:
        cause = "both"
    elif missing:
        cause = "missing_keys"
    elif invalid:
        cause = "invalid_channel"
    else:
        try:
            _validate_analysis(
                SPEC,
                parsed,
                conversation_state="greeting",
                current_fields=dict.fromkeys(SPEC.field_keys),
            )
        except (ValueError, TypeError):
            cause = "other_contract_error"
        else:
            cause = "valid"
    repaired = recover(
        parsed, message, keys=arm in ("keys", "combined"), channel=arm in ("channel", "combined")
    )
    changed = sorted(k for k, v in repaired["fields"].items() if k not in fields or v != fields[k])
    return cause, changed


def _interventions(rows):
    attempts = Counter()
    first = Counter()
    repaired = Counter()
    repaired_ids = []
    for row in rows:
        calls = row["model_calls"]
        repairs = row.get("repairs")
        _require(isinstance(repairs, list) and len(repairs) == len(calls), "Repair count drift")
        for i, (call, actual) in enumerate(zip(calls, repairs, strict=True)):
            cause, expected = _diagnose(call["raw"], row["request"]["userMessage"], row["arm"])
            _require(actual == expected, "Repair trace drift")
            attempts[cause] += 1
            if i == 0:
                first[cause] += 1
            if actual:
                repaired[cause] += 1
        if any(repairs):
            repaired_ids.append(row["id"])
    return {
        "first_attempt": first,
        "all_attempts": attempts,
        "repairs_by_cause": repaired,
        "repair_calls": sum(repaired.values()),
        "repair_rows": len(repaired_ids),
        "repair_ids": repaired_ids,
        "retries": sum(len(row["model_calls"]) == 2 for row in rows),
    }


def _subset(rows, labels, ids):
    subset = [row for row in rows if row["id"] in ids]
    totals = eg._score(subset, labels, matches=_matches)
    return {
        "ids": sorted(ids),
        "transition": totals.get("transition", 0),
        **{
            key: totals[key]
            for key in ("fields", "observed_rows", "wrong_rows", "omitted_rows", "all_correct_rows")
        },
    }


def _compare(rows, labels):
    groups = {arm: [r for r in rows if r["arm"] == arm] for arm in runner.ARMS}
    observed = {
        arm: {
            r["id"]
            for r in group
            if labels[r["id"]][2] != "safety_action_required"
            and r["http_status"] == 200
            and not (_guard(r) and not r["model_calls"])
        }
        for arm, group in groups.items()
    }
    common = set.intersection(*observed.values())
    result = {}
    baseline_failures = {r["id"] for r in groups["baseline"] if r["http_status"] == 502}
    for arm, group in groups.items():
        result[arm] = {
            **eg._score(group, labels, matches=_matches),
            **_interventions(group),
            "common": _subset(group, labels, common),
            "newly_observed": _subset(group, labels, observed[arm] - observed["baseline"]),
            "lost_observations": sorted(observed["baseline"] - observed[arm]),
            "recovered_502_ids": sorted(
                r["id"] for r in group if r["id"] in baseline_failures and r["http_status"] == 200
            ),
            "failed_ids": sorted(r["id"] for r in group if r["http_status"] == 502),
        }
    return result


def score(folder: Path, *, expected_checkout: str):
    rows, labels = eg._verified_rows(folder, expected_checkout=expected_checkout, dataset=runner)
    return _compare(rows, labels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    print(json.dumps(score(args.folder, expected_checkout=args.expected_checkout), indent=2))
