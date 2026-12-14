"""Classify PRs conservatively without weakening the required CI job.

Only explicit, independent documentation paths qualify for lightweight checks.
Other events and ambiguous histories use the existing full test suite.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

# Explicitly audited reader-facing documentation only. Generated review sheets,
# evaluation methods/labels and result artifacts are not documentation-only inputs.
DOCUMENT_PATHS = frozenset(
    {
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
)
TEMPLATE_PATH = ".github/PULL_REQUEST_TEMPLATE.md"
TEMPLATE_HEADINGS = (
    "## 작업 내용",
    "## 변경 사항",
    "## 테스트",
    "## 관련 이슈",
    "## 참고 사항",
)
LABEL_MAP = (
    "feat → enhancement",
    "fix → bug",
    "test → test",
    "refactor → refactor",
    "docs → documentation",
)
COMMIT_SHA = re.compile(r"[0-9a-f]{40}")


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "--no-pager", *args], cwd=repo, stderr=subprocess.PIPE)


def _is_regular_file(repo: Path, commit: str, path: str) -> bool:
    # The path is selected from an exact allowlist, not arbitrary PR data.
    entry = _git(repo, "ls-tree", "-z", "--full-tree", commit, "--", path)
    fields = entry.split(b"\t", 1)
    if len(fields) != 2 or fields[1] != path.encode() + b"\0":
        return False
    metadata = fields[0].split()
    return len(metadata) == 3 and metadata[:2] == [b"100644", b"blob"]


def _documentation_diff(
    repo: Path, revision_range: str, old: str, new: str
) -> tuple[str, ...] | None:
    raw = _git(repo, "diff", "--name-status", "--no-renames", "-z", revision_range, "--")
    if not raw or not raw.endswith(b"\0"):
        return None
    fields = raw[:-1].split(b"\0")
    if len(fields) % 2:
        return None
    paths = []
    for status, encoded_path in zip(fields[::2], fields[1::2], strict=True):
        path = encoded_path.decode("utf-8")
        if status not in (b"A", b"M") or path not in DOCUMENT_PATHS or path in paths:
            return None
        if not _is_regular_file(repo, new, path):
            return None
        if status == b"M" and not _is_regular_file(repo, old, path):
            return None
        paths.append(path)
    return tuple(paths) if paths else None


def documentation_changes(repo: Path, event: str, base: str, head: str) -> tuple[str, ...] | None:
    """Return proven docs-only paths; None means run every existing test.

    Use the unique merge base for the PR's three-dot change scope. Prove the
    actual checkout is that head (when the base is already an ancestor) or a
    two-parent merge of exactly the event base and head. Both the announced
    PR diff and the effective checkout diff must qualify with identical paths.
    """
    if event != "pull_request" or not all(COMMIT_SHA.fullmatch(sha) for sha in (base, head)):
        return None
    try:
        for sha in (base, head):
            if _git(repo, "cat-file", "-t", sha).strip() != b"commit":
                return None
        merge_bases = _git(repo, "merge-base", "--all", base, head).decode("ascii").splitlines()
        if len(merge_bases) != 1 or not COMMIT_SHA.fullmatch(merge_bases[0]):
            return None
        ancestor = merge_bases[0]
        checkout = _git(repo, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
        if not COMMIT_SHA.fullmatch(checkout):
            return None
        if checkout == head:
            if ancestor != base:
                return None
        else:
            parents = (
                _git(repo, "rev-list", "--parents", "-n", "1", checkout).decode("ascii").split()
            )
            if parents != [checkout, base, head]:
                return None
        paths = _documentation_diff(repo, f"{base}...{head}", ancestor, head)
        effective = _documentation_diff(repo, f"{base}..{checkout}", base, checkout)
        if paths is None or effective is None or set(paths) != set(effective):
            return None
        return paths
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return None


def validate_document(path: str, raw: bytes) -> None:
    """Validate text content without disallowing Markdown hard line breaks."""
    if path not in DOCUMENT_PATHS:
        raise ValueError("Unexpected documentation path")
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: invalid UTF-8") from exc
    if not content.strip() or "\0" in content or not content.endswith("\n"):
        raise ValueError(f"{path}: expected nonempty text, no NUL and a final newline")
    if path == TEMPLATE_PATH:
        headings = tuple(re.findall(r"^#{1,6}\s+[^\n]+$", content, re.MULTILINE))
        if headings != TEMPLATE_HEADINGS:
            raise ValueError(f"{path}: expected the five standard plain headings")
        checkboxes = re.findall(r"^- \[([ xX])\] (\S[^\n]*)$", content, re.MULTILINE)
        if len(checkboxes) != 4 or any(checked != " " for checked, _ in checkboxes):
            raise ValueError(f"{path}: expected four unchecked test checklist items")
        if not all(label in content for label in LABEL_MAP):
            raise ValueError(f"{path}: missing standard label mapping")


def main() -> None:
    repo = Path.cwd()
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    base = os.environ.get("PR_BASE_SHA", "")
    head = os.environ.get("PR_HEAD_SHA", "")
    paths = documentation_changes(repo, event, base, head)
    if paths is None:
        mode = "full"
        print("Full CI: documentation-only change not established.")
    else:
        for path in paths:
            # Validate PR source text directly from its commit. Also validate
            # the effective checked-out tree used by GitHub's merge checkout.
            validate_document(path, _git(repo, "show", f"{head}:{path}"))
            if not _is_regular_file(repo, "HEAD", path):
                raise ValueError(f"{path}: checked-out commit is not a regular documentation file")
            validate_document(path, _git(repo, "show", f"HEAD:{path}"))
            print(f"Document validated: {path}")
        mode = "docs"
        print("Selective CI: approved documentation-only change.")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with Path(output).open("a", encoding="utf-8") as stream:
            stream.write(f"mode={mode}\n")


if __name__ == "__main__":
    main()
