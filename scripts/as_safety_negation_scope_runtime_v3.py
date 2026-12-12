"""Future fixed-plan attempt boundary retaining failed post-response attestation.

V2 is pinned by historical experiment protocols. It raises before returning a
response when runtime attestation fails after completion, so the caller cannot
account for that already attempted completion. V3 keeps every successful check
and raises a distinct exception carrying the *untrusted* completion evidence
only for this post-attempt phase. A future session must persist that exception
as an unscored attempted slot, stop, and never finalize the run as complete.
This does not make runtime inspection and HTTP requests atomic. No model call
is made on a failed preflight or between-preflight attestation.
"""

from __future__ import annotations

from scripts import as_safety_negation_scope_runtime_v2 as historical


class PostAttemptAttestationError(RuntimeError):
    """An attempted completion exists but its post-response identity is unverified."""

    def __init__(self, input_tokens: int, evidence: dict):
        super().__init__("runtime or model identity could not be attested after completion")
        self.input_tokens = input_tokens
        self.evidence = evidence


def preflight_and_attempt(messages, fmt, *, container, model_path, docker, identity, state):
    """Return attested evidence, or a distinct untrusted completed-attempt failure."""
    expected = {
        "container": container,
        "model_path": model_path,
        "docker": docker,
        "identity": identity,
        "state": state,
    }
    historical._require_unchanged(**expected, phase="before preflight")
    tokens = historical.sparse.preflight(messages)
    historical._require_unchanged(**expected, phase="after preflight before completion")
    evidence = historical.previous.attempt(messages, fmt)
    # Retain the attempted completion if the post-response check reports a
    # mismatch or cannot perform attestation. Do not catch cancellation or a
    # failure before `attempt` returns a completion/transport evidence object.
    try:
        historical._require_unchanged(**expected, phase="after completion")
    except Exception as exc:
        raise PostAttemptAttestationError(tokens, evidence) from exc
    return tokens, evidence
