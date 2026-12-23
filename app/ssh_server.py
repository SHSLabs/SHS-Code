"""SHS Code SSH Server.

Provides an SSH server for remote gateway control using a restricted shell.
SSH clients authenticate via public keys from ``~/.shscode/ssh/authorized_keys``
and can run a limited set of SHS Code management commands.

Configuration (config.toml or env vars):

    [ssh]
    enabled = true
    port = 2222
    host_key_path = "~/.shscode/ssh/host_key"
    authorized_keys_path = "~/.shscode/ssh/authorized_keys"

Environment Variables:
    SHSCODE_SSH_ENABLED    — Enable SSH server (default: ``false``)
    SHSCODE_SSH_PORT       — SSH port (default: ``2222``)
    SHSCODE_SSH_HOST_KEY   — Path to host key file
    SHSCODE_SSH_AUTH_KEYS  — Path to authorized_keys file

Requirements:
    pip install asyncssh

Stub Mode:
    If ``asyncssh`` is not installed, the server logs a warning and does not start.
    All methods are safe to call — they log and return without error.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any, Optional

from app.logger import logger
from app import env

# ─── Optional Import ──────────────────────────────────────────────────────────

_HAS_ASYNCSSH: bool = False
try:
    import asyncssh as _asyncssh_mod
    _HAS_ASYNCSSH = True
except ImportError:
    _asyncssh_mod = None  # type: ignore[assignment]

# ─── Configuration ──────────────────────────────────────────────────────────

_SHSCODE_HOME = env.home_dir()
_SSH_DIR = _SHSCODE_HOME / "ssh"

_ENABLED: bool = env.getenv("SSH_ENABLED", "false").lower() in ("1", "true", "yes")
_PORT: int = int(env.getenv("SSH_PORT", "2222"))
_HOST_KEY_PATH: str = env.getenv("SSH_HOST_KEY", str(_SSH_DIR / "host_key"))
_AUTH_KEYS_PATH: str = env.getenv("SSH_AUTH_KEYS", str(_SSH_DIR / "authorized_keys"))

# Default bind address
_HOST: str = env.getenv("SSH_HOST", "0.0.0.0")

# ─── SSH Server State ──────────────────────────────────────────────────────

_server: Optional[Any] = None  # asyncssh SSHServer instance
_running: bool = False
_start_time: float = 0.0
_connections: set = set()


# ─── AsyncSSH Server Callback ───────────────────────────────────────────────

if _HAS_ASYNCSSH:
    import asyncssh  # type: ignore[no-redef]

    class _SHSCodeSSHServer(asyncssh.SSHServer):  # type: ignore[misc]
        """AsyncSSH server callback for SHS Code restricted shell.

        Handles:
        - Public key authentication from authorized_keys file
        - Creating restricted shell sessions
        - Connection tracking
        """

        def __init__(self) -> None:
            self._conn: Optional[asyncssh.SSHServerConnection] = None  # type: ignore[assignment]

        def connection_made(self, conn: Any) -> None:
            """Called when a new SSH connection is established."""
            self._conn = conn
            peer = conn.get_extra_info("peername", ("?", "?"))
            logger.info(f"[SSH] Connection from {peer[0]}:{peer[1]}")
            _connections.add(conn)

        def connection_lost(self, exc: Optional[Exception]) -> None:
            """Called when an SSH connection is closed."""
            if self._conn:
                _connections.discard(self._conn)
            reason = str(exc) if exc else "clean close"
            logger.info(f"[SSH] Connection closed: {reason}")

        def begin_auth(self, username: str) -> bool:
            """Return True to initiate authentication, False to skip (no auth).

            We always authenticate using public keys from authorized_keys.
            """
            return True

    async def _restricted_session(process: asyncssh.SSHServerProcess) -> None:
        """AsyncSSH's stream API supplies line input for interactive sessions."""
        if process.command is not None or process.subsystem is not None:
            process.exit(1)
            return
        from app.ssh.shell import RestrictedShell
        shell = RestrictedShell()
        process.stdout.write(shell.motd + "\n")
        while True:
            process.stdout.write(shell.prompt)
            try:
                text = await process.stdin.readline()
            except (asyncssh.BreakReceived, asyncssh.TerminalSizeChanged):
                continue
            if not text:
                break
            line = text.rstrip("\r\n")
            result = await shell.execute(line)
            if line.strip().lower() in ("exit", "quit"):
                process.stdout.write("Goodbye.\n")
                break
            output = result.to_output()
            if output:
                process.stdout.write(output + "\n")
        process.exit(0)


# ─── Public API ─────────────────────────────────────────────────────────────

