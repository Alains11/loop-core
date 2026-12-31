from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from loop_core.registry import (
    load_registry,
    normalize_registry,
    registry_active_url,
    registry_model,
    resolve_model,
    select_model,
    select_model_with_source,
)


@pytest.fixture(autouse=True)
def clean_registry_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LOOP_REGISTRY_URL", "LOOP_REGISTRY_FILE", "OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)


def test_registry_model_single_entry_and_active_wrappers() -> None:
    assert registry_model({"model": "gemma3:4b", "status": "promoted"}) == "gemma3:4b"
    assert registry_model({"active_model": "llama3.2:3b"}) == "llama3.2:3b"
    assert registry_model({"active": {"name": "m1"}}) == "m1"
    assert registry_model({"model": "m1", "status": "candidate"}) is None
    assert registry_model("garbage") is None
    assert registry_model({}) is None


def test_registry_model_list_requires_gate_evidence_and_ranks() -> None:
    payload = {
        "models": [
            {"model": "no-evidence"},
            {"model": "gate-only", "gate_passed": True, "promoted_at": "2026-12-30T00:00:00Z"},
            {"model": "promoted-old", "status": "promoted", "promoted_at": "2026-12-29T00:00:00Z"},
            {"model": "promoted-new", "status": "promoted", "promoted_at": "2026-12-31T00:00:00Z"},
            {"model": "rejected", "status": "rejected"},
        ]
    }
    assert registry_model(payload) == "promoted-new"
    assert registry_model([{"model": "bare"}]) is None
    assert registry_model([{"model": "bare", "status": "approved"}]) == "bare"


def test_registry_active_url() -> None:
    assert registry_active_url("http://127.0.0.1:8080/") == (
        "http://127.0.0.1:8080/api/registry/active"
    )
    assert registry_active_url("http://127.0.0.1:8080/api/registry/active") == (
        "http://127.0.0.1:8080/api/registry/active"
    )


def test_select_model_from_file(tmp_path: Path) -> None:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"model": "from-file", "status": "promoted"}), encoding="utf-8")
    assert select_model(registry_file=str(path)) == "from-file"
    assert select_model_with_source(registry_file=str(path)) == ("from-file", "registry")


def test_select_model_url_beats_file_and_file_is_fallback(tmp_path: Path) -> None:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"active_model": "from-file"}), encoding="utf-8")

    def good_fetch(url: str, timeout: float) -> Any:
        assert url.endswith("/api/registry/active")
        return {"active_model": "from-url"}

    assert (
        select_model(
            registry_url="http://registry.local", registry_file=str(path), fetch_json=good_fetch
        )
        == "from-url"
    )

    def bad_fetch(url: str, timeout: float) -> Any:
        raise OSError("unreachable")

    assert (
        select_model(
            registry_url="http://registry.local", registry_file=str(path), fetch_json=bad_fetch
        )
        == "from-file"
    )


def test_select_model_env_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"active_model": "env-file-model"}), encoding="utf-8")
    monkeypatch.setenv("LOOP_REGISTRY_FILE", str(path))
    assert select_model() == "env-file-model"

    monkeypatch.delenv("LOOP_REGISTRY_FILE")
    monkeypatch.setenv("OLLAMA_MODEL", "env-default")
    assert select_model() == "env-default"
    assert select_model("explicit-default") == "explicit-default"

    monkeypatch.delenv("OLLAMA_MODEL")
    assert select_model() == "gemma3:4b"
    assert select_model_with_source() == ("gemma3:4b", "default")


def test_select_model_never_raises_on_bad_file(tmp_path: Path) -> None:
    path = tmp_path / "registry.json"
    path.write_text("{not json", encoding="utf-8")
    assert select_model("fallback", registry_file=str(path)) == "fallback"
    assert select_model("fallback", registry_file=str(tmp_path / "missing.json")) == "fallback"
    ineligible = tmp_path / "ineligible.json"
    ineligible.write_text(json.dumps({"models": [{"model": "x"}]}), encoding="utf-8")
    assert select_model("fallback", registry_file=str(ineligible)) == "fallback"


def test_resolve_model_explicit_wins() -> None:
    assert resolve_model("cli-model") == ("cli-model", "explicit")
    assert resolve_model(None, "fallback") == ("fallback", "default")


def test_normalize_registry_ledger_strips_sensitive_fields() -> None:
    raw = {
        "active_version": "v2",
        "models": {
            "v2": {
                "version": "v2",
                "base_model": "gemma3:4b",
                "status": "promoted",
                "adapter_path": "/secret/weights",
                "dataset_sha256": "abc",
                "hyperparameters": {"lr": 0.1},
            }
        },
        "history": [{"event": "promoted"}],
    }
    normalized = normalize_registry(raw, source="file")
    assert normalized["source"] == "file"
    assert normalized["active_version"] == "v2"
    assert normalized["active_model"]["version"] == "v2"
    assert "adapter_path" not in normalized["active_model"]
    assert "dataset_sha256" not in normalized["models"][0]
    assert normalized["history"] == [{"event": "promoted"}]
    assert normalized["error"] is None


def test_normalize_registry_single_entry_and_demo_on_garbage() -> None:
    single = normalize_registry(
        {"version": "v1", "base_model": "llama3.2:3b", "status": "promoted"}, source="url"
    )
    assert single["active_version"] == "v1"
    assert single["source"] == "url"
    demo = normalize_registry("garbage", source="file")
    assert demo["source"] == "demo"
    assert demo["error"] is not None
    assert normalize_registry({}, source="file")["source"] == "demo"


def test_load_registry_file_and_demo_fallbacks(tmp_path: Path) -> None:
    assert load_registry(None)["source"] == "demo"
    assert load_registry(None)["error"] is None
    missing = load_registry(tmp_path / "missing.json")
    assert missing["source"] == "demo"
    assert "not found" in missing["error"]

    path = tmp_path / "registry.json"
    path.write_text(
        json.dumps({"active_version": "v1", "models": [{"version": "v1", "base_model": "m"}]}),
        encoding="utf-8",
    )
    loaded = load_registry(path)
    assert loaded["source"] == "file"
    assert loaded["active_version"] == "v1"
