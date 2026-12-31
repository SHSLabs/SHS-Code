from __future__ import annotations

"""
SHS Code HTTP/WebSocket Server
================================
FastAPI backend that exposes the full SHS Code agent engine via:
  • REST API   — session management, history queries, tool introspection
  • WebSocket  — real-time streaming of agent thoughts, tool calls, and outputs
  • API Key    — optional authentication via SHSCODE_API_KEY env var
  • CORS       — configurable via SHSCODE_ALLOWED_ORIGINS env var

Run with:
  python run_server.py
  # or
  uvicorn app.server.main:app --host 0.0.0.0 --port 8765 --reload
"""

import asyncio
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import stat
import subprocess
import tempfile
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from app.git_providers.github_provider import GitHubProvider

from pathlib import Path
from contextlib import aclosing, asynccontextmanager, contextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool, StrictInt

from app.db.session import SessionDB
from app.interaction import Prompt, prompt_client
from app.logger import logger
from app.permissions.gate import AgentMode
from app import env

@asynccontextmanager
async def _lifespan(application: FastAPI):
    """Startup/shutdown lifecycle.

    SHS Code FIX (registry regression): on startup, sessions left 'running'
    by a previous crashed server are recovered to 'interrupted' so the
    registry can never show phantom running sessions; on shutdown, tasks
    still running are cancelled and their sessions closed with the real
    final state instead of staying 'running' forever.
    """
    if not _API_KEY:
        logger.warning(
            "SHSCODE_API_KEY not set — all endpoints are UNAUTHENTICATED. "
            "Set SHSCODE_API_KEY in production."
        )
    # v4.3.0 (mandatory attribution): every git commit made by this server —
    # GUI GitHub panel, terminal panel, agent bash sessions — is attributed
    # to the SHS-Agent profile (author + committer + trailer), enforced
    # by the git shim on PATH + forced env. There is deliberately NO opt-out.
    try:
        from app.git_providers.agent_identity import apply_agent_git_env
        if apply_agent_git_env():
            from app.git_providers.git_shim import shim_active_on_path
            logger.info(
                "[Server] Git identity enforced: SHS-Agent "
                f"(git shim active: {shim_active_on_path()}) — mandatory, "
                "no opt-out")
    except Exception as e:
        logger.warning(f"[Server] Agent git-identity setup failed: {e}")
    logger.info("SHS Code Agent Server started.")
    application.state.shares = {}
    application.state.terminals = {}
    application.state.background_tasks = set()
    application.state.session_tasks = {}   # session_id -> asyncio.Task
    try:
        recovered = await db.recover_stale_sessions(before_ts=_BOOT_TIME)
        if recovered:
            logger.info(
                f"[Server] Recovered {recovered} stale 'running' session(s) "
                "from a previous process -> 'interrupted'."
            )
    except Exception as e:
        logger.warning(f"[Server] Stale-session recovery failed: {e}")
    yield
    application.state.shares.clear()
    from app.server.terminal import shutdown_terminals
    await shutdown_terminals(application.state.terminals)
    from app.server.messaging_routes import shutdown_messaging
    await shutdown_messaging()
    # Cleanup: cancel any still-running background agent tasks AND close
    # their sessions so the registry reflects reality after shutdown.
    bg = getattr(application.state, "background_tasks", set())
    session_tasks = getattr(application.state, "session_tasks", {})
    if bg:
        logger.info(f"[Server] Cancelling {len(bg)} background task(s) on shutdown.")
        for t in list(bg):
            t.cancel()
        import asyncio as _asyncio
        await _asyncio.gather(*bg, return_exceptions=True)
    # Mark sessions whose tasks were cancelled while still 'running'.
    try:
        for sid in list(session_tasks.keys()):
            row = await db.get_session(sid)
            if row and row.get("state") == "running":
                await db.close_session(sid, state="interrupted",
                                       step_count=row.get("step_count") or 0)
    except Exception as e:
        logger.warning(f"[Server] Shutdown session close failed: {e}")
    logger.info("SHS Code Agent Server shut down cleanly.")


_BOOT_TIME = time.time()

app = FastAPI(
    title="SHS Code Agent Server",
    description="Persistent autonomous coding agent engine by SHS Lab (Sazzad Hussain Shobuj)",
    version=__import__("app").__version__,
    lifespan=_lifespan,
)

_raw_origins = env.getenv("ALLOWED_ORIGINS", "")
_allowed_origins: list[str] = (
    [o.strip() for o in _raw_origins.split(",") if o.strip()]
    if _raw_origins
    else []
)

