"""Plugin marketplace: manifest spec, index, and local install registry.

A Loop plugin is a directory carrying a ``loop-plugin.json`` manifest::

    {
      "name": "ai-email-admin-agent",       # slug: [a-z0-9] + hyphens
      "version": "0.1.0",                   # semver-ish X.Y.Z[-pre][+build]
      "description": "Operates email...",
      "pillar": "operate",                  # operate | verify | govern
      "entrypoint": "app.main:main",        # module:callable
      "capabilities": ["email.read"],       # dotted capability slugs
      "min_loop_core": "0.1.0",
      "author": "Al Pierre",
      "license": "MIT",
      "homepage": "https://github.com/Alains11/ai-email-admin-agent"
    }

A marketplace index is ``{"version": 1, "plugins": [...]}`` where each
entry is a manifest plus a ``source`` describing where the package lives
(``{"type": "github", "url": ...}``, ``{"type": "local", "path": ...}``
relative to the index file, or ``{"type": "url", "url": ...}``). The
bundled sample index lives at ``marketplace/index.json`` in this repo;
see ``docs/plugins.md`` for the full spec.

Safety model, deliberately small:

- Installing copies a *local* directory into the install dir
  (``~/.loop/plugins`` by default, ``$LOOP_PLUGIN_DIR`` or an explicit
  argument overrides). No pip installs, no downloads, and **no code
  execution on install** — the manifest is validated and the files are
  copied, nothing is imported.
- Plugin names are strict slugs, so a name can never traverse out of
  the install dir; symlinks inside a package are refused; overwriting
  an installed plugin requires ``force=True``.
- Code runs only through :func:`load_plugin`, an explicit call that
  imports the entrypoint. Treat every installed plugin as trusted code:
  loading it is equivalent to running it.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loop_core.traces import PILLARS

MANIFEST_FILENAME = "loop-plugin.json"
INDEX_FILENAME = "index.json"
INDEX_VERSION = 1
INSTALLED_FILENAME = "installed.json"
PLUGIN_DIR_ENV = "LOOP_PLUGIN_DIR"
PLUGIN_INDEX_ENV = "LOOP_PLUGIN_INDEX"
DEFAULT_MIN_LOOP_CORE = "0.1.0"
# The loop-core version manifests are checked against by default. Kept in
# sync with loop_core.__version__ (importing it here would be circular).
LOOP_CORE_VERSION = "0.1.0"
MAX_INDEX_BYTES = 2_000_000

MANIFEST_FIELDS = (
    "name",
    "version",
    "description",
    "pillar",
    "entrypoint",
    "capabilities",
    "min_loop_core",
    "author",
    "license",
    "homepage",
    "source",
)
REQUIRED_MANIFEST_FIELDS = ("name", "version", "description", "pillar", "entrypoint")
SOURCE_TYPES = ("github", "local", "url")

_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_VERSION_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_CAPABILITY_RE = re.compile(r"^[a-z0-9]+(?:[-_.][a-z0-9]+)*$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# --------------------------------------------------------------------------
# Manifest validation
# --------------------------------------------------------------------------


def parse_version(version: str) -> tuple[int, int, int]:
    """Parse a semver-ish ``X.Y.Z`` version into a comparable tuple.

    Pre-release/build suffixes are accepted but ignored for ordering.
    Raises ``ValueError`` for anything that is not ``X.Y.Z`` shaped.
    """
    match = _VERSION_RE.match(version.strip()) if isinstance(version, str) else None
    if match is None:
        raise ValueError(f"version must be semver-ish 'X.Y.Z', got {version!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _require_str(obj: dict[str, Any], key: str, *, allow_empty: bool = False) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ValueError(f"manifest {key!r} must be a non-empty string, got {value!r}")
    return value.strip()


def _validate_entrypoint(value: Any) -> str:
    if not isinstance(value, str) or value.count(":") != 1:
        raise ValueError(f"manifest 'entrypoint' must be 'module:callable', got {value!r}")
    module, _, attr = value.partition(":")
    if not module or not all(_IDENT_RE.match(part) for part in module.split(".")):
        raise ValueError(f"manifest 'entrypoint' module is not a dotted path: {value!r}")
    if not attr or not all(_IDENT_RE.match(part) for part in attr.split(".")):
        raise ValueError(f"manifest 'entrypoint' callable is not a dotted path: {value!r}")
    return value


def _validate_source(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        if not value.strip():
            raise ValueError("manifest 'source' must not be empty")
        kind = "github" if "github.com" in value else "url"
        if value.startswith(("http://", "https://")):
            return {"type": kind, "url": value.strip()}
        return {"type": "local", "path": value.strip()}
    if not isinstance(value, dict):
        raise ValueError(f"manifest 'source' must be a dict or string, got {value!r}")
    source_type: Any = value.get("type")
    if source_type not in SOURCE_TYPES:
        raise ValueError(
            f"manifest 'source.type' must be one of {SOURCE_TYPES}, got {source_type!r}"
        )
    extra = sorted(set(value) - {"type", "url", "path", "ref"})
    if extra:
        raise ValueError(f"manifest 'source' has unknown fields: {extra}")
    source: dict[str, Any] = {"type": source_type}
    if source_type == "local":
        path = value.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("manifest 'source.path' must be a non-empty string for local source")
        source["path"] = path.strip()
    else:
        url = value.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValueError(f"manifest 'source.url' must be an http(s) URL, got {url!r}")
        source["url"] = url.strip()
    ref = value.get("ref")
    if ref is not None:
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError(f"manifest 'source.ref' must be a non-empty string, got {ref!r}")
        source["ref"] = ref.strip()
    return source


def validate_manifest(obj: Any) -> dict[str, Any]:
    """Validate a plugin manifest; return a normalized copy.

    Raises ``ValueError`` with the specific violation: not a dict,
    missing/unknown fields, a non-slug ``name``, a non-semver
    ``version``/``min_loop_core``, an unknown ``pillar``, a malformed
    ``entrypoint``, duplicate/invalid ``capabilities``, a non-http(s)
    ``homepage``, or a malformed ``source``. Optional fields get
    defaults (``capabilities=[]``, ``min_loop_core="0.1.0"``,
    ``author``/``license``/``homepage`` = ``""``) so consumers can rely
    on every field being present except ``source``.
    """
    if not isinstance(obj, dict):
        raise ValueError(f"manifest must be a dict, got {type(obj).__name__}")
    fields = set(obj)
    missing = [key for key in REQUIRED_MANIFEST_FIELDS if key not in fields]
    if missing:
        raise ValueError(f"manifest is missing required fields: {missing}")
    extra = sorted(fields - set(MANIFEST_FIELDS))
    if extra:
        raise ValueError(f"manifest has unknown fields: {extra}")

    name = _require_str(obj, "name")
    if len(name) > 64 or not _NAME_RE.match(name):
        raise ValueError(
            f"manifest 'name' must be a slug of [a-z0-9] and hyphens (max 64), got {name!r}"
        )
    version = _require_str(obj, "version")
    parse_version(version)  # raises with a specific message
    description = _require_str(obj, "description")
    if len(description) > 500:
        raise ValueError("manifest 'description' must be at most 500 characters")
    pillar = _require_str(obj, "pillar")
    if pillar not in PILLARS:
        raise ValueError(f"manifest 'pillar' must be one of {PILLARS}, got {pillar!r}")
    entrypoint = _validate_entrypoint(obj.get("entrypoint"))

    capabilities = obj.get("capabilities", [])
    if not isinstance(capabilities, list) or not all(
        isinstance(cap, str) and _CAPABILITY_RE.match(cap) for cap in capabilities
    ):
        raise ValueError(
            f"manifest 'capabilities' must be a list of dotted slugs, got {capabilities!r}"
        )
    if len(set(capabilities)) != len(capabilities):
        raise ValueError(f"manifest 'capabilities' has duplicates: {capabilities!r}")

    min_loop_core = obj.get("min_loop_core", DEFAULT_MIN_LOOP_CORE)
    if not isinstance(min_loop_core, str):
        raise ValueError(
            f"manifest 'min_loop_core' must be a version string, got {min_loop_core!r}"
        )
    parse_version(min_loop_core)

    manifest: dict[str, Any] = {
        "name": name,
        "version": version,
        "description": description,
        "pillar": pillar,
        "entrypoint": entrypoint,
        "capabilities": list(capabilities),
        "min_loop_core": min_loop_core.strip(),
        "author": _require_str(obj, "author", allow_empty=True) if "author" in obj else "",
        "license": _require_str(obj, "license", allow_empty=True) if "license" in obj else "",
        "homepage": _require_str(obj, "homepage", allow_empty=True) if "homepage" in obj else "",
    }
    if manifest["homepage"] and not manifest["homepage"].startswith(("http://", "https://")):
        raise ValueError(
            f"manifest 'homepage' must be an http(s) URL, got {manifest['homepage']!r}"
        )
    if "source" in obj:
        manifest["source"] = _validate_source(obj["source"])
    return manifest


def is_compatible(manifest: dict[str, Any], core_version: str = LOOP_CORE_VERSION) -> bool:
    """True when ``core_version`` satisfies the manifest's ``min_loop_core``."""
    return parse_version(core_version) >= parse_version(
        str(manifest.get("min_loop_core", DEFAULT_MIN_LOOP_CORE))
    )


