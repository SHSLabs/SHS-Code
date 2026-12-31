import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.config import Config
from scripts import provider_matrix as matrix


async def test_default_matrix_uses_temporary_profiles_and_preserves_settings(monkeypatch, capsys):
    monkeypatch.setenv('SHSCODE_MATRIX_BASE_URL', 'https://invalid.invalid')
    monkeypatch.setenv('SHSCODE_MATRIX_API_KEY', 'unused-key')
    monkeypatch.setenv('OPENAI_API_KEY', 'ambient-key')
    monkeypatch.setenv('LLM_API_KEY_2', 'another-key')
    original = Config.get().llm
    assert await matrix.main([]) == 0
    assert Config.get().llm is original
    rows = json.loads(capsys.readouterr().out)['mock']
    assert [r['profile'] for r in rows] == [
        'openai-compat-chat', 'openai-responses', 'openai-chat', 'openai-compat-responses']
    assert [r['cumulative_fixture_tokens'] for r in rows] == [9, 18, 27, 36]


@pytest.mark.parametrize('mode', ['chat', 'responses'])
async def test_explicit_live_route_and_key(mode, monkeypatch, capsys):
    seen = []

    async def handle(request):
        seen.append((request.path, request.headers.get('Authorization'), await request.json()))
        return web.Response(text=matrix.fixture_stream(mode), content_type='text/event-stream')

    app = web.Application()
    app.router.add_post('/{any:.*}', handle)
    async with TestServer(app) as server:
        monkeypatch.setenv('SHSCODE_MATRIX_BASE_URL', str(server.make_url('/v1')))
        monkeypatch.setenv('SHSCODE_MATRIX_MODEL', 'private-model')
        monkeypatch.setenv('SHSCODE_MATRIX_API_KEY', 'fixture-key')
        assert await matrix.main(['--live', mode]) == 0
    assert json.loads(capsys.readouterr().out) == {'live': {'mode': mode, 'deltas': 2}}
    (path, auth, body), = seen
    assert path == ('/v1/responses' if mode == 'responses' else '/v1/chat/completions')
    assert auth == 'Bearer fixture-key'
    assert body['model'] == 'private-model' and body['stream'] is True
    assert body.get('input', body.get('messages')) == [{'role': 'user', 'content': matrix.PROMPT}]


@pytest.mark.parametrize('base', ['', 'http://insecure.invalid', 'https://name:pass@example.org',
                                  'https://example.org/v1?token=abc', 'https://example.org/v1/responses'])
async def test_invalid_live_configuration_never_constructs_client(monkeypatch, base):
    monkeypatch.setenv('SHSCODE_MATRIX_BASE_URL', base)
    monkeypatch.setenv('SHSCODE_MATRIX_MODEL', 'test')
    monkeypatch.setattr(matrix, 'UniversalClient', lambda *a, **k: pytest.fail('unexpected client'))
    with pytest.raises(ValueError):
        await matrix.live_probe('chat')


@pytest.mark.parametrize('status', [200, 400])
async def test_live_nonstream_or_provider_error_fails_without_echo(status, monkeypatch, capsys, caplog):
    async def handle(request):
        return web.json_response({'choices': [{'message': {'content': 'OK'}, 'finish_reason': 'stop'}],
                                  'detail': 'private-key private-model'}, status=status)

    app = web.Application()
    app.router.add_post('/v1/chat/completions', handle)
    async with TestServer(app) as server:
        monkeypatch.setenv('SHSCODE_MATRIX_BASE_URL', str(server.make_url('/v1')))
        monkeypatch.setenv('SHSCODE_MATRIX_API_KEY', 'private-key')
        monkeypatch.setenv('SHSCODE_MATRIX_MODEL', 'private-model')
        assert await matrix.main(['--live', 'chat']) == 1
    out, err = capsys.readouterr()
    assert json.loads(out)['error']
    assert 'private-' not in out + err + caplog.text
