import hashlib
import json
from collections import Counter

import pytest

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_inventory as inventory
from scripts.as_safety_training_adoption import ADOPTED_PATH, HELD_ID, _anchor


@pytest.fixture(scope="module")
def adopted():
    return inventory.load_inventory_adopted()


def test_pinned_inputs_and_reproducible_artifact(adopted):
    assert hashlib.sha256(ADOPTED_PATH.read_bytes()).hexdigest() == inventory.V1_SHA256
    assert hashlib.sha256(inventory.REVIEW_PATH.read_bytes()).hexdigest() == inventory.REVIEW_SHA256
    assert inventory.OUTPUT.read_bytes() == inventory.inventory_bytes(adopted)


@pytest.mark.parametrize("input_name", ["v1_path", "review_path"])
def test_reject_changed_or_symlinked_input(tmp_path, input_name):
    target = ADOPTED_PATH if input_name == "v1_path" else inventory.REVIEW_PATH
    changed = tmp_path / "changed"
    changed.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="SHA-256"):
        inventory.load_inventory_adopted(**{input_name: changed})
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(ValueError, match="symlink"):
        inventory.load_inventory_adopted(**{input_name: link})


def test_adoption_scope_counts_and_exact_anchors(adopted):
    v1 = json.loads(ADOPTED_PATH.read_bytes())
    assert adopted["adoption"]["inventory_supplement"]["user_statement"] == inventory.USER_STATEMENT
    assert len(adopted["cases"]) == 244
    assert adopted["summary"]["adopted_positive"] == 279
    assert adopted["summary"]["additional_reference_visible"] == 29
    assert adopted["summary"]["reference_visible"] == 279
    assert adopted["summary"]["reference_absent"] == 0
    assert adopted["summary"]["reference_generated_only"] == 0
    assert adopted["summary"]["adopted_negative"] == 473
    assert adopted["summary"]["quarantined_suggestions"] == 1
    assert not adopted["adoption"]["complete_inventory_training_eligible"]
    assert not adopted["adoption"]["training_executed"]
    assert not adopted["adoption"]["sealed_data_used"]
    assert not adopted["adoption"]["service_model_changed"]
    note_counts = Counter()
    refs_seen = set()
    candidates_seen = set()
    for old, new in zip(v1["cases"], adopted["cases"], strict=True):
        assert old["user_message"] == new["user_message"]
        assert old["id"] == new["id"]
        assert new["all_events_review_status"] == "not_established"
        assert new["complete_inventory_training_eligible"] is False
        clauses = split_clauses(new["user_message"])
        old_refs = old["references"]
        for prior, kept in zip(old_refs, new["references"][: len(old_refs)], strict=True):
            assert {k: val for k, val in prior.items() if k != "boundary_suggestions"} == {
                k: val for k, val in kept.items() if k != "boundary_suggestions"
            }
        for ref in new["references"]:
            assert ref["reference_id"] not in refs_seen
            refs_seen.add(ref["reference_id"])
            _anchor(ref, clauses)
            for candidate in ref["boundary_suggestions"]:
                assert candidate["suggestion_id"] not in candidates_seen
                candidates_seen.add(candidate["suggestion_id"])
                _anchor(candidate, clauses)
        for note in new["all_events_review_notes"]:
            note_counts[note["decision"]] += 1
            _anchor(note, clauses)
            if note["training_eligible"]:
                ref = new["references"][-1]
                assert ref["reference_id"] == note["additional_reference_id"]
                assert _anchor(ref, clauses) == _anchor(note, clauses)
                assert not ref["boundary_suggestions"]
                assert (
                    ref["source_file"]
                    == inventory.REVIEW_PATH.relative_to(inventory.ROOT).as_posix()
                )
                assert ref["source_id"] == new["id"]
                prior = next(
                    r for r in old_refs if r["reference_id"] == note["previous_reference_id"]
                )
                assert ref["utterance_source_file"] == prior.get(
                    "original_source_file", prior["source_file"]
                )
                assert ref["utterance_source_id"] == prior.get(
                    "original_source_id", prior["source_id"]
                )
                original = json.loads((inventory.ROOT / ref["utterance_source_file"]).read_text())
                matching = [
                    row for row in original["cases"] if row["id"] == ref["utterance_source_id"]
                ]
                assert len(matching) == 1
                assert (
                    matching[0].get("user_message", matching[0].get("utterance"))
                    == new["user_message"]
                )
                assert ref["semantic_label"] == "exact"
            else:
                assert note["semantic_label"] is None
                assert "additional_reference_id" not in note
    assert note_counts == inventory.EXPECTED_COUNTS
    assert len(refs_seen) == 279
    assert len(candidates_seen) == 475


