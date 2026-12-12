"""Source-only compact pruning and grouping invariants (no model calls)."""

from dataclasses import asdict

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_v2.negation_scope_candidates_v2 import generate_scope_candidates
from experiments.as_safety_v2.negation_scope_pruning import STRATEGIES, prune_scope_candidates
from experiments.as_safety_v2.quotes import split_clauses


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi(num_workers=1)


def _anchor(message, quote, clause_index=1):
    start = split_clauses(message)[clause_index - 1].index(quote)
    return clause_index, start, start + len(quote)


def _coords(candidates):
    return {(x.clause_index, x.start, x.end) for x in candidates}


def _groups_by_coordinate(plan):
    return {
        (c.clause_index, c.start, c.end): plan.generated_cue_groups[c.id]
        for c in plan.inventory.generated_cues
    }


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize("core_cap,cue_cap", [(8, 16), (8, 32), (16, 16), (16, 32)])
def test_compact_prefix_source_membership_and_group_provenance(kiwi, strategy, core_cap, cue_cap):
    message = "잠시 뒤에 화면이 켜지나요? 수리 후에도 소리가 나지 않았습니다."
    coordinate = _anchor(message, "화면이 켜지나요")
    plan = prune_scope_candidates(
        message,
        coordinate,
        strategy=strategy,
        max_core_candidates=core_cap,
        max_cue_candidates=cue_cap,
        kiwi=kiwi,
    )
    base = generate_scope_candidates(
        message, coordinate, mode="morphology", max_window_tokens=8, kiwi=kiwi
    )
    inventory = plan.inventory
    assert inventory.source_sha256 == base.source_sha256
    assert inventory.coordinate == base.coordinate
    assert inventory.mode == base.mode == "morphology"
    assert plan.strategy == strategy
    assert (plan.max_core_candidates, plan.max_cue_candidates) == (core_cap, cue_cap)
    assert inventory.generated_core == base.generated_core
    assert _coords(inventory.generated_cues) == _coords(base.generated_cues)
    assert inventory.core == inventory.generated_core[:core_cap]
    assert inventory.cues == inventory.generated_cues[:cue_cap]
    if strategy == "original_rank":
        assert inventory.generated_cues == base.generated_cues
    assert set(plan.generated_cue_groups) == {c.id for c in inventory.generated_cues}
    assert plan.cue_groups == {c.id: plan.generated_cue_groups[c.id] for c in inventory.cues}
    metadata = {g.id: g for g in plan.group_metadata}
    assert set(metadata) == set(plan.generated_cue_groups.values())
    assert tuple(metadata) == tuple(f"G{i:03}" for i in range(1, len(metadata) + 1))
    assert len({(g.clause_index, g.start, g.end) for g in metadata.values()}) == len(metadata)
    clauses = split_clauses(message)
    for group in plan.group_metadata:
        clause = clauses[group.clause_index - 1]
        assert 0 <= group.start < group.end <= len(clause)
        assert not any(ch.isspace() for ch in clause[group.start : group.end])
        assert type(group.signals) is tuple
        assert group.signals == tuple(sorted(set(group.signals)))
        assert all(signal.endswith("_like") for signal in group.signals)
        assert group.origin == ("cue_pivot" if group.signals else "terminal_token")
    for role, candidates in (("E", inventory.generated_core), ("C", inventory.generated_cues)):
        assert len(_coords(candidates)) == len(candidates)
        for index, candidate in enumerate(candidates, 1):
            assert candidate.id == f"{role}{index:03}"
            clause = clauses[candidate.clause_index - 1]
            assert clause[candidate.start : candidate.end] == candidate.quote
            if role == "C":
                group = metadata[plan.generated_cue_groups[candidate.id]]
                assert group.clause_index == candidate.clause_index
                assert candidate.start < group.end and group.start < candidate.end
    assert plan == prune_scope_candidates(
        message,
        coordinate,
        strategy=strategy,
        max_core_candidates=core_cap,
        max_cue_candidates=cue_cap,
        kiwi=kiwi,
    )


