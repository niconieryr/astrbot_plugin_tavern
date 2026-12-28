"""Number only the images in the outgoing history. No files or provider calls."""

import re

SESSION = "astrbot_plugin_artroom:images:v1"
SEARCH_LABELS = {
    "image_search": "[搜图候选拼图 · 仅本轮，不计入图像编号]",
    "image_extract": "[网页配图拼图 · 仅本轮，不计入图像编号]",
    "image_view": "[搜图 · 放大查看]",
    "image_send": "[搜图 · 已发送选图]",
}
SEARCH_KINDS = {
    SEARCH_LABELS["image_search"]: "search_grid",
    SEARCH_LABELS["image_extract"]: "search_web_grid",
    SEARCH_LABELS["image_view"]: "search_view",
    SEARCH_LABELS["image_send"]: "search_sent",
}
GRID_KINDS = {"search_grid", "search_web_grid"}


def search_images(groups):
    """Replace host resend hints only for a verified tool result and its own cache entry."""
    for group in groups:
        names = {}
        paths = {}
        for msg in group[1:]:
            for call in msg.get("tool_calls") or []:
                if isinstance(call, dict):
                    names[call.get("id")] = (call.get("function") or {}).get("name")
            if msg["role"] == "tool":
                name = msg.get("name") or names.get(msg.get("tool_call_id"))
                content = msg.get("content")
                if name not in SEARCH_LABELS or not isinstance(content, str):
                    continue
                if match := CACHE_NOTICE.match(content):
                    paths[match[1]] = name
                    msg["content"] = content[match.end() :]
            elif (
                paths and msg["role"] == "user" and isinstance(msg.get("content"), list)
            ):
                clean = []
                for part in msg["content"]:
                    text = part.get("text") or ""
                    image = part.get("image_url")
                    if isinstance(image, dict) and image.get("id") in paths:
                        name = paths[image["id"]]
                        clean.append({"type": "text", "text": SEARCH_LABELS[name]})
                        part = {
                            **part,
                            "image_url": {k: v for k, v in image.items() if k != "id"},
                        }
                    elif any(
                        text.startswith(f"[Image from tool '{tool}', path='{p}'")
                        for p, tool in paths.items()
                    ):
                        if "(omitted:" in text:
                            clean.append(
                                {
                                    "type": "text",
                                    "text": "搜图附件未载入，请勿猜测或盲选。",
                                }
                            )
                        continue
                    clean.append(part)
                msg["content"] = clean
                paths.clear()


MODES = {"bot": "自拍", "text": "画图", "edit": "改图"}
TOOLS = {"bot": "artroom_selfie", "text": "artroom_draw", "edit": "artroom_edit"}
CACHE_NOTICE = re.compile(
    r"Image returned and cached at path='(.+?)'\. [^\r\n]*(?:\n\n|$)"
)
NOTICE = re.compile(
    r"^\[Image \d+( in quoted message)?: original path .+\]$", re.DOTALL
)
INLINE = re.compile(r"^data:image/(?:png|jpeg|jpg|webp);base64,", re.IGNORECASE)
GUIDE = (
    "本次请求中带有「图片 N」标签的用户来图和画室作品按时间统一编号。"
    "用户按内容或顺序指定时，从相应记录选取 N 传给 artroom_edit 的 image_number。"
    "以当前标签为准，历史正文中的旧编号可能已失效。没有匹配项或有歧义时先确认。"
    "images 是历史附注，不要在聊天正文复述标签。"
)


def record_images(turn, note):
    """Store links, never ordinal numbers, paths or copies of the input images."""
    if not turn.artroom:
        return
    output = turn.artroom.delivered
    if output:
        note["artwork"] = {k: output[k] for k in ("ids", "mode", "parent", "command")}


def clean_previews(parts, tool, paths):
    """Remove only the matching host captions and file IDs, never image bytes."""
    result = []
    for part in parts:
        if part.get("type") == "text":
            text = part.get("text", "")
            if any(
                text.startswith(f"[Image from tool '{tool}', path='{p}'") for p in paths
            ):
                if "(omitted:" in text:
                    result.append(
                        {"type": "text", "text": "画室预览不可用，请勿猜测画面。"}
                    )
                continue
        elif part.get("type") == "image_url":
            image = part.get("image_url")
            if isinstance(image, dict) and image.get("id") in paths:
                part = {
                    **part,
                    "image_url": {k: v for k, v in image.items() if k != "id"},
                }
        result.append(part)
    return result


