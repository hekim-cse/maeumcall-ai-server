"""LR32 paired HTTP comparison of the production A/S integration switch."""

import argparse
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from experiments.release_schema_constraint import as_agent_aggregate as aq
from experiments.release_schema_constraint import as_first_turn_evidence_aggregate as metrics
from experiments.release_schema_constraint import as_first_turn_evidence_runner as eg
from experiments.release_schema_constraint import as_recovery_runner as lr
from services.flow.service_workflow import structured

ARMS = ("off", "on")
REVIEW, REVIEW_SHA256 = lr.REVIEW, lr.REVIEW_SHA256
reviewed_cases, inputs = lr.reviewed_cases, lr.inputs


def schedule(cases):
    return eg.schedule(cases, ARMS)


def first_turn(client, provider, arm, case):
    if arm not in ARMS:
        raise ValueError("Unknown A/S integration condition")
    # Disable just the two new hooks for the control. No LF or LR experiment
    # patches are applied. Production runs through the unmodified graph.
    control = patch.object(structured, "is_initial_intake", return_value=False)
    with control if arm == "off" else nullcontext():
        return {**eg.route.seed(client, case, provider=provider), "arm": arm}


def score(folder, expected_checkout):
    rows, labels = metrics._verified_rows(
        folder, expected_checkout=expected_checkout, dataset=sys.modules[__name__]
    )
    common = set.intersection(
        *(
            {
                r["id"]
                for r in rows
                if r["arm"] == arm and aq._observed(r) and labels[r["id"]][2] != metrics._PROTECT
            }
            for arm in ARMS
        )
    )
    result = {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        subset = [r for r in group if r["id"] in common]
        result[arm] = {
            **metrics._score(group, labels, matches=aq._matches),
            "failed": [r["id"] for r in group if r["http_status"] == 502],
            "common": sorted(common),
            "common_fields": metrics._score(subset, labels, matches=aq._matches)["fields"]
            if subset
            else None,
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("run", "score"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    if args.mode == "run":
        eg.run_dataset(args.folder, args.expected_checkout, sys.modules[__name__])
    else:
        print(json.dumps(score(args.folder, args.expected_checkout), indent=2))
