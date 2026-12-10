"""No duplicated, held, or out-of-scope campaign fills a source target."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_public_recall_allocation as alloc


def _row(
    number,
    *,
    brand="Alpha",
    product="countertop electric kettle",
    models=(),
    previous=(),
    warning=None,
    revision=False,
    scope=("household_appliance",),
    hazard=("thermal_fire",),
    day="2023-03-01",
):
    return {
        "notice_number": number,
        "notice_date": day,
        "title": f"{brand or 'Device'} Recalls {product}",
        "product_name": product,
        "scope_hints": list(scope),
        "hazard_hints": list(hazard),
        "source_record_sha256": "a" * 64,
        "source_family_id": f"CPSC-{number}",
        "brand_prefix": brand,
        "model_identifiers": list(models),
        "previous_recall_numbers": list(previous),
        "related_warning_number": warning,
        "revision_hint": revision,
    }


def test_explicit_grouping_and_ambiguous_holds():
    rows = [
        _row("23-001", models=("AB12",), product="electric kettle"),
        _row("23-002", models=("AB12",), product="electric tea kettle"),
        _row("23-003", brand="Beta", models=("CD34",), product="electric blender"),
        _row("23-004", brand="Gamma", models=("CD34",), product="electric fan"),
        _row(
            "23-005", brand="Delta", previous=("23-006",), revision=True, product="electric heater"
        ),
        _row("23-006", brand="Epsilon", product="electric space heater"),
        _row("23-007", brand="Zeta", revision=True, product="portable fan"),
        _row("23-008", brand="Eta", previous=("99-999",), product="air fryer"),
        _row("23-009", brand=None, product="electric mixer"),
    ]
    eligible, groups, held, hard, ambiguous, dispositions = alloc._group_records(rows)
    assert groups["23-001"] == ["23-001", "23-002"]
    assert groups["23-005"] == ["23-005", "23-006"]
    assert set(eligible) == {"23-001", "23-005"}
    assert set(held) == {"23-003", "23-004", "23-007", "23-008", "23-009"}
    assert {e["evidence"] for e in hard} >= {
        "same_explicit_model_and_issuer_hint",
        "explicit_previous_recall_number",
    }
    assert any(e["evidence"] == "same_model_identifier_without_matching_issuer" for e in ambiguous)
    assert all(
        dispositions[cid] == "held_provenance_or_scope_review"
        for cid in ("23-003", "23-004", "23-007", "23-008")
    )
    assert alloc._group_records(rows) == alloc._group_records(rows[::-1])


def test_prior_and_out_of_scope_never_fill_target():
    rows = [
        _row("26-778", brand="JKMAX", models=("HEAT88",), product="electric blanket"),
        _row("23-001", brand="JKMAX", product="heating pad"),
        _row("23-002", brand="Rebrand", models=("HEAT88",), product="electric blanket"),
        _row(
            "23-003",
            brand="Cyclist",
            product="electric bicycle battery pack",
            scope=("battery_charger",),
        ),
        _row("23-004", brand="Clothes", product="heated jacket"),
        _row("23-005", brand="Combustion", product="propane gas grill"),
        _row("23-006", brand="Unrelated", product="ceramic vase", scope=()),
        _row(
            "23-007",
            brand="Detector",
            product="plug in natural gas detector",
            scope=("other_electrical",),
        ),
    ]
    eligible, _, held, _, _, dispositions = alloc._group_records(rows)
    assert set(eligible) == {"23-007"}
    assert set(held) == {"23-001", "23-002"}
    assert dispositions["26-778"] == "excluded_prior_pilot_notice"
    assert dispositions["23-003"] == "excluded_non_target_product_domain"
    assert dispositions["23-004"] == "excluded_non_target_product_domain"
    assert dispositions["23-005"] == "excluded_combustion_product_scope"
    assert dispositions["23-006"] == "no_electric_device_scope_hint"


def test_same_generic_product_name_different_issuer_not_same_incident():
    rows = [_row("23-001", brand="Alpha"), _row("23-002", brand="Beta")]
    eligible, groups, held, _, _, _ = alloc._group_records(rows)
    assert len(eligible) == len(groups) == 2
    assert not held


def test_deterministic_group_selection_and_explicit_shortage():
    rows = {
        f"row{i:03}": [
            _row(
                f"23-{i:03}",
                brand=f"Brand{i}",
                hazard=("thermal_fire",) if i % 3 else ("electric_shock",),
            )
        ]
        for i in range(220)
    }
    train, val, sizes, quotas, val_quotas = alloc._allocate_groups(rows)
    assert len(train) == 140 and len(val) == 45
    assert not set(train) & set(val)
    assert sum(quotas.values()) == 185 and sum(val_quotas.values()) == 45
    assert alloc._allocate_groups(dict(reversed(list(rows.items())))) == (
        train,
        val,
        sizes,
        quotas,
        val_quotas,
    )
    small = {key: rows[key] for key in list(rows)[:17]}
    train, val, *_ = alloc._allocate_groups(small)
    assert len(train) + len(val) == 17 and not set(train) & set(val)
    assert len(train) < 140 and len(val) < 45


@pytest.mark.parametrize("day", ["2014-12-31", "2026-12-11", "2026-99-99"])
def test_invalid_date_window_rejected(day):
    with pytest.raises(ValueError, match="notice date|date window"):
        alloc._group_records([_row("23-001", day=day)])


def test_duplicate_normalized_notice_rejected():
    row = _row("23-001")
    with pytest.raises(ValueError, match="duplicate normalized recall notice"):
        alloc._group_records([row, deepcopy(row)])


@pytest.fixture(scope="module")
def intake():
    return alloc.load_input()


@pytest.fixture(scope="module")
def result(intake):
    return alloc.build_allocation(intake)


def test_actual_selected_metadata_safe_and_source_groups_no_cross(result, intake):
    source = {r["notice_number"]: r for r in intake["records"]}
    selected = result["selected_source_groups"]
    seen = set()
    for group in selected:
        ids = set(group["source_notice_numbers"])
        assert not seen & ids
        seen.update(ids)
        assert not ids & alloc.PRIOR_NOTICE_NUMBERS
        assert group["assigned_intent"] in ("train", "validation")
        assert group["representative_notice_number"] in ids
        assert set(r["notice_number"] for r in group["source_notice_records"]) == ids
        for row in group["source_notice_records"]:
            old = source[row["notice_number"]]
            assert row["source_record_sha256"] == old["source_record_sha256"]
            assert not alloc._prior_brand_match(old)
            assert not alloc._scope_reason(old)
            assert "description" not in row and "incidents" not in row and "remedy" not in row
    held = {
        cid for group in result["held_source_groups"].values() for cid in group["notice_numbers"]
    }
    assert not seen & held
    assert set(result["record_dispositions_by_notice"]) == set(source)
    assert held == {
        cid
        for cid, disposition in result["record_dispositions_by_notice"].items()
        if disposition == "held_provenance_or_scope_review"
    }
    assert {
        g["source_campaign_group_id"] for g in selected if g["assigned_intent"] == "train"
    } == set(result["selected_train_source_group_ids"])
    assert {
        g["source_campaign_group_id"] for g in selected if g["assigned_intent"] == "validation"
    } == set(result["selected_validation_source_group_ids"])
    assert (
        len(selected)
        == result["train_source_group_count"] + result["validation_source_group_count"]
    )
    assert not result["source_groups_crossing_partitions"]
    assert not result["source_independence_established"]
    assert (
        not result["training_authorized"]
        and not result["training_executed"]
        and not result["model_invoked"]
    )


def test_intake_canonical_mutation_rejected(intake):
    altered = deepcopy(intake)
    altered["records"][0]["product_name"] = "different"
    with pytest.raises(ValueError, match="canonical public recall intake differs"):
        alloc.build_allocation(altered)
    altered = deepcopy(intake)
    altered["records"][0]["unexpected_field"] = None
    with pytest.raises(ValueError, match="canonical public recall intake differs"):
        alloc.build_allocation(altered)


def test_reproducibility_and_no_overwrite(result, tmp_path, monkeypatch):
    raw = alloc.OUTPUT.read_bytes()
    assert raw == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    target = tmp_path / "result.json"
    monkeypatch.setattr(alloc, "OUTPUT", target)
    monkeypatch.setattr(sys, "argv", ["allocate"])
    alloc.main()
    assert target.read_bytes() == raw
    with pytest.raises(FileExistsError):
        alloc.main()
    assert target.read_bytes() == raw
    monkeypatch.setattr(sys, "argv", ["allocate", "--check"])
    alloc.main()
    link = tmp_path / "link.json"
    link.symlink_to(target)
    monkeypatch.setattr(alloc, "OUTPUT", link)
    with pytest.raises(ValueError, match="public recall allocation differs"):
        alloc.main()


@pytest.mark.parametrize(
    "product,expected",
    [
        ("orally disintegrating tablets blister pack", "excluded_non_target_product_domain"),
        ("microwave popcorn", "excluded_non_target_product_domain"),
        ("oven gloves", "excluded_non_target_product_domain"),
        ("pure liquid paraffin lamp oil", "excluded_non_target_product_domain"),
        ("refrigerator magnets", "excluded_non_target_product_domain"),
        ("magnetic DIY balls magic cube", "excluded_non_target_product_domain"),
        ("speaker wall mounts", "excluded_non_target_product_domain"),
        ("glass whistle kettle", "excluded_passive_product_accessory"),
        ("French press coffee maker", "excluded_passive_product_accessory"),
        ("electric kettle", None),
        ("rechargeable smart phone battery case", None),
        (
            "replacement lower blade guards for electric miter saws",
            "excluded_passive_product_accessory",
        ),
        ("multivitamins tablets", "excluded_non_target_product_domain"),
        ("tablet computers", None),
        ("electric miter saws with blade guards", None),
    ],
)
def test_product_name_scope_guards_despite_upstream_hints(product, expected):
    assert alloc._scope_reason(_row("23-001", product=product)) == expected


@pytest.mark.parametrize(
    "product,scope,expected",
    [
        (" ", ("household_appliance",), "held_provenance_or_scope_review"),
        ("gas and electric ranges", ("household_appliance",), "held_provenance_or_scope_review"),
        ("electric and gas ranges", ("household_appliance",), "held_provenance_or_scope_review"),
        ("gas/electric ranges", ("household_appliance",), "held_provenance_or_scope_review"),
        ("electric/gas ranges", ("household_appliance",), "held_provenance_or_scope_review"),
        ("electric ranges", ("household_appliance",), "eligible_source_group_candidate"),
        (
            "replacement lower blade guards for electric saws",
            ("powered_tool",),
            "excluded_passive_product_accessory",
        ),
        ("vitamins (90 tablets)", ("personal_electronics",), "excluded_non_target_product_domain"),
        ("tablet computers", ("personal_electronics",), "eligible_source_group_candidate"),
        ("electric kettle", ("unknown_scope_enum",), "no_electric_device_scope_hint"),
    ],
)
def test_final_scope_dispositions(product, scope, expected):
    cid = "23-001"
    eligible, _, held, _, _, dispositions = alloc._group_records(
        [_row(cid, product=product, scope=scope)]
    )
    assert dispositions[cid] == expected
    assert (cid in eligible) == (expected == "eligible_source_group_candidate")
    assert (cid in held) == (expected == "held_provenance_or_scope_review")


def test_reviewed_official_notice_lineage_resolves_revision_and_holds_missing_link():
    old = _row("15-159", brand="Cree", product="LED T8 replacement lamps")
    new = _row("16-252", brand="Cree", product="LED lamps", revision=True)
    eligible, groups, held, edges, _, _ = alloc._group_records([old, new])
    assert groups["15-159"] == ["15-159", "16-252"]
    assert set(eligible) == {"15-159"} and not held
    reviewed = next(e for e in edges if e["evidence"] == "verified_official_notice_lineage")
    assert reviewed["left"] == "15-159" and reviewed["right"] == "16-252"
    assert reviewed["source_url"].startswith("https://www.cpsc.gov/Recalls/2016/")
    assert reviewed["prior_source_url"].startswith("https://www.cpsc.gov/Recalls/2015/")
    for only in ([old], [new]):
        eligible, _, held, _, _, _ = alloc._group_records(only)
        assert not eligible
        reason = next(iter(held.values()))["reasons"][0]
        assert reason["reason"] == "verified_related_notice_unavailable_or_excluded"


def test_actual_confirmed_cree_notices_cannot_cross_partitions(result):
    group = next(
        (members for members in result["hard_source_groups"].values() if "15-159" in members), []
    )
    assert {"15-159", "16-252"} <= set(group)
    selected = [
        g
        for g in result["selected_source_groups"]
        if set(g["source_notice_numbers"]) & {"15-159", "16-252"}
    ]
    assert len(selected) <= 1
    if selected:
        assert {"15-159", "16-252"} <= set(selected[0]["source_notice_numbers"])
