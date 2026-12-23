from __future__ import annotations
"""Image generation through FAL.ai."""
import os
from pathlib import Path
from uuid import uuid4
from app.config import Config
from app.tool.base import BaseTool
from app.schema import ToolResult


class ImageGenerationTool(BaseTool):
    name = "image_generate"
    description = (
        "Generate an image from a text prompt using FAL.ai. Requires FAL_KEY. "
        "Saves the image in the workspace's images directory."
    )
    parameters = {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "Image description prompt"},
            "size":   {"type": "string", "description": "e.g. 1024x1024", "default": "1024x1024"},
            "model":  {"type": "string", "description": "FAL model slug", "default": "fal-ai/flux/schnell"},
        },
        "required": ["prompt"],
    }

    async def execute(self, prompt: str, size: str = "1024x1024", model: str = "fal-ai/flux/schnell") -> ToolResult:
        fal_key = os.getenv("FAL_KEY", "")
        if fal_key:
            return await self._real_generate(prompt, size, model, fal_key)
        return ToolResult(error="Image generation requires FAL_KEY. Configure the Images connection first.")

    async def _real_generate(self, prompt: str, size: str, model: str, api_key: str) -> ToolResult:
        try:
            import aiohttp
            w, h = (size.split("x") + ["1024", "1024"])[:2]
            payload = {"prompt": prompt, "image_size": {"width": int(w), "height": int(h)}}
            headers = {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}
            async with aiohttp.ClientSession() as s:
                async with s.post(f"https://fal.run/{model}", json=payload, headers=headers) as r:
                    r.raise_for_status()
                    data = await r.json()
            url = (data.get("images") or [{}])[0].get("url", "")
            if url:
                out_dir = Path(Config.get().workspace_dir) / 'images'
                if out_dir.is_symlink():
                    return ToolResult(error='Choose a workspace with a regular images directory.')
                out_dir.mkdir(parents=True, exist_ok=True)
                async with aiohttp.ClientSession() as s:
                    async with s.get(url) as r:
                        r.raise_for_status()
                        suffix = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'}.get(r.content_type)
                        if not suffix:
                            return ToolResult(error='FAL returned an unsupported image type.')
                        fname = out_dir / f'{uuid4().hex}{suffix}'
                        image = await r.read()
                        if not image:
                            return ToolResult(error='FAL returned an empty image.')
                        with fname.open('xb') as out:
                            out.write(image)
                return ToolResult(output=f"Image saved to {fname}\nURL: {url}")
            return ToolResult(error="FAL returned no image URL")
        except Exception as e:
            return ToolResult(error=f"Image generation error: {e}")
