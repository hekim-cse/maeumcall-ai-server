from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import ci_selective


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def write(repo: Path, path: str, content: bytes = b"# Documentation\n") -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def commit(repo: Path) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "test")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "config", "user.name", "CI test")
    git(tmp_path, "config", "user.email", "ci@example.invalid")
    git(tmp_path, "config", "core.filemode", "true")
    git(tmp_path, "config", "commit.gpgsign", "false")
    write(tmp_path, "README.md")
    write(tmp_path, "module.py", b"value = 1\n")
    commit(tmp_path)
    return tmp_path


def changed(repo: Path, base: str, head: str, event: str = "pull_request"):
    return ci_selective.documentation_changes(repo, event, base, head)


def test_exact_allowlist_modified_and_added(repo: Path):
    expected = {
        ".github/PULL_REQUEST_TEMPLATE.md",
        "CHANGELOG.md",
        "README.md",
        "deploy/kind/README.md",
        "docs/portfolio/evaluation_history.md",
        "evals/structured_nlu/README.md",
        "evals/structured_nlu/results/README.md",
        "experiments/hf_model_eval/baseline_prompt/README.md",
        "experiments/hf_model_eval/improved_prompt/README.md",
        "experiments/internal_test_pair_v1/README.md",
        "experiments/internal_validation_pair_v1/README.md",
        "experiments/internal_validation_pf_sentinel_v1/README.md",
        "experiments/tts_model_eval/README.md",
        "services/flow/README.md",
        "services/flow/professor/README.md",
        "services/flow/reservation/README.md",
    }
    assert ci_selective.DOCUMENT_PATHS == expected
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "README.md", b"# Revision  \nLine break preserved.\n")
    for path in expected - {"README.md"}:
        write(repo, path)
    head = commit(repo)
    assert set(changed(repo, base, head)) == expected
    assert changed(repo, base, head, "push") is None
    assert changed(repo, base, head, "workflow_dispatch") is None


def test_nested_reader_docs_alone_use_lightweight_checks(repo: Path):
    base = git(repo, "rev-parse", "HEAD")
    paths = {
        "docs/portfolio/evaluation_history.md",
        "evals/structured_nlu/README.md",
        "evals/structured_nlu/results/README.md",
    }
    for path in paths:
        write(repo, path, b"# Updated\n")
        ci_selective.validate_document(path, (repo / path).read_bytes())
    assert set(changed(repo, base, commit(repo))) == paths
    write(repo, "module.py", b"value = 2\n")
    assert changed(repo, base, commit(repo)) is None


@pytest.mark.parametrize(
    "path",
    [
        "docs/README.md",
        "docs/portfolio/example.md",
        "docs/portfolio/as_safety_span_training_review/README.md",
        "docs/portfolio/as_safety_span_training_review/review.md",
        "docs/portfolio/nlu_safety_event_source_v4_method.md",
        "docs/portfolio/nlu_safety_event_source_v4_field_review.md",
        "docs/portfolio/evaluation_history.md.extra",
        "evals/structured_nlu/results/unknown.json",
        "experiments/unknown/README.md",
        "README.md.extra",
        "README.md\nunknown",
        "module.py",
        "requirements-dev.txt",
        ".github/workflows/test-fast.yml",
    ],
)
def test_unknown_or_mixed_changes_use_full_suite(repo: Path, path: str):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "README.md", b"# Updated\n")
    write(repo, path, b"updated\n")
    assert changed(repo, base, commit(repo)) is None


@pytest.mark.parametrize("kind", ["delete", "rename", "symlink", "mode"])
def test_unsupported_git_changes(repo: Path, kind: str):
    base = git(repo, "rev-parse", "HEAD")
    readme = repo / "README.md"
    if kind == "delete":
        readme.unlink()
    elif kind == "rename":
        readme.rename(repo / "CHANGELOG.md")
    elif kind == "symlink":
        readme.unlink()
        readme.symlink_to("module.py")
    else:
        readme.chmod(0o755)
    assert changed(repo, base, commit(repo)) is None


def test_added_executable_or_symlink_not_docs_only(repo: Path):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "CHANGELOG.md")
    (repo / "CHANGELOG.md").chmod(0o755)
    head = commit(repo)
    assert changed(repo, base, head) is None
    (repo / "CHANGELOG.md").unlink()
    (repo / "CHANGELOG.md").symlink_to("README.md")
    assert changed(repo, base, commit(repo)) is None


