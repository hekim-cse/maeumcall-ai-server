import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import llm.huggingface_provider as provider
import main

pytestmark = pytest.mark.unit


def test_local_model_readiness_requires_loaded_configured_revision(monkeypatch):
    monkeypatch.setattr(provider, "HF_LOCAL_MODEL_ENABLED", True)
    monkeypatch.setattr(provider, "_tokenizer", SimpleNamespace(chat_template="template"))
    monkeypatch.setattr(provider, "_model", object())
    monkeypatch.setattr(provider, "_loaded_model_name", provider.HF_MODEL_NAME)
    monkeypatch.setattr(provider, "_loaded_model_revision", "different-revision")
    assert provider.local_model_ready() is False

    monkeypatch.setattr(provider, "_loaded_model_revision", provider.HF_MODEL_REVISION)
    assert provider.local_model_ready() is True

    monkeypatch.setattr(provider, "_tokenizer", SimpleNamespace(chat_template=None))
    assert provider.local_model_ready() is False


def test_missing_chat_template_is_rejected():
    tokenizer = SimpleNamespace(chat_template=None)
    with pytest.raises(provider.AIProviderExecutionError, match="no chat template"):
        provider._messages_to_prompt(tokenizer, [{"role": "user", "content": "안녕하세요"}])


def test_explicit_model_dtype_is_used(monkeypatch):
    dtype = object()
    monkeypatch.setattr(provider, "HF_MODEL_DTYPE", "bfloat16")
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(bfloat16=dtype))

    assert provider._get_device_dtype() is dtype


def test_enabled_local_model_is_loaded_during_startup(monkeypatch):
    loaded = []
    monkeypatch.setattr(main, "HF_LOCAL_MODEL_ENABLED", True)
    monkeypatch.setattr(main, "load_hf_model", lambda: loaded.append(True))

    with TestClient(main.app):
        assert loaded == [True]


def test_optional_warmup_finishes_before_model_is_marked_ready(monkeypatch):
    calls = []

    class FakeInputs(dict):
        def to(self, device):
            assert device == "cpu"
            return self

    class FakeTokenizer:
        chat_template = "template"
        eos_token_id = 1

        def apply_chat_template(self, messages, **kwargs):
            assert messages == [{"role": "user", "content": "준비 상태 확인"}]
            return "prompt"

        def __call__(self, prompt, **kwargs):
            assert prompt == "prompt"
            return FakeInputs(input_ids=SimpleNamespace(shape=(1, 3)))

    class FakeModel:
        device = "cpu"

        def eval(self):
            calls.append("eval")

        def generate(self, **kwargs):
            assert provider._model is None
            assert kwargs["max_new_tokens"] == 1
            calls.append("warmup")

    tokenizer = FakeTokenizer()
    model = FakeModel()
    monkeypatch.setattr(provider, "_tokenizer", None)
    monkeypatch.setattr(provider, "_model", None)
    monkeypatch.setattr(provider, "HF_LOCAL_FILES_ONLY", False)
    monkeypatch.setattr(provider, "HF_WARMUP_ON_STARTUP", True)
    monkeypatch.setattr(provider, "HF_CPU_THREADS", None)
    monkeypatch.setattr(provider, "HF_MODEL_DTYPE", "bfloat16")
    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(
            bfloat16=object(),
            inference_mode=nullcontext,
            get_num_threads=lambda: 1,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(
            AutoTokenizer=SimpleNamespace(from_pretrained=lambda *args, **kwargs: tokenizer),
            AutoModelForCausalLM=SimpleNamespace(from_pretrained=lambda *args, **kwargs: model),
        ),
    )

    assert provider.load_hf_model("test-warmup-model", "test-revision") == (tokenizer, model)
    assert calls == ["eval", "warmup"]


def test_readiness_does_not_trust_enable_flag_alone(monkeypatch):
    monkeypatch.setattr(main, "HF_LOCAL_MODEL_ENABLED", True)
    monkeypatch.setattr(main, "local_model_ready", lambda: False)

    response = TestClient(main.app).get("/health/ready")

    assert response.status_code == 503
    assert response.json()["components"]["local_nlu"] == {"ready": False}


def test_cached_snapshot_is_resolved_before_transformers_load(monkeypatch, tmp_path):
    calls = []
    snapshot = tmp_path / "snapshots" / "pinned"
    snapshot.mkdir(parents=True)

    def download(**kwargs):
        calls.append(("snapshot", kwargs))
        return str(snapshot)

    tokenizer = SimpleNamespace(chat_template="template")
    model = SimpleNamespace(eval=lambda: None)

    def load_tokenizer(source, **kwargs):
        calls.append(("tokenizer", source, kwargs))
        return tokenizer

    def load_model(source, **kwargs):
        calls.append(("model", source, kwargs))
        return model

    monkeypatch.setattr(provider, "HF_LOCAL_FILES_ONLY", True)
    monkeypatch.setattr(provider, "HF_LOCAL_MODEL_ENABLED", True)
    monkeypatch.setattr(provider, "HF_WARMUP_ON_STARTUP", False)
    monkeypatch.setattr(provider, "HF_CPU_THREADS", None)
    monkeypatch.setattr(provider, "_tokenizer", None)
    monkeypatch.setattr(provider, "_model", None)
    monkeypatch.setattr(provider, "_get_device_dtype", lambda: "dtype")
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=download))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(get_num_threads=lambda: 1))
    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(
            AutoTokenizer=SimpleNamespace(from_pretrained=load_tokenizer),
            AutoModelForCausalLM=SimpleNamespace(from_pretrained=load_model),
        ),
    )
    assert provider.load_hf_model(provider.HF_MODEL_NAME, provider.HF_MODEL_REVISION) == (
        tokenizer,
        model,
    )
    assert calls[0] == (
        "snapshot",
        {
            "repo_id": provider.HF_MODEL_NAME,
            "revision": provider.HF_MODEL_REVISION,
            "local_files_only": True,
        },
    )
    assert calls[1] == ("tokenizer", str(snapshot), {"local_files_only": True})
    assert calls[2] == (
        "model",
        str(snapshot),
        {"dtype": "dtype", "device_map": "auto", "local_files_only": True},
    )
    assert provider.local_model_ready()


def test_missing_snapshot_fails_closed(monkeypatch):
    def missing(**kwargs):
        raise OSError("snapshot absent")

    monkeypatch.setattr(provider, "HF_LOCAL_FILES_ONLY", True)
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=missing))
    with pytest.raises(OSError, match="snapshot absent"):
        provider._pretrained_source("owner/model", "revision")


def test_online_source_retains_revision(monkeypatch):
    monkeypatch.setattr(provider, "HF_LOCAL_FILES_ONLY", False)
    assert provider._pretrained_source("owner/model", "revision") == (
        "owner/model",
        {"revision": "revision"},
    )
