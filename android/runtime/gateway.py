"""Opt-in Android launchers for polling channels and the local restricted shell."""
import argparse
import asyncio

from app.config import Config
from app.messaging.gateway import MessagingGateway


async def serve(names):
    Config.get()  # Load the same .env and profile as the agent.
    gateway = MessagingGateway()
    try:
        selected = [a for a in gateway._adapters if a.platform_name in names and a.is_configured()]
        missing = set(names) - {a.platform_name for a in selected}
        if missing:
            raise SystemExit('Unknown or unconfigured: ' + ', '.join(sorted(missing)) + '. Check shscode-channels.')
        if any(a.platform_name == 'slack' and not a.socket_mode_ready() for a in selected):
            raise SystemExit('Slack inbound requires both SLACK_BOT_TOKEN and SLACK_APP_TOKEN in Connections.')
        gateway._adapters = selected
        await gateway.start_all()
        print('Connecting: ' + ', '.join(names) + '. Press Ctrl+C to stop.', flush=True)
        tasks = set(gateway._tasks)
        if not tasks:
            raise SystemExit('The gateway stopped during startup. Check Connections and logs.')
        while tasks:
            done, tasks = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                print(f'{task.get_name()} stopped. Check Connections and logs.', flush=True)
        raise SystemExit('No active channels remain.')
    finally:
        await gateway.stop_all()


def main():
    parser = argparse.ArgumentParser(description='Start trusted incoming channels. Messages can run agent tools. '
                                     'Use shscode-server for inbound HTTP webhooks and WebChat.')
    parser.add_argument('channels', nargs='+', help='Configured polling adapter names, e.g. telegram discord')
    args = parser.parse_args()
    if set(args.channels).intersection({'webchat', 'teams', 'whatsapp', 'google_chat', 'google-chat'}):
        parser.error('Use shscode-server for HTTP webhooks and WebChat.')
    try:
        asyncio.run(serve(args.channels))
    except KeyboardInterrupt:
        print('Gateway stopped.')


def ssh_main():
    from app.ssh_server import SSHServer

    parser = argparse.ArgumentParser(description='Start the public-key-only SHS Code management shell on loopback.')
    parser.add_argument('--port', type=int, default=2222)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Choose a port between 1024 and 65535.')

    async def listen():
        server = SSHServer(host='127.0.0.1', port=args.port, enabled=True)
        try:
            await server.start()
            if not server.running:
                raise SystemExit('Could not start the SSH server. Check the port, key files and logs.')
            print(f'Listening on 127.0.0.1:{args.port}. Trusted public keys: {server.authorized_keys_path}. '
                  'Press Ctrl+C to stop.', flush=True)
            await asyncio.Event().wait()
        finally:
            await server.stop()

    try:
        asyncio.run(listen())
    except KeyboardInterrupt:
        print('SSH server stopped.')
