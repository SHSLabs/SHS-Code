"""Tests for new messaging channel adapters (WhatsApp, IRC, WebChat, Matrix)."""

import asyncio
import pytest

# ── Ensure stub mode (no tokens set) ────────────────────────────────────────
@pytest.fixture(autouse=True)
def _clear_messaging_env(monkeypatch):
    """Clear messaging env vars so adapters enter stub mode."""
    for var in (
        "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_BUSINESS_PHONE_ID",
        "IRC_SERVER", "IRC_NICK", "MATRIX_HOMESERVER", "MATRIX_ACCESS_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)


# ── Adapter instantiation ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_whatsapp_adapter_instantiates():
    from app.messaging.whatsapp import WhatsAppAdapter
    adapter = WhatsAppAdapter()
    assert adapter.platform_name == "whatsapp"
    assert not adapter.is_configured()


@pytest.mark.asyncio
async def test_irc_adapter_instantiates():
    from app.messaging.irc import IRCAdapter
    adapter = IRCAdapter()
    assert adapter.platform_name == "irc"
    assert not adapter.is_configured()


@pytest.mark.asyncio
async def test_webchat_adapter_instantiates():
    from app.messaging.webchat import WebChatAdapter
    adapter = WebChatAdapter()
    assert adapter.platform_name == "webchat"
    assert adapter.is_configured()  # WebChat is always configured (internal)


@pytest.mark.asyncio
async def test_matrix_adapter_instantiates():
    from app.messaging.matrix import MatrixAdapter
    adapter = MatrixAdapter()
    assert adapter.platform_name == "matrix"
    assert not adapter.is_configured()


# ── Stub mode (not configured) ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_whatsapp_stub_connect_and_send():
    from app.messaging.whatsapp import WhatsAppAdapter
    adapter = WhatsAppAdapter()
    await adapter.connect()  # Should not raise
    await adapter.start(lambda msg: None)  # Should not raise
    await adapter.send("12345", "hello")  # Should log and return
    await adapter.disconnect()


@pytest.mark.asyncio
async def test_irc_stub_connect_and_send():
    from app.messaging.irc import IRCAdapter
    adapter = IRCAdapter()
    await adapter.connect()
    await adapter.start(lambda msg: None)
    await adapter.send("#test", "hello")
    await adapter.disconnect()


@pytest.mark.asyncio
async def test_matrix_stub_connect_and_send():
    from app.messaging.matrix import MatrixAdapter
    adapter = MatrixAdapter()
    await adapter.connect()
    await adapter.start(lambda msg: None)
    await adapter.send("!room:matrix.org", "hello")
    await adapter.disconnect()


# ── WhatsApp webhook verification ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_whatsapp_webhook_verify_success():
    from app.messaging.whatsapp import WhatsAppAdapter
    adapter = WhatsAppAdapter()
    result = await adapter.verify_webhook("subscribe", "shscode_verify", "challenge123")
    assert result == "challenge123"


@pytest.mark.asyncio
async def test_whatsapp_webhook_verify_wrong_mode():
    from app.messaging.whatsapp import WhatsAppAdapter
    adapter = WhatsAppAdapter()
    result = await adapter.verify_webhook("wrong_mode", "shscode_verify", "challenge123")
    assert result is None


@pytest.mark.asyncio
async def test_whatsapp_webhook_verify_wrong_token():
    from app.messaging.whatsapp import WhatsAppAdapter
    adapter = WhatsAppAdapter()
    result = await adapter.verify_webhook("subscribe", "wrong_token", "challenge123")
    assert result is None


@pytest.mark.asyncio
async def test_whatsapp_webhook_parse_event():
    from app.messaging.whatsapp import WhatsAppAdapter
    adapter = WhatsAppAdapter()
    payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "from": "123456",
                        "id": "msg_001",
                        "text": {"body": "Hello SHS Code"},
                    }],
                    "contacts": [{"wa_id": "123456"}],
                }
            }]
        }]
    }
    messages = await adapter.handle_webhook_event(payload)
    assert len(messages) == 1
    assert messages[0].platform == "whatsapp"
    assert messages[0].text == "Hello SHS Code"
    assert messages[0].user_id == "123456"


# ── IRC message parsing ────────────────────────────────────────────────────

def test_irc_split_message_short():
    from app.messaging.irc import IRCAdapter
    result = IRCAdapter._split_irc_message("short message")
    assert result == ["short message"]


def test_irc_split_message_long():
    from app.messaging.irc import IRCAdapter
    long_msg = "x" * 500
    result = IRCAdapter._split_irc_message(long_msg, max_len=200)
    assert len(result) == 3
    assert all(len(chunk) <= 200 for chunk in result)


