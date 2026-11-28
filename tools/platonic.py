#!/usr/bin/env python3
"""Fly platonic solids across a frame.

Each voyage rolls its own speed, size, duration, and light color, and may or
may not scale and may or may not rotate while it crosses. Nothing is seeded.

Pictures are Robert Webb's Stella renders, via Wikimedia Commons
(Tetrahedron.png, Hexahedron.png, Octahedron.png, Dodecahedron.png,
Icosahedron.png). Attribution: Stella, https://www.software3d.com/Stella.php
"""

from __future__ import annotations

import colorsys
import math
import random
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
DIR = HERE.parent / "Music Videos" / "platonic"
NAMES = (
    "tetrahedron.png",
    "hexahedron.png",
    "octahedron.png",
    "dodecahedron.png",
    "icosahedron.png",
)


def lit(src: Image.Image, hue: float, side: int) -> Image.Image:
    """Solid at `side` pixels on its long edge, shining `hue`, with a halo."""
    side = max(8, int(side))
    im = src.convert("RGBA")
    w, h = im.size
    scale = side / max(w, h)
    im = im.resize(
        (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
        Image.Resampling.LANCZOS,
    )
    arr = np.array(im).astype(np.float32)
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3]
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    face = (alpha > 16) & (r > 18) & (r > g * 1.45) & (r > b * 1.45)
    val = np.maximum(np.maximum(r, g), b)
    hr, hg, hb = (c * 255 for c in colorsys.hsv_to_rgb(hue % 1, 0.96, 1))
    rgb[face, 0] = val[face] * (hr / 255)
    rgb[face, 1] = val[face] * (hg / 255)
    rgb[face, 2] = val[face] * (hb / 255)
    metal = (alpha > 16) & ~face
    rgb[metal] = rgb[metal] * 0.62 + np.array([hr, hg, hb]) * (val[metal] / 255)[:, None] * 0.38
    arr[:, :, :3] = np.clip(rgb, 0, 255)
    solid = Image.fromarray(arr.astype(np.uint8), "RGBA")
    pad = max(14, int(side * 0.62))
    pw, ph = solid.width + pad * 2, solid.height + pad * 2
    mask = Image.new("L", (pw, ph), 0)
    mask.paste(solid.getchannel("A"), (pad, pad))
    soft = np.array(mask.filter(ImageFilter.GaussianBlur(max(8, min(32, int(side * 0.18))))), np.float32)
    hot = np.array(mask.filter(ImageFilter.GaussianBlur(max(3, min(10, int(side * 0.05))))), np.float32)
    glow = np.zeros((ph, pw, 4), np.uint8)
    glow[:, :, 0] = int(hr)
    glow[:, :, 1] = int(hg)
    glow[:, :, 2] = int(hb)
    glow[:, :, 3] = np.clip(soft * 1.05 + hot * 0.8, 0, 230).astype(np.uint8)
    plate = Image.fromarray(glow, "RGBA")
    plate.paste(solid, (pad, pad), solid)
    return plate


def over(dst, src, x: int, y: int) -> None:
    sh, sw = src.shape[:2]
    dh, dw = dst.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(dw, x + sw), min(dh, y + sh)
    if x1 <= x0 or y1 <= y0:
        return
    cut = src[y0 - y : y0 - y + (y1 - y0), x0 - x : x0 - x + (x1 - x0)]
    a = cut[:, :, 3:4].astype(np.float32) * (1 / 255)
    base = dst[y0:y1, x0:x1].astype(np.float32)
    base[:, :, :3] = cut[:, :, :3] * a + base[:, :, :3] * (1 - a)
    base[:, :, 3:4] = a * 255 + base[:, :, 3:4] * (1 - a)
    dst[y0:y1, x0:x1] = np.clip(base, 0, 255).astype(np.uint8)


