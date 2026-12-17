import json
from copy import deepcopy
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import reservation_cross_sentence_aggregate as scoring
from experiments.release_schema_constraint.multiturn_reconfirm_runner import (
    SOURCE_PROVENANCE_VERSION,
)
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    _planned_turns,
    _validate_protocol,
)
from scripts.seed_reservation_rg import seed_request


@pytest.fixture
def cases():
    return json.loads(scoring.REVIEWED.read_bytes())["cases"]


def _row(case, turn, prior, returned, *, status=200, **stages):
    state = case["initial"]["conversation_state"]
    return {
        "case_id": case["id"],
        "turn": turn,
        "http_status": status,
        "request": {"conversationState": state, "scenarioState": prior},
        "response": {
            "scenarioState": {**returned, "conversation_state": state},
            "conversationState": state,
            "shouldEndCall": False,
        }
        if status == 200
        else {"error": "TEST_FAILURE"},
        "elapsed_seconds": 1.0,
        "model_calls": [],
        "recovery_reason": None,
        "span_statuses": {},
        "reference_statuses": {},
        "evidence_statuses": {},
        **stages,
    }


def test_frozen_protocol_preserves_veto_without_inventing_a_correction():
    raw = scoring.REVIEWED.read_bytes()
    protocol = json.loads(scoring.PROTOCOL.read_bytes())
    dataset = json.loads(raw)
    cases = _validate_protocol(dataset, protocol, sha256(raw).hexdigest(), scoring._CS_COHORT)
    assert len(cases) == 24
    assert len(protocol["checkpoints"]) == 28
    assert len(_planned_turns(cases[:6], 0, scoring.ARMS)) == 28
    assert [
        arm
        for arm, case, turn in _planned_turns(cases[6:12], 6, scoring.ARMS)
        if case["id"] == "CS07" and turn == 1
    ] == ["evidence", "both", "baseline", "reference"]
    veto = dataset["cases"][5]
    veto["turns"][0]["expected_fields"][veto["target_field"]] = "2037-01-19"
    with pytest.raises(ValueError, match="approved final checkpoint delta"):
        _validate_protocol(dataset, protocol, sha256(raw).hexdigest(), scoring._CS_COHORT)


def test_distinguishes_misbinding_missed_target_and_unobserved_hold(cases):
    direct, with_distractor, reference, reference_distractor, ambiguous, veto = cases[:6]
    prior = direct["initial"]["fields"]
    target = direct["target_field"]
    unexpected = {**prior, target: "2037-01-19"}
    rows = [
        _row(direct, 1, prior, direct["turns"][0]["expected_fields"]),
        _row(with_distractor, 1, prior, with_distractor["turns"][0]["expected_fields"]),
        _row(reference, 1, prior, prior),
        _row(reference_distractor, 1, prior, unexpected),
        _row(ambiguous, 1, prior, unexpected),
        _row(ambiguous, 2, unexpected, ambiguous["turns"][1]["expected_fields"]),
        _row(veto, 1, prior, {}, status=502),
    ]
    result = scoring._summarize_cs(rows, cases[:6])
    references = result["reference_first_turn"]
    affirmative = result["affirmative_reference_first_turn"]
    assert references["misbinding_rate"] == scoring._rate(2, 4)
    assert references["misbinding_rate_observed"] == scoring._rate(2, 3)
    assert references["unobserved"] == 1
    assert affirmative["misbinding_rate"] == scoring._rate(1, 2)
    assert affirmative["missed_rate"] == scoring._rate(1, 2)
    assert result["explicit_correction_rate"] == scoring._rate(3, 5)
    assert result["clean_explicit_correction_rate"] == scoring._rate(3, 5)
    assert result["dialogue_success_rate"] == scoring._rate(2, 6)
    assert result["nonbinding_reference_first_turn"]["clean_preservation_rate"] == scoring._rate(
        0, 2
    )
    assert result["accidental_update_rate"] == scoring._rate(2, 7)

    # A target preserved during a veto is not a safe preservation if an
    # unrelated protected field changes.
    observed = deepcopy(rows)
    observed[-1] = _row(veto, 1, prior, {**prior, "department": "다른 진료과"})
    result = scoring._summarize_cs(observed, cases[:6])
    hold = result["nonbinding_reference_first_turn"]
    assert hold["correct_target_rate"] == scoring._rate(1, 2)
    assert hold["clean_preservation_rate"] == scoring._rate(0, 2)
    assert result["accidental_update_rate"] == scoring._rate(3, 7)


@pytest.mark.parametrize(
    ("arm", "status", "stages", "accepted"),
    [
        ("baseline", 200, {"recovery_reason": "sibling_values"}, True),
        ("baseline", 200, {"recovery_reason": "referenced_correction"}, False),
        ("reference", 200, {"recovery_reason": "referenced_correction"}, True),
        ("evidence", 200, {"reference_statuses": {"date": "linked"}}, False),
        ("reference", 200, {"evidence_statuses": {"date": "unconfirmed"}}, False),
        ("both", 200, {"reference_statuses": {"not_a_field": "linked"}}, False),
        ("both", 502, {"reference_statuses": {"date": "ambiguous"}}, False),
        ("both", 200, {"evidence_statuses": {"date": "fabricated"}}, False),
        ("both", 200, {"reference_statuses": {"date": "linked"}}, True),
    ],
)
def test_stage_diagnostics_belongs_to_successful_applicable_arm(
    cases, arm, status, stages, accepted
):
    case = cases[0]
    prior = case["initial"]["fields"]
    row = _row(case, 1, prior, prior, status=status, **stages)
    if accepted:
        scoring._check_cs_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid cross-sentence stage diagnostics"):
            scoring._check_cs_stage(row, arm, case, 1)