def read_manifest(path: str | Path) -> dict[str, Any]:
    """Read and validate a manifest from a file or a plugin directory."""
    target = Path(path).expanduser()
    if target.is_dir():
        target = target / MANIFEST_FILENAME
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"no plugin manifest at {target}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"cannot read plugin manifest {target}: {exc}") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"plugin manifest {target} is not valid JSON: {exc}") from None
    return validate_manifest(raw)


# --------------------------------------------------------------------------
# Marketplace index
# --------------------------------------------------------------------------


@dataclass
class MarketplaceIndex:
    """Result of loading a marketplace index; never raises on fetch failure."""

    plugins: list[dict[str, Any]] = field(default_factory=list)
    source: str = ""
    error: str | None = None
    version: int = INDEX_VERSION


def validate_index(obj: Any) -> list[dict[str, Any]]:
    """Validate an index document; return its validated plugin manifests."""
    if not isinstance(obj, dict):
        raise ValueError(f"marketplace index must be a dict, got {type(obj).__name__}")
    if obj.get("version") != INDEX_VERSION:
        raise ValueError(
            f"marketplace index 'version' must be {INDEX_VERSION}, got {obj.get('version')!r}"
        )
    plugins = obj.get("plugins")
    if not isinstance(plugins, list):
        raise ValueError("marketplace index 'plugins' must be a list")
    validated = [validate_manifest(entry) for entry in plugins]
    names = [plugin["name"] for plugin in validated]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError(f"marketplace index has duplicate plugin names: {duplicates}")
    return validated


