import hashlib
import json
from collections import Counter
from copy import deepcopy

import pytest

from scripts import as_safety_training_nd_adoption as nd


@pytest.fixture(scope="module")
def previous():
    return json.loads(nd.V1.read_bytes())


@pytest.fixture(scope="module")
def decisions():
    return nd._decision_rows(nd.DECISION_REVIEW.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def adopted():
    return nd.load_nd_adopted_v2()


def test_frozen_sources_and_successor_bytes(adopted):
    assert hashlib.sha256(nd.V1.read_bytes()).hexdigest() == nd.V1_SHA256
    assert hashlib.sha256(nd.DECISION_REVIEW.read_bytes()).hexdigest() == nd.DECISION_SHA256
    assert nd.OUTPUT.read_bytes() == nd.adoption_bytes(adopted)


def test_only_explicit_candidate_labels_changed(previous, decisions, adopted):
    assert adopted["summary"]["adopted_anchors"] == 27
    assert adopted["summary"]["visible_anchors"] == 26
    assert adopted["summary"]["absent_anchors"] == 1
    assert adopted["summary"]["adopted_negative"] == 98
    assert adopted["summary"]["held_candidates"] == 29
    assert adopted["summary"]["unreviewed_distinct_candidate_proposals"] == 0
    assert adopted["summary"]["adopted_no_event_cases"] == 6
    assert adopted["adoption"]["negative_review"]["user_statement"] == nd.USER_STATEMENT
    assert adopted["historical_v1_summary"] == previous["summary"]
    for false_key in (
        "semantic_independence_established",
        "complete_event_inventory_established",
        "unlisted_candidates_are_negative",
        "training_executed",
        "service_model_changed",
        "sealed_data_used",
    ):
        assert adopted["adoption"][false_key] is False
    fields = {
        "review_status",
        "semantic_label",
        "training_eligible",
        "decision_review_decision",
        "decision_review_reason",
    }
    seen = set()
    counts = Counter()
    for old, new in zip(previous["cases"], adopted["cases"], strict=True):
        assert {key: val for key, val in old.items() if key != "candidate_review_proposals"} == {
            key: val for key, val in new.items() if key != "candidate_review_proposals"
        }
        for p, q in zip(
            old["candidate_review_proposals"], new["candidate_review_proposals"], strict=True
        ):
            assert {key: val for key, val in p.items() if key not in fields} == {
                key: val for key, val in q.items() if key not in fields
            }
            pid = q["proposal_id"]
            decision = decisions[pid]
            assert pid not in seen
            assert q["quote"] == decision["quote"]
            assert q["clause_index"] == decision["clause_index"]
            assert q["decision_review_decision"] == decision["decision"]
            assert q["decision_review_reason"] == decision["reason"]
            counts[q["review_status"]] += 1
            if decision["decision"] == "hold":
                assert q["review_status"] == "held"
                assert q["semantic_label"] is None
                assert q["training_eligible"] is False
            else:
                assert q["review_status"] == "adopted"
                assert q["semantic_label"] == "not_exact"
                assert q["training_eligible"] is True
            seen.add(pid)
    assert seen == set(decisions)
    assert counts == {"adopted": 98, "held": 29}


def test_nd17_existing_anchor_preserved_and_alternative_held(previous, adopted):
    case = next(c for c in adopted["cases"] if c["id"] == "ND17")
    prior = next(c for c in previous["cases"] if c["id"] == "ND17")
    assert case["references"] == prior["references"]
    ref = case["references"][0]
    assert ref["reference_id"] == nd.ABSENT_ID
    assert ref["semantic_label"] == "exact"
    assert ref["lattice_membership"] == "absent"
    assert ref["training_eligible"] is False
    alternate = next(
        p for p in case["candidate_review_proposals"] if p["proposal_id"] == nd.HELD_ALTERNATIVE_ID
    )
    assert alternate["review_status"] == "held"
    assert alternate["semantic_label"] is None
    assert alternate["training_eligible"] is False


@pytest.mark.parametrize("source_arg", ["v1_path", "decision_path"])
def test_pinned_source_rejects_any_change_or_symlink(tmp_path, source_arg):
    source = nd.V1 if source_arg == "v1_path" else nd.DECISION_REVIEW
    changed = tmp_path / "changed"
    changed.write_bytes(source.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash differs"):
        nd.load_nd_adopted_v2(**{source_arg: changed})
    link = tmp_path / "linked"
    link.symlink_to(source)
    with pytest.raises(ValueError, match="symlink"):
        nd.load_nd_adopted_v2(**{source_arg: link})


@pytest.mark.parametrize(
    "old,new,error",
    [
        ("| ND01-NP02 |", "| ND02-NP01 |", "anchor or ID differs"),
        (
            "1절 `프레임을 짚을 때마다 손끝에 찌릿한 느낌이 와요`",
            "1절 `   `",
            "anchor or ID differs",
        ),
        (
            "| 수식어나 귀속 표현 일부를 빼도 핵심 의미를 보존하는 대체 경계 가능성 |",
            "| 추가 열 | 수식어나 귀속 표현 일부를 빼도 핵심 의미를 보존하는 대체 경계 가능성 |",
            "columns differ",
        ),
    ],
)
def test_parser_rejects_invalid_rows(old, new, error):
    text = nd.DECISION_REVIEW.read_text(encoding="utf-8")
    assert old in text
    with pytest.raises(ValueError, match=error):
        nd._decision_rows(text.replace(old, new, 1))


def test_adoption_rejects_changed_candidate_literal(previous, decisions):
    bad = deepcopy(decisions)
    bad["ND01-NP01"]["quote"] += "!"
    with pytest.raises(ValueError, match="literal candidate"):
        nd._build(deepcopy(previous), bad)


def test_adoption_rejects_nd17_alternative_auto_negative(previous, decisions):
    bad = deepcopy(decisions)
    bad[nd.HELD_ALTERNATIVE_ID]["decision"] = "not_exact"
    with pytest.raises(ValueError, match="must remain held"):
        nd._build(deepcopy(previous), bad)


def test_adoption_rejects_preapproved_or_duplicate_proposal(previous, decisions):
    bad = deepcopy(previous)
    bad["cases"][0]["candidate_review_proposals"][0]["review_status"] = "adopted"
    with pytest.raises(ValueError, match="prior proposal contract"):
        nd._build(bad, decisions)
    bad = deepcopy(previous)
    bad["cases"][0]["candidate_review_proposals"].append(
        deepcopy(bad["cases"][0]["candidate_review_proposals"][0])
    )
    with pytest.raises(ValueError, match="prior proposal contract"):
        nd._build(bad, decisions)