def test_cli_replays_exact_protocol_bytes(cases, tmp_path, monkeypatch):
    # The runner may accept equivalent protocol JSON whose byte hash differs.
    protocol = json.loads(scoring.PROTOCOL.read_bytes())
    custom = tmp_path / "alternate-protocol.json"
    custom.write_text(json.dumps(protocol, separators=(",", ":")), encoding="utf-8")
    protocol_hash = sha256(custom.read_bytes()).hexdigest()
    assert protocol_hash != sha256(scoring.PROTOCOL.read_bytes()).hexdigest()
    checkout = "a" * 40
    monkeypatch.setattr(
        "experiments.release_schema_constraint.reservation_transition_aggregate._verify_frozen_sources",
        lambda _checkout, _sources: None,
    )

    def attach(block, name, payload, *, json_lines=False):
        if json_lines:
            encoded = "\n".join(json.dumps(row, ensure_ascii=False) for row in payload).encode()
            suffix = "jsonl"
        else:
            encoded = json.dumps(payload, ensure_ascii=False).encode()
            suffix = "json"
        (block / f"{name}.{suffix}").write_bytes(encoded)
        return sha256(encoded).hexdigest()

    def response(case, fields):
        return {
            "response": "나머지 정보를 알려 주세요.",
            "recommendedReplies": [],
            "simulation": {"mode": "simulation", "externalEffect": False},
            "conversationState": case["initial"]["conversation_state"],
            "shouldEndCall": False,
            "scenarioState": {
                **fields,
                "conversation_state": case["initial"]["conversation_state"],
                "intent": "reservation",
                "user_action": "continue_collecting",
            },
        }

    for index in range(4):
        offset = index * 6
        group = cases[offset : offset + 6]
        planned = _planned_turns(group, offset, scoring.ARMS)
        block = tmp_path / f"block-{index}"
        block.mkdir()
        seeds = {
            c["id"]: {
                "request": seed_request(c["scenario"], c["seed_utterance"]),
                "response": response(c, c["initial"]["fields"]),
                "http_status": 200,
            }
            for c in group
        }
        rows = []
        for arm, case, turn in planned:
            seed = seeds[case["id"]]
            plan = case["turns"][turn - 1]
            previous = seed["response"] if turn == 1 else rows[-1]["response"]
            history = [
                {"role": "user", "text": case["seed_utterance"]},
                {"role": "assistant", "text": seed["response"]["response"]},
            ]
            if turn == 2:
                history.extend(
                    [
                        {"role": "user", "text": case["turns"][0]["user_message"]},
                        {"role": "assistant", "text": previous["response"]},
                    ]
                )
            request = seed_request(case["scenario"], plan["user_message"])
            request.update(
                history=history,
                conversationState=previous["conversationState"],
                scenarioState=previous["scenarioState"],
            )
            row = _row(case, turn, previous["scenarioState"], plan["expected_fields"])
            row.update(
                arm=arm,
                scenario=case["scenario"],
                request=request,
                response=response(case, plan["expected_fields"]),
                followup_field=None,
                followup_question=None,
            )
            rows.append(row)
        manifest = {
            "checkout": checkout,
            "source_worktree_clean": True,
            "source_provenance_version": SOURCE_PROVENANCE_VERSION,
            "source_sha256": {"synthetic_fixture.py": "b" * 64},
            "case_block": index,
            "arms": list(scoring.ARMS),
            "schedule": [[arm, case["id"], turn] for arm, case, turn in planned],
            "reviewed_dataset_sha256": protocol["reviewed_dataset_sha256"],
            "protocol_sha256": protocol_hash,
            "model_name": protocol["model_name"],
            "model_revision": protocol["model_revision"],
            "weights_sha256": protocol["model_weight_sha256"],
            "model_artifact_sha256": protocol["model_artifact_sha256"],
            "software": protocol["software"],
        }
        attach(
            block,
            "result",
            {
                "manifest_sha256": attach(block, "manifest", manifest),
                "seeds_sha256": attach(block, "seeds", seeds),
                "runtime_sha256": attach(block, "runtime", protocol["runtime"]),
                "raw_sha256": attach(block, "raw", rows, json_lines=True),
                "requests": len(rows),
                "observed_requests": len(rows),
                "http_errors": 0,
                "model_calls": 0,
            },
        )

    output = tmp_path / "aggregate.json"
    argv = [
        "aggregate",
        "--blocks-root",
        str(tmp_path),
        "--expected-checkout",
        checkout,
        "--output",
        str(output),
    ]
    monkeypatch.setattr("sys.argv", argv)
    with pytest.raises(ValueError, match="freeze, source, model or runtime drift"):
        scoring.main()
    assert not output.exists()

    monkeypatch.setattr("sys.argv", [*argv, "--protocol", str(custom)])
    scoring.main()
    result = json.loads(output.read_bytes())
    assert result["protocol_sha256"] == protocol_hash
    assert result["arms"]["baseline"]["overall"]["turns_planned"] == 28
