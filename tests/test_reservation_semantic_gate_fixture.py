"""Frozen SG20 review provenance, candidate label coverage and balanced schedule."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.runner import scheduled_requests
from experiments.release_schema_constraint.schema import build_schema

ROOT = Path(__file__).resolve().parents[1]


def test_frozen_sg_fixture_covers_all_candidate_spans_with_reviewed_labels():
    review_file = ROOT / "evals/release_dialogue/reservation_semantic_gate_reviewed.v1.json"
    seed_file = ROOT / "evals/release_dialogue/reservation_semantic_gate_seed.v1.json"
    protocol_file = (
        ROOT / "experiments/release_schema_constraint/protocol_reservation_semantic_gates_v1.json"
    )
    review = json.loads(review_file.read_bytes())
    seed = json.loads(seed_file.read_bytes())
    protocol = json.loads(protocol_file.read_bytes())
    assert (
        hashlib.sha256(review_file.read_bytes()).hexdigest()
        == protocol["reviewed_dataset_sha256"]
        == seed["dataset_sha256"]
    )
    assert hashlib.sha256(seed_file.read_bytes()).hexdigest() == protocol["source_journal_sha256"]
    assert (
        hashlib.sha256((ROOT / review["source_review_path"]).read_bytes()).hexdigest()
        == review["source_review_sha256"]
    )
    assert review["approval"]["status"] == "user_adopted_all_20"
    assert all(case["approval_status"] == "user_adopted" for case in review["cases"])
    assert (
        [case["id"] for case in review["cases"]]
        == [row["case_id"] for row in seed["requests"]]
        == [f"SG{i:02d}" for i in range(1, 21)]
    )
    counts = Counter()
    for case, record in zip(review["cases"], seed["requests"], strict=True):
        req = record["request"]
        provenance = record["seed"]
        assert req["userMessage"] == case["user_message"]
        assert provenance["request"]["userMessage"] == case["seed_utterance"]
        assert provenance["response"]["scenarioState"] == req["scenarioState"]
        assert (
            provenance["response"]["conversationState"]
            == req["conversationState"]
            == case["prior"]["conversation_state"]
        )
        assert all(
            req["scenarioState"][field] == value for field, value in case["prior"]["fields"].items()
        )
        assert provenance["completion_calls"] == 1 and provenance["availability_lookup_calls"] == 0
        plan = build_candidate_id_plan(
            build_schema(
                case["scenario"] + "_extraction",
                req["conversationState"],
                req["scenarioState"],
                conditioned=True,
            ),
            req["userMessage"],
            req["scenarioState"],
        )
        labeled = {}
        for field, spec in case["expected"]["typed_fields"].items():
            counts[spec["operation"]] += 1
            if spec["operation"] in {"N", "C"}:
                source = spec["source"]
                key = (field, source["start"], source["end"], source["text"])
                assert key not in labeled
                labeled[key] = "A"
        for item in case["distractors"]:
            source = item["source"]
            key = (item["field"], source["start"], source["end"], source["text"])
            assert key not in labeled
            labeled[key] = item["gate_decision"]
        observed = {}
        for c in plan.candidates:
            key = (c.field, c.start, c.end, c.surface)
            assert key not in observed and key in labeled
            assert req["userMessage"][c.start : c.end] == c.surface
            label = labeled[key]
            observed[key] = label
            counts[label] += 1
            if c.selection_id is not None:
                counts[f"selectable_{label}"] += 1
            else:
                assert label != "A"
        assert set(observed) == set(labeled)
    assert counts == {
        "N": 10,
        "C": 6,
        "K": 39,
        "A": 16,
        "R": 19,
        "H": 6,
        "selectable_A": 16,
        "selectable_R": 17,
        "selectable_H": 6,
    }


def test_counterbalanced_schedule_covers_every_arm_at_every_position():
    arms = [
        "hangul_candidate_ids",
        "hangul_candidate_ids_scope",
        "hangul_candidate_ids_field",
        "hangul_candidate_ids_combined",
    ]
    cases = list(range(20))
    schedule = scheduled_requests(arms, cases, counterbalanced=True)
    assert len(schedule) == len(set(schedule)) == 80
    for index, case in enumerate(cases):
        # All four arms for a case run together. Global position counts alone
        # would also accept different case orderings or a nonrotating block.
        assert schedule[index * len(arms) : (index + 1) * len(arms)] == [
            (arms[(position + index) % len(arms)], case) for position in range(len(arms))
        ]
    assert Counter((index % 4, arm) for index, (arm, _) in enumerate(schedule)) == {
        (position, arm): 5 for position in range(4) for arm in arms
    }
    assert scheduled_requests(arms, cases) == [(arm, case) for arm in arms for case in cases]
