"""Compare frozen NP, BA, RE/V and the ES cascade with the same inputs."""

import hashlib
import json
from functools import partial
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_connected_pipeline_evaluation import evaluate as evaluate_es
from experiments.as_safety_open_product_relation import open_decide
from experiments.as_safety_product_relation import decide
from experiments.as_safety_product_relation_evaluation import evaluate as evaluate_prior
from experiments.as_safety_product_relation_evaluation import evaluate_cases

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = (
    ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-open-product-relation-reviewed.v1.json"
)
FIXTURE_SHA256 = "d7eb75e84a19dccd5be0f6f4a12eed56783d1ace3023753935fe77dd62307df4"


def evaluate():
    raw = FIXTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("reviewed NP input changed")
    candidate = partial(open_decide, kiwi=Kiwi())
    prior = evaluate_prior(candidate=candidate, baseline_decider=decide)
    return {
        "scope": "conditional_offline_development",
        "np_sha256": FIXTURE_SHA256,
        "np": evaluate_cases(
            json.loads(raw)["cases"],
            [(f"NP{i:02}", f"NP{i + 1:02}") for i in range(1, 13, 2)],
            candidate=candidate,
            baseline_decider=decide,
        ),
        "ba": prior["ba"],
        "re_v": prior["re_v"],
        "es": {"baseline": evaluate_es(), "candidate": evaluate_es(candidate)},
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
