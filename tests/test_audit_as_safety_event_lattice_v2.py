"""Independent coverage checks for captured, exposed development lattices."""

import json
import sys
from collections import Counter
from copy import deepcopy

import pytest

from scripts import audit_as_safety_event_lattice_v2 as audit


@pytest.fixture(scope="module")
def sources():
    return audit.load_cases()


@pytest.fixture(scope="module")
def snapshot():
    assert audit._sha(audit.SNAPSHOT.read_bytes()) == audit.SNAPSHOT_SHA256
    return json.loads(audit.SNAPSHOT.read_bytes())


@pytest.fixture(scope="module")
def report(snapshot, sources):
    return audit.replay(snapshot, sources)


def test_frozen_replay_never_invokes_runtime_tokenization(snapshot, sources, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("snapshot metric replay must not access runtime Kiwi")

    monkeypatch.setattr(audit, "Kiwi", unexpected)
    monkeypatch.setattr(audit, "build_event_lattice", unexpected)
    monkeypatch.setattr(audit, "build_event_lattice_v2", unexpected)
    assert audit.OUTPUT.read_bytes() == audit.output_bytes(audit.replay(snapshot, sources))


def test_independent_coordinate_accounting(snapshot, sources, report):
    # Recompute every condition/label count from raw source coordinates and
    # the captured ordered prefix/suffix arrays, not runner helpers.
    for condition in report["conditions"]:
        cond = condition["condition_id"]
        for dataset, cases in sources.items():
            counts = Counter()
            record = condition["by_dataset"][dataset]
            recovered = []
            for case, row in zip(cases, snapshot["cases"][dataset], strict=True):
                baseline = [tuple(p) for p in row["baseline_generated"]]
                suffix = [tuple(p) for p in row["condition_appended_coordinates"][cond]]
                all_positions = baseline + suffix
                assert len(set(all_positions)) == len(all_positions)
                visible = set(all_positions[:128])
                generated = set(all_positions)
                gold = case["references"]
                proposals = case.get("candidate_review_proposals")
                if proposals is None:
                    proposals = [p for ref in gold for p in ref["boundary_suggestions"]]
                reviewed_positions = {
                    (item["clause_index"], item["start"], item["end"]) for item in gold + proposals
                }
                for item in gold + proposals:
                    pos = item["clause_index"], item["start"], item["end"]
                    label = (
                        "positive_reference"
                        if item["semantic_label"] == "exact"
                        else "approved_negative"
                        if item["semantic_label"] == "not_exact"
                        else item["review_status"]
                    )
                    status = (
                        "visible"
                        if pos in visible
                        else "generated_only"
                        if pos in generated
                        else "absent"
                    )
                    counts[f"{label}_{status}"] += 1
                    if (
                        label == "positive_reference"
                        and pos in visible
                        and pos not in baseline[:128]
                    ):
                        recovered.append(item["reference_id"])
                counts.update(
                    generated=len(generated),
                    visible=len(visible),
                    extra_generated=len(suffix),
                    extra_visible=len(set(suffix) & visible),
                    extra_unreviewed_coordinates=len(set(suffix) - reviewed_positions),
                    budget_truncated_cases=int(len(generated) > 128),
                    newly_budget_truncated_cases=int(len(baseline) <= 128 < len(generated)),
                    utterances=1,
                )
                counts["max_generated_per_case"] = max(
                    counts["max_generated_per_case"], len(generated)
                )
            assert all(record["summary"][field] == value for field, value in counts.items())
            assert all(counts[field] == value for field, value in record["summary"].items())
            assert record["newly_visible_positive_reference_ids"] == sorted(recovered)


def test_expected_ablation_and_preservation(report):
    assert not report["historical_recorded_label_presence_drift_vs_local_v1"]
    expected = {
        "000": (321, 6570),
        "001": (322, 6696),
        "010": (322, 6575),
        "011": (323, 6701),
        "100": (324, 6737),
        "101": (325, 6874),
        "110": (325, 6742),
        "111": (326, 6879),
    }
    assert len(report["conditions"]) == 8
    for condition in report["conditions"]:
        summary = condition["combined_summary"]
        assert (summary["positive_reference_visible"], summary["generated"]) == expected[
            condition["condition_id"]
        ]
        assert summary["approved_negative_visible"] == 630
        assert summary["held_visible"] == 66
        assert summary["quarantined_visible"] == 1
        assert summary["extra_generated"] == summary["generated"] - 6570
        assert summary["visible"] == summary["generated"]
        assert not summary["budget_truncated_cases"]
    full = report["conditions"][-1]
    assert full["combined_summary"]["extra_unreviewed_coordinates"] == 304
    assert full["by_dataset"]["ND"]["newly_visible_positive_reference_ids"] == ["ND17-E01"]
    assert full["by_dataset"]["ACQ"]["newly_visible_positive_reference_ids"] == [
        "AT05-E01",
        "AT10-E01",
        "AT11-E02",
        "AV03-E01",
    ]
    assert not report["runtime_equivalence_across_platforms_established"]
    assert not report["semantic_accuracy_measured"]
    assert not report["model_executed"]
    assert not report["training_executed"]
    assert not report["sealed_data_used"]
    assert not report["service_changed"]


@pytest.mark.parametrize(
    "failure,error",
    [
        ("subset", "canonical exposed dataset coverage differs"),
        ("same_count_change", "canonical exposed dataset differs"),
        ("duplicate_coordinate", "duplicate frozen coordinate"),
        ("boolean_coordinate", "invalid frozen coordinate"),
        ("overlapping_suffix", "frozen suffix overlaps baseline"),
    ],
)
def test_source_and_coordinate_tampering_rejected(snapshot, sources, failure, error):
    copied = deepcopy(snapshot)
    datasets = deepcopy(sources)
    if failure == "subset":
        datasets.pop("ND")
    elif failure == "same_count_change":
        datasets["ND"][0]["user_message"] += "?"
    elif failure == "duplicate_coordinate":
        copied["cases"]["TR"][0]["baseline_generated"].append(
            copied["cases"]["TR"][0]["baseline_generated"][0]
        )
    elif failure == "boolean_coordinate":
        copied["cases"]["TR"][0]["baseline_generated"][0][0] = True
    else:
        copied["cases"]["TR"][0]["condition_appended_coordinates"]["111"].append(
            copied["cases"]["TR"][0]["baseline_generated"][0]
        )
    with pytest.raises(ValueError, match=error):
        audit._summarize_geometry(copied, datasets)


def test_capture_subset_rejected_before_generator(sources, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("noncanonical input must not reach generator")

    monkeypatch.setattr(audit, "build_event_lattice", unexpected)
    with pytest.raises(ValueError, match="canonical exposed dataset coverage differs"):
        audit.capture({"TR": sources["TR"]}, None)


def test_publish_missing_audit_from_pinned_snapshot(tmp_path, monkeypatch):
    raw = audit.OUTPUT.read_bytes()
    target = tmp_path / "audit.json"
    monkeypatch.setattr(audit, "OUTPUT", target)
    monkeypatch.setattr(sys, "argv", ["audit", "--write-audit"])
    audit.main()
    assert target.read_bytes() == raw
    with pytest.raises(FileExistsError):
        audit.main()
    assert target.read_bytes() == raw
    monkeypatch.setattr(sys, "argv", ["audit", "--check"])
    audit.main()


@pytest.mark.parametrize("mutation", ["valid_coordinate_removal", "runtime_metadata"])
def test_public_replay_rejects_altered_snapshot(snapshot, sources, mutation):
    changed = deepcopy(snapshot)
    if mutation == "valid_coordinate_removal":
        row = next(
            row for row in changed["cases"]["TR"] if row["condition_appended_coordinates"]["111"]
        )
        row["condition_appended_coordinates"]["111"].pop()
    else:
        changed["runtime"]["system"] = "claimed-other-runtime"
    # Even an altered snapshot with otherwise valid coordinates is not a
    # frozen replay. The original authenticated capture remains unchanged.
    with pytest.raises(ValueError, match="frozen snapshot digest differs"):
        audit.replay(changed, sources)
    assert audit.OUTPUT.read_bytes() == audit.output_bytes(audit.replay(snapshot, sources))


def test_capture_and_replay_metadata_do_not_share_mutable_state(snapshot, sources, monkeypatch):
    from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice

    def stub(message, *_args, **_kwargs):
        clause = audit.split_clauses(message)[0]
        quote = clause[:1]
        candidate = SourceCandidate(
            id="P001",
            clause_index=1,
            start=0,
            end=1,
            quote=quote,
            quote_sha256=audit._sha(quote.encode("utf-8")),
        )
        return SourceLattice(
            source_sha256=audit._sha(message.encode("utf-8")),
            candidates=(candidate,),
            generated=(candidate,),
        )

    monkeypatch.setattr(audit, "build_event_lattice", stub)
    monkeypatch.setattr(audit, "build_event_lattice_v2", stub)
    expected = audit.INPUT_HASHES.copy()
    captured = audit.capture(sources, None)
    captured["inputs_sha256"]["TR"] = "altered"
    assert audit.INPUT_HASHES == expected

    report = audit.replay(snapshot, sources)
    report["inputs_sha256"]["ND"] = "altered"
    report["capture_runtime"]["system"] = "altered"
    report["generator_source_sha256"][audit.CODE_PATHS[0]] = "altered"
    assert audit.INPUT_HASHES == expected
    assert audit._sha(audit.snapshot_bytes(snapshot)) == audit.SNAPSHOT_SHA256
    assert audit.OUTPUT.read_bytes() == audit.output_bytes(audit.replay(snapshot, sources))
