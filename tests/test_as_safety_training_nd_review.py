import hashlib

import pytest

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_nd_review as nd


@pytest.fixture(scope="module")
def result():
    return nd.load_nd_adopted()


def test_pinned_artifact_and_review_reproduce(result):
    assert hashlib.sha256(nd.REVIEW.read_bytes()).hexdigest() == nd.REVIEW_SHA256
    assert nd.OUTPUT.read_bytes() == nd.adoption_bytes(result)
    assert nd.PROPOSAL_REVIEW.read_bytes() == nd.review_text(result)


def test_approval_scope_and_candidate_coverage(result):
    assert result["adoption"]["user_statement"] == nd.USER_STATEMENT
    for key in (
        "semantic_independence_established",
        "complete_event_inventory_established",
        "unlisted_candidates_are_negative",
        "training_executed",
        "service_model_changed",
        "sealed_data_used",
    ):
        assert result["adoption"][key] is False
    assert result["summary"]["adopted_cases"] == 32
    assert result["summary"]["adopted_anchors"] == 27
    assert result["summary"]["adopted_no_event_cases"] == 6
    assert result["summary"]["visible_anchors"] == 26
    assert result["summary"]["generated_only_anchors"] == 0
    assert result["summary"]["absent_anchors"] == 1
    assert result["summary"]["adopted_negative"] == 0
    assert result["summary"]["unreviewed_distinct_candidate_proposals"] == 127
    missing = [
        r for c in result["cases"] for r in c["references"] if r["lattice_membership"] != "visible"
    ]
    assert len(missing) == 1
    assert missing[0]["reference_id"] == "ND17-E01"
    assert missing[0]["semantic_label"] == "exact"
    assert missing[0]["lattice_candidate_id"] is None
    assert missing[0]["training_eligible"] is False


def test_all_proposals_distinct_anchored_visible_and_unadopted(result):
    for case in result["cases"]:
        refs = case["references"]
        proposals = case["candidate_review_proposals"]
        clauses = split_clauses(case["user_message"])
        anchors = {nd._key(ref): ref["reference_id"] for ref in refs}
        coordinates = [nd._key(p) for p in proposals]
        assert len(coordinates) == len(set(coordinates))
        assert not set(coordinates).intersection(anchors)
        for p in proposals:
            assert p["semantic_label"] is None
            assert p["review_status"] == "unreviewed"
            assert p["training_eligible"] is False
            clause, start, end = nd._key(p)
            assert clauses[clause - 1][start:end] == p["quote"]
            assert hashlib.sha256(p["quote"].encode()).hexdigest() == p["quote_sha256"]
            assert p["overlapping_reference_ids"] == [
                rid for anchor, rid in anchors.items() if nd._overlap(nd._key(p), anchor)
            ]
            assert set(p["overlapping_other_event_ids"]) == (
                set(p["overlapping_reference_ids"]) - set(p["compared_reference_ids"])
            )
            assert 1 <= int(p["id"][1:]) <= case["lattice"]["visible_count"]
        controls = [
            p
            for p in proposals
            if set(p["selection_types"]) & {"context_control", "no_event_control"}
        ]
        assert len(controls) == 2
        assert all(not p["overlapping_reference_ids"] for p in controls)
        if not refs:
            assert all(p["selection_types"] == ["no_event_control"] for p in controls)
    assert all(
        result["summary"]["proposal_selection_type_counts"][kind] > 0
        for kind in (
            "same_end_extended",
            "same_end_truncated",
            "other_end_extended",
            "other_end_truncated",
            "context_control",
            "no_event_control",
        )
    )


def test_cross_event_overlap_held_for_review():
    # Candidate ending at E02 reaches E01; exact anchors must not be proposed.
    case = {
        "id": "NDX",
        "references": [
            {"reference_id": "E01", "clause_index": 1, "start": 0, "end": 2},
            {"reference_id": "E02", "clause_index": 1, "start": 3, "end": 5},
        ],
    }
    candidates = [
        {"id": "P001", "clause_index": 1, "start": 0, "end": 2},
        {"id": "P002", "clause_index": 1, "start": 3, "end": 5},
        {"id": "P003", "clause_index": 1, "start": 0, "end": 5},
    ]
    proposals = nd._proposals(case, candidates)
    assert len(proposals) == 1
    p = proposals[0]
    assert p["id"] == "P003"
    assert p["recommendation"] == "hold_review_other_event_overlap"
    assert p["overlaps_multiple_adopted_events"]
    assert p["semantic_label"] is None
    assert p["training_eligible"] is False


def test_reject_tampered_source_and_symlink(tmp_path):
    changed = tmp_path / "source.md"
    changed.write_bytes(nd.REVIEW.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash differs"):
        nd.load_nd_adopted(changed)
    link = tmp_path / "link.md"
    link.symlink_to(nd.REVIEW)
    with pytest.raises(ValueError, match="symlink"):
        nd.load_nd_adopted(link)


@pytest.mark.parametrize(
    "before,after",
    [
        ("(observed)", "(wrong)"),
        ("| ND02 |", "| ND01 |"),
        ("금속 프레임을 짚을 때마다 손끝에 찌릿한 느낌이 와요`", " `"),
    ],
)
def test_parser_rejects_invalid_review_rows(before, after):
    text = nd.REVIEW.read_text()
    assert before in text
    with pytest.raises((ValueError, RuntimeError)):
        nd._parse_cases(text.replace(before, after, 1))


def test_replay_does_not_invoke_runtime_kiwi(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("snapshot replay must not invoke runtime Kiwi or lattice generator")

    monkeypatch.setattr(nd, "Kiwi", unexpected)
    monkeypatch.setattr(nd, "build_event_lattice", unexpected)
    result = nd.load_nd_adopted()
    assert nd.OUTPUT.read_bytes() == nd.adoption_bytes(result)
    assert result["adoption"]["runtime_lattice_equivalence_established"] is False


def test_pair_families_and_snapshot_pin(result, tmp_path):
    from collections import Counter

    assert sorted(Counter(case["pair_family"] for case in result["cases"]).values()) == [
        1,
        1,
        *([2] * 15),
    ]
    assert result["cases"][26]["pair_family"] != result["cases"][27]["pair_family"]
    assert (
        hashlib.sha256(nd.LATTICE_SNAPSHOT.read_bytes()).hexdigest() == nd.LATTICE_SNAPSHOT_SHA256
    )
    tampered = tmp_path / "snapshot.json"
    tampered.write_bytes(nd.LATTICE_SNAPSHOT.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="snapshot hash differs"):
        nd._load_lattice_snapshot(tampered)