if _allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    # Fix: In production, CORS must not allow all origins by default.
    # Instead, require explicit configuration. We still allow it in dev mode
    # for developer convenience but log a clear warning.
    logger.warning(
        "SHSCODE_ALLOWED_ORIGINS not set — CORS allows all origins. "
        "Set SHSCODE_ALLOWED_ORIGINS in production to restrict access."
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

_API_KEY = env.getenv("API_KEY", "")
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

# Static files directory
_STATIC_DIR = Path(__file__).parent / "static"

# API key authentication


async def require_api_key(key: Optional[str] = Depends(_api_key_header)) -> None:
    if not _API_KEY:
        return
    if key != _API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


class ConnectionManager:
    """v4.0.1 (mission §14/§15): multi-socket session registry.

    The old manager kept ONE socket per session — a second tab/viewer
    silently replaced the first, and the chat endpoint's sockets lived in
    a DIFFERENT registry so they never received agent events at all.
    Now every consumer (GUI, chat, /ws) registers here and every frame
    fans out to ALL sockets watching that session.
    """

    def __init__(self):
        self.active: dict[str, list[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket, session_id: str) -> None:
        await ws.accept()
        async with self._lock:
            self.active.setdefault(session_id, []).append(ws)

    def disconnect_one(self, ws: WebSocket, session_id: str) -> None:
        conns = self.active.get(session_id)
        if conns and ws in conns:
            conns.remove(ws)
            if not conns:
                self.active.pop(session_id, None)

    def disconnect(self, session_id: str) -> None:
        self.active.pop(session_id, None)

    def frame_viewers(self, session_id: str) -> list[WebSocket]:
        return [ws for ws in self.active.get(session_id, []) if getattr(ws.state, 'live_frames', False)]

    async def send(self, session_id: str, data: dict) -> None:
        """Fan a frame out to every socket watching this session."""
        visual = data.get('type') in ('browser_frame', 'browser_screenshot')
        viewers = self.frame_viewers(session_id) if visual else list(self.active.get(session_id, []))
        if not viewers:
            return
        payload = json.dumps(data)
        for ws in viewers:
            try:
                if visual and not ws.state.live_frames:
                    continue
                await ws.send_text(payload)
            except Exception:
                self.disconnect_one(ws, session_id)

    async def broadcast(self, data: dict) -> None:
        payload = json.dumps(data)
        for sid in list(self.active.keys()):
            for ws in list(self.active.get(sid, [])):
                try:
                    await ws.send_text(payload)
                except Exception:
                    self.disconnect_one(ws, sid)


manager = ConnectionManager()
db = SessionDB()

# ─── Canvas & Chat integration ──────────────────────────────────────────

# Canvas chat connection manager (multiple clients per session)
# FIX: Use OrderedDict with max size to prevent unbounded memory growth.
# When sessions exceed the limit, the oldest is evicted.
_MAX_CANVAS_SESSIONS = 256
canvas_chat_manager: OrderedDict = OrderedDict()


class StreamingSHSCode:
    """Wraps SHSCode agent with WebSocket event emission and unified session tracking.

    SHS Code FIX (registry regression): records the agent's REAL final state
    (state / step_count / error) so callers can close the session with
    accurate values; the agent itself is the primary writer (BaseAgent.run
    now always closes sessions, including injected ones).

    v4.0.1 (mission §15 — GUI must not scrape terminal output): while the
    agent runs, the ActivityBus is bridged to the session's WebSocket
    sockets as STRUCTURED event frames — llm_delta (token streaming),
    tool_start/tool_end, plan_created, checkpoint, task lifecycle. The
    frames use an `event` field (type is mirrored for legacy clients).
    """

    # ActivityBus kinds forwarded to sockets (internal → UI-safe set)
    _FORWARDED = {
        "llm_delta", "llm_start", "llm_end",
        "tool_start", "tool_end", "tool_error",
        "step", "plan_created", "checkpoint", "verifying",
        "parallel_tools", "review_phase", "rollback_snapshot",
        "subagent_start", "subagent_end", "blocked", "context_compacted",
        "memory_recall", "rate_limit_wait", "rate_limit_resume",
        "model_switch", "provider_switch", "llm_fallback",
        "task_start", "task_complete", "task_error", "task_partial",
        "browser_provider", "browser_action", "browser_navigation",
        "browser_click", "browser_type", "browser_screenshot", "browser_error",
        "browser_end",
    }

    # v4.0.1: bridges of currently-running streams — lets a bridge decide
    # whether an UNATTRIBUTED event (no session_id) belongs to it. With
    # multiple concurrent runs, unattributed events are dropped rather than
    # cross-delivered to the wrong session's UI.
    _active_bridges: dict[str, object] = {}

    def __init__(self, session_id: str, mode: AgentMode = AgentMode.BUILD, max_steps: Optional[int] = None) -> None:
        self.session_id = session_id
        self.mode = mode
        self.max_steps = max_steps
        self.blocked_tools: frozenset[str] = frozenset()
        self.last_state: str = ""
        self.last_step_count: int = 0
        self.last_error: Optional[str] = None
        self._browser = None
        self._frames: asyncio.Task | None = None

    async def _stream_browser(self) -> None:
        while True:
            viewers = manager.frame_viewers(self.session_id)
            if not viewers:
                await asyncio.sleep(0.25)
                continue
            async with aclosing(self._browser.live_frames()) as frames:
                async for frame in frames:
                    # Restart capture for new viewers even if the page is static.
                    if viewers != manager.frame_viewers(self.session_id):
                        break
                    if frame:
                        await manager.send(self.session_id, {
                            'type': 'browser_frame', 'event': 'browser_frame',
                            'session_id': self.session_id, 'ts': time.time(), **frame,
                        })

    def _activity_bridge(self, kind: str, data: dict) -> None:
        if kind not in self._FORWARDED:
            return
        # session-attributed events must match THIS stream's session
        ev_sid = data.get("session_id") if isinstance(data, dict) else None
        if ev_sid and ev_sid != self.session_id:
            return
        # unattributed events (LLM-layer level) are only safe to forward
        # when a single run is active — otherwise they could belong to any
        # concurrent run and would cross-pollute the wrong UI
        if not ev_sid and len(self._active_bridges) > 1:
            return
        frame = {"event": kind, "type": kind, "session_id": self.session_id,
                 "ts": time.time()}
        frame.update(data if isinstance(data, dict) else {})
        # fire-and-forget: bridge onto the running loop
        try:
            loop = asyncio.get_running_loop()
            if ev_sid == self.session_id and self._browser is not None:
                if kind == 'browser_action' and (self._frames is None or self._frames.done()):
                    self._frames = loop.create_task(self._stream_browser())
                elif kind == 'browser_end' and self._frames:
                    self._frames.cancel()
            loop.create_task(manager.send(self.session_id, frame))
        except RuntimeError:
            pass

    async def run(self, prompt: str, *, agent=None) -> str:
        from app.agent.shscode import SHSCode

        if agent is None:
            from app.canvas import CanvasTool
            agent = SHSCode(mode=self.mode, session_id=self.session_id)
            agent.tools.add(CanvasTool(session_id=self.session_id))
            agent.disabled_mcp_servers = frozenset(disabled_mcp_servers)
            agent.gate.blocked_tools = self.blocked_tools
        if self.max_steps is not None:
            agent._max_steps = self.max_steps
            agent._max_steps_explicit = True
            agent._max_steps_source = 'request'

        from app.tool.browser_use_tool import BrowserUseTool
        browser = agent.tools.get('browser_use') if hasattr(agent, 'tools') else None
        self._browser = browser if isinstance(browser, BrowserUseTool) else None
        original_step = agent.step

        async def patched_step():
            # v4.0.1 fix: BaseAgent.run increments _step_count BEFORE calling
            # step() — the old `+1` double-counted (step_start said 2 on the
            # first step). Report the CURRENT step number.
            step_num = agent._step_count
            await manager.send(self.session_id, {
                "event": "step_start", "type": "step_start",
                "step": step_num, "ts": time.time(),
            })
            result = await original_step()
            if result:
                await manager.send(self.session_id, {
                    "event": "step_output", "type": "step_output",
                    "step": step_num,
                    "content": result[:2000], "ts": time.time(),
                })
            return result

        agent.step = patched_step  # type: ignore

        # v4.0.1: bridge runtime activity to the session sockets
        from app.activity import ActivityBus
        ActivityBus.subscribe(self._activity_bridge)
        self._active_bridges[self.session_id] = self
        try:
            await manager.send(self.session_id, {
                "event": "agent_start", "type": "agent_start",
                "prompt": prompt[:200], "ts": time.time()})
            final = await agent.run(prompt)
            self.last_state = agent.run_status
            self.last_step_count = agent._step_count
            if self.last_state == 'error':
                self.last_error = final
                await manager.send(self.session_id, {
                    'event': 'agent_error', 'type': 'agent_error', 'error': final,
                    'steps': agent._step_count, 'ts': time.time()})
                return final
            await manager.send(self.session_id, {
                "event": "agent_done", "type": "agent_done",
                "output": final,
                "state": self.last_state,
                "finish_reason": getattr(agent, "_finish_reason", ""),
                "steps": agent._step_count,
                "ts": time.time(),
            })
            return final
        except asyncio.CancelledError:
            # Server shutdown / client cancellation — the agent's finally
            # block has already closed the session as 'interrupted'.
            self.last_state = "interrupted"
            self.last_step_count = agent._step_count
            raise
        except Exception as e:
            self.last_state = "error"
            self.last_step_count = agent._step_count
            self.last_error = str(e)
            await manager.send(self.session_id, {
                "event": "agent_error", "type": "agent_error",
                "error": str(e), "ts": time.time(),
            })
            raise
        finally:
            agent.step = original_step
            ActivityBus.unsubscribe(self._activity_bridge)
            self._active_bridges.pop(self.session_id, None)
            if self._frames:
                self._frames.cancel()
                await asyncio.gather(self._frames, return_exceptions=True)
            self._browser = None


class RunRequest(BaseModel):
    prompt: str
    mode: str = "build"
    # v4.3.0: max_steps is USER-CONTROLLED. None (the default) means "use
    # the configured value" (env override > config files > default 30) —
    # the old hardcoded ``= 30`` here silently stomped any configured value
    # on every GUI/API run, which is exactly the bug the user hit: they
    # configured 80, the runtime used 30.
    max_steps: Optional[StrictInt] = None
    session_id: Optional[str] = None   # v4.0.1: continue an existing session
    # v4.3.0: run the task as a DETACHED OS process instead of an in-server
    # asyncio task — survives server restarts and shell/session death.
    detach: bool = False
    profile_id: str | None = None
    model: str | None = None
    thinking_level: str | None = None

    @contextmanager
    def turn_settings(self):
        if self.profile_id is None and self.model is None and self.thinking_level is None:
            yield
            return
        from app.config import Config
        if self.profile_id is not None and not self.profile_id.strip():
            raise HTTPException(400, 'Choose a saved provider profile.')
        if self.model and '\x00' in self.model:
            raise HTTPException(400, 'Invalid model name.')
        try:
            with Config.get().for_task(profile_id=self.profile_id, model=self.model,
                                       thinking_level=self.thinking_level):
                yield
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


class RunResponse(BaseModel):
    session_id: str
    status: str
    output: Optional[str] = None
    run_id: Optional[str] = None      # v4.3.0: detached run registry id
    log_path: Optional[str] = None    # v4.3.0: detached run log


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "version": __import__("app").__version__, "agent": "SHS Code"}


@app.get("/")
async def root():
    return {"message": "SHS Code Agent Server — connect via /ws/<session_id>"}


async def _resolve_run(req: RunRequest, *, create_named=False):
    if not req.prompt.strip():
        raise HTTPException(400, 'No prompt provided')
    if req.mode.lower() not in ('plan', 'build'):
        raise HTTPException(400, 'Mode must be plan or build')
    mode = AgentMode.PLAN if req.mode.lower() == "plan" else AgentMode.BUILD
    mode_str = mode.value
    # v4.3.0: an explicitly supplied max_steps must be a positive integer —
    # reject with 400 instead of silently coercing/falling back.
    if req.max_steps is not None and (not isinstance(req.max_steps, int) or req.max_steps < 1):
        raise HTTPException(status_code=400,
                            detail="max_steps must be an integer >= 1")
    # v4.0.1 (mission §16 — CLI/GUI shared state): an explicit session_id
    # CONTINUES that session (conversation history is re-injected by the
    # agent). Previously POST /run always created a new session — the GUI
    # could not continue a conversation over REST.
    if req.session_id:
        row = await db.get_session(req.session_id)
        if row is None:
            if not create_named:
                raise HTTPException(status_code=404, detail="session not found")
            await db.create_session(req.prompt, mode=mode_str, session_id=req.session_id)
        session_id = req.session_id
    else:
        session_id = await db.create_session(req.prompt, mode=mode_str)  # Fix: use enum value

    current = getattr(app.state, 'session_tasks', {}).get(session_id)
    if current and not current.done():
        raise HTTPException(409, 'A run is already active in this session.')
    return session_id, mode


@app.post("/run", response_model=RunResponse, dependencies=[Depends(require_api_key)])
async def run_agent(req: RunRequest):
    with req.turn_settings():
        session_id, mode = await _resolve_run(req)
        if not req.detach:
            _start_turn(req, session_id, mode)
            return RunResponse(session_id=session_id, status='running')
    # v4.3.0 (lifecycle): a DETACHED run is a double-forked OS process — it
    # survives this server's restart/death, keeps checkpointing to the
    # sessions DB, and is resumable. In-server asyncio tasks (below) die
    # with the process; long autonomous work belongs on the detached path.
    from app.daemon import start_detached_run, new_run_id
    run_id = new_run_id()
    daemon_argv = ["-m", "app", "--session", session_id]
    if req.max_steps is not None:
        daemon_argv += ["--max-steps", str(req.max_steps)]
    for flag, value in [('provider', req.profile_id), ('model', req.model), ('thinking', req.thinking_level)]:
        if value is not None:
            daemon_argv.append(f'--{flag}={value}')
    daemon_argv += ['--', req.prompt]
    try:
        info = start_detached_run(
            daemon_argv, run_id=run_id, session_id=session_id, mode=mode.value,
            prompt=req.prompt, detached_by="server", cwd=os.getcwd())
    except OSError as exc:
        if not req.session_id:
            await db.close_session(session_id, state='error', error=str(exc))
        raise HTTPException(500, str(exc)) from exc
    return RunResponse(session_id=session_id, status="detached",
                       run_id=run_id, log_path=info.get("log_path"))


def _start_turn(req: RunRequest, session_id: str, mode: AgentMode, *, agent=None,
                interactive: Prompt | None = None, blocked_tools: frozenset[str] = frozenset()) -> asyncio.Task:
    """Use one cancellable child per session for HTTP and both sockets."""
    async def _run():
        if interactive is not None:
            prompt_client.set(interactive)
        streamer = StreamingSHSCode(session_id=session_id, mode=mode, max_steps=req.max_steps)
        streamer.blocked_tools = blocked_tools
        try:
            # An embedded REPL can retain the same live agent for slash
            # commands and streaming turns. HTTP clients stay request-scoped.
            output = await streamer.run(req.prompt, **({'agent': agent} if agent is not None else {}))
            return RunResponse(session_id=session_id, status=streamer.last_state, output=output)
        except asyncio.CancelledError:
            row = await db.get_session(session_id)
            if row and row['state'] == 'running':
                await db.close_session(session_id, state='interrupted', step_count=streamer.last_step_count)
            await manager.send(session_id, {'event': 'agent_cancelled', 'type': 'agent_cancelled',
                                            'state': 'interrupted', 'steps': streamer.last_step_count})
            return RunResponse(session_id=session_id, status='interrupted')
        except Exception as e:
            logger.error(f"[Server] Agent run error: {e}")
            if not streamer.last_error:
                await manager.send(session_id, {'event': 'agent_error', 'type': 'agent_error', 'error': str(e)})
            # Defense in depth: the agent closes its session in its own
            # finally, but if anything slipped through, close it now with
            # the real error so the registry never stays 'running'.
            try:
                row = await db.get_session(session_id)
                if row and row.get("state") == "running":
                    await db.close_session(
                        session_id, state="error",
                        step_count=streamer.last_step_count,
                        error=str(e)[:2048])
            except Exception:
                pass
            return RunResponse(session_id=session_id, status='error', output=str(e))

    # Fix: store task reference to prevent GC and lost errors
    task = asyncio.create_task(_run())
    _bg = getattr(app.state, 'background_tasks', set())
    _bg.add(task)
    task.add_done_callback(_bg.discard)
    app.state.background_tasks = _bg
    _st = getattr(app.state, 'session_tasks', {})
    _st[session_id] = task
    def unregister(done):
        if _st.get(session_id) is done:
            _st.pop(session_id, None)
    task.add_done_callback(unregister)
    app.state.session_tasks = _st
    return task


@app.post("/run/sync", response_model=RunResponse, dependencies=[Depends(require_api_key)])
async def run_agent_sync(req: RunRequest):
    if req.detach:
        raise HTTPException(400, 'Use /run for detached runs.')
    with req.turn_settings():
        session_id, mode = await _resolve_run(req)
        turn = _start_turn(req, session_id, mode)
    return await turn


@app.get("/sessions", dependencies=[Depends(require_api_key)])
async def list_sessions(limit: int = 20):
    sessions = await db.get_sessions(limit=limit)
    return {"sessions": sessions}


@app.get("/runs", dependencies=[Depends(require_api_key)])
async def list_detached_runs(limit: int = 25):
    """v4.3.0: detached-run registry + live process liveness (GUI)."""
    from app.daemon import list_runs
    return {"runs": list_runs(limit=limit)}


@app.get("/runs/{run_id}", dependencies=[Depends(require_api_key)])
async def detached_run_detail(run_id: str):
    """v4.3.0: one detached run — registry entry + current session state."""
    from app.daemon import get_run
    info = get_run(run_id)
    if info is None:
        raise HTTPException(status_code=404, detail="run not found")
    sid = info.get("session_id")
    if sid:
        row = await db.get_session(sid)
        if row:
            info["session_state"] = row.get("state")
            info["session_steps"] = row.get("step_count")
    return info


@app.get("/sessions/{session_id}", dependencies=[Depends(require_api_key)])
async def get_session_detail(session_id: str):
    """v4.0.1 (mission §14): single-session detail for the GUI — registry
    row + running-task status + socket viewer count."""
    row = await db.get_session(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="session not found")
    _st = getattr(app.state, "session_tasks", {})
    task = _st.get(session_id)
    return {
        "session": row,
        "running": bool(task and not task.done()),
        "viewers": len(manager.active.get(session_id, [])),
    }


@app.post("/sessions/{session_id}/cancel", dependencies=[Depends(require_api_key)])
async def cancel_session(session_id: str):
    """v4.0.1 (mission §14 — GUI cancellation): cancel a running session.
    The agent's checkpointing already persists state — the run resumes
    from where it stopped."""
    _st = getattr(app.state, "session_tasks", {})
    task = _st.get(session_id)
    if task and not task.done():
        task.cancel()
        return {"cancelled": True, "session_id": session_id}
    return {"cancelled": False, "detail": "no running task for this session"}


@app.get("/tasks", dependencies=[Depends(require_api_key)])
async def list_journal_tasks(limit: int = 30):
    """v4.0.1 (mission §14 — GUI Tasks panel): journal task rows (the
    persisted task lifecycle: in_progress / completed / partial / failed /
    blocked / interrupted)."""
    from app.state import Journal
    try:
        j = Journal.get()
        rows = await j._aquery(
            "SELECT task_id, goal, status, step_count, tool_calls, cwd, "
            "provider, model, created_at, updated_at, blocked_reason "
            "FROM tasks ORDER BY updated_at DESC LIMIT ?", (int(limit),))
        return {"tasks": rows}
    except Exception as e:
        return {"tasks": [], "error": str(e)}


@app.get("/tasks/{task_id}", dependencies=[Depends(require_api_key)])
async def get_journal_task(task_id: str):
    """v4.0.1: task detail + DAG nodes + journal tail for the GUI."""
    from app.state import Journal
    try:
        j = Journal.get()
        task = await j.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        nodes = await j._aquery(
            "SELECT node_id, title, status, priority, depends_on, files, "
            "notes, attempts FROM task_nodes WHERE task_id=?", (task_id,))
        events = await j._aquery(
            "SELECT ts, kind, tool, detail FROM journal WHERE task_id=? "
            "ORDER BY id DESC LIMIT 50", (task_id,))
        return {"task": task, "nodes": nodes, "events": events}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _workspace_path(path: str) -> Path:
    root = Path.cwd().resolve()
    try:
        target = (root / path).resolve()
        parts = target.relative_to(root).parts
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(400, 'path escapes workspace')
    if any(p.startswith('.') and p != '.env.example' for p in parts):
        raise HTTPException(400, 'hidden workspace path')
    return target


@app.get('/workspace/overview', dependencies=[Depends(require_api_key)])
async def workspace_overview(project: str = '.'):
    from app.state import Journal
    root = Path.cwd().resolve()
    folder = _workspace_path(project)
    if not folder.is_dir():
        raise HTTPException(404, 'Project not found')
    rows = await Journal.get()._aquery(
        'SELECT task_id, goal, status, cwd, step_count, files_changed FROM tasks '
        'ORDER BY updated_at DESC LIMIT 100', ())
    tasks, artifacts = [], {}
    recorded = set()
    artifact_limit = 250

    def record(path, task_id=None):
        # Newest task wins, but older tasks referencing the same file still belong to the project.
        if path in recorded:
            return True
        try:
            file = _workspace_path(path)
            if not file.is_relative_to(folder) or not file.is_file():
                return False
            key = file.relative_to(root).as_posix()
            if key not in artifacts and len(artifacts) < artifact_limit:
                artifacts[key] = dict(path=key, size=file.stat().st_size, task_id=task_id)
                recorded.add(path)
            return True
        except (HTTPException, OSError):
            return False

    for row in rows:
        cwd = Path(row.pop('cwd') or root).resolve()
        if not cwd.is_relative_to(root):
            continue
        linked = cwd.is_relative_to(folder)
        for change in json.loads(row.pop('files_changed') or '[]'):
            if linked and len(artifacts) >= artifact_limit:
                break
            if change.get('op') != 'read' and record(cwd / change['path'], row['task_id']):
                linked = True
        if linked:
            tasks.append(row)
    for name in ('artifacts', 'reports', 'outputs', 'workspace'):
        if len(artifacts) >= artifact_limit:
            break
        output = folder / name
        if output.is_dir() and not output.is_symlink():
            for item in sorted(output.iterdir()):
                if len(artifacts) >= artifact_limit:
                    break
                if not item.name.startswith('.') and not item.is_symlink() and item.is_file():
                    record(item)
    return {'tasks': tasks, 'artifacts': list(artifacts.values())}


@app.get("/workspace/files", dependencies=[Depends(require_api_key)])
async def workspace_files(path: str = "."):
    """v4.0.1 (mission §14 — GUI Workspace panel): safe file tree listing.
    Paths are confined to the server's working directory; hidden dirs,
    __pycache__, node_modules and .git are skipped."""
    import os as _os
    root = Path.cwd().resolve()
    target = _workspace_path(path)
    if not target.is_dir():
        raise HTTPException(status_code=404, detail="not a directory")
    _SKIP = {"__pycache__", "node_modules", ".git", ".venv", "venv",
             ".mypy_cache", ".pytest_cache", ".shscode"}
    entries = []
    try:
        for name in sorted(_os.listdir(target))[:500]:
            if name.startswith(".") and name not in (".env.example",):
                continue
            full = target / name
            if full.is_symlink():
                continue
            rel = full.relative_to(root).as_posix()
            try:
                is_dir = _os.path.isdir(full)
                size = 0 if is_dir else _os.path.getsize(full)
            except OSError:
                continue
            if is_dir and name in _SKIP:
                continue
            entries.append({"name": name, "path": rel, "dir": is_dir,
                            "size": size})
        return {"root": root, "path": path, "entries": entries}
    except OSError as e:
        raise HTTPException(status_code=500, detail=str(e))


_EDITOR_BYTES = 200_000
_VERSION_BYTES = 4 * 1024 * 1024


def _literal_workspace_file(path: str) -> Path:
    target = _workspace_path(path)
    if not path or Path(path).is_absolute() or '..' in Path(path).parts or target != Path.cwd() / path:
        raise HTTPException(400, 'Choose a relative workspace file without symlinks.')
    return target


def _read_artifact(target: Path, limit: int) -> tuple[bytes, int]:
    if not target.is_file():
        raise HTTPException(404, 'not a file')
    try:
        with target.open('rb') as f:
            size = os.fstat(f.fileno()).st_size
            if size > _VERSION_BYTES:
                limit = min(limit, _EDITOR_BYTES)
            raw = f.read(min(size, limit) + 1)
        return raw, size
    except OSError as exc:
        raise HTTPException(500, 'Cannot read file.') from exc


def _preview_text(raw: bytes, limit: int) -> str | None:
    import codecs
    if b'\0' in raw:
        return None
    try:
        return codecs.utf_8_decode(raw[:limit], 'strict', len(raw) <= limit)[0]
    except UnicodeDecodeError:
        return None


def _file_preview(path: str, raw: bytes, size: int, limit: int = _EDITOR_BYTES) -> dict:
    truncated = size > limit or len(raw) > limit
    content = _preview_text(raw, limit)
    binary = content is None
    if binary:
        content = f'Binary file · {size} bytes\n{raw[:min(64, limit)].hex(" ")}'
    digest = hashlib.sha256(raw).hexdigest() if len(raw) == size <= _VERSION_BYTES else None
    return dict(path=path, size=size, truncated=truncated, content=content, binary=binary,
                revision=None if binary or truncated else digest, snapshot_revision=digest)


@app.get("/workspace/file", dependencies=[Depends(require_api_key)])
async def workspace_file(path: str, max_bytes: int = _EDITOR_BYTES):
    limit = max(1, min(max_bytes, _EDITOR_BYTES))
    raw, size = _read_artifact(_workspace_path(path), _VERSION_BYTES if limit == _EDITOR_BYTES else limit)
    return _file_preview(path, raw, size, limit)


class WorkspaceEdit(BaseModel):
    path: str
    content: str
    revision: Optional[str]


async def require_workspace_write(request: Request, _: None = Depends(require_api_key)) -> None:
    origin = request.headers.get('origin')
    if (not _API_KEY and origin and origin not in _allowed_origins
            and origin != f'{request.url.scheme}://{request.url.netloc}'):
        raise HTTPException(403, 'Workspace writes require a trusted origin.')


class WorkspaceMove(BaseModel):
    path: str
    directory: str
    folder: StrictBool = False


def _move_folder(source: Path, target: Path):
    import sys
    if target.is_relative_to(source):
        raise HTTPException(400, 'Cannot move a folder into itself or its descendants.')
    pending = [source]
    count = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                count += 1
                if count > 10_000:
                    raise HTTPException(400, 'Folder move limited to 10,000 entries.')
                if entry.name.startswith('.') and entry.name != '.env.example':
                    raise HTTPException(400, 'Cannot move a folder containing hidden items.')
                if os.name == 'nt' and entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise HTTPException(400, 'Cannot move a folder containing Windows reparse points.')
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                elif not entry.is_file(follow_symlinks=False):
                    raise HTTPException(400, 'Cannot move a folder containing links or special files.')

    # Plain POSIX rename can silently replace an empty folder created by another process.
    if os.name == 'nt':
        os.rename(source, target)
        return
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(source), os.fsencode(target)
    if sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        result = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
    elif sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        result = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
    else:
        raise HTTPException(400, 'Exclusive folder moves are not supported on this platform.')
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


@app.post('/workspace/move', dependencies=[Depends(require_workspace_write)])
async def move_workspace_file(req: WorkspaceMove):
    source = _literal_workspace_file(req.path)
    folder = _literal_workspace_file(req.directory)
    if not folder.is_dir() or not (source.is_dir() if req.folder else source.is_file()):
        raise HTTPException(400, 'Choose an existing source and destination folder.')
    target = folder / source.name
    try:
        if req.folder:
            _move_folder(source, target)
        else:
            os.link(source, target, follow_symlinks=False)
            try:
                source.unlink()
            except OSError:
                target.unlink()
                raise
    except FileExistsError as exc:
        raise HTTPException(409, 'An item already exists in that folder.') from exc
    except OSError as exc:
        raise HTTPException(400, 'Cannot move item. Check permissions and filesystem support.') from exc
    return {'path': target.relative_to(Path.cwd()).as_posix()}


class ArtifactSnapshot(BaseModel):
    path: str
    revision: str


class ArtifactRestore(ArtifactSnapshot):
    version: StrictInt


def _checked_content(target: Path, revision: str, *, editor: bool = False) -> bytes:
    raw, size = _read_artifact(target, _EDITOR_BYTES if editor else _VERSION_BYTES)
    if size > _VERSION_BYTES:
        raise HTTPException(413, 'Versions are limited to 4 MiB per file.')
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != revision:
        raise HTTPException(409, 'File changed. Reload before continuing.')
    if editor and (size > _EDITOR_BYTES or _preview_text(raw, _EDITOR_BYTES) is None):
        raise HTTPException(409, 'Cannot edit a binary or truncated preview.')
    return raw


_SHARE_SECONDS = 15 * 60


@dataclass(frozen=True)
class SharedSnapshot:
    path: str
    raw: bytes
    expires: float


async def require_share_owner(request: Request, _: None = Depends(require_workspace_write)):
    if not _API_KEY:
        raise HTTPException(403, 'Set SHSCODE_API_KEY before sharing snapshots.')
    if request.url.scheme != 'https' and request.url.hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise HTTPException(403, 'Sharing requires HTTPS or loopback.')


@app.post('/workspace/shares', dependencies=[Depends(require_share_owner)])
async def create_share(req: ArtifactSnapshot):
    shares = app.state.shares
    if len(shares) >= 16:
        raise HTTPException(409, 'Revoke a link before creating more (limit 16).')
    target = _literal_workspace_file(req.path)
    raw = _checked_content(target, req.revision)
    token = secrets.token_urlsafe(32)
    share_id = hashlib.sha256(token.encode()).hexdigest()
    shares[share_id] = SharedSnapshot(req.path, raw, time.time() + _SHARE_SECONDS)
    asyncio.get_running_loop().call_later(_SHARE_SECONDS, shares.pop, share_id, None)
    return JSONResponse({'token': token, 'id': share_id}, headers={'Cache-Control': 'no-store'})


@app.get('/workspace/shares', dependencies=[Depends(require_share_owner)])
async def list_shares():
    links = [{'id': key, 'path': s.path, 'expires': s.expires}
             for key, s in app.state.shares.items() if s.expires > time.time()]
    return JSONResponse({'links': links}, headers={'Cache-Control': 'no-store'})


@app.delete('/workspace/shares/{share_id}', dependencies=[Depends(require_share_owner)])
async def revoke_share(share_id: str):
    app.state.shares.pop(share_id, None)
    return {'revoked': True}


@app.get('/workspace/shared')
async def shared_snapshot(request: Request):
    # The fragment is sent only in a header, never in a URL or access log.
    token = request.headers.get('x-snapshot-token', '')
    share = app.state.shares.get(hashlib.sha256(token.encode()).hexdigest())
    if not _API_KEY or share is None or share.expires <= time.time():
        raise HTTPException(404, 'Link unavailable.')
    data = _file_preview(Path(share.path).name, share.raw, len(share.raw))
    data['bytes'] = base64.b64encode(share.raw).decode('ascii')
    return JSONResponse(data, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


def _save_version(target: Path, revision: str, raw: bytes, *, tracked_only: bool = False):
    from app.state import Journal
    try:
        Journal.get().snapshot_artifact(target, revision, raw, tracked_only=tracked_only)
    except sqlite3.Error as exc:
        raise HTTPException(500, 'Could not store artifact version.') from exc


@app.post('/workspace/versions', dependencies=[Depends(require_workspace_write)])
async def snapshot_workspace_file(req: ArtifactSnapshot):
    target = _literal_workspace_file(req.path)
    _save_version(target, req.revision, _checked_content(target, req.revision))
    return {'revision': req.revision}


async def _stored_content(target: Path, version: int) -> bytes:
    from app.state import Journal
    rows = await Journal.get().query_sql(
        'SELECT revision,content FROM artifact_versions WHERE path=? AND id=?', (str(target), version))
    if not rows:
        raise HTTPException(404, 'Version not found for this file.')
    raw = rows[0]['content']
    if len(raw) > _VERSION_BYTES or hashlib.sha256(raw).hexdigest() != rows[0]['revision']:
        raise HTTPException(409, 'Stored version failed validation.')
    return raw


@app.get('/workspace/versions', dependencies=[Depends(require_api_key)])
async def workspace_versions(path: str, version: int | None = None):
    from app.state import Journal
    target = _literal_workspace_file(path)
    journal = Journal.get()
    if version is None:
        versions = await journal.query_sql(
            'SELECT id,created_at,revision,length(content) AS size FROM artifact_versions '
            'WHERE path=? ORDER BY id DESC LIMIT 20', (str(target),))
        return {'versions': versions}
    raw = await _stored_content(target, version)
    preview = _file_preview(path, raw, len(raw))
    preview['revision'] = preview['snapshot_revision']
    return preview


def _replace_artifact(target: Path, revision: str, data: bytes, *, editor: bool = False):
    mode = target.stat().st_mode
    if not mode & 0o222 or not os.access(target, os.W_OK):
        raise HTTPException(403, 'File is read-only.')
    f = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(data)
        temp.chmod(stat.S_IMODE(mode) & 0o777)
        current = _checked_content(target, revision, editor=editor)
        outputs = {'artifacts', 'reports', 'outputs', 'workspace'}
        tracked_only = editor and outputs.isdisjoint(target.relative_to(Path.cwd()).parts[:-1])
        _save_version(target, revision, current, tracked_only=tracked_only)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


@app.post('/workspace/versions/restore', dependencies=[Depends(require_workspace_write)])
async def restore_workspace_version(req: ArtifactRestore):
    raw = await _stored_content(_literal_workspace_file(req.path), req.version)
    try:
        _replace_artifact(_literal_workspace_file(req.path), req.revision, raw)
    except OSError as exc:
        raise HTTPException(400, 'Cannot restore version. Check the file and permissions.') from exc
    return _file_preview(req.path, raw, len(raw))


@app.put('/workspace/file', dependencies=[Depends(require_workspace_write)])
async def save_workspace_file(req: WorkspaceEdit):
    target = _literal_workspace_file(req.path)
    data = req.content.encode('utf-8')
    if b'\0' in data or len(data) > _EDITOR_BYTES:
        raise HTTPException(400, 'Save UTF-8 text up to 200,000 bytes.')
    try:
        if req.revision is None:
            with target.open('xb') as f:
                f.write(data)
        else:
            _replace_artifact(target, req.revision, data, editor=True)
        return _file_preview(req.path, data, len(data))
    except FileExistsError as exc:
        raise HTTPException(409, 'File already exists.') from exc
    except OSError as exc:
        raise HTTPException(400, 'Cannot save file. Check the directory and permissions.') from exc


@app.get("/git/status", dependencies=[Depends(require_api_key)])
def git_status(details: bool = False):
    def run(*args):
        try:
            out = subprocess.run(['git', *args], capture_output=True, timeout=10)
            if not out.returncode:
                return out.stdout.decode('utf-8', errors='replace').rstrip('\n')
        except (OSError, subprocess.TimeoutExpired):
            return None

    branch = run('symbolic-ref', '--short', 'HEAD') or run('rev-parse', '--abbrev-ref', 'HEAD')
    if branch is None:
        return {'is_repo': False}
    result = dict(is_repo=True, branch=branch, status=run('status', '--porcelain'),
                  log=run('log', '--oneline', '-10'))
    if details:
        prefix = run('rev-parse', '--show-prefix')
        raw = run('status', '--porcelain', '-z', '--no-renames', '-uall', '--', '.')
        if raw is None or prefix is None:
            raise HTTPException(400, 'Cannot read repository changes.')
        entries = raw.split('\0')[:-1]
        changes = []
        for entry in entries[:500]:
            path = entry[3:].removeprefix(prefix)
            try:
                target = _literal_workspace_file(path)
                editable = not target.is_dir() and '\ufffd' not in path
            except HTTPException:
                editable = False
            changes.append(dict(path=path, index=entry[0], worktree=entry[1], editable=editable))
        result.update(changes=changes, truncated=len(entries) > len(changes))
    return result


class GitIndexRequest(BaseModel):
    path: str
    stage: StrictBool


@app.post('/git/index', dependencies=[Depends(require_workspace_write)])
def git_index(req: GitIndexRequest):
    target = _literal_workspace_file(req.path)
    if target.is_dir() or target == Path.cwd():
        raise HTTPException(400, 'Select an individual file.')

    def run(*args):
        return subprocess.run(['git', '--literal-pathspecs', *args], capture_output=True, timeout=10)

    try:
        if not target.exists():
            # A missing directory is still a recursive pathspec for tracked deletions.
            prefix = run('rev-parse', '--show-prefix').stdout.rstrip(b'\n')
            status = run('status', '--porcelain', '-z', '--no-renames', '--', req.path)
            if status.returncode or status.stdout[3:] != prefix + os.fsencode(req.path) + b'\0':
                raise HTTPException(400, 'Select one deleted file.')
        if req.stage:
            result = run('add', '--', req.path)
        elif run('rev-parse', '--verify', 'HEAD').returncode == 0:
            result = run('restore', '--staged', '--', req.path)
        else:
            result = run('rm', '--cached', '--', req.path)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(400, 'Unable to update the Git index.') from exc
    if result.returncode:
        raise HTTPException(400, result.stderr.decode(errors='replace')[:500])
    return {'path': req.path, 'staged': req.stage}


# ─── Workspace diff-viewer (v4.2.0 — mission follow-up) ────────────────────

_WS_DIFF_MODES = {
    "unstaged": ["diff", "--no-color", "--unified=3"],
    "staged":   ["diff", "--cached", "--no-color", "--unified=3"],
    "head":     ["diff", "HEAD", "--no-color", "--unified=3"],
}


def _parse_unified_diff(raw: str) -> dict:
    """Split a unified diff into per-file sections.

    Returns {path_after: {"diff": str, "additions": int, "deletions": int,
    "binary": bool}}. Paths come from the ``+++ b/<path>`` header lines,
    which is also correct for renames and new/deleted files."""
    files: dict = {}
    current_path = None
    current_lines: list = []
    additions = deletions = 0
    binary = False

    def _flush():
        nonlocal current_path, current_lines, additions, deletions, binary
        if current_path is not None:
            files[current_path] = {
                "diff": "\n".join(current_lines),
                "additions": additions,
                "deletions": deletions,
                "binary": binary,
            }
        current_path, current_lines = None, []
        additions = deletions = 0
        binary = False

    in_hunk = False
    for line in raw.splitlines():
        if line.startswith('diff --git '):
            _flush()
            in_hunk = False
            # Binary and mode-only changes have no +++ header.
            current_path = line.partition(' b/')[2] or None
        elif line.startswith('@@ '):
            in_hunk = True
        elif in_hunk:
            additions += line.startswith('+')
            deletions += line.startswith('-')
        elif line.startswith(('+++ b/', '--- a/')):
            current_path = line[6:].rstrip('\t')
        elif line.startswith(('rename to ', 'copy to ')):
            current_path = line.split(' to ', 1)[1]
        elif line.startswith(('Binary files', 'GIT binary patch')):
            binary = True
        current_lines.append(line)
    _flush()
    return files


@app.get("/workspace/diff", dependencies=[Depends(require_api_key)])
async def workspace_diff(mode: str = "unstaged", max_bytes: int = 200000):
    """v4.2.0 (GUI workspace diff-viewer): structured diff of working-tree
    changes. ``mode`` is ``unstaged`` (default), ``staged``, or ``head``
    (staged + unstaged vs HEAD). Untracked files are included as synthetic
    new-file diffs. Graceful when cwd is not a repository."""
    import subprocess

    if mode not in _WS_DIFF_MODES:
        raise HTTPException(status_code=400,
                            detail="mode must be unstaged|staged|head")

    def _run(cmd) -> str | None:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 timeout=15, cwd=".")
            return out.stdout if out.returncode == 0 else None
        except Exception:
            return None

    branch = _run(["git", "symbolic-ref", "--short", "HEAD"]) or _run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    if branch is None:
        return {"is_repo": False, "branch": "", "files": [],
                "summary": {"files": 0, "additions": 0, "deletions": 0},
                "mode": mode, "truncated": False}
    branch = branch.strip()

    # statuses via porcelain (XY codes) — untracked = "??"
    statuses: dict = {}
    porcelain = _run(['git', 'status', '--porcelain', '-z'])
    if porcelain is not None:
        entries = iter(porcelain.split('\0'))
        for entry in entries:
            if len(entry) >= 4:
                statuses[entry[3:]] = entry[:2].strip()
                if 'R' in entry[:2] or 'C' in entry[:2]:
                    next(entries, None)

    args = _WS_DIFF_MODES[mode]
    if mode == 'head' and not _run(['git', 'rev-parse', '--verify', 'HEAD']):
        # Before the first commit compare the worktree with Git's empty tree.
        empty = _run(['git', 'hash-object', '-t', 'tree', os.devnull])
        if empty:
            args = ['diff', empty.strip(), '--no-color', '--unified=3']
    raw = _run(['git', *args]) or ''
    parsed = _parse_unified_diff(raw)

    # untracked files: synthesize new-file diffs (only for modes that
    # show the working tree; `staged` legitimately excludes them)
    if mode != "staged":
        import os as _os
        for path, st in statuses.items():
            if st != "??":
                continue
            try:
                if _os.path.isdir(path):
                    continue           # untracked directories: not diffable
                if not _os.path.isfile(path) or _os.path.getsize(path) > 100_000:
                    parsed[path] = {"diff": f"diff --git a/{path} b/{path}\n"
                                    f"new file mode 100644\n--- /dev/null\n"
                                    f"+++ b/{path}\n@@ -0,0 +1 @@\n"
                                    "(untracked file — too large to inline)",
                                    "additions": 0, "deletions": 0,
                                    "binary": False}
                    continue
                with open(path, "r", errors="replace") as f:
                    content = f.read(20000)
                lines = content.splitlines()
                body = ''.join(f'+{line}\n' for line in lines)
                parsed[path] = {
                    "diff": (f"diff --git a/{path} b/{path}\n"
                             f"new file mode 100644\n--- /dev/null\n"
                             f"+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n"
                             + body).rstrip("\n"),
                    "additions": len(lines),
                    "deletions": 0, "binary": False}
            except OSError:
                continue

    files = []
    total_add = total_del = 0
    truncated = False
    budget = max_bytes
    for path in sorted(parsed):
        info = parsed[path]
        st = statuses.get(path, "M")
        chunk = info['diff'][:budget]
        budget -= len(chunk)
        truncated = truncated or len(chunk) < len(info['diff'])
        files.append({**info, 'path': path, 'status': st, 'diff': chunk})
        total_add += info['additions']
        total_del += info['deletions']
        if budget <= 0:
            truncated = True
            break

    return {"is_repo": True, "branch": branch, "mode": mode,
            "files": files,
            "summary": {"files": len(files), "additions": total_add,
                        "deletions": total_del},
            "truncated": truncated}


class ProviderProfileRequest(BaseModel):
    name: Optional[str] = None
    display_name: Optional[str] = None
    api_type: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    models: Optional[list[str]] = None
    rpm: Optional[int] = None
    timeout_s: Optional[int] = None
    max_retries: Optional[int] = None
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    enabled: Optional[bool] = None
    thinking_support: Optional[bool] = None
    context_limit: Optional[int] = None


class ProviderSwitchRequest(BaseModel):
    model: Optional[str] = None
    thinking_level: Optional[str] = None


@app.get("/providers", dependencies=[Depends(require_api_key)])
async def list_provider_profiles():
    from app.config import Config
    from app.providers import get_providers
    registry = get_providers()
    active = Config.get().llm
    return {
        'providers': registry.list(masked=True),
        'active_profile': active.profile_id,
        'active_model': active.model,
        'thinking_level': active.thinking_level,
    }


@app.post("/providers", dependencies=[Depends(require_api_key)])
async def add_provider_profile(req: ProviderProfileRequest):
    from app.providers import get_providers
    if not req.name:
        raise HTTPException(400, 'Provider name is required.')
    values = req.model_dump(exclude={'name'}, exclude_unset=True)
    values.setdefault('api_type', 'openai-compat')
    values.setdefault('base_url', '')
    values.setdefault('model', '')
    try:
        get_providers().add(req.name, **values)
        provider = next(item for item in get_providers().list(masked=True)
                        if item['name'] == req.name.strip().lower())
        return {'provider': provider, 'created': True}
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/providers/{name}", dependencies=[Depends(require_api_key)])
async def edit_provider_profile(name: str, req: ProviderProfileRequest):
    from app.providers import get_providers
    values = req.model_dump(exclude={'name'}, exclude_unset=True)
    try:
        get_providers().edit(name, **values)
        provider = next((item for item in get_providers().list(masked=True)
                         if item['name'] == name.strip().lower()), None)
        return {'provider': provider, 'updated': True}
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/providers/{name}", dependencies=[Depends(require_api_key)])
async def delete_provider_profile(name: str):
    from app.config import Config
    from app.providers import get_providers
    if Config.get().llm.profile_id == name.strip().lower():
        raise HTTPException(409, 'Switch away from this provider before removing it.')
    if not get_providers().remove(name):
        raise HTTPException(404, 'Provider not found.')
    return {'deleted': True}


@app.post("/providers/{name}/switch", dependencies=[Depends(require_api_key)])
async def switch_provider_profile(name: str, req: ProviderSwitchRequest):
    from app.config import Config
    from app.llm.llm import LLM
    cfg = Config.get()
    try:
        candidate = cfg.llm_candidate(profile_id=name, model=req.model,
                                      thinking_level=req.thinking_level)
        probe = LLM(cfg=candidate)
    except (ValueError, ImportError, OSError) as exc:
        raise HTTPException(400, str(exc)[:400]) from exc
    try:
        if not cfg.save_llm(candidate=candidate.llm):
            raise HTTPException(500, 'Could not save provider settings.')
        return {'switched': True, 'result': probe.backend_info()}
    finally:
        await probe.cleanup_backend()


@app.post("/providers/{name}/test", dependencies=[Depends(require_api_key)])
async def test_provider_profile(name: str, req: ProviderSwitchRequest = ProviderSwitchRequest()):
    from app.providers import get_providers
    try:
        return await get_providers().test_connection(name, req.model)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/providers/{name}/models", dependencies=[Depends(require_api_key)])
async def list_provider_models(name: str):
    from app.providers import get_providers
    try:
        return {'profile_id': name.strip().lower(), 'models': get_providers().models_for(name)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/config", dependencies=[Depends(require_api_key)])
async def get_config():
    """v4.0.1 (mission §14 — GUI Settings panel): effective configuration.
    Secrets are MASKED — never returned over the wire."""
    from app.config import Config, effective_max_steps
    cfg = Config.get()
    llm = cfg.llm
    masked_key = ""
    if llm.api_key:
        k = llm.api_key
        masked_key = (k[:6] + "…" + k[-4:]) if len(k) > 12 else "****"
    return {
        "provider": llm.provider,
        "model": llm.model,
        "base_url": llm.base_url,
        "api_key": masked_key,
        "max_tokens": llm.max_tokens,
        "temperature": llm.temperature,
        # v4.3.0: the EFFECTIVE max_steps + where it came from, so the GUI
        # shows exactly what the runtime will use (transparency requirement).
        "max_steps": effective_max_steps()[0],
        "max_steps_source": effective_max_steps()[1],
        "token_budget": cfg.token_budget,
        "browser_provider": cfg.browser.provider,
        "browser_fallback_provider": cfg.browser.fallback_provider,
        "version": __import__("app").__version__,
        "server_api_key_enabled": bool(_API_KEY),
    }


# ─── GitHub / SHS-Agent endpoints (mission §17) ──────────────────────────

def _gh() -> "GitHubProvider":
    from app.git_providers.github_provider import GitHubProvider
    return GitHubProvider(repo_dir=os.getcwd())


class GitOpRequest(BaseModel):
    message: Optional[str] = None      # commit message
    branch: Optional[str] = None       # branch name
    paths: Optional[list[str]] = None  # files to add
    staged_only: StrictBool = False
    remote: str = "origin"


class MaxStepsRequest(BaseModel):
    """v4.3.0: user-controlled max_steps default (GUI Settings panel)."""
    value: Optional[StrictInt] = None  # None = remove override (config/default)


@app.post("/config/max-steps", dependencies=[Depends(require_api_key)])
async def set_max_steps(req: MaxStepsRequest):
    """Set (or clear) the default max_steps for FUTURE runs.

    Persists to the active config file (survives restarts) and applies to
    the live server process immediately (new agents read it at creation).
    The user decides the step budget — the runtime must respect it.
    """
    from app.config import Config, effective_max_steps
    if req.value is not None and req.value < 1:
        raise HTTPException(status_code=400,
                            detail="max_steps must be an integer >= 1")
    written = Config.get().save_max_steps(req.value)
    if not written:
        raise HTTPException(500, 'Could not save step settings. Check the active config file.')
    value, source = effective_max_steps()
    return {"max_steps": value, "max_steps_source": source,
            "persisted_to": str(written) if written else None,
            "ok": True}


class PROpRequest(BaseModel):
    repo: str                          # owner/name
    title: str
    body: str = ""
    head: str                          # source branch
    base: str = "main"
    draft: bool = False


@app.get("/github/status", dependencies=[Depends(require_api_key)])
async def github_status():
    """v4.0.1 (mission §17): SHS-Agent identity + auth status +
    local repo state. Never exposes tokens."""
    try:
        st = _gh().status()
        st["local"] = {
            "branch": _gh().current_branch(),
            "dirty": bool(_gh().status_porcelain()),
        }
        return st
    except Exception as e:
        return {"error": str(e)[:300]}


@app.post("/github/commit", dependencies=[Depends(require_api_key)])
async def github_commit(req: GitOpRequest):
    """Commit local changes with SHS-Agent attribution
    (Co-Authored-By trailer)."""
    if not req.message:
        raise HTTPException(status_code=400, detail="message required")
    try:
        return _gh().commit(req.message, add_all=not req.staged_only)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.post("/github/branch", dependencies=[Depends(require_api_key)])
async def github_branch(req: GitOpRequest):
    if not req.branch:
        raise HTTPException(status_code=400, detail="branch required")
    try:
        return _gh().branch(req.branch)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.post("/github/push", dependencies=[Depends(require_api_key)])
async def github_push(req: GitOpRequest):
    try:
        return _gh().push(remote=req.remote, branch=req.branch,
                          set_upstream=True)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.post("/github/pull", dependencies=[Depends(require_api_key)])
async def github_pull(req: GitOpRequest):
    try:
        return _gh().pull(remote=req.remote, branch=req.branch)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.post("/github/stash", dependencies=[Depends(require_api_key)])
async def github_stash(req: GitOpRequest):
    try:
        return _gh().stash(pop=bool(req.branch == "pop"))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.get("/github/diff", dependencies=[Depends(require_api_key)])
async def github_diff(staged: bool = False):
    try:
        return {"diff": _gh().diff(staged=staged)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.get("/github/log", dependencies=[Depends(require_api_key)])
async def github_log(limit: int = 10):
    try:
        return {"commits": _gh().log(limit=limit)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.get("/github/prs", dependencies=[Depends(require_api_key)])
async def github_prs(repo: str, state: str = "open"):
    try:
        prs = _gh().list_prs(repo, state=state)
        for p in prs:
            if hasattr(p.get("state"), "value"):
                p["state"] = p["state"].value
        return {"prs": prs}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.get("/github/issues", dependencies=[Depends(require_api_key)])
async def github_issues(repo: str, state: str = "open"):
    try:
        issues = _gh().list_issues(repo, state=state)
        for i in issues:
            if hasattr(i.get("state"), "value"):
                i["state"] = i["state"].value
        return {"issues": issues}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.post("/github/pr", dependencies=[Depends(require_api_key)])
async def github_create_pr(req: PROpRequest):
    try:
        return _gh().create_pr(req.repo, req.title,
                               req.body or "Created with SHS-Code",
                               req.head, req.base, draft=req.draft)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


# ─── Terminal / QA / Memory / Logs endpoints (GUI panels, mission §14) ────

class TerminalRequest(BaseModel):
    command: str
    timeout: int = 30
    cwd: str = '.'


def _trusted_gui_peer(ws: WebSocket) -> bool:
    origin = ws.headers.get('origin')
    scheme = 'https' if ws.url.scheme == 'wss' else 'http'
    if origin is not None and origin != f'{scheme}://{ws.url.netloc}':
        return False
    return bool(_API_KEY or (ws.url.hostname in ('localhost', '127.0.0.1', '::1')
                             and ws.client and ws.client.host in ('127.0.0.1', '::1')))


async def _gui_socket(ws: WebSocket) -> bool:
    if not _trusted_gui_peer(ws):
        await ws.close(code=1008)
        return False
    if not await _auth_ws(ws):
        await ws.close(code=4001)
        return False
    await ws.accept()
    return True


@app.websocket('/ws/terminal/pty')
async def terminal_socket(ws: WebSocket):
    from app.server.terminal import run_terminal

    if not await _gui_socket(ws):
        return
    try:
        try:
            frame = await ws.receive_json()
            if not isinstance(frame, dict) or not isinstance(frame.get('cwd', '.'), str):
                raise TypeError('Invalid terminal request.')
            cwd = _workspace_path(frame.get('cwd', '.'))
            if not cwd.is_dir():
                raise ValueError('Select a workspace directory.')
            await run_terminal(ws, cwd, frame)
        except (KeyError, TypeError):
            await ws.send_json({'type': 'error', 'message': 'Expected a JSON terminal event.'})
        except (HTTPException, ValueError, OSError) as exc:
            message = exc.detail if isinstance(exc, HTTPException) else str(exc)
            await ws.send_json({'type': 'error', 'message': message[:300]})
        await ws.close()
    except WebSocketDisconnect:
        pass


@app.post("/terminal/exec", dependencies=[Depends(require_api_key)])
async def terminal_exec(req: TerminalRequest):
    if not req.command.strip():
        raise HTTPException(status_code=400, detail="command required")
    cwd = _workspace_path(req.cwd)
    if not cwd.is_dir():
        raise HTTPException(400, 'Select a workspace directory.')
    try:
        proc = await asyncio.to_thread(
            subprocess.run, req.command, shell=True,
            capture_output=True, text=True, errors='replace', timeout=max(1, min(req.timeout, 120)),
            cwd=cwd)
        return {
            "returncode": proc.returncode,
            "truncated": len(proc.stdout) > 20000 or len(proc.stderr) > 8000,
            "stdout": proc.stdout[:20000],
            "stderr": proc.stderr[:8000],
        }
    except Exception as e:
        return {"returncode": -1, "stdout": "", "stderr": str(e)[:500]}


class QARequest(BaseModel):
    kinds: Optional[list[str]] = None
    changed_files: Optional[list[str]] = None


@app.post("/qa/verify", dependencies=[Depends(require_api_key)])
async def qa_verify(req: QARequest):
    """v4.0.1 (mission §14 — GUI QA panel): run the project-aware
    VerificationEngine (build/test/lint/typecheck)."""
    from app.verification import VerificationEngine
    try:
        engine = VerificationEngine()
        report = await engine.verify(kinds=req.kinds,
                                     changed_files=req.changed_files or [])
        return {"report": report}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:400])


@app.get("/memory", dependencies=[Depends(require_api_key)])
async def memory_view():
    """v4.0.1 (mission §14 — GUI Memory panel): MEMORY.md / USER.md +
    long-term memory stats + recent entries."""
    from app.tool import memory_tool as mt
    from app.memory.long_term import LongTermMemory
    out: dict = {}
    for label, path in (("memory_md", mt._memory_file()),
                        ("user_md", mt._user_file())):
        try:
            out[label] = {
                "path": str(path),
                "content": path.read_text(errors="replace")[:20000]
                           if path.exists() else "",
            }
        except Exception as e:
            out[label] = {"path": str(path), "content": "", "error": str(e)}
    try:
        ltm = LongTermMemory()
        try:
            out['long_term'] = {'count': await ltm.count(), 'recent': await ltm.get_recent(10)}
        finally:
            ltm.close()
    except Exception as e:
        out["long_term"] = {"count": 0, "recent": [], "error": str(e)[:200]}
    return out


@app.get("/logs/recent", dependencies=[Depends(require_api_key)])
async def logs_recent(lines: int = 80):
    """v4.0.1 (mission §14 — GUI Logs panel): tail of the newest log file.
    Logs are SEPARATE from the user conversation by design (mission §14)."""
    from app.logger import _LOG_DIR
    try:
        logs = sorted(_LOG_DIR.glob("*.log"), key=lambda p: p.stat().st_mtime)
        if not logs:
            return {"file": None, "lines": []}
        newest = logs[-1]
        with open(newest, "r", errors="replace") as f:
            all_lines = f.readlines()
        return {"file": str(newest), "lines": [l.rstrip() for l in all_lines[-lines:]]}
    except Exception as e:
        return {"file": None, "lines": [], "error": str(e)[:200]}


class ModelSwitchRequest(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None


@app.post("/settings/model", dependencies=[Depends(require_api_key)])
async def switch_model(req: ModelSwitchRequest):
    """v4.0.1 (mission §14 — GUI Settings panel): switch the LLM backend.
    Persisted via Config.save_llm (0600); affects agents created after the
    switch (in-flight runs keep their backend — context is never destroyed)."""
    from app.config import Config
    from app.llm.llm import LLM
    cfg = Config.get()
    changes = {k: v.strip() for k, v in req.model_dump(exclude_none=True).items() if v.strip()}
    if not changes:
        raise HTTPException(400, 'Supply a model or provider setting.')
    candidate = cfg.llm_candidate(**changes)
    try:
        probe = LLM(cfg=candidate)
    except (ValueError, ImportError, OSError) as exc:
        raise HTTPException(400, str(exc)[:400]) from exc
    try:
        if not cfg.save_llm(candidate=candidate.llm):
            raise HTTPException(500, 'Could not save model settings. Check the active config file.')
        return {'switched': True, 'result': probe.backend_info()}
    finally:
        await probe.cleanup_backend()


@app.get("/sessions/{session_id}/messages", dependencies=[Depends(require_api_key)])
async def get_messages(session_id: str):
    msgs = await db.get_session_messages(session_id)
    return {"session_id": session_id, "messages": msgs}


class MessageChange(BaseModel):
    content: str | None = None
    liked: StrictBool | None = None
    delete: StrictBool = False


@app.post('/sessions/{session_id}/messages/{message_id}', dependencies=[Depends(require_api_key)])
async def change_message(session_id: str, message_id: int, req: MessageChange):
    if sum((req.content is not None, req.liked is not None, req.delete)) != 1:
        raise HTTPException(400, 'Choose one action')
    if req.content is not None:
        from app.agent.identity_guard import sanitize_user_message
        if not req.content.strip() or sanitize_user_message(req.content) != req.content:
            raise HTTPException(400, 'Enter nonempty text without role markers')
    task = getattr(app.state, 'session_tasks', {}).get(session_id)
    if task and not task.done():
        raise HTTPException(409, 'Wait for the current run to finish')
    if not await db.change_message(session_id, message_id, content=req.content, liked=req.liked, delete=req.delete):
        raise HTTPException(404, 'No matching editable message')
    return {'ok': True}


@app.get("/sessions/{session_id}/tool_calls", dependencies=[Depends(require_api_key)])
async def get_tool_calls(session_id: str):
    calls = await db.get_session_tool_calls(session_id)
    return {"session_id": session_id, "tool_calls": calls}


disabled_mcp_servers: set[str] = set()


class CapabilityToggle(BaseModel):
    name: str
    enabled: StrictBool


@app.get('/skills', dependencies=[Depends(require_api_key)])
async def skills():
    from app.skills.skill_engine import get_skill_engine
    engine = get_skill_engine()
    return {'skills': [dict(name=s.name, description=s.description, level=s.level,
                            enabled=not engine.is_disabled(s.name))
                       for s in engine.list_skills(include_disabled=True)]}


@app.post('/skills', dependencies=[Depends(require_api_key)])
async def toggle_skill(req: CapabilityToggle):
    from app.skills.skill_engine import get_skill_engine
    engine = get_skill_engine()
    if not engine.set_disabled(req.name, not req.enabled):
        raise HTTPException(404, 'Unknown skill')
    engine.reload()
    if engine.is_disabled(req.name) == req.enabled:
        raise HTTPException(500, 'Could not save skill settings')
    return await skills()


@app.get('/mcp/servers', dependencies=[Depends(require_api_key)])
async def mcp_servers():
    from app.config import Config
    return {'servers': [dict(name=s.name, transport=s.transport, enabled=s.name not in disabled_mcp_servers)
                        for s in Config.get().mcp_servers]}


@app.post('/mcp/servers', dependencies=[Depends(require_api_key)])
async def toggle_mcp(req: CapabilityToggle):
    from app.config import Config
    if not any(s.name == req.name for s in Config.get().mcp_servers):
        raise HTTPException(404, 'Unknown MCP server')
    if req.enabled:
        disabled_mcp_servers.discard(req.name)
    else:
        disabled_mcp_servers.add(req.name)
    return await mcp_servers()


@app.get("/tools")
async def list_tools():
    from app.agent.shscode import SHSCode
    from app.canvas import CanvasTool
    tools = SHSCode.builtin_tools()
    tools.add(CanvasTool())
    try:
        schemas = tools.to_openai_schemas()
        from app.permissions.gate import PermissionGate
        gate = PermissionGate(AgentMode.PLAN)
        return {'tools': [dict(name=f['name'], description=f['description'],
                               plan=gate.check_tool(f['name'], {}).value)
                          for f in (s['function'] for s in schemas)]}
    finally:
        await tools.cleanup_all()


def _socket_prompt(msg: dict) -> str:
    prompt = msg.get('prompt', '')
    files = msg.get('files', [])
    if not isinstance(prompt, str) or not isinstance(files, list):
        raise ValueError('Expected prompt text and a list of attachments.')
    parts = [prompt.strip()] if prompt.strip() else []
    remaining = 64 * 1024
    for file in files:
        if not isinstance(file, dict) or not isinstance(file.get('data'), str):
            raise ValueError('Invalid attachment.')
        name = file.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 255:
            raise ValueError('Invalid attachment name.')
        if len(file['data']) > 4 * ((remaining + 2) // 3):
            raise ValueError('Attach up to 64 KiB of UTF-8 text in total.')
        try:
            raw = base64.b64decode(file['data'], validate=True)
            text = raw.decode('utf-8')
        except ValueError as exc:
            raise ValueError('Attachments must be UTF-8 text files.') from exc
        remaining -= len(raw)
        if not text or '\0' in text or remaining < 0:
            raise ValueError('Attach nonempty UTF-8 text files up to 64 KiB total.')
        parts.append(f'Attached file: {name}\n{text}')
    return '\n\n'.join(parts)


async def _socket_turns(websocket: WebSocket, session_id: str):
    from app.server.approvals import SocketPrompts
    prompts = SocketPrompts(websocket)
    try:
        await _read_turns(websocket, session_id, prompts)
    finally:
        prompts.close()


async def _read_turns(websocket: WebSocket, session_id: str, prompts):
    await websocket.send_json({'type': 'connected', 'session_id': session_id,
                               'message': 'SHS Code ready. Send a prompt to start.'})
    while True:
        frame = await websocket.receive()
        if frame['type'] == 'websocket.disconnect':
            return
        try:
            msg = json.loads(frame.get('text') or '')
            if not isinstance(msg, dict):
                raise ValueError('Expected a JSON object.')
            if msg.get('type') == 'browser_frames':
                websocket.state.live_frames = (msg.get('enabled') is True and _trusted_gui_peer(websocket))
                continue
            if msg.get('type') == 'permission_response':
                prompts.resolve(msg)
                continue
            if msg.get('type') == 'ping':
                await websocket.send_json({'type': 'pong'})
                continue
            blocked = msg.get('blocked_tools', [])
            if not isinstance(blocked, list) or not all(isinstance(name, str) for name in blocked):
                raise ValueError('Expected a list of blocked tool names')
            limit = msg.get('max_steps')
            if isinstance(limit, str) and limit.isdecimal():
                limit = int(limit)
            if limit is not None and (type(limit) is not int or limit < 1):
                raise ValueError('max_steps must be an integer >= 1')
            req = RunRequest(prompt=_socket_prompt(msg), mode=msg.get('mode', 'build'),
                             session_id=session_id, max_steps=limit, profile_id=msg.get('profile_id'),
                             model=msg.get('model'), thinking_level=msg.get('thinking_level'))
            interactive = msg.get('interactive') is True
            # create_task inherits the scoped config; the socket must not keep it for later turns.
            with req.turn_settings():
                sid, mode = await _resolve_run(req, create_named=True)
                turn = _start_turn(req, sid, mode, interactive=prompts.ask if interactive else None,
                                   blocked_tools=frozenset(blocked))
        except (ValueError, HTTPException) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            await websocket.send_json({'type': 'error', 'message': detail[:300]})
            continue
        if not interactive:
            await turn


@app.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    if _API_KEY:
        token = (
            websocket.query_params.get("api_key")
            or websocket.headers.get("x-api-key", "")
        )
        if token != _API_KEY:
            await websocket.close(code=4001)
            return

    await manager.connect(websocket, session_id)
    logger.info(f"[Server] WebSocket connected: {session_id}")
    try:
        await _socket_turns(websocket, session_id)
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect_one(websocket, session_id)
        logger.info(f"[Server] WebSocket disconnected: {session_id}")


class MultiAgentRequest(BaseModel):
    goal: str
    mode: str = "build"
    roles: Optional[list[str]] = None
    interactive: StrictBool = False


@app.post("/multi-agent", dependencies=[Depends(require_api_key)])
async def run_multi_agent(req: MultiAgentRequest):
    result = await _run_pipeline(req.goal, req.mode, pipeline=req.roles)
    return {'result': result.to_summary(), 'pipeline': result}


async def _run_pipeline(goal: str, mode: str, **options):
    from app.agent.orchestrator import MultiAgentOrchestrator
    from app.exceptions import OrchestratorError

    if not goal.strip() or mode.lower() not in ('build', 'plan'):
        raise HTTPException(400, 'Provide a goal and select build or plan mode.')
    agent_mode = AgentMode.PLAN if mode.lower() == 'plan' else AgentMode.BUILD
    try:
        orchestrator = MultiAgentOrchestrator(mode=agent_mode, **options)
        try:
            return await orchestrator.run_pipeline(goal)
        finally:
            orchestrator.db.close()
    except OrchestratorError as exc:
        raise HTTPException(400, str(exc)) from exc


async def _stream_pipeline(ws: WebSocket, req: MultiAgentRequest):
    events = asyncio.Queue()
    pending = {}

    def delta(role, text):
        if not text:
            return
        # Coalesce bursts behind a slow socket without dropping the final report.
        if role in pending:
            pending[role].append(text)
        elif events.qsize() >= 64:
            pending[role] = [text]
            events.put_nowait({'type': 'delta', 'role_name': role})
        else:
            events.put_nowait({'type': 'delta', 'role_name': role, 'text': text})

    def stage(status):
        def publish(role, output=''):
            events.put_nowait({'type': 'stage', 'role_name': role, 'status': status, 'output': output})
        return publish

    async def produce():
        try:
            result = await _run_pipeline(
                req.goal, req.mode, pipeline=req.roles, on_stage_delta=delta,
                on_stage_start=stage('running'), on_stage_complete=stage('completed'),
                on_stage_error=stage('error'), on_stage_skipped=stage('skipped'))
            events.put_nowait({'type': 'complete', 'pipeline': result.model_dump()})
        except HTTPException as exc:
            events.put_nowait({'type': 'error', 'message': exc.detail})
        except Exception:  # noqa: BLE001 - finish the stream even on unexpected provider failures
            logger.exception('Pipeline execution failed')
            events.put_nowait({'type': 'error', 'message': 'Pipeline execution failed.'})

    run = asyncio.create_task(produce())
    try:
        while True:
            event = await events.get()
            if event['type'] == 'delta' and 'text' not in event:
                event['text'] = ''.join(pending.pop(event['role_name']))
            await ws.send_json(event)
            if event['type'] in ('complete', 'error'):
                return
    finally:
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)


@app.websocket('/ws/multi-agent/run')
async def pipeline_socket(ws: WebSocket):
    if not await _gui_socket(ws):
        return
    try:
        try:
            req = MultiAgentRequest.model_validate(await ws.receive_json())
            if not req.roles or 'mode' not in req.model_fields_set:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            await ws.send_json({'type': 'error', 'message': 'Provide goal, roles and mode.'})
            await ws.close()
            return

        from app.server.approvals import SocketPrompts
        prompts = SocketPrompts(ws)

        async def read_control():
            while True:
                frame = await ws.receive_json()
                if not req.interactive or not isinstance(frame, dict) or frame.get('type') != 'permission_response':
                    return frame
                prompts.resolve(frame)

        async def run_stream():
            if req.interactive:
                prompt_client.set(prompts.ask)
            await _stream_pipeline(ws, req)

        stream = asyncio.create_task(run_stream())
        control = asyncio.create_task(read_control())
        try:
            done, _ = await asyncio.wait((stream, control), return_when=asyncio.FIRST_COMPLETED)
        finally:
            prompts.close()
            stream.cancel()
            control.cancel()
            await asyncio.gather(stream, control, return_exceptions=True)
        if stream in done:
            stream.result()
        else:
            try:
                cancel = control.result() == {'type': 'cancel'}
            except (KeyError, ValueError, TypeError):
                cancel = False
            await ws.send_json({'type': 'cancelled'} if cancel else {
                'type': 'error', 'message': 'Unexpected control event.'})
        await ws.close()
    except WebSocketDisconnect:
        pass


class Team103Request(BaseModel):
    goal: str
    max_workers: int = 100


@app.post("/team103", dependencies=[Depends(require_api_key)])
async def run_team103(req: Team103Request):
    """v4.0.1: Team103 production entry over HTTP (was test-only wiring).

    Runs the 103-worker execution layer: 1 PM + 1 Architect + up to 100
    coroutine engineers + 1 QA gate. Workers share one LLM engine — they
    are NOT 103 independent model instances.
    """
    from app.v4.wiring import run_team103 as _run
    try:
        report = await _run(req.goal, max_workers=req.max_workers)
    except Exception as e:
        return {"ok": False, "error": str(e)[:500]}
    stats = getattr(report, "stats", {}) or {}
    return {
        "ok": True,
        "team_id": report.team_id,
        "merged_files": list(report.merged_files),
        "conflicts": dict(report.conflicts),
        "unresolved": [u for w in report.worker_results for u in w.unresolved],
        "avg_confidence": float(stats.get("avg_confidence", 0.0) or 0.0),
        "qa_passed": bool(report.qa_passed),
        "qa_detail": report.qa_detail,
        "duration_s": report.duration_s,
        "peak_concurrency": report.peak_concurrency,
        "pm_tasks": stats.get("pm_tasks"),
    }


# ─── Static file serving & HTML pages ─────────────────────────────────────

# Mount static files (must come before catch-all routes)
if _STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# ─── Webhook router ─────────────────────────────────────────────────────────
from app.server.webhook_router import router as webhook_router
from app.server.messaging_routes import router as messaging_router
from app import env
app.include_router(webhook_router)
app.include_router(messaging_router)
try:
    from app.secrets.router import router as secrets_router
    app.include_router(secrets_router)
except Exception as _e:
    pass  # secrets store optional; endpoints unavailable if import fails


@app.get("/chat", response_class=HTMLResponse)
async def chat_page():
    """Serve the built-in web chat interface."""
    chat_html = _STATIC_DIR / "chat.html"
    if chat_html.is_file():
        return HTMLResponse(content=chat_html.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>SHS Code WebChat</h1><p>chat.html not found.</p>")


@app.get("/gui", response_class=HTMLResponse)
async def gui_page():
    """v4.0.1 (mission §13/§14): the full SHS-Code GUI — a single-page app
    sitting on the SAME Python runtime the CLI uses (REST + structured
    WebSocket events; zero business logic duplicated client-side)."""
    gui_html = _STATIC_DIR / "gui.html"
    if gui_html.is_file():
        return HTMLResponse(content=gui_html.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>SHS Code GUI</h1><p>gui.html not found.</p>")


@app.get("/gui/status")
async def gui_status_check():
    # (kept distinct from the panel routes; trivial presence probe)
    return {"gui": True}


@app.get("/canvas", response_class=HTMLResponse)
async def canvas_page(session: str = "default"):
    """Serve the canvas viewer page."""
    canvas_html = _STATIC_DIR / "canvas.html"
    if canvas_html.is_file():
        return HTMLResponse(content=canvas_html.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>SHS Code Canvas</h1><p>canvas.html not found.</p>")


# ─── Chat WebSocket endpoint ─────────────────────────────────────────────

async def _auth_ws(websocket: WebSocket) -> bool:
    """Check WebSocket authentication. Returns True if authorized."""
    if not _API_KEY:
        return True
    token = (
        websocket.query_params.get("api_key")
        or websocket.headers.get("x-api-key", "")
    )
    return token == _API_KEY


@app.websocket("/ws/chat/{session_id}")
async def chat_websocket_endpoint(websocket: WebSocket, session_id: str):
    """WebSocket endpoint for the built-in web chat client.

    v4.0.1 (critical wiring fix): this endpoint used to register its
    sockets ONLY in canvas_chat_manager while StreamingSHSCode emits
    through the main `manager` — the shipped chat UI therefore never
    received step/agent events. Sockets now register in BOTH registries:
    the main manager delivers the structured agent event stream, the
    canvas registry keeps viewer bookkeeping.
    """
    if not await _auth_ws(websocket):
        await websocket.close(code=4001)
        return

    await websocket.accept()

    websocket.state.live_frames = (websocket.query_params.get('frames') == '1'
                                   and _trusted_gui_peer(websocket))
    # Register connection — main manager for agent events (v4.0.1 fix)
    manager.active.setdefault(session_id, []).append(websocket)
    # plus the canvas viewer registry (existing behaviour)
    if session_id not in canvas_chat_manager:
        # FIX: Enforce max sessions to prevent unbounded memory growth
        while len(canvas_chat_manager) >= _MAX_CANVAS_SESSIONS:
            oldest_sid, oldest_conns = canvas_chat_manager.popitem(last=False)
            for old_ws in oldest_conns:
                try:
                    await old_ws.close()
                except Exception:
                    pass
        canvas_chat_manager[session_id] = []
    canvas_chat_manager[session_id].append(websocket)

    logger.info("[Server] Chat WebSocket connected: %s", session_id)

    try:
        await _socket_turns(websocket, session_id)
    except WebSocketDisconnect:
        logger.info("[Server] Chat WebSocket disconnected: %s", session_id)
    finally:
        manager.disconnect_one(websocket, session_id)   # v4.0.1 fix
        conns = canvas_chat_manager.get(session_id, [])
        if websocket in conns:
            conns.remove(websocket)
        if not conns:
            canvas_chat_manager.pop(session_id, None)


# ─── Canvas WebSocket endpoint ──────────────────────────────────────────

@app.websocket("/ws/canvas/{session_id}")
async def canvas_websocket_endpoint(websocket: WebSocket, session_id: str):
    from app.canvas import get_canvas_server

    if not await _auth_ws(websocket):
        await websocket.close(code=4001)
        return
    if not _trusted_gui_peer(websocket):
        await websocket.close(code=1008)
        return
    await get_canvas_server().handle_viewer(websocket, session_id)


def serve() -> None:
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="SHS Code Agent Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    uvicorn.run(
        "app.server.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
