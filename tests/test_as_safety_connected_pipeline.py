"""Protect the conditional cascade's source boundary and conservative fallback."""

from kiwipiepy import Kiwi

from experiments import as_safety_connected_pipeline as pipeline
from experiments.as_safety_connected_pipeline_evaluation import evaluate

MESSAGE = "TV를 수리하려고요. TV의 단자에서 불꽃이 튀었어요."
TARGET = {"clause_index": 1, "quote": "TV"}
EVENT = {"clause_index": 2, "quote": "불꽃이 튀었어요"}


def test_multiple_sources_do_not_reach_relation_classifier(monkeypatch):
    monkeypatch.setattr(pipeline, "predict", lambda *args: "approve")

    def forbidden(*args):
        raise AssertionError("ambiguous source must not enter relation classifier")

    monkeypatch.setattr(pipeline, "decide", forbidden)
    result = pipeline.connected_event(MESSAGE, TARGET, EVENT, "observed", Kiwi())
    assert len(result.approved_candidates) > 1
    assert result.selected_source is None
    assert result.relation == "unknown"
    assert result.route == "confirming_safety_status"


def test_nonoccurring_skips_source_selection(monkeypatch):
    def forbidden(*args):
        raise AssertionError("nonoccurring event must skip selection")

    monkeypatch.setattr(pipeline, "predict", forbidden)
    result = pipeline.connected_event(MESSAGE, TARGET, EVENT, "nonoccurring", Kiwi())
    assert result.relation is None
    assert result.route == "collecting_service_request"


def test_es_connection_preserves_source_decisions_and_uncertain_fallback():
    result = evaluate()
    assert result["summary"]["source_exact_observed"] == 17
    assert result["summary"]["candidate_or_relation_errors"] == 0
    assert result["summary"]["oracle_gold_source_provided_exact"] == 1
    assert result["summary"]["oracle_gold_source_provided_total"] == 18
    assert result["summary"]["oracle_relation_exact_including_unresolved"] == 2
    by_event = {item["event"]: item for item in result["events"]}
    assert by_event["ES18-1"]["selected_source"] is None
    assert by_event["ES18-1"]["route"] == "confirming_safety_status"
    assert by_event["ES17-1"]["route"] == "confirming_safety_status"
