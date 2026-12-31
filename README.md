# loop-core

The shared core for **The Loop** suite — AI that operates, verifies
itself, and improves under governance (Operate / Verify / Improve &
Govern). Every suite repo was carrying its own copy of the same three
contracts; `loop-core` is the one canonical, stdlib-only implementation
they can all adopt, plus the plugin marketplace that packages suite
agents for discovery and local install:

| Module | Contract |
|---|---|
| `loop_core.traces` | The trace contract: JSONL events `{trace_id, repo, pillar, event, severity, payload, timestamp}` shared by all pillars. |
| `loop_core.registry` | Registry-driven model selection: Operate agents run the govern pillar's gate-passed/promoted model, picked up with no code or config change. |
| `loop_core.chat` | Deterministic snapshot chat: keyword-routed answers over a dashboard snapshot, no model calls, so answers never disagree with the panels. |
| `loop_core.plugins` | Plugin marketplace: `loop-plugin.json` manifest spec, JSON marketplace index, local install registry (`~/.loop/plugins`), `loop-plugins` CLI. Install copies files only — no downloads, no code execution. |

Python ≥ 3.12, zero runtime dependencies.

## Usage

```python
from loop_core import emit_trace, make_trace, read_traces, select_model

emit_trace(
    "traces.jsonl", make_trace("my-repo", "operate", "action.completed", payload={"ok": True})
)
traces = read_traces("traces.jsonl")  # strict: raises on a bad line
model = select_model()  # registry -> $OLLAMA_MODEL -> gemma3:4b
```

```python
from loop_core import answer_question, load_registry, read_traces_dir

result = read_traces_dir("traces/")  # tolerant: skips + counts bad lines
snapshot = {...}  # dashboard snapshot dict
answer_question("how many errors?", snapshot)
registry = load_registry("registry.json")  # normalized, demo-labelled fallback
```

## API

### `loop_core.traces`

| Name | Notes |
|---|---|
| `PILLARS`, `SEVERITIES`, `TRACE_FIELDS`, `SEVERITY_RANK` | Contract constants. |
| `make_trace(repo, pillar, event, severity="info", payload=None, trace_id=None, timestamp=None)` | Build one validated trace in canonical field order. |
| `validate_trace(obj)` | Return `obj` unchanged, or raise `ValueError` with the specific violation. |
| `emit_trace(path, trace)` | Validate and append one JSONL line; creates parent dirs. |
| `read_traces(path)` | Strict read; missing file → `[]`, bad line → `ValueError` naming `path:line`. |
| `normalize_trace(obj, fallback_id="unknown")` | Tolerant coercion for dashboards; `None` only for non-dicts. |
| `read_trace_file(path)` / `read_traces_dir(dir)` / `find_trace_files(dir)` | Tolerant reads returning `TraceReadResult(traces, skipped_lines, files)`. |
| `parse_timestamp(value)`, `sort_traces(traces)` | Tolerant ISO-8601 parsing; oldest-first sort. |

### `loop_core.registry`

| Name | Notes |
|---|---|
| `select_model(default=None, *, registry_url=None, registry_file=None, timeout=5.0, fetch_json=None)` | URL → file → `default`/`$OLLAMA_MODEL`/`gemma3:4b`. Env: `LOOP_REGISTRY_URL`, `LOOP_REGISTRY_FILE`. Never raises; only gate-passed/promoted models are eligible. |
| `select_model_with_source(...)` | Same, returns `(model, "registry" \| "default")`. |
| `resolve_model(explicit=None, default=None, ...)` | Explicit (e.g. CLI `--model`) wins, then registry, then default; returns `(model, source)`. |
| `registry_model(payload)` | Pure extraction of the eligible model from any known payload shape, else `None`. |
| `registry_active_url(base_url)` | Append `/api/registry/active` unless already present. |
| `normalize_registry(raw, source)` / `load_registry(source, timeout=2.0)` | Dashboard shape `{source, active_version, active_model, models, history, error}`; sensitive fields (`SENSITIVE_FIELDS`) stripped, demo fallback instead of raising. |
| `DEFAULT_MODEL`, `REGISTRY_URL_ENV`, `REGISTRY_FILE_ENV`, `REGISTRY_ACTIVE_PATH`, `DEMO_ACTIVE_MODEL` | Constants. |

### `loop_core.chat`

| Name | Notes |
|---|---|
| `answer_question(question, snapshot)` | Deterministic answer: totals, pillars, repos, severity, findings, audit, active model/registry, latest activity, help. |
| `answer_from_snapshot(snapshot, question)` | Snapshot-first alias. |
| `HELP` | The help text listing answerable topics. |

### `loop_core.plugins`

