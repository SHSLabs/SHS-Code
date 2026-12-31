import asyncio
import sys
from pathlib import Path

import pytest


@pytest.fixture
def gui(tmp_workspace, monkeypatch):
    monkeypatch.setenv('SHSCODE_HOME', str(tmp_workspace / 'home'))
    from app.config import Config, MCPServerDef
    monkeypatch.setattr('app.config._HOME', tmp_workspace / 'home')
    monkeypatch.setattr(Config, '_instance', None)
    from app.db.session import SessionDB
    from app.llm.llm import LLM
    from app.providers import ProviderRegistry
    monkeypatch.setattr('app.providers._registry', ProviderRegistry(tmp_workspace / 'providers.json'))
    from app.schema import Function, Message, ToolCall, ToolResult
    from app.tool.bash import Bash
    from app.server import main
    from app.skills import skill_engine
    from app.state import Journal

    async def fake_bash(self, **kwargs):
        return ToolResult(output='fixture output')

    monkeypatch.setattr(Bash, 'execute', fake_bash)

    async def reply(self, messages, **kwargs):
        tool = next((m for m in reversed(messages) if m.role.value == 'tool'), None)
        if tool:
            return Message.assistant('approved' if 'fixture output' in tool.content else 'denied')
        text = next(m.content for m in reversed(messages) if m.role.value == 'user')
        if 'SLOW' in text:
            await asyncio.sleep(20)
        if 'REVIEW' in text:
            call = ToolCall(id='review', function=Function(name='bash', arguments='{"command":"pwd"}'))
            return Message.assistant(tool_calls=[call])
        return Message.assistant('Reply: ' + text)

    server = MCPServerDef(name='fixture', command=sys.executable, args=['private-argument'])
    monkeypatch.setattr(Config, 'mcp_servers', property(lambda _: [server]))
    monkeypatch.setattr(main, 'disabled_mcp_servers', {'fixture'})
    monkeypatch.setattr(main, '_API_KEY', '')
    monkeypatch.setattr(LLM, 'ask_tool', reply)
    monkeypatch.setenv('SHSCODE_SKILLS_DIR', str(tmp_workspace / 'skills'))
    monkeypatch.setattr(skill_engine, '_engine', None)
    monkeypatch.setattr(main, 'db', SessionDB())
    monkeypatch.setattr(Journal, '_instance', Journal(tmp_workspace / 'journal.db'))
    project = tmp_workspace / 'project'
    project.mkdir()
    monkeypatch.chdir(project)
    output = project / 'alpha' / 'artifacts'
    output.mkdir(parents=True)
    (output / 'result.txt').write_text('file preview')
    journal = Journal.get()
    task = asyncio.run(journal.task_start('Produce report'))
    asyncio.run(journal.record_file_change(task, 'alpha/artifacts/result.txt'))
    asyncio.run(journal.task_complete(task))
    yield main
    journal.close()
    main.db.close()


@pytest.fixture
def client(gui):
    from fastapi.testclient import TestClient
    with TestClient(gui.app) as api:
        yield api


def test_project_scope_and_artifacts(client, tmp_workspace):
    outside = tmp_workspace / 'project-copy'
    outside.mkdir()
    (outside / 'secret').write_text('outside')
    Path('escape').symlink_to(outside, target_is_directory=True)
    for path in ('../project-copy', 'escape', '.git'):
        assert client.get('/workspace/file', params={'path': path + '/secret'}).status_code == 400
        assert client.get('/workspace/files', params={'path': path}).status_code == 400
        assert client.get('/workspace/overview', params={'project': path}).status_code == 400
    data = client.get('/workspace/overview?project=alpha').json()
    assert data['tasks'][0]['status'] == 'completed'
    assert data['artifacts'] == [{'path': 'alpha/artifacts/result.txt', 'size': 12,
                                  'task_id': data['tasks'][0]['task_id']}]
    Path('beta').mkdir()
    assert client.get('/workspace/overview?project=beta').json() == {'tasks': [], 'artifacts': []}


def test_overview_limit_counts_files_not_directories(client):
    folder = Path('beta/outputs')
    folder.mkdir(parents=True)
    for i in range(250):
        (folder / str(i)).mkdir()
    (folder / 'summary.txt').write_text('done')
    data = client.get('/workspace/overview?project=beta').json()
    assert data['artifacts'] == [{'path': 'beta/outputs/summary.txt', 'size': 4, 'task_id': None}]


