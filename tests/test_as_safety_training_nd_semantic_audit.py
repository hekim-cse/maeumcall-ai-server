import json

import pytest

from scripts import as_safety_training_nd_semantic_audit as nd


def test_nd_audit_replays_frozen_capture():
    actual = json.loads(json.dumps(nd.audit()))
    assert actual == json.loads(nd.OUTPUT.read_text())
    assert actual["nd_to_tr"]["comparisons"] == 7808
    assert actual["nd_within"]["comparisons"] == 496
    assert all(not actual[key]["lexical_flags"] for key in ("nd_to_tr", "nd_within"))
    assert all(not actual[key]["template_flags"] for key in ("nd_to_tr", "nd_within"))
    assert sorted(map(len, actual["allocation_groups"].values())) == [1, 2, 2, 2, 8, 261]
    assert actual["semantic_independence_established"] is False


def test_nd_review_duplicate_rejected():
    raw = nd.pinned(nd.REVIEW)
    row = next(line for line in raw.splitlines() if line.startswith(b"| ND01 |"))
    with pytest.raises(ValueError, match="duplicate"):
        nd.nd_messages(raw + b"\n" + row)


def test_nd_snapshot_changed_source_rejected():
    messages = nd.nd_messages(nd.pinned(nd.REVIEW))
    messages["ND03"] += "!"
    with pytest.raises(ValueError, match="snapshot row"):
        nd.nd_templates(messages, nd.pinned(nd.SNAPSHOT))


def test_pinned_symlink_rejected_before_read(tmp_path):
    link = tmp_path / "input.json"
    link.symlink_to(tmp_path / "nonexistent.json")
    with pytest.raises(ValueError, match="symlink"):
        nd.pinned(link)


def test_check_output_symlink_rejected_before_read(tmp_path, monkeypatch):
    link = tmp_path / "result.json"
    link.symlink_to(tmp_path / "nonexistent.json")
    monkeypatch.setattr(nd, "OUTPUT", link)
    monkeypatch.setattr("sys.argv", ["semantic_audit", "--check"])
    with pytest.raises(ValueError, match="symlink"):
        nd.main()
