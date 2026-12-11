"""Pinned texts must survive Git checkout line-ending conversion."""

import json
import subprocess

from scripts.run_as_safety_negation_scope import PROTOCOL, base, check


def test_new_pinned_text_lf_attributes():
    paths = (
        "scripts/audit_as_safety_semantic_occurrence_ablation.py",
        "docs/portfolio/nlu_safety_negation_scope_method.md",
        "docs/portfolio/nlu_safety_negation_scope_fresh_review.md",
    )
    attrs = subprocess.check_output(
        ("git", "check-attr", "eol", "--", *paths), cwd=base.ROOT, text=True
    )
    assert attrs.splitlines() == [f"{name}: eol: lf" for name in paths]
    check()
    pins = json.loads(PROTOCOL.read_bytes())
    for name in paths[:2]:
        assert base.sha((base.ROOT / name).read_bytes()) == pins["implementation_pins"][name]
    assert (
        base.sha((base.ROOT / paths[2]).read_bytes())
        == pins["source_pins"]["negation_scope_review"]
    )
