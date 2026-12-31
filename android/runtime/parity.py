"""Offline ARM64 integration checks. Run inside probe.py's temporary workspace."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

os.environ.update(SHSCODE_MOBILE_PROVIDER='mock', SHSCODE_MAX_STEPS='6', SHSCODE_API_KEY='probe-only',
                  SHSCODE_ALLOWED_ORIGINS='http://127.0.0.1:8765')


def web():
    from bridge import Bridge
    from cryptography.fernet import Fernet
    from fastapi.testclient import TestClient
    import io
    Bridge(io.StringIO()).configure(dict(provider='mock', model='web-test', steps=6,
                                       fernet=Fernet.generate_key().decode(), serverKey='mobile-test-key'))
    from app.server.main import app
    from app.mcp.server import build_mcp_server
    for server, protected in ((app, '/sessions'), (build_mcp_server(), '/tools/list')):
        with TestClient(server) as client:
            assert client.get('/healthz').is_success
            assert client.get(protected).status_code == 401
            client.headers['X-API-Key'] = 'mobile-test-key'
            assert client.get(protected).is_success
            if server is app:
                for path in ('/gui', '/chat', '/canvas'):
                    assert '<script' in client.get(path).text
                assert client.get('/gui/status').json()['gui']
                assert len(client.get('/tools').json()['tools']) >= 18
                for path in ('/logs/recent', '/config', '/tasks', '/runs', '/workspace/files', '/git/status', '/memory'):
                    assert client.get(path).is_success, path
                assert client.post('/secrets', json={'name': 'sample', 'value': 'test-marker'}).status_code == 201
                assert 'test-marker' not in client.get('/secrets').text
                assert client.get('/secrets/sample').json()['has_value']
                assert client.put('/secrets/sample', json={'value': 'second-marker'}).is_success
                assert client.get('/secrets/sample/check').json()['available']
                assert client.delete('/secrets/sample').is_success
                print('PASS Android server key and encrypted secrets list/create/get/update/check/delete')
                with client.websocket_connect('/ws/canvas/probe?api_key=mobile-test-key') as socket:
                    assert socket.receive_json()['message_type'] == 'sync'
                    socket.send_json({'message_type': 'ping'})
                    assert socket.receive_json()['message_type'] == 'pong'
                for path in ('/ws/probe', '/ws/chat/probe'):
                    with client.websocket_connect(path + '?api_key=mobile-test-key') as socket:
                        assert socket.receive_json()['type'] == 'connected'
                        socket.send_json({'type': 'ping'})
                        assert socket.receive_json()['type'] == 'pong'
                print('PASS authenticated agent, chat and canvas WebSockets')
            else:
                response = client.post('/tools/call', json={'name': 'terminate', 'arguments': {'reason': 'roundtrip'}})
                assert 'roundtrip' in response.text and not response.json()['isError']
    print('PASS ASGI host, authorization, three HTML clients, panels and MCP host')


async def launchers():
    from bridge import PROGRAMS
    for name, argv in PROGRAMS.items():
        args = {'shscode-channels': [], 'shscode-cron': ['--list'], 'shscode-webhook': ['--list'],
                'shscode-sessions': ['list']}.get(name, ['--help'])
        proc = subprocess.run([*argv, *args], text=True, stdout=subprocess.PIPE, timeout=200, check=True)
        assert proc.stdout.strip(), name
        print('PASS program', name, args, proc.stdout.strip().splitlines()[0][:110])


async def interactive():
    """Exercise input, colour and session options through the app's program PTY."""
    from bridge import Terminal
    events = asyncio.Queue()

    def emit(event, **kwargs):
        events.put_nowait((event, kwargs))

    async def receive(marker=''):
        async with asyncio.timeout(180):
            while True:
                event, data = await events.get()
                if event == 'program_closed':
                    assert not marker, f'Program exited before {marker}'
                    return
                if marker and marker in data['text']:
                    return data

    term = Terminal(emit, ['shscode', '--skin', 'ares', '--model', 'phone-probe', '--profile', 'phone', '--max-steps', '4'])
    try:
        prompt = await receive('SHS Code>')
        assert 'phone-probe' in prompt['text'] and prompt['styles'], prompt['text']
        os.write(term.fd, b'/version\r')
        from app import __version__
        version = await receive(f'SHS Code v{__version__}')
        assert '/version' in version['text']
        os.write(term.fd, b'quit\r')
        await receive()
        print('PASS coloured interactive CLI through program PTY, profile/model, /version and quit')
    finally:
        term.close()
    from app.db.session import SessionDB
    db = SessionDB()
    try:
        sid = None
        for option in ('', '--continue', '--session'):
            flags = [option] if option else []
            if option == '--session':
                flags.append(sid)
            subprocess.run(['shscode', '--no-color', '--max-steps', '4', *flags, 'Local phone diagnostic'],
                           check=True, timeout=180, capture_output=True)
            rows = await db.get_sessions()
            assert len(rows) == 1, rows
            sid = rows[0]['id']
        print('PASS CLI one-shot prompt, --no-color, --continue and --session in one conversation')
    finally:
        db.close()


