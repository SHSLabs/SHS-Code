from app.agent.orchestrator import MultiAgentOrchestrator
from app.llm.llm import LLM
from app.schema import Message


async def test_fast_path_failure(tmp_workspace, monkeypatch):
    async def fail(*args, **kwargs):
        raise ValueError('Provider unavailable')
    monkeypatch.setattr(LLM, 'ask_tool', fail)
    orch = MultiAgentOrchestrator()
    try:
        result = await orch.run_pipeline('Hi')
        assert result.verdict == result.stages[0].status == 'error'
        row = await orch.db.latest_session()
        assert row['state'] == 'error'
        assert len(await orch.db.get_session_messages(row['id'])) == 1
    finally:
        orch.db.close()


async def test_small_turn_session(tmp_workspace, monkeypatch):
    async def answer(*args, **kwargs):
        return Message.assistant('A direct reply')
    monkeypatch.setattr(LLM, 'ask_tool', answer)
    orch = MultiAgentOrchestrator()
    try:
        sid = await orch.db.create_session('first')
        result = await orch.run_pipeline('Read README.md', session_id=sid)
        assert result.verdict == 'approved'
        assert len(await orch.db.get_sessions()) == 1
        assert [r['content'] for r in await orch.db.get_session_messages(sid)] == [
            'Read README.md', 'A direct reply']
    finally:
        orch.db.close()


async def test_transitive_skip(tmp_workspace, monkeypatch):
    class Stage:
        async def run(self, text):
            raise RuntimeError('upstream failure')
    orch = MultiAgentOrchestrator(pipeline=['a', 'b', 'c'], deps={'b': ['a'], 'c': ['b']}, timeout=1)
    monkeypatch.setattr(orch, '_build_role', lambda name: Stage())
    try:
        result = await orch.run_pipeline('Build a complex project ' * 10)
        assert not result.timed_out and result.verdict == 'error'
        assert [s.status for s in result.stages] == ['error', 'skipped', 'skipped']
        row = await orch.db.latest_session()
        assert row['state'] == 'error' and row['step_count'] == 1
    finally:
        orch.db.close()


def test_subset_and_error_precedence():
    orch = MultiAgentOrchestrator(pipeline=['qa'])
    try:
        assert orch._topological_sort() == ['qa']
        assert orch._derive_verdict({'qa': 'APPROVED', 'pm': 'ERROR: failed'}, False) == 'error'
        assert orch._derive_verdict({'qa': 'APPROVED? Verdict: REWORK REQUIRED'}, False) == 'rework'
    finally:
        orch.db.close()


async def test_complete_stage_output(tmp_workspace, monkeypatch):
    output = 'x' * 3000 + ' tail'
    class Stage:
        async def run(self, text):
            return output
    orch = MultiAgentOrchestrator(pipeline=['engineer'])
    monkeypatch.setattr(orch, '_build_role', lambda name: Stage())
    try:
        report = await orch.run('Hi')
        assert output in report
        row = await orch.db.latest_session()
        messages = await orch.db.get_session_messages(row['id'])
        assert messages[-1]['content'] == output
    finally:
        orch.db.close()
