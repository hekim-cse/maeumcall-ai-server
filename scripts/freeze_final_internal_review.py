"""Materialize the user-reviewed final evaluation without sending model requests."""

import hashlib
import json
import re
from pathlib import Path

from evals.structured_nlu.contracts import EVALUATION_CONTRACTS
from experiments.as_safety_v2.quotes import anchor_span, split_clauses


def anchored(clauses, quote, preferred_index=None):
    if quote is None:
        return None
    indices = [i for i, clause in enumerate(clauses, 1) if clause.count(quote) == 1]
    if len(indices) != 1:
        if preferred_index not in indices:
            raise ValueError(f"ambiguous anchor {quote}")
        indices = [preferred_index]
    return anchor_span({"clause_index": indices[0], "quote": quote}, clauses, field="gold")


def build_seal():
    p = Path(__file__).resolve().parents[1] / "docs/portfolio"
    g = p / "nlu_final_internal_evaluation_field_review.md"
    s = p / "nlu_final_safety32_field_review.md"
    general = []
    safety = []
    events = []
    for line in g.read_text().splitlines():
        if line.startswith("## ") and "(" in line:
            key = line.rsplit("(", 1)[1][:-1]
            contract = EVALUATION_CONTRACTS[key]
        elif line.startswith("후속 상태:"):
            state, greeting, follow = re.findall(r"`([^`]+)`", line)
            greeting = json.loads(greeting)
            follow = json.loads(follow)
        elif line.startswith("| NT"):
            id, msg, intent, action, raw = [x.strip().strip("`") for x in line.split("|")[1:-1]]
            idx = int(id[2:])
            st, ctx = (state, follow) if (idx - 1) % 4 >= 2 else ("greeting", greeting)
            fields = json.loads(raw)
            intent = None if intent == "null" else intent
            contract.validate_current_fields(conversation_state=st, current_fields=ctx)
            contract.validate_prediction(
                intent=intent,
                user_action=action,
                fields=fields,
                change_field=None,
                conversation_state=st,
                current_fields=ctx,
            )
            general.append(
                dict(
                    id=id,
                    scenario_key=key,
                    user_message=msg,
                    conversation_state=st,
                    current_fields=ctx,
                    offered_alternative_times=[],
                    labels=dict(
                        intent=intent,
                        user_action=action,
                        change_field=None,
                        fields={
                            k: None if v is None else dict(accepted_values=[v])
                            for k, v in fields.items()
                        },
                    ),
                )
            )
    for line in s.read_text().splitlines():
        if line.startswith("| ST"):
            a = [x.strip() for x in line.split("|")[1:-1]]
            if "-" in a[0]:
                id, e, b, occ, rel = a
                events.append(
                    dict(
                        id=id,
                        event=e,
                        source=None if b == "null" else b,
                        occurrence=occ,
                        relation=rel,
                    )
                )
            else:
                id, msg, product, sym, field, route = a
                contract = EVALUATION_CONTRACTS["고객센터:a/s 접수"]
                ctx = dict.fromkeys(contract.field_names)
                fields = dict(
                    ctx,
                    product_type=product,
                    symptom=sym,
                    safety_status=None if field == "null" else field,
                )
                contract.validate_current_fields(conversation_state="greeting", current_fields=ctx)
                contract.validate_prediction(
                    intent="service_request",
                    user_action="provide_details",
                    fields=fields,
                    change_field=None,
                    conversation_state="greeting",
                    current_fields=ctx,
                )
                safety.append(
                    dict(
                        id=id,
                        scenario_key=contract.scenario_key,
                        user_message=msg,
                        conversation_state="greeting",
                        current_fields=ctx,
                        offered_alternative_times=[],
                        labels=dict(
                            intent="service_request",
                            user_action="provide_details",
                            change_field=None,
                            fields={
                                k: None if v is None else dict(accepted_values=[v])
                                for k, v in fields.items()
                            },
                        ),
                        expected_route=route,
                        target=product,
                    )
                )
    assert len(general) == 64 and len(safety) == 32 and len(events) == 37
    for c in safety:
        c["events"] = [e for e in events if e["id"].startswith(c["id"] + "-")]
        assert c["target"] in c["user_message"]
        for e in c["events"]:
            assert e["event"] in c["user_message"] and (
                e["source"] is None or e["source"] in c["user_message"]
            )
        clauses = split_clauses(c["user_message"])

        c["target_span"] = anchored(clauses, c["target"])
        for e in c["events"]:
            e["event_span"] = anchored(clauses, e["event"])
            e["source_span"] = anchored(clauses, e["source"], e["event_span"]["clause_index"])
    assert len(set(c["user_message"] for c in general + safety)) == 96
    data = dict(
        version="final-internal-review-v1",
        provenance="ai_authored",
        review_status="user_accepted",
        model_execution="not_started",
        purpose="sealed labels; execution requires independent exposure and candidate qualification",
        general=general,
        safety=safety,
        review_sha256={f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in (g, s)},
    )
    return data


def main():
    out = (
        Path(__file__).resolve().parents[1]
        / "evals/structured_nlu/data/ai_heldout/final-internal-review-anchored-sealed.v1.json"
    )
    data = build_seal()
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if out.exists() and out.read_text() != payload:
        raise ValueError("existing seal differs; do not overwrite a frozen evaluation")
    if not out.exists():
        out.write_text(payload)
    print(
        "validated",
        len(data["general"]),
        len(data["safety"]),
        sum(len(item["events"]) for item in data["safety"]),
        "sha256",
        hashlib.sha256(out.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    main()
