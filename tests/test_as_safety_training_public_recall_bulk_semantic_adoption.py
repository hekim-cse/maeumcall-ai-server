import json
import re
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_artifact_io as io
from scripts import as_safety_training_public_recall_bulk_semantic_adoption as mod


def inputs():
    return (
        {k: json.loads(path.read_bytes()) for k, (path, _, _) in mod.PINS.items()},
        mod.REVIEW.read_text(encoding="utf-8"),
    )


def test_exact_replay_preserves_strict_hold_and_semantic_overlay():
    data, text = inputs()
    ledger = mod.build(data, text)
    assert mod.artifact_bytes(ledger) == mod.OUTPUT.read_bytes()
    assert ledger["adoption"]["user_statement"] == "웅ㅇ웅 ㄱㄱ"
    assert ledger["summary"]["semantic_sufficient_alternatives"] == 14
    assert ledger["summary"]["insufficient_for_full_anchor"] == 7
    assert ledger["summary"]["remain_uncertain"] == 3
    assert ledger["summary"]["strict_holds_total_unchanged"] == 112
    assert ledger["summary"]["strict_not_exact_total_unchanged"] == 53
    assert ledger["summary"]["existing_gold_references_unchanged"] == 222
    assert ledger["summary"]["untouched_strict_hold_candidates"] == 88
    assert ledger["summary"]["new_strict_positive_labels"] == 0
    assert ledger["summary"]["new_strict_negative_labels"] == 0
    assert ledger["summary"]["by_intent"] == {
        "train": {
            "semantic_sufficient_alternative": 8,
            "insufficient_for_full_anchor": 4,
            "remain_uncertain": 2,
        },
        "validation": {
            "semantic_sufficient_alternative": 6,
            "insufficient_for_full_anchor": 3,
            "remain_uncertain": 1,
        },
    }
    cumulative = {p["candidate_id"]: p for p in data["adopted_cumulative_v2"]["proposals"]}
    cases = {c["id"]: c for c in data["source"]["cases"]}
    assert len({r["root_id"] for r in ledger["rows"]}) == 24
    for original, row in zip(data["draft"]["rows"], ledger["rows"], strict=True):
        decision = row["adopted_semantic_decision"]
        assert decision == original["proposed_semantic_decision"]
        assert row["semantic_label"] == decision
        assert row["prior_strict_boundary_status"] == "hold"
        assert cumulative[row["candidate_id"]]["adopted_decision"] == "hold"
        assert cumulative[row["candidate_id"]]["semantic_label"] is None
        assert row["message_sha256"] == cases[row["case_id"]]["message_sha256"]
        assert row["strict_coordinate_label_changed"] is False
        assert row["training_eligible"] is False
        assert cases[row["case_id"]]["independent_split_status"] == "provisional_assignment_only"
        excluded = {
            "semantic_label",
            "review_status",
            "adopted_semantic_decision",
            "message_sha256",
        }
        assert {k: v for k, v in row.items() if k not in excluded} == {
            k: v for k, v in original.items() if k not in excluded
        }
        if row["reference_id"] is None:
            assert row["review_id"] == "SA24" and decision == "remain_uncertain"
    for k in (
        "strict_labels_changed",
        "source_independence_established",
        "training_authorized",
        "training_executed",
        "model_invoked",
        "sealed_data_used",
    ):
        assert ledger[k] is False


@pytest.mark.parametrize("kind", [*mod.PINS, "review"])
def test_pin_mutation_fails_closed(kind):
    data, text = inputs()
    if kind == "review":
        text = text.replace("**semantic_sufficient_alternative**", "**remain_uncertain**", 1)
    else:
        data[kind]["tampered"] = True
    with pytest.raises(ValueError, match="differs"):
        mod.build(data, text)


@pytest.mark.parametrize("kind", ["enum", "extra", "blank"])
def test_review_parser_malformed_rows(kind):
    _, text = inputs()
    row = next(line for line in text.splitlines() if line.startswith("| SA01 /"))
    if kind == "enum":
        replacement = row.replace("**semantic_sufficient_alternative**", "**not_exact**")
    elif kind == "extra":
        replacement = row + " extra |"
    else:
        replacement = re.sub(r"`[^`]+` (?=\(절)", "` ` ", row)
    with pytest.raises(ValueError, match="semantic review"):
        mod._review_rows(text.replace(row, replacement, 1))


def test_output_is_detached_from_input():
    data, text = inputs()
    before = deepcopy(data)
    ledger = mod.build(data, text)
    ledger["rows"][0]["coordinate"]["start"] = -1
    ledger["definition"]["prior_hold_preserved"] = False
    assert data == before
    assert mod.artifact_bytes(mod.build(data, text)) == mod.OUTPUT.read_bytes()


def test_cli_failure_and_retry(tmp_path, monkeypatch):
    path = tmp_path / "ledger.json"
    monkeypatch.setattr(sys, "argv", ["adopt", "--output", str(path)])
    original = io.os.link

    def fail(*args, **kwargs):
        raise OSError("publication failure")

    monkeypatch.setattr(io.os, "link", fail)
    with pytest.raises(OSError, match="publication failure"):
        mod.main()
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(io.os, "link", original)
    mod.main()
    assert path.read_bytes() == mod.OUTPUT.read_bytes()
    with pytest.raises(FileExistsError):
        mod.main()
    assert path.read_bytes() == mod.OUTPUT.read_bytes()
