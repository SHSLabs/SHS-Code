from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import shutil
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from app.schema import ToolResult
from app.tool.base import BaseTool


def _obscura_on_path() -> str | None:
    for directory in os.get_exec_path():
        if not os.path.isabs(directory) or Path(directory).resolve().is_relative_to(Path.cwd()):
            continue
        for name in ('obscura', 'obscura-browser'):
            executable = shutil.which(os.path.join(directory, name))
            if not executable:
                continue
            path = Path(executable).resolve()
            if path.is_relative_to(Path.cwd()):
                continue
            # The unrelated PyPI encryption utility is also named obscura.
            if name == 'obscura' and not path.with_name('obscura-worker' + path.suffix).is_file():
                continue
            return executable
    return None


def _validate_endpoint(remote: str) -> None:
    uri = urlsplit(remote)
    if (not uri.hostname or uri.username is not None or uri.fragment or not (
            uri.scheme == 'wss' or uri.scheme == 'ws' and uri.hostname in ('127.0.0.1', '::1', 'localhost'))):
        raise ValueError('Use a secure browser WebSocket or a loopback tunnel.')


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
        self._tabs: list[Any] = []
        self._obscura: asyncio.subprocess.Process | None = None
        self._obscura_home: tempfile.TemporaryDirectory | None = None

    async def _start_obscura(self, executable: str, chromium: Any) -> Any:
        token = secrets.token_hex(32)
        env = {key: os.environ[key] for key in ('PATH', 'SYSTEMROOT', 'WINDIR', 'TMP', 'TEMP', 'TMPDIR')
               if key in os.environ}
        self._obscura_home = tempfile.TemporaryDirectory(prefix='obscura-')
        directory = self._obscura_home.name
        ready = Path(directory) / 'ready.json'
        self._obscura = await asyncio.create_subprocess_exec(
            executable, 'serve', '--host', '127.0.0.1', '--port', '0', '--ready-file', str(ready),
            cwd=directory, env={**env, 'HOME': directory, 'OBSCURA_CDP_TOKEN': token},
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        async with asyncio.timeout(10):
            while not ready.exists():
                if self._obscura.returncode is not None:
                    raise RuntimeError('Obscura exited before publishing its CDP endpoint.')
                await asyncio.sleep(0.05)
        address = json.loads(ready.read_text(encoding='utf-8'))
        port = address.get('port')
        if (address.get('pid') != self._obscura.pid or address.get('host') != '127.0.0.1'
                or type(port) is not int or not 0 < port < 65536):
            raise ValueError('Invalid Obscura endpoint.')
        return await chromium.connect_over_cdp(
            f'ws://127.0.0.1:{port}/devtools/browser', timeout=10000,
            headers={'Authorization': f'Bearer {token}'},
        )

    async def _stop_obscura(self) -> None:
        process, self._obscura = self._obscura, None
        if process and process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 3)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        if self._obscura_home:
            self._obscura_home.cleanup()
            self._obscura_home = None

    def _settings(self) -> dict[str, Any]:
        try:
            from app.config import Config
            browser = Config.get().browser
            return {
                "provider": browser.provider,
                "fallback_provider": browser.fallback_provider,
                "obscura_ws": browser.obscura_ws,
                "obscura_cdp": browser.obscura_cdp,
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

        async def launch(provider: str) -> str:
            remote = os.getenv('SHSCODE_PLAYWRIGHT_WS', '').strip()
            cdp = ''
            executable = None
            if provider == 'obscura':
                remote = (os.getenv('SHSCODE_OBSCURA_WS') or settings.get('obscura_ws') or '').strip()
                cdp = (os.getenv('SHSCODE_OBSCURA_CDP') or settings.get('obscura_cdp') or '').strip()
                if remote and cdp:
                    raise ValueError('Configure only one Obscura WebSocket protocol.')
                if not (remote or cdp):
                    executable = (os.getenv('SHSCODE_OBSCURA_EXECUTABLE') or
                                  settings.get('obscura_executable') or '').strip() or _obscura_on_path()
                    if not executable:
                        raise FileNotFoundError('Obscura not found. Configure an executable or WebSocket.')
            elif provider != 'playwright':
                raise ValueError('Unsupported browser provider.')
            if remote or cdp:
                _validate_endpoint(remote or cdp)
                connect = chromium.connect_over_cdp if cdp else chromium.connect
                self._browser = await connect(remote or cdp, timeout=60000)
                transport = 'cdp' if cdp else 'playwright-ws'
            elif executable and Path(executable).name.lower() in ('obscura', 'obscura.exe'):
                self._browser = await self._start_obscura(str(Path(executable).absolute()), chromium)
                transport = 'obscura-cdp'
            else:
                self._browser = await chromium.launch(executable_path=executable,
                                                      headless=bool(settings.get('headless', True)),
                                                      args=mobile_args)
                transport = 'executable' if executable else 'bundled'
            self._page = await self._browser.new_page()
            self._tabs.append(self._page)
            self._provider = provider
            return transport

        reason = ''
        try:
            try:
                transport = await launch(requested)
            except Exception as exc:
                if requested == fallback or fallback == 'none':
                    raise
                if self._browser is not None:
                    await self._browser.close()
                    self._browser = None
                await self._stop_obscura()
                reason = ('runtime not found' if isinstance(exc, FileNotFoundError) else
                          'invalid configuration' if isinstance(exc, ValueError) else 'startup failed')
                transport = await launch(fallback)
            self._emit('browser_provider', requested=requested, selected=self._provider,
                       fallback=bool(reason), reason=reason, transport=transport)
        except BaseException:
            await self.cleanup()
            raise

    async def live_frames(self):
        page = self._page
        retry = False
        if page is not None and not page.is_closed():
            from playwright.async_api import Error
            session = None
            latest = None

            async def receive(event):
                nonlocal latest
                image = event['data']
                if len(image.rstrip('=')) * 3 // 4 <= 256 * 1024:
                    latest = image
                with suppress(Error):
                    await session.send('Page.screencastFrameAck', {'sessionId': event['sessionId']})

            try:
                session = await page.context.new_cdp_session(page)
                session.on('Page.screencastFrame', receive)
                await session.send('Page.startScreencast', {
                    'format': 'jpeg', 'quality': 55, 'maxWidth': 960, 'maxHeight': 640,
                    'everyNthFrame': 1,
                })
                first_frame_deadline = asyncio.get_running_loop().time() + 1.5
                while page is self._page and not page.is_closed():
                    # Only the latest image survives transport backpressure.
                    if latest:
                        image, latest = latest, None
                        first_frame_deadline = None
                        yield {'image': image, 'provider': self._provider, 'url': page.url[:1024],
                               'stream': 'screencast'}
                    elif first_frame_deadline and asyncio.get_running_loop().time() > first_frame_deadline:
                        break
                    else:
                        yield None
                    await asyncio.sleep(1 / 12)
            except Error as exc:
                # Initial navigation can swap Chromium targets during attachment.
                retry = 'Not attached to an active page' in str(exc)
            finally:
                if session is not None:
                    session.remove_listener('Page.screencastFrame', receive)
                    with suppress(Error):
                        await session.send('Page.stopScreencast')
                    with suppress(Error):
                        await session.detach()

        while page is self._page:
            frame = await self.live_frame()
            yield {**frame, 'stream': 'snapshot'} if frame else None
            await asyncio.sleep(0.5)
            if retry:
                return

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
            reason = ('Browser runtime not found. Configure an executable or WebSocket.'
                      if isinstance(e, FileNotFoundError) else
                      'Invalid browser configuration. Check the provider and secure WebSocket protocol.'
                      if isinstance(e, ValueError) else
                      'Could not start the configured browser. Check installation, endpoint and browser version.')
            if isinstance(e.__cause__, ImportError):
                reason = str(e)
            self._emit('browser_error', action=action, error=reason)
            return ToolResult(error=reason)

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
            self._tabs.append(self._page)
            if url:
                await self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
            self._emit("browser_action", action=action, url=self._page.url)
            return ToolResult(output="New tab opened.")

        if action == "close_tab":
            await page.close()
            # A remote CDP browser may have other users' tabs in its default context.
            self._tabs = [tab for tab in self._tabs if not tab.is_closed()]
            if not self._tabs:
                self._tabs.append(await self._browser.new_page())
            self._page = self._tabs[-1]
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
        await self._stop_obscura()
        self._tabs.clear()
        self._browser = None
        self._page = None
        self._playwright = None
        self._provider = ''
