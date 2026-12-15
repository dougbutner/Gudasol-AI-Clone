"""HyperFrames strategies for shorts.

The current short is rendered first. A strategy is a bottom card burned on
afterwards, and only when this niche's quota says so and the pool has one.
Downloaded reference videos are measured, then deleted.
"""

from __future__ import annotations

import base64
import html
import json
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    import certifi
except ImportError:
    certifi = None

_SSL = ssl.create_default_context(cafile=certifi.where()) if certifi else ssl.create_default_context()
ROOT = Path(__file__).resolve().parents[1]
INBOX = ROOT / "data" / "hyperframes" / "inbox"
CACHE = ROOT / "data" / "hyperframes" / "inventory.json"
TEMPLATES = ROOT / "hyperframes" / "strategies"
WINDOW = 10
MIN_SAMPLES = 4
THRESHOLD = 2.0
MIN_BASE = 5
MIN_AGE_HOURS = 48
POOLS = ("draft", "testing", "rotation", "retired")
STRATEGY_HEADERS = [
    "slug",
    "name",
    "pool",
    "source_url",
    "source_channel",
    "source_kind",
    "samples",
    "median_views",
    "median_likes",
    "likes_per_view",
    "avg_view_sec",
    "lesson",
    "strategy_doc_url",
    "layout_mode",
    "face_track_rule",
    "caption_style_id",
    "pacing_profile",
    "timeline_blueprint_json",
    "required_assets",
]
QUEUE_HEADERS = [
    "queue_id",
    "status",
    "strategy_slug",
    "topic_title",
    "hook_text",
    "beat_1_text",
    "beat_2_text",
    "beat_3_text",
    "beat_4_text",
    "beat_5_text",
    "cta_text",
    "speaker_a_ref",
    "speaker_b_ref",
    "voice_audio_path",
    "output_mp4_path",
    "youtube_url",
]
BLUEPRINT_FIELDS = (
    "strategy_doc_url",
    "layout_mode",
    "face_track_rule",
    "caption_style_id",
    "pacing_profile",
    "timeline_blueprint_json",
    "required_assets",
)

Fetch = Callable[[str, int], list[dict[str, Any]]]


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(when: datetime | None = None) -> str:
    return (when or _now()).isoformat()


def _parse(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and str(value).isdigit()):
        num = float(value)
        if num > 10_000_000_000:
            num /= 1000
        if num > 10_000_000:
            try:
                return datetime.fromtimestamp(num, timezone.utc)
            except (OverflowError, OSError, ValueError):
                return None
        text = str(int(num))
        if len(text) == 8:
            try:
                return datetime.strptime(text, "%Y%m%d").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
    text = str(value).strip().replace("Z", "+00:00")
    if re.fullmatch(r"\d{8}", text):
        try:
            return datetime.strptime(text, "%Y%m%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", text):
        text += "+00:00"
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    if found.tzinfo is None:
        found = found.replace(tzinfo=timezone.utc)
    return found.astimezone(timezone.utc)


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone():
        return set()
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (slug or "strategy")[:48]


def niche_dir(name: str) -> str:
    return _slug(name)


def template_dir(niche: str, slug: str) -> Path:
    return TEMPLATES / niche_dir(niche) / slug


