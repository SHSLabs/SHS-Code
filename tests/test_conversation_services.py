"""Exercise optional conversation services on the desktop and in the ARM64 guest."""
import asyncio
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest


def test_conversation_events_and_cancellation(tmp_path):
    from app.conversation.cancellation_token import CancelledError
    from app.conversation.local_conversation import LocalConversation
    from app.conversation.stuck_detector import StuckDetector
    from app.events.serialization import deserialize, serialize
    from app.events.types import MessageEvent

    local = LocalConversation(event_log_dir=str(tmp_path))
    try:
        message = local.send_message('project context')
        event, = local.get_events()
        assert deserialize(serialize(event)).id == message['event_id']
        replies = [MessageEvent(content=str(i), role='assistant', source='agent') for i in range(8)]
        assert StuckDetector().analyze([event, *replies]).is_stuck
        local.cancellation_token.cancel('end test')
        with pytest.raises(CancelledError):
            local.cancellation_token.raise_if_cancelled()
    finally:
        local.close()


@pytest.mark.asyncio
async def test_remote_conversation_and_fifo():
    websockets = pytest.importorskip('websockets')
    from app.conversation.fifo_lock import AsyncFIFOLock
    from app.conversation.remote_conversation import RemoteConversation
    from app.events.serialization import serialize
    from app.events.types import MessageEvent

    lock = AsyncFIFOLock()
    order = []

    async def take(i):
        async with lock:
            order.append(i)

    async with lock:
        tasks = [asyncio.create_task(take(i)) for i in range(4)]
        await asyncio.sleep(0)
    await asyncio.gather(*tasks)
    assert order == [0, 1, 2, 3]

    async def reply(socket):
        request = json.loads(await socket.recv())
        assert request['message'] == 'hello'
        await socket.send(serialize(MessageEvent(content='received', role='assistant', source='agent')))
        await socket.wait_closed()

    async with websockets.serve(reply, '127.0.0.1', 0) as server:
        port = server.sockets[0].getsockname()[1]
        remote = RemoteConversation(server_url=f'ws://127.0.0.1:{port}')
        responses = asyncio.Queue()
        remote.add_listener(responses.put_nowait)
        try:
            await remote.connect()
            assert remote.is_connected
            assert (await remote.asend_message('hello'))['status'] == 'sent'
            assert (await asyncio.wait_for(responses.get(), timeout=10)).content == 'received'
        finally:
            await remote.disconnect()


def test_model_hooks(monkeypatch):
    from app.context.condenser.llm_summarizing import LLMSummarizingCondenser
    from app.context.condenser.noop import NoOpCondenser
    from app.context.condenser.pipeline import PipelineCondenser
    from app.context.condenser.rolling import RollingCondenser
    from app.context.view import View
    from app.context.view_properties import Event
    from app.llm.llm import LLM
    from app.security.confirmation_policy import ConfirmRisky
    from app.security.ensemble import EnsembleSecurityAnalyzer
    from app.security.llm_analyzer import LLMSecurityAnalyzer
    from app.security.pattern import PatternSecurityAnalyzer
    from app.security.policy_rails import PolicyRailSecurityAnalyzer

    calls, closed = [], []

    class Backend:
        async def chat(self, messages, tools=None, **kwargs):
            assert tools is None
            calls.append(messages[-1]['content'])
            content = 'project summary' if 'context-1' in calls[-1] else '{"risk":"HIGH","reason":"confirm"}'
            return {'choices': [{'message': {'role': 'assistant', 'content': content}}]}

        async def cleanup(self):
            closed.append(True)

    monkeypatch.setattr(LLM, '_build_backend', lambda self, cfg: Backend())
    view = View([Event.system('first'), *(Event.user(f'context-{i}') for i in range(8))])
    pipeline = PipelineCondenser([NoOpCondenser(), RollingCondenser(max_events=2)])
    result = pipeline.apply(view, pipeline.condense(view))
    assert [e.content for e in result] == ['first', 'context-6', 'context-7']

    async def summarize():
        action = LLMSummarizingCondenser(max_events=3).condense(view)
        assert 'project summary' in action.summary

    asyncio.run(summarize())
    analyzer = EnsembleSecurityAnalyzer([PatternSecurityAnalyzer(), PolicyRailSecurityAnalyzer(), LLMSecurityAnalyzer()])
    assessment = analyzer.analyze('review the latest change')
    assert ConfirmRisky().requires_confirmation(assessment).needs_confirmation
    assert len(calls) == len(closed) == 2


def test_schema_migration_round_trip(tmp_path, monkeypatch):
    pytest.importorskip('alembic')
    database = tmp_path / 'migration.sqlite'
    monkeypatch.setenv('SHSCODE_DB_URL', f'sqlite:///{database}')
    root = Path(__file__).resolve().parents[1]
    for args in (['upgrade', 'head'], ['downgrade', 'base']):
        subprocess.run([sys.executable, '-m', 'alembic', '-c', 'app/migrations/alembic.ini', *args],
                       cwd=root, check=True, timeout=120)
        with sqlite3.connect(database) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            assert ('sessions' in tables) == (args[0] == 'upgrade')
