"""Score LF24 final fields and trace errors back to the first Kanana response."""

import argparse
import json
from pathlib import Path

from experiments.release_schema_constraint import as_agent_aggregate as aq
from experiments.release_schema_constraint import as_field_loss_runner as runner
from experiments.release_schema_constraint import as_first_turn_evidence_aggregate as eg
from experiments.release_schema_constraint.as_safety_route_aggregate import _require


def _first_fields(row):
    # Never treat an unparseable prediction or a skipped call as seven empty fields.
    if not row["model_calls"]:
        return None
    try:
        raw = json.loads(row["model_calls"][0]["raw"])
    except json.JSONDecodeError:
        return None
    fields = raw.get("fields") if isinstance(raw, dict) else None
    if not isinstance(fields, dict) or any(
        v is not None and not isinstance(v, str) for v in fields.values()
    ):
        return None
    return fields


def _paired_fields(rows, labels):
    """Only compare a parseable first prediction to an observable final field."""
    unavailable, errors = [], {}
    observed = supplied = 0
    for row in rows:
        case = row["id"]
        _, expected, state = labels[case]
        if state == eg._PROTECT or not aq._observed(row):
            continue
        raw = _first_fields(row)
        if raw is None:
            unavailable.append(case)
            continue
        final = row["response"]["scenarioState"]["fields"]
        for key, gold in expected.items():
            # Missing keys are a schema error, distinct from explicit nulls.
            if key not in raw:
                errors.setdefault("absent_key", []).append([case, key])
                continue
            observed += 1
            supplied += gold is not None
            first_ok = aq._matches(key, gold, raw[key])
            final_ok = aq._matches(key, gold, final[key])
            if not first_ok:
                kind = "raw_omitted" if raw[key] is None else "raw_wrong"
                errors.setdefault(kind, []).append([case, key])
            if first_ok != final_ok:
                kind = "corrected" if final_ok else "regressed"
                errors.setdefault(kind, []).append([case, key])
    return {
        "observed": observed,
        "supplied": supplied,
        "unparseable_ids": unavailable,
        "errors": errors,
    }


def _compare(rows, labels, actions, *, arms=runner.ARMS):
    groups = {arm: [r for r in rows if r["arm"] == arm] for arm in arms}
    observed = {
        arm: {r["id"] for r in group if labels[r["id"]][2] != eg._PROTECT and aq._observed(r)}
        for arm, group in groups.items()
    }
    common = set.intersection(*observed.values())
    result = {}
    for arm, group in groups.items():
        totals = eg._score(group, labels, matches=aq._matches)
        result[arm] = {
            **totals,
            "selection": aq._selection(group, labels, actions),
            "common": aq._subset(group, labels, actions, common),
            "paired": _paired_fields(group, labels),
            "failed_ids": [r["id"] for r in group if r["http_status"] == 502],
            "retries": sum(len(r["model_calls"]) == 2 for r in group),
            "newly_observed": sorted(observed[arm] - observed["baseline"]),
            "lost_observations": sorted(observed["baseline"] - observed[arm]),
        }
    return result


def score(folder: Path, *, expected_checkout: str):
    rows, labels = eg._verified_rows(folder, expected_checkout=expected_checkout, dataset=runner)
    return compare_verified(rows, labels, runner)


def compare_verified(rows, labels, dataset):
    for row in rows:
        _require(
            type(row.get("empty_repaired")) is bool
            and (not row["empty_repaired"] or row["model_calls"]),
            "Invalid consistency trace",
        )
    return _compare(rows, labels, dataset.reviewed_actions(), arms=dataset.ARMS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    print(json.dumps(score(args.folder, expected_checkout=args.expected_checkout), indent=2))
