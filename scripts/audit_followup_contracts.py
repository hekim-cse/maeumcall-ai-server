"""Classify final refusals in the frozen 17-turn follow-up cohort.

RD17 has original generations. The other 16 classifications are from an
independent inference pass over prior requests, not the original completions.
Print only case ID, turn and evidence-qualified cause, never generation text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

BASE = Path("recovery-5679463-v1") / "identifier"
PROBE = Path("followup-34c4ea3") / "probe.jsonl"
HASHES = {
    BASE / "raw_dialogue.jsonl": "a46bb14c19cfab6f54f018b676fbea2773767f21ef6e0c1bfbdbea9b356034cf",
    BASE
    / "registered_completions.jsonl": "ca293a41dc5e665fd1be4f59d1b3a2b82169ea38dda99c96bd5905302d56b563",
    PROBE: "51bc9789a8c8eadd55b3833417e3bd054a9837eb1344ccd253abda178bde66f9",
}


def _rows(root: Path, relative: Path) -> list[dict[str, Any]]:
    raw = (root / relative).read_bytes()
    if hashlib.sha256(raw).hexdigest() != HASHES[relative]:
        raise ValueError(f"unexpected input digest for {relative.name}")
    return [json.loads(line) for line in raw.splitlines()]


def _cause(reason: str) -> str:
    if reason == "intent must be reservation or null":
        return "invalid_intent"
    if reason.startswith("user_action must be one of"):
        return "action_outside_state"
    if " must not include current-turn fields:" in reason:
        return "action_field_conflict"
    if reason.startswith("response keys mismatch; missing=[") and reason.endswith("unexpected=[]"):
        return "missing_keys"
    if reason.startswith("provide_details may include only fields missing from current_fields:"):
        return "existing_field_conflict"
    if reason == "provide_details requires at least one current-turn field":
        return "empty_delta"
    raise ValueError("unclassified validator failure")


def audit(root: Path) -> list[tuple[str, int, str]]:
    failed: dict[str, int] = {}
    for row in _rows(root, BASE / "raw_dialogue.jsonl"):
        if row["http_status"] != 502:
            continue
        case = row["case_id"]
        if case in failed or row["response"]["error"]["code"] != "AI_RESPONSE_VALIDATION_FAILED":
            raise ValueError("unexpected failure cohort")
        failed[case] = row["turn"]
    if len(failed) != 17 or failed.get("RD17") != 2:
        raise ValueError("incomplete failure cohort")

    original = [
        item
        for item in _rows(root, BASE / "registered_completions.jsonl")
        if item["turn"] == failed.get(item["case_id"])
    ]
    if len(original) != 2 or any(item["case_id"] != "RD17" for item in original):
        raise ValueError("unexpected registered retry sequence")
    for item in original:
        try:
            json.loads(item["raw"])
        except json.JSONDecodeError:
            continue
        raise ValueError("expected non-JSON registered output")
    labels = {"RD17": "original.invalid_json"}

    probe = _rows(root, PROBE)
    if [row["id"] for row in probe] != [key for key in failed if key != "RD17"]:
        raise ValueError("reproduced cases differ from original failures")
    for item in probe:
        if item["status"] != 502 or len(item["rows"]) != 2:
            raise ValueError("unexpected diagnostic outcome")
        labels[item["id"]] = "rerun." + _cause(item["rows"][-1]["reason"])
    return [(case, turn, labels[case]) for case, turn in failed.items()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Private journal root")
    args = parser.parse_args()
    for case, turn, category in audit(args.root):
        print(case, turn, category)


if __name__ == "__main__":
    main()
