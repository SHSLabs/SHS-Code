"""Cross-platform desktop packaging command builder.

PyInstaller is host-native: run this script on the OS being packaged. The
``--dry-run`` mode is deterministic and never installs packages or executes a
build.
"""
from __future__ import annotations

import argparse
import os
import platform
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "release"

PLATFORMS = {
    "linux": {"suffix": "", "windowed": False},
    "macos": {"suffix": "", "windowed": True},
    "windows": {"suffix": ".exe", "windowed": True},
}
TARGETS = {
    "gui": (ROOT / "desktop" / "launcher.py", "SHSCodeGUI"),
    "flet": (ROOT / "app" / "desktop" / "main.py", "SHSCodeFlet"),
    "cli": (ROOT / "main.py", "SHSCode"),
    "macos-menubar": (ROOT / "desktop" / "macos" / "menubar.py", "SHSCodeMenuBar"),
    "windows-hub": (ROOT / "desktop" / "windows_hub" / "hub.py", "SHSCodeHub"),
}


def host_platform() -> str:
    value = platform.system().lower()
    return {"darwin": "macos", "windows": "windows"}.get(value, "linux")


def build_command(target: str = "gui", target_platform: str | None = None,
                  *, one_dir: bool = False, version: str = "4.4.1") -> list[str]:
    target_platform = target_platform or host_platform()
    if target not in TARGETS:
        raise ValueError(f"unknown target: {target}")
    if target_platform not in PLATFORMS:
        raise ValueError(f"unknown platform: {target_platform}")
    entry, label = TARGETS[target]
    suffix = PLATFORMS[target_platform]["suffix"]
    name = f"shscode-{target}-{target_platform}-{version}"
    cmd = [
        "pyinstaller",
        "--onedir" if one_dir else "--onefile",
        "--noconfirm",
        "--clean",
        "--name", name,
        "--distpath", str(RELEASE),
        "--workpath", str(ROOT / "build" / "_pyinstaller" / target),
        "--specpath", str(ROOT / "build"),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'LICENSE'}{os.pathsep}.",
        "--collect-data", "app",
        "--collect-submodules", "app",
        "--collect-all", "pydantic",
    ]
    if target in {"gui", "flet", "macos-menubar", "windows-hub"}:
        cmd.append("--windowed")
    else:
        cmd.append("--console")
    cmd.append(str(entry))
    return cmd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a native SHS Code desktop package")
    parser.add_argument("--target", choices=sorted(TARGETS), default="gui")
    parser.add_argument("--platform", choices=sorted(PLATFORMS), default=None)
    parser.add_argument("--version", default="4.4.1")
    parser.add_argument("--onedir", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    command = build_command(args.target, args.platform, one_dir=args.onedir, version=args.version)
    print(shlex.join(command))
    if args.dry_run:
        return 0
    import subprocess
    subprocess.run(command, cwd=ROOT, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
