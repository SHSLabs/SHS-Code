"""Stateless Responses wire format for the agent's Chat-shaped history."""
from __future__ import annotations

import json
from urllib.parse import urlsplit, urlunsplit

from app.exceptions import NonRetryableError, TokenLimitExceeded


PATHS = {'chat': '/chat/completions', 'responses': '/responses'}


def split_endpoint(url: str) -> tuple[str, str]:
    parsed = urlsplit(url)
    path = parsed.path.rstrip('/')
    for mode, suffix in PATHS.items():
        if path.endswith(suffix):
            return urlunsplit(parsed._replace(path=path[:-len(suffix)])), mode
    return urlunsplit(parsed._replace(path=path)), 'auto'


def reasoning_model(model: str) -> bool:
    name = model.lower().rsplit('/', 1)[-1]
    return name == 'gpt-6.3-astra' or name.startswith(('gpt-5', 'o1', 'o3', 'o4', 'codex'))


def input_items(messages, reasoning):
    items = []
    for msg in messages:
        role, content = msg['role'], msg.get('content')
        if role == 'tool':
            items.append({'type': 'function_call_output', 'call_id': msg['tool_call_id'],
                          'output': content or ''})
            continue
        calls = msg.get('tool_calls') or []
        if calls:
            items.extend(reasoning.get(calls[0]['id'], ()))
        if content or not calls:
            items.append({'role': role, 'content': content or ''})
        for call in calls:
            fn = call['function']
            items.append({'type': 'function_call', 'call_id': call['id'],
                          'name': fn['name'], 'arguments': fn.get('arguments') or '{}'})
    return items


def payload(model, messages, tools, max_tokens, temperature, effort, reasoning):
    body = {'model': model, 'input': input_items(messages, reasoning),
            'max_output_tokens': max_tokens, 'store': False}
    if effort != 'default':
        body['reasoning'] = {'effort': effort}
    if reasoning_model(model) or effort != 'default':
        body['include'] = ['reasoning.encrypted_content']
    else:
        body['temperature'] = temperature
    if tools:
        # Responses otherwise defaults to strict schemas, making optional parameters mandatory.
        body['tools'] = [{'type': 'function', 'strict': False, **t['function']} for t in tools]
        body['tool_choice'] = 'auto'
        body['parallel_tool_calls'] = True
    return body


def check_status(data):
    error = data.get('error') or {}
    if isinstance(error, dict) and error.get('code') == 'context_length_exceeded':
        raise TokenLimitExceeded('Provider context length exceeded')
    if error:
        detail = error.get('message') if isinstance(error, dict) else error
        raise NonRetryableError(f'Provider error: {str(detail)[:400]}')
    if data.get('status', 'completed') != 'completed':
        reason = (data.get('incomplete_details') or {}).get('reason') or data['status']
        raise NonRetryableError(f'Incomplete response: {reason}')


def completion(data, reasoning):
    check_status(data)
    text, calls, encrypted = [], [], []
    seen = set()
    for item in data.get('output') or []:
        kind = item.get('type')
        if kind == 'message':
            for part in item.get('content') or []:
                if part.get('type') == 'output_text':
                    text.append(part['text'])
                elif part.get('type') == 'refusal':
                    text.append(part['refusal'])
        elif kind == 'reasoning' and item.get('encrypted_content'):
            encrypted.append({'type': 'reasoning', 'summary': item.get('summary') or [],
                              'encrypted_content': item['encrypted_content']})
        elif kind == 'function_call':
            call_id = item.get('call_id')
            if (not call_id or call_id in seen or not item.get('name')
                    or item.get('status', 'completed') != 'completed'):
                raise NonRetryableError('Invalid Responses function call')
            seen.add(call_id)
            arguments = item.get('arguments') or '{}'
            try:
                if not isinstance(json.loads(arguments), dict):
                    raise ValueError
            except (ValueError, TypeError) as exc:
                raise NonRetryableError('Invalid Responses function arguments') from exc
            calls.append({'id': call_id, 'type': 'function',
                          'function': {'name': item['name'], 'arguments': arguments}})
    content = ''.join(text) or data.get('output_text') or None
    if not content and not calls:
        raise NonRetryableError('Provider returned no text or function calls')
    if calls and encrypted:
        reasoning[calls[0]['id']] = encrypted
        if len(reasoning) > 100:
            reasoning.pop(next(iter(reasoning)))
    message = {'role': 'assistant', 'content': content, 'tool_calls': calls or None}
    return {'choices': [{'message': message, 'finish_reason': 'tool_calls' if calls else 'stop'}],
            'usage': data.get('usage') or {}}


async def stream(events, on_delta, reasoning):
    items, parts, ids = {}, {}, {}
    text = {}
    async for event in events:
        if event is None:
            break
        kind = event.get('type')
        if event.get('error'):
            check_status(event)
        index = event.get('output_index', ids.get(event.get('item_id'), 0))
        if kind in ('response.output_text.delta', 'response.refusal.delta'):
            fragment = event['delta']
            text.setdefault(index, {}).setdefault(event.get('content_index', 0), []).append(fragment)
            on_delta(fragment)
        elif kind in ('response.output_text.done', 'response.refusal.done'):
            value = event['text'] if kind == 'response.output_text.done' else event['refusal']
            text.setdefault(index, {})[event.get('content_index', 0)] = [value]
        elif kind in ('response.output_item.added', 'response.output_item.done'):
            item = event['item']
            items[index] = item
            if item.get('id'):
                ids[item['id']] = index
        elif kind == 'response.function_call_arguments.delta':
            parts.setdefault(index, []).append(event['delta'])
        elif kind == 'response.function_call_arguments.done':
            parts[index] = [event['arguments']]
        elif kind in ('response.failed', 'response.incomplete', 'response.cancelled', 'error'):
            data = event.get('response') or event
            check_status(data)
            raise NonRetryableError(f"Incomplete response: {data.get('message') or kind}")
        elif kind == 'response.completed':
            data = event.get('response') or {}
            if not data.get('output'):
                output = []
                for i in sorted(items.keys() | parts.keys() | text.keys()):
                    item = items.get(i, {'type': 'message'})
                    if item['type'] == 'function_call':
                        if not item.get('arguments'):
                            item['arguments'] = ''.join(parts.get(i, []))
                    elif item['type'] == 'message' and not item.get('content'):
                        item['content'] = [{'type': 'output_text', 'text': ''.join(fragments)}
                                           for _, fragments in sorted(text.get(i, {}).items())]
                    output.append(item)
                data['output'] = output
            return completion(data, reasoning)
    raise NonRetryableError('Incomplete response: provider stream ended before response.completed')
