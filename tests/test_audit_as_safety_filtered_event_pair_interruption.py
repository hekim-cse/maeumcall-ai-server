import json
from pathlib import Path


def test_published_interruption_is_not_a_completed_run():
    root = Path(__file__).resolve().parents[1]
    result = json.loads(
        (
            root
            / "evals/structured_nlu/results/as-safety-filtered-event-pair-interrupted-development.v1.json"
        ).read_bytes()
    )
    assert result["scope"] == "interrupted_v1_prefix_only_no_final_attestation"
    assert result["termination"]["oom_killed"] and result["termination"]["exit_code"] == 137
    assert not result["final_attestation"]
    assert not result["summary"]["complete"]
    assert result["summary"]["valid_paired_cases"] == 18
    assert result["first_unrecorded_call"] == "ES19-all"
    assert len(result["rows"]) == 36
    assert all(r["contract_valid"] for r in result["rows"])
