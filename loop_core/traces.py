"""Suite trace contract: JSONL events shared by all The Loop repos.

Every trace is a JSON object with exactly these fields::

    trace_id   str, uuid4 hex by default
    repo       str, non-empty (e.g. "ai-qa-website-tester")
    pillar     "operate" | "verify" | "govern"
    event      str, non-empty, dotted (e.g. "finding.reported")
    severity   "debug" | "info" | "warning" | "error" | "critical"
               (default "info")
    payload    dict (default {})
    timestamp  ISO-8601 UTC, e.g. "2026-12-31T04:00:00Z"

Two reading postures, matching the suite as built:

- Strict (emitters): :func:`make_trace`, :func:`validate_trace`,
  :func:`emit_trace`, and :func:`read_traces` validate the contract
  exactly and raise ``ValueError`` on any violation.
- Tolerant (monitors/dashboards): :func:`normalize_trace`,
  :func:`read_trace_file`, and :func:`read_traces_dir` never raise on a
  sloppy line; malformed lines are skipped and counted, missing fields
  get safe defaults, and unknown severities are coerced, so a dashboard
  never goes blank because one repo wrote a bad line.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PILLARS = ("operate", "verify", "govern")
SEVERITIES = ("debug", "info", "warning", "error", "critical")
TRACE_FIELDS = (
    "trace_id",
    "repo",
    "pillar",
    "event",
    "severity",
    "payload",
    "timestamp",
)

# Severity rank for "worst first" ordering; higher is worse.
SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES)}


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_timestamp(value: str) -> datetime:
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp tolerantly; ``None`` if unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _parse_timestamp(value).astimezone(UTC)
    except ValueError:
        return None


def make_trace(
    repo: str,
    pillar: str,
    event: str,
    severity: str = "info",
    payload: dict[str, Any] | None = None,
    trace_id: str | None = None,
    timestamp: str | datetime | None = None,
) -> dict[str, Any]:
    """Build one validated trace dict in canonical field order."""
    if timestamp is None:
        stamp = _format_timestamp(datetime.now(UTC))
    elif isinstance(timestamp, datetime):
        stamp = _format_timestamp(timestamp)
    else:
        stamp = timestamp
    trace: dict[str, Any] = {
        "trace_id": trace_id if trace_id is not None else uuid.uuid4().hex,
        "repo": repo,
        "pillar": pillar,
        "event": event,
        "severity": severity,
        "payload": dict(payload) if payload is not None else {},
        "timestamp": stamp,
    }
    validate_trace(trace)
    return trace


def validate_trace(obj: Any) -> dict[str, Any]:
    """Validate ``obj`` against the trace contract.

    Returns the trace unchanged on success; raises ``ValueError`` with a
    specific reason on any violation: not a dict, missing/extra fields,
    empty ``repo``/``event``/``trace_id``, invalid ``pillar``/``severity``,
    non-dict (or non-JSON-serializable) ``payload``, or a ``timestamp``
    that is not ISO-8601.
    """
    if not isinstance(obj, dict):
        raise ValueError(f"trace must be a dict, got {type(obj).__name__}")
    fields = set(obj)
    if fields != set(TRACE_FIELDS):
        missing = sorted(set(TRACE_FIELDS) - fields)
        extra = sorted(fields - set(TRACE_FIELDS))
        raise ValueError(
            f"trace fields must be exactly {list(TRACE_FIELDS)}; missing={missing} extra={extra}"
        )
    for name in ("trace_id", "repo", "event"):
        value = obj[name]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"trace {name} must be a non-empty string")
    if obj["pillar"] not in PILLARS:
        raise ValueError(f"trace pillar must be one of {PILLARS}, got {obj['pillar']!r}")
    if obj["severity"] not in SEVERITIES:
        raise ValueError(f"trace severity must be one of {SEVERITIES}, got {obj['severity']!r}")
    if not isinstance(obj["payload"], dict):
        raise ValueError(f"trace payload must be a dict, got {type(obj['payload']).__name__}")
    try:
        json.dumps(obj["payload"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"trace payload must be JSON-serializable: {exc}") from exc
    timestamp = obj["timestamp"]
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError("trace timestamp must be a non-empty ISO-8601 string")
    try:
        _parse_timestamp(timestamp)
    except ValueError as exc:
        raise ValueError(f"trace timestamp must be ISO-8601, got {timestamp!r}") from exc
    return obj


def emit_trace(path: str | Path, trace: dict[str, Any]) -> dict[str, Any]:
    """Validate and append ``trace`` as one JSONL line to ``path``.

    Parent directories are created. Returns the trace written.
    """
    validate_trace(trace)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(trace, ensure_ascii=False) + "\n")
    return trace


def read_traces(path: str | Path) -> list[dict[str, Any]]:
    """Read and validate every trace in a JSONL file.

    A missing file reads as ``[]``; blank lines are skipped. A malformed
    or contract-violating line raises ``ValueError`` naming the line.
    """
    target = Path(path)
    if not target.exists():
        return []
    traces: list[dict[str, Any]] = []
    for number, line in enumerate(target.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            traces.append(validate_trace(json.loads(line)))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"{target}:{number}: invalid trace: {exc}") from exc
    return traces


def _clean_str(value: Any, default: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return default


def normalize_trace(obj: Any, fallback_id: str = "unknown") -> dict[str, Any] | None:
    """Normalize one decoded JSON value into a trace dict, or ``None``.

    Only non-dict values are rejected. Everything else is coerced:
    missing/blank strings get defaults, pillar is lowercased (unknown
    pillars are kept so new pillars show up instead of vanishing),
    unknown severity becomes ``"info"``, non-dict payload becomes
    ``{"value": ...}``, and extra fields are dropped.
    """
    if not isinstance(obj, dict):
        return None
    pillar = _clean_str(obj.get("pillar"), "unknown").lower()
    severity = _clean_str(obj.get("severity"), "info").lower()
    if severity not in SEVERITIES:
        severity = "info"
    payload = obj.get("payload")
    if not isinstance(payload, dict):
        payload = {} if payload is None else {"value": payload}
    timestamp = obj.get("timestamp")
    return {
        "trace_id": _clean_str(obj.get("trace_id"), fallback_id),
        "repo": _clean_str(obj.get("repo"), "unknown"),
        "pillar": pillar,
        "event": _clean_str(obj.get("event"), "unknown"),
        "severity": severity,
        "payload": payload,
        "timestamp": timestamp if isinstance(timestamp, str) else "",
    }


@dataclass
class TraceReadResult:
    """Traces read from disk plus how much was skipped and where from."""

    traces: list[dict[str, Any]] = field(default_factory=list)
    skipped_lines: int = 0
    files: list[str] = field(default_factory=list)


def read_trace_file(path: str | Path) -> TraceReadResult:
    """Read one JSONL file tolerantly; missing file reads as empty."""
    target = Path(path)
    result = TraceReadResult(files=[str(target)] if target.is_file() else [])
    if not target.is_file():
        return result
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        result.skipped_lines += 1
        return result
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            decoded = json.loads(line)
        except json.JSONDecodeError:
            result.skipped_lines += 1
            continue
        trace = normalize_trace(decoded, fallback_id=f"{target.name}:{number}")
        if trace is None:
            result.skipped_lines += 1
            continue
        result.traces.append(trace)
    return result


def find_trace_files(traces_dir: str | Path) -> list[Path]:
    """All ``*.jsonl`` files under a directory (recursive), sorted.

    A path that is itself a ``.jsonl`` file counts as a one-file dir, so
    a traces-dir option accepts either a folder of per-repo logs or one log.
    """
    root = Path(traces_dir)
    if root.is_file():
        return [root]
    if not root.is_dir():
        return []
    return sorted(root.rglob("*.jsonl"))


def read_traces_dir(traces_dir: str | Path) -> TraceReadResult:
    """Read every trace file under ``traces_dir``, merged in file order."""
    combined = TraceReadResult()
    for path in find_trace_files(traces_dir):
        part = read_trace_file(path)
        combined.traces.extend(part.traces)
        combined.skipped_lines += part.skipped_lines
        combined.files.extend(part.files)
    return combined


def sort_traces(traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Traces oldest-first; unparseable timestamps sort first (epoch)."""
    epoch = datetime.min.replace(tzinfo=UTC)
    return sorted(traces, key=lambda t: parse_timestamp(t.get("timestamp")) or epoch)
