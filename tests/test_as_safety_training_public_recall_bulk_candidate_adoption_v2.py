import json
import re
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_artifact_io as io
from scripts import as_safety_training_public_recall_bulk_candidate_adoption_v2 as mod


def inputs():
    return (
        {k: json.loads(path.read_bytes()) for k, (path, _, _) in mod.PINS.items()},
        mod.REVIEW.read_text(encoding="utf-8"),
    )


def test_exact_replay_preserves_prior_and_all_89_decisions():
    data, review = inputs()
    ledger = mod.build(data, review)
    assert mod.artifact_bytes(ledger) == mod.OUTPUT.read_bytes()
    assert ledger["adoption"]["user_statement"] == "엉엉"
    assert ledger["proposals"][:76] == data["previous"]["proposals"]
    assert len(ledger["proposals"]) == 165
    assert ledger["summary"]["adopted_not_exact"] == 53
    assert ledger["summary"]["adopted_hold"] == 112
    assert ledger["summary"]["new_adopted_not_exact"] == 32
    assert ledger["summary"]["new_adopted_hold"] == 57
    assert ledger["summary"]["existing_gold_reference_count_unchanged"] == 222
    assert ledger["summary"]["new_positive_references"] == 0
    assert ledger["summary"]["by_intent"] == {
        "train": {"not_exact": 40, "hold": 69},
        "validation": {"not_exact": 13, "hold": 43},
    }
    cases = {c["id"]: c for c in data["source"]["cases"]}
    for old, new in zip(data["draft"]["proposals"], ledger["proposals"][76:], strict=True):
        changed = {
            "semantic_label",
            "review_status",
            "candidate_selection_eligible",
            "adopted_decision",
        }
        assert {k: v for k, v in new.items() if k not in changed} == {
            k: v for k, v in old.items() if k not in changed
        }
        decision = new["adopted_decision"]
        assert decision == old["suggested_review_decision"]
        assert new["semantic_label"] == ("not_exact" if decision == "not_exact" else None)
        assert new["candidate_selection_eligible"] is (decision == "not_exact")
        assert new["training_eligible"] is False
        assert cases[new["case_id"]]["independent_split_status"] == "provisional_assignment_only"
    for k in (
        "training_authorized",
        "training_executed",
        "model_invoked",
        "sealed_data_used",
        "source_independence_established",
    ):
        assert ledger[k] is False


@pytest.mark.parametrize("kind", ["source", "audit", "previous", "draft", "review"])
def test_tampered_input_fails_closed(kind):
    data, review = inputs()
    if kind == "review":
        review = review.replace("**not_exact**", "**hold**", 1)
    else:
        data[kind]["unreviewed_field"] = True
    with pytest.raises(ValueError, match="differs"):
        mod.build(data, review)


@pytest.mark.parametrize("kind", ["enum", "extra", "blank"])
def test_parser_rejects_malformed_row(kind):
    _, review = inputs()
    row = next(line for line in review.splitlines() if line.startswith("| `"))
    if kind == "enum":
        replacement = row.replace("**not_exact**", "**exact**")
    elif kind == "extra":
        replacement = row + " extra |"
    else:
        replacement = re.sub(r"`[^`]+` (?=\(절)", "` ` ", row)
    with pytest.raises(ValueError, match="review"):
        mod._review_rows(review.replace(row, replacement, 1))


def test_result_mutation_does_not_alter_inputs():
    data, review = inputs()
    before = deepcopy(data)
    ledger = mod.build(data, review)
    ledger["proposals"][0]["quote"] = "bad"
    ledger["proposals"][76]["quote"] = "bad"
    assert data == before
    assert mod.artifact_bytes(mod.build(data, review)) == mod.OUTPUT.read_bytes()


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