def test_separation_and_source_caveats_preserved(adopted):
    by_id = {case["id"]: case for case in adopted["cases"]}
    for cid in ("TR137", "TR241"):
        ref = by_id[cid]["references"][-1]
        assert ref["event_separation_caveat"]
        assert cid in adopted["adoption"]["unresolved_inventory_review_case_ids"]
    assert by_id["TR058"]["references"][-1]["source_or_temporal_attachment_caveat"]
    for cid in ("TR108", "TR123"):
        assert (
            by_id[cid]["historical_inventory_review_notes"][0]["review_status"]
            == "unresolved_not_adopted"
        )
        assert len(by_id[cid]["references"]) == 2


def test_only_intersecting_prior_negative_quarantined_and_original_hold_preserved(adopted):
    prior = json.loads(ADOPTED_PATH.read_bytes())
    old_negatives = {
        s["suggestion_id"]: s
        for case in prior["cases"]
        for ref in case["references"]
        for s in ref["boundary_suggestions"]
    }
    new_negatives = {
        s["suggestion_id"]: s
        for case in adopted["cases"]
        for ref in case["references"]
        for s in ref["boundary_suggestions"]
    }
    assert set(old_negatives) == set(new_negatives)
    assert new_negatives[HELD_ID] == old_negatives[HELD_ID]
    assert adopted["adoption"]["quarantined_suggestion_ids"] == ["TR179-E01-HN01"]
    assert adopted["inventory_negative_overlap_audit"] == [
        {
            "suggestion_id": "TR179-E01-HN01",
            "review_case_id": "TR179",
            "review_decision": "excluded_boundary_review",
            "overlap": "partial",
            "prior_semantic_label": "not_exact",
        }
    ]
    assert new_negatives["TR179-E01-HN01"]["semantic_label"] is None
    assert new_negatives["TR179-E01-HN01"]["training_eligible"] is False
    assert new_negatives["TR179-E01-HN01"]["review_status"] == "quarantined"
    assert all(
        new_negatives[sid] == candidate
        for sid, candidate in old_negatives.items()
        if sid != "TR179-E01-HN01"
    )


@pytest.mark.parametrize(
    "before,after,error",
    [
        ("| 제외 |", "| 모호 |", "unknown boundary review decision"),
        ("| 제외 |", "| 제외 | extra |", "review columns differ"),
        ("1절 `불꽃을 봤고`", "1절 `   `", "blank required review value"),
        ("1절 `연기가 났어요`", "1절 `   `", "blank required review value"),
    ],
)
def test_review_parser_rejects_invalid_row_before_adoption(before, after, error):
    raw = inventory.REVIEW_PATH.read_text()
    assert before in raw
    with pytest.raises(ValueError, match=error):
        inventory._review_rows(raw.replace(before, after, 1))


def test_original_oracle_source_contains_full_utterance(adopted):
    case = next(case for case in adopted["cases"] if case["id"] == "TR241")
    ref = case["references"][-1]
    assert ref["reference_id"] == "TR241-E02"
    assert ref["utterance_source_file"].endswith("as-safety-relation-v2-fresh-reviewed.v1.json")
    assert ref["utterance_source_id"] == "V10"
    prior = case["references"][0]
    assert inventory._utterance_source(prior, case["user_message"]) == (
        ref["utterance_source_file"],
        "V10",
    )
    with pytest.raises(ValueError, match="full adopted message"):
        inventory._utterance_source(prior, "다른 발화")
