import asyncio
from unittest.mock import Mock

import pytest

from tests import test_gui_slice8 as fixtures
from tests.test_gui_slice5 import receive

client = fixtures.client
gui = fixtures.gui
page = fixtures.page
button = fixtures.button
OVERRIDE = {'profile_id': 'alternate', 'model': 'model-b', 'thinking_level': 'high'}


@pytest.fixture
def profiles(gui, monkeypatch):
    from app.config import Config
    from app.llm.llm import LLM
    from app.providers import get_providers
    from app.schema import Message

    for name in ['alternate', 'disabled']:
        get_providers().add(name, api_type='openai-compat', base_url='http://127.0.0.1:9999/v1',
                            model='model-a', models=['model-a', 'model-b'], enabled=name != 'disabled',
                            thinking_support=True, api_key='fixture-private-key')

    async def reply(self, messages, **kwargs):
        settings = self._settings
        assert Config.get().llm.model == settings.model
        return Message.assistant(f'{settings.profile_id}/{settings.model}/{settings.thinking_level}')

    monkeypatch.setattr(LLM, 'ask_tool', reply)
    active = Config.get().llm
    return f'{active.profile_id}/{active.model}/{active.thinking_level}'


def test_turn_overrides_and_validation(client, profiles):
    for change in [{'profile_id': 'disabled'}, {'profile_id': ''}, {'profile_id': 'unknown'},
                   {'model': '  '}, {'thinking_level': 'bad'}]:
        assert client.post('/run/sync', json=dict(change, prompt='hello')).status_code == 400
    assert not client.get('/sessions').json()['sessions']
    with client.websocket_connect('/ws/chat/one') as ws:
        receive(ws, 'connected')
        ws.send_json({'prompt': 'hello', 'profile_id': 'unknown'})
        assert 'disabled' in receive(ws, 'error')['message']
        ws.send_json(dict(OVERRIDE, prompt='hello'))
        assert receive(ws, 'agent_done')['output'] == 'alternate/model-b/high'
        ws.send_json({'prompt': 'hello again'})
        assert receive(ws, 'agent_done')['output'] == profiles
    assert client.post('/run/sync', json=dict(OVERRIDE, prompt='hello')).json()['output'] == 'alternate/model-b/high'
    assert client.post('/run/sync', json={'prompt': 'hello'}).json()['output'] == profiles


def test_overlapping_turns_have_distinct_settings(client, gui, profiles, monkeypatch):
    from app.config import Config

    gate = asyncio.Event()

    async def run(self, prompt):
        if prompt == 'first':
            await asyncio.wait_for(gate.wait(), 5)
        else:
            gate.set()
        llm = Config.get().llm
        await gui.manager.send(self.session_id, {'type': 'agent_done', 'output': llm.profile_id})

    monkeypatch.setattr(gui.StreamingSHSCode, 'run', run)
    with client.websocket_connect('/ws/chat/a') as first, client.websocket_connect('/ws/chat/b') as second:
        first.send_json(dict(OVERRIDE, prompt='first', interactive=True))
        first.send_json({'type': 'ping'})
        receive(first, 'pong')
        second.send_json({'prompt': 'second'})
        assert receive(second, 'agent_done')['output'] == Config.get().llm.profile_id
        assert receive(first, 'agent_done')['output'] == 'alternate'


def test_detached_override_arguments(client, profiles, monkeypatch):
    launch = Mock(return_value={})
    monkeypatch.setattr('app.daemon.start_detached_run', launch)
    assert client.post('/run', json=dict(OVERRIDE, prompt='--help', detach=True)).is_success
    args = launch.call_args.args[0]
    assert args[-5:] == ['--provider=alternate', '--model=model-b', '--thinking=high', '--', '--help']
    assert 'fixture-private-key' not in repr(launch.call_args)


def test_override_reset_actions_and_search(page, profiles):
    from playwright.sync_api import expect

    page.keyboard.press('Control+/')
    profile = page.locator('#agent-provider')
    profile.select_option('alternate')
    expect(profile.locator('option[value=disabled]')).to_have_count(0)
    page.fill('#agent-model', 'model-b')
    page.select_option('#agent-thinking', 'high')
    page.fill('#chat-input', 'Hello override')
    button(page, 'Send').click()
    reply = page.locator('.assistant').first
    expect(reply.locator('.body')).to_have_text('alternate/model-b/high')
    for selector in ('#agent-provider', '#agent-model', '#agent-thinking'):
        expect(page.locator(selector)).to_have_value('')
    reply.press('Shift+F10')
    menu = page.get_by_role('dialog', name='Message actions')
    menu.get_by_text('Select', exact=True).click()
    assert page.evaluate('getSelection().toString()') == 'alternate/model-b/high'
    page.evaluate('getSelection().removeAllRanges()')
    reply.click(button='right')
    menu.get_by_text('Regenerate', exact=True).click()
    expect(page.locator('.assistant .body').last).to_have_text(profiles)
    button(page, 'Sessions').click()
    search = page.get_by_label('Search loaded sessions')
    search.fill('missing')
    expect(page.locator('#session-count')).to_have_text('0 of 1 sessions')
    search.fill('OVERRIDE')
    page.locator('#sessions-list button').press('Enter')
    expect(page.locator('#session-messages')).to_contain_text('Hello override')


def test_rejected_override_keeps_draft(page, profiles):
    from playwright.sync_api import expect

    from app.providers import get_providers

    button(page, 'Agent').click()
    page.select_option('#agent-provider', 'alternate')
    get_providers().edit('alternate', enabled=False)
    page.fill('#chat-input', 'Do not lose')
    button(page, 'Send').click()
    expect(page.locator('#run-status')).to_have_text('error')
    expect(page.locator('#chat-input')).to_have_value('Do not lose')
    expect(page.locator('#agent-provider')).to_have_value('alternate')
    button(page, 'Reset turn').click()
    button(page, 'Send').click()
    expect(page.locator('.assistant .body')).to_have_text(profiles)


