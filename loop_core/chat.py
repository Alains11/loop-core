"""Snapshot chat: deterministic answers from a dashboard snapshot.

No model calls, no external services — keyword routing over the same
snapshot a dashboard renders, so answers can never disagree with the
panels. Generic over the suite snapshot shape; every key is optional::

    {
      "demo": bool,                      # label answers as demo data
      "total_traces": int,
      "by_pillar": {"operate": int, "verify": int, "govern": int},
      "by_severity": {"debug": int, ..., "critical": int},
      "by_repo": {repo: int, ...},
      "latest_per_repo": {repo: trace, ...},
      "recent": [trace, ...],            # most recent first
      "findings": [trace, ...],
      "findings_total": int,
      "audit_events": [trace, ...],
      "audit_total": int,
      "registry": {                      # normalize_registry() shape
        "source": str,
        "active_model": entry dict | str | None,
      },
      "active_model": entry dict | str,  # alternative to registry.*
    }

Missing counts fall back to the lengths of the lists present, so a
partial snapshot still answers instead of raising.
"""

from __future__ import annotations

from typing import Any

from loop_core.traces import PILLARS, SEVERITIES

HELP = (
    "Ask me about: total traces, a pillar (operate/verify/govern), a repo, "
    "errors or severity, findings, the active model / registry, "
    "promotions and rollbacks (audit), or the latest activity."
)

# Repo-name tokens too generic to identify a repo on their own.
_GENERIC_REPO_TOKENS = {"agent", "tester", "the", "loop"}


def _fmt_counts(counts: dict[str, int]) -> str:
    parts = [f"{name}: {count}" for name, count in counts.items() if count]
    return ", ".join(parts) if parts else "none"


def _trace_line(trace: dict[str, Any]) -> str:
    return (
        f"{trace.get('timestamp') or 'no timestamp'} {trace.get('repo', 'unknown')} "
        f"{trace.get('event', 'unknown')} ({trace.get('severity', 'info')})"
    )


def _total(snapshot: dict[str, Any]) -> int:
    total = snapshot.get("total_traces")
    if isinstance(total, int):
        return total
    by_pillar = snapshot.get("by_pillar") or {}
    if by_pillar:
        return sum(int(c) for c in by_pillar.values())
    return len(snapshot.get("recent") or [])


def _active_model_answer(snapshot: dict[str, Any], demo_note: str) -> str:
    registry = snapshot.get("registry") or {}
    active = registry.get("active_model") or snapshot.get("active_model")
    if not active:
        return f"No active model in the registry{demo_note}."
    source = registry.get("source", "unknown")
    if isinstance(active, str):
        return f"Active model: {active}, registry source: {source}{demo_note}."
    metrics = active.get("eval_metrics") or {}
    score = f", eval score {metrics['score']}" if "score" in metrics else ""
    name = active.get("version") or active.get("model") or active.get("name") or "unknown"
    return (
        f"Active model: {name} "
        f"(base {active.get('base_model', 'unknown')}, "
        f"status {active.get('status', 'unknown')}{score}), "
        f"registry source: {source}{demo_note}."
    )


def answer_question(question: str, snapshot: dict[str, Any]) -> str:
    """Answer ``question`` deterministically from ``snapshot``."""
    text = question.lower().strip()
    if not text:
        return HELP
    demo_note = " (demo data — no trace files found yet)" if snapshot.get("demo") else ""
    total = _total(snapshot)

    if any(word in text for word in ("help", "what can you", "options")):
        return HELP

    # Registry / active model.
    if any(word in text for word in ("model", "registry", "active", "promoted model")):
        return _active_model_answer(snapshot, demo_note)

    # Audit: promotions, rollbacks, ingestion.
    if any(word in text for word in ("audit", "promotion", "rollback", "rolled back", "ingest")):
        events = snapshot.get("audit_events") or []
        if not events:
            return f"No govern/audit events yet{demo_note}."
        lines = "; ".join(_trace_line(t) for t in events[:5])
        return f"{snapshot.get('audit_total', len(events))} audit event(s). Latest: {lines}."

    # Findings.
    if any(word in text for word in ("finding", "bug", "crash", "issue")):
        findings = snapshot.get("findings") or []
        if not findings:
            return f"No findings reported{demo_note}."
        lines = "; ".join(
            f"{t.get('repo', 'unknown')}: "
            f"{(t.get('payload') or {}).get('title', t.get('event', 'unknown'))} "
            f"({t.get('severity', 'info')})"
            for t in findings[:5]
        )
        return f"{snapshot.get('findings_total', len(findings))} finding(s). Latest: {lines}."

    # Severity.
    for severity in SEVERITIES:
        if severity in text or (severity == "error" and "errors" in text):
            count = (snapshot.get("by_severity") or {}).get(severity, 0)
            return f"{count} {severity} trace(s) out of {total}{demo_note}."
    if "severity" in text or "worst" in text:
        return f"By severity — {_fmt_counts(snapshot.get('by_severity') or {})}{demo_note}."

    # A specific repo.
    for repo, count in (snapshot.get("by_repo") or {}).items():
        tokens = [t for t in repo.split("-") if len(t) >= 4 and t not in _GENERIC_REPO_TOKENS]
        if repo in text or any(token in text for token in tokens):
            latest = (snapshot.get("latest_per_repo") or {}).get(repo)
            latest_text = f" Latest: {_trace_line(latest)}." if latest else ""
            return f"{repo}: {count} trace(s).{latest_text}{demo_note}"

    # A pillar.
    for pillar in PILLARS:
        if pillar in text:
            count = (snapshot.get("by_pillar") or {}).get(pillar, 0)
            return f"{pillar.capitalize()}: {count} trace(s){demo_note}."
    if "pillar" in text:
        return f"By pillar — {_fmt_counts(snapshot.get('by_pillar') or {})}{demo_note}."

    # Latest / recent activity.
    if any(word in text for word in ("latest", "recent", "last", "activity", "happened")):
        recent = snapshot.get("recent") or []
        if not recent:
            return f"No traces yet{demo_note}."
        lines = "; ".join(_trace_line(t) for t in recent[:5])
        return f"Most recent: {lines}{demo_note}."

    # Totals / summary fallback.
    if any(word in text for word in ("total", "how many", "summary", "status", "overview")):
        return (
            f"{total} trace(s){demo_note}. "
            f"By pillar — {_fmt_counts(snapshot.get('by_pillar') or {})}. "
            f"By severity — {_fmt_counts(snapshot.get('by_severity') or {})}. "
            f"{snapshot.get('findings_total', len(snapshot.get('findings') or []))} finding(s), "
            f"{snapshot.get('audit_total', len(snapshot.get('audit_events') or []))} "
            f"audit event(s)."
        )

    return f"I don't have an answer for that from the snapshot. {HELP}"


def answer_from_snapshot(snapshot: dict[str, Any], question: str) -> str:
    """Snapshot-first alias for :func:`answer_question`."""
    return answer_question(question, snapshot)
