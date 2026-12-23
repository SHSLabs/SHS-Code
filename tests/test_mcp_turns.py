import sys
from pathlib import Path

import pytest

from app.mcp.client import MCPClient


SERVER = str(Path(__file__).parent / 'fixtures/mcp_test_server.py')


def test_host_call_body():
    from fastapi.testclient import TestClient
    from app.mcp.server import build_mcp_server
    with TestClient(build_mcp_server()) as host:
        response = host.post('/tools/call', json={'name': 'terminate', 'arguments': {'reason': 'ok'}})
        assert response.status_code == 200 and not response.json()['isError']
        assert host.post('/tools/call', json={'name': 'missing'}).status_code == 404


async def test_stdio_errors_and_blocks():
    client = MCPClient('local', command=sys.executable, args=[SERVER])
    try:
        tools = await client.connect()
        assert 'exploded' in (await tools.get('fail').execute()).error
        assert (await tools.get('echo').execute(split=True)).output == 'one\ntwo'
    finally:
        await client.disconnect()
    assert (await client.call_tool('echo', {})).error


async def test_stdio_eof():
    script = '''import sys, json
req = json.loads(sys.stdin.readline())
print(json.dumps({'id': req['id'], 'result': {}}), flush=True)
sys.stdin.readline()
sys.stdin.readline()
'''
    client = MCPClient('exited', command=sys.executable, args=['-c', script])
    with pytest.raises((ConnectionError, RuntimeError)):
        await client.connect()
    assert not client._connected


async def test_failed_http_discovery():
    from aiohttp import web, ClientResponseError
    from aiohttp.test_utils import TestServer
    host = web.Application()
    async def unavailable(request):
        return web.json_response({'detail': 'unavailable'}, status=503)
    host.router.add_get('/tools/list', unavailable)
    async with TestServer(host) as server:
        client = MCPClient('host', transport='sse', url=str(server.make_url('/')).rstrip('/'))
        with pytest.raises(ClientResponseError):
            await client.connect()
        assert not client._connected


async def test_scoped_http_key(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    calls = []

    async def handler(request):
        calls.append((request.path, request.headers.get('X-API-Key')))
        if request.method == 'GET':
            return web.json_response({'tools': [{'name': 'echo'}]})
        return web.json_response({'content': [{'text': 'ok'}]})

    app = web.Application()
    app.router.add_route('*', '/{base}/tools/{action}', handler)
    monkeypatch.setenv('SHSCODE_MCP_API_KEY', 'test-only')
    async with TestServer(app) as server:
        monkeypatch.setenv('SHSCODE_MCP_URL', str(server.make_url('/trusted/')))
        for base in ('trusted', 'other'):
            client = MCPClient('host', transport='sse', url=str(server.make_url('/' + base)))
            try:
                tools = await client.connect()
                assert (await tools.get('echo').execute()).output == 'ok'
                if base == 'trusted':
                    assert client._http_options()['allow_redirects'] is False
            finally:
                await client.disconnect()
    assert calls == [('/trusted/tools/list', 'test-only'), ('/trusted/tools/call', 'test-only'),
                     ('/other/tools/list', None), ('/other/tools/call', None)]
    monkeypatch.setenv('SHSCODE_MCP_URL', 'http://example.org')
    with pytest.raises(ValueError, match='HTTPS'):
        MCPClient('remote', 'sse', url='http://example.org')._http_options()


async def test_mcp_two_agent_turns(tmp_workspace, monkeypatch):
    from app.config import Config, MCPServerDef
    from app.agent.shscode import SHSCode
    from app.schema import AgentState, Message
    server = MCPServerDef(name='local', transport='stdio', command=sys.executable, args=[SERVER])
    monkeypatch.setattr(Config, 'mcp_servers', property(lambda _: [server]))
    agent = SHSCode()
    async def answer(messages, **kwargs):
        result = await agent.tools.get('echo').execute(text='current turn')
        return Message.assistant(result.output or result.error)
    monkeypatch.setattr(agent.llm, 'ask_tool', answer)
    for _ in range(2):
        agent.state = AgentState.IDLE
        assert await agent.run('Hi') == 'echo: current turn'
