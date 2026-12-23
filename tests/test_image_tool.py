"""Offline checks for the image agent tool's request and workspace handling."""
from unittest.mock import MagicMock, AsyncMock

import pytest

from app.tool.image_gen import ImageGenerationTool


@pytest.mark.asyncio
async def test_image_connection_and_download(monkeypatch, tmp_path):
    import aiohttp
    from app.config import Config

    tool = ImageGenerationTool()
    monkeypatch.delenv('FAL_KEY', raising=False)
    assert 'FAL_KEY' in (await tool.execute('test')).error
    monkeypatch.setenv('FAL_KEY', 'test-key')
    monkeypatch.setattr(Config, 'get', lambda: MagicMock(workspace_dir=tmp_path))
    client = MagicMock()
    session = client.return_value.__aenter__.return_value = MagicMock()
    monkeypatch.setattr(aiohttp, 'ClientSession', client)
    response = session.post.return_value.__aenter__.return_value = MagicMock()
    response.json = AsyncMock(return_value={'images': [{'url': 'https://example.invalid/result'}]})
    download = session.get.return_value.__aenter__.return_value = MagicMock(content_type='image/jpeg')
    download.read = AsyncMock(return_value=b'fixture')
    result = await tool.execute('red/blue', size='512x256')
    assert not result.error
    assert session.post.call_args.kwargs['headers']['Authorization'] == 'Key test-key'
    assert session.post.call_args.kwargs['json']['image_size'] == {'width': 512, 'height': 256}
    path, = (tmp_path / 'images').glob('*.jpg')
    assert path.read_bytes() == b'fixture'
    download.content_type = 'text/html'
    assert (await tool.execute('another')).error
    assert list(path.parent.iterdir()) == [path]
