#!/usr/bin/env python3
"""Render READY rows from Render_Queue with local handlers only.

No hosted model call. faster-whisper aligns the voice on this machine.
MoviePy writes the 1080x1920 H.264 file.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import strategies  # noqa: E402
from handlers import HANDLER_REGISTRY  # noqa: E402
from handlers.framing import dual_speaker_crop, face_center_lock, object_focus_crop, pip_circle_cam
from handlers.pacing import apply_zoom_punch, auto_duck_bgm, beat_cut_sync, dialogue_turn_stitch, safe_tone
from handlers.typography import (
    render_list_counter_badge,
    render_persisted_header,
    render_redacted_reveal,
    render_speaker_tag,
    render_word_karaoke,
)
from scripts.seed_strategies import STRATEGIES  # noqa: E402

VIDEO = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
TEXT_KEYS = (
    "hook_text", "beat_1_text", "beat_2_text", "beat_3_text", "beat_4_text", "beat_5_text", "cta_text",
)
OVERLAYS = {
    "render_persisted_header",
    "render_speaker_tag",
    "render_word_karaoke",
    "render_list_counter_badge",
    "render_redacted_reveal",
}
_WHISPER: dict[str, Any] = {}


def _load_env() -> None:
    for path in (ROOT / ".env", ROOT / "Gudasol" / ".env", ROOT / "Aquarius Academy" / ".env"):
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def _db() -> sqlite3.Connection:
    path = ROOT / "data" / "ceo.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    strategies.ensure(conn)
    return conn


def _catalog(slug: str) -> dict[str, Any] | None:
    for spec in STRATEGIES:
        if spec["slug"] == slug:
            row = dict(spec)
            row["timeline_blueprint_json"] = json.dumps(spec["timeline"], separators=(",", ":"))
            return row
    return None


def lookup_strategy(conn: sqlite3.Connection, niche: str, slug: str) -> dict[str, Any]:
    found = conn.execute(
        """
        SELECT slug, name, layout_mode, face_track_rule, caption_style_id,
               pacing_profile, timeline_blueprint_json, required_assets, strategy_doc_url
        FROM strategies WHERE niche = ? AND slug = ?
        """,
        (niche, slug),
    ).fetchone()
    if found and (found["timeline_blueprint_json"] or ""):
        return {key: found[key] or "" for key in found.keys()}
    spec = _catalog(slug)
    if spec:
        return spec
    raise KeyError(slug)


def _rows_from_sheet(niche: str) -> list[dict[str, str]]:
    grid = strategies.read_tab(niche, "Render_Queue", "A1:P")
    if not grid:
        return []
    header = [cell.strip() for cell in grid[0]]
    found = []
    for index, raw in enumerate(grid[1:], start=2):
        padded = list(raw) + [""] * (len(header) - len(raw))
        item = {header[i]: padded[i] for i in range(len(header))}
        item["_sheet_row"] = str(index)
        if item.get("status", "").strip().upper() == "READY":
            found.append(item)
    return found


def _mark(niche: str, row: dict[str, str], status: str, output: str) -> None:
    sheet_row = row.get("_sheet_row")
    if sheet_row:
        try:
            strategies.write_range(niche, "Render_Queue", f"B{sheet_row}", [[status]])
            if output:
                strategies.write_range(niche, "Render_Queue", f"O{sheet_row}", [[output]])
        except Exception as exc:
            print(f"sheet status skipped: {exc}"[:200])
    row["status"] = status
    if output:
        row["output_mp4_path"] = output
    conn = _db()
    try:
        strategies.save_queue(conn, niche, row)
    finally:
        conn.close()


def _file(value: str) -> Path | None:
    if not value:
        return None
    path = Path(value).expanduser()
    if path.is_file():
        return path
    return None


def _broll(root: Path) -> list[Path]:
    folder = root / "broll"
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if path.suffix.lower() in VIDEO)


def _need(required: str) -> list[str]:
    return [part.strip() for part in (required or "").split(",") if part.strip()]


def _resolve(row: dict[str, str], required: str) -> tuple[dict[str, Any], list[str]]:
    voice = _file(row.get("voice_audio_path") or "")
    root = voice.parent if voice else ROOT / "data" / "renders" / (row.get("queue_id") or "queue")
    speaker_a = _file(row.get("speaker_a_ref") or "") or _file(str(root / "talking_head.mp4")) or _file(str(root / "speaker_a.mp4"))
    speaker_b = _file(row.get("speaker_b_ref") or "") or _file(str(root / "speaker_b.mp4"))
    clips = _broll(root)
    sources: dict[str, Any] = {
        "root": root,
        "voice": voice,
        "a_path": speaker_a,
        "b_path": speaker_b,
        "broll_paths": clips,
        "broll_i": 0,
    }
    missing = []
    for slot in _need(required):
        if slot in ("whoosh_sfx", "pop_sfx", "rewind_sfx"):
            continue
        if slot in ("talking_head", "speaker_a_clip") and speaker_a is None:
            missing.append(slot)
        elif slot == "speaker_b_clip" and speaker_b is None:
            missing.append(slot)
        elif slot == "5_broll_clips" and len(clips) < 1:
            missing.append(slot)
    return sources, missing


def _open_video(path: Path | None, dur: float, fps: int) -> Any:
    from moviepy import ColorClip, VideoFileClip

    if path is None:
        return ColorClip((1080, 1920), color=(5, 7, 5), duration=max(0.2, dur)).with_fps(fps)
    clip = VideoFileClip(str(path))
    if not clip.fps:
        clip = clip.with_fps(fps)
    return clip


def _prepare(sources: dict[str, Any], dur: float, fps: int, rule: str) -> None:
    sources["a"] = _open_video(sources.get("a_path"), dur, fps)
    sources["b"] = _open_video(sources.get("b_path"), dur, fps) if sources.get("b_path") else None
    sources["face"] = sources["a"]
    if sources.get("broll_paths"):
        sources["bg"] = _open_video(sources["broll_paths"][0], dur, fps)
    else:
        sources["bg"] = sources["a"]
    if rule == "mediapipe_center_lock":
        try:
            sources["a"] = face_center_lock(sources["a"])
            sources["face"] = sources["a"]
            if sources.get("b") is not None and sources.get("b_path"):
                sources["b"] = face_center_lock(sources["b"])
            sources["locked"] = True
        except Exception as exc:
            print(f"face track skipped: {exc}"[:200])
            sources["locked"] = False


def _next_broll(sources: dict[str, Any], dur: float, fps: int) -> Any:
    paths: list[Path] = sources.get("broll_paths") or []
    if not paths:
        return sources.get("bg") or sources.get("a")
    path = paths[sources["broll_i"] % len(paths)]
    sources["broll_i"] += 1
    return _open_video(path, dur, fps)


def _window(clip: Any, start: float, span: float) -> Any:
    from moviepy.video.fx.Loop import Loop

    span = max(0.1, float(span))
    start = max(0.0, float(start))
    total = start + span
    src = clip
    have = float(clip.duration or 0)
    if have <= 0:
        return clip.with_duration(span)
    if have + 1e-3 < total:
        src = clip.with_effects([Loop(duration=total + 0.05)])
    return src.subclipped(start, start + span)


def _turn_durs(params: dict[str, Any], order: list[str], fallback: float) -> list[float]:
    raw = list(params.get("turn_durs") or [])
    if len(raw) == len(order):
        return [float(item) for item in raw]
    turn = float(params.get("turn_dur") or fallback or 2.0)
    return [0.4 if token == "freeze" else turn for token in order]


def _stitch(sources: dict[str, Any], params: dict[str, Any], dur: float) -> Any:
    order = [str(token).lower() for token in (params.get("order") or ["a", "b"])]
    spans = _turn_durs(params, order, dur / max(1, len(order)))
    pools = {"a": [], "b": []}
    used = {"a": 0.0, "b": 0.0}
    for token, span in zip(order, spans):
        if token == "freeze":
            continue
        src = sources["a"] if token == "a" else (sources.get("b") or sources["a"])
        pools[token].append(_window(src, used[token], span))
        used[token] += span
    if not pools["a"]:
        pools["a"].append(_window(sources["a"], 0, max(0.2, dur)))
    if not pools["b"]:
        pools["b"].append(_window(sources.get("b") or sources["a"], 0, max(0.2, dur)))
    stitched = dialogue_turn_stitch(pools["a"], pools["b"], order, crossfade_audio=float(params.get("crossfade_audio") or 0.05))
    return beat_cut_sync([stitched], [dur])


def _picture(name: str, picture: Any, sources: dict[str, Any], params: dict[str, Any], dur: float, layout: str) -> Any:
    if name == "face_center_lock" and not sources.get("locked"):
        zoom = float(params.get("zoom") or 1.15)
        return face_center_lock(picture, zoom=zoom, smooth_alpha=float(params.get("smooth_alpha") or 0.15))
    if name == "apply_zoom_punch":
        return apply_zoom_punch(
            picture,
            scale_start=float(params.get("scale_start") or 1.0),
            scale_end=float(params.get("scale_end") or 1.12),
            curve=str(params.get("curve") or "ease_out"),
        )
    if name == "object_focus_crop":
        return object_focus_crop(picture, params.get("bbox_norm") or [0.15, 0.15, 0.85, 0.85], pad=float(params.get("pad") or 0.15))
    if name == "dual_speaker_crop":
        other = sources.get("b") or sources.get("bg") or picture
        return beat_cut_sync([
            dual_speaker_crop(sources["a"], other, params.get("active") or "both", params.get("layout") or layout),
        ], [dur])
    if name == "pip_circle_cam":
        pos = tuple(params.get("pos") or (("left", "bottom") if layout.endswith("left") else ("right", "bottom")))
        bg = sources.get("bg") or picture
        return pip_circle_cam(sources.get("face") or sources["a"], bg, diameter=int(params.get("diameter") or 340), pos=pos)  # type: ignore[arg-type]
    if name == "dialogue_turn_stitch":
        stitched = _stitch(sources, params, dur)
        if layout.startswith("split"):
            other = sources.get("b") or sources["a"]
            active = params.get("active") or "a"
            split = dual_speaker_crop(sources["a"], other, active, params.get("layout") or layout)
            split = beat_cut_sync([split], [dur])
            if getattr(stitched, "audio", None) is not None:
                split = split.with_audio(stitched.audio)
            return split
        return stitched
    if name == "beat_cut_sync":
        return beat_cut_sync([picture], [dur])
    return picture


def _text(params: dict[str, Any], texts: dict[str, str]) -> str:
    raw = texts.get(str(params.get("slot") or "hook_text")) or ""
    part = params.get("part")
    if part and "||" in raw:
        left, _, right = raw.partition("||")
        raw = left if part == "myth" else right
    return " ".join(raw.split())


def _even_words(texts: dict[str, str], timeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    cursor = 0.0
    for beat in timeline:
        params = beat.get("params") or {}
        dur = float(beat["dur"])
        tokens = _text(params, texts).split()
        if not tokens:
            cursor += dur
            continue
        step = dur / len(tokens)
        for i, token in enumerate(tokens):
            words.append({"text": token, "start": cursor + i * step, "end": cursor + (i + 1) * step})
        cursor += dur
    return words


def _align(path: Path) -> list[dict[str, Any]]:
    from faster_whisper import WhisperModel

    if "model" not in _WHISPER:
        _WHISPER["model"] = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    segments, _info = _WHISPER["model"].transcribe(str(path), language="en", word_timestamps=True, vad_filter=True, beam_size=1)
    words = []
    for seg in segments:
        for word in seg.words or []:
            token = (word.word or "").strip()
            if token:
                words.append({"text": token, "start": float(word.start), "end": float(word.end)})
    return words


def _say(texts: dict[str, str], dest: Path) -> Path | None:
    script = " ".join(texts[key] for key in TEXT_KEYS if texts.get(key))
    if not script.strip() or not subprocess.call(["bash", "-lc", "command -v say"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    aiff = dest.with_suffix(".aiff")
    subprocess.run(["say", "-o", str(aiff), script], check=True, capture_output=True)
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(aiff), "-ac", "1", "-ar", "16000", str(dest)],
        check=True, capture_output=True,
    )
    return dest


def _logo(duration: float) -> Any | None:
    from PIL import Image
    import numpy as np
    from moviepy import ImageClip

    path = ROOT / "Token Images" / "EASY.png"
    if not path.is_file():
        return None
    im = Image.open(path).convert("RGBA")
    im.thumbnail((168, 168))
    return ImageClip(np.asarray(im)).with_duration(duration).with_position((1080 - im.width - 36, 36))


def _codec() -> tuple[str, list[str]]:
    try:
        out = subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"], text=True, stderr=subprocess.STDOUT)
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return "libx264", ["-preset", "veryfast", "-crf", "20"]
    if "libx264" in out:
        return "libx264", ["-preset", "veryfast", "-crf", "20"]
    if "h264_videotoolbox" in out:
        return "h264_videotoolbox", ["-b:v", "8M"]
    return "libx264", ["-preset", "veryfast", "-crf", "20"]


def _overlay(name: str, text: str, params: dict[str, Any], words: list[dict[str, Any]], cursor: float, dur: float, style: str, topic: str) -> Any | None:
    if name == "render_persisted_header":
        return render_persisted_header(
            text or topic or " ",
            y_pos=int(params.get("y") or params.get("y_pos") or 230),
            bg_pill=str(params.get("bg") or params.get("bg_pill") or "#FFCC00"),
            text_color=str(params.get("text_color") or "#000000"),
        ).with_start(cursor).with_duration(dur)
    if name == "render_speaker_tag":
        side = "bottom" if str(params.get("speaker") or "a") == "b" else "top"
        accent = "#FFB300" if side == "bottom" else "#00E5FF"
        return render_speaker_tag("PERSON B" if side == "bottom" else "PERSON A", topic or text or "SUBJECT", side=side, accent_color=str(params.get("accent_color") or accent)).with_start(cursor).with_duration(dur)
    if name == "render_word_karaoke":
        return None
    if name == "render_list_counter_badge":
        badge = render_list_counter_badge(int(params.get("index") or 1), int(params.get("total") or 5), str(params.get("label") or ""), cursor)
        return badge.with_duration(max(dur, 0.45))
    if name == "render_redacted_reveal":
        clip = render_redacted_reveal(text or " ", float(params.get("reveal_t") if params.get("reveal_t") is not None else min(1.2, dur)))
        return clip.with_start(cursor).with_duration(dur)
    return None


def _base(sources: dict[str, Any], layout: str, dur: float, fps: int) -> Any:
    if layout in ("pip_bottom_right", "pip_bottom_left"):
        return _next_broll(sources, dur, fps)
    if "broll_paths" in sources and sources["broll_paths"] and layout == "full_bleed_broll":
        return _next_broll(sources, dur, fps)
    return sources.get("face") or sources.get("a")


def render_timeline(
    row: dict[str, str],
    strategy: dict[str, Any],
    texts: dict[str, str],
    fps: int,
    dest: Path,
) -> Path:
    from moviepy import AudioFileClip, CompositeAudioClip, CompositeVideoClip, concatenate_videoclips

    timeline = json.loads(strategy["timeline_blueprint_json"])
    layout = strategy.get("layout_mode") or "full_bleed_broll"
    total = sum(float(beat["dur"]) for beat in timeline)
    sources, _missing = _resolve(row, strategy.get("required_assets") or "")
    _prepare(sources, total, fps, strategy.get("face_track_rule") or "")
    voice_path = sources.get("voice")
    if voice_path is None:
        voice_path = _say(texts, (sources["root"] / "voice.wav"))
        sources["voice"] = voice_path
    try:
        words = _align(voice_path) if voice_path else []
    except Exception as exc:
        print(f"whisper skipped: {exc}"[:200])
        words = []
    if not words:
        words = _even_words(texts, timeline)
    durations = [float(beat["dur"]) for beat in timeline]
    profile = strategy.get("pacing_profile") or ""
    wants_sync = any(
        beat["handler"] == "beat_cut_sync" or "beat_cut_sync" in ((beat.get("params") or {}).get("also") or [])
        for beat in timeline
    )
    if profile != "loop_cliffhanger_18s" and wants_sync:
        durations[-1] = durations[-1] + 0.12
    pieces = []
    overlays = []
    hits: list[Any] = []
    karaoke = False
    duck = False
    cursor = 0.0
    header_done = False
    header_count = sum(
        1
        for beat in timeline
        if beat["handler"] == "render_persisted_header" or "render_persisted_header" in ((beat.get("params") or {}).get("also") or [])
    )
    for beat, dur in zip(timeline, durations):
        params = dict(beat.get("params") or {})
        also = [str(name) for name in params.pop("also", [])]
        names = [str(beat["handler"]), *also]
        if names[0] not in HANDLER_REGISTRY:
            raise KeyError(names[0])
        text = _text(params, texts)
        picture = beat_cut_sync([_base(sources, layout, dur, fps)], [dur])
        stitched = False
        for name in names:
            if name not in HANDLER_REGISTRY:
                raise KeyError(name)
            if name == "auto_duck_bgm":
                duck = True
                continue
            if name == "render_word_karaoke":
                karaoke = True
                continue
            if name in OVERLAYS:
                if name == "render_persisted_header" and header_count == 1:
                    if header_done:
                        continue
                    header_done = True
                    made = _overlay(name, texts.get("hook_text") or text, params, words, 0.0, sum(durations), strategy.get("caption_style_id") or "", row.get("topic_title") or "")
                else:
                    made = _overlay(name, text, params, words, cursor, dur, strategy.get("caption_style_id") or "", row.get("topic_title") or "")
                if made is not None:
                    overlays.append(made)
                continue
            if name == "dual_speaker_crop" and stitched:
                continue
            try:
                picture = _picture(name, picture, sources, params, dur, layout)
            except Exception as exc:
                print(f"{name} skipped: {exc}"[:200])
            if name == "dialogue_turn_stitch":
                stitched = True
        sfx = str(params.get("sfx") or "")
        if sfx and "render_list_counter_badge" not in names:
            tone_name = sfx if sfx.endswith(".wav") else f"{sfx}.wav"
            hits.append(safe_tone(tone_name).subclipped(0, 0.45).with_start(cursor))
        pieces.append(beat_cut_sync([picture], [dur]))
        cursor += dur
    base = concatenate_videoclips(pieces, method="compose") if len(pieces) > 1 else pieces[0]
    layers: list[Any] = [base]
    if karaoke and words:
        layers.append(render_word_karaoke(words, strategy.get("caption_style_id") or "pop_yellow_stroke").with_start(0))
    layers.extend(overlays)
    if texts.get("cta_text") and not any((beat.get("params") or {}).get("slot") == "cta_text" for beat in timeline):
        cta = render_persisted_header(texts["cta_text"], y_pos=1500, bg_pill="#22C55E", text_color="#04120A")
        layers.append(cta.with_start(max(0.0, float(base.duration or 0) - 2.4)).with_duration(min(2.4, float(base.duration or 2.4))))
    mark = _logo(float(base.duration or total))
    if mark is not None:
        layers.append(mark)
    final = CompositeVideoClip(layers, size=(1080, 1920), bg_color=(5, 7, 5)).with_duration(base.duration)
    tracks: list[Any] = []
    if getattr(final, "audio", None) is not None:
        tracks.append(final.audio)
    if voice_path and Path(voice_path).is_file():
        voice = AudioFileClip(str(voice_path))
        span = min(float(voice.duration or final.duration), float(final.duration or 0.1))
        tracks.append(voice.subclipped(0, max(0.1, span)))
    bgm_path = sources["root"] / "bgm.wav"
    if duck and bgm_path.is_file() and tracks:
        ducked = auto_duck_bgm(tracks[0], AudioFileClip(str(bgm_path)))
        music = ducked.audio if getattr(ducked, "audio", None) is not None else ducked
        tracks.append(music)
    tracks.extend(hits)
    if len(tracks) == 1:
        final = final.with_audio(tracks[0])
    elif tracks:
        final = final.with_audio(CompositeAudioClip(tracks))
    dest.parent.mkdir(parents=True, exist_ok=True)
    codec, ffmpeg_params = _codec()
    kwargs: dict[str, Any] = {
        "codec": codec,
        "audio_codec": "aac",
        "fps": fps,
        "ffmpeg_params": ffmpeg_params,
        "logger": None,
    }
    if codec == "libx264":
        kwargs["preset"] = "veryfast"
    final.write_videofile(str(dest), **kwargs)
    final.close()
    for key in ("a", "b", "face", "bg"):
        clip = sources.get(key)
        close = getattr(clip, "close", None)
        if close and key != "face":
            close()
    return dest


def _dest(row: dict[str, str], suffix: str = "") -> Path:
    raw = (row.get("output_mp4_path") or "").split("|")[0].strip()
    if raw:
        path = Path(raw)
        if suffix:
            path = path.with_name(path.stem + suffix + path.suffix)
        return path
    stem = row.get("queue_id") or "short"
    return ROOT / "data" / "renders" / f"{stem}{suffix}.mp4"


def render_row(row: dict[str, str], strategy: dict[str, Any], fps: int, allow_missing: bool) -> str:
    _sources, missing = _resolve(row, strategy.get("required_assets") or "")
    if missing and not allow_missing:
        raise FileNotFoundError("missing assets: " + ", ".join(missing))
    texts = {key: row.get(key) or "" for key in TEXT_KEYS}
    ab = strategy.get("slug") == "outlier-one-variable-ab-hook" and "||" in texts["hook_text"]
    if not ab:
        path = render_timeline(row, strategy, texts, fps, _dest(row))
        return str(path)
    left, _, right = texts["hook_text"].partition("||")
    paths = []
    for suffix, hook in (("_hookA", left), ("_hookB", right)):
        alt = dict(texts)
        alt["hook_text"] = hook.strip()
        paths.append(str(render_timeline(row, strategy, alt, fps, _dest(row, suffix))))
    return " | ".join(paths)


def _ready(conn: sqlite3.Connection, niche: str, fixture: str) -> list[dict[str, str]]:
    if fixture:
        payload = json.loads(Path(fixture).read_text(encoding="utf-8"))
        rows = payload if isinstance(payload, list) else payload.get("rows") or []
        return [row for row in rows if str(row.get("status") or "READY").upper() == "READY"]
    try:
        sheet_rows = _rows_from_sheet(niche)
    except Exception as exc:
        print(f"sheet unread: {exc}"[:200])
        sheet_rows = []
    if sheet_rows:
        return sheet_rows
    return strategies.ready_queue(conn, niche)


def once(niche: str, fps: int, allow_missing: bool, fixture: str) -> int:
    conn = _db()
    done = 0
    try:
        for row in _ready(conn, niche, fixture):
            slug = row.get("strategy_slug") or ""
            queue_id = row.get("queue_id") or slug
            try:
                strategy = lookup_strategy(conn, niche, slug)
                path = render_row(row, strategy, fps, allow_missing)
            except FileNotFoundError as exc:
                print(f"{queue_id} BLOCKED {exc}")
                _mark(niche, row, "BLOCKED", "")
                continue
            except Exception as exc:
                print(f"{queue_id} FAILED {exc}"[:240])
                _mark(niche, row, "FAILED", "")
                continue
            print(f"{queue_id} RENDERED {path}")
            _mark(niche, row, "RENDERED", path)
            done += 1
    finally:
        conn.close()
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description="Render READY blueprint rows locally")
    parser.add_argument("--project", default="Gudasol")
    parser.add_argument("--fps", type=int, default=30, choices=(24, 30, 60))
    parser.add_argument("--watch", type=float, default=0, help="Poll every N seconds. 0 runs once.")
    parser.add_argument("--allow-missing", action="store_true", help="Render a void plate when a video slot is empty")
    parser.add_argument("--fixture", default="", help="JSON file of queue rows instead of the sheet")
    args = parser.parse_args()
    _load_env()
    while True:
        count = once(args.project, args.fps, args.allow_missing, args.fixture)
        print(f"rendered {count}")
        if args.watch <= 0:
            return
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
