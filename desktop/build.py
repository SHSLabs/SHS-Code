"""Cross-platform desktop packaging command builder.

PyInstaller is host-native: run this script on the OS being packaged. The
``--dry-run`` mode is deterministic and never installs packages or executes a
build.
"""
from __future__ import annotations

import argparse
import os
import platform
import re
import shlex
import subprocess
import tempfile
import tomllib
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
                  *, one_dir: bool = False, version: str = "4.4.1",
                  staging: Path | None = None) -> list[str]:
    target_platform = target_platform or host_platform()
    if target not in TARGETS:
        raise ValueError(f"unknown target: {target}")
    if target_platform not in PLATFORMS:
        raise ValueError(f"unknown platform: {target_platform}")
    entry, _ = TARGETS[target]
    name = "SHSCode" if staging else f"shscode-{target}-{target_platform}-{version}"
    cmd = [
        "pyinstaller",
        "--onedir" if one_dir else "--onefile",
        "--noconfirm",
        "--clean",
        "--name", name,
        "--distpath", str(staging or RELEASE),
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


def installer_commands(system: str, version: str, staging: Path, *, dry_run: bool):
    config = tomllib.loads((ROOT / "desktop" / "packaging.toml").read_text(encoding="utf-8"))[system]

    def identity(key: str) -> str:
        variable = config[key]
        if dry_run:
            return f"<{variable}>"
        value = os.environ.get(variable, "").strip()
        if not value or value == "-":
            raise ValueError(f"Set {variable} to a signing identity")
        return value

    build = build_command("gui", system, one_dir=system == "macos", staging=staging)
    payload = str(staging / config["executable"])
    name = f"shscode-gui-{system}-{version}"
    if system == "macos":
        installer = staging / f"{name}.pkg"
        build[-1:-1] = ["--codesign-identity", identity("application_identity_env"),
                        "--osx-bundle-identifier", config["bundle_id"]]
        return installer, [
            build,
            ["codesign", "--verify", "--deep", "--strict", payload],
            ["productbuild", "--component", payload, "/Applications", "--sign",
             identity("installer_identity_env"), str(installer)],
            ["pkgutil", "--check-signature", str(installer)],
        ]

    thumbprint = identity("thumbprint_env")
    if not dry_run and not re.fullmatch(r"[0-9A-Fa-f]{40}", thumbprint):
        raise ValueError("Expected a 40-digit certificate thumbprint")
    installer = staging / f"{name}-setup.exe"
    sign = ["signtool", "sign", "/fd", "SHA256", "/sha1", thumbprint]
    verify = ["signtool", "verify", "/pa"]
    return installer, [
        build, [*sign, payload], [*verify, payload],
        ["ISCC", f"/DAppVersion={version}", f"/DPayload={payload}", f"/O{staging}",
         f"/F{installer.stem}", str(ROOT / "desktop" / "windows.iss")],
        [*sign, str(installer)], [*verify, str(installer)],
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a native SHS Code desktop package")
    parser.add_argument("--target", choices=sorted(TARGETS), default="gui")
    parser.add_argument("--platform", choices=sorted(PLATFORMS), default=None)
    parser.add_argument("--version", default="4.4.1")
    parser.add_argument("--onedir", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--signed-installer", action="store_true",
                        help="Build and verify a native Windows or macOS GUI installer")
    args = parser.parse_args(argv)
    if not args.signed_installer:
        command = build_command(args.target, args.platform, one_dir=args.onedir, version=args.version)
        print(shlex.join(command))
        if not args.dry_run:
            subprocess.run(command, cwd=ROOT, check=True)
        return 0

    system = args.platform or host_platform()
    if args.target != "gui" or args.onedir or system not in {"macos", "windows"}:
        parser.error("--signed-installer requires Windows or macOS GUI and selects its own bundle format")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", args.version):
        parser.error("installer version must be MAJOR.MINOR.PATCH")
    if args.dry_run:
        _, commands = installer_commands(system, args.version, Path("<staging>"), dry_run=True)
        for command in commands:
            print(shlex.join(command))
        return 0
    if system != host_platform():
        parser.error("signed installers must be built on the target OS")
    with tempfile.TemporaryDirectory(dir=RELEASE.parent) as staging:
        try:
            installer, commands = installer_commands(system, args.version, Path(staging), dry_run=False)
        except ValueError as exc:
            parser.error(str(exc))
        for command in commands:
            subprocess.run(command, cwd=ROOT, check=True)
        RELEASE.mkdir(exist_ok=True)
        installer.replace(RELEASE / installer.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
