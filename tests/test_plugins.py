from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from loop_core.plugins import (
    get_plugin,
    install_from_index,
    install_plugin,
    is_compatible,
    list_installed,
    list_plugins,
    load_index,
    load_plugin,
    parse_version,
    read_manifest,
    search_plugins,
    uninstall_plugin,
    validate_index,
    validate_manifest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def make_manifest(**overrides: Any) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "name": "demo-agent",
        "version": "1.2.3",
        "description": "Demo operate agent for tests.",
        "pillar": "operate",
        "entrypoint": "demo_agent:main",
        "capabilities": ["demo.run", "traces.emit"],
        "min_loop_core": "0.1.0",
        "author": "Al Pierre",
        "license": "MIT",
        "homepage": "https://github.com/Alains11/demo-agent",
    }
    manifest.update(overrides)
    return manifest


def write_plugin(root: Path, manifest: dict[str, Any] | None = None) -> Path:
    package = root / "demo-agent"
    package.mkdir(parents=True)
    (package / "loop-plugin.json").write_text(json.dumps(manifest or make_manifest()))
    (package / "demo_agent.py").write_text(
        "def main() -> str:\n    return 'demo ran'\n", encoding="utf-8"
    )
    return package


# -- manifest validation ---------------------------------------------------


def test_validate_manifest_normalizes_and_fills_defaults() -> None:
    minimal = {
        "name": "tiny",
        "version": "0.0.1-beta.1+build5",
        "description": "Tiny plugin.",
        "pillar": "verify",
        "entrypoint": "tiny.cli:run",
    }
    validated = validate_manifest(minimal)
    assert validated["capabilities"] == []
    assert validated["min_loop_core"] == "0.1.0"
    assert validated["author"] == validated["license"] == validated["homepage"] == ""
    assert "source" not in validated


