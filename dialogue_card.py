"""Pillow composition from a local Anan preset. No network or temporary images."""

import base64
import json
import random
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

MAX_PAGES = 5
MOODS = {
    "neutral": "平静、日常、淡然",
    "happy": "开心、得意、愉悦",
    "sad": "难过、失落、委屈",
    "shy": "害羞、不好意思",
    "surprise": "惊讶、意外、困惑",
    "angry": "生气、不满、恼火",
}


def mood(value):
    return value if isinstance(value, str) and value in MOODS else "neutral"


def asset(folder, name):
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("Invalid dialogue asset")
    return folder / name


def font(size, path=None):
    if path:
        return ImageFont.truetype(str(path), size)
    for name, index in (
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
        ("msyh.ttc", 0),
        ("PingFang.ttc", 0),
        ("wqy-zenhei.ttc", 0),
    ):
        try:
            return ImageFont.truetype(name, size, index=index)
        except OSError:
            continue
    raise OSError("Chinese font unavailable")


def pages(text, style, body, width, height):
    """Keep sentences together, downsize a long sentence before splitting it."""

    @lru_cache(maxsize=24)
    def metrics(size):
        face = font(size, body)
        glyph = (
            max(size, face.getbbox("吾辈安安Ag，。", anchor="lt")[3])
            + 2 * style["text_stroke_width"]
        )
        step = max(round(size * style["line_height"]), glyph)
        return face, step, 1 + (height - glyph) // step

    def fit(s, size):
        face, step, rows = metrics(size)
        lines = []
        for paragraph in s.rstrip("\n").split("\n"):
            line = ""
            for char in paragraph:
                if line and face.getlength(line + char) > width:
                    if len(line) > 1 and char in "，。！？；：、）》」』】”’":
                        lines.append(line[:-1])
                        line = line[-1]
                    else:
                        lines.append(line)
                        line = ""
                    if len(lines) >= rows:
                        return None
                line += char
            lines.append(line)
        if len(lines) <= rows:
            return face, step, lines
        return None

    maximum = int(style["font_size"])
    current = ""
    size = maximum
    for sentence in re.findall(
        r"[^。！？!?\n]*[。！？!?]+[”’」』】]*|[^。！？!?\n]*\n|[^。！？!?\n]+$", text
    ):
        if current and not fit(current + sentence, size):
            yield fit(current, size)
            current = ""
        if current:
            current += sentence
            continue
        current = sentence.lstrip()
        if not current:
            continue
        size = next((n for n in range(maximum, 36, -1) if fit(current, n)), 36)
        while current and not fit(current, size):
            lo, hi = 0, len(current)
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if fit(current[:mid], size):
                    lo = mid
                else:
                    hi = mid
            if not lo:
                raise ValueError("Dialogue panel too small")
            cuts = [m.end() for m in re.finditer(r"[，、,；;：:\s]", current[:lo])]
            if cuts and cuts[-1] > lo * 0.55:
                lo = cuts[-1]
            yield fit(current[:lo], size)
            current = current[lo:].lstrip()
    if current:
        yield fit(current, size)


def choose(folder):
    files = sorted(folder.glob("*.png"))
    return random.choice(files) if files else None


@lru_cache(maxsize=12)
def scaled(path, width, height=None):
    with Image.open(path) as source:
        if height is None:
            height = int(source.height * width / source.width)
        if not (0 < height <= 4096 and 0 < width <= 4096):
            raise ValueError("Invalid layer size")
        return source.convert("RGBA").resize((width, height), Image.Resampling.LANCZOS)


