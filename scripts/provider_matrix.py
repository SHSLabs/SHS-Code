"""Stream through temporary loopback providers, or explicitly probe one configured live API."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from aiohttp import ClientError, web
from aiohttp.test_utils import TestServer

from app.config import AppConfig, Config
from app.exceptions import SHSCodeError
from app.llm.llm import LLM, UniversalClient
from app.llm.responses import split_endpoint
from app.providers import ProviderRegistry, _validate_endpoint
from app.schema import Message

PROMPT = 'Reply with exactly the two uppercase letters OK and nothing else.'


def fixture_stream(mode):
    if mode == 'chat':
        chunks = [{'choices': [{'delta': {'content': c}}]} for c in 'OK']
        chunks.append({'choices': [], 'usage': {'prompt_tokens': 7, 'completion_tokens': 2}})
    else:
        chunks = [{'type': 'response.output_text.delta', 'delta': c} for c in 'OK']
        chunks.append({'type': 'response.completed', 'response': {
            'status': 'completed', 'usage': {'input_tokens': 7, 'output_tokens': 2}}})
    return ''.join(f'data: {json.dumps(chunk)}\n\n' for chunk in chunks) + 'data: [DONE]\n\n'


async def mock_matrix():
    requests = []

    async def handle(request):
        requests.append((request.path, request.headers.get('Authorization'), await request.json()))
        mode = 'responses' if request.path.endswith('/responses') else 'chat'
        return web.Response(text=fixture_stream(mode), content_type='text/event-stream')

    app = web.Application()
    app.router.add_post('/{profile}/v1/chat/completions', handle)
    app.router.add_post('/{profile}/v1/responses', handle)
    cases = [
        ('openai-compat', 'chat', 'local-chat', 'default', 'max_tokens'),
        ('openai', 'responses', 'gpt-5', 'high', 'max_output_tokens'),
        ('openai', 'chat', 'local-reasoner', 'low', 'max_completion_tokens'),
        ('openai-compat', 'responses', 'gpt-6.3-astra', 'medium', 'max_output_tokens'),
    ]
    rows = []
    with TemporaryDirectory() as directory, Config.get().for_task(thinking_level='default'):
        registry = ProviderRegistry(Path(directory) / 'providers.json')
        async with TestServer(app) as server:
            llm = LLM(cfg=AppConfig())
            try:
                for i, (adapter, mode, model, effort, limit_field) in enumerate(cases, 1):
                    profile = f'{adapter}-{mode}'
                    root = f'/{profile}/v1'
                    limit, context = 128 * i, 4096 * i
                    registry.add(profile, api_type=adapter, base_url=str(server.make_url(root)),
                                 api_key=profile, model=model, thinking_support=True,
                                 max_tokens=limit, context_limit=context, max_retries=1)
                    candidate = AppConfig()
                    if not registry.provider_overlay(profile, candidate):
                        raise RuntimeError(f'{profile}: profile unavailable')
                    candidate.llm.thinking_level = effort
                    await llm.switch(candidate=candidate)
                    deltas = []
                    reply = await llm.ask([Message.user(PROMPT)], on_delta=deltas.append)
                    info = llm.backend_info()
                    path, auth, body = requests[-1]
                    suffix = '/responses' if mode == 'responses' else '/chat/completions'
                    thinking = (body.get('reasoning', {}).get('effort', 'default') if mode == 'responses'
                                else body.get('reasoning_effort', 'default'))
                    limits = {k: body[k] for k in ('max_tokens', 'max_output_tokens', 'max_completion_tokens') if k in body}
                    if not (len(requests) == i and path == root + suffix and auth == f'Bearer {profile}'
                            and body.get('stream') is True and body.get('model') == model
                            and limits == {limit_field: limit} and thinking == effort
                            and info['profile_id'] == profile and info['api_mode'] == mode
                            and info['context_limit'] == context and info['output_limit'] == limit
                            and deltas == ['O', 'K'] and reply.content == 'OK'
                            and llm.token_budget.usage.total == 9 * i):
                        raise RuntimeError(f'{profile}: routing, settings, stream or usage mismatch')
                    rows.append({'profile': profile, 'model': model, 'thinking': effort,
                                 'output_limit': limit, 'context_limit': context, 'deltas': len(deltas),
                                 'cumulative_fixture_tokens': llm.token_budget.usage.total})
            finally:
                await llm.cleanup_backend()
    return rows


async def live_probe(mode):
    base = os.environ.get('SHSCODE_MATRIX_BASE_URL', '').strip()
    model = os.environ.get('SHSCODE_MATRIX_MODEL', '').strip()
    _validate_endpoint(base)
    endpoint = urlsplit(base)
    if not model or not base or split_endpoint(base)[1] != 'auto':
        raise ValueError('Set a model and an API root without a protocol suffix')
    if endpoint.scheme != 'https' and endpoint.hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Use HTTPS outside loopback')
    client = UniversalClient(base, os.environ.get('SHSCODE_MATRIX_API_KEY') or 'none', model,
                             api_mode=mode, max_tokens=256, timeout=45)
    deltas = []
    try:
        data = await client.chat([{'role': 'user', 'content': PROMPT}], on_delta=deltas.append)
    finally:
        await client.cleanup()
    choice = data['choices'][0]
    content = choice['message']['content']
    if choice.get('finish_reason') != 'stop' or not deltas or ''.join(deltas) != content or content.strip() != 'OK':
        raise RuntimeError('Unexpected or non-streamed reply')
    return {'mode': mode, 'deltas': len(deltas)}


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', choices=['chat', 'responses'], help='Send a fixed prompt; may incur charges')
    args = parser.parse_args(argv)
    if args.live:
        try:
            result = await live_probe(args.live)
        except (SHSCodeError, ClientError, OSError, ValueError, RuntimeError, LookupError, TypeError, AttributeError) as exc:
            # Provider errors may echo credentials, URLs or request content.
            print(json.dumps({'live': args.live, 'error': type(exc).__name__}))
            return 1
        print(json.dumps({'live': result}))
    else:
        print(json.dumps({'mock': await mock_matrix()}))
    return 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
