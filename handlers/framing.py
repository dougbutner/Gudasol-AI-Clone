"""Vision, face, and object framing. MediaPipe runs every 15 frames."""

from __future__ import annotations

from typing import Any

W, H = 1080, 1920


def _speaker_at(active_speaker: Any, t: float) -> str:
    if callable(active_speaker):
        return str(active_speaker(t))
    if isinstance(active_speaker, str):
        return active_speaker
    cursor = 0.0
    last = "a"
    for item in active_speaker or []:
        if isinstance(item, str):
            return item
        last = str(item.get("speaker") or "a")
        span = float(item.get("dur") or 0)
        if cursor <= t < cursor + span:
            return last
        cursor += span
    return last


def _schedule_end(active_speaker: Any) -> float:
    if not isinstance(active_speaker, (list, tuple)):
        return 0.0
    total = 0.0
    for item in active_speaker:
        if isinstance(item, dict):
            total += float(item.get("dur") or 0)
    return total


def _cover(frame: Any, out_w: int, out_h: int, punch: float) -> Any:
    from PIL import Image
    import numpy as np

    im = Image.fromarray(frame[:, :, :3].astype("uint8"))
    scale = punch * max(out_w / max(im.width, 1), out_h / max(im.height, 1))
    nw = max(out_w, int(round(im.width * scale)))
    nh = max(out_h, int(round(im.height * scale)))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    left = max(0, (nw - out_w) // 2)
    top = max(0, (nh - out_h) // 2)
    im = im.crop((left, top, left + out_w, top + out_h))
    return np.asarray(im)


def _frame_at(clip: Any, t: float) -> Any:
    span = float(clip.duration or 0)
    if span <= 0:
        return clip.get_frame(0)
    return clip.get_frame(min(span - 1e-3, t % span))


def _crop_norm(frame: Any, cx: float, cy: float, zoom: float, out_w: int, out_h: int) -> Any:
    import numpy as np

    ih, iw = frame.shape[:2]
    view_w = iw / max(zoom, 1.0)
    view_h = view_w * (out_h / out_w)
    if view_h > ih:
        view_h = ih / max(zoom, 1.0)
        view_w = view_h * (out_w / out_h)
    left = int(round(cx * iw - view_w / 2))
    top = int(round(cy * ih - view_h / 2))
    left = max(0, min(left, iw - int(view_w)))
    top = max(0, min(top, ih - int(view_h)))
    crop = frame[top : top + int(view_h), left : left + int(view_w)]
    if crop.size == 0:
        crop = frame
    return _cover(np.asarray(crop), out_w, out_h, 1.0)


def face_center_lock(clip: Any, zoom: float = 1.15, smooth_alpha: float = 0.15) -> Any:
    """Track the face centroid every 15 frames and keep it in the crop."""
    import mediapipe as mp
    import numpy as np

    if not hasattr(mp, "solutions"):
        raise RuntimeError("mediapipe.solutions.face_detection is not available")
    fps = float(clip.fps or 30) or 30.0
    dur = float(clip.duration or 0)
    if dur <= 0:
        return clip
    detector = mp.solutions.face_detection.FaceDetection(model_selection=0, min_detection_confidence=0.5)
    samples: list[tuple[float, float, float]] = []
    cx = cy = 0.5
    try:
        t = 0.0
        step = 15.0 / fps
        while t < dur - 1e-4:
            frame = clip.get_frame(min(t, dur - 1e-3))
            rgb = np.ascontiguousarray(frame[:, :, :3])
            if rgb.dtype != np.uint8:
                rgb = rgb.astype("uint8")
            found = detector.process(rgb)
            if found and found.detections:
                box = found.detections[0].location_data.relative_bounding_box
                raw_x = float(box.xmin) + float(box.width) / 2
                raw_y = float(box.ymin) + float(box.height) / 2
                cx = smooth_alpha * raw_x + (1.0 - smooth_alpha) * cx
                cy = smooth_alpha * raw_y + (1.0 - smooth_alpha) * cy
            samples.append((t, cx, cy))
            t += step
    finally:
        close = getattr(detector, "close", None)
        if close:
            close()
    if not samples:
        samples.append((0.0, 0.5, 0.5))
    out_w, out_h = (W, 960) if int(clip.h) <= 1000 else (W, H)

    def fl(get_frame: Any, t: float) -> Any:
        sx, sy = samples[-1][1], samples[-1][2]
        for stamp, x, y in samples:
            if stamp <= t + 1e-6:
                sx, sy = x, y
            else:
                break
        return _crop_norm(get_frame(t), sx, sy, zoom, out_w, out_h)

    out = clip.transform(fl)
    out.size = (out_w, out_h)
    return out


def dual_speaker_crop(
    clip_a: Any,
    clip_b: Any,
    active_speaker: Any,
    layout: str = "split_50_50_h",
) -> Any:
    """Stack two speakers. The inactive pane is darkened to 0.55. The active pane punches to 1.06."""
    import numpy as np
    from moviepy import VideoClip

    horizontal = layout != "split_50_50_v"
    pane_w, pane_h = (W, H // 2) if horizontal else (W // 2, H)
    dur = max(float(clip_a.duration or 0), float(clip_b.duration or 0), _schedule_end(active_speaker), 0.1)

    def frame(t: float) -> Any:
        who = _speaker_at(active_speaker, t)
        fa = _cover(_frame_at(clip_a, t), pane_w, pane_h, 1.06 if who in ("a", "both") else 1.0)
        fb = _cover(_frame_at(clip_b, t), pane_w, pane_h, 1.06 if who in ("b", "both") else 1.0)
        if who == "a":
            fb = (fb.astype("float32") * 0.55).astype("uint8")
        elif who == "b":
            fa = (fa.astype("float32") * 0.55).astype("uint8")
        canvas = np.zeros((H, W, 3), dtype="uint8")
        if horizontal:
            canvas[:pane_h] = fa
            canvas[H - pane_h :] = fb
            canvas[H // 2 - 3 : H // 2 + 3, :] = 255
        else:
            canvas[:, :pane_w] = fa
            canvas[:, W - pane_w :] = fb
            canvas[:, W // 2 - 3 : W // 2 + 3] = 255
        return canvas

    return VideoClip(frame_function=frame, duration=dur).with_fps(float(clip_a.fps or 30))


def object_focus_crop(clip: Any, bbox_norm: list[float] | tuple[float, float, float, float], pad: float = 0.15) -> Any:
    """Crop a normalized [ymin, xmin, ymax, xmax] box and scale it to the viewport."""
    ymin, xmin, ymax, xmax = (float(v) for v in bbox_norm)
    bw = max(0.02, xmax - xmin)
    bh = max(0.02, ymax - ymin)
    xmin = max(0.0, xmin - pad * bw)
    xmax = min(1.0, xmax + pad * bw)
    ymin = max(0.0, ymin - pad * bh)
    ymax = min(1.0, ymax + pad * bh)
    out_w, out_h = (W, 960) if int(clip.h) <= 1000 else (W, H)

    def fl(get_frame: Any, t: float) -> Any:
        frame = get_frame(t)
        ih, iw = frame.shape[:2]
        x0 = int(xmin * iw)
        y0 = int(ymin * ih)
        x1 = max(x0 + 2, min(iw, int(xmax * iw)))
        y1 = max(y0 + 2, min(ih, int(ymax * ih)))
        return _cover(frame[y0:y1, x0:x1], out_w, out_h, 1.0)

    out = clip.transform(fl)
    out.size = (out_w, out_h)
    return out


def _circle_mask(diameter: int) -> Any:
    from PIL import Image, ImageDraw

    scale = 4
    big = diameter * scale
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((1, 1, big - 2, big - 2), fill=255)
    return mask.resize((diameter, diameter), Image.Resampling.LANCZOS)


def _pip_origin(pos: tuple[str, str], diameter: int) -> tuple[int, int]:
    side, edge = pos
    x = W - diameter - 48 if side == "right" else 48
    if edge == "top":
        y = 220
    elif edge == "bottom":
        y = H - 380 - diameter
    else:
        y = (H - diameter) // 2
    return x, y


def pip_circle_cam(
    face_clip: Any,
    bg_clip: Any,
    diameter: int = 340,
    pos: tuple[str, str] = ("right", "bottom"),
) -> Any:
    """Circular face cam over full-bleed picture. The mask is an anti-aliased ellipse."""
    import numpy as np
    from moviepy import VideoClip
    from PIL import Image

    dur = max(float(bg_clip.duration or 0), float(face_clip.duration or 0), 0.1)
    mask = _circle_mask(int(diameter))
    origin = _pip_origin(pos, int(diameter))

    def frame(t: float) -> Any:
        bg = _cover(_frame_at(bg_clip, t), W, H, 1.0)
        face = _cover(_frame_at(face_clip, t), int(diameter), int(diameter), 1.0)
        plate = Image.fromarray(bg).convert("RGBA")
        cam = Image.fromarray(face).convert("RGBA")
        cam.putalpha(mask)
        plate.paste(cam, origin, cam)
        return np.asarray(plate.convert("RGB"))

    return VideoClip(frame_function=frame, duration=dur).with_fps(float(bg_clip.fps or 30))
