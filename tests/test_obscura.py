import asyncio
import base64
import hashlib
import io
import json
import os
import tarfile
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from app.tool.browser_use_tool import BrowserUseTool, _obscura_on_path
from scripts import obscura_download
from tests import test_browser_runtime as fixtures

runtime = fixtures.runtime


@pytest.mark.parametrize('windows', [False, True])
def test_verified_pair_only(tmp_path, monkeypatch, windows):
    monkeypatch.setattr(obscura_download.platform, 'system', lambda: 'Windows' if windows else 'Linux')
    monkeypatch.setattr(obscura_download.platform, 'machine', lambda: 'AMD64')
    target = 'x86_64-windows.zip' if windows else 'x86_64-linux.tar.gz'
    suffix = '.exe' if windows else ''
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') if windows else tarfile.open(fileobj=archive, mode='w:gz') as bundle:
        for name in ('obscura' + suffix, 'obscura-worker' + suffix, '../unsafe'):
            if windows:
                bundle.writestr(name, b'fixture')
            else:
                info = tarfile.TarInfo(name)
                info.size = 7
                bundle.addfile(info, io.BytesIO(b'fixture'))
    data = archive.getvalue()
    monkeypatch.setattr(obscura_download.urllib.request, 'urlopen', lambda url, timeout: io.BytesIO(data))
    destination = tmp_path / 'runtime'
    with pytest.raises(ValueError, match='SHA-256'):
        obscura_download.download(destination)
    assert not list(tmp_path.iterdir())
    monkeypatch.setitem(obscura_download.SHA256, target, hashlib.sha256(data).hexdigest())
    binary = obscura_download.download(destination)
    assert binary.read_bytes() == b'fixture'
    assert {item.name for item in destination.iterdir()} == {'obscura' + suffix, 'obscura-worker' + suffix}
    with pytest.raises(FileExistsError):
        obscura_download.download(destination)


def test_discovery_ignores_unrelated_obscura(tmp_path, monkeypatch):
    monkeypatch.setenv('PATH', str(tmp_path))
    suffix = '.exe' if os.name == 'nt' else ''
    executable = tmp_path / ('obscura' + suffix)
    executable.touch(mode=0o755)
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    assert _obscura_on_path() is None
    (tmp_path / ('obscura-worker' + suffix)).touch(mode=0o755)
    assert _obscura_on_path() == str(executable)
    monkeypatch.chdir(tmp_path)
    assert _obscura_on_path() is None


@pytest.mark.parametrize('invalid', [True, False])
async def test_native_startup_and_teardown(runtime, monkeypatch, tmp_path, invalid):
    tool, driver = runtime
    executable = str(tmp_path / 'obscura')
    monkeypatch.setenv('SHSCODE_OBSCURA_EXECUTABLE', executable)
    monkeypatch.setenv('SHSCODE_BROWSER_FALLBACK', 'playwright')
    monkeypatch.setenv('CUSTOM_API_KEY', 'private')
    process = Mock(pid=1234, returncode=None, wait=AsyncMock())
    config = {}

    async def start(*args, **kwargs):
        assert args[:7] == (executable, 'serve', '--host', '127.0.0.1', '--port', '0', '--ready-file')
        config.update(kwargs)
        Path(args[7]).write_text(json.dumps({'pid': 1234, 'port': 42567,
                                             'host': 'example.org' if invalid else '127.0.0.1'}))
        return process

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', start)
    await tool._ensure_browser()
    try:
        token = config['env']['OBSCURA_CDP_TOKEN']
        assert len(token) >= 32 and 'CUSTOM_API_KEY' not in config['env']
        assert token not in str(tool._emit.call_args_list)
        if invalid:
            driver.chromium.connect_over_cdp.assert_not_called()
            assert tool._provider == 'playwright' and tool._obscura is None
        else:
            assert tool._provider == 'obscura'
            driver.chromium.connect_over_cdp.assert_awaited_once_with(
                'ws://127.0.0.1:42567/devtools/browser', timeout=10000, headers={'Authorization': 'Bearer ' + token})
            driver.chromium.launch.assert_not_called()
    finally:
        await tool.cleanup()
    process.terminate.assert_called_once()
    process.wait.assert_awaited_once()
    assert not Path(config['cwd']).exists()


@pytest.mark.skipif(not os.getenv('TEST_OBSCURA_EXECUTABLE'), reason='Set TEST_OBSCURA_EXECUTABLE for native CDP')
async def test_native_browser(monkeypatch):
    tool = BrowserUseTool()
    tool._settings = dict
    monkeypatch.setenv('SHSCODE_OBSCURA_EXECUTABLE', os.environ['TEST_OBSCURA_EXECUTABLE'])
    monkeypatch.setenv('SHSCODE_BROWSER_PROVIDER', 'obscura')
    monkeypatch.setenv('SHSCODE_BROWSER_FALLBACK', 'none')
    for name in ('SHSCODE_OBSCURA_WS', 'SHSCODE_OBSCURA_CDP'):
        monkeypatch.delenv(name, raising=False)
    try:
        result = await tool.execute('navigate', url='data:text/html,<body><h1>Hi!</h1><input id="i">'
                                    '<button onclick="document.querySelector(\'h1\').innerText=i.value">Go</button></body>')
        assert not result.error and tool._provider == 'obscura'
        process = tool._obscura
        assert process and process.returncode is None
        await tool.execute('type', selector='input', text='Confirmed')
        await tool.execute('click', selector='button')
        assert 'Confirmed' in (await tool.execute('get_text')).output
        assert base64.b64decode((await tool.execute('screenshot')).base64_image).startswith(b'\xff\xd8')
        stream = tool.live_frames()
        images = set()
        try:
            async with asyncio.timeout(5):
                async for frame in stream:
                    if frame:
                        assert frame['stream'] == 'screencast'
                        assert base64.b64decode(frame['image']).startswith(b'\xff\xd8')
                        images.add(frame['image'])
                        if len(images) >= 2:
                            break
                        await tool.execute('execute_js', js_code="document.body.style.backgroundColor='red'")
            assert len(images) >= 2
        finally:
            await stream.aclose()
        await tool.execute('new_tab', url='data:text/html,<body>Other</body>')
        assert (await tool.execute('get_text')).output == 'Other'
        await tool.execute('close_tab')
        assert 'Confirmed' in (await tool.execute('get_text')).output
    finally:
        await tool.cleanup()
    assert process.returncode is not None
