"""Resolve only Google's signed grounding links on demand in the inspector."""

import asyncio
import re
import time
from urllib.parse import urlsplit

import aiohttp

from .native_search import URL_TOOL

REDIRECT = re.compile(
    r"https://vertexaisearch\.cloud\.google\.com/grounding-api-redirect/"
    r"[A-Za-z0-9_=-]{1,4096}"
)


def safe_target(value):
    if not value or len(value) > 8192 or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        return ""
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme in ("https", "http")
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and parsed.port != 0
        ):
            return value
    except ValueError:
        pass
    return ""


class Targets:
    def __init__(self):
        self.cache = {}
        self.slots = asyncio.Semaphore(4)

    async def resolve(self, calls, port):
        links = dict.fromkeys(
            row["url"]
            for call in calls
            if call.get("name") == URL_TOOL and call.get("source") == "google_native"
            for row in call.get("result", [])
            if REDIRECT.fullmatch(row["url"])
        )
        links = list(links)[:20]
        if not links:
            return {}
        proxy = f"http://127.0.0.1:{port}" if port else None
        async with aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=5),
            trust_env=False,
            auto_decompress=False,
        ) as session:

            async def lookup(url):
                async with self.slots:
                    key = (port, url)
                    expires, cached = self.cache.get(key, (0, ""))
                    if expires > time.monotonic():
                        return cached
                    target = ""
                    try:
                        # Never follow Location or request the destination page.
                        async with session.get(
                            url, proxy=proxy, allow_redirects=False
                        ) as response:
                            if response.status in (301, 302, 303, 307, 308):
                                target = safe_target(response.headers.get("Location"))
                    except (aiohttp.ClientError, OSError, ValueError):
                        pass
                    if len(self.cache) >= 256:
                        self.cache.pop(next(iter(self.cache)))
                    self.cache[key] = (
                        time.monotonic() + (3600 if target else 60),
                        target,
                    )
                    return target

            values = await asyncio.gather(*(lookup(url) for url in links))
        return {u: v for u, v in zip(links, values) if v}
