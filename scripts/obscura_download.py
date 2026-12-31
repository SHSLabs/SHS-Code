"""Download a pinned standard Obscura build into a new private directory."""
import argparse
import hashlib
import platform
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

RELEASE = 'https://github.com/h4ckf0r0day/obscura/releases/download/v0.3.0'
SHA256 = {
    'x86_64-linux.tar.gz': 'ec768f4ebe0148c32985e62114397a86974691e9f0364d14b24057aab4df1bdd',
    'aarch64-linux.tar.gz': '36175040350220dcb4b73624b5b056aa975b6fcb4a455f1e58ace0bcf7366082',
    'x86_64-macos.tar.gz': '5f3f756a7c8f576179527db4f748bc995a9e1239851e52d192dde985e17b35ec',
    'aarch64-macos.tar.gz': '74a613f48712f0d2668599d71819db5087e86e23617b4f4c4fbb498d71d606c8',
    'x86_64-windows.zip': '953de759aef7839876a03423cd905d64ad79a334be28bce4bc1cec642acea579',
}


def download(destination: Path) -> Path:
    system = platform.system().lower().replace('darwin', 'macos')
    arch = platform.machine().lower().replace('amd64', 'x86_64').replace('arm64', 'aarch64')
    windows = system == 'windows'
    target = f'{arch}-{system}' + ('.zip' if windows else '.tar.gz')
    if target not in SHA256:
        raise ValueError(f'No pinned Obscura build for {target}')
    if destination.exists():
        raise FileExistsError(f'Choose a new directory: {destination}')
    suffix = '.exe' if windows else ''
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        archive = Path(directory) / ('obscura-' + target)
        with urllib.request.urlopen(f'{RELEASE}/{archive.name}', timeout=60) as source, archive.open('xb') as out:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                if out.tell() + len(chunk) > 100 * 1024 * 1024:
                    raise ValueError('Unexpected Obscura archive size')
                out.write(chunk)
        with archive.open('rb') as data:
            if hashlib.file_digest(data, 'sha256').hexdigest() != SHA256[target]:
                raise ValueError('Obscura SHA-256 mismatch')
        binaries = Path(directory) / 'runtime'
        binaries.mkdir(mode=0o700)
        with zipfile.ZipFile(archive) if windows else tarfile.open(archive) as bundle:
            for name in ('obscura', 'obscura-worker'):
                binary = binaries / (name + suffix)
                source = bundle.open(binary.name) if windows else bundle.extractfile(binary.name)
                with source, binary.open('xb') as out:
                    shutil.copyfileobj(source, out)
                binary.chmod(0o700)
        binaries.rename(destination)
    return destination / ('obscura' + suffix)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='New directory outside your project')
    args = parser.parse_args()
    try:
        print(download(args.directory.expanduser().absolute()))
    except (ValueError, OSError) as error:
        parser.error(str(error))
