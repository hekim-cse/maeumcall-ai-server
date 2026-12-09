from types import SimpleNamespace

import pytest

from scripts import as_safety_training_semantic_audit as semantic
from scripts.as_safety_training_semantic_audit import (
    ADOPTED,
    OUTPUT,
    SPLIT,
    _load,
    audit,
    compare_runtime,
    load_templates,
    template,
)


def _token(form, tag):
    return SimpleNamespace(form=form, tag=tag)


def test_mask_names_but_keep_hazard_and_control_structure():
    tokens = [
        _token("무선", "NNG"),
        _token("충전기", "NNG"),
        _token("에서", "JKB"),
        _token("불꽃", "NNG"),
        _token("이", "JKS"),
        _token("튀", "VV"),
        _token("지", "EC"),
        _token("않", "VX"),
        _token("았", "EP"),
        _token("어요", "EF"),
    ]
    assert template(tokens) == ("<N>", "에서", "불꽃", "이", "튀", "지", "않", "<EP>", "<EF>")


def test_frozen_audit_reproduces_result_without_runtime_tokenizer(monkeypatch):
    import json

    def broken_tokenizer(*args, **kwargs):
        pytest.fail("replay must not instantiate runtime Kiwi")

    monkeypatch.setattr(semantic.kiwipiepy, "Kiwi", broken_tokenizer)
    adopted = _load(ADOPTED)
    actual = audit(adopted, _load(SPLIT), load_templates(adopted))
    expected = json.loads(OUTPUT.read_text())
    assert json.loads(json.dumps(actual)) == expected
    assert actual["cross_partition_comparisons"] == 9555
    assert actual["cross_partition_exact_text_pairs"] == 0
    assert actual["cross_partition_exact_template_pairs"] == 0
    assert len(actual["flagged_template_pairs"]) == 13
    assert sorted(map(len, actual["proposed_conservative_allocation_groups"].values())) == [
        8,
        22,
        62,
        152,
    ]
    assert actual["proposed_reallocation"]["validation_group_ids"] == ["TR183"]
    assert actual["proposed_reallocation"]["cross_partition_comparisons"] == 11284
    assert len(actual["proposed_reallocation"]["flagged_template_pairs"]) == 7
    assert actual["semantic_independence_established"] is False


def test_overlapping_partition_rejected():
    adopted, split = _load(ADOPTED), _load(SPLIT)
    split["train"]["case_ids"].append(split["validation"]["case_ids"][0])
    with pytest.raises(ValueError, match="coverage"):
        audit(adopted, split, None)


@pytest.mark.parametrize("partition", ["train", "validation"])
def test_duplicate_partition_rejected(partition):
    adopted, split = _load(ADOPTED), _load(SPLIT)
    split[partition]["case_ids"].append(split[partition]["case_ids"][0])
    with pytest.raises(ValueError, match="duplicate"):
        audit(adopted, split, None)


def test_snapshot_rejects_changed_source_message():
    adopted = _load(ADOPTED)
    adopted["cases"][0]["user_message"] += "!"
    with pytest.raises(ValueError, match="row differs"):
        load_templates(adopted)


def test_runtime_drift_is_diagnostic_only():
    adopted = _load(ADOPTED)
    frozen = load_templates(adopted)
    before = semantic.SNAPSHOT.read_bytes()
    kiwi = SimpleNamespace(tokenize=lambda _: [_token("다름", "VV")])
    report = compare_runtime(adopted, frozen, kiwi)
    assert report["examined"] == report["differing_template_count"] == 244
    assert report["snapshot_modified"] is False
    assert semantic.SNAPSHOT.read_bytes() == before