def test_chat_find_edit_delete_and_protect_draft(page, profiles):
    from playwright.sync_api import expect

    page.keyboard.press('Control+/')
    page.fill('#chat-input', 'look for needle')
    button(page, 'Send').click()
    reply = page.locator('.assistant')
    expect(reply.locator('.body')).to_have_text(profiles)
    page.fill('#chat-input', 'unfinished draft')
    page.once('dialog', lambda dialog: dialog.dismiss())
    button(page, 'Regenerate').click()
    expect(page.locator('#chat-input')).to_have_value('unfinished draft')
    page.keyboard.press('Control+f')
    query = page.get_by_role('searchbox', name='Find in chat')
    expect(query).to_be_focused()
    query.fill('NEEDLE')
    count = page.locator('#chat-count')
    expect(count).to_have_text('1 of 1')
    expect(page.locator('.search-hit .body')).to_have_text('look for needle')
    button(page, 'Edit').click()
    page.get_by_label('Edit prompt').fill(profiles)
    button(page, 'Save').click()
    expect(count).to_have_text('No matches')
    query.fill(profiles)
    expect(count).to_have_text('1 of 2')
    query.press('Enter')
    expect(page.locator('.assistant.search-hit')).to_have_count(1)
    query.press('Shift+Enter')
    expect(count).to_have_text('1 of 2')
    page.once('dialog', lambda dialog: dialog.accept())
    page.locator('.user').get_by_text('Delete', exact=True).click()
    expect(count).to_have_text('1 of 1')
    expect(button(page, 'Regenerate')).to_have_count(0)
    query.press('Escape')
    expect(page.locator('#chat-input')).to_be_focused()
    expect(page.locator('#chat-input')).to_have_value('unfinished draft')
    expect(page.locator('.search-hit')).to_have_count(0)


def test_character_follows_approval_parallel_work_and_stop(page):
    from playwright.sync_api import expect

    page.keyboard.press('Control+/')
    expect(page.locator('#ws-label')).to_have_text('WebSocket connected')
    page.select_option('#agent-mode', 'plan')
    page.fill('#chat-input', 'Hi REVIEW')
    button(page, 'Send').click()
    state = page.locator('#character-state')
    expect(state).to_have_text('Waiting')
    expect(page.locator('#character-cue')).to_have_text('?')
    button(page, 'Deny').click()
    expect(state).to_have_text('Complete')
    page.fill('#chat-input', 'Hi SLOW')
    button(page, 'Send').click()
    expect(state).to_have_text('Thinking')
    page.evaluate('''() => {
      handleEvent({type:'tool_start',tool:'read'});
      handleEvent({type:'tool_start',tool:'search'});
      handleEvent({type:'tool_end',tool:'search',success:true});
    }''')
    expect(state).to_have_text('Working')
    expect(page.locator('#character-detail')).to_have_text('read')
    page.evaluate("handleEvent({type:'tool_end',tool:'read',success:true})")
    expect(state).to_have_text('Thinking')
    page.evaluate("handleEvent({type:'llm_delta',text:'draft'})")
    expect(state).to_have_text('Responding')
    button(page, 'Stop').click()
    expect(state).to_have_text('Partial')
    expect(page.locator('#character-detail')).to_have_text('Run cancelled')


def test_distinct_activity_animations_and_reduced_motion(page):
    from playwright.sync_api import expect

    button(page, 'Agent').click()
    expect(page.locator('#ws-label')).to_have_text('WebSocket connected')
    page.emulate_media(reduced_motion='no-preference')
    names = page.evaluate('''() => Object.keys(CHARACTER_STATES).map(state => {
        setCharacterState(state);
        return getComputedStyle($('character-avatar')).animationName;
    })''')
    assert len(set(names)) == len(names) == 9 and 'none' not in names
    page.emulate_media(reduced_motion='reduce')
    expect(page.locator('#character-avatar')).to_have_css('animation-name', 'none')


@pytest.mark.parametrize('action', ['Deny', 'Allow once', 'Stop pipeline'])
def test_interactive_pipeline(page, action, monkeypatch):
    from playwright.sync_api import expect

    from app.llm.llm import LLM
    from app.schema import Message

    reply = LLM.ask_tool

    async def engineer(self, messages, **kwargs):
        response = await reply(self, messages, **kwargs)
        if response.tool_calls:
            return response
        return Message.assistant(
            f'Permission review complete: the requested working directory check was {response.content}. '
            'The result reflects the tool response for this pipeline, not the separate Agent conversation. '
            'No workspace files were created or modified by the directory check.'
        )

    monkeypatch.setattr(LLM, 'ask_tool', engineer)
    button(page, 'Multi-agent · Team103').click()
    for role in ('product_manager', 'architect', 'qa'):
        page.uncheck(f'#pipeline-roles [value="{role}"]')
    page.fill('#pipeline-goal', 'Hi REVIEW')
    page.click('#pipeline-run')
    expect(page.locator('#pipeline-approvals')).to_contain_text('pwd')
    expect(page.locator('#approvals')).to_be_empty()
    button(page, action).click()
    if action == 'Stop pipeline':
        expect(page.locator('#pipeline-status')).to_have_text('Cancelled')
    else:
        expect(page.locator('#pipeline-diagnostics pre')).to_contain_text('approved' if action == 'Allow once' else 'denied')
    expect(page.locator('#pipeline-approvals')).to_be_empty()
