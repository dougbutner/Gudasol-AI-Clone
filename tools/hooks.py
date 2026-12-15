"""Opening hook for a talking short.

Bebas Neue, big and stacked tight. The words ease in, a half-second glimmer
crosses the letters once they are readable, then they hold and fade.
The picture under that text is a silent slice of the same video.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from random import Random

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
HOLD = 2.0
FADE_FOR = 0.5
KINDS = ("cloud", "ask")
STYLES = ("stroke", "pill", "invert", "marker", "neon", "shadow")
SHAPES = ("pyramid", "diamond", "stack", "stagger", "bow", "cross")
_STOP = {
    "a", "an", "the", "and", "or", "but", "so", "to", "of", "in", "on", "for",
    "with", "as", "at", "from", "by", "into", "that", "this", "these", "those",
    "is", "are", "was", "were", "be", "it", "its", "it's", "we", "you", "i",
    "they", "have", "has", "had", "just", "also", "then", "than", "about",
    "not", "your", "our", "their", "my", "if", "when", "what", "why", "how",
    "where", "who", "which", "can", "do", "would", "let's", "lets", "let",
    "talk", "some", "there", "here", "really", "common", "everyday", "first", "off", "like",
}
_OPEN = {"what", "why", "how", "where", "who", "when", "can", "do", "which", "would"}
_ASK = (
    ("WHAT", "IS", "{term}?"),
    ("IMAGINE", "{term}"),
    ("FEEL", "{term}?"),
    ("CHOOSE", "{term}", "OR", "{other}"),
    ("TEACH", "{term}", "BACK"),
    ("WHERE", "DOES", "{term}", "LIVE?"),
)


def pools() -> list[tuple[str, str]]:
    return [("kind:" + name, "active") for name in KINDS] + [
        ("style:" + name, "active") for name in STYLES
    ]


def bebas(size: int) -> ImageFont.FreeTypeFont:
    for folder in (
        Path(__file__).resolve().parent / "fonts",
        Path.home() / "Library/Fonts",
        Path("/Library/Fonts"),
    ):
        for name in ("BebasNeue Bold.otf", "BebasNeue-Bold.otf", "BebasNeue Regular.otf"):
            path = folder / name
            if path.is_file():
                return ImageFont.truetype(str(path), size=size)
    raise FileNotFoundError("Bebas Neue")


def _sticker(word: str, size: int, style: str) -> Image.Image:
    face = bebas(size)
    stroke = 12 if style in ("stroke", "neon") else (3 if style == "shadow" else 0)
    box = ImageDraw.Draw(Image.new("RGBA", (4, 4))).textbbox((0, 0), word, font=face, stroke_width=stroke)
    pad = 14 if style in ("pill", "invert", "marker") else 6
    img = Image.new(
        "RGBA",
        (box[2] - box[0] + pad * 2 + stroke * 2, box[3] - box[1] + pad * 2 + stroke * 2),
        (0, 0, 0, 0),
    )
    draw = ImageDraw.Draw(img)
    x, y = pad + stroke - box[0], pad + stroke - box[1]
    if style == "pill":
        draw.rounded_rectangle(
            [1, 1, img.width - 2, img.height - 2], radius=14,
            fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=5,
        )
        draw.text((x, y), word, font=face, fill=(0, 0, 0, 255))
    elif style == "invert":
        draw.rounded_rectangle([0, 0, img.width - 1, img.height - 1], radius=14, fill=(12, 12, 12, 242))
        draw.text((x, y), word, font=face, fill=(255, 255, 255, 255))
    elif style == "marker":
        draw.rounded_rectangle([0, 0, img.width - 1, img.height - 1], radius=8, fill=(255, 226, 0, 255))
        draw.text((x, y), word, font=face, fill=(0, 0, 0, 255))
    elif style == "neon":
        draw.text((x, y), word, font=face, fill=(255, 255, 255, 255), stroke_width=16, stroke_fill=(0, 0, 0, 255))
        draw.text((x, y), word, font=face, fill=(255, 255, 255, 255), stroke_width=6, stroke_fill=(90, 220, 255, 255))
    elif style == "shadow":
        draw.text((x + 6, y + 6), word, font=face, fill=(0, 0, 0, 230))
        draw.text((x, y), word, font=face, fill=(255, 255, 255, 255), stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
    else:
        draw.text((x, y), word, font=face, fill=(255, 255, 255, 255), stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
    ink = img.getbbox()
    if ink:
        img = img.crop(ink)
    return img


def _stack(words: list[str], style: str, shape: str, emphasis: int) -> list[tuple[Image.Image, int, int]]:
    """Big lines, nearly touching, centered. Shape only nudges a line sideways."""
    words = [w for w in words if w][:4] or ["THIS"]
    emphasis = min(max(0, emphasis), len(words) - 1)
    if style not in STYLES:
        style = "stroke"
    body, lead = 164, 214
    made = [_sticker(word, lead if i == emphasis else body, style) for i, word in enumerate(words)]
    widest = max(im.width for im in made)
    tall = sum(im.height for im in made) + 8 * (len(made) - 1)
    fit = min(1.0, (W * 0.90) / widest, (H * 0.58) / max(tall, 1))
    if fit < 0.999:
        made = [
            im.resize((max(1, int(im.width * fit)), max(1, int(im.height * fit))), Image.Resampling.LANCZOS)
            for im in made
        ]
    gap = 2
    block = sum(im.height for im in made) + gap * (len(made) - 1)
    y = max(200, min(int(H * 0.46 - block / 2), H - 360 - block))
    placed = []
    for i, im in enumerate(made):
        nudge = 0
        if shape == "stagger":
            nudge = -22 if i % 2 == 0 else 22
        elif shape == "bow":
            nudge = int(18 * math.sin(math.pi * (0.5 if len(made) == 1 else i / (len(made) - 1))))
        elif shape == "pyramid" and i == 0:
            nudge = 0
        cx = W // 2 + nudge
        cx = max(im.width // 2 + 36, min(W - im.width // 2 - 36, cx))
        placed.append((im, cx, y + im.height // 2))
        y += im.height + gap
    return placed


def paint(words: list[str], style: str, shape: str, emphasis: int, work: Path) -> Path:
    """Words ease in, a half-second glimmer crosses the glyphs, then they hold and fade."""
    placed = _stack(words, style, shape, emphasis)
    fps = 24
    span = HOLD + FADE_FOR
    frames = max(1, int(round(span * fps)))
    folder = work / "hook-frames"
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(frames):
        t = index / fps
        glimmer = (t - 0.62) / 0.5
        frame = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        for i, (im, cx, cy) in enumerate(placed):
            u = (t - i * 0.08) / 0.36
            if u <= 0:
                continue
            u = 1 - (1 - min(1.0, u)) ** 3
            alpha = u
            if t >= HOLD:
                alpha *= max(0.0, 1 - (t - HOLD) / FADE_FOR)
            if alpha <= 0.01:
                continue
            scale = (0.94 + 0.06 * u) * (
                1.0 + (0.035 * math.sin(math.pi * glimmer) if 0.0 <= glimmer <= 1.0 else 0.0)
            )
            sw, sh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
            sprite = im.resize((sw, sh), Image.Resampling.LANCZOS)
            if alpha < 0.999:
                band = sprite.getchannel("A").point([min(255, int(i * alpha)) for i in range(256)])
                sprite.putalpha(band)
            if 0.0 <= glimmer <= 1.0 and alpha > 0.92:
                stripe = max(8, int(sw * 0.16))
                shine = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
                sx = int(-stripe + glimmer * (sw + stripe * 2))
                ImageDraw.Draw(shine).polygon(
                    [(sx, 0), (sx + stripe, 0), (sx + int(stripe * 0.35), sh), (sx - int(stripe * 0.65), sh)],
                    fill=(255, 236, 180, 168),
                )
                shine = shine.filter(ImageFilter.GaussianBlur(radius=max(1, stripe // 3)))
                shine.putalpha(ImageChops.multiply(shine.getchannel("A"), sprite.getchannel("A")))
                sprite = Image.alpha_composite(sprite, shine)
            frame.alpha_composite(sprite, (cx - sw // 2, cy - sh // 2 + int((1 - u) * 12)))
        frame.save(folder / f"{index:04d}.png")
    mov = work / "hook.mov"
    subprocess.run(
        [
            "ffmpeg", "-y", "-framerate", str(fps), "-i", str(folder / "%04d.png"),
            "-c:v", "qtrle", "-pix_fmt", "argb", str(mov),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    return mov


def lines_for(payload: object, kind: str) -> list[str]:
    """Two to four short lines. A long dump keeps the openers and drops filler."""
    raw = payload
    if isinstance(payload, dict):
        raw = payload.get(kind) or []
    if isinstance(raw, str):
        raw = re.split(r"[\n|]+", raw)
    if not isinstance(raw, list):
        return []
    tokens: list[str] = []
    for item in raw:
        tokens.extend(re.findall(r"[A-Za-z0-9']+", str(item)))
    kept = [token for token in tokens if token.lower() not in _STOP or token.lower() in _OPEN]
    if len(kept) >= 2:
        tokens = kept
    words: list[str] = []
    for token in tokens:
        up = token.upper()
        if up not in words:
            words.append(up)
        if len(words) == 4:
            break
    if len(words) < 2:
        return []
    if kind == "ask" and not words[-1].endswith("?"):
        words[-1] += "?"
    return words


def model_lines(subject: str, kind: str) -> list[str]:
    """One Gemini call for the opening lines. Empty when it does not answer."""
    path = Path(__file__).resolve().parents[1] / ".cursor" / "skills" / "clip-pick" / "SKILL.md"
    raw = path.read_text(encoding="utf-8") if path.is_file() else ""
    start = raw.find("## Opening lines")
    if start < 0 or not (subject or "").strip():
        return []
    system = raw[start:]
    cut = system.find("\n## ", 3)
    if cut > 0:
        system = system[:cut]
    system += '\n\nJSON only. No markdown. For this call return {"lines":["..."]} and no picks.'
    opening = [word.upper() for word in re.findall(r"[A-Za-z0-9']+", subject) if word.lower() not in _STOP][:3]
    note = ""
    got: list[str] = []
    from agy import ask

    for _ in range(2):
        user = f"{note}Kind: {kind}\n\nSpoken words:\n{subject[:4000]}"
        text = ""
        for model in ("gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon", "gemini-4-argon"):
            try:
                text = ask(system, user, model, timeout=90)
            except Exception:
                text = ""
            if text:
                break
        got = []
        body = (text or "").strip()
        if body.startswith("```"):
            body = re.sub(r"^```(?:json)?\s*", "", body)
            body = re.sub(r"\s*```$", "", body)
        data = None
        if body:
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                found = re.search(r"\{.*\}", body, re.S)
                if found:
                    try:
                        data = json.loads(found.group(0))
                    except json.JSONDecodeError:
                        data = None
        if isinstance(data, dict):
            got = lines_for(data.get("lines", data), kind)
        if not (len(opening) >= 3 and [word.rstrip("?") for word in got][:3] == opening):
            break
        note = "The last lines copied the first spoken words in order. Write a different hook. Leave the turn unfinished.\n"
    return got


def phrase(subject: str, kind: str, rng: Random, given: list[str] | None = None) -> tuple[list[str], int]:
    """Short hook copy. Written lines win. Otherwise ask is a question and cloud uses his words."""
    spoken = lines_for(given, kind) if given else []
    if spoken:
        spot = max(
            range(len(spoken)),
            key=lambda i: (
                spoken[i].strip("?").split()[-1]
                not in {"WHY", "WHAT", "HOW", "WHERE", "WHEN", "WHO", "IF", "THE", "A", "AN", "OR", "DOES", "DO"},
                len(spoken[i].strip("?")),
            ),
        )
        return spoken, spot
    text = subject or ""
    raw = re.findall(r"[A-Za-z0-9']+", text)
    kept: list[str] = []
    freq: dict[str, int] = {}
    for word in raw:
        if word.lower() in _STOP:
            continue
        up = word.upper()
        freq[up] = freq.get(up, 0) + 1
        if up not in kept:
            kept.append(up)
    term = max(kept, key=lambda w: (freq[w], -kept.index(w))) if kept else "THIS"
    other = next((w for w in kept if w != term), "IT")
    if kind == "cloud":
        words = [term] + [w for w in kept if w != term]
        return words[:4] or [term], 0
    first = re.split(r"[.?!]", text, maxsplit=1)[0]
    sent = re.findall(r"[A-Za-z0-9']+", first)
    if sent and sent[0].lower() in _OPEN and "?" in text[: len(first) + 1]:
        spoken: list[str] = []
        for word in sent:
            if word.upper() not in spoken:
                spoken.append(word.upper())
            if len(spoken) == 4:
                break
        if spoken and not spoken[-1].endswith("?"):
            spoken[-1] += "?"
        spot = next((i for i, word in enumerate(spoken) if term in word), len(spoken) - 1)
        return spoken or ["WHAT", "IS", term + "?"], spot
    pattern = _ASK[rng.randrange(len(_ASK))]
    words = [part.format(term=term, other=other) for part in pattern]
    return words, next(i for i, word in enumerate(words) if term in word)


def burn(picture: Path, dest: Path, mov: Path, clip: Path | None, work: Path) -> float:
    """Burn the hook text. A face slice from this video fills the frame and stays silent."""
    from make_shorts import probe_duration, video_encoder

    dest.parent.mkdir(parents=True, exist_ok=True)
    duration = probe_duration(picture)
    inputs = ["-i", str(picture)]
    use_clip = clip is not None and clip.is_file()
    span = probe_duration(clip) if use_clip else 0.0
    if use_clip and (span < 0.4 or span > 8):
        use_clip = False
        span = 0.0
    if use_clip:
        inputs += ["-i", str(clip)]
    inputs += ["-i", str(mov)]
    if use_clip:
        filt = (
            f"[1:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
            f"trim=duration={span:.3f},setpts=PTS-STARTPTS[clip];"
            f"[2:v]format=rgba,setpts=PTS-STARTPTS[hk];"
            f"[0:v][clip]overlay=0:0:enable='lt(t,{span:.3f})'[mid];"
            f"[mid][hk]overlay=0:0:eof_action=pass[vout]"
        )
    else:
        filt = (
            "[1:v]format=rgba[hk];"
            "[0:v][hk]overlay=0:0:eof_action=pass[vout]"
        )
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", *inputs,
                "-filter_complex", filt,
                "-map", "[vout]", "-map", "0:a?",
                *video_encoder(), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                "-t", f"{duration:.3f}",
                "-movflags", "+faststart", str(dest),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            cwd=str(work),
        )
    except subprocess.CalledProcessError as exc:
        err = exc.stderr.decode("utf-8", "replace")[-900:] if exc.stderr else str(exc)
        raise RuntimeError(err) from exc
    return span if use_clip else 0.0
