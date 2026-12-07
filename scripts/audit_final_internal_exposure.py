"""Compare reviewed utterances to tracked historical evaluation JSON at a fixed commit."""

from __future__ import annotations

import json
import re
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "16e1639b72795bc5282d17f1c0d58f837bf3c16e"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"


def git_output(*args: str) -> str:
    return subprocess.check_output(("git", *args), cwd=ROOT, text=True)


def utterances(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in {"user_message", "utterance"} and isinstance(value, str):
                yield value
            else:
                yield from utterances(value)
    elif isinstance(node, list):
        for value in node:
            yield from utterances(value)


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", text))


def trigrams(text: str) -> set[str]:
    text = normalize(text)
    return {text[i : i + 3] for i in range(len(text) - 2)}


def audit():
    sources = {}
    files = git_output("ls-tree", "-r", "--name-only", BASE, "--", "evals/structured_nlu/data")
    for path in sorted(files.splitlines()):
        if Path(path).suffix != ".json":
            continue
        for utterance in utterances(json.loads(git_output("show", f"{BASE}:{path}"))):
            sources.setdefault(utterance, path)
    prior = [(u, trigrams(u)) for u in sources]
    normalized = {normalize(u) for u in sources}
    versions = {}
    for version in (1, 2):
        data = json.loads(
            (DATA / f"final-internal-review-anchored-sealed.v{version}.json").read_text()
        )
        results = []
        for case in data["general"] + data["safety"]:
            msg = case["user_message"]
            grams = trigrams(msg)
            score, nearest = max(
                (len(grams & other) / max(1, len(grams | other)), text) for text, other in prior
            )
            results.append(
                {
                    "id": case["id"],
                    "exact": normalize(msg) in normalized,
                    "nearest_similarity": score,
                    "nearest_utterance": nearest,
                    "nearest_source": sources[nearest],
                }
            )
        versions[f"v{version}"] = results
    return {"base_commit": BASE, "prior_unique_utterances": len(sources), "versions": versions}


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