def _default_index_candidates() -> list[Path]:
    here = Path(__file__).resolve().parent
    return [
        Path.cwd() / "marketplace" / INDEX_FILENAME,
        here.parent / "marketplace" / INDEX_FILENAME,
    ]


def _fetch_index_text(url: str, timeout: float) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "loop-core-plugins"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(MAX_INDEX_BYTES + 1)
    if len(body) > MAX_INDEX_BYTES:
        raise ValueError(f"marketplace index at {url} exceeds {MAX_INDEX_BYTES} bytes")
    return bytes(body).decode("utf-8")


def load_index(source: str | Path | None = None, *, timeout: float = 5.0) -> MarketplaceIndex:
    """Load a marketplace index from a local file/dir or an http(s) URL.

    Resolution when ``source`` is None: ``$LOOP_PLUGIN_INDEX``, then
    ``./marketplace/index.json``, then the index bundled beside this
    package in the repo. Fetch/read/parse failures never raise: the
    result has ``plugins=[]`` and ``error`` set, so list/search degrade
    to "nothing available, here is why" instead of crashing.
    """
    resolved: str | Path | None = source
    if resolved is None:
        env = os.environ.get(PLUGIN_INDEX_ENV, "").strip()
        if env:
            resolved = env
        else:
            for candidate in _default_index_candidates():
                if candidate.is_file():
                    resolved = candidate
                    break
    if resolved is None:
        return MarketplaceIndex(
            error="no marketplace index found (set $LOOP_PLUGIN_INDEX or pass --index)"
        )
    label = str(resolved)
    try:
        if isinstance(resolved, str) and resolved.startswith(("http://", "https://")):
            text = _fetch_index_text(resolved, timeout)
        else:
            path = Path(resolved).expanduser()
            if path.is_dir():
                path = path / INDEX_FILENAME
                label = str(path)
            text = path.read_text(encoding="utf-8")
        plugins = validate_index(json.loads(text))
    except (OSError, UnicodeDecodeError, ValueError, urllib.error.URLError) as exc:
        return MarketplaceIndex(source=label, error=f"cannot load index {label}: {exc}")
    return MarketplaceIndex(plugins=plugins, source=label)


def _as_plugins(index: MarketplaceIndex | list[dict[str, Any]]) -> list[dict[str, Any]]:
    return index.plugins if isinstance(index, MarketplaceIndex) else list(index)