| Name | Notes |
|---|---|
| `validate_manifest(obj)` / `read_manifest(path)` | Manifest spec (`name` slug, semver-ish `version`, `pillar`, `entrypoint` as `module:callable`, `capabilities`, `min_loop_core`, `author`, `license`, `homepage`, optional `source`); normalized copy or `ValueError` naming the violation. Full spec: [`docs/plugins.md`](docs/plugins.md). |
| `load_index(source=None, timeout=5.0)` | Marketplace index (`{"version": 1, "plugins": [...]}`) from a local file/dir or http(s) URL; `$LOOP_PLUGIN_INDEX`, then `./marketplace/index.json`, then the bundled [`marketplace/index.json`](marketplace/index.json). Never raises: failures return `MarketplaceIndex(plugins=[], error=...)`. |
| `list_plugins(index, pillar=None)` / `search_plugins(index, query, pillar=None)` / `get_plugin(index, name)` | Discovery over a loaded index. |
| `install_plugin(dir, install_dir=None, force=False)` / `install_from_index(name, ...)` | Copy a local plugin dir into `~/.loop/plugins` (or `$LOOP_PLUGIN_DIR`) and record it in `installed.json`. Refuses traversal names, symlinks, and overwrites without `force`; `github`/`url` index sources must be cloned first. No code runs on install. |
| `list_installed(...)` / `uninstall_plugin(name, ...)` | Installed records; removal of files + record. |
| `load_plugin(name, ...)` | Import an installed entrypoint. **Trusted code only** — the one explicit place plugin code executes. |
| `is_compatible(manifest)`, `parse_version(v)`, `default_install_dir()` | `min_loop_core` check and helpers. |

```bash
loop-plugins list --pillar operate
loop-plugins search email --json
loop-plugins install ./my-agent            # or a name with a local index source
loop-plugins installed
loop-plugins validate marketplace/index.json
```

All public names are re-exported from `loop_core` (`__version__ = "0.1.0"`).

## Adoption pattern

Until `loop-core` is published, adopt it behind a shim with a vendored
fallback, so a repo keeps working with or without the package installed
and the switch is a one-line deletion later:

```python
# traces.py (shim in the adopting repo)
try:
    from loop_core.traces import *  # noqa: F401,F403
    from loop_core.traces import emit_trace, make_trace, read_traces, validate_trace
except ImportError:  # vendored fallback until loop-core is a dependency
    from ._vendored_traces import emit_trace, make_trace, read_traces, validate_trace
```

Once published, replace the shim with a real dependency — a git
dependency first, PyPI when the API settles:

```toml
dependencies = ["loop-core @ git+https://github.com/Alains11/loop-core@v0.1.0"]
# later:
dependencies = ["loop-core>=0.1"]
```

Repo-specific helpers (e.g. a QA tester's `finding_to_trace`, a
dashboard's snapshot builder) stay in their repos and build on these
primitives; only the shared contract moves here.

## API differences across the suite (as found)

This package follows the majority/canonical signatures; the known
divergences it reconciles:

- **Traces** are uniform: every repo has
  `make_trace(repo, pillar, event, severity="info", payload=None, trace_id=None, timestamp=None)`,
  `validate_trace`, `emit_trace`, `read_traces` with the same contract.
  Minor variance: ai-qa-app-tester types traces as a `Trace` alias and
  takes `timestamp: str | None` (no `datetime`); ai-stock-earnings-agent
  uses legacy `typing` spellings and its `validate_trace` returns `bool`
  rather than the trace; ai-travel-card-agent's copy is untyped
  (`loop_trace.py`). loop-monitor has no emitter at all — only the
  tolerant reader (`normalize_trace`, `read_traces_dir`), now included
  here alongside the strict path.
- **Registry selection**: ai-email-admin-agent is canonical —
  `select_model(default=None, *, registry_url, registry_file, timeout, fetch_json)`.
  ai-stock-earnings-agent has the same parameters positionally plus
  `select_model_info(...) -> dict`; ai-travel-card-agent uses
  `select_model(default=DEFAULT_MODEL, env=None)` with
  `select_model_with_source` / `resolve_model(explicit, default, env)`
  returning `(model, source)` tuples and reads the file only when no URL
  is set (here: URL failure falls through to file). `loop_core` keeps
  the canonical signature and adds `select_model_with_source` /
  `resolve_model` in tuple form; the `env` mapping parameter is not
  carried over (tests use `monkeypatch.setenv`).
- **Chat**: every dashboard repo has `answer_question(question, snapshot)`,
  but each routes over its own snapshot keys. `loop_core.chat` keeps the
  loop-monitor routing (totals/pillars/repos/severity/findings/audit/
  active model/latest/help), made generic and tolerant of missing keys,
  plus the snapshot-first `answer_from_snapshot(snapshot, question)` alias.
- **Registry normalization** (`normalize_registry` / `load_registry`,
  demo fallback, sensitive-field stripping) existed only in
  loop-monitor; it is compatible with selection (same payload shapes)
  and is included here for dashboards.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
mypy loop_core
pytest
```

MIT © Al Pierre.
