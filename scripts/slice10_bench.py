"""Local medians: python -m scripts.slice10_bench (no API key or external service)."""
import asyncio
import json
from statistics import median
from time import perf_counter

from aiohttp import web
from aiohttp.test_utils import TestServer

from app.agent.toolcall import ToolCallAgent
from app.config import LLMConfig
from app.llm.llm import OpenAIClient
from app.memory.short_term import ShortTermMemory
from app.schema import Function, Memory, Message, ToolCall, ToolResult
from app.tool.selector import ToolSelector


def report(name, samples):
    print(f'{name}: {median(samples) * 1000:.3f} ms')


def context():
    history = [Message.user(f'{i:02d} ' + 'alpha beta gamma delta ' * 160) for i in range(80)]
    memory = Memory(messages=history)
    expected = memory.token_estimate()
    estimates, trims = [], []
    for _ in range(11):
        start = perf_counter()
        for _ in range(100):
            assert memory.token_estimate() == expected
        estimates.append(perf_counter() - start)
        limited = ShortTermMemory(messages=[Message.user(m.content) for m in history],
                                  max_context_tokens=expected // 4)
        start = perf_counter()
        limited._trim()
        trims.append(perf_counter() - start)
        assert limited.token_estimate() <= expected // 4 and len(limited.messages) == 20
    report('100 warm context estimates', estimates)
    report('80 to 20 message trim', trims)


async def tools():
    agent = object.__new__(ToolCallAgent)
    names = ['code_search'] * 4 + ['file_write'] + ['code_search'] * 4
    agent._selector = ToolSelector(tool_names=list(dict.fromkeys(names)))
    calls = [ToolCall(id=str(i), function=Function(name=name, arguments='{}'))
             for i, name in enumerate(names)]
    agent.memory = Memory(messages=[Message.assistant(tool_calls=calls)])

    async def execute(name, args, tool_call_id):
        await asyncio.sleep(0.01)
        return ToolResult(output=tool_call_id)

    agent._execute_with_retry = execute
    samples = []
    for _ in range(11):
        start = perf_counter()
        result = await agent.act('')
        samples.append(perf_counter() - start)
        assert result == '\n'.join(map(str, range(9)))
    report('4 reads, write, 4 reads', samples)


async def http():
    sockets = set()

    async def handle(request):
        sockets.add(request.transport)
        body = await request.json()
        assert request.headers['Authorization'] == 'Bearer ' + body['messages'][0]['content']
        if not body.get('stream'):
            await asyncio.sleep(0.03)
            return web.json_response({'choices': [{'message': {'role': 'assistant', 'content': 'ab'}}]})
        res = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await res.prepare(request)
        for s in 'ab':
            chunk = {'choices': [{'delta': {'content': s}, 'index': 0}]}
            await res.write(f'data: {json.dumps(chunk)}\n\n'.encode())
            if s == 'a':
                await asyncio.sleep(0.03)
        await res.write(b'data: [DONE]\n\n')
        return res

    app = web.Application()
    app.router.add_post('/v1/chat/completions', handle)
    async with TestServer(app) as server:
        client = OpenAIClient(LLMConfig(base_url=str(server.make_url('/v1')), api_key='local-a'))
        first, total = [], []
        try:
            for i in range(12):
                key = 'local-b' if i % 2 else 'local-a'
                seen = []
                start = perf_counter()
                reply = await client.chat([{'role': 'user', 'content': key}], api_key=key,
                                          on_delta=lambda s: seen.append(perf_counter()))
                end = perf_counter()
                assert reply['choices'][0]['message']['content'] == 'ab'
                first.append((seen[0] if seen else end) - start)
                total.append(end - start)
        finally:
            await client.cleanup()
        report('first available text', first)
        report('complete reply', total)
        print('TCP connections for 12 alternating keys:', len(sockets))


async def main():
    context()
    await tools()
    await http()


if __name__ == '__main__':
    asyncio.run(main())