class SSHServer:
    """SHS Code SSH server controller.

    Manages the lifecycle of the asyncssh SSH server for remote gateway control.
    Uses public key authentication and a restricted shell with whitelisted commands.

    Usage::

        ssh = SSHServer()
        await ssh.start()   # Blocks — runs the SSH server

        # In a separate task:
        await ssh.stop()    # Graceful shutdown
    """

    def __init__(
        self,
        port: int = _PORT,
        host: str = _HOST,
        host_key_path: str = _HOST_KEY_PATH,
        authorized_keys_path: str = _AUTH_KEYS_PATH,
        enabled: bool = _ENABLED,
    ) -> None:
        self.port = port
        self.host = host
        self.host_key_path = Path(host_key_path)
        self.authorized_keys_path = Path(authorized_keys_path)
        self.enabled = enabled

        self._server: Optional[Any] = None
        self._running: bool = False
        self._start_time: float = 0.0

    @property
    def running(self) -> bool:
        """Whether the SSH server is currently running."""
        return self._running

    async def start(self) -> None:
        """Start the SSH server.

        Creates the SSH directory and host keys if they don't exist,
        then starts listening for incoming SSH connections.

        If asyncssh is not installed, logs a warning and returns immediately
        (stub mode).
        """
        global _server, _running, _start_time

        if not self.enabled:
            logger.info("[SSH] SSH server disabled by configuration")
            return

        if not _HAS_ASYNCSSH:
            logger.warning(
                "[SSH] Stub mode — asyncssh not installed. "
                "Install with: pip install asyncssh"
            )
            return

        # Ensure SSH directory and keys exist
        self._ensure_keys()

        try:
            self._server = await _asyncssh_mod.create_server(
                _SHSCodeSSHServer,
                self.host,
                self.port,
                server_host_keys=[str(self.host_key_path)],
                authorized_client_keys=str(self.authorized_keys_path),
                process_factory=_restricted_session,
                config=None,
            )
            self._running = True
            _server = self._server
            _running = True
            _start_time = time.time()
            self._start_time = time.time()

            logger.info(
                f"[SSH] Server started on {self.host}:{self.port} "
                f"(key: {self.host_key_path})"
            )

        except OSError as exc:
            logger.error(f"[SSH] Failed to start: {exc}")
            self._running = False

        except Exception as exc:
            logger.error(f"[SSH] Unexpected error: {exc}")
            self._running = False

    async def stop(self) -> None:
        """Stop the SSH server gracefully.

        Closes all active connections and stops listening.
        """
        global _server, _running, _connections

        self._running = False
        _running = False

        if self._server:
            self._server.close()
            await self._server.wait_closed()

            # Wait for connections to close
            if _connections:
                logger.info(f"[SSH] Waiting for {len(_connections)} connection(s) to close")
                for conn in list(_connections):
                    try:
                        conn.close()
                    except Exception:
                        pass
                await asyncio.sleep(1.0)

            self._server = None
            _server = None

        logger.info("[SSH] Server stopped")

    def _ensure_keys(self) -> None:
        """Create the SSH directory and generate host keys if missing."""
        self.host_key_path.parent.mkdir(parents=True, exist_ok=True)

        if self.host_key_path.exists():
            return

        logger.info(f"[SSH] Generating host key: {self.host_key_path}")

        try:
            key = _asyncssh_mod.generate_private_key("ssh-rsa", key_size=2048)
            with os.fdopen(os.open(self.host_key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as f:
                f.write(key.export_private_key())
            logger.info("[SSH] Host key generated successfully")
        except Exception as exc:
            logger.error(f"[SSH] Failed to generate host key: {exc}")
            raise

        # Also create an empty authorized_keys file if it doesn't exist
        if not self.authorized_keys_path.exists():
            self.authorized_keys_path.parent.mkdir(parents=True, exist_ok=True)
            self.authorized_keys_path.write_text(
                "# SHS Code SSH authorized_keys\n"
                "# Add public keys below (one per line):\n"
                "# ssh-rsa AAAA... user@host\n",
                encoding="utf-8",
            )
            logger.info(
                f"[SSH] Created empty authorized_keys at {self.authorized_keys_path}"
            )

    async def status(self) -> dict[str, Any]:
        """Return the current status of the SSH server.

        Returns:
            Dictionary with server status information.
        """
        uptime = time.time() - self._start_time if self._start_time else 0

        return {
            "enabled": self.enabled,
            "running": self._running,
            "host": self.host,
            "port": self.port,
            "host_key_path": str(self.host_key_path),
            "authorized_keys_path": str(self.authorized_keys_path),
            "active_connections": len(_connections),
            "uptime_s": uptime,
            "stub_mode": not _HAS_ASYNCSSH,
        }
