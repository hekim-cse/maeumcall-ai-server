import hashlib
import json
import sys
from collections import Counter
from copy import deepcopy

import pytest

from scripts import as_safety_training_acq_adoption as acq


@pytest.fixture(scope="module")
def previous():
    return json.loads(acq.V1.read_bytes())


@pytest.fixture(scope="module")
def decisions():
    return acq._decision_rows(acq.DECISION_REVIEW.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def adopted():
    return acq.load_acq_adopted_v2()


def test_frozen_review_and_predecessor_reproduce_successor(adopted):
    assert hashlib.sha256(acq.V1.read_bytes()).hexdigest() == acq.V1_SHA256
    assert hashlib.sha256(acq.DECISION_REVIEW.read_bytes()).hexdigest() == acq.DECISION_SHA256
    assert acq.OUTPUT.read_bytes() == acq.adoption_bytes(adopted)


def test_all_95_decisions_adopted_without_geometry_or_anchor_changes(previous, decisions, adopted):
    assert adopted["summary"]["adopted_cases"] == 24
    assert adopted["summary"]["adopted_anchors"] == 20
    assert adopted["summary"]["visible_anchors"] == 16
    assert adopted["summary"]["absent_anchors"] == 4
    assert adopted["summary"]["absent_reference_ids"] == acq.ABSENT_IDS
    assert adopted["summary"]["adopted_negative"] == 59
    assert adopted["summary"]["held_candidates"] == 36
    assert adopted["summary"]["unreviewed_distinct_candidate_proposals"] == 0
    assert adopted["summary"]["adopted_no_event_cases"] == 6
    assert previous["summary"] == adopted["historical_v1_summary"]
    assert adopted["adoption"]["negative_review"]["user_statement"] == acq.USER_STATEMENT
    for key in (
        "semantic_independence_established",
        "complete_event_inventory_established",
        "training_authorized",
        "training_executed",
        "sealed_data_used",
        "service_model_changed",
        "unlisted_candidates_are_negative",
    ):
        assert adopted["adoption"][key] is False
    changed_fields = {
        "review_status",
        "semantic_label",
        "training_eligible",
        "decision_review_decision",
        "decision_review_reason",
    }
    seen = set()
    counts = Counter()
    held_overlap = set()
    for old, new in zip(previous["cases"], adopted["cases"], strict=True):
        assert {k: v for k, v in old.items() if k != "candidate_review_proposals"} == {
            k: v for k, v in new.items() if k != "candidate_review_proposals"
        }
        for prior, current in zip(
            old["candidate_review_proposals"], new["candidate_review_proposals"], strict=True
        ):
            assert {k: v for k, v in prior.items() if k not in changed_fields} == {
                k: v for k, v in current.items() if k not in changed_fields
            }
            pid = current["proposal_id"]
            assert pid not in seen
            seen.add(pid)
            row = decisions[pid]
            assert all(current[k] == row[k] for k in ("quote", "clause_index", "start", "end"))
            assert (
                current["decision_review_decision"]
                == row["decision"]
                == current["review_judgment_proposal"]
            )
            assert current["decision_review_reason"] == current["review_judgment_reason"]
            counts[current["review_status"]] += 1
            if row["decision"] == "hold":
                assert current["review_status"] == "held"
                assert current["semantic_label"] is None
                assert current["training_eligible"] is False
            else:
                assert current["review_status"] == "adopted"
                assert current["semantic_label"] == "not_exact"
                assert current["training_eligible"] is True
            if set(current["overlapping_reference_ids"]) & set(acq.ABSENT_IDS):
                held_overlap.add(pid)
                assert current["review_status"] == "held"
    assert seen == set(decisions)
    assert counts == {"adopted": 59, "held": 36}
    assert held_overlap == {
        "AT05-NP01",
        "AT10-NP01",
        "AT11-NP03",
        "AT11-NP05",
        "AV03-NP01",
        "AV03-NP02",
    }


@pytest.mark.parametrize("source_arg", ["v1_path", "decision_path"])
def test_changed_or_symlinked_input_rejected(tmp_path, source_arg):
    source = acq.V1 if source_arg == "v1_path" else acq.DECISION_REVIEW
    changed = tmp_path / "changed"
    changed.write_bytes(source.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash differs"):
        acq.load_acq_adopted_v2(**{source_arg: changed})
    link = tmp_path / "linked"
    link.symlink_to(source)
    with pytest.raises(ValueError, match="symlink"):
        acq.load_acq_adopted_v2(**{source_arg: link})


@pytest.mark.parametrize(
    "source,target,error",
    [
        ("| AT01-NP01 |", "| AT01-NP02 |", "geometry or verdict differs"),
        (
            "| 동일 끝 확장 | not_exact |",
            "| 동일 끝 확장 | unknown |",
            "geometry or verdict differs",
        ),
        (
            "1절 `쓰다가 손목이 닿는 금속 테두리에서 순간적으로 찌릿한 느낌이 났어요`",
            "1절 `  `",
            "geometry or verdict differs",
        ),
    ],
)
def test_parser_rejects_duplicate_blank_or_unknown(source, target, error):
    text = acq.DECISION_REVIEW.read_text(encoding="utf-8")
    assert source in text
    with pytest.raises(ValueError, match=error):
        acq._decision_rows(text.replace(source, target, 1))


@pytest.mark.parametrize(
    "field,value",
    [
        ("quote", "changed"),
        ("start", 999),
        ("decision", "hold"),
        ("kind", "unknown"),
        ("reason", "changed"),
    ],
)
def test_review_literal_disagreement_fails_closed(previous, decisions, field, value):
    changed = deepcopy(decisions)
    changed["AT01-NP01"][field] = value
    with pytest.raises(ValueError, match="reviewed decision literal differs"):
        acq._build(deepcopy(previous), changed)


def test_geometry_hold_cannot_be_promoted_even_if_review_mirrors_tampered_verdict(
    previous, decisions
):
    old = deepcopy(previous)
    changed = deepcopy(decisions)
    proposal = next(
        p
        for c in old["cases"]
        for p in c["candidate_review_proposals"]
        if p["proposal_id"] == "AT11-NP03"
    )
    proposal["review_judgment_proposal"] = "not_exact"
    changed["AT11-NP03"]["decision"] = "not_exact"
    with pytest.raises(ValueError, match="must remain held"):
        acq._build(old, changed)


def test_successor_check_rejects_symlink(tmp_path, monkeypatch):
    raw = acq.OUTPUT.read_bytes()
    target = tmp_path / "copy.json"
    target.write_bytes(raw)
    monkeypatch.setattr(sys, "argv", ["acq-adoption", "--check"])
    monkeypatch.setattr(acq, "OUTPUT", target)
    acq.main()
    link = tmp_path / "linked.json"
    link.symlink_to(target)
    monkeypatch.setattr(acq, "OUTPUT", link)
    with pytest.raises(ValueError, match="pilot successor ledger differs"):
        acq.main()


def test_decision_parser_rejects_unknown_extra_column():
    text = acq.DECISION_REVIEW.read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| AT01-NP01 |"))
    with pytest.raises(ValueError, match="pilot decision table row differs"):
        acq._decision_rows(text.replace(row, row + " unexpected |", 1))


def test_returned_review_metadata_cannot_modify_next_load():
    changed = acq.load_acq_adopted_v2()
    changed["adoption"]["negative_review"]["decision_counts"].pop("hold")
    changed["adoption"]["negative_review"]["absent_reference_ids_preserved"].clear()
    again = acq.load_acq_adopted_v2()
    assert again["adoption"]["negative_review"]["decision_counts"] == {"not_exact": 59, "hold": 36}
    assert again["adoption"]["negative_review"]["absent_reference_ids_preserved"] == [
        "AT05-E01",
        "AT10-E01",
        "AT11-E02",
        "AV03-E01",
    ]
    assert acq.OUTPUT.read_bytes() == acq.adoption_bytes(again)
