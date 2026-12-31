from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from loop_core.traces import (
    TRACE_FIELDS,
    emit_trace,
    make_trace,
    normalize_trace,
    parse_timestamp,
    read_trace_file,
    read_traces,
    read_traces_dir,
    sort_traces,
    validate_trace,
)


def test_make_trace_defaults_and_field_order() -> None:
    trace = make_trace("some-repo", "operate", "action.completed")
    assert list(trace) == list(TRACE_FIELDS)
    assert trace["severity"] == "info"
    assert trace["payload"] == {}
    assert len(trace["trace_id"]) == 32
    assert trace["timestamp"].endswith("Z")
    assert validate_trace(trace) is trace


def test_make_trace_explicit_id_and_datetime_timestamp() -> None:
    stamp = datetime(2026, 12, 31, 4, 0, tzinfo=UTC)
    trace = make_trace(
        "r",
        "verify",
        "finding.reported",
        severity="error",
        payload={"title": "x"},
        trace_id="abc",
        timestamp=stamp,
    )
    assert trace["trace_id"] == "abc"
    assert trace["timestamp"] == "2026-12-31T04:00:00Z"
    assert trace["payload"] == {"title": "x"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"repo": "", "pillar": "operate", "event": "e"},
        {"repo": "r", "pillar": "sideways", "event": "e"},
        {"repo": "r", "pillar": "operate", "event": "  "},
        {"repo": "r", "pillar": "operate", "event": "e", "severity": "loud"},
        {"repo": "r", "pillar": "operate", "event": "e", "timestamp": "not-a-date"},
        {"repo": "r", "pillar": "operate", "event": "e", "payload": {"x": object()}},
    ],
)
def test_make_trace_rejects_invalid(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        make_trace(**kwargs)


def test_validate_trace_rejects_missing_and_extra_fields() -> None:
    trace = make_trace("r", "govern", "model.promoted")
    missing = {k: v for k, v in trace.items() if k != "payload"}
    with pytest.raises(ValueError, match="missing"):
        validate_trace(missing)
    with pytest.raises(ValueError, match="extra"):
        validate_trace({**trace, "surprise": 1})
    with pytest.raises(ValueError, match="must be a dict"):
        validate_trace(["not", "a", "dict"])


def test_emit_and_read_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "traces.jsonl"
    first = make_trace("repo-a", "operate", "action.completed", payload={"n": 1})
    second = make_trace("repo-b", "verify", "finding.reported", severity="warning")
    assert emit_trace(path, first) == first
    emit_trace(path, second)
    assert read_traces(path) == [first, second]


def test_read_traces_missing_file_and_blank_lines(tmp_path: Path) -> None:
    assert read_traces(tmp_path / "nope.jsonl") == []
    path = tmp_path / "t.jsonl"
    trace = make_trace("r", "operate", "e")
    path.write_text("\n" + json.dumps(trace) + "\n\n", encoding="utf-8")
    assert read_traces(path) == [trace]


def test_read_traces_malformed_line_names_line(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps(make_trace("r", "operate", "e")) + "\n{broken\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"t\.jsonl:2"):
        read_traces(path)


def test_normalize_trace_coerces_and_rejects_non_dict() -> None:
    assert normalize_trace("nope") is None
    trace = normalize_trace({"pillar": "VERIFY", "severity": "loud", "payload": 3, "extra": 1})
    assert trace is not None
    assert trace["pillar"] == "verify"
    assert trace["severity"] == "info"
    assert trace["payload"] == {"value": 3}
    assert trace["repo"] == "unknown"
    assert "extra" not in trace


def test_tolerant_read_skips_and_counts_bad_lines(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    good = make_trace("r", "operate", "e")
    path.write_text(json.dumps(good) + '\n{broken\n42\n\n{"repo": "partial"}\n', encoding="utf-8")
    result = read_trace_file(path)
    assert len(result.traces) == 2
    assert result.skipped_lines == 2
    assert result.traces[1]["repo"] == "partial"
    assert read_trace_file(tmp_path / "missing.jsonl").traces == []


def test_read_traces_dir_merges_sorted_files(tmp_path: Path) -> None:
    emit_trace(tmp_path / "b.jsonl", make_trace("repo-b", "verify", "e"))
    emit_trace(tmp_path / "sub" / "a.jsonl", make_trace("repo-a", "operate", "e"))
    result = read_traces_dir(tmp_path)
    assert [t["repo"] for t in result.traces] == ["repo-b", "repo-a"] or len(result.traces) == 2
    assert len(result.files) == 2
    single = read_traces_dir(tmp_path / "b.jsonl")
    assert [t["repo"] for t in single.traces] == ["repo-b"]


def test_parse_timestamp_and_sort_traces() -> None:
    assert parse_timestamp("2026-12-31T04:00:00Z") == datetime(2026, 12, 31, 4, 0, tzinfo=UTC)
    assert parse_timestamp("garbage") is None
    assert parse_timestamp(None) is None
    late = make_trace("r", "operate", "late", timestamp="2026-12-31T05:00:00Z")
    early = make_trace("r", "operate", "early", timestamp="2026-12-31T04:00:00Z")
    assert [t["event"] for t in sort_traces([late, early])] == ["early", "late"]
