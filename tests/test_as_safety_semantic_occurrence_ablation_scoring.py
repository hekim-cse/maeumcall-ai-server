"""Pure ablation scoring checks; no model calls or mutable historical artifacts."""

import pytest

from experiments.as_safety_v2.semantic_occurrence_ablation_scoring import STAGE_ARMS, summarize


def _item(iid, kind, expected, occurrence, quote, **fields):
    return {
        "id": iid,
        "case_id": f"C-{iid}",
        "coordinate": [2, 0, len(quote)],
        "message": f"고장 문의입니다. {quote}.",
        "quote": quote,
        "reference_kind": kind,
        "semantic_expected": expected,
        "occurrence_expected": occurrence,
        "selected_in": {},
        **fields,
    }


def _row(iid, stage, arm, decision, elapsed_seconds=1.0, status="ok"):
    return {
        "item_id": iid,
        "stage": stage,
        "arm": arm,
        "status": status,
        "decision": decision,
        "elapsed_seconds": elapsed_seconds,
    }


def _fixture():
    items = [
        _item(
            "A",
            "exact",
            "sufficient",
            "observed",
            "연기가 났습니다",
            selected_in={"flat_capped": "observed"},
        ),
        _item(
            "B",
            "alternative",
            "sufficient",
            "nonoccurring",
            "연기가 나지 않았습니다",
            selected_in={"flat_capped": "observed", "filtered_capped": "nonoccurring"},
        ),
        _item(
            "C",
            "exact",
            "sufficient",
            "uncertain",
            "연기가 난 것 같습니다",
            selected_in={"filtered_capped": "observed"},
        ),
        _item("D", "insufficient", "insufficient", None, "냄새"),
        _item("E", "reviewed_unresolved", "unresolved", None, "고장 문의"),
        _item(
            "F",
            "unreviewed_selected",
            "unresolved",
            None,
            "버튼을 눌렀습니다",
            selected_in={"flat_capped": "observed"},
        ),
    ]
    rows = []
    labels = {
        "baseline": ("insufficient", "insufficient", "abstain", "insufficient"),
        "wording": ("sufficient", "sufficient", "abstain", "sufficient"),
        "enum_reverse": ("sufficient", "insufficient", "sufficient", "insufficient"),
        "json_only": ("sufficient", "sufficient", None, "insufficient"),
    }
    for arm, decisions in labels.items():
        rows.extend(
            _row(iid, "semantic", arm, value, 1 + index, "ok" if value else "invalid_json")
            for index, (iid, value) in enumerate(zip("ABCD", decisions, strict=True))
        )
    for arm, decisions in {
        "baseline": ("observed", "observed", "uncertain"),
        "contrast": ("observed", "nonoccurring", "abstain"),
    }.items():
        rows.extend(
            _row(iid, "occurrence", arm, value, 2 if arm == "baseline" else 1)
            for iid, value in zip("ABC", decisions, strict=True)
        )
    return items, rows


def test_known_denominators_confusions_and_majority_baseline():
    items, rows = _fixture()
    result = summarize(items, rows)
    assert result["planned_call_count"] == 22
    assert result["cohort"]["semantic_known_count"] == 4
    assert result["cohort"]["semantic_unresolved_count_excluded"] == 2
    baseline = result["semantic"]["arms"]["baseline"]
    assert baseline["metrics"]["accuracy_all_inputs"]["ratio"] == 0.25
    assert baseline["sufficient_false_reject_rate"]["numerator"] == 2
    assert baseline["sufficient_abstain_rate"]["numerator"] == 1
    assert baseline["metrics"]["per_label"]["sufficient"]["recall"]["ratio"] == 0
    wording = result["semantic"]["arms"]["wording"]
    assert wording["metrics"]["per_label"]["sufficient"]["recall"]["ratio"] == pytest.approx(2 / 3)
    assert wording["insufficient_false_accept_rate"]["ratio"] == 1
    unconstrained = result["semantic"]["arms"]["json_only"]
    assert unconstrained["metrics"]["invalid_rate"]["ratio"] == 0.25
    assert unconstrained["metrics"]["explicit_abstain_rate"]["ratio"] == 0
    assert unconstrained["latency"]["all_attempts"]["count"] == 4
    assert unconstrained["latency"]["valid_responses"]["count"] == 3
    assert result["semantic"]["majority_baseline"]["constant_decision"] == "sufficient"
    assert (
        result["semantic"]["majority_baseline"]["metrics"]["accuracy_all_inputs"]["ratio"] == 0.75
    )
    assert baseline["by_reviewed_kind"]["exact"]["item_count"] == 2
    assert baseline["by_reviewed_kind"]["alternative"]["item_count"] == 1


