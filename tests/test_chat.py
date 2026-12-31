from __future__ import annotations

from typing import Any

from loop_core.chat import HELP, answer_from_snapshot, answer_question
from loop_core.traces import make_trace


def snapshot() -> dict[str, Any]:
    finding = make_trace(
        "ai-qa-website-tester",
        "verify",
        "finding.reported",
        severity="error",
        payload={"title": "Broken checkout"},
        timestamp="2026-12-31T04:00:00Z",
    )
    action = make_trace(
        "ai-email-admin-agent",
        "operate",
        "action.completed",
        timestamp="2026-12-31T05:00:00Z",
    )
    return {
        "total_traces": 10,
        "by_pillar": {"operate": 6, "verify": 3, "govern": 1},
        "by_severity": {"info": 7, "warning": 2, "error": 1},
        "by_repo": {"ai-qa-website-tester": 3, "ai-email-admin-agent": 6},
        "latest_per_repo": {"ai-qa-website-tester": finding},
        "recent": [action, finding],
        "findings": [finding],
        "findings_total": 1,
        "audit_events": [],
        "audit_total": 0,
        "registry": {
            "source": "file",
            "active_model": {
                "version": "v2",
                "base_model": "gemma3:4b",
                "status": "promoted",
                "eval_metrics": {"score": 0.91},
            },
        },
    }


def test_help_and_empty_question() -> None:
    assert answer_question("", snapshot()) == HELP
    assert answer_question("help", snapshot()) == HELP
    assert answer_from_snapshot(snapshot(), "what can you do?") == HELP


def test_total_and_summary() -> None:
    answer = answer_question("how many traces in total?", snapshot())
    assert answer.startswith("10 trace(s).")
    assert "operate: 6" in answer
    assert "1 finding(s)" in answer


def test_pillar_and_pillars() -> None:
    assert answer_question("verify pillar?", snapshot()) == "Verify: 3 trace(s)."
    assert "operate: 6" in answer_question("by pillar", snapshot())


def test_repo_by_name_and_token() -> None:
    answer = answer_question("how is ai-qa-website-tester doing?", snapshot())
    assert answer.startswith("ai-qa-website-tester: 3 trace(s).")
    assert "finding.reported" in answer
    assert answer_question("email traces?", snapshot()).startswith(
        "ai-email-admin-agent: 6 trace(s)."
    )


def test_severity_questions() -> None:
    assert answer_question("any errors?", snapshot()) == "1 error trace(s) out of 10."
    assert "warning: 2" in answer_question("severity breakdown", snapshot())


def test_findings_and_audit() -> None:
    answer = answer_question("latest findings?", snapshot())
    assert "1 finding(s)" in answer
    assert "Broken checkout" in answer
    assert answer_question("any rollbacks?", snapshot()) == "No govern/audit events yet."


def test_active_model_dict_and_string() -> None:
    answer = answer_question("what is the active model?", snapshot())
    assert "Active model: v2" in answer
    assert "eval score 0.91" in answer
    assert "registry source: file" in answer
    plain = {"registry": {"source": "url", "active_model": "gemma3:4b"}}
    assert answer_question("registry model?", plain) == (
        "Active model: gemma3:4b, registry source: url."
    )
    assert answer_question("active model?", {}) == "No active model in the registry."


def test_latest_activity_and_unknown() -> None:
    answer = answer_question("what happened recently?", snapshot())
    assert answer.startswith("Most recent:")
    assert "action.completed" in answer
    assert HELP in answer_question("tell me a joke", snapshot())


def test_partial_snapshot_and_demo_note() -> None:
    assert answer_question("total?", {}) == (
        "0 trace(s). By pillar — none. By severity — none. 0 finding(s), 0 audit event(s)."
    )
    demo = {"demo": True, "total_traces": 2, "by_pillar": {"operate": 2}}
    assert "demo data" in answer_question("operate?", demo)
    assert answer_question("latest?", {}) == "No traces yet."
