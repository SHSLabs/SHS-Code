"""Tests for multi-agent routing (AgentRouter, RouteRule, AgentRegistry)."""

import pytest
from app.agent.router import RouteRule, AgentConfig, AgentRegistry


# ── RouteRule matching ─────────────────────────────────────────────────────

def test_route_rule_exact_channel():
    rule = RouteRule(channel="telegram", agent_name="shscode")
    assert rule.matches("telegram", "user1", "chat1") is True
    assert rule.matches("discord", "user1", "chat1") is False


def test_route_rule_user_pattern():
    rule = RouteRule(user_id=r"admin_.*", agent_name="shscode")
    assert rule.matches("telegram", "admin_001", "chat1") is True
    assert rule.matches("telegram", "user_001", "chat1") is False


def test_route_rule_chat_id_pattern():
    rule = RouteRule(chat_id=r"general", agent_name="shscode")
    assert rule.matches("telegram", "user1", "general") is True
    assert rule.matches("telegram", "user1", "random") is False


def test_route_rule_empty_matches_all():
    rule = RouteRule(agent_name="default")
    assert rule.matches("any_platform", "any_user", "any_channel") is True


def test_route_rule_priority():
    rule1 = RouteRule(channel="telegram", agent_name="a", priority=10)
    rule2 = RouteRule(channel="telegram", user_id="admin", agent_name="b", priority=20)
    rules = sorted([rule1, rule2], key=lambda r: r.priority, reverse=True)
    assert rules[0].agent_name == "b"
    assert rules[1].agent_name == "a"


# ── AgentConfig ───────────────────────────────────────────────────────────

def test_agent_config_defaults():
    config = AgentConfig()
    assert config.name == "shscode"
    assert config.class_path == "app.agent.shscode.SHSCode"
    assert config.tools == []
    assert config.sandbox_mode is False


def test_agent_config_custom():
    config = AgentConfig(
        name="coder",
        system_prompt="You are a coder",
        tools=["python_execute", "bash"],
        class_path="app.agent.shscode.SHSCode",
    )
    assert config.name == "coder"
    assert len(config.tools) == 2


# ── AgentRegistry LRU eviction ────────────────────────────────────────────

def test_registry_put_and_get():
    registry = AgentRegistry(cache_size=10, idle_ttl=300)
    registry.put("key-1", "agent-instance-1")
    assert registry.get("key-1") == "agent-instance-1"
    assert registry.get("nonexistent") is None
    assert registry.size == 1


def test_registry_lru_eviction():
    registry = AgentRegistry(cache_size=3, idle_ttl=9999)
    registry.put("a", 1)
    registry.put("b", 2)
    registry.put("c", 3)
    assert registry.size == 3
    # Adding a 4th should evict the oldest
    registry.put("d", 4)
    assert registry.size == 3
    assert registry.get("a") is None  # Evicted
    assert registry.get("d") == 4


def test_lookup_at_capacity_preserves_history():
    registry = AgentRegistry(cache_size=2)
    registry.put('alice', 1)
    registry.put('bob', 2)
    assert registry.get('alice') == 1
    assert registry.get('unknown') is None
    assert registry.size == 2
    registry.put('carol', 3)
    assert registry.get('alice') == 1
    assert registry.get('bob') is None