def ensure(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS strategies (
            niche TEXT NOT NULL,
            slug TEXT NOT NULL,
            name TEXT NOT NULL,
            pool TEXT NOT NULL,
            source_url TEXT,
            source_channel TEXT,
            source_kind TEXT,
            techniques TEXT,
            moviepy_hint TEXT,
            lesson TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (niche, slug)
        );
        CREATE TABLE IF NOT EXISTS study (
            id INTEGER PRIMARY KEY,
            niche TEXT NOT NULL,
            youtube_id TEXT NOT NULL,
            url TEXT NOT NULL,
            title TEXT,
            channel TEXT,
            channel_id TEXT,
            term TEXT,
            views INTEGER,
            likes INTEGER,
            median_views INTEGER,
            multiplier REAL,
            status TEXT NOT NULL,
            strategy_slug TEXT,
            found_at TEXT NOT NULL,
            UNIQUE(niche, youtube_id)
        );
        CREATE TABLE IF NOT EXISTS strategy_settings (
            niche TEXT PRIMARY KEY,
            test_percent INTEGER NOT NULL,
            rotation_percent INTEGER NOT NULL,
            last_find_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS render_queue (
            queue_id TEXT PRIMARY KEY,
            niche TEXT NOT NULL,
            status TEXT NOT NULL,
            strategy_slug TEXT,
            topic_title TEXT,
            hook_text TEXT,
            beat_1_text TEXT,
            beat_2_text TEXT,
            beat_3_text TEXT,
            beat_4_text TEXT,
            beat_5_text TEXT,
            cta_text TEXT,
            speaker_a_ref TEXT,
            speaker_b_ref TEXT,
            voice_audio_path TEXT,
            output_mp4_path TEXT,
            youtube_url TEXT,
            updated_at TEXT NOT NULL
        );
        """
    )
    for name in BLUEPRINT_FIELDS:
        if name not in _cols(conn, "strategies"):
            conn.execute(f"ALTER TABLE strategies ADD COLUMN {name} TEXT")
    if "strategy" not in _cols(conn, "shorts"):
        conn.execute("ALTER TABLE shorts ADD COLUMN strategy TEXT")
    if "strategy" not in _cols(conn, "decisions"):
        conn.execute("ALTER TABLE decisions ADD COLUMN strategy TEXT")
    if "avg_view_sec" not in _cols(conn, "reads"):
        conn.execute("ALTER TABLE reads ADD COLUMN avg_view_sec REAL")
    if "avg_view_pct" not in _cols(conn, "reads"):
        conn.execute("ALTER TABLE reads ADD COLUMN avg_view_pct REAL")
    conn.commit()


def percents(conn: sqlite3.Connection, niche: str) -> tuple[int, int]:
    ensure(conn)
    row = conn.execute(
        "SELECT test_percent, rotation_percent FROM strategy_settings WHERE niche = ?",
        (niche,),
    ).fetchone()
    if row:
        return int(row["test_percent"]), int(row["rotation_percent"])
    conn.execute(
        """
        INSERT INTO strategy_settings (niche, test_percent, rotation_percent, last_find_at, updated_at)
        VALUES (?, 20, 0, NULL, ?)
        """,
        (niche, _iso()),
    )
    conn.commit()
    return 20, 0


def set_percents(conn: sqlite3.Connection, niche: str, test: Any, rot: Any) -> dict[str, int]:
    percents(conn, niche)
    test_n = max(0, min(100, int(float(test))))
    rot_n = max(0, min(100, int(float(rot))))
    if test_n + rot_n > 100:
        rot_n = 100 - test_n
    conn.execute(
        """
        UPDATE strategy_settings
        SET test_percent = ?, rotation_percent = ?, updated_at = ?
        WHERE niche = ?
        """,
        (test_n, rot_n, _iso(), niche),
    )
    conn.commit()
    return {"test_percent": test_n, "rotation_percent": rot_n}


def _slots(percent: int) -> int:
    return max(0, min(WINDOW, int(percent * WINDOW / 100 + 0.5)))


def slot(index: int, test_percent: int, rotation_percent: int) -> str:
    test_n = _slots(test_percent)
    rot_n = _slots(rotation_percent)
    if test_n + rot_n > WINDOW:
        rot_n = WINDOW - test_n
    pos = index % WINDOW
    if pos < test_n:
        return "testing"
    if pos < test_n + rot_n:
        return "rotation"
    return ""


def next_slots(index: int, test_percent: int, rotation_percent: int) -> list[str]:
    return [slot(index + i, test_percent, rotation_percent) or "current" for i in range(WINDOW)]


def due(conn: sqlite3.Connection, niche: str, days: int = 7) -> bool:
    percents(conn, niche)
    row = conn.execute(
        "SELECT last_find_at FROM strategy_settings WHERE niche = ?",
        (niche,),
    ).fetchone()
    found = _parse(row["last_find_at"] if row else None)
    if not found:
        return True
    return _now() - found >= timedelta(days=days)


def _stamp(conn: sqlite3.Connection, niche: str) -> None:
    percents(conn, niche)
    conn.execute(
        "UPDATE strategy_settings SET last_find_at = ?, updated_at = ? WHERE niche = ?",
        (_iso(), _iso(), niche),
    )
    conn.commit()


def _median(vals: list[float]) -> float | None:
    if not vals:
        return None
    ordered = sorted(vals)
    return ordered[len(ordered) // 2]


def _is_short(video: dict[str, Any]) -> bool:
    dur = video.get("duration")
    try:
        if dur is not None and dur != "" and float(dur) > 180:
            return False
        if dur is not None and dur != "" and 0 < float(dur) <= 180:
            return True
    except (TypeError, ValueError):
        pass
    if video.get("is_short") is True:
        return True
    return "/shorts/" in str(video.get("url") or "")


def _age_hours(uploaded: Any, now: datetime) -> float | None:
    found = _parse(uploaded)
    if not found:
        return None
    return (now - found).total_seconds() / 3600


def score_outliers(
    videos: list[dict[str, Any]],
    now: datetime | None = None,
    threshold: float = THRESHOLD,
    min_base: int = MIN_BASE,
    min_age_hours: float = MIN_AGE_HOURS,
) -> list[dict[str, Any]]:
    """Shorts at least `threshold` times the median of the other Shorts."""
    clock = now or _now()
    shorts: list[dict[str, Any]] = []
    for video in videos:
        if not _is_short(video):
            continue
        try:
            views = int(video.get("views"))
        except (TypeError, ValueError):
            continue
        if views < 0:
            continue
        age = _age_hours(video.get("uploaded"), clock)
        if age is None or age < min_age_hours:
            continue
        shorts.append({**video, "views": views})
    if len(shorts) < min_base + 1:
        return []
    hits: list[dict[str, Any]] = []
    for video in shorts:
        others = [int(item["views"]) for item in shorts if item.get("id") != video.get("id")]
        if len(others) < min_base:
            continue
        median = _median([float(v) for v in others])
        if median is None or median <= 0:
            continue
        mult = video["views"] / median
        if mult + 1e-9 < threshold:
            continue
        likes = video.get("likes")
        try:
            likes_n = int(likes) if likes is not None and likes != "" else None
        except (TypeError, ValueError):
            likes_n = None
        hits.append(
            {
                **video,
                "likes": likes_n,
                "median_views": int(median),
                "multiplier": round(mult, 2),
            }
        )
    hits.sort(key=lambda item: (-float(item["multiplier"]), -int(item["views"])))
    return hits


def _upsert_study(
    conn: sqlite3.Connection,
    niche: str,
    hit: dict[str, Any],
    channel: str,
    channel_id: str,
    term: str,
) -> int:
    youtube_id = str(hit.get("id") or "")
    if not re.fullmatch(r"[\w-]{11}", youtube_id):
        return 0
    url = str(hit.get("url") or f"https://www.youtube.com/watch?v={youtube_id}")
    row = conn.execute(
        "SELECT id, status FROM study WHERE niche = ? AND youtube_id = ?",
        (niche, youtube_id),
    ).fetchone()
    if row:
        conn.execute(
            """
            UPDATE study
            SET views = ?, likes = ?, median_views = ?, multiplier = ?, title = ?, channel = ?, channel_id = ?, term = ?
            WHERE id = ?
            """,
            (
                hit.get("views"),
                hit.get("likes"),
                hit.get("median_views"),
                hit.get("multiplier"),
                hit.get("title"),
                channel,
                channel_id,
                term,
                row["id"],
            ),
        )
        return 0
    conn.execute(
        """
        INSERT INTO study (
            niche, youtube_id, url, title, channel, channel_id, term,
            views, likes, median_views, multiplier, status, strategy_slug, found_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'found', NULL, ?)
        """,
        (
            niche,
            youtube_id,
            url,
            hit.get("title"),
            channel,
            channel_id,
            term,
            hit.get("views"),
            hit.get("likes"),
            hit.get("median_views"),
            hit.get("multiplier"),
            _iso(),
        ),
    )
    return 1


def ytdlp_bin() -> str | None:
    for candidate in (
        shutil.which("yt-dlp"),
        str(Path(sys.executable).with_name("yt-dlp")),
        "/Library/Frameworks/Python.framework/Versions/3.10/bin/yt-dlp",
        "/usr/local/bin/yt-dlp",
        "/opt/homebrew/bin/yt-dlp",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def ytdlp_json(url: str, limit: int = 15, timeout: int = 45) -> list[dict[str, Any]]:
    binary = ytdlp_bin()
    if not binary:
        return []
    try:
        proc = subprocess.run(
            [
                binary,
                "--flat-playlist",
                "--dump-json",
                "--no-download",
                "--no-warnings",
                "--playlist-end",
                str(limit),
                url,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(normalize_video(item))
    return rows


def normalize_video(item: dict[str, Any]) -> dict[str, Any]:
    vid = str(item.get("id") or "")
    match = re.search(r"([\w-]{11})$", vid)
    if not match:
        match = re.search(r"(?:v=|/shorts/|youtu\.be/)([\w-]{11})", str(item.get("url") or item.get("webpage_url") or ""))
    youtube_id = match.group(1) if match else (vid if re.fullmatch(r"[\w-]{11}", vid) else "")
    url = str(item.get("webpage_url") or item.get("url") or "")
    if youtube_id and not url.startswith("http"):
        url = f"https://www.youtube.com/watch?v={youtube_id}"
    duration = item.get("duration")
    try:
        duration_n = float(duration) if duration not in (None, "", "NA", "None") else None
    except (TypeError, ValueError):
        duration_n = None
    return {
        "id": youtube_id,
        "title": item.get("title") or item.get("post_title") or "",
        "views": item.get("views", item.get("view_count")),
        "likes": item.get("likes", item.get("like_count")),
        "uploaded": item.get("uploaded") or item.get("upload_date") or item.get("timestamp") or item.get("posted_at"),
        "duration": duration_n,
        "url": url,
        "channel": item.get("channel") or item.get("uploader") or item.get("channel_title") or "",
        "channel_id": str(item.get("channel_id") or ""),
        "is_short": item.get("is_short"),
    }


def discover(
    conn: sqlite3.Connection,
    niche: str,
    terms: list[str],
    own: list[dict[str, Any]],
    fetch: Fetch | None = None,
    force: bool = False,
    own_channel_id: str = "",
) -> str:
    ensure(conn)
    if not force and not due(conn, niche):
        return "study check is current"
    _stamp(conn, niche)
    pull = fetch or ytdlp_json
    added = 0
    if own:
        for hit in score_outliers([normalize_video(video) for video in own]):
            added += _upsert_study(conn, niche, hit, "This channel", own_channel_id, "own")
    seen: set[str] = set()
    if own_channel_id:
        seen.add(own_channel_id)
    channels: list[tuple[str, str, str]] = []
    for term in terms[:4]:
        for video in pull(f"ytsearch6:{term}", 6):
            cid = str(video.get("channel_id") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            channels.append((cid, str(video.get("channel") or cid), term))
            if len(channels) >= 3:
                break
        if len(channels) >= 3:
            break
    scanned = 0
    for cid, name, term in channels:
        scanned += 1
        videos = pull(f"https://www.youtube.com/channel/{cid}/shorts", 15)
        for hit in score_outliers(videos):
            added += _upsert_study(conn, niche, hit, name, cid, term)
    conn.commit()
    if not terms:
        return (
            f"study added {added} from this channel. "
            "No search terms, so other channels were not scanned"
        )
    if fetch is None and not ytdlp_bin():
        return (
            f"study added {added} from this channel. "
            "yt-dlp is not on this Mac, so other channels were not scanned"
        )
    return f"study added {added} from this channel and {scanned} other channels"


def mark(conn: sqlite3.Connection, niche: str, study_id: int, status: str) -> str | None:
    ensure(conn)
    if status not in ("found", "learn", "skipped"):
        return "status must be found, learn, or skipped"
    row = conn.execute(
        "SELECT id, status FROM study WHERE id = ? AND niche = ?",
        (study_id, niche),
    ).fetchone()
    if not row:
        return "unknown study row"
    if row["status"] == "learned" and status != "learn":
        return "that video is already learned"
    conn.execute("UPDATE study SET status = ? WHERE id = ?", (status, study_id))
    conn.commit()
    return None


def _unique_slug(conn: sqlite3.Connection, niche: str, text: str) -> str:
    base = _slug(text)
    slug = base
    n = 2
    while conn.execute(
        "SELECT 1 FROM strategies WHERE niche = ? AND slug = ?",
        (niche, slug),
    ).fetchone():
        slug = f"{base[:44]}-{n}"
        n += 1
    return slug


def _hint(pattern: dict[str, Any]) -> str:
    cuts = float(pattern.get("cuts_per_10s") or 0)
    if cuts >= 5:
        return "fast cuts stay on the current edit"
    if cuts <= 0.4:
        return "one hold; the current edit already holds the picture"
    return "none"


def _sentence(pattern: dict[str, Any]) -> str:
    if pattern.get("techniques"):
        return str(pattern["techniques"])
    cuts = int(pattern.get("cuts") or 0)
    dur = float(pattern.get("duration") or 0)
    rate = float(pattern.get("cuts_per_10s") or 0)
    width = int(pattern.get("width") or 0)
    height = int(pattern.get("height") or 0)
    sentence = f"{cuts} cuts in {dur:.0f}s ({rate:.1f} per 10s), {width}x{height}."
    if rate >= 5:
        sentence += " Fast hard cuts."
    elif cuts == 0:
        sentence += " One hold, no hard cut in the sample."
    return sentence


def measure(path: Path) -> dict[str, Any]:
    probe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not probe or not ffmpeg or not path.is_file():
        return {"ok": False, "error": "ffprobe, ffmpeg, or the file is missing"}
    try:
        proc = subprocess.run(
            [
                probe, "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", str(path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        meta = json.loads(proc.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return {"ok": False, "error": "ffprobe failed"}
    duration = 0.0
    width = 0
    height = 0
    fps = 0.0
    try:
        duration = float((meta.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    for stream in meta.get("streams") or []:
        if stream.get("codec_type") != "video":
            continue
        width = int(stream.get("width") or 0)
        height = int(stream.get("height") or 0)
        rate = str(stream.get("avg_frame_rate") or "0/1")
        num, _, den = rate.partition("/")
        try:
            fps = float(num) / float(den or 1)
        except (TypeError, ValueError, ZeroDivisionError):
            fps = 0.0
        break
    cuts: list[float] = []
    try:
        scene = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-t", "45", "-i", str(path),
                "-vf", "select='gt(scene,0.35)',showinfo",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=40,
        )
        for match in re.finditer(r"pts_time:([0-9.]+)", scene.stderr or ""):
            cuts.append(float(match.group(1)))
    except (OSError, subprocess.TimeoutExpired):
        cuts = []
    span = duration if duration > 0 else 45.0
    rate = len(cuts) / span * 10
    pattern = {
        "ok": True,
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "cuts": len(cuts),
        "cuts_per_10s": round(rate, 2),
    }
    pattern["moviepy_hint"] = _hint(pattern)
    pattern["techniques"] = _sentence(pattern)
    return pattern


def _card(name: str, techniques: str) -> str:
    title = html.escape(name or "Strategy")
    line = html.escape((techniques or "")[:110])
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <style>
    html, body {{ margin: 0; background: #050705; color: #f4f7f4; }}
    #root {{ position: absolute; inset: 0; font-family: Jost, sans-serif; }}
    #card {{
      position: absolute; left: 36px; right: 36px; top: 18px; bottom: 18px;
      border: 1px solid #22c55e; padding: 18px 22px; box-sizing: border-box;
    }}
    h1 {{ margin: 0; font-size: 42px; letter-spacing: 0.08em; text-transform: uppercase; }}
    p {{ margin: 8px 0 0; font-size: 22px; line-height: 1.3; }}
  </style>
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
</head>
<body>
  <div id="root" data-composition-id="main" data-start="0" data-duration="2.4" data-width="1080" data-height="150">
    <div id="card">
      <h1 id="title">{title}</h1>
      <p id="line">{line}</p>
    </div>
  </div>
  <script>
    window.__timelines = window.__timelines || {{}};
    const tl = gsap.timeline({{ paused: true }});
    tl.fromTo("#card", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.2, ease: "power2.out" }}, 0);
    window.__timelines.main = tl;
  </script>
</body>
</html>
"""


def _skill(niche: str, slug: str, pattern: dict[str, Any], source_url: str) -> str:
    return (
        f"---\nname: hf-{slug}\n"
        f"description: Bottom-card HyperFrames strategy {slug} for {niche}. "
        f"Use when rendering this strategy onto an already cut short.\n---\n\n"
        f"# {slug}\n\n"
        f"This card is burned onto the finished short. It does not replace the layout, "
        f"the moviepy effect, the hook, the captions, or the logo.\n\n"
        f"Source: {source_url or 'catalog'}\n\n"
        f"Techniques: {pattern.get('techniques') or ''}\n\n"
        f"Moviepy hint: {pattern.get('moviepy_hint') or 'none'}\n\n"
        f"The hint is a note. The effect arm still chooses the preset.\n"
    )


def write_template(
    conn: sqlite3.Connection,
    niche: str,
    name: str,
    pattern: dict[str, Any],
    source_url: str = "",
    source_channel: str = "",
    source_kind: str = "pasted",
) -> str:
    ensure(conn)
    slug = _unique_slug(conn, niche, name)
    folder = template_dir(niche, slug)
    folder.mkdir(parents=True, exist_ok=True)
    techniques = _sentence(pattern)
    hint = str(pattern.get("moviepy_hint") or _hint(pattern))
    (folder / "pattern.json").write_text(json.dumps(pattern, indent=2) + "\n", encoding="utf-8")
    (folder / "index.html").write_text(_card(name, techniques), encoding="utf-8")
    (folder / "SKILL.md").write_text(_skill(niche, slug, {**pattern, "techniques": techniques, "moviepy_hint": hint}, source_url), encoding="utf-8")
    now = _iso()
    conn.execute(
        """
        INSERT INTO strategies (
            niche, slug, name, pool, source_url, source_channel, source_kind,
            techniques, moviepy_hint, lesson, created_at, updated_at
        ) VALUES (?, ?, ?, 'draft', ?, ?, ?, ?, ?, '', ?, ?)
        """,
        (niche, slug, name, source_url, source_channel, source_kind, techniques, hint, now, now),
    )
    conn.commit()
    return slug


def set_pool(conn: sqlite3.Connection, niche: str, slug: str, pool: str, lesson: str | None = None) -> str | None:
    ensure(conn)
    if pool not in POOLS:
        return "pool must be draft, testing, rotation, or retired"
    row = conn.execute(
        "SELECT slug FROM strategies WHERE niche = ? AND slug = ?",
        (niche, slug),
    ).fetchone()
    if not row:
        return "unknown strategy"
    if lesson is None:
        conn.execute(
            "UPDATE strategies SET pool = ?, updated_at = ? WHERE slug = ?",
            (pool, _iso(), slug),
        )
    else:
        conn.execute(
            "UPDATE strategies SET pool = ?, lesson = ?, updated_at = ? WHERE slug = ?",
            (pool, lesson.strip(), _iso(), slug),
        )
    conn.commit()
    return None


def _short_index(conn: sqlite3.Connection, niche: str) -> int:
    if not _cols(conn, "shorts") or not _cols(conn, "sources"):
        return 0
    row = conn.execute(
        """
        SELECT COUNT(*) FROM shorts s
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ? AND s.status != 'removed'
        """,
        (niche,),
    ).fetchone()
    return int(row[0] if row else 0)


def _post_counts(conn: sqlite3.Connection, niche: str, pool: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in conn.execute(
        "SELECT slug FROM strategies WHERE niche = ? AND pool = ? ORDER BY slug",
        (niche, pool),
    ):
        counts[row["slug"]] = 0
    if not counts or not _cols(conn, "posts") or not _cols(conn, "shorts"):
        return counts
    for row in conn.execute(
        """
        SELECT COALESCE(s.strategy, '') AS strategy, COUNT(*) AS n
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ? AND p.platform = 'youtube'
        GROUP BY COALESCE(s.strategy, '')
        """,
        (niche,),
    ):
        if row["strategy"] in counts:
            counts[row["strategy"]] = int(row["n"])
    return counts


def _ratio_samples(conn: sqlite3.Connection, niche: str) -> dict[str, list[float]]:
    ready: dict[str, list[float]] = {}
    if not _cols(conn, "reads") or not _cols(conn, "posts") or not _cols(conn, "shorts"):
        return ready
    for row in conn.execute(
        """
        SELECT COALESCE(s.strategy, '') AS strategy, r.views, r.likes, p.posted_at, r.read_at
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        JOIN reads r ON r.id = (
            SELECT id FROM reads
            WHERE post_id = p.id AND read_at >= p.posted_at
            ORDER BY read_at DESC LIMIT 1
        )
        WHERE src.niche = ? AND p.platform = 'youtube'
          AND r.views IS NOT NULL AND r.likes IS NOT NULL
        """,
        (niche,),
    ):
        posted = _parse(row["posted_at"])
        read_at = _parse(row["read_at"])
        if not posted or not read_at or read_at - posted < timedelta(hours=24):
            continue
        views = int(row["views"] or 0)
        if views <= 0:
            continue
        ready.setdefault(row["strategy"], []).append(int(row["likes"] or 0) / views)
    return ready


def _choose_pool(conn: sqlite3.Connection, niche: str, pool: str) -> tuple[str, str]:
    counts = _post_counts(conn, niche, pool)
    if not counts:
        return "", f"{pool} slot open, pool empty"
    names = list(counts)
    ready = _ratio_samples(conn, niche)
    if any(len(ready.get(name, [])) < MIN_SAMPLES for name in names):
        slug = min(names, key=lambda name: (counts[name], names.index(name)))
        return slug, f"{pool} rotates to {slug} until each has {MIN_SAMPLES} posts with a 24h read"
    medians = {
        name: _median(ready[name])
        for name in names
        if ready.get(name)
    }
    if not medians:
        return names[0], f"{pool} uses {names[0]}"
    slug = max(medians, key=lambda name: (medians[name] or 0, -names.index(name)))
    return slug, f"{pool} picks {slug} with median likes/views {medians[slug]:.4f}"


def assign(conn: sqlite3.Connection, niche: str) -> tuple[str, str]:
    """Slug for the next short. Empty slug keeps the current file unchanged."""
    ensure(conn)
    test_percent, rot_percent = percents(conn, niche)
    kind = slot(_short_index(conn, niche), test_percent, rot_percent)
    if not kind:
        return "", "current render"
    slug, reason = _choose_pool(conn, niche, kind)
    if not slug:
        return "", reason
    return slug, reason


def _encoder() -> list[str]:
    try:
        out = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-encoders"],
            text=True,
            stderr=subprocess.STDOUT,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
    if "libx264" in out:
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
    if "h264_videotoolbox" in out:
        return ["-c:v", "h264_videotoolbox", "-b:v", "2500k"]
    return ["-c:v", "mpeg4", "-q:v", "4"]


def burn(
    dest: Path,
    folder: Path,
    runner: Callable[[Path, Path], tuple[bool, str]] | None = None,
) -> tuple[bool, str]:
    index = folder / "index.html"
    if not index.is_file():
        return False, "no template"
    if not shutil.which("ffmpeg"):
        return False, "ffmpeg is missing"
    overlay = folder / ".overlay.mp4"
    try:
        if runner:
            ok, note = runner(index, overlay)
        else:
            ok, note = _hyperframes_render(index, overlay)
        if not ok or not overlay.is_file() or overlay.stat().st_size < 500:
            return False, note or "overlay missing"
        tmp = dest.with_suffix(".strategy.mp4")
        encoders = [_encoder()]
        if "h264_videotoolbox" in encoders[0]:
            encoders.append(["-c:v", "mpeg4", "-q:v", "4"])
        note = "ffmpeg overlay failed"
        for enc in encoders:
            if tmp.is_file():
                tmp.unlink()
            proc = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(dest), "-i", str(overlay),
                    "-filter_complex",
                    "[1:v]scale=1080:150,setsar=1[card];"
                    "[0:v][card]overlay=0:main_h-overlay_h:enable='between(t,0,2.4)'[v]",
                    "-map", "[v]", "-map", "0:a?",
                    *enc,
                    "-pix_fmt", "yuv420p", "-c:a", "copy",
                    str(tmp),
                ],
                capture_output=True,
                text=True,
                timeout=180,
            )
            if proc.returncode == 0 and tmp.is_file():
                tmp.replace(dest)
                return True, "bottom card for 2.4s"
            note = "ffmpeg overlay failed " + (proc.stderr or "")[-240:].replace("\n", " ")
        if tmp.is_file():
            tmp.unlink()
        return False, note
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)[:200]
    finally:
        if overlay.is_file():
            overlay.unlink()


