# Multi-Agent Router

**Status:** ✅ Implemented

## Description
Per-channel multi-agent routing with configurable route rules, LRU-cached agent instances, and per-agent customization.

## Configuration
Add to `config.yaml`:
```yaml
agents:
  definitions:
    coder:
      class_path: app.agent.shscode.SHSCode
      system_prompt: "You are a coding specialist..."
      tools: [python_execute, str_replace_editor, bash]
  routes:
    - channel: discord
      agent_name: coder
    - channel: telegram
      user_id: "admin_.*"
      agent_name: shscode
    - chat_id: "general"
      agent_name: shscode
```

## Route Rule Matching
Priority-ordered evaluation. Supports exact string and regex patterns for channel, user_id, and chat_id.

## AgentRegistry
LRU cache (64 agents, 300s idle TTL). Automatic eviction. Session key: `{route}:{platform}:{user_id}:{channel_id}`.

## Integration
`MessagingGateway` uses the router by default, including for webhook messages.
Unmatched messages use the default agent. A nonempty `tools` list limits both
built-in and MCP tools; `terminate` stays available to finish the turn.
Agents share the configured workspace. A different `workspace_dir` or a request
for per-route sandboxing fails setup. Use a separate instance for a different
workspace. Check server logs for the cause of a setup error.
