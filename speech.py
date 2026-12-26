"""A request-local speech channel carried by AstrBot's normal message stream."""

import json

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


def spoken_text(value):
    raw = arguments(value).get("text")
    return visible(raw)[0].strip() if isinstance(raw, str) else ""


SAY = "soliumbra_say"
SAY_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "description": "此刻要发到聊天里的简短原话。"}
    },
    "required": ["text"],
}
SAY_RULE = (
    "调用真实工具前想先说一句时，在同一次输出里调用 soliumbra_say(text) 和真实工具。"
    "画图、自拍等需要等待时，适合先用自己的口吻接一句。也可以直接调用真实工具。"
    "每步最多说一句，不重复报进度，不提前宣布成功。中途消息会作为你的独立发言，"
    "不用再复述。整轮只在最后填写总结，中途发言不计入工具摘要。"
)


class SayTool(FunctionTool):
    """Only acknowledge here. The runner publishes completion_text before tools."""

    def __init__(self):
        super().__init__(
            name=SAY,
            description="可选的中途发言。与要执行的工具一起调用，先说一句再做事。不能代替最终回复。",
            parameters=SAY_SCHEMA,
        )
        self.last = ""

    def select(self, reply):
        # Keep the signed call, response order and image indices intact.
        # Emit one cleaned message even if the model also wrote native text.
        body = ""
        for i, name in enumerate(reply.tools_call_name):
            if name != SAY:
                continue
            text = spoken_text(reply.tools_call_args[i])
            if body or text == self.last:
                text = ""
            reply.tools_call_args[i] = {"text": text}
            if text:
                body = self.last = text
        return body

    async def call(self, context, **kwargs):
        if not kwargs.get("text"):
            return "空白或重复发言已略过。请继续处理任务或提交最终回复。"
        return "中途正文已交给聊天通道，无需重复。继续处理任务，最后用 soliumbra_reply 收尾。"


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
