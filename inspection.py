"""Opt-in local snapshots. Never read headers, query strings or reasoning."""

import asyncio
import json
import re
import secrets
import time
from contextlib import contextmanager, nullcontext, suppress
from contextvars import ContextVar
from astrbot.api import logger
from .cache_report import compare
from .gallery import request_pictures, turn_gallery
from .trace_store import TraceStore, encode, room_id
from .input_view import continuations, live_inputs, new_inputs, input_steps
from .message_time import timing_fields
from .native_search import Searches, observe_stream, restore_urls
from .visuals import report as visual_report

_CURRENT = ContextVar("tavern_request", default=None)
HIDDEN = "〔已隐藏〕"
SENSITIVE = re.compile(
    r"authorization|cookie|password|passwd|secret|apikey|accesstoken|refreshtoken|"
    r"^token$|signature|encrypted|privatekey|headers|fileuri|imageurl|audiourl|"
    r"inlineData|fileData|serverparts|searchsuggestions|renderedcontent|"
    r"^think(nya)?$|^reasoning(content)?$|^analysis$|^key$",
    re.I,
)
CREDENTIAL = re.compile(
    r"""(?i)(\b(?:bearer\s+|(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|secret|token|cookie|authorization|thought[_-]?signature|密码)["']?\s*[:=：]\s*["']?(?:bearer\s+)?))[^,\s"'&;}]+"""
)
BLOB = re.compile(
    r"data:[^,\s]{1,100};base64,[A-Za-z0-9+/=_-]+|(?:sk-|AIza)[\w-]{20,}|[A-Za-z0-9+/=_-]{600,}"
)


