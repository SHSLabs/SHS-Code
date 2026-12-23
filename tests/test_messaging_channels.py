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
    transactions = []
    async def matrix_put(request):
        assert request.match_info['room'] == '!room:local'
        transactions.append(request.match_info['txn'])
        return await post(request)
    app.router.add_put('/_matrix/client/v3/rooms/{room}/send/m.room.message/{txn}', matrix_put)
    async with TestServer(app) as server:
        channel = 'channel'
        if platform == 'matrix':
            channel = '!room:local'
            adapter._homeserver = str(server.make_url('/')).rstrip('/')
        real_post = aiohttp.ClientSession.post
        def local_post(session, url, *, json, **kwargs):
            return real_post(session, server.make_url('/'), json=json)
        monkeypatch.setattr(aiohttp.ClientSession, 'post', local_post)
        text = ('বাংলা 😃' * 1400) + ' end'
        await adapter.send(channel, text)
        assert ''.join(sent) == text
        assert all(0 < len(part) <= limit for part in sent)
        if platform == 'matrix':
            assert len(set(transactions)) == len(sent)
        sent.clear()
        status = 503
        result = await adapter.send(channel, text)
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


async def test_signal_receive_and_reply(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from app.messaging.signal import SignalAdapter

    endpoints, sent = [], []
    async def receive(request):
        endpoints.append(request.path)
        await adapter.disconnect()  # one poll
        return web.json_response([
            {'envelope': {'sourceNumber': '+123', 'dataMessage': {'message': 'hello'}}},
            {'envelope': {'source': '+456', 'dataMessage': {'message': 'team', 'groupInfo': {'groupId': 'abc'}}}},
        ])

    async def reply(request):
        sent.append(await request.json())
        return web.json_response({}, status=201)

    async def handle(msg):
        await adapter.send(msg.channel_id, msg.text + '!')

    app = web.Application()
    app.router.add_get('/{path:.*}', receive)
    app.router.add_post('/v2/send', reply)
    async with TestServer(app) as server:
        monkeypatch.setenv('SIGNAL_CLI_REST_URL', str(server.make_url('/')))
        monkeypatch.setenv('SIGNAL_CLI_NUMBER', '+789')
        adapter = SignalAdapter()
        adapter._POLL_INTERVAL = 0
        await asyncio.wait_for(adapter.start(handle), 3)
    assert endpoints == ['/v1/receive/+789']
    assert sent == [{'number': '+789', 'recipients': ['+123'], 'message': 'hello!'},
                    {'number': '+789', 'recipients': ['group.YWJj'], 'message': 'team!'}]


async def test_teams_interleaved_regions(monkeypatch):
    from app.messaging.gateway import MessagingGateway
    from unittest.mock import AsyncMock

    gateway = MessagingGateway(False)
    teams = next(a for a in gateway._adapters if a.platform_name == 'teams')
    teams.token = 'local'
    post = AsyncMock(return_value={'sent': True})
    monkeypatch.setattr(teams, '_get_access_token', AsyncMock(return_value='local'))
    monkeypatch.setattr(teams, '_post_chunks', post)
    agent = AsyncMock()
    agent.run.return_value = 'hello'
    monkeypatch.setattr(gateway, '_get_or_create_agent', lambda key: agent)
    messages = []
    for region in ('amer', 'emea'):
        messages.extend(await teams.handle_webhook_event({
            'type': 'message', 'text': 'hi', 'conversation': {'id': region},
            'from': {'id': 'a'}, 'serviceUrl': f'https://smba.trafficmanager.net/{region}/',
        }))
    for message in messages:
        await gateway._default_handler(message)
    assert [c.args[0] for c in post.await_args_list] == [
        f'https://smba.trafficmanager.net/{r}/v3/conversations/{r}/activities'
        for r in ('amer', 'emea')]


async def test_whatsapp_text_batch(monkeypatch):
    from app.messaging.whatsapp import WhatsAppAdapter
    monkeypatch.setenv('WHATSAPP_ACCESS_TOKEN', 'local')
    adapter = WhatsAppAdapter()
    messages = await adapter.handle_webhook_event({'entry': [{'changes': [{'value': {
        'messages': [{'from': 'user', 'type': 'image'}, {'from': 'user', 'text': {'body': ' '}},
                     {'from': 'user', 'text': {'body': 'hello'}}]}}]}]})
    assert [m.text for m in messages] == ['hello']
    assert not adapter.is_configured()  # no phone id to send from


async def test_inbox_plain_text_and_seen_flags(monkeypatch):
    import imaplib
    from email.message import EmailMessage
    from unittest.mock import Mock
    from app.messaging.email import EmailAdapter

    text = 'x' * 10005 + ' if a < b and b > c বাংলা'
    message = EmailMessage()
    message['From'] = 'writer@example.org'
    message.set_content(text)
    message.add_alternative('<p>ignored</p>', subtype='html')
    inbox = Mock()
    inbox.search.return_value = ('OK', [b'1 2'])
    inbox.fetch.side_effect = [('NO', []), ('OK', [(b'2', message.as_bytes())])]
    monkeypatch.setattr(imaplib, 'IMAP4_SSL', lambda *args: inbox)
    received = []

    async def handle(msg):
        received.append(msg.text.rstrip())

    count = await asyncio.to_thread(EmailAdapter()._poll_inbox, handle, asyncio.get_running_loop())
    await asyncio.sleep(0)
    assert count == 1 and received == [text]
    assert inbox.store.call_args.args[0] == b'2'


async def test_matrix_poll_filters_own_events(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from app.messaging.matrix import MatrixAdapter
    received = []

    async def whoami(request):
        return web.json_response({'user_id': '@bot:local'})

    async def sync(request):
        if request.query.get('timeout') == '0':
            return web.json_response({'next_batch': 'initial'})
        await adapter.disconnect()
        events = [{'type': 'm.room.message', 'sender': '@' + sender + ':local', 'content': {'body': text}}
                  for sender, text in [('bot', 'my answer'), ('alice', 'hello'), ('alice', '')]]
        return web.json_response({'next_batch': 'next', 'rooms': {'join': {
            '!room:local': {'timeline': {'events': events}}}}})

    async def handle(message):
        received.append(message.text)

    app = web.Application()
    app.router.add_get('/_matrix/client/v3/account/whoami', whoami)
    app.router.add_get('/_matrix/client/v3/sync', sync)
    async with TestServer(app) as server:
        monkeypatch.setenv('MATRIX_ACCESS_TOKEN', 'local')
        monkeypatch.delenv('MATRIX_USER_ID', raising=False)
        monkeypatch.setenv('MATRIX_HOMESERVER', str(server.make_url('/')))
        adapter = MatrixAdapter()
        await adapter.connect()
        await asyncio.wait_for(adapter.start(handle), timeout=3)
    assert received == ['hello'] and adapter._next_batch == 'next'


def test_whatsapp_setup_and_webhook_path(monkeypatch):
    from app.messaging.whatsapp import WhatsAppAdapter
    from app.server.main import app
    from pathlib import Path
    monkeypatch.setenv('WHATSAPP_ACCESS_TOKEN', 'local')
    assert not WhatsAppAdapter().is_configured()
    monkeypatch.setenv('WHATSAPP_BUSINESS_PHONE_ID', '123')
    assert WhatsAppAdapter().is_configured()
    docs = Path(__file__).resolve().parents[1] / 'docs'
    path = next(p for p, route in app.openapi()['paths'].items() if p.endswith('/webhooks/whatsapp') and 'post' in route)
    for doc in [docs / 'features/whatsapp.md', docs / 'FEATURES.md']:
        assert 'POST ' + path in doc.read_text()


async def test_whatsapp_webhook_to_graph(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from urllib.parse import urlsplit
    from unittest.mock import AsyncMock
    from app.messaging.gateway import MessagingGateway

    sent = []

    async def graph(request):
        sent.append((request.path, await request.json()))
        return web.json_response({'messages': [{'id': 'abc'}]})

    app = web.Application()
    app.router.add_post('/{path:.*}', graph)
    monkeypatch.setenv('WHATSAPP_ACCESS_TOKEN', 'local')
    monkeypatch.setenv('WHATSAPP_BUSINESS_PHONE_ID', '123')
    gateway = MessagingGateway(use_router=False)
    adapter = next(a for a in gateway._adapters if a.platform_name == 'whatsapp')
    agent = AsyncMock()
    agent.run.return_value = 'hello back'
    monkeypatch.setattr(gateway, '_get_or_create_agent', lambda key: agent)
    async with TestServer(app) as server:
        api = urlsplit(adapter._API_BASE)
        assert api.hostname == 'graph.facebook.com'
        adapter._API_BASE = str(server.make_url(api.path))
        messages = await adapter.handle_webhook_event({'entry': [{'changes': [{'value': {
            'messages': [{'from': '456', 'text': {'body': 'hello'}}]}}]}]})
        await gateway._default_handler(messages[0])
    assert sent == [('/v24.0/123/messages', {'messaging_product': 'whatsapp', 'to': '456',
                                            'type': 'text', 'text': {'body': 'hello back'}})]


async def test_plain_email_fits_smtp_lines(monkeypatch):
    from app.messaging.email import EmailAdapter
    adapter = EmailAdapter()
    adapter.token = 'bot@example.org'
    sent = []
    monkeypatch.setattr(adapter, '_smtp_send', sent.append)
    text = 'a' * 12000
    await adapter.send('recipient@example.org', text)
    assert max(map(len, sent[0].as_bytes().splitlines())) <= 998
    assert sent[0].get_payload(decode=True).decode() == text
