"""Guard the provenance-aware pilot allocation and provisional-only label scope."""

import json
from copy import deepcopy

import pytest

from scripts import as_safety_training_acq_split as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(*inputs)


def test_preassigned_lineage_and_context_counts(result):
    audit = result["hard_provenance_audit"]
    assert audit["actual_authoring_context_count"] == 3
    assert audit["planned_batch_count"] == 6
    assert audit["synthetic_root_count"] == 24
    assert not audit["cross_split_lineage_group_ids"]
    assert len(audit["verified_raw_authoring_context_files"]) == 3
    assert not audit["parent_edges"]
    assert not audit["families"]["template_lineage_id"]
    assert not audit["families"]["contrast_group_id"]
    train, val = result["train"], result["validation"]
    assert set(train["case_ids"]) == split.TRAIN_IDS
    assert set(val["case_ids"]) == split.VAL_IDS
    assert train["counts"]["allocation_groups"] == 2
    assert val["counts"]["allocation_groups"] == 1
    assert train["counts"]["planned_batch_labels"] == 4
    assert val["counts"]["planned_batch_labels"] == 2
    assert sorted(len(members) for members in audit["allocation_groups"].values()) == [8, 8, 8]
    assert all(
        set(members) <= split.TRAIN_IDS or set(members) <= split.VAL_IDS
        for members in audit["allocation_groups"].values()
    )


def test_only_visible_anchors_and_no_pending_as_negatives(result, inputs):
    cases = {c["record_id"]: c for c in inputs[1]["cases"]}
    for name, expected in (("train", (14, 11, 3, 63, 4)), ("validation", (6, 5, 1, 32, 2))):
        partition = result[name]
        ids = set(partition["case_ids"])
        refs = [r for cid in ids for r in cases[cid]["references"]]
        proposals = [p for cid in ids for p in cases[cid]["candidate_review_proposals"]]
        assert set(partition["visible_positive_reference_ids"]) == {
            r["reference_id"] for r in refs if r["lattice_membership"] == "visible"
        }
        assert set(partition["absent_positive_reference_ids_excluded"]) == {
            r["reference_id"] for r in refs if r["lattice_membership"] == "absent"
        }
        assert set(partition["pending_candidate_proposal_ids_excluded"]) == {
            p["proposal_id"] for p in proposals
        }
        assert not partition["approved_negative_candidate_ids"]
        counts = partition["counts"]
        assert (
            tuple(
                counts[key]
                for key in (
                    "adopted_anchors",
                    "visible_positive_anchors",
                    "absent_positive_anchors",
                    "pending_candidate_proposals",
                    "no_event_controls",
                )
            )
            == expected
        )
    assert not result["label_scope"]["no_event_controls_are_automatic_negative_labels"]
    assert not result["label_scope"]["unlisted_candidates_are_negative"]


def test_similarity_and_stress_not_independence_proof(result):
    assert result["similarity_audit"]["pilot_internal_replayed"]["comparisons"] == 276
    cross = result["similarity_audit"]["pilot_train_validation_replayed"]
    assert cross["comparisons"] == 128
    assert (
        not cross["exact_text_pairs"] and not cross["template_flags"] and not cross["lexical_flags"]
    )
    assert cross["max_lexical"] == 0.109375
    assert cross["max_template"] == 0.66666667
    stress = result["semantic_stress"]
    assert len(stress["pilot_internal_review_signals"]) == 3
    assert len(stress["historical_comparison_signals_not_joined_to_pilot"]) == 12
    for key in (
        "all_manual_internal_signals_joined_sensitivity",
        "common_ai_generation_family_sensitivity",
    ):
        assert len(stress[key]) == 1
        assert set(next(iter(stress[key].values()))) == split.EXPECTED_IDS
    assert not stress["common_ai_family_has_feasible_disjoint_split"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("intended_split", "validation"),
        ("root_incident_id", "ACQ-ROOT-AV01"),
        ("author_context_id", "acq_validation"),
        ("parent_ids", ["AV01"]),
        ("contrast_group_id", "shared"),
        ("template_lineage_id", "shared"),
    ],
)
def test_adopted_lineage_changes_rejected(inputs, field, value):
    draft, adopted = deepcopy(inputs)
    adopted["cases"][0][field] = value
    with pytest.raises(ValueError, match="adopted pilot lineage differs"):
        split.build_split(draft, adopted)


