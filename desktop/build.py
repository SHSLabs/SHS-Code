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
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "release"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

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
                  *, one_dir: bool = False, version: str = VERSION,
                  staging: Path | None = None) -> list[str]:
    target_platform = target_platform or host_platform()
    if target not in TARGETS:
        raise ValueError(f"unknown target: {target}")
    if target_platform not in PLATFORMS:
        raise ValueError(f"unknown platform: {target_platform}")
    entry, _ = TARGETS[target]
    name = "SHSCode" if staging else f"shscode-{target}-{target_platform}-{version}"
    work = (staging or ROOT) / "build"
    # Collection runs before --paths takes effect; module mode exposes the checkout.
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onedir" if one_dir else "--onefile",
        "--noconfirm",
        "--clean",
        "--name", name,
        "--distpath", str(staging or RELEASE),
        "--workpath", str(work / "_pyinstaller" / target),
        "--specpath", str(work),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'LICENSE'}:.",
        "--add-data", f"{ROOT / 'NOTICE'}:.",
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


def _stage_deb(staging: Path, version: str) -> None:
    root = staging / "package"
    arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    (root / "DEBIAN").mkdir(parents=True)
    (root / "DEBIAN" / "control").write_text(
        f"Package: shscode-gui\nVersion: {version}\nArchitecture: {arch}\n"
        "Maintainer: SHS Lab\nSection: devel\nPriority: optional\n"
        "Depends: libc6, libstdc++6, xdg-utils\n"
        "Recommends: libxcb-cursor0, libxkbcommon-x11-0, libxcb-icccm4, libxcb-keysyms1, "
        "libgl1, libegl1, libnss3, libasound2t64 | libasound2, libxtst6, libxcomposite1, libxdamage1, libxrandr2\n"
        "Description: SHS Code local desktop coding assistant\n", encoding="utf-8")
    (root / "opt").mkdir()
    (staging / "SHSCode").rename(root / "opt" / "shscode")
    (root / "usr/bin").mkdir(parents=True)
    (root / "usr/bin/shscode-gui").symlink_to("../../opt/shscode/SHSCode")
    applications = root / "usr/share/applications"
    applications.mkdir(parents=True)
    (applications / "shscode-gui.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=SHS Code\nExec=shscode-gui --embedded\n"
        "Terminal=false\nCategories=Development;\n", encoding="utf-8")
    # Build workspaces can inherit setgid directories or a restrictive umask.
    root.chmod(0o755)
    for path in root.rglob("*"):
        if not path.is_symlink():
            path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o100 else 0o644)


def installer_commands(system: str, version: str, staging: Path, *, dry_run: bool, signed: bool = True):
    config = tomllib.loads((ROOT / "desktop" / "packaging.toml").read_text(encoding="utf-8"))[system]

    def identity(key: str) -> str:
        variable = config[key]
        if dry_run:
            return f"<{variable}>"
        value = os.environ.get(variable, "").strip()
        if not value or value == "-":
            raise ValueError(f"Set {variable} to a signing identity")
        return value

    build = build_command("gui", system, one_dir=system != "windows", staging=staging)
    payload = str(staging / config["executable"])
    name = f"shscode-gui-{system}-{version}" + ("" if signed else "-unsigned")
    if system == "linux":
        installer = staging / f"{name}.deb"
        return installer, [
            build,
            ["dpkg-deb", "--build", "--root-owner-group", "-Zxz", "-z2", str(staging / 'package'), str(installer)],
            ["dpkg-deb", "--info", str(installer)],
        ]
    if system == "macos":
        installer = staging / f"{name}.pkg"
        if not signed:
            build[-1:-1] = ["--osx-bundle-identifier", config["bundle_id"]]
            return installer, [build, ["productbuild", "--component", payload, "/Applications", str(installer)]]
        build[-1:-1] = ["--codesign-identity", identity("application_identity_env"),
                        "--osx-bundle-identifier", config["bundle_id"]]
        return installer, [
            build,
            ["codesign", "--verify", "--deep", "--strict", payload],
            ["productbuild", "--component", payload, "/Applications", "--sign",
             identity("installer_identity_env"), str(installer)],
            ["pkgutil", "--check-signature", str(installer)],
        ]

    installer = staging / f"{name}-setup.exe"
    compile_setup = ["ISCC", f"/DAppVersion={version}", f"/DPayload={payload}", f"/O{staging}",
                     f"/F{installer.stem}", str(ROOT / "desktop" / "windows.iss")]
    if not signed:
        return installer, [build, compile_setup]
    thumbprint = identity("thumbprint_env")
    if not dry_run and not re.fullmatch(r"[0-9A-Fa-f]{40}", thumbprint):
        raise ValueError("Expected a 40-digit certificate thumbprint")
    sign = ["signtool", "sign", "/fd", "SHA256", "/sha1", thumbprint]
    verify = ["signtool", "verify", "/pa"]
    return installer, [
        build, [*sign, payload], [*verify, payload],
        compile_setup,
        [*sign, str(installer)], [*verify, str(installer)],
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a native SHS Code desktop package")
    parser.add_argument("--target", choices=sorted(TARGETS), default="gui")
    parser.add_argument("--platform", choices=sorted(PLATFORMS), default=None)
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--onedir", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    installer_type = parser.add_mutually_exclusive_group()
    installer_type.add_argument("--signed-installer", action="store_true",
                                help="Build and verify a native Windows or macOS GUI installer")
    installer_type.add_argument("--installer", action="store_true",
                                help="Build an unsigned GUI installer (.deb, .pkg or Inno Setup)")
    parser.add_argument("--installer-dir", type=Path, help="Installer destination (default: release)")
    args = parser.parse_args(argv)
    system = args.platform or host_platform()
    if not args.dry_run and system != host_platform():
        parser.error("PyInstaller builds must run on the target OS; use --dry-run to preview")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", args.version):
        parser.error("version must be MAJOR.MINOR.PATCH")
    if not (args.signed_installer or args.installer):
        if args.installer_dir:
            parser.error("--installer-dir requires an installer target")
        command = build_command(args.target, system, one_dir=args.onedir, version=args.version)
        print(shlex.join(command))
        if not args.dry_run:
            subprocess.run(command, cwd=ROOT, check=True)
        return 0

    if args.target != "gui" or args.onedir:
        parser.error("Installers require the GUI and select their own bundle format")
    if args.signed_installer and system == "linux":
        parser.error("--signed-installer requires Windows or macOS")
    if args.dry_run:
        _, commands = installer_commands(system, args.version, Path("<staging>"), dry_run=True,
                                         signed=args.signed_installer)
        for command in commands:
            print(shlex.join(command))
        return 0
    destination = (args.installer_dir or RELEASE).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        try:
            installer, commands = installer_commands(system, args.version, Path(staging), dry_run=False,
                                                     signed=args.signed_installer)
        except ValueError as exc:
            parser.error(str(exc))
        for command in commands:
            if command[:2] == ["dpkg-deb", "--build"]:
                _stage_deb(Path(staging), args.version)
            subprocess.run(command, cwd=ROOT, check=True)
        destination.mkdir(exist_ok=True)
        installer.replace(destination / installer.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