async def tools():
    from app.tool.node_execute import NodeExecute
    from app.tool.python_execute import PythonExecute
    from app.tool.str_replace_editor import StrReplaceEditor
    from app.tool.code_search import CodeSearchTool
    from app.tool.project_intel import ProjectIntelTool
    from app.tool.memory_tool import MemoryTool
    from app.tool.planning import PlanningTool
    for engine, code in ((NodeExecute(), 'console.log(21 * 2)'), (PythonExecute(), 'print(21 * 2)')):
        result = await engine.execute(code)
        assert not result.error and '42' in result.output, result
    print('PASS Node and Python execution')
    editor = StrReplaceEditor()
    path = 'sample.py'
    for op, params in [('create', dict(file_text='def phone_test(): return 11\n')),
                       ('str_replace', dict(old_str='11', new_str='32')),
                       ('insert', dict(insert_line=1, new_line='# note')), ('undo_edit', {})]:
        result = await editor.execute(op, path, **params)
        assert not result.error, result
    assert Path(path).read_text() == 'def phone_test(): return 32\n'
    assert 'return 32' in (await editor.execute('view', path)).output
    for args in (['init'], ['add', path], ['-c', 'user.name=Probe', '-c', 'user.email=probe@localhost', 'commit', '-m', 'local'],
                 ['branch', 'phone'], ['log', '-1']):
        subprocess.run(['git', *args], check=True)
    assert not (await ProjectIntelTool().execute('refresh')).error
    result = await CodeSearchTool().execute(query='phone_test', mode='symbol')
    assert 'sample.py' in result.output, result
    print('PASS editor, git, intelligence and symbol search')
    memory = MemoryTool()
    for action in ('write_memory', 'append_memory', 'write_user'):
        assert not (await memory.execute(action, action)).error
    assert 'append_memory' in (await memory.execute('read_memory')).output
    assert 'write_user' in (await memory.execute('read_user')).output
    planner = PlanningTool()
    for op, params in [('create', dict(steps=['first'])), ('update', dict(title='next')),
                       ('mark_step', dict(step_index=0, step_status='completed')), ('get', {})]:
        assert not (await planner.execute(op, plan_id='probe', **params)).error
    print('PASS project memory, user memory and plan operations')


