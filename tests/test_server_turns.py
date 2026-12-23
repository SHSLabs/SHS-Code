"""Exercise the HTTP and socket boundaries with the real agent loop."""
import asyncio
import base64

import pytest


@pytest.fixture
def client(tmp_workspace, monkeypatch):
    from fastapi.testclient import TestClient
    from app.db.session import SessionDB
    from app.server import main
    from app.schema import Message
    from app.llm.llm import LLM

    async def reply(self, messages, **kwargs):
        text = next(m.content for m in reversed(messages) if m.role.value == 'user')
        if 'SLOW' in text:
            await asyncio.sleep(5)
        if 'FAIL' in text:
            raise ValueError('Provider unavailable')
        return Message.assistant('A' * 5124 if 'LONG' in text else 'Reply: ' + text)

    monkeypatch.setattr(LLM, 'ask_tool', reply)
    monkeypatch.setattr(main, 'db', SessionDB())
    with TestClient(main.app) as api:
        yield api
    main.db.close()


def test_sync_turns(client):
    first = client.post('/run/sync', json={'prompt': 'Hi'}).json()
    assert first['output'] == 'Reply: Hi'
    sid = first['session_id']
    second = client.post('/run/sync', json={'session_id': sid, 'prompt': 'Hi FAIL'}).json()
    assert second['session_id'] == sid and second['status'] == 'error'
    for limit in [False, -1, 0, 0.5]:
        assert client.post('/run/sync', json={'prompt': 'Hi', 'max_steps': limit}).is_client_error
    assert client.post('/run/sync', json={'prompt': 'Hi', 'session_id': 'missing'}).status_code == 404


def test_detached_options(client, monkeypatch):
    import app.daemon as daemon
    launch = {}
    def start(argv, **kwargs):
        launch.update(argv=argv, **kwargs)
        return {'log_path': 'log'}
    monkeypatch.setattr(daemon, 'start_detached_run', start)
    response = client.post('/run', json={'prompt': '--example', 'mode': 'plan', 'detach': True, 'max_steps': 7})
    assert response.json()['status'] == 'detached'
    assert launch.get('mode') == 'plan'
    assert launch['argv'][-2:] == ['--', '--example']
    assert launch['argv'][launch['argv'].index('--max-steps') + 1] == '7'


def test_detached_launch_failure(client, monkeypatch):
    import app.daemon as daemon
    def fail(*args, **kwargs):
        raise OSError('launch failed')
    monkeypatch.setattr(daemon, 'start_detached_run', fail)
    response = client.post('/run', json={'prompt': 'Hi', 'detach': True})
    assert response.status_code == 500 and 'launch failed' in response.json()['detail']
    assert client.get('/sessions').json()['sessions'][0]['state'] == 'error'


def terminal(ws):
    while True:
        frame = ws.receive_json()
        if frame['type'] in ('agent_done', 'agent_error', 'error', 'agent_cancelled'):
            return frame


@pytest.mark.parametrize('path', ['/ws/', '/ws/chat/'])
def test_socket_lifecycle(client, path):
    with client.websocket_connect(path + 'turn') as ws:
        assert ws.receive_json()['type'] == 'connected'
        assert client.get('/sessions/turn').status_code == 404
        for data in [[], {'prompt': 1}, {'prompt': 'Hi', 'max_steps': 0}, {'prompt': 'Hi', 'max_steps': 'x'}]:
            ws.send_json(data)
            assert ws.receive_json()['type'] == 'error'
        ws.send_json({'prompt': 'Hi SLOW'})
        while ws.receive_json()['type'] != 'step_start':
            pass
        assert client.post('/run', json={'prompt': 'Hi', 'session_id': 'turn'}).status_code == 409
        assert client.post('/sessions/turn/cancel').json()['cancelled']
        assert terminal(ws)['type'] == 'agent_cancelled'
        assert client.get('/sessions/turn').json()['session']['state'] == 'interrupted'
        ws.send_json({'prompt': 'Hi FAIL'})
        assert terminal(ws)['type'] == 'agent_error'
        ws.send_json({'prompt': 'Hi again'})
        assert terminal(ws)['output'] == 'Reply: Hi again'