def render(w: int, h: int, duration: float, dest: Path, fps: int = 24, ffmpeg: str | None = None) -> None:
    images = []
    for name in NAMES:
        path = DIR / name
        if not path.is_file():
            sys.exit(f"Missing platonic solid {path}")
        images.append(Image.open(path).convert("RGBA"))
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("Need ffmpeg")
    dest.parent.mkdir(parents=True, exist_ok=True)
    span = min(w, h)
    voyages = []
    t = random.uniform(0.15, 1.1)
    while t < duration - 0.2:
        dur = random.uniform(0.75, 6.4)
        speed = math.exp(random.uniform(math.log(70), math.log(1700)))
        ang = random.uniform(0, math.tau)
        if random.random() < 0.5:
            s0 = random.uniform(0.07, 0.32) * span
            s1 = random.uniform(0.07, 0.32) * span
            if abs(s1 - s0) < span * 0.06:
                s1 = s0 + span * 0.12 if s1 >= s0 else s0 - span * 0.12
            s1 = min(span * 0.38, max(span * 0.05, s1))
        else:
            s0 = s1 = random.uniform(0.07, 0.32) * span
        spin = 0.0
        if random.random() < 0.5:
            spin = random.choice((-1.0, 1.0)) * random.uniform(35, 300)
        along = random.uniform(0.12, 0.88)
        dx = math.cos(ang) * speed
        dy = math.sin(ang) * speed
        px = random.uniform(w * 0.05, w * 0.95)
        py = random.uniform(h * 0.05, h * 0.95)
        voyages.append({
            "t0": t,
            "dur": dur,
            "x0": px - dx * dur * along,
            "y0": py - dy * dur * along,
            "dx": dx,
            "dy": dy,
            "s0": s0,
            "s1": s1,
            "pose": random.uniform(0, 360),
            "spin": spin,
            "hue": random.random(),
            "src": random.randrange(len(images)),
            "built": max(s0, s1),
        })
        print(
            f"  solid {NAMES[voyages[-1]['src']][:-4]} {dur:.2f}s {speed:.0f}px/s "
            f"{s0:.0f}->{s1:.0f}px {'spin' if spin else 'no-spin'} hue {voyages[-1]['hue'] * 360:.0f}",
            flush=True,
        )
        t += random.uniform(0.45, 3.2)
    masters = []
    for v in voyages:
        im = lit(images[v["src"]], v["hue"], int(round(v["built"])))
        if v["spin"] == 0 and v["pose"]:
            im = im.rotate(v["pose"], resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0))
        masters.append(im)
    proc = subprocess.Popen(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
            "-c:v", "qtrle", str(dest),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    frames = max(1, math.ceil(duration * fps - 1e-6))
    arr = np.zeros((h, w, 4), np.uint8)
    assert proc.stdin is not None
    try:
        for i in range(frames):
            now = i / fps
            arr.fill(0)
            for v, master in zip(voyages, masters):
                u = (now - v["t0"]) / v["dur"]
                if u < 0 or u > 1:
                    continue
                elapsed = now - v["t0"]
                side = v["s0"] + (v["s1"] - v["s0"]) * u
                im = master
                if v["s0"] != v["s1"]:
                    factor = side / v["built"]
                    im = master.resize(
                        (max(2, int(master.width * factor)), max(2, int(master.height * factor))),
                        Image.Resampling.BILINEAR,
                    )
                if v["spin"]:
                    im = im.rotate(
                        v["pose"] + v["spin"] * elapsed,
                        resample=Image.Resampling.BILINEAR,
                        expand=True,
                        fillcolor=(0, 0, 0, 0),
                    )
                sp = np.asarray(im)
                fade = min(0.16, v["dur"] * 0.16)
                if elapsed < fade:
                    sp = sp.copy()
                    sp[:, :, 3] = (sp[:, :, 3].astype(np.float32) * (elapsed / fade)).astype(np.uint8)
                elif elapsed > v["dur"] - fade:
                    sp = sp.copy()
                    sp[:, :, 3] = (sp[:, :, 3].astype(np.float32) * ((v["dur"] - elapsed) / fade)).astype(np.uint8)
                over(
                    arr,
                    sp,
                    int(v["x0"] + v["dx"] * elapsed - sp.shape[1] / 2),
                    int(v["y0"] + v["dy"] * elapsed - sp.shape[0] / 2),
                )
            proc.stdin.write(arr.tobytes())
            if i % fps == 0:
                print(f"  platonic {now:.0f}/{duration:.0f}s", flush=True)
    finally:
        proc.stdin.close()
    err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    if proc.wait() != 0:
        sys.exit(err[-2000:] or "ffmpeg failed while writing platonic overlay")


def main() -> None:
    if len(sys.argv) != 5:
        sys.exit("usage: platonic.py WIDTH HEIGHT SECONDS OUT.mov")
    render(int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3]), Path(sys.argv[4]))


if __name__ == "__main__":
    main()
