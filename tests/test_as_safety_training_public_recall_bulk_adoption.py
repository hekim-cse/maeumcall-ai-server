import json
from copy import deepcopy

import pytest

from scripts import as_safety_training_public_recall_bulk_adoption as bulk


def _inputs():
    drafts = {name: json.loads((bulk.DRAFTS / name).read_bytes()) for name in bulk.INPUT_HASHES}
    reviews = {name: (bulk.DOCS / name).read_text(encoding="utf-8") for name in bulk.REVIEW_HASHES}
    return drafts, reviews


def test_historical_adoption_bytes_and_no_training_release():
    ledger = bulk.load_adopted()
    assert bulk.artifact_bytes(ledger) == bulk.OUTPUT.read_bytes()
    assert ledger["adoption"]["user_statement"] == "웅웅 전부 채택!!"
    assert ledger["summary"]["roots"] == 153
    assert ledger["summary"]["cases"] == 306
    assert ledger["summary"]["references"] == 222
    assert ledger["summary"]["none"] == 84
    assert ledger["summary"]["approved_negative_count"] == 0
    assert ledger["training_authorized"] is False
    assert ledger["source_independence_established"] is False
    assert ledger["model_invoked"] is False
    assert ledger["sealed_data_used"] is False
    assert len(ledger["held_source_group_ids"]) == 44
    assert len(ledger["supplement_pre_authoring_holds"]) == 7
    assert set(ledger["adopted_root_hold_ids"]) == bulk.HELD_ROOT_IDS
    assert len([c for c in ledger["cases"] if c["independent_split_status"] == "held"]) == 16
    for c in ledger["cases"]:
        assert c["training_eligible"] is False
        assert c["training_authorized"] is False
        assert not c["negative_candidates"]
        assert bool(c["references"]) is not c["proposed_none"]
        assert c["review_status"] == "adopted"
        for ref in c["references"]:
            clause = bulk.split_clauses(c["user_message"])[ref["clause_index"] - 1]
            assert clause[ref["start"] : ref["end"]] == ref["quote"]
            assert c["user_message"].count(ref["quote"]) == 1


def test_held_root_descendants_and_stress_groups():
    data = bulk.load_adopted()
    roots = {r["root_id"]: r for r in data["roots"]}
    assert {
        r["root_id"] for r in data["roots"] if r["independent_split_status"] == "held"
    } == bulk.HELD_ROOT_IDS
    assert all(
        c["independent_split_status"] == roots[c["root_id"]]["independent_split_status"]
        for c in data["cases"]
    )
    assert len(data["stress_group_members"]) == 134
    grouped = [r for group in data["stress_group_members"] for r in group]
    assert len(grouped) == len(set(grouped)) == 145
    assert set(grouped) == roots.keys() - bulk.HELD_ROOT_IDS
    assert all(
        len({roots[r]["assigned_intent"] for r in group}) == 1
        for group in data["stress_group_members"]
    )


@pytest.mark.parametrize("kind", ["source", "quote", "hold", "none", "partition", "supplement"])
def test_structural_mismatch_rejected(kind):
    drafts, reviews = _inputs()
    if kind == "source":
        drafts["bulk-authoring-roots.v1.json"]["roots"][0]["source_record_sha256"] = "0" * 64
    elif kind == "quote":
        drafts["train-a-utterances.v1.json"]["cases"][0]["proposed_events"][0]["quote"] = (
            "다른 구절"
        )
    elif kind == "hold":
        del drafts["utterance-semantic-review.v1.json"]["additional_draft_root_holds"]["BRT005"]
    elif kind == "none":
        drafts["train-a-utterances.v1.json"]["cases"][0]["proposed_none"] = True
    elif kind == "partition":
        drafts["bulk-authoring-roots.v1.json"]["roots"][0]["assigned_intent"] = "validation"
    else:
        drafts["liquid-supplement-roots.v1.json"]["roots"][0]["paraphrased_public_fact"] = (
            "다른 사실"
        )
    with pytest.raises(ValueError):
        bulk._build(drafts, reviews)


def test_pinned_draft_mutation_rejected(tmp_path, monkeypatch):
    name = "train-a-utterances.v1.json"
    data = (bulk.DRAFTS / name).read_bytes()
    for f in bulk.INPUT_HASHES:
        (tmp_path / f).write_bytes((bulk.DRAFTS / f).read_bytes())
    (tmp_path / name).write_bytes(data + b"\n")
    monkeypatch.setattr(bulk, "DRAFTS", tmp_path)
    with pytest.raises(ValueError, match="input hash differs"):
        bulk.load_adopted()


def test_build_does_not_alias_inputs():
    drafts, reviews = _inputs()
    before = deepcopy(drafts)
    result = bulk._build(drafts, reviews)
    result["cases"][0]["proposed_events"][0]["quote"] = "다른 구절"
    result["roots"][0]["source_notice_numbers"].append("00-000")
    result["stress_group_members"][0].append("bad")
    assert drafts == before
    assert bulk.artifact_bytes(bulk._build(drafts, reviews)) == bulk.OUTPUT.read_bytes()
