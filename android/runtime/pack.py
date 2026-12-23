"""Produce streaming ZIP archives. D/F/X/L encode directory/file/program/link.

Android ZipInputStream doesn't expose POSIX modes. Links are restored last,
so archive extraction never follows a guest link into the host.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from base import ANDROID, ASSETS, CACHE, NATIVE, PAYLOAD, ROOT, base, fetch

REPO = ANDROID.parent
HERE = ANDROID / 'runtime'
SITE = ROOT / 'usr/local/lib/python3.12/site-packages'
# A locally rebuilt guest can have different bytes even at the same version.
HOSTED_RUNTIMES = {
    'a8e347b4dbeb27212288c9ea16dcb33b2f2ca807609ca96148fcd88a9db7a5e0':
        'https://github.com/SHSLabs/SHS-Code/releases/download/v4.4.0-android/linux.shs',
}


def runtime_url(sha256):
    url = os.getenv('SHS_ANDROID_RUNTIME_URL', '').rstrip('/')
    if not url:
        return HOSTED_RUNTIMES.get(sha256, '')
    return url if url.endswith('/linux.shs') else url + '/linux.shs'


def dependencies():
    site = CACHE / 'site'
    shutil.rmtree(site, ignore_errors=True)
    subprocess.run(['uv', 'pip', 'install', '--python-platform', 'aarch64-manylinux_2_36',
                    '--python-version', '3.12', '--target', site, '--link-mode', 'copy',
                    '--only-binary', ':all:', '-r', HERE / 'requirements.lock'], check=True)
    shutil.copytree(site, SITE, dirs_exist_ok=True, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
    llama = fetch('https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.19/'
                  'llama_cpp_python-0.3.19-cp312-cp312-linux_aarch64.whl',
                  'b19a44ea2b83bff36670b1173c36198d3b5dc6627facdb76a4fc5c7e454c258e')
    with ZipFile(llama) as wheel:
        wheel.extractall(SITE)
    for entry in (SITE / 'bin').iterdir():
        data = entry.read_bytes()
        if data.startswith(b'#!') and b'python' in data.splitlines()[0]:
            entry.write_bytes(b'#!/usr/local/bin/python3\n' + data.split(b'\n', 1)[1])
        entry.replace(ROOT / 'usr/local/bin' / entry.name)
    # Additional shared libraries for the headless browser and audio tools.
    for url, digest in json.loads((HERE / 'debian.json').read_text()).values():
        package = fetch('https://deb.debian.org/debian/' + url, digest)
        subprocess.run(['dpkg-deb', '-x', package, ROOT], check=True)
    restore_usr_merge()
    chrome = fetch('https://storage.googleapis.com/chrome-for-testing-public/161.0.8219.4/'
                   'linux-arm64/chrome-headless-shell-linux-arm64.zip',
                   '92677b97e77ff53aea4b4711b03521179adb880d199b90ba0b838e17273ec5e9')
    browser = ROOT / 'opt/browsers/chromium_headless_shell-1260'
    browser.mkdir(parents=True, exist_ok=True)
    subprocess.run(['unzip', '-qo', chrome, '-d', browser], check=True)
    (browser / 'INSTALLATION_COMPLETE').touch()


def restore_usr_merge():
    # dpkg-deb -x of pre-usrmerge packages can replace /lib with a directory,
    # hiding the guest ELF interpreter. Restore the base image's merged layout.
    for name in ('lib', 'bin', 'sbin'):
        path = ROOT / name
        if not path.is_symlink():
            shutil.copytree(path, ROOT / 'usr' / name, dirs_exist_ok=True, symlinks=True)
            shutil.rmtree(path)
            path.symlink_to('usr/' + name)
    assert (ROOT / 'lib/ld-linux-aarch64.so.1').is_file()


def archive(root, name):
    out = (PAYLOAD if name == 'linux.shs' else ASSETS) / name
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix('.tmp')
    with ZipFile(tmp, 'w', ZIP_DEFLATED, compresslevel=5, strict_timestamps=False) as z:
        for f in sorted(root.rglob('*')):
            path = f.relative_to(root)
            if '__pycache__' in path.parts:
                continue
            if name == 'core.shs':
                # The content hash controls upgrades. Build timestamps must not
                # trigger a destructive reinstall of the user's Linux packages.
                kind = 'D' if f.is_dir() else 'X' if f.stat().st_mode & 0o111 else 'F'
                entry = ZipInfo(f'{kind}/{path}')
                z.writestr(entry, b'' if f.is_dir() else f.read_bytes(), ZIP_DEFLATED)
            elif f.is_symlink():
                z.writestr('L/' + str(path), os.readlink(f))
            elif f.is_dir():
                z.writestr('D/' + str(path), b'')
            elif f.is_file():
                z.write(f, ('X/' if f.stat().st_mode & 0o111 else 'F/') + str(path))
    tmp.replace(out)
    print(name, out.stat().st_size, flush=True)


def core():
    for name in ('libproot.so', 'libloader.so'):
        if (NATIVE / name).read_bytes()[18:20] != b'\xb7\x00':
            raise ValueError('Expected AArch64: ' + name)
    overlay = CACHE / 'next-overlay'
    shutil.rmtree(overlay, ignore_errors=True)
    project = overlay / 'opt/shs'
    # Ship every tracked implementation file, including entry scripts, skills,
    # migrations and the real GUI. Never glob local configs, build or test data.
    paths = subprocess.check_output(['git', 'ls-files', 'app', 'src', 'providers', 'tests', 'desktop',
                                     'scripts', 'Dockerfile', 'docker-compose.yml', 'requirements.txt',
                                     'docs', 'LICENSE', 'README.md', 'pyproject.toml', 'main.py',
                                     'run*.py', 'config.toml'], cwd=REPO, text=True).splitlines()
    for path in paths:
        dst = project / path
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy(REPO / path, dst)
    for name in ('bridge.py', 'gateway.py', 'requirements.lock', 'debian.json', 'NOTICES.md'):
        shutil.copy(HERE / name, project / name)
    shutil.copy(ANDROID / 'app/src/main/assets/connections.json', project / 'connections.json')
    scripts = tomllib.loads((project / 'pyproject.toml').read_text())['project']['scripts']
    scripts['shscode-gateway'] = 'gateway:main'
    scripts['shscode-ssh'] = 'gateway:ssh_main'
    bindir = project / 'bin'
    bindir.mkdir(parents=True)
    for name, fn in scripts.items():
        module, attr = fn.split(':')
        f = bindir / name
        f.write_text(f'#!/usr/local/bin/python3\nfrom {module} import {attr}\nraise SystemExit({attr}())\n')
        f.chmod(0o755)
    archive(overlay, 'core.shs')
    old = CACHE / 'old-overlay'
    shutil.rmtree(old, ignore_errors=True)
    if (CACHE / 'overlay').exists():
        (CACHE / 'overlay').rename(old)
    overlay.rename(CACHE / 'overlay')
    metadata = {}
    if (ASSETS / 'linux.shs').exists():
        raise ValueError('Move linux.shs out of the APK assets into generated/payload/')
    for path in (PAYLOAD / 'linux.shs', ASSETS / 'core.shs'):
        with path.open('rb') as f, ZipFile(f) as z:
            f.seek(0)
            metadata[path.name] = {'sha256': hashlib.file_digest(f, 'sha256').hexdigest(),
                                   'size': path.stat().st_size, 'bytes': sum(i.file_size for i in z.infolist()),
                                   'entries': len(z.infolist())}
    metadata['linux.shs']['url'] = runtime_url(metadata['linux.shs']['sha256'])
    (ASSETS / 'runtime.json').write_text(json.dumps(metadata, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('part', choices=['linux', 'core'])
    if parser.parse_args().part == 'linux':
        base()
        dependencies()
        archive(ROOT, 'linux.shs')
    else:
        core()
