import asyncio
import threading

import pytest

from tests import test_gui_slice9 as fixtures

client = fixtures.client
gui = fixtures.gui
page = fixtures.page
REQUEST = {'goal': 'Build a report', 'roles': ['product_manager'], 'mode': 'plan'}
PRD = 'OBJECTIVE\nIN SCOPE\nOUT OF SCOPE\nACCEPTANCE CRITERIA\nTECHNICAL CONSTRAINTS\nPRIORITY ORDER'


@pytest.fixture
def pipeline(gui, monkeypatch):
    from app.llm.llm import LLM

    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    monkeypatch.setattr(LLM, '_limiter', lambda self: None)

    def install(chat):
        backend = type('Provider', (), {'chat': staticmethod(chat)})()
        monkeypatch.setattr(LLM, '_build_backend', lambda self, cfg: backend)

    return install


def test_pipeline_burst_and_rest(client, pipeline):
    streaming = []

    async def reply(messages, tools, on_delta=None):
        streaming.append(bool(on_delta))
        if on_delta:
            for fragment in PRD:
                on_delta(fragment)
        return {'choices': [{'message': {'role': 'assistant', 'content': PRD}}]}

    pipeline(reply)
    with client.websocket_connect(fixtures.PIPELINE, headers=fixtures.KEY) as ws:
        ws.send_json(REQUEST)
        assert ws.receive_json()['status'] == 'running'
        fragments = []
        while (event := ws.receive_json())['type'] == 'delta':
            assert event['role_name'] == 'product_manager'
            fragments.append(event['text'])
        assert ''.join(fragments) == PRD and 1 < len(fragments) < len(PRD)
        assert event['status'] == 'completed' and event['output'] == PRD
        assert ws.receive_json()['pipeline']['stages'][0]['output'] == PRD
    data = client.post('/multi-agent', headers=fixtures.KEY, json=REQUEST).json()
    assert data['result'] and data['pipeline']['stages'][0]['output'] == PRD
    assert streaming == [True, False]


def test_pipeline_cancel_during_generation(client, pipeline):
    cancelled = threading.Event()

    async def reply(messages, tools, on_delta):
        on_delta('first')
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    pipeline(reply)
    with client.websocket_connect(fixtures.PIPELINE, headers=fixtures.KEY) as ws:
        ws.send_json(REQUEST)
        assert ws.receive_json()['status'] == 'running'
        assert ws.receive_json() == {'type': 'delta', 'role_name': 'product_manager', 'text': 'first'}
        ws.send_json({'type': 'cancel'})
        assert ws.receive_json() == {'type': 'cancelled'}
        assert cancelled.is_set()


def test_pipeline_tool_agents_stream_separately(client, gui, monkeypatch):
    from app.llm.llm import LLM
    from app.schema import Message

    async def reply(self, messages, tools, on_delta):
        qa = any('You are a QA engineer.' in (m.content or '') for m in messages)
        on_delta('review' if qa else 'implementation')
        return Message.assistant('Verdict: APPROVED' if qa else 'Saved workspace/report. ' * 10)

    monkeypatch.setattr(LLM, 'ask_tool', reply)
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-key')
    with client.websocket_connect(fixtures.PIPELINE, headers=fixtures.KEY) as ws:
        ws.send_json(dict(REQUEST, roles=['engineer', 'qa']))
        deltas = []
        while (event := ws.receive_json())['type'] != 'complete':
            if event['type'] == 'delta':
                deltas.append((event['role_name'], event['text']))
        assert deltas == [('engineer', 'implementation'), ('qa', 'review')]
        assert event['pipeline']['verdict'] == 'approved'


def test_live_role_preview_replaced_by_final(page, monkeypatch):
    from playwright.sync_api import expect

    from app.llm.llm import LLM
    from app.schema import Message

    release = threading.Event()

    async def reply(self, messages, on_delta):
        on_delta('Draft ')
        on_delta('<b>λ</b>')
        assert await asyncio.to_thread(release.wait, 12)
        return Message.assistant(PRD)

    monkeypatch.setattr(LLM, 'ask', reply)
    page.click('[data-panel=team103]')
    for role in ('architect', 'engineer', 'qa'):
        page.uncheck(f'#pipeline-roles [value="{role}"]')
    page.fill('#pipeline-goal', REQUEST['goal'])
    page.click('#pipeline-run')
    output = page.locator('#pipeline-plan pre')
    try:
        expect(output).to_be_visible()
        expect(output).to_have_text('Draft <b>λ</b>')
        expect(output.locator('b')).to_have_count(0)
        expect(page.locator('#pipeline-status')).to_have_text('Running')
        expect(page.locator('[role=status] #pipeline-live')).to_have_count(0)
    finally:
        release.set()
    expect(output).to_have_text(PRD)
    expect(page.locator('#pipeline-run')).to_be_enabled()
