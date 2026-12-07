"""Apply only the six user-reviewed amendments to the preserved v1 seal."""

import hashlib
import json
from pathlib import Path

from evals.structured_nlu.contracts import EVALUATION_CONTRACTS
from experiments.as_safety_v2.quotes import split_clauses
from scripts.freeze_final_internal_review import anchored


def main():
    root = Path(__file__).resolve().parents[1]
    source = (
        root / "evals/structured_nlu/data/ai_heldout/final-internal-review-anchored-sealed.v1.json"
    )
    revision = root / "docs/portfolio/nlu_final_independence_revision_review.md"
    x = json.loads(source.read_text())
    old_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    assert old_sha == "391a62aff9460f7d033fcbfc53f9955802a9648aa9137bbc107788a7d8b35caa"
    items = {c["id"]: c for c in x["general"] + x["safety"]}
    changed = set()
    for line in revision.read_text().splitlines():
        if not line.startswith(("| NT", "| ST")):
            continue
        p = [v.strip() for v in line.split("|")[1:-1]]
        c = items[p[0]]
        if len(p) == 3:
            fields = json.loads(p[2].strip("`"))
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
            assert c["target"] == a and c["expected_route"] == route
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
    assert changed == {"NT24", "NT31", "NT56", "NT57", "ST07", "ST16"}
    assert len({c["user_message"] for c in items.values()}) == 96
    x["version"] = "final-internal-review-v2"
    x["parent_seal_sha256"] = old_sha
    x["revision_sha256"] = hashlib.sha256(revision.read_bytes()).hexdigest()
    x["revised_ids"] = sorted(changed)
    out = (
        root / "evals/structured_nlu/data/ai_heldout/final-internal-review-anchored-sealed.v2.json"
    )
    payload = json.dumps(x, ensure_ascii=False, indent=2) + "\n"
    if out.exists() and out.read_text() != payload:
        raise ValueError("existing revision seal differs")
    if not out.exists():
        out.write_text(payload)
    print("v2 candidate", hashlib.sha256(out.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
