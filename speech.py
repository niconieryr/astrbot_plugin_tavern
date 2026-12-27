"""Request-local speech declarations, public text filtering and acknowledgements."""

import json
import re

from astrbot.api import FunctionTool, ToolSet

from .clean import visible


def arguments(value):
    """Only accept an actual call's complete top-level argument object."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def strip_final_period(text):
    """Trim a chat bubble's ending without eating ASCII ellipses."""
    return re.sub(r"(?:[。．]+|(?<!\.)\.)\Z", "", text).rstrip()


def spoken_text(value, *, replay=False):
    raw = arguments(value).get("text")
    if not isinstance(raw, str):
        return ""
    raw = re.sub(
        r"【((?:媒体|图像)\d+(?:感受)?)】.*?(?:【/\1】|$)|【/(?:媒体|图像)\d+(?:感受)?】",
        "",
        raw,
        flags=re.S,
    )
    text = visible(raw)[0].strip()
    # Historical calls must still match the exact text sent by older versions.
    return text if replay else strip_final_period(text)


SAY = "say"
SAY_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string", "description": "本条要发的聊天原话。"}},
    "required": ["text"],
}
SAY_RULE = (
    "只用 say(text) 发言。每次调用发送一条独立 QQ 消息，需要几条就在同一次响应按顺序调用几次，不用等发送确认。"
    "短回复一条就好，按语义自然分条，禁止重复。只在 text 写公开原话，禁止附带普通文本、分析、后台标记或隐私。"
    "只有整轮结束的最后一次 say 才填写归档字段。之前的 say 只在 text 写正文，必需的归档字段填空字符串。"
    "本轮有真实工具结果或新附件时，在最后一条的 tool_summary 统一概括，按要求保留附件编号。"
    "若附件提示提及旧的回复工具，统一使用最后一次 say。"
)
HABIT_RULE = (
    "聊天时优先一句一个气泡。自然停顿、话锋一转或想补一句时，就在同一次响应里再调一次 say。"
    "每次 say 只写一个气泡，不把几条消息用换行塞在一起。只想说一句就发一条，"
    "需要连着读的解释放一起，不按标点硬拆，也不凑条数。示例只学节奏，按当前语境自己说。"
)
BEFORE_TOOL_RULE = (
    "预计搜索、画图或看视频要等一会儿时，优先顺着对方的话先接一句，"
    "同一次响应先调 say 再调实际工具。快速查询可直接查，连续查找不反复报进度。"
)
OPTIONAL_SPEECH = (
    "需要等待时，可以在同一次响应先用 say 接一句并同时调用真实工具。也可静默查。"
)
MIX_RULE = (
    "同一次响应还调用其他工具时，每条 say 的归档字段都留空，不报未完成的结果。"
    "工具结果回来后再用 say 作答，不重复已经发出的消息。"
)


class SayTool(FunctionTool):
    """Runner acknowledgement only. Real sends belong to the request's queue."""

    def __init__(self):
        super().__init__(name=SAY, description="发一条公开消息", parameters=SAY_SCHEMA)
        self.last = ""

    async def call(self, context, **kwargs):
        if not kwargs.get("text"):
            return "未发送，请勿重复。"
        return "本条已交给聊天通道，无需重复。完成查询后用 say 作答。"


def install(turn):
    tools = getattr(turn.request, "func_tool", None)
    if (
        not tools
        or not tools.tools
        or not turn.config.get("structured", True)
        or not turn.config.get("intermediate_reply", True)
        or tools.get_tool(SAY)
        or tools.get_tool("soliumbra_reply")
    ):
        return
    # Never register globally or mutate a persona's shared tool list.
    turn.request.func_tool = ToolSet(tools=[*tools.tools, SayTool()])


def drop_echo(msg):
    """The live Gemini call already contains the same public text as the host."""
    content = msg.get("content")
    if isinstance(content, list):
        msg["content"] = [p for p in content if p.get("type") != "text"]
    else:
        msg.pop("content", None)
