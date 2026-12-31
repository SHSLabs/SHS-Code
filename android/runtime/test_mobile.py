"""Host checks for mobile-only behavior. Use pytest with the project on sys.path."""
import asyncio
import io
import json
import os

from pathlib import Path
from bridge import Bridge, PROGRAMS


def test_git_panel(monkeypatch):
    from app.server import main as api
    out = io.StringIO()
    monkeypatch.setattr(api, 'git_status', lambda: {'branch': 'main'})
    asyncio.run(Bridge(out).handle({'op': 'git'}))
    panel = json.loads(out.getvalue())
    assert panel['name'] == 'git' and panel['data'] == {'branch': 'main'}


def test_shell_format_and_redaction():
    from bridge import Terminal
    import pyte

    out = io.StringIO()
    bridge = Bridge(out)
    term = Terminal.__new__(Terminal)
    term.screen = pyte.HistoryScreen(24, 3, history=4)
    term.send = bridge.send
    term.event = 'terminal'
    pyte.Stream(term.screen).feed('😄界\x1b[31;1mshell\x1b[0m')
    term.render()
    bridge.secrets = ('shell',)
    term.render()
    plain, hidden = map(json.loads, out.getvalue().splitlines())
    assert plain['text'] == '😄界shell'
    assert plain['styles'] == [[3, 8, 'red', 'default', True, False, False, False, False]]
    assert hidden['text'] == '😄界[redacted]' and 'styles' not in hidden


def test_runtime_download_url(monkeypatch):
    from pack import runtime_url

    published = 'a8e347b4dbeb27212288c9ea16dcb33b2f2ca807609ca96148fcd88a9db7a5e0'
    local = '0' * 64
    monkeypatch.setenv('SHS_ANDROID_RUNTIME_URL', '')  # Gradle without an override
    assert runtime_url(published) == 'https://github.com/SHSLabs/SHS-Code/releases/download/v4.4.0-android/linux.shs'
    assert runtime_url(local) == ''
    for url in ('https://mirror.example/path/', 'https://mirror.example/path/linux.shs'):
        monkeypatch.setenv('SHS_ANDROID_RUNTIME_URL', url)
        assert runtime_url(published) == runtime_url(local) == 'https://mirror.example/path/linux.shs'


def test_runtime_mirror(tmp_path):
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    import pytest
    from serve import server

    archive = tmp_path / 'linux.shs'
    archive.write_bytes(b'fixture')
    with server(archive, 0) as httpd:
        thread = Thread(target=httpd.serve_forever)
        thread.start()
        try:
            base = f'http://127.0.0.1:{httpd.server_port}'
            url = base + '/linux.shs'
            with urlopen(url, timeout=5) as full:
                assert full.status == 200 and full.read() == b'fixture'
            with urlopen(Request(url, headers={'Range': 'bytes=3-'}), timeout=5) as part:
                assert part.status == 206 and part.read() == b'ture'
                assert part.headers['Content-Range'] == 'bytes 3-6/7'
            with pytest.raises(HTTPError, match='416'):
                urlopen(Request(url, headers={'Range': 'bytes=7-'}), timeout=5)
            with pytest.raises(HTTPError, match='404'):
                urlopen(base + '/', timeout=5)
        finally:
            httpd.shutdown()
            thread.join()


def test_command_inventory():
    import ast
    import inspect
    import tomllib
    from app.cli import SLASH_COMMANDS, _handle_slash
    source = ast.parse(inspect.getsource(_handle_slash))
    verbs = set()
    for node in ast.walk(source):
        if isinstance(node, ast.Compare) and getattr(node.left, 'id', None) == 'command':
            verbs.update(c.value for c in ast.walk(node) if isinstance(c, ast.Constant) and isinstance(c.value, str))
    assert verbs == set(SLASH_COMMANDS)
    root = Path(__file__).resolve().parents[2]
    scripts = tomllib.loads((root / 'pyproject.toml').read_text())['project']['scripts']
    assert set(PROGRAMS) == set(scripts) | {'shscode-gateway', 'shscode-ssh', 'python -m app', 'main.py'} | {p.name for p in root.glob('run*.py')}


