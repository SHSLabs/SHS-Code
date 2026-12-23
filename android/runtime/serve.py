"""Serve just linux.shs to a development device via adb reverse, with resume."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import shutil

from base import PAYLOAD


class RuntimeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        archive = self.server.archive
        if self.path != '/linux.shs' or not archive.is_file():
            self.send_error(404)
            return
        size = archive.stat().st_size
        offset = 0
        requested = self.headers.get('Range')
        if requested is not None:
            match = re.fullmatch(r'bytes=([0-9]{1,18})-', requested)
            if not match or int(match[1]) >= size:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.end_headers()
                return
            offset = int(match[1])
        self.send_response(206 if requested else 200)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Length', str(size - offset))
        if requested:
            self.send_header('Content-Range', f'bytes {offset}-{size - 1}/{size}')
        self.end_headers()
        try:
            with archive.open('rb') as payload:
                payload.seek(offset)
                shutil.copyfileobj(payload, self.wfile, 256 * 1024)
        except (BrokenPipeError, ConnectionResetError):
            pass  # The Android installer keeps partial transfers on disk.


def server(archive, port):
    httpd = ThreadingHTTPServer(('127.0.0.1', port), RuntimeHandler)
    httpd.archive = archive
    return httpd


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18765)
    args = parser.parse_args()
    payload = PAYLOAD / 'linux.shs'
    if not payload.is_file():
        parser.error(f'Build the Linux runtime first: {payload} is missing')
    with server(payload, args.port) as httpd:
        port = httpd.server_port
        print(f'adb reverse tcp:{port} tcp:{port}\nRuntime URL: http://127.0.0.1:{port}/linux.shs', flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
