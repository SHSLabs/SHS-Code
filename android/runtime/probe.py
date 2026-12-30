"""Black-box the Android pipe protocol using the packaged guest or a local Python."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zipfile import ZipFile

from base import CACHE, ANDROID, PAYLOAD, ROOT


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        assert self.path == '/v1/chat/completions'
        assert self.headers['Authorization'] == 'Bearer android-probe-test'
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert req['model'] == 'probe-model'
        msgs = req['messages']
        last = next(m['content'] for m in reversed(msgs) if m['role'] == 'user')
        text = 'Hello from the provider'
        calls = None
        if 'remember the marker' in last:
            assert any('apple-421' in str(m) for m in msgs)
            text = 'I remember apple-421'
        elif 'favorite color' in last and msgs[-1]['role'] != 'tool':
            calls = [{'index': 0, 'id': 'question', 'type': 'function',
                      'function': {'name': 'ask_human', 'arguments': json.dumps({'question': 'Which color?'})}}]
        elif 'apple-421' in last:
            if msgs[-1]['role'] == 'tool':
                text = 'Recorded tool response'
            elif 'rejected' not in last:
                args = {'command': 'printf apple-421 > proof.txt && cat proof.txt'}
                calls = [{'index': 0, 'id': 'probe', 'type': 'function',
                          'function': {'name': 'bash', 'arguments': json.dumps(args)}}]
                text = 'Checking the workspace'
        self.send_response(200)
        reason = 'tool_calls' if calls else 'stop'
        if req.get('stream'):
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            for part in (text[:5], text[5:]):
                delta = {'content': part}
                if calls and part != text[:5]:
                    delta['tool_calls'] = calls
                choice = {'index': 0, 'delta': delta, 'finish_reason': reason if part != text[:5] else None}
                self.wfile.write(('data: ' + json.dumps({'choices': [choice]}) + '\n\n').encode())
            self.wfile.write(b'data: [DONE]\n\n')
        else:
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            msg = {'role': 'assistant', 'content': text, 'tool_calls': calls or []}
            self.wfile.write(json.dumps({'choices': [{'message': msg, 'finish_reason': reason}]}).encode())


def unpack_build(root):
    """Install the verified local build into an empty directory, without the build cache."""
    root.mkdir()
    links = []
    with ZipFile(ANDROID / 'app/build/outputs/apk/debug/app-debug.apk') as apk:
        manifest = json.loads(apk.read('assets/runtime.json'))
        for name in ('linux.shs', 'core.shs'):
            source = (PAYLOAD / name).open('rb') if name == 'linux.shs' else io.BytesIO(apk.read('assets/' + name))
            with source:
                if hashlib.file_digest(source, 'sha256').hexdigest() != manifest[name]['sha256']:
                    raise ValueError(f'{name} does not match the APK manifest')
                source.seek(0)
                with ZipFile(source) as archive:
                    if len(archive.infolist()) != manifest[name]['entries']:
                        raise ValueError(f'Unexpected entry count: {name}')
                    for entry in archive.infolist():
                        kind, path = entry.filename.split('/', 1)
                        if set(path.split('/')) & {'', '.', '..'}:
                            raise ValueError(entry.filename)
                        target = root / path
                        if kind == 'D':
                            target.mkdir(exist_ok=True)
                        elif kind == 'L':
                            links.append((target, archive.read(entry).decode()))
                        elif kind in ('X', 'F'):
                            with archive.open(entry) as data, target.open('xb') as out:
                                shutil.copyfileobj(data, out, 128 * 1024)
                            if kind == 'X':
                                target.chmod(target.stat().st_mode | 0o100)
                        else:
                            raise ValueError(entry.filename)
                print('PASS digest and extraction:', name, manifest[name]['entries'], 'entries', flush=True)
    # Absolute symlinks belong to the guest. Never write through one during extraction.
    for target, destination in links:
        target.symlink_to(destination)


def guest_command(tmp, cold=False):
    host = CACHE / 'host/usr'
    qemu = host / 'bin/qemu-aarch64-static'
    root = ROOT
    extra = []
    if cold:
        root = tmp / 'linux'
        unpack_build(root)
    else:
        # A Gradle rebuild can replace the core while long emulated tests are running.
        overlay = shutil.copytree(CACHE / 'overlay', tmp / 'overlay', ignore=shutil.ignore_patterns('__pycache__'))
        (tmp / 'tmp').mkdir()
        extra = ['-b', f'{tmp}/tmp:/tmp', '-b', f'{overlay}/opt/shs:/opt/shs']
    # Recent PRoot translates statx (used by Git and Node on bind mounts).
    built = CACHE / 'proot-src/src/proot'
    proot = os.environ.get('SHS_HOST_PROOT', built if built.is_file() else host / 'bin/proot')
    return [proot, '-0', '-q', qemu, '-r', root, '-b', '/dev', '-b', '/proc', '-b', '/sys', *extra,
            '-b', f'{tmp}/home:/home/shs', '-b', f'{tmp}/work:/workspace',
            '-w', '/workspace', '/usr/bin/env', '-i', 'HOME=/home/shs', 'USER=shs', 'LANG=C.UTF-8',
            'PATH=/opt/shs/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin', 'SHELL=/bin/bash', 'TERM=xterm-256color',
            'PYTHONPATH=/opt/shs', 'SHSCODE_HOME=/home/shs/.shscode', 'SHSCODE_WORKSPACE=/workspace',
            'PLAYWRIGHT_BROWSERS_PATH=/opt/browsers', 'OPENBLAS_NUM_THREADS=1', 'APP_ENV=prod',
            'TMPDIR=/tmp' if cold else 'PYTHONDONTWRITEBYTECODE=1']


def probe(p, work, port):
    def send(**data):
        print(json.dumps(data), file=p.stdin, flush=True)

    def until(end, approve=None, contains=''):
        events = []
        while line := p.stdout.readline():
            assert 'android-probe-test' not in line
            msg = json.loads(line)
            events.append(msg)
            print(line[:190].rstrip(), flush=True)
            assert msg['event'] != 'error', msg
            if msg['event'] == 'prompt':
                assert approve is not None
                if approve == 'cancel':
                    send(op='cancel')
                else:
                    send(op='answer', id=msg['id'], answer=approve)
            if msg['event'] == end and contains in line:
                return events
        raise RuntimeError('unexpected EOF')

    def console(cmd, session, approve=None):
        send(op='cli', command=cmd, session=session)
        events = until('idle', approve)
        panel = next(e['data'] for e in events if e['event'] == 'panel')
        assert not panel['output'].startswith(('Command error:', 'Unknown command', 'Doctor crashed:',
                                                'verify failed:', 'browser error:', 'retry error:')), panel
        assert panel['verb'] == cmd.split()[0]
        exercised.add(panel['verb'])
        return panel, events

    exercised = set()
    if port is None:
        # Exercise the engine side of DeviceTest without a provider server or saved home.
        send(provider='mock', model='offline-demo', key='', url='', steps=30, connections={})
        ready = until('ready')[-1]
        assert len(ready['commands']) == 60 and len(ready['programs']) == 17
        assert {'/workspace', '/permissions', '/visual', '/thinking'} <= set(ready['commands'])
        send(op='test')
        assert 'MockLLM' in until('idle')[0]['text']
        send(op='run', mode='plan', prompt='Hello', agent='SHS Code', session='', files=[])
        events = until('idle', 'allow')
        assert any(e.get('kind') == 'approval' and 'python_execute' in e['text'] for e in events)
        assert any(e['event'] == 'tool_end' and e['success'] and 'Hello from SHS Code!' in e['preview'] for e in events)
        sid = next(e['id'] for e in events if e['event'] == 'session')
        assert console('/version', sid)[0]['output'].startswith('SHS Code v')
        send(op='terminal', text='uname -m\r')
        until('terminal', contains='aarch64')
        send(op='stop')
        assert p.wait(45) == 0
        print('PASS fresh ARM64 guest: diagnostic, Python approval and output, /version, uname -m and shutdown')
        return
    send(provider='universal', model='probe-model', url=f'http://127.0.0.1:{port}/v1', steps=4, key='android-probe-test',
         connections={'TELEGRAM_BOT_TOKEN': 'inert-local-fixture'})
    ready = until('ready')[-1]
    assert len(ready['programs']) == 17 and '/help' in ready['commands']
    send(op='test')
    assert until('idle')[0]['event'] == 'tested'
    send(op='run', mode='plan', prompt='Please use Bash for this marker',
         files=[dict(name='sample.txt', data=base64.b64encode(b'apple-421').decode())])
    events = until('idle', 'allow')
    assert {'prompt', 'llm_delta', 'tool_start', 'tool_end', 'result'} <= {e['event'] for e in events}
    assert any(e.get('status') == 'finished' for e in events)
    assert (work / 'proof.txt').read_text() == 'apple-421'
    sid = next(m['id'] for m in events if m['event'] == 'session')
    task = next(m['task_id'] for m in events if m['event'] == 'task_start')
    assert 'user=1' in console('/context', sid)[0]['output']
    assert 'Checkpoint saved' in console('/checkpoint', sid)[0]['output']
    branch = console('/branch fork', sid)[0]['output']
    assert branch.startswith('Branched session:'), branch
    fork = branch.split()[-1]
    assert console('/sessions switch ' + fork, sid)[0]['session_id'] == fork
    assert 'user=' not in console('/context', fork)[0]['output']
    assert 'Resumed task' in console('/resume ' + task, fork)[0]['output']
    assert any(e['event'] == 'prompt' for e in console('/continue', sid, 'allow')[1])
    print('PASS live CLI context, checkpoint, branch, switch, resume and approval on continuation')
    send(op='run', session=sid, mode='plan', prompt='Do you remember the marker?')
    assert 'I remember apple-421' in str(until('idle'))
    send(op='sessions')
    assert sid in str(until('sessions'))
    send(op='history', session=sid)
    assert 'proof.txt' in str(until('history'))
    for name, tool in [('Browser', 'browser_use'), ('Data analysis', 'data_viz'),
                       ('Integrations', 'platform_control'), ('SHS Code', 'bash')]:
        send(op='run', session=sid, mode='plan', agent=name, prompt='Do you remember the marker?')
        turn = until('idle')
        assert any(e.get('id') == sid for e in turn) and 'I remember apple-421' in str(turn)
        tools = console('/tools', sid)[0]['output']
        assert tool in tools, tools
        if name == 'Browser':
            assert 'bash' not in tools
        elif name == 'Integrations':
            assert 'email' in tools and 'planning' in tools
    print('PASS switching Browser, Data analysis, Integrations and SHS Code in the same session')
    send(op='run', mode='build', prompt='What is my favorite color?')
    events = until('idle', 'green')
    assert any(e.get('kind') == 'question' for e in events) and 'User said: green' in str(events)
    (work / 'proof.txt').unlink()
    for answer in ('deny', 'cancel'):
        send(op='run', mode='plan', prompt='Please use Bash for apple-421')
        assert 'prompt' in [e['event'] for e in until('idle', answer)]
        assert not (work / 'proof.txt').exists()
    send(op='terminal', text='export TEST=phone; echo $TEST-123\n')
    until('terminal', contains='phone-123')
    send(op='terminal', text='echo $TEST-456\n')
    until('terminal', contains='phone-456')
    send(op='multi', mode='build', prompt='Hello')
    assert 'Hello from the provider' in str(until('idle'))
    send(op='team', mode='build', prompt='Hello', workers=2)
    team = json.loads(next(e['text'] for e in until('idle') if e['event'] == 'result'))
    assert team['ok'] and team['team_id'], team
    send(op='run', mode='build', prompt='Hello from detached mode', detach=True)
    job = next(e for e in until('idle') if e['event'] == 'detached')
    send(op='terminal', text='shscode --attach ' + job['run'] + '\n')
    until('terminal', contains='Hello from the provider')
    send(op='runs')
    runs = until('panel')[-1]['data']['runs']
    assert any(r['run_id'] == job['run'] for r in runs), runs
    print('PASS multi-agent, Team103, detached CLI attach and registry')
    for op in ('config', 'tasks', 'memory', 'tools', 'git', 'runs', 'diff', 'logs', 'channels'):
        send(op=op)
        data = until('panel')[-1]
        if op == 'channels':
            assert len(data['data']['channels']) == 12
            assert data['data']['channels']['telegram']['configured']
    command_panel, _ = console('/help', sid)
    assert 'SHS Code Commands:' in command_panel['output']
    assert '/team103' in command_panel['commands'] and '/sessions' in command_panel['commands']
    command_panel, _ = console('/version', sid)
    assert command_panel['output'] and not command_panel['output'].startswith('Unknown command')
    assert console('/new', sid)[0]['session_id'] == ''
    assert 'Nothing to continue' in console('/continue', '')[0]['output']
    assert console('/clear', '')[0]['action'] == 'clear'
    assert console('/quit', '')[0]['action'] == 'exit'
    print('PASS native console help, version, new, clear and exit')
    if args.arm:
        for program, options, expected in (('shscode', '--version', 'SHS Code v'),
                                           ('shscode-gateway', '--help', 'channels'),
                                           ('shscode-ssh', '--help', '--port'),
                                           ('shscode-cron', '--list', 'job'),
                                           ('shscode-webhook', '--list', 'webhook'),
                                           ('run_mcp_server.py', '--help', '--port')):
            send(op='launch', program=program, args=options)
            assert expected in str(until('program_closed'))
        print('PASS GUI program launches for CLI, gateway, SSH, cron, webhooks and MCP server')
    _, changed = console('/model probe-next', '')
    selected = next(e['selection'] for e in changed if e['event'] == 'selection')
    assert selected == {'provider': 'universal', 'model': 'probe-next', 'registry': ''}
    assert 'probe-next' in console('/model', '')[0]['output']
    if args.arm:
        send(op='launch', program='shscode', args='--version')
        assert 'SHS Code v' in str(until('program_closed'))
    send(op='terminal', text='exit\r')
    until('terminal_closed')
    send(op='terminal', text='echo "${LLM_MODEL_OVERRIDE}-inherited"\r')
    until('terminal', contains='probe-next-inherited')
    _, changed = console('/provider mock diagnostic', '')
    assert any(e.get('selection', {}).get('provider') == 'mock' for e in changed)
    print('PASS model and provider selection events, new PTY inherits model')
    # Exercise every other verb through the same pipe used by Compose. For
    # destructive or externally dependent operations, use status/usage paths.
    arguments = {'/task': task, '/search': 'apple', '/remember': 'mobile-inventory',
                 '/forget': 'mobile-inventory', '/debug': 'off', '/plan': task, '/verify': 'fast',
                 '/skill': 'info python', '/github': 'branch', '/retry': 'no-such-task',
                 '/undo': 'no-such-task', '/rollback': 'no-such-task'}
    for verb in ready['commands']:
        if verb not in exercised:
            command = (verb + ' ' + arguments.get(verb, '')).strip()
            panel, _ = console(command, '')
            assert panel['output'] or panel['action'], command
            print('Dispatched', verb, panel['output'].split('\n')[0][:100], flush=True)
    assert exercised == set(ready['commands'])
    print('PASS complete native command dispatch:', len(exercised), 'verbs and aliases')
    send(op='stop')
    assert p.wait(30) == 0
    print('PASS: authenticated provider, attachment, stream, approval, real Bash, resume, history, question, denial, cancellation, PTY and 9 panels')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--arm', action='store_true')
    parser.add_argument('--cold', action='store_true', help='Extract the local APK core and linux.shs for a fresh ARM64 diagnostic or command')
    parser.add_argument('--gguf', type=Path, help='Copy an offline test model into the disposable guest workspace')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.cold and not args.arm:
        parser.error('--cold requires --arm')
    CACHE.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as td:
        tmp = Path(td)
        work = tmp / 'work'
        work.mkdir()
        if args.gguf:
            shutil.copyfile(args.gguf, work / 'model.gguf')
        (tmp / 'home').mkdir()
        env = dict(os.environ, HOME=str(tmp / 'home'), SHSCODE_HOME=str(tmp / 'home/.shscode'),
                   SHSCODE_WORKSPACE=str(work), PYTHONPATH=str(ANDROID.parent), APP_ENV='prod')
        if args.arm:
            env['LD_LIBRARY_PATH'] = str(CACHE / 'host/usr/lib/x86_64-linux-gnu')
            command = guest_command(tmp, args.cold) + (args.command or ['python3', '-P', '-u', '/opt/shs/bridge.py'])
        else:
            command = [sys.executable, ANDROID / 'runtime/bridge.py']
        if args.command:
            sys.exit(subprocess.call(command, env=env, cwd=work))
        server = None
        if not args.cold:
            server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
            threading.Thread(target=server.serve_forever, daemon=True).start()
        p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=work, env=env, text=True)
        try:
            probe(p, work, server.server_port if server else None)
        finally:
            if server:
                server.shutdown()
                server.server_close()
            p.stdin.close()
            if p.poll() is None:
                p.terminate()
                p.wait(10)