def strip_upload_paths(parts):
    """Replace raw host upload path notices with neutral labels without numbering."""
    result = []
    for part in parts:
        if part.get("type") == "text" and (m := NOTICE.fullmatch(part.get("text", ""))):
            kind = "引用图" if m[1] else "用户来图"
            result.append({"type": "text", "text": f"[{kind}]"})
        else:
            result.append(part)
    return result


class PictureIndex:
    def __init__(self, turn):
        self.turn = turn
        self.targets = {}
        self.numbers = {}
        self.command = []

    def add(self, key, **target):
        number = len(self.targets) + 1
        self.targets[number] = {"key": key, **target}
        self.numbers[key] = number
        return number

    def annotate(self, parts, saved, current, token, *, expired=False):
        """Annotate provider copies only, after snapshot matching and history trimming."""
        turn = self.turn
        if not turn.artroom or turn.cleared:
            return parts, []
        original = saved or {}
        if not current and (
            not turn.sender.get("id")
            or (original.get("sender") or {}).get("id") != turn.sender["id"]
        ):
            return strip_upload_paths(parts), []
        output = turn.artroom.delivered if current else original.get("artwork", {})
        if output.get("command"):
            # The command carries its own artwork in a synthetic user request.
            # On replay it is represented by the assistant's label, not an upload.
            if not current:
                parts = [
                    p
                    for p in parts
                    if p.get("type") != "image_url"
                    and not NOTICE.fullmatch(p.get("text", ""))
                ]
        elif not current and expired:
            parts = strip_upload_paths(parts)
        else:
            qq = turn.qq if current else original.get("qq", {})
            parts = self.uploads(parts, qq.get("image_sources", []), token, current)
        # Tool output did not exist when sync was first sent. Register it
        # after sync, unlike command artwork which arrives with the user input.
        if not output or (current and not output.get("command")):
            return parts, []
        labels = self.register(output)
        if current:
            self.command = labels
        return parts, labels

    def register(self, output):
        parent = self.numbers.get(output["parent"])
        origin = f"，源自图片 {parent}" if parent else ""
        return [
            f"[图片 {self.add(asset)} · {MODES[output['mode']]}{origin}]"
            for asset in output["ids"]
        ]

    def attach_delivery(self, groups):
        """Annotate the successful response on the provider copy of this turn."""
        session = self.turn.artroom
        if not session or self.turn.cleared or self.command or not session.delivered:
            return
        output = session.delivered
        tool = TOOLS[output["mode"]]
        calls = {}
        paths = set()
        for group in groups:
            for item in group[1:]:
                if paths and item["role"] == "user":
                    if isinstance(item.get("content"), list):
                        item["content"] = clean_previews(item["content"], tool, paths)
                    return
                for call in item.get("tool_calls") or []:
                    calls[call.get("id")] = call["function"]["name"]
                if item["role"] != "tool" or paths:
                    continue
                name = item.get("name") or calls.get(item.get("tool_call_id"))
                content = item.get("content")
                if name != tool or not isinstance(content, str):
                    continue
                # Each image has its own automatic resend instruction, then
                # ArtRoom's delivery status and mode-specific guidance follow.
                while match := CACHE_NOTICE.match(content):
                    paths.add(match[1])
                    content = content[match.end() :]
                if paths:
                    item["content"] = "\n".join([*self.register(output), content])

    def uploads(self, parts, sources, token, current):
        if not sources or not token:
            return parts
        images = [
            p
            for p in parts
            if p.get("type") == "image_url"
            and not p.get("_no_save")
            and isinstance(p.get("image_url"), dict)
            and p["image_url"].get("tool_result_index") is None
        ]
        notices = [m for p in parts if (m := NOTICE.fullmatch(p.get("text", "")))]
        # Never pair platform attachments by position if a caption, filter or
        # another plugin changed the count. Only use visible, embedded media.
        if not images or len(images) > len(sources):
            return parts
        direct = len(images) == len(sources) and all(
            s["source"] == "sender" for s in sources
        )
        positions = {id(p): i for i, p in enumerate(images)}
        result = []
        for part in parts:
            if len(notices) == len(images) and NOTICE.fullmatch(part.get("text", "")):
                continue
            i = positions.get(id(part))
            if i is not None:
                url = part["image_url"].get("url") or ""
                quoted = (
                    bool(notices[i][1])
                    if len(notices) == len(images)
                    else len(sources) == len(images) and sources[i]["source"] == "quote"
                )
                kind = "引用图" if quoted else "用户来图"
                if INLINE.match(url):
                    position = (
                        {"position": i} if current and direct and not quoted else {}
                    )
                    number = self.add(
                        f"{token}/{i}", upload=url, current=current, **position
                    )
                    result.append({"type": "text", "text": f"[图片 {number} · {kind}]"})
            result.append(part)
        return result
