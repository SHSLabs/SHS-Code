"""Tests for SSH server and restricted shell."""

import os
import pytest

# ── Ensure stub mode ────────────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _clear_ssh_env(monkeypatch):
    monkeypatch.delenv("SHSCODE_SSH_ENABLED", raising=False)
    monkeypatch.delenv("SHSCODE_SSH_PORT", raising=False)


# ── SSHServer stub mode ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_ssh_server_stub_mode(monkeypatch):
    import app.ssh_server as ssh
    monkeypatch.setattr(ssh, '_HAS_ASYNCSSH', False)
    server = ssh.SSHServer(enabled=True)
    assert not server.running
    await server.start()
    assert not server.running
    await server.stop()


@pytest.mark.asyncio
async def test_restricted_loopback(tmp_path):
    import asyncio
    asyncssh = pytest.importorskip('asyncssh')
    from app.ssh_server import SSHServer
    client = asyncssh.generate_private_key('ssh-ed25519')
    auth = tmp_path / 'authorized_keys'
    auth.write_bytes(client.export_public_key())
    host = tmp_path / 'host_key'
    server = SSHServer(enabled=True, host='127.0.0.1', port=0,
                       authorized_keys_path=str(auth), host_key_path=str(host))
    await server.start()
    try:
        assert server.running
        trusted = asyncssh.read_private_key(host).convert_to_public()
        async with asyncssh.connect('127.0.0.1', port=server._server.get_port(),
                                    client_keys=[client], known_hosts=([trusted], [], []),
                                    agent_path=None, config=None) as conn:
            result = await asyncio.wait_for(conn.run(input='help\nexit\n'), 15)
            assert result.exit_status == 0
            assert 'Available commands:' in result.stdout and 'Goodbye.' in result.stdout
    finally:
        await server.stop()
    assert not server.running


@pytest.mark.asyncio
async def test_ssh_server_status():
    from app.ssh_server import SSHServer
    server = SSHServer(enabled=False)
    status = await server.status()
    assert status["enabled"] is False
    assert status["running"] is False
    assert "stub_mode" in status


# ── RestrictedShell command validation ────────────────────────────────────

@pytest.mark.asyncio
async def test_shell_allowed_command_status():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("status")
    assert result.success
    assert "SHS Code Server" in result.stdout


@pytest.mark.asyncio
async def test_shell_allowed_command_help():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("help")
    assert result.success
    assert "Available commands" in result.stdout


@pytest.mark.asyncio
async def test_shell_allowed_command_clear():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("clear")
    assert result.success


@pytest.mark.asyncio
async def test_shell_empty_input():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("")
    assert result.exit_code == 0
    assert result.stdout == ""


# ── Dangerous command rejection ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_shell_reject_pipe():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("status | grep Running")
    assert not result.success
    assert "disallowed" in result.stderr.lower() or "rejected" in result.stderr.lower()


@pytest.mark.asyncio
async def test_shell_reject_semicolon():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("status; rm -rf /")
    assert not result.success


@pytest.mark.asyncio
async def test_shell_reject_backticks():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("echo `cat /etc/passwd`")
    assert not result.success


@pytest.mark.asyncio
async def test_shell_reject_dollar_sign():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("echo $(whoami)")
    assert not result.success


@pytest.mark.asyncio
async def test_shell_reject_and_redirect():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("status > /tmp/out")
    assert not result.success


@pytest.mark.asyncio
async def test_shell_reject_unknown_command():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    result = await shell.execute("hack_the_gibson")
    assert not result.success
    assert "Unknown command" in result.stderr


@pytest.mark.asyncio
async def test_shell_reject_bash_exploits():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    for cmd in ("bash -i", "sh -c", "python3 -c 'import os'", "exec('rm -rf /')"):
        result = await shell.execute(cmd)
        assert not result.success, f"Command should be rejected: {cmd}"


# ── Shell properties ─────────────────────────────────────────────────────

def test_shell_motd():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    assert "SHS Code" in shell.motd


def test_shell_prompt():
    from app.ssh.shell import RestrictedShell
    shell = RestrictedShell()
    assert shell.prompt == "shscode> "