# ── WebChat register/unregister ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_webchat_register_unregister():
    from app.messaging.webchat import WebChatAdapter
    adapter = WebChatAdapter()
    queue = await adapter.register_connection("client-1")
    assert isinstance(queue, asyncio.Queue)
    assert len(adapter._connections) == 1

    await adapter.unregister_connection("client-1")
    assert len(adapter._connections) == 0

    await adapter.disconnect()


@pytest.mark.asyncio
async def test_webchat_receive_from_client():
    from app.messaging.webchat import WebChatAdapter
    adapter = WebChatAdapter()
    received = []

    async def handler(msg):
        received.append(msg)

    await adapter.start(handler)
    await adapter.register_connection("client-1")
    await adapter.receive_from_client("client-1", "hello agent")

    assert len(received) == 1
    assert received[0].platform == "webchat"
    assert received[0].text == "hello agent"


# ── Matrix next_batch tracking ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_matrix_next_batch_initial():
    from app.messaging.matrix import MatrixAdapter
    adapter = MatrixAdapter()
    assert adapter._next_batch == ""


@pytest.mark.asyncio
async def test_matrix_next_batch_updated():
    from app.messaging.matrix import MatrixAdapter
    adapter = MatrixAdapter()
    # Simulate update that happens during connect/start
    adapter._next_batch = "s12345_6789"
    assert adapter._next_batch == "s12345_6789"


async def test_gateway_long_webchat_reply(monkeypatch):
    from app.messaging.gateway import MessagingGateway
    from unittest.mock import AsyncMock
    gateway = MessagingGateway(use_router=False)
    client = next(a for a in gateway._adapters if a.platform_name == 'webchat')
    await client.start(gateway._default_handler)
    queue = await client.register_connection('user')
    text = 'এ' * 9030 + ' last line'
    agent = AsyncMock()
    agent.run.return_value = text
    monkeypatch.setattr(gateway, '_get_or_create_agent', lambda key: agent)
    await client.receive_from_client('user', 'hello')
    await client.broadcast(text)
    assert queue.get_nowait() == {'type': 'message', 'text': text}
    assert queue.get_nowait() == {'type': 'broadcast', 'text': text}
    assert queue.empty()


@pytest.mark.parametrize('routed', [False, True])
async def test_gateway_setup_failure_and_retry(monkeypatch, routed):
    from unittest.mock import AsyncMock, Mock
    from app.messaging.gateway import MessagingGateway

    gateway = MessagingGateway(use_router=routed)
    client = next(a for a in gateway._adapters if a.platform_name == 'webchat')
    await client.start(gateway._default_handler)
    queue = await client.register_connection('user')
    agent = AsyncMock()
    agent.run.return_value = 'recovered'
    build = Mock(side_effect=[ValueError('private config details'), agent])
    if routed:
        monkeypatch.setattr(gateway._router, 'get_agent', build)
    else:
        monkeypatch.setattr(gateway, '_get_or_create_agent', build)
    await client.receive_from_client('user', 'hi')
    error = queue.get_nowait()['text']
    assert 'Error' in error and 'configuration' in error and 'private' not in error
    await client.receive_from_client('user', 'retry')
    assert queue.get_nowait()['text'] == 'recovered'
    agent.run.assert_awaited_once_with('retry')
    assert queue.empty()


@pytest.mark.parametrize('platform,limit', [
    ('telegram', 4096), ('whatsapp', 4096), ('teams', 4000),
    ('google_chat', 4096), ('signal', 2000), ('matrix', 4000),
])
async def test_channel_long_reply(platform, limit, monkeypatch):
    from unittest.mock import AsyncMock
    import aiohttp
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from app.messaging.gateway import MessagingGateway

    adapter = next(a for a in MessagingGateway(False)._adapters if a.platform_name == platform)
    monkeypatch.setattr(adapter, 'is_configured', lambda: True)
    if hasattr(adapter, '_get_access_token'):
        monkeypatch.setattr(adapter, '_get_access_token', AsyncMock(return_value='local'))
    sent = []
    status = 201 if platform == 'signal' else 200

    async def post(request):
        json = await request.json()
        part = json.get('text') or json.get('message') or json.get('body')
        sent.append(part['body'] if isinstance(part, dict) else part)
        return web.json_response({}, status=status)

    app = web.Application()
    app.router.add_post('/', post)
    async with TestServer(app) as server:
        real_post = aiohttp.ClientSession.post
        def local_post(session, url, *, json, **kwargs):
            return real_post(session, server.make_url('/'), json=json)
        monkeypatch.setattr(aiohttp.ClientSession, 'post', local_post)
        text = ('বাংলা 😃' * 1400) + ' end'
        await adapter.send('channel', text)
        assert ''.join(sent) == text
        assert all(0 < len(part) <= limit for part in sent)
        sent.clear()
        status = 503
        result = await adapter.send('channel', text)
        assert len(sent) == 1
        if platform in ('teams', 'google_chat'):
            assert result == {'sent': False, 'status': 503}


