"""Run SillyTavern's Chat Completion dry run against the host's loopback UI."""

import asyncio
import hashlib
import json
import re
from contextlib import suppress
from contextvars import Context
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from .context_policy import measure

SCRIPT = Path(__file__).with_name("st_prompt.js").read_text(encoding="utf-8")
ERRORS = {
    "api": "请在本机 SillyTavern 选择「聊天补全」并保存预设。",
    "card": "未找到唯一角色。请在酒馆选择单张角色卡，或填写准确的 .png 文件名。",
    "empty": "SillyTavern 未返回提示词，请检查聊天补全预设和上下文额度。",
    "layout": "SillyTavern 返回的提示词结构不兼容。",
    "history": "SillyTavern 未完整保留对话。请启用聊天历史，调大酒馆上下文或缩小近期对话预算。",
}


class AssemblyError(ValueError):
    """Safe to display in the authenticated console. Never include request data."""


def connection(config):
    port = config.get("st_port", 8000)
    if type(port) is not int or not 1 <= port <= 65535:
        raise AssemblyError("SillyTavern 端口应为 1 到 65535 的整数。")
    name = config.get("st_character", "")
    if not isinstance(name, str) or len(name) > 255 or any(c in name for c in "\r\n\0"):
        raise AssemblyError("SillyTavern 角色卡请填写单行名称或文件名，最多 255 字。")
    return f"http://127.0.0.1:{port}", name.strip()


# Allow only the local app shell, character/lore data and local token counting.
# Suppress chat reads as well as writes, provider discovery, secrets and generation.
GET = {"/", "/version", "/csrf-token", "/script.js", "/lib.js", "/style.css"}
STATIC = ("/scripts/", "/lib/", "/dist/", "/css/", "/locales/", "/webfonts/", "/img/")
READ = {
    "/api/settings/get",
    "/api/characters/all",
    "/api/characters/get",
    "/api/worldinfo/get",
    "/api/tokenizers/openai/count",
    "/api/tokenizers/openai/encode",
}
EMPTY = {
    "/api/chats/recent",
    "/api/groups/all",
    "/api/avatars/get",
    "/api/chats/get",
    "/api/backgrounds/folders",
}


SETTINGS = "/api/settings/get"
CHARACTERS = "/api/characters/all"
SNAPSHOTS = (SETTINGS, CHARACTERS)
DISCOVER = "/api/extensions/discover"
THIRD_PARTY = "/scripts/extensions/third-party/"
CHAT = re.compile(
    r"[^:\s]+:(?:FriendMessage:|GroupMessage:(?:[1-9][0-9]{0,19}_)?)"
    r"[1-9][0-9]{0,19}"
)


def keep_chats(values):
    if (
        not isinstance(values, list)
        or any(not isinstance(v, str) or not CHAT.fullmatch(v) for v in values)
        or len(set(values)) != len(values)
        or len("\n".join(values)) > 32000
    ):
        raise ValueError("常驻名单无效或重复，请重新选择 QQ 群聊或私聊。")
    return frozenset(values)


async def revision(response):
    # The settings response includes every preset. Use the server's ETag to
    # avoid transferring that entire body from Playwright to Python each turn.
    return (
        response.headers.get("etag") or hashlib.sha256(await response.body()).digest()
    )


