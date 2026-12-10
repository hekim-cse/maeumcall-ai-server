"""Freeze reviewed fictional public-recall bulk cases, without training release."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_public_recall_adoption import _canonical, _pinned, _sha

DRAFTS = ROOT / "evals/structured_nlu/drafts/public_recall_bulk_review_v1"
DOCS = ROOT / "docs/portfolio"
OUTPUT = DATA / "as-safety-public-recall-bulk-adopted.v1.json"
INPUT_HASHES = {
    "bulk-authoring-roots.v1.json": "9f6dfa4c473f87098fe1dd556f24953bbef7bf510b48c12bea75dec494ecc4ba",
    "lineage-audit.v1.json": "ebb0e8fe01aa5f6b623e62a5e7c5f6c954d11eaa3c4e24ac3d78f000ce1ebc89",
    "liquid-supplement-roots.v1.json": "393c55f5e2e73caff7ae3af9a6e2fa4a6173efb82ed0ba38a9fafbb62ef0bd31",
    "source-audit.v1.json": "92ae203965064ec99c3b8f03099bbb56bb291fa1e4534b660a19254fc30cc473",
    "targeted-page-audit.v1.json": "1db36512e3eeeabd9a33a2f424d816f2dd9852f4c7a9b64390b57b30cf06d315",
    "train-a-utterances.v1.json": "795baa02edbb3d771141860e76d09c7b287a9dc1d1be73f96542618e2acbbf19",
    "train-b-utterances.v1.json": "b457eb23b41459a5a272b7dd1eb794afcd6f2952a99ef74cebb131ff96b60ee2",
    "utterance-pre-review-audit.v1.json": "d4d9baab2ac510e94e69f3430dbd7a97a173227862c88589c328b12dfb4abbc6",
    "utterance-semantic-review.v1.json": "85d78c1832599692b92cfa7595963e187a62622efd1cecb352740b0257510272",
    "validation-utterances.v1.json": "77af0492eee7a7e67ede9b5797124d3632680f919fd648542d179a4995ec6c0e",
}
REVIEW_HASHES = {
    "nlu_safety_public_recall_bulk_review_index.md": "095e570a07125b54e5f5b3ef3e3d5a269c85e3b3dd56f02808a9534dbab02919",
    "nlu_safety_public_recall_bulk_source_review.md": "286b0388bd17fff6a570a3061e39fe869b564d50d92c099b8ebce596c7c86fa3",
    "nlu_safety_public_recall_bulk_train_a_review.md": "7d53db99cb5d172c1c183f87ffc76a6d3ecafc8317f8c2e8bca770915a7899fd",
    "nlu_safety_public_recall_bulk_train_b_review.md": "b2bc395ce3c0d9d44b7eaba7eb0bcd6694e7df1703aefe10c1964ef5670dc81f",
    "nlu_safety_public_recall_bulk_validation_review.md": "b2a7ee61fa2ecad0b1c6bbf2ccbceba82384da78eff634cc50aacd2ba5f62f26",
}
USER_QUESTION = "306개 발화와 사건 정답, 원천 및 추가 분할 보류 판단을 모두 제안대로 채택할까?"
USER_STATEMENT = "웅웅 전부 채택!!"
HELD_ROOT_IDS = {"BRT005", "BRT101", "BRV009", "BRV014", "BRV029", "LT05", "LV01", "LV02"}
STATES = {"observed", "uncertain", "nonoccurring"}
EXPECTED_CASE_COUNTS = {"train": 228, "validation": 78}
EXPECTED_POST_HOLD = {"train": 222, "validation": 68}
EXPECTED_OCCURRENCE = {
    "train": {"observed": 91, "uncertain": 26, "nonoccurring": 48, "none": 63},
    "validation": {"observed": 22, "uncertain": 16, "nonoccurring": 19, "none": 21},
}


def _review_cases(reviews):
    result = {}
    for name, text in reviews.items():
        if not name.endswith(("train_a_review.md", "train_b_review.md", "validation_review.md")):
            continue
        for line in text.splitlines():
            if not re.match(r"^\| (?:BR[TV]\d{3}|L[TV]\d{2})-[AB] \|", line):
                continue
            cells = [c.strip() for c in line[1:-1].split("|")]
            if not line.endswith("|") or len(cells) != 6 or not all(cells):
                raise ValueError("invalid reviewed case row")
            cid, notice, message, quote, status, hold = cells
            if cid in result or status not in STATES | {"none"}:
                raise ValueError("duplicate or invalid review label")
            if status == "none":
                if quote != "공란":
                    raise ValueError("none label must not have quote")
                events = []
            else:
                match = re.fullmatch(r"`([^`]+)`", quote)
                if not match:
                    raise ValueError("reviewed event quote must be literal")
                events = [{"quote": match[1], "occurrence_status": status}]
            result[cid] = (notice, message, events, hold)
    if len(result) != 306:
        raise ValueError("reviewed case coverage differs")
    return result


def _anchor(message, quote):
    if not isinstance(quote, str) or not quote.strip() or quote != quote.strip():
        raise ValueError("reviewed event quote must not be blank or padded")
    clauses = split_clauses(message)
    if message.count(quote) != 1:
        raise ValueError("reviewed quote must be unique in full utterance")
    indices = [idx for idx, clause in enumerate(clauses, 1) if quote in clause]
    if len(indices) != 1:
        raise ValueError("reviewed quote does not belong to one clause")
    return anchor_span({"quote": quote, "clause_index": indices[0]}, clauses, field="event")


def _build(drafts, reviews):
    # Validate structure and relationships in addition to exact-byte pins in the public loader.
    if set(drafts) != set(INPUT_HASHES) or set(reviews) != set(REVIEW_HASHES):
        raise ValueError("bulk review inputs differ")
    # Cross-check rendered review against the authored rows. Independent digest pinning in the loader
    # prevents subtle, coordinated policy changes to these historical sources.
    authored = drafts["bulk-authoring-roots.v1.json"]
    source = drafts["source-audit.v1.json"]
    lineage = drafts["lineage-audit.v1.json"]
    liquid = drafts["liquid-supplement-roots.v1.json"]
    semantic = drafts["utterance-semantic-review.v1.json"]
    if (
        authored["source_audit_sha256"] != INPUT_HASHES["source-audit.v1.json"]
        or authored["lineage_audit_sha256"] != INPUT_HASHES["lineage-audit.v1.json"]
        or semantic["review_input_sha256"] != INPUT_HASHES["utterance-pre-review-audit.v1.json"]
    ):
        raise ValueError("bulk provenance manifest differs")
    source_groups = {g["source_campaign_group_id"]: g for g in source["groups"]}
    if len(source_groups) != 185:
        raise ValueError("source group coverage differs")
    source_holds = {
        gid
        for gid, g in source_groups.items()
        if g["proposed_disposition"] == "hold_pending_scope_or_lineage_review"
    } | set(lineage["held_group_ids"])
    if len(source_holds) != 44 or source_holds != set(authored["held_group_ids"]):
        raise ValueError("source hold union differs")
    holds = semantic["additional_draft_root_holds"]
    if set(holds) != HELD_ROOT_IDS or not all(
        isinstance(v, str) and v.strip() for v in holds.values()
    ):
        raise ValueError("adopted root holds differ")
    roots = {}
    covered = set()
    notices = {
        number for group in source_groups.values() for number in group["source_notice_numbers"]
    }
    for r in authored["roots"]:
        rid, gid = r["root_id"], r["source_campaign_group_id"]
        g = source_groups[gid]
        primary = next(
            x
            for x in g["notice_records"]
            if x["notice_number"] == g["representative_notice_number"]
        )
        if (
            rid in roots
            or gid in covered
            or gid in source_holds
            or any(
                r[k] != g[k]
                for k in (
                    "assigned_intent",
                    "source_notice_numbers",
                    "representative_notice_number",
                )
            )
            or any(
                r[k] != primary[k]
                for k in (
                    "notice_date",
                    "product_name",
                    "title",
                    "hazard_hints",
                    "source_row_ordinal",
                    "source_record_sha256",
                    "source_parsed_row_sha256",
                )
            )
        ):
            raise ValueError("bulk root source metadata or preassignment differs")
        roots[rid] = deepcopy(r)
        covered.add(gid)
    if covered != set(source_groups) - source_holds or len(roots) != 141:
        raise ValueError("bulk retained root coverage differs")
    supplement_notices = set()
    for r in liquid["roots"]:
        rid, notice = r["root_id"], r["notice_number"]
        if (
            rid in roots
            or notice in notices
            or notice in supplement_notices
            or r["source_fact_sha256"]
            != _sha(
                _canonical(
                    {
                        k: r[k]
                        for k in (
                            "notice_number",
                            "notice_date",
                            "source_url",
                            "product_context",
                            "paraphrased_public_fact",
                        )
                    }
                )
            )
            or r["customer_message_is_real"] is not False
            or r["independence_established"] is not False
        ):
            raise ValueError("liquid supplement provenance differs")
        roots[rid] = deepcopy(r)
        supplement_notices.add(notice)
    if len(roots) != 153 or len(liquid["held_source_groups"]) != 7:
        raise ValueError("supplement root coverage differs")
    for rid, root in roots.items():
        root.update(
            historical_authoring_status=root["authoring_status"],
            authoring_status="two_fictional_utterances_adopted",
            review_status="adopted",
            independent_split_status="held" if rid in holds else "provisional_assignment_only",
            split_hold_reason=holds.get(rid),
            training_eligible=False,
        )
    reviewed = _review_cases(reviews)
    cases = {}
    counts = {intent: Counter() for intent in EXPECTED_CASE_COUNTS}
    for filename, expected_intent, expected_context in (
        ("train-a-utterances.v1.json", "train", "agent-bulk-train-a"),
        ("train-b-utterances.v1.json", "train", "agent-bulk-train-b"),
        ("validation-utterances.v1.json", "validation", "agent-bulk-validation"),
    ):
        for c in drafts[filename]["cases"]:
            rid, cid = c["root_id"], c["id"]
            r = roots[rid]
            notice = r.get("representative_notice_number", r.get("notice_number"))
            if (
                cid in cases
                or cid not in (f"{rid}-A", f"{rid}-B")
                or r["assigned_intent"] != expected_intent
                or c.get("assigned_intent", expected_intent) != expected_intent
                or c["source_notice_number"] != notice
                or c["authoring_context"] != expected_context
            ):
                raise ValueError("case identity or source relationship differs")
            events = c["proposed_events"]
            message = c["user_message"]
            hold_text = holds.get(rid, "미채택 초안")
            if (
                reviewed[cid] != (notice, message, events, hold_text)
                or c["proposed_none"] is not (not events)
                or len(events) > 1
            ):
                raise ValueError("case differs from reviewed exact event/none/hold label")
            references = []
            for idx, event in enumerate(events, 1):
                if (
                    set(event) != {"quote", "occurrence_status"}
                    or event["occurrence_status"] not in STATES
                ):
                    raise ValueError("invalid occurrence label")
                ref = _anchor(message, event["quote"])
                references.append(
                    {
                        **ref,
                        "id": f"{cid}-E{idx:02}",
                        "occurrence_status": event["occurrence_status"],
                    }
                )
                counts[expected_intent][event["occurrence_status"]] += 1
            if not events:
                counts[expected_intent]["none"] += 1
            cases[cid] = {
                **deepcopy(c),
                "assigned_intent": expected_intent,
                "references": references,
                "message_sha256": _sha(message.encode("utf-8")),
                "review_status": "adopted",
                "independent_split_status": r["independent_split_status"],
                "split_hold_reason": r["split_hold_reason"],
                "training_eligible": False,
                "training_authorized": False,
                "negative_candidates": [],
            }
    if (
        set(cases) != {f"{rid}-{suffix}" for rid in roots for suffix in "AB"}
        or set(reviewed) != set(cases)
        or counts != EXPECTED_OCCURRENCE
        or Counter(c["assigned_intent"] for c in cases.values()) != EXPECTED_CASE_COUNTS
        or Counter(c["assigned_intent"] for c in cases.values() if c["split_hold_reason"] is None)
        != EXPECTED_POST_HOLD
    ):
        raise ValueError("adopted labels or post-hold counts differ")
    groups = semantic["unheld_stress_group_members"]
    grouped = [rid for group in groups for rid in group]
    if (
        len(grouped) != len(set(grouped))
        or set(grouped) != set(roots) - set(holds)
        or any(len({roots[rid]["assigned_intent"] for rid in group}) != 1 for group in groups)
    ):
        raise ValueError("stress grouping coverage or partition differs")
    if Counter(roots[group[0]]["assigned_intent"] for group in groups) != {
        "train": 102,
        "validation": 32,
    }:
        raise ValueError("stress group counts differ")
    return {
        "scope": "user_adopted_bulk_fictional_development_labels_no_training_release",
        "adoption": {
            "user_question": USER_QUESTION,
            "user_statement": USER_STATEMENT,
            "decision_date": "2026-12-11",
            "input_hashes": dict(INPUT_HASHES),
            "review_hashes": dict(REVIEW_HASHES),
        },
        "summary": {
            "roots": 153,
            "cases": 306,
            "references": 222,
            "none": 84,
            "held_pre_authoring_bulk_groups": 44,
            "held_pre_authoring_supplement_groups": 7,
            "held_draft_roots": 8,
            "held_draft_cases": 16,
            "provisional_root_counts": dict(semantic["proposed_root_counts_after_hold"]),
            "provisional_case_counts": dict(EXPECTED_POST_HOLD),
            "occurrence_counts_by_intent": deepcopy(EXPECTED_OCCURRENCE),
            "stress_group_counts": dict(semantic["stress_group_counts_after_hold"]),
            "approved_negative_count": 0,
            "training_eligible_cases": 0,
        },
        "held_source_group_ids": sorted(source_holds),
        "adopted_root_hold_ids": sorted(holds),
        "supplement_pre_authoring_holds": deepcopy(liquid["held_source_groups"]),
        "stress_group_members": deepcopy(groups),
        "roots": list(roots.values()),
        "cases": list(cases.values()),
        "source_independence_established": False,
        "independent_human_authorship_established": False,
        "real_customer_utterances": False,
        "user_review_completed": True,
        "training_authorized": False,
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
    }


def load_adopted():
    drafts = {
        name: json.loads(_pinned(DRAFTS / name, digest)) for name, digest in INPUT_HASHES.items()
    }
    reviews = {
        name: _pinned(DOCS / name, digest).decode("utf-8") for name, digest in REVIEW_HASHES.items()
    }
    return _build(drafts, reviews)


def artifact_bytes(ledger):
    return (json.dumps(ledger, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=str, default=str(OUTPUT))
    args = parser.parse_args()
    publish_bytes(Path(args.output), artifact_bytes(load_adopted()))


if __name__ == "__main__":
    main()