def search_plugins(
    index: MarketplaceIndex | list[dict[str, Any]],
    query: str = "",
    *,
    pillar: str | None = None,
) -> list[dict[str, Any]]:
    """Filter plugins by pillar and a case-insensitive text query.

    The query matches name, description, author, and capabilities.
    An unknown ``pillar`` raises ``ValueError`` (a typo should not
    silently return everything).
    """
    if pillar is not None and pillar not in PILLARS:
        raise ValueError(f"pillar must be one of {PILLARS}, got {pillar!r}")
    needle = query.strip().lower()
    results = []
    for plugin in _as_plugins(index):
        if pillar is not None and plugin.get("pillar") != pillar:
            continue
        if needle:
            haystack = " ".join(
                [
                    str(plugin.get("name", "")),
                    str(plugin.get("description", "")),
                    str(plugin.get("author", "")),
                    " ".join(plugin.get("capabilities", [])),
                ]
            ).lower()
            if needle not in haystack:
                continue
        results.append(plugin)
    return sorted(results, key=lambda plugin: str(plugin.get("name", "")))


def list_plugins(
    index: MarketplaceIndex | list[dict[str, Any]], *, pillar: str | None = None
) -> list[dict[str, Any]]:
    """All plugins in an index, optionally filtered to one pillar."""
    return search_plugins(index, "", pillar=pillar)