async def read_only(route, origin, snapshots=None, *, extensions=False):
    req = route.request
    path = urlsplit(req.url).path
    if not req.url.startswith(origin + "/"):
        return await route.abort()
    if req.method == "GET" and (path == DISCOVER or path.startswith(THIRD_PARTY)):
        if not extensions:
            return await route.abort()
        if path == DISCOVER or path.endswith("/manifest.json"):
            # Installing or upgrading an extension need not touch settings.json.
            response = await route.fetch(max_redirects=0)
            try:
                if response.status != 200:
                    return await route.abort()
                if snapshots is not None:
                    snapshots[path] = await revision(response)
                return await route.fulfill(response=response)
            finally:
                await response.dispose()
    if req.method == "GET" and (path in GET or path.startswith(STATIC)):
        return await route.continue_()
    if req.method != "POST":
        return await route.abort()
    if path not in READ:
        if path == "/api/backgrounds/all":
            return await route.fulfill(json={"images": [], "config": {}})
        return await route.fulfill(json=[] if path in EMPTY else {})
    if path != SETTINGS:
        return await route.continue_()
    response = await route.fetch(max_redirects=0)
    try:
        if response.status != 200:
            return await route.abort()
        if snapshots is not None:
            snapshots[path] = await revision(response)
        data = await response.json()
        settings = json.loads(data["settings"])
        settings.update(firstRun=False, active_group=None)
        settings.setdefault("power_user", {})["auto_load_chat"] = False
        # Only the interactive UI installs, updates and configures extensions.
        # Preserve the native disabled list and extension-specific settings.
        if extensions and data.get("enable_extensions"):
            settings.setdefault("extension_settings", {}).update(
                autoConnect=False, notifyUpdates=False, apiKey=""
            )
        else:
            settings["extension_settings"] = {}
            data["enable_extensions"] = False
        data["enable_extensions_auto_update"] = False
        data["settings"] = json.dumps(settings, ensure_ascii=False)
        await route.fulfill(
            body=json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            content_type="application/json",
        )
    finally:
        await response.dispose()


class Session:
    """One isolated browser context per conversation. Never move it to another."""

    def __init__(self, browser, origin, character, *, extensions=False):
        self.browser = browser
        self.origin = origin
        self.character = character
        self.extensions = extensions
        self.context = self.page = None
        self.snapshots = {}
        self.used = monotonic()

    async def open(self):
        self.context = await self.browser.new_context(
            service_workers="block", accept_downloads=False
        )
        await self.context.route(
            "**/*",
            lambda route: read_only(
                route, self.origin, self.snapshots, extensions=self.extensions
            ),
        )
        if self.extensions:
            await self.context.route_web_socket("**/*", lambda ws: ws.close())
            # A manifest in the catalog does not imply its module loaded.
            await self.context.add_init_script("""
                window.tavernLoadedScripts = new Set()
                document.addEventListener('load', ({ target }) => {
                    if (target instanceof HTMLScriptElement && target.src)
                        window.tavernLoadedScripts.add(target.src)
                }, true)
            """)
        self.page = await self.context.new_page()
        # Character lists can be tens of MB. Let Chromium receive the original
        # response directly, observing only its version when an ETag is present.
        async with self.page.expect_response(self.origin + CHARACTERS) as cards:
            await self.page.goto(self.origin, wait_until="domcontentloaded")
        response = await cards.value
        if not response.ok:
            raise AssemblyError(ERRORS["card"])
        self.snapshots[CHARACTERS] = await revision(response)
        await self.page.wait_for_function("window.SillyTavern?.getContext")
        await self.page.evaluate("""() => new Promise(resolve => {
            const ctx = SillyTavern.getContext()
            ctx.eventSource.on(ctx.eventTypes.APP_READY, () => resolve(true))
        })""")
        self.headers = await self.page.evaluate(
            "() => SillyTavern.getContext().getRequestHeaders()"
        )

    async def unchanged(self, path):
        # Use this page's cookies and CSRF header only for these two loopback reads.
        client = self.context.request
        if path in SNAPSHOTS:
            response = await client.post(
                self.origin + path, headers=self.headers, data={}, max_redirects=0
            )
        else:
            response = await client.get(self.origin + path, max_redirects=0)
        try:
            return response.ok and self.snapshots.get(path) == await revision(response)
        finally:
            await response.dispose()

    async def matches(self, origin, character):
        if (
            self.origin != origin
            or self.character != character
            or self.page.is_closed()
        ):
            return False
        checks = await asyncio.gather(
            *(self.unchanged(p) for p in self.snapshots), return_exceptions=True
        )
        return all(p in self.snapshots for p in SNAPSHOTS) and all(
            check is True for check in checks
        )

    async def generate(self, rows):
        return await self.page.evaluate(
            SCRIPT, {"character": self.character, "rows": rows}
        )

    async def close(self):
        if self.context is not None:
            with suppress(Exception):
                await self.context.close()