_RENDER_BLOCK = {"note": ""}


def _hyperframes_render(index: Path, overlay: Path) -> tuple[bool, str]:
    if _RENDER_BLOCK["note"]:
        return False, _RENDER_BLOCK["note"]
    if not shutil.which("node") or not shutil.which("npx"):
        _RENDER_BLOCK["note"] = "Node is not on this Mac, so the card was not burned"
        return False, _RENDER_BLOCK["note"]
    try:
        proc = subprocess.run(
            ["npx", "--yes", "hyperframes", "render", index.name, "--out", overlay.name, "--quality", "draft"],
            cwd=str(index.parent),
            capture_output=True,
            text=True,
            timeout=180,
            env={**os.environ, "HYPERFRAMES_NO_UPDATE_CHECK": "1"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)[:200]
    if proc.returncode != 0 or not overlay.is_file():
        tail = (proc.stderr or proc.stdout or "")[-240:].replace("\n", " ")
        if "not found" in tail.lower() or "ENOENT" in tail:
            _RENDER_BLOCK["note"] = "HyperFrames CLI is not available, so the card was not burned"
            return False, _RENDER_BLOCK["note"]
        return False, tail or "hyperframes render failed"
    return True, "rendered"


def watch_pair(body: Any) -> tuple[float | None, float | None]:
    if not isinstance(body, dict):
        return None, None
    rows = body.get("rows") or []
    if not rows or not isinstance(rows[0], list) or not rows[0]:
        return None, None
    try:
        sec = float(rows[0][0]) if rows[0][0] is not None else None
    except (TypeError, ValueError):
        sec = None
    pct = None
    if len(rows[0]) > 1 and rows[0][1] is not None:
        try:
            pct = float(rows[0][1])
        except (TypeError, ValueError):
            pct = None
    return sec, pct


def _latest_reads(conn: sqlite3.Connection, niche: str) -> list[sqlite3.Row]:
    if not _cols(conn, "reads") or not _cols(conn, "posts") or not _cols(conn, "shorts"):
        return []
    watch = "r.avg_view_sec" if "avg_view_sec" in _cols(conn, "reads") else "NULL AS avg_view_sec"
    return list(
        conn.execute(
            f"""
            SELECT COALESCE(s.strategy, '') AS strategy, r.views, r.likes, {watch},
                   p.posted_at, r.read_at
            FROM posts p
            JOIN shorts s ON s.id = p.short_id
            JOIN sources src ON src.id = s.source_id
            JOIN reads r ON r.id = (
                SELECT id FROM reads WHERE post_id = p.id ORDER BY read_at DESC LIMIT 1
            )
            WHERE src.niche = ? AND p.platform = 'youtube'
            """,
            (niche,),
        )
    )


def results(conn: sqlite3.Connection, niche: str) -> list[dict[str, Any]]:
    ensure(conn)
    grouped: dict[str, list[sqlite3.Row]] = {}
    for row in _latest_reads(conn, niche):
        posted = _parse(row["posted_at"])
        read_at = _parse(row["read_at"])
        if not posted or not read_at or read_at - posted < timedelta(hours=24):
            continue
        if row["views"] is None:
            continue
        grouped.setdefault(row["strategy"] or "", []).append(row)
    names = [""] + [
        row["slug"]
        for row in conn.execute(
            "SELECT slug FROM strategies WHERE niche = ? ORDER BY slug",
            (niche,),
        )
    ]
    out: list[dict[str, Any]] = []
    for name in names:
        rows = grouped.get(name, [])
        views = [float(row["views"]) for row in rows if row["views"] is not None]
        likes = [float(row["likes"]) for row in rows if row["likes"] is not None]
        ratios = [
            float(row["likes"]) / float(row["views"])
            for row in rows
            if row["views"] and row["likes"] is not None and float(row["views"]) > 0
        ]
        watches = [float(row["avg_view_sec"]) for row in rows if row["avg_view_sec"] is not None]
        label = "current" if name == "" else name
        out.append(
            {
                "slug": name,
                "label": label,
                "samples": len(rows),
                "median_views": _median(views),
                "median_likes": _median(likes),
                "likes_per_view": _median(ratios),
                "avg_view_sec": _median(watches),
            }
        )
    return out


def suggestions(rows: list[dict[str, Any]]) -> list[str]:
    current = next((row for row in rows if row["slug"] == ""), None)
    if not current or int(current["samples"]) < MIN_SAMPLES:
        return []
    notes: list[str] = []
    base_views = current["median_views"] or 0
    base_ratio = current["likes_per_view"] or 0
    for row in rows:
        if not row["slug"] or int(row["samples"]) < MIN_SAMPLES:
            continue
        views = row["median_views"] or 0
        ratio = row["likes_per_view"] or 0
        if views > base_views and ratio >= base_ratio:
            notes.append(
                f"Elevate {row['slug']}: median views {views:.0f} above the current render {base_views:.0f}."
            )
    return notes


def _strategy_rows(conn: sqlite3.Connection, niche: str) -> list[dict[str, Any]]:
    scored = {row["slug"]: row for row in results(conn, niche)}
    found: list[dict[str, Any]] = []
    for row in conn.execute(
        """
        SELECT slug, name, pool, source_url, source_channel, source_kind,
               techniques, moviepy_hint, lesson, updated_at,
               strategy_doc_url, layout_mode, face_track_rule, caption_style_id,
               pacing_profile, timeline_blueprint_json, required_assets
        FROM strategies WHERE niche = ? ORDER BY pool, slug
        """,
        (niche,),
    ):
        score = scored.get(row["slug"], {})
        found.append(
            {
                "slug": row["slug"],
                "name": row["name"],
                "pool": row["pool"],
                "source_url": row["source_url"] or "",
                "source_channel": row["source_channel"] or "",
                "source_kind": row["source_kind"] or "",
                "techniques": row["techniques"] or "",
                "moviepy_hint": row["moviepy_hint"] or "",
                "lesson": row["lesson"] or "",
                "strategy_doc_url": row["strategy_doc_url"] or "",
                "layout_mode": row["layout_mode"] or "",
                "face_track_rule": row["face_track_rule"] or "",
                "caption_style_id": row["caption_style_id"] or "",
                "pacing_profile": row["pacing_profile"] or "",
                "timeline_blueprint_json": row["timeline_blueprint_json"] or "",
                "required_assets": row["required_assets"] or "",
                "updated_at": row["updated_at"],
                "samples": score.get("samples", 0),
                "median_views": score.get("median_views"),
                "median_likes": score.get("median_likes"),
                "likes_per_view": score.get("likes_per_view"),
                "avg_view_sec": score.get("avg_view_sec"),
            }
        )
    return found


def _study_rows(conn: sqlite3.Connection, niche: str) -> list[dict[str, Any]]:
    return [
        {
            "id": int(row["id"]),
            "youtube_id": row["youtube_id"],
            "url": row["url"],
            "title": row["title"] or "",
            "channel": row["channel"] or "",
            "term": row["term"] or "",
            "views": row["views"],
            "likes": row["likes"],
            "median_views": row["median_views"],
            "multiplier": row["multiplier"],
            "status": row["status"],
            "strategy_slug": row["strategy_slug"] or "",
        }
        for row in conn.execute(
            """
            SELECT id, youtube_id, url, title, channel, term, views, likes,
                   median_views, multiplier, status, strategy_slug
            FROM study WHERE niche = ?
            ORDER BY CASE status WHEN 'learn' THEN 0 WHEN 'found' THEN 1 WHEN 'learned' THEN 2 ELSE 3 END,
                     multiplier DESC, id DESC
            """,
            (niche,),
        )
    ]


def _fmt(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, float):
        return f"{value:.4f}" if value < 10 else f"{value:.2f}"
    return str(value)


def grids(conn: sqlite3.Connection, niche: str) -> tuple[list[list[str]], list[list[str]]]:
    strategies = [list(STRATEGY_HEADERS)]
    for row in _strategy_rows(conn, niche):
        strategies.append([
            row["slug"], row["name"], row["pool"], row["source_url"], row["source_channel"],
            row["source_kind"], _fmt(row["samples"]), _fmt(row["median_views"]),
            _fmt(row["median_likes"]), _fmt(row["likes_per_view"]), _fmt(row["avg_view_sec"]),
            row["lesson"], row["strategy_doc_url"], row["layout_mode"], row["face_track_rule"],
            row["caption_style_id"], row["pacing_profile"], row["timeline_blueprint_json"],
            row["required_assets"],
        ])
    study = [[
        "status", "channel", "title", "url", "views", "likes",
        "median_views", "multiplier", "term", "strategy_slug",
    ]]
    for row in _study_rows(conn, niche):
        study.append([
            row["status"], row["channel"], row["title"], row["url"], _fmt(row["views"]),
            _fmt(row["likes"]), _fmt(row["median_views"]), _fmt(row["multiplier"]),
            row["term"], row["strategy_slug"],
        ])
    return strategies, study


def apply_sheet_pools(conn: sqlite3.Connection, niche: str, rows: list[list[str]]) -> int:
    if not rows:
        return 0
    header = [str(cell).strip().lower() for cell in rows[0]]
    if "slug" not in header or "pool" not in header:
        return 0
    slug_at = header.index("slug")
    pool_at = header.index("pool")
    changed = 0
    for row in rows[1:]:
        if len(row) <= max(slug_at, pool_at):
            continue
        slug = str(row[slug_at] or "").strip()
        pool = str(row[pool_at] or "").strip().lower()
        row_niche = ""
        if "niche" in header:
            at = header.index("niche")
            if len(row) > at and str(row[at] or "").strip():
                row_niche = str(row[at]).strip()
        if not slug or pool not in POOLS:
            continue
        held = conn.execute(
            "SELECT niche, pool FROM strategies WHERE slug = ?" + (" AND niche = ?" if row_niche else ""),
            (slug, row_niche) if row_niche else (slug,),
        ).fetchall()
        for current in held:
            if current["pool"] == pool:
                continue
            conn.execute(
                "UPDATE strategies SET pool = ?, updated_at = ? WHERE niche = ? AND slug = ?",
                (pool, _iso(), current["niche"], slug),
            )
            changed += 1
    conn.commit()
    return changed


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sheet_token(info: dict[str, Any], scope: str = "https://www.googleapis.com/auth/spreadsheets") -> str:
    key = str(info.get("private_key") or "")
    email = str(info.get("client_email") or "")
    token_uri = str(info.get("token_uri") or "https://oauth2.googleapis.com/token")
    if not key or not email:
        raise RuntimeError("service account is missing a key")
    now = int(_now().timestamp())
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claim = _b64(json.dumps({
        "iss": email,
        "scope": scope,
        "aud": token_uri,
        "iat": now,
        "exp": now + 3600,
    }).encode())
    signing = f"{header}.{claim}".encode()
    with tempfile.TemporaryDirectory() as tmp:
        pem = Path(tmp) / "key.pem"
        pem.write_text(key, encoding="utf-8")
        pem.chmod(0o600)
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(pem)],
            input=signing,
            capture_output=True,
            timeout=15,
        )
    if proc.returncode != 0:
        raise RuntimeError("could not sign the sheet token")
    assertion = f"{header}.{claim}.{_b64(proc.stdout)}"
    body = urllib.parse.urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": assertion,
    }).encode()
    req = urllib.request.Request(token_uri, data=body, method="POST")
    with urllib.request.urlopen(req, timeout=30, context=_SSL) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    token = str(payload.get("access_token") or "")
    if not token:
        raise RuntimeError("sheet token was empty")
    return token


