"""Regressions observed with real CLI and web conversations."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


async def test_workspace_visual_permissions(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.cli import _handle_slash
    from app.permissions.gate import AgentMode, PermissionGate

    monkeypatch.chdir(tmp_path)
    assert str(tmp_path) in await _handle_slash('/workspace')
    monkeypatch.setenv('SHSCODE_BROWSER_PROVIDER', 'playwright')
    assert 'preference: playwright' in await _handle_slash('/visual')
    assert (await _handle_slash('/visual inspect form')).startswith('SPAWN_PROMPT:')
    agent = SimpleNamespace(gate=PermissionGate(AgentMode.PLAN),
                            tools=SimpleNamespace(_tools={'bash': None, 'terminate': None}))
    agent.gate.blocked_tools = frozenset({'terminate'})
    policy = await _handle_slash('/permissions', agent)
    assert 'bash: ask' in policy and 'terminate: deny' in policy


def test_rich_stream_prints_literal_reply(capsys):
    from app.cli import SKINS, _make_activity_printer
    printer = _make_activity_printer(SKINS['default'])
    printer('llm_start', {'model': 'test'})
    for text in ('Hello ', '[/x] বাংলা'):
        printer('llm_delta', {'text': text})
    printer('llm_end', {})
    assert 'Hello [/x] বাংলা' in capsys.readouterr().out


def test_rich_prompt_is_literal(capsys):
    from app.cli import SKINS, _print_message
    _print_message('user', 'Use [red] and [/x]', SKINS['default'])
    assert 'Use [red] and [/x]' in capsys.readouterr().out


@pytest.fixture
def provider(tmp_path):
    """Local HTTP boundary for the real SDK, SSE parser and subprocess CLI."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['content-length'])))
            requests.append(data)
            user = next(m['content'] for m in reversed(data['messages']) if m['role'] == 'user')
            if 'FAIL401' in user:
                self.send_error(401)
                return
            self.send_response(200)
            reply = 'Answer: ' + user
            if any(token in user for token in ('CUTSTREAM', 'STREAMERROR', 'BADFRAME')):
                self.send_header('content-type', 'text/event-stream')
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"partial text"}}]}\n\n')
                if 'STREAMERROR' in user:
                    self.wfile.write(b'data: {"error":{"message":"generation failed"}}\n\ndata: [DONE]\n\n')
                if 'BADFRAME' in user:
                    self.wfile.write(b'data: {broken\n\ndata: [DONE]\n\n')
                return
            if data.get('stream') and 'JSONONLY' not in user:
                self.send_header('content-type', 'text/event-stream')
                self.end_headers()
                for text in ('Answer: ', user):
                    frame = {'choices': [{'index': 0, 'delta': {'content': text}}]}
                    self.wfile.write(f'data: {json.dumps(frame)}\n\n'.encode())
                self.wfile.write(b'data: [DONE]\n\n')
            else:
                self.send_header('content-type', 'application/json')
                self.end_headers()
                msg = {'role': 'assistant', 'content': reply}
                self.wfile.write(json.dumps({'id': 'local', 'model': 'test', 'created': 1,
                    'object': 'chat.completion', 'choices': [{'index': 0, 'message': msg,
                    'finish_reason': 'length' if 'CAPPED' in user else 'stop'}]}).encode())

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}/v1'
    try:
        yield url, requests
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def cli(tmp_path, *args, stdin='', module='app'):
    command = ['-m', module] if module else []
    return subprocess.run([sys.executable, *command, *args], cwd=tmp_path,
        env={'HOME': str(tmp_path), 'PATH': os.environ['PATH'],
             'PYTHONPATH': str(Path(__file__).resolve().parents[1]), 'NO_COLOR': '1'},
        input=stdin, text=True, capture_output=True, timeout=25)


