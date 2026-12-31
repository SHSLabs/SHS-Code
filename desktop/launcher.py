"""Packaged SHS Code desktop host for the local web GUI.

The host binds to loopback by default and opens the existing /gui surface.
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import time
import webbrowser


def _wait_for_server(server, thread: threading.Thread, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while thread.is_alive() and time.monotonic() < deadline:
        if server.started:
            return True
        thread.join(timeout=0.1)
    return False


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="SHS Code local desktop GUI")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (loopback by default)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    # Windows windowed builds have no console streams; Uvicorn checks isatty().
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

    import uvicorn
    from app.server.main import app

    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="info"))
    thread = threading.Thread(target=server.run, name="shscode-server", daemon=True)
    thread.start()
    if not _wait_for_server(server, thread):
        raise SystemExit(f"SHS Code server did not start on {args.host}:{args.port}")
    # A terminal interrupt can reach both the one-file bootloader and its child.
    def stop(signum, frame):
        server.should_exit = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    if not args.no_browser:
        webbrowser.open(f"http://{args.host}:{args.port}/gui")
    thread.join()


if __name__ == "__main__":
    main()
