import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.config import AppConfig, LLMConfig
from app.exceptions import LLMAuthError, NonRetryableError, RateLimitError, TokenLimitExceeded
from app.llm.llm import LLM, UniversalClient
from app.schema import Message


TOOLS = [{'type': 'function', 'function': {'name': 'lookup', 'description': 'Look up a word',
          'parameters': {'type': 'object', 'properties': {'word': {'type': 'string'}}}}}]
CHAT = {'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}]}
ANSWER = {'type': 'message', 'content': [{'type': 'output_text', 'text': 'ok'}]}
CALL = {'type': 'function_call', 'id': 'fc_1', 'name': 'lookup', 'call_id': 'call_1',
        'arguments': '{"word":"blue"}'}


@pytest.fixture
async def endpoint():
    requests, replies = [], []

    async def post(request):
        requests.append((request.path, await request.json(), request.headers, request.transport))
        reply = replies.pop(0)
        if isinstance(reply, list):
            return web.Response(content_type='text/event-stream', text=''.join(
                f"event: {kind}\r\ndata: {json.dumps(data)}\r\n\r\n" for kind, data in reply))
        if isinstance(reply, dict):
            return web.json_response(reply)
        return reply

    app = web.Application()
    app.router.add_post('/{path:.*}', post)
    async with TestServer(app) as server:
        yield str(server.make_url('/v1')), requests, replies


@pytest.mark.parametrize('provider', ['openai', 'universal'])
async def test_native_tool_round_trip(endpoint, provider):
    url, requests, replies = endpoint
    reasoning = {'type': 'reasoning', 'id': 'rs_1', 'encrypted_content': 'opaque', 'summary': []}
    usage = {'input_tokens': 33, 'output_tokens': 7, 'input_tokens_details': {'cached_tokens': 11},
             'output_tokens_details': {'reasoning_tokens': 5}}
    replies.extend([{'output': [reasoning, CALL], 'usage': usage}, {'output': [ANSWER]}])
    cfg = LLMConfig(provider=provider, model='gpt-5-codex', base_url=url, api_key='local',
                    max_tokens=512, thinking_level='high', extra_headers={'X-Profile': 'test'})
    llm = LLM(cfg=AppConfig(llm=cfg))
    history = [Message.system('identity'), Message.user('read'), Message.system('directive')]
    try:
        msg = await llm.ask_tool(history, TOOLS)
        assert msg.tool_calls[0].id == 'call_1' and msg.content is None
        history.extend([msg, Message.tool('result', 'call_1', 'lookup')])
        assert (await llm.ask_tool(history, TOOLS)).content == 'ok'
        assert llm.backend_info()['api_mode'] == 'responses'
    finally:
        await llm.cleanup_backend()
    assert len(requests) == 2 and requests[0][3] is requests[1][3]
    path, body, headers, _ = requests[0]
    assert path == '/v1/responses' and headers['X-Profile'] == 'test'
    assert body['input'] == [m.to_dict() for m in history[:3]]
    assert body['max_output_tokens'] == 512 and body['reasoning'] == {'effort': 'high'}
    assert not {'temperature', 'messages', 'reasoning_effort', 'max_tokens'} & body.keys()
    assert body['parallel_tool_calls'] and body['store'] is False
    assert body['tools'] == [{'type': 'function', 'strict': False, **TOOLS[0]['function']}]
    assert requests[1][1]['input'][3:] == [
        {k: v for k, v in reasoning.items() if k != 'id'},
        {k: v for k, v in CALL.items() if k != 'id'},
        {'type': 'function_call_output', 'call_id': 'call_1', 'output': 'result'}]
    tokens = llm.token_budget.usage
    assert (tokens.total, tokens.cache_read_tokens, tokens.reasoning_tokens) == (40, 11, 5)


async def test_astra_auto_uses_responses_with_default_effort(endpoint):
    url, requests, replies = endpoint
    replies.append({'output': [ANSWER]})
    client = UniversalClient(url, 'local', 'gpt-6.3-astra')
    try:
        await client.chat([{'role': 'user', 'content': 'hello'}])
    finally:
        await client.cleanup()
    path, body, *_ = requests[0]
    assert path == '/v1/responses'
    assert body['include'] == ['reasoning.encrypted_content']
    assert 'temperature' not in body


@pytest.mark.parametrize('final_snapshot', [False, True])
async def test_stream_interleaved_calls_and_text(endpoint, final_snapshot):
    url, requests, replies = endpoint
    second = dict(CALL, id='fc_2', call_id='call_2', arguments='{}')
    replies.append([
        ('response.output_text.delta', {'output_index': 0, 'delta': 'o'}),
        ('response.output_item.added', {'output_index': 1, 'item': dict(CALL, arguments='')}),
        ('response.output_item.added', {'output_index': 2, 'item': dict(second, arguments='')}),
        ('response.function_call_arguments.delta', {'item_id': 'fc_1', 'delta': '{"word":'}),
        ('response.function_call_arguments.delta', {'item_id': 'fc_2', 'delta': '{}'}),
        ('response.output_text.delta', {'output_index': 0, 'delta': 'k'}),
        ('response.function_call_arguments.delta', {'item_id': 'fc_1', 'delta': '"blue"}'}),
        ('response.output_item.done', {'output_index': 2, 'item': second}),
        ('response.completed', {'response': {'output': [ANSWER, CALL, second] if final_snapshot else [],
                                             'usage': {'input_tokens': 6}}})])
    got = []
    client = UniversalClient(url + '/responses/', 'a', 'local')
    try:
        data = await client.chat([], TOOLS, on_delta=got.append)
    finally:
        await client.cleanup()
    assert requests[0][0] == '/v1/responses' and requests[0][1]['stream']
    msg = data['choices'][0]['message']
    assert got == ['o', 'k'] and msg['content'] == 'ok'
    assert [c['id'] for c in msg['tool_calls']] == ['call_1', 'call_2']
    assert [c['function']['arguments'] for c in msg['tool_calls']] == [CALL['arguments'], '{}']
    assert data['usage']['input_tokens'] == 6


@pytest.mark.parametrize('model,first,other,reply', [
    ('local', 'chat/completions', 'responses', {'output': [ANSWER]}),
    ('gpt-5', 'responses', 'chat/completions', CHAT)])
async def test_auto_detect_and_reuse(endpoint, model, first, other, reply):
    url, requests, replies = endpoint
    replies.extend([web.Response(status=404), reply, reply])
    client = UniversalClient(url, 'local', model, thinking_level='low')
    try:
        for key in ('a', 'b'):
            await client.chat([], api_key=key, on_delta=lambda _: None)
        client.model = 'other'
        assert client.mode == 'chat'
    finally:
        await client.cleanup()
    assert [r[0] for r in requests] == ['/v1/' + name for name in (first, other, other)]
    assert requests[1][3] is requests[2][3]
    assert [r[2]['Authorization'] for r in requests] == ['Bearer a', 'Bearer a', 'Bearer b']
    chat = next(r[1] for r in requests if r[0].endswith('completions'))
    assert chat['reasoning_effort'] == 'low' and 'input' not in chat


@pytest.mark.parametrize('status,detail,exception', [
    (400, 'context_length_exceeded', TokenLimitExceeded), (400, 'invalid tool', NonRetryableError),
    (404, 'model_not_found', NonRetryableError), (401, 'bad key', LLMAuthError),
    (429, 'wait', RateLimitError)])
async def test_no_protocol_probe_on_request_errors(endpoint, status, detail, exception):
    url, requests, replies = endpoint
    replies.append(web.Response(status=status, text=detail, headers={'Retry-After': '3'}))
    client = UniversalClient(url, 'local', 'gpt-5')
    try:
        with pytest.raises(exception) as error:
            await client.chat([], on_delta=lambda _: None)
        if status == 429:
            assert error.value.retry_after == 3
    finally:
        await client.cleanup()
    assert len(requests) == 1


@pytest.mark.parametrize('reply', [
    [('response.output_text.delta', {'delta': 'cut'})],
    [('response.failed', {'response': {'error': {'message': 'failed'}}})],
    [('response.incomplete', {'response': {'status': 'incomplete', 'output': [CALL]}})],
    {'status': 'incomplete', 'output': [CALL]}, {'output': [dict(CALL, arguments='{')]},
    {'output': [CALL, CALL]}, {'output': []}])
async def test_incomplete_or_invalid_responses_fail_closed(endpoint, reply):
    url, requests, replies = endpoint
    replies.append(reply)
    client = UniversalClient(url, 'local', 'local', api_mode='responses')
    try:
        with pytest.raises(NonRetryableError):
            await client.chat([], TOOLS, on_delta=lambda _: None)
    finally:
        await client.cleanup()
    assert len(requests) == 1 and requests[0][0] == '/v1/responses'


@pytest.mark.parametrize('status', ['failed', 'in_progress', 'cancelled'])
async def test_nonterminal_call_is_never_executed(endpoint, status):
    url, requests, replies = endpoint
    replies.append({'output': [dict(CALL, status=status)]})
    client = UniversalClient(url, 'local', 'gpt-6.3-astra')
    try:
        with pytest.raises(NonRetryableError):
            await client.chat([], TOOLS)
    finally:
        await client.cleanup()
    assert len(requests) == 1


async def test_responses_done_events_without_snapshot(endpoint):
    url, _, replies = endpoint
    replies.append([
        ('response.output_item.added', {'output_index': 0, 'item': {'type': 'message', 'content': []}}),
        ('response.output_text.done', {'output_index': 0, 'text': 'complete'}),
        ('response.completed', {'response': {'status': 'completed'}})])
    client = UniversalClient(url, 'local', 'gpt-6.3-astra')
    try:
        data = await client.chat([], on_delta=lambda _: None)
        assert data['choices'][0]['message']['content'] == 'complete'
    finally:
        await client.cleanup()


async def test_explicit_chat_no_probe_or_stream(endpoint):
    url, requests, replies = endpoint
    replies.append(web.Response(status=404))
    cfg = LLMConfig(provider='openai', base_url=url + '/chat/completions', model='gpt-5',
                    api_key='local', streaming={'enabled': False})
    client = LLM(cfg=AppConfig(llm=cfg))
    try:
        with pytest.raises(NonRetryableError):
            await client.ask([Message.user('test')], on_delta=lambda _: None)
    finally:
        await client.cleanup_backend()
    assert len(requests) == 1 and requests[0][0] == '/v1/chat/completions'
    assert 'stream' not in requests[0][1]
