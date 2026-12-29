"""Number only the images in the outgoing history. No files or provider calls."""

import base64
import hashlib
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
SELECTIONS = {"search_view": "搜图放大", "search_sent": "搜图选图"}
REFERENCE_KINDS = {*SELECTIONS, "input", "quote"}


def search_images(groups):
    """Replace host resend hints only for a verified tool result and its own cache entry."""
    selections = {}
    for group in groups:
        names = {}
        paths = {}
        batch = []
        for msg in group[1:]:
            if msg["role"] == "assistant":
                batch.clear()
                paths.clear()
            for call in msg.get("tool_calls") or []:
                if isinstance(call, dict):
                    names[call.get("id")] = (call.get("function") or {}).get("name")
            if msg["role"] == "tool":
                batch.append(msg)
                name = msg.get("name") or names.get(msg.get("tool_call_id"))
                content = msg.get("content")
                if name not in SEARCH_LABELS or not isinstance(content, str):
                    continue
                if match := CACHE_NOTICE.match(content):
                    paths[match[1]] = (name, msg)
                    msg["content"] = content[match.end() :]
            elif (
                paths and msg["role"] == "user" and isinstance(msg.get("content"), list)
            ):
                clean = []
                for part in msg["content"]:
                    text = part.get("text") or ""
                    image = part.get("image_url")
                    if isinstance(image, dict) and image.get("id") in paths:
                        name, owner = paths[image["id"]]
                        kind = SEARCH_KINDS[SEARCH_LABELS[name]]
                        index = image.get("tool_result_index")
                        label = SEARCH_LABELS[name]
                        if kind in SELECTIONS:
                            if (
                                type(index) is int
                                and 0 <= index < len(batch)
                                and batch[index] is owner
                            ):
                                selections[id(owner)] = (kind, image.get("url"))
                            else:
                                # Do not promote an ambiguous result on the next replay.
                                label = "[搜图单图 · 未匹配调用]"
                        clean.append({"type": "text", "text": label})
                        part = {
                            **part,
                            "image_url": {k: v for k, v in image.items() if k != "id"},
                        }
                    elif any(
                        text.startswith(f"[Image from tool '{tool}', path='{p}'")
                        for p, (tool, _) in paths.items()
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
    return selections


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
    "来图、引用图、搜图单图和画室作品共用当前「图片 N」编号。"
    "同群同一对话中可以选任何成员的图，结合上下文、发言人、画面和先后顺序判断用户指哪张。"
    "改图底图用 image_number。按图换装或参考场景等，把指定图的 N 按顺序填入 reference_images，"
    "自拍人设自动附上。拼图格号和摘要的【图像N】不能用作图片编号。"
    "只用当前标签，历史正文中的旧编号可能已失效。没有匹配项或有歧义时先确认。"
    "images 是历史附注，不要在聊天正文复述标签。"
)
SEARCH_HINT = (
    "按这张图换装或绘画时将该图片编号填入 reference_images，改这张图用 image_number。"
)
REVIEW_GUIDE = (
    "要参考或修改的图片只剩摘要时，先用 native_media_review 回看对应历史附件的 image_ 编号，"
    "一次一张。等看清并收到「图片 N · 回看图」后再调用画室工具，勿并行。"
    "没有可用图片编号时请对方引用或重发，不能只凭摘要换装。"
)
REVIEW_RECEIPT = re.compile(r"^(\[nm:[0-9a-f]{32}\])\s+(image_[0-9a-f]{24})\b")
MAX_SELECTION = 32 * 1024 * 1024  # Same input bound as Native Media and ArtRoom.


def selection_key(data):
    return "search/" + hashlib.sha256(data).hexdigest()


def bind_replayed(turn):
    """Only Native Media's successful replay for this request can unlock a slot."""
    session, view = turn.artroom, turn.playback
    if not session or not view or turn.cleared or not turn.search_slots:
        return
    reviewed = getattr(view, "reviewed", None)
    if isinstance(reviewed, dict):
        for slot, clip in reviewed.items():
            number = turn.search_slots.get(slot)
            if number and number not in session.targets and clip.key == slot[0]:
                bind_bytes(session, number, clip.data, clip.mime)
    for row in view.history:
        number = turn.search_slots.get((row.get("ref"), row.get("label")))
        if not number or row.get("status") != "original" or number in session.targets:
            continue
        data = getattr(view, "cache", {}).get(row["ref"])
        bind_bytes(session, number, data, row["mime"], row["digest"])


def bind_bytes(session, number, data, mime, expected=None):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_SELECTION:
        return
    key = selection_key(data)
    if expected is not None and key != "search/" + expected:
        return
    url = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
    session.targets[number] = {"key": key, "upload": url, "current": False}


def record_images(turn, note):
    """Store links, never ordinal numbers, paths or copies of the input images."""
    if not turn.artroom:
        return
    output = turn.artroom.delivered
    if output:
        note["artwork"] = {k: output[k] for k in ("ids", "mode", "parent", "command")}
        if turn.before_search:
            note["artwork"]["before_search"] = turn.before_search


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


def same_chat(turn, note):
    """Scope already includes bot, message origin and conversation ID."""
    sender = turn.sender.get("id")
    author = (note.get("sender") or {}).get("id")
    if not sender or not author or not turn.cid or note.get("scope") != turn.scope:
        return False
    if turn.group_id or note.get("group_id"):
        return bool(turn.group_id) and note.get("group_id") == turn.group_id
    return author == sender


