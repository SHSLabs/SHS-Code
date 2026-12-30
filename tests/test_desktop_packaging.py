from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_packaging():
    spec = importlib.util.spec_from_file_location("desktop_packaging", ROOT / "desktop" / "packaging.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_native_gui_command_is_loopback_launcher_and_host_named():
    packaging = load_packaging()
    command = packaging.build_command("gui", "linux")
    assert command[0] == "pyinstaller"
    assert str(ROOT / "desktop" / "launcher.py") in command
    assert "--onefile" in command
    assert "--windowed" in command
    assert "shscode-gui-linux" in command[command.index("--name") + 1]


def test_platform_targets_and_companion_entry_points_exist():
    packaging = load_packaging()
    for target in packaging.TARGETS:
        entry, _ = packaging.TARGETS[target]
        assert entry.is_file(), target
    assert set(packaging.PLATFORMS) == {"linux", "macos", "windows"}


def test_dry_run_has_no_build_side_effect(capsys):
    packaging = load_packaging()
    assert packaging.main(["--target", "gui", "--platform", "windows", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "pyinstaller" in output
    assert "desktop/launcher.py" in output
    assert not (ROOT / "release" / "shscode-gui-windows-4.4.1.exe").exists()


def test_packaging_config_excludes_credentials():
    text = (ROOT / "desktop" / "packaging.toml").read_text()
    assert "api_key" not in text.lower()
    assert "secret" not in text.lower()
    assert "127.0.0.1" not in text
