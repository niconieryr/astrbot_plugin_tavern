"""Short-lived, opt-in snapshots. Never read headers, query strings or reasoning."""

import asyncio
import json
import re
import secrets
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

_CURRENT = ContextVar("tavern_request", default=None)
TTL = 1800
MAX_BODY = 2 * 1024 * 1024
MAX_TOTAL = 12 * 1024 * 1024
HIDDEN = "〔已隐藏〕"
SENSITIVE = re.compile(
    r"authorization|cookie|password|passwd|secret|apikey|accesstoken|refreshtoken|"
    r"^token$|signature|encrypted|privatekey|headers|fileuri|imageurl|audiourl|"
    r"inlineData|fileData|serverparts|^think(nya)?$|^reasoning(content)?$|^analysis$|^key$",
    re.I,
)
CREDENTIAL = re.compile(
    r"""(?i)(\b(?:bearer\s+|(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|secret|token|cookie|authorization|thought[_-]?signature|密码)["']?\s*[:=：]\s*["']?(?:bearer\s+)?))[^,\s"'&;}]+"""
)
BLOB = re.compile(
    r"data:[^,\s]{1,100};base64,[A-Za-z0-9+/=_-]+|(?:sk-|AIza)[\w-]{20,}|[A-Za-z0-9+/=_-]{600,}"
)


PRIVATE_TEXT = re.compile(
    r"<(think|thinking|think_nya|reasoning|analysis)\b[^>]*>.*?(?:</\1\s*>|$)",
    re.I | re.S,
)


def clean(value, depth=0):
    if depth > 36:
        return "〔层级过深〕"
    if isinstance(value, dict):
        if value.get("thought") is True or value.get("type") == "think":
            return HIDDEN
        return {
            key: HIDDEN
            if SENSITIVE.search(re.sub(r"[-_]", "", str(key)))
            else clean(v, depth + 1)
            for key, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [clean(v, depth + 1) for v in value]
    if isinstance(value, str):
        value = PRIVATE_TEXT.sub(HIDDEN, value)
        return CREDENTIAL.sub(lambda m: m[1] + HIDDEN, BLOB.sub(HIDDEN, value))
    return value if value is None or type(value) in (int, float, bool) else HIDDEN


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


class Inspector:
    def __init__(self):
        self.items = OrderedDict()
        self.hooks = []
        self.generation = 0
        self.total = 0
        self.timer = None

    def bind(self, provider):
        hooks = getattr(getattr(provider, "_http_client", None), "event_hooks", {}).get(
            "request"
        )
        if not isinstance(hooks, list) or any(h is hooks for h, _ in self.hooks):
            return

        async def observe(request):
            state = _CURRENT.get()
            if not state or state[0] is not provider:
                return
            try:
                if request.method != "POST" or not request.url.path.endswith(
                    (":generateContent", ":streamGenerateContent")
                ):
                    return
                capture = state[1]
                if len(request.content) > MAX_BODY:
                    capture.update(source="projected", body=None)
                    return
                body = json.loads(request.content)
                if isinstance(body, dict) and "contents" in body:
                    capture.update(source="gemini", body=clean(body))
            except Exception:
                # Unread streams and alternate transports use the projection.
                return

        hooks.append(observe)
        self.hooks.append((hooks, observe))

    @contextmanager
    def tracking(self, turn):
        token = _CURRENT.set(
            (turn.provider, turn.capture) if turn and turn.capture is not None else None
        )
        try:
            yield
        finally:
            _CURRENT.reset(token)

    def begin(self, turn):
        turn.capture = None
        if turn.config.get("inspect_body") and not turn.cleared:
            turn.capture = {
                "generation": self.generation,
                "source": "projected",
                "body": None,
            }
            self.bind(turn.provider)

    def finish(self, turn, request, output, step):
        capture, turn.capture = turn.capture, None
        if not capture or capture["generation"] != self.generation or turn.cleared:
            return
        try:
            body = capture["body"]
            if body is None:
                tools = request.get("func_tool")
                body = clean(
                    {
                        "contexts": request["contexts"],
                        "tool_choice": request.get("tool_choice", "auto"),
                        "tools": [
                            dict(
                                name=t.name,
                                description=t.description,
                                parameters=t.parameters,
                            )
                            for t in tools.tools
                        ]
                        if tools
                        else [],
                    }
                )
            data = {
                "source": capture["source"],
                "model": turn.model.rsplit(":", 1)[0],
                "request": body,
                "output": clean(output),
            }
            raw = encode(data)
            if len(raw) > MAX_BODY:
                data.update(
                    source="limited", request={"notice": "本次请求过大，未保留请求体。"}
                )
                raw = encode(data)
            if len(raw) > MAX_BODY:
                return
            self.expire()
            while len(self.items) >= 40 or self.total + len(raw) > MAX_TOTAL:
                self.drop()
            key = secrets.token_hex(16)
            self.items[key] = (monotonic() + TTL, turn.scope, raw)
            self.total += len(raw)
            step["detail_id"] = key
            if self.timer is None:
                self.timer = asyncio.get_running_loop().call_later(TTL, self.tick)
        except Exception:
            step["detail_error"] = True

    def drop(self):
        _, (_, _, raw) = self.items.popitem(last=False)
        self.total -= len(raw)

    def expire(self):
        while self.items and next(iter(self.items.values()))[0] <= monotonic():
            self.drop()

    def tick(self):
        self.timer = None
        self.expire()
        if self.items:
            delay = next(iter(self.items.values()))[0] - monotonic()
            self.timer = asyncio.get_running_loop().call_later(max(0, delay), self.tick)

    def get(self, key):
        self.expire()
        if key in self.items:
            deadline, _, raw = self.items[key]
            return {**json.loads(raw), "remaining": max(0, int(deadline - monotonic()))}
        return None

    def clear(self, scope=None):
        if scope is None:
            self.generation += 1
            self.items.clear()
            self.total = 0
            if self.timer:
                self.timer.cancel()
                self.timer = None
        else:
            for key, (_, owner, raw) in list(self.items.items()):
                if owner == scope:
                    del self.items[key]
                    self.total -= len(raw)

    def close(self):
        self.clear()
        for hooks, fn in self.hooks:
            if fn in hooks:
                hooks.remove(fn)
        self.hooks.clear()