def _sheet_request(token: str, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=40, context=_SSL) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def _sheet_id(niche: str) -> str:
    """One spreadsheet for every niche. The filled Gudasol sheet wins when it is set."""
    for key in ("STRATEGY_SHEET_GUDASOL_ID", "STRATEGY_SHEET_AA_ID", "STRATEGY_SHEET_ID"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return ""


def sync_sheet(conn: sqlite3.Connection, niche: str) -> dict[str, Any]:
    ensure(conn)
    sheet_id = _sheet_id(niche)
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if not sheet_id or not creds or not Path(creds).is_file():
        return {"ok": False, "note": "Sheet is not configured. Set STRATEGY_SHEET_GUDASOL_ID and GOOGLE_APPLICATION_CREDENTIALS."}
    try:
        info = json.loads(Path(creds).read_text(encoding="utf-8"))
        token = _sheet_token(info)
        meta = _sheet_request(
            token, "GET",
            f"https://sheets.googleapis.com/v4/spreadsheets/{urllib.parse.quote(sheet_id)}?fields=sheets.properties.title",
        )
        titles = {
            str((sheet.get("properties") or {}).get("title") or "")
            for sheet in meta.get("sheets") or []
        }
        missing = [name for name in ("Strategies", "Study", "Render_Queue", "Clip_Picks") if name not in titles]
        if missing:
            _sheet_request(
                token, "POST",
                f"https://sheets.googleapis.com/v4/spreadsheets/{urllib.parse.quote(sheet_id)}:batchUpdate",
                {"requests": [{"addSheet": {"properties": {"title": name}}} for name in missing]},
            )
        changed = 0
        try:
            pulled = _sheet_request(
                token, "GET",
                "https://sheets.googleapis.com/v4/spreadsheets/"
                f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote('Strategies!A1:Z')}",
            )
            changed = apply_sheet_pools(conn, niche, list(pulled.get("values") or []))
        except Exception:
            changed = 0
        for name in ("Aquarius Academy", "Gudasol"):
            percents(conn, name)
        names = [
            row[0] for row in conn.execute(
                "SELECT niche FROM strategy_settings UNION SELECT niche FROM strategies UNION SELECT niche FROM study"
            ) if row[0]
        ]
        if niche not in names:
            names.append(niche)
        names = sorted(set(names))
        cols = [row[1] for row in conn.execute("PRAGMA table_info(strategies)") if row[1] != "niche"]
        listed = ", ".join(cols)
        for target in names:
            for source in names:
                if target == source:
                    continue
                conn.execute(
                    f"INSERT INTO strategies (niche, {listed}) "
                    f"SELECT ?, {listed} FROM strategies WHERE niche = ? "
                    "AND slug NOT IN (SELECT slug FROM strategies WHERE niche = ?)",
                    (target, source, target),
                )
        conn.commit()
        chosen: dict[str, list[str]] = {}
        study: list[list[str]] = []
        for name in names:
            part_s, part_u = grids(conn, name)
            if not study:
                study = [part_u[0] + ["niche"]]
            for row in part_s[1:]:
                chosen.setdefault(row[0], row)
            study.extend([row + [name] for row in part_u[1:]])
        strategies = [list(STRATEGY_HEADERS)] + [chosen[slug] for slug in sorted(chosen)]
        _sheet_request(
            token, "POST",
            "https://sheets.googleapis.com/v4/spreadsheets/"
            f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote('Study!A1:Z', safe='')}:clear",
            {},
        )
        for name, grid in (("Strategies", strategies), ("Study", study)):
            _sheet_request(
                token, "PUT",
                "https://sheets.googleapis.com/v4/spreadsheets/"
                f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote(name + '!A1')}"
                "?valueInputOption=RAW",
                {"range": f"{name}!A1", "majorDimension": "ROWS", "values": grid},
            )
        _ensure_queue_header(token, sheet_id)
    except Exception as exc:
        text = str(exc)
        text = re.sub(r"ya29\.[0-9A-Za-z_\-]+", "[redacted]", text)
        return {"ok": False, "note": text[:240]}
    return {"ok": True, "note": f"Sheet updated. Pool changes pulled: {changed}."}


