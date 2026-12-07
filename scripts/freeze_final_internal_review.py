"""Materialize the user-reviewed final evaluation without sending model requests."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from evals.structured_nlu.contracts import EVALUATION_CONTRACTS
from experiments.as_safety_v2.evidence_graph import aggregate_event_routes, route_for
from experiments.as_safety_v2.quotes import anchor_span, split_clauses

ROOT = Path(__file__).resolve().parents[1]
REVIEW_DIR = ROOT / "docs/portfolio"
SEAL_PATH = (
    ROOT / "evals/structured_nlu/data/ai_heldout/final-internal-review-anchored-sealed.v1.json"
)


def validate_field_values(fields):
    for name, value in fields.items():
        if value is not None and (
            not isinstance(value, str) or not value.strip() or value != value.strip()
        ):
            raise ValueError(f"invalid gold field: {name}")


def publish_seal(out, data):
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if out.exists():
        if out.read_bytes() != payload:
            raise ValueError("existing seal differs; do not overwrite a frozen evaluation")
        return
    with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            try:
                os.link(temporary, out)
            except FileExistsError:
                if out.read_bytes() != payload:
                    raise ValueError(
                        "existing seal differs; do not overwrite a frozen evaluation"
                    ) from None
        finally:
            temporary.unlink()


def anchored(clauses, quote, preferred_index=None):
    if quote is None:
        return None
    if preferred_index is not None and quote in clauses[preferred_index - 1]:
        return anchor_span({"clause_index": preferred_index, "quote": quote}, clauses, field="gold")
    indices = [i for i, clause in enumerate(clauses, 1) if clause.count(quote) == 1]
    if len(indices) != 1:
        if preferred_index not in indices:
            raise ValueError(f"ambiguous anchor {quote}")
        indices = [preferred_index]
    return anchor_span({"clause_index": indices[0], "quote": quote}, clauses, field="gold")


def build_seal(p=REVIEW_DIR):
    g = p / "nlu_final_internal_evaluation_field_review.md"
    s = p / "nlu_final_safety32_field_review.md"
    g_bytes, s_bytes = g.read_bytes(), s.read_bytes()
    general = []
    safety = []
    events = []
    for line in g_bytes.decode("utf-8").splitlines():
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
            validate_field_values(fields)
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
    for line in s_bytes.decode("utf-8").splitlines():
        if line.startswith("| ST"):
            a = [x.strip() for x in line.split("|")[1:-1]]
            if "-" in a[0]:
                id, e, b, occ, rel = a
                if occ not in {"observed", "uncertain", "nonoccurring"}:
                    raise ValueError(f"{id}: invalid occurrence")
                if rel not in {"current", "other", "unknown"}:
                    raise ValueError(f"{id}: invalid relation")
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
                validate_field_values(fields)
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
    for cases, prefix, count in ((general, "NT", 64), (safety, "ST", 32)):
        if [case["id"] for case in cases] != [f"{prefix}{i:02d}" for i in range(1, count + 1)]:
            raise ValueError(f"{prefix}: missing, duplicate, or out-of-order case ID")
    case_ids = {case["id"] for case in safety}
    event_ids = [event["id"] for event in events]
    if len(events) != 37 or len(set(event_ids)) != 37:
        raise ValueError("missing or duplicate event IDs")
    if any(
        e.partition("-")[0] not in case_ids or not re.fullmatch(r"ST[0-9]{2}-[1-9][0-9]*", e)
        for e in event_ids
    ):
        raise ValueError("orphan or malformed event ID")
    for c in safety:
        c["events"] = [e for e in events if e["id"].startswith(c["id"] + "-")]
        if not c["events"]:
            raise ValueError(f"{c['id']}: missing event")
        route = aggregate_event_routes(
            [
                "collecting_service_request"
                if e["occurrence"] == "nonoccurring"
                else route_for(e["occurrence"], e["relation"])
                for e in c["events"]
            ]
        )
        expected = {
            "collecting_service_request": "일반 접수",
            "confirming_safety_status": "상태 확인",
            "safety_action_required": "즉시 보호",
        }[route]
        if expected != c["expected_route"]:
            raise ValueError(f"{c['id']}: route differs from reviewed events")
        clauses = split_clauses(c["user_message"])

        c["target_span"] = anchored(clauses, c["target"])
        for e in c["events"]:
            e["event_span"] = anchored(clauses, e["event"])
            e["source_span"] = anchored(clauses, e["source"], e["event_span"]["clause_index"])
    if len({c["user_message"] for c in general + safety}) != 96:
        raise ValueError("duplicate utterance")
    data = dict(
        version="final-internal-review-v1",
        provenance="ai_authored",
        review_status="user_accepted",
        model_execution="not_started",
        purpose="sealed labels; execution requires independent exposure and candidate qualification",
        general=general,
        safety=safety,
        review_sha256={
            g.name: hashlib.sha256(g_bytes).hexdigest(),
            s.name: hashlib.sha256(s_bytes).hexdigest(),
        },
    )
    return data


def main():
    out = SEAL_PATH
    data = build_seal()
    publish_seal(out, data)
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