def test_validate_manifest_keeps_source_and_normalizes_string_source() -> None:
    validated = validate_manifest(make_manifest(source="https://github.com/Alains11/demo-agent"))
    assert validated["source"] == {
        "type": "github",
        "url": "https://github.com/Alains11/demo-agent",
    }
    local = validate_manifest(make_manifest(source={"type": "local", "path": "pkgs/demo"}))
    assert local["source"] == {"type": "local", "path": "pkgs/demo"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "../escape"},
        {"name": "Has Caps"},
        {"name": "-leading-hyphen"},
        {"name": ""},
        {"version": "1.2"},
        {"version": "v1.2.3"},
        {"description": "  "},
        {"pillar": "sideways"},
        {"entrypoint": "no-colon"},
        {"entrypoint": "mod:9bad"},
        {"entrypoint": "bad-mod:main"},
        {"capabilities": ["ok.cap", "ok.cap"]},
        {"capabilities": "not-a-list"},
        {"capabilities": ["Bad Cap"]},
        {"min_loop_core": "latest"},
        {"homepage": "ftp://example.com"},
        {"source": {"type": "carrier-pigeon"}},
        {"source": {"type": "local"}},
        {"surprise": True},
    ],
)
def test_validate_manifest_rejects_bad_fields(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        validate_manifest(make_manifest(**overrides))


def test_validate_manifest_rejects_missing_and_non_dict() -> None:
    with pytest.raises(ValueError, match="missing required"):
        validate_manifest({"name": "x"})
    with pytest.raises(ValueError, match="must be a dict"):
        validate_manifest(["not", "a", "dict"])


def test_parse_version_and_compatibility() -> None:
    assert parse_version("1.2.3-rc.1") == (1, 2, 3)
    with pytest.raises(ValueError):
        parse_version("1.2")
    assert is_compatible(make_manifest(min_loop_core="0.1.0"), "0.1.0")
    assert not is_compatible(make_manifest(min_loop_core="9.0.0"), "0.1.0")


def test_read_manifest_from_dir_and_file(tmp_path: Path) -> None:
    package = write_plugin(tmp_path)
    assert read_manifest(package)["name"] == "demo-agent"
    assert read_manifest(package / "loop-plugin.json")["version"] == "1.2.3"
    with pytest.raises(ValueError, match="no plugin manifest"):
        read_manifest(tmp_path / "missing")


# -- index loading / search ------------------------------------------------


def test_bundled_marketplace_index_is_valid_and_covers_all_pillars() -> None:
    index = load_index(REPO_ROOT / "marketplace" / "index.json")
    assert index.error is None
    names = {plugin["name"] for plugin in index.plugins}
    assert {
        "ai-email-admin-agent",
        "ai-stock-earnings-agent",
        "ai-travel-card-agent",
        "ai-qa-website-tester",
        "ai-model-retrain-pipeline",
    } <= names
    assert {plugin["pillar"] for plugin in index.plugins} == {"operate", "verify", "govern"}
    for plugin in index.plugins:
        assert plugin["source"]["type"] == "github"
        assert is_compatible(plugin)


def test_load_index_local_file_dir_and_search(tmp_path: Path) -> None:
    entries = [
        make_manifest(),
        make_manifest(
            name="qa-checker",
            pillar="verify",
            description="Checks websites.",
            entrypoint="qa:main",
            capabilities=["website.test"],
        ),
    ]
    index_file = tmp_path / "index.json"
    index_file.write_text(json.dumps({"version": 1, "plugins": entries}))
    for source in (index_file, tmp_path):
        index = load_index(source)
        assert index.error is None
        assert [p["name"] for p in list_plugins(index)] == ["demo-agent", "qa-checker"]
        assert [p["name"] for p in list_plugins(index, pillar="verify")] == ["qa-checker"]
        assert [p["name"] for p in search_plugins(index, "WEBSITES")] == ["qa-checker"]
        assert [p["name"] for p in search_plugins(index, "traces.emit")] == ["demo-agent"]
        assert get_plugin(index, "demo-agent") is not None
        assert get_plugin(index, "nope") is None
    with pytest.raises(ValueError, match="pillar"):
        search_plugins(index, pillar="sideways")


def test_load_index_failures_return_empty_and_error(tmp_path: Path) -> None:
    missing = load_index(tmp_path / "nope.json")
    assert missing.plugins == [] and missing.error

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json")
    assert load_index(bad_json).error

    bad_version = tmp_path / "v2.json"
    bad_version.write_text(json.dumps({"version": 2, "plugins": []}))
    assert load_index(bad_version).error

    unreachable = load_index("http://127.0.0.1:9/index.json", timeout=1.0)
    assert unreachable.plugins == [] and unreachable.error


def test_validate_index_rejects_duplicates() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        validate_index({"version": 1, "plugins": [make_manifest(), make_manifest()]})


# -- install / uninstall ---------------------------------------------------


def test_install_uninstall_round_trip(tmp_path: Path) -> None:
    package = write_plugin(tmp_path / "src")
    install_dir = tmp_path / "installed"
    record = install_plugin(package, install_dir)
    assert record["name"] == "demo-agent"
    assert (install_dir / "demo-agent" / "demo_agent.py").is_file()
    registry = json.loads((install_dir / "installed.json").read_text())
    assert registry["plugins"]["demo-agent"]["version"] == "1.2.3"
    assert [r["name"] for r in list_installed(install_dir)] == ["demo-agent"]

    # Duplicate install refused without force, allowed with it.
    with pytest.raises(ValueError, match="already installed"):
        install_plugin(package, install_dir)
    install_plugin(package, install_dir, force=True)

    removed = uninstall_plugin("demo-agent", install_dir)
    assert removed["name"] == "demo-agent"
    assert not (install_dir / "demo-agent").exists()
    assert list_installed(install_dir) == []
    with pytest.raises(ValueError, match="not installed"):
        uninstall_plugin("demo-agent", install_dir)


def test_install_refuses_traversal_symlinks_and_mismatch(tmp_path: Path) -> None:
    install_dir = tmp_path / "installed"
    with pytest.raises(ValueError):
        uninstall_plugin("../outside", install_dir)
    with pytest.raises(ValueError):
        uninstall_plugin("a/b", install_dir)

    package = write_plugin(tmp_path / "src")
    (package / "link.py").symlink_to(package / "demo_agent.py")
    with pytest.raises(ValueError, match="symlink"):
        install_plugin(package, install_dir)
    (package / "link.py").unlink()

    with pytest.raises(ValueError, match="does not match"):
        install_plugin(package, install_dir, expected_manifest=make_manifest(version="9.9.9"))
    assert list_installed(install_dir) == []


def test_install_from_local_marketplace_index(tmp_path: Path) -> None:
    marketplace = tmp_path / "marketplace"
    package = write_plugin(marketplace / "packages")
    entry = make_manifest(source={"type": "local", "path": "packages/demo-agent"})
    (marketplace / "index.json").write_text(json.dumps({"version": 1, "plugins": [entry]}))
    install_dir = tmp_path / "installed"
    record = install_from_index("demo-agent", marketplace / "index.json", install_dir)
    assert record["install_path"] == str((install_dir / "demo-agent").resolve())
    assert package.is_dir()  # source left in place


def test_install_from_index_refuses_remote_and_unknown(tmp_path: Path) -> None:
    index_file = tmp_path / "index.json"
    entry = make_manifest(
        source={"type": "github", "url": "https://github.com/Alains11/demo-agent"}
    )
    index_file.write_text(json.dumps({"version": 1, "plugins": [entry]}))
    with pytest.raises(ValueError, match="clone/download"):
        install_from_index("demo-agent", index_file, tmp_path / "installed")
    with pytest.raises(ValueError, match="not in the marketplace"):
        install_from_index("ghost", index_file, tmp_path / "installed")


def test_load_plugin_imports_entrypoint(tmp_path: Path) -> None:
    package = write_plugin(tmp_path / "src")
    install_dir = tmp_path / "installed"
    install_plugin(package, install_dir)
    main = load_plugin("demo-agent", install_dir)
    assert main() == "demo ran"
    with pytest.raises(ValueError, match="not installed"):
        load_plugin("ghost", install_dir)