@pytest.mark.parametrize('backend', ['universal', 'openai'])
def test_cli_three_turns(tmp_path, provider, backend):
    url, requests = provider
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="{backend}"\nbase_url="{url}"\napi_key="test"\nmax_retries=1')
    result = cli(tmp_path, stdin='Hi there\nHi again\n/status\n/exit\n')
    assert result.returncode == 0, result.stderr
    assert result.stdout.count('Answer: Hi there') == result.stdout.count('Answer: Hi again') == 1, result.stdout
    assert 'Session:   -' not in result.stdout
    assert len(requests) == 2
    assert sum(m['content'].startswith('CONVERSATION MODE:') for m in requests[1]['messages']) == 1
    result = cli(tmp_path, '--continue', stdin='Hi again\n/exit\n')
    assert result.returncode == 0 and 'Answer: Hi again' in result.stdout
    dialogue = [m['content'] for m in requests[-1]['messages'] if m['role'] in ('user', 'assistant')]
    assert dialogue == ['Hi there', 'Answer: Hi there', 'Hi again', 'Answer: Hi again', 'Hi again']
    if backend == 'universal':
        import re
        sid = re.search(r'Session:\s+([\w-]+)', cli(tmp_path, '--continue', stdin='/status\n/exit\n').stdout)[1]
        result = cli(tmp_path, '--session', sid, stdin=f'/new\nHello\n/sessions switch {sid}\nHi\n/exit\n')
        assert f'Switched to session {sid}' in result.stdout
        assert [m['content'] for m in requests[-1]['messages'] if m['role'] == 'user'] == [
            'Hi there', 'Hi again', 'Hi again', 'Hi']


def test_long_dialogue_replayed_in_full(tmp_path, provider):
    url, requests = provider
    (tmp_path / 'config.toml').write_text(f'[llm]\nprovider="universal"\nbase_url="{url}"')
    prompt = 'Hi ' + 'a' * 5100 + ' last line'
    assert cli(tmp_path, prompt).returncode == 0
    assert cli(tmp_path, '--continue', 'Hi again').returncode == 0
    dialogue = [m['content'] for m in requests[-1]['messages'] if m['role'] in ('user', 'assistant')]
    assert dialogue == [prompt, 'Answer: ' + prompt, 'Hi again']


async def test_gateway_concurrent_messages(tmp_workspace, monkeypatch):
    from app.messaging.gateway import MessagingGateway
    from app.agent.shscode import SHSCode
    from app.schema import Message
    gateway = MessagingGateway()
    adapter = next(a for a in gateway._adapters if a.platform_name == 'webchat')
    await adapter.start(gateway._default_handler)
    queue = await adapter.register_connection('one')
    agent = gateway._router.get_agent('webchat', 'one', 'one')
    assert isinstance(agent, SHSCode)
    async def answer(messages, **kwargs):
        await asyncio.sleep(0)
        return Message.assistant(next(m.content for m in reversed(messages) if m.role.value == 'user'))
    monkeypatch.setattr(agent.llm, 'ask_tool', answer)
    await asyncio.gather(*(adapter.receive_from_client('one', m) for m in ('Hi', 'Hello')))
    await gateway.stop_all()
    assert [queue.get_nowait()['text'] for _ in range(2)] == ['Hi', 'Hello']
    assert len(await agent.db.get_sessions()) == 1
    agent.db.close()


async def test_latest_respects_archive_and_activity(tmp_db):
    older = await tmp_db.create_session('old')
    newer = await tmp_db.create_session('new')
    await tmp_db.close_session(newer)
    await tmp_db.close_session(older)
    assert (await tmp_db.latest_session())['id'] == older
    await tmp_db.archive_session(older)
    await tmp_db.close_session(newer, state='interrupted')
    assert await tmp_db.latest_session(include_interrupted=False) is None


def test_bad_config_cli(tmp_path):
    (tmp_path / 'config.toml').write_text('[logging]\nmax_steps=5')
    result = cli(tmp_path, 'Hi')
    assert result.returncode != 0 and 'max_steps' in result.stderr
    assert 'Traceback' not in result.stderr


def test_demo_cli(tmp_path):
    result = cli(tmp_path, 'Hi')
    assert 'demo' in result.stderr.lower() and 'LLM_BASE_URL' in result.stderr


def test_provider_error_cli(tmp_path, provider):
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{provider[0]}"\nmax_retries=1')
    result = cli(tmp_path, 'Hi FAIL401')
    assert result.returncode != 0 and '401' in result.stderr and 'Traceback' not in result.stderr


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='Unix daemon')
async def test_detached_error(tmp_path, provider):
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{provider[0]}"\nmax_retries=1')
    result = cli(tmp_path, '--detach', 'Hi FAIL401')
    assert result.returncode == 0, result.stderr
    values = dict(line.strip().split(':', 1) for line in result.stdout.splitlines() if ':' in line)
    path = Path(values['registry'].strip())
    async with asyncio.timeout(15):
        while not path.exists() or json.loads(path.read_text())['status'] == 'running':
            await asyncio.sleep(.1)
    row = json.loads(path.read_text())
    assert row['session_id'] == values['session'].strip() and row['status'] == 'error'
    assert 'not found' not in Path(values['log'].strip()).read_text()
    attached = cli(tmp_path, '--attach', row['run_id'])
    assert attached.returncode == 1 and '401' in attached.stdout


