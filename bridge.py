"""Send-only Gemini projection for AstrBot 4.30.5's native agent runner."""

import inspect
from contextlib import aclosing
from functools import wraps
from weakref import WeakValueDictionary

from astrbot.api import FunctionTool, ToolSet, logger
from astrbot.api.provider import LLMResponse

from .clean import visible
from .preset import Preset

NAME = "soliumbra_reply"
REPLY = FunctionTool(
    name=NAME,
    description="提交本轮最终消息。需要查资料或播放时先单独调用真实工具，完成后再提交。",
    parameters={
        "type": "object",
        "properties": {
            "game_content": {
                "type": "string",
                "description": "直接发给对方的夏目安安的原话，无角色名前缀",
            },
            "summary": {
                "type": "string",
                "description": "只概括公开的聊天事实，至多八十字，不推测心理",
            },
        },
        "required": ["game_content"],
    },
)


class Bridge:
    def __init__(self):
        self.preset = Preset()
        self.active = WeakValueDictionary()
        self.bindings = {}

    def start(self, turn):
        if not self.bind(turn.provider):
            return False
        self.active[id(turn.parts)] = turn
        return True

    def finish(self, turn):
        self.active.pop(id(turn.parts), None)

    def prepare(self, provider, kwargs):
        # The runner passes the request's own list on each tool step. Identity
        # isolates simultaneous requests even for identical prompts and cids.
        parts = kwargs.get("extra_user_content_parts")
        turn = self.active.get(id(parts))
        if (
            turn is None
            or turn.parts is not parts
            or turn.provider is not provider
            or kwargs.get("conversation_id") != turn.cid
            or kwargs.get("prompt") is not None
            or not kwargs.get("contexts")
        ):
            return None, kwargs
        try:
            messages = [
                m.copy()
                if isinstance(m, dict)
                else {
                    **m.model_dump(),
                    "_turn_continuation": getattr(m, "_turn_continuation", False),
                }
                for m in kwargs["contexts"]
            ]
            tools = kwargs.get("func_tool")
            allowed = not tools or not tools.get_tool(NAME)
            modalities = provider.provider_config.get("modalities")
            projected = self.preset.project(
                turn, messages, allowed and (not modalities or "tool_use" in modalities)
            )
            if projected is None:
                return None, kwargs
            request = {**kwargs, "contexts": projected}
            if turn.structured:
                # Private wire declaration only. Never install a callable in AstrBot.
                request["func_tool"] = ToolSet(
                    tools=[*(tools.tools if tools else []), REPLY]
                )
            return turn, request
        except Exception as exc:
            logger.warning("安安酒馆组装失败，本次沿用原请求 (%s)", type(exc).__name__)
            return None, kwargs

    def complete(self, turn, reply):
        if reply.role == "err":
            return
        raw = reply.completion_text or ""
        summary = ""
        names = reply.tools_call_name
        if turn.structured and NAME in names:
            keep = [i for i, n in enumerate(names) if n != NAME]
            answers = [
                args
                for n, args in zip(names, reply.tools_call_args)
                if n == NAME and isinstance(args, dict)
            ]
            reply.tools_call_name = [names[i] for i in keep]
            reply.tools_call_args = [reply.tools_call_args[i] for i in keep]
            reply.tools_call_ids = [reply.tools_call_ids[i] for i in keep]
            reply.tools_call_extra_content = {
                k: v
                for k, v in reply.tools_call_extra_content.items()
                if k in reply.tools_call_ids
            }
            if not keep:
                reply.role = "assistant"
                answer = answers[0] if answers else {}
                if isinstance(answer.get("game_content"), str):
                    raw = answer["game_content"]
                if isinstance(answer.get("summary"), str):
                    summary = visible(answer["summary"])[0]
            else:
                raw = ""
        body, short = visible(raw)
        if not reply.tools_call_name:
            if not body and (
                raw or not (reply.result_chain and reply.result_chain.chain)
            ):
                body = "刚才那句没说清楚，等我重新捋捋。"
            self.preset.remember(turn, body, summary or short)
        if body != reply.completion_text:
            reply.completion_text = body
        reply.reasoning_content = ""

    def bind(self, provider):
        if id(provider) in self.bindings:
            return all(
                getattr(provider, attr, None) is wrapper
                for attr, wrapper, *_ in self.bindings[id(provider)][1]
            )
        if getattr(provider, "provider_config", {}).get(
            "type"
        ) != "googlegenai_chat_completion" or not callable(
            getattr(provider, "_prepare_conversation", None)
        ):
            return False
        ask = getattr(provider, "text_chat", None)
        stream = getattr(provider, "text_chat_stream", None)
        if not (
            inspect.iscoroutinefunction(ask)
            and inspect.isasyncgenfunction(stream)
            and all(
                "extra_user_content_parts" in inspect.signature(fn).parameters
                for fn in (ask, stream)
            )
        ):
            return False

        @wraps(ask)
        async def chat(*args, **kwargs):
            turn, request = (
                self.prepare(provider, kwargs) if not args else (None, kwargs)
            )
            answer = await ask(*args, **request)
            if turn:
                self.complete(turn, answer)
            return answer

        @wraps(stream)
        async def streaming(*args, **kwargs):
            turn, request = (
                self.prepare(provider, kwargs) if not args else (None, kwargs)
            )
            async with aclosing(stream(*args, **request)) as source:
                async for item in source:
                    if turn:
                        # Gemini sends the complete text in the final item. Do not
                        # leak a partial hidden tag, even when split across chunks.
                        if item.is_chunk:
                            continue
                        self.complete(turn, item)
                        if (
                            item.completion_text
                            and not item.tools_call_name
                            and item.role != "err"
                        ):
                            yield LLMResponse(
                                "assistant",
                                completion_text=item.completion_text,
                                is_chunk=True,
                            )
                    yield item

        pairs = []
        for key, fn in (("text_chat", chat), ("text_chat_stream", streaming)):
            pairs.append((key, fn, key in vars(provider), vars(provider).get(key)))
            setattr(provider, key, fn)
        self.bindings[id(provider)] = (provider, pairs)
        return True

    def close(self):
        self.active.clear()
        self.preset.notes.clear()
        for provider, pairs in self.bindings.values():
            for attr, wrapper, existed, old in pairs:
                if getattr(provider, attr, None) is wrapper:
                    if existed:
                        setattr(provider, attr, old)
                    else:
                        delattr(provider, attr)
        self.bindings.clear()