@pytest.mark.parametrize('routed', [True, False])
async def test_gateway_preserves_busy_agent(routed, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    from app.messaging import gateway
    from app.agent import shscode
    from app.messaging.webchat import WebChatAdapter

    monkeypatch.setattr(gateway, '_CACHE_SIZE', 1)
    gw = gateway.MessagingGateway(use_router=routed)
    if routed:
        gw._router._registry._cache_size = 1
    first = AsyncMock()
    second = AsyncMock()
    started, resume = asyncio.Event(), asyncio.Event()

    async def answer(text):
        started.set()
        await resume.wait()
        return text

    first.run.side_effect = answer
    second.run.return_value = 'second'
    build = Mock(side_effect=[first, second])
    monkeypatch.setattr(shscode, 'SHSCode', build)
    client = WebChatAdapter()
    gw._adapters = [client]
    await client.start(gw._default_handler)
    queue = await client.register_connection('one')
    await client.register_connection('two')
    task = asyncio.create_task(client.receive_from_client('one', 'first'))
    try:
        await asyncio.wait_for(started.wait(), 3)
        await client.receive_from_client('two', 'hi')
        await asyncio.sleep(0)
        first.cleanup.assert_not_awaited()
    finally:
        resume.set()
        await task
    await client.receive_from_client('one', 'again')
    await gw.stop_all()
    assert [queue.get_nowait()['text'] for _ in range(2)] == ['first', 'again']
    assert build.call_count == 2
    first.cleanup.assert_awaited_once()
    second.cleanup.assert_awaited_once()


async def test_adapter_stays_stopped():
    import asyncio
    from app.messaging.gateway import MessagingGateway
    from app.messaging.webchat import WebChatAdapter
    gw = MessagingGateway(use_router=False)
    client = WebChatAdapter()
    gw._adapters = [client]
    await gw.start_all()
    await gw.stop_all()
    await asyncio.sleep(0)
    assert not client._running


def test_server_closes_webhook_gateway(monkeypatch):
    from fastapi.testclient import TestClient
    from unittest.mock import AsyncMock
    from app.server import main, messaging_routes
    gateway = AsyncMock()
    monkeypatch.setattr(messaging_routes, '_gateway', gateway)
    with TestClient(main.app):
        pass
    gateway.stop_all.assert_awaited_once()
    assert messaging_routes._gateway is None


async def test_routing_yaml_applies_prompt_and_tools(tmp_workspace, monkeypatch):
    import sys
    from pathlib import Path
    from app.agent.router import AgentRouter
    from app.config import Config, MCPServerDef
    from app.schema import Message
    from app.agent.shscode import SHSCode
    from app.server import messaging_routes
    script = str(Path(__file__).parent / 'fixtures/mcp_test_server.py')
    server = MCPServerDef(name='local', command=sys.executable, args=[script], transport='stdio')
    monkeypatch.setattr(Config, 'mcp_servers', property(lambda _: [server]))
    monkeypatch.setenv('SHSCODE_HOME', str(tmp_workspace))
    (tmp_workspace / 'config.yaml').write_text('''
agents:
  definitions:
    coder:
      system_prompt: "Focus on Python."
      tools: [python_execute]
  routes:
    - channel: teams
      agent_name: coder
''')
    router = AgentRouter()
    try:
        agent = router.get_agent('teams', 'a', 'room')
        assert isinstance(agent, SHSCode)
        assert agent.system_prompt == 'Focus on Python.'
        assert {tool.name for tool in agent.tools} == {'python_execute', 'terminate'}
        async def answer(messages, **kwargs):
            assert any('Focus on Python.' in (m.content or '') for m in messages)
            assert {tool.name for tool in agent.tools} == {'python_execute', 'terminate'}
            return Message.assistant('as configured')
        monkeypatch.setattr(agent.llm, 'ask_tool', answer)
        assert await agent.run('Hi') == 'as configured'
        other = router.get_agent('discord', 'a', 'room')
        assert other.system_prompt != agent.system_prompt
        assert other.tools.get('memory') is not None
    finally:
        await router.shutdown()
    monkeypatch.setattr(messaging_routes, '_gateway', None)
    gateway = messaging_routes._gw()
    assert gateway._router is not None
    assert gateway._router._resolve_route('teams', 'a', 'room') == 'coder'
    await gateway.stop_all()


@pytest.mark.parametrize('settings', [
    None,
    {'sandbox_mode': True}, {'workspace_dir': 'another-project'},
    {'class_path': 'app.agent.shscode.NoSuchAgent'}, {'extra_config': {'invalid_arg': 1}},
])
async def test_invalid_route_cannot_silently_run_default(settings):
    from app.agent.router import AgentRouter
    router = AgentRouter()
    if settings is not None:
        router._configs['custom'] = AgentConfig(name='custom', **settings)
    router._rules = [RouteRule(agent_name='custom')]
    try:
        with pytest.raises((ValueError, RuntimeError, TypeError, AttributeError)):
            router.get_agent('discord', 'one', 'two')
        assert router._registry.size == 0
    finally:
        await router.shutdown()


def test_registry_remove():
    registry = AgentRegistry()
    registry.put("key-1", "value")
    removed = registry.remove("key-1")
    assert removed == "value"
    assert registry.size == 0
    assert registry.remove("key-1") is None


@pytest.mark.asyncio
async def test_registry_cleanup_all():
    registry = AgentRegistry()
    agent = type("Agent", (), {"cleanup": lambda self: None})()
    registry.put("key-1", agent)
    await registry.cleanup_all()
    assert registry.size == 0


def test_registry_idle_ttl_eviction():
    """Agents idle beyond TTL should be evicted on next access."""
    registry = AgentRegistry(cache_size=10, idle_ttl=0)
    registry.put("key-1", "value")
    # With TTL=0, immediate eviction on next get
    result = registry.get("key-1")
    # The agent should be evicted since TTL is 0
    # (time.monotonic() now > last_active + 0)
    assert result is None


# ── AgentRouter (uses defaults when no config file exists) ────────────────

def test_agent_router_default_config():
    from app.agent.router import AgentRouter
    router = AgentRouter()
    agents = router.list_agents()
    assert "shscode" in agents
    assert len(router.list_routes()) == 0  # No routes by default


def test_agent_router_resolve_route_default():
    from app.agent.router import AgentRouter
    router = AgentRouter()
    # No routes → falls back to "shscode"
    route = router._resolve_route("telegram", "user1", "chat1")
    assert route == "shscode"


def test_agent_router_resolve_route_with_custom_rules():
    from app.agent.router import AgentRouter, RouteRule
    router = AgentRouter()
    router._configs["coder"] = AgentConfig(name="coder")
    router._rules = [
        RouteRule(channel="discord", agent_name="coder", priority=10),
    ]
    route = router._resolve_route("discord", "user1", "chat1")
    assert route == "coder"
