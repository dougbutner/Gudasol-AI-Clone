#!/usr/bin/env python3
"""Pick a Shorts thumbnail with a face, the hands, and a short surprising line."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import make_shorts as shorts

W, H = 1080, 1920
SAFE_TOP = 140
SAFE_BOTTOM = 360
FONT_CANDIDATES = (
    Path("/Users/fresh/Library/Fonts/BebasNeue Bold.otf"),
    Path("/Users/fresh/Library/Fonts/BebasNeue-Bold.otf"),
)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if path.is_file():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def _union(boxes: list[dict]) -> tuple[float, float, float, float] | None:
    if not boxes:
        return None
    x0 = min(float(b["x"]) for b in boxes)
    y0 = min(float(b["y"]) for b in boxes)
    x1 = max(float(b["x"]) + float(b["w"]) for b in boxes)
    y1 = max(float(b["y"]) + float(b["h"]) for b in boxes)
    return x0, y0, x1, y1


def _score(row: dict) -> float:
    faces = row.get("faces") or []
    hands = row.get("hands") or []
    if not faces:
        return -1.0
    face = faces[0]
    width = float(row.get("width") or 1)
    height = float(row.get("height") or 1)
    area = float(face["w"]) * float(face["h"])
    if area < width * height * 0.012:
        return -1.0
    yaw = abs(float(face.get("yaw") or 0))
    if yaw > 1.05:
        return -1.0
    score = area * (0.4 + float(face.get("open") or 0) * 4 + float(face.get("brow") or 0))
    score *= max(0.25, 1 - yaw * 0.4)
    if hands:
        score *= 2.4 + min(2.0, 0.35 * len(hands))
        score += sum(float(h["w"]) * float(h["h"]) for h in hands) * 0.15
    return score


def pick_row(rows: list[dict]) -> dict | None:
    both = [row for row in rows if (row.get("faces") and row.get("hands") and _score(row) > 0)]
    pool = both or [row for row in rows if _score(row) > 0]
    if not pool:
        return None
    return max(pool, key=_score)


def _cover(im: Image.Image, tw: int, th: int, cx: float, cy: float) -> Image.Image:
    scale = max(tw / max(im.width, 1), th / max(im.height, 1))
    nw = max(tw, int(round(im.width * scale)))
    nh = max(th, int(round(im.height * scale)))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    left = int(round(cx * scale - tw / 2))
    top = int(round(cy * scale - th / 2))
    left = max(0, min(nw - tw, left))
    top = max(0, min(nh - th, top))
    return im.crop((left, top, left + tw, top + th))


def _text_metrics(words: list[str]) -> tuple[list[str], list[int], list[int], int]:
    lines = [w.strip().upper() for w in words if str(w).strip()][:4] or ["LOOK"]
    draw = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    size = 118 if len(lines) <= 3 else 96
    face_font = _font(size)
    widths, heights = [], []
    for word in lines:
        box = draw.textbbox((0, 0), word, font=face_font, stroke_width=10)
        widths.append(box[2] - box[0])
        heights.append(box[3] - box[1])
    return lines, widths, heights, sum(heights) + 10 * (len(lines) - 1)


def _hits(y: int, block_h: int, mapped: list[tuple[float, float, float, float]]) -> bool:
    top, bot = y - 8, y + block_h + 8
    return any(not (bot < box[1] or top > box[3]) for box in mapped)


def compose(src: Image.Image, row: dict, words: list[str]) -> Image.Image:
    """9:16 still. Face and hands stay in frame. Text sits off those boxes."""
    faces = row.get("faces") or []
    hands = row.get("hands") or []
    boxes = list(faces[:1]) + list(hands)
    union = _union(boxes)
    src = src.convert("RGB")
    lines, widths, heights, block_h = _text_metrics(words)
    mapped: list[tuple[float, float, float, float]] = []
    if union is None:
        plate = _cover(src, W, H, src.width / 2, src.height / 2)
    else:
        pad_x = (union[2] - union[0]) * 0.18
        pad_y = (union[3] - union[1]) * 0.18
        x0 = max(0.0, union[0] - pad_x)
        y0 = max(0.0, union[1] - pad_y)
        x1 = min(float(src.width), union[2] + pad_x)
        y1 = min(float(src.height), union[3] + pad_y)
        need_w = max(1.0, x1 - x0)
        need_h = max(1.0, y1 - y0)
        if need_w / need_h <= W / H + 0.02 and src.height >= src.width * H / W * 0.92:
            plate = _cover(src, W, H, (x0 + x1) / 2, (y0 + y1) / 2)
            scale = max(W / src.width, H / src.height)
            left = max(0, min(src.width * scale - W, (x0 + x1) / 2 * scale - W / 2))
            top = max(0, min(src.height * scale - H, (y0 + y1) / 2 * scale - H / 2))
            for box in boxes:
                mapped.append((
                    float(box["x"]) * scale - left,
                    float(box["y"]) * scale - top,
                    (float(box["x"]) + float(box["w"])) * scale - left,
                    (float(box["y"]) + float(box["h"])) * scale - top,
                ))
        else:
            bg = _cover(src, W, H, src.width / 2, src.height / 2).filter(ImageFilter.GaussianBlur(28))
            bg = Image.blend(bg, Image.new("RGB", (W, H), (8, 8, 8)), 0.35)
            room_top = SAFE_TOP + block_h + 36
            room_bot = H - SAFE_BOTTOM - 24
            fit = min((W * 0.92) / need_w, (room_bot - room_top) / need_h)
            cw = max(2, int(round(need_w * fit)))
            ch = max(2, int(round(need_h * fit)))
            crop = src.crop((int(x0), int(y0), int(x1), int(y1))).resize((cw, ch), Image.Resampling.LANCZOS)
            px = (W - cw) // 2
            py = room_top
            bg.paste(crop, (px, py))
            plate = bg
            for box in boxes:
                mapped.append((
                    px + (float(box["x"]) - x0) * fit,
                    py + (float(box["y"]) - y0) * fit,
                    px + (float(box["x"]) + float(box["w"]) - x0) * fit,
                    py + (float(box["y"]) + float(box["h"]) - y0) * fit,
                ))
    busy_top = min((b[1] for b in mapped), default=H * 0.42)
    busy_bot = max((b[3] for b in mapped), default=H * 0.62)
    y = SAFE_TOP + 8
    for guess in (SAFE_TOP + 8, int(busy_bot + 28), int(busy_top - block_h - 24), H - SAFE_BOTTOM - block_h):
        guess = max(SAFE_TOP, min(H - SAFE_BOTTOM - block_h, guess))
        if not _hits(guess, block_h, mapped):
            y = guess
            break
    draw = ImageDraw.Draw(plate)
    face_font = _font(118 if len(lines) <= 3 else 96)
    for i, word in enumerate(lines):
        wx = (W - widths[i]) // 2
        draw.text(
            (wx, y),
            word,
            font=face_font,
            fill=(255, 220, 40),
            stroke_width=10,
            stroke_fill=(0, 0, 0),
        )
        y += heights[i] + 10
    return plate


def make(
    video: Path,
    start: float,
    end: float,
    dest: Path,
    words: list[str],
    work: Path,
) -> Path | None:
    """Write a 1080x1920 jpg. Prefer a frame that has both a face and hands."""
    span = max(0.4, end - start)
    folder = work / "thumb-frames"
    shorts.extract_sample_frames(video, start, span, folder, fps=1.0 if span > 24 else 2.0)
    rows = shorts.detect_faces_dir(folder)
    row = pick_row(rows)
    frames = sorted(folder.glob("*.jpg"))
    if not frames:
        return None
    src_path = frames[0]
    if row is not None:
        name = str(row.get("file") or "")
        hit = folder / name
        if hit.is_file():
            src_path = hit
        else:
            try:
                idx = int(Path(name).stem.replace("f", "") or "1") - 1
                if 0 <= idx < len(frames):
                    src_path = frames[idx]
            except ValueError:
                src_path = frames[min(len(frames) // 3, len(frames) - 1)]
    else:
        row = {"faces": [], "hands": [], "width": 0, "height": 0}
        src_path = frames[min(len(frames) // 3, len(frames) - 1)]
    dest.parent.mkdir(parents=True, exist_ok=True)
    compose(Image.open(src_path), row, words).save(dest, quality=90)
    sidecar = dest.with_suffix(".json")
    sidecar.write_text(
        json.dumps(
            {
                "file": src_path.name,
                "face": bool(row.get("faces")),
                "hands": len(row.get("hands") or []),
                "words": words,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return dest if dest.is_file() else None


def words_from(lines: dict | None, fallback: list[str] | None = None) -> list[str]:
    blob = lines or {}
    got = blob.get("thumb") if isinstance(blob, dict) else None
    if isinstance(got, list) and len(got) >= 2:
        return [str(w).upper() for w in got][:4]
    if fallback:
        return [str(w).upper() for w in fallback][:4]
    return ["LOOK", "HERE"]
