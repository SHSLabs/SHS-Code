from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from desktop import build as packaging

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which('bash'), reason='requires Bash')
def test_desktop_wrapper_dry_run():
    for flag, entry in [("--gui", "desktop/launcher.py"), ("--cli", "main.py"), ("--flet", "app/desktop/main.py")]:
        command = subprocess.check_output(
            ["bash", ROOT / "build_desktop.sh", flag, "--onedir", "--dry-run"], cwd=ROOT, text=True)
        assert "--onedir" in command
        assert str(ROOT / entry) in command


def test_native_gui_command_is_loopback_launcher_and_host_named():
    command = packaging.build_command("gui", "linux")
    assert command[0] == "pyinstaller"
    assert str(ROOT / "desktop" / "launcher.py") in command
    assert "--onefile" in command
    assert "--windowed" in command
    assert "shscode-gui-linux" in command[command.index("--name") + 1]


def test_platform_targets_and_companion_entry_points_exist():
    for target in packaging.TARGETS:
        entry, _ = packaging.TARGETS[target]
        assert entry.is_file(), target
    assert set(packaging.PLATFORMS) == {"linux", "macos", "windows"}


def test_dry_run_has_no_build_side_effect(capsys):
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
