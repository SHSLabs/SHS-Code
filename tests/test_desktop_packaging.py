from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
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
    assert command[:3] == [sys.executable, "-m", "PyInstaller"]
    assert command[command.index("--collect-data") + 1] == "app"
    assert str(ROOT / "desktop" / "launcher.py") in command
    assert "--onefile" in command
    assert "--windowed" in command
    assert "shscode-gui-linux" in command[command.index("--name") + 1]


def test_platform_targets_and_companion_entry_points_exist():
    for target in packaging.TARGETS:
        entry, _ = packaging.TARGETS[target]
        assert entry.is_file(), target
    assert set(packaging.PLATFORMS) == {"linux", "macos", "windows"}


def test_dry_run_has_no_build_side_effect(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(packaging, "RELEASE", tmp_path)
    assert packaging.main(["--target", "gui", "--platform", "windows", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "-m PyInstaller" in output
    assert "desktop/launcher.py" in output
    assert f"shscode-gui-windows-{packaging.VERSION}" in output
    assert not list(tmp_path.iterdir())


def test_build_versions_match():
    from app import __version__

    assert packaging.VERSION == __version__
    gradle = (ROOT / "android/app/build.gradle.kts").read_text()
    assert f'versionName = "{__version__}-android.' in gradle


def test_unsigned_build_rejects_cross_compilation(monkeypatch):
    monkeypatch.setattr(packaging, "host_platform", lambda: "linux")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected build"))
    with pytest.raises(SystemExit, match="2"):
        packaging.main(["--platform", "windows"])


def test_launcher_requires_its_own_server_to_start():
    from unittest.mock import Mock
    from desktop.launcher import _wait_for_server

    thread = Mock()
    thread.is_alive.side_effect = [True, False]
    assert not _wait_for_server(Mock(started=False), thread)
    assert _wait_for_server(Mock(started=True), Mock())


def test_packaging_config_excludes_credentials():
    text = (ROOT / "desktop" / "packaging.toml").read_text()
    assert "api_key" not in text.lower()
    assert "secret" not in text.lower()
    assert "127.0.0.1" not in text


@pytest.mark.parametrize(("system", "tools", "variables"), [
    ("macos", [sys.executable, "codesign", "productbuild", "pkgutil"],
     ["SHSCODE_MAC_APP_IDENTITY", "SHSCODE_MAC_INSTALLER_IDENTITY"]),
    ("windows", [sys.executable, "signtool", "signtool", "ISCC", "signtool", "signtool"],
     ["SHSCODE_WIN_CERT_SHA1"]),
])
def test_signed_dry_run_uses_placeholders(system, tools, variables, monkeypatch, capsys):
    for variable in variables:
        monkeypatch.setenv(variable, "not-for-logs")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("dry run executed a command"))
    assert packaging.main(["--platform", system, "--signed-installer", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert [shlex.split(line)[0] for line in output.splitlines()] == tools
    assert all(variable in output for variable in variables)
    assert "not-for-logs" not in output
    if system == "macos":
        assert "--codesign-identity" in output and "--check-signature" in output
    else:
        assert output.count("/fd SHA256") == output.count("verify /pa") == 2
        assert (ROOT / "desktop" / "windows.iss").is_file()


@pytest.mark.parametrize("options", [
    ["--platform", "linux"], ["--platform", "macos"], ["--target", "cli"],
    ["--onedir"], ["--version", "../../bad"], [],
])
def test_signed_build_rejects_unsupported_or_unconfigured_options(options, monkeypatch, tmp_path):
    monkeypatch.setattr(packaging, "host_platform", lambda: "windows")
    monkeypatch.setattr(packaging, "RELEASE", tmp_path / "release")
    monkeypatch.delenv("SHSCODE_WIN_CERT_SHA1", raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected build"))
    with pytest.raises(SystemExit, match="2"):
        packaging.main(["--signed-installer", *options])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("valid", [True, False])
def test_only_verified_installers_leave_staging(valid, monkeypatch, tmp_path):
    monkeypatch.setattr(packaging, "host_platform", lambda: "windows")
    monkeypatch.setattr(packaging, "RELEASE", tmp_path / "release")
    monkeypatch.setenv("SHSCODE_WIN_CERT_SHA1", "B" * 40)
    output = f"shscode-gui-windows-{packaging.VERSION}-setup.exe"

    def run(command, *, cwd, check):
        assert check and cwd == ROOT
        if command[0] == "ISCC":
            directory = next(arg[2:] for arg in command if arg.startswith("/O"))
            (Path(directory) / output).write_bytes(b"fixture")
        if command[:2] == ["signtool", "verify"] and command[-1].endswith(output) and not valid:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(subprocess, "run", run)
    if valid:
        assert packaging.main(["--signed-installer"]) == 0
        assert (packaging.RELEASE / output).read_bytes() == b"fixture"
    else:
        with pytest.raises(subprocess.CalledProcessError):
            packaging.main(["--signed-installer"])
        assert not list(tmp_path.iterdir())