def test_modified_old_executable_not_docs_only_even_if_head_regular(repo: Path):
    readme = repo / "README.md"
    readme.chmod(0o755)
    base = commit(repo)
    readme.chmod(0o644)
    readme.write_text("# Updated\n")
    assert changed(repo, base, commit(repo)) is None


def diverged_heads(repo: Path) -> tuple[str, str]:
    ancestor = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "--quiet", "-b", "base")
    write(repo, "module.py", b"value = 2\n")
    base = commit(repo)
    git(repo, "checkout", "--quiet", "-b", "feature", ancestor)
    write(repo, "README.md", b"# Updated\n")
    return base, commit(repo)


def test_three_dot_excludes_new_base_changes_in_effective_merge(repo: Path):
    base, head = diverged_heads(repo)
    git(repo, "checkout", "--quiet", "base")
    git(repo, "merge", "--quiet", "--no-ff", "--no-edit", head)
    assert changed(repo, base, head) == ("README.md",)


def test_direct_checkout_of_diverged_head_is_not_docs_only(repo: Path):
    base, head = diverged_heads(repo)
    assert changed(repo, base, head) is None


def test_unrelated_checkout_even_with_same_paths_is_not_docs_only(repo: Path):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "README.md", b"# PR change\n")
    head = commit(repo)
    git(repo, "checkout", "--quiet", "--detach", base)
    write(repo, "README.md", b"# Different commit\n")
    commit(repo)
    assert changed(repo, base, head) is None


@pytest.mark.parametrize("unexpected", ["module.py", "CHANGELOG.md"])
def test_effective_merge_must_match_pr_change_paths(repo: Path, unexpected: str):
    base, head = diverged_heads(repo)
    git(repo, "checkout", "--quiet", "base")
    git(repo, "merge", "--quiet", "--no-ff", "--no-commit", head)
    write(repo, unexpected, b"Unexpected merge change\n")
    commit(repo)
    assert changed(repo, base, head) is None


def test_reversed_merge_parent_order_is_not_docs_only(repo: Path):
    base, head = diverged_heads(repo)
    git(repo, "merge", "--quiet", "--no-ff", "--no-edit", base)
    assert changed(repo, base, head) is None


def test_empty_invalid_or_unavailable_revision_falls_back(repo: Path):
    head = git(repo, "rev-parse", "HEAD")
    assert changed(repo, head, head) is None
    for base in ("", "HEAD", "--help", "0" * 40, "1" * 39):
        assert changed(repo, base, head) is None
    assert changed(repo / "does-not-exist", head, head) is None
    blob = git(repo, "rev-parse", "HEAD:README.md")
    assert changed(repo, blob, head) is None


@pytest.mark.parametrize("raw", [b"", b"  \n", b"# No newline", b"\xff\n", b"# NUL\0\n"])
def test_basic_document_validation(raw: bytes):
    with pytest.raises(ValueError):
        ci_selective.validate_document("README.md", raw)


def test_valid_markdown_hard_break_and_template():
    ci_selective.validate_document("README.md", b"# Heading  \nLine\n")
    template = Path(ci_selective.TEMPLATE_PATH).read_bytes()
    ci_selective.validate_document(ci_selective.TEMPLATE_PATH, template)
    for broken in (
        template.replace("## 작업 내용".encode(), "## 📌 작업 내용".encode()),
        template.replace(b"- [ ]", b"- [x]", 1),
        template.replace("feat → enhancement".encode(), b"feat"),
    ):
        with pytest.raises(ValueError):
            ci_selective.validate_document(ci_selective.TEMPLATE_PATH, broken)


def test_cli_output_and_docs_validation_failure(repo: Path, monkeypatch):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "README.md", b"# Updated\n")
    head = commit(repo)
    output = repo / "github-output"
    monkeypatch.chdir(repo)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("PR_BASE_SHA", base)
    monkeypatch.setenv("PR_HEAD_SHA", head)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    ci_selective.main()
    assert output.read_text() == "mode=docs\n"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    ci_selective.main()
    assert output.read_text() == "mode=docs\nmode=full\n"
    output.unlink()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    write(repo, "README.md", b"invalid")
    monkeypatch.setenv("PR_HEAD_SHA", commit(repo))
    with pytest.raises(ValueError):
        ci_selective.main()
    assert not output.exists()
