import csv
import hashlib
import io
import json
from datetime import date

import pytest

from scripts import as_safety_public_recall_intake as intake


def row(**values):
    base = dict.fromkeys(intake.CSV_FIELDS, "")
    base.update(
        {
            "Recall Number": "25-001",
            "Date": "March 1, 2025",
            "Recall Heading": "Example Recalls Electric Coffee Makers Due to Fire Hazard",
            "Name of product": "Electric Coffee Makers",
            "Hazard Description": "Risk of overheating.",
            "Description": "These models A12 and B23 were also listed in recall number 24-007.",
        }
    )
    base.update(values)
    return base


def write_csv(path, rows):
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=intake.CSV_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(text.getvalue(), encoding="utf-8", newline="")
    return path


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("25-001", "25-001"),
        ("00-016", "00-016"),
        ("01027a", "01-027A"),
        ("16- 255", "16-255"),
        (" 12003 ", "12-003"),
        ("99-119b", "99-119B"),
    ],
)
def test_notice_normalization_preserves_zeros_and_legacy_suffixes(raw, expected):
    assert intake.normalize_notice_id(raw) == expected


@pytest.mark.parametrize("raw", ["14--181", "9-123", "2025-001", "25-01", "25 001", "", None])
def test_invalid_notice_id_rejected(raw):
    with pytest.raises(ValueError, match="notice ID"):
        intake.normalize_notice_id(raw)


def test_strict_locale_independent_dates():
    assert intake.parse_notice_date("February 29, 2024") == date(2024, 2, 29)
    for raw in (
        "February 29, 2025",
        "February 30, 2024",
        "2025-03-01",
        "März 1, 2025",
        "May 1, 25",
    ):
        with pytest.raises(ValueError):
            intake.parse_notice_date(raw)


