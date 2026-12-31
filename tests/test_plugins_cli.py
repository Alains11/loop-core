from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_plugins import REPO_ROOT, make_manifest, write_plugin

from loop_core.plugins_cli import main


def write_index(tmp_path: Path) -> Path:
    entries = [
        make_manifest(source={"type": "local", "path": "packages/demo-agent"}),
        make_manifest(
            name="qa-checker",
            pillar="verify",
            description="Checks websites.",
            entrypoint="qa:main",
            source={"type": "github", "url": "https://github.com/Alains11/qa-checker"},
        ),
    ]
    index_file = tmp_path / "index.json"
    index_file.write_text(json.dumps({"version": 1, "plugins": entries}))
    return index_file


def test_cli_list_and_search(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    index_file = write_index(tmp_path)
    assert main(["list", "--index", str(index_file)]) == 0
    out = capsys.readouterr().out
    assert "demo-agent 1.2.3 [operate]" in out
    assert "qa-checker" in out

    assert main(["--index", str(index_file), "list", "--pillar", "verify", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [p["name"] for p in payload["plugins"]] == ["qa-checker"]
    assert payload["error"] is None

    assert main(["search", "websites", "--index", str(index_file)]) == 0
    assert "qa-checker" in capsys.readouterr().out


def test_cli_list_bundled_index(capsys: pytest.CaptureFixture[str]) -> None:
    bundled = REPO_ROOT / "marketplace" / "index.json"
    assert main(["list", "--index", str(bundled)]) == 0
    out = capsys.readouterr().out
    for name in ("ai-email-admin-agent", "ai-qa-website-tester", "ai-model-retrain-pipeline"):
        assert name in out


def test_cli_list_missing_index_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list", "--index", str(tmp_path / "nope.json"), "--json"]) == 1
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert json.loads(captured.out)["plugins"] == []


def test_cli_install_installed_uninstall(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package = write_plugin(tmp_path / "src")
    install_dir = tmp_path / "installed"
    args = ["--install-dir", str(install_dir)]
    assert main(["install", str(package), *args]) == 0
    assert "Installed demo-agent 1.2.3" in capsys.readouterr().out

    # Duplicate install is a handled error, --force overwrites.
    assert main(["install", str(package), *args]) == 1
    assert "already installed" in capsys.readouterr().err
    assert main(["install", str(package), "--force", *args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "demo-agent"

    assert main(["installed", *args]) == 0
    assert "demo-agent 1.2.3 [operate]" in capsys.readouterr().out

    assert main(["uninstall", "demo-agent", *args]) == 0
    assert "Uninstalled demo-agent" in capsys.readouterr().out
    assert main(["installed", *args]) == 0
    assert "No plugins installed." in capsys.readouterr().out


def test_cli_install_from_index_name(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_plugin(tmp_path / "packages")
    index_file = write_index(tmp_path)
    install_dir = tmp_path / "installed"
    code = main(
        ["install", "demo-agent", "--index", str(index_file), "--install-dir", str(install_dir)]
    )
    assert code == 0
    assert "Installed demo-agent" in capsys.readouterr().out
    # Remote-sourced entries refuse with guidance, not a crash.
    code = main(
        ["install", "qa-checker", "--index", str(index_file), "--install-dir", str(install_dir)]
    )
    assert code == 1
    assert "clone/download" in capsys.readouterr().err


def test_cli_validate_manifest_dir_and_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package = write_plugin(tmp_path / "src")
    assert main(["validate", str(package)]) == 0
    assert "OK: demo-agent 1.2.3 [operate]" in capsys.readouterr().out
    assert main(["validate", str(package / "loop-plugin.json"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "demo-agent"

    index_file = write_index(tmp_path)
    assert main(["validate", str(index_file)]) == 0
    assert "OK: index with 2 plugins" in capsys.readouterr().out

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(make_manifest(pillar="sideways")))
    assert main(["validate", str(bad)]) == 1
    assert "pillar" in capsys.readouterr().err