class PictureIndex:
    def __init__(self, turn, notes=()):
        self.turn = turn
        self.targets = {}
        self.numbers = {}
        self.command = []
        turn.search_slots = {}
        turn.before_search = ""
        self.reviewable = {}
        # age_map keeps the original list but may move it to the trigger of
        # a multi-message turn. Check the scope of that exact matched note.
        self.replayable = {
            id(note["visuals"]): note.get("artwork", {})
            for note in notes
            if note and note.get("visuals") and same_chat(turn, note)
        }

    def reserve(self, key):
        return self.numbers.setdefault(key, len(self.numbers) + 1)

    def add(self, key, **target):
        number = self.reserve(key)
        self.targets[number] = {"key": key, **target}
        return number

    def replay(self, source, expired):
        """Put the number on a copy of the restored image caption, never on its summary."""
        turn = self.turn
        if (
            not source
            or not turn.artroom
            or turn.cleared
            or not turn.playback
            or id(source[0]) not in self.replayable
        ):
            return source
        rows, brief = source
        artwork = self.replayable[id(rows)]
        result = []
        for row in rows:
            kind = row.get("kind")
            reviewed = kind == "review" and row.get("reference") and row.get("media")
            if not (
                (reviewed or (kind in REFERENCE_KINDS and row.get("image")))
                and row.get("ref")
                and row["ref"] == row.get("id")
                and re.fullmatch(r"[a-f0-9]{64}", row.get("digest") or "")
                and row.get("mime") in ("image/png", "image/jpeg", "image/webp")
            ):
                result.append(row)
                continue
            if expired:
                if isinstance(
                    getattr(turn.playback, "review_labels", None), dict
                ) and re.fullmatch(r"image_[0-9a-f]{24}", row["id"]):
                    self.reviewable[row["id"]] = row["digest"]
            elif reviewed or kind in SELECTIONS:
                key = "search/" + row["digest"]
                if key == artwork.get("before_search"):
                    for asset in artwork["ids"]:
                        self.reserve(asset)
                n = self.reserve(key)
                title = "回看图" if reviewed else SELECTIONS[kind]
                label = f"[图片 {n} · {title}] {row['id']}"
                turn.search_slots[row["ref"], label] = n
                row = dict(row, label=label)
            result.append(row)
        return result, brief

    def selected(self, item, kind, url):
        if (
            not self.turn.sender.get("id")
            or not isinstance(url, str)
            or not INLINE.match(url)
        ):
            return
        if len(url) > 4 * ((MAX_SELECTION + 2) // 3) + 32:
            return
        try:
            data = base64.b64decode(url.partition(",")[2], validate=True)
        except ValueError:
            return
        if not 0 < len(data) <= MAX_SELECTION:
            return
        key = selection_key(data)
        self.record_order(key)
        number = self.add(key, upload=url, current=False)
        item["content"] = (
            f"[图片 {number} · {SELECTIONS[kind]}] {SEARCH_HINT}\n" + item["content"]
        )

    def record_order(self, key):
        output = self.turn.artroom.delivered
        if (
            output
            and not self.turn.before_search
            and key not in self.numbers
            and any(asset in self.numbers for asset in output["ids"])
        ):
            # Preserve "draw, then search" order without saving an ordinal.
            self.turn.before_search = key

    def review(self, content):
        # Reserve in tool order. A receipt alone cannot authorize an upload.
        match = REVIEW_RECEIPT.match(content)
        if not match or not (digest := self.reviewable.get(match[2])):
            return
        receipt, ref = match.groups()
        key = "search/" + digest
        self.record_order(key)
        n = self.reserve(key)
        label = f"[图片 {n} · 回看图] {SEARCH_HINT}"
        self.turn.playback.review_labels[receipt] = (ref, digest, label)
        self.turn.search_slots[ref, label] = n

    def annotate(self, parts, saved, current, token, *, expired=False):
        """Annotate provider copies only, after snapshot matching and history trimming."""
        turn = self.turn
        if not turn.artroom or turn.cleared:
            return parts, None
        original = saved or {}
        if not current and not same_chat(turn, original):
            return strip_upload_paths(parts), None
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
            return parts, None
        if not current and turn.group_id:
            # ArtRoom can verify older sender-indexed gallery records. Keep
            # this information off the wire and out of the stored artwork.
            output = dict(output, legacy_sender=original["sender"]["id"])
        return parts, output

    def labels(self, output, current):
        if not output:
            return []
        labels = self.register(output)
        if current:
            self.command = labels
        return labels

    def register(self, output):
        parent = self.numbers.get(output["parent"])
        origin = f"，源自图片 {parent}" if parent else ""
        target = (
            {"legacy_sender": output["legacy_sender"]}
            if "legacy_sender" in output
            else {}
        )
        return [
            f"[图片 {self.add(asset, **target)} · {MODES[output['mode']]}{origin}]"
            for asset in output["ids"]
        ]

    def attach_tools(self, groups, selections):
        """Append labels in tool order without rewriting the preceding sync."""
        session = self.turn.artroom
        if not session or self.turn.cleared:
            return
        output = session.delivered
        tool = TOOLS[output["mode"]] if output and not self.command else None
        if not tool and not selections and not self.reviewable:
            return
        calls = {}
        paths = set()
        for group in groups:
            for item in group[1:]:
                if paths and item["role"] == "user":
                    if isinstance(item.get("content"), list):
                        item["content"] = clean_previews(item["content"], tool, paths)
                    paths.clear()
                    tool = None
                    continue
                if selection := selections.get(id(item)):
                    self.selected(item, *selection)
                    continue
                for call in item.get("tool_calls") or []:
                    if isinstance(call, dict):
                        calls[call.get("id")] = (call.get("function") or {}).get("name")
                if item["role"] != "tool":
                    continue
                called = calls.get(item.get("tool_call_id"))
                name = item.get("name") or called
                content = item.get("content")
                if not isinstance(content, str):
                    continue
                if self.reviewable and called == name == "native_media_review":
                    self.review(content)
                    continue
                if not tool or name != tool or paths:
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
