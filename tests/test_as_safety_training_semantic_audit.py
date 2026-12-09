from types import SimpleNamespace

import kiwipiepy
import pytest

from scripts.as_safety_training_semantic_audit import (
    ADOPTED,
    OUTPUT,
    SPLIT,
    _load,
    audit,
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


def test_frozen_audit_reproduces_result():
    import json

    actual = audit(_load(ADOPTED), _load(SPLIT), kiwipiepy.Kiwi(num_workers=1))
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