async def messaging():
    from app.messaging.gateway import MessagingGateway
    from app.mcp.client import MCPClient
    mcp = MCPClient('probe', command=sys.executable, args=['/opt/shs/tests/fixtures/mcp_test_server.py'])
    try:
        remote = await mcp.connect()
        assert (await remote.get('echo').execute(text='phone')).output == 'echo: phone'
    finally:
        await mcp.disconnect()
    print('PASS stdio MCP initialize, discover, invoke and disconnect')
    from aiohttp import web as http
    from aiohttp.test_utils import TestServer
    from app.cli import _handle_slash

    async def discover(request):
        assert request.headers['X-API-Key'] == 'test-client'
        return http.json_response({'tools': [{'name': 'reply', 'description': 'loopback echo'}]})

    async def reply(request):
        assert request.headers['X-API-Key'] == 'test-client'
        data = await request.json()
        assert data['name'] == 'reply'
        return http.json_response({'content': [{'type': 'text', 'text': data['arguments']['marker']}]})

    app = http.Application()
    app.router.add_get('/tools/list', discover)
    app.router.add_post('/tools/call', reply)
    async with TestServer(app) as server:
        url = str(server.make_url('/')).rstrip('/')
        os.environ.update(SHSCODE_MCP_URL=url, SHSCODE_MCP_API_KEY='test-client')
        assert 'persisted' in await _handle_slash('/mcp add local sse ' + url)
        assert 'reply' in await _handle_slash('/mcp inspect local')
        client = MCPClient('local', transport='sse', url=url)
        try:
            tools = await client.connect()
            assert (await tools.get('reply').execute(marker='phone')).output == 'phone'
        finally:
            await client.disconnect()
        assert 'Removed' in await _handle_slash('/mcp remove local')
    print('PASS authenticated MCP HTTP discovery, invocation and /mcp add, inspect, remove')
    gateway = MessagingGateway()
    assert len(gateway._adapters) == 12
    chat = next(a for a in gateway._adapters if a.platform_name == 'webchat')
    await chat.connect()
    await chat.start(gateway._default_handler)
    queue = await chat.register_connection('phone')
    try:
        for text in ('Hi', 'Hello again'):
            await chat.receive_from_client('phone', text)
            reply = (await asyncio.wait_for(queue.get(), 5))['text']
            assert reply and not reply.startswith('Error:'), reply
            print('WebChat:', reply[:200])
    finally:
        await gateway.stop_all()
    print('PASS gateway routing, two WebChat turns and shutdown')


async def chart():
    from app.tool.data_viz import DataVisualization
    result = await DataVisualization().execute('bar', {'labels': ['a', 'b'], 'values': [1, 2]})
    assert not result.error and Path('chart.png').read_bytes().startswith(b'\x89PNG'), result
    print('PASS chart PNG')
    for kind in ('line', 'histogram', 'scatter', 'pie'):
        result = await DataVisualization().execute(kind, {'labels': [1, 2], 'values': [1, 2]},
                                                   output_name=kind, format='html')
        assert not result.error and 'mpld3' in Path(kind + '.html').read_text(), result
        print('PASS chart HTML', kind)


async def local():
    from app.file_store import LocalFileStore, InMemoryFileStore
    from app.observability.metrics import get_metrics, generate_prometheus_output, inc_counter, register_counter
    from app.observability.tracing import is_tracing_available
    from app.connectors import ConnectorRegistry
    from app.cron import CronScheduler
    from app.cli import _handle_slash
    from app.agent.shscode import SHSCode
    from app.voice.wake import VoiceWakeDetector

    for backend in (LocalFileStore(base_dir='store'), InMemoryFileStore()):
        await backend.write('probe.txt', b'phone')
        assert await backend.exists('probe.txt') and len(await backend.list()) == 1
        assert await backend.read('probe.txt') == b'phone'
        assert await backend.delete('probe.txt') and not await backend.exists('probe.txt')
    print('PASS local and memory store round trips')
    register_counter('phone_probe', 'Integration test')
    inc_counter('phone_probe')
    assert 'phone_probe' in get_metrics() and 'phone_probe' in generate_prometheus_output()
    assert is_tracing_available()
    print('PASS metrics, Prometheus exposition and tracing imports')
    registry = ConnectorRegistry()
    registry.add('github', username='local', token='inert-placeholder')
    assert registry.get_token('github') == 'inert-placeholder' and 'inert-placeholder' not in str(registry.list())
    assert registry.set_enabled('github', False) and not registry.get_token('github')
    assert registry.set_enabled('github', True) and registry.remove('github')
    cron = CronScheduler()
    cron.add_job('tick', 'probe', '*/5 * * * *', 'hello')
    assert cron.list_jobs() and cron.trigger_job('tick') and cron.remove_job('tick')
    print('PASS connector persistence, masking, toggle, removal and cron registry')
    assert VoiceWakeDetector().backend == 'keyword'
    print('PASS speech_recognition backend selection (no microphone)')
    agent = SHSCode()
    assert 'Remembered' in await _handle_slash('/remember handsetmarker', agent)
    assert 'handsetmarker' in await _handle_slash('/memory', agent)
    await _handle_slash('/forget handsetmarker', agent)
    assert 'handsetmarker' not in await _handle_slash('/memory', agent)
    print('PASS remember, recall and forget')
    for command in ('help', 'status', 'tasks', 'history', 'config', 'settings', 'model', 'providers', 'usage',
                    'memory', 'skills', 'skill info python', 'tools', 'channels', 'connectors', 'mcp', 'sessions',
                    'files', 'git', 'profile', 'log', 'project', 'mode', 'context'):
        response = await _handle_slash('/' + command, agent)
        assert response and not response.lower().startswith(('unknown command', 'error:', 'traceback', 'no agent active')), command
        print('CLI', command, response.splitlines()[0][:75])
    await agent.cleanup()
    print('PASS CLI dispatch')


