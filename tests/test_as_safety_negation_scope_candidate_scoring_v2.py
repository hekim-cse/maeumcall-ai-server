"""Future coordinate-native candidate scoring admission and frozen result checks."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from experiments.as_safety_v2 import negation_scope_candidate_scoring as v1
from experiments.as_safety_v2 import negation_scope_candidate_scoring_v2 as v2
from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.source_lattice import SourceCandidate
from scripts import run_as_safety_negation_scope_ids as frozen


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _span(candidate):
    return {
        "clause_index": candidate.clause_index,
        "start": candidate.start,
        "end": candidate.end,
        "quote": candidate.quote,
    }


def _gold(candidate, **labels):
    return {**_span(candidate), "quote_sha256": candidate.quote_sha256, **labels}


def _candidates(message, quote, prefix):
    first = message.index(quote)
    second = message.index(quote, first + len(quote))
    return tuple(
        SourceCandidate(f"{prefix}{n:03}", 1, start, start + len(quote), quote, _sha(quote))
        for n, start in enumerate((first, second), 1)
    )


def _record(iid, message, core, cues):
    return {
        "id": iid,
        "case_id": "case",
        "pair_id": "pair",
        "scope": "fresh",
        "message": message,
        "coordinate": [1, 0, len(message)],
        "quote": message,
        "core_expected": core,
        "cues_expected": cues,
        "occurrence_expected": "nonoccurring",
        "product_relation": "current",
    }


def test_reviewed_repeated_core_and_cue_are_coordinate_native():
    message = "불꽃이 없고 불꽃이 없다"
    cores = _candidates(message, "불꽃", "E")
    cues = _candidates(message, "없", "C")
    # Gold at second occurrence, model picks the same text at first occurrence.
    labels = {"kind": "negation", "relation": "applies_to_event"}
    item = _record("test", message, _gold(cores[1]), [_gold(cues[1], **labels)])
    inv = ScopeCandidateInventory(
        _sha(message), tuple(item["coordinate"]), "surface", cores, cues, cores, cues
    )
    rows = [
        {
            "item_id": "test",
            "status": "ok",
            "core": _span(cores[0]),
            "cues": [{**_span(cues[0]), **labels}],
            "elapsed_seconds": 2.0,
        }
    ]
    inventories = {"test": inv}
    with pytest.raises(ValueError, match="uniquely anchored"):
        v1.summarize_coverage([item], {"synthetic": inventories})
    report = v2.summarize_coverage([item], {"synthetic": inventories})["modes"]["synthetic"][
        "fresh"
    ]
    assert report["core"]["retained_recall"]["numerator"] == 1
    assert report["cue_instances"]["retained_recall"]["numerator"] == 1

    wrong_position = v2.selection_availability([item], inventories, rows)["fresh"]
    for name in ("core", "cue_instances", "typed_edges"):
        assert wrong_position[name]["status_counts"]["available_but_not_chosen"] == 1
        assert wrong_position[name]["unconditional_exact"]["true_positive"] == 0
    assert wrong_position["full_structure_exact_accuracy"]["numerator"] == 0

    rows[0]["core"] = _span(cores[1])
    rows[0]["cues"] = [{**_span(cues[1]), **labels}]
    matched = v2.selection_availability([item], inventories, rows)["fresh"]
    assert matched["full_structure_exact_accuracy"]["numerator"] == 1
    assert matched["typed_edges"]["unconditional_exact"]["true_positive"] == 1

    baseline = [
        {
            "item_id": "test",
            "status": "ok",
            "arm": "baseline",
            "decision": "observed",
            "elapsed_seconds": 1.0,
        }
    ]
    result = v2.summarize_id_occurrence([item], baseline, rows)["fresh"]
    assert result["scope_combined"]["metrics"]["accuracy_all_inputs"]["numerator"] == 1


@pytest.fixture(scope="module")
def frozen_inputs():
    items = frozen.items()
    configs = {config: frozen.inventories(config) for config in frozen.CONFIGS}
    public = json.loads(
        (frozen.base.BASE / "results/as-safety-negation-scope-ids-development.v1.json").read_bytes()
    )
    old = frozen.old_result()
    baseline = [row for row in old["rows"] if row["arm"] == "baseline"]
    return items, configs, public, baseline


def test_frozen_public_coverage_selection_and_occurrence_unchanged(frozen_inputs):
    items, configs, public, baseline = frozen_inputs
    expected_coverage = json.loads(frozen.COVERAGE.read_bytes())["summary"]
    b = frozen.base.bytes_json
    assert b(v2.summarize_coverage(items, configs)) == b(expected_coverage)
    assert b(v2.selection_availability(items, configs[frozen.SELECTED], public["rows"])) == b(
        public["summary"]["selection"]
    )
    assert b(v2.summarize_id_occurrence(items, baseline, public["rows"])) == b(
        public["summary"]["occurrence"]
    )


@pytest.mark.parametrize("role", ["core", "cues"])
@pytest.mark.parametrize("field", ["clause_index", "start", "end"])
def test_retained_actual_bool_coordinates_fail_despite_prefix_equality(role, field):
    message = "불이 없다"
    core = SourceCandidate("E001", 1, 0, 1, "불", _sha("불"))
    cue = replace(core, id="C001")
    item = _record("test", message, _gold(core), [])
    inventory = ScopeCandidateInventory(
        _sha(message), (1, 0, len(message)), "surface", (core,), (cue,), (core,), (cue,)
    )
    # A true/false coordinate equal to 1/0 was silently admitted by Python
    # dataclass equality even when generated contains ordinary integers.
    candidate = getattr(inventory, role)[0]
    retained = replace(candidate, **{field: bool(getattr(candidate, field))})
    altered = replace(inventory, **{role: (retained,)})
    assert getattr(altered, role) == getattr(inventory, role)
    inventories = {"test": altered}
    v1.summarize_coverage([item], {"synthetic": inventories})
    with pytest.raises(ValueError, match="candidate native field types"):
        v2.summarize_coverage([item], {"synthetic": inventories})


@pytest.mark.parametrize("field", ["clause_index", "start"])
def test_gold_bool_coordinates_rejected(field):
    message = "불꽃이 없다"
    core = SourceCandidate("E001", 1, 0, 2, "불꽃", _sha("불꽃"))
    inv = ScopeCandidateInventory(
        _sha(message), (1, 0, len(message)), "surface", (core,), (), (core,), ()
    )
    item = _record("test", message, _gold(core), [])
    item["core_expected"][field] = bool(item["core_expected"][field])
    with pytest.raises(ValueError, match="span coordinate or digest"):
        v2.summarize_coverage([item], {"synthetic": {"test": inv}})
