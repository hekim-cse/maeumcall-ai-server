"""Public campaign roots remain intact; held roots never enter provisional assignment."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_public_recall_split as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(inputs)


def test_exact_source_root_partition_and_labels(result, inputs):
    cases = inputs["adopted"]["cases"]
    train = result["provisional_preassigned_train"]
    val = result["provisional_preassigned_validation"]
    hold = result["held_excluded_from_both_provisional_partitions"]
    held_ids = {f"{rid}-{suffix}" for rid in split.HELD_ROOTS for suffix in ("A", "B")}
    assert set(hold["case_ids"]) == held_ids
    assert held_ids.isdisjoint(train["case_ids"] + val["case_ids"])
    assert result["source_campaign_group_count"] == 12
    assert result["unheld_source_campaign_group_count"] == 10
    assert result["held_source_roots_and_descendants_remain_unassigned"]
    assert not result["hard_source_campaign_cross_partition_count"]
    counts = ((7, 14, 10, 4), (3, 6, 4, 2), (2, 4, 4, 0))
    seen = set()
    for part, expected, root_ids in zip(
        (train, val, hold),
        counts,
        (
            split.TRAIN_ROOTS - split.HELD_ROOTS,
            split.VAL_ROOTS - split.HELD_ROOTS,
            split.HELD_ROOTS,
        ),
        strict=True,
    ):
        assert set(part["root_ids"]) == root_ids
        ids = {f"{rid}-{suffix}" for rid in root_ids for suffix in ("A", "B")}
        assert set(part["case_ids"]) == ids and not seen & ids
        seen.update(ids)
        assert set(part["accepted_event_reference_ids_not_candidate_selection_eligible"]) == {
            ref["reference_id"] for c in cases if c["id"] in ids for ref in c["references"]
        }
        assert set(part["no_event_control_case_ids"]) == {
            c["id"] for c in cases if c["id"] in ids and not c["references"]
        }
        assert not part["candidate_selection_eligible_reference_ids"]
        assert not part["approved_negative_candidate_ids"]
        assert (
            tuple(
                part["counts"][key]
                for key in (
                    "source_campaign_groups",
                    "utterances",
                    "accepted_exact_event_anchors",
                    "no_event_controls",
                )
            )
            == expected
        )
    assert seen == split.ALL_IDS
    assert all(
        set(group) <= set(part["case_ids"])
        for root, group in result["source_campaign_groups"].items()
        for part in (train, val, hold)
        if root in part["root_ids"]
    )


def test_missing_validation_state_and_ai_sensitivity(result):
    train = result["provisional_preassigned_train"]["counts"]["occurrence_or_none_counts"]
    val = result["provisional_preassigned_validation"]["counts"]["occurrence_or_none_counts"]
    hold = result["held_excluded_from_both_provisional_partitions"]["counts"][
        "occurrence_or_none_counts"
    ]
    assert train == {"observed": 6, "uncertain": 1, "nonoccurring": 3, "none": 4}
    assert val == {"observed": 3, "uncertain": 0, "nonoccurring": 1, "none": 2}
    assert hold == {"observed": 1, "uncertain": 1, "nonoccurring": 2, "none": 0}
    readiness = result["readiness"]
    assert readiness["validation_missing_occurrence_categories"] == ["uncertain"]
    assert readiness["best_case_source_campaign_group_shortfall"] == {"train": 93, "validation": 27}
    for key in (
        "independent_group_count_established",
        "candidate_selection_labels_ready",
        "training_validation_release",
        "semantic_independence_established",
        "independent_test_prepared",
        "training_authorized",
    ):
        assert not readiness[key]
    sensitivity = result["authoring_context_sensitivity"]
    assert sensitivity["actual_authoring_task_context_count"] == 2
    assert len(sensitivity["common_AI_family_all_cases"]) == 1
    assert len(next(iter(sensitivity["common_AI_family_all_cases"].values()))) == 24
    assert len(next(iter(sensitivity["common_AI_family_unheld_cases"].values()))) == 20
    assert not sensitivity["common_AI_family_has_feasible_independent_split"]
    assert not sensitivity["independent_human_author_count_established"]
    assert not result["new_negative_labels"]
    assert (
        not result["training_executed"]
        and not result["sealed_data_used"]
        and not result["model_invoked"]
    )


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("held_root", "public recall held source roots differ"),
        ("held_case", "public recall adopted utterance provenance differs"),
        ("moved_case", "public recall adopted utterance provenance differs"),
        ("source_meta", "public recall original source metadata differs"),
        ("coordinate", "public recall adopted anchor differs"),
        ("occurrence", "public recall adopted anchor differs"),
        ("eligible", "public recall adopted anchor differs"),
        ("new_negative", "public recall candidate labels not reviewed"),
        ("unknown_field", "canonical public recall split input differs: adopted"),
        ("semantic_hold", "public recall semantic hold audit differs"),
    ],
)
def test_invalid_inputs_fail_closed(inputs, mutation, error):
    data = deepcopy(inputs)
    adopted = data["adopted"]
    case = adopted["cases"][0]
    if mutation == "held_root":
        adopted["held_source_roots"].remove("PT04")
    elif mutation == "held_case":
        next(c for c in adopted["cases"] if c["id"] == "PT04-A")["independent_split_status"] = (
            "provisional_assignment_only"
        )
    elif mutation == "moved_case":
        case["assigned_intent"] = "validation"
    elif mutation == "source_meta":
        adopted["roots"][0]["source_url"] = "https://example.test"
    elif mutation == "coordinate":
        case["references"][0]["start"] = False
    elif mutation == "occurrence":
        case["references"][0]["occurrence"] = " "
    elif mutation == "eligible":
        case["references"][0]["candidate_selection_eligible"] = True
    elif mutation == "new_negative":
        adopted["summary"]["adopted_negative"] = 1
    elif mutation == "unknown_field":
        case["extra"] = True
    else:
        data["pre_review_audit"]["semantic_review_flags"][0]["right_root"] = "PV01"
    with pytest.raises(ValueError, match=error):
        split.build_split(data)


def test_reproducibility_independent_inputs_and_no_overwrite(result, inputs, tmp_path, monkeypatch):
    previous = deepcopy(inputs)
    raw = split.OUTPUT.read_bytes()
    assert raw == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    changed = split.build_split(inputs)
    changed["source_campaign_groups"]["PT01"].clear()
    changed["held_semantic_relation"]["left_root"] = "altered"
    changed["similarity_audit"]["old_new"]["exact"].append("altered")
    assert inputs == previous
    target = tmp_path / "output.json"
    monkeypatch.setattr(split, "OUTPUT", target)
    monkeypatch.setattr(sys, "argv", ["public-recall-split"])
    split.main()
    assert target.read_bytes() == raw
    with pytest.raises(FileExistsError):
        split.main()
    assert target.read_bytes() == raw
    monkeypatch.setattr(sys, "argv", ["public-recall-split", "--check"])
    split.main()
    link = tmp_path / "link.json"
    link.symlink_to(target)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="public recall pilot split differs"):
        split.main()