async def browser():
    from app.tool.browser_use_tool import BrowserUseTool
    from urllib.parse import quote
    import base64
    tool = BrowserUseTool()

    async def invoke(action, **kw):
        result = await tool.execute(action, **kw)
        assert not result.error, result.error
        return result

    try:
        url = 'data:text/html,' + quote('<input><button onclick="this.textContent=1">press</button><div style="height:3000px"></div>')
        await invoke('navigate', url=url)
        await invoke('type', selector='input', text='arm64')
        await invoke('click', selector='button')
        assert '1' in (await invoke('get_text')).output
        assert (await invoke('execute_js', js_code='document.querySelector("input").value')).output == 'arm64'
        jpeg = base64.b64decode((await invoke('screenshot')).base64_image)
        assert jpeg.startswith(b'\xff\xd8') and len(jpeg) > 100
        await invoke('scroll', pixels=400)
        assert (await invoke('execute_js', js_code='window.scrollY')).output == '400'
        await invoke('new_tab', url='data:text/html,second')
        assert 'second' in (await invoke('get_text')).output
        await invoke('close_tab')
        assert '1' in (await invoke('get_text')).output
        print('PASS browser navigation, type, click, text, JavaScript, scroll, tabs and JPEG bytes:', len(jpeg))
    finally:
        await tool.cleanup()


async def sessions():
    from app.session_tools import SessionToolsCLI
    cli = SessionToolsCLI()
    await cli.run(['spawn', '--prompt', 'Hello from Android'])
    db = cli._get_db()
    sid = (await db.get_sessions())[0]['id']
    await cli.run(['list'])
    await cli.run(['send', sid, '--message', 'mobile-session-probe'])
    await cli.run(['history', sid])
    await cli.run(['export', sid, '-o', 'export.json', '--include-tool-calls'])
    data = json.loads(Path('export.json').read_text())
    assert data['messages'][-1]['content'] == 'mobile-session-probe' and data['tool_calls']
    await cli.run(['delete', sid, '--force'])
    assert not await db.get_session(sid)
    print('PASS session commands, messages, calls, export and deletion')


