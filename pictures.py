"""Number only the images in the outgoing history. No files or provider calls."""

import re

SESSION = "astrbot_plugin_artroom:images:v1"
MODES = {"bot": "自拍", "text": "画图", "edit": "改图"}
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


class PictureIndex:
    def __init__(self, turn):
        self.turn = turn
        self.targets = {}
        self.numbers = {}
        self.current = []

    def add(self, key, **target):
        number = len(self.targets) + 1
        self.targets[number] = {"key": key, **target}
        self.numbers[key] = number
        return number

    def annotate(self, parts, saved, current, token):
        """Annotate provider copies only, after snapshot matching and history trimming."""
        turn = self.turn
        if not turn.artroom or turn.cleared:
            return parts, []
        original = saved or {}
        if not current and (
            not turn.sender.get("id")
            or (original.get("sender") or {}).get("id") != turn.sender["id"]
        ):
            return parts, []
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
        else:
            qq = turn.qq if current else original.get("qq", {})
            parts = self.uploads(parts, qq.get("image_sources", []), token, current)
        labels = []
        if output:
            parent = self.numbers.get(output["parent"])
            origin = f"，源自图片 {parent}" if parent else ""
            for asset in output["ids"]:
                number = self.add(asset)
                labels.append(f"[图片 {number} · {MODES[output['mode']]}{origin}]")
            if current:
                self.current = labels
        return parts, labels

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
