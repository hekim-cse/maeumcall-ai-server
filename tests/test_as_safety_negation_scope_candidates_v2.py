"""Width-stratum correction without changing historical candidate outputs."""

import re

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_v2 import negation_scope_candidates as historical
from experiments.as_safety_v2.negation_scope_candidates_v2 import generate_scope_candidates
from experiments.as_safety_v2.quotes import split_clauses
from scripts.run_as_safety_negation_scope_ids import items


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi(num_workers=1)


@pytest.mark.parametrize("mode", historical.MODES)
@pytest.mark.parametrize("width", [2, 3])
def test_detached_punctuation_counts_towards_raw_width(kiwi, mode, width):
    message = "연기 , 불꽃"
    inventory = generate_scope_candidates(
        message, (1, 0, len(message)), kiwi=kiwi, mode=mode, max_window_tokens=width
    )
    assert inventory.generated_core and inventory.generated_cues
    for candidates in (inventory.generated_core, inventory.generated_cues):
        quotes = {candidate.quote for candidate in candidates}
        assert "연기" in quotes and "불꽃" in quotes
        assert (message in quotes) == (width == 3)
        assert all(not q.startswith(",") and not q.endswith(",") for q in quotes)


@pytest.mark.parametrize("mode", historical.MODES)
def test_raw_token_bound_all_spans_and_prefix_stability(kiwi, mode):
    message = "연기가 , 불꽃이 ! 보이지 않습니다. 또 다른 , 증상은 있습니다."
    clauses = split_clauses(message)
    anchor = (1, 0, len(clauses[0]))
    inventory = generate_scope_candidates(
        message, anchor, kiwi=kiwi, mode=mode, max_window_tokens=3
    )
    tight = generate_scope_candidates(
        message,
        anchor,
        kiwi=kiwi,
        mode=mode,
        max_window_tokens=3,
        max_core_candidates=1,
        max_cue_candidates=1,
    )
    assert tight.generated_core == inventory.generated_core
    assert tight.generated_cues == inventory.generated_cues
    assert tight.core == inventory.core[:1]
    assert tight.cues == inventory.cues[:1]
    for role, candidates in (("E", inventory.generated_core), ("C", inventory.generated_cues)):
        positions = set()
        for number, c in enumerate(candidates, 1):
            assert c.id == f"{role}{number:03}"
            clause = clauses[c.clause_index - 1]
            assert c.quote == clause[c.start : c.end]
            assert historical._trim(clause, c.start, c.end) == (c.start, c.end)
            assert (
                sum(
                    word.start() < c.end and c.start < word.end()
                    for word in re.finditer(r"\S+", clause)
                )
                <= 3
            )
            positions.add((c.clause_index, c.start, c.end))
        assert len(positions) == len(candidates)


def test_detached_punctuation_union_preserves_composition(kiwi):
    msg = "연기가 , 나오지 않는다고 합니다"
    anchor = (1, 0, len(msg))
    invs = {
        mode: generate_scope_candidates(msg, anchor, kiwi=kiwi, mode=mode, max_window_tokens=3)
        for mode in historical.MODES
    }
    for field in ("generated_core", "generated_cues"):
        pos = {
            mode: {(c.clause_index, c.start, c.end) for c in getattr(inv, field)}
            for mode, inv in invs.items()
        }
        assert pos["union"] == pos["surface"] | pos["morphology"]


@pytest.mark.parametrize("mode", historical.MODES)
@pytest.mark.parametrize("width", [5, 8])
def test_unchanged_inventory_on_actual_ng_and_regressions_without_detached_punctuation(
    kiwi, mode, width
):
    # Check all fixed source anchors that do not trigger the correction.
    # Labels and prior responses are not inspected. This comparison is only a
    # regression for the source inventory, never a new selection/model result.
    checked = 0
    for item in items():
        message, anchor = item["message"], item["coordinate"]
        if any(
            not token.group().strip(historical._EDGE_PUNCTUATION)
            for token in re.finditer(r"\S+", message)
        ):
            continue
        old = historical.generate_scope_candidates(
            message, anchor, kiwi=kiwi, mode=mode, max_window_tokens=width
        )
        corrected = generate_scope_candidates(
            message, anchor, kiwi=kiwi, mode=mode, max_window_tokens=width
        )
        assert corrected == old
        checked += 1
    assert checked == 26
