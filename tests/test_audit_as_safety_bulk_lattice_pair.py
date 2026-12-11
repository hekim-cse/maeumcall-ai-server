"""Offline public-record regression and synthetic private response verification."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import audit_as_safety_bulk_lattice_pair as audit
from scripts import run_as_safety_bulk_lattice_pair as runner


@pytest.fixture(scope="module")
def context():
    return audit._context()


def public_result(context, count=2, *, model="kanana"):
    protocol_sha, _, _, _, _, specs = context
    rows = [
        {
            **spec,
            "contract_valid": True,
            "error": None,
            "overflow": False,
            "predictions": [],
            "latency_ms": 12.0,
            "raw_sha256": f"{i:064x}",
            "finish_reason": "stop",
            "transport_error": None,
        }
        for i, spec in enumerate(specs[:count], 1)
    ]
    return {
        "scope": audit.SCOPE,
        "model_name": model,
        "model_sha256": runner.MODELS[model],
        "protocol_sha256": protocol_sha,
        "runtime_final_attested": count == len(specs),
        "complete": count == len(specs),
        "attempted_calls": count,
        "planned_calls": len(specs),
        "rows": rows,
        "training_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def test_partial_prefix_and_full_protocol_consistent(context):
    protocol_sha, cases, subsets, semantic, allowed, specs = context
    assert len(cases) == len(subsets) == 36 and len(semantic) == 24
    assert len(specs) == 72
    assert (
        sum(
            specs[i]["request_sha256"] == specs[i + 1]["request_sha256"]
            for i in range(0, len(specs), 2)
        )
        == 24
    )
    assert all(allowed["v2"][cid][: len(old)] == old for cid, old in allowed["v1"].items())
    for n in (0, 1, 2, 71, 72):
        assert audit._verify_public(public_result(context, n), protocol_sha, specs) == "kanana"


@pytest.mark.parametrize(
    "field,value",
    [
        ("scope", "unknown"),
        ("model_sha256", "0" * 64),
        ("protocol_sha256", "0" * 64),
        ("attempted_calls", 3),
        ("planned_calls", 2),
        ("runtime_final_attested", True),
        ("complete", True),
        ("training_executed", True),
        ("sealed_data_used", True),
    ],
)
def test_bad_header_rejected(context, field, value):
    protocol_sha, *_, specs = context
    public = public_result(context)
    public[field] = value
    # Attestation of a partial attempted prefix is allowed after a fatal
    # transport error, but not a claim of complete.
    if field == "runtime_final_attested":
        public["complete"] = True
    with pytest.raises(ValueError, match="public result"):
        audit._verify_public(public, protocol_sha, specs)


def test_order_request_digest_and_terminal_transport_rejected(context):
    protocol_sha, *_, specs = context
    public = public_result(context, 4)
    changed = deepcopy(public)
    changed["rows"][0], changed["rows"][1] = changed["rows"][1], changed["rows"][0]
    with pytest.raises(ValueError, match="row/order"):
        audit._verify_public(changed, protocol_sha, specs)
    changed = deepcopy(public)
    changed["rows"][0]["request_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="row/order"):
        audit._verify_public(changed, protocol_sha, specs)
    changed = deepcopy(public)
    changed["rows"][0].update(
        contract_valid=False,
        overflow=None,
        error="transport:timeout",
        finish_reason="transport_error",
        transport_error="timeout",
    )
    with pytest.raises(ValueError, match="continues beyond fatal"):
        audit._verify_public(changed, protocol_sha, specs)
    changed = deepcopy(public)
    changed["rows"][0].update(
        contract_valid=False, overflow=None, error="finish_reason:length", finish_reason="stop"
    )
    with pytest.raises(ValueError, match="contract failure status"):
        audit._verify_public(changed, protocol_sha, specs)


def test_public_only_partial_aggregate_and_allowlist(context, tmp_path):
    public = public_result(context, 3)
    path = tmp_path / "public.json"
    path.write_bytes(runner.bytes_json(public))
    result = audit.build([path])
    model = result["models"]["kanana"]
    assert model["public_protocol_contract_verified"]
    assert not model["private_raw_replay_verified"]
    assert model["private_raw_geometry_diagnostic"] is None
    assert result["unattempted_calls_not_synthesized"]
    bad = deepcopy(public)
    bad["rows"][0]["predictions"] = [
        {"clause_index": 100, "start": 0, "end": 1, "occurrence": "observed"}
    ]
    path.write_bytes(runner.bytes_json(bad))
    with pytest.raises(ValueError, match="coordinate"):
        audit.build([path])


def test_private_replay_and_content_geometry_without_request_calls(context, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("no model call allowed")

    monkeypatch.setattr(runner, "post_json_completion", forbidden)
    protocol_sha, _, _, _, _, _ = context
    model = "kanana"
    directory = tmp_path / "raw"
    directory.mkdir(mode=0o700)
    state = {"container_id": "synthetic", "started_at": "synthetic", "restart_count": 0}
    runner._private_write(
        directory,
        "start.json",
        {
            "protocol_sha256": protocol_sha,
            "model_name": model,
            "model_sha256": runner.MODELS[model],
            "runtime": state,
        },
    )
    runner._private_write(
        directory,
        "warmup.json",
        {
            "request_sha256": runner.digest(runner._warmup_request()),
            "raw": '{"ready":true}',
            "finish_reason": "stop",
            "transport_error": None,
            "latency_ms": 1.0,
        },
    )
    # Synthetic response text is identical across first two arms; raw evidence
    # file digests differ because elapsed time differs.
    text = '{"events":[],"overflow":false}'
    for i, (spec, *_) in enumerate(runner.requests(runner._source())[:2], 1):
        runner._private_write(
            directory,
            f"{i:03}.json",
            {
                "request_sha256": spec["request_sha256"],
                "raw": text,
                "finish_reason": "stop",
                "transport_error": None,
                "latency_ms": float(i),
            },
        )
    public = runner.replay(directory)
    path = tmp_path / "public.json"
    path.write_bytes(runner.bytes_json(public))
    aggregate = audit.build([path], private_evidence={model: directory})
    result = aggregate["models"][model]
    assert result["private_raw_replay_verified"]
    raw = result["private_raw_geometry_diagnostic"]
    assert all(
        r["strict_json_parseable"] == 1 and r["all_event_ids_valid"] == 1
        for r in raw["by_arm"].values()
    )
    if public["rows"][0]["request_sha256"] == public["rows"][1]["request_sha256"]:
        assert raw["raw_text_repeat_on_unchanged_requests"]["identical_raw_content_pairs"] == 1
        assert public["rows"][0]["raw_sha256"] != public["rows"][1]["raw_sha256"]
    public["rows"][0]["latency_ms"] = 999
    path.write_bytes(runner.bytes_json(public))
    with pytest.raises(ValueError, match="private replay"):
        audit.build([path], private_evidence={model: directory})


def test_private_geometry_repeated_distinct_overlap_reverse_and_unknown(tmp_path):
    directory = tmp_path / "raw"
    directory.mkdir(mode=0o700)
    allowed = {arm: {"C": [(1, 0, 4), (1, 2, 6), (1, 8, 9)]} for arm in runner.ARMS}
    rows = []
    for index, (arm, ids) in enumerate(
        [
            ("v1", ["P002", "P001", "P001", "P003"]),
            ("v2", ["P999"]),
            ("v2", []),
        ],
        1,
    ):
        raw = json.dumps({"events": [{"event_id": pid} for pid in ids]})
        file_sha = runner._private_write(directory, f"{index:03}.json", {"raw": raw})
        rows.append(
            {
                "case_id": "C",
                "arm": arm,
                "request_sha256": "a" * 64,
                "raw_sha256": file_sha,
                "contract_valid": False,
            }
        )
    d = audit._raw_diagnostics(
        directory, {"rows": rows}, allowed, [{"id": "C", "references": []}], []
    )
    v1 = d["by_arm"]["v1"]
    assert v1["parseable_event_list"] == v1["all_event_ids_valid"] == 1
    assert v1["responses_with_repeated_ids"] == v1["repeated_event_id_slots"] == 1
    assert v1["responses_with_distinct_id_overlaps"] == v1["distinct_id_overlapping_pairs"] == 1
    assert v1["responses_with_reversed_candidate_order"] == v1["reversed_order_pairs"] == 1
    assert d["by_arm"]["v2"]["parseable_event_list"] == 2
    assert d["by_arm"]["v2"]["all_event_ids_valid"] == 1
    assert d["by_arm"]["v2"]["nonempty_all_event_ids_valid"] == 0
    assert not d["raw_content_or_candidate_ids_published"]


def test_cli_immutable_output_and_check(context, tmp_path, monkeypatch):
    public = tmp_path / "public.json"
    public.write_bytes(runner.bytes_json(public_result(context, 2)))
    output = tmp_path / "audit.json"
    argv = ["audit", "--public-result", str(public), "--output", str(output)]
    monkeypatch.setattr(sys, "argv", argv)
    audit.main()
    old = output.read_bytes()
    with pytest.raises(FileExistsError):
        audit.main()
    assert output.read_bytes() == old
    monkeypatch.setattr(sys, "argv", [*argv, "--check"])
    audit.main()


def test_post_hoc_presence_separates_rejected_valid_ids_and_unknown(tmp_path):
    directory = tmp_path / "raw"
    directory.mkdir(mode=0o700)
    refs = [{"id": "R1", "clause_index": 1, "start": 1, "end": 5, "occurrence_status": "observed"}]
    alias = {
        "case_id": "C",
        "reference_id": "R1",
        "coordinate": {"clause_index": 1, "start": 0, "end": 5},
        "reference_occurrence": "observed",
        "prior_strict_boundary_status": "hold",
        "adopted_semantic_decision": "semantic_sufficient_alternative",
        "semantic_label": "semantic_sufficient_alternative",
        "strict_coordinate_label_changed": False,
        "training_eligible": False,
        "review_status": "adopted_semantic_review",
    }
    allowed = {arm: {"C": [(1, 1, 5), (1, 0, 5)], "N": [(1, 0, 3)]} for arm in runner.ARMS}
    attempts = [
        ("C", "v1", False, '{"events":[{"event_id":"P002"},{"event_id":"P002"}]}'),
        ("C", "v2", True, '{"events":[{"event_id":"P001"}]}'),
        ("C", "v1", False, '{"events":[{"event_id":"P999"}]}'),
        ("N", "v1", False, '{"events":[{"event_id":"P001"},{"event_id":"P001"}]}'),
        ("N", "v2", False, "not-json"),
    ]
    rows = []
    for index, (cid, arm, valid, raw) in enumerate(attempts, 1):
        digest = runner._private_write(directory, f"{index:03}.json", {"raw": raw})
        rows.append(
            {
                "case_id": cid,
                "arm": arm,
                "contract_valid": valid,
                "request_sha256": "a" * 64,
                "raw_sha256": digest,
            }
        )
    result = audit._raw_diagnostics(
        directory,
        {"rows": rows},
        allowed,
        [{"id": "C", "references": refs}, {"id": "N", "references": []}],
        [alias],
    )["post_hoc_raw_candidate_presence"]
    assert result["rejected_raw_outputs_never_promoted_to_accepted_scores"]
    v1 = result["by_arm"]["v1"]["rejected_contract"]
    assert v1["attempts"] == 3 and v1["reference_bearing_attempts"] == 2
    assert v1["id_valid_list_responses"] == 2 and v1["reference_bearing_id_valid_responses"] == 1
    assert v1["reference_anchors_with_id_valid_response"] == 1
    assert v1["anchor_presence_unknown_count"] == 1
    assert v1["exact_anchors_present_in_raw_list"] == 0
    assert v1["semantic_credited_anchors_present_in_raw_list"] == 1
    assert v1["no_reference_id_valid_nonempty_responses"] == 1
    accepted = result["by_arm"]["v2"]["accepted_contract"]
    assert (
        accepted["exact_anchors_present_in_raw_list"]
        == accepted["semantic_credited_anchors_present_in_raw_list"]
        == 1
    )
    rejected = result["by_arm"]["v2"]["rejected_contract"]
    assert (
        rejected["no_reference_raw_presence_unknown_responses"] == 1
        and rejected["id_valid_list_responses"] == 0
    )


def test_checked_in_public_records_reproduce_frozen_scores_without_private_evidence(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("public replay must not touch private evidence or invoke a model")

    monkeypatch.setattr(runner, "replay", forbidden)
    monkeypatch.setattr(runner, "post_json_completion", forbidden)
    result_dir = runner.BASE / "results"
    expected_hashes = {
        "kanana": "bce44e4804bdde91bb7cfe324c8e11e9f89448e4d106be42ced6e6b45d718edc",
        "qwen": "c84e0651feeaa0ad074bed585aa0ad1e78aaef5306a84741b1b707b3df54a1e9",
    }
    paths = [
        result_dir / f"as-safety-bulk-lattice-pair-{model}-development.v1.json"
        for model in expected_hashes
    ]
    for path, digest in zip(paths, expected_hashes.values(), strict=True):
        assert runner.sha(path.read_bytes()) == digest

    frozen_path = result_dir / "as-safety-bulk-lattice-pair-audit-development.v1.json"
    frozen_raw = frozen_path.read_bytes()
    assert (
        runner.sha(frozen_raw) == "13c2045aafa3d902092689456ed1ee385ea1a3890832e479df2c4637e36beb8a"
    )
    frozen = json.loads(frozen_raw)
    replay = audit.build(paths)
    assert replay["protocol_sha256"] == frozen["protocol_sha256"]
    assert replay["planned_calls_per_model"] == frozen["planned_calls_per_model"] == 72
    assert replay["case_count"] == frozen["case_count"] == 36
    assert replay["public_only_check_does_not_authenticate_raw_model_output"]
    assert set(replay["models"]) == set(frozen["models"]) == set(expected_hashes)
    for model, value in replay["models"].items():
        original = frozen["models"][model]
        assert (
            value["public_result_sha256"]
            == original["public_result_sha256"]
            == expected_hashes[model]
        )
        assert json.loads(runner.bytes_json(value["scores"])) == original["scores"]
        assert value["scores"]["actual_attempt_count"] == 72
        assert value["scores"]["paired_case_count"] == 36
        assert value["public_protocol_contract_verified"]
        assert (
            original["private_raw_replay_verified"]
            and original["private_raw_geometry_diagnostic"] is not None
        )
        assert not value["private_raw_replay_verified"]
        assert value["private_raw_geometry_diagnostic"] is None


def test_finalized_partial_requires_terminal_fatal_transport(context):
    protocol_sha, *_, specs = context
    partial = public_result(context, 1)
    partial["runtime_final_attested"] = True
    with pytest.raises(ValueError, match="finalized partial"):
        audit._verify_public(partial, protocol_sha, specs)
    partial["rows"][0].update(
        contract_valid=False,
        overflow=None,
        error="transport:http_error",
        finish_reason="transport_error",
        transport_error="http_error",
    )
    with pytest.raises(ValueError, match="finalized partial"):
        audit._verify_public(partial, protocol_sha, specs)
    partial["rows"][0].update(error="transport:timeout", transport_error="timeout")
    assert audit._verify_public(partial, protocol_sha, specs) == "kanana"
    empty = public_result(context, 0)
    empty["runtime_final_attested"] = True
    with pytest.raises(ValueError, match="finalized partial"):
        audit._verify_public(empty, protocol_sha, specs)


@pytest.mark.parametrize(
    "mutation,match",
    [
        (
            {
                "contract_valid": False,
                "overflow": None,
                "finish_reason": " ",
                "error": "finish_reason: ",
            },
            "finish reason differs",
        ),
        (
            {
                "contract_valid": False,
                "overflow": None,
                "finish_reason": "other",
                "error": "finish_reason:other",
            },
            "finish reason differs",
        ),
        (
            {
                "contract_valid": False,
                "overflow": None,
                "finish_reason": "transport_error",
                "error": "transport:other",
                "transport_error": "other",
            },
            "transport failure differs",
        ),
        ({"unknown_metadata": True}, "row/order/request hash differs"),
    ],
)
def test_public_build_rejects_impossible_or_unknown_row_metadata(
    context, tmp_path, mutation, match
):
    public = public_result(context, 1)
    public["rows"][0].update(mutation)
    path = tmp_path / "public.json"
    path.write_bytes(runner.bytes_json(public))
    with pytest.raises(ValueError, match=match):
        audit.build([path])


def test_raw_decode_limit_marks_presence_unknown(tmp_path, monkeypatch):
    directory = tmp_path / "raw"
    directory.mkdir(mode=0o700)
    sha = runner._private_write(
        directory, "001.json", {"raw": '{"events":[],"too_large":' + "9" * 4301 + "}"}
    )
    row = {
        "case_id": "C",
        "arm": "v1",
        "contract_valid": False,
        "request_sha256": "a" * 64,
        "raw_sha256": sha,
    }
    allowed = {arm: {"C": [(1, 0, 4)]} for arm in runner.ARMS}
    refs = [{"id": "R1", "clause_index": 1, "start": 0, "end": 4, "occurrence_status": "observed"}]

    def limit_error(raw):
        raise ValueError("Exceeds decoder integer length limit")

    monkeypatch.setattr(audit, "parse_model_json", limit_error)
    result = audit._raw_diagnostics(
        directory, {"rows": [row]}, allowed, [{"id": "C", "references": refs}], []
    )
    assert result["by_arm"]["v1"]["raw_response_available"] == 1
    assert result["by_arm"]["v1"]["strict_json_parseable"] == 0
    presence = result["post_hoc_raw_candidate_presence"]["by_arm"]["v1"]["rejected_contract"]
    assert presence["anchor_presence_unknown_count"] == 1
    assert presence["reference_anchors_with_id_valid_response"] == 0


def test_unique_pair_geometry_captures_reversal_after_first_occurrence(tmp_path):
    directory = tmp_path / "raw"
    directory.mkdir(mode=0o700)
    ids = ["P001", "P002"] + ["P001"] * 5000
    raw = json.dumps({"events": [{"event_id": pid} for pid in ids]})
    sha = runner._private_write(directory, "001.json", {"raw": raw})
    row = {
        "case_id": "C",
        "arm": "v1",
        "contract_valid": False,
        "request_sha256": "a" * 64,
        "raw_sha256": sha,
    }
    allowed = {arm: {"C": [(1, 0, 4), (1, 2, 6)]} for arm in runner.ARMS}
    result = audit._raw_diagnostics(
        directory, {"rows": [row]}, allowed, [{"id": "C", "references": []}], []
    )
    counts = result["by_arm"]["v1"]
    assert counts["event_slots_all_ids_valid"] == 5002
    assert counts["repeated_event_id_slots"] == 5000
    assert counts["distinct_id_overlapping_pairs"] == 1
    assert counts["reversed_order_pairs"] == 1
