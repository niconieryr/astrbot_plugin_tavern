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


def attach_returns(calls, detail):
    """Only the last tool batch in the immediately following step is new."""
    body = detail["request"]
    results = []
    for msg in reversed(body.get("contents") or body.get("contexts") or []):
        if msg.get("role") in ("assistant", "model"):
            break
        if msg.get("role") == "tool":
            results.insert(
                0, (msg.get("tool_call_id"), msg.get("name"), msg.get("content"))
            )
        batch = []
        for part in msg.get("parts") or []:
            if not isinstance(part, dict):
                continue
            response = part.get("functionResponse") or part.get("function_response")
            if isinstance(response, dict):
                data = response.get("response")
                if isinstance(data, dict) and "content" in data:
                    data = data["content"]
                batch.append((response.get("id"), response.get("name"), data))
        results[:0] = batch
    pending = [call for call in calls if not call.get("reply")]
    for index, (key, name, value) in enumerate(results):
        # Gemini may use the function name itself as a placeholder ID.
        # Do not guess a match across different concrete IDs.
        matches = [
            call
            for call in pending
            if (not name or call["name"] == name)
            and (call.get("id") or call["name"]) == (key or name)
        ]
        if not matches:
            continue
        if len(matches) > 1:
            count = sum(
                (k or n) == (key or name) and n == name for k, n, _ in results[index:]
            )
            if count != len(matches):
                continue
        call = matches[0]
        pending.remove(call)
        call.update(result=value, source=detail["source"])


def read_result(result):
    if result is None:
        return {"status": "empty"}
    texts = []
    size = 0
    for part in result.content or []:
        text = getattr(part, "text", None)
        if not isinstance(text, str):
            text = "〔非文本内容已隐藏〕"
        size += len(text)
        if size > MAX_BODY:
            return {"status": "limited"}
        if text.lstrip().startswith(("{", "[")):
            try:
                text = encode(clean(json.loads(text))).decode()
            except ValueError:
                pass
        texts.append(text)
    return {
        "status": "error" if getattr(result, "isError", False) else "returned",
        "source": "hook",
        "result": clean("\n".join(texts)),
    }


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

    def tool_result(self, step, name, arguments, result):
        """Capture execution even if a tool ends the agent loop without another POST."""
        try:
            self.expire()
            key = step.get("detail_id")
            if key not in self.items:
                return
            deadline, scope, raw = self.items[key]
            data = json.loads(raw)
            args = clean(arguments or {})
            call = next(
                (
                    c
                    for c in data["output"]["calls"]
                    if not c.get("reply")
                    and "status" not in c
                    and c["name"] == name
                    and c["args"] == args
                ),
                None,
            )
            if call is None:
                return
            call.update(read_result(result))
            updated = encode(data)
            if (
                len(updated) > MAX_BODY
                or self.total + len(updated) - len(raw) > MAX_TOTAL
            ):
                call.pop("result", None)
                call["status"] = "limited"
                updated = encode(data)
                if (
                    len(updated) > MAX_BODY
                    or self.total + len(updated) - len(raw) > MAX_TOTAL
                ):
                    return
            self.items[key] = (deadline, scope, updated)
            self.total += len(updated) - len(raw)
            step["responses"] = step.get("responses", 0) + 1
        except Exception:
            step["result_error"] = True

    def detail(self, key, traces):
        selected = next((s for s in traces if s.get("detail_id") == key), None)
        if selected is None:
            return None
        timeline = []
        selected_data = None
        remaining = TTL
        for step in reversed(traces):
            if step["turn_id"] != selected["turn_id"]:
                continue
            info = {
                "step": step["step"],
                "at": step["at"],
                "transport": step["transport"],
            }
            data = self.get(step.get("detail_id"))
            if data:
                remaining = min(remaining, data["remaining"])
                info["output"] = data["output"]
                if (
                    timeline
                    and "output" in timeline[-1]
                    and timeline[-1]["step"] + 1 == step["step"]
                ):
                    attach_returns(timeline[-1]["output"]["calls"], data)
                if step.get("detail_id") == key:
                    selected_data = data
            timeline.append(info)
        if selected_data is None:
            return None
        return {**selected_data, "timeline": timeline, "remaining": remaining}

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
