"""Deterministic provisional source-campaign allocation for public recall metadata.

A recall notice is a source record, not a customer utterance or independent
physical incident. Group supported lineage before selection, quarantine
ambiguous revisions/families, and stratify by public hazard hints only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
from itertools import combinations
from pathlib import Path

from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evals/structured_nlu/results"
INPUT = RESULTS / "as-safety-public-recall-intake-development.v1.json"
OUTPUT = RESULTS / "as-safety-public-recall-allocation.v1.json"
INPUT_SHA256 = "74b6e9916125aa3ee68a445bfca6272aeb3ecd1d4041a054595f8743d50bf72c"
INPUT_CANONICAL_SHA256 = "ebeb7216f6dfac2aabfc88a660b7c9b5d55ea37230da01c2687749e4835f5c32"
DATE_MIN = "2015-01-01"
DATE_MAX = "2026-12-10"
SEED = "cpsc-notice-family-allocation-v1-2026-12-11"
TRAIN_TARGET = 140
VALIDATION_TARGET = 45
# Human-checked official relationship missed by the flattened CSV text: the
# 2016 notice explicitly includes replacement units provided under the earlier
# recall. This is source lineage, not an inferred product similarity.
VERIFIED_NOTICE_LINKS = (
    {
        "new_notice_number": "16-252",
        "prior_notice_number": "15-159",
        "source_url": "https://www.cpsc.gov/Recalls/2016/cree-recalls-led-t8-lamps",
        "prior_source_url": "https://www.cpsc.gov/Recalls/2015/Cree-Recalls-LED-Lamps",
        "evidence_summary": "The later official notice includes lamps supplied as replacements under the linked earlier notice.",
    },
)
# Existing pilot campaigns and known brand/product aliases. Brand-level
# matches are conservatively held, not asserted to be identical notices.
PRIOR_NOTICE_NUMBERS = frozenset(
    {
        "26-778",
        "25-191",
        "25-160",
        "25-466",
        "21-151",
        "27-113",
        "25-247",
        "26-685",
        "24-069",
        "26-595",
        "26-734",
        "21-005",
    }
)
PRIOR_BRAND_ALIASES = (
    "jkmax",
    "sensio",
    "nuby",
    "anker",
    "cove",
    "sonew",
    "sharkninja",
    "shark ninja",
    "shark",
    "ninja",
    "cooluli",
    "blendjet",
    "rowenta",
    "amana",
    "daikin",
    "harbor breeze",
    "hkc",
)
SCOPE_HINTS = {
    "household_appliance",
    "personal_electronics",
    "battery_charger",
    "lighting",
    "powered_tool",
    "climate_heating",
    "other_electrical",
}
# Scope is limited to repairable electric/device A/S products. The excluded
# product domains are not admitted merely because a notice mentions fire.
OUT_OF_SCOPE = re.compile(
    r"\b(?:bicycles?|bikes?|motorcycles?|scooters?|atvs?|utvs?|rovs?|vehicles?|"
    r"automotive|boats?|watercraft|trailers?|helmets?|tires?|tyres?|"
    r"golf cars?|golf carts?|skateboards?|caster boards?|hoverboards?|e?wagons?|commuters?|"
    r"segway|personal transporters?|monster trucks?|diving|dive computers?|hunting|decoys?|"
    r"firearms?|guns?|handguns?|rifles?|pistols?|ammunition|crossbows?|weapons?|"
    r"mattress(?:es)?|dressers?|beds?|bed\s*rails?|furnitur[e]?|recliners?|gliders?|height adjustable desks?|"
    r"apparel|clothing|pajamas?|jackets?|footwear|carpets?|rugs?|playsets?|toys?|"
    r"magnetic beads?|magnetic balls?|magnet balls?|magnetic stones?|refrigerator magnets?|"
    r"vaporizers?|roller shades?|roman shades?|sodium hydroxide|potassium hydroxide|chemical solvents?|"
    r"orally disintegrating|blister packs?|medications?|medicinal|supplements?|vitamins?|multivitamins?|"
    r"popcorn|oven gloves?|oven liners?|lamp oil|liquid paraffin|wall mounts?|"
    r"christmas trees?|accent tables?|dumbbells?|laser pointers?)\b"
)
# Gas-only combustion appliances are not assumed electric just because they
# contain an accessory. Electric-powered/dual-source units remain a human
# scope-review question, held by the conservative exclusion as well.
COMBUSTION_SCOPE = re.compile(
    r"\b(?:propane|kerosene|gas[- ]powered|gas burners?|gas boilers?|gas furnaces?|gas grills?|fuel containers?|gasoline|electric start)\b"
)
BRAND_NOISE = frozenset(
    {
        "recall",
        "recalls",
        "recalled",
        "company",
        "corporation",
        "corp",
        "inc",
        "llc",
        "ltd",
        "limited",
        "usa",
        "us",
        "u",
        "s",
    }
)
PRODUCT_NOISE = frozenset(
    {
        "and",
        "with",
        "for",
        "the",
        "a",
        "an",
        "model",
        "models",
        "number",
        "numbers",
        "recall",
        "recalls",
        "recalled",
        "units",
        "product",
        "products",
    }
)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _norm(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"[a-z0-9]+", value))


def _brand(row):
    return " ".join(
        word for word in _norm(row.get("brand_prefix") or "").split() if word not in BRAND_NOISE
    )


def _product(row):
    return " ".join(
        word for word in _norm(row["product_name"]).split() if word not in PRODUCT_NOISE
    )


def _model_ids(row):
    return {
        re.sub(r"[^a-z0-9]", "", _norm(model))
        for model in row.get("model_identifiers", [])
        if len(re.sub(r"[^a-z0-9]", "", _norm(model))) >= 4
    }


def _prior_brand_match(row):
    text = (
        " "
        + _norm(row["title"] + " " + row["product_name"] + " " + (row.get("brand_prefix") or ""))
        + " "
    )
    return sorted(alias for alias in PRIOR_BRAND_ALIASES if f" {_norm(alias)} " in text)


def _scope_reason(row):
    hints = set(row["scope_hints"])
    if not hints or not hints <= SCOPE_HINTS:
        return "no_electric_device_scope_hint"
    name = _norm(row["product_name"])
    if OUT_OF_SCOPE.search(name) or (
        re.search(r"\b(?:magnetic|magnet|magnets)\b", name)
        and re.search(r"\b(?:balls?|beads?|stones?|cubes?)\b", name)
    ):
        return "excluded_non_target_product_domain"
    if COMBUSTION_SCOPE.search(name):
        return "excluded_combustion_product_scope"
    # A phone case is a passive accessory unless the product metadata itself
    # indicates an electrical/battery function.
    if re.search(r"\b(?:iphone|phone|smartphone) cases?\b", name) and not re.search(
        r"\b(?:battery|charging|electric|electronic)\b", name
    ):
        return "excluded_passive_product_accessory"
    if re.search(r"^(?:replacement )?(?:lower |upper )?blade guards?\b", name):
        return "excluded_passive_product_accessory"
    if "french press" in name or (
        re.search(r"\bkettles?\b", name)
        and not re.search(r"\b(?:electric|electronic|corded|cordless)\b", name)
    ):
        return "excluded_passive_product_accessory"
    return None


def _components(ids, edges):
    parent = {cid: cid for cid in ids}

    def root(cid):
        while parent[cid] != cid:
            parent[cid] = parent[parent[cid]]
            cid = parent[cid]
        return cid

    for left, right in edges:
        a, b = root(left), root(right)
        if a != b:
            parent[max(a, b)] = min(a, b)
    groups = defaultdict(list)
    for cid in sorted(ids):
        groups[root(cid)].append(cid)
    return dict(sorted(groups.items()))


def _jaccard(left, right):
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _hazard_stratum(rows):
    hints = {hint for row in rows for hint in row["hazard_hints"] if hint != "other_or_unspecified"}
    # Fire/overheat and burns are often a single public hazard family.
    broad = set()
    if hints & {"thermal_fire", "burn"}:
        broad.add("thermal_burn_fire")
    if "electric_shock" in hints:
        broad.add("electrical_shock")
    if "mechanical_injury" in hints:
        broad.add("mechanical_injury")
    if "liquid_leak" in hints:
        broad.add("liquid_leak")
    if hints - {"thermal_fire", "burn", "electric_shock", "mechanical_injury", "liquid_leak"}:
        broad.add("other")
    if not broad:
        return "other_or_unspecified"
    return next(iter(broad)) if len(broad) == 1 else "multiple_hazard_families"


def _rank(group_id, stage):
    return _sha(f"{SEED}|{stage}|{group_id}".encode())


def _quotas(sizes, target):
    """Integer proportional largest-remainder quotas; never overdraw a stratum."""
    total = sum(sizes.values())
    target = min(target, total)
    if not total:
        return {}
    quotas = {key: target * value // total for key, value in sizes.items()}
    remaining = target - sum(quotas.values())
    order = sorted(sizes, key=lambda key: (-(target * sizes[key] % total), key))
    for key in order:
        if remaining == 0:
            break
        if quotas[key] < sizes[key]:
            quotas[key] += 1
            remaining -= 1
    if remaining or sum(quotas.values()) != target:
        raise ValueError("invalid proportional allocation")
    return quotas


def _allocate_groups(group_rows):
    strata = defaultdict(list)
    for gid, rows in group_rows.items():
        strata[_hazard_stratum(rows)].append(gid)
    sizes = {key: len(ids) for key, ids in strata.items()}
    total = min(TRAIN_TARGET + VALIDATION_TARGET, sum(sizes.values()))
    selected_quota = _quotas(sizes, total)
    selected_by_stratum = {}
    for key, ids in sorted(strata.items()):
        selected_by_stratum[key] = sorted(ids, key=lambda gid: (_rank(gid, "selection"), gid))[
            : selected_quota[key]
        ]
    selected_sizes = {key: len(ids) for key, ids in selected_by_stratum.items()}
    # Preserve target ratio if fewer groups than requested; no duplication
    # fills the deficit. The remaining selected groups go to training.
    val_target = min(
        VALIDATION_TARGET,
        (total * VALIDATION_TARGET + (TRAIN_TARGET + VALIDATION_TARGET) // 2)
        // (TRAIN_TARGET + VALIDATION_TARGET),
    )
    val_quota = _quotas(selected_sizes, val_target)
    train, val = [], []
    for key, ids in sorted(selected_by_stratum.items()):
        ranked = sorted(ids, key=lambda gid: (_rank(gid, "split"), gid))
        val.extend(ranked[: val_quota[key]])
        train.extend(ranked[val_quota[key] :])
    return (
        sorted(train),
        sorted(val),
        dict(sorted(sizes.items())),
        dict(sorted(selected_quota.items())),
        dict(sorted(val_quota.items())),
    )


def _group_records(records):
    """Build hard links from explicit record evidence and hold unresolved risks."""
    by_id = {row["notice_number"]: row for row in records}
    if len(by_id) != len(records):
        raise ValueError("duplicate normalized recall notice")
    dispositions = {}
    reasons = defaultdict(list)
    scoped = {}
    for row in sorted(records, key=lambda r: r["notice_number"]):
        cid = row["notice_number"]
        try:
            parsed_date = date.fromisoformat(row["notice_date"])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid intake notice date") from exc
        if (
            parsed_date.isoformat() != row["notice_date"]
            or not DATE_MIN <= row["notice_date"] <= DATE_MAX
        ):
            raise ValueError("intake record outside pinned date window")
        if cid in PRIOR_NOTICE_NUMBERS:
            dispositions[cid] = "excluded_prior_pilot_notice"
            continue
        scope = _scope_reason(row)
        if scope:
            dispositions[cid] = scope
            continue
        scoped[cid] = row
        if not _product(row):
            reasons[cid].append({"reason": "missing_product_name_for_scope_review"})
        if row.get("title_truncated") or row.get("product_name_truncated"):
            reasons[cid].append({"reason": "truncated_metadata_for_lineage_review"})
        if re.search(
            r"\b(?:gas(?: and)? electric|electric(?: and)? gas)\b", _norm(row["product_name"])
        ):
            reasons[cid].append({"reason": "dual_combustion_electric_scope_requires_review"})
        if not _brand(row):
            reasons[cid].append({"reason": "missing_issuer_hint_for_lineage_review"})
        if not row["hazard_hints"] and not any(
            word in _norm(row["title"]).split()
            for word in (
                "hazard",
                "hazards",
                "risk",
                "risks",
                "violate",
                "violation",
                "violates",
                "unsafe",
            )
        ):
            reasons[cid].append({"reason": "no_clear_public_hazard_hint_for_stratification_review"})
        aliases = _prior_brand_match(row)
        if aliases:
            reasons[cid].append({"reason": "possible_prior_pilot_brand_family", "matches": aliases})
    prior_rows = [by_id[cid] for cid in sorted(by_id) if cid in PRIOR_NOTICE_NUMBERS]
    for cid, row in scoped.items():
        for previous in prior_rows:
            shared_models = sorted(_model_ids(row) & _model_ids(previous))
            same_warning = bool(
                row.get("related_warning_number")
                and row.get("related_warning_number") == previous.get("related_warning_number")
            )
            same_brand_product = bool(
                _brand(row)
                and _brand(row) == _brand(previous)
                and _product(row) == _product(previous)
            )
            if shared_models or same_warning or same_brand_product:
                reasons[cid].append(
                    {
                        "reason": "possible_prior_pilot_record_relationship",
                        "prior_notice_number": previous["notice_number"],
                        "shared_model_identifiers": shared_models,
                        "same_linked_warning": same_warning,
                        "same_issuer_and_product_name_hint": same_brand_product,
                    }
                )
    hard_edges = []
    ambiguous = []
    verified_previous = defaultdict(set)
    for link in VERIFIED_NOTICE_LINKS:
        newer, earlier = link["new_notice_number"], link["prior_notice_number"]
        verified_previous[newer].add(earlier)
        present = {newer, earlier} & scoped.keys()
        if len(present) == 2:
            hard_edges.append(
                {
                    "left": min(newer, earlier),
                    "right": max(newer, earlier),
                    "evidence": "verified_official_notice_lineage",
                    "source_url": link["source_url"],
                    "prior_source_url": link["prior_source_url"],
                    "evidence_summary": link["evidence_summary"],
                }
            )
        elif present:
            cid = next(iter(present))
            reasons[cid].append(
                {
                    "reason": "verified_related_notice_unavailable_or_excluded",
                    "linked_notice_number": earlier if cid == newer else newer,
                }
            )
    # Explicit linked recall number is an actual record-level relationship.
    for cid, row in scoped.items():
        refs = sorted(set(row.get("previous_recall_numbers", [])) - {cid})
        for previous in refs:
            if previous in scoped:
                hard_edges.append(
                    {
                        "left": min(cid, previous),
                        "right": max(cid, previous),
                        "evidence": "explicit_previous_recall_number",
                    }
                )
            else:
                reasons[cid].append(
                    {
                        "reason": "linked_notice_unavailable_or_excluded",
                        "linked_notice_number": previous,
                    }
                )
        if row.get("revision_hint") and not refs and not verified_previous[cid]:
            reasons[cid].append({"reason": "revision_hint_without_explicit_link"})
    # Same explicit warning linkage is supporting campaign family evidence.
    by_warning = defaultdict(list)
    by_brand_model = defaultdict(list)
    by_brand_product = defaultdict(list)
    by_model = defaultdict(list)
    by_brand = defaultdict(list)
    for cid, row in scoped.items():
        brand = _brand(row)
        models = _model_ids(row)
        product_name = _product(row)
        if row.get("related_warning_number"):
            by_warning[row["related_warning_number"]].append(cid)
        if brand:
            by_brand[brand].append(cid)
            if product_name:
                by_brand_product[(brand, product_name)].append(cid)
            for model in models:
                by_brand_model[(brand, model)].append(cid)
        for model in models:
            by_model[model].append(cid)
    for groups, evidence in (
        (by_warning, "same_linked_warning_number"),
        (by_brand_model, "same_explicit_model_and_issuer_hint"),
        (by_brand_product, "same_issuer_hint_and_normalized_product_name_conservative_group"),
    ):
        for members in groups.values():
            for left, right in zip(sorted(members), sorted(members)[1:], strict=False):
                hard_edges.append({"left": left, "right": right, "evidence": evidence})
    # Ambiguous shared model across issuer hints or highly similar product
    # names within one issuer are review flags, not asserted lineage.
    for model, members in by_model.items():
        for left, right in combinations(sorted(set(members)), 2):
            if _brand(scoped[left]) != _brand(scoped[right]) or not _brand(scoped[left]):
                ambiguous.append(
                    {
                        "left": left,
                        "right": right,
                        "evidence": "same_model_identifier_without_matching_issuer",
                        "model_hint": model,
                    }
                )
    for members in by_brand.values():
        for left, right in combinations(sorted(members), 2):
            left_row, right_row = scoped[left], scoped[right]
            lp, rp = set(_product(left_row).split()), set(_product(right_row).split())
            if (
                lp
                and rp
                and lp != rp
                and _jaccard(lp, rp) >= 0.70
                and not (_model_ids(left_row) & _model_ids(right_row))
            ):
                ambiguous.append(
                    {
                        "left": left,
                        "right": right,
                        "evidence": "similar_product_name_same_issuer_without_model_confirmation",
                    }
                )
    hard_edges = [
        dict(items) for items in sorted(set(tuple(sorted(edge.items())) for edge in hard_edges))
    ]
    ambiguous = [
        dict(items) for items in sorted(set(tuple(sorted(edge.items())) for edge in ambiguous))
    ]
    hard_groups = _components(scoped, [(edge["left"], edge["right"]) for edge in hard_edges])
    group_of = {cid: gid for gid, members in hard_groups.items() for cid in members}
    flags = []
    for edge in ambiguous:
        left, right = edge["left"], edge["right"]
        if group_of[left] == group_of[right]:
            continue
        reasons[left].append(
            {
                "reason": "ambiguous_family_overlap",
                "other_notice": right,
                "evidence": edge["evidence"],
            }
        )
        reasons[right].append(
            {
                "reason": "ambiguous_family_overlap",
                "other_notice": left,
                "evidence": edge["evidence"],
            }
        )
        flags.append(edge)
    group_rows = {}
    held_groups = {}
    for gid, members in hard_groups.items():
        group_reasons = [
            {"notice_number": cid, **reason} for cid in members for reason in reasons[cid]
        ]
        if group_reasons:
            held_groups[gid] = {"notice_numbers": members, "reasons": group_reasons}
            for cid in members:
                dispositions[cid] = "held_provenance_or_scope_review"
        else:
            group_rows[gid] = [scoped[cid] for cid in members]
            for cid in members:
                dispositions[cid] = "eligible_source_group_candidate"
    return group_rows, hard_groups, held_groups, hard_edges, flags, dispositions


def _safe_notice(row):
    return {
        key: deepcopy(row[key])
        for key in (
            "notice_number",
            "notice_date",
            "title",
            "product_name",
            "scope_hints",
            "hazard_hints",
            "source_record_sha256",
            "source_family_id",
            "brand_prefix",
            "model_identifiers",
        )
    }


def build_allocation(intake):
    if _sha(_canonical(intake)) != INPUT_CANONICAL_SHA256:
        raise ValueError("canonical public recall intake differs")
    records = intake["records"]
    group_rows, hard_groups, held_groups, hard_edges, ambiguous_edges, dispositions = (
        _group_records(records)
    )
    train, val, sizes, selection_quotas, val_quotas = _allocate_groups(group_rows)
    if set(train) & set(val):
        raise ValueError("source group crosses allocation")
    selected = set(train) | set(val)
    selected_rows = []
    for gid in sorted(selected):
        rows = group_rows[gid]
        selected_rows.append(
            {
                "source_campaign_group_id": f"CPSC-GROUP-{gid}",
                "assigned_intent": "train" if gid in train else "validation",
                "hazard_hint_stratum": _hazard_stratum(rows),
                "source_notice_numbers": sorted(row["notice_number"] for row in rows),
                "source_notice_records": [
                    _safe_notice(row) for row in sorted(rows, key=lambda r: r["notice_number"])
                ],
                "representative_notice_number": min(row["notice_number"] for row in rows),
                "source_group_review_status": "provisional_metadata_candidate_not_independent",
            }
        )
    split_hazards = {
        name: dict(sorted(Counter(_hazard_stratum(group_rows[gid]) for gid in gids).items()))
        for name, gids in (("train", train), ("validation", val))
    }
    split_products = {
        name: dict(
            sorted(
                Counter(
                    hint
                    for gid in gids
                    for hint in {h for row in group_rows[gid] for h in row["scope_hints"]}
                ).items()
            )
        )
        for name, gids in (("train", train), ("validation", val))
    }
    selected_notices = [row for gid in selected for row in group_rows[gid]]
    return {
        "scope": "public_recall_source_metadata_provisional_intake_allocation_only",
        "input_normalized_sha256": INPUT_SHA256,
        "policy": {
            "date_min": DATE_MIN,
            "date_max": DATE_MAX,
            "seed": SEED,
            "train_target_source_groups": TRAIN_TARGET,
            "validation_target_source_groups": VALIDATION_TARGET,
            "stratum": "broad_public_hazard_hints_not_occurrence_or_gold_labels",
            "source_record_scope": "repairable consumer electric/device A/S product hint; exclusions are conservative",
            "same_issuer_product_name_link_not_verified_independent_incident": True,
            "scope_hint_false_positive_guard": "general product-domain/passive-accessory exclusions refined from metadata-only audit before final allocation; no labels or model outcomes consulted",
            "scope_holding_policy": "missing product/issuer, truncated metadata, dual combustion-electric scope, unresolved hazard evidence, prior campaign links, unresolved revisions or family ambiguity are held",
            "modelless_notice_policy": "clear issuer and product hints may remain source candidates if no ambiguous relationship found; absence of model evidence is not independence proof",
        },
        "prior_pilot_notice_numbers_excluded": sorted(PRIOR_NOTICE_NUMBERS),
        "prior_pilot_exact_notices_found": sorted(set(dispositions) & PRIOR_NOTICE_NUMBERS),
        "prior_pilot_exact_notices_absent_from_intake": sorted(
            PRIOR_NOTICE_NUMBERS - set(dispositions)
        ),
        "source_record_disposition_counts": dict(sorted(Counter(dispositions.values()).items())),
        "record_dispositions_by_notice": dict(sorted(dispositions.items())),
        "allocation_input_record_count": len(records),
        "input_scope": "scoped_normalized_metadata_only; upstream exclusions are in the pinned intake artifact",
        "upstream_intake_summary": {
            "source_csv_row_count": intake["source_csv_row_count"],
            "normalized_recall_records_in_date_range": intake[
                "normalized_recall_records_in_date_range"
            ],
            "scope_candidate_record_count": intake["scope_candidate_record_count"],
            "dispositions": deepcopy(intake["dispositions"]),
            "count_only_exclusion_reasons": deepcopy(intake["count_only_exclusion_reasons"]),
        },
        "source_csv_sha256": intake.get("source_csv_sha256", intake.get("source_sha256")),
        "hard_source_groups": hard_groups,
        "held_source_groups": held_groups,
        "hard_lineage_edges": hard_edges,
        "verified_official_notice_lineage_records": deepcopy(list(VERIFIED_NOTICE_LINKS)),
        "ambiguous_family_review_edges": ambiguous_edges,
        "eligible_source_group_count": len(group_rows),
        "actual_intake_notice_date_range": [
            min(row["notice_date"] for row in records),
            max(row["notice_date"] for row in records),
        ]
        if records
        else None,
        "selected_source_notice_count": len(selected_notices),
        "selected_notice_records_missing_model_hint": sum(
            not _model_ids(row) for row in selected_notices
        ),
        "selected_notice_records_missing_issuer_hint": sum(
            not _brand(row) for row in selected_notices
        ),
        "selected_product_scope_group_counts_by_intent_multilabel": split_products,
        "selected_hazard_group_counts_by_intent": split_hazards,
        "eligible_hazard_strata_without_training_selection": sorted(
            set(sizes) - set(split_hazards["train"])
        ),
        "eligible_hazard_strata_without_validation_selection": sorted(
            set(sizes) - set(split_hazards["validation"])
        ),
        "eligible_strata_counts": sizes,
        "selected_strata_quotas": selection_quotas,
        "validation_strata_quotas": val_quotas,
        "selected_source_groups": selected_rows,
        "selected_train_source_group_ids": [f"CPSC-GROUP-{gid}" for gid in train],
        "selected_validation_source_group_ids": [f"CPSC-GROUP-{gid}" for gid in val],
        "selected_representative_notice_policy": "lexicographically_smallest_notice_number_for_index_only_entire_group_kept_together",
        "source_candidate_metadata_requires_human_scope_and_lineage_review": True,
        "train_source_group_count": len(train),
        "validation_source_group_count": len(val),
        "train_source_group_shortfall": TRAIN_TARGET - len(train),
        "validation_source_group_shortfall": VALIDATION_TARGET - len(val),
        "source_groups_crossing_partitions": 0,
        "source_independence_established": False,
        "same_hazard_or_product_is_not_independent_duplicate_proof": True,
        "real_customer_utterances": False,
        "new_utterances_written": 0,
        "training_authorized": False,
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
    }


def load_input(path=INPUT):
    if path.is_symlink():
        raise ValueError("public recall intake must not be symlink")
    raw = path.read_bytes()
    if _sha(raw) != INPUT_SHA256:
        raise ValueError("public recall intake hash differs")
    return json.loads(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_allocation(load_input()), ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("public recall allocation differs")
    else:
        publish_bytes(OUTPUT, data)
    print(_sha(data))


if __name__ == "__main__":
    main()