PRIVATE_TEXT = re.compile(
    r"<(think|thinking|think_nya|thought|reasoning|analysis)\b[^>]*>.*?(?:</\1\s*>|$)",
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


def chat_identity(turn):
    if recipient := turn.sender.get("recipient_id"):
        # A system wakeup belongs to the existing DM. Keep the peer's nickname.
        return room_id(turn.bot_id, "", recipient, turn.scope), ""
    key = room_id(turn.bot_id, turn.group_id, turn.sender.get("id"), turn.scope)
    name = turn.group_name if turn.group_id else turn.sender.get("name")
    return key, clean(str(name or ""))[:100].strip()


def attach_returns(calls, detail):
    """Only the last tool batch in the immediately following step is new."""
    body = detail["request"]
    results = []
    for msg in reversed(
        body.get("contents") or body.get("contexts") or body.get("messages") or []
    ):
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
    pending = [
        call
        for call in calls
        if not call.get("reply")
        and not call.get("blocked")
        and call.get("source") != "google_native"
    ]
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
    for part in result.content or []:
        text = getattr(part, "text", None)
        if not isinstance(text, str):
            text = "〔非文本内容已隐藏〕"
        if text.lstrip().startswith(("{", "[")):
            try:
                filtered = clean(json.loads(text))
                if filtered != json.loads(text):
                    text = encode(filtered).decode()
            except ValueError:
                pass
        texts.append(text)
    return {
        "status": "error" if getattr(result, "isError", False) else "returned",
        "source": "hook",
        "result": clean("\n".join(texts)),
    }


class Inspector:
    def __init__(self, path=None):
        self.store = TraceStore(path)
        self.hooks = []
        self.generation = 0

    def bind(self, provider):
        client = getattr(provider, "_http_client", None)
        if (
            client is None
            and getattr(provider, "provider_config", {}).get("type")
            == "openai_chat_completion"
        ):
            client = getattr(getattr(provider, "client", None), "_client", None)
        hooks = getattr(client, "event_hooks", {}).get("request")
        if not isinstance(hooks, list) or any(h is hooks for h, _ in self.hooks):
            return

        async def observe(request):
            state = _CURRENT.get()
            if not state or state[0] is not provider:
                return
            try:
                if request.method != "POST" or not request.url.path.endswith(
                    (":generateContent", ":streamGenerateContent", "/chat/completions")
                ):
                    return
                capture = state[1]
                capture["searches"] = Searches()
                body = json.loads(request.content)
                if isinstance(body, dict) and (
                    "contents" in body or "messages" in body
                ):
                    source = "gemini" if "contents" in body else "openai"
                    capture.update(source=source, body=clean(body))
                    capture["pictures"] = []
                    capture["pictures"] = await asyncio.to_thread(
                        request_pictures,
                        body,
                        self.store,
                        capture["active"],
                        capture["command"],
                    )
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
            with turn.playback.bind() if turn and turn.playback else nullcontext():
                yield
        finally:
            _CURRENT.reset(token)

    def watch_stream(self, provider, stream):
        state = _CURRENT.get()
        if state and state[0] is provider:
            return observe_stream(stream, state[1])
        return stream

    def observe_reply(self, capture, reply):
        with suppress(AttributeError, LookupError, TypeError, ValueError):
            capture["searches"].complete(reply)

    def begin(self, turn):
        if turn.media_notes:
            turn.media_notes.step = len(turn.steps) + 1
        turn.capture = None
        if turn.config.get("inspect_body") and not turn.cleared:
            turn.capture = {
                "searches": Searches(),
                "generation": self.generation,
                "request_at": int(time.time()),
                "started": time.monotonic(),
                "source": "projected",
                "body": None,
                "active": [v for v, _ in turn.inputs],
                "command": bool(turn.artroom and turn.artroom.delivered.get("command")),
            }
            self.bind(turn.provider)
            self.store.notify()

    def finish(self, turn, request, output, step):
        capture, turn.capture = turn.capture, None
        if not capture or capture["generation"] != self.generation or turn.cleared:
            return
        try:
            if "started" in capture:
                step["request_at"] = capture["request_at"]
                step["duration_ms"] = round(
                    (time.monotonic() - capture["started"]) * 1000
                )
            if step["step"] == 1:
                step.update(turn.timing)
            if turn.sender.get("recipient_id"):
                step["proactive"] = True
            body = capture["body"]
            images = capture.get("pictures", [])
            if body is None:
                tools = request.get("func_tool")
                try:
                    images = request_pictures(
                        {"contexts": request["contexts"]},
                        self.store,
                        capture.get("active", []),
                        capture.get("command"),
                    )
                except Exception:
                    pass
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
            if searches := capture.get("searches"):
                native = list(searches.rows())
                if native:
                    output = {**output, "calls": native + output["calls"]}
                    step["tools"] = [row["name"] for row in native] + step.get(
                        "tools", []
                    )
            data = {
                "source": capture["source"],
                "model": turn.model.rsplit(":", 1)[0],
                "request": body,
                "output": clean(output),
            }
            extra = list(continuations(request.get("contexts", [])))
            if turn.media_notes and turn.media_notes.rows:
                data["media"] = clean(turn.media_notes.rows)
            if visuals := visual_report(turn):
                data["visuals"] = clean(visuals)
            if len(turn.inputs) > 1:
                data["inputs"] = clean(live_inputs(turn))
                step["followup_count"] = len(data["inputs"]) - 1
            elif extra:
                step["followup_count"] = len(extra)
                data["followup"] = clean(extra[-1])
            step["scope_ref"] = turn.scope
            step["detail_id"] = secrets.token_hex(16)
            room, name = chat_identity(turn)
            self.store.save(
                step, data, initial=True, room=room, name=name, pictures=images
            )
        except Exception as exc:
            step.pop("detail_id", None)
            step["detail_error"] = True
            logger.warning("透视请求未能保存 (%s)", type(exc).__name__)

    def tool_result(self, step, name, arguments, result):
        """Capture execution even if a tool ends the agent loop without another POST."""
        try:
            data = self.get(step.get("detail_id"))
            if not data:
                return
            args = clean(arguments or {})
            call = next(
                (
                    c
                    for c in data["output"]["calls"]
                    if not c.get("reply")
                    and not c.get("blocked")
                    and "status" not in c
                    and c["name"] == name
                    and c["args"] == args
                ),
                None,
            )
            if call is None:
                return
            call.update(read_result(result))
            step["responses"] = step.get("responses", 0) + 1
            self.store.save(step, data)
        except Exception as exc:
            step["result_error"] = True
            logger.warning("透视工具返回未能保存 (%s)", type(exc).__name__)

    def get(self, key):
        return self.store.get(key)

    def detail(self, key, room=None):
        steps = self.store.steps(key, room)
        if not steps:
            return None
        timeline = []
        starts = {s["step"] for s in input_steps(steps)}
        seen = 0
        selected = None
        previous, at, seq, ref = self.store.previous_start(key)
        images = self.store.images(steps[0]["turn_id"])
        media = []
        visuals = []
        sources = {}
        for index, step in enumerate(steps):
            data = self.get(step["detail_id"])
            media = data.get("media", media)
            visuals = data.get("visuals", visuals)
            sources[step["step"]] = data.get("source")
            if step["step"] == 1:
                if ref and step.get("scope_ref") and ref != step["scope_ref"]:
                    previous = None
            elif not timeline or timeline[-1]["step"] + 1 != step["step"]:
                previous = None
            try:
                report = compare(previous, data)
            except (TypeError, AttributeError, KeyError, ValueError, RecursionError):
                report = {"status": "unavailable"}
            if step["step"] == 1 and previous:
                report.update(previous_at=at, previous_seq=seq)
            step["comparison"] = report
            previous = data
            if timeline and timeline[-1]["step"] + 1 == step["step"]:
                attach_returns(timeline[-1]["output"]["calls"], data)
                with suppress(AttributeError, LookupError, TypeError, ValueError):
                    restore_urls(timeline[-1], steps[index - 1], data)
            info = {k: step[k] for k in ("step", "at", "transport", "detail_id")} | {
                "output": data["output"]
            }
            if images:
                info["images"] = [img for img in images if img["step"] == step["step"]]
            if step["step"] in starts:
                if step["step"] == 1:
                    info.update(timing_fields(step))
                questions = new_inputs(data, seen)
                if questions:
                    info.update(questions[0])
                    if len(questions) > 1:
                        info["more_inputs"] = questions[1:]
                seen = max(seen, len(data.get("inputs", [])), 1)
            timeline.append(info)
            if step["detail_id"] == key:
                selected = data
        if selected is None:
            return None
        return {
            **selected,
            "requests": steps,
            "timeline": timeline,
            "gallery": turn_gallery(images, sources, visuals),
            "media": media,
            "visuals": visuals,
        }

    def pause(self):
        self.generation += 1
        self.store.notify()

    def close(self):
        self.pause()
        self.store.close()
        for hooks, fn in self.hooks:
            if fn in hooks:
                hooks.remove(fn)
        self.hooks.clear()
