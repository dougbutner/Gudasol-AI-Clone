"""Pillow typography rendered to MoviePy ImageClips. TextClip is not used."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

W, H = 1080, 1920
_CACHE: dict[str, bytes] = {}
ROOT = Path(__file__).resolve().parents[1]

PRESETS: dict[str, dict[str, Any]] = {
    "pop_yellow_stroke": {
        "fill": "#FFFF00",
        "stroke": "#000000",
        "stroke_width": 4,
        "font": "bebas",
        "size": 86,
        "bg": None,
    },
    "box_highlight_red": {
        "fill": "#FFFFFF",
        "active": "#FFFFFF",
        "active_bg": "#E10600",
        "stroke": "#000000",
        "stroke_width": 4,
        "font": "montserrat",
        "size": 64,
    },
    "speaker_color_coded": {
        "a": "#00E5FF",
        "b": "#FFB300",
        "fill": "#FFFFFF",
        "stroke": "#000000",
        "stroke_width": 4,
        "font": "montserrat",
        "size": 64,
    },
    "typewriter_mono": {
        "fill": "#F4F7F4",
        "active": "#00FF88",
        "stroke": "#000000",
        "stroke_width": 4,
        "font": "mono",
        "size": 58,
    },
}


def _hex(color: str) -> tuple[int, int, int]:
    text = str(color or "#FFFFFF").lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    return tuple(int(text[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _font(kind: str, size: int) -> Any:
    from PIL import ImageFont

    choices = {
        "bebas": [
            Path("/Users/fresh/Library/Fonts/BebasNeue Bold.otf"),
            Path("/Users/fresh/Library/Fonts/BebasNeue Regular.otf"),
            Path("/System/Library/Fonts/Supplemental/Impact.ttf"),
        ],
        "montserrat": [
            ROOT / "Clips Tech Reference " / "assets" / "Montserrat-Variable.ttf",
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        ],
        "mono": [
            Path("/System/Library/Fonts/Supplemental/Courier New Bold.ttf"),
            Path("/System/Library/Fonts/Supplemental/Courier New.ttf"),
            Path("/System/Library/Fonts/Menlo.ttc"),
        ],
    }
    for path in choices.get(kind, choices["bebas"]):
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _remember(text: str, style: dict[str, Any], build: Any) -> Any:
    from PIL import Image

    raw = text + "\n" + json.dumps(style, sort_keys=True, default=str)
    key = hashlib.md5(raw.encode()).hexdigest()
    cached = _CACHE.get(key)
    if cached is not None:
        return Image.open(io.BytesIO(cached)).convert("RGBA")
    im = build()
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    _CACHE[key] = buf.getvalue()
    return im


def _rgba_clip(im: Any) -> Any:
    import numpy as np
    from moviepy import ImageClip

    return ImageClip(np.asarray(im.convert("RGBA")))


def _plate(text: str, style: dict[str, Any]) -> Any:
    from PIL import Image, ImageDraw, ImageFilter

    def build() -> Any:
        font = _font(str(style.get("font") or "bebas"), int(style.get("size") or 72))
        probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
        box = probe.textbbox((0, 0), text or " ", font=font, stroke_width=int(style.get("stroke_width") or 0))
        tw, th = box[2] - box[0], box[3] - box[1]
        pad_x = int(style.get("pad_x") or 28)
        pad_y = int(style.get("pad_y") or 16)
        width = max(8, tw + pad_x * 2)
        height = max(8, th + pad_y * 2)
        im = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(im)
        bg = style.get("bg")
        if bg:
            draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=height // 2, fill=_hex(str(bg)) + (255,))
        draw.text(
            (pad_x - box[0], pad_y - box[1]),
            text or " ",
            font=font,
            fill=_hex(str(style.get("fill") or "#FFFFFF")) + (255,),
            stroke_width=int(style.get("stroke_width") or 0),
            stroke_fill=_hex(str(style.get("stroke") or "#000000")) + (255,),
        )
        radius = float(style.get("blur") or 0)
        if radius > 0:
            im = im.filter(ImageFilter.GaussianBlur(radius=radius))
        return im

    return _remember(text, style, build)


def render_persisted_header(
    text: str,
    y_pos: int = 230,
    bg_pill: str = "#FFCC00",
    text_color: str = "#000000",
) -> Any:
    """Rounded headline pill pinned at y_pos."""
    im = _plate(text.upper(), {
        "font": "bebas",
        "size": 68,
        "fill": text_color,
        "bg": bg_pill,
        "stroke_width": 0,
        "pad_x": 36,
        "pad_y": 14,
        "role": "header",
    })
    return _rgba_clip(im).with_position(("center", int(y_pos)))


def render_speaker_tag(
    name: str,
    topic_label: str,
    side: str = "top",
    accent_color: str = "#00E5FF",
) -> Any:
    """Compact attribution pill inside a speaker's frame zone."""
    label = f"{name}: {topic_label}".strip(": ")
    im = _plate(label.upper(), {
        "font": "montserrat",
        "size": 34,
        "fill": "#04120A",
        "bg": accent_color,
        "stroke_width": 0,
        "pad_x": 22,
        "pad_y": 10,
        "role": "tag",
        "side": side,
    })
    y = 248 if side != "bottom" else 1480
    return _rgba_clip(im).with_position(("center", y))


