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


def _embedded_window(url: str, server, thread: threading.Thread) -> bool:
    if sys.platform == "linux" and not any(os.getenv(k) for k in ("DISPLAY", "WAYLAND_DISPLAY")):
        print("No desktop display available. Opening browser.", file=sys.stderr)
        return False
    try:
        from PySide6.QtCore import QTimer, QUrl
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        print(f"Embedded window unavailable ({exc}); install the embedded extra. Opening browser.",
              file=sys.stderr)
        return False

    origin = QUrl(url)

    class LocalPage(QWebEnginePage):
        def acceptNavigationRequest(self, target, kind, is_main_frame):
            return (target.scheme(), target.host(), target.port()) == (
                origin.scheme(), origin.host(), origin.port())

    application = QApplication([sys.argv[0]])
    application.setApplicationName("SHS Code")
    view = QWebEngineView()
    view.setPage(LocalPage(view))
    view.setWindowTitle("SHS Code")
    view.resize(1200, 800)
    view.load(origin)
    view.show()

    # Yield to Python signal handlers while Qt owns the main thread.
    timer = QTimer(view)
    timer.timeout.connect(lambda: view.close() if server.should_exit or not thread.is_alive() else None)
    timer.start(200)
    application.exec()
    return True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="SHS Code local desktop GUI")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (loopback by default)")
    parser.add_argument("--port", type=int, default=8765)
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--no-browser", action="store_true")
    display.add_argument("--embedded", action="store_true",
                         help="Open a local Qt WebEngine window (requires the embedded extra)")
    args = parser.parse_args(argv)
    if args.embedded and args.host != "127.0.0.1":
        parser.error("--embedded requires --host 127.0.0.1")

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
    try:
        if not args.no_browser:
            port = args.port or server.servers[0].sockets[0].getsockname()[1]
            url = f"http://{args.host}:{port}/gui"
            if args.embedded and _embedded_window(url, server, thread):
                return
            webbrowser.open(url)
        thread.join()
    finally:
        server.should_exit = True
        thread.join()


if __name__ == "__main__":
    main()