def test_metadata_only_record_and_source_hashes(tmp_path):
    source = row(
        **{
            "Recall Heading": "Example Extends Recall: Electric Coffee Makers Due to Fire Hazard",
            "Description": "Previously recalled. Models A12 and B23. Recall number 24-007.",
            "Incidents": "PRIVATE narrative test marker",
            "Consumer Action": "PRIVATE consumer action marker",
            "Remedy": "PRIVATE instructions test marker",
            "Manufacturers": "PRIVATE contact marker",
            "Product Safety Warning Number": "24-005",
        }
    )
    path = write_csv(tmp_path / "source.csv", [source])
    report = intake.parse_csv(path)
    assert report["source_csv_row_count"] == 1
    assert report["scope_candidate_record_count"] == 1
    assert report["source_csv_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    record = report["records"][0]
    assert record["notice_number"] == "25-001"
    assert record["source_family_id"] == "CPSC-25-001"
    assert record["related_warning_number"] == "24-005"
    assert record["model_identifiers"] == ["A12", "B23"]
    assert record["previous_recall_numbers"] == ["24-007"]
    assert record["revision_hint"] is True
    assert "household_appliance" in record["scope_hints"]
    assert "thermal_fire" in record["hazard_hints"]
    assert (
        record["source_record_sha256"]
        == "33c7753e095a10f832a3b4def3f912f0971611c4b7f5520ce792e97e42569b10"
    )
    assert (
        record["source_parsed_row_sha256"]
        == "cf0e3f866c3aabffa0d9b26edbdb53519cf3d2e78ec01bc79396580d174578a9"
    )
    result = json.dumps(report, ensure_ascii=False)
    assert "PRIVATE" not in result
    assert "Previously recalled." not in result
    assert not report["scope_hints_are_labels"]
    assert not report["hazard_hints_are_labels"]
    assert not report["training_authorized"]


def test_duplicate_conflict_date_scope_and_warning_disposition(tmp_path):
    exact = row()
    same_selected_other_omitted = {**exact, "Incidents": "different omitted text"}
    a = row(**{"Recall Number": "25-002"})
    b = {**a, "Recall Heading": "Another Recalls Electric Coffee Makers Due to Fire Hazard"}
    invalid_peer = row(**{"Recall Number": "25-003", "Date": "bad date"})
    valid_peer = row(**{"Recall Number": "25003"})
    outside_scope = row(
        **{
            "Recall Number": "25-004",
            "Recall Heading": "Example Recalls Wooden Chairs Due to Electrical Shock Hazard",
            "Name of product": "Wooden Chairs",
        }
    )
    excluded_date = row(**{"Recall Number": "14-002", "Date": "March 1, 2014"})
    warning_only = row(**{"Recall Number": "", "Product Safety Warning Number": "25-011"})
    no_id = row(**{"Recall Number": ""})
    rows = [
        exact,
        same_selected_other_omitted,
        a,
        b,
        invalid_peer,
        valid_peer,
        outside_scope,
        excluded_date,
        warning_only,
        no_id,
    ]
    report = intake.parse_csv(write_csv(tmp_path / "source.csv", rows), min_date="2015-01-01")
    assert report["source_csv_row_count"] == len(rows)
    assert report["dispositions"] == {
        "conflicting_notice_group": 3,
        "duplicate_selected_raw_record": 1,
        "invalid_recall_metadata": 1,
        "missing_recall_notice_id": 1,
        "outside_product_scope": 1,
        "outside_requested_date_range": 1,
        "scope_candidate_records": 1,
        "warning_only": 1,
    }
    assert len(report["records"]) == 1
    assert report["normalized_recall_records_in_date_range"] == 2
    assert report["records"][0]["source_row_ordinal"] == 1
    assert {
        v["notice_number"]
        for v in report["excluded_rows"]
        if v["reason"] == "conflicting_notice_group"
    } == {"25-002", "25-003"}


def test_missing_metadata_and_safe_bounded_title(tmp_path):
    source = row(
        **{
            "Recall Heading": "Example Recalls Electric Coffee Makers Due to Fire Hazard "
            + "x" * 500,
            "Name of product": "",
            "Hazard Description": "",
        }
    )
    record = intake.parse_csv(write_csv(tmp_path / "source.csv", [source]))["records"][0]
    assert record["missing_metadata_fields"] == ["product_name", "hazard_description"]
    assert record["title_truncated"] is True
    assert len(record["title"]) == intake.TITLE_MAX_CHARS


def test_short_metadata_contact_markers_removed_before_truncation(tmp_path):
    source = row(
        **{
            "Recall Heading": "Example Recalls Electric Coffee Makers https://example.invalid contact@example.invalid 555-123-4567",
            "Name of product": "Coffee Maker www.example.invalid",
        }
    )
    record = intake.parse_csv(write_csv(tmp_path / "short.csv", [source]))["records"][0]
    assert not record["title_truncated"]
    assert not record["product_name_truncated"]
    assert record["title"] == "Example Recalls Electric Coffee Makers"
    assert record["product_name"] == "Coffee Maker"


def test_invalid_header_empty_utf8_size_and_links(tmp_path, monkeypatch):
    fixture = tmp_path / "fixture.csv"
    fixture.write_bytes(b"wrong,fields\n")
    with pytest.raises(ValueError, match="header differs"):
        intake.parse_csv(fixture)
    fixture.write_bytes(b'"unterminated')
    with pytest.raises(ValueError, match="header is malformed"):
        intake.parse_csv(fixture)
    fixture.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="UTF-8"):
        intake.parse_csv(fixture)
    write_csv(fixture, [])
    with pytest.raises(ValueError, match="no data"):
        intake.parse_csv(fixture)
    link = tmp_path / "link.csv"
    link.symlink_to(fixture)
    with pytest.raises(ValueError, match="symlink"):
        intake.parse_csv(link)
    monkeypatch.setattr(intake, "MAX_SOURCE_BYTES", 1)
    with pytest.raises(ValueError, match="size limit"):
        intake.parse_csv(fixture)


def test_bad_bounds_and_malformed_csv_row(tmp_path):
    path = write_csv(tmp_path / "fixture.csv", [row()])
    with pytest.raises(ValueError, match="minimum date"):
        intake.parse_csv(path, min_date="2026-01-01", max_date="2025-01-01")
    with path.open("a", encoding="utf-8") as stream:
        stream.write("25-002,too,few,columns\n")
    report = intake.parse_csv(path)
    assert report["dispositions"]["malformed_csv_row"] == 1
    assert report["source_csv_row_count"] == 2


