"""Offline projection of previously recorded grouped choices through recorded clause gates."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_grouped_event_selection import validate_grouped_events
from experiments.as_safety_hazard_presence_gate import lexical_gate, validate_gate
from experiments.as_safety_inventory_selection import build_event_lattice
from scripts import run_as_safety_inventory_selection as prior

RESULTS = prior.ROOT / "evals/structured_nlu/results"
GROUP_RESULT = RESULTS / "as-safety-grouped-event-selection-development.v1.json"
GATE_RESULT = RESULTS / "as-safety-hazard-presence-es-development.v1.json"


def _rows(path):
    result = json.loads(path.read_bytes())
    rows = result["rows"]
    if [r["id"] for r in rows] != list(prior.CASE_IDS) or any(
        not r["contract_valid"] for r in rows
    ):
        raise ValueError("incomplete or invalid source result")
    return {r["id"]: r for r in rows}


def _raw(directory, case_id, expected):
    path = directory / f"{case_id}.json"
    if prior.sha(path) != expected:
        raise ValueError(f"raw evidence mismatch: {case_id}")
    data = json.loads(path.read_bytes())
    if data["finish_reason"] != "stop" or data["transport_error"] is not None:
        raise ValueError("invalid raw evidence")
    return data["raw"]


def evaluate(group_directory, gate_directory):
    group_rows = _rows(GROUP_RESULT)
    gate_rows = _rows(GATE_RESULT)
    kiwi = Kiwi()
    rows = []
    for case in prior.fixture():
        case_id = case["id"]
        message = case["user_message"]
        lattice = build_event_lattice(message, kiwi)
        old = validate_grouped_events(
            _raw(group_directory, case_id, group_rows[case_id]["raw_sha256"]), message, lattice
        )["events"]
        labels = validate_gate(
            _raw(gate_directory, case_id, gate_rows[case_id]["raw_sha256"]), message
        )
        lexical = lexical_gate(message)
        lexical_ids = {int(key[1:]) for key, value in lexical.items() if value == "hazard_mention"}
        union_ids = lexical_ids | {
            int(key[1:]) for key, value in labels.items() if value != "ordinary"
        }
        gold = set(prior.gold_items(case, "events"))
        gold_spans = {span for span, _ in gold}
        result = {"id": case_id, "gold": len(gold)}
        for mode, keep in (
            ("all", None),
            ("lexical_projection", lexical_ids),
            ("union_projection", union_ids),
        ):
            selected = [
                (prior.span_key(event["event_span"]), event["occurrence"])
                for event in old
                if keep is None or event["event_span"]["clause_index"] in keep
            ]
            result[mode] = {
                "selected": len(selected),
                "span_correct": sum(span in gold_spans for span, _ in selected),
                "span_occurrence_correct": sum(item in gold for item in selected),
                "wrong_span_selections": sum(span not in gold_spans for span, _ in selected),
            }
        if (
            result["all"]["selected"] != group_rows[case_id]["selected"]
            or result["all"]["span_correct"] != group_rows[case_id]["span_correct"]
        ):
            raise ValueError("prior grouped score differs")
        rows.append(result)
    summary = {
        mode: {key: sum(row[mode][key] for row in rows) for key in rows[0][mode]}
        for mode in ("all", "lexical_projection", "union_projection")
    }
    return {
        "scope": "offline_projection_of_two_recorded_ES_predictions_not_new_selection",
        "group_result_sha256": prior.sha(GROUP_RESULT),
        "gate_result_sha256": prior.sha(GATE_RESULT),
        "summary": summary,
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--group-directory", type=Path, required=True)
    parser.add_argument("--gate-directory", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            evaluate(args.group_directory, args.gate_directory), ensure_ascii=False, indent=2
        )
    )