def test_task_followed_by_chat(tmp_path, provider):
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{provider[0]}"\nmax_retries=1')
    result = cli(tmp_path, stdin='Read README.md\nHi there\n/exit\n')
    assert 'Answer: Read README.md' in result.stdout and 'Answer: Hi there' in result.stdout
    assert not any('TOOL INTELLIGENCE' in (m.get('content') or '') for m in provider[1][-1]['messages'])


def test_conversation_verbs_are_whole_words():
    from app.agent.base import classify_request
    assert classify_request('What sports do you like?') == 'chat'
    assert classify_request('Are you ready?') == 'chat'
    assert classify_request('Can you read README.md?') == 'task'


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='Unix daemon')
def test_failed_detached_start(tmp_path, monkeypatch):
    import app.daemon as daemon
    monkeypatch.setattr(daemon, 'RUNS_DIR', tmp_path)
    monkeypatch.setenv('SHSCODE_PYTHON', str(tmp_path/'missing'))
    with pytest.raises(OSError, match='missing'):
        daemon.start_detached_run(['-m', 'app', 'Hi'], run_id='run-1')
    assert daemon.get_run('run-1')['status'] == 'error'


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='Unix daemon')
def test_detached_literal_help(tmp_path, provider):
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{provider[0]}"\nmax_retries=1')
    result = cli(tmp_path, '--detach', '--', 'help')
    assert 'Detached run started' in result.stdout
    registry = next((tmp_path/'.shscode/runs').glob('*/run.json'))
    attached = cli(tmp_path, '--attach', registry.parent.name)
    assert attached.returncode == 0 and 'Answer: help' in attached.stdout


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='Unix daemon')
def test_detached_setup_error(tmp_path):
    import sqlite3
    (tmp_path/'config.toml').write_text('[llm]\nprovider="universal"')
    result = cli(tmp_path, '--detach', 'Hi')
    registry = next((tmp_path/'.shscode/runs').glob('*/run.json'))
    attached = cli(tmp_path, '--attach', registry.parent.name)
    assert 'LLM_BASE_URL' in attached.stdout and attached.returncode == 1, result.stdout
    with sqlite3.connect(tmp_path/'workspace/.sessions/shscode.db') as db:
        assert db.execute('SELECT state FROM sessions').fetchone() == ('error',)


@pytest.mark.parametrize('marker,reason', [
    ('CUTSTREAM', 'incomplete'), ('STREAMERROR', 'generation failed'),
    ('BADFRAME', 'malformed'), ('JSONONLY CAPPED', 'incomplete'),
])
def test_interrupted_stream(tmp_path, provider, marker, reason):
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{provider[0]}"\nmax_retries=1')
    result = cli(tmp_path, 'Hi ' + marker)
    assert result.returncode == 1 and reason in result.stderr.lower()
    assert 'partial text' not in result.stdout and len(provider[1]) == 1


def test_multi_direct_answer(tmp_path, provider):
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{provider[0]}"\nmax_retries=1')
    prompt = 'Hi ' + 'a' * 250 + ' tail'
    result = cli(tmp_path, '-c', 'from app.multi_agent import run_cli; run_cli()', prompt, module=None)
    assert result.returncode == 0
    assert ('Answer: ' + prompt) in result.stdout
    assert 'APPROVED' not in result.stdout and 'COMPLETED' in result.stdout


@pytest.mark.parametrize('status,code', [('finished', 0), ('error', 1)])
def test_attach_regular_log(tmp_path, status, code):
    run = tmp_path / '.shscode/runs/run-1'
    run.mkdir(parents=True)
    log = run/'output.log'
    log.write_text('actual output\n')
    (run/'run.json').write_text(json.dumps({'pid': os.getpid(), 'log_path': str(log), 'status': status}))
    result = cli(tmp_path, '--attach', 'run-1')
    assert 'actual output' in result.stdout and status in result.stdout
    assert result.returncode == code