def _ensure_queue_header(token: str, sheet_id: str) -> None:
    try:
        pulled = _sheet_request(
            token, "GET",
            "https://sheets.googleapis.com/v4/spreadsheets/"
            f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote('Render_Queue!A1:P1')}",
        )
        current = [str(cell).strip() for cell in ((pulled.get("values") or [[]])[0])]
    except Exception:
        current = []
    if current == list(QUEUE_HEADERS):
        return
    _sheet_request(
        token, "PUT",
        "https://sheets.googleapis.com/v4/spreadsheets/"
        f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote('Render_Queue!A1:P1')}"
        "?valueInputOption=RAW",
        {"range": "Render_Queue!A1:P1", "majorDimension": "ROWS", "values": [list(QUEUE_HEADERS)]},
    )


def _google(niche: str) -> tuple[str, dict[str, Any]]:
    sheet_id = _sheet_id(niche)
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if not sheet_id or not creds or not Path(creds).is_file():
        raise RuntimeError("sheet is not configured")
    return sheet_id, json.loads(Path(creds).read_text(encoding="utf-8"))


def read_tab(niche: str, tab: str, cell_range: str = "A1:Z") -> list[list[str]]:
    sheet_id, info = _google(niche)
    token = _sheet_token(info)
    payload = _sheet_request(
        token, "GET",
        "https://sheets.googleapis.com/v4/spreadsheets/"
        f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote(tab + '!' + cell_range)}",
    )
    rows: list[list[str]] = []
    for raw in payload.get("values") or []:
        rows.append(["" if cell is None else str(cell) for cell in raw])
    return rows