def test_mobile_profile(monkeypatch, tmp_path):
    import app.config as config
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, '_HOME', tmp_path / 'home')
    monkeypatch.setattr(os, 'environ', os.environ.copy())
    monkeypatch.setenv('APP_ENV', 'prod')
    monkeypatch.setenv('SHSCODE_WORKSPACE', str(tmp_path))
    (tmp_path / 'config.toml').write_text('''[llm]
provider = "openai"
base_url = "https://other.invalid"
extra_api_keys = ["other"]
''')
    stream = io.StringIO()
    bridge = Bridge(stream)
    bridge.configure(dict(provider='universal', key='test-only-key', model='selected', steps=11,
                          url='https://chosen.invalid', fernet='test-only-store-key'))
    current = config.Config()
    assert current.llm.provider == 'universal' and current.llm.base_url == 'https://chosen.invalid'
    assert current.llm.model == 'selected' and current.max_steps == 11
    assert current.llm.api_key == 'test-only-key' and current.llm.extra_api_keys == []
    assert 'test-only-key' not in current.save_llm().read_text()
    bridge.send('panel', name='logs', data={'lines': ['test-only-key', 'test-only-store-key']})
    assert json.loads(stream.getvalue())['data']['lines'] == ['[redacted]', '[redacted]']


def test_simultaneous_questions():
    async def scenario():
        output = io.StringIO()
        bridge = Bridge(output)
        first = asyncio.create_task(bridge.prompt('question', 'one', 1))
        second = asyncio.create_task(bridge.prompt('question', 'two', 1))
        await asyncio.sleep(0)
        ids = [json.loads(s)['id'] for s in output.getvalue().splitlines()]
        for key, value in zip(ids[::-1], ('b', 'a')):
            bridge.questions[key].set_result(value)
        assert await asyncio.gather(first, second) == ['a', 'b']
        assert not bridge.questions
        assert await bridge.prompt('approval', 'timeout', 0.01) is None
        assert not bridge.questions
    asyncio.run(scenario())


def test_restore_selection(monkeypatch, tmp_path):
    import pytest
    from app import config, providers
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, '_HOME', tmp_path / 'home')
    monkeypatch.setattr(config.Config, '_instance', None)
    monkeypatch.setattr(os, 'environ', os.environ.copy())
    monkeypatch.setenv('APP_ENV', 'prod')  # tests/conftest.py globally forces the mock provider.
    monkeypatch.setattr(providers, '_registry', providers.ProviderRegistry(tmp_path / 'registry.json'))
    registry = providers.get_providers()
    registry.add('office', base_url='https://office.invalid/v1', api_key='office-key', model='initial')
    profile = dict(provider='universal', model='original', key='personal-key',
                   url='https://personal.invalid/v1', steps=12)
    for name, endpoint, key in [('', 'personal', 'personal-key'), ('office', 'office', 'office-key')]:
        config.Config.reset()
        bridge = Bridge(io.StringIO())
        selection = dict(provider='universal', registry=name, model='new-model')
        bridge.configure(dict(profile, selection=selection))
        assert bridge.selection == selection
        for cfg in (config.Config.get(), config.Config()):
            assert cfg.llm.model == 'new-model'
            assert cfg.llm.base_url == f'https://{endpoint}.invalid/v1'
            assert cfg.llm.api_key == key
        assert key not in config.Config.get().save_llm().read_text()
    registry.remove('office')
    config.Config.reset()
    with pytest.raises(ValueError, match='unavailable'):
        Bridge(io.StringIO()).configure(dict(profile, selection=selection))


def test_connections(monkeypatch):
    import pytest
    monkeypatch.setattr(os, 'environ', os.environ.copy())
    output = io.StringIO()
    bridge = Bridge(output)
    profile = dict(provider='mock', model='demo', steps=3)
    bridge.configure(dict(profile, serverKey='ephemeral-key', connections={'TELEGRAM_BOT_TOKEN': 'placeholder', 'IRC_PORT': '6667'}))
    assert os.environ['IRC_PORT'] == '6667'
    assert os.environ['SHSCODE_API_KEY'] == 'ephemeral-key'
    bridge.send('panel', data={'test': os.environ['TELEGRAM_BOT_TOKEN'], 'server': os.environ['SHSCODE_API_KEY']})
    assert json.loads(output.getvalue())['data'] == {'test': '[redacted]', 'server': '[redacted]'}
    with pytest.raises(ValueError, match='Unknown connection'):
        bridge.configure(dict(profile, connections={'HOME': '/tmp'}))