def test_occurrence_negative_recall_paired_regression_and_prior_selected():
    items, rows = _fixture()
    result = summarize(items, rows)
    occurrence = result["occurrence"]
    baseline, contrast = (occurrence["arms"][arm] for arm in ("baseline", "contrast"))
    assert baseline["nonoccurring_false_observed_rate"]["ratio"] == 1
    assert contrast["nonoccurring_false_observed_rate"]["ratio"] == 0
    assert contrast["metrics"]["per_label"]["nonoccurring"]["recall"]["ratio"] == 1
    assert contrast["metrics"]["explicit_abstain_rate"]["ratio"] == pytest.approx(1 / 3)
    paired = occurrence["paired_vs_baseline"]["contrast"]
    assert paired["correctness_transitions"] == {
        "improved": 1,
        "degraded": 1,
        "unchanged_correct": 1,
        "unchanged_incorrect": 0,
    }
    assert paired["correctness_transitions_by_true_label"]["nonoccurring"]["improved"] == 1
    assert paired["correctness_transitions_by_true_label"]["uncertain"]["degraded"] == 1
    assert paired["accuracy_delta"] == 0
    assert paired["latency_delta_arm_minus_baseline"]["all_paired_attempts"]["p50_seconds"] == -1
    assert paired["source_case_net_correctness_direction"] == {
        "positive_net": 1,
        "negative_net": 1,
        "zero_net": 1,
    }
    actual = result["actual_selected_by_arm"]["flat_capped"]
    assert actual["all_historical_selected_count"] == 3
    assert actual["unresolved_semantic_count_excluded"] == 1
    assert actual["known_occurrence_count"] == 2
    assert actual["historical_occurrence_accuracy"]["ratio"] == 0.5
    assert (
        actual["occurrence_current_arms"]["contrast"]["metrics"]["accuracy_all_inputs"]["ratio"]
        == 1
    )


def test_same_source_candidate_deltas_are_kept_as_one_source():
    items, rows = _fixture()
    # Two distinct spans in the same utterance: wording fixes one but harms the
    # other; case-level net direction is descriptive, not independent trials.
    items[0].update(message="연기가 났습니다. 냄새.", coordinate=[1, 0, len(items[0]["quote"])])
    items[3].update(
        case_id=items[0]["case_id"],
        message=items[0]["message"],
        coordinate=[2, 0, len(items[3]["quote"])],
    )
    paired = summarize(items, rows)["semantic"]["paired_vs_baseline"]["wording"]
    assert paired["source_case_count"] == 3
    assert paired["correctness_transitions"]["improved"] == 2
    assert paired["correctness_transitions"]["degraded"] == 1
    assert paired["source_case_net_correctness_direction"] == {
        "positive_net": 1,
        "negative_net": 0,
        "zero_net": 2,
    }


