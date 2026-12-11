"""JSON-native input regressions for the future negation-scope adapter."""

from __future__ import annotations

import json
from collections import UserDict
from types import MappingProxyType

import pytest

from experiments.as_safety_v2.negation_scope_cohort import cohort, regression_cohort
from experiments.as_safety_v2.negation_scope_scoring import summarize as summarize_v1
from experiments.as_safety_v2.negation_scope_scoring_v2 import summarize
from scripts import run_as_safety_bulk_lattice_pair as base

RESULT = base.ROOT / "evals/structured_nlu/results/as-safety-negation-scope-development.v1.json"


@pytest.fixture(scope="module")
def actual():
    public = json.loads(RESULT.read_bytes())
    return (*cohort(), *regression_cohort()), public


def test_frozen_actual_summary_unchanged_through_adapter(actual):
    items, public = actual
    expected = public["summary"]
    assert base.bytes_json(summarize(items, public["rows"])) == base.bytes_json(expected)
    assert base.bytes_json(summarize_v1(items, public["rows"])) == base.bytes_json(expected)


@pytest.fixture
def records(actual):
    items, public = actual
    # Recreate plain JSON trees so test-only mutations cannot change fixtures.
    return json.loads(json.dumps(items)), json.loads(json.dumps(public["rows"]))


def _scope_row(rows):
    return next(row for row in rows if row["arm"] == "scope" and row["core"] and row["cues"])


@pytest.mark.parametrize("constructor", [MappingProxyType, UserDict])
@pytest.mark.parametrize("field", ["core", "cue"])
def test_nested_mapping_representation_rejected_before_composition(records, constructor, field):
    items, rows = records
    row = _scope_row(rows)
    if field == "core":
        row["core"] = constructor(row["core"])
    else:
        row["cues"][0] = constructor(row["cues"][0])
    # v1 span validation allowed Mapping but v1 composition requires dict.
    # The adapter has a single early rejection irrespective of later labels.
    with pytest.raises(ValueError, match=r"non-JSON-native value at rows\[\d+\]\.(core|cues\[0\])"):
        summarize(items, rows)


@pytest.mark.parametrize(
    "mutation,match",
    [
        ("row_proxy", r"rows\[0\] must be a native JSON object"),
        ("item_proxy", r"items\[0\] must be a native JSON object"),
        ("gold_proxy", r"non-JSON-native value at items\[0\]\.core_expected"),
        ("tuple", r"non-JSON-native value at items\[0\]\.coordinate"),
        ("key", r"non-JSON-native object key"),
        ("bytes", r"non-JSON-native value"),
        ("nan", r"nonfinite JSON number"),
        ("inf", r"nonfinite JSON number"),
        ("cycle", r"cyclic JSON value"),
    ],
)
def test_non_native_values_rejected(records, mutation, match):
    items, rows = records
    if mutation == "row_proxy":
        rows[0] = MappingProxyType(rows[0])
    elif mutation == "item_proxy":
        items[0] = MappingProxyType(items[0])
    elif mutation == "gold_proxy":
        items[0]["core_expected"] = MappingProxyType(items[0]["core_expected"])
    elif mutation == "tuple":
        items[0]["coordinate"] = tuple(items[0]["coordinate"])
    elif mutation == "key":
        rows[0]["extra"] = {1: "not a JSON key"}
    elif mutation == "bytes":
        rows[0]["extra"] = b"not JSON"
    elif mutation == "nan":
        rows[0]["elapsed_seconds"] = float("nan")
    elif mutation == "inf":
        rows[0]["elapsed_seconds"] = float("inf")
    elif mutation == "cycle":
        rows[0]["extra"] = rows[0]
    with pytest.raises(ValueError, match=match):
        summarize(items, rows)


def test_outer_tuple_supported_but_generator_rejected(actual):
    items, public = actual
    assert summarize(items, tuple(public["rows"])) == public["summary"]
    with pytest.raises(ValueError, match="rows must be a list or tuple"):
        summarize(items, iter(public["rows"]))
