"""Exercise the ARM64 agent tool on local Chromium or a loopback Playwright server."""
import argparse
from pathlib import Path
import subprocess
import sys

from base import ANDROID


def run(endpoint=None):
    command = [sys.executable, ANDROID / 'runtime/probe.py', '--arm', 'env', 'SHSCODE_MOBILE_PROVIDER=mock']
    if endpoint:
        command.append('SHSCODE_PLAYWRIGHT_WS=' + endpoint)
    with (ANDROID / 'runtime/parity.py').open('rb') as script:
        subprocess.run([*command, 'python', '-u', '-', 'browser'], stdin=script, check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--host-browser', action='store_true', help='Launch an isolated remote browser on loopback')
    args = parser.parse_args()
    if not args.host_browser:
        run()
    else:
        import playwright
        driver = Path(playwright.__file__).parent / 'driver'
        script = """
        const {chromium} = require('./package');
        (async () => {
          const server = await chromium.launchServer({headless: true, host: '127.0.0.1'});
          console.log(server.wsEndpoint());
          process.stdin.resume();
          process.stdin.on('end', () => server.close());
        })().catch(e => {console.error(e); process.exit(1)});
        """
        with subprocess.Popen([driver / 'node', '-e', script], cwd=driver,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as server:
            try:
                url = server.stdout.readline().strip()
                assert url.startswith('ws://127.0.0.1:')
                run(url)
            finally:
                server.stdin.close()