def _words(words_with_timestamps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for word in words_with_timestamps or []:
        token = str(word.get("text") or word.get("word") or "").strip()
        if not token:
            continue
        rows.append({
            "text": token,
            "start": float(word.get("start") or 0),
            "end": float(word.get("end") or 0),
        })
    return rows or [{"text": " ", "start": 0.0, "end": 0.2}]


def _karaoke_image(words: list[dict[str, Any]], active: int, preset: dict[str, Any]) -> Any:
    from PIL import Image, ImageDraw

    style = {"words": [item["text"] for item in words], "active": active, **preset}
    text_key = " ".join(item["text"] for item in words) + f"#{active}"

    def build() -> Any:
        font = _font(str(preset.get("font") or "bebas"), int(preset.get("size") or 72))
        stroke = int(preset.get("stroke_width") or 4)
        probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
        gap = 18
        widths = []
        height = 0
        for i, item in enumerate(words):
            box = probe.textbbox((0, 0), item["text"], font=font, stroke_width=stroke)
            widths.append(box)
            height = max(height, box[3] - box[1])
        total = sum(box[2] - box[0] for box in widths) + gap * (len(words) - 1) + 48
        total = max(64, min(W - 40, total))
        im = Image.new("RGBA", (total, height + 36), (0, 0, 0, 0))
        draw = ImageDraw.Draw(im)
        x = 24
        for i, item in enumerate(words):
            box = widths[i]
            tw = box[2] - box[0]
            fill = str(preset.get("fill") or "#FFFFFF")
            bg = None
            if i == active:
                fill = str(preset.get("active") or preset.get("fill") or "#FFFF00")
                bg = preset.get("active_bg")
            if bg:
                draw.rounded_rectangle((x - 8, 8, x + tw + 8, height + 28), radius=8, fill=_hex(str(bg)) + (255,))
            draw.text(
                (x - box[0], 18 - box[1]),
                item["text"],
                font=font,
                fill=_hex(fill) + (255,),
                stroke_width=stroke,
                stroke_fill=_hex(str(preset.get("stroke") or "#000000")) + (255,),
            )
            x += tw + gap
            if x > total - 20:
                break
        return im

    return _remember(text_key, style, build)


def render_word_karaoke(words_with_timestamps: list[dict[str, Any]], style_preset: str) -> Any:
    """Highlight the spoken word from local faster-whisper timestamps."""
    import numpy as np
    from moviepy import VideoClip

    words = _words(words_with_timestamps)
    preset = dict(PRESETS.get(style_preset) or PRESETS["pop_yellow_stroke"])
    end = max(item["end"] for item in words)
    plates = [_karaoke_image(words, i, preset) for i in range(len(words))]

    def at(t: float) -> Any:
        pick = 0
        for i, item in enumerate(words):
            if item["start"] <= t < item["end"] or (i == len(words) - 1 and t >= item["start"]):
                pick = i
        return plates[pick]

    def rgb(t: float) -> Any:
        return np.asarray(at(t).convert("RGBA"))[:, :, :3]

    def mask(t: float) -> Any:
        return np.asarray(at(t).convert("RGBA"))[:, :, 3] / 255.0

    clip = VideoClip(frame_function=rgb, duration=max(0.2, end))
    return clip.with_mask(VideoClip(frame_function=mask, duration=clip.duration, is_mask=True)).with_position(("center", 1320))


def render_list_counter_badge(index: int, total: int, label: str, enter_t: float) -> Any:
    """Slide a rank badge in over 0.18s and hit pop.wav at enter_t."""
    from handlers.pacing import safe_tone

    shown = label or f"#{int(index)}"
    im = _plate(shown, {
        "font": "bebas",
        "size": 92,
        "fill": "#000000",
        "bg": "#FFCC00",
        "stroke_width": 0,
        "pad_x": 28,
        "pad_y": 8,
        "role": "badge",
        "index": int(index),
        "total": int(total),
    })
    width = im.width

    def pos(t: float) -> tuple[int, int]:
        u = min(1.0, max(0.0, t / 0.18))
        u = 1 - (1 - u) ** 3
        return (int(-width + 2 + (82 + width) * u), 420)

    clip = _rgba_clip(im).with_position(pos).with_duration(120).with_audio(safe_tone("pop.wav"))
    return clip.with_start(float(enter_t))


def _scaled(im: Any, scale: float) -> Any:
    from PIL import Image

    w, h = im.size
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    grown = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    canvas.paste(grown, ((w - nw) // 2, (h - nh) // 2), grown)
    return canvas


def render_redacted_reveal(full_text: str, reveal_t: float) -> Any:
    """Blurred plate until reveal_t, then a 1.22 to 1.0 scale punch."""
    import numpy as np
    from moviepy import VideoClip

    sharp = _plate(full_text, {
        "font": "bebas",
        "size": 78,
        "fill": "#FFFFFF",
        "stroke": "#000000",
        "stroke_width": 4,
        "bg": "#111411",
        "role": "reveal",
        "state": "sharp",
    })
    soft = _plate(full_text, {
        "font": "bebas",
        "size": 78,
        "fill": "#FFFFFF",
        "stroke": "#000000",
        "stroke_width": 4,
        "bg": "#111411",
        "blur": 18,
        "role": "reveal",
        "state": "soft",
    })
    reveal = float(reveal_t)
    duration = max(reveal + 0.45, 0.8)

    def at(t: float) -> Any:
        if t < reveal:
            return soft
        u = min(1.0, max(0.0, (t - reveal) / 0.18))
        eased = 1 - (1 - u) ** 3
        return _scaled(sharp, 1.22 - 0.22 * eased)

    def rgb(t: float) -> Any:
        return np.asarray(at(t).convert("RGBA"))[:, :, :3]

    def mask(t: float) -> Any:
        return np.asarray(at(t).convert("RGBA"))[:, :, 3] / 255.0

    clip = VideoClip(frame_function=rgb, duration=duration)
    masked = clip.with_mask(VideoClip(frame_function=mask, duration=duration, is_mask=True))
    return masked.with_position(("center", 760))