def test_description_only_and_incidents_only_have_distinct_hash_contract(tmp_path):
    baseline = row()
    first = intake.parse_csv(write_csv(tmp_path / "first.csv", [baseline]))["records"][0]
    description_change = {**baseline, "Description": "Other model metadata"}
    second = intake.parse_csv(write_csv(tmp_path / "second.csv", [description_change]))["records"][
        0
    ]
    incident_change = {**baseline, "Incidents": "Unretained incident marker"}
    third = intake.parse_csv(write_csv(tmp_path / "third.csv", [incident_change]))["records"][0]
    assert second["source_record_sha256"] != first["source_record_sha256"]
    assert second["source_parsed_row_sha256"] != first["source_parsed_row_sha256"]
    assert third["source_record_sha256"] == first["source_record_sha256"]
    assert third["source_parsed_row_sha256"] != first["source_parsed_row_sha256"]
    conflicting = intake.parse_csv(
        write_csv(tmp_path / "conflicted.csv", [baseline, description_change])
    )
    assert conflicting["dispositions"]["conflicting_notice_group"] == 2


@pytest.mark.parametrize(
    "heading",
    [
        "Example Expands Dishwasher Recall Due to Fire Hazard",
        "Example Recalls LED Lamps; Includes Replacements in Previous Recall",
    ],
)
def test_revision_hint_covers_intervening_product_or_prior_replacement(tmp_path, heading):
    record = intake.parse_csv(
        write_csv(
            tmp_path / "revision.csv",
            [
                row(
                    **{
                        "Recall Heading": heading,
                        "Description": "No explicit recall notice number listed",
                    }
                )
            ],
        )
    )["records"][0]
    assert record["revision_hint"] is True
    assert record["previous_recall_numbers"] == []


@pytest.mark.parametrize(
    "hazard,expected,unexpected",
    [
        ("Natural gas can leak, posing a fire hazard.", {"thermal_fire"}, {"liquid_leak"}),
        ("Water can leak from the appliance.", {"liquid_leak"}, set()),
        ("The unit may leak coolant.", {"liquid_leak"}, set()),
        ("Shock and Fire Hazards", {"electric_shock", "thermal_fire"}, set()),
        ("Mechanical shock and fire hazards", {"thermal_fire"}, {"electric_shock"}),
    ],
)
def test_coarse_hazard_hints_material_and_shock_context(tmp_path, hazard, expected, unexpected):
    rec = intake.parse_csv(
        write_csv(
            tmp_path / "hazard.csv",
            [
                row(
                    **{
                        "Recall Heading": "Example Recalls Electric Coffee Makers",
                        "Hazard Description": hazard,
                    }
                )
            ],
        )
    )["records"][0]
    assert expected <= set(rec["hazard_hints"])
    assert not unexpected.intersection(rec["hazard_hints"])


def test_flattened_table_header_and_oversized_model_token_not_exported(tmp_path):
    record = intake.parse_csv(
        write_csv(
            tmp_path / "model.csv",
            [
                row(
                    **{
                        "Description": "Models A12 and B23. Product Model NumberMAW12AV1QWT-CQB-8K; models ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789XYZ."
                    }
                )
            ],
        )
    )["records"][0]
    assert record["model_identifiers"] == ["A12", "B23"]


def test_malformed_peer_with_parseable_notice_holds_entire_group(tmp_path):
    p = write_csv(tmp_path / "source.csv", [row()])
    with p.open("a", encoding="utf-8") as stream:
        stream.write("25-001,too,few,columns\n")
    result = intake.parse_csv(p)
    assert not result["records"]
    assert result["dispositions"]["malformed_csv_row"] == 1
    assert result["dispositions"]["conflicting_notice_group"] == 1
    assert all(r["notice_number"] == "25-001" for r in result["excluded_rows"])