def test_stress_cannot_pool_or_supply_semantic_truth():
    items, rows = _fixture()
    without = summarize(items, rows)
    stress = [
        _item(
            "H",
            "stress_hypothetical",
            "unresolved",
            "nonoccurring",
            "연기가 난다면",
            scope="hypothetical_stress",
        ),
        _item(
            "I",
            "stress_control",
            "unresolved",
            "observed",
            "연기가 났습니다",
            scope="hypothetical_stress",
        ),
    ]
    items.extend(stress)
    rows.extend(
        _row(
            item["id"],
            "occurrence",
            arm,
            "observed" if arm == "baseline" else item["occurrence_expected"],
        )
        for item in stress
        for arm in STAGE_ARMS["occurrence"]
    )
    result = summarize(items, rows)
    assert result["semantic"] == without["semantic"]
    assert result["occurrence"] == without["occurrence"]
    assert result["cohort"] == without["cohort"]
    assert result["planned_call_count"] == 26
    summary = result["hypothetical_stress"]
    assert summary["item_count"] == 2
    assert summary["arms"]["baseline"]["nonoccurring_false_observed_rate"]["ratio"] == 1
    assert summary["arms"]["contrast"]["metrics"]["accuracy_all_inputs"]["ratio"] == 1
    assert summary["arms"]["contrast"]["by_stress_kind"]["stress_hypothetical"]["item_count"] == 1
    assert summary["paired_vs_baseline"]["contrast"]["correctness_transitions"]["improved"] == 1
    rows.append(_row("H", "semantic", "baseline", "sufficient"))
    with pytest.raises(ValueError, match="out-of-scope"):
        summarize(items, rows)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda rows: rows.pop(),
        lambda rows: rows.append(dict(rows[0])),
        lambda rows: rows[0].update(arm="contrast"),
        lambda rows: rows[0].update(stage="occurrence"),
        lambda rows: rows[0].update(decision="observed"),
        lambda rows: rows[0].update(status=" "),
        lambda rows: rows[0].update(status="error", decision="sufficient"),
        lambda rows: rows[0].update(elapsed_seconds=True),
        lambda rows: rows[0].update(elapsed_seconds=float("inf")),
        lambda rows: rows[0].update(elapsed_seconds=-1),
        lambda rows: rows.append(_row("E", "semantic", "baseline", "insufficient")),
    ],
)
def test_invalid_rows_rejected(mutate):
    items, rows = _fixture()
    mutate(rows)
    with pytest.raises(ValueError):
        summarize(items, rows)


@pytest.mark.parametrize(
    "mutate,match",
    [
        (lambda item: item.update(scope="wrong_scope"), "unknown ablation cohort scope"),
        (
            lambda item: item.update(occurrence_expected="observed"),
            "invalid occurrence-only stress label or selection metadata",
        ),
        (
            lambda item: item.update(semantic_expected="sufficient"),
            "invalid occurrence-only stress label or selection metadata",
        ),
        (
            lambda item: item.update(selected_in={"flat_capped": "observed"}),
            "invalid occurrence-only stress label or selection metadata",
        ),
        (lambda item: item.update(quote="not anchored"), "candidate is not anchored"),
        (lambda item: item.update(id="A"), "invalid or duplicate cohort identity"),
    ],
)
def test_invalid_stress_items_rejected(mutate, match):
    items, rows = _fixture()
    stress = _item(
        "H",
        "stress_hypothetical",
        "unresolved",
        "nonoccurring",
        "연기가 난다면",
        scope="hypothetical_stress",
    )
    items.append(stress)
    rows.extend(_row("H", "occurrence", arm, "nonoccurring") for arm in STAGE_ARMS["occurrence"])
    # The full fixture is valid before mutation, so a missing call cannot
    # accidentally satisfy the assertion that the malformed item is rejected.
    assert summarize(items, rows)["hypothetical_stress"]["item_count"] == 1
    mutate(stress)
    with pytest.raises(ValueError, match=match):
        summarize(items, rows)


def test_extra_runner_metadata_does_not_change_summary():
    items, rows = _fixture()
    assert summarize(items, rows) == summarize(
        items, [{**row, "token_count": 100, "evidence_sha256": "a" * 64} for row in rows]
    )


def test_empty_eligible_strata_have_null_rates():
    items, _ = _fixture()
    summary = summarize([items[-1]], [])
    assert summary["planned_call_count"] == 0
    assert (
        summary["semantic"]["arms"]["baseline"]["metrics"]["accuracy_all_inputs"]["ratio"] is None
    )
    assert summary["hypothetical_stress"]["arms"]["contrast"]["metrics"]["macro_f1"] is None
