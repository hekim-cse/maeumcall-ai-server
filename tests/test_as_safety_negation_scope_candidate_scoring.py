"""Source-only coverage and synthetic ID-choice scoring regressions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from experiments.as_safety_v2.negation_scope_candidate_scoring import (
    selection_availability,
    summarize_coverage,
    summarize_id_occurrence,
)
from experiments.as_safety_v2.negation_scope_candidates import (
    ScopeCandidateInventory,
    generate_scope_candidates,
)
from experiments.as_safety_v2.negation_scope_cohort import cohort, regression_cohort
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate
from scripts import run_as_safety_bulk_lattice_pair as base


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _candidate(cid, message, coord):
    ci, start, end = coord
    quote = split_clauses(message)[ci - 1][start:end]
    return SourceCandidate(cid, ci, start, end, quote, _sha(quote))


def _span(candidate):
    return {
        "clause_index": candidate.clause_index,
        "start": candidate.start,
        "end": candidate.end,
        "quote": candidate.quote,
    }


def _key(span):
    return tuple(span[k] for k in ("clause_index", "start", "end"))


def _inventories(items):
    # Deliberately construct small truth-containing pools solely as synthetic
    # scoring fixtures, not as a proposal generator or measured coverage.
    inventories = {}
    for item in items:
        message, anchor = item["message"], tuple(item["coordinate"])
        core = []
        if item["core_expected"] is not None:
            core.append(_key(item["core_expected"]))
        if anchor not in core:
            core.append(anchor)
        core = tuple(_candidate(f"E{n:03}", message, coord) for n, coord in enumerate(core, 1))
        cues = tuple(
            _candidate(f"C{n:03}", message, _key(cue))
            for n, cue in enumerate(item["cues_expected"] or [], 1)
        )
        inventories[item["id"]] = ScopeCandidateInventory(
            _sha(message), anchor, "surface", core, cues, core, cues
        )
    return inventories


def _scope_rows(items, inventories):
    rows = []
    for item in items:
        inv = inventories[item["id"]]
        rows.append(
            {
                "item_id": item["id"],
                "arm": "scope_ids",
                "status": "ok",
                "core": _span(inv.core[0]) if inv.core else None,
                "cues": [
                    dict(_span(candidate), kind=ref["kind"], relation=ref["relation"])
                    for candidate, ref in zip(inv.cues, item["cues_expected"] or [], strict=True)
                ],
                "elapsed_seconds": 3.0,
            }
        )
    return rows


@pytest.fixture(scope="module")
def items():
    return (*cohort(), *regression_cohort())


@pytest.fixture
def fixture(items):
    inventories = _inventories(items)
    return inventories, _scope_rows(items, inventories)


def _row(rows, iid):
    return next(row for row in rows if row["item_id"] == iid)


def test_actual_source_only_generator_coverage(items):
    inventories = {
        i["id"]: generate_scope_candidates(i["message"], i["coordinate"], mode="surface")
        for i in items
    }
    report = summarize_coverage(items, {"surface_w8": inventories})["modes"]["surface_w8"]
    fresh = report["fresh"]
    assert fresh["source_case_count"] == 18
    assert fresh["core"]["reference_count"] == 22
    assert fresh["cue_instances"]["reference_count"] == 20
    assert fresh["cue_unique_source_any"]["reference_count"] == 16
    assert fresh["cue_unique_source_all"]["reference_count"] == 16
    assert fresh["cue_by_relation"]["other_event"]["reference_count"] == 6
    assert fresh["cue_by_kind"]["hypothetical"]["reference_count"] == 3
    assert fresh["all_required"]["source_case"]["group_count"] == 18
    assert fresh["all_required"]["pair"]["group_count"] == 9
    assert len(fresh["no_cue_controls"]["item_ids"]) == 4
    assert report["historical_regression"]["item_count"] == 4
    assert report["historical_regression"]["source_case_count"] == 2
    assert report["historical_regression"]["structural_coverage"] is None


def test_generation_truncation_and_unique_cue_denominators(items, fixture):
    inventories, _ = fixture
    first = inventories["NG01-E1"]
    # Preserve the shared source cue for the other target event but truncate it
    # for this event. The two edge instances must not be pooled as one success.
    inventories["NG01-E1"] = replace(first, cues=())
    second = inventories["NG02-E1"]
    inventories["NG02-E1"] = replace(second, core=(), generated_core=())
    report = summarize_coverage(items, {"synthetic": inventories})["modes"]["synthetic"]
    fresh = report["fresh"]
    assert fresh["core"]["status_counts"] == {
        "available": 21,
        "truncated": 0,
        "not_generated": 1,
    }
    assert fresh["cue_instances"]["status_counts"] == {
        "available": 19,
        "truncated": 1,
        "not_generated": 0,
    }
    assert fresh["cue_unique_source_any"]["retained_recall"]["numerator"] == 16
    assert fresh["cue_unique_source_all"]["retained_recall"]["numerator"] == 15
    assert fresh["all_required"]["source_case"]["retained_all_required"]["numerator"] == 16
    assert fresh["all_required"]["source_case"]["generated_all_required"]["numerator"] == 17
    assert fresh["per_item"]["NG01-E1"]["candidate_counts"]["cues"]["truncated"] == 1
    assert fresh["candidate_counts"]["per_event_request"]["cues"]["truncated"]["total"] == 1


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("missing_item", "item inventory"),
        ("source_hash", "source or fixed anchor"),
        ("anchor", "source or fixed anchor"),
        ("nonprefix", "retained prefix"),
        ("bad_quote", "identity, coordinate or quote"),
        ("duplicate", "identity, coordinate or quote"),
        ("wrong_id", "identity, coordinate or quote"),
        ("role_outside_anchor", "identity, coordinate or quote"),
    ],
)
def test_invalid_candidate_inventory(items, fixture, mutation, error):
    inventories, _ = fixture
    inv = inventories["NG01-E1"]
    cid = "NG01-E1"
    if mutation == "missing_item":
        del inventories[cid]
    elif mutation == "source_hash":
        inventories[cid] = replace(inv, source_sha256="0" * 64)
    elif mutation == "anchor":
        inventories[cid] = replace(inv, coordinate=(1, 0, 1))
    elif mutation == "nonprefix":
        inventories[cid] = replace(inv, core=inv.generated_core[1:])
    elif mutation == "bad_quote":
        wrong = replace(inv.core[0], quote="없는문구")
        inventories[cid] = replace(inv, core=(wrong,), generated_core=(wrong,))
    elif mutation == "duplicate":
        duplicate = replace(inv.core[0], id="E002")
        inventories[cid] = replace(
            inv, core=(inv.core[0], duplicate), generated_core=(inv.core[0], duplicate)
        )
    elif mutation == "wrong_id":
        wrong = replace(inv.core[0], id="C001")
        inventories[cid] = replace(inv, core=(wrong,), generated_core=(wrong,))
    elif mutation == "role_outside_anchor":
        source = next(item["message"] for item in items if item["id"] == cid)
        wrong = _candidate("E001", source, (1, 0, len("디지털")))
        assert wrong.quote == "디지털"
        inventories[cid] = replace(inv, core=(wrong,), generated_core=(wrong,))
    with pytest.raises(ValueError, match=error):
        summarize_coverage(items, {"synthetic": inventories})


def test_selection_metrics_fault_attribution(items, fixture):
    inventories, rows = fixture
    # Correct cue coordinate but wrong type/relation is not an exact edge.
    _row(rows, "NG01-E1")["cues"][0]["relation"] = "other_event"
    # Missing generated gold core: only an anchor overspan is selectable.
    item = "NG02-E1"
    inv = inventories[item]
    wrong = replace(inv.generated_core[-1], id="E001")
    inventories[item] = replace(inv, core=(wrong,), generated_core=(wrong,))
    _row(rows, item)["core"] = _span(wrong)
    # Generated/truncated gold core: choose the retained distractor.
    item = "NG03-E1"
    inv = inventories[item]
    wrong, true = (
        replace(inv.generated_core[-1], id="E001"),
        replace(inv.generated_core[0], id="E002"),
    )
    inventories[item] = replace(inv, core=(wrong,), generated_core=(wrong, true))
    _row(rows, item)["core"] = _span(wrong)
    _row(rows, "NG05-E1").update(status="scope_core_id_invalid", core=None, cues=[])
    _row(rows, "NG06-E1").update(core=None, cues=[])
    report = selection_availability(items, inventories, rows)
    fresh = report["fresh"]
    assert fresh["core"]["status_counts"] == {
        "selected_exact": 18,
        "available_but_not_chosen": 0,
        "available_invalid": 1,
        "available_abstained": 1,
        "truncated": 1,
        "not_generated": 1,
    }
    assert fresh["core"]["unconditional_exact"]["recall"] == {
        "numerator": 18,
        "denominator": 22,
        "ratio": 18 / 22,
    }
    assert fresh["core"]["covered_exact_recall"]["denominator"] == 20
    assert fresh["cue_selected_wrong_label_count"] == 1
    assert fresh["typed_edges"]["unconditional_exact"]["true_positive"] == (
        fresh["cue_instances"]["unconditional_exact"]["true_positive"] - 1
    )
    assert fresh["invalid_rate"]["numerator"] == fresh["abstain_rate"]["numerator"] == 1
    assert fresh["no_cue_accuracy"]["numerator"] == 3
    assert report["historical_regression"]["structural_selection"] is None


def test_selection_cannot_claim_pruned_candidate(items, fixture):
    inventories, rows = fixture
    inv = inventories["NG01-E1"]
    inventories["NG01-E1"] = replace(inv, core=())
    with pytest.raises(ValueError, match="visible anchored coordinate"):
        selection_availability(items, inventories, rows)


def test_repeated_quotes_disambiguated_by_position_not_text():
    # This mimics an ID arm's ability to choose either repeated source quote.
    message = "왼쪽 불꽃과 오른쪽 불꽃이 보이지 않았어요."
    first = message.index("왼쪽 불꽃")
    anchor_quote = "왼쪽 불꽃과 오른쪽 불꽃이 보이지 않았어요"
    gold = {
        "clause_index": 1,
        "start": first,
        "end": first + len("왼쪽 불꽃"),
        "quote": "왼쪽 불꽃",
        "quote_sha256": _sha("왼쪽 불꽃"),
    }
    item = dict(
        id="test",
        case_id="case",
        pair_id="pair",
        scope="fresh",
        message=message,
        coordinate=[1, 0, len(anchor_quote)],
        quote=anchor_quote,
        core_expected=gold,
        cues_expected=[],
        occurrence_expected="nonoccurring",
        product_relation="current",
    )
    first_short = message.index("불꽃")
    second_short = message.index("불꽃", first_short + 2)
    core = tuple(
        _candidate(f"E{n:03}", message, coord)
        for n, coord in enumerate(
            [
                (1, first_short, first_short + 2),
                (1, second_short, second_short + 2),
                (1, first, first + len("왼쪽 불꽃")),
            ],
            1,
        )
    )
    inv = ScopeCandidateInventory(
        _sha(message), tuple(item["coordinate"]), "surface", core, (), core, ()
    )
    scope = dict(item_id="test", status="ok", core=_span(core[1]), cues=[], elapsed_seconds=2)
    summary = selection_availability([item], {"test": inv}, [scope])["fresh"]
    assert summary["core"]["status_counts"]["available_but_not_chosen"] == 1
    assert summary["core"]["unconditional_exact"]["true_positive"] == 0
    assert summary["core"]["unconditional_overlap"]["true_positive"] == 0
    scalar = dict(
        item_id="test", arm="baseline", status="ok", decision="observed", elapsed_seconds=1
    )
    occurrence = summarize_id_occurrence([item], [scalar], [scope])["fresh"]
    assert occurrence["scope_combined"]["metrics"]["accuracy_all_inputs"]["numerator"] == 0
    assert occurrence["scope_combined"]["latency"]["all_attempts"]["p50_seconds"] == 3


def test_prior_baseline_reused_and_new_id_occurrence_scored(items, fixture):
    inventories, rows = fixture
    public = json.loads(
        (
            base.ROOT / "evals/structured_nlu/results/as-safety-negation-scope-development.v1.json"
        ).read_bytes()
    )
    baseline = [row for row in public["rows"] if row["arm"] == "baseline"]
    report = summarize_id_occurrence(items, baseline, rows)
    fresh = report["fresh"]
    assert fresh["baseline"]["metrics"]["accuracy_all_inputs"]["numerator"] == 12
    assert fresh["scope_combined"]["metrics"]["accuracy_all_inputs"]["numerator"] == 22
    assert fresh["scope_combined"]["observed_state_miss_rate"]["numerator"] == 0
    assert fresh["scope_combined"]["nonoccurring_recall"]["numerator"] == 11
    assert fresh["scope_combined"]["source"]["all_correct"]["numerator"] == 18
    assert fresh["paired"]["improved_count"] == 10
    assert (
        report["historical_regression"]["scope_combined"]["nonoccurring_recall"]["numerator"] == 0
    )
    # Replayed old rows are not fresh runtime attempts.
    assert "reused" in report["scope_note"]
