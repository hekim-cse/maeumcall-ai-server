"""Score LR32 with the same denominators and archive checks as LF24."""

import argparse
import json
from pathlib import Path

from experiments.release_schema_constraint import as_agent_aggregate as aq
from experiments.release_schema_constraint import as_field_loss_aggregate as lf
from experiments.release_schema_constraint import as_first_turn_evidence_aggregate as eg
from experiments.release_schema_constraint import as_recovery_runner as runner


def focus(group, labels, actions):
    appointments = [r for r in group if 9 <= int(r["id"][2:]) <= 16]
    reviews = [r for r in group if 17 <= int(r["id"][2:]) <= 24]
    exact = []
    for row in appointments:
        if not aq._observed(row):
            continue
        fields = row["response"]["scenarioState"]["fields"]
        gold = labels[row["id"]][1]
        if all(
            aq._matches(k, gold[k], fields[k]) for k in ("service_channel", "preferred_schedule")
        ):
            exact.append(row["id"])
    return {
        "appointment_exact": exact,
        "appointment_unobserved": [r["id"] for r in appointments if not aq._observed(r)],
        "review": aq._selection(reviews, labels, actions),
        "protected_after_model": [r["id"] for r in group if r["model_calls"] and eg._guard(r)],
        "protected_before_model": [r["id"] for r in group if not r["model_calls"] and eg._guard(r)],
    }


def score(folder, *, expected_checkout):
    rows, labels = eg._verified_rows(folder, expected_checkout=expected_checkout, dataset=runner)
    actions = runner.reviewed_actions()
    results = lf.compare_verified(rows, labels, runner)
    for arm, result in results.items():
        result["focus"] = focus([r for r in rows if r["arm"] == arm], labels, actions)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    print(json.dumps(score(args.folder, expected_checkout=args.expected_checkout), indent=2))