def test_socket_long_reply(client):
    with client.websocket_connect('/ws/chat/long') as ws:
        ws.receive_json()
        ws.send_json({'prompt': 'Hi LONG'})
        assert terminal(ws)['output'] == 'A' * 5124
        rows = client.get('/sessions/long/messages').json()['messages']
        assert [m['content'] for m in rows] == ['Hi LONG', 'A' * 5124]


def test_socket_attachment(client):
    with client.websocket_connect('/ws/chat/files') as ws:
        ws.receive_json()
        for raw in [b'\x00\xff', b'sample text']:
            ws.send_json({'prompt': '', 'files': [{'name': 'notes.txt', 'data': base64.b64encode(raw).decode()}]})
            frame = terminal(ws)
            if b'\x00' in raw:
                assert frame['type'] == 'error'
            else:
                assert 'sample text' in frame['output'] and 'notes.txt' in frame['output']


def test_tools_and_memory(client, monkeypatch):
    from app.memory.long_term import LongTermMemory
    closed = []
    close = LongTermMemory.close
    def record(self):
        closed.append(self)
        close(self)
    monkeypatch.setattr(LongTermMemory, 'close', record)
    assert client.get('/memory').status_code == 200
    assert closed
    names = {t['name'] for t in client.get('/tools').json()['tools']}
    assert {'memory', 'node_execute', 'python_execute', 'terminate'} <= names


def test_workspace_memory_view(client, tmp_path, monkeypatch):
    from app.tool.memory_tool import MemoryTool
    monkeypatch.setenv('SHSCODE_WORKSPACE', str(tmp_path / 'switched'))
    asyncio.run(MemoryTool().execute('write_memory', 'task number 819'))
    assert client.get('/memory').json()['memory_md']['content'] == 'task number 819'


def test_budget_save_failure(client, tmp_path, monkeypatch):
    from app.config import Config
    path = tmp_path / 'config.yaml'
    monkeypatch.setattr(Config, 'active_config_path', lambda _: path)
    monkeypatch.setenv('SHSCODE_MAX_STEPS', '9')
    path.write_text('llm: [broken')
    assert client.post('/config/max-steps', json={'value': 7}).is_server_error
    assert path.read_text() == 'llm: [broken'
    assert client.get('/config').json()['max_steps'] == 9
    path.unlink()
    path.with_suffix('.tmp').mkdir()
    assert client.post('/config/max-steps', json={'value': None}).is_server_error
    assert client.get('/config').json()['max_steps'] == 9
    assert client.post('/config/max-steps', json={'value': True}).is_client_error


def test_budget_clear_after_restart(client, tmp_path, monkeypatch):
    import app.config as config
    monkeypatch.setattr(config, '_HOME', tmp_path/'home')
    config._HOME.mkdir(exist_ok=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('SHSCODE_MAX_STEPS', raising=False)
    (tmp_path/'config.toml').write_text('max_steps=6')
    (config._HOME/'config.yaml').write_text('max_steps: 7')
    monkeypatch.setattr(config.Config, '_instance', config.Config())
    assert client.get('/config').json()['max_steps'] == 7
    assert client.post('/config/max-steps', json={'value': None}).json()['max_steps'] == 6


def test_requested_multi_role(client):
    result = client.post('/multi-agent', json={'goal': 'Hi', 'roles': ['qa']}).json()['result']
    assert '✗ QA ' in result and '✓ Engineer ' not in result
    assert 'ERROR' in result and 'too short' in result
    for roles in [['missing'], ['qa', 'qa'], []]:
        assert client.post('/multi-agent', json={'goal': 'Hi', 'roles': roles}).is_client_error
