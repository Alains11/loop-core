"""``loop-plugins`` CLI: list/search/install/uninstall Loop plugins.

    loop-plugins list [--pillar operate] [--json]
    loop-plugins search email [--pillar operate]
    loop-plugins install <name-from-index | ./local-plugin-dir> [--force]
    loop-plugins uninstall <name>
    loop-plugins installed
    loop-plugins validate <loop-plugin.json | plugin-dir | index.json>

``--index`` (local file/dir or http(s) URL) and ``--install-dir`` may
appear before or after the subcommand; ``--json`` switches output to
machine-readable JSON. Installing copies a local directory only — it
never downloads, pip-installs, or executes plugin code.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from loop_core.plugins import (
    MarketplaceIndex,
    install_from_index,
    install_plugin,
    list_installed,
    list_plugins,
    load_index,
    read_manifest,
    search_plugins,
    uninstall_plugin,
    validate_index,
)
from loop_core.traces import PILLARS


def _add_common(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    default = argparse.SUPPRESS if suppress else None
    parser.add_argument(
        "--index",
        default=default,
        help="marketplace index file/dir or http(s) URL (default: $LOOP_PLUGIN_INDEX "
        "or ./marketplace/index.json)",
    )
    parser.add_argument(
        "--install-dir",
        default=default,
        help="plugin install dir (default: $LOOP_PLUGIN_DIR or ~/.loop/plugins)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS if suppress else False,
        help="machine-readable JSON output",
    )


def build_parser() -> argparse.ArgumentParser:
    """The ``loop-plugins`` argument parser (exposed for tests/docs)."""
    parser = argparse.ArgumentParser(
        prog="loop-plugins", description="Loop plugin marketplace: discover and install plugins."
    )
    _add_common(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    list_cmd = sub.add_parser("list", help="list plugins in the marketplace index")
    list_cmd.add_argument("--pillar", choices=PILLARS, default=None)
    _add_common(list_cmd, suppress=True)

    search_cmd = sub.add_parser("search", help="search the marketplace index")
    search_cmd.add_argument("query", nargs="?", default="")
    search_cmd.add_argument("--pillar", choices=PILLARS, default=None)
    _add_common(search_cmd, suppress=True)

    install_cmd = sub.add_parser(
        "install", help="install a plugin by index name or from a local directory"
    )
    install_cmd.add_argument("target", help="plugin name in the index, or a local plugin dir")
    install_cmd.add_argument("--force", action="store_true", help="overwrite an existing install")
    _add_common(install_cmd, suppress=True)

    uninstall_cmd = sub.add_parser("uninstall", help="remove an installed plugin")
    uninstall_cmd.add_argument("name")
    _add_common(uninstall_cmd, suppress=True)

    installed_cmd = sub.add_parser("installed", help="list installed plugins")
    _add_common(installed_cmd, suppress=True)

    validate_cmd = sub.add_parser(
        "validate", help="validate a manifest, plugin dir, or marketplace index"
    )
    validate_cmd.add_argument("path")
    _add_common(validate_cmd, suppress=True)
    return parser


def _emit(payload: Any, as_json: bool, human: str) -> None:
    print(json.dumps(payload, indent=2) if as_json else human)


def _plugin_lines(plugins: list[dict[str, Any]]) -> str:
    if not plugins:
        return "No plugins found."
    return "\n".join(
        f"{plugin['name']} {plugin['version']} [{plugin['pillar']}] {plugin['description']}"
        for plugin in plugins
    )


def _index_or_report(args: argparse.Namespace) -> tuple[MarketplaceIndex, int]:
    index = load_index(args.index)
    if index.error:
        print(f"error: {index.error}", file=sys.stderr)
        if args.json:
            print(json.dumps({"plugins": [], "source": index.source, "error": index.error}))
        return index, 1
    return index, 0


def _validate_path(path_text: str) -> tuple[Any, str]:
    path = Path(path_text).expanduser()
    if path.is_dir():
        manifest = read_manifest(path)
        return manifest, f"OK: {manifest['name']} {manifest['version']} [{manifest['pillar']}]"
    if not path.is_file():
        raise ValueError(f"no such file or directory: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from None
    if isinstance(raw, dict) and "plugins" in raw:
        plugins = validate_index(raw)
        names = ", ".join(plugin["name"] for plugin in plugins)
        return {"version": 1, "plugins": plugins}, f"OK: index with {len(plugins)} plugins: {names}"
    manifest = read_manifest(path)
    return manifest, f"OK: {manifest['name']} {manifest['version']} [{manifest['pillar']}]"


def main(argv: list[str] | None = None) -> int:
    """Run the CLI; returns a process exit code (0 ok, 1 handled error)."""
    args = build_parser().parse_args(argv)
    try:
        if args.command in ("list", "search"):
            index, code = _index_or_report(args)
            if code:
                return code
            if args.command == "list":
                plugins = list_plugins(index, pillar=args.pillar)
            else:
                plugins = search_plugins(index, args.query, pillar=args.pillar)
            _emit(
                {"plugins": plugins, "source": index.source, "error": None},
                args.json,
                _plugin_lines(plugins),
            )
            return 0
        if args.command == "install":
            target = Path(args.target).expanduser()
            if target.is_dir():
                record = install_plugin(target, args.install_dir, force=args.force)
            else:
                record = install_from_index(
                    args.target, args.index, args.install_dir, force=args.force
                )
            _emit(
                record,
                args.json,
                f"Installed {record['name']} {record['version']} to {record['install_path']}",
            )
            return 0
        if args.command == "uninstall":
            record = uninstall_plugin(args.name, args.install_dir)
            _emit(record, args.json, f"Uninstalled {record['name']}")
            return 0
        if args.command == "installed":
            records = list_installed(args.install_dir)
            human = (
                "\n".join(
                    f"{record['name']} {record.get('version', '?')} "
                    f"[{record.get('pillar', '?')}] {record.get('install_path', '')}"
                    for record in records
                )
                if records
                else "No plugins installed."
            )
            _emit({"plugins": records}, args.json, human)
            return 0
        if args.command == "validate":
            payload, human = _validate_path(args.path)
            _emit(payload, args.json, human)
            return 0
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2  # pragma: no cover - argparse enforces a known subcommand


__all__ = ["build_parser", "main"]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
