"""Run SillyTavern's Chat Completion dry run against the host's loopback UI."""

import asyncio
import json
from pathlib import Path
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


async def read_only(route, origin):
    req = route.request
    path = urlsplit(req.url).path
    if not req.url.startswith(origin + "/"):
        return await route.abort()
    if req.method == "GET" and (path in GET or path.startswith(STATIC)):
        return await route.continue_()
    if req.method != "POST":
        return await route.abort()
    if path not in READ:
        if path == "/api/backgrounds/all":
            return await route.fulfill(json={"images": [], "config": {}})
        return await route.fulfill(json=[] if path in EMPTY else {})
    if path != "/api/settings/get":
        return await route.continue_()
    response = await route.fetch(max_redirects=0)
    if response.status != 200:
        return await route.abort()
    data = await response.json()
    settings = json.loads(data["settings"])
    settings.update(firstRun=False, active_group=None)
    settings.setdefault("power_user", {})["auto_load_chat"] = False
    # No third-party scripts, stored chat variables or automatic connections.
    settings["extension_settings"] = {}
    data.update(enable_extensions=False, settings=json.dumps(settings))
    await route.fulfill(json=data)


async def dry_run(origin, character, rows):
    try:
        from playwright.async_api import Error as BrowserError
        from playwright.async_api import async_playwright
    except ImportError:
        raise AssemblyError("请为 AstrBot 安装 Playwright 和 Chromium。") from None
    async with async_playwright() as driver:
        try:
            browser = await driver.chromium.launch()
        except BrowserError:
            raise AssemblyError(
                "无法启动 Chromium，请检查 Playwright 的浏览器安装。"
            ) from None
        try:
            page = await browser.new_page(service_workers="block")
            await page.route("**/*", lambda route: read_only(route, origin))
            await page.goto(origin, wait_until="domcontentloaded")
            await page.wait_for_function("window.SillyTavern?.getContext")
            await page.evaluate("""() => new Promise(resolve => {
                const ctx = SillyTavern.getContext()
                ctx.eventSource.on(ctx.eventTypes.APP_READY, () => resolve(true))
            })""")
            return await page.evaluate(SCRIPT, {"character": character, "rows": rows})
        finally:
            await browser.close()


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
        self.capacity = asyncio.Semaphore(2)

    async def assemble(self, turn, projected):
        origin, name = connection(turn.config)
        rows = tuple((role, text) for _, role, text in turn.st_rows)
        # Reuse only inside this turn, e.g. after a search. A new user input
        # or follow-up forces another scan, even with an identical session id.
        key = (origin, name, rows)
        if turn.st_cache and turn.st_cache[0] == key:
            result = turn.st_cache[1]
        else:
            try:
                async with asyncio.timeout(25), self.capacity:
                    result = await dry_run(origin, name, rows)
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
        turn.st_cache = key, result
        if turn.simulate:
            turn.stats.update(
                st_character=result.get("character"), st_preset=result.get("preset")
            )
        return messages