@pytest.mark.parametrize(
    "field,value",
    [("parent_ids", ["AV01"]), ("contrast_group_id", "shared"), ("template_lineage_id", "shared")],
)
def test_hard_lineage_components_identify_crossing(inputs, field, value):
    cases = {c["record_id"]: deepcopy(c) for c in inputs[1]["cases"]}
    cases["AT01"][field] = value
    if field != "parent_ids":
        cases["AV01"][field] = value
    _, _, components, _ = split._lineage_links(cases)
    assert split._crossing(components)


@pytest.mark.parametrize(
    "failure,error",
    [
        ("candidate", "pilot candidate has not been reviewed"),
        ("proposal_enum", "pilot candidate has not been reviewed"),
        ("reference", "pilot adopted reference differs"),
        ("extra", "canonical pilot inputs differ"),
    ],
)
def test_invalid_labels_or_fields_rejected(inputs, failure, error):
    draft, adopted = deepcopy(inputs)
    case = adopted["cases"][0]
    if failure == "candidate":
        case["candidate_review_proposals"][0]["semantic_label"] = "not_exact"
    elif failure == "proposal_enum":
        case["candidate_review_proposals"][0]["review_judgment_proposal"] = "unknown"
    elif failure == "reference":
        case["references"][0]["start"] += 1
    else:
        case["unexpected_field"] = True
    with pytest.raises(ValueError, match=error):
        split.build_split(draft, adopted)


def test_context_source_bytes_verified(inputs, tmp_path):
    draft, adopted = inputs
    source = split.SOURCE_PATHS["acq_train_a"]
    changed = tmp_path / "changed.tsv"
    changed.write_bytes(source.read_bytes() + b"\n")
    paths = {**split.SOURCE_PATHS, "acq_train_a": changed}
    with pytest.raises(ValueError, match="source hash differs"):
        split.build_split(draft, adopted, paths)
    linked = tmp_path / "linked.tsv"
    linked.symlink_to(source)
    with pytest.raises(ValueError, match="source must not be a symlink"):
        split.build_split(draft, adopted, {**paths, "acq_train_a": linked})


def test_artifact_reproducible_and_no_training(result):
    assert (
        split.OUTPUT.read_bytes()
        == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    )
    assert not result["historical_276_development_data_joined"]
    assert not result["synthetic_ai_roots_are_verified_independent_samples"]
    assert not result["readiness"]["training_validation_release"]
    assert not result["readiness"]["semantic_independence_established"]
    assert (
        not result["training_executed"]
        and not result["model_invoked"]
        and not result["sealed_data_used"]
    )


def test_builder_rejects_cross_partition_contrast_before_hash_check(inputs):
    draft, adopted = deepcopy(inputs)
    for source in (draft, adopted):
        for case in source["cases"]:
            if case["record_id"] in ("AT01", "AV01"):
                case["contrast_group_id"] = "shared-cross-split-contrast"
    with pytest.raises(ValueError, match="pilot hard lineage crosses preassigned split"):
        split.build_split(draft, adopted)


def test_builder_rejects_blank_lineage_before_hash_check(inputs):
    draft, adopted = deepcopy(inputs)
    for source in (draft, adopted):
        source["cases"][0]["contrast_group_id"] = "   "
    with pytest.raises(ValueError, match="invalid provenance field: contrast_group_id"):
        split.build_split(draft, adopted)