def test_repeated_artifact_links_are_request_scoped(client, gui, monkeypatch):
    from app.state import Journal
    from unittest.mock import Mock

    path = Path('alpha/artifacts/result.txt')
    journal = Journal.get()
    latest = asyncio.run(journal.task_start('Revise report'))
    asyncio.run(journal.record_file_change(latest, str(path)))
    resolve = Mock(wraps=gui._workspace_path)
    monkeypatch.setattr(gui, '_workspace_path', resolve)
    data = client.get('/workspace/overview?project=alpha').json()
    assert len(data['tasks']) == 2 and data['artifacts'][0]['task_id'] == latest
    assert sum(call.args[0] == path.absolute() for call in resolve.call_args_list) == 1
    path.unlink()
    assert client.get('/workspace/overview?project=alpha').json() == {'tasks': [], 'artifacts': []}


def test_capabilities(client, gui, monkeypatch):
    from app.skills.skill_engine import SkillEngine
    skills = client.get('/skills').json()['skills']
    name = skills[0]['name']
    for enabled in (False, True):
        items = client.post('/skills', json={'name': name, 'enabled': enabled}).json()['skills']
        assert next(s['enabled'] for s in items if s['name'] == name) is enabled
        assert SkillEngine().is_disabled(name) is not enabled
        result = client.post('/mcp/servers', json={'name': 'fixture', 'enabled': enabled})
        assert result.json()['servers'][0]['enabled'] is enabled
        assert 'private-argument' not in result.text
    tools = {t['name']: t['plan'] for t in client.get('/tools').json()['tools']}
    assert tools['bash'] == 'ask' and tools['terminate'] == 'allow'
    for route in ('/skills', '/mcp/servers'):
        assert client.post(route, json={'name': 'does-not-exist', 'enabled': True}).status_code == 404
    monkeypatch.setattr(gui, '_API_KEY', 'required')
    for route in ('/skills', '/mcp/servers', '/workspace/overview'):
        assert client.get(route).status_code == 401
    assert client.post('/sessions/s/messages/1', json={'delete': True}).status_code == 401


def test_message_changes(client, gui):
    sid = client.post('/run/sync', json={'prompt': 'Hi original'}).json()['session_id']
    route = f'/sessions/{sid}/messages'
    user, reply = client.get(route).json()['messages']
    uid, rid = user['id'], reply['id']
    assert client.post(f'/sessions/other/messages/{uid}', json={'delete': True}).status_code == 404
    assert client.post(f'{route}/{rid}', json={'content': 'rewrite'}).status_code == 404
    assert client.post(f'{route}/{uid}', json={'content': '  '}).status_code == 400
    assert client.post(f'{route}/{uid}', json={'content': 'revised'}).is_success
    assert client.post(f'{route}/{rid}', json={'liked': True}).is_success
    user, reply = client.get(route).json()['messages']
    assert user['content'] == 'revised' and reply['liked']
    assert client.post(f'{route}/{rid}', json={'delete': True}).is_success
    assert asyncio.run(gui.db.get_messages(sid)) == [{'role': 'user', 'content': 'revised'}]


def receive(ws, expected):
    while True:
        frame = ws.receive_json()
        if frame['type'] == expected:
            return frame
        assert frame['type'] not in ('agent_done', 'error', 'agent_error'), frame


@pytest.mark.parametrize('answer, result', [('allow', 'approved'), ('deny', 'denied'), ('yes', 'denied')])
def test_socket_approval(client, answer, result):
    with client.websocket_connect('/ws/chat/review') as ws:
        ws.send_json({'prompt': 'Hi REVIEW', 'mode': 'plan', 'interactive': True})
        request = receive(ws, 'permission_request')
        assert 'pwd' in request['text']
        ws.send_json({'type': 'permission_response', 'id': 'wrong', 'answer': 'allow'})
        ws.send_json({'type': 'permission_response', 'id': request['id'], 'answer': answer})
        assert receive(ws, 'permission_closed')['id'] == request['id']
        assert receive(ws, 'agent_done')['output'] == result


def test_tool_block_is_request_scoped(client):
    with client.websocket_connect('/ws/chat/blocked') as ws:
        ws.send_json({'prompt': 'Hi REVIEW', 'blocked_tools': ['bash'], 'interactive': True})
        assert receive(ws, 'agent_done')['output'] == 'denied'
        ws.send_json({'prompt': 'Hi REVIEW', 'interactive': True})
        assert receive(ws, 'agent_done')['output'] == 'approved'


