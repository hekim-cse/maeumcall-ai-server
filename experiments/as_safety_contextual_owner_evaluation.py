"""Compare contextual ownership on CO, prior relation cases and the ES cascade."""

import hashlib
import json
from functools import partial
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_connected_pipeline_evaluation import evaluate as evaluate_es
from experiments.as_safety_contextual_owner import contextual_decide
from experiments.as_safety_open_product_relation import open_decide
from experiments.as_safety_open_product_relation_evaluation import FIXTURE as NP_FIXTURE
from experiments.as_safety_open_product_relation_evaluation import FIXTURE_SHA256 as NP_SHA256
from experiments.as_safety_product_relation_evaluation import evaluate as evaluate_prior
from experiments.as_safety_product_relation_evaluation import evaluate_cases

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
FIXTURE = DATA / "as-safety-contextual-owner-reviewed.v1.json"
FIXTURE_SHA256 = "5933c5d88ec2c83ffbaa1d93c45890083ec47a4eb36b0935d85086ae6f350ffb"
PRIOR = ROOT / "evals/structured_nlu/results/as-safety-open-product-relation-evaluation.v1.json"
PRIOR_SHA256 = "036ec4a0127c518f854ff01c572f91c29bcdccb2af967b9680d48ff418788ac3"


def read_cases(path: Path, checksum: str) -> list[dict]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError(f"reviewed fixture changed: {path.name}")
    return json.loads(raw)["cases"]


def paired(cases, prefix, *, baseline, candidate):
    pairs = [(f"{prefix}{i:02}", f"{prefix}{i + 1:02}") for i in range(1, len(cases) + 1, 2)]
    return evaluate_cases(cases, pairs, candidate=candidate, baseline_decider=baseline)


def evaluate():
    kiwi = Kiwi()
    baseline = partial(open_decide, kiwi=kiwi)
    candidate = partial(contextual_decide, kiwi=kiwi)
    prior = evaluate_prior(candidate=candidate, baseline_decider=baseline)
    raw_prior = PRIOR.read_bytes()
    if hashlib.sha256(raw_prior).hexdigest() != PRIOR_SHA256:
        raise ValueError("prior evaluation changed")
    es_baseline = evaluate_es(baseline)
    if json.loads(json.dumps(es_baseline)) != json.loads(raw_prior)["es"]["candidate"]:
        raise ValueError("prior ES cascade was not reproduced")
    return {
        "scope": "conditional_offline_development",
        "co_sha256": FIXTURE_SHA256,
        "co": paired(
            read_cases(FIXTURE, FIXTURE_SHA256), "CO", baseline=baseline, candidate=candidate
        ),
        "np": paired(
            read_cases(NP_FIXTURE, NP_SHA256), "NP", baseline=baseline, candidate=candidate
        ),
        "ba": prior["ba"],
        "re_v": prior["re_v"],
        "es": {"baseline": es_baseline, "candidate": evaluate_es(candidate)},
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
