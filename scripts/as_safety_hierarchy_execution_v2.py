"""Future hierarchy label-phase adapter with two-root evidence isolation.

Pin this module, fixed-evidence session v3, and the caller's committed
protocol/plan checks before a new execution. The #189 experimental runner,
protocol, requests and historical evidence remain byte-identical; do not
rerun them through this adapter. A future runner's label entry point calls
``run_labels`` after checking the committed selection protocol/plan, passing
its own ``prepare_labels(verified_selection) -> (committed_digest, plan)``,
row interpreters and result builder. It can replay instead of execute with
``replay_only=True``. No new protocol semantics are inferred here.

Path verification is repeated before label execution and publication; it
does not claim an atomic guarantee against concurrent directory renames.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from scripts import as_safety_fixed_evidence_session_v3 as session
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_training_artifact_io import publish_bytes


@dataclass(frozen=True)
class LabelPaths:
    selection: Path
    labels: Path
    result: Path


def _private_root(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("private evidence directory cannot be a symlink")
    root = path.resolve()
    if root.is_relative_to(base.ROOT.resolve()):
        raise ValueError("private evidence directory must be outside repository")
    return root


def _contains(root, path):
    # Resolve symlink ancestors first. An inode comparison additionally
    # recognizes existing case aliases on case-insensitive filesystems.
    if path.is_relative_to(root):
        return True
    return root.exists() and any(
        part.exists() and part.samefile(root) for part in (path, *path.parents)
    )


def guard_label_paths(selection_dir, label_dir, result_path):
    """Check distinct, disjoint resolved roots and an outside result path."""
    selection = _private_root(selection_dir)
    labels = _private_root(label_dir)
    if _contains(selection, labels) or _contains(labels, selection):
        raise ValueError("selection and label evidence directories overlap")
    result = policy.guard_live_result_path(labels, result_path)
    # Use the original path to detect an existing/dangling target symlink
    # rather than a path already resolved by the first guard.
    if policy.guard_live_result_path(selection, result_path) != result:
        raise ValueError("result path identity differs")
    if (
        _contains(selection, result)
        or _contains(labels, result)
        or _contains(result, selection)
        or _contains(result, labels)
    ):
        raise ValueError("public result must be outside both private evidence trees")
    return LabelPaths(selection, labels, result)


def _verify_label_plan(selection_result, plan):
    """Admit both independent heads exactly once for each eligible parent."""
    eligible = {}
    seen = set()
    for row in selection_result["rows"]:
        item_id = row["item_id"]
        if type(item_id) is not str or not item_id or item_id in seen or row["arm"] != "selection":
            raise ValueError("verified selection row identity differs")
        seen.add(item_id)
        if row["status"] == "ok" and row["cue_ids"]:
            if row["core_id"] is None:
                raise ValueError("selected cues require a selected core")
            eligible[item_id] = base.digest(row)
        elif row["status"] != "ok" and (row["cue_ids"] or row["core_id"] is not None):
            raise ValueError("failed selection must have no predictions")
    expected = {(iid, arm) for iid in eligible for arm in ("kind", "relation")}
    actual = set()
    for spec, messages, fmt in plan:
        key = (spec["item_id"], spec["arm"])
        if (
            key not in expected
            or key in actual
            or spec["selection_sha256"] != eligible[key[0]]
            or spec["request_sha256"] != base.digest([messages, fmt])
        ):
            raise ValueError("label request differs from valid selected parent")
        actual.add(key)
    if actual != expected:
        raise ValueError("label phase must cover both heads for every eligible parent")


def _empty_labels(directory):
    if directory.exists() or directory.is_symlink():
        raise ValueError("zero planned labels must have no evidence directory")
    return {
        "complete": True,
        "runtime_final_attested": False,
        "planned_calls": 0,
        "attempted_calls": 0,
        "attested_calls": 0,
        "unattested_attempt": None,
        "rows": [],
    }


def run_labels(
    *,
    selection_dir,
    label_dir,
    result_path,
    selection_protocol,
    selection_plan,
    selection_interpret,
    selection_result,
    prepare_labels,
    label_interpret,
    build_result,
    model_path=None,
    container=None,
    replay_only=False,
):
    """Verify selection evidence, enforce same runtime and publish safely.

    Protocol-specific callbacks must check the committed derived plan before
    returning it; the adapter also checks exact eligible parent/arm coverage
    and digest binding. ``selection_interpret(spec, record, digest)`` and
    ``label_interpret(spec, record, digest, verified_selection)`` interpret
    only their respective fixed stages. Scoring an incomplete phase is
    forbidden. A zero eligible plan performs no runtime/model operations.
    """
    paths = guard_label_paths(selection_dir, label_dir, result_path)

    def recheck():
        if guard_label_paths(selection_dir, label_dir, result_path) != paths:
            raise ValueError("label phase path identity changed")

    if not replay_only and (paths.labels.exists() or not paths.labels.parent.is_dir()):
        raise ValueError("live label evidence requires a new directory and existing parent")
    if type(selection_result) is not dict or selection_result.get("complete") is not True:
        raise ValueError("incomplete selection phase cannot supply labels")
    base._private_check(paths.selection)
    start = parse_finite_model_json((paths.selection / "start.json").read_bytes().decode("utf-8"))
    if type(start) is not dict or not sparse._state_valid(start.get("runtime")):
        raise ValueError("selection start runtime differs")
    expected_runtime = start["runtime"]
    verified = {
        "protocol_sha256": selection_protocol,
        **session.replay(
            paths.selection,
            selection_protocol,
            tuple(selection_plan),
            selection_interpret,
            expected_runtime=expected_runtime,
        ),
    }
    if verified["complete"] is not True or base.bytes_json(verified) != base.bytes_json(
        selection_result
    ):
        raise ValueError("selection private replay differs or is incomplete")
    label_protocol, label_plan = prepare_labels(deepcopy(verified))
    label_plan = tuple(label_plan)
    _verify_label_plan(verified, label_plan)

    def interpret(spec, record, digest):
        return label_interpret(spec, record, digest, deepcopy(verified))

    # No callback can redirect either evidence root or the prospective result
    # before the first live label operation.
    recheck()
    if label_plan:
        if not replay_only:
            if model_path is None or not container:
                raise ValueError("model/container required for live labels")
            session.execute(
                paths.labels,
                model_path,
                container,
                label_protocol,
                label_plan,
                interpret,
                expected_runtime=expected_runtime,
            )
        labels = session.replay(
            paths.labels,
            label_protocol,
            label_plan,
            interpret,
            expected_runtime=expected_runtime,
        )
    else:
        labels = _empty_labels(paths.labels)
    result = build_result(
        deepcopy(verified), {"protocol_sha256": label_protocol, **deepcopy(labels)}
    )
    if (
        type(result) is not dict
        or result.get("complete") is not labels["complete"]
        or (not labels["complete"] and result.get("summary") is not None)
    ):
        raise ValueError("label result completion/scoring differs")
    data = base.bytes_json(result)
    recheck()
    publish_bytes(paths.result, data)
    return result
