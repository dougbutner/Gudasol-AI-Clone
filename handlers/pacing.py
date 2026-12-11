"""Timing, pacing, and audio handlers. No network. No model calls."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SFX = ROOT / "data" / "sfx"


def sfx_path(name: str) -> Path:
    """Deterministic local wav. Writes once under data/sfx when the file is absent."""
    path = SFX / name
    if path.is_file() and path.stat().st_size > 44:
        return path
    SFX.mkdir(parents=True, exist_ok=True)
    rate = 22050
    seconds = 0.15 if "whoosh" in name or name.startswith("scratch") else 0.09
    if name.startswith("rewind"):
        seconds = 0.28
    tone_n = int(rate * seconds)
    count = max(tone_n, int(rate * 1.0))
    frames = bytearray()
    for i in range(count):
        t = i / rate
        env = math.exp(-5 * t / max(seconds, 1e-3)) if i < tone_n else 0.0
        if name.startswith("pop"):
            sample = math.sin(2 * math.pi * 880 * t) * env
        elif name.startswith("tick"):
            sample = math.sin(2 * math.pi * 1400 * t) * env
        elif name.startswith("rewind"):
            freq = 900 - 700 * (t / seconds)
            sample = math.sin(2 * math.pi * freq * t) * env
        elif name.startswith("scratch"):
            sample = math.sin(2 * math.pi * (180 + 40 * math.sin(90 * t)) * t) * env
        else:
            sample = math.sin(2 * math.pi * (240 + 600 * t / seconds) * t) * env
        frames += struct.pack("<h", int(max(-1.0, min(1.0, sample * 0.55)) * 32767))
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(frames)
    return path


def safe_tone(name: str, duration: float = 120) -> Any:
    """Tone plus silence. Reading past the wav does not raise."""
    import numpy as np
    from moviepy import AudioClip

    with wave.open(str(sfx_path(name)), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        raw = handle.readframes(handle.getnframes())
    samples = np.frombuffer(raw, dtype="<i2").astype("float64") / 32767.0
    samples = samples.reshape(-1, channels)

    def frame(t: Any) -> Any:
        times = np.atleast_1d(np.asarray(t, dtype="float64"))
        idx = np.floor(times * rate).astype("int64")
        out = np.zeros((len(times), channels))
        ok = (idx >= 0) & (idx < len(samples))
        out[ok] = samples[idx[ok]]
        if np.asarray(t).shape == ():
            return out[0]
        return out

    return AudioClip(frame, duration=duration, fps=rate)


def _factor(t: float, duration: float, scale_start: float, scale_end: float, curve: str) -> float:
    span = duration if curve != "whip" else min(0.4, duration)
    u = min(1.0, max(0.0, t / max(span, 1e-3)))
    if curve in ("ease_out", "whip"):
        u = 1 - (1 - u) ** 3
    elif curve == "ease_in":
        u = u ** 3
    return scale_start + (scale_end - scale_start) * u


def apply_zoom_punch(
    clip: Any,
    scale_start: float = 1.0,
    scale_end: float = 1.12,
    curve: str = "ease_out",
) -> Any:
    """Continuous zoom. MoviePy 2 names this resized; MoviePy 1 names it resize."""
    duration = max(float(clip.duration or 0.0), 0.001)
    w, h = clip.size

    def scale_at(t: float) -> float:
        return _factor(t, duration, scale_start, scale_end, curve)

    grown = (clip.resize if hasattr(clip, "resize") else clip.resized)(scale_at)

    def center(get_frame: Any, t: float) -> Any:
        frame = get_frame(t)
        ih, iw = frame.shape[:2]
        left = max(0, (iw - w) // 2)
        top = max(0, (ih - h) // 2)
        return frame[top : top + h, left : left + w]

    out = grown.transform(center)
    out.size = (w, h)
    return out


def _fit(clip: Any, dur: float) -> Any:
    from moviepy.video.fx.Loop import Loop

    dur = max(0.1, float(dur))
    span = float(clip.duration or 0)
    if span <= 0:
        return clip.with_duration(dur)
    if span + 1e-3 < dur:
        return clip.with_effects([Loop(duration=dur)])
    return clip.subclipped(0, dur)


def beat_cut_sync(clips: list[Any], beat_durations: list[float]) -> Any:
    """Trim or loop each segment to the given duration.

    Pass durations that already include the 0.12s breath on the last beat
    when the spoken track needs it. Loop profiles pass the exact runtime.
    """
    from moviepy import concatenate_videoclips

    durs = [float(item) for item in beat_durations]
    seq = list(clips)
    if not seq or not durs:
        raise ValueError("beat_cut_sync needs clips and durations")
    while len(seq) < len(durs):
        seq.append(seq[-1])
    fitted = [_fit(clip, dur) for clip, dur in zip(seq, durs)]
    if len(fitted) == 1:
        return fitted[0]
    return concatenate_videoclips(fitted, method="compose")


def _hold(clip: Any, dur: float, gray: bool) -> Any:
    import numpy as np
    from moviepy import ImageClip

    stamp = max(0.0, float(clip.duration or 0.1) - 0.04)
    frame = clip.get_frame(min(stamp, max(0.0, float(clip.duration or 0.1) - 1e-3)))
    rgb = frame[:, :, :3]
    if gray:
        tone = (rgb.astype("float32") @ [0.299, 0.587, 0.114]).astype("uint8")
        rgb = np.stack([tone, tone, tone], axis=-1)
    still = ImageClip(rgb).with_duration(dur)
    name = "scratch.wav" if gray else "whoosh_subtle.wav"
    return still.with_audio(safe_tone(name).subclipped(0, dur))


def dialogue_turn_stitch(
    segments_a: list[Any],
    segments_b: list[Any],
    interleave_order: list[str],
    crossfade_audio: float = 0.05,
) -> Any:
    """Interleave speaker slices. A 0.15s whoosh sits on each speaker swap."""
    from moviepy import concatenate_videoclips
    from moviepy.audio.fx.AudioFadeIn import AudioFadeIn

    pools = {"a": list(segments_a), "b": list(segments_b)}
    cursor = {"a": 0, "b": 0}
    parts: list[Any] = []
    prev = ""
    for raw in interleave_order:
        token = str(raw).lower()
        if token == "freeze":
            if parts:
                parts.append(_hold(parts[-1], 0.4, gray=True))
            continue
        if token not in pools:
            raise ValueError(f"unknown speaker {token!r}")
        seg = pools[token][cursor[token]]
        cursor[token] += 1
        if prev and prev != token:
            parts.append(_hold(seg, 0.15, gray=False))
        if crossfade_audio > 0 and getattr(seg, "audio", None) is not None:
            seg = seg.with_effects([AudioFadeIn(float(crossfade_audio))])
        parts.append(seg)
        prev = token
    if not parts:
        raise ValueError("dialogue_turn_stitch received no segments")
    if len(parts) == 1:
        return parts[0]
    return concatenate_videoclips(parts, method="compose")


def auto_duck_bgm(voice_clip: Any, bgm_clip: Any, duck_db: float = -18) -> Any:
    """Attenuate background music while speech energy is above the threshold."""
    import numpy as np
    from moviepy import AudioArrayClip

    voice = voice_clip.audio if getattr(voice_clip, "audio", None) is not None else voice_clip
    bgm = bgm_clip.audio if getattr(bgm_clip, "audio", None) is not None else bgm_clip
    fps = 44100
    voice_arr = np.asarray(voice.to_soundarray(fps=fps), dtype="float64")
    bgm_arr = np.asarray(bgm.to_soundarray(fps=fps), dtype="float64")
    if voice_arr.ndim == 1:
        voice_arr = voice_arr[:, None]
    if bgm_arr.ndim == 1:
        bgm_arr = bgm_arr[:, None]
    count = min(len(voice_arr), len(bgm_arr))
    energy = np.sqrt(np.mean(voice_arr[:count] ** 2, axis=1))
    win = max(1, int(0.04 * fps))
    kernel = np.ones(win) / win
    smooth = np.convolve(energy, kernel, mode="same")
    thresh = max(0.02, float(np.percentile(smooth, 55)) * 0.65)
    gain = np.ones(count, dtype="float64")
    gain[smooth > thresh] = 10 ** (float(duck_db) / 20)
    ducked = bgm_arr[:count] * gain[:, None]
    audio = AudioArrayClip(ducked, fps=fps)
    if hasattr(bgm_clip, "with_audio"):
        return bgm_clip.with_audio(audio)
    return audio