@pytest.mark.parametrize('stream', [True, False])
def test_universal_json(tmp_path, provider, stream):
    url, requests = provider
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{url}"\n[llm.streaming]\nenabled={str(stream).lower()}')
    result = cli(tmp_path, '--max-steps', '2', 'Hi JSONONLY')
    assert 'Answer: Hi JSONONLY' in result.stdout and len(requests) == 1
    assert bool(requests[0].get('stream')) == stream


def test_missing_endpoint(tmp_path):
    (tmp_path / 'config.toml').write_text('[llm]\nprovider="universal"')
    result = cli(tmp_path, 'Hi')
    assert result.returncode and 'LLM_BASE_URL' in result.stderr and 'Traceback' not in result.stderr


def test_provider_env(tmp_path, monkeypatch):
    import app.config as config
    monkeypatch.setattr(config, '_HOME', tmp_path / 'home')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('APP_ENV', 'dev')
    monkeypatch.setenv('LLM_BASE_URL', 'http://localhost:8000/v1')
    monkeypatch.setenv('LLM_API_KEY', 'local')
    monkeypatch.setenv('OPENAI_API_KEY', 'vendor')
    for attr in ('LLM_MODEL_OVERRIDE', 'LLM_MODEL'):
        # Record absence too: dotenv writes directly into os.environ.
        monkeypatch.setenv(attr, '')
        monkeypatch.delenv(attr, raising=False)
    monkeypatch.setenv('SHSCODE_PROFILE', 'test')
    for path, name in [(tmp_path, 'project'), (config._HOME, 'home'), (config._HOME/'profiles/test', 'profile')]:
        path.mkdir(parents=True, exist_ok=True)
        (path/'.env').write_text(f'LLM_MODEL={name}')
    (tmp_path/'config.toml').write_text('[llm]\nbase_url="http://old"\napi_key="old"')
    llm = config.Config().llm
    assert (llm.provider, llm.base_url, llm.api_key, llm.model) == (
        'universal', 'http://localhost:8000/v1', 'local', 'profile')


def test_gguf_cold_load(monkeypatch):
    from app.llm import offline_router as router
    monkeypatch.setattr(router, '_load_gguf', lambda *args: object())
    a = router.GGUFRouter('test.gguf')
    b = router.GGUFRouter('test.gguf')
    assert a.llm is b.llm
    a.release()
    c = router.GGUFRouter('test.gguf')
    assert c.llm is b.llm
    b.release()
    c.release()
    assert ('test.gguf', 4096, 0) not in router._GGUF_CACHE


def test_migration_workspace(tmp_workspace, monkeypatch):
    pytest.importorskip('alembic')
    from alembic import command
    from alembic.config import Config
    import app.migrations
    monkeypatch.delenv('SHSCODE_DB_URL', raising=False)
    config = Config()
    config.set_main_option('script_location', str(Path(app.migrations.__file__).parent))
    sessions = tmp_workspace / '.sessions'
    sessions.mkdir()
    (sessions/'manusclaw.db').touch()
    command.current(config)
    assert config.get_main_option('sqlalchemy.url') == f'sqlite:///{sessions}/manusclaw.db'


