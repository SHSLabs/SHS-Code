"""Regressions observed with real CLI and web conversations."""
import asyncio

import pytest


def test_rich_stream_prints_literal_reply(capsys):
    from app.cli import SKINS, _make_activity_printer
    printer = _make_activity_printer(SKINS['default'])
    printer('llm_start', {'model': 'test'})
    for text in ('Hello ', '[/x] বাংলা'):
        printer('llm_delta', {'text': text})
    printer('llm_end', {})
    assert 'Hello [/x] বাংলা' in capsys.readouterr().out


def test_rich_prompt_is_literal(capsys):
    from app.cli import SKINS, _print_message
    _print_message('user', 'Use [red] and [/x]', SKINS['default'])
    assert 'Use [red] and [/x]' in capsys.readouterr().out
