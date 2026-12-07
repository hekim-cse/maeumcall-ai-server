import json

import pytest

from scripts import audit_as_safety_hazard_presence_projection as projection
from scripts import run_as_safety_inventory_selection as prior


def test_projection_evidence_requires_matching_file_hash(tmp_path):
    path = tmp_path / "ES01.json"
    path.write_text(json.dumps({"raw": "{}", "finish_reason": "stop", "transport_error": None}))
    assert projection._raw(tmp_path, "ES01", prior.sha(path)) == "{}"
    with pytest.raises(ValueError, match="raw evidence mismatch"):
        projection._raw(tmp_path, "ES01", "0" * 64)


def test_published_projection_counts_preserve_exact_hit():
    result = json.loads(
        (
            projection.RESULTS / "as-safety-hazard-presence-projection-development.v1.json"
        ).read_bytes()
    )
    summary = result["summary"]
    assert summary["all"]["selected"] == 106
    assert summary["union_projection"]["selected"] == 53
    assert summary["all"]["span_correct"] == summary["union_projection"]["span_correct"] == 1
    for mode in summary:
        assert (
            summary[mode]["wrong_span_selections"]
            == summary[mode]["selected"] - summary[mode]["span_correct"]
        )
        for key in summary[mode]:
            assert sum(row[mode][key] for row in result["rows"]) == summary[mode][key]