def frame(assets, style, emotion, page, origin):
    """Composite the preset's layers in z order, including its four name glyphs."""
    w, h = style["canvas_width"], style["canvas_height"]
    if not (1 <= w <= 4096 and 1 <= h <= 2048):
        raise ValueError("Invalid canvas size")
    bg = choose(assets / "backgrounds")
    portrait = choose(assets / "portraits" / emotion) or choose(
        assets / "portraits" / "neutral"
    )
    canvas = Image.new("RGBA", (w, h), style["background_color"])
    if bg:
        canvas.alpha_composite(scaled(bg, w, h))
    draw = ImageDraw.Draw(canvas)
    if "text_overlays" not in style:
        # Standalone installations do not ship third-party artwork.
        draw.rounded_rectangle(
            (36, 175, w - 36, h - 34), 32, "#201b38", outline="#dacdf6", width=2
        )
        draw.rounded_rectangle(
            (origin[0] - 18, 119, origin[0] + 220, 208), 23, "#dfd4fa"
        )
        draw.text(
            (origin[0] + 100, 163),
            "夏目安安",
            font=font(44),
            anchor="mm",
            fill="#392c59",
        )
    layers = [
        *style.get("text_overlays", ()),
        {"type": "body", "z_index": style["textbox_z_index"]},
        {"type": "portrait", "z_index": style["character_z_index"]},
    ]
    for layer in sorted(layers, key=lambda entry: entry["z_index"]):
        if not layer.get("visible", True):
            continue
        kind = layer["type"]
        if kind == "body":
            face, step, lines = page
            for i, line in enumerate(lines):
                draw.text(
                    (origin[0], origin[1] + i * step),
                    line,
                    font=face,
                    anchor="lt",
                    fill=style["text_color"],
                    stroke_width=style["text_stroke_width"],
                    stroke_fill=style["text_stroke_color"],
                )
        elif kind == "portrait":
            if portrait:
                sprite = scaled(portrait, int(style["character_width"]))
                canvas.alpha_composite(
                    sprite,
                    (
                        int(style["character_left"]),
                        h - int(style["character_bottom"]) - sprite.height,
                    ),
                )
        else:
            xy = int(layer["left"]), int(layer["top"])
            if kind == "text":
                face = font(layer["font_size"], asset(assets / "fonts", layer["font"]))
                draw.text(
                    xy,
                    layer["text"],
                    font=face,
                    fill=layer["color"],
                    stroke_width=layer["stroke_width"],
                    stroke_fill=layer["stroke_color"],
                )
            elif kind == "glass":
                draw_glass = Image.new(
                    "RGBA",
                    (layer["width"], layer["height"]),
                    (255, 255, 255, int(20 * layer["opacity"])),
                )
                canvas.alpha_composite(draw_glass, xy)
            elif kind == "image":
                path = asset(assets / "components", layer["image"])
                canvas.alpha_composite(
                    scaled(path, layer["width"], layer["height"]), xy
                )
    return canvas.convert("RGB")


def render(assets: Path, text: str, emotion=None, *, segments=None):
    """Return a single JPEG (possibly stacked panels) or None for plaintext."""
    if (
        not text.strip()
        or len(text) > 800
        or re.search(r"https?://|```|[\U00010000-\U0010ffff]", text)
    ):
        return None
    preset = assets / "anan.json"
    if preset.is_file():
        style = json.loads(preset.read_text(encoding="utf-8-sig"))["layout"]
        body = asset(assets / "fonts", style["body_font"])
    else:
        style = {
            "canvas_width": 1600,
            "canvas_height": 600,
            "background_color": "#504675",
            "box_left": 48,
            "box_top": 212,
            "box_width": 1504,
            "box_height": 348,
            "character_left": 0,
            "character_bottom": 0,
            "character_width": 573 if (assets / "portraits").is_dir() else 0,
            "padding": 28,
            "font_size": 56,
            "line_height": 1.1,
            "text_color": "white",
            "text_stroke_width": 1,
            "text_stroke_color": "white",
            "character_z_index": 140,
            "textbox_z_index": 130,
        }
        body = None
    margin = style["padding"] + style["text_stroke_width"]
    left, top = int(style["box_left"]), int(style["box_top"])
    right = min(style["canvas_width"], left + int(style["box_width"])) - margin
    bottom = min(style["canvas_height"], top + int(style["box_height"])) - margin
    x = max(
        left + margin,
        int(style["character_left"])
        + int(style["character_width"])
        + 8
        + style["text_stroke_width"],
    )
    y = top + margin
    # The host can merge several say calls into one moderated message.
    # Never restore or render a segment the host has changed or removed.
    if not segments or "\n".join(segments) != text:
        segments = {text: emotion}
    plan = []
    for line, expression in segments.items():
        for page in pages(
            line.replace("\r", "").expandtabs(4), style, body, right - x, bottom - y
        ):
            if len(plan) == MAX_PAGES:
                return None
            plan.append((page, mood(expression)))
    if not plan:
        return None
    width, height = style["canvas_width"], style["canvas_height"]
    if (width, height) != (1600, 600):
        raise ValueError("Expected 1600 x 600 Anan preset")
    result = Image.new("RGB", (width, height * len(plan)))
    for i, (page, expression) in enumerate(plan):
        result.paste(frame(assets, style, expression, page, (x, y)), (0, i * height))
    stream = BytesIO()
    result.save(stream, "JPEG", quality=85)
    return base64.b64encode(stream.getvalue()).decode("ascii")
