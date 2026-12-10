"""Explicit candidate review cannot change preassigned provenance groups."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from scripts import as_safety_training_acq_split_v2 as split
from scripts import as_safety_training_artifact_io as artifact_io


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(*inputs)


def test_review_updates_only_candidate_decisions(result, inputs):
    prior, _, ledger = inputs
    for field in ("hard_provenance_audit", "similarity_audit", "semantic_stress"):
        assert result[field] == prior[field]
    for name, expected in (("train", (40, 23, 11, 3)), ("validation", (19, 13, 5, 1))):
        old, new = prior[name], result[name]
        for field in (
            "case_ids",
            "allocation_group_ids",
            "root_incident_ids",
            "author_context_ids",
            "planned_authoring_batch_ids",
            "visible_positive_reference_ids",
            "absent_positive_reference_ids_excluded",
            "no_event_control_case_ids",
        ):
            assert new[field] == old[field]
        cohort = {
            p["proposal_id"]: p["review_status"]
            for case in ledger["cases"]
            if case["record_id"] in old["case_ids"]
            for p in case["candidate_review_proposals"]
        }
        expected_positive = {pid for pid, status in cohort.items() if status == "adopted"}
        expected_held = {pid for pid, status in cohort.items() if status == "held"}
        assert set(new["approved_negative_candidate_ids"]) == expected_positive
        assert set(new["held_candidate_proposal_ids_excluded"]) == expected_held
        assert expected_positive.isdisjoint(expected_held)
        assert expected_positive | expected_held == set(
            old["pending_candidate_proposal_ids_excluded"]
        )
        assert not new["pending_candidate_proposal_ids_excluded"]
        counts = new["counts"]
        assert (
            tuple(
                counts[key]
                for key in (
                    "approved_negative_candidates",
                    "held_candidate_proposals_excluded",
                    "visible_positive_anchors",
                    "absent_positive_anchors",
                )
            )
            == expected
        )
        assert set(new["approved_negative_candidate_ids"]).isdisjoint(
            new["visible_positive_reference_ids"] + new["absent_positive_reference_ids_excluded"]
        )


def test_readiness_and_exclusions(result):
    assert not result["readiness"]["training_validation_release"]
    assert not result["readiness"]["semantic_independence_established"]
    assert not result["readiness"]["training_authorized"]
    assert not result["readiness"]["independent_test_prepared"]
    assert not result["readiness"]["pending_candidate_review"]
    assert result["readiness"]["held_candidate_proposals_require_further_review"] == 36
    assert not result["semantic_stress"]["common_ai_family_has_feasible_disjoint_split"]
    assert not result["historical_276_development_data_joined"]
    assert (
        not result["training_executed"]
        and not result["model_invoked"]
        and not result["sealed_data_used"]
    )
    assert not result["service_model_changed"]
    assert (
        set(
            result["train"]["absent_positive_reference_ids_excluded"]
            + result["validation"]["absent_positive_reference_ids_excluded"]
        )
        == split.v1.ABSENT_REFS
    )


@pytest.mark.parametrize(
    "failure,error",
    [
        ("status", "invalid reviewed pilot candidate"),
        ("eligibility", "invalid reviewed pilot candidate"),
        ("unknown_field", "pilot candidate geometry or provenance changed"),
        ("blank_reason", "pilot reviewed decision differs from adopted proposal"),
        ("modified_quote", "pilot candidate geometry or provenance changed"),
        ("positive_relabel", "pilot source or anchor changed"),
        ("predecessor_flag", "canonical pilot input differs: v1 split"),
        ("extra_metadata", "canonical pilot input differs: v2 ledger"),
    ],
)
def test_direct_invalid_inputs_rejected(inputs, failure, error):
    previous, old, new = deepcopy(inputs)
    proposal = next(
        p
        for c in new["cases"]
        for p in c["candidate_review_proposals"]
        if p["review_status"] == "held"
    )
    if failure == "status":
        proposal["review_status"] = "unknown"
    elif failure == "eligibility":
        proposal["training_eligible"] = True
    elif failure == "unknown_field":
        proposal["extra"] = None
    elif failure == "blank_reason":
        proposal["decision_review_reason"] = " "
    elif failure == "modified_quote":
        proposal["quote"] += "?"
    elif failure == "positive_relabel":
        new["cases"][0]["references"][0]["training_eligible"] = False
    elif failure == "predecessor_flag":
        previous["readiness"]["training_validation_release"] = True
    else:
        new["adoption"]["unlisted_candidates_are_negative"] = True
    with pytest.raises(ValueError, match=error):
        split.build_split(previous, old, new)


def test_equal_count_label_swap_rejected(inputs):
    previous, old, new = deepcopy(inputs)
    candidates = [p for case in new["cases"] for p in case["candidate_review_proposals"]]
    accepted = next(p for p in candidates if p["review_status"] == "adopted")
    held = next(p for p in candidates if p["review_status"] == "held")
    fields = split.DECISION_FIELDS | split.REVIEW_FIELDS
    accepted_vals = {key: accepted[key] for key in fields}
    accepted.update({key: held[key] for key in fields})
    held.update(accepted_vals)
    with pytest.raises(ValueError, match="pilot reviewed decision differs from adopted proposal"):
        split.build_split(previous, old, new)


def test_reproducible_artifact_and_cli_symlink_rejected(result, tmp_path, monkeypatch):
    raw = split.OUTPUT.read_bytes()
    assert raw == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    target = tmp_path / "copy.json"
    target.write_bytes(raw)
    monkeypatch.setattr(sys, "argv", ["acq-split-v2", "--check"])
    monkeypatch.setattr(split, "OUTPUT", target)
    split.main()
    link = tmp_path / "linked.json"
    link.symlink_to(target)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="pilot v2 split differs"):
        split.main()


@pytest.mark.parametrize("module", [split.v1, split], ids=["v1", "v2"])
def test_cli_publish_failure_retry_and_no_overwrite(module, tmp_path, monkeypatch, capsys):
    expected = module.OUTPUT.read_bytes()
    target = tmp_path / "result.json"
    monkeypatch.setattr(module, "OUTPUT", target)
    monkeypatch.setattr(sys, "argv", ["acq-split"])

    def fail_link(*args, **kwargs):
        raise PermissionError("injected publication failure")

    # An interrupted publication does not leave a partial artifact or staged file;
    # repeated failure remains safe, then a retry after removing the fault works.
    with monkeypatch.context() as fault:
        fault.setattr(artifact_io.os, "link", fail_link)
        for _ in range(2):
            with pytest.raises(PermissionError, match="injected publication failure"):
                module.main()
            assert not target.exists()
            assert not list(tmp_path.iterdir())
            assert not capsys.readouterr().out

    module.main()
    assert target.read_bytes() == expected
    assert capsys.readouterr().out.strip() == split.v1._sha(expected)
    with pytest.raises(FileExistsError):
        module.main()
    assert target.read_bytes() == expected
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("module", [split.v1, split], ids=["v1", "v2"])
def test_cli_linked_artifact_reports_hash_despite_cleanup_warning(
    module, tmp_path, monkeypatch, capsys, caplog
):
    expected = module.OUTPUT.read_bytes()
    target = tmp_path / "result.json"
    monkeypatch.setattr(module, "OUTPUT", target)
    monkeypatch.setattr(sys, "argv", ["acq-split"])
    unlink = Path.unlink

    def fail_staged_cleanup(path, *args, **kwargs):
        if (
            path.parent == tmp_path
            and path.name.startswith(".result.json.")
            and path.suffix == ".tmp"
        ):
            raise PermissionError("injected staging cleanup failure")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "unlink", fail_staged_cleanup)
        module.main()
    assert target.read_bytes() == expected
    assert capsys.readouterr().out.strip() == split.v1._sha(expected)
    assert "Artifact staging cleanup failed (published=True)" in caplog.text
    staged = [path for path in tmp_path.iterdir() if path != target]
    assert len(staged) == 1 and staged[0].read_bytes() == expected
    with pytest.raises(FileExistsError):
        module.main()
    assert target.read_bytes() == expected
    staged[0].unlink()
