"""Audit the frozen G1 failure cohort from private journals, without inference.

Registered final replies were logged by the original runner. Detailed validator
errors are from a separate diagnostic rerun, not the original model outputs.
Only case keys and closed-set cause codes may be emitted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

G1 = "release-g1-kanana-32-lr-e573bf6"
PROBE = "recovery-5679463-v1"
HASHES = {
    "raw_dialogue.jsonl": "1110eb9b5acec9708f7b72ef883ec7d3025ab281259acdda4f983e31ee327765",
    "registered_completions.jsonl": "fc8a2b15cef390a916894b0f222e55d2ced4c6d25e3ed5f3e30b36160d4e1d8f",
    "probe.jsonl": "ce72933cb6bcfb1503f9c7c403996b6df3f505361cf404d8bc78aab47fbcc516",
}


def _rows(path: Path) -> list[dict[str, Any]]:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != HASHES[path.name]:
        raise ValueError(f"not the frozen audit input: {path.name}")
    return [json.loads(line) for line in data.splitlines()]


def _registered(raw: str) -> str:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return "invalid_json"
    if (
        isinstance(parsed, dict)
        and set(parsed) == {"action", "response"}
        and parsed["action"] in ("continue", "end")
        and isinstance(parsed["response"], str)
        and parsed["response"].strip()
    ):
        return "missing_etiquette_tip"
    raise ValueError("unexpected registered completion")


def _detailed(attempt: dict[str, str]) -> str:
    error = attempt.get("reason", "")
    if error.startswith("provide_details may include only fields missing from current_fields:"):
        return "existing_field_conflict"
    if error.startswith("user_action must be one of"):
        return "action_outside_state"
    if " must not include current-turn fields:" in error:
        return "action_field_conflict"
    if error == "response keys mismatch; missing=['change_field'], unexpected=[]":
        return "missing_change_field"
    if error.startswith("response keys mismatch; missing=[") and error.endswith("unexpected=[]"):
        return "missing_keys"
    if error == "change_field must be null unless user_action is change_detail":
        return "change_field_conflict"
    raise ValueError("unexpected diagnostic error")


def audit(root: Path) -> dict[str, list[str]]:
    failed = {}
    for row in _rows(root / G1 / "raw_dialogue.jsonl"):
        if row["http_status"] != 502:
            continue
        case = row["case_id"]
        if case in failed or row["response"]["error"]["code"] != "AI_RESPONSE_VALIDATION_FAILED":
            raise ValueError("expected one contract failure per failed dialogue")
        failed[case] = row["turn"]
    if len(failed) != 32:
        raise ValueError("incomplete G1 cohort")

    grouped = defaultdict(list)
    completions = defaultdict(list)
    for item in _rows(root / G1 / "registered_completions.jsonl"):
        if item["turn"] == failed.get(item["case_id"]):
            completions[item["case_id"]].append(item["raw"])
    for case, attempts in completions.items():
        if len(attempts) != 2 or _registered(attempts[0]) != "invalid_json":
            raise ValueError("unexpected registered retry path")
        grouped[_registered(attempts[1])].append(f"{case}/{failed.pop(case)}")

    probe = _rows(root / PROBE / "probe.jsonl")
    if len(completions) != 11 or [item["id"] for item in probe] != list(failed):
        raise ValueError("diagnostic cases do not match detailed G1 failures")
    for item in probe:
        case = item["id"]
        if item["status"] != 502 or len(item["rows"]) != 2:
            raise ValueError(f"{case}: failure not reproduced")
        grouped[_detailed(item["rows"][-1])].append(f"{case}/{failed[case]}")
    return dict(grouped)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Private journal root")
    args = parser.parse_args()
    for cause, keys in sorted(audit(args.root).items()):
        print(cause, len(keys), *keys)


if __name__ == "__main__":
    main()
