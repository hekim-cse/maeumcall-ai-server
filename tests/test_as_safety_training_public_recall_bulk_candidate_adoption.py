import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_artifact_io as io
from scripts import as_safety_training_public_recall_bulk_candidate_adoption as mod


def inputs():
    return (
        {key: json.loads(path.read_bytes()) for key, (path, _, _) in mod.PINS.items()},
        mod.REVIEW.read_text(encoding="utf-8"),
    )


def test_frozen_adoption_preserves_all_76_and_gold():
    data, review = inputs()
    out = mod.build(data, review)
    assert mod.artifact_bytes(out) == mod.OUTPUT.read_bytes()
    assert out["adoption"]["user_statement"] == "웅웅"
    assert out["summary"]["adopted_not_exact"] == 21
    assert out["summary"]["adopted_hold"] == 55
    assert out["summary"]["existing_gold_reference_count_unchanged"] == 222
    assert out["summary"]["new_positive_references"] == 0
    assert out["summary"]["by_intent"] == {
        "train": {"not_exact": 15, "hold": 37},
        "validation": {"not_exact": 6, "hold": 18},
    }
    by_id = {case["id"]: case for case in data["source"]["cases"]}
    for old, new in zip(data["draft"]["proposals"], out["proposals"], strict=True):
        decision = new["adopted_decision"]
        assert decision == old["suggested_review_decision"]
        assert new["semantic_label"] == ("not_exact" if decision == "not_exact" else None)
        assert new["candidate_selection_eligible"] is (decision == "not_exact")
        assert not new["training_eligible"]
        assert by_id[new["case_id"]]["independent_split_status"] == "provisional_assignment_only"
        changed = {
            "semantic_label",
            "candidate_selection_eligible",
            "review_status",
            "adopted_decision",
        }
        assert {k: v for k, v in new.items() if k not in changed} == {
            k: v for k, v in old.items() if k not in changed
        }
    for key in (
        "training_authorized",
        "training_executed",
        "model_invoked",
        "sealed_data_used",
        "source_independence_established",
    ):
        assert out[key] is False


@pytest.mark.parametrize("kind", ["source", "audit", "draft", "review"])
def test_direct_mutation_fails_closed(kind):
    data, review = inputs()
    if kind == "source":
        data["source"]["cases"][0]["training_eligible"] = True
    elif kind == "audit":
        data["audit"]["rows"][0]["baseline_generated"][0][0] += 1
    elif kind == "draft":
        data["draft"]["proposals"][0]["suggested_review_decision"] = "not_exact"
    else:
        review = review.replace("**hold**", "**not_exact**", 1)
    with pytest.raises(ValueError, match="differs"):
        mod.build(data, review)


@pytest.mark.parametrize("field", ["enum", "extra", "blank"])
def test_parser_rejects_malformed_row(field):
    _, review = inputs()
    row = next(line for line in review.splitlines() if line.startswith("| `"))
    if field == "enum":
        replacement = row.replace("**hold**", "**exact**")
    elif field == "extra":
        replacement = row + " extra |"
    else:
        import re

        replacement = re.sub(r"`[^`]+` (?=\(절)", "` ` ", row)
    with pytest.raises(ValueError, match="review"):
        mod._review_rows(review.replace(row, replacement, 1))


def test_result_does_not_alias_source():
    data, review = inputs()
    before = deepcopy(data)
    out = mod.build(data, review)
    out["proposals"][0]["quote"] = "bad"
    assert data == before
    assert mod.artifact_bytes(mod.build(data, review)) == mod.OUTPUT.read_bytes()


def test_failed_cli_write_and_retry(tmp_path, monkeypatch):
    output = tmp_path / "ledger.json"
    monkeypatch.setattr(sys, "argv", ["adopt", "--output", str(output)])
    original_link = io.os.link

    def fail_link(*args, **kwargs):
        raise OSError("publication failed")

    monkeypatch.setattr(io.os, "link", fail_link)
    with pytest.raises(OSError, match="publication failed"):
        mod.main()
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(io.os, "link", original_link)
    mod.main()
    assert output.read_bytes() == mod.OUTPUT.read_bytes()
    with pytest.raises(FileExistsError):
        mod.main()
    assert output.read_bytes() == mod.OUTPUT.read_bytes()