@pytest.mark.parametrize('platform', ['irc', 'twitch'])
async def test_chat_line_bytes(platform, monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from app.messaging.gateway import MessagingGateway
    adapter = next(a for a in MessagingGateway(False)._adapters if a.platform_name == platform)
    monkeypatch.setattr(adapter, 'is_configured', lambda: True)
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())
    adapter._writer = Mock()
    text = 'বাংলা 😃' * 140 + '\nend'
    await adapter.send('#channel', text)
    lines = [call.args[0] for call in adapter._writer.write.call_args_list]
    assert lines and all(len(line) <= 512 and b'\n' not in line[:-2] for line in lines)
    assert ''.join(line.decode()[len('PRIVMSG #channel :'):-2] for line in lines) == text.replace('\n', '')


async def test_email_long_reply(monkeypatch):
    from app.messaging.email import EmailAdapter
    email = EmailAdapter()
    email.token = 'bot@example.org'
    sent = []
    monkeypatch.setattr(email, '_smtp_send', sent.append)
    text = 'x' * 10000 + ' বাংলা'
    assert (await email.send('recipient@example.org', text))['sent']
    assert len(sent) == 1 and sent[0].get_payload(decode=True).decode() == text


async def test_discord_live_loopback(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from app.messaging import discord

    monkeypatch.setenv('DISCORD_BOT_TOKEN', 'local')
    adapter = discord.DiscordAdapter()
    received, ops = [], []

    async def gateway(request):
        return web.json_response({'url': str(server.make_url('/ws').with_scheme('ws'))})

    async def socket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({'op': 10, 'd': {'heartbeat_interval': 5000}})
        ops.append((await ws.receive_json())['op'])
        await ws.send_json({'op': 0, 't': 'MESSAGE_CREATE', 's': 1, 'd': {
            'content': 'hello', 'author': {'id': 'one'}, 'channel_id': 'room'}})
        async for _ in ws:
            pass
        return ws

    async def handle(msg):
        received.append((msg.user_id, msg.channel_id, msg.text))
        await adapter.disconnect()

    app = web.Application()
    app.router.add_get('/gateway/bot', gateway)
    app.router.add_get('/ws', socket)
    async with TestServer(app) as server:
        monkeypatch.setattr(discord, '_API', str(server.make_url('')).rstrip('/'))
        await asyncio.wait_for(adapter.start(handle), timeout=4)
    assert ops == [2]
    assert received == [('one', 'room', 'hello')]


async def test_irc_register_and_receive(monkeypatch):
    from app.messaging.irc import IRCAdapter

    sent, received = [], []

    async def ircd(reader, writer):
        try:
            await reader.readline()
            await reader.readline()
            writer.write(b'PING :test\r\n:server 001 bot :welcome\r\n')
            for _ in range(2):
                sent.append(await asyncio.wait_for(reader.readline(), 1))
            writer.write(b':alice!a@server PRIVMSG #room :hello\r\n'
                         b':bob!b@server PRIVMSG bot :private\r\n')
        except asyncio.TimeoutError:
            pass
        finally:
            writer.close()

    async def handle(msg):
        received.append((msg.user_id, msg.channel_id, msg.text))

    async with await asyncio.start_server(ircd, '127.0.0.1', 0) as server:
        monkeypatch.setenv('IRC_SERVER', '127.0.0.1')
        monkeypatch.setenv('IRC_PORT', str(server.sockets[0].getsockname()[1]))
        monkeypatch.setenv('IRC_NICK', 'bot')
        monkeypatch.setenv('IRC_CHANNELS', '#room')
        adapter = IRCAdapter()
        await adapter.connect()
        try:
            await asyncio.wait_for(adapter.start(handle), 3)
        finally:
            await adapter.disconnect()
    assert sent == [b'PONG :test\r\n', b'JOIN #room\r\n']
    assert received == [('alice', '#room', 'hello'), ('bob', 'bob', 'private')]


@pytest.mark.parametrize('platform', ['slack', 'discord'])
async def test_partial_delivery_failure(platform, monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from app.messaging import slack, discord

    sent = []

    async def post(request):
        sent.append(await request.json())
        if len(sent) == 2:
            return web.json_response({'ok': False}, status=200 if platform == 'slack' else 503)
        return web.json_response({'ok': True})

    app = web.Application()
    app.router.add_post('/{path:.*}', post)
    async with TestServer(app) as server:
        base = str(server.make_url('')).rstrip('/')
        monkeypatch.setattr(discord, '_API', base)
        monkeypatch.setattr(slack.SlackAdapter, '_WS_BASE', base)
        adapter = slack.SlackAdapter() if platform == 'slack' else discord.DiscordAdapter()
        adapter.token = 'local'
        result = await adapter.send('chat', 'x' * 9000)
    assert not result['sent']
    assert len(sent) == 2
