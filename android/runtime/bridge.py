"""Private Android service transport. One SHS-Code process, no listening socket."""
import asyncio
from itertools import chain, groupby
import json
import os
import pty
import secrets
import shlex
import signal
import sys
import termios
import uuid


PROGRAMS = {
    **{name: [name] for name in ('SHSCode', 'shscode', 'shscode-server', 'shscode-cron', 'shscode-multi',
                                'shscode-sessions', 'shscode-channels', 'shscode-webhook', 'shscode-gateway', 'shscode-ssh')},
    'python -m app': ['python3', '-m', 'app'],
    **{name: ['python3', '/opt/shs/' + name] for name in ('main.py', 'run_server.py', 'run_mcp.py',
                                                       'run_mcp_server.py', 'run_flow.py', 'run_multi_agent.py')},
}


class Terminal:
    def __init__(self, send, argv=None):
        import pyte
        self.send = send
        self.event = 'program' if argv else 'terminal'
        self.screen = pyte.HistoryScreen(72, 30, history=500)
        self.stream = pyte.ByteStream(self.screen)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ.update(TERM='xterm-256color', PS1=r'\w $ ', PROMPT_TOOLKIT_NO_CPR='1')
            try:
                if argv:
                    os.execvp(argv[0], argv)
                os.execv('/bin/bash', ['bash', '--noprofile', '--norc', '-i'])
            except OSError as exc:
                print(exc, file=sys.stderr, flush=True)
                os._exit(127)
        self.loop = asyncio.get_running_loop()
        self.pending = None
        self.resize(72)
        self.loop.add_reader(self.fd, self.read)

    def resize(self, cols):
        cols = max(24, min(cols, 180))
        termios.tcsetwinsize(self.fd, (30, cols))
        self.screen.resize(30, cols)

    def read(self):
        try:
            chunk = os.read(self.fd, 32768)
        except OSError:
            chunk = b''
        if not chunk:
            if self.pending:
                self.pending.cancel()
                self.render()
            self.close()
            self.send(self.event + '_closed')
            return
        self.stream.feed(chunk)
        if not self.pending:
            self.pending = self.loop.call_later(0.06, self.render)

    def render(self):
        self.pending = None
        # Keep the text searchable and copyable. Compose span offsets count
        # UTF-16 units; terminal columns differ for emoji and wide characters.
        lines, styles = [], []
        offset = 0
        rows = (self.screen.buffer[i] for i in range(self.screen.lines))
        for row in chain(self.screen.history.top, rows):
            cells = [row[i] for i in range(self.screen.columns)]
            while cells and not cells[-1].data.strip():
                cells.pop()
            parts = []
            for style, group in groupby(cells, key=lambda c: c[1:8]):
                text = ''.join(c.data for c in group)
                parts.append(text)
                end = offset + len(text.encode('utf-16-le')) // 2
                if (end > offset and len(styles) < 2048 and
                        (style[:2] != ('default', 'default') or any(style[2:]))):
                    styles.append([offset, end, *style])
                offset = end
            lines.append(''.join(parts))
            offset += 1
        self.send(self.event, text='\n'.join(lines).rstrip('\n'), styles=styles)

    def close(self):
        if self.fd is None:
            return
        if self.pending:
            self.pending.cancel()
        self.loop.remove_reader(self.fd)
        os.close(self.fd)
        self.fd = None
        try:
            os.kill(self.pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        self.loop.create_task(asyncio.to_thread(os.waitpid, self.pid, 0))


class Bridge:
    def __init__(self, output):
        self.output = output
        self.job = self.terminal = self.program = None
        self.questions = {}
        self.secrets = ()
        self.cli_agent = None
        self.specialist = 'SHS Code'
        self.cli_session = ""
        self.cli_tasks = None
        self.selection = {}
        self.cli_runtime = {"current_run_task": None, "last_prompt": ""}

    def send(self, event, **values):
        # Redact user-visible strings, never the protocol's event names or IDs.
        def clean(obj):
            if isinstance(obj, dict):
                return {k: clean(v) for k, v in obj.items()}
            if isinstance(obj, (list, tuple)):
                return [clean(v) for v in obj]
            if isinstance(obj, str):
                for secret in self.secrets:
                    obj = obj.replace(secret, '[redacted]')
            return obj
        safe = {k: v if k in ('id', 'kind', 'name', 'session', 'session_id', 'status', 'run') else clean(v)
                for k, v in values.items()}
        if 'styles' in safe and safe['text'] != values['text']:
            safe.pop('styles')  # Redaction changed offsets.
        payload = json.dumps(dict(safe, event=event), default=str, ensure_ascii=False)
        print(payload, file=self.output, flush=True)

    async def send_text(self, text):
        frame = json.loads(text)
        event = frame.pop('event', None)
        if event in ('llm_delta', 'llm_start', 'llm_end', 'tool_start', 'tool_end', 'tool_error', 'step_start',
                     'checkpoint', 'rate_limit_wait', 'rate_limit_resume', 'agent_start', 'task_start',
                     'plan_created', 'browser_provider', 'browser_action', 'browser_navigation',
                     'browser_click', 'browser_type', 'browser_screenshot', 'browser_error', 'browser_end'):
            self.send(event, **frame)

    async def prompt(self, kind, text, timeout):
        key = uuid.uuid4().hex
        future = self.questions[key] = asyncio.get_running_loop().create_future()
        self.send('prompt', id=key, kind=kind, text=text)
        try:
            return await asyncio.wait_for(future, timeout if timeout > 0 else None)
        except asyncio.TimeoutError:
            return None
        finally:
            self.questions.pop(key, None)
            self.send('dismiss', id=key)

    def configure(self, data):
        key = data.get('key', '')
        self.secrets = tuple(filter(None, (key, data.get('fernet'))))
        if connections := data.get('connections'):
            from pathlib import Path
            path = Path(__file__).with_name('connections.json')
            if not path.exists():  # host-side development tree
                path = path.parents[1] / 'app/src/main/assets/connections.json'
            groups = json.loads(path.read_text())
            allowed = {name for fields in groups.values() for name in fields}
            if not connections.keys() <= allowed:
                raise ValueError('Unknown connection field. Save your connections in Settings.')
            self.secrets += tuple(value for name, value in connections.items() if value and
                                  any(marker in name for marker in ('TOKEN', 'PASS', 'KEY', '_WS')))
            os.environ.update(connections)
        os.environ.update(SHSCODE_MOBILE_PROVIDER=data['provider'], SHSCODE_MOBILE_URL=data.get('url', ''),
                          LLM_API_KEY=key, LLM_MODEL_OVERRIDE=data['model'],
                          SHSCODE_MAX_STEPS=str(data['steps']), SHSCODE_REDACT='true',
                          SHSCODE_API_KEY=data.get('serverKey') or secrets.token_urlsafe(32),
                          SHSCODE_ALLOWED_ORIGINS='http://127.0.0.1:8765')
        os.environ.update(SHSCODE_MOBILE_THINKING='default', SHSCODE_MOBILE_THINKING_SUPPORT='')
        self.secrets += (os.environ['SHSCODE_API_KEY'],)
        if data.get('fernet'):
            os.environ['SHSCODE_FERNET_KEY'] = data['fernet']
        if data['provider'] == 'bedrock':
            os.environ.update(AWS_ACCESS_KEY_ID=data['access'], AWS_SECRET_ACCESS_KEY=key,
                              AWS_DEFAULT_REGION=data.get('region') or 'us-east-1')
        from app.config import Config
        cfg = Config.get()
        self.connection = cfg.llm.model_copy(deep=True)
        if choice := data.get('selection'):
            candidate = cfg.llm_candidate(provider=choice['provider'])
            if choice.get('registry'):
                from app.providers import get_providers
                if not get_providers().provider_overlay(choice['registry'], candidate):
                    raise ValueError('The selected CLI provider is unavailable. Save your connection in Settings to reset it.')
            candidate.llm.model = choice['model']
            candidate.llm.thinking_level = choice.get('thinking', 'default')
            candidate.llm.check_thinking()
            cfg._data.llm = candidate.llm
        self.apply_selection(cfg.llm)

    def profiles(self):
        from app.providers import get_providers
        return [{'name': '', 'provider': self.connection.provider, 'models': [self.connection.model]}] + [
            {'name': p['name'], 'models': list(dict.fromkeys([p['model'], *p.get('models', [])]))}
            for p in get_providers().list(masked=True) if p.get('enabled')]

    def apply_selection(self, llm):
        self.selection = {'provider': llm.provider, 'model': llm.model, 'registry': llm.profile_id or ''}
        if llm.thinking_level != 'default':
            self.selection['thinking'] = llm.thinking_level
        key = llm.api_key or ''
        for value in (key, *llm.extra_api_keys):
            if value and value not in self.secrets:
                self.secrets += (value,)
        os.environ.update(SHSCODE_MOBILE_PROVIDER=llm.provider, SHSCODE_MOBILE_URL=llm.base_url or '',
                          SHSCODE_MOBILE_THINKING=llm.thinking_level,
                          SHSCODE_MOBILE_THINKING_SUPPORT=str(llm.thinking_support),
                          LLM_API_KEY=key, LLM_MODEL_OVERRIDE=llm.model)

    async def switch_model(self, req):
        from app.config import Config
        cfg = Config.get()
        if req['registry']:
            candidate = cfg.llm_candidate(profile_id=req['registry'])
        else:
            candidate = cfg.llm_candidate()
            candidate.llm = self.connection.model_copy(deep=True)
        model = req['model'].strip()
        if not model or '\x00' in model:
            raise ValueError('Enter a model name.')
        candidate.llm.model = model
        candidate.llm.thinking_level = req['thinking']
        candidate.llm.check_thinking()
        agent = await self.select_agent(req.get('session', ''))
        await agent.llm.switch(candidate=candidate, persist=False)
        self.apply_selection(candidate.llm)
        self.send('selection', selection=self.selection)

    async def select_agent(self, sid, specialist=None):
        from app.agent.shscode import SHSCode
        from app.permissions.gate import AgentMode
        same_session = sid == self.cli_session
        if specialist is None:
            specialist = self.specialist if same_session else 'SHS Code'
        if self.cli_agent is not None and same_session and specialist == self.specialist:
            return self.cli_agent
        factory = SHSCode
        if specialist == 'Browser':
            from app.agent.browser import BrowserAgent
            factory = BrowserAgent
        elif specialist == 'Data analysis':
            from app.agent.data_analysis import DataAnalysisAgent
            factory = DataAnalysisAgent
        elif specialist not in ('SHS Code', 'Integrations'):
            raise ValueError('Unknown agent')
        if self.cli_agent:
            await self.cli_agent.cleanup()
            self.cli_agent = None
        if not same_session:
            self.cli_runtime['last_prompt'] = ''
        self.cli_session = sid
        self.specialist = specialist
        agent = factory(mode=AgentMode.PLAN, session_id=sid or None)
        if specialist == 'Integrations':
            from app.automation.email_tool import EmailTool
            from app.tool.platform_control import PlatformControlTool
            from app.tool.planning import PlanningTool
            from app.tool.selector import ToolSelector
            for tool in (EmailTool(), PlatformControlTool(), PlanningTool()):
                agent.tools.add(tool)
            agent._selector = ToolSelector(tool_names=list(agent.tools._tools))
        if sid:
            agent._session_id = sid
            await agent._inject_conversation_history()
        self.cli_agent = agent
        return agent

    async def history(self, sid):
        from app.server import main as api
        self.send('history', **await api.get_messages(sid), calls=(await api.get_tool_calls(sid))['tool_calls'])

    async def work(self, req):
        from app.server import main as api
        from app.interaction import prompt_client
        op = req['op']
        token = prompt_client.set(self.prompt)
        try:
            if op == 'cli':
                req = await self.cli_command(req)
                if req is None:
                    return
                op = req['op']
            if op == 'test':
                from app.llm.llm import LLM
                from app.schema import Message
                llm = LLM()
                try:
                    async with asyncio.timeout(90):
                        reply = await llm.ask([Message.user('Reply with a short greeting to check the connection.')])
                        if not reply.content:
                            raise ValueError('Provider returned an empty response')
                        self.send('tested', text=reply.content)
                finally:
                    await llm.cleanup_backend()
            elif op == 'run':
                request = api.RunRequest(prompt=api._socket_prompt(req), mode=req['mode'],
                                         session_id=req.get('session') or None, detach=req.get('detach', False))
                if request.detach:
                    if request.mode != 'build':
                        raise ValueError('Detached jobs require autonomous mode')
                    result = await api.run_agent(request)
                    if self.cli_agent:
                        await self.cli_agent.cleanup()
                        self.cli_agent = None
                    self.send('detached', session=result.session_id, run=result.run_id)
                    return
                from app.schema import AgentState
                agent = await self.select_agent(request.session_id or '', req.get('agent'))
                sid, mode = await api._resolve_run(request)
                agent.gate.mode = mode
                agent._injected_session_id = self.cli_session = sid
                self.cli_runtime['last_prompt'] = request.prompt
                self.send('session', id=sid)
                api.manager.active.setdefault(sid, []).append(self)
                try:
                    result = await api._start_turn(request, sid, mode, agent=agent)
                    self.send('result', status=result.status, text=result.output or result.status)
                finally:
                    agent.state = AgentState.IDLE
                    api.manager.disconnect_one(self, sid)
            elif op in ('multi', 'team'):
                goal = req['prompt']
                if op == 'multi':
                    result = await api.run_multi_agent(api.MultiAgentRequest(goal=goal, mode=req['mode']))
                else:
                    result = await api.run_team103(api.Team103Request(goal=goal, max_workers=req['workers']))
                self.send('result', status='report', text=json.dumps(result, default=str, ensure_ascii=False, indent=2))
            elif op == 'qa':
                self.send('panel', name=op, data=await api.qa_verify(api.QARequest()))
        except asyncio.CancelledError:
            self.send('cancelled')
        except Exception as exc:
            self.send('error', text=str(getattr(exc, 'detail', exc)) or type(exc).__name__)
        finally:
            prompt_client.reset(token)
            self.send('idle')

    async def cli_command(self, req):
        """Run SHS-Code's real slash-command handler for the native console."""
        from app.cli import SLASH_COMMANDS, _execute_background_task, _handle_slash

        command = req.get('command', '').strip()
        if not command:
            self.send('panel', name='cli', data={"commands": SLASH_COMMANDS, "output": ""})
            return
        if not command.startswith('/'):
            command = '/' + command
        from app.task_queue import TaskQueue

        verb = command.split()[0].lower()
        controlling = verb in ('/pause', '/stop')
        if not controlling and self.job is asyncio.current_task():
            await self.select_agent(req.get('session', self.cli_session) or '')
        if self.cli_tasks is None and verb in ('/bg', '/retry'):
            self.cli_tasks = TaskQueue(max_workers=1)
            self.cli_runtime['task_queue'] = self.cli_tasks
            self.cli_tasks.set_executor(_execute_background_task)
            await self.cli_tasks.resume_interrupted()
            await self.cli_tasks.start_workers()

        self.cli_runtime['current_run_task'] = self.job if self.job is not asyncio.current_task() else None
        try:
            result = await _handle_slash(command, agent=self.cli_agent,
                                         session_id=self.cli_session, task_queue=self.cli_tasks,
                                         runtime=self.cli_runtime)
        except Exception as exc:
            result = f"Command error: {exc}"

        action = ''
        turn = None
        if verb in ('/provider', '/model') and str(result).startswith(('Provider switched to ', 'Model switched to ')):
            from app.config import Config
            from app.providers import get_providers
            registry = self.selection.get('registry', '')
            if verb == '/provider':
                name = command.split()[1]
                if get_providers().get(name):
                    registry = name
                elif name != self.selection.get('provider'):
                    registry = ''
            self.apply_selection(Config.get().llm, registry)
            self.send('selection', selection=self.selection)
        if verb == '/sessions' and self.cli_session:
            if str(result).startswith(f'Session {self.cli_session} deleted '):
                result = 'NEW_SESSION'
            elif result == f'Message injected into session {self.cli_session}.':
                await self.cli_agent.cleanup()
                self.cli_agent = None
                await self.history(self.cli_session)
        if result == 'NEW_SESSION' or str(result).startswith('SWITCH_SESSION:'):
            await self.cli_agent.cleanup()
            self.cli_agent = None
            self.cli_session = result.partition(':')[2]
            self.cli_runtime['last_prompt'] = ''
            await self.history(self.cli_session)
            result = f"Switched to session {self.cli_session}." if self.cli_session else 'New chat started.'
        elif verb == '/resume' and str(result).startswith('Resumed task '):
            self.cli_session = self.cli_agent._session_id or self.cli_session
            await self.history(self.cli_session)
        elif str(result).startswith(('SPAWN_PROMPT:', 'SPAWN_TASK:')):
            prompt = result.partition(':')[2]
            turn = dict(op='run', prompt=prompt, mode='plan', session=self.cli_session, files=[])
            self.send('user_prompt', text=prompt)
            result = 'Running in Chat with approvals enabled.'
        elif result == 'EXIT':
            action = 'exit'
        elif verb == '/clear' and not result:
            action = 'clear'

        self.send('panel', name='cli', data={'commands': SLASH_COMMANDS, 'action': action, 'verb': verb,
                                             'output': str(result or ''), 'session_id': self.cli_session})
        return turn

    async def handle(self, req):
        from app.server import main as api
        op = req['op']
        if op == 'answer':
            future = self.questions.get(req['id'])
            if future and not future.done():
                future.set_result(req.get('answer'))
        elif op == 'cancel':
            if self.job:
                self.job.cancel()
        elif op == 'cli':
            command = req.get('command', '').strip()
            if not command:
                await self.cli_command(req)
            elif self.job and not self.job.done():
                if command.lower() in ('/pause', '/stop', 'pause', 'stop', '/status', 'status'):
                    await self.cli_command(req)
                else:
                    self.send('error', text='Finish this turn or use /stop before running that command.')
            else:
                self.job = asyncio.create_task(self.work(req))
        elif op in ('run', 'multi', 'team', 'test', 'qa'):
            if self.job and not self.job.done():
                raise ValueError('Finish or stop the current run first')
            self.job = asyncio.create_task(self.work(req))
        elif op == 'sessions':
            self.send('sessions', **await api.list_sessions(500))
        elif op == 'history':
            sid = req['session']
            try:
                await self.history(sid)
            except Exception:
                self.send('idle')
                raise
        elif op == 'launch':
            if self.program and self.program.fd is not None:
                raise ValueError('Exit the running program before launching another.')
            argv = PROGRAMS[req['program']] + shlex.split(req.get('args', ''))
            self.program = Terminal(self.send, argv)
            self.send('program_started', name=req['program'])
        elif op == 'program':
            if not self.program or self.program.fd is None:
                raise ValueError('This program has exited.')
            os.write(self.program.fd, req['text'].encode())
        elif op in ('terminal', 'resize'):
            if not self.terminal or self.terminal.fd is None:
                self.terminal = Terminal(self.send)
            if op == 'resize':
                self.terminal.resize(req['columns'])
                self.terminal.render()
            else:
                os.write(self.terminal.fd, req['text'].encode())
        else:
            from app.server.messaging_routes import messaging_channels
            views = {'tasks': api.list_journal_tasks, 'runs': api.list_detached_runs, 'memory': api.memory_view,
                     'git': api.git_status, 'diff': api.workspace_diff, 'logs': api.logs_recent,
                     'tools': api.list_tools, 'config': api.get_config, 'channels': messaging_channels}
            self.send('panel', name=op, data=await views[op]())

    async def listen(self, pipe):
        reader = asyncio.StreamReader(limit=2**21)
        await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), pipe)
        self.configure(json.loads(await reader.readline()))
        from app.server import main as api
        from app.cli import SLASH_COMMANDS
        async with api._lifespan(api.app):
            from app.config import Config
            from app.providers import get_providers
            active = Config.get().llm
            if not self.selection:
                self.apply_selection(active, active.profile_id or '')
            provider_names = sorted({active.provider, *(p['name'] for p in get_providers().list(masked=True))})
            self.send('ready', programs=list(PROGRAMS), commands=SLASH_COMMANDS,
                      selection=self.selection, providers=provider_names)
            try:
                while line := await reader.readline():
                    try:
                        req = json.loads(line)
                        if req.get('op') == 'stop':
                            break
                        await self.handle(req)
                    except Exception as exc:
                        self.send('error', text=str(exc) or type(exc).__name__)
            finally:
                if self.job:
                    self.job.cancel()
                    await asyncio.gather(self.job, return_exceptions=True)
                if self.terminal:
                    self.terminal.close()
                if self.program:
                    self.program.close()
                if self.cli_agent:
                    await self.cli_agent.cleanup()
                if self.cli_tasks:
                    await self.cli_tasks.stop_workers()


if __name__ == '__main__':
    # Children must never read service commands or inject events via stdout.
    source = os.fdopen(os.dup(0), 'rb', buffering=0)
    sink = os.fdopen(os.dup(1), 'w', encoding='utf-8', errors='replace')
    with open(os.devnull, 'rb') as null:
        os.dup2(null.fileno(), 0)
    os.dup2(2, 1)
    asyncio.run(Bridge(sink).listen(source))
