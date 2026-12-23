"""Private Android service transport. One SHS-Code process, no listening socket."""
import asyncio
import json
import os
import pty
import secrets
import signal
import sys
import termios
import uuid


class Terminal:
    def __init__(self, send):
        import pyte
        self.send = send
        self.screen = pyte.HistoryScreen(72, 30, history=500)
        self.stream = pyte.ByteStream(self.screen)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ.update(TERM='xterm-256color', PS1=r'\w $ ')
            os.execv('/bin/bash', ['bash', '--noprofile', '--norc', '-i'])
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
            self.close()
            self.send('terminal_closed')
            return
        self.stream.feed(chunk)
        if not self.pending:
            self.pending = self.loop.call_later(0.06, self.render)

    def render(self):
        self.pending = None
        lines = [''.join(row[i].data for i in range(self.screen.columns)).rstrip()
                 for row in self.screen.history.top]
        lines.extend(line.rstrip() for line in self.screen.display)
        self.send('terminal', text='\n'.join(lines).rstrip('\n'))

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
        self.job = self.terminal = None
        self.questions = {}
        self.secret = ''

    def send(self, event, **values):
        payload = json.dumps(dict(values, event=event), default=str, ensure_ascii=False)
        if self.secret:
            payload = payload.replace(json.dumps(self.secret, ensure_ascii=False)[1:-1], '[redacted]')
        print(payload, file=self.output, flush=True)

    async def send_text(self, text):
        frame = json.loads(text)
        event = frame.pop('event', None)
        if event in ('llm_delta', 'tool_start', 'tool_end', 'tool_error', 'step_start',
                     'checkpoint', 'rate_limit_wait', 'agent_start', 'task_start', 'plan_created'):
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
        self.secret = data.get('key', '')
        os.environ.update(SHSCODE_MOBILE_PROVIDER=data['provider'], SHSCODE_MOBILE_URL=data.get('url', ''),
                          LLM_API_KEY=self.secret, LLM_MODEL_OVERRIDE=data['model'],
                          SHSCODE_MAX_STEPS=str(data['steps']), SHSCODE_REDACT='true',
                          SHSCODE_API_KEY=secrets.token_urlsafe(32),
                          SHSCODE_ALLOWED_ORIGINS='http://127.0.0.1:8765')
        if data['provider'] == 'bedrock':
            os.environ.update(AWS_ACCESS_KEY_ID=data['access'], AWS_SECRET_ACCESS_KEY=self.secret,
                              AWS_DEFAULT_REGION=data.get('region') or 'us-east-1')

    async def work(self, req):
        from app.server import main as api
        from app.interaction import prompt_client
        op = req['op']
        token = prompt_client.set(self.prompt)
        try:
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
                    self.send('detached', session=result.session_id, run=result.run_id)
                    return
                sid, mode = await api._resolve_run(request)
                self.send('session', id=sid)
                api.manager.active.setdefault(sid, []).append(self)
                try:
                    result = await api._start_turn(request, sid, mode)
                    self.send('result', status=result.status, text=result.output or result.status)
                finally:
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
        elif op in ('run', 'multi', 'team', 'test', 'qa'):
            if self.job and not self.job.done():
                raise ValueError('Finish or stop the current run first')
            self.job = asyncio.create_task(self.work(req))
        elif op == 'sessions':
            self.send('sessions', **await api.list_sessions(500))
        elif op == 'history':
            sid = req['session']
            self.send('history', **await api.get_messages(sid), calls=(await api.get_tool_calls(sid))['tool_calls'])
        elif op in ('terminal', 'resize'):
            if not self.terminal or self.terminal.fd is None:
                self.terminal = Terminal(self.send)
            if op == 'resize':
                self.terminal.resize(req['columns'])
            else:
                os.write(self.terminal.fd, req['text'].encode())
        else:
            views = {'tasks': api.list_journal_tasks, 'runs': api.list_detached_runs, 'memory': api.memory_view,
                     'git': api.git_status, 'diff': api.workspace_diff, 'logs': api.logs_recent,
                     'tools': api.list_tools, 'config': api.get_config}
            self.send('panel', name=op, data=await views[op]())

    async def listen(self, pipe):
        reader = asyncio.StreamReader(limit=2**21)
        await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), pipe)
        self.configure(json.loads(await reader.readline()))
        from app.server import main as api
        async with api._lifespan(api.app):
            self.send('ready')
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


if __name__ == '__main__':
    # Children must never read service commands or inject events via stdout.
    source = os.fdopen(os.dup(0), 'rb', buffering=0)
    sink = os.fdopen(os.dup(1), 'w', encoding='utf-8', errors='replace')
    with open(os.devnull, 'rb') as null:
        os.dup2(null.fileno(), 0)
    os.dup2(2, 1)
    asyncio.run(Bridge(sink).listen(source))
