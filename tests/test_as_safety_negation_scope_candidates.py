"""Source-only inventory regression and bounded proposal contracts."""

from __future__ import annotations

import hashlib

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_v2.negation_scope_candidates import (
    MODES,
    candidate_status,
    generate_scope_candidates,
)
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import generate_source_lattice


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi(num_workers=1)


def _coords(items):
    return {(c.clause_index, c.start, c.end) for c in items}


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _coordinate(message, clause, quote):
    start = split_clauses(message)[clause - 1].index(quote)
    return clause, start, start + len(quote)


@pytest.mark.parametrize("mode", MODES)
def test_source_anchor_role_id_and_budget_invariants(kiwi, mode):
    message = "기기가 작동할 때서야 작은 열이 올라왔습니다. 다만 냄새는 없었습니다."
    coordinate = _coordinate(message, 1, "작은 열이 올라왔습니다")
    inventory = generate_scope_candidates(message, coordinate, mode=mode, kiwi=kiwi)
    assert inventory.source_sha256 == _sha(message)
    assert inventory.mode == mode
    assert inventory.coordinate == coordinate
    assert len(inventory.core) <= 32
    assert len(inventory.cues) <= 80
    assert inventory.core == inventory.generated_core[:32]
    assert inventory.cues == inventory.generated_cues[:80]
    clauses = split_clauses(message)
    for prefix, generated in (("E", inventory.generated_core), ("C", inventory.generated_cues)):
        assert len(_coords(generated)) == len(generated)
        for index, candidate in enumerate(generated, 1):
            assert candidate.id == f"{prefix}{index:03}"
            assert (
                candidate.quote
                == clauses[candidate.clause_index - 1][candidate.start : candidate.end]
            )
            assert candidate.quote.strip() == candidate.quote != ""
            assert candidate.quote_sha256 == _sha(candidate.quote)
            if prefix == "E":
                assert candidate.clause_index == coordinate[0]
                assert coordinate[1] <= candidate.start < candidate.end <= coordinate[2]
    assert {c.clause_index for c in inventory.cues} == {1, 2}


@pytest.mark.parametrize("width", [1, 5, 8])
def test_surface_reuses_full_lattice_union_is_exact_coordinate_union(kiwi, width):
    message = "잠시 기다려도 작동하지 않을 수 있습니다. 사용하고 나서는 점검했습니다."
    anchor = _coordinate(message, 1, "작동하지 않을 수 있습니다")
    inventories = {
        mode: generate_scope_candidates(
            message, anchor, mode=mode, kiwi=kiwi, max_window_tokens=width
        )
        for mode in MODES
    }
    base = generate_source_lattice(message, max_window_tokens=width, max_candidates=256)
    coords = _coords(base.generated)
    assert _coords(inventories["surface"].generated_cues) == coords
    assert _coords(inventories["surface"].generated_core) == {
        c for c in coords if c[0] == anchor[0] and anchor[1] <= c[1] < c[2] <= anchor[2]
    }
    for role in ("generated_core", "generated_cues"):
        assert _coords(getattr(inventories["union"], role)) == (
            _coords(getattr(inventories["surface"], role))
            | _coords(getattr(inventories["morphology"], role))
        )


def test_morphology_adds_linguistic_stem_offsets_without_recomposition(kiwi):
    message = "냄새가 나지는 않았다고 말합니다."
    coordinate = _coordinate(message, 1, "냄새가 나지는 않았다고")
    stem = _coordinate(message, 1, "냄새가 나")
    kwargs = dict(clause_index=stem[0], start=stem[1], end=stem[2])
    surface = generate_scope_candidates(message, coordinate, kiwi=kiwi, mode="surface")
    morphology = generate_scope_candidates(message, coordinate, kiwi=kiwi, mode="morphology")
    assert candidate_status(surface, "E", **kwargs) == "not_generated"
    assert candidate_status(morphology, "E", **kwargs) == "selected"
    # Kiwi's normalized stem of 올라왔습니다 is not itself a source slice.
    # The inventory stores only character offsets into the actual text.
    message = "온도가 올라왔습니다."
    coordinate = _coordinate(message, 1, "온도가 올라왔습니다")
    morphology = generate_scope_candidates(message, coordinate, kiwi=kiwi, mode="morphology")
    assert all(c.quote in message for c in morphology.generated_cues)
    assert all(c.quote != "올라오" for c in morphology.generated_cues)