def write_range(niche: str, tab: str, a1: str, values: list[list[str]]) -> None:
    sheet_id, info = _google(niche)
    token = _sheet_token(info)
    target = f"{tab}!{a1}"
    _sheet_request(
        token, "PUT",
        "https://sheets.googleapis.com/v4/spreadsheets/"
        f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote(target)}?valueInputOption=RAW",
        {"range": target, "majorDimension": "ROWS", "values": values},
    )


def upsert_blueprint(conn: sqlite3.Connection, niche: str, row: dict[str, Any]) -> None:
    """Insert or refresh one machine-readable strategy. Pool and lesson stay put once set."""
    ensure(conn)
    slug = str(row["slug"])
    now = _iso()
    current = conn.execute(
        "SELECT slug FROM strategies WHERE niche = ? AND slug = ?",
        (niche, slug),
    ).fetchone()
    fields = [str(row.get(name) or "") for name in BLUEPRINT_FIELDS]
    if current and not fields[0]:
        saved = conn.execute(
            "SELECT strategy_doc_url FROM strategies WHERE niche = ? AND slug = ?",
            (niche, slug),
        ).fetchone()
        if saved and saved["strategy_doc_url"]:
            fields[0] = str(saved["strategy_doc_url"])
    if current:
        conn.execute(
            """
            UPDATE strategies
            SET name = ?, source_kind = ?,
                strategy_doc_url = ?, layout_mode = ?, face_track_rule = ?,
                caption_style_id = ?, pacing_profile = ?, timeline_blueprint_json = ?,
                required_assets = ?, updated_at = ?
            WHERE niche = ? AND slug = ?
            """,
            (str(row.get("name") or slug), str(row.get("source_kind") or "blueprint"), *fields, now, niche, slug),
        )
    else:
        conn.execute(
            """
            INSERT INTO strategies (
                niche, slug, name, pool, source_url, source_channel, source_kind,
                techniques, moviepy_hint, lesson, created_at, updated_at,
                strategy_doc_url, layout_mode, face_track_rule, caption_style_id,
                pacing_profile, timeline_blueprint_json, required_assets
            ) VALUES (?, ?, ?, ?, '', '', ?, '', '', '', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                niche,
                slug,
                str(row.get("name") or slug),
                str(row.get("pool") or "draft"),
                str(row.get("source_kind") or "blueprint"),
                now,
                now,
                *fields,
            ),
        )
    conn.commit()


def save_queue(conn: sqlite3.Connection, niche: str, row: dict[str, Any]) -> None:
    ensure(conn)
    now = _iso()
    queue_id = str(row.get("queue_id") or "")
    if not queue_id:
        return
    values = (
        queue_id,
        niche,
        str(row.get("status") or "READY"),
        str(row.get("strategy_slug") or ""),
        str(row.get("topic_title") or ""),
        str(row.get("hook_text") or ""),
        str(row.get("beat_1_text") or ""),
        str(row.get("beat_2_text") or ""),
        str(row.get("beat_3_text") or ""),
        str(row.get("beat_4_text") or ""),
        str(row.get("beat_5_text") or ""),
        str(row.get("cta_text") or ""),
        str(row.get("speaker_a_ref") or ""),
        str(row.get("speaker_b_ref") or ""),
        str(row.get("voice_audio_path") or ""),
        str(row.get("output_mp4_path") or ""),
        str(row.get("youtube_url") or ""),
        now,
    )
    conn.execute(
        """
        INSERT INTO render_queue (
            queue_id, niche, status, strategy_slug, topic_title, hook_text,
            beat_1_text, beat_2_text, beat_3_text, beat_4_text, beat_5_text,
            cta_text, speaker_a_ref, speaker_b_ref, voice_audio_path,
            output_mp4_path, youtube_url, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(queue_id) DO UPDATE SET
            status = excluded.status,
            strategy_slug = excluded.strategy_slug,
            topic_title = excluded.topic_title,
            hook_text = excluded.hook_text,
            beat_1_text = excluded.beat_1_text,
            beat_2_text = excluded.beat_2_text,
            beat_3_text = excluded.beat_3_text,
            beat_4_text = excluded.beat_4_text,
            beat_5_text = excluded.beat_5_text,
            cta_text = excluded.cta_text,
            speaker_a_ref = excluded.speaker_a_ref,
            speaker_b_ref = excluded.speaker_b_ref,
            voice_audio_path = excluded.voice_audio_path,
            output_mp4_path = excluded.output_mp4_path,
            youtube_url = excluded.youtube_url,
            updated_at = excluded.updated_at
        """,
        values,
    )
    conn.commit()


def ready_queue(conn: sqlite3.Connection, niche: str) -> list[dict[str, str]]:
    ensure(conn)
    found: list[dict[str, str]] = []
    for row in conn.execute(
        """
        SELECT queue_id, status, strategy_slug, topic_title, hook_text,
               beat_1_text, beat_2_text, beat_3_text, beat_4_text, beat_5_text,
               cta_text, speaker_a_ref, speaker_b_ref, voice_audio_path,
               output_mp4_path, youtube_url
        FROM render_queue
        WHERE niche = ? AND status = 'READY'
        ORDER BY queue_id
        """,
        (niche,),
    ):
        found.append({key: str(row[key] or "") for key in row.keys()})
    return found


def _json_from_output(text: str) -> Any:
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        return None
    try:
        return json.loads(text[start:])
    except json.JSONDecodeError:
        return None


def _names_from(payload: Any, keys: tuple[str, ...]) -> list[dict[str, str]]:
    items: list[Any]
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = []
        for key in keys:
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
    else:
        return []
    rows: list[dict[str, str]] = []
    for item in items:
        if isinstance(item, str):
            rows.append({"name": item, "title": item, "description": ""})
            continue
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("skill") or item.get("id") or "")
        if not name:
            continue
        title = str(item.get("title") or name)
        status = str(item.get("status") or "")
        if status and not item.get("title"):
            title = f"{name} · {status}"
        rows.append({
            "name": name,
            "title": title,
            "description": str(item.get("description") or ""),
        })
    return rows


def _node_home() -> Path | None:
    """Bin directory of a Node new enough for HyperFrames. An older node on PATH is skipped."""
    homes: list[Path] = []
    found = shutil.which("node")
    if found:
        homes.append(Path(found).parent)
    root = Path.home() / ".nvm" / "versions" / "node"
    if root.is_dir():
        homes.extend(path / "bin" for path in root.glob("v*") if (path / "bin" / "node").is_file())
    best: tuple[tuple[int, int, int], Path] | None = None
    for home in homes:
        node = home / "node"
        if not node.is_file():
            continue
        try:
            proc = subprocess.run([str(node), "-v"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            continue
        nums: list[int] = []
        for bit in (proc.stdout or "").strip().lstrip("v").split("."):
            try:
                nums.append(int(bit))
            except ValueError:
                nums.append(0)
        ver = tuple((nums + [0, 0, 0])[:3])
        if ver < (22, 19, 0):
            continue
        if best is None or ver > best[0]:
            best = (ver, home)
    return None if best is None else best[1]


def read_inventory(timeout: int = 90) -> dict[str, Any]:
    skills_note = ""
    catalog_note = ""
    skills: list[dict[str, str]] = []
    catalog: list[dict[str, str]] = []
    home = _node_home()
    npx = (home / "npx") if home else None
    if npx is None or not npx.is_file():
        note = "HyperFrames needs Node.js 22.19 or newer, and npx next to it."
        data = {"at": _iso(), "skills": [], "catalog": [], "note": note}
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(data), encoding="utf-8")
        return data
    env = {**os.environ, "HYPERFRAMES_NO_UPDATE_CHECK": "1", "PATH": f"{home}{os.pathsep}{os.environ.get('PATH', '')}"}
    for label, cmd, sink in (
        ("skills", [str(npx), "--yes", "hyperframes", "skills", "check", "--json"], "skills"),
        ("catalog", [str(npx), "--yes", "hyperframes", "catalog", "--json"], "catalog"),
    ):
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
            parsed = _json_from_output(proc.stdout or "")
        except (OSError, subprocess.TimeoutExpired) as exc:
            parsed = None
            skills_note = str(exc)[:160] if label == "skills" else skills_note
            catalog_note = str(exc)[:160] if label == "catalog" else catalog_note
            continue
        rows = _names_from(parsed, ("skills", "installed", "results", "items", "catalog", "blocks"))
        if sink == "skills":
            skills = rows
            if proc.returncode != 0 and not rows:
                skills_note = ((proc.stderr or proc.stdout or "skills check failed")[-180:]).replace("\n", " ")
        else:
            catalog = rows
            if proc.returncode != 0 and not rows:
                catalog_note = ((proc.stderr or proc.stdout or "catalog failed")[-180:]).replace("\n", " ")
    note = " ".join(bit for bit in (skills_note, catalog_note) if bit)
    data = {"at": _iso(), "skills": skills, "catalog": catalog[:80], "note": note}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(data), encoding="utf-8")
    return data


def cached_inventory() -> dict[str, Any]:
    if not CACHE.is_file():
        return {
            "at": "",
            "skills": [],
            "catalog": [],
            "note": "Inventory has not been read yet. Refresh inventory.",
        }
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"at": "", "skills": [], "catalog": [], "note": "Inventory cache could not be read."}
    if not isinstance(data, dict):
        return {"at": "", "skills": [], "catalog": [], "note": "Inventory cache could not be read."}
    return data


def payload(conn: sqlite3.Connection, niche: str) -> dict[str, Any]:
    ensure(conn)
    test_percent, rot_percent = percents(conn, niche)
    index = _short_index(conn, niche)
    inventory = cached_inventory()
    scored = results(conn, niche)
    return {
        "ok": True,
        "niche": niche,
        "test_percent": test_percent,
        "rotation_percent": rot_percent,
        "next": next_slots(index, test_percent, rot_percent),
        "strategies": _strategy_rows(conn, niche),
        "study": _study_rows(conn, niche),
        "results": scored,
        "suggestions": suggestions(scored),
        "skills": inventory.get("skills") or [],
        "catalog": (inventory.get("catalog") or [])[:40],
        "inventory_note": inventory.get("note") or "",
        "inventory_at": inventory.get("at") or "",
        "sheet_ready": bool(
            _sheet_id(niche)
            and os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        ),
    }


def _download_name(url: str) -> tuple[str, Path]:
    match = re.search(r"(?:v=|/shorts/|/live/|/embed/|youtu\.be/)([\w-]{11})", url)
    youtube_id = match.group(1) if match else _slug(url)[:11]
    INBOX.mkdir(parents=True, exist_ok=True)
    return youtube_id, INBOX / f"{youtube_id}.mp4"


def learn_file(
    conn: sqlite3.Connection,
    niche: str,
    path: Path,
    *,
    name: str,
    source_url: str,
    source_channel: str,
    source_kind: str,
    study_id: int | None = None,
) -> dict[str, Any]:
    pattern = measure(path)
    if not pattern.get("ok"):
        return {"ok": False, "error": pattern.get("error") or "measure failed"}
    slug = write_template(
        conn, niche, name, pattern,
        source_url=source_url,
        source_channel=source_channel,
        source_kind=source_kind,
    )
    if study_id:
        conn.execute(
            "UPDATE study SET status = 'learned', strategy_slug = ? WHERE id = ? AND niche = ?",
            (slug, study_id, niche),
        )
        conn.commit()
    return {"ok": True, "slug": slug, "pattern": pattern}


def learn_url(
    conn: sqlite3.Connection,
    niche: str,
    url: str,
    download: Callable[[str, Path], bool],
    *,
    name: str = "",
    source_channel: str = "",
    source_kind: str = "pasted",
    study_id: int | None = None,
) -> dict[str, Any]:
    youtube_id, dest = _download_name(url)
    if dest.exists():
        dest.unlink()
    if not download(url, dest):
        return {"ok": False, "error": "download failed"}
    info = Path(str(dest) + ".info.json")
    title = name
    channel = source_channel
    if info.is_file():
        try:
            meta = json.loads(info.read_text(encoding="utf-8"))
            title = title or str(meta.get("title") or "")
            channel = channel or str(meta.get("channel") or meta.get("uploader") or "")
        except json.JSONDecodeError:
            pass
    try:
        return learn_file(
            conn, niche, dest,
            name=title or youtube_id,
            source_url=url,
            source_channel=channel,
            source_kind=source_kind,
            study_id=study_id,
        )
    finally:
        if dest.is_file():
            dest.unlink()
        if info.is_file():
            info.unlink()


def learn_queued(
    conn: sqlite3.Connection,
    niche: str,
    download: Callable[[str, Path], bool],
) -> dict[str, Any]:
    ensure(conn)
    rows = conn.execute(
        """
        SELECT id, url, title, channel, term FROM study
        WHERE niche = ? AND status = 'learn'
        ORDER BY multiplier DESC, id
        """,
        (niche,),
    ).fetchall()
    learned: list[str] = []
    errors: list[str] = []
    for row in rows:
        kind = "own" if row["term"] == "own" else "other"
        result = learn_url(
            conn, niche, row["url"], download,
            name=row["title"] or "",
            source_channel=row["channel"] or "",
            source_kind=kind,
            study_id=int(row["id"]),
        )
        if result.get("ok"):
            learned.append(str(result.get("slug")))
        else:
            errors.append(f"{row['url']}: {result.get('error') or 'failed'}")
    return {"ok": not errors or bool(learned), "learned": learned, "errors": errors}
