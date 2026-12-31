"""Check the signed debug artifact, embedded core and separately delivered runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED

from base import ANDROID, CACHE, PAYLOAD


def verify_signature(tools, apk):
    result = subprocess.check_output([tools / 'apksigner', 'verify', '--verbose', '--print-certs', apk], text=True)
    print(result)
    # Build Tools 37 reports the signature scheme ("V2 Signer:"); older
    # apksigner releases identify the same certificate as "Signer #1".
    certificates = re.findall(r'^(?:V[0-9.]+ Signer:|Signer #1) certificate SHA-256 digest: ([0-9a-fA-F]{64})$',
                              result, re.MULTILINE)
    assert 'Number of signers: 1' in result.splitlines() and len(set(certificates)) == 1, 'Expected one signing certificate'
    subprocess.run([tools / 'zipalign', '-c', '4', apk], check=True)
    with apk.open('rb') as stream:
        print(apk.name, apk.stat().st_size, hashlib.file_digest(stream, 'sha256').hexdigest())
    return certificates[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('apk', nargs='?', type=Path, default=ANDROID / 'app/build/outputs/apk/debug/app-debug.apk')
    parser.add_argument('--instrumentation', type=Path, help='Also verify alignment, matching signer and instrumentation target')
    parser.add_argument('--expected-runtime-url', help='Require this exact default linux.shs URL in the signed APK')
    parser.add_argument('--tools', type=Path, default=Path(os.environ.get('ANDROID_HOME', '')) / 'build-tools/37.0.0')
    args = parser.parse_args()
    apk = args.apk
    signer = verify_signature(args.tools, apk)
    if args.instrumentation:
        assert verify_signature(args.tools, args.instrumentation) == signer
        test_manifest = subprocess.check_output([args.tools / 'aapt2', 'dump', 'xmltree', args.instrumentation,
                                                 '--file', 'AndroidManifest.xml'], text=True)
        assert 'androidx.test.runner.AndroidJUnitRunner' in test_manifest
        assert any('targetPackage' in line and '"org.shslab.shscode"' in line for line in test_manifest.splitlines())
        print('Instrumentation runner, target package and signing identity match')
    info = subprocess.check_output([args.tools / 'aapt2', 'dump', 'badging', apk], text=True)
    assert re.search(r"^(?:minSdkVersion|sdkVersion):'30'$", info, re.MULTILINE)
    for field in ("package: name='org.shslab.shscode'", "targetSdkVersion:'28'",
                  "launchable-activity: name='org.shslab.shscode.MainActivity'", "native-code: 'arm64-v8a'"):
        assert field in info, field
        print(field)
    manifest = subprocess.check_output([args.tools / 'aapt2', 'dump', 'xmltree', apk,
                                        '--file', 'AndroidManifest.xml'], text=True)
    for field in ('extractNativeLibs', 'allowBackup', 'debuggable', 'org.shslab.shscode.EngineService'):
        line = next(line for line in manifest.splitlines() if field in line)
        if field != 'org.shslab.shscode.EngineService':
            assert line.endswith('false' if field == 'allowBackup' else 'true'), line
        print(line.strip())
    CACHE.mkdir(exist_ok=True, parents=True)
    with ZipFile(apk) as package, tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        assert 'classes.dex' in package.namelist()
        dex = [e for e in package.infolist() if e.filename.endswith('.dex')]
        assert all(e.compress_type == ZIP_DEFLATED for e in dex)
        print('Compressed DEX bytes', sum(e.compress_size for e in dex))
        libs = [n for n in package.namelist() if n.startswith('lib/')]
        assert all(n.startswith('lib/arm64-v8a/') for n in libs), libs
        for lib in ('libproot.so', 'libloader.so'):
            binary = package.read('lib/arm64-v8a/' + lib)
            assert binary[18:20] == b'\xb7\x00'
            assert binary == (ANDROID / 'generated/jniLibs/arm64-v8a' / lib).read_bytes()
        metadata = json.loads(package.read('assets/runtime.json'))
        if args.expected_runtime_url is not None:
            actual_url = metadata['linux.shs'].get('url')
            if actual_url != args.expected_runtime_url:
                raise SystemExit('Wrong default runtime URL in assets/runtime.json: '
                                 f'expected {args.expected_runtime_url!r}, got {actual_url!r}')
        assert 'assets/linux.shs' not in package.namelist() and apk.stat().st_size < 20_000_000
        for name in ('linux.shs', 'core.shs'):
            target = PAYLOAD / name
            if name == 'core.shs':
                entry = package.getinfo('assets/' + name)
                assert entry.compress_type == ZIP_STORED
                target = Path(tmp) / name
                with package.open(entry) as data, target.open('wb') as stream:
                    shutil.copyfileobj(data, stream, 1024 * 1024)
            assert target.stat().st_size == metadata[name]['size']
            with target.open('rb') as stream:
                assert hashlib.file_digest(stream, 'sha256').hexdigest() == metadata[name]['sha256']
            with ZipFile(target) as archive:
                assert len(archive.infolist()) == metadata[name]['entries']
                assert sum(i.file_size for i in archive.infolist()) == metadata[name]['bytes']
                if name == 'linux.shs':
                    for executable in ['usr/bin/bash', 'usr/bin/git', 'usr/local/bin/node', 'usr/local/bin/python3.12']:
                        with archive.open('X/' + executable) as program:
                            assert program.read(20)[18:20] == b'\xb7\x00', executable
                    assert archive.read('L/lib') == b'usr/lib'
                else:
                    names = {n[2:]: n for n in archive.namelist()}
                    paths = subprocess.check_output(['git', 'ls-files', 'app', 'tests', 'providers', 'src', 'desktop',
                                                     'docs', 'run*.py', 'main.py', 'scripts', 'Dockerfile', 'docker-compose.yml',
                                                     'requirements.txt', 'LICENSE', 'NOTICE', 'README.md', 'pyproject.toml', 'config.toml'],
                                                    cwd=ANDROID.parent, text=True)
                    for path in paths.splitlines():
                        assert archive.read(names['opt/shs/' + path]) == (ANDROID.parent / path).read_bytes(), path
                    for script in ('bridge.py', 'gateway.py', 'requirements.lock', 'debian.json', 'NOTICES.md'):
                        assert archive.read(names['opt/shs/' + script]) == (ANDROID / 'runtime' / script).read_bytes()
                    for script in ('shscode-gateway', 'shscode-ssh'):
                        assert 'X/opt/shs/bin/' + script in archive.namelist()
                    assert archive.read('F/opt/shs/connections.json') == package.read('assets/connections.json')
                    assert package.read('assets/connections.json') == (ANDROID / 'app/src/main/assets/connections.json').read_bytes()
                    assert len([n for n in names if n.startswith('opt/shs/app/skills/builtin/')]) == 29
                    print('All', len(paths.splitlines()), 'tracked source, test, companion and documentation files match')
                print(name, metadata[name])


if __name__ == '__main__':
    main()