def test_repeated_quote_keeps_distinct_coordinates(kiwi):
    message = "작동하지 않고 소리도 작동하지 않고 멈춥니다."
    coordinate = _coordinate(message, 1, "작동하지 않고 소리도")
    inventory = generate_scope_candidates(message, coordinate, kiwi=kiwi, mode="union")
    occurrences = [c for c in inventory.generated_cues if c.quote == "작동하지 않고"]
    assert len(occurrences) == 2
    assert occurrences[0].id != occurrences[1].id
    assert occurrences[0].start != occurrences[1].start


def test_cap_changes_only_prefix_and_truncation_status(kiwi):
    message = "오늘은 버튼을 눌렀지만 화면이 나타나지 않았다고 합니다. 다른 부분도 점검했습니다."
    coordinate = _coordinate(message, 1, "화면이 나타나지 않았다고 합니다")
    full = generate_scope_candidates(message, coordinate, kiwi=kiwi, mode="union")
    tight = generate_scope_candidates(
        message, coordinate, kiwi=kiwi, mode="union", max_core_candidates=1, max_cue_candidates=1
    )
    assert tight.generated_core == full.generated_core
    assert tight.generated_cues == full.generated_cues
    assert tight.core == full.core[:1]
    assert tight.cues == full.cues[:1]
    for role, generated in (("E", full.generated_core), ("C", full.generated_cues)):
        assert len(generated) > 1
        visible, excluded = generated[:2]
        for option, expected in ((visible, "selected"), (excluded, "truncated")):
            assert (
                candidate_status(
                    tight,
                    role,
                    clause_index=option.clause_index,
                    start=option.start,
                    end=option.end,
                )
                == expected
            )
    assert candidate_status(tight, "C", clause_index=50, start=0, end=1) == "not_generated"
    assert generate_scope_candidates(message, coordinate, kiwi=kiwi, mode="union") == full


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "unknown"},
        {"max_window_tokens": 9},
        {"max_window_tokens": True},
        {"max_core_candidates": 33},
        {"max_core_candidates": 0},
        {"max_cue_candidates": 81},
        {"max_cue_candidates": 2.0},
    ],
)
def test_reject_unpinned_policy_values(kiwi, kwargs):
    with pytest.raises(ValueError):
        generate_scope_candidates("화면이 안 나옵니다.", [1, 0, 3], kiwi=kiwi, **kwargs)


@pytest.mark.parametrize("coordinate", [[True, 0, 3], [1, -1, 3], [1, 0, 90], [2, 0, 2], [1, 2, 2]])
def test_reject_non_source_anchor(kiwi, coordinate):
    with pytest.raises(ValueError):
        generate_scope_candidates("화면이 안 나옵니다.", coordinate, kiwi=kiwi)


def test_kiwi_worker_constraint_and_coverage_role(kiwi):
    with pytest.raises(ValueError, match="one worker"):
        generate_scope_candidates("화면이 안 나옵니다.", [1, 0, 3], kiwi=Kiwi(num_workers=2))
    inventory = generate_scope_candidates("화면이 안 나옵니다.", [1, 0, 3], kiwi=kiwi)
    with pytest.raises(ValueError, match="role"):
        candidate_status(inventory, "Z", clause_index=1, start=0, end=1)
    with pytest.raises(ValueError, match="coordinate"):
        candidate_status(inventory, "E", clause_index=True, start=0, end=1)


def test_reject_unknown_coordinate_key(kiwi):
    coordinate = {"clause_index": 1, "start": 0, "end": 3, "unexpected": True}
    with pytest.raises(ValueError, match="coordinate fields differ"):
        generate_scope_candidates("화면이 안 나옵니다.", coordinate, kiwi=kiwi)


def test_reject_nonempty_whitespace_only_anchor(kiwi):
    with pytest.raises(ValueError, match="outside nonblank source"):
        generate_scope_candidates("화면이  안 나옵니다.", [1, 3, 5], kiwi=kiwi)