class PagePool:
    """Idle pages in LRU order. A busy key reserves one slot until its dry run ends."""

    LIMIT = 4
    PARALLEL = 2
    IDLE = 15 * 60
    INTERVAL = 30

    def __init__(self):
        self.gate = asyncio.Condition()
        self.idle = {}
        self.busy = set()
        self.targets = frozenset()
        # Ordered by acquisition so a late completion cannot re-pin an old CID.
        self.owners = {}
        self.driver = self.browser = self.reaper = None
        self.closed = False

    async def launch(self):
        if self.browser and self.browser.is_connected():
            return
        await self.stop_browser()
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise AssemblyError("请为 AstrBot 安装 Playwright 和 Chromium。") from None
        self.driver = await async_playwright().start()
        try:
            self.browser = await self.driver.chromium.launch()
        except asyncio.CancelledError:
            await self.stop_browser()
            raise
        except Exception:
            await self.stop_browser()
            raise AssemblyError(
                "无法启动 Chromium，请检查 Playwright 的浏览器安装。"
            ) from None

    async def stop_browser(self):
        self.idle.clear()
        self.owners.clear()
        if self.browser:
            with suppress(Exception):
                await self.browser.close()
            self.browser = None
        if self.driver:
            with suppress(Exception):
                await self.driver.stop()
            self.driver = None

    def pinned(self):
        latest = {
            chat: key for key, chat in self.owners.items() if chat in self.targets
        }
        return set(latest.values())

    def unpin(self, chat):
        for key, owner in list(self.owners.items()):
            if chat == owner:
                self.owners.pop(key)

    async def prune(self, reserve=0):
        pinned = self.pinned()
        count = len(self.idle) + len(self.busy) - len(pinned) + reserve
        for key, session in list(self.idle.items()):
            if key in pinned:
                continue
            if count > self.LIMIT or monotonic() - session.used >= self.IDLE:
                self.owners.pop(key, None)
                count -= 1
                await self.idle.pop(key).close()

    async def expire(self):
        while True:
            await asyncio.sleep(self.INTERVAL)
            async with self.gate:
                await self.prune()
                if not self.idle and not self.busy:
                    await self.stop_browser()
                    self.reaper = None
                    return

    async def close(self):
        async with self.gate:
            self.closed = True
            self.gate.notify_all()
            if self.reaper:
                self.reaper.cancel()
                with suppress(asyncio.CancelledError):
                    await self.reaper
                self.reaper = None
            await self.stop_browser()

    async def acquire(self, key, chat):
        async with self.gate:
            await self.gate.wait_for(
                lambda: (
                    self.closed
                    or (key not in self.busy and len(self.busy) < self.PARALLEL)
                )
            )
            if self.closed:
                raise AssemblyError("酒馆插件正在重载，请稍后重试。")
            await self.launch()
            if not self.reaper:
                self.reaper = asyncio.create_task(self.expire(), context=Context())
            await self.prune(int(key not in self.idle and chat not in self.targets))
            session = self.idle.pop(key, None)
            if chat:
                self.owners.pop(key, None)
                self.owners[key] = chat
            self.busy.add(key)
            return session

    async def release(self, key, session, keep):
        async with self.gate:
            self.busy.remove(key)
            self.gate.notify_all()
            if keep and not self.closed and session.browser is self.browser:
                session.used = monotonic()
                self.idle[key] = session
                await self.prune()
            else:
                self.owners.pop(key, None)
                if session:
                    await session.close()

    async def run(self, key, origin, character, rows, *, chat="", extensions=False):
        session = await self.acquire(key, chat)
        keep = False
        try:
            reused = False
            if session and session.extensions == extensions:
                reused = await session.matches(origin, character)
            if not reused:
                if session:
                    await session.close()
                session = Session(
                    self.browser, origin, character, extensions=extensions
                )
                await session.open()
            if rows is None:
                # Preload the application only. No history, generation or model.
                keep = True
                return None, reused
            result = await session.generate(rows)
            keep = isinstance(result, dict) and bool(result.get("messages"))
            return result, reused
        finally:
            # A timeout while waiting for the gate must not strand a busy key.
            await asyncio.shield(self.release(key, session, keep))


