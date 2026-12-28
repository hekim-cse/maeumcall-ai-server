"""Verify AQ24 archives and separate agent selection from end-to-end transitions."""

import argparse
import json
import re
from pathlib import Path

from experiments.release_schema_constraint import as_agent_runner as runner
from experiments.release_schema_constraint import as_first_turn_evidence_aggregate as eg
from experiments.release_schema_constraint.as_safety_route_aggregate import _guard, _require
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

# Fixed before inference. A paraphrase must preserve the affected part and frequency.
_EQUIVALENTS = {
    "소리가자꾸끊겨요": {"소리가자꾸끊김", "소리가반복해서끊김", "소리가자주끊김"},
    "표시등이깜빡여요": {"표시등이깜빡임", "표시등이깜빡입니다"},
    "모터가멈춰요": {"모터가멈춤", "모터가멈춥니다"},
    "숫자키가먹통이에요": {"숫자키가먹통", "숫자키가작동하지않음"},
    "용지가중간에멈춰요": {"용지가중간에멈춤", "용지가중간에멈춥니다"},
}


def _matches(key, expected, actual):
    if key != "symptom" or expected is None or actual is None:
        return eg._matches(key, expected, actual)
    gold, value = (re.sub(r"\s+", "", s).rstrip(".") for s in (expected, actual))
    return gold == value or value in _EQUIVALENTS.get(gold, ())


def _observed(row):
    return row["http_status"] == 200 and not (_guard(row) and not row["model_calls"])


def _selection(rows, labels, actions):
    positive, negative, hits, false, missing, joint = (set() for _ in range(6))
    for row in rows:
        case = row["id"]
        _, expected, state = labels[case]
        seen = _observed(row)
        _require("action" in row, "Missing action trace")
        action = row["action"]
        _require(
            (isinstance(action, str) and action in SPEC.actions_by_state["greeting"])
            if seen
            else action is None,
            "Invalid final action trace",
        )
        if state == "safety_action_required":
            continue
        requested = expected["service_channel"] == "agent_review"
        (positive if requested else negative).add(case)
        if not seen:
            missing.add(case)
            continue
        response = row["response"]
        channel = response["scenarioState"]["fields"]["service_channel"]
        if channel == "agent_review":
            (hits if requested else false).add(case)
        if (
            action == actions[case]
            and channel == expected["service_channel"]
            and response["conversationState"] == state
        ):
            joint.add(case)
    return {
        "requested": len(positive),
        "requested_observed": len(positive - missing),
        "reflected": len(hits),
        "missed_request_ids": sorted(positive - hits - missing),
        "not_requested": len(negative),
        "not_requested_observed": len(negative - missing),
        "false_accept": len(false),
        "false_accept_ids": sorted(false),
        "unobserved_ids": sorted(missing),
        "joint": len(joint),
        "joint_total": len(positive | negative),
        "joint_failure_ids": sorted((positive | negative) - joint),
    }


def _subset(rows, labels, actions, ids):
    subset = [r for r in rows if r["id"] in ids]
    totals = eg._score(subset, labels, matches=_matches)
    return {
        "ids": sorted(ids),
        "transition": totals.get("transition", 0),
        "selection": _selection(subset, labels, actions),
        **{
            key: totals[key]
            for key in ("fields", "observed_rows", "wrong_rows", "omitted_rows", "all_correct_rows")
        },
    }


def _compare(rows, labels, actions):
    groups = {arm: [r for r in rows if r["arm"] == arm] for arm in runner.ARMS}
    observed = {
        arm: {
            r["id"]
            for r in group
            if labels[r["id"]][2] != "safety_action_required" and _observed(r)
        }
        for arm, group in groups.items()
    }
    common = set.intersection(*observed.values())
    failures = {
        arm: {r["id"] for r in group if r["http_status"] == 502} for arm, group in groups.items()
    }
    return {
        arm: {
            **eg._score(group, labels, matches=_matches),
            "selection": _selection(group, labels, actions),
            "empty_repaired_ids": sorted(r["id"] for r in group if r["empty_repaired"]),
            "retries": sum(len(r["model_calls"]) == 2 for r in group),
            "common": _subset(group, labels, actions, common),
            "newly_observed": _subset(group, labels, actions, observed[arm] - observed["baseline"]),
            "lost_observations": sorted(observed["baseline"] - observed[arm]),
            "recovered_502_ids": sorted(failures["baseline"] - failures[arm]),
            "failed_ids": sorted(failures[arm]),
        }
        for arm, group in groups.items()
    }


def score(folder: Path, *, expected_checkout: str):
    rows, labels = eg._verified_rows(folder, expected_checkout=expected_checkout, dataset=runner)
    for row in rows:
        _require(
            type(row.get("empty_repaired")) is bool
            and (
                not row["empty_repaired"]
                or (row["model_calls"] and row["arm"] in ("consistency", "combined"))
            ),
            "Invalid consistency trace",
        )
    return _compare(rows, labels, runner.reviewed_actions())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    print(json.dumps(score(args.folder, expected_checkout=args.expected_checkout), indent=2))
