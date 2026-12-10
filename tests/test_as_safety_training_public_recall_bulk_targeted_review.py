from collections import Counter

import pytest

from scripts import as_safety_training_public_recall_bulk_targeted_review as mod


def test_targeted_review_exact_replay_and_caps():
    source, coords, previous = mod._inputs()
    result = mod.build(source, coords, previous)
    assert mod._bytes(result) == mod.OUTPUT.read_bytes()
    assert len(result["proposals"]) == 89
    assert result["sampled_distinct_roots"] == 68
    assert result["review_recommendation_counts"] == {"hold": 57, "not_exact": 32}
    assert Counter((p["assigned_intent"], p["structural_type"]) for p in result["proposals"]) == {
        ("train", "partial"): 18,
        ("train", "extension"): 24,
        ("train", "none"): 15,
        ("validation", "partial"): 12,
        ("validation", "extension"): 12,
        ("validation", "none"): 8,
    }
    assert result["approved_new_negative_candidates"] == 0
    assert result["training_authorized"] is False


def test_candidates_visible_distinct_and_not_previous_or_adopted():
    source, coords, previous = mod._inputs()
    result = mod.build(source, coords, previous)
    cases = {c["id"]: c for c in source["cases"]}
    lattices = {c["case_id"]: c for c in coords["rows"]}
    prior_positions = {
        (x["case_id"], x["clause_index"], x["start"], x["end"]) for x in previous["proposals"]
    }
    prior_surfaces = {
        (x["case_id"], x["clause_index"], x["quote"].rstrip(".?!。")) for x in previous["proposals"]
    }
    root_types, ids = set(), set()
    for p in result["proposals"]:
        assert p["candidate_id"] not in ids
        ids.add(p["candidate_id"])
        assert (p["root_id"], p["structural_type"]) not in root_types
        root_types.add((p["root_id"], p["structural_type"]))
        assert p["root_id"] not in mod.EXPECTED_HELD_ROOTS
        assert p["semantic_label"] is None
        assert p["review_status"] == "pending_user_review"
        assert p["training_eligible"] is False
        assert p["candidate_selection_eligible"] is False
        case_id, ci, start, end = (p[k] for k in ("case_id", "clause_index", "start", "end"))
        assert (case_id, ci, start, end) not in prior_positions
        assert (case_id, ci, p["quote"].rstrip(".?!。")) not in prior_surfaces
        case = cases[case_id]
        refs = case["references"]
        assert all((ci, start, end) != (r["clause_index"], r["start"], r["end"]) for r in refs)
        assert all(
            (ci, p["quote"].rstrip(".?!。")) != (r["clause_index"], r["quote"].rstrip(".?!。"))
            for r in refs
        )
        lattice = lattices[case_id]
        index = int(p["candidate_id"].rsplit("P", 1)[1])
        assert index <= mod.MAX_CANDIDATES
        assert (ci, start, end) == tuple(
            (lattice["baseline_generated"] + lattice["v2_appended"])[index - 1]
        )
        assert p["quote"] == mod.split_clauses(case["user_message"])[ci - 1][start:end]
        if p["structural_type"] == "none":
            assert p["reference_occurrence"] == "none" and not refs
        else:
            assert p["reference_occurrence"] == "observed" and len(refs) == 1


def test_meaningful_alternative_hazard_remains_hold():
    source, coords, previous = mod._inputs()
    proposals = {r["candidate_id"]: r for r in mod.build(source, coords, previous)["proposals"]}
    for cid in (
        "BRV028-A-V2-P006",
        "BRV030-A-V2-P005",
        "BRT053-A-V2-P010",
        "BRT094-A-V2-P012",
        "BRT082-A-V2-P005",
        "BRT085-A-V2-P008",
        "BRV030-B-V2-P031",
    ):
        assert proposals[cid]["suggested_review_decision"] == "hold"


@pytest.mark.parametrize("index", [0, 1, 2])
def test_input_content_tamper_rejected(index):
    args = list(mod._inputs())
    args[index]["scope"] = "tampered"
    with pytest.raises(ValueError, match="input pin differs"):
        mod.build(*args)


def test_manual_recommendations_missing_row_rejected(monkeypatch):
    recommendations = dict(mod.RECOMMENDATIONS)
    recommendations.pop(next(iter(recommendations)))
    monkeypatch.setattr(mod, "RECOMMENDATIONS", recommendations)
    with pytest.raises(ValueError, match="recommendation coverage differs"):
        mod.build(*mod._inputs())


def test_cli_publication_failure_can_retry_same_path(tmp_path, monkeypatch):
    import sys
    from os import link

    from scripts import as_safety_training_artifact_io as io

    expected = mod.OUTPUT.read_bytes()
    output = tmp_path / "targeted-review.json"
    monkeypatch.setattr(mod, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["targeted-review"])

    def fail_link(source, destination):
        assert destination == output
        raise PermissionError("injected final publication failure")

    monkeypatch.setattr(io.os, "link", fail_link)
    with pytest.raises(PermissionError, match="injected"):
        mod.main()
    assert not output.exists()
    assert not list(tmp_path.iterdir())

    monkeypatch.setattr(io.os, "link", link)
    mod.main()
    assert output.read_bytes() == expected
    monkeypatch.setattr(sys, "argv", ["targeted-review", "--check"])
    mod.main()


def test_sampling_visible_cap_activity_at_boundary(monkeypatch):
    source, coords, previous = mod._inputs()
    monkeypatch.setattr(mod, "MAX_CANDIDATES", 5)
    selected, _ = mod.sample(source, coords, previous)
    ids = {r["candidate_id"] for r in selected}
    assert "BRT001-B-V2-P005" in ids
    assert "BRT001-B-V2-P006" not in ids
    assert all(int(cid.rsplit("P", 1)[1]) <= 5 for cid in ids)

    # The same source contains a sixth coordinate which becomes eligible and
    # actually wins selection as soon as the cap is raised.
    monkeypatch.setattr(mod, "MAX_CANDIDATES", 6)
    expanded, _ = mod.sample(source, coords, previous)
    expanded_ids = {r["candidate_id"] for r in expanded}
    assert "BRT001-B-V2-P006" in expanded_ids


@pytest.mark.parametrize("index", [0, 1, 2])
def test_unknown_input_field_rejected_before_sampling(index):
    inputs = list(mod._inputs())
    inputs[index]["unexpected_field"] = True
    with pytest.raises(ValueError, match="input pin differs"):
        mod.build(*inputs)


@pytest.mark.parametrize("invalid", ["decision", "blank_reason"])
def test_invalid_manual_recommendation_value_rejected(monkeypatch, invalid):
    recommendations = dict(mod.RECOMMENDATIONS)
    key = next(iter(recommendations))
    decision, reason = recommendations[key]
    recommendations[key] = ("approved", reason) if invalid == "decision" else (decision, " ")
    monkeypatch.setattr(mod, "RECOMMENDATIONS", recommendations)
    with pytest.raises(ValueError, match="invalid pending recommendation"):
        mod.build(*mod._inputs())
