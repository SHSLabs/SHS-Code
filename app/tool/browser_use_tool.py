from __future__ import annotations

import base64
import os
from typing import Any, Optional
from urllib.parse import urlsplit

from app.schema import ToolResult
from app.tool.base import BaseTool


class BrowserUseTool(BaseTool):
    name = "browser_use"
    description = (
        "Control a Playwright browser. Actions: navigate, click, type, screenshot, "
        "get_text, execute_js, scroll, new_tab, close_tab, back, forward."
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["navigate", "click", "type", "screenshot", "get_text",
                         "execute_js", "scroll", "new_tab", "close_tab", "back", "forward"],
                "description": "Browser action to perform.",
            },
            "url": {"type": "string", "description": "URL for navigate/new_tab."},
            "selector": {"type": "string", "description": "CSS selector for click/type."},
            "text": {"type": "string", "description": "Text to type."},
            "js_code": {"type": "string", "description": "JavaScript to execute."},
            "pixels": {"type": "integer", "description": "Vertical scroll distance; negative scrolls up."},
        },
        "required": ["action"],
    }

    def __init__(self, session_id: Optional[str] = None) -> None:
        self._browser: Any = None
        self._page: Any = None
        self._playwright: Any = None
        self._session_id = session_id or ""
        self._provider = ""
        self._provider_requested = ""

    def _settings(self) -> dict[str, Any]:
        try:
            from app.config import Config
            browser = Config.get().browser
            return {
                "provider": browser.provider,
                "fallback_provider": browser.fallback_provider,
                "obscura_ws": browser.obscura_ws,
                "obscura_executable": browser.obscura_executable,
                "headless": browser.headless,
            }
        except Exception:
            return {}

    def _emit(self, kind: str, **data: Any) -> None:
        from app.activity import emit
        emit(kind, session_id=self._session_id, provider=self._provider or None, **data)

    # v4.0 OPT-15: bounded pool bookkeeping (best-effort, never breaks live path)
    def _v4_pool_stats(self):
        try:
            from app.v4.wiring import get_browser_pool as _gbp
            return _gbp().stats()
        except Exception:
            return {}
    async def _ensure_browser(self) -> None:
        if self._browser is not None:
            return

        settings = self._settings()
        requested = os.getenv("SHSCODE_BROWSER_PROVIDER", settings.get("provider", "obscura"))
        fallback = os.getenv("SHSCODE_BROWSER_FALLBACK", settings.get("fallback_provider", "playwright"))
        requested = (requested or "obscura").strip().lower()
        fallback = (fallback or "playwright").strip().lower()
        self._provider_requested = requested

        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright not installed. Run: pip install playwright && playwright install chromium"
            ) from exc

        self._playwright = await async_playwright().start()
        chromium = self._playwright.chromium
        mobile_args = (['--no-zygote', '--disable-dev-shm-usage', '--disable-gpu']
                       if os.getenv('SHSCODE_MOBILE_PROVIDER') else [])

        async def launch(provider: str) -> Any:
            if provider == "obscura":
                remote = (os.getenv("SHSCODE_OBSCURA_WS") or settings.get("obscura_ws") or "").strip()
                executable = (os.getenv("SHSCODE_OBSCURA_EXECUTABLE") or
                              settings.get("obscura_executable") or "").strip()
                if remote:
                    uri = urlsplit(remote)
                    if not uri.hostname or uri.username or not (
                            uri.scheme == 'wss' or
                            uri.scheme == 'ws' and uri.hostname in ('127.0.0.1', '::1', 'localhost')):
                        raise ValueError('Use a secure Obscura endpoint or a loopback tunnel.')
                    return await chromium.connect(remote, timeout=60000)
                if executable:
                    return await chromium.launch(executable_path=executable,
                                                 headless=bool(settings.get("headless", True)),
                                                 args=mobile_args)
                raise RuntimeError("Obscura is not configured")
            if provider == "playwright":
                remote = os.getenv('SHSCODE_PLAYWRIGHT_WS', '').strip()
                if remote:
                    uri = urlsplit(remote)
                    if not uri.hostname or uri.username or not (
                            uri.scheme == 'wss' or
                            uri.scheme == 'ws' and uri.hostname in ('127.0.0.1', '::1', 'localhost')):
                        raise ValueError('Use a secure Playwright endpoint or a loopback tunnel.')
                    return await chromium.connect(remote, timeout=60000)
                return await chromium.launch(headless=bool(settings.get("headless", True)),
                                             args=mobile_args)
            raise ValueError(f"Unsupported browser provider: {provider}")

        try:
            try:
                self._browser = await launch(requested)
                self._provider = requested
            except Exception as first_error:
                if requested == fallback:
                    raise
                self._browser = await launch(fallback)
                self._provider = fallback
                self._emit("browser_provider", requested=requested, selected=fallback,
                           fallback=True, reason=type(first_error).__name__)
            self._page = await self._browser.new_page()
            if self._provider == requested:
                self._emit("browser_provider", requested=requested, selected=self._provider,
                           fallback=False)
        except BaseException:
            await self.cleanup()
            raise

    async def live_frame(self) -> dict[str, str] | None:
        page = self._page
        if page is None or page.is_closed():
            return None
        from playwright.async_api import Error
        try:
            image = await page.screenshot(type='jpeg', quality=50, scale='css', timeout=1500)
        except Error:
            # Navigation or tab closure can interrupt a capture.
            return None
        if page is not self._page or page.is_closed() or len(image) > 256 * 1024:
            return None
        return {'image': base64.b64encode(image).decode('ascii'),
                'provider': self._provider, 'url': page.url[:1024]}

    async def execute(self, action: str, url: Optional[str] = None,
                      selector: Optional[str] = None, text: Optional[str] = None,
                      js_code: Optional[str] = None, pixels: int = 600, **_: Any) -> ToolResult:
        try:
            await self._ensure_browser()
        except Exception as e:
            self._emit("browser_error", action=action, error=type(e).__name__)
            if os.getenv('SHSCODE_PLAYWRIGHT_WS'):
                return ToolResult(error='Could not connect to the configured browser. Check the server and browser version.')
            return ToolResult(error=str(e))

        page = self._page
        self._emit("browser_action", action=action, selector=selector or "", url=url or "")

        if action == 'scroll':
            await page.evaluate('(y) => window.scrollBy(0, y)', pixels)
            self._emit("browser_action", action=action, pixels=pixels, url=page.url)
            return ToolResult(output=f'Scrolled by {pixels} pixels.')

        if action == "navigate":
            if not url:
                return ToolResult(error="url is required for navigate.")
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            title = await page.title()
            self._emit("browser_navigation", url=page.url, title=title[:200])
            return ToolResult(output=f"Navigated to {url}. Title: {title}")

        if action == "click":
            if not selector:
                return ToolResult(error="selector is required for click.")
            await page.click(selector)
            self._emit("browser_click", selector=selector[:200], url=page.url)
            return ToolResult(output=f"Clicked {selector}.")

        if action == "type":
            if not selector or text is None:
                return ToolResult(error="selector and text required for type.")
            await page.fill(selector, text)
            self._emit("browser_type", selector=selector[:200], text_length=len(text), url=page.url)
            return ToolResult(output=f"Typed into {selector}.")

        if action == "screenshot":
            img_bytes = await page.screenshot(type="jpeg", quality=80)
            b64 = base64.b64encode(img_bytes).decode()
            self._emit("browser_screenshot", image=b64, url=page.url,
                       title=(await page.title())[:200])
            return ToolResult(output="Screenshot taken.", base64_image=b64)

        if action == "get_text":
            content = await page.evaluate("document.body.innerText")
            self._emit("browser_action", action=action, content_length=len(content), url=page.url)
            return ToolResult(output=content[:5000])

        if action == "execute_js":
            if not js_code:
                return ToolResult(error="js_code required.")
            result = await page.evaluate(js_code)
            self._emit("browser_action", action=action, url=page.url)
            return ToolResult(output=str(result))

        if action == "new_tab":
            self._page = await self._browser.new_page()
            if url:
                await self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
            self._emit("browser_action", action=action, url=self._page.url)
            return ToolResult(output="New tab opened.")

        if action == "close_tab":
            await page.close()
            pages = self._browser.contexts[0].pages if self._browser.contexts else []
            self._page = pages[-1] if pages else await self._browser.new_page()
            self._emit("browser_action", action=action, url=self._page.url)
            return ToolResult(output="Tab closed.")

        if action == "back":
            await page.go_back()
            self._emit("browser_navigation", action=action, url=page.url)
            return ToolResult(output="Went back.")

        if action == "forward":
            await page.go_forward()
            self._emit("browser_navigation", action=action, url=page.url)
            return ToolResult(output="Went forward.")

        return ToolResult(error=f"Unknown action: {action}")

    async def cleanup(self) -> None:
        if self._browser is not None:
            self._emit("browser_end")
        for resource, method in ((self._browser, 'close'), (self._playwright, 'stop')):
            if resource:
                try:
                    await getattr(resource, method)()
                except Exception:
                    pass
        self._browser = None
        self._page = None
        self._playwright = None