def get_plugin(index: MarketplaceIndex | list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """One plugin manifest by exact name, or ``None``."""
    for plugin in _as_plugins(index):
        if plugin.get("name") == name:
            return plugin
    return None


# --------------------------------------------------------------------------
# Local install registry
# --------------------------------------------------------------------------


def default_install_dir() -> Path:
    """``$LOOP_PLUGIN_DIR`` or ``~/.loop/plugins``."""
    env = os.environ.get(PLUGIN_DIR_ENV, "").strip()
    return Path(env).expanduser() if env else Path.home() / ".loop" / "plugins"


def _resolve_install_dir(install_dir: str | Path | None) -> Path:
    return Path(install_dir).expanduser() if install_dir is not None else default_install_dir()


def _check_name(name: str) -> str:
    if not isinstance(name, str) or len(name) > 64 or not _NAME_RE.match(name):
        raise ValueError(f"plugin name must be a slug of [a-z0-9] and hyphens, got {name!r}")
    return name


def _plugin_dest(install_dir: Path, name: str) -> Path:
    _check_name(name)
    dest = (install_dir / name).resolve()
    if dest.parent != install_dir.resolve():
        raise ValueError(f"plugin name {name!r} escapes the install dir")
    return dest


def _read_installed(install_dir: Path) -> dict[str, Any]:
    registry_file = install_dir / INSTALLED_FILENAME
    if not registry_file.is_file():
        return {"version": 1, "plugins": {}}
    try:
        raw = json.loads(registry_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"installed-plugin registry {registry_file} is unreadable: {exc}"
        ) from None
    if not isinstance(raw, dict) or not isinstance(raw.get("plugins"), dict):
        raise ValueError(f"installed-plugin registry {registry_file} has an unexpected shape")
    return raw


def _write_installed(install_dir: Path, registry: dict[str, Any]) -> None:
    install_dir.mkdir(parents=True, exist_ok=True)
    tmp = install_dir / f".{INSTALLED_FILENAME}.tmp"
    tmp.write_text(json.dumps(registry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(install_dir / INSTALLED_FILENAME)


def list_installed(install_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Installed plugin records, sorted by name; ``[]`` when none."""
    root = _resolve_install_dir(install_dir)
    registry = _read_installed(root)
    records = [dict(record) for record in registry["plugins"].values() if isinstance(record, dict)]
    return sorted(records, key=lambda record: str(record.get("name", "")))


def _refuse_symlinks(source: Path) -> None:
    for path in [source, *source.rglob("*")]:
        if path.is_symlink():
            raise ValueError(f"plugin package contains a symlink, refusing to install: {path}")


def install_plugin(
    source: str | Path,
    install_dir: str | Path | None = None,
    *,
    force: bool = False,
    expected_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Install a local plugin directory into the install dir.

    Copies files only — no code is imported or executed. Refuses
    symlinks, an existing install without ``force``, a destination
    inside the source (or vice versa), and a package whose manifest
    disagrees with ``expected_manifest`` on name/version/pillar/
    entrypoint. Returns the installed record.
    """
    src = Path(source).expanduser()
    if not src.is_dir():
        raise ValueError(f"plugin source is not a local directory: {src}")
    src = src.resolve()
    manifest = read_manifest(src)
    if expected_manifest is not None:
        expected = validate_manifest(expected_manifest)
        for key in ("name", "version", "pillar", "entrypoint"):
            if manifest[key] != expected[key]:
                raise ValueError(
                    f"package manifest {key}={manifest[key]!r} does not match "
                    f"the marketplace entry {expected[key]!r}"
                )
    root = _resolve_install_dir(install_dir)
    dest = _plugin_dest(root, manifest["name"])
    if dest == src or dest.is_relative_to(src) or src.is_relative_to(dest):
        raise ValueError("plugin source and install destination overlap; refusing to copy")
    _refuse_symlinks(src)

    registry = _read_installed(root)
    already = manifest["name"] in registry["plugins"] or dest.exists()
    if already and not force:
        raise ValueError(
            f"plugin {manifest['name']!r} is already installed; pass force=True to overwrite"
        )

    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".installing-{manifest['name']}"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        shutil.copytree(
            src,
            staging,
            ignore=shutil.ignore_patterns("__pycache__", ".git", "*.pyc"),
        )
        copied = read_manifest(staging)  # the copy must still validate
        if copied["name"] != manifest["name"]:
            raise ValueError("copied package manifest name changed during install")
        if dest.exists():
            shutil.rmtree(dest)
        staging.replace(dest)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise

    record: dict[str, Any] = {
        **manifest,
        "installed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "install_path": str(dest),
        "source_path": str(src),
    }
    registry["plugins"][manifest["name"]] = record
    _write_installed(root, registry)
    return dict(record)


def install_from_index(
    name: str,
    index_source: str | Path | None = None,
    install_dir: str | Path | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Install a named plugin from a marketplace index.

    Only ``local`` sources install directly (path relative to the
    index file, or a ``<name>/`` package dir beside the index).
    ``github``/``url`` sources raise with the URL to clone first —
    this layer never downloads or executes remote code.
    """
    _check_name(name)
    index = load_index(index_source)
    if index.error:
        raise ValueError(index.error)
    entry = get_plugin(index, name)
    if entry is None:
        raise ValueError(f"plugin {name!r} is not in the marketplace index {index.source}")
    source = entry.get("source") or {}
    index_dir = Path(index.source).expanduser().parent if index.source else Path.cwd()
    if source.get("type") == "local":
        package = Path(str(source["path"])).expanduser()
        if not package.is_absolute():
            package = index_dir / package
    elif (index_dir / name / MANIFEST_FILENAME).is_file():
        package = index_dir / name
    else:
        url = source.get("url", "")
        raise ValueError(
            f"plugin {name!r} has a {source.get('type', 'remote')} source"
            + (f" ({url})" if url else "")
            + "; clone/download it locally, then install from that directory"
        )
    return install_plugin(package, install_dir, force=force, expected_manifest=entry)


def uninstall_plugin(name: str, install_dir: str | Path | None = None) -> dict[str, Any]:
    """Remove an installed plugin's files and registry record."""
    root = _resolve_install_dir(install_dir)
    dest = _plugin_dest(root, name)  # slug check blocks traversal
    registry = _read_installed(root)
    record = registry["plugins"].pop(name, None)
    if record is None and not dest.exists():
        raise ValueError(f"plugin {name!r} is not installed")
    if dest.exists():
        shutil.rmtree(dest)
    _write_installed(root, registry)
    return dict(record) if isinstance(record, dict) else {"name": name}


def load_plugin(name: str, install_dir: str | Path | None = None) -> Any:
    """Import an installed plugin's entrypoint and return the callable.

    **Trusted code only**: this executes the plugin's module. Install
    never calls this; a host application calls it explicitly, for
    plugins the user chose to install and run.
    """
    root = _resolve_install_dir(install_dir)
    dest = _plugin_dest(root, name)
    if not dest.is_dir():
        raise ValueError(f"plugin {name!r} is not installed in {root}")
    manifest = read_manifest(dest)
    module_name, _, attr = manifest["entrypoint"].partition(":")
    dest_str = str(dest)
    if dest_str not in sys.path:
        sys.path.insert(0, dest_str)
    module = importlib.import_module(module_name)
    target: Any = module
    for part in attr.split("."):
        target = getattr(target, part)
    return target
