"""Inspection-only previews. Never open paths or URLs from a model request."""

import base64
import hashlib
import io
import json
import re
from pathlib import Path

from PIL import Image, ImageOps

from .input_view import parts_of
from .pictures import GRID_KINDS, INLINE, SEARCH_KINDS, SEARCH_LABELS

MAX_BYTES = 16 * 1024 * 1024
MAX_PIXELS = 24_000_000
CAPTION = re.compile(r"\[Image \d+( in quoted message)?: original path [^\]\r\n]+\]")
NUMBER = re.compile(r"^\[(?:图片 \d+ · )?(引用图|用户来图)\]$")


def encoded(value):
    if isinstance(value, str) and 0 < len(value) <= MAX_BYTES * 4 // 3 + 4:
        # The Google SDK can send URL-safe base64, including unpadded data.
        return base64.b64decode(
            value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
        )


def preview(raw, store):
    if not raw or len(raw) > MAX_BYTES:
        return
    key = hashlib.sha256(raw).hexdigest()
    if store.has_picture(key):
        return key, None
    with Image.open(
        io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP", "GIF", "BMP")
    ) as src:
        if src.width * src.height > MAX_PIXELS:
            return
        src.draft("RGB", (1280, 1280))
        src.thumbnail((1280, 1280))
        image = ImageOps.exif_transpose(src).convert("RGBA")
    # Flatten transparency and strip all source metadata, even on the small copy.
    rgb = Image.new("RGB", image.size, "#faf9fb")
    rgb.paste(image, mask=image.getchannel("A"))
    sizes = rgb.size
    images = []
    for width, quality in ((1280, 83), (336, 76)):
        rgb.thumbnail((width, width))
        out = io.BytesIO()
        rgb.save(out, format="JPEG", quality=quality)
        images.append(out.getvalue())
    return key, (*sizes, *images)


def inline(part):
    data = part.get("inlineData") or part.get("inline_data")
    if isinstance(data, dict):
        mime = data.get("mimeType") or data.get("mime_type") or ""
        if isinstance(mime, str) and mime.lower().startswith("image/"):
            return encoded(data.get("data"))
    if part.get("type") == "image_url":
        url = part.get("image_url")
        if isinstance(url, dict):
            url = url.get("url")
        if isinstance(url, str) and INLINE.match(url):
            return encoded(url.partition(",")[2])


def rows_of(part):
    if isinstance(part, dict):
        response = part.get("functionResponse") or part.get("function_response")
        if isinstance(response, dict):
            if response.get("name") not in ("context", "say", "soliumbra_reply"):
                return []
            part = response.get("response")
            if isinstance(part, dict):
                part = part.get("content", part)
        else:
            part = part.get("text")
    if isinstance(part, str) and part.lstrip().startswith("{"):
        try:
            part = json.loads(part)
        except (ValueError, RecursionError):
            return []
    if isinstance(part, dict):
        rows = part.get("messages") or [part]
        if isinstance(rows, list) and all(
            isinstance(r, dict) and isinstance(r.get("user_input"), str) for r in rows
        ):
            return rows
    return []


def positions(body, active):
    """Match media to the nearest input envelope, never across a tool result."""
    groups = []
    current = None
    anchor = ""
    for i, message in enumerate(
        body.get("contents") or body.get("contexts") or body.get("messages") or []
    ):
        if message.get("role") != "user" or not current or current["role"] != "tool":
            current = None
        anchor = ""
        for j, part in enumerate(parts_of(message)):
            if isinstance(part, dict) and (
                part.get("thought") or part.get("type") == "think"
            ):
                continue
            if message.get("role") in ("user", "tool"):
                if message["role"] == "tool" and message.get("name") not in (
                    "context",
                    "say",
                    "soliumbra_reply",
                ):
                    rows = []
                else:
                    rows = rows_of(part)
                if rows:
                    current = dict(rows=rows, role=message["role"], images=[])
                    groups.append(current)
                elif isinstance(part, dict) and (
                    part.get("functionResponse") or part.get("function_response")
                ):
                    current = None
            if not isinstance(part, dict):
                continue
            response = part.get("functionResponse") or part.get("function_response")
            if isinstance(response, dict) and response.get("parts"):
                nested = []
                for offset, blob in enumerate(response.get("parts") or [], 1):
                    if isinstance(blob, dict) and not blob.get("thought"):
                        # Nested images share a parent; use distinct negative
                        # part ordinals without colliding with top-level parts.
                        nested.append(
                            (
                                i,
                                -(offset + j * 65536),
                                blob,
                                SEARCH_LABELS.get(response.get("name"), ""),
                            )
                        )
                groups.append(dict(rows=[], role="response", images=nested))
            data = part.get("inlineData") or part.get("inline_data")
            if isinstance(data, dict) and not str(
                data.get("mimeType") or data.get("mime_type") or ""
            ).startswith("image/"):
                anchor = ""
                continue
            if not any(k in part for k in ("inlineData", "inline_data", "image_url")):
                text = str(part.get("text") or "")
                # AstrBot sometimes keeps the source label in its own part.
                # Read only the origin marker, never the path within the caption.
                anchor = (
                    text
                    if NUMBER.fullmatch(text)
                    or CAPTION.fullmatch(text)
                    or text in SEARCH_KINDS
                    else ""
                )
                continue
            if current is None:
                current = dict(rows=[], role=message["role"], images=[])
                groups.append(current)
            current["images"].append((i, j, part, anchor))
            anchor = ""
    flat = [r for group in groups for r in group["rows"]]
    start = len(flat) - len(active)
    if (
        not active
        or start < 0
        or any(
            a.get("user_input") != b["user_input"]
            or (a.get("sender") or {}).get("id") != (b.get("sender") or {}).get("id")
            for a, b in zip(active, flat[start:])
        )
    ):
        start = len(flat)
    index = 0
    for group in groups:
        rows = group["rows"]
        images = group["images"]
        sources = []
        for n, row in enumerate(rows):
            sources.extend(
                (n, s.get("source"))
                for s in row.get("image_sources") or []
                if isinstance(s, dict)
            )
        for num, (i, j, part, label) in enumerate(images):
            if label in SEARCH_KINDS and not rows:
                yield i, j, part, SEARCH_KINDS[label], -1
                continue
            slot = -1
            kind = "tool" if group["role"] == "response" else "context"
            if rows:
                kind = "history"
                if sources and len(sources) == len(images):
                    n, origin = sources[num]
                elif len(rows) == 1:
                    n, origin = 0, ""
                else:
                    yield i, j, part, kind, slot
                    continue
                if index + n >= start:
                    slot = index + n - start
                    kind = "input"
                hints = CAPTION.findall(rows[n]["user_input"])
                if match := CAPTION.fullmatch(label):
                    origin = "quote" if match[1] else "sender"
                elif NUMBER.fullmatch(label):
                    origin = "quote" if "引用图" in label else "sender"
                elif not origin and len(rows) == 1 and len(hints) == len(images):
                    origin = "quote" if hints[num] else "sender"
                if origin == "quote":
                    kind = "quote" if slot >= 0 else "history_quote"
            yield i, j, part, kind, slot
        index += len(rows)


