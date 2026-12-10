"""Candidate labels may grow, but source groups and readiness cannot silently change."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_lattice_v2_split as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(*inputs)


def _allocations(inputs, result):
    trnd, acq, _, _ = inputs
    return (
        (trnd["diagnostic_allocation"], result["TR_ND"]["diagnostic"], "TRND"),
        (
            trnd["shared_nd_batch_sensitivity"],
            result["TR_ND"]["shared_nd_batch_sensitivity"],
            "TRND",
        ),
        (acq, result["ACQ"]["preassigned"], "ACQ"),
    )


def test_exact_partition_ids_and_label_changes(inputs, result):
    _, _, adopted, label_audit = inputs
    lookup = {
        p["review_id"]: (c["case_id"], p["adopted_decision"])
        for c in adopted["cases"]
        for p in c["candidates"]
    }
    recovered = {
        r["reference_id"]: r["case_id"]
        for r in adopted["recovered_positive_reference_availability"]
    }
    aliases = {r["new_review_id"]: r for r in label_audit["punctuation_aliases"]}
    approved_aliases = set(label_audit["approved_negative_aliases_to_prior_approved_negative"])
    for previous, updated, kind in _allocations(inputs, result):
        for key in ("train", "validation"):
            old, new = previous[key], updated[key]
            assert old["case_ids"] == new["case_ids"]
            assert old["allocation_group_ids"] == new["allocation_group_ids"]
            ids = set(old["case_ids"])
            if kind == "TRND":
                prior_positive = set(old["positive_reference_ids"])
                prior_negative = set(old["negative_suggestion_ids"])
                prior_held = set(
                    old["held_suggestion_ids_excluded"] + old["held_nd_proposal_ids_excluded"]
                )
                prior_quarantine = set(old["quarantined_suggestion_ids_excluded"])
                prior_absent = set(old["absent_nd_reference_ids_excluded"])
            else:
                prior_positive = set(old["visible_positive_reference_ids"])
                prior_negative = set(old["approved_negative_candidate_ids"])
                prior_held = set(old["held_candidate_proposal_ids_excluded"])
                prior_quarantine = set()
                prior_absent = set(old["absent_positive_reference_ids_excluded"])
            expected_negative = {
                rid
                for rid, (cid, decision) in lookup.items()
                if cid in ids and decision == "not_exact"
            }
            expected_held = {
                rid for rid, (cid, decision) in lookup.items() if cid in ids and decision == "hold"
            }
            expected_recovered = {rid for rid, cid in recovered.items() if cid in ids}
            assert (
                expected_recovered
                == prior_absent
                == set(new["prior_absent_reference_ids_preserved"])
            )
            assert (
                set(new["positive_reference_ids_v2_visible"]) == prior_positive | expected_recovered
            )
            assert set(new["recovered_reference_ids_now_v2_visible"]) == expected_recovered
            assert set(new["approved_negative_ids_v2"]) == prior_negative | expected_negative
            assert set(new["new_approved_negative_ids"]) == expected_negative
            assert set(new["held_ids_excluded"]) == prior_held | expected_held
            assert set(new["new_held_ids_excluded"]) == expected_held
            assert set(new["quarantined_ids_excluded"]) == prior_quarantine
            assert (prior_held | expected_held | prior_quarantine).isdisjoint(
                new["approved_negative_ids_v2"] + new["positive_reference_ids_v2_visible"]
            )
            expected_aliases = {rid for rid, row in aliases.items() if row["case_id"] in ids}
            assert set(new["new_punctuation_alias_ids"]) == expected_aliases
            for rid in expected_aliases:
                assert (
                    aliases[rid]["prior_reviewed_id"] is None
                    or aliases[rid]["prior_reviewed_id"] in prior_negative | prior_held
                )
            expected_negative_aliases = expected_negative & approved_aliases
            assert (
                set(new["approved_negative_ids_punctuation_alias_sensitivity"])
                == (prior_negative | expected_negative) - expected_negative_aliases
            )


def test_group_and_lexical_edges_never_cross_existing_partition(inputs, result):
    _, _, _, label_audit = inputs
    edges = label_audit["exposed_utterance_lexical_audit"]["lexical_near_edges"]
    for _, updated, _ in _allocations(inputs, result):
        train = set(updated["train"]["case_ids"])
        val = set(updated["validation"]["case_ids"])
        assert not train & val
        assert all(
            set(group) <= train or set(group) <= val
            for group in updated["allocation_groups"].values()
        )
        assert all(
            not ({edge["left"], edge["right"]} <= train | val)
            or (edge["left"] in train) == (edge["right"] in train)
            for edge in edges
        )
        assert not updated["cross_partition_group_ids"]
        assert not updated["cross_partition_lexical_near_edges"]
        assert not updated["independent_training_validation_release"]


def test_expected_counts_and_separate_scope(result):
    expected = (
        (261, 15, 294, 12, 694, 64, 53, 1, 685, 63),
        (268, 8, 298, 8, 742, 16, 54, 0, 732, 16),
        (16, 8, 14, 6, 67, 40, 53, 28, 61, 36),
    )
    for alloc, want in zip(
        (
            result["TR_ND"]["diagnostic"],
            result["TR_ND"]["shared_nd_batch_sensitivity"],
            result["ACQ"]["preassigned"],
        ),
        expected,
        strict=True,
    ):
        t, v = alloc["train"]["counts"], alloc["validation"]["counts"]
        assert (
            tuple(
                value
                for field in (
                    "utterances",
                    "positive_references_v2_visible",
                    "approved_negatives_v2",
                    "held_excluded",
                    "approved_negatives_punctuation_alias_sensitivity",
                )
                for value in (t[field], v[field])
            )
            == want
        )
    agg = result["aggregate_candidate_label_counts"]
    assert agg["utterances"] == 300
    assert agg["positive_references_v2_visible"] == 326
    assert agg["approved_negatives_v2"] == 865
    assert agg["held_excluded"] == 135
    assert agg["quarantined_excluded"] == 1
    assert agg["new_punctuation_aliases"] == 136
    assert agg["new_approved_negative_punctuation_aliases"] == 20
    assert agg["approved_negatives_punctuation_alias_sensitivity"] == 845
    assert result["aggregate_counts_are_not_combined_training_split"]
    assert not result["ACQ"]["common_ai_family_has_feasible_disjoint_split"]
    for field in (
        "training_validation_release",
        "training_authorized",
        "independent_test_prepared",
        "semantic_independence_established",
    ):
        assert not result["readiness"][field]
    assert (
        not result["training_executed"]
        and not result["model_invoked"]
        and not result["sealed_data_used"]
        and not result["service_changed"]
    )


@pytest.mark.parametrize(
    "mutate,error",
    [
        ("label", "invalid reviewed v2 label"),
        ("decision", "adopted v2 decision differs"),
        ("blank_decisions", "invalid reviewed v2 label"),
        ("coordinate", "invalid reviewed v2 coordinate"),
        ("recovered", "recovered reference label or visibility differs"),
        ("unknown_field", "canonical lattice v2 split input differs: adopted"),
        ("alias", "punctuation alias case or decision differs"),
        ("prior_flag", "canonical lattice v2 split input differs: TRND"),
    ],
)
def test_fails_closed_on_mutations(inputs, mutate, error):
    trnd, acq, adopted, label_audit = deepcopy(inputs)
    p = adopted["cases"][0]["candidates"][0]
    if mutate == "label":
        p["semantic_label"] = "unknown"
    elif mutate == "decision":
        p["adopted_decision"] = "hold"
    elif mutate == "blank_decisions":
        p["adopted_decision"] = p["proposed_decision"] = " "
    elif mutate == "coordinate":
        p["start"] = True
    elif mutate == "recovered":
        adopted["recovered_positive_reference_availability"][0]["new_semantic_label_added"] = True
    elif mutate == "unknown_field":
        p["extra"] = None
    elif mutate == "alias":
        label_audit["punctuation_aliases"][0]["case_id"] = "TR999"
    else:
        trnd["readiness"]["training_authorized"] = True
    with pytest.raises(ValueError, match=error):
        split.build_split(trnd, acq, adopted, label_audit)


def test_group_crossing_and_lexical_edge_guard_reject(inputs):
    trnd, _, adopted, label_audit = inputs
    reviewed = split._reviewed_candidates(adopted)
    aliases = split._alias_rows(label_audit, reviewed)
    old = trnd["diagnostic_allocation"]
    groups = deepcopy(trnd["audit"]["allocation_groups"])
    train = old["train"]["case_ids"][0]
    val = old["validation"]["case_ids"][0]
    with pytest.raises(ValueError, match="lexical near edge crosses partition"):
        split._allocation(
            old, groups, split.TRND_IDS, reviewed, aliases, "TRND", [{"left": train, "right": val}]
        )
    train_group = next(k for k, v in groups.items() if train in v)
    val_group = next(k for k, v in groups.items() if val in v)
    groups[train_group] += groups.pop(val_group)
    with pytest.raises(ValueError, match="historical allocation group crosses partition"):
        split._allocation(old, groups, split.TRND_IDS, reviewed, aliases, "TRND")


def test_frozen_reproducibility_and_no_overwrite(result, tmp_path, monkeypatch):
    raw = split.OUTPUT.read_bytes()
    assert raw == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    target = tmp_path / "result.json"
    monkeypatch.setattr(split, "OUTPUT", target)
    monkeypatch.setattr(sys, "argv", ["split"])
    split.main()
    assert target.read_bytes() == raw
    with pytest.raises(FileExistsError):
        split.main()
    assert target.read_bytes() == raw
    monkeypatch.setattr(sys, "argv", ["split", "--check"])
    split.main()
    link = tmp_path / "symbolic.json"
    link.symlink_to(target)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="lattice v2 split differs"):
        split.main()


def test_returned_group_lists_do_not_mutate_historical_inputs(inputs):
    original = deepcopy(inputs)
    returned = split.build_split(*inputs)
    for _, view, _ in _allocations(inputs, returned):
        for name in ("train", "validation"):
            assert view[name]["allocation_group_ids"]
            view[name]["allocation_group_ids"].clear()
    assert inputs == original
    assert (
        split.OUTPUT.read_bytes()
        == (json.dumps(split.build_split(*inputs), ensure_ascii=False, indent=2) + "\n").encode()
    )
