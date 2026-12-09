"""Frozen, offline-replayable ES cross-encoder diagnostic (not service evaluation)."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import platform
import subprocess
import time
from pathlib import Path

from experiments import as_safety_cross_encoder as contract
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_inference_runtime as historic
from scripts import run_as_safety_inventory_selection as prior

PROTOCOL = prior.DATA / "as-safety-cross-encoder-development-protocol.v1.json"
FROZEN_PROTOCOL_SHA = "5a724ae32ce0a9708227dab657815f1c841770dca4462f4167b89b516a887d31"
FROZEN_SOURCE_COMMIT = "04c7697"
FROZEN_SOURCES = {
    "experiments/as_safety_cross_encoder.py": "b1f876a1459b24113a1bdbab5064b8e424225baac6fad3b9ff9dcbfca24f0787",
    "scripts/run_as_safety_cross_encoder.py": "4621defb57f96835fb848e0b65c876afd0a1e11d4e978b94dec1af9cab203013",
}
REFERENCE_PROTOCOL_SHA = "cc36f1a7508740403d549a8680411be588b4959b7dab1507e33e63906632d6da"
REFERENCE_RESULT_SHA = "6ba03dd46d8eb427688880a09f457a1a70f1fed1120b0e7dfa869885e9c16462"
REFERENCE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-inference-runtime-development.v1.json"
)
MODEL_ID = "nlpai-lab/KURE-Reranker-nano"
MODEL_REVISION = "ad02a90a6bb00811bc9bfe9fdf2f0fdb7f89ad64"
MODEL_FILES = {
    "config.json": "cadec3925724ceb3c25e8338c3f1a9ccf1090293936c31ab8e7172a9f3a7cfd9",
    "tokenizer.json": "74b2c7ee06335147e64df0c8047f68416658253db4d3e1dfff300c931dd61f61",
    "tokenizer_config.json": "a42c407527bae67da131f993977c4e79bb25773e9832e27596941a09474aa28a",
    "special_tokens_map.json": "b2e1eb3be501860648066506fbb9b207b84d378b72f0177f72ff2deeadf1ff71",
    "added_tokens.json": "d80078ea0a345ef295e9b15efa9e83a836d342bb8d412262a0fb0dfd36720ba3",
    "vocab.txt": "7bc1893aa4a63f4ca0001dcb8cd7eb9bb11b731875329bd457d447028dbd79d1",
    "model.safetensors": "41e752090da96fcab4813a9ba82259c31c6d28453c18189322ae63d5599a30c0",
}
SOURCES = (
    *historic.SOURCES,
    "experiments/as_safety_cross_encoder.py",
    "scripts/run_as_safety_cross_encoder.py",
)
PACKAGES = ("torch", "transformers", "tokenizers", "safetensors", "huggingface-hub", "numpy")
MAX_LENGTH = 8192
_digest = historic._digest
_save_new = historic._save_new


def _ident(probe):
    return f"{probe.case['id']}-{probe.candidate_ids[0]}"


def _is_positive(probe):
    return probe.candidate_ids == (probe.positive,)


def _pair(probe):
    return contract.build_pair(
        probe.case["user_message"],
        probe.lattice,
        probe.record["labels"],
        probe.state,
        probe.fixed_ends,
        candidate_id=probe.candidate_ids[0],
    )


def _history(probes):
    """Verify every matched comparator row: exact input identity and reviewed label."""
    if prior.sha(historic.PROTOCOL) != REFERENCE_PROTOCOL_SHA:
        raise ValueError("historical protocol differs")
    history = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    if (
        history["protocol_sha256"] != REFERENCE_PROTOCOL_SHA
        or not history["complete"]
        or history["matched_complete_cases"] != 8
        or history["attempted_generation_calls"] != 64
        or set(history["models"]) != set(historic.MODEL_SHA)
    ):
        raise ValueError("historical comparison incomplete")
    expected = {
        (p.case["id"], p.candidate_ids[0], arm): (
            _is_positive(p),
            _digest(historic._payload(p, arm)),
        )
        for p in probes
        for arm in historic.ARMS
    }
    metrics = {}
    for name in historic.MODEL_SHA:
        model = history["models"][name]
        if (
            model["model_sha256"] != historic.MODEL_SHA[name]
            or model["protocol_sha256"] != REFERENCE_PROTOCOL_SHA
            or not model["summary"]["complete"]
        ):
            raise ValueError("historical model identity differs")
        rows = model["rows"]
        observed = {
            (r["id"], r["candidate_id"], r["arm"]): (
                r["is_positive"],
                r["request_sha256"],
            )
            for r in rows
        }
        if len(rows) != len(expected) or observed != expected:
            raise ValueError("historical candidate or request differs")
        metrics[name] = {}
        for arm in historic.ARMS:
            subset = [r for r in rows if r["arm"] == arm]
            metrics[name][arm] = {
                **contract.binary_metrics(subset),
                "latency": _latency(subset, "historical_local_HTTP"),
            }
    return metrics


def items_for(gate_directory, staged_directory, enum_directory):
    probes = historic.items_for(gate_directory, staged_directory, enum_directory)
    ids = [_ident(p) for p in probes]
    if len(probes) != 16 or len(set(ids)) != 16 or sum(_is_positive(p) for p in probes) != 8:
        raise ValueError("historical candidate scope differs")
    return probes


def _runtime():
    versions = {name: importlib.metadata.version(name) for name in PACKAGES}
    if versions["transformers"] != "4.55.4" or versions["torch"] != "2.8.0":
        raise ValueError("unexpected inference package version")
    return {
        "python": platform.python_version(),
        "platform": platform.system(),
        "machine": platform.machine(),
        "packages": versions,
        "device": "cpu",
        "dtype": "float32",
        "batch_size": 1,
        "threads": 2,
        "interop_threads": 1,
        "max_length": MAX_LENGTH,
        "truncation": False,
        "mode": "eval_inference_mode",
        "latency_scope": "tokenizer_plus_forward_and_score_extraction_without_model_load",
    }


def _asset_stat(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _verify_model(model_directory):
    if set(p.name for p in model_directory.iterdir()) != set(MODEL_FILES):
        raise ValueError("model directory inventory differs")
    for name, digest in MODEL_FILES.items():
        path = model_directory / name
        if path.is_symlink() or not path.is_file() or prior.sha(path) != digest:
            raise ValueError(f"model asset differs: {name}")
    return {name: _asset_stat(model_directory / name) for name in MODEL_FILES}


def _static_manifest(probes):
    return {
        "kind": "exposed_ES_cross_encoder_boundary_diagnostic",
        "reference_protocol_sha256": REFERENCE_PROTOCOL_SHA,
        "reference_result_sha256": REFERENCE_RESULT_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "model_files_sha256": MODEL_FILES,
        "order": [_ident(p) for p in probes],
        "inputs_sha256": {_ident(p): _digest(_pair(p)) for p in probes},
        "planned_candidates": 16,
        "decision_policy": "raw_logit >= 0 (not calibrated)",
        "ranking_policy": "strict positive score > negative score; ties separately; pairwise only",
        "stop_policy": "stop on first model/runtime failure; invalid row retained; no retry",
        "scoring_policy": "complete all 16 required; historical contract-invalid counted wrong",
    }


def prepare(gate_directory, staged_directory, enum_directory, model_directory):
    probes = items_for(gate_directory, staged_directory, enum_directory)
    _history(probes)
    _verify_model(model_directory)
    return {**_static_manifest(probes), "runtime": _runtime()}


def committed_protocol(probes, model_directory=None):
    raw = PROTOCOL.read_bytes()
    protocol = json.loads(raw)
    expected = _static_manifest(probes)
    # Only this exact historical protocol may be replayed after review hardening.
    # Verify both historical code blobs and retain all other live checks.
    # Running a new model with a changed source still requires a new frozen protocol.
    if model_directory is None and hashlib.sha256(raw).hexdigest() == FROZEN_PROTOCOL_SHA:
        for name, digest in FROZEN_SOURCES.items():
            frozen = subprocess.check_output(
                ("git", "show", f"{FROZEN_SOURCE_COMMIT}:{name}"), cwd=prior.ROOT
            )
            if hashlib.sha256(frozen).hexdigest() != digest:
                raise ValueError("historical source differs")
        expected = {
            **expected,
            "source_manifest": {**expected["source_manifest"], **FROZEN_SOURCES},
        }
    if (
        {k: v for k, v in protocol.items() if k != "runtime"} != expected
        or set(protocol) != {*expected, "runtime"}
        or raw
        != subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
        )
    ):
        raise ValueError("protocol differs from frozen committed manifest")
    if model_directory is not None:
        _verify_model(model_directory)
        if protocol["runtime"] != _runtime():
            raise ValueError("runtime differs from frozen settings")
    return protocol, hashlib.sha256(raw).hexdigest()


def _load(model_directory):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    tokenizer = AutoTokenizer.from_pretrained(
        model_directory, local_files_only=True, trust_remote_code=False
    )
    model = AutoModelForSequenceClassification.from_pretrained(
        model_directory,
        local_files_only=True,
        trust_remote_code=False,
        use_safetensors=True,
        torch_dtype=torch.float32,
    ).to("cpu")
    model.eval()
    if (
        model.config.num_labels != 1
        or getattr(model.config, "max_position_embeddings", 0) < MAX_LENGTH
    ):
        raise ValueError("unexpected model output or context")
    if any(p.device.type != "cpu" or p.dtype != torch.float32 for p in model.parameters()):
        raise ValueError("unexpected model device or dtype")

    def infer(pair):
        with torch.inference_mode():
            tokens = tokenizer(
                pair["query"],
                pair["document"],
                return_tensors="pt",
                truncation=False,
                padding=False,
            )
            count = int(tokens["input_ids"].shape[-1])
            if not 0 < count <= MAX_LENGTH:
                raise ValueError("token length exceeds fixed context")
            logits = model(**tokens).logits
            if tuple(logits.shape) != (1, 1):
                raise ValueError("reranker output shape differs")
            return float(logits.item()), count

    return infer


def _latency(rows, measurement):
    pairs = {}
    for row in rows:
        pairs.setdefault(row["id"], []).append(row["latency_ms"])
    calls = [r["latency_ms"] for r in rows]
    pair_calls = [sum(values) for values in pairs.values() if len(values) == 2]
    return {
        "measurement": measurement,
        "per_call_p50_ms": v1.percentile(calls, 0.5),
        "per_call_p95_ms": v1.percentile(calls, 0.95),
        "per_pair_p50_ms": v1.percentile(pair_calls, 0.5),
        "per_pair_p95_ms": v1.percentile(pair_calls, 0.95),
    }


def _row(probe, evidence, sha):
    if set(evidence) != {"input_sha256", "score", "token_count", "latency_ms", "error"}:
        raise ValueError("evidence fields differ")
    if evidence["input_sha256"] != _digest(_pair(probe)):
        raise ValueError("evidence input differs")
    value = evidence["latency_ms"]
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid latency")
    score = evidence["score"]
    count = evidence["token_count"]
    error = evidence["error"]
    valid = error is None
    if valid and (type(count) is not int or not 0 < count <= MAX_LENGTH):
        raise ValueError("invalid token count")
    if not valid and (score is not None or count is not None or error != "inference_failure"):
        raise ValueError("invalid failure evidence")
    label = contract.classify(score) if valid else None
    return {
        "id": probe.case["id"],
        "candidate_id": probe.candidate_ids[0],
        "is_positive": _is_positive(probe),
        "negative_kind": probe.negative_kind,
        "input_sha256": evidence["input_sha256"],
        "evidence_sha256": sha,
        "score": score,
        "token_count": count,
        "latency_ms": value,
        "contract_valid": valid,
        "label": label,
        "error": error,
    }


def result_for(rows, comparator, digest):
    complete = len(rows) == 16 and all(r["contract_valid"] for r in rows)
    return {
        "scope": "exposed_ES_cross_encoder_diagnostic_not_live_end_to_end",
        "protocol_sha256": digest,
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "planned_candidates": 16,
        "attempted_candidates": len(rows),
        "complete": complete,
        "cross_encoder": (
            {
                **contract.binary_metrics(rows),
                "ranking": contract.ranking_metrics(rows),
                "latency": _latency(rows, "local_CPU_tokenization_and_forward"),
            }
            if complete
            else None
        ),
        "historical_comparators": comparator if complete else None,
        "rows": rows,
    }


def run(directory, gate_directory, staged_directory, enum_directory, model_directory):
    probes = items_for(gate_directory, staged_directory, enum_directory)
    historical = _history(probes)
    protocol, digest = committed_protocol(probes, model_directory)
    model_stat = _verify_model(model_directory)
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence directory must be outside repository")
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory permissions differ")
    infer = _load(model_directory)
    rows = []
    for probe in probes:
        ident = _ident(probe)
        if ident != protocol["order"][len(rows)]:
            raise ValueError("call order differs")
        pair = _pair(probe)
        if _digest(pair) != protocol["inputs_sha256"][ident]:
            raise ValueError("frozen input differs")
        if any(_asset_stat(model_directory / name) != stat for name, stat in model_stat.items()):
            raise ValueError("model files changed before inference")
        started = time.perf_counter()
        try:
            score, count = infer(pair)
            contract.classify(score)
            if type(count) is not int or not 0 < count <= MAX_LENGTH:
                raise ValueError("bad token count")
            error = None
        except Exception:
            score, count, error = None, None, "inference_failure"
        evidence = {
            "input_sha256": _digest(pair),
            "score": score,
            "token_count": count,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "error": error,
        }
        path = directory / f"{ident}.json"
        _save_new(path, evidence)
        rows.append(_row(probe, evidence, prior.sha(path)))
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
        if error is not None:
            break
    _verify_model(model_directory)
    result = result_for(rows, historical, digest)
    _save_new(directory / "result.json", result)
    return result


def replay(directory, gate_directory, staged_directory, enum_directory):
    probes = items_for(gate_directory, staged_directory, enum_directory)
    historical = _history(probes)
    protocol, digest = committed_protocol(probes)
    stored = json.loads((directory / "result.json").read_bytes())
    if not stored.get("rows") or len(stored["rows"]) > len(probes):
        raise ValueError("invalid evidence scope")
    expected = {"result.json"}
    rows = []
    for probe, saved in zip(probes, stored["rows"], strict=False):
        ident = _ident(probe)
        if ident != protocol["order"][len(rows)] or (
            _digest(_pair(probe)) != protocol["inputs_sha256"][ident]
        ):
            raise ValueError("frozen input differs")
        name = f"{ident}.json"
        expected.add(name)
        evidence = v1._pinned_json(directory / name, saved["evidence_sha256"])
        rows.append(_row(probe, evidence, saved["evidence_sha256"]))
        if not rows[-1]["contract_valid"]:
            break
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not r["contract_valid"] for r in rows[:-1])
        or (len(rows) < len(probes) and rows[-1]["contract_valid"])
    ):
        raise ValueError("evidence files, failure policy, or order differ")
    result = result_for(rows, historical, digest)
    if result != stored:
        raise ValueError("replay differs from stored result")
    return result


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ("prepare", "run", "replay"):
        modes.add_argument(f"--{mode}", action="store_true")
    for name in ("gate", "staged", "enum"):
        parser.add_argument(f"--{name}-directory", type=Path, required=True)
    parser.add_argument("--model-directory", type=Path)
    parser.add_argument("--raw-directory", type=Path)
    args = parser.parse_args()
    common = (args.gate_directory, args.staged_directory, args.enum_directory)
    if args.prepare:
        if args.model_directory is None:
            parser.error("prepare requires model directory")
        protocol = prepare(*common, args.model_directory)
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(protocol, stream, indent=2)
            stream.write("\n")
        print(prior.sha(PROTOCOL))
        return
    if args.raw_directory is None:
        parser.error("run/replay requires raw directory")
    if args.run:
        if args.model_directory is None:
            parser.error("run requires model directory")
        result = run(args.raw_directory, *common, args.model_directory)
    else:
        result = replay(args.raw_directory, *common)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