def combine(turn, projected, result):
    """Replace history slots with complete AstrBot records, preserving tool pairs."""
    if not isinstance(result, dict):
        raise AssemblyError(ERRORS["layout"])
    if isinstance(error := result.get("error"), str):
        raise AssemblyError(ERRORS.get(error, ERRORS["layout"]))
    messages = result.get("messages")
    if not isinstance(messages, list) or not turn.st_rows:
        raise AssemblyError(ERRORS["empty"])
    output = [projected[0].copy()]
    cursor = 1
    slot = chars = count = 0
    for item in messages:
        if not isinstance(item, dict):
            raise AssemblyError(ERRORS["layout"])
        if "slot" in item:
            if item != {"slot": slot} or slot >= len(turn.st_rows):
                raise AssemblyError(ERRORS["history"])
            end = turn.st_rows[slot][0] + 1
            output.extend(projected[cursor:end])
            cursor = end
            slot += 1
            continue
        role, text = item.get("role"), item.get("content")
        if role not in ("system", "user", "assistant") or not isinstance(text, str):
            raise AssemblyError(ERRORS["layout"])
        count += 1
        chars += len(text)
        # Gemini takes only the first system message. Keep later depth and
        # post-history instructions in place instead of silently losing them.
        if role == "system" and len(output) == 1:
            output[0]["content"] += "\n\n" + text
        elif role == "system":
            output.append({"role": "user", "content": "【酒馆指令】\n" + text})
        else:
            output.append({"role": role, "content": text})
    if not chars:
        raise AssemblyError(ERRORS["empty"])
    if slot != len(turn.st_rows):
        raise AssemblyError(ERRORS["history"])
    output.extend(projected[cursor:])
    turn.sizes["SillyTavern"] = chars
    turn.stats.update(st_prompts=count, after=measure(output))
    return output


class SillyTavern:
    def __init__(self):
        self.pool = PagePool()

    async def close(self):
        await self.pool.close()

    async def assemble(self, turn, projected):
        origin, name = connection(turn.config)
        extensions = turn.config.get("st_extensions", False)
        rows = tuple((role, text) for _, role, text in turn.st_rows)
        # A result can only be reused within this turn. A warm page still scans
        # fresh dialogue on each new request, even with an identical session id.
        key = (origin, name, extensions, rows)
        if turn.st_cache and turn.st_cache[0] == key:
            _, result, reused, elapsed = turn.st_cache
        else:
            scope = ("preview",) if turn.simulate else ("chat", turn.scope)
            started = monotonic()
            try:
                async with asyncio.timeout(25):
                    result, reused = await self.pool.run(
                        scope,
                        origin,
                        name,
                        rows,
                        chat="" if turn.simulate else turn.st_origin,
                        extensions=extensions,
                    )
                elapsed = round((monotonic() - started) * 1000)
            except AssemblyError:
                raise
            except TimeoutError:
                raise AssemblyError(
                    "SillyTavern 组装超时，请检查端口、登录状态和预设。"
                ) from None
            except Exception:  # noqa: BLE001 - never expose page errors containing dialogue
                raise AssemblyError(
                    "无法读取本机 SillyTavern，请检查服务、端口及版本。"
                ) from None
        messages = combine(turn, projected, result)
        turn.st_cache = key, result, reused, elapsed
        turn.stats.update(st_reused=reused, st_ms=elapsed)
        if turn.simulate:
            if extensions:
                turn.stats.update(
                    st_extensions=result.get("loaded", []),
                    st_missing=result.get("missing", []),
                )
            turn.stats.update(
                st_character=result.get("character"), st_preset=result.get("preset")
            )
        return messages