async def integrations():
    from aiohttp import web as http
    from aiohttp.test_utils import TestServer
    from app.git_providers.provider import GitProviderRouter
    from app.integrations.jira import JiraClient
    from app.integrations.linear import LinearClient
    from app.integrations.slack import SlackIntegration
    from app.integrations.resolver import IssueResolver
    from app.integrations.templates import PromptTemplateManager, TemplateAction
    from app.integrations.webhook_handler import EventNormalizer, WebhookEventType
    from app.tool.platform_control import PlatformControlTool, _build_platform

    router = GitProviderRouter()
    providers = dict(github='github.com', gitlab='gitlab.com', bitbucket='bitbucket.org',
                     azure_devops='dev.azure.com', forgejo='codeberg.org')
    assert set(router.list_available_providers()) >= providers.keys(), router.list_available_providers()
    templates = PromptTemplateManager()
    for name, site in providers.items():
        assert router.detect_provider(f'https://{site}/owner/repo') == name
        if name != 'forgejo':
            prompt = templates.render(name, TemplateAction.ISSUE_PROMPT, dict(
                repo_id='sample/repo', issue_title='Issue marker', issue_body='description',
                issue_number=22, issue_labels=[], issue_assignees=[]))
            assert 'Issue marker' in prompt, name
    headers = {'X-GitHub-Event': 'push'}
    event = EventNormalizer.normalize(EventNormalizer.detect_provider(headers),
                                      b'{"repository":{"full_name":"org/repo"}}', headers)
    assert event.repo_id == 'org/repo' and event.event_type == WebhookEventType.PUSH
    assert all(callable(cls) for cls in (JiraClient, LinearClient, SlackIntegration, IssueResolver))
    print('PASS five Git provider routes, four templates, webhook normalization and integration imports')

    for platform in ('github', 'vercel', 'wordpress', 'huggingface', 'netlify', 'discord', 'telegram'):
        adapter = _build_platform(platform, dict(token='fixture', bot_token='fixture', username='local',
                                                 app_password='fixture', site_url='https://site.invalid'))
        assert callable(adapter.call)

    async def echo(request):
        return http.json_response({'echo': (await request.json())['value']})

    app = http.Application()
    app.router.add_post('/echo', echo)
    async with TestServer(app) as server:
        result = await PlatformControlTool().execute(platform='generic', method='POST', path='/echo',
            credentials={'base_url': str(server.make_url('/')).rstrip('/')}, body={'value': 'phone-fixture'})
        assert not result.error and 'phone-fixture' in result.output, result
    print('PASS seven platform adapter constructors and loopback REST POST')


async def providers():
    import importlib
    from app.llm.llm import LLM
    from app.config import Config
    os.environ.update(AWS_ACCESS_KEY_ID='test', AWS_SECRET_ACCESS_KEY='test', LITELLM_LOCAL_MODEL_COST_MAP='True')
    compatible = ('lmstudio', 'openrouter', 'groq', 'together', 'perplexity')
    for provider in ('openai', 'anthropic', 'google', 'mistral', 'bedrock', 'ollama', 'huggingface', 'gguf', *compatible):
        model = '/workspace/model.gguf' if provider == 'gguf' else 'sample'
        os.environ.update(SHSCODE_MOBILE_PROVIDER=provider, LLM_API_KEY='test', LLM_MODEL_OVERRIDE=model,
                          SHSCODE_MOBILE_URL='http://127.0.0.1:1234/v1' if provider in compatible else '')
        Config.reset()
        llm = LLM()
        assert llm.backend_info()['provider'] == provider
        print('PASS construction', provider, llm.backend_info()['backend'])
        if provider == 'gguf':
            peer = LLM()
            try:
                assert peer._backend.llm is llm._backend.llm
                results = await asyncio.gather(*(client._backend.chat([{'role': 'user', 'content': 'A long time ago'}],
                                                   max_tokens=4, temperature=0) for client in (llm, peer)))
                for result in results:
                    assert result['usage']['completion_tokens'] > 0 and result['choices'][0]['message']['content']
                print('PASS two concurrent requests sharing offline GGUF inference', [r['usage'] for r in results])
            finally:
                await peer.cleanup_backend()
        await llm.cleanup_backend()
    for name in ('nio', 'github', 'gitlab', 'google.cloud.storage', 'googleapiclient.discovery', 'alembic',
                 'app.automation.gmail', 'app.automation.email_tool', 'app.tool.image_gen', 'duckduckgo_search',
                 'mpld3', 'litellm', 'crawl4ai'):
        importlib.import_module(name)
        print('PASS import', name)


if __name__ == '__main__':
    assert Path.cwd() == Path('/workspace') and not Path('.git').exists()
    for check in sys.argv[1:] or ['web', 'tools', 'messaging', 'chart', 'local']:
        if check == 'web':
            web()
        else:
            asyncio.run({'tools': tools, 'messaging': messaging, 'chart': chart, 'local': local,
                          'sessions': sessions, 'providers': providers, 'browser': browser, 'launchers': launchers,
                          'integrations': integrations, 'interactive': interactive}[check]())
