"""Packaged SHS Code desktop host for the local web GUI.

The host binds to loopback by default and opens the existing /gui surface.
"""
from __future__ import annotations

import argparse
import socket
import threading
import time
import webbrowser


def _wait_for_server(host: str, port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="SHS Code local desktop GUI")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (loopback by default)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    import uvicorn
    from app.server.main import app

    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="info"))
    thread = threading.Thread(target=server.run, name="shscode-server", daemon=True)
    thread.start()
    if not _wait_for_server(args.host, args.port):
        raise SystemExit(f"SHS Code server did not start on {args.host}:{args.port}")
    if not args.no_browser:
        webbrowser.open(f"http://{args.host}:{args.port}/gui")
    try:
        thread.join()
    except KeyboardInterrupt:
        server.should_exit = True
        thread.join(timeout=5)


if __name__ == "__main__":
    main()
