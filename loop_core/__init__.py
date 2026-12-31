"""loop-core: the shared core for The Loop suite.

One stdlib-only implementation of the three contracts every suite repo
was copying: the trace contract (:mod:`loop_core.traces`), registry
model selection (:mod:`loop_core.registry`), and deterministic snapshot
chat (:mod:`loop_core.chat`).
"""

from loop_core.chat import HELP, answer_from_snapshot, answer_question
from loop_core.registry import (
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    DEMO_ACTIVE_MODEL,
    REGISTRY_ACTIVE_PATH,
    REGISTRY_FILE_ENV,
    REGISTRY_URL_ENV,
    SENSITIVE_FIELDS,
    load_registry,
    normalize_registry,
    registry_active_url,
    registry_model,
    resolve_model,
    select_model,
    select_model_with_source,
)
from loop_core.traces import (
    PILLARS,
    SEVERITIES,
    SEVERITY_RANK,
    TRACE_FIELDS,
    TraceReadResult,
    emit_trace,
    find_trace_files,
    make_trace,
    normalize_trace,
    parse_timestamp,
    read_trace_file,
    read_traces,
    read_traces_dir,
    sort_traces,
    validate_trace,
)

__version__ = "0.1.0"

__all__ = [
    "DEFAULT_MODEL",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEMO_ACTIVE_MODEL",
    "HELP",
    "PILLARS",
    "REGISTRY_ACTIVE_PATH",
    "REGISTRY_FILE_ENV",
    "REGISTRY_URL_ENV",
    "SENSITIVE_FIELDS",
    "SEVERITIES",
    "SEVERITY_RANK",
    "TRACE_FIELDS",
    "TraceReadResult",
    "__version__",
    "answer_from_snapshot",
    "answer_question",
    "emit_trace",
    "find_trace_files",
    "load_registry",
    "make_trace",
    "normalize_registry",
    "normalize_trace",
    "parse_timestamp",
    "read_trace_file",
    "read_traces",
    "read_traces_dir",
    "registry_active_url",
    "registry_model",
    "resolve_model",
    "select_model",
    "select_model_with_source",
    "sort_traces",
    "validate_trace",
]
