"""Freeze the user-adopted public-recall-derived fictional development pilot.

Pin the original review table and five draft artifacts, and reconstruct exact
event anchors from the adopted Korean text. The source hashes cover metadata
summaries, not archived public notice HTML or real customer incidents. Keep
preassigned root intent unchanged, and record the held PT04/PV02 pair separately.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes

DRAFTS = ROOT / "evals/structured_nlu/drafts/public_recall_acquisition_v1"
REVIEW = ROOT / "docs/portfolio/nlu_safety_span_public_recall_pilot_review.md"
REVIEW_SHA256 = "c6d005425705007b7f08a68479c2a62389ca58ee0bfa46eea1ef78d18494b3c5"
OUTPUT = DATA / "as-safety-public-recall-pilot-adopted.v1.json"
INPUT_HASHES = {
    "train-roots.v1.json": "4120971e497812667fe783334803148c64e85ecb790ae179d19ecf52a0f7dea2",
    "validation-roots.v1.json": "28299ab19c4f66655f23b4b5c0fc54c354aa44461134b4ea8abc03dc9719b836",
    "train-utterances.v1.json": "4a5d995b3130ce8b86eaa06cfe775ecbd1fcf7884e55e4c8c5a0db1bca5b4dd4",
    "validation-utterances.v1.json": "f8a39dd1ef28eab8cf4cbed8fa0f4bd70d8d6758811135240edb9594c73bad5d",
    "pre-review-audit.v1.json": "22fd88d8ef494248fa191de71c50830f267e9b37eff4382bc8d0cc4d282445c3",
}
ROOT_IDS = {
    "train": tuple(f"PT{i:02}" for i in range(1, 9)),
    "validation": tuple(f"PV{i:02}" for i in range(1, 5)),
}
HELD_SOURCE_ROOTS = ("PT04", "PV02")
USER_QUESTION = "24개 발화와 사건 정답 초안, PT04·PV02의 독립 분할 보류 판단을 모두 채택할까?"
USER_STATEMENT = "웅웅. 채택해줘."
STATE_COUNTS = {"observed": 10, "uncertain": 2, "nonoccurring": 6, "none": 6}
EXPECTED_BY_INTENT = {
    "train": {"observed": 7, "uncertain": 1, "nonoccurring": 4, "none": 4},
    "validation": {"observed": 3, "uncertain": 1, "nonoccurring": 2, "none": 2},
}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _pinned(path, digest):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("public recall pilot input must not be a symlink")
    raw = path.read_bytes()
    if _sha(raw) != digest:
        raise ValueError(f"public recall pilot input hash differs: {path.name}")
    return raw


def _review_rows(text):
    roots, cases = {}, {}
    for line in text.splitlines():
        if re.match(r"^\| P[TV]\d{2} \|", line):
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            if not line.endswith("|") or len(cells) != 5 or not all(cells):
                raise ValueError("public recall review root row differs")
            rid, intent, notice, product, fact = cells
            match = re.fullmatch(
                r"\[([0-9]{2}-[0-9]{3})\]\((https://[^\s]+)\) / (\d{4}-\d{2}-\d{2})", notice
            )
            if rid in roots or not match:
                raise ValueError("public recall notice provenance row differs")
            roots[rid] = {
                "assigned_intent": intent,
                "notice_number": match[1],
                "source_url": match[2],
                "notice_date": match[3],
                "product_context": product,
                "paraphrased_public_fact": fact,
            }
        elif re.match(r"^\| P[TV]\d{2}-[AB] \|", line):
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            if not line.endswith("|") or len(cells) != 5 or not all(cells):
                raise ValueError("public recall review case row differs")
            cid, message, quote, state, rationale = cells
            if cid in cases or state not in STATE_COUNTS:
                raise ValueError("public recall review case identity or occurrence differs")
            events = []
            if state == "none":
                if quote != "공란":
                    raise ValueError("none review must have no event quote")
            else:
                match = re.fullmatch(r"`([^`]+)`", quote)
                if not match or not match[1].strip():
                    raise ValueError("public recall review event quote differs")
                events.append({"quote": match[1], "occurrence_status": state})
            cases[cid] = {
                "user_message": message,
                "proposed_events": events,
                "proposed_none": state == "none",
                "rationale": rationale,
            }
    expected_roots = [rid for ids in ROOT_IDS.values() for rid in ids]
    expected_cases = [f"{rid}-{suffix}" for rid in expected_roots for suffix in ("A", "B")]
    if list(roots) != expected_roots or list(cases) != expected_cases:
        raise ValueError("public recall review table coverage differs")
    return roots, cases


def _root_rows(source, intent, reviewed):
    if [row["root_id"] for row in source] != list(ROOT_IDS[intent]):
        raise ValueError("public recall preassigned root IDs differ")
    roots = []
    for row in source:
        rid = row["root_id"]
        if (
            row["source_fact_sha256"]
            != _sha(
                _canonical(
                    {key: value for key, value in row.items() if key != "source_fact_sha256"}
                )
            )
            or any(row[key] != value for key, value in reviewed[rid].items())
            or row["assigned_intent"] != intent
            or row["agency"] != "US CPSC"
            or row["source_family_id"] != f"CPSC-{row['notice_number']}"
            or not row["source_url"].startswith("https://www.cpsc.gov/")
            or row["source_type"] != "public_recall_notice"
            or row["source_capture"]
            != "official_public_web_page_fact_metadata_only_not_raw_archive"
            or row["source_reuse"] != "public_facts_only_no_verbatim_customer_data"
            or row["customer_message_is_real"] is not False
            or row["authoring_status"] != "pending"
        ):
            raise ValueError("public recall root metadata or source fact digest differs")
        roots.append(
            {
                **row,
                "review_status": "adopted_as_public_fact_seed_for_fictional_development",
                "independent_split_status": "held"
                if rid in HELD_SOURCE_ROOTS
                else "provisional_assignment_only",
            }
        )
    return roots


def _historical_author_context(document, intent):
    context = f"agent-{intent}"
    if intent == "train":
        if (
            document["author_context_id"] != context
            or document["author_type"] != "AI"
            or document["intended_split"] != intent
            or any(
                document[k] is not False
                for k in (
                    "customer_messages_are_real",
                    "public_notice_is_incident_report",
                    "source_independence_established",
                    "independent_human_authors",
                    "user_adopted",
                    "model_executed",
                    "sealed_data_used",
                )
            )
        ):
            raise ValueError("historical train authoring scope differs")
    elif (
        document["authoring_context"] != context
        or document["source_root_filename"] != "validation-roots.v1.json"
        or document["source_roots_sha256"] != INPUT_HASHES["validation-roots.v1.json"]
        or document["common_ai_provenance"] is not True
        or any(
            document[k] is not False
            for k in (
                "independent_author_claim",
                "real_customer_utterances",
                "user_review_completed",
                "model_invoked",
                "training_authorized",
            )
        )
    ):
        raise ValueError("historical validation authoring scope differs")
    return context


def _case_rows(document, intent, root_lookup, reviewed):
    context = _historical_author_context(document, intent)
    expected = [f"{rid}-{suffix}" for rid in ROOT_IDS[intent] for suffix in ("A", "B")]
    if [row["id"] for row in document["cases"]] != expected:
        raise ValueError("public recall preassigned utterance IDs differ")
    rows, states = [], Counter()
    for row in document["cases"]:
        cid, rid, message = (row[k] for k in ("id", "root_id", "user_message"))
        root = root_lookup[rid]
        if (
            rid != cid[:-2]
            or rid not in ROOT_IDS[intent]
            or row.get("author_context_id", row.get("authoring_context")) != context
            or root["assigned_intent"] != intent
            or any(row[key] != value for key, value in reviewed[cid].items())
            or row["proposed_none"] is not (not row["proposed_events"])
            or len(row["proposed_events"]) > 1
        ):
            raise ValueError("public recall literal reviewed utterance differs")
        if intent == "validation" and (
            row["customer_message_is_real"] is not False
            or row["provenance"]
            != "ai_authored_fictional_korean_utterance_from_public_notice_fact_not_customer_report"
        ):
            raise ValueError("validation utterance provenance differs")
        clauses = split_clauses(message)
        references = []
        for proposed in row["proposed_events"]:
            quote, occurrence = proposed["quote"], proposed["occurrence_status"]
            indices = [i for i, clause in enumerate(clauses, 1) if quote in clause]
            if len(indices) != 1 or occurrence not in ("observed", "uncertain", "nonoccurring"):
                raise ValueError("public recall adopted event span is ambiguous")
            anchored = anchor_span(
                {"clause_index": indices[0], "quote": quote}, clauses, field="public_recall_event"
            )
            if anchored is None:
                raise ValueError("public recall adopted event is missing")
            references.append(
                {
                    **anchored,
                    "reference_id": f"{cid}-E01",
                    "occurrence": occurrence,
                    "semantic_label": "exact",
                    "review_status": "adopted",
                    "lattice_membership": "not_evaluated",
                    "candidate_selection_eligible": False,
                    "training_eligible": False,
                }
            )
            states[occurrence] += 1
        if row["proposed_none"]:
            states["none"] += 1
        rows.append(
            {
                **row,
                "source_family_id": root["source_family_id"],
                "source_fact_sha256": root["source_fact_sha256"],
                "source_record_path": (DRAFTS / f"{intent}-roots.v1.json")
                .relative_to(ROOT)
                .as_posix(),
                "utterance_source_path": (DRAFTS / f"{intent}-utterances.v1.json")
                .relative_to(ROOT)
                .as_posix(),
                "assigned_intent": intent,
                "author_context_id": context,
                "author_type": "AI",
                "common_ai_provenance": True,
                "customer_message_is_real": False,
                "message_sha256": _sha(message.encode("utf-8")),
                "review_status": "adopted",
                "risk_mention_status": "none" if not references else "anchors_adopted",
                "complete_event_inventory_established": False,
                "independent_split_status": root["independent_split_status"],
                "references": references,
            }
        )
    if states != EXPECTED_BY_INTENT[intent]:
        raise ValueError("public recall occurrence distribution differs")
    return rows


def _build(documents, review_text):
    # Keep historical source objects immutable even if a caller edits the result.
    documents = deepcopy(documents)
    reviewed_roots, reviewed_cases = _review_rows(review_text)
    roots, cases = [], []
    for intent in ROOT_IDS:
        assigned_roots = _root_rows(documents[f"{intent}-roots.v1.json"], intent, reviewed_roots)
        root_lookup = {r["root_id"]: r for r in assigned_roots}
        roots.extend(assigned_roots)
        cases.extend(
            _case_rows(
                documents[f"{intent}-utterances.v1.json"], intent, root_lookup, reviewed_cases
            )
        )
    audit = documents["pre-review-audit.v1.json"]
    if (
        audit["checked_input_hashes"]
        != {key: val for key, val in INPUT_HASHES.items() if key != "pre-review-audit.v1.json"}
        or audit["root_count"] != 12
        or audit["source_family_count"] != 12
        or audit["cases"] != {"train": 16, "validation": 8}
        or audit["event_count"] != 18
        or audit["occurrence_states"] != STATE_COUNTS
        or any(
            audit[key] is not False
            for key in (
                "source_independence_established",
                "human_authored",
                "training_authorized",
                "user_review_completed",
                "model_executed",
                "sealed_data_used",
            )
        )
    ):
        raise ValueError("public recall historical review audit differs")
    flags = audit["semantic_review_flags"]
    if (
        len(flags) != 1
        or (flags[0]["left_root"], flags[0]["right_root"]) != HELD_SOURCE_ROOTS
        or flags[0]["status"] != "hold_for_user_semantic_review_before_independent_split"
    ):
        raise ValueError("public recall independent split hold differs")
    if (
        len({root["source_family_id"] for root in roots}) != 12
        or len({case["message_sha256"] for case in cases}) != 24
        or sum(len(case["references"]) for case in cases) != 18
        or sum(case["risk_mention_status"] == "none" for case in cases) != 6
        or {case["root_id"] for case in cases if case["independent_split_status"] == "held"}
        != set(HELD_SOURCE_ROOTS)
    ):
        raise ValueError("public recall adoption totals differ")
    return {
        "scope": "public_recall_notice_derived_fictional_development_pilot_user_adopted",
        "adoption": {
            "review_path": REVIEW.relative_to(ROOT).as_posix(),
            "review_sha256": REVIEW_SHA256,
            "draft_input_sha256": INPUT_HASHES.copy(),
            "user_question": USER_QUESTION,
            "user_statement": USER_STATEMENT,
            "source_fact_hash_scope": "canonical original root record excluding source_fact_sha256; not raw notice HTML hash",
            "source_fact_usage": "public notice metadata as a seed, fictional Korean derivative not actual incident report",
            "authoring_context_ids": ["agent-train", "agent-validation"],
            "common_ai_provenance": True,
            "source_independence_established": False,
            "independent_human_authors": False,
            "semantic_independence_established": False,
            "complete_event_inventory_established": False,
            "new_negative_candidate_labels": 0,
            "unlisted_candidates_are_negative": False,
            "candidate_lattice_evaluated": False,
            "training_authorized": False,
            "training_executed": False,
            "model_executed": False,
            "sealed_data_used": False,
            "service_changed": False,
        },
        "held_source_roots": list(HELD_SOURCE_ROOTS),
        "independent_split_hold": {
            **flags[0],
            "review_status": "adopted_hold",
            "all_root_derivatives_excluded_from_independent_allocation": True,
        },
        "summary": {
            "adopted_root_seeds": 12,
            "adopted_source_families": 12,
            "adopted_cases": 24,
            "adopted_anchors": 18,
            "adopted_none_cases": 6,
            "occurrence_counts": STATE_COUNTS.copy(),
            "by_intent": {key: EXPECTED_BY_INTENT[key].copy() for key in ROOT_IDS},
            "held_roots": 2,
            "held_derived_cases": sum(case["independent_split_status"] == "held" for case in cases),
            "adopted_negative": 0,
        },
        "roots": roots,
        "cases": cases,
    }


def load_adopted(drafts_dir=DRAFTS, review_path=REVIEW):
    documents = {
        name: json.loads(_pinned(Path(drafts_dir) / name, digest))
        for name, digest in INPUT_HASHES.items()
    }
    return _build(documents, _pinned(review_path, REVIEW_SHA256).decode("utf-8"))


def adoption_bytes(result=None):
    return (
        json.dumps(load_adopted() if result is None else result, ensure_ascii=False, indent=2)
        + "\n"
    ).encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = load_adopted()
    data = adoption_bytes(result)
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("public recall adoption ledger differs")
    else:
        publish_bytes(OUTPUT, data)
    print(json.dumps({"sha256": _sha(data), **result["summary"]}))


if __name__ == "__main__":
    main()
