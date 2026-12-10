"""Offline normalization of official CPSC recall metadata, not customer reports.

Retain bounded public product metadata and coarse screening hints. Full
descriptions, incident narratives, instructions and contacts are never exported.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from scripts.as_safety_training_artifact_io import publish_bytes

SOURCE_URL = "https://www.cpsc.gov/s3fs-public/recall-data/recalls_recall_listing.csv"
CSV_FIELDS = (
    "Recall Number",
    "Product Safety Warning Number",
    "Date",
    "Product Safety Warning Date",
    "Recall Heading",
    "Name of product",
    "Description",
    "Hazard Description",
    "Consumer Action",
    "Original Product Safety Warning Announcement",
    "Remedy Type",
    "Units",
    "Incidents",
    "Remedy",
    "Sold At Label",
    "Sold At",
    "Importers",
    "Manufacturers",
    "Distributors",
    "Manufactured In",
    "Custom Label",
    "Custom Field",
)
SELECTED_RAW_FIELDS = (
    "Recall Number",
    "Product Safety Warning Number",
    "Date",
    "Recall Heading",
    "Name of product",
    "Description",
    "Hazard Description",
)
MONTHS = dict(
    zip(
        (
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ),
        range(1, 13),
        strict=True,
    )
)
TITLE_MAX_CHARS, PRODUCT_MAX_CHARS, BRAND_MAX_CHARS, MODEL_MAX_COUNT = 240, 180, 80, 12
MAX_SOURCE_BYTES = 100_000_000

_SCOPE = {
    "household_appliance": r"\b(?:appliances?|refrigerators?|freezers?|dishwashers?|washing machines?|clothes dryers?|laundry dryers?|vacuum cleaners?|vacuums?|robot[ -]?vacuums?|coffee makers?|espresso machines?|toasters?|ovens?|microwaves?|blenders?|mixers?|pressure cookers?|air fryers?|cookers?|kettles?|steam irons?|water dispensers?|food processors?|electric blankets?|heating pads?|steamers?)\b",
    "personal_electronics": r"\b(?:cell phones?|mobile phones?|smartphones?|laptops?|notebook computers?|tablet computers?|tablets?|notebooks?|computers?|monitors?|headphones?|earbuds?|earphones?|smartwatches?|wearables?|hair dryers?|hairdryers?|hair stylers?|hair straighteners?|electric shavers?|electric toothbrushes?|digital cameras?|baby monitors?|speakers?)\b",
    "battery_charger": r"\b(?:power banks?|powerbanks?|battery packs?|rechargeable batter(?:y|ies)|battery chargers?|batter(?:y|ies) and chargers?|chargers?|charging stations?|charging docks?|power adapters?|ac adapters?|wall chargers?)\b",
    "lighting": r"\b(?:lamps?|lighting fixtures?|light fixtures?|light bulbs?|led lights?|flashlights?|lanterns?|ceiling lights?|night[ -]?lights?)\b",
    "powered_tool": r"\b(?:power tools?|cordless tools?|electric drills?|cordless drills?|power drills?|electric saws?|cordless saws?|electric sanders?|electric lawn mowers?|robotic lawn mowers?|powered garden tools?|electric trimmers?)\b",
    "climate_heating": r"\b(?:air conditioners?|heat pumps?|space heaters?|electric heaters?|heating pads?|heated blankets?|electric blankets?|ceiling fans?|portable fans?|stroller fans?|air purifiers?|dehumidifiers?|humidifiers?)\b",
    "other_electrical": r"\b(?:electric(?:al)?|electronic(?:s)?|powered|cordless|plug[ -]?in|power strips?|extension cords?|outlets?|surge protectors?|power supplies?|circuit breakers?|electrical cords?)\b",
}
_HAZARD = {
    "thermal_fire": r"\b(?:fires?|overheat(?:s|ed|ing)?|smoke|melt(?:s|ed|ing)?|scorch(?:ed|ing)?|excessive heat)\b",
    "electric_shock": r"\b(?:electric(?:al)? shocks?|electrocution|electrocut(?:e|ed|ion)|shock hazards?|shock\s+(?:and|or)\s+(?:fire|burn)\s+hazards?)\b",
    "mechanical_injury": r"\b(?:lacerations?|cuts?|impact(?: hazards?)?|break(?:s|ing|age)?|broken|crush(?:ing)?|pinch(?:ing)?|fall(?:ing|s)?|entrapment|amputation)\b",
    "liquid_leak": (
        r"\b(?:(?:water|coolant|liquid|fluid|oil|electrolyte)\s+"
        r"(?:(?:can|may|could|might|is|was)\s+)?(?:leaks?|leakage|leaking|spill(?:s|ed|ing)?)"
        r"|(?:leaks?|leakage|leaking|spill(?:s|ed|ing)?)\s+"
        r"(?:(?:of|the)\s+)?(?:water|coolant|liquid|fluid|oil|electrolyte))\b"
    ),
    "burn": r"\b(?:burns?|scald(?:s|ed|ing)?|burn hazards?)\b",
}
_OUT_OF_SCOPE = re.compile(
    r"\b(?:firearms?|guns?|ammunition|weapons?|fireworks?|explosives?|motorcycles?|motor vehicles?|pesticides?|chemicals?|medications?|supplements?)\b",
    re.IGNORECASE,
)
_MODEL = re.compile(
    r"\bmodels?(?:\s+(?:numbers?|nos?\.?))?\s*[:#]?\s+"
    r"(?P<codes>[A-Za-z0-9][A-Za-z0-9._/-]{1,31}(?![A-Za-z0-9._/-])"
    r"(?:\s*(?:,\s*(?:and\s+)?|\band\b\s+|\bor\b\s+|&\s*)"
    r"[A-Za-z0-9][A-Za-z0-9._/-]{1,31}(?![A-Za-z0-9._/-])){0,7})",
    re.IGNORECASE,
)
_REVISION = re.compile(
    r"\b(?:expand(?:s|ed|ing)?\s+(?:[\w-]+\s+){0,4}recall|reannounc(?:e|es|ed|ement)|reissu(?:e|es|ed)|previously recalled|previous recall|prior recall|earlier recall|recall expansion)\b",
    re.IGNORECASE,
)
_PREVIOUS = re.compile(
    r"\brecall\s+(?:notice\s+)?(?:number|no\.?)\s*[:#]?\s*([0-9]{2}\s*-\s*[0-9]{3}[A-Za-z]?)\b",
    re.IGNORECASE,
)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def normalize_notice_id(raw):
    """Normalize recognized IDs only, preserving zeros and legacy suffixes."""
    if type(raw) is not str:
        raise ValueError("recall notice ID must be text")
    match = re.fullmatch(r"([0-9]{2})(?:\s*-\s*)?([0-9]{3})([A-Za-z]?)", raw.strip())
    if not match:
        raise ValueError("malformed recall notice ID")
    return f"{match[1]}-{match[2]}{match[3].upper()}"


def parse_notice_date(raw):
    """Locale-independent strict English date conversion for this CSV."""
    if type(raw) is not str:
        raise ValueError("recall date must be text")
    match = re.fullmatch(r"([A-Za-z]+) ([0-9]{1,2}), ([0-9]{4})", raw.strip())
    if not match or match[1] not in MONTHS:
        raise ValueError("malformed recall date")
    return date(int(match[3]), MONTHS[match[1]], int(match[2]))


def _date_bound(raw):
    if raw is None:
        return None
    if type(raw) is date:
        return raw
    if type(raw) is str:
        result = date.fromisoformat(raw)
        if result.isoformat() != raw:
            raise ValueError("date bound must be ISO YYYY-MM-DD")
        return result
    raise ValueError("invalid date bound")


def _clean_metadata(raw, limit):
    text = unicodedata.normalize("NFC", html.unescape(raw))
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"https?://\S+|www\.\S+|\S+@\S+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b", " ", text)
    text = " ".join(text.split())
    return text[:limit], len(text) > limit


def _brand_prefix(title):
    match = re.match(r"(.{1,80}?)\s+Recalls?\b", title, re.IGNORECASE)
    return match[1].strip()[:BRAND_MAX_CHARS] if match else None


def _model_identifiers(text):
    result = []
    for match in _MODEL.finditer(text):
        codes = re.split(
            r"\s*,\s*(?:and\s+)?|\s+and\s+|\s+or\s+|\s*&\s*", match["codes"], flags=re.IGNORECASE
        )
        for raw in codes:
            code = raw.rstrip(".").upper()
            if (
                re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{1,31}", code)
                # Flattened HTML tables may concatenate header and cells.
                # Do not guess a model boundary from such an ambiguous token.
                and not code.startswith(("NUMBER", "MODEL", "SERIAL"))
                and re.search(r"[A-Z]", code)
                and re.search(r"[0-9]", code)
            ):
                if code not in result:
                    result.append(code)
                if len(result) == MODEL_MAX_COUNT:
                    return sorted(result)
    return sorted(result)


def _previous_notices(text, notice):
    return sorted(
        {
            normalize_notice_id(match[1])
            for match in _PREVIOUS.finditer(text)
            if normalize_notice_id(match[1]) != notice
        }
    )


def _normalize(row, ordinal):
    notice = normalize_notice_id(row["Recall Number"])
    when = parse_notice_date(row["Date"])
    title, title_truncated = _clean_metadata(row["Recall Heading"], TITLE_MAX_CHARS)
    product, product_truncated = _clean_metadata(row["Name of product"], PRODUCT_MAX_CHARS)
    if not (title or product):
        raise ValueError("missing recall product metadata")
    warning = row["Product Safety Warning Number"].strip()
    related_warning = normalize_notice_id(warning) if warning else None
    product_text = (
        re.split(r"\bDue to\b", title, maxsplit=1, flags=re.IGNORECASE)[0] + " " + product
    )
    excluded_scope = _OUT_OF_SCOPE.search(product_text) is not None
    scope = [
        name
        for name, pattern in _SCOPE.items()
        if not excluded_scope and re.search(pattern, product_text, re.IGNORECASE)
    ]
    hazard_text = f"{title} {row['Hazard Description']}"
    shock_text = re.sub(r"\bmechanical shock\b", "", hazard_text, flags=re.IGNORECASE)
    hazards = [
        name
        for name, pattern in _HAZARD.items()
        if re.search(
            pattern, shock_text if name == "electric_shock" else hazard_text, re.IGNORECASE
        )
    ]
    evidence = f"{title} {product} {row['Description']}"
    missing = [
        field
        for field, text in (
            ("title", title),
            ("product_name", product),
            ("hazard_description", row["Hazard Description"].strip()),
        )
        if not text
    ]
    return {
        "notice_number": notice,
        "source_family_id": f"CPSC-{notice}",
        "notice_date": when.isoformat(),
        "related_warning_number": related_warning,
        "title": title,
        "product_name": product,
        "title_truncated": title_truncated,
        "product_name_truncated": product_truncated,
        "missing_metadata_fields": missing,
        "brand_prefix": _brand_prefix(title),
        "model_identifiers": _model_identifiers(evidence) if scope else [],
        "previous_recall_numbers": _previous_notices(evidence, notice),
        "revision_hint": _REVISION.search(evidence) is not None,
        "scope_hints": scope,
        "hazard_hints": hazards,
        "source_row_ordinal": ordinal,
        "source_record_sha256": _sha(
            _canonical({field: row[field] for field in SELECTED_RAW_FIELDS})
        ),
        "source_parsed_row_sha256": _sha(_canonical(row)),
    }


def parse_csv(path, *, min_date=None, max_date=None):
    """Return deterministic normalized records and explicit row dispositions.

    Conflicting normalized IDs quarantine the whole duplicate group before
    date filtering. Equal selected-record hashes retain the first row.
    File hash identifies bytes; row hashes identify parsed field dictionaries.
    """
    earliest, latest = _date_bound(min_date), _date_bound(max_date)
    if earliest is not None and latest is not None and earliest > latest:
        raise ValueError("minimum date exceeds maximum date")
    path = Path(path)
    if path.is_symlink():
        raise ValueError("official CSV source must not be a symlink")
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("official CSV exceeds intake size limit")
    raw = path.read_bytes()
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("official CSV exceeds intake size limit")
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("official CSV must be UTF-8") from exc
    reader = csv.DictReader(io.StringIO(decoded, newline=""), strict=True)
    try:
        header = reader.fieldnames
    except csv.Error as exc:
        raise ValueError("official recall CSV header is malformed") from exc
    if header != list(CSV_FIELDS):
        raise ValueError("official recall CSV header differs")
    by_notice = defaultdict(list)
    invalid_notice_ids = set()
    dispositions = Counter()
    exclusions = []
    row_count = 0
    try:
        for ordinal, row in enumerate(reader, 1):
            row_count += 1
            if None in row or any(type(v) is not str for v in row.values()):
                malformed = {"source_row_ordinal": ordinal, "reason": "malformed_csv_row"}
                try:
                    identified = normalize_notice_id(row.get("Recall Number"))
                except ValueError:
                    pass
                else:
                    invalid_notice_ids.add(identified)
                    malformed["notice_number"] = identified
                exclusions.append(malformed)
                dispositions["malformed_csv_row"] += 1
                continue
            if not row["Recall Number"].strip():
                reason = (
                    "warning_only"
                    if row["Product Safety Warning Number"].strip()
                    else "missing_recall_notice_id"
                )
                exclusions.append({"source_row_ordinal": ordinal, "reason": reason})
                dispositions[reason] += 1
                continue
            try:
                normalized = _normalize(row, ordinal)
            except ValueError:
                invalid = {
                    "source_row_ordinal": ordinal,
                    "reason": "invalid_recall_metadata",
                    "source_parsed_row_sha256": _sha(_canonical(row)),
                }
                try:
                    identified = normalize_notice_id(row["Recall Number"])
                except ValueError:
                    pass
                else:
                    invalid_notice_ids.add(identified)
                    invalid["notice_number"] = identified
                exclusions.append(invalid)
                dispositions["invalid_recall_metadata"] += 1
                continue
            by_notice[normalized["notice_number"]].append(normalized)
    except csv.Error as exc:
        raise ValueError("official recall CSV structure is malformed") from exc
    if not row_count:
        raise ValueError("official recall CSV contains no data records")
    records = []
    for notice in sorted(by_notice):
        rows = by_notice[notice]
        selected_digests = {row["source_record_sha256"] for row in rows}
        if len(selected_digests) > 1 or notice in invalid_notice_ids:
            reason = "conflicting_notice_group"
            for row in rows:
                exclusions.append(
                    {
                        "source_row_ordinal": row["source_row_ordinal"],
                        "notice_number": notice,
                        "reason": reason,
                        "source_record_sha256": row["source_record_sha256"],
                        "source_parsed_row_sha256": row["source_parsed_row_sha256"],
                    }
                )
                dispositions["conflicting_notice_group"] += 1
            continue
        first, *duplicates = rows
        for row in duplicates:
            exclusions.append(
                {
                    "source_row_ordinal": row["source_row_ordinal"],
                    "notice_number": notice,
                    "reason": "duplicate_selected_raw_record",
                    "source_record_sha256": row["source_record_sha256"],
                    "source_parsed_row_sha256": row["source_parsed_row_sha256"],
                }
            )
            dispositions["duplicate_selected_raw_record"] += 1
        when = date.fromisoformat(first["notice_date"])
        if (earliest is not None and when < earliest) or (latest is not None and when > latest):
            dispositions["outside_requested_date_range"] += 1
        elif not first["scope_hints"]:
            dispositions["outside_product_scope"] += 1
        else:
            records.append(first)
            dispositions["scope_candidate_records"] += 1
    records.sort(key=lambda row: (row["notice_date"], row["notice_number"]))
    exclusions.sort(key=lambda row: row["source_row_ordinal"])
    count_only = (
        dispositions["outside_requested_date_range"] + dispositions["outside_product_scope"]
    )
    if (
        len(records) + len(exclusions) + count_only != row_count
        or sum(dispositions.values()) != row_count
    ):
        raise ValueError("official CSV row disposition coverage differs")
    return {
        "scope": "public_consumer_product_recall_metadata_intake_only",
        "source_url": SOURCE_URL,
        "source_csv_sha256": _sha(raw),
        "source_csv_bytes": len(raw),
        "source_csv_row_count": row_count,
        "source_hash_definitions": {
            "source_csv_sha256": "exact external file bytes",
            "source_record_sha256": "canonical JSON of original parsed selected metadata and description fields, not raw CSV row bytes",
            "source_parsed_row_sha256": "canonical JSON of original parsed entire CSV record, not raw CSV row bytes",
        },
        "date_range": {
            "minimum": earliest.isoformat() if earliest else None,
            "maximum": latest.isoformat() if latest else None,
        },
        "dispositions": dict(sorted(dispositions.items())),
        "normalized_recall_records_in_date_range": dispositions["scope_candidate_records"]
        + dispositions["outside_product_scope"],
        "scope_candidate_record_count": len(records),
        "count_only_exclusion_reasons": ["outside_requested_date_range", "outside_product_scope"],
        "records": records,
        "excluded_rows": exclusions,
        "scope_hints_are_labels": False,
        "hazard_hints_are_labels": False,
        "source_independence_established": False,
        "real_customer_utterances": False,
        "training_authorized": False,
        "model_invoked": False,
        "sealed_data_used": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-date")
    parser.add_argument("--max-date")
    args = parser.parse_args()
    report = parse_csv(args.csv, min_date=args.min_date, max_date=args.max_date)
    data = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    publish_bytes(args.output, data)
    print(
        json.dumps(
            {
                "sha256": _sha(data),
                "source_csv_sha256": report["source_csv_sha256"],
                "source_csv_row_count": report["source_csv_row_count"],
                "dispositions": report["dispositions"],
            }
        )
    )


if __name__ == "__main__":
    main()
