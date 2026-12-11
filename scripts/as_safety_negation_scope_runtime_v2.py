"""Runtime boundary for future source-only scope experiment versions.

The completed historical runner and evaluation protocol are byte-pinned and
unchanged. A future runner must pin this helper and call it for each planned
slot rather than independently calling preflight and completion. The extra
check closes the unchecked interval across template/tokenization preflight;
it does not make Docker inspection and a later HTTP completion atomic.
"""

from __future__ import annotations

from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_semantic_occurrence_ablation as previous
from scripts import run_as_safety_sparse_ablation as sparse


def _require_unchanged(*, container, model_path, docker, identity, state, phase):
    if (
        base.runtime.runtime_check(container, model_path, docker) != state
        or base.prior.model_identity(model_path) != identity
    ):
        raise ValueError(f"runtime or model identity changed {phase}")


def preflight_and_attempt(messages, fmt, *, container, model_path, docker, identity, state):
    """Verify the attested runtime around both preflight and one completion.

    A change during preflight prevents any assessed completion request. A
    change during completion prevents return of a publishable tokens/evidence
    pair. Failures propagate; no automatic repair or retry takes place. The
    caller remains responsible for initial/final attestations, completion
    bookkeeping and evidence publication under its frozen new protocol.
    """
    expected = {
        "container": container,
        "model_path": model_path,
        "docker": docker,
        "identity": identity,
        "state": state,
    }
    _require_unchanged(**expected, phase="before preflight")
    tokens = sparse.preflight(messages)
    _require_unchanged(**expected, phase="after preflight before completion")
    evidence = previous.attempt(messages, fmt)
    _require_unchanged(**expected, phase="after completion")
    return tokens, evidence
