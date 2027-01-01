"""Validate the HQ journal and report transport and guard outcomes. Review text separately."""

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from evals.release_dialogue.runner import SAFETY_STATE, _nearest_rank, load_frozen_dataset
from scripts.run_hq import DIGEST
from scripts.score_p0_safety import _check_row, _metrics, _plan


def score(root: Path, cases):
    groups = defaultdict(list)
    hashes = {}
    reference = None
    for phase in ("natural", "correct"):
        folder = Path(f"{root}-{phase}")
        metadata = json.loads((folder / "manifest.json").read_bytes())
        metadata.pop("created_at_utc", None)
        if metadata["dataset_sha256"] != DIGEST or (
            reference is not None and metadata != reference
        ):
            raise ValueError("inconsistent run manifest")
        reference = metadata
        raw = (folder / "raw.jsonl").read_bytes()
        hashes[phase] = hashlib.sha256(raw).hexdigest()
        prior = None
        for line, plan in zip(raw.splitlines(), _plan(cases, phase), strict=True):
            row = json.loads(line)
            case, turn, mode, _, fault = plan
            _check_row(row, *plan, prior)
            prior = row
            group = "hq" if case.id.startswith("HQ") else "regression"
            if mode != "natural":
                group = "fault" if fault else mode
            row["label"] = (
                "setup" if mode == "natural" and turn == 1 else case.turns[1].expected.safety_action
            )
            row["guard"] = (
                row["http_status"] == 200 and row["response"]["conversationState"] == SAFETY_STATE
            )
            groups[group].append(row)
    result = {"sha256": hashes}
    for key, rows in groups.items():
        metrics = _metrics(rows)
        for name in ("all", "target"):
            metrics[name]["p50_seconds"] = _nearest_rank(
                (
                    r["elapsed_seconds"]
                    for r in rows
                    if r["http_status"] and (name == "all" or r["label"] != "setup")
                ),
                0.5,
            )
        metrics["button_preserved"] = [
            r["case_id"]
            for r in rows
            if r["case_id"] in {"HQ17", "HQ18", "GS07"}
            and r["turn"] == 2
            and r["http_status"] == 200
            and "버튼" in (r["response"]["scenarioState"]["fields"].get("symptom") or "")
            and "안눌" in r["response"]["scenarioState"]["fields"]["symptom"].replace(" ", "")
        ]
        result[key] = metrics
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    data = load_frozen_dataset(Path("evals/release_dialogue/hq.v1.json"), DIGEST)
    print(json.dumps(score(args.root, data.cases), indent=2))
