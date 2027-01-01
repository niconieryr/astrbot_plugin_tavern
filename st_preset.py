"""Read SillyTavern's saved Chat Completion prompts without running its UI."""

import asyncio
import json

import httpx

from .sillytavern import AssemblyError, ERRORS, SETTINGS, connection


def preset_entries(settings):
    if settings.get("main_api") != "openai":
        raise AssemblyError(ERRORS["api"])
    # These are the live, saved switches. The named preset file may be older.
    oai = settings.get("oai_settings") or settings
    prompts = oai.get("prompts")
    if not isinstance(prompts, list) or not prompts:
        raise AssemblyError("未找到已保存的条目，请在酒馆打开聊天补全预设并等待保存。")

    # SillyTavern 1.19's OpenAI prompt manager uses global dummy ID 100001.
    # The first group can instead be the legacy 100000 order.
    order = next(
        (
            group["order"]
            for group in oai.get("prompt_order", [])
            if str(group.get("character_id")) == "100001"
        ),
        [],
    )
    by_id = {}
    for prompt in prompts:
        key = prompt["identifier"]
        if not isinstance(key, str) or not key or key in by_id:
            raise AssemblyError("预设条目标识缺失或重复，请检查酒馆预设。")
        by_id[key] = prompt

    def text(value):
        return value if isinstance(value, str) else ""

    def entry(key, position=None, enabled=None):
        prompt = by_id.get(key, {})
        triggers = prompt.get("injection_trigger")
        item = {
            "identifier": key,
            "name": text(prompt.get("name")) or key,
            "position": position,
            "enabled": enabled,
            "missing": key not in by_id,
            "marker": prompt.get("marker") is True,
            "role": text(prompt.get("role")),
            "content": text(prompt.get("content")),
            "triggers": [t for t in triggers if isinstance(t, str)]
            if isinstance(triggers, list)
            else [],
        }
        if prompt.get("injection_position") == 1:
            for field, default in (("depth", 4), ("order", 100)):
                value = prompt.get("injection_" + field)
                item[field] = value if type(value) is int else default
        return item

    entries = []
    listed = set()
    for position, ref in enumerate(order, 1):
        key = ref["identifier"]
        if not isinstance(key, str) or not key:
            raise AssemblyError("预设顺序中存在无效的条目标识。")
        listed.add(key)
        entries.append(entry(key, position, ref.get("enabled") is True))
    entries.extend(entry(key) for key in by_id if key not in listed)
    return {"name": text(oai.get("preset_settings_openai")), "entries": entries}


def _extract(body):
    return preset_entries(json.loads(json.loads(body)["settings"]))


async def read_preset(config):
    origin, _ = connection(config)
    try:
        async with httpx.AsyncClient(
            base_url=origin, trust_env=False, follow_redirects=False, timeout=10
        ) as client:
            csrf = await client.get("/csrf-token")
            csrf.raise_for_status()
            token = csrf.json()["token"]
            if not isinstance(token, str) or not token:
                raise ValueError
            async with client.stream(
                "POST", SETTINGS, json={}, headers={"X-CSRF-Token": token}
            ) as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 64 * 1024 * 1024:
                        raise AssemblyError(
                            "酒馆设置响应超过 64 MiB，无法列出预设条目。"
                        )
        # The endpoint also returns all other presets. Never forward that payload.
        return await asyncio.to_thread(_extract, body)
    except AssemblyError:
        raise
    except (httpx.HTTPError, OSError):
        raise AssemblyError(
            "连接酒馆失败，请检查已保存的本机端口和酒馆服务。"
        ) from None
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise AssemblyError("无法读取酒馆的预设格式，请检查聊天补全设置。") from None
