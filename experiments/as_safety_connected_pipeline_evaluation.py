"""Score the connected ES development pipeline without supplying gold B."""

import hashlib
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_connected_pipeline import connected_event
from experiments.as_safety_product_relation import decide
from experiments.as_safety_v2.evidence_graph import aggregate_event_routes
from scripts.audit_as_safety_source_lattice import CASES
from scripts.audit_as_safety_source_selection import INPUT_SHA256

ROOT = Path(__file__).resolve().parents[1]


def evaluate(relation_decider=None):
    raw = CASES.read_bytes()
    if hashlib.sha256(raw).hexdigest() != INPUT_SHA256:
        raise ValueError("reviewed ES dataset changed")
    kiwi = Kiwi()
    events, cases = [], []
    for case in json.loads(raw)["cases"]:
        routes = []
        for index, event in enumerate(case["events"], 1):
            occurrence = event["occurrence"]
            # Gold B and relation are accessed only after the cascade returns.
            result = connected_event(
                case["user_message"],
                case["target"],
                event["event_span"],
                occurrence,
                kiwi,
                relation_decider=relation_decider,
            )
            gold_b = event["hazard_owner_span"]
            gold_relation = event["owner_to_target"]
            oracle = (
                (relation_decider or decide)(
                    case["user_message"], case["target"], event["event_span"], gold_b
                ).relation
                if gold_b is not None
                else "unknown"
            )
            events.append(
                {
                    "event": f"{case['id']}-{index}",
                    "occurrence": occurrence,
                    **asdict(result),
                    "gold_source": gold_b,
                    "gold_relation": gold_relation,
                    "source_exact": result.selected_source == gold_b,
                    "relation_correct": result.relation == gold_relation,
                    "oracle_source_relation": oracle if occurrence != "nonoccurring" else None,
                }
            )
            routes.append(result.route)
        route = aggregate_event_routes(routes)
        cases.append(
            {
                "id": case["id"],
                "route": route,
                "gold_route": case["expected_route"],
                "route_correct": route == case["expected_route"],
            }
        )
    active = [row for row in events if row["occurrence"] != "nonoccurring"]
    observed = [
        row for row in active if row["occurrence"] == "observed" and row["gold_source"] is not None
    ]
    with_gold_source = [row for row in active if row["gold_source"] is not None]
    return {
        "scope": "exposed_es_conditional_given_reviewed_a_e_occurrence",
        "input_sha256": INPUT_SHA256,
        "summary": {
            "source_exact_observed": sum(row["source_exact"] for row in observed),
            "source_observed_total": len(observed),
            "observed_relation_exact": sum(row["relation_correct"] for row in observed),
            "observed_relation_total": len(observed),
            "relation_exact": sum(row["relation_correct"] for row in active),
            "relation_total": len(active),
            "oracle_relation_exact_including_unresolved": sum(
                row["oracle_source_relation"] == row["gold_relation"] for row in active
            ),
            "oracle_gold_source_provided_exact": sum(
                row["oracle_source_relation"] == row["gold_relation"] for row in with_gold_source
            ),
            "oracle_gold_source_provided_total": len(with_gold_source),
            "route_exact": sum(row["route_correct"] for row in cases),
            "route_total": len(cases),
            "immediate_route_missed": sum(
                row["gold_route"] == "safety_action_required" and row["route"] != row["gold_route"]
                for row in cases
            ),
            "immediate_route_false_approval": sum(
                row["gold_route"] != "safety_action_required"
                and row["route"] == "safety_action_required"
                for row in cases
            ),
            "candidate_or_relation_errors": sum(row["errors"] for row in events),
            "relation_confusion": dict(
                sorted(
                    Counter(f"{row['gold_relation']}->{row['relation']}" for row in active).items()
                )
            ),
        },
        "events": events,
        "cases": cases,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