async def test_model_settings(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import app.config as config
    from app.server.main import switch_model, ModelSwitchRequest
    monkeypatch.setattr(config, '_HOME', tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config.Config, '_instance', config.Config())
    cfg = config.Config.get()
    assert (await switch_model(ModelSwitchRequest(model='alpha')))['switched']
    assert config.Config().llm.model == cfg.llm.model == 'alpha'
    monkeypatch.setattr(cfg, 'save_llm', lambda **kw: None)
    with pytest.raises(HTTPException):
        await switch_model(ModelSwitchRequest(model='beta'))
    assert cfg.llm.model == 'alpha'


async def test_provider_change_drops_previous_endpoint(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import app.config as config
    from app.server.main import switch_model, ModelSwitchRequest
    monkeypatch.setattr(config, '_HOME', tmp_path / 'home')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('APP_ENV', 'dev')
    (tmp_path/'config.toml').write_text('[llm]\nprovider="universal"\nbase_url="http://localhost:4567"\n'
        'api_key="test"\nextra_api_keys=["other"]\nextra_headers={Custom="local"}')
    cfg = config.Config()
    monkeypatch.setattr(config.Config, '_instance', cfg)
    with pytest.raises(HTTPException, match='no-such-backend'):
        await switch_model(ModelSwitchRequest(provider='no-such-backend'))
    assert cfg.llm.provider == 'universal'
    await switch_model(ModelSwitchRequest(provider='ollama', model='llama'))
    for llm in [cfg.llm, config.Config().llm]:
        assert not any((llm.base_url, llm.api_key, llm.extra_api_keys, llm.extra_headers))


def test_cli_model_save_failure(tmp_path, provider):
    (tmp_path / 'config.toml').write_text(
        f'[llm]\nprovider="universal"\nbase_url="{provider[0]}"\nmodel="old"')
    (tmp_path / '.shscode' / 'config.tmp').mkdir(parents=True)
    result = cli(tmp_path, stdin='/model new\nHi\n/exit\n')
    assert 'could not save' in result.stdout.lower()
    assert provider[1][-1]['model'] == 'old'


def test_unknown_provider_cli(tmp_path):
    (tmp_path / 'config.toml').write_text('[llm]\nprovider="no-such-backend"')
    result = cli(tmp_path, 'Hi')
    assert result.returncode and 'no-such-backend' in result.stderr


def test_profile_task_override_and_restart(tmp_path, provider):
    url, requests = provider
    result = cli(tmp_path, stdin=(
        f'/provider add primary openai-compat {url} one private-primary\n'
        f'/provider add secondary openai-compat {url} two private-secondary\n'
        '/provider models secondary two-b two-c\n/provider add-key secondary private-extra\n'
        '/provider set-key secondary private-new\n/provider thinking secondary on\n'
        '/provider primary\n/providers\n/models\n/provider test secondary two-c\n/exit\n'))
    assert result.returncode == 0, result.stderr
    assert 'connection secondary: ok' in result.stdout
    assert 'two-b' in result.stdout and requests[-1]['model'] == 'two-c'
    home = tmp_path / '.shscode'
    persisted = (home / 'config.yaml').read_text()
    assert 'private-' not in result.stdout + result.stderr + persisted + (home / 'providers.json').read_text()
    run = cli(tmp_path, '--provider', 'secondary', '--model', 'two-b', '--thinking', 'high', '--', 'Hello')
    assert run.returncode == 0, run.stderr
    assert requests[-1]['model'] == 'two-b' and requests[-1]['reasoning_effort'] == 'high'
    assert (home / 'config.yaml').read_text() == persisted
    assert cli(tmp_path, 'Hi').returncode == 0
    assert requests[-1]['model'] == 'one' and 'reasoning_effort' not in requests[-1]
    invalid = cli(tmp_path, '--provider', 'primary', '--thinking', 'low', 'Hi')
    assert invalid.returncode and 'unsupported' in invalid.stderr
    assert (home / 'config.yaml').read_text() == persisted


def test_registered_provider_switch(tmp_path, provider):
    url, requests = provider
    (tmp_path / 'config.toml').write_text('[llm]\nprovider="universal"\nbase_url="http://localhost:1"\n'
        'api_key="old"\nextra_api_keys=["other"]\nextra_headers={Custom="local"}')
    result = cli(tmp_path, stdin=f'/provider add local openai-compat {url} new\n/provider local\nHi\n/exit\n')
    assert 'Answer: Hi' in result.stdout and requests[-1]['model'] == 'new'
    import yaml
    llm = yaml.safe_load((tmp_path/'.shscode/config.yaml').read_text())['llm']
    assert not any(llm.get(k) for k in ('api_key', 'extra_api_keys', 'extra_headers'))
    assert 'Answer: Hello' in cli(tmp_path, 'Hello').stdout


async def test_terminate_reply_belongs_to_current_turn(tmp_workspace, monkeypatch):
    from app.agent.shscode import SHSCode
    from app.schema import AgentState, Message, Function, ToolCall
    agent = SHSCode()
    replies = iter([Message.assistant('first answer'), Message.assistant(tool_calls=[
        ToolCall(id='stop', type='function', function=Function(name='terminate',
            arguments='{"reason":"Second answer: 42"}'))])])
    async def answer(*args, **kwargs):
        return next(replies)
    monkeypatch.setattr(agent.llm, 'ask_tool', answer)
    assert await agent.run('Hi') == 'first answer'
    agent.state = AgentState.IDLE
    assert await agent.run('What is six times seven?') == 'Second answer: 42'
    assert (await agent.db.get_messages(agent._session_id))[-1]['content'] == 'Second answer: 42'
    agent.db.close()