def request_pictures(body, store, active, command=False):
    result = []
    for i, j, part, kind, slot in positions(body, active):
        try:
            item = preview(inline(part), store)
        except Exception:
            continue
        if item:
            if command and slot == 0:
                kind, slot = "artwork", -1
            result.append((i, j, kind, slot, 0, *item))
    return result


def turn_gallery(images, sources, visuals=()):
    """Group the turn's ordered picture links without changing per-step inputs."""
    viewed, projected, sent = {}, {}, {}
    for image in images:
        key, step = image["id"], image["step"]
        if image["kind"] == "sent" or image["msg"] < 0:
            group = sent
        elif sources.get(step) == "gemini":
            group = viewed
        else:
            group = projected
        if key not in group:
            group[key] = {k: image[k] for k in ("id", "width", "height", "kind")}
            group[key]["steps"] = []
        item = group[key]
        if not item["steps"] or item["steps"][-1] != step:
            item["steps"].append(step)
        if image["kind"] in (
            "input",
            "quote",
            "tool",
            "artwork",
            *SEARCH_KINDS.values(),
        ) or (item["kind"] == "context" and image["kind"].startswith("history")):
            item["kind"] = image["kind"]

    # A delivered picture may reappear as model input in a later request.
    # Its delivery alone is never evidence that the model received it.
    for key in viewed:
        projected.pop(key, None)
    for group in (viewed, projected):
        for key, item in group.items():
            if key in sent:
                item["sent_steps"] = sent.pop(key)["steps"]
    # Byte identity alone does not imply a new input. Older traces already
    # distinguish historical attachments, but have no playback ledger.
    gallery = dict(
        viewed=[],
        history=[],
        context=[],
        review=[],
        projected=list(projected.values()),
        sent=list(sent.values()),
    )
    confirmed = {
        r["digest"]: r
        for r in visuals
        if r.get("digest") and r.get("status") == "original"
    }
    for key, item in viewed.items():
        if row := confirmed.get(key):
            item["age"] = row["age"]
            kind = row["kind"]
            if row["age"] > 1:
                kind = "history_quote" if kind == "quote" else "history"
            elif kind == "input" and item["kind"] in ("artwork", "quote"):
                kind = item["kind"]
            item["kind"] = kind
        kind = item["kind"]
        if kind in SEARCH_KINDS.values():
            group = "grids" if kind in GRID_KINDS else "selected"
            gallery.setdefault(group, [])
        elif kind in ("input", "quote", "artwork", "tool"):
            group = "viewed"
        elif kind.startswith("history"):
            group = "history"
        else:
            group = "review" if kind == "review" else "context"
        gallery[group].append(item)
    return gallery


def local_picture(path, root):
    """Read only a regular file under an approved media directory."""
    if not path or not root:
        return
    file = Path(path)
    if (
        file.is_symlink()
        or not file.resolve().is_relative_to(root.resolve())
        or not file.is_file()
    ):
        return
    with file.open("rb") as f:
        return f.read(MAX_BYTES + 1)


def artwork(root, asset):
    if root and isinstance(asset, str) and re.fullmatch(r"[0-9a-f]{32}", asset):
        folder = root / "astrbot_plugin_artroom" / "media"
        for ext in ("png", "jpg", "webp", "jpeg"):
            raw = local_picture(folder / f"{asset}.{ext}", folder)
            if raw:
                return raw


def deliveries(store, key, at, *, assets=(), chain=()):
    """Use confirmed ArtRoom deliveries and locally sent QQ image components."""
    from astrbot.api.message_components import Image as QQImage

    if not key:
        return
    root = store.plugin_data

    def sent_bytes(part):
        if not isinstance(part, QQImage):
            return
        source = part.file or ""
        if source.startswith("base64://"):
            return encoded(source[9:])
        if root and part.path and source.startswith("file:"):
            file = Path(part.path)
            if not file.is_absolute() or file.as_uri() != source:
                return
            return local_picture(file, root.parent / "temp") or local_picture(
                file, root / "astrbot_plugin_artroom" / "media"
            )

    parts = (p for p in chain or () if isinstance(p, QQImage))
    for part in (*assets, *parts):
        try:
            raw = artwork(root, part) if isinstance(part, str) else sent_bytes(part)
            item = preview(raw, store)
        except Exception:
            continue
        if item:
            store.sent_picture(key, at, item)
