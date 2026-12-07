"""Verify only the attested prefix of an interrupted v1 pair run; never finalize it."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_inventory_selection as prior


def audit(directory, gate_directory, termination):
    protocol = v1.committed_protocol(gate_directory)
    if (
        termination["status"] != "exited"
        or not termination["oom_killed"]
        or termination["exit_code"] != 137
    ):
        raise ValueError("unexpected interruption evidence")
    if termination["memory_bytes"] != 4 * 1024**3 or termination["restart_count"] != 0:
        raise ValueError("unexpected v1 runtime")
    if (directory / "result.json").exists():
        raise ValueError("interrupted run already has a final result")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        p.stat().st_mode & 0o777 != 0o600 for p in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    coverages, rows = [], []
    missing = []
    for case, arm, lattice, record, view in v1.requests(gate_directory):
        ident = v1.call_id(case, arm)
        coverages.append(dict(id=case["id"], arm=arm, **v1.coverage(case, lattice, view)))
        path = directory / f"{ident}.json"
        summary_path = directory / f"{ident}.summary.json"
        if not path.exists() and not summary_path.exists():
            missing.append(ident)
            continue
        if missing or not path.exists() or not summary_path.exists():
            raise ValueError("noncontiguous or incomplete evidence pair")
        raw = json.loads(path.read_bytes())
        digest = prior.request_digest(view["messages"], view["schema"])
        if raw["request_sha256"] != digest or digest != protocol["request_sha256"][ident]:
            raise ValueError("request hash differs")
        if raw["finish_reason"] != "stop" or raw["transport_error"] is not None:
            raise ValueError("unexpected invalid response in prefix")
        row = v1.score(case, arm, lattice, record, view, raw["raw"], raw["finish_reason"])
        row.update(
            raw_sha256=prior.sha(path),
            request_sha256=digest,
            latency_ms=raw["latency_ms"],
            recorded_gate_latency_ms=record["latency_ms"],
        )
        if not row["contract_valid"] or json.loads(summary_path.read_bytes()) != row:
            raise ValueError("prefix evidence differs")
        rows.append(row)
    expected = {
        name
        for row in rows
        for name in (f"{row['id']}-{row['arm']}.json", f"{row['id']}-{row['arm']}.summary.json")
    }
    # A stop can leave one valid but unpaired call; summarize counts only complete pairs.
    if {p.name for p in directory.iterdir()} != expected or not missing or not rows:
        raise ValueError("interrupted prefix inventory differs")
    return {
        "scope": "interrupted_v1_prefix_only_no_final_attestation",
        "protocol_sha256": prior.sha(v1.PROTOCOL),
        "termination": termination,
        "first_unrecorded_call": missing[0],
        "unrecorded_call_ids": missing,
        "final_attestation": False,
        "summary": v1.summarize(coverages, rows),
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw-directory", type=Path, required=True)
    parser.add_argument("--gate-directory", type=Path, required=True)
    parser.add_argument("--termination", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            audit(
                args.raw_directory, args.gate_directory, json.loads(args.termination.read_bytes())
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
