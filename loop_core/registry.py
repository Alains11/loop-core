"""Registry-driven model selection for The Loop.

The model an Operate agent runs is chosen from the model registry
produced by the govern pillar (ai-model-retrain-pipeline), so a newly
promoted model is picked up without a code or config change:

- ``LOOP_REGISTRY_URL``: base URL of the registry service; the active
  model is fetched from ``GET {url}/api/registry/active`` (a URL already
  ending in that path is used as-is).
- ``LOOP_REGISTRY_FILE``: path to a JSON file with the same payload,
  for local/offline use.

Only gate-passed / promoted models are eligible. Registry payload
shapes are intentionally flexible (the registry schema is still
settling), so all of these are understood:

- ``{"model": "gemma3:4b", "status": "promoted"}`` (also ``name`` /
  ``model_name`` / ``id`` / ``ollama_model`` for the name, ``state`` /
  ``stage`` for the status, boolean ``gate_passed`` / ``promoted``)
- ``{"active": {...entry...}}`` or ``{"active_model": "gemma3:4b"}``
- ``{"models": [...entries...]}`` (also ``entries`` / ``registry`` /
  ``data``), or a bare list of entries

A single-object payload (top-level entry, or under ``active``) is the
registry's own active selection, so it is accepted unless it carries an
explicitly disqualifying status (e.g. ``candidate``, ``rejected``).
Entries in a list must carry positive evidence of having passed the
gate: an eligible status (``promoted``, ``gate_passed``, ``passed``,
``approved``, ``active``, ``production``, ``live``) or a true
``gate_passed``/``promoted`` flag. Among eligible entries, promoted
beats merely gate-passed, then the latest promotion/update timestamp.

Any failure — no registry configured, unreachable URL, unreadable or
malformed file, no eligible model — falls back to the current default:
``$OLLAMA_MODEL`` or ``gemma3:4b``. Selection never raises.

For dashboards, :func:`normalize_registry` / :func:`load_registry`
(the loop-monitor client) normalize the on-disk ledger and registry API
shapes into one display shape, stripping sensitive fields and falling
back to clearly-labelled demo data instead of raising.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

REGISTRY_URL_ENV = "LOOP_REGISTRY_URL"
REGISTRY_FILE_ENV = "LOOP_REGISTRY_FILE"
REGISTRY_ACTIVE_PATH = "/api/registry/active"
DEFAULT_MODEL = "gemma3:4b"
DEFAULT_TIMEOUT_SECONDS = 5.0

_NAME_KEYS = ("model", "model_name", "name", "ollama_model", "id")
_STATUS_KEYS = ("status", "state", "stage")
_FLAG_KEYS = ("gate_passed", "promoted", "passed_gate", "is_promoted", "is_active")
_TIMESTAMP_KEYS = ("promoted_at", "updated_at", "created_at", "timestamp")
_LIST_KEYS = ("models", "entries", "registry", "data", "items")

# Higher rank wins when several entries are eligible.
_ELIGIBLE_STATUSES = {
    "promoted": 3,
    "production": 3,
    "prod": 3,
    "live": 3,
    "active": 2,
    "gate_passed": 2,
    "gate-passed": 2,
    "passed": 2,
    "approved": 2,
}
_DISQUALIFYING_STATUSES = {
    "candidate",
    "draft",
    "training",
    "evaluating",
    "pending",
    "failed",
    "gate_failed",
    "gate-failed",
    "rejected",
    "archived",
    "deprecated",
    "retired",
    "inactive",
}


def _entry_name(entry: dict[str, Any]) -> str | None:
    for key in _NAME_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _entry_status(entry: dict[str, Any]) -> str | None:
    for key in _STATUS_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return None


def _entry_gate_flag(entry: dict[str, Any]) -> bool | None:
    """True/False if the entry carries an explicit gate/promotion flag."""
    for key in _FLAG_KEYS:
        value = entry.get(key)
        if isinstance(value, bool):
            return value
    for key in ("gate", "gates"):
        nested = entry.get(key)
        if isinstance(nested, dict):
            for flag in ("passed", "gate_passed", "promoted"):
                value = nested.get(flag)
                if isinstance(value, bool):
                    return value
    return None


def _entry_rank(entry: dict[str, Any], *, require_evidence: bool) -> int | None:
    """Eligibility rank for an entry, or None if it must not be selected."""
    status = _entry_status(entry)
    flag = _entry_gate_flag(entry)
    if status in _DISQUALIFYING_STATUSES or flag is False:
        return None
    if status in _ELIGIBLE_STATUSES:
        return _ELIGIBLE_STATUSES[status]
    if flag is True:
        return 2
    if status is not None:
        # An unrecognized status is not evidence of passing the gate.
        return None
    # No status information at all: only acceptable for a payload that
    # is itself the registry's active selection, not a list entry.
    return None if require_evidence else 1


def _entry_timestamp(entry: dict[str, Any]) -> str:
    for key in _TIMESTAMP_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _select_from_entries(entries: list[Any], *, require_evidence: bool) -> str | None:
    best: tuple[int, str, str] | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = _entry_name(entry)
        if name is None:
            continue
        rank = _entry_rank(entry, require_evidence=require_evidence)
        if rank is None:
            continue
        candidate = (rank, _entry_timestamp(entry), name)
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    return best[2] if best else None


def registry_model(payload: Any) -> str | None:
    """Extract the eligible (gate-passed/promoted) model from a payload.

    Pure parsing over the flexible shapes described in the module
    docstring; returns ``None`` when nothing eligible is present.
    """
    if isinstance(payload, list):
        return _select_from_entries(payload, require_evidence=True)
    if not isinstance(payload, dict):
        return None

    active = payload.get("active")
    if isinstance(active, dict):
        selected = _select_from_entries([active], require_evidence=False)
        if selected:
            return selected
    elif isinstance(active, str) and active.strip():
        return active.strip()
    active_model = payload.get("active_model")
    if isinstance(active_model, str) and active_model.strip():
        return active_model.strip()
    if isinstance(active_model, dict):
        selected = _select_from_entries([active_model], require_evidence=False)
        if selected:
            return selected

    for key in _LIST_KEYS:
        entries = payload.get(key)
        if isinstance(entries, list):
            selected = _select_from_entries(entries, require_evidence=True)
            if selected:
                return selected

    # Top-level single entry: the registry's active selection.
    return _select_from_entries([payload], require_evidence=False)


def registry_active_url(base_url: str) -> str:
    """Full ``/api/registry/active`` URL for a configured base URL."""
    url = base_url.strip().rstrip("/")
    if url.endswith(REGISTRY_ACTIVE_PATH):
        return url
    return url + REGISTRY_ACTIVE_PATH


def _fetch_json(url: str, timeout: float) -> Any:
    """GET ``url`` and parse JSON. Seam for tests; may raise."""
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    # The registry is a local/internal service; env proxies must not
    # intercept (or break) the lookup.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def select_model_with_source(
    default: str | None = None,
    *,
    registry_url: str | None = None,
    registry_file: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    fetch_json: Callable[[str, float], Any] | None = None,
) -> tuple[str, str]:
    """Like :func:`select_model`, also returning where the model came from.

    Source is ``"registry"`` when a gate-passed/promoted model was read
    from the registry URL or file, else ``"default"``.
    """
    fallback = default or os.getenv("OLLAMA_MODEL") or DEFAULT_MODEL
    url = registry_url if registry_url is not None else os.getenv(REGISTRY_URL_ENV)
    file = registry_file if registry_file is not None else os.getenv(REGISTRY_FILE_ENV)

    if url:
        try:
            payload = (fetch_json or _fetch_json)(registry_active_url(url), timeout)
            selected = registry_model(payload)
            if selected:
                return selected, "registry"
        except Exception:  # noqa: BLE001 - registry must never break selection
            pass  # fall through to file / default

    if file:
        try:
            payload = json.loads(Path(file).read_text(encoding="utf-8"))
            selected = registry_model(payload)
            if selected:
                return selected, "registry"
        except Exception:  # noqa: BLE001 - registry must never break selection
            pass  # fall through to default

    return fallback, "default"


def select_model(
    default: str | None = None,
    *,
    registry_url: str | None = None,
    registry_file: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    fetch_json: Callable[[str, float], Any] | None = None,
) -> str:
    """Return the registry's gate-passed/promoted model, or the fallback.

    Tries ``LOOP_REGISTRY_URL`` first, then ``LOOP_REGISTRY_FILE``
    (explicit arguments override the environment), and finally falls
    back to ``default``, else ``$OLLAMA_MODEL``, else ``gemma3:4b`` —
    the pre-registry behavior. Never raises.
    """
    model, _source = select_model_with_source(
        default,
        registry_url=registry_url,
        registry_file=registry_file,
        timeout=timeout,
        fetch_json=fetch_json,
    )
    return model


def resolve_model(
    explicit: str | None = None,
    default: str | None = None,
    *,
    registry_url: str | None = None,
    registry_file: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    fetch_json: Callable[[str, float], Any] | None = None,
) -> tuple[str, str]:
    """Return ``(model_name, source)``: explicit wins, then registry, then default.

    Source is ``"explicit"`` / ``"registry"`` / ``"default"``. An explicit
    model (e.g. a CLI ``--model`` flag) short-circuits the registry lookup.
    """
    if explicit:
        return explicit, "explicit"
    return select_model_with_source(
        default,
        registry_url=registry_url,
        registry_file=registry_file,
        timeout=timeout,
        fetch_json=fetch_json,
    )


# --- Dashboard normalization (loop-monitor registry client) ---

# Fields never surfaced by a dashboard: show which model is active and
# how it scored, never where its weights live.
SENSITIVE_FIELDS = ("adapter_path", "dataset_sha256", "hyperparameters")

DEMO_ACTIVE_MODEL: dict[str, Any] = {
    "version": "demo-v1",
    "base_model": "llama3.2:3b",
    "backend": "ollama",
    "status": "promoted",
    "eval_metrics": {"score": 0.87},
    "created_at": "2026-12-31T00:00:00Z",
}


def _sanitize_entry(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    return {k: v for k, v in entry.items() if k not in SENSITIVE_FIELDS}


def _demo_registry(error: str | None = None) -> dict[str, Any]:
    return {
        "source": "demo",
        "active_version": DEMO_ACTIVE_MODEL["version"],
        "active_model": dict(DEMO_ACTIVE_MODEL),
        "models": [dict(DEMO_ACTIVE_MODEL)],
        "history": [],
        "error": error,
    }


def normalize_registry(raw: Any, source: str) -> dict[str, Any]:
    """Normalize any known registry payload shape; demo on garbage.

    Accepted shapes: the on-disk ledger (``models`` as dict or list), the
    ``/api/registry/models`` response, the ``/api/registry/active``
    single-entry response, and ``{"model": entry}`` wrappers. Returns::

        {
          "source": "file" | "url" | "demo",
          "active_version": str | None,
          "active_model": entry dict | None,
          "models": [entry dict, ...],
          "history": [event dict, ...],
          "error": str | None,   # why demo fallback happened, if it did
        }
    """
    if not isinstance(raw, dict):
        return _demo_registry(f"registry payload was {type(raw).__name__}, not an object")

    models_raw = raw.get("models")
    models: list[dict[str, Any]] = []
    if isinstance(models_raw, dict):
        models = [e for e in (_sanitize_entry(v) for v in models_raw.values()) if e]
    elif isinstance(models_raw, list):
        models = [e for e in (_sanitize_entry(v) for v in models_raw) if e]

    active_version = raw.get("active_version")
    if not isinstance(active_version, str) or not active_version:
        active_version = None

    active_model = _sanitize_entry(raw.get("model")) or _sanitize_entry(raw.get("active_model"))
    if active_model is None and active_version is not None:
        active_model = next((m for m in models if m.get("version") == active_version), None)
    if active_model is None and "version" in raw and "base_model" in raw:
        # Single-entry response from GET /api/registry/active.
        active_model = _sanitize_entry(raw)
    if active_model is not None:
        if active_version is None and isinstance(active_model.get("version"), str):
            active_version = active_model["version"]
        if not any(m.get("version") == active_model.get("version") for m in models):
            models.append(active_model)

    history_raw = raw.get("history")
    history = (
        [h for h in history_raw if isinstance(h, dict)] if isinstance(history_raw, list) else []
    )

    if active_model is None and not models:
        return _demo_registry("registry payload had no models")
    return {
        "source": source,
        "active_version": active_version,
        "active_model": active_model,
        "models": sorted(models, key=lambda m: str(m.get("version", ""))),
        "history": history,
        "error": None,
    }


def load_registry(source: str | Path | None, timeout: float = 2.0) -> dict[str, Any]:
    """Load the registry from a file path or http(s) URL; demo fallback.

    ``None``/empty means "not configured" and returns demo data with no
    error. A configured-but-unreadable source also returns demo data,
    with ``error`` explaining why, so the dashboard can say so honestly.
    """
    if source is None or (isinstance(source, str) and not source.strip()):
        return _demo_registry()
    text = str(source).strip()
    if text.startswith(("http://", "https://")):
        try:
            request = urllib.request.Request(text, headers={"Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError, urllib.error.URLError) as exc:
            return _demo_registry(f"could not read registry URL: {exc}")
        return normalize_registry(raw, source="url")
    path = Path(text)
    if not path.is_file():
        return _demo_registry(f"registry file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _demo_registry(f"could not read registry file: {exc}")
    return normalize_registry(raw, source="file")
