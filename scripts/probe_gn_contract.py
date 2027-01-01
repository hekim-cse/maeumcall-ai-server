"""Replay only the frozen GN 502 requests. Store new generations outside the repository."""

import argparse
import hashlib
import json
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from llm import client, structured_output
from llm.errors import AIResponseValidationError
from llm.huggingface_provider import local_model_ready
from scripts import run_release_dialogue as release

SHA = "59d7141df504440d58431c1dce8792bef7312e7228de16128ca2243f290f8a27"


def _trace_validation(original, attempts):
    def trace(messages, *, completion, validator, **kwargs):
        def generate(prompt):
            raw = completion(prompt)
            attempts.append({"raw": raw, "reason": "parse"})
            return raw

        def validate(parsed):
            try:
                result = validator(parsed)
            except (ValueError, TypeError) as exc:
                attempts[-1]["reason"] = str(exc)
                raise
            attempts[-1]["reason"] = None
            return result

        start = len(attempts)
        try:
            return original(messages, completion=generate, validator=validate, **kwargs)
        except AIResponseValidationError as exc:
            if len(attempts) > start:
                attempts[-1]["reason"] = str(exc.__cause__ or exc)
            raise

    return trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = args.journal.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA or release.ROOT in args.output.resolve().parents:
        raise ValueError("expected frozen GN journal and private output outside repository")
    failures = [r for r in map(json.loads, data.splitlines()) if r["http_status"] == 502]
    if len(failures) != 15:
        raise ValueError("expected 15 failures")
    release._verify_kanana_artifacts(release._local_model_artifacts(release.provider_preflight()))
    from main import app

    original = structured_output.complete_validated_json
    attempts = []

    trace = _trace_validation(original, attempts)

    with ExitStack() as stack:
        external = stack.enter_context(
            patch.object(client, "_call_openai_sync", side_effect=RuntimeError("offline only"))
        )
        api = stack.enter_context(TestClient(app))
        if not local_model_ready():
            raise RuntimeError("offline model not ready")
        for name, module in list(sys.modules.items()):
            if (
                name.startswith("services.")
                and getattr(module, "complete_validated_json", None) is original
            ):
                stack.enter_context(patch.object(module, "complete_validated_json", trace))
        with release._private_file(args.output) as out:
            for row in failures:
                attempts.clear()
                response = api.post("/chat", json=row["request"])
                if not attempts or response.status_code not in {200, 502}:
                    raise RuntimeError("unexpected diagnostic path")
                out.write(
                    json.dumps(
                        dict(
                            id=row["case_id"],
                            turn=row["turn"],
                            attempts=attempts,
                            status=response.status_code,
                            response=response.json(),
                        ),
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                out.flush()
        external.assert_not_called()


if __name__ == "__main__":
    main()