def test_group_ids_stable_budget_prefixes_and_original_vs_group_rank(kiwi):
    message = "열이 오르지 않았고 화면이 꺼지지 않았습니다. 확인해 보려 합니다."
    coordinate = (1, 0, len(split_clauses(message)[0]) - 1)
    original = prune_scope_candidates(message, coordinate, strategy="original_rank", kiwi=kiwi)
    grouped = prune_scope_candidates(message, coordinate, strategy="cue_aware_grouping", kiwi=kiwi)
    tight = prune_scope_candidates(
        message,
        coordinate,
        strategy="cue_aware_grouping",
        max_core_candidates=8,
        max_cue_candidates=16,
        kiwi=kiwi,
    )
    assert grouped.inventory.generated_cues != original.inventory.generated_cues
    assert grouped.inventory.generated_cues == tight.inventory.generated_cues
    assert grouped.inventory.generated_core == tight.inventory.generated_core
    assert grouped.inventory.cues[:16] == tight.inventory.cues
    assert grouped.inventory.core[:8] == tight.inventory.core
    assert grouped.group_metadata == original.group_metadata == tight.group_metadata
    assert (
        _groups_by_coordinate(grouped)
        == _groups_by_coordinate(original)
        == _groups_by_coordinate(tight)
    )


def test_two_negation_pivots_in_one_clause_never_merge_transitively(kiwi):
    message = "냄새가 나지 않았고 열이 오르지 않았습니다."
    coordinate = (1, 0, len(message) - 1)
    plan = prune_scope_candidates(message, coordinate, kiwi=kiwi)
    groups = {
        message[g.start : g.end]: g.id
        for g in plan.group_metadata
        if "negation_like" in g.signals and g.clause_index == 1
    }
    assert set(groups) == {"않았고", "않았습니다."}
    assert groups["않았고"] != groups["않았습니다."]
    # Both pivots are visited before either receives a second boundary
    # alternative, despite a long candidate spanning both pivots.
    first, second = plan.inventory.cues[:2]
    assert {plan.cue_groups[first.id], plan.cue_groups[second.id]} == set(groups.values())
    both = [c for c in plan.inventory.generated_cues if c.quote == message[:-1]]
    assert len(both) == 1
    assert plan.generated_cue_groups[both[0].id] == groups["않았습니다."]
    assert {plan.cue_groups[c.id] for c in plan.inventory.cues} >= set(groups.values())


def test_broad_signal_is_only_proposal_and_fallback_is_not_excluded(kiwi):
    # Greetings are not negative cues just because their spelling starts 안.
    # Generic repair/question lexemes are not proof of resolved risk.
    # No semantic decisions, cue kinds or relation labels enter the inventory.
    message = "안녕하세요. 수리하려고 합니다. 열이 올라옵니다."
    coordinate = _anchor(message, "열이 올라옵니다", 3)
    plan = prune_scope_candidates(message, coordinate, kiwi=kiwi)
    assert all("negation_like" not in g.signals for g in plan.group_metadata)
    assert any("resolution_like" in g.signals for g in plan.group_metadata)
    assert any(g.origin == "terminal_token" for g in plan.group_metadata)
    assert any(
        g.origin == "terminal_token" and g.clause_index == 3 and g.id in plan.cue_groups.values()
        for g in plan.group_metadata
    )
    assert set(asdict(plan.group_metadata[0])) == {
        "id",
        "clause_index",
        "start",
        "end",
        "origin",
        "signals",
    }
    with pytest.raises(TypeError):
        prune_scope_candidates(message, coordinate, kiwi=kiwi, gold_core="금지")


def test_unmarked_source_remains_fully_grouped_and_ranked(kiwi):
    message = "전원 코드가 연결되어 있습니다."
    plan = prune_scope_candidates(message, (1, 0, len(message) - 1), kiwi=kiwi)
    assert plan.inventory.cues
    assert all(g.origin == "terminal_token" and g.signals == () for g in plan.group_metadata)
    assert set(plan.generated_cue_groups.values()) == {g.id for g in plan.group_metadata}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"strategy": "invalid"},
        {"strategy": " \t"},
        {"strategy": "cue_aware_grouping "},
        {"max_core_candidates": 32},
        {"max_core_candidates": True},
        {"max_cue_candidates": 80},
        {"max_cue_candidates": 16.0},
    ],
)
def test_reject_undeclared_pruning_parameters(kiwi, kwargs):
    with pytest.raises(ValueError):
        prune_scope_candidates("화면이 나옵니다.", (1, 0, 3), kiwi=kiwi, **kwargs)


@pytest.mark.parametrize("message", ["", " ", " \t\n "])
def test_blank_source_utterance_rejected_before_pruning(kiwi, message):
    with pytest.raises(ValueError, match="source_text_invalid"):
        prune_scope_candidates(message, (1, 0, 1), kiwi=kiwi)
