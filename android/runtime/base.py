"""Assemble a private Linux guest and Termux's Android launcher, without Docker/root."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import urllib.request

ANDROID = Path(__file__).resolve().parents[1]
CACHE = Path(os.getenv('SHS_ANDROID_CACHE', Path.home() / '.cache/shs-android'))
ROOT = CACHE / 'guest'
ASSETS = ANDROID / 'generated/assets'
PAYLOAD = ANDROID / 'generated/payload'
NATIVE = ANDROID / 'generated/jniLibs/arm64-v8a'
# docker.io/library/python:3.12.16-bookworm, linux/arm64/v8
IMAGE = 'b70cca9f158fd2301d0bba6dcb356ab087dff4f15ebe4fd7d8041bfa4926f77e'
REGISTRY = 'https://registry-1.docker.io/v2/library/python/'
NODE = 'https://nodejs.org/dist/v22.24.0/node-v22.24.0-linux-arm64.tar.gz'
TERMUX = {
    'p/proot/proot_5.1.107.105_aarch64.deb': 'da329490a50b9708d3be17357013cb3cd1c20b84c1849b51d437cb19ea2b1439',
    'libt/libtalloc/libtalloc_2.6.0_aarch64.deb': '9e1a28ccd53d96cf3f45ee51275f006f642cada4ee551dc38a1a96d4978d753d',
    'liba/libandroid-shmem/libandroid-shmem_0.7_aarch64.deb': '0da3a24d558b93c92bcf8d611e0826a99ff96e396b148e6cdf33b47c47c57ff6',
}


def fetch(url, digest, headers=None):
    out = CACHE / digest
    if not out.exists():
        print('Downloading', url, flush=True)
        # curl drops the authorization header on cross-origin blob redirects.
        cmd = ['curl', '--retry', '4', '-fsSL', '--proto', '=https']
        for key, value in (headers or {}).items():
            cmd.extend(['-H', f'{key}: {value}'])
        tmp = out.with_suffix('.tmp')
        subprocess.run([*cmd, url, '-o', tmp], check=True)
        tmp.replace(out)
    with out.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != digest:
            out.unlink()
            raise ValueError('Digest mismatch: ' + url)
    return out


def base():
    CACHE.mkdir(parents=True, exist_ok=True)
    if not (CACHE / IMAGE).exists():
        url = 'https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/python:pull'
        token = json.load(urllib.request.urlopen(url))['token']
        headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.oci.image.manifest.v1+json'}
        fetch(REGISTRY + 'manifests/sha256:' + IMAGE, IMAGE, headers)
    layers = [l['digest'][7:] for l in json.loads((CACHE / IMAGE).read_bytes())['layers']]
    if any(not (CACHE / h).exists() for h in layers):
        token = json.load(urllib.request.urlopen('https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/python:pull'))['token']
    else:
        token = ''
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        blobs = list(pool.map(lambda h: fetch(REGISTRY + 'blobs/sha256:' + h, h,
                                            {'Authorization': 'Bearer ' + token}), layers))
    node = fetch(NODE, 'c43161714546e5d65752727747aa2cec49248b03429bc26d406a8c1b097cee85')
    termux = CACHE / 'termux'
    for name, sha in TERMUX.items():
        package = fetch('https://packages.termux.dev/apt/termux-main/pool/main/' + name, sha)
        subprocess.run(['dpkg-deb', '-x', package, termux], check=True)
    usr = termux / 'data/data/com.termux/files/usr'
    NATIVE.mkdir(parents=True, exist_ok=True)
    for src, name in [('bin/proot', 'libproot.so'), ('libexec/proot/loader', 'libloader.so')]:
        shutil.copy(usr / src, NATIVE / name)
    shutil.rmtree(ROOT, ignore_errors=True)
    ROOT.mkdir()
    for blob in blobs:
        # Only the digest-pinned official layers above are trusted, including
        # Debian's absolute guest symlinks. Handle OCI deletion markers.
        with tarfile.open(blob) as tar:
            for member in tar:
                if Path(member.name).name.startswith('.wh.'):
                    path = ROOT / member.name.replace('.wh.', '')
                    if path.is_dir() and not path.is_symlink():
                        shutil.rmtree(path)
                    else:
                        path.unlink(missing_ok=True)
        subprocess.run(['tar', '--no-same-owner', '--exclude=.wh.*', '-xf', blob, '-C', ROOT], check=True)
    subprocess.run(['tar', '--no-same-owner', '-xf', node, '--strip-components=1', '-C', ROOT / 'usr/local'], check=True)
    for name in ('home/shs', 'workspace', 'dev', 'proc', 'sys', 'tmp', 'opt/launcher', 'opt/shs'):
        (ROOT / name).mkdir(exist_ok=True, parents=True)
    for name in ('libtalloc.so.2', 'libandroid-shmem.so'):
        shutil.copy(usr / 'lib' / name, ROOT / 'opt/launcher' / name)
    for package, license_file in [('proot', 'GPL-2'), ('libtalloc', 'GPL-3')]:
        shutil.copy(ROOT / 'usr/share/common-licenses' / license_file, ROOT / 'opt/launcher' / (package + '.txt'))
    shutil.copy(usr / 'share/doc/libandroid-shmem/copyright', ROOT / 'opt/launcher/shmem.txt')
    (ROOT / 'etc/hosts').write_text('127.0.0.1 localhost\n::1 localhost\n')
    (ROOT / 'etc/resolv.conf').touch()
    (ROOT / 'etc/apt/apt.conf.d/99android').write_text('APT::Sandbox::User "root";\n')
    # No Android shell or Termux installation is required for guest commands.
    (ROOT / 'usr/local/bin/pkg').symlink_to('/usr/bin/apt')
    print('Prepared', ROOT)


if __name__ == '__main__':
    base()
