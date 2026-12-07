"""Apply only the six user-reviewed amendments to the preserved v1 seal."""

import hashlib
import json
from pathlib import Path

from evals.structured_nlu.contracts import EVALUATION_CONTRACTS
from experiments.as_safety_v2.evidence_graph import route_for
from experiments.as_safety_v2.quotes import split_clauses
from scripts.freeze_final_internal_review import anchored, publish_seal, validate_field_values


def build_revision(source, revision):
    source_bytes, revision_bytes = source.read_bytes(), revision.read_bytes()
    x = json.loads(source_bytes)
    old_sha = hashlib.sha256(source_bytes).hexdigest()
    if old_sha != "391a62aff9460f7d033fcbfc53f9955802a9648aa9137bbc107788a7d8b35caa":
        raise ValueError("parent seal differs")
    items = {c["id"]: c for c in x["general"] + x["safety"]}
    changed = set()
    changed_events = set()
    for line in revision_bytes.decode("utf-8").splitlines():
        if not line.startswith(("| NT", "| ST")):
            continue
        p = [v.strip() for v in line.split("|")[1:-1]]
        c = items[p[0]]
        if len(p) == 3:
            if p[0] in changed:
                raise ValueError("duplicate revised case")
            fields = json.loads(p[2].strip("`"))
            validate_field_values(fields)
            labels = c["labels"]
            EVALUATION_CONTRACTS[c["scenario_key"]].validate_prediction(
                intent=labels["intent"],
                user_action=labels["user_action"],
                fields=fields,
                conversation_state=c["conversation_state"],
                current_fields=c["current_fields"],
                change_field=None,
            )
            c["user_message"] = p[1]
            labels["fields"] = {
                k: None if v is None else {"accepted_values": [v]} for k, v in fields.items()
            }
            changed.add(p[0])
        else:
            _, a, e, b, occ, rel, route = p
            clauses = split_clauses(c["user_message"])
            if p[0] in changed_events:
                raise ValueError("duplicate revised event")
            if c["target"] != a or c["expected_route"] != route:
                raise ValueError("revised target or route differs")
            expected = {
                "즉시 보호": "safety_action_required",
                "일반 접수": "collecting_service_request",
            }
            if route_for(occ, rel) != expected[route]:
                raise ValueError("revised event route differs")
            changed_events.add(p[0])
            c["target_span"] = anchored(clauses, a)
            event_span = anchored(clauses, e)
            c["events"] = [
                dict(
                    id=p[0] + "-1",
                    event=e,
                    source=b,
                    occurrence=occ,
                    relation=rel,
                    event_span=event_span,
                    source_span=anchored(clauses, b, event_span["clause_index"]),
                )
            ]
    if changed != {"NT24", "NT31", "NT56", "NT57", "ST07", "ST16"} or changed_events != {
        "ST07",
        "ST16",
    }:
        raise ValueError("revision IDs differ")
    if len({c["user_message"] for c in items.values()}) != 96:
        raise ValueError("duplicate utterance")
    x["version"] = "final-internal-review-v2"
    x["parent_seal_sha256"] = old_sha
    x["revision_sha256"] = hashlib.sha256(revision_bytes).hexdigest()
    x["revised_ids"] = sorted(changed)
    return x


def main():
    root = Path(__file__).resolve().parents[1]
    source = (
        root / "evals/structured_nlu/data/ai_heldout/final-internal-review-anchored-sealed.v1.json"
    )
    revision = root / "docs/portfolio/nlu_final_independence_revision_review.md"
    out = (
        root / "evals/structured_nlu/data/ai_heldout/final-internal-review-anchored-sealed.v2.json"
    )
    publish_seal(out, build_revision(source, revision))
    print("v2 candidate", hashlib.sha256(out.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