def test_stop_during_approval(client):
    with client.websocket_connect('/ws/chat/review') as ws:
        ws.send_json({'prompt': 'Hi REVIEW', 'mode': 'plan', 'interactive': True})
        receive(ws, 'permission_request')
        assert client.post('/sessions/review/cancel').json()['cancelled']
        receive(ws, 'agent_cancelled')
        ws.send_json({'prompt': 'Hi again'})
        assert receive(ws, 'agent_done')['output'] == 'Reply: Hi again'


def test_gui_browser(gui):
    import threading
    import uvicorn
    pw = pytest.importorskip('playwright.sync_api')
    config = uvicorn.Config(gui.app, host='127.0.0.1', port=0, log_level='error')
    server = uvicorn.Server(config)
    errors = []
    with pw.sync_playwright() as engine, config.bind_socket() as sock:
        try:
            browser = engine.chromium.launch()
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip('Chromium not installed')
            raise
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            page = browser.new_page(permissions=['clipboard-read', 'clipboard-write'])
            page.set_default_timeout(5000)
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.route('https://**', lambda route: route.abort())
            page.goto(f'http://127.0.0.1:{sock.getsockname()[1]}/gui')
            def button(text):
                return page.get_by_role('button', name=text, exact=True)
            page.click('[data-panel=providers]')
            page.fill('#provider-name', 'local-fixture')
            page.fill('#provider-base', 'http://127.0.0.1:9999/v1')
            page.fill('#provider-model', 'model-a')
            page.uncheck('#provider-enabled')
            page.select_option('#provider-thinking', 'true')
            page.fill('#provider-context', '8192')
            button('Save provider').click()
            page.locator('#provider-list').get_by_text('Edit').click()
            assert not page.is_checked('#provider-enabled')
            page.select_option('#provider-thinking', '')
            page.fill('#provider-context', '')
            with page.expect_response(lambda r: r.request.method == 'PUT' and r.url.endswith('/providers/local-fixture')) as response:
                button('Save provider').click()
            profile = response.value.json()['provider']
            assert not profile['enabled'] and profile['thinking_support'] is None and profile['context_limit'] is None
            page.click('[data-panel=workspace]')
            page.select_option('#ws-project', 'alpha')
            button('Visual tasks').click()
            page.locator('#ws-resources').get_by_text('Produce report', exact=True).wait_for()
            button('New visual task').click()
            assert 'Project: alpha' in page.input_value('#chat-input')
            page.click('[data-panel=workspace]')
            button('Artifacts').click()
            button('alpha/artifacts/result.txt').click()
            pw.expect(page.locator('#file-content')).to_have_text('file preview')
            page.click('[data-panel=capabilities]')
            page.click('#panel-capabilities summary')
            button('Block bash').click()
            button('Unblock bash').click()
            button('Enable fixture').click()
            button('Disable fixture').click()
            button('Enable fixture').wait_for()
            skill = page.locator('#cap-skills button').first
            skill.click()
            pw.expect(skill).to_have_text('Enable')
            skill.click()
            pw.expect(skill).to_have_text('Disable')
            page.click('[data-panel=agent]')
            page.select_option('#agent-mode', 'plan')
            page.fill('#chat-input', 'Hi REVIEW')
            button('Send').click()
            button('Deny').click()
            pw.expect(page.locator('.assistant .body')).to_have_text('denied')
            button('Regenerate').click()
            button('Allow once').click()
            pw.expect(page.locator('.assistant .body').last).to_have_text('approved')
            msg = page.locator('.msg.assistant').last
            msg.get_by_text('Copy', exact=True).click()
            pw.expect(msg.locator('.copy')).to_have_text('Copied')
            assert page.evaluate('navigator.clipboard.readText()') == 'approved'
            msg.get_by_text('Like', exact=True).click()
            pw.expect(msg.locator('[aria-pressed=true]')).to_have_count(1)
            page.once('dialog', lambda d: d.accept())
            msg.get_by_text('Delete', exact=True).click()
            pw.expect(page.locator('.msg.assistant')).to_have_count(1)
            button('Edit').last.click()
            page.fill('[aria-label="Edit prompt"]', 'Hi SLOW')
            button('Save').click()
            pw.expect(page.locator('.user .body').last).to_have_text('Hi SLOW')
            button('Retry').last.click()
            button('Stop').click()
            pw.expect(page.locator('#run-status')).to_have_text('interrupted')
            page.set_viewport_size({'width': 390, 'height': 844})
            assert page.locator('#content').evaluate('e => e.scrollWidth <= e.clientWidth')
            assert not errors
        finally:
            browser.close()
            server.should_exit = True
            thread.join(5)
