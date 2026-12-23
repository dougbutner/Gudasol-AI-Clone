#!/usr/bin/env python3
"""CEO loop: fill a ready buffer, place on cadence, learn from reads.

  python3 tools/ceo.py run
  python3 tools/ceo.py run --project "Aquarius Academy"
  python3 tools/ceo.py fill --project Gudasol
  python3 tools/ceo.py fill --project "Aquarius Academy" --all
  python3 tools/ceo.py status
  python3 tools/ceo.py review
  python3 tools/ceo.py review --project Gudasol
  python3 tools/ceo.py approve <short_id>
  python3 tools/ceo.py post <short_id>
  python3 tools/ceo.py queue-add --project Gudasol --url "https://youtu.be/..." --max 3
  python3 tools/ceo.py queue-remove <short_id>
  python3 tools/ceo.py hooks
  python3 tools/ceo.py place
  python3 tools/ceo.py place --project "Aquarius Academy"
  python3 tools/ceo.py serve
  python3 tools/ceo.py learn --project Gudasol
  python3 tools/ceo.py learn --project Gudasol --url "https://youtu.be/..."
  python3 tools/ceo.py rescore
  python3 tools/ceo.py rescore --project "Aquarius Academy"

Each niche folder has its own .env (YouTube channel). Shared keys may live in
the repo-root .env. Memory lives in data/ceo.sqlite and tracks many projects
and channels. Layout, effect, and the opening hook are separate arms; weekly
review prunes weak effects and weak hook styles. Viral clip files stay in
data/hooks, are gitignored, and are deleted after the short that uses them.
`fill` / `run` cut into a ready buffer and do not upload. `place` posts on the
2h / daily cadence. `post` uploads one short immediately.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import effects as fxcat  # noqa: E402
import hooks  # noqa: E402
import make_shorts as shorts  # noqa: E402
import thumbnails  # noqa: E402
import clip_pick  # noqa: E402
import post_copy  # noqa: E402
import share_shorts as share  # noqa: E402
import socialbee_webhook  # noqa: E402
import promo  # noqa: E402
import skool_promo  # noqa: E402
import strategies  # noqa: E402

DATA = ROOT / "data"
DB_PATH = DATA / "ceo.sqlite"
STATUS_PATH = DATA / "ceo-status.md"
RENDER = {"on": False, "label": "", "pct": 0, "title": "", "lo": 0.0, "hi": 1.0, "gate": threading.Lock()}
LAYOUTS = ("full", "art-top", "art-bottom", "art-frame")
DESTINATIONS = (
    "youtube",
    "tiktok",
    "instagram",
    "facebook",
    "snapchat",
    "x",
    "threads",
    "reddit",
    "linkedin",
    "pinterest",
)
DEFAULT_READY_MIN = 50
DEFAULT_POSTS_PER_DAY = 5
DEFAULT_GAP_HOURS = 2.0
EFFECT_MIN_SAMPLES = 4
EFFECT_RETIRE_RATIO = 0.60
EFFECT_REVIEW_DAYS = 7
HOST = "gha" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
SUGGEST_CACHE: dict[str, tuple[str, dict[str, Any]]] = {}
SERVE_HOST = "127.0.0.1"
SERVE_PORT = 8765
CONNECTIONS_TEMPLATE: dict[str, Any] = {
    "comment": "Nango connections for this niche. Empty ids until authorized.",
    "youtube": {"integration_id": "youtube", "connection_id": ""},
    "tiktok": {
        "integration_id": "tiktok-personal",
        "connection_id": "",
        "privacy_level": "PUBLIC_TO_EVERYONE",
    },
    "instagram": {"integration_id": "facebook", "connection_id": "", "ig_user_id": ""},
    "linkedin": {"integration_id": "linkedin", "connection_id": "", "owner_id": ""},
    "facebook": {"integration_id": "facebook", "connection_id": "", "page_id": ""},
    "x": {"integration_id": "twitter-v2", "connection_id": ""},
    "pinterest": {"integration_id": "pinterest", "connection_id": "", "board_id": ""},
    "reddit": {"integration_id": "reddit", "connection_id": "", "subreddit": ""},
}
YOUTUBE_ENV_KEYS = (
    "YOUTUBE_TITLE_PREFIX",
    "YOUTUBE_TAGS",
    "YOUTUBE_DISCLAIMER",
)
NANGO_ENV_KEYS = ("NANGO_API_KEY", "NANGO_HOST")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def https_ctx() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=certifi.where() if certifi else None)


def read_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip("'").strip('"')
    return out


def load_project_env(niche: Path) -> None:
    """Root .env for shared keys; niche/.env wins for YouTube, Nango, and SocialBee."""
    for key in (*YOUTUBE_ENV_KEYS, *NANGO_ENV_KEYS, "SOCIALBEE_WEBHOOK_URL"):
        os.environ.pop(key, None)
    root_vars = read_env_file(ROOT / ".env")
    niche_vars = read_env_file(niche / ".env")
    for key, value in root_vars.items():
        if key == "SOCIALBEE_WEBHOOK_URL":
            continue
        if key in YOUTUBE_ENV_KEYS or key in NANGO_ENV_KEYS:
            os.environ[key] = value
        else:
            os.environ.setdefault(key, value)
    for key, value in niche_vars.items():
        os.environ[key] = value


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects (
            slug TEXT PRIMARY KEY,
            path TEXT NOT NULL,
            channel_id TEXT,
            channel_title TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS effects (
            slug TEXT PRIMARY KEY,
            fx TEXT NOT NULL,
            params TEXT NOT NULL,
            note TEXT
        );
        CREATE TABLE IF NOT EXISTS niche_effects (
            niche TEXT NOT NULL,
            slug TEXT NOT NULL,
            pool TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (niche, slug)
        );
        CREATE TABLE IF NOT EXISTS effect_reviews (
            id INTEGER PRIMARY KEY,
            reviewed_at TEXT NOT NULL,
            niche TEXT NOT NULL,
            slug TEXT NOT NULL,
            action TEXT NOT NULL,
            samples INTEGER,
            median_likes_views REAL,
            reason TEXT
        );
        CREATE TABLE IF NOT EXISTS hook_clips (
            url TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            slug TEXT NOT NULL,
            title TEXT,
            fetched_at TEXT NOT NULL,
            used_at TEXT
        );
        CREATE TABLE IF NOT EXISTS niche_hooks (
            niche TEXT NOT NULL,
            slug TEXT NOT NULL,
            pool TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (niche, slug)
        );
        CREATE TABLE IF NOT EXISTS hook_reviews (
            id INTEGER PRIMARY KEY,
            reviewed_at TEXT NOT NULL,
            niche TEXT NOT NULL,
            slug TEXT NOT NULL,
            action TEXT NOT NULL,
            samples INTEGER,
            median_likes_views REAL,
            reason TEXT
        );
        CREATE TABLE IF NOT EXISTS destinations (
            niche TEXT NOT NULL,
            platform TEXT NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (niche, platform)
        );
        CREATE TABLE IF NOT EXISTS settings (
            niche TEXT PRIMARY KEY,
            ready_min INTEGER NOT NULL,
            posts_per_day INTEGER NOT NULL,
            gap_hours REAL NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS post_errors (
            short_id INTEGER NOT NULL,
            platform TEXT NOT NULL,
            error TEXT NOT NULL,
            at TEXT NOT NULL,
            PRIMARY KEY (short_id, platform)
        );
        """
    )
    post_cols = _table_cols(conn, "posts")
    if "channel_id" not in post_cols:
        conn.execute("ALTER TABLE posts ADD COLUMN channel_id TEXT")
    if "channel_title" not in post_cols:
        conn.execute("ALTER TABLE posts ADD COLUMN channel_title TEXT")
    run_cols = _table_cols(conn, "runs")
    if "channel_id" not in run_cols:
        conn.execute("ALTER TABLE runs ADD COLUMN channel_id TEXT")
    if "channel_title" not in run_cols:
        conn.execute("ALTER TABLE runs ADD COLUMN channel_title TEXT")
    short_cols = _table_cols(conn, "shorts")
    if "subject" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN subject TEXT")
    if "effect" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN effect TEXT")
    if "hook" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN hook TEXT")
    if "post_title" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN post_title TEXT")
    if "post_description" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN post_description TEXT")
    if "post_tags" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN post_tags TEXT")
    if "queue_pos" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN queue_pos INTEGER")
    source_cols = _table_cols(conn, "sources")
    if "shorts_max" not in source_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN shorts_max INTEGER NOT NULL DEFAULT 3")
    if "source_pos" not in source_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN source_pos INTEGER")
    if "uploader" not in source_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN uploader TEXT")
    if "handle" not in source_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN handle TEXT")
    if "site" not in source_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN site TEXT")
    if "yt_comment" not in short_cols:
        conn.execute("ALTER TABLE shorts ADD COLUMN yt_comment TEXT")
    pick_cols = _table_cols(conn, "clip_picks")
    if pick_cols and "lines" not in pick_cols:
        conn.execute("ALTER TABLE clip_picks ADD COLUMN lines TEXT")
    pending = conn.execute(
        "SELECT id, niche FROM sources WHERE source_pos IS NULL ORDER BY found_at, id"
    ).fetchall()
    if pending:
        tops = {
            row["niche"]: int(row["top"])
            for row in conn.execute(
                "SELECT niche, COALESCE(MAX(source_pos), -1) AS top FROM sources GROUP BY niche"
            )
        }
        for row in pending:
            tops[row["niche"]] = tops.get(row["niche"], -1) + 1
            conn.execute(
                "UPDATE sources SET source_pos = ? WHERE id = ?",
                (tops[row["niche"]], int(row["id"])),
            )
    decision_cols = _table_cols(conn, "decisions")
    if "effect" not in decision_cols:
        conn.execute("ALTER TABLE decisions ADD COLUMN effect TEXT")
    for slug, fx_name, params, note in fxcat.seed_rows():
        conn.execute(
            """
            INSERT INTO effects (slug, fx, params, note) VALUES (?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET fx = excluded.fx, params = excluded.params, note = excluded.note
            """,
            (slug, fx_name, params, note),
        )
    strategies.ensure(conn)
    conn.commit()


def ensure_niche_effects(conn: sqlite3.Connection, niche: str) -> None:
    now = utc_now()
    for slug, pool in fxcat.default_niche_pools():
        row = conn.execute(
            "SELECT slug FROM niche_effects WHERE niche = ? AND slug = ?",
            (niche, slug),
        ).fetchone()
        if row:
            continue
        conn.execute(
            "INSERT INTO niche_effects (niche, slug, pool, updated_at) VALUES (?, ?, ?, ?)",
            (niche, slug, pool, now),
        )
    conn.commit()


def ensure_niche_hooks(conn: sqlite3.Connection, niche: str) -> None:
    now = utc_now()
    for slug, pool in hooks.pools():
        row = conn.execute(
            "SELECT slug FROM niche_hooks WHERE niche = ? AND slug = ?",
            (niche, slug),
        ).fetchone()
        if row:
            continue
        conn.execute(
            "INSERT INTO niche_hooks (niche, slug, pool, updated_at) VALUES (?, ?, ?, ?)",
            (niche, slug, pool, now),
        )
    conn.execute(
        """
        UPDATE niche_hooks
        SET pool = 'retired', updated_at = ?
        WHERE niche = ? AND slug = 'kind:viral' AND pool != 'retired'
        """,
        (now, niche),
    )
    conn.commit()


def active_hook_names(conn: sqlite3.Connection, niche: str, arm: str) -> list[str]:
    ensure_niche_hooks(conn, niche)
    rows = conn.execute(
        """
        SELECT slug FROM niche_hooks
        WHERE niche = ? AND pool = 'active' AND slug LIKE ?
        ORDER BY slug
        """,
        (niche, arm + ":%"),
    ).fetchall()
    return [row["slug"].split(":", 1)[1] for row in rows]


def _hook_post_count(conn: sqlite3.Connection, niche: str, arm: str, name: str) -> int:
    like = f"{name}/%" if arm == "kind" else f"%/{name}/%"
    return conn.execute(
        """
        SELECT COUNT(*) FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ? AND COALESCE(s.hook, '') LIKE ?
        """,
        (niche, like),
    ).fetchone()[0]


def choose_hook(conn: sqlite3.Connection, niche: str, rng: random.Random) -> tuple[str, str, str, str]:
    picked = []
    for arm in ("kind", "style"):
        options = active_hook_names(conn, niche, arm)
        if not options:
            options = list(hooks.KINDS if arm == "kind" else hooks.STYLES)
        counts = [( _hook_post_count(conn, niche, arm, name), i, name) for i, name in enumerate(options)]
        low = min(item[0] for item in counts)
        tied = [item[2] for item in counts if item[0] == low]
        picked.append(rng.choice(tied))
    shape = rng.choice(hooks.SHAPES)
    return (
        picked[0],
        picked[1],
        shape,
        f"rotate hook {picked[0]}/{picked[1]}/{shape} until each active kind and style has {EFFECT_MIN_SAMPLES} posts with a 24h read",
    )


def hook_ratio_samples(conn: sqlite3.Connection, niche: str, arm: str) -> dict[str, list[float]]:
    ready: dict[str, list[float]] = {}
    for row in conn.execute(
        """
        SELECT COALESCE(s.hook, '') AS hook, r.views, r.likes, p.posted_at, r.read_at
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        JOIN reads r ON r.post_id = p.id
        WHERE src.niche = ? AND p.platform = 'youtube'
          AND r.views IS NOT NULL AND r.likes IS NOT NULL
        """,
        (niche,),
    ):
        posted = parse_time(row["posted_at"])
        read_at = parse_time(row["read_at"])
        if not posted or not read_at or read_at - posted < timedelta(hours=24):
            continue
        views = int(row["views"] or 0)
        likes = int(row["likes"] or 0)
        if views <= 0:
            continue
        parts = str(row["hook"]).split("/")
        if arm == "kind" and parts and parts[0]:
            name = parts[0]
        elif arm == "style" and len(parts) > 1:
            name = parts[1]
        else:
            continue
        ready.setdefault(name, []).append(likes / views)
    return ready


def last_hook_review_at(conn: sqlite3.Connection, niche: str) -> datetime | None:
    row = conn.execute(
        "SELECT MAX(reviewed_at) AS t FROM hook_reviews WHERE niche = ?",
        (niche,),
    ).fetchone()
    return parse_time(row["t"] if row else None)


def needs_hook_review(conn: sqlite3.Connection, niche: str) -> bool:
    last = last_hook_review_at(conn, niche)
    if not last:
        return True
    return datetime.now(timezone.utc) - last >= timedelta(days=7)


def review_hooks(conn: sqlite3.Connection, niche: str) -> str:
    """Retire a weak style or kind. Keep at least five styles and two kinds."""
    ensure_niche_hooks(conn, niche)
    now = utc_now()
    actions: list[str] = []
    floors = {"kind": 2, "style": 5}
    for arm, floor in floors.items():
        ready = hook_ratio_samples(conn, niche, arm)
        active = active_hook_names(conn, niche, arm)
        scored = {
            name: _median(vals)
            for name, vals in ready.items()
            if name in active and len(vals) >= EFFECT_MIN_SAMPLES
        }
        if len(scored) < 2:
            continue
        best_name = max(scored, key=lambda name: scored[name])
        best = scored[best_name]
        if best <= 0:
            continue
        for name, med in scored.items():
            if name == best_name or med >= EFFECT_RETIRE_RATIO * best:
                continue
            if len(active) - 1 < floor:
                break
            slug = f"{arm}:{name}"
            conn.execute(
                "UPDATE niche_hooks SET pool = 'retired', updated_at = ? WHERE niche = ? AND slug = ?",
                (now, niche, slug),
            )
            reason = (
                f"retire {slug}: median {med:.4f} under "
                f"{EFFECT_RETIRE_RATIO:.0%} of {best_name} {best:.4f}"
            )
            conn.execute(
                """
                INSERT INTO hook_reviews
                    (reviewed_at, niche, slug, action, samples, median_likes_views, reason)
                VALUES (?, ?, ?, 'retire', ?, ?, ?)
                """,
                (now, niche, slug, len(ready.get(name, [])), med, reason),
            )
            actions.append(reason)
            break
    if not actions:
        note = "no hook retire this week"
        conn.execute(
            """
            INSERT INTO hook_reviews
                (reviewed_at, niche, slug, action, samples, median_likes_views, reason)
            VALUES (?, ?, 'hook', 'keep', NULL, NULL, ?)
            """,
            (now, niche, note),
        )
        actions.append(note)
    summary = "; ".join(actions)
    conn.execute(
        "INSERT INTO decisions (decided_at, niche, layout, term, reason, effect) VALUES (?, ?, ?, ?, ?, ?)",
        (now, niche, None, None, f"hook review: {summary}", None),
    )
    conn.commit()
    return summary


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL").fetchone()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects (
            slug TEXT PRIMARY KEY,
            path TEXT NOT NULL,
            channel_id TEXT,
            channel_title TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY,
            niche TEXT NOT NULL,
            youtube_id TEXT NOT NULL,
            url TEXT NOT NULL,
            title TEXT,
            duration_sec REAL,
            term TEXT,
            status TEXT NOT NULL,
            found_at TEXT NOT NULL,
            UNIQUE(niche, youtube_id)
        );
        CREATE TABLE IF NOT EXISTS shorts (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            layout TEXT NOT NULL,
            start_sec REAL NOT NULL,
            end_sec REAL NOT NULL,
            path TEXT,
            sha256 TEXT,
            audio_streams INTEGER,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(source_id, layout, start_sec, end_sec)
        );
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY,
            short_id INTEGER NOT NULL REFERENCES shorts(id),
            platform TEXT NOT NULL,
            platform_id TEXT,
            url TEXT,
            caption TEXT,
            posted_at TEXT NOT NULL,
            channel_id TEXT,
            channel_title TEXT,
            UNIQUE(short_id, platform)
        );
        CREATE TABLE IF NOT EXISTS reads (
            id INTEGER PRIMARY KEY,
            post_id INTEGER NOT NULL REFERENCES posts(id),
            read_at TEXT NOT NULL,
            views INTEGER,
            likes INTEGER,
            comments INTEGER,
            shares INTEGER,
            stuck INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            host TEXT NOT NULL,
            niche TEXT,
            auth TEXT,
            summary TEXT,
            channel_id TEXT,
            channel_title TEXT
        );
        CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY,
            decided_at TEXT NOT NULL,
            niche TEXT NOT NULL,
            layout TEXT,
            term TEXT,
            reason TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pauses (
            id INTEGER PRIMARY KEY,
            niche TEXT NOT NULL,
            platform TEXT NOT NULL,
            until_at TEXT NOT NULL,
            reason TEXT
        );
        CREATE TABLE IF NOT EXISTS term_misses (
            niche TEXT NOT NULL,
            term TEXT NOT NULL,
            misses INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (niche, term)
        );
        CREATE TABLE IF NOT EXISTS clip_picks (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL,
            start_sec REAL NOT NULL,
            end_sec REAL NOT NULL,
            score REAL NOT NULL,
            course TEXT,
            density TEXT,
            why TEXT,
            lines TEXT,
            status TEXT NOT NULL,
            short_id INTEGER,
            UNIQUE(source_id, start_sec, end_sec)
        );
        """
    )
    migrate(conn)
    skool_promo.ensure_tables(conn)
    promo.ensure_tables(conn)
    for niche in niche_dirs():
        upsert_project(conn, niche)
        ensure_settings(conn, niche.name)
        seed_destinations(conn, niche.name)
        ensure_connections_template(niche)
        promote_awaiting(conn, niche.name)
    repair_links(conn)
    conn.commit()
    return conn


def niche_dirs() -> list[Path]:
    found: list[Path] = []
    for path in sorted(ROOT.iterdir()):
        if path.is_dir() and (path / "config.json").is_file() and (path / "search-terms.md").is_file():
            found.append(path)
    return found


def resolve_niche(name: str | None) -> Path | None:
    if not name:
        return None
    path = Path(name)
    if not path.is_absolute():
        path = ROOT / name
    if path.is_dir() and (path / "config.json").is_file() and (path / "search-terms.md").is_file():
        return path
    return None


def pick_niche(conn: sqlite3.Connection, forced: str | None = None) -> Path | None:
    if forced:
        return resolve_niche(forced)
    niches = niche_dirs()
    if not niches:
        return None
    latest: dict[str, str] = {}
    for row in conn.execute("SELECT niche, MAX(started_at) AS t FROM runs WHERE niche IS NOT NULL GROUP BY niche"):
        latest[row["niche"]] = row["t"]
    niches.sort(key=lambda p: (latest.get(p.name) or "", p.name))
    return niches[0]


def ensure_settings(conn: sqlite3.Connection, niche: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT ready_min, posts_per_day, gap_hours FROM settings WHERE niche = ?",
        (niche,),
    ).fetchone()
    if row:
        return {
            "ready_min": int(row["ready_min"]),
            "posts_per_day": int(row["posts_per_day"]),
            "gap_hours": float(row["gap_hours"]),
        }
    conn.execute(
        """
        INSERT INTO settings (niche, ready_min, posts_per_day, gap_hours, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (niche, DEFAULT_READY_MIN, DEFAULT_POSTS_PER_DAY, DEFAULT_GAP_HOURS, utc_now()),
    )
    conn.commit()
    return {
        "ready_min": DEFAULT_READY_MIN,
        "posts_per_day": DEFAULT_POSTS_PER_DAY,
        "gap_hours": DEFAULT_GAP_HOURS,
    }


def set_settings(
    conn: sqlite3.Connection,
    niche: str,
    *,
    ready_min: int | None = None,
    posts_per_day: int | None = None,
    gap_hours: float | None = None,
) -> dict[str, Any]:
    current = ensure_settings(conn, niche)
    next_ready = max(1, int(ready_min if ready_min is not None else current["ready_min"]))
    next_day = max(1, int(posts_per_day if posts_per_day is not None else current["posts_per_day"]))
    next_gap = max(0.0, float(gap_hours if gap_hours is not None else current["gap_hours"]))
    conn.execute(
        """
        INSERT INTO settings (niche, ready_min, posts_per_day, gap_hours, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(niche) DO UPDATE SET
            ready_min = excluded.ready_min,
            posts_per_day = excluded.posts_per_day,
            gap_hours = excluded.gap_hours,
            updated_at = excluded.updated_at
        """,
        (niche, next_ready, next_day, next_gap, utc_now()),
    )
    conn.commit()
    return {"ready_min": next_ready, "posts_per_day": next_day, "gap_hours": next_gap}


def seed_destinations(conn: sqlite3.Connection, niche: str) -> None:
    if conn.execute("SELECT COUNT(*) FROM destinations WHERE niche = ?", (niche,)).fetchone()[0]:
        return
    for position, platform in enumerate(DESTINATIONS):
        conn.execute(
            "INSERT INTO destinations (niche, platform, position) VALUES (?, ?, ?)",
            (niche, platform, position),
        )
    conn.commit()


def ensure_connections_template(niche: Path) -> None:
    path = niche / "connections.json"
    if path.is_file():
        return
    body = dict(CONNECTIONS_TEMPLATE)
    body["comment"] = f"{niche.name} Nango connections. Empty ids until authorized."
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def promote_awaiting(conn: sqlite3.Connection, niche: str) -> int:
    posts_n = conn.execute(
        """
        SELECT COUNT(*) FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ?
        """,
        (niche,),
    ).fetchone()[0]
    if posts_n < 3:
        return 0
    cur = conn.execute(
        """
        UPDATE shorts SET status = 'rendered'
        WHERE status = 'awaiting_approval'
          AND source_id IN (SELECT id FROM sources WHERE niche = ?)
        """,
        (niche,),
    )
    conn.commit()
    return int(cur.rowcount)


def source_made(conn: sqlite3.Connection, source_id: int) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM shorts WHERE source_id = ? AND status != 'removed'",
            (source_id,),
        ).fetchone()[0]
    )


def ready_count(conn: sqlite3.Connection, niche: str) -> int:
    return int(
        conn.execute(
            """
            SELECT COUNT(*) FROM shorts s
            JOIN sources src ON src.id = s.source_id
            WHERE src.niche = ? AND s.status IN ('rendered', 'awaiting_approval')
              AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.short_id = s.id)
            """,
            (niche,),
        ).fetchone()[0]
    )


def record_post_error(conn: sqlite3.Connection, short_id: int, platform: str, error: str) -> None:
    text = re.sub(r"(Bearer\s+)\S+", r"\1[redacted]", str(error)[:500])
    text = re.sub(r"(api[_-]?key|token|secret|refresh)[=:]\s*\S+", r"\1=[redacted]", text, flags=re.I)
    conn.execute(
        """
        INSERT INTO post_errors (short_id, platform, error, at) VALUES (?, ?, ?, ?)
        ON CONFLICT(short_id, platform) DO UPDATE SET error = excluded.error, at = excluded.at
        """,
        (short_id, platform, text, utc_now()),
    )
    conn.commit()


def clear_post_error(conn: sqlite3.Connection, short_id: int, platform: str) -> None:
    conn.execute(
        "DELETE FROM post_errors WHERE short_id = ? AND platform = ?",
        (short_id, platform),
    )
    conn.commit()


def youtube_id_from_url(url: str) -> str | None:
    m = re.search(r"(?:v=|/shorts/|/live/|/embed/|youtu\.be/)([\w-]{11})", url)
    return m.group(1) if m else None


def set_destinations(conn: sqlite3.Connection, niche: str, platforms: list[str]) -> list[str]:
    wanted = [name for name in platforms if name in DESTINATIONS]
    if not wanted:
        wanted = list(DESTINATIONS)
    conn.execute("DELETE FROM destinations WHERE niche = ?", (niche,))
    for position, platform in enumerate(wanted):
        conn.execute(
            "INSERT INTO destinations (niche, platform, position) VALUES (?, ?, ?)",
            (niche, platform, position),
        )
    conn.commit()
    return wanted


def upsert_project(
    conn: sqlite3.Connection,
    niche: Path,
    channel_id: str | None = None,
    channel_title: str | None = None,
) -> None:
    abs_niche = niche if niche.is_absolute() else (ROOT / niche)
    try:
        rel = str(abs_niche.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        rel = niche.name
    row = conn.execute("SELECT channel_id, channel_title FROM projects WHERE slug = ?", (abs_niche.name,)).fetchone()
    keep_id = channel_id or (row["channel_id"] if row else None)
    keep_title = channel_title or (row["channel_title"] if row else None)
    conn.execute(
        """
        INSERT INTO projects (slug, path, channel_id, channel_title, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(slug) DO UPDATE SET
            path = excluded.path,
            channel_id = COALESCE(excluded.channel_id, projects.channel_id),
            channel_title = COALESCE(excluded.channel_title, projects.channel_title),
            updated_at = excluded.updated_at
        """,
        (abs_niche.name, rel, keep_id, keep_title, utc_now()),
    )
    conn.commit()


def youtube_api(niche: Path, path: str, params: dict[str, str]) -> dict[str, Any] | None:
    """YouTube Data API through that niche's Nango connection."""
    load_project_env(niche)
    local = share.load_connections(niche)
    cfg = local.get("youtube") if isinstance(local.get("youtube"), dict) else {}
    connection = str(cfg.get("connection_id") or "").strip()
    if not connection:
        return None
    try:
        body = share.nango_client().proxy(
            "GET",
            str(cfg.get("integration_id") or "youtube"),
            connection,
            "/youtube/v3/" + path,
            params=params,
        )[2]
    except (Exception, SystemExit):
        return None
    return body if isinstance(body, dict) else None


def youtube_analytics(niche: Path, video_id: str) -> tuple[float | None, float | None]:
    """Average view duration for our own video. Empty when Analytics is not authorized."""
    load_project_env(niche)
    local = share.load_connections(niche)
    cfg = local.get("youtube") if isinstance(local.get("youtube"), dict) else {}
    connection = str(cfg.get("connection_id") or "").strip()
    if not connection or not re.fullmatch(r"[\w-]{11}", video_id):
        return None, None
    try:
        body = share.nango_client().proxy(
            "GET",
            str(cfg.get("integration_id") or "youtube"),
            connection,
            "/youtubeanalytics/v2/reports",
            params={
                "ids": "channel==MINE",
                "startDate": "2006-01-01",
                "endDate": datetime.now(timezone.utc).date().isoformat(),
                "metrics": "averageViewDuration,averageViewPercentage",
                "filters": f"video=={video_id}",
            },
        )[2]
    except (Exception, SystemExit):
        return None, None
    return strategies.watch_pair(body)


def parse_terms(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    lane = ""
    on_lane: list[str] = []
    terms: list[str] = []
    retired: list[str] = []
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        if line.startswith("- Lane:"):
            lane = line.split(":", 1)[1].strip()
        elif line.startswith("- On lane:"):
            body = line.split(":", 1)[1].strip()
            on_lane = [w.strip().lower() for w in re.split(r"[,/]| or ", body) if w.strip()]
        elif section in {"terms", "seed terms", "active terms"} or section.startswith("seed") or section.startswith("active"):
            if line.startswith("- `") and "`" in line[3:]:
                terms.append(line.split("`")[1].strip())
        elif section.startswith("retired"):
            if line.startswith("- `") and "`" in line[3:]:
                retired.append(line.split("`")[1].strip())
    # de-dupe, keep order
    seen: set[str] = set()
    ordered: list[str] = []
    for term in terms:
        if term and term not in seen and term not in retired:
            seen.add(term)
            ordered.append(term)
    return {"lane": lane, "on_lane": on_lane, "terms": ordered, "retired": retired, "raw": text}


def on_lane_match(title: str, description: str, words: list[str]) -> bool:
    blob = f"{title} {description}".lower()
    return any(w and w.lower() in blob for w in words)


def mark_render(frac: float, label: str) -> None:
    lo = float(RENDER["lo"])
    hi = float(RENDER["hi"])
    RENDER["on"] = True
    RENDER["label"] = label
    RENDER["pct"] = max(0, min(100, int(round((lo + (hi - lo) * frac) * 100))))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def source_path(niche: Path, youtube_id: str) -> Path:
    return niche / "sources" / f"{youtube_id}.mp4"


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


def download_source(url: str, dest: Path, span: tuple[float, float] | None = None) -> bool:
    """Download url to dest. A span downloads only that time range.

    An .m4a dest is audio. Anything else is an AVC mp4 at 720p or smaller.
    While a render is on, the meter label tracks yt-dlp's own percent.
    """
    RENDER["err"] = ""
    ytdlp = ytdlp_bin()
    if not ytdlp:
        RENDER["err"] = "yt-dlp missing"
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ytdlp, "--no-playlist", "--newline", "--no-warnings"]
    if span:
        cmd += ["--download-sections", f"*{max(0.0, span[0]):.3f}-{max(span[0], span[1]):.3f}"]
    if dest.suffix.lower() == ".m4a":
        cmd += ["-f", "ba[ext=m4a]/ba/b", "-o", str(dest)]
    else:
        cmd += [
            "-f", "bv*[height<=720][vcodec^=avc1][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b",
            "--merge-output-format", "mp4",
            "--write-info-json",
            "-o", str(dest),
        ]
    cmd.append(url)
    base = re.sub(r"\s+\d+%$", "", str(RENDER["label"] or "🎬 downloading"))
    span_s = (span[1] - span[0]) if span else 0.0
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except OSError as exc:
        RENDER["err"] = str(exc).strip().splitlines()[-1][:240]
        return False
    assert proc.stdout is not None
    for line in proc.stdout:
        shown = line if line.endswith("\n") else line + "\n"
        sys.stderr.write(shown)
        if "403" in shown or "Forbidden" in shown or "No such file" in shown:
            RENDER["err"] = shown.strip()[:240]
        elif shown.strip().startswith("ERROR") and "403" not in RENDER["err"] and "Forbidden" not in RENDER["err"]:
            RENDER["err"] = shown.strip()[:240]
        found = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
        clock = re.search(r"time=(\d+):(\d\d):(\d\d(?:\.\d+)?)", line)
        got = None
        if found:
            got = float(found.group(1))
        elif clock and span_s > 0:
            got = 100.0 * (
                int(clock.group(1)) * 3600 + int(clock.group(2)) * 60 + float(clock.group(3))
            ) / span_s
        if got is not None and RENDER["on"]:
            got = max(0.0, min(100.0, got))
            mark_render(0.04 + 0.08 * (got / 100.0), f"{base} {int(got)}%")
    if proc.wait() != 0 or not dest.is_file():
        if not RENDER["err"]:
            RENDER["err"] = "download missing"
        return False
    return True


def take_face(niche: Path, dest: Path) -> bool:
    """Download a short YouTube clip that shows a face. Fall back to a video already in the niche."""
    for row in search_youtube("close up person talking to camera", 6):
        found = re.search(r"([\w-]{11})", str(row.get("id") or "")) or re.search(
            r"([\w-]{11})", str(row.get("url") or "")
        )
        if not found:
            continue
        if dest.exists():
            dest.unlink()
        if not download_source(f"https://www.youtube.com/watch?v={found.group(1)}", dest, (0.0, 15.0)):
            continue
        if shorts.clip_has_face(dest):
            print(f"face b-roll {found.group(1)}")
            return True
        dest.unlink(missing_ok=True)
    local = [
        path for path in niche.rglob("*.mp4")
        if path.is_file() and ".qa-" not in path.name and path.stat().st_size > 80_000
    ]
    local.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    for path in local[:8]:
        if not shorts.clip_has_face(path, 1.0):
            continue
        proc = subprocess.run(
            ["ffmpeg", "-y", "-ss", "1", "-t", "15", "-i", str(path), "-an", *shorts.video_encoder(), str(dest)],
            capture_output=True,
        )
        if proc.returncode == 0 and dest.is_file():
            print(f"face b-roll from {path.name}")
            return True
    return False


def search_youtube(term: str, limit: int = 8) -> list[dict[str, Any]]:
    ytdlp = ytdlp_bin()
    if not ytdlp:
        return []
    try:
        raw = subprocess.check_output(
            [
                ytdlp, f"ytsearch{limit}:{term}",
                "--dump-json", "--flat-playlist", "--no-download",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError:
        return []
    rows: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def youtube_stats(urls: list[str]) -> list[dict[str, Any]]:
    """Live view, like, and comment counts. Empty when a video cannot be read."""
    ytdlp = ytdlp_bin()
    if not ytdlp or not urls:
        return []
    try:
        proc = subprocess.run(
            [
                ytdlp, "--skip-download", "--no-warnings", "--ignore-errors",
                "--print",
                "%(id)s\x1f%(view_count)s\x1f%(like_count)s\x1f%(comment_count)s\x1f%(upload_date)s\x1f%(duration)s\x1f%(title)s",
                *urls,
            ],
            text=True,
            capture_output=True,
            timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    found: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        parts = line.split("\x1f")
        if len(parts) < 7 or not re.fullmatch(r"[\w-]{11}", parts[0]):
            continue
        nums: list[int | None] = []
        for text in parts[1:4]:
            if text in ("", "NA", "None"):
                nums.append(None)
                continue
            try:
                nums.append(int(float(text)))
            except ValueError:
                nums.append(None)
        uploaded = "" if parts[4] in ("", "NA", "None") else parts[4]
        try:
            duration = float(parts[5]) if parts[5] not in ("", "NA", "None") else None
        except ValueError:
            duration = None
        found.append({
            "id": parts[0],
            "views": nums[0],
            "likes": nums[1],
            "comments": nums[2],
            "uploaded": uploaded,
            "duration": duration,
            "title": "\x1f".join(parts[6:]),
        })
    return found


def suggest_sources(conn: sqlite3.Connection, niche: Path, limit: int = 8) -> dict[str, Any]:
    """Recent high-view videos on the same subjects as this niche's best shorts."""
    cached = SUGGEST_CACHE.get(niche.name)
    if cached:
        then = parse_time(cached[0])
        if then and datetime.now(timezone.utc) - then < timedelta(minutes=20):
            return cached[1]
    posts = conn.execute(
        """
        SELECT p.id AS post_id, p.platform_id, p.url, p.posted_at, s.post_title,
               src.youtube_id, src.title, src.term
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ? AND p.platform = 'youtube' AND p.platform_id IS NOT NULL
        ORDER BY p.posted_at DESC
        LIMIT 15
        """,
        (niche.name,),
    ).fetchall()
    if not posts:
        payload = {
            "ok": True,
            "items": [],
            "based_on": [],
            "note": "No YouTube shorts posted yet, so there is nothing to match.",
        }
        SUGGEST_CACHE[niche.name] = (utc_now(), payload)
        return payload
    if not ytdlp_bin():
        return {
            "ok": True,
            "items": [],
            "based_on": [],
            "note": "yt-dlp is not on this Mac, so live view counts could not be read.",
        }
    live = {
        item["id"]: item
        for item in youtube_stats([
            f"https://www.youtube.com/watch?v={row['platform_id']}" for row in posts
        ])
    }
    ranked: list[dict[str, Any]] = []
    for row in posts:
        stat = live.get(row["platform_id"]) or {}
        views = stat.get("views")
        if views is not None:
            conn.execute(
                """
                INSERT INTO reads (post_id, read_at, views, likes, comments, shares, stuck)
                VALUES (?, ?, ?, ?, ?, NULL, 0)
                """,
                (row["post_id"], utc_now(), views, stat.get("likes"), stat.get("comments")),
            )
        ranked.append({
            "views": -1 if views is None else int(views),
            "source_id": row["youtube_id"],
            "source_title": row["title"] or row["youtube_id"],
            "source_url": f"https://www.youtube.com/watch?v={row['youtube_id']}",
            "short_title": row["post_title"] or row["title"] or row["platform_id"],
            "short_url": row["url"] or f"https://www.youtube.com/watch?v={row['platform_id']}",
            "short_views": views,
        })
    conn.commit()
    ranked.sort(key=lambda item: item["views"], reverse=True)
    queries: list[str] = []
    seen_sources: list[str] = []
    for item in ranked:
        if item["source_id"] in seen_sources:
            continue
        seen_sources.append(item["source_id"])
        if item["source_title"] not in queries:
            queries.append(item["source_title"])
        if len(seen_sources) >= 2:
            break
    known = {
        row["youtube_id"]
        for row in conn.execute("SELECT youtube_id FROM sources WHERE niche = ?", (niche.name,))
    }
    known.update(row["platform_id"] for row in posts)
    stops = {"the", "of", "and", "for", "with", "from", "that", "this", "into", "your", "are", "was", "one"}
    per_query: list[list[dict[str, Any]]] = []
    answered = 0
    for query in queries:
        url = "https://www.youtube.com/results?" + urllib.parse.urlencode({
            "search_query": query,
            "sp": "EgIIBA==",
        })
        try:
            raw = subprocess.check_output(
                [
                    ytdlp_bin() or "", "--flat-playlist", "--dump-single-json",
                    "--playlist-end", "15", "--no-warnings", url,
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=45,
            )
            data = json.loads(raw)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
            per_query.append([])
            continue
        answered += 1
        words = {
            word for word in re.findall(r"[a-z0-9]+", query.lower())
            if len(word) > 2 and word not in stops
        }
        hits: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for entry in data.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            vid = str(entry.get("id") or "")
            if not re.fullmatch(r"[\w-]{11}", vid) or vid in known or vid in seen_ids:
                continue
            title = str(entry.get("title") or vid)
            if words and not words & set(re.findall(r"[a-z0-9]+", title.lower())):
                continue
            try:
                duration = float(entry.get("duration"))
            except (TypeError, ValueError):
                continue
            if duration < 60 or duration > 4 * 3600:
                continue
            try:
                views = int(entry.get("view_count"))
            except (TypeError, ValueError):
                views = -1
            seen_ids.add(vid)
            hits.append({"id": vid, "views": views, "title": title, "because": query})
        hits.sort(key=lambda item: item["views"], reverse=True)
        per_query.append(hits)
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for hits, quota in zip(per_query, (6, 6)):
        took = 0
        for item in hits:
            if item["id"] in seen:
                continue
            ordered.append(item)
            seen.add(item["id"])
            took += 1
            if took >= quota:
                break
    hydrated = {
        item["id"]: item
        for item in youtube_stats([f"https://www.youtube.com/watch?v={item['id']}" for item in ordered])
    }
    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y%m%d")
    items: list[dict[str, Any]] = []
    for item in ordered:
        stat = hydrated.get(item["id"])
        if not stat:
            continue
        uploaded = str(stat.get("uploaded") or "")
        if not uploaded or uploaded < cutoff:
            continue
        try:
            duration = float(stat.get("duration"))
        except (TypeError, ValueError):
            duration = 0
        if duration < 60 or duration > 4 * 3600:
            continue
        views = stat.get("views")
        if views is None:
            continue
        shown = str(stat.get("title") or item["title"])
        words = {
            word for word in re.findall(r"[a-z0-9]+", str(item["because"]).lower())
            if len(word) > 2 and word not in stops
        }
        if words and not words & set(re.findall(r"[a-z0-9]+", shown.lower())):
            continue
        likes = stat.get("likes")
        comments = stat.get("comments")
        engagement = None
        if int(views) > 0 and (likes is not None or comments is not None):
            engagement = round(((likes or 0) + (comments or 0)) / int(views), 4)
        uploaded_iso = f"{uploaded[0:4]}-{uploaded[4:6]}-{uploaded[6:8]}" if len(uploaded) == 8 else uploaded
        room = 5 if not queries or item["because"] == queries[0] else 3
        if sum(1 for row in items if row["because"] == item["because"]) >= room:
            continue
        items.append({
            "id": item["id"],
            "url": f"https://www.youtube.com/watch?v={item['id']}",
            "title": shown,
            "views": int(views),
            "likes": likes,
            "comments": comments,
            "engagement": engagement,
            "uploaded": uploaded_iso,
            "because": item["because"],
        })
        if len(items) >= limit:
            break
    based: list[dict[str, Any]] = []
    for item in ranked:
        if any(row["source_id"] == item["source_id"] for row in based):
            continue
        based.append({
            "source_id": item["source_id"],
            "source_title": item["source_title"],
            "source_url": item["source_url"],
            "short_title": item["short_title"],
            "short_url": item["short_url"],
            "short_views": item["short_views"],
        })
        if len(based) >= 2:
            break
    top = based[0] if based else None
    if top and top["short_views"] is not None:
        note = f"Top short has {int(top['short_views'])} views, cut from {top['source_title']}."
    elif top:
        note = f"Posted shorts have no view count yet. Matching {top['source_title']}."
    else:
        note = ""
    if not items and not answered:
        note = (note + " " if note else "") + "YouTube search did not answer."
    elif not items:
        note = (note + " " if note else "") + "No last-30-day videos with a view count matched that."
    payload = {"ok": True, "items": items, "based_on": based, "note": note.strip()}
    if answered or items:
        SUGGEST_CACHE[niche.name] = (utc_now(), payload)
    return payload


def choose_layout(conn: sqlite3.Connection, niche: str) -> tuple[str, str]:
    ready: dict[str, list[float]] = {name: [] for name in LAYOUTS}
    for row in conn.execute(
        """
        SELECT s.layout, r.views, r.likes, p.posted_at, r.read_at
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        JOIN reads r ON r.post_id = p.id
        WHERE src.niche = ? AND p.platform = 'youtube'
          AND r.views IS NOT NULL AND r.likes IS NOT NULL
        """,
        (niche,),
    ):
        posted = parse_time(row["posted_at"])
        read_at = parse_time(row["read_at"])
        if not posted or not read_at:
            continue
        if read_at - posted < timedelta(hours=24):
            continue
        views = int(row["views"] or 0)
        likes = int(row["likes"] or 0)
        if views <= 0:
            continue
        ready[row["layout"]].append(likes / views)
    if any(len(ready[name]) < 4 for name in LAYOUTS):
        counts = {
            name: conn.execute(
                """
                SELECT COUNT(*) FROM posts p
                JOIN shorts s ON s.id = p.short_id
                JOIN sources src ON src.id = s.source_id
                WHERE src.niche = ? AND s.layout = ?
                """,
                (niche, name),
            ).fetchone()[0]
            for name in LAYOUTS
        }
        layout = min(LAYOUTS, key=lambda name: (counts[name], LAYOUTS.index(name)))
        return layout, f"rotate to {layout} until each arm has 4 posts with a 24h read"
    medians = {
        name: sorted(vals)[len(vals) // 2]
        for name, vals in ready.items()
        if vals
    }
    layout = max(medians, key=lambda name: medians[name])
    return layout, f"pick {layout} with median likes/views {medians[layout]:.4f}"


def active_effect_slugs(conn: sqlite3.Connection, niche: str) -> list[str]:
    ensure_niche_effects(conn, niche)
    rows = conn.execute(
        """
        SELECT slug FROM niche_effects
        WHERE niche = ? AND pool = 'active'
        ORDER BY CASE WHEN slug = 'none' THEN 0 ELSE 1 END, slug
        """,
        (niche,),
    ).fetchall()
    return [row["slug"] for row in rows]


def effect_ratio_samples(conn: sqlite3.Connection, niche: str) -> dict[str, list[float]]:
    ready: dict[str, list[float]] = {}
    for row in conn.execute(
        """
        SELECT COALESCE(s.effect, 'none') AS effect, r.views, r.likes, p.posted_at, r.read_at
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        JOIN reads r ON r.post_id = p.id
        WHERE src.niche = ? AND p.platform = 'youtube'
          AND r.views IS NOT NULL AND r.likes IS NOT NULL
        """,
        (niche,),
    ):
        posted = parse_time(row["posted_at"])
        read_at = parse_time(row["read_at"])
        if not posted or not read_at:
            continue
        if read_at - posted < timedelta(hours=24):
            continue
        views = int(row["views"] or 0)
        likes = int(row["likes"] or 0)
        if views <= 0:
            continue
        ready.setdefault(row["effect"], []).append(likes / views)
    return ready


def choose_effect(
    conn: sqlite3.Connection,
    niche: str,
    plan: Any | None = None,
) -> tuple[str, str]:
    active = active_effect_slugs(conn, niche)
    if not active:
        return fxcat.CONTROL_SLUG, "no active effects; use none"
    skip_note = ""
    candidates = list(active)
    is_jump = False
    if plan is not None:
        mode = getattr(plan, "mode", None)
        reason_txt = str(getattr(plan, "reason", "") or "")
        is_jump = mode == "jump" or "jumps" in reason_txt
    if is_jump:
        blocked = [s for s in candidates if s in fxcat.JUMP_SKIP_SLUGS]
        if blocked:
            candidates = [s for s in candidates if s not in fxcat.JUMP_SKIP_SLUGS]
            skip_note = f"; skip {','.join(blocked)} on jump framing"
            if not candidates:
                return fxcat.CONTROL_SLUG, f"only jump-incompatible effects active; use none{skip_note}"
    ready = effect_ratio_samples(conn, niche)
    if any(len(ready.get(name, [])) < EFFECT_MIN_SAMPLES for name in candidates):
        counts = {
            name: conn.execute(
                """
                SELECT COUNT(*) FROM posts p
                JOIN shorts s ON s.id = p.short_id
                JOIN sources src ON src.id = s.source_id
                WHERE src.niche = ? AND COALESCE(s.effect, 'none') = ?
                """,
                (niche, name),
            ).fetchone()[0]
            for name in candidates
        }
        effect = min(candidates, key=lambda name: (counts[name], candidates.index(name)))
        return effect, f"rotate to {effect} until each active effect has {EFFECT_MIN_SAMPLES} posts with a 24h read{skip_note}"
    medians = {
        name: sorted(ready[name])[len(ready[name]) // 2]
        for name in candidates
        if ready.get(name)
    }
    if not medians:
        return candidates[0], f"pick {candidates[0]} (no scored samples yet){skip_note}"
    effect = max(medians, key=lambda name: medians[name])
    return effect, f"pick {effect} with median likes/views {medians[effect]:.4f}{skip_note}"


def subject_for_window(words: list[dict], start: float, end: float, max_chars: int = 280) -> str:
    parts = [
        str(w.get("text") or "").strip()
        for w in words
        if float(w.get("end") or 0) > start and float(w.get("start") or 0) < end
    ]
    text = " ".join(p for p in parts if p).strip()
    text = re.sub(r"\s+", " ", text)
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def next_term(conn: sqlite3.Connection, niche: str, terms: list[str]) -> str:
    if not terms:
        return ""
    used = {
        row["term"]: row["c"]
        for row in conn.execute(
            "SELECT term, COUNT(*) AS c FROM sources WHERE niche = ? AND term IS NOT NULL GROUP BY term",
            (niche,),
        )
    }
    return min(terms, key=lambda t: (used.get(t, 0), terms.index(t)))


def pause_active(conn: sqlite3.Connection, niche: str) -> bool:
    now = utc_now()
    row = conn.execute(
        """
        SELECT until_at FROM pauses
        WHERE niche = ? AND platform = 'youtube' AND until_at > ?
        ORDER BY until_at DESC LIMIT 1
        """,
        (niche, now),
    ).fetchone()
    return bool(row)


def update_stuck_and_pause(conn: sqlite3.Connection, niche: str) -> None:
    now = datetime.now(timezone.utc)
    for row in conn.execute(
        """
        SELECT p.id AS post_id, p.posted_at, r.id AS read_id, r.views, r.read_at
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        JOIN reads r ON r.id = (
            SELECT id FROM reads WHERE post_id = p.id ORDER BY read_at DESC LIMIT 1
        )
        WHERE src.niche = ? AND p.platform = 'youtube'
        """,
        (niche,),
    ):
        posted = parse_time(row["posted_at"])
        if not posted or now - posted < timedelta(hours=1):
            continue
        if row["views"] is None:
            continue
        stuck = 1 if int(row["views"]) < 20 else 0
        conn.execute("UPDATE reads SET stuck = ? WHERE id = ?", (stuck, row["read_id"]))
    recent = conn.execute(
        """
        SELECT r.stuck FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        JOIN reads r ON r.id = (
            SELECT id FROM reads WHERE post_id = p.id ORDER BY read_at DESC LIMIT 1
        )
        WHERE src.niche = ? AND p.platform = 'youtube'
        ORDER BY p.posted_at DESC LIMIT 2
        """,
        (niche,),
    ).fetchall()
    if len(recent) == 2 and all(int(r["stuck"] or 0) == 1 for r in recent):
        until = (now + timedelta(hours=24)).replace(microsecond=0).isoformat()
        conn.execute(
            "INSERT INTO pauses (niche, platform, until_at, reason) VALUES (?, 'youtube', ?, ?)",
            (niche, until, "two stuck youtube posts in a row"),
        )
    conn.commit()


def read_stats(conn: sqlite3.Connection, niche: Path) -> int:
    count = 0
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=6)).replace(microsecond=0).isoformat()
    rows = conn.execute(
        """
        SELECT p.id, p.platform_id FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ? AND p.platform = 'youtube' AND p.platform_id IS NOT NULL
          AND (
            NOT EXISTS (SELECT 1 FROM reads r WHERE r.post_id = p.id)
            OR (SELECT MAX(read_at) FROM reads r WHERE r.post_id = p.id) < ?
          )
        """,
        (niche.name, cutoff),
    ).fetchall()
    for row in rows:
        data = youtube_api(niche, "videos", {"part": "statistics", "id": row["platform_id"]})
        if not data or not data.get("items"):
            continue
        stats = (data["items"][0].get("statistics") or {})
        views = int(stats["viewCount"]) if "viewCount" in stats else None
        likes = int(stats["likeCount"]) if "likeCount" in stats else None
        comments = int(stats["commentCount"]) if "commentCount" in stats else None
        watch_sec, watch_pct = youtube_analytics(niche, str(row["platform_id"]))
        conn.execute(
            """
            INSERT INTO reads (
                post_id, read_at, views, likes, comments, shares, stuck, avg_view_sec, avg_view_pct
            )
            VALUES (?, ?, ?, ?, ?, NULL, 0, ?, ?)
            """,
            (row["id"], utc_now(), views, likes, comments, watch_sec, watch_pct),
        )
        count += 1
    conn.commit()
    return count


def find_support(niche: Path, main_id: str, _on_lane: list[str]) -> Path | None:
    """Fractal or sacred still. Another lecture would be a second talking head."""
    return shorts.pick_art(f"{niche.name}-{main_id}")


def seed_existing_source(conn: sqlite3.Connection, niche: Path) -> int | None:
    sources = niche / "sources"
    if not sources.is_dir():
        return None
    for path in sorted(sources.glob("*.mp4")):
        youtube_id = path.stem
        row = conn.execute(
            "SELECT id, status FROM sources WHERE niche = ? AND youtube_id = ?",
            (niche.name, youtube_id),
        ).fetchone()
        if row:
            continue
        title = youtube_id
        info = path.with_suffix(".info.json")
        if not info.is_file():
            alt = Path(str(path) + ".info.json")
            info = alt if alt.is_file() else info
        if info.is_file():
            try:
                title = str(json.loads(info.read_text(encoding="utf-8")).get("title") or title)
            except json.JSONDecodeError:
                pass
        dur = shorts.probe_duration(path)
        cur = conn.execute(
            """
            INSERT INTO sources (niche, youtube_id, url, title, duration_sec, term, status, found_at, shorts_max)
            VALUES (?, ?, ?, ?, ?, ?, 'new', ?, 3)
            """,
            (
                niche.name,
                youtube_id,
                f"https://www.youtube.com/watch?v={youtube_id}",
                title,
                dur,
                "local-seed",
                utc_now(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    return None


def scout_source(
    conn: sqlite3.Connection,
    niche: Path,
    terms_doc: dict[str, Any],
    only_id: int | None = None,
) -> int | None:
    if only_id:
        queued = conn.execute(
            """
            SELECT id, youtube_id, title, shorts_max, duration_sec, status FROM sources
            WHERE id = ? AND niche = ?
            """,
            (only_id, niche.name),
        ).fetchall()
    else:
        queued = conn.execute(
            """
            SELECT id, youtube_id, title, shorts_max, duration_sec, status FROM sources
            WHERE niche = ? AND status IN ('new', 'download_failed')
            ORDER BY CASE WHEN source_pos IS NULL THEN 1 ELSE 0 END, source_pos, found_at, id
            """,
            (niche.name,),
        ).fetchall()
    for waiting in queued:
        cap = int(waiting["shorts_max"] or 3)
        if source_made(conn, int(waiting["id"])) >= cap:
            conn.execute("UPDATE sources SET status = 'capped' WHERE id = ?", (int(waiting["id"]),))
            conn.commit()
            continue
        dest = source_path(niche, waiting["youtube_id"])
        if not only_id and waiting["status"] == "download_failed" and not dest.is_file():
            continue
        if not dest.is_file():
            title = waiting["title"] or waiting["youtube_id"]
            watch = f"https://www.youtube.com/watch?v={waiting['youtube_id']}"
            duration = waiting["duration_sec"]
            info = dest.with_suffix(".info.json")
            if not info.is_file():
                alt = Path(str(dest) + ".info.json")
                info = alt if alt.is_file() else info
            if info.is_file():
                try:
                    duration = json.loads(info.read_text(encoding="utf-8")).get("duration") or duration
                except json.JSONDecodeError:
                    pass
            # A full audiobook is hours long. cut_one pulls a short span of it.
            if duration and float(duration) <= 30 * 60:
                if RENDER["on"]:
                    mark_render(0.04, f"🎬 {title} · downloading")
                if not download_source(watch, dest):
                    conn.execute(
                        "UPDATE sources SET status = 'download_failed' WHERE id = ?",
                        (int(waiting["id"]),),
                    )
                    conn.commit()
                    continue
            if dest.is_file():
                info = dest.with_suffix(".info.json")
                if not info.is_file():
                    alt = Path(str(dest) + ".info.json")
                    info = alt if alt.is_file() else info
                if info.is_file():
                    try:
                        title = str(json.loads(info.read_text(encoding="utf-8")).get("title") or title)
                    except json.JSONDecodeError:
                        pass
                conn.execute(
                    "UPDATE sources SET title = ?, duration_sec = ?, status = 'new' WHERE id = ?",
                    (title, shorts.probe_duration(dest), int(waiting["id"])),
                )
                conn.commit()
        return int(waiting["id"])
    if only_id:
        return None
    existing = seed_existing_source(conn, niche)
    if existing:
        return existing
    term = next_term(conn, niche.name, terms_doc["terms"])
    if not term:
        return None
    known = {
        row["youtube_id"]
        for row in conn.execute("SELECT youtube_id FROM sources WHERE niche = ?", (niche.name,))
    }
    picked = None
    for item in search_youtube(term):
        vid = str(item.get("id") or item.get("url") or "")
        m = re.search(r"([\w-]{11})$", vid) or re.search(r"(?:v=|youtu\.be/)([\w-]{11})", str(item.get("url") or ""))
        youtube_id = m.group(1) if m else (vid if re.fullmatch(r"[\w-]{11}", vid) else "")
        if not youtube_id or youtube_id in known:
            continue
        title = str(item.get("title") or "")
        desc = str(item.get("description") or "")
        duration = float(item.get("duration") or 0)
        if duration and (duration < 60 or duration > 4 * 3600):
            continue
        if not on_lane_match(title, desc, terms_doc["on_lane"]):
            continue
        picked = {
            "youtube_id": youtube_id,
            "url": f"https://www.youtube.com/watch?v={youtube_id}",
            "title": title,
            "duration": duration or None,
            "term": term,
        }
        break
    if not picked:
        row = conn.execute(
            "SELECT misses FROM term_misses WHERE niche = ? AND term = ?",
            (niche.name, term),
        ).fetchone()
        misses = int(row["misses"]) + 1 if row else 1
        conn.execute(
            """
            INSERT INTO term_misses (niche, term, misses) VALUES (?, ?, ?)
            ON CONFLICT(niche, term) DO UPDATE SET misses = excluded.misses
            """,
            (niche.name, term, misses),
        )
        conn.commit()
        if misses >= 3:
            retire_term(niche / "search-terms.md", term, misses)
        return None
    conn.execute(
        """
        INSERT INTO term_misses (niche, term, misses) VALUES (?, ?, 0)
        ON CONFLICT(niche, term) DO UPDATE SET misses = 0
        """,
        (niche.name, term),
    )
    dest = source_path(niche, picked["youtube_id"])
    long = not picked["duration"] or float(picked["duration"]) > 30 * 60
    ok = dest.is_file() or long or download_source(picked["url"], dest)
    status = "new" if ok else "download_failed"
    if ok and dest.is_file() and not picked["duration"]:
        picked["duration"] = shorts.probe_duration(dest)
    cur = conn.execute(
        """
        INSERT INTO sources (niche, youtube_id, url, title, duration_sec, term, status, found_at, shorts_max)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 3)
        """,
        (
            niche.name,
            picked["youtube_id"],
            picked["url"],
            picked["title"],
            picked["duration"],
            picked["term"],
            status,
            utc_now(),
        ),
    )
    conn.commit()
    if status != "new":
        return None
    return int(cur.lastrowid)


def retire_term(path: Path, term: str, misses: int) -> None:
    text = path.read_text(encoding="utf-8")
    line = f"- `{term}`"
    if line not in text and f"- `{term}`" not in text:
        return
    text = text.replace(f"- `{term}`\n", "").replace(f"- `{term}`", "")
    stamp = datetime.now(timezone.utc).date().isoformat()
    note = f"\n- `{term}` — retired {stamp} after {misses} empty on-lane searches\n"
    if "## Retired" in text:
        text = text.replace("## Retired", "## Retired" + note, 1)
    else:
        text += "\n## Retired\n" + note
    path.write_text(text, encoding="utf-8")


def apply_niche_style(niche: Path) -> None:
    from render_style import resolve

    cfg = json.loads((niche / "config.json").read_text(encoding="utf-8"))
    shorts.STYLE.clear()
    shorts.STYLE.update(resolve(cfg))


def cut_one(
    conn: sqlite3.Connection,
    niche: Path,
    source_id: int,
    layout: str,
    on_lane: list[str],
    start_at: float | None = None,
    end_at: float | None = None,
    hook_kind: str | None = None,
) -> tuple[int | None, str, str]:
    """Cut one short. Returns (short_id, effect, effect_reason)."""
    src = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
    if not src:
        return None, fxcat.CONTROL_SLUG, "no source"
    video = source_path(niche, src["youtube_id"])
    title = src["title"] or src["youtube_id"]
    RENDER["title"] = title
    watch = src["url"] or f"https://www.youtube.com/watch?v={src['youtube_id']}"
    heard = video
    if not video.is_file():
        heard = video.with_suffix(".m4a")
        if not heard.is_file():
            if RENDER["on"]:
                mark_render(0.04, f"🎬 {title} · downloading")
            if not download_source(watch, heard, (0.0, 600.0)):
                err = RENDER["err"] or "download missing"
                if not any(bit in err for bit in ("Unable to download API page", "urlopen error", "CERTIFICATE", "timed out", "Temporary failure", "403", "Forbidden", "No such file")):
                    conn.execute("UPDATE sources SET status = 'download_failed' WHERE id = ?", (source_id,))
                    conn.commit()
                return None, fxcat.CONTROL_SLUG, err
    apply_niche_style(niche)
    ensure_niche_effects(conn, niche.name)
    ensure_niche_hooks(conn, niche.name)
    if RENDER["on"]:
        mark_render(0.12, f"🎬 {title} · transcribing")
    payload = shorts.transcribe_hf(heard)
    words = payload.get("words") or []
    windows = shorts.windows_from_transcript(payload, float(src["duration_sec"] or shorts.probe_duration(heard)))
    spans = [
        (float(r["start_sec"]), float(r["end_sec"]))
        for r in conn.execute(
            "SELECT start_sec, end_sec FROM shorts WHERE source_id = ? AND layout = ?",
            (source_id, layout),
        )
    ]
    if start_at is not None and end_at is not None:
        chosen = (float(start_at), float(end_at))
    else:
        chosen, why = clip_pick.best(conn, niche, src, words, windows, spans)
        if chosen is None and why == "rank failed":
            return None, fxcat.CONTROL_SLUG, "rank failed"
    if not chosen:
        conn.execute("UPDATE sources SET status = 'cut' WHERE id = ?", (source_id,))
        conn.commit()
        return None, fxcat.CONTROL_SLUG, "no gripped window"
    start, end = chosen
    kept = (start, end)
    cues = shorts.group_words(words, max_words=int(shorts.STYLE.get("words") or 3))
    section_cues = [c for c in cues if c["end"] > start and c["start"] < end]
    subject = subject_for_window(words, start, end)
    support = find_support(niche, src["youtube_id"], on_lane)
    title_slug = shorts.slug(src["title"] or src["youtube_id"]) or src["youtube_id"]
    out_dir = niche / title_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    n = conn.execute("SELECT COUNT(*) FROM shorts WHERE source_id = ?", (source_id,)).fetchone()[0] + 1
    for path in out_dir.glob(f"{title_slug}-s*.mp4"):
        found = re.search(r"-s(\d+)", path.name)
        if found:
            n = max(n, int(found.group(1)) + 1)
    effect = fxcat.CONTROL_SLUG
    effect_reason = "none"
    strategy_slug = ""
    strategy_note = ""
    hook_key = ""
    with tempfile.TemporaryDirectory(prefix="ceo-") as td:
        work = Path(td)
        try:
            if not source_path(niche, src["youtube_id"]).is_file():
                if RENDER["on"]:
                    mark_render(0.04, f"🎬 {title} · downloading")
                origin = max(0.0, start - 1.0)
                span_path = work / "span.mp4"
                if not download_source(watch, span_path, (origin, end + 1.0)):
                    err = RENDER["err"] or "download missing"
                    if not any(bit in err for bit in ("Unable to download API page", "urlopen error", "CERTIFICATE", "timed out", "Temporary failure", "403", "Forbidden", "No such file")):
                        conn.execute("UPDATE sources SET status = 'download_failed' WHERE id = ?", (source_id,))
                        conn.commit()
                    return None, effect, err
                words = [
                    {**w, "start": float(w["start"]) - origin, "end": float(w["end"]) - origin}
                    for w in words
                ]
                cues = [
                    {**c, "start": float(c["start"]) - origin, "end": float(c["end"]) - origin}
                    for c in cues
                ]
                start -= origin
                end -= origin
                section_cues = [c for c in cues if c["end"] > start and c["start"] < end]
                video = span_path
            if RENDER["on"]:
                mark_render(0.28, f"🎬 {title} · planning")
            plan = shorts.plan_layout(
                video, start, end, layout, work, support=support, words=words,
            )
            hit = plan.stats.get("hit_rate")
            needs_face = plan.reason in ("no-samples", "few-faces", "no-samples-center") or (
                hit is not None and float(hit) < 0.28
            )
            if not needs_face and hit is None:
                needs_face = not shorts.clip_has_face(video, start, end - start)
            if needs_face:
                borrowed = work / "face-broll.mp4"
                if RENDER["on"]:
                    mark_render(0.30, f"🎬 {title} · finding a face")
                if not take_face(niche, borrowed):
                    return None, effect, "no face"
                plan = shorts.FramingPlan("face", "borrowed face", support=borrowed, stats={"hit_rate": 1})
            picture = work / "picture.mp4"
            if RENDER["on"]:
                shorts.on_encode = lambda frac, title=title: mark_render(
                    0.32 + 0.36 * frac, f"🎬 {title} · picture {int(frac * 100)}%"
                )
            shorts.render_picture(video, start, end, plan, work, picture, cues=section_cues)
            shorts.on_encode = None
            effect, effect_reason = choose_effect(conn, niche.name, plan)
            effected = work / "effected.mp4"
            preset = fxcat.preset_by_slug(effect) or {"params": {}}
            if RENDER["on"]:
                mark_render(0.70, f"🎬 {title} · effect")
            fxcat.apply(picture, effected, effect, dict(preset.get("params") or {}))
            rng = random.Random(f"{niche.name}-{start:.2f}-{subject[:40]}")
            kind, style, shape, hook_reason = choose_hook(conn, niche.name, rng)
            if hook_kind in hooks.KINDS:
                kind = hook_kind
                hook_reason = f"pass hook {kind}/{style}/{shape}"
            given: list[str] = []
            hit = conn.execute(
                """
                SELECT lines FROM clip_picks
                WHERE source_id = ? AND start_sec < ? AND end_sec > ?
                ORDER BY ABS((start_sec + end_sec) / 2 - ?)
                LIMIT 1
                """,
                (source_id, kept[1], kept[0], (kept[0] + kept[1]) / 2),
            ).fetchone()
            if hit and hit["lines"]:
                try:
                    given = hooks.lines_for(json.loads(hit["lines"]), kind)
                except json.JSONDecodeError:
                    given = []
            if not given:
                given = hooks.model_lines(subject_for_window(words, start, end, 4000), kind)
            words_hook, emphasis = hooks.phrase(subject, kind, rng, given)
            hook_key = f"{kind}/{style}/{shape}"
            dest = out_dir / f"{title_slug}-s{n:02d}-{layout}-{effect}-{kind}.mp4"
            if RENDER["on"]:
                shorts.on_encode = lambda frac, title=title: mark_render(
                    0.74 + 0.22 * frac, f"🎬 {title} · captions {int(frac * 100)}%"
                )
            shorts.composite_top(
                effected, section_cues, start, end, work, dest, layout=layout,
                plan=plan,
                video=video,
                hook={
                    "kind": kind,
                    "style": style,
                    "shape": shape,
                    "words": words_hook,
                    "emphasis": emphasis,
                },
            )
            packed_lines = {}
            if hit and hit["lines"]:
                try:
                    packed_lines = json.loads(hit["lines"])
                except json.JSONDecodeError:
                    packed_lines = {}
            try:
                thumbnails.make(
                    video, start, end, dest.with_suffix(".jpg"),
                    thumbnails.words_from(packed_lines if isinstance(packed_lines, dict) else {}, words_hook),
                    work,
                )
            except Exception as exc:
                print(f"thumbnail skipped: {exc}", file=sys.stderr)
            if plan.mode == "face" and plan.support is not None and plan.support.is_file():
                plan.support.unlink()
            try:
                strategy_slug, strategy_note = strategies.assign(conn, niche.name)
                if strategy_slug:
                    if RENDER["on"]:
                        mark_render(0.96, f"🎬 {title} · strategy")
                    burned, why = strategies.burn(
                        dest, strategies.template_dir(niche.name, strategy_slug),
                    )
                    if burned:
                        strategy_note = f"{strategy_note}; {why}"
                    else:
                        print(f"strategy left off {strategy_slug}: {why}")
                        strategy_note = f"{strategy_note}; left off: {why}"
                        strategy_slug = ""
            except Exception as exc:
                print(f"strategy skipped: {exc}", file=sys.stderr)
                strategy_slug = ""
                strategy_note = f"strategy skipped: {exc}"
        except Exception as exc:
            print(f"render failed: {exc}", file=sys.stderr)
            return None, effect, f"render failed: {exc}"
        finally:
            shorts.on_encode = None
        print(
            f"rendered {dest.name} {plan.summary()} effect={effect} hook={hook_key} "
            f"lines={' / '.join(words_hook)} "
            f"strategy={strategy_slug or 'current'} ({hook_reason}) "
            f"cues={len(section_cues)} subject_chars={len(subject)}"
        )
    frames = shorts.extract_qa_frames(dest, out_dir / f".qa-{dest.stem}")
    audio_n = shorts.audio_stream_count(dest)
    digest = sha256_file(dest)
    posts_n = conn.execute(
        """
        SELECT COUNT(*) FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ?
        """,
        (niche.name,),
    ).fetchone()[0]
    status = "awaiting_approval" if posts_n < 3 else "rendered"
    try:
        cur = conn.execute(
            """
            INSERT INTO shorts (
                source_id, layout, start_sec, end_sec, path, sha256, audio_streams,
                status, created_at, subject, effect, hook, strategy
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                layout,
                kept[0],
                kept[1],
                str(dest.relative_to(ROOT)),
                digest,
                audio_n,
                status,
                utc_now(),
                subject,
                effect,
                hook_key,
                strategy_slug or None,
            ),
        )
    except sqlite3.IntegrityError:
        return None, effect, "duplicate window already cut"
    short_id = int(cur.lastrowid)
    clip_pick.mark_cut(conn, source_id, kept[0], kept[1], short_id)
    more = clip_pick.pending(conn, source_id, spans + [(kept[0], kept[1])])
    cap = int(src["shorts_max"] or 3)
    made = source_made(conn, source_id)
    if made >= cap:
        next_status = "capped"
    elif more:
        next_status = "new"
    else:
        next_status = "cut"
    conn.execute(
        "UPDATE sources SET status = ? WHERE id = ?",
        (next_status, source_id),
    )
    conn.commit()
    others = conn.execute(
        """
        SELECT s.id FROM shorts s
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ? AND s.id != ? AND s.status != 'removed'
          AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.short_id = s.id)
        ORDER BY CASE WHEN s.queue_pos IS NULL THEN 1 ELSE 0 END, s.queue_pos, s.id
        """,
        (src["niche"], short_id),
    ).fetchall()
    conn.execute("UPDATE shorts SET queue_pos = 0 WHERE id = ?", (short_id,))
    for pos, row in enumerate(others, start=1):
        conn.execute("UPDATE shorts SET queue_pos = ? WHERE id = ?", (pos, int(row["id"])))
    conn.commit()
    if RENDER["on"]:
        mark_render(1.0, f"🎬 {title} · done")
    ensure_copy(conn, short_id)
    conn.execute(
        """
        INSERT INTO decisions (decided_at, niche, layout, term, reason, effect, strategy)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            utc_now(),
            niche.name,
            layout,
            None,
            strategy_note or "current render",
            effect,
            strategy_slug or None,
        ),
    )
    conn.commit()
    print("qa frames:", ", ".join(str(p.relative_to(ROOT)) for p in frames))
    print(f"audio streams: {audio_n}")
    return short_id, effect, effect_reason


def niche_for_short(conn: sqlite3.Connection, short_id: int) -> Path | None:
    row = conn.execute(
        """
        SELECT src.niche FROM shorts s
        JOIN sources src ON src.id = s.source_id
        WHERE s.id = ?
        """,
        (short_id,),
    ).fetchone()
    if not row:
        return None
    return resolve_niche(row["niche"])


def link_for(platform: str, platform_id: str | None, url: str | None = None, result: Any = None) -> str:
    pid = str(platform_id or "").strip()
    if platform == "youtube" and re.fullmatch(r"[\w-]{11}", pid):
        return f"https://www.youtube.com/watch?v={pid}"
    if isinstance(url, str) and url.startswith("http"):
        return url
    if isinstance(result, (dict, list)):
        for found in re.findall(r"https://[^\"\\\s]+", json.dumps(result)):
            host = found.lower()
            if platform == "pinterest" and "pinterest.com" not in host:
                continue
            if any(
                name in host
                for name in (
                    "youtube.com",
                    "youtu.be",
                    "tiktok.com",
                    "instagram.com",
                    "facebook.com",
                    "x.com",
                    "twitter.com",
                    "reddit.com",
                    "linkedin.com",
                    "pinterest.com",
                )
            ) and "upload" not in host and "nango" not in host:
                return found.rstrip(".,)")
    if platform == "pinterest" and pid.isdigit():
        return f"https://www.pinterest.com/pin/{pid}/"
    if platform == "x" and pid.isdigit():
        return f"https://x.com/i/web/status/{pid}"
    if platform == "facebook" and pid and " " not in pid:
        return f"https://www.facebook.com/{pid}"
    if platform == "instagram" and pid and not pid.isdigit():
        return f"https://www.instagram.com/reel/{pid}/"
    if platform == "linkedin" and pid.startswith("urn:"):
        return "https://www.linkedin.com/feed/update/" + urllib.parse.quote(pid, safe="") + "/"
    if platform == "tiktok":
        match = re.search(r"(\d{15,})", pid)
        if match and not pid.startswith("v_"):
            return f"https://www.tiktok.com/video/{match.group(1)}"
    if platform == "reddit" and isinstance(url, str) and url.startswith("http"):
        return url
    return ""


def repair_links(conn: sqlite3.Connection) -> None:
    for row in conn.execute("SELECT id, platform, platform_id, url FROM posts"):
        built = link_for(row["platform"], row["platform_id"], row["url"])
        if built and not str(row["url"] or "").startswith("http"):
            conn.execute("UPDATE posts SET url = ? WHERE id = ?", (built, row["id"]))
    conn.commit()


def refresh_tiktok_links(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        """
        SELECT p.id, p.platform_id, p.short_id, src.niche
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE p.platform = 'tiktok' AND (p.url IS NULL OR p.url = '')
        """
    ).fetchall()
    if not rows:
        return
    by_niche: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        by_niche.setdefault(row["niche"], []).append(row)
    for name, items in by_niche.items():
        niche = resolve_niche(name)
        if not niche:
            continue
        try:
            _required, client, local, _notes = publishable_destinations(conn, niche)
        except Exception:
            continue
        cfg = local.get("tiktok") if isinstance(local.get("tiktok"), dict) else None
        if client is None or not isinstance(cfg, dict) or not cfg.get("connection_id"):
            continue
        for item in items:
            try:
                _code, _headers, body = client.proxy(
                    "POST",
                    str(cfg.get("integration_id") or ""),
                    str(cfg["connection_id"]),
                    "/v2/post/publish/status/fetch/",
                    json_body={"publish_id": item["platform_id"]},
                )
            except Exception:
                continue
            data = body.get("data") if isinstance(body, dict) else None
            public_ids = []
            if isinstance(data, dict):
                public_ids = data.get("publicaly_available_post_id") or data.get("publicly_available_post_id") or []
            if isinstance(public_ids, list) and public_ids:
                url = f"https://www.tiktok.com/video/{public_ids[0]}"
                conn.execute(
                    "UPDATE posts SET url = ?, platform_id = ? WHERE id = ?",
                    (url, str(public_ids[0]), item["id"]),
                )
    conn.commit()


def taken_titles(conn: sqlite3.Connection, niche: str, short_id: int) -> list[str]:
    """Titles already on the queue or already posted. A new title may not match these."""
    return [
        row["post_title"]
        for row in conn.execute(
            """
            SELECT s.post_title
            FROM shorts s
            JOIN sources src ON src.id = s.source_id
            WHERE src.niche = ?
              AND s.id != ?
              AND s.status != 'removed'
              AND trim(COALESCE(s.post_title, '')) != ''
              AND (
                s.status IN ('rendered', 'awaiting_approval', 'failed', 'posted')
                OR EXISTS (SELECT 1 FROM posts p WHERE p.short_id = s.id)
              )
            """,
            (niche, short_id),
        )
    ]


def ensure_copy(conn: sqlite3.Connection, short_id: int, force: bool = False) -> None:
    row = conn.execute(
        """
        SELECT s.post_title, s.subject, s.start_sec, s.end_sec, src.title, src.niche, src.youtube_id
        FROM shorts s JOIN sources src ON src.id = s.source_id
        WHERE s.id = ?
        """,
        (short_id,),
    ).fetchone()
    kept_title = (row["post_title"] or "").strip() if row else ""
    if not row or (kept_title and not force):
        return
    spoken = row["subject"] or ""
    niche = resolve_niche(row["niche"])
    if niche:
        blob = Path(str(source_path(niche, row["youtube_id"]).with_suffix("")) + ".transcript.json")
        if blob.is_file():
            try:
                words = json.loads(blob.read_text(encoding="utf-8")).get("words") or []
            except json.JSONDecodeError:
                words = []
            if words:
                longer = subject_for_window(words, float(row["start_sec"]), float(row["end_sec"]), 4000)
                if longer:
                    spoken = longer
    title, description, tags = post_copy.write_copy(
        row["niche"],
        spoken,
        row["title"] or "",
        taken_titles(conn, row["niche"], short_id),
        short_id,
    )
    if force and kept_title and not kept_title.lower().startswith("the part about"):
        title = kept_title
    conn.execute(
        "UPDATE shorts SET post_title = ?, post_description = ?, post_tags = ? WHERE id = ?",
        (title, description, json.dumps(tags), short_id),
    )
    conn.commit()


def caption_for(conn: sqlite3.Connection, short_id: int, platform: str = "youtube") -> tuple[str, str, list[str]]:
    ensure_copy(conn, short_id)
    row = conn.execute(
        """
        SELECT s.*, src.title, src.youtube_id, src.niche, src.handle AS source_handle, src.site AS source_site
        FROM shorts s JOIN sources src ON src.id = s.source_id
        WHERE s.id = ?
        """,
        (short_id,),
    ).fetchone()
    prefix = os.environ.get("YOUTUBE_TITLE_PREFIX", "").strip()
    base = (row["post_title"] or row["title"] or row["youtube_id"] or "clip").strip()
    if platform == "youtube" and prefix and prefix not in base:
        title = f"{prefix} {base}".strip()
    else:
        title = base
    if platform == "youtube" and len(title) > 100:
        title = title[:97].rstrip() + "..."
    elif platform == "pinterest" and len(title) > 100:
        title = title[:97].rstrip() + "..."
    elif platform == "reddit" and len(title) > 300:
        title = title[:297].rstrip() + "..."
    disclaimer = os.environ.get("YOUTUBE_DISCLAIMER", "").strip() or share.DEFAULT_DISCLAIMER
    description = post_copy.fit(
        row["niche"],
        platform,
        title,
        (row["post_description"] or "").strip(),
        row["youtube_id"] or "",
        disclaimer,
        row["source_handle"] or "",
        row["source_site"] or "",
    )
    tags: list[str] = []
    raw_tags = row["post_tags"] if "post_tags" in row.keys() else None
    if raw_tags:
        try:
            loaded = json.loads(raw_tags)
            if isinstance(loaded, list):
                tags = [str(tag) for tag in loaded if str(tag).strip()]
        except json.JSONDecodeError:
            tags = []
    if not tags:
        tags = post_copy.pick_tags(row["niche"], row["subject"] or row["title"] or "")
    return title, description, tags


def last_effect_review_at(conn: sqlite3.Connection, niche: str) -> datetime | None:
    row = conn.execute(
        "SELECT MAX(reviewed_at) AS t FROM effect_reviews WHERE niche = ?",
        (niche,),
    ).fetchone()
    return parse_time(row["t"] if row else None)


def needs_effect_review(conn: sqlite3.Connection, niche: str) -> bool:
    last = last_effect_review_at(conn, niche)
    if not last:
        return True
    return datetime.now(timezone.utc) - last >= timedelta(days=EFFECT_REVIEW_DAYS)


def _median(vals: list[float]) -> float:
    ordered = sorted(vals)
    return ordered[len(ordered) // 2]


def review_effects(conn: sqlite3.Connection, niche: str) -> str:
    """Weekly prune: retire weak active effects, promote one bench preset."""
    ensure_niche_effects(conn, niche)
    now = utc_now()
    ready = effect_ratio_samples(conn, niche)
    active = active_effect_slugs(conn, niche)
    none_vals = ready.get(fxcat.CONTROL_SLUG, [])
    none_median = _median(none_vals) if len(none_vals) >= EFFECT_MIN_SAMPLES else None
    actions: list[str] = []

    if none_median is not None:
        for slug in list(active):
            if slug == fxcat.CONTROL_SLUG:
                continue
            vals = ready.get(slug, [])
            if len(vals) < EFFECT_MIN_SAMPLES:
                continue
            med = _median(vals)
            if none_median <= 0:
                continue
            if med >= EFFECT_RETIRE_RATIO * none_median:
                conn.execute(
                    """
                    INSERT INTO effect_reviews
                        (reviewed_at, niche, slug, action, samples, median_likes_views, reason)
                    VALUES (?, ?, ?, 'keep', ?, ?, ?)
                    """,
                    (
                        now,
                        niche,
                        slug,
                        len(vals),
                        med,
                        f"keep {slug}: median {med:.4f} vs none {none_median:.4f}",
                    ),
                )
                continue
            remaining = [s for s in active if s != slug]
            if len(remaining) < 2:  # none + at least one other
                conn.execute(
                    """
                    INSERT INTO effect_reviews
                        (reviewed_at, niche, slug, action, samples, median_likes_views, reason)
                    VALUES (?, ?, ?, 'keep', ?, ?, ?)
                    """,
                    (
                        now,
                        niche,
                        slug,
                        len(vals),
                        med,
                        f"keep {slug}: would drop below none+one",
                    ),
                )
                continue
            conn.execute(
                "UPDATE niche_effects SET pool = 'retired', updated_at = ? WHERE niche = ? AND slug = ?",
                (now, niche, slug),
            )
            reason = (
                f"retire {slug}: median {med:.4f} under "
                f"{EFFECT_RETIRE_RATIO:.0%} of none {none_median:.4f}"
            )
            conn.execute(
                """
                INSERT INTO effect_reviews
                    (reviewed_at, niche, slug, action, samples, median_likes_views, reason)
                VALUES (?, ?, ?, 'retire', ?, ?, ?)
                """,
                (now, niche, slug, len(vals), med, reason),
            )
            actions.append(reason)
            active = remaining
            # Promote oldest bench so active returns toward five including none.
            bench = conn.execute(
                """
                SELECT slug FROM niche_effects
                WHERE niche = ? AND pool = 'bench'
                ORDER BY updated_at ASC, slug ASC LIMIT 1
                """,
                (niche,),
            ).fetchone()
            if bench:
                conn.execute(
                    "UPDATE niche_effects SET pool = 'active', updated_at = ? WHERE niche = ? AND slug = ?",
                    (now, niche, bench["slug"]),
                )
                promote_reason = f"promote {bench['slug']} after retiring {slug}"
                conn.execute(
                    """
                    INSERT INTO effect_reviews
                        (reviewed_at, niche, slug, action, samples, median_likes_views, reason)
                    VALUES (?, ?, ?, 'promote', NULL, NULL, ?)
                    """,
                    (now, niche, bench["slug"], promote_reason),
                )
                actions.append(promote_reason)
                active.append(bench["slug"])
            break  # one retire per weekly pass

    if not actions:
        note = (
            f"no retire this week; none_samples={len(none_vals)}; "
            f"active={','.join(active)}"
        )
        conn.execute(
            """
            INSERT INTO effect_reviews
                (reviewed_at, niche, slug, action, samples, median_likes_views, reason)
            VALUES (?, ?, 'none', 'keep', ?, ?, ?)
            """,
            (
                now,
                niche,
                len(none_vals),
                none_median,
                note,
            ),
        )
        actions.append(note)

    summary = "; ".join(actions)
    conn.execute(
        "INSERT INTO decisions (decided_at, niche, layout, term, reason, effect) VALUES (?, ?, ?, ?, ?, ?)",
        (now, niche, None, None, f"effect review: {summary}", fxcat.CONTROL_SLUG),
    )
    conn.commit()
    return summary


def _effect_status_lines(conn: sqlite3.Connection) -> list[str]:
    lines: list[str] = []
    niches = [r["niche"] for r in conn.execute("SELECT DISTINCT niche FROM niche_effects ORDER BY niche")]
    if not niches:
        niches = [r["slug"] for r in conn.execute("SELECT slug FROM projects ORDER BY slug")]
    if not niches:
        return ["No effect pools yet."]
    for niche in niches:
        ensure_niche_effects(conn, niche)
        ready = effect_ratio_samples(conn, niche)
        active = active_effect_slugs(conn, niche)
        med_bits = []
        for slug in active:
            vals = ready.get(slug, [])
            if len(vals) >= EFFECT_MIN_SAMPLES:
                med_bits.append(f"{slug}={_median(vals):.4f}(n={len(vals)})")
            else:
                med_bits.append(f"{slug}=n={len(vals)}")
        bench = conn.execute(
            """
            SELECT slug FROM niche_effects
            WHERE niche = ? AND pool = 'bench'
            ORDER BY updated_at ASC, slug ASC LIMIT 1
            """,
            (niche,),
        ).fetchone()
        last = conn.execute(
            """
            SELECT reviewed_at, slug, action, reason FROM effect_reviews
            WHERE niche = ? ORDER BY id DESC LIMIT 1
            """,
            (niche,),
        ).fetchone()
        lines.append(f"- {niche} active: {', '.join(active)}")
        lines.append(f"  medians: {', '.join(med_bits) if med_bits else 'none yet'}")
        lines.append(f"  next bench: {bench['slug'] if bench else 'empty'}")
        if last:
            lines.append(
                f"  last review: {last['reviewed_at']} · {last['action']} {last['slug']} · {last['reason']}"
            )
        else:
            lines.append("  last review: never")
    return lines


def _hook_status_lines(conn: sqlite3.Connection) -> list[str]:
    lines: list[str] = []
    niches = [r["niche"] for r in conn.execute("SELECT DISTINCT niche FROM niche_hooks ORDER BY niche")]
    if not niches:
        niches = [path.name for path in niche_dirs()]
    unused = used = 0
    if _table_cols(conn, "hook_clips"):
        unused = conn.execute("SELECT COUNT(*) FROM hook_clips WHERE used_at IS NULL").fetchone()[0]
        used = conn.execute("SELECT COUNT(*) FROM hook_clips WHERE used_at IS NOT NULL").fetchone()[0]
    lines.append(f"clips on disk unused={unused} used-and-deleted={used}")
    if not niches:
        return lines
    for niche in niches:
        ensure_niche_hooks(conn, niche)
        kinds = active_hook_names(conn, niche, "kind")
        styles = active_hook_names(conn, niche, "style")
        lines.append(f"- {niche} kinds: {', '.join(kinds) or 'none'}")
        lines.append(f"  styles: {', '.join(styles) or 'none'}")
        last = conn.execute(
            """
            SELECT reviewed_at, action, slug, reason FROM hook_reviews
            WHERE niche = ? ORDER BY id DESC LIMIT 1
            """,
            (niche,),
        ).fetchone()
        if last:
            lines.append(f"  last review: {last['reviewed_at']} · {last['action']} {last['slug']} · {last['reason']}")
        else:
            lines.append("  last review: never")
    return lines


def write_status(conn: sqlite3.Connection, summary: str) -> None:
    lines = ["# CEO status", "", f"Updated: {utc_now()}", "", summary, "", "## Projects", ""]
    projects = conn.execute(
        "SELECT slug, channel_id, channel_title, path FROM projects ORDER BY slug"
    ).fetchall()
    if not projects:
        lines.append("None registered yet.")
    for row in projects:
        settings = ensure_settings(conn, row["slug"])
        ready = ready_count(conn, row["slug"])
        lines.append(
            f"- {row['slug']} · channel={row['channel_title'] or 'unknown'} "
            f"({row['channel_id'] or 'no id'}) · ready={ready}/{settings['ready_min']} · {row['path']}"
        )
    lines.extend(["", "## Settings", ""])
    for row in conn.execute(
        "SELECT niche, ready_min, posts_per_day, gap_hours FROM settings ORDER BY niche"
    ):
        lines.append(
            f"- {row['niche']}: ready_min={row['ready_min']} posts_per_day={row['posts_per_day']} "
            f"gap_hours={row['gap_hours']}"
        )
    lines.extend(["", "## Effects", ""])
    lines.extend(_effect_status_lines(conn))
    lines.extend(["", "## Hooks", ""])
    lines.extend(_hook_status_lines(conn))
    lines.extend(["", "## Destinations", ""])
    dest_rows = conn.execute(
        "SELECT niche, platform FROM destinations ORDER BY niche, position, platform"
    ).fetchall()
    if not dest_rows:
        lines.append("None yet.")
    current = ""
    names: list[str] = []
    for row in dest_rows:
        if row["niche"] != current:
            if names:
                lines.append(f"- {current}: {', '.join(names)}")
            current = row["niche"]
            names = [row["platform"]]
        else:
            names.append(row["platform"])
    if names:
        lines.append(f"- {current}: {', '.join(names)}")
    lines.extend(["", "## Ready queue", ""])
    ready_rows = conn.execute(
        """
        SELECT s.id, s.layout, s.effect, s.hook, s.path, src.title, src.niche FROM shorts s
        JOIN sources src ON src.id = s.source_id
        WHERE s.status = 'rendered'
          AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.short_id = s.id)
        ORDER BY CASE WHEN s.queue_pos IS NULL THEN 1 ELSE 0 END, s.queue_pos, s.id
        """
    ).fetchall()
    if not ready_rows:
        lines.append("None.")
    for row in ready_rows:
        lines.append(
            f"- short {row['id']} · {row['niche']} · {row['layout']} · "
            f"{row['effect'] or 'none'} · {row['hook'] or '—'} · {row['path']} · {row['title']}"
        )
    lines.extend(["", "## Recent posts", ""])
    rows = conn.execute(
        """
        SELECT p.posted_at, p.platform, p.url, p.platform_id, p.channel_title, s.layout, s.effect, s.hook, src.niche, src.title,
               (SELECT views FROM reads r WHERE r.post_id = p.id ORDER BY read_at DESC LIMIT 1) AS views,
               (SELECT likes FROM reads r WHERE r.post_id = p.id ORDER BY read_at DESC LIMIT 1) AS likes
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        ORDER BY p.posted_at DESC LIMIT 12
        """
    ).fetchall()
    if not rows:
        lines.append("None yet.")
    for row in rows:
        effect = row["effect"] or "none"
        hook = row["hook"] or "—"
        lines.append(
            f"- {row['posted_at']} · {row['platform']} · {row['niche']} · {row['channel_title'] or 'channel?'} · "
            f"{row['layout']} · {effect} · {hook} · views={row['views']} likes={row['likes']} · "
            f"{row['url'] or row['platform_id']}"
        )
    lines.extend(["", "## Awaiting approval", ""])
    waiting = conn.execute(
        """
        SELECT s.id, s.layout, s.effect, s.hook, s.path, src.title, src.niche FROM shorts s
        JOIN sources src ON src.id = s.source_id
        WHERE s.status = 'awaiting_approval'
        ORDER BY s.id
        """
    ).fetchall()
    if not waiting:
        lines.append("None.")
    for row in waiting:
        lines.append(
            f"- short {row['id']} · {row['niche']} · {row['layout']} · "
            f"{row['effect'] or 'none'} · {row['hook'] or '—'} · {row['path']} · {row['title']}"
        )
    lines.extend(["", "## Last decisions", ""])
    for row in conn.execute("SELECT * FROM decisions ORDER BY id DESC LIMIT 8"):
        effect = row["effect"] if "effect" in row.keys() else None
        layout = row["layout"] or "—"
        effect_bit = f" · {effect}" if effect else ""
        lines.append(
            f"- {row['decided_at']} · {row['niche']} · {layout}{effect_bit} · {row['reason']}"
        )
    STATUS_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _tag_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [str(tag) for tag in loaded] if isinstance(loaded, list) else []


_tiktok_refreshed = False


def status_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    global _tiktok_refreshed
    if not _tiktok_refreshed:
        _tiktok_refreshed = True
        try:
            refresh_tiktok_links(conn)
        except Exception:
            pass
    niches: list[dict[str, Any]] = []
    for niche in niche_dirs():
        settings = ensure_settings(conn, niche.name)
        dests = destination_order(conn, niche.name)
        project = conn.execute(
            "SELECT channel_id, channel_title FROM projects WHERE slug = ?",
            (niche.name,),
        ).fetchone()
        shorts_out: list[dict[str, Any]] = []
        for row in conn.execute(
            """
            SELECT s.id, s.status, s.layout, s.effect, s.hook, s.strategy, s.path, s.created_at,
                   s.subject, s.post_title, s.post_description, s.post_tags, s.queue_pos,
                   src.title, src.url, src.youtube_id
            FROM shorts s
            JOIN sources src ON src.id = s.source_id
            WHERE src.niche = ? AND s.status != 'removed'
              AND (
                NOT EXISTS (SELECT 1 FROM posts p WHERE p.short_id = s.id)
                OR s.id IN (
                    SELECT s2.id FROM shorts s2
                    JOIN sources src2 ON src2.id = s2.source_id
                    JOIN posts p2 ON p2.short_id = s2.id
                    WHERE src2.niche = ?
                    GROUP BY s2.id
                    ORDER BY MAX(p2.posted_at) DESC
                    LIMIT 40
                )
              )
            ORDER BY CASE WHEN s.queue_pos IS NULL THEN 1 ELSE 0 END, s.queue_pos, s.id
            """,
            (niche.name, niche.name),
        ):
            if not (row["post_title"] or "").strip():
                ensure_copy(conn, int(row["id"]))
                row = conn.execute(
                    """
                    SELECT s.id, s.status, s.layout, s.effect, s.hook, s.strategy, s.path, s.created_at,
                           s.subject, s.post_title, s.post_description, s.post_tags, s.queue_pos,
                           src.title, src.url, src.youtube_id
                    FROM shorts s JOIN sources src ON src.id = s.source_id
                    WHERE s.id = ?
                    """,
                    (row["id"],),
                ).fetchone()
            posts = {
                item["platform"]: {
                    "url": link_for(item["platform"], item["platform_id"], item["url"]) or item["url"],
                    "platform_id": item["platform_id"],
                    "posted_at": item["posted_at"],
                }
                for item in conn.execute(
                    "SELECT platform, url, platform_id, posted_at FROM posts WHERE short_id = ?",
                    (row["id"],),
                )
            }
            errors = {
                item["platform"]: {"error": item["error"], "at": item["at"]}
                for item in conn.execute(
                    "SELECT platform, error, at FROM post_errors WHERE short_id = ?",
                    (row["id"],),
                )
            }
            platforms: list[dict[str, Any]] = []
            for name in dests:
                if name in posts:
                    platforms.append(
                        {
                            "platform": name,
                            "state": "posted",
                            "url": posts[name]["url"],
                            "platform_id": posts[name]["platform_id"],
                            "posted_at": posts[name]["posted_at"],
                        }
                    )
                elif name not in share.PLATFORMS and name != "youtube":
                    platforms.append({"platform": name, "state": "unwired"})
                elif name in errors:
                    platforms.append(
                        {
                            "platform": name,
                            "state": "error",
                            "error": errors[name]["error"],
                            "at": errors[name]["at"],
                        }
                    )
                else:
                    platforms.append({"platform": name, "state": "missing"})
            shorts_out.append(
                {
                    "id": int(row["id"]),
                    "status": row["status"],
                    "layout": row["layout"],
                    "effect": row["effect"] or "none",
                    "hook": row["hook"] or "",
                    "strategy": row["strategy"] or "",
                    "path": row["path"],
                    "title": row["title"],
                    "source_url": row["url"],
                    "youtube_id": row["youtube_id"],
                    "subject": row["subject"] or "",
                    "post_title": row["post_title"] or "",
                    "post_description": row["post_description"] or "",
                    "post_tags": _tag_list(row["post_tags"]),
                    "media": f"/api/media/{int(row['id'])}",
                    "created_at": row["created_at"],
                    "queue_pos": row["queue_pos"],
                    "platforms": platforms,
                }
            )
        sources = [
            {
                "id": int(row["id"]),
                "youtube_id": row["youtube_id"],
                "title": row["title"],
                "url": row["url"],
                "status": row["status"],
                "shorts_max": int(row["shorts_max"] or 3),
                "made": int(row["made"] or 0),
            }
            for row in conn.execute(
                """
                SELECT id, youtube_id, title, url, status, shorts_max,
                       (SELECT COUNT(*) FROM shorts sh
                        WHERE sh.source_id = sources.id AND sh.status != 'removed') AS made
                FROM sources
                WHERE niche = ? AND status IN ('new', 'download_failed')
                ORDER BY CASE WHEN source_pos IS NULL THEN 1 ELSE 0 END, source_pos, found_at, id
                """,
                (niche.name,),
            )
        ]
        posted: dict[str, dict[str, Any]] = {}
        for row in conn.execute(
            """
            SELECT s.id, s.post_title, src.title, MIN(p.posted_at) AS first_at
            FROM posts p
            JOIN shorts s ON s.id = p.short_id
            JOIN sources src ON src.id = s.source_id
            WHERE src.niche = ?
            GROUP BY s.id
            ORDER BY first_at
            """,
            (niche.name,),
        ):
            first = parse_time(row["first_at"])
            if not first:
                continue
            day = first.astimezone(ZoneInfo("America/Chicago")).date().isoformat()
            slot = posted.setdefault(day, {"day": day, "count": 0, "titles": []})
            slot["count"] += 1
            slot["titles"].append(
                {"id": int(row["id"]), "title": f"#{row['id']} {row['post_title'] or row['title'] or 'untitled'}"}
            )
        niches.append(
            {
                "name": niche.name,
                "channel_id": project["channel_id"] if project else None,
                "channel_title": project["channel_title"] if project else None,
                "settings": settings,
                "destinations": dests,
                "ready": ready_count(conn, niche.name),
                "shorts": shorts_out,
                "queued_sources": sources,
                "posted_days": [posted[day] for day in sorted(posted)],
            }
        )
    return {"updated_at": utc_now(), "niches": niches}


def cmd_status(_: argparse.Namespace) -> int:
    connect()
    if STATUS_PATH.is_file():
        print(STATUS_PATH.read_text(encoding="utf-8"))
    else:
        print("no status yet; run python3 tools/ceo.py run")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    conn = connect()
    niche = resolve_niche(getattr(args, "project", None)) if getattr(args, "project", None) else None
    niches = [niche] if niche else niche_dirs()
    if not niches:
        print("No niche folder with both config.json and search-terms.md.", file=sys.stderr)
        return 1
    notes = []
    for path in niches:
        upsert_project(conn, path)
        note = review_effects(conn, path.name)
        hook_note = review_hooks(conn, path.name)
        try:
            study_note = refresh_study(conn, path)
        except Exception as exc:
            study_note = f"study skipped: {exc}"
        notes.append(f"{path.name}: {note} | hooks: {hook_note} | {study_note}")
        print(notes[-1])
    write_status(conn, "Effect and hook review: " + " | ".join(notes))
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    conn = connect()
    short_id = int(args.short_id)
    row = conn.execute("SELECT * FROM shorts WHERE id = ?", (short_id,)).fetchone()
    if not row:
        print(f"unknown short {short_id}", file=sys.stderr)
        return 1
    niche = niche_for_short(conn, short_id)
    if not niche:
        print(f"no niche folder for short {short_id}", file=sys.stderr)
        return 1
    conn.execute(
        "UPDATE shorts SET status = 'rendered' WHERE id = ? AND status IN ('awaiting_approval', 'removed')",
        (short_id,),
    )
    conn.commit()
    write_status(conn, f"Approved short {short_id} for {niche.name}; ready={ready_count(conn, niche.name)}.")
    print(f"short {short_id} -> rendered for {niche.name}")
    return 0


def cmd_post(args: argparse.Namespace) -> int:
    conn = connect()
    try:
        short_id = int(args.short_id)
    except (TypeError, ValueError):
        args.note = "bad short id"
        print(args.note, file=sys.stderr)
        return 1
    row = conn.execute("SELECT * FROM shorts WHERE id = ?", (short_id,)).fetchone()
    if not row:
        print(f"unknown short {short_id}", file=sys.stderr)
        return 1
    niche = niche_for_short(conn, short_id)
    if not niche:
        print(f"no niche folder for short {short_id}", file=sys.stderr)
        return 1
    if row["status"] == "awaiting_approval":
        conn.execute("UPDATE shorts SET status = 'rendered' WHERE id = ?", (short_id,))
        conn.commit()
    only = str(getattr(args, "platform", "") or "").strip()
    if only and only not in destination_order(conn, niche.name):
        print(f"unknown destination {only}", file=sys.stderr)
        return 1
    required, client, local, notes = publishable_destinations(conn, niche)
    for note in notes:
        print(note)
    if only:
        required = [only]
    if not required:
        print("no publishable destinations", file=sys.stderr)
        return 1
    if client is None:
        try:
            client = share.nango_client()
        except SystemExit as exc:
            print(exc, file=sys.stderr)
            return 1
    lock_path = ROOT / "nango" / "place.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = lock_path.open("a")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        args.note = "place already running"
        print(args.note, file=sys.stderr)
        return 1
    placed = place_short(conn, niche, short_id, required, client, local)
    have = {
        item["platform"]
        for item in conn.execute("SELECT platform FROM posts WHERE short_id = ?", (short_id,))
    }
    missing = [name for name in required if name not in have]
    summary = (
        f"{niche.name}: short {short_id} posted now {', '.join(placed) or 'nothing'}"
        + (f"; still needs {', '.join(missing)}" if missing else "")
    )
    write_status(conn, summary)
    print(summary)
    args.note = summary
    return 0 if placed else 1


def cmd_fill(args: argparse.Namespace) -> int:
    conn = connect()
    niche = pick_niche(conn, getattr(args, "project", None))
    if not niche:
        print("No niche folder with both config.json and search-terms.md.", file=sys.stderr)
        return 1
    settings = ensure_settings(conn, niche.name)
    ready_min = int(settings["ready_min"])
    fill_all = bool(getattr(args, "all", False))
    raw_count = getattr(args, "count", None)
    raw_source = getattr(args, "source_id", None)
    count = None
    source_id = None
    if raw_count not in (None, ""):
        try:
            count = max(1, int(raw_count))
        except (TypeError, ValueError):
            print("bad count", file=sys.stderr)
            return 1
    if raw_source not in (None, ""):
        try:
            source_id = int(raw_source)
        except (TypeError, ValueError):
            print("bad source", file=sys.stderr)
            return 1
    if source_id:
        steps = 1
    elif count is not None:
        steps = count
    elif fill_all:
        steps = max(0, ready_min - ready_count(conn, niche.name))
    else:
        steps = 1
    made: list[int] = []
    notes: list[str] = []
    if not RENDER["gate"].acquire(blocking=False):
        args.note = "A render is already running"
        print(args.note)
        return 1
    RENDER["on"] = True
    RENDER["pct"] = 0
    RENDER["label"] = "🎬 starting"
    RENDER["lo"] = 0.0
    RENDER["hi"] = 1.0
    try:
        for i in range(steps):
            RENDER["lo"] = i / steps
            RENDER["hi"] = (i + 1) / steps
            short_id, note = fill_one(conn, niche, source_id if i == 0 else None)
            notes.append(note)
            print(note)
            if not short_id:
                break
            made.append(short_id)
    finally:
        RENDER["on"] = False
        RENDER["gate"].release()
    summary = (
        f"{niche.name}: fill made {len(made)}; ready={ready_count(conn, niche.name)}/{ready_min}"
        + (f"; {notes[-1]}" if notes else "")
    )
    write_status(conn, summary)
    print(summary)
    args.note = summary
    if source_id or count is not None:
        return 0 if made else 1
    return 0 if made or ready_count(conn, niche.name) >= ready_min else 1


def cmd_queue_add(args: argparse.Namespace) -> int:
    conn = connect()
    niche = resolve_niche(getattr(args, "project", None))
    if not niche:
        print('Need --project "Aquarius Academy" or Gudasol.', file=sys.stderr)
        return 1
    items = getattr(args, "items", None)
    if not items:
        items = [{"url": getattr(args, "url", ""), "max": getattr(args, "max", 3)}]
    if isinstance(items, dict):
        items = [items]
    grown: list[dict[str, Any]] = []
    ytdlp = ytdlp_bin()
    for item in items:
        if not isinstance(item, dict):
            item = {"url": item}
        url = str(item.get("url") or "").strip()
        try:
            cap = int(item.get("max") if item.get("max") is not None else getattr(args, "max", 3) or 3)
        except (TypeError, ValueError):
            cap = 3
        if cap < 1:
            cap = 3
        found = re.search(r"[?&]list=([A-Za-z0-9_-]+)", url)
        list_id = found.group(1) if found and not found.group(1).startswith(("RD", "LL", "WL")) else ""
        if list_id and ytdlp:
            try:
                raw = subprocess.check_output(
                    [
                        ytdlp, "--flat-playlist", "--no-warnings",
                        "--print", "%(id)s\t%(title)s",
                        f"https://www.youtube.com/playlist?list={list_id}",
                    ],
                    text=True,
                    stderr=subprocess.STDOUT,
                )
            except subprocess.CalledProcessError:
                grown.append({"url": "", "max": cap, "title": "", "note": f"playlist {list_id} failed"})
                continue
            added = 0
            for line in raw.splitlines():
                vid, _, title = line.partition("\t")
                vid = vid.strip()
                if not re.fullmatch(r"[\w-]{11}", vid):
                    continue
                grown.append({
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "max": cap,
                    "title": (title or vid).strip(),
                })
                added += 1
            if not added:
                grown.append({"url": "", "max": cap, "title": "", "note": f"playlist {list_id} had no videos"})
            continue
        grown.append({"url": url, "max": cap, "title": str(item.get("title") or "")})
    items = grown
    upsert_project(conn, niche)
    notes: list[str] = []
    ok_n = 0
    for item in items:
        if not isinstance(item, dict):
            item = {"url": item}
        if item.get("note"):
            notes.append(str(item["note"]))
            continue
        url = str(item.get("url") or "").strip()
        try:
            cap = int(item.get("max") if item.get("max") is not None else getattr(args, "max", 3) or 3)
        except (TypeError, ValueError):
            cap = 3
        if cap < 1:
            cap = 3
        youtube_id = youtube_id_from_url(url)
        if not youtube_id:
            notes.append(f"skip {url or 'blank'}: need a YouTube url")
            continue
        dest = source_path(niche, youtube_id)
        watch = f"https://www.youtube.com/watch?v={youtube_id}"
        title = str(item.get("title") or "").strip() or youtube_id
        existing = conn.execute(
            "SELECT id, title FROM sources WHERE niche = ? AND youtube_id = ?",
            (niche.name, youtube_id),
        ).fetchone()
        if existing:
            made = source_made(conn, int(existing["id"]))
            status = "capped" if made >= cap else "new"
            keep = existing["title"] if existing["title"] and existing["title"] != youtube_id else title
            conn.execute(
                "UPDATE sources SET status = ?, shorts_max = ?, title = ? WHERE id = ?",
                (status, cap, keep, int(existing["id"])),
            )
            conn.commit()
            notes.append(f"source {existing['id']} {made}/{cap} ({status})")
            ok_n += 1
            continue
        if dest.is_file():
            info = dest.with_suffix(".info.json")
            if not info.is_file():
                alt = Path(str(dest) + ".info.json")
                info = alt if alt.is_file() else info
            if info.is_file():
                try:
                    title = str(json.loads(info.read_text(encoding="utf-8")).get("title") or title)
                except json.JSONDecodeError:
                    pass
        duration = shorts.probe_duration(dest) if dest.is_file() else None
        pos = int(
            conn.execute(
                "SELECT COALESCE(MAX(source_pos), -1) + 1 FROM sources WHERE niche = ?",
                (niche.name,),
            ).fetchone()[0]
        )
        cur = conn.execute(
            """
            INSERT INTO sources (
                niche, youtube_id, url, title, duration_sec, term, status, found_at, shorts_max, source_pos
            )
            VALUES (?, ?, ?, ?, ?, ?, 'new', ?, ?, ?)
            """,
            (
                niche.name,
                youtube_id,
                watch,
                title,
                duration,
                "queue-add",
                utc_now(),
                cap,
                pos,
            ),
        )
        conn.commit()
        notes.append(f"queued {cur.lastrowid} {title} max={cap}")
        ok_n += 1
    summary = f"{niche.name}: " + ("; ".join(notes) if notes else "no urls")
    write_status(conn, summary)
    print(summary)
    args.note = summary
    return 0 if ok_n else 1


def cmd_queue_remove(args: argparse.Namespace) -> int:
    conn = connect()
    short_id = int(args.short_id)
    row = conn.execute("SELECT * FROM shorts WHERE id = ?", (short_id,)).fetchone()
    if not row:
        print(f"unknown short {short_id}", file=sys.stderr)
        return 1
    niche = niche_for_short(conn, short_id)
    source = conn.execute(
        """
        SELECT src.id, src.youtube_id, src.niche FROM shorts s
        JOIN sources src ON src.id = s.source_id
        WHERE s.id = ?
        """,
        (short_id,),
    ).fetchone()
    conn.execute("UPDATE shorts SET status = 'removed' WHERE id = ?", (short_id,))
    conn.commit()
    removed_file = ""
    if source and niche:
        src_file = source_path(niche, source["youtube_id"])
        if src_file.is_file():
            src_file.unlink()
            removed_file = src_file.name
        conn.execute("UPDATE sources SET status = 'source_removed' WHERE id = ?", (int(source["id"]),))
        conn.commit()
    name = niche.name if niche else "?"
    write_status(conn, f"{name}: removed short {short_id}; source file {removed_file or 'already gone'}.")
    print(f"short {short_id} -> removed; source {removed_file or 'already gone'}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Fill one short into the ready buffer. Does not upload."""
    conn = connect()
    started = utc_now()
    cur = conn.execute(
        "INSERT INTO runs (started_at, host, auth) VALUES (?, ?, ?)",
        (started, HOST, None),
    )
    run_id = int(cur.lastrowid)
    conn.commit()
    niche = pick_niche(conn, getattr(args, "project", None))
    if not niche:
        summary = "No niche folder with both config.json and search-terms.md."
        conn.execute(
            "UPDATE runs SET finished_at = ?, summary = ?, auth = ? WHERE id = ?",
            (utc_now(), summary, "blocked", run_id),
        )
        conn.commit()
        write_status(conn, summary)
        print(summary)
        return 1
    data = youtube_api(niche, "channels", {"part": "snippet,id", "mine": "true"})
    items = (data or {}).get("items") or []
    channel_id = str(items[0].get("id") or "") or None if items else None
    channel_title = str((items[0].get("snippet") or {}).get("title") or "") or None if items else None
    auth = "ok" if channel_id else "blocked"
    upsert_project(conn, niche, channel_id, channel_title)
    if channel_id:
        read_stats(conn, niche)
        update_stuck_and_pause(conn, niche.name)
    conn.execute(
        "UPDATE runs SET niche = ?, auth = ?, channel_id = ?, channel_title = ? WHERE id = ?",
        (niche.name, auth, channel_id, channel_title, run_id),
    )
    conn.commit()
    settings = ensure_settings(conn, niche.name)
    short_id, note = fill_one(conn, niche)
    ready = ready_count(conn, niche.name)
    summary = (
        f"{note}; ready={ready}/{settings['ready_min']}; "
        f"channel={channel_title or 'unknown'}; auth={auth}; posted=False"
    )
    conn.execute(
        "UPDATE runs SET finished_at = ?, summary = ? WHERE id = ?",
        (utc_now(), summary, run_id),
    )
    conn.commit()
    write_status(conn, summary)
    print(summary)
    if short_id:
        row = conn.execute("SELECT path, status FROM shorts WHERE id = ?", (short_id,)).fetchone()
        if row and row["status"] == "awaiting_approval" and row["path"]:
            (DATA / "awaiting-short.txt").write_text(f"{short_id}\n{row['path']}\n", encoding="utf-8")
        elif (DATA / "awaiting-short.txt").is_file():
            (DATA / "awaiting-short.txt").unlink()
    return 0 if short_id else 1


def place_short(
    conn: sqlite3.Connection,
    niche: Path,
    short_id: int,
    required: list[str],
    client: share.Nango | None,
    local: dict[str, Any],
) -> list[str]:
    row = conn.execute("SELECT * FROM shorts WHERE id = ?", (short_id,)).fetchone()
    if not row or not row["path"]:
        print(f"missing file for short {short_id}")
        return []
    path = ROOT / row["path"]
    if not path.is_file():
        print(f"missing file for short {short_id}: {path}")
        return []
    thumb_jpg = path.with_suffix(".jpg")
    path = share.smaller_mp4(path)
    if not shorts.clip_has_face(path) and not shorts.clip_has_face(path, 20):
        print(f"skip short {short_id}: no face in the picture")
        conn.execute("UPDATE shorts SET status = 'no_face' WHERE id = ?", (short_id,))
        conn.commit()
        return []
    done: list[str] = []
    for name in required:
        if conn.execute(
            "SELECT id FROM posts WHERE short_id = ? AND platform = ?",
            (short_id, name),
        ).fetchone():
            clear_post_error(conn, short_id, name)
            continue
        held = conn.execute(
            """
            SELECT until_at FROM pauses
            WHERE niche = ? AND platform = ? AND until_at > ?
            ORDER BY until_at DESC LIMIT 1
            """,
            (niche.name, name, utc_now()),
        ).fetchone()
        if held:
            print(f"skip {name}: paused until {held['until_at']}")
            continue
        try:
            if client is None:
                print(f"skip {name}: no Nango client")
                record_post_error(conn, short_id, name, "no Nango client")
                continue
            cfg = local.get(name) if isinstance(local.get(name), dict) else None
            if not isinstance(cfg, dict):
                continue
            title, description, tags = caption_for(conn, short_id, name)
            yt = conn.execute(
                "SELECT url FROM posts WHERE short_id = ? AND platform = 'youtube'",
                (short_id,),
            ).fetchone()
            public = str(yt["url"] or "") if yt else ""
            if name == "youtube":
                digest = row["sha256"] if "sha256" in row.keys() else ""
                if not digest:
                    digest = sha256_file(path)
                prior = conn.execute(
                    """
                    SELECT p.platform_id, p.url FROM posts p
                    JOIN shorts s ON s.id = p.short_id
                    WHERE p.platform = 'youtube' AND s.id != ?
                      AND s.sha256 = ? AND trim(COALESCE(s.sha256, '')) != ''
                    LIMIT 1
                    """,
                    (short_id, digest),
                ).fetchone()
                live = None if prior else share.youtube_same_title(client, cfg, title)
                if prior or live:
                    result = {
                        "id": prior["platform_id"] if prior else live.get("id"),
                        "url": prior["url"] if prior else live.get("url"),
                    }
                    print(
                        f"youtube already has short {short_id}; not uploading "
                        f"{result.get('url') or result.get('id')}"
                    )
                else:
                    result = share.publish_youtube(client, cfg, path, title, description, tags, "public")
            elif name == "tiktok":
                caption = f"{title}\n\n{description}".strip() if description else title
                result = share.publish_tiktok(client, cfg, path, caption[:2200])
            elif name == "linkedin":
                result = share.publish_linkedin(client, cfg, path, title, description)
            elif name == "pinterest":
                result = share.publish_pinterest(client, cfg, public, title, description, path)
            elif name == "reddit":
                result = share.publish_reddit(client, cfg, path, title)
            elif not public:
                print(f"skip {name}: waiting for a YouTube url")
                continue
            elif name == "instagram":
                caption = f"{title}\n\n{description}".strip() if description else title
                result = share.publish_instagram(client, cfg, public, caption[:2200])
            elif name == "facebook":
                result = share.publish_facebook(client, cfg, public, title, description)
            elif name == "x":
                result = share.publish_x(client, cfg, public, title)
            else:
                continue
        except (Exception, SystemExit) as exc:
            print(f"{name} failed for short {short_id}: {exc}")
            record_post_error(conn, short_id, name, str(exc))
            if name == "tiktok" and "spam_risk_too_many_pending_share" in str(exc):
                until = datetime.combine(
                    datetime.now(ZoneInfo("America/Chicago")).date() + timedelta(days=1),
                    datetime.min.time(),
                    ZoneInfo("America/Chicago"),
                ).astimezone(timezone.utc).replace(microsecond=0).isoformat()
                conn.execute(
                    "INSERT INTO pauses (niche, platform, until_at, reason) VALUES (?, ?, ?, ?)",
                    (niche.name, name, until, "spam_risk_too_many_pending_share"),
                )
                conn.commit()
                print(f"tiktok paused until {until}")
            continue
        pid = None
        url = None
        if isinstance(result, dict):
            init = result.get("init") if isinstance(result.get("init"), dict) else result
            data = init.get("data") if isinstance(init.get("data"), dict) else init
            raw_id = data.get("publish_id") or data.get("id") if isinstance(data, dict) else None
            if raw_id is None:
                raw_id = result.get("id")
            if raw_id:
                pid = str(raw_id)
            raw_url = result.get("url") or (data.get("url") if isinstance(data, dict) else None)
            if raw_url:
                url = str(raw_url)
        url = link_for(name, pid, url, result) or url
        conn.execute(
            """
            INSERT INTO posts (short_id, platform, platform_id, url, caption, posted_at, channel_id, channel_title)
            VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)
            """,
            (short_id, name, pid, url, title, utc_now()),
        )
        conn.execute("UPDATE shorts SET status = 'posted' WHERE id = ?", (short_id,))
        conn.commit()
        clear_post_error(conn, short_id, name)
        print(f"posted short {short_id} -> {name} {url or pid or 'ok'}")
        done.append(name)
        if name == "youtube" and pid and thumb_jpg.is_file():
            try:
                share.publish_youtube_thumbnail(client, cfg, pid, thumb_jpg)
                print(f"thumbnail set on youtube {pid}")
            except Exception as exc:
                print(f"youtube thumbnail failed for short {short_id}: {exc}")
        if name == "youtube" and pid and not (row["yt_comment"] or ""):
            try:
                note = clip_pick.comment_for(conn, short_id)
                if note:
                    share.publish_youtube_comment(client, cfg, pid, note)
                    conn.execute(
                        "UPDATE shorts SET yt_comment = ? WHERE id = ?",
                        (note, short_id),
                    )
                    conn.commit()
                    print(f"commented on youtube {pid}")
            except Exception as exc:
                print(f"youtube comment failed for short {short_id}: {exc}")
    if os.environ.get("SOCIALBEE_WEBHOOK_URL", "").strip():
        if conn.execute(
            "SELECT id FROM posts WHERE short_id = ? AND platform = ?",
            (short_id, "socialbee"),
        ).fetchone():
            clear_post_error(conn, short_id, "socialbee")
        else:
            held = conn.execute(
                """
                SELECT until_at FROM pauses
                WHERE niche = ? AND platform = 'socialbee' AND until_at > ?
                ORDER BY until_at DESC LIMIT 1
                """,
                (niche.name, utc_now()),
            ).fetchone()
            if held:
                print(f"skip socialbee: paused until {held['until_at']}")
            else:
                try:
                    title, description, tags = caption_for(conn, short_id, "facebook")
                    sent = socialbee_webhook.deliver(path, title, description, tags)
                    conn.execute(
                        """
                        INSERT INTO posts (short_id, platform, platform_id, url, caption, posted_at, channel_id, channel_title)
                        VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)
                        """,
                        (short_id, "socialbee", None, sent.get("media_url"), title, utc_now()),
                    )
                    conn.execute("UPDATE shorts SET status = 'posted' WHERE id = ?", (short_id,))
                    conn.commit()
                    clear_post_error(conn, short_id, "socialbee")
                    print(f"short {short_id} accepted by Make for socialbee")
                    done.append("socialbee")
                except (Exception, SystemExit) as exc:
                    print(f"socialbee failed for short {short_id}: {exc}")
                    record_post_error(conn, short_id, "socialbee", str(exc))
                    if "litterbox HTTP 500" in str(exc):
                        until = datetime.combine(
                            datetime.now(ZoneInfo("America/Chicago")).date() + timedelta(days=1),
                            datetime.min.time(),
                            ZoneInfo("America/Chicago"),
                        ).astimezone(timezone.utc).replace(microsecond=0).isoformat()
                        conn.execute(
                            "INSERT INTO pauses (niche, platform, until_at, reason) VALUES (?, ?, ?, ?)",
                            (niche.name, "socialbee", until, "litterbox HTTP 500"),
                        )
                        conn.commit()
                        print(f"socialbee paused until {until}")
    return done


def destination_order(conn: sqlite3.Connection, niche: str) -> list[str]:
    seed_destinations(conn, niche)
    return [
        row["platform"]
        for row in conn.execute(
            "SELECT platform FROM destinations WHERE niche = ? ORDER BY position, platform",
            (niche,),
        )
    ]


def publishable_destinations(
    conn: sqlite3.Connection,
    niche: Path,
) -> tuple[list[str], share.Nango | None, dict[str, Any], list[str]]:
    load_project_env(niche)
    ordered = destination_order(conn, niche.name)
    notes: list[str] = []
    unwired = [name for name in ordered if name not in share.PLATFORMS and name != "youtube"]
    if unwired:
        notes.append(f"listed, no publisher yet: {', '.join(unwired)}")
    local = share.load_connections(niche)
    client: share.Nango | None = None
    required: list[str] = []
    for platform in ordered:
        if platform not in share.PLATFORMS:
            continue
        cfg = local.get(platform) if isinstance(local.get(platform), dict) else {}
        if not str(cfg.get("connection_id") or "").strip():
            notes.append(f"{platform} listed; needs connection_id")
            continue
        if platform == "instagram" and not str(cfg.get("ig_user_id") or "").strip():
            notes.append("instagram listed; needs ig_user_id")
            continue
        if platform == "facebook" and not str(cfg.get("page_id") or "").strip():
            notes.append("facebook listed; needs page_id")
            continue
        if platform == "reddit" and not str(cfg.get("subreddit") or "").strip():
            notes.append("reddit listed; needs subreddit")
            continue
        if client is None:
            try:
                client = share.nango_client()
            except SystemExit as exc:
                notes.append(str(exc))
                break
        try:
            client.request(
                "GET",
                f"/connections/{cfg['connection_id']}",
                params={"provider_config_key": cfg.get("integration_id") or ""},
            )
        except (Exception, SystemExit) as exc:
            notes.append(f"{platform} connection not usable: {exc}")
            continue
        if platform == "pinterest" and not str(cfg.get("board_id") or "").strip():
            try:
                payload = client.proxy(
                    "GET",
                    str(cfg.get("integration_id") or ""),
                    str(cfg["connection_id"]),
                    "/v5/boards",
                )[2]
            except (Exception, SystemExit) as exc:
                notes.append(f"pinterest board lookup failed: {exc}")
                continue
            items = payload.get("items") if isinstance(payload, dict) else None
            if not items or not items[0].get("id"):
                notes.append("pinterest connection has no boards")
                continue
            cfg["board_id"] = str(items[0]["id"])
            saved = dict(local.get("pinterest") or {})
            saved.update(cfg)
            local["pinterest"] = saved
            share.save_connections(local)
            notes.append(f"saved pinterest board {items[0].get('name') or cfg['board_id']}")
        required.append(platform)
    return required, client, local, notes


def refresh_study(conn: sqlite3.Connection, niche: Path, force: bool = False) -> str:
    """Pass 1: score this channel and a few others. Does not download."""
    load_project_env(niche)
    doc = parse_terms(niche / "search-terms.md")
    project = conn.execute(
        "SELECT channel_id, channel_title FROM projects WHERE slug = ?",
        (niche.name,),
    ).fetchone()
    own: list[dict[str, Any]] = []
    for row in conn.execute(
        """
        SELECT p.platform_id, p.posted_at, p.url, s.post_title, s.start_sec, s.end_sec,
               r.views, r.likes
        FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        LEFT JOIN reads r ON r.id = (
            SELECT id FROM reads WHERE post_id = p.id ORDER BY read_at DESC LIMIT 1
        )
        WHERE src.niche = ? AND p.platform = 'youtube' AND p.platform_id IS NOT NULL
        """,
        (niche.name,),
    ):
        own.append({
            "id": row["platform_id"],
            "title": row["post_title"] or "",
            "views": row["views"],
            "likes": row["likes"],
            "uploaded": row["posted_at"],
            "duration": max(1.0, float(row["end_sec"] or 0) - float(row["start_sec"] or 0)),
            "url": row["url"] or f"https://www.youtube.com/shorts/{row['platform_id']}",
            "is_short": True,
            "channel": project["channel_title"] if project else "",
            "channel_id": project["channel_id"] if project else "",
        })
    blind = [item["url"] for item in own if item.get("views") is None]
    if blind:
        live = {row["id"]: row for row in youtube_stats(blind)}
        for item in own:
            got = live.get(item["id"])
            if not got or got.get("views") is None:
                continue
            item["views"] = got["views"]
            if got.get("likes") is not None:
                item["likes"] = got["likes"]
    channel_id = project["channel_id"] if project and project["channel_id"] else ""
    if len([item for item in own if item.get("views") is not None]) < 6 and channel_id:
        seen = {item["id"] for item in own}
        extra = []
        for video in strategies.ytdlp_json(f"https://www.youtube.com/channel/{channel_id}/shorts", 15):
            if video.get("id") and video["id"] not in seen:
                video["is_short"] = True
                extra.append(video)
                seen.add(video["id"])
        if extra:
            live = {row["id"]: row for row in youtube_stats([item["url"] for item in extra])}
            for video in extra:
                got = live.get(video["id"])
                if not got or got.get("views") is None:
                    continue
                video["views"] = got["views"]
                if got.get("likes") is not None:
                    video["likes"] = got["likes"]
                if got.get("uploaded"):
                    video["uploaded"] = got["uploaded"]
                if got.get("duration"):
                    video["duration"] = got["duration"]
            own.extend(extra)
    note = strategies.discover(
        conn,
        niche.name,
        doc["terms"],
        own,
        force=force,
        own_channel_id=(project["channel_id"] if project and project["channel_id"] else ""),
    )
    sheet = strategies.sync_sheet(conn, niche.name)
    return f"{note}. {sheet.get('note') or ''}".strip()


def fill_one(
    conn: sqlite3.Connection,
    niche: Path,
    source_id: int | None = None,
) -> tuple[int | None, str]:
    """Cut one short into the ready buffer. Does not upload."""
    upsert_project(conn, niche)
    promote_awaiting(conn, niche.name)
    terms_doc = parse_terms(niche / "search-terms.md")
    ensure_niche_effects(conn, niche.name)
    ensure_niche_hooks(conn, niche.name)
    if needs_effect_review(conn, niche.name):
        print(f"effect review: {review_effects(conn, niche.name)}")
    if needs_hook_review(conn, niche.name):
        print(f"hook review: {review_hooks(conn, niche.name)}")
    if strategies.due(conn, niche.name):
        try:
            print(f"study: {refresh_study(conn, niche)}")
        except Exception as exc:
            print(f"study find skipped: {exc}", file=sys.stderr)
    layout, reason = choose_layout(conn, niche.name)
    term = next_term(conn, niche.name, terms_doc["terms"])
    conn.execute(
        "INSERT INTO decisions (decided_at, niche, layout, term, reason, effect) VALUES (?, ?, ?, ?, ?, ?)",
        (utc_now(), niche.name, layout, term, reason, None),
    )
    conn.commit()
    pinned = source_id
    while True:
        source_id = scout_source(conn, niche, terms_doc, pinned)
        if not source_id:
            return None, f"{niche.name}: no source available"
        short_id, effect, effect_reason = cut_one(
            conn, niche, source_id, layout, terms_doc["on_lane"]
        )
        conn.execute(
            "UPDATE decisions SET effect = ?, reason = ? WHERE id = (SELECT MAX(id) FROM decisions WHERE niche = ?)",
            (effect, f"{reason} | effect {effect}: {effect_reason}", niche.name),
        )
        conn.commit()
        if short_id:
            return short_id, f"{niche.name}: filled short {short_id} layout={layout} effect={effect}"
        failed = conn.execute("SELECT status FROM sources WHERE id = ?", (source_id,)).fetchone()
        if pinned or not failed or failed["status"] != "download_failed":
            return None, f"{niche.name}: cut failed ({effect_reason})"


def place_niche(conn: sqlite3.Connection, niche: Path, *, fill_if_low: bool = True) -> str:
    settings = ensure_settings(conn, niche.name)
    posts_per_day = int(settings["posts_per_day"])
    gap = timedelta(hours=float(settings["gap_hours"]))
    ready_min = int(settings["ready_min"])
    required, client, local, notes = publishable_destinations(conn, niche)
    for note in notes:
        print(note)
    open_id = None
    for row in conn.execute(
        """
        SELECT s.id AS short_id FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ? AND s.status != 'removed'
        GROUP BY s.id
        ORDER BY MIN(p.posted_at), s.id
        """,
        (niche.name,),
    ):
        have = {
            item["platform"]
            for item in conn.execute("SELECT platform FROM posts WHERE short_id = ?", (row["short_id"],))
        }
        if any(name not in have for name in required):
            open_id = int(row["short_id"])
            break
        if (
            os.environ.get("SOCIALBEE_WEBHOOK_URL", "").strip()
            and "socialbee" not in have
            and conn.execute(
                "SELECT 1 FROM post_errors WHERE short_id = ? AND platform = ?",
                (row["short_id"], "socialbee"),
            ).fetchone()
        ):
            open_id = int(row["short_id"])
            break
    placed: list[str] = []
    summary = ""
    started = 0
    now = datetime.now(timezone.utc)
    tz = ZoneInfo("America/Chicago")
    day = datetime.now(tz).date()
    today_n = 0
    last = None
    for row in conn.execute(
        """
        SELECT MAX(p.posted_at) AS first_at FROM posts p
        JOIN shorts s ON s.id = p.short_id
        JOIN sources src ON src.id = s.source_id
        WHERE src.niche = ?
        GROUP BY s.id
        """,
        (niche.name,),
    ):
        first = parse_time(row["first_at"])
        if not first:
            continue
        if last is None or first > last:
            last = first
        if first.astimezone(tz).date() == day:
            today_n += 1
    if today_n >= posts_per_day:
        summary = f"{niche.name}: {today_n} posts today; waiting for tomorrow"
    elif last and now - last < gap:
        summary = (
            f"{niche.name}: last post {last.isoformat()}; waiting until {settings['gap_hours']}h "
            f"({today_n}/{posts_per_day} today)"
        )
    elif pause_active(conn, niche.name):
        summary = f"{niche.name}: YouTube pause active; not starting a new short"
    else:
        nxt = conn.execute(
            """
            SELECT s.id FROM shorts s
            JOIN sources src ON src.id = s.source_id
            WHERE src.niche = ? AND s.status IN ('rendered', 'awaiting_approval')
              AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.short_id = s.id)
            ORDER BY CASE WHEN s.queue_pos IS NULL THEN 1 ELSE 0 END, s.queue_pos, s.id
            LIMIT 1
            """,
            (niche.name,),
        ).fetchone()
        if not nxt:
            waiting = conn.execute(
                """
                SELECT COUNT(*) FROM shorts s
                JOIN sources src ON src.id = s.source_id
                WHERE src.niche = ? AND s.status = 'awaiting_approval'
                """,
                (niche.name,),
            ).fetchone()[0]
            summary = (
                f"{niche.name}: cadence open ({today_n}/{posts_per_day}); "
                f"no short waiting; awaiting_approval={waiting}"
            )
        else:
            started = int(nxt["id"])
            placed = place_short(conn, niche, started, required, client, local)
            have = {
                item["platform"]
                for item in conn.execute(
                    "SELECT platform FROM posts WHERE short_id = ?", (started,)
                )
            }
            missing = [name for name in required if name not in have]
            summary = (
                f"{niche.name}: short {started} placed {', '.join(placed) or 'nothing'}"
                + (f"; still needs {', '.join(missing)}" if missing else "")
                + f"; today {today_n + (1 if placed else 0)}/{posts_per_day}"
            )
    if open_id and open_id != started:
        first = parse_time(conn.execute(
            "SELECT MIN(posted_at) FROM posts WHERE short_id = ?", (open_id,)
        ).fetchone()[0])
        if (first and first.astimezone(tz).date() == day) or (
            today_n < posts_per_day
            and not (last and now - last < gap)
            and not pause_active(conn, niche.name)
        ):
            placed += place_short(conn, niche, open_id, required, client, local)
        have = {
            item["platform"]
            for item in conn.execute("SELECT platform FROM posts WHERE short_id = ?", (open_id,))
        }
        missing = [name for name in required if name not in have]
        summary += (
            f"; short {open_id} still needs {', '.join(missing)}"
            if missing
            else f"; short {open_id} caught up"
        )
    if fill_if_low and ready_count(conn, niche.name) < ready_min:
        if RENDER["gate"].acquire(blocking=False):
            try:
                short_id, fill_note = fill_one(conn, niche)
            finally:
                RENDER["gate"].release()
        else:
            short_id, fill_note = None, "render already running"
        summary = f"{summary}; {fill_note}" + (f" ready={ready_count(conn, niche.name)}/{ready_min}" if short_id else "")
    if placed and "placed" not in summary:
        summary += f"; placed {', '.join(placed)}"
    return summary


def cmd_place(args: argparse.Namespace) -> int:
    """Post on cadence, release the lock, then fill until each buffer is full."""
    lock_path = ROOT / "nango" / "place.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = lock_path.open("a")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("place already running")
        return 0
    conn = connect()
    forced = getattr(args, "project", None)
    niches = [resolve_niche(forced)] if forced else niche_dirs()
    niches = [path for path in niches if path]
    if not niches:
        print('No niche folder. Pass --project "Aquarius Academy" or Gudasol.', file=sys.stderr)
        return 1
    try:
        notes = [place_niche(conn, niche, fill_if_low=False) for niche in niches]
        summary = " | ".join(notes)
        write_status(conn, summary)
        print(summary)
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()
    lock_path = ROOT / "nango" / "fill.lock"
    lock = lock_path.open("a")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("fill already running")
        return 0
    try:
        for niche in niches:
            cmd_fill(argparse.Namespace(
                project=niche.name, all=True, count=None, source_id=None, note="",
            ))
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()
    return 0


def cmd_skool_place(_: argparse.Namespace) -> int:
    """Post one ready Skool lesson speech for the Chicago day, or retry failed hosts."""
    lock_path = ROOT / "nango" / "skool-place.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = lock_path.open("a")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("skool place already running")
        return 0
    note = skool_promo.place_day(connect())
    print(note)
    return 0


def cmd_skool_generate(args: argparse.Namespace) -> int:
    result = skool_promo.generate_empty(connect(), int(getattr(args, "piece_id", 0) or 0))
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def cmd_hooks(_: argparse.Namespace) -> int:
    """Openings are cut from the source video. This does not download clips."""
    print("Opening is text plus a face from the source video. No outside clips.")
    return 0


def learn_download(url: str, dest: Path) -> bool:
    return download_source(url, dest, (0.0, 60.0))


def _json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    try:
        data = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _send_json(handler: BaseHTTPRequestHandler, code: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.end_headers()
    handler.wfile.write(body)


def api_handle(method: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    conn = connect()
    if method == "GET" and path in ("/api/status", "/api/status/"):
        return 200, status_payload(conn)
    if method == "GET" and path in ("/api/suggestions", "/api/suggestions/"):
        niche = resolve_niche(str(body.get("project") or ""))
        if not niche:
            return 400, {"ok": False, "error": "unknown project"}
        return 200, suggest_sources(conn, niche)
    if method == "GET" and path in ("/api/render", "/api/render/"):
        return 200, {
            "ok": True,
            "on": bool(RENDER["on"]),
            "label": str(RENDER["label"] or ""),
            "pct": int(RENDER["pct"] or 0),
            "title": str(RENDER["title"] or ""),
        }
    if method == "POST" and path in ("/api/fill", "/api/fill/"):
        ns = argparse.Namespace(
            project=body.get("project"),
            all=bool(body.get("all")),
            count=body.get("count"),
            source_id=body.get("source_id"),
        )
        code = cmd_fill(ns)
        note = getattr(ns, "note", "")
        http = 200 if code == 0 else 409 if note == "A render is already running" else 400
        return http, {
            "ok": code == 0,
            "error": None if code == 0 else (note or "fill failed"),
            "note": note,
            "status": status_payload(connect()),
        }
    if method == "POST" and path in ("/api/place", "/api/place/"):
        ns = argparse.Namespace(project=body.get("project") or None)
        code = cmd_place(ns)
        return (200 if code == 0 else 400), {"ok": code == 0, "status": status_payload(connect())}
    if method == "POST" and path in ("/api/post", "/api/post/"):
        ns = argparse.Namespace(short_id=body.get("short_id"), platform=body.get("platform") or "")
        code = cmd_post(ns)
        return (200 if code == 0 else 400), {
            "ok": code == 0,
            "error": None if code == 0 else getattr(ns, "note", "post failed"),
            "status": status_payload(connect()),
        }
    if method == "POST" and path in ("/api/approve", "/api/approve/"):
        ns = argparse.Namespace(short_id=body.get("short_id"))
        code = cmd_approve(ns)
        return (200 if code == 0 else 400), {"ok": code == 0, "status": status_payload(connect())}
    if method == "POST" and path in ("/api/queue/add", "/api/queue/add/"):
        items = body.get("items")
        if not items:
            items = [{"url": body.get("url"), "max": body.get("max", 3)}]
        ns = argparse.Namespace(
            project=body.get("project"),
            url=body.get("url"),
            max=body.get("max", 3),
            items=items,
        )
        code = cmd_queue_add(ns)
        note = getattr(ns, "note", "")
        return (200 if code == 0 else 400), {
            "ok": code == 0,
            "error": None if code == 0 else (note or "queue add failed"),
            "note": note,
            "status": status_payload(connect()),
        }
    if method == "POST" and path in ("/api/queue/order", "/api/queue/order/"):
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids:
            return 400, {"ok": False, "error": "need ids"}
        niche = resolve_niche(body.get("project")) if body.get("project") else None
        if body.get("project") and not niche:
            return 400, {"ok": False, "error": "unknown project"}
        for pos, raw_id in enumerate(ids):
            try:
                short_id = int(raw_id)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "bad short id"}
            row = conn.execute(
                """
                SELECT src.niche FROM shorts s
                JOIN sources src ON src.id = s.source_id
                WHERE s.id = ?
                """,
                (short_id,),
            ).fetchone()
            if not row:
                return 400, {"ok": False, "error": f"unknown short {short_id}"}
            if niche and row["niche"] != niche.name:
                return 400, {"ok": False, "error": "wrong niche"}
            conn.execute("UPDATE shorts SET queue_pos = ? WHERE id = ?", (pos, short_id))
        conn.commit()
        return 200, {"ok": True, "status": status_payload(conn)}
    if method == "POST" and path in ("/api/sources/order", "/api/sources/order/"):
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids:
            return 400, {"ok": False, "error": "need ids"}
        niche = resolve_niche(body.get("project")) if body.get("project") else None
        if body.get("project") and not niche:
            return 400, {"ok": False, "error": "unknown project"}
        for pos, raw_id in enumerate(ids):
            try:
                source_id = int(raw_id)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "bad source id"}
            row = conn.execute("SELECT niche FROM sources WHERE id = ?", (source_id,)).fetchone()
            if not row:
                return 400, {"ok": False, "error": f"unknown source {source_id}"}
            if niche and row["niche"] != niche.name:
                return 400, {"ok": False, "error": "wrong niche"}
            conn.execute("UPDATE sources SET source_pos = ? WHERE id = ?", (pos, source_id))
        conn.commit()
        return 200, {"ok": True, "status": status_payload(conn)}
    if method == "POST" and path in ("/api/sources/remove", "/api/sources/remove/"):
        try:
            source_id = int(body.get("source_id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad source id"}
        row = conn.execute("SELECT id FROM sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            return 400, {"ok": False, "error": "unknown source"}
        conn.execute("UPDATE sources SET status = 'source_removed' WHERE id = ?", (source_id,))
        conn.commit()
        return 200, {"ok": True, "status": status_payload(conn)}
    if method == "POST" and path in ("/api/copy", "/api/copy/"):
        try:
            short_id = int(body.get("short_id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad short id"}
        row = conn.execute(
            """
            SELECT s.id, src.niche FROM shorts s
            JOIN sources src ON src.id = s.source_id
            WHERE s.id = ?
            """,
            (short_id,),
        ).fetchone()
        if not row:
            return 400, {"ok": False, "error": "unknown short"}
        title = str(body.get("post_title") or "").strip()
        if not title:
            return 400, {"ok": False, "error": "title is required"}
        want = post_copy.title_key(title)
        for other in taken_titles(conn, row["niche"], short_id):
            if post_copy.title_key(other) == want:
                return 400, {"ok": False, "error": "that title is already used"}
        description = str(body.get("post_description") or "").strip()
        raw_tags = body.get("post_tags")
        if isinstance(raw_tags, str):
            tags = [part.strip() for part in raw_tags.split(",") if part.strip()]
        elif isinstance(raw_tags, list):
            tags = [str(part).strip() for part in raw_tags if str(part).strip()]
        else:
            tags = []
        conn.execute(
            "UPDATE shorts SET post_title = ?, post_description = ?, post_tags = ? WHERE id = ?",
            (title, description, json.dumps(tags), short_id),
        )
        conn.commit()
        return 200, {"ok": True, "status": status_payload(conn)}
    if method == "POST" and path in ("/api/queue/remove", "/api/queue/remove/"):
        ns = argparse.Namespace(short_id=body.get("short_id"))
        code = cmd_queue_remove(ns)
        return (200 if code == 0 else 400), {"ok": code == 0, "status": status_payload(connect())}
    if method == "POST" and path in ("/api/review", "/api/review/"):
        ns = argparse.Namespace(project=body.get("project") or None)
        code = cmd_review(ns)
        return (200 if code == 0 else 400), {"ok": code == 0, "status": status_payload(connect())}
    if method == "POST" and path in ("/api/hooks", "/api/hooks/"):
        ns = argparse.Namespace(n=int(body.get("n") or 8))
        code = cmd_hooks(ns)
        return (200 if code == 0 else 400), {"ok": code == 0, "status": status_payload(connect())}
    if method == "POST" and path in ("/api/settings", "/api/settings/"):
        niche = resolve_niche(body.get("project"))
        if not niche:
            return 400, {"ok": False, "error": "unknown project"}
        settings = set_settings(
            conn,
            niche.name,
            ready_min=body.get("ready_min"),
            posts_per_day=body.get("posts_per_day"),
            gap_hours=body.get("gap_hours"),
        )
        if isinstance(body.get("destinations"), list):
            set_destinations(conn, niche.name, [str(x) for x in body["destinations"]])
        return 200, {"ok": True, "settings": settings, "status": status_payload(connect())}
    if method == "GET" and path in ("/api/skool", "/api/skool/"):
        return 200, skool_promo.payload(conn)
    if method == "POST" and path in ("/api/skool/generate", "/api/skool/generate/"):
        try:
            piece_id = int(body.get("piece_id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad piece id"}
        result = skool_promo.generate_empty(conn, piece_id)
        return 200, {**result, "skool": skool_promo.payload(connect())}
    if method == "POST" and path in ("/api/skool/save", "/api/skool/save/"):
        try:
            piece_id = int(body.get("piece_id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad piece id"}
        title = str(body.get("title") or "").strip()
        speech = str(body.get("body") or "").strip()
        if not piece_id or not title or not speech:
            return 400, {"ok": False, "error": "title and body required"}
        skool_promo.save_piece(conn, piece_id, title, speech)
        return 200, {"ok": True, "skool": skool_promo.payload(connect())}
    if method == "POST" and path in ("/api/skool/ready", "/api/skool/ready/"):
        try:
            piece_id = int(body.get("piece_id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad piece id"}
        note = skool_promo.mark_ready(conn, piece_id)
        if note:
            return 400, {"ok": False, "error": note, "skool": skool_promo.payload(connect())}
        return 200, {"ok": True, "skool": skool_promo.payload(connect())}
    if method == "POST" and path in ("/api/skool/place", "/api/skool/place/"):
        try:
            piece_id = int(body.get("piece_id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad piece id"}
        platform = str(body.get("platform") or "").strip()
        if piece_id:
            note = skool_promo.place_piece(conn, piece_id, platform)
        else:
            note = skool_promo.place_day(conn)
        return 200, {"ok": True, "note": note, "skool": skool_promo.payload(connect())}
    if method == "GET" and path in ("/api/promo", "/api/promo/"):
        return 200, promo.payload(conn)
    if method == "POST" and path in ("/api/promo/find", "/api/promo/find/"):
        result = promo.find(conn)
        return 200, {**result, "promo": promo.payload(connect())}
    if method == "POST" and path in ("/api/promo/generate", "/api/promo/generate/"):
        try:
            hit_id = int(body.get("id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad hit id"}
        result = promo.generate(
            conn,
            hit_id,
            bool(body.get("shuffle")),
            str(body.get("key") or ""),
            str(body.get("instruction") or ""),
        )
        fresh = promo.payload(connect())
        if result.get("ok") is False:
            return 400, {**result, "promo": fresh}
        return 200, {**result, "promo": fresh}
    if method == "POST" and path in ("/api/promo/save", "/api/promo/save/"):
        try:
            hit_id = int(body.get("id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad hit id"}
        note = promo.save_hit(conn, hit_id, str(body.get("key") or ""), str(body.get("body") or ""))
        if note:
            return 400, {"ok": False, "error": note, "promo": promo.payload(connect())}
        return 200, {"ok": True, "promo": promo.payload(connect())}
    if method == "POST" and path in ("/api/promo/dismiss", "/api/promo/dismiss/"):
        try:
            hit_id = int(body.get("id") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad hit id"}
        note = promo.dismiss(conn, hit_id)
        if note:
            return 400, {"ok": False, "error": note, "promo": promo.payload(connect())}
        return 200, {"ok": True, "promo": promo.payload(connect())}
    if path.startswith("/api/learn"):
        niche = resolve_niche(str(body.get("project") or ""))
        if not niche:
            return 400, {"ok": False, "error": "unknown project"}
        load_project_env(niche)
        if method == "GET" and path in ("/api/learn", "/api/learn/"):
            return 200, strategies.payload(conn, niche.name)
        if method == "POST" and path in ("/api/learn/settings", "/api/learn/settings/"):
            try:
                saved = strategies.set_percents(
                    conn, niche.name, body.get("test_percent", 20), body.get("rotation_percent", 0),
                )
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "percents must be numbers"}
            return 200, {"ok": True, "settings": saved, "learn": strategies.payload(conn, niche.name)}
        if method == "POST" and path in ("/api/learn/pool", "/api/learn/pool/"):
            lesson = body.get("lesson")
            note = strategies.set_pool(
                conn,
                niche.name,
                str(body.get("slug") or ""),
                str(body.get("pool") or ""),
                None if lesson is None else str(lesson),
            )
            if note:
                return 400, {"ok": False, "error": note, "learn": strategies.payload(conn, niche.name)}
            sheet = strategies.sync_sheet(conn, niche.name)
            return 200, {"ok": True, "note": sheet.get("note") or "", "learn": strategies.payload(conn, niche.name)}
        if method == "POST" and path in ("/api/learn/mark", "/api/learn/mark/"):
            try:
                study_id = int(body.get("id") or 0)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "bad study id"}
            note = strategies.mark(conn, niche.name, study_id, str(body.get("status") or ""))
            if note:
                return 400, {"ok": False, "error": note, "learn": strategies.payload(conn, niche.name)}
            return 200, {"ok": True, "learn": strategies.payload(conn, niche.name)}
        if method == "POST" and path in ("/api/learn/find", "/api/learn/find/"):
            try:
                note = refresh_study(conn, niche, force=True)
            except Exception as exc:
                return 400, {"ok": False, "error": str(exc)[:240], "learn": strategies.payload(connect(), niche.name)}
            return 200, {"ok": True, "note": note, "learn": strategies.payload(connect(), niche.name)}
        if method == "POST" and path in ("/api/learn/paste", "/api/learn/paste/"):
            url = str(body.get("url") or "").strip()
            if not youtube_id_from_url(url):
                return 400, {"ok": False, "error": "paste a YouTube URL"}
            result = strategies.learn_url(conn, niche.name, url, learn_download)
            sheet = strategies.sync_sheet(conn, niche.name)
            fresh = strategies.payload(connect(), niche.name)
            if not result.get("ok"):
                return 400, {"ok": False, "error": result.get("error") or "measure failed", "learn": fresh}
            return 200, {"ok": True, "slug": result.get("slug"), "note": sheet.get("note") or "", "learn": fresh}
        if method == "POST" and path in ("/api/learn/pull", "/api/learn/pull/"):
            result = strategies.learn_queued(conn, niche.name, learn_download)
            sheet = strategies.sync_sheet(conn, niche.name)
            fresh = strategies.payload(connect(), niche.name)
            note = f"Learned {len(result.get('learned') or [])}."
            if result.get("errors"):
                note = note + " " + "; ".join(result["errors"])[:400]
            if sheet.get("note"):
                note = note + " " + str(sheet["note"])
            return (200 if result.get("learned") or not result.get("errors") else 400), {
                "ok": bool(result.get("learned") or not result.get("errors")),
                "note": note.strip(),
                "learn": fresh,
            }
        if method == "POST" and path in ("/api/learn/sheet", "/api/learn/sheet/"):
            sheet = strategies.sync_sheet(conn, niche.name)
            return 200, {"ok": bool(sheet.get("ok")), "note": sheet.get("note") or "", "learn": strategies.payload(conn, niche.name)}
        if method == "POST" and path in ("/api/learn/inventory", "/api/learn/inventory/"):
            strategies.read_inventory()
            return 200, strategies.payload(conn, niche.name)
        if method == "POST" and path in ("/api/learn/block", "/api/learn/block/"):
            name = str(body.get("name") or "").strip()
            if not name:
                return 400, {"ok": False, "error": "name is required"}
            description = str(body.get("description") or body.get("title") or name)
            slug = strategies.write_template(
                conn,
                niche.name,
                str(body.get("title") or name),
                {"techniques": description, "moviepy_hint": "none"},
                source_kind="catalog",
            )
            return 200, {"ok": True, "slug": slug, "learn": strategies.payload(conn, niche.name)}
        return 404, {"ok": False, "error": "not found"}
    return 404, {"ok": False, "error": "not found"}


class DeskHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            return

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def do_OPTIONS(self) -> None:  # noqa: N802
        _send_json(self, 200, {"ok": True})

    def do_GET(self) -> None:  # noqa: N802
        path, _, query = self.path.partition("?")
        media = re.fullmatch(r"/api/media/(\d+)", path)
        try:
            if media:
                self._serve_media(int(media.group(1)))
                return
            code, payload = api_handle("GET", path, dict(urllib.parse.parse_qsl(query)))
            _send_json(self, code, payload)
        except ConnectionError:
            return
        except Exception as exc:
            try:
                _send_json(self, 500, {"ok": False, "error": str(exc)})
            except ConnectionError:
                return

    def _serve_media(self, short_id: int) -> None:
        conn = connect()
        row = conn.execute("SELECT path FROM shorts WHERE id = ?", (short_id,)).fetchone()
        if not row or not row["path"]:
            _send_json(self, 404, {"ok": False, "error": "missing short"})
            return
        path = (ROOT / row["path"]).resolve()
        if not str(path).startswith(str(ROOT.resolve())) or not path.is_file():
            _send_json(self, 404, {"ok": False, "error": "missing file"})
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        status = 200
        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            spec = range_header.split("=", 1)[1].split(",", 1)[0]
            left, _, right = spec.partition("-")
            if left.strip():
                start = max(0, int(left))
            if right.strip():
                end = min(size - 1, int(right))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(1024 * 256, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except ConnectionError:
                    return
                remaining -= len(chunk)

    def do_POST(self) -> None:  # noqa: N802
        body = _json_body(self)
        try:
            code, payload = api_handle("POST", self.path.split("?", 1)[0], body)
        except Exception as exc:
            code, payload = 500, {"ok": False, "error": str(exc)}
        try:
            _send_json(self, code, payload)
        except ConnectionError:
            return


def cmd_rescore(args: argparse.Namespace) -> int:
    """Rerank sources that still have unposted shorts. Drop a short with no grip and cut a replacement."""
    conn = connect()
    if args.project:
        niches = [resolve_niche(args.project)]
        if not niches[0]:
            print(f"unknown project {args.project}", file=sys.stderr)
            return 1
    else:
        niches = niche_dirs()
    failed = False
    for niche in niches:
        if niche is None:
            continue
        load_project_env(niche)
        sources = conn.execute(
            """
            SELECT DISTINCT src.id, src.youtube_id, src.duration_sec
            FROM sources src
            JOIN shorts s ON s.source_id = src.id
            WHERE src.niche = ?
              AND s.status IN ('rendered', 'awaiting_approval')
              AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.short_id = s.id)
            ORDER BY src.id
            """,
            (niche.name,),
        ).fetchall()
        removed = 0
        for src in sources:
            blob = niche / "sources" / f"{src['youtube_id']}.transcript.json"
            if not blob.is_file():
                print(f"{niche.name}: no transcript for {src['youtube_id']}")
                continue
            try:
                payload = json.loads(blob.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                print(f"{niche.name}: bad transcript {src['youtube_id']}")
                continue
            duration = float(src["duration_sec"] or 0)
            if duration <= 0:
                media = source_path(niche, src["youtube_id"])
                if not media.is_file():
                    media = media.with_suffix(".m4a")
                duration = shorts.probe_duration(media) if media.is_file() else 0.0
            windows = shorts.windows_from_transcript(payload, duration or 0.0)
            full = conn.execute("SELECT * FROM sources WHERE id = ?", (int(src["id"]),)).fetchone()
            spans = [
                (float(row["start_sec"]), float(row["end_sec"]))
                for row in conn.execute(
                    "SELECT start_sec, end_sec FROM shorts WHERE source_id = ?",
                    (int(src["id"]),),
                )
            ]
            _chosen, why = clip_pick.best(
                conn, niche, full, payload.get("words") or [], windows, spans, refresh=True,
            )
            print(f"{niche.name}: ranked {src['youtube_id']} ({why})")
            if why == "rank failed":
                failed = True
                continue
            gone = clip_pick.drop_weak(conn, int(src["id"]))
            removed += len(gone)
            for short_id in gone:
                print(f"removed short {short_id}: no course or density grip")
            spans = [
                (float(row["start_sec"]), float(row["end_sec"]))
                for row in conn.execute(
                    "SELECT start_sec, end_sec FROM shorts WHERE source_id = ?",
                    (int(src["id"]),),
                )
            ]
            if clip_pick.pending(conn, int(src["id"]), spans):
                conn.execute("UPDATE sources SET status = 'new' WHERE id = ?", (int(src["id"]),))
            elif gone:
                conn.execute(
                    "UPDATE sources SET status = 'cut' WHERE id = ? AND status != 'source_removed'",
                    (int(src["id"]),),
                )
            conn.commit()
        for _ in range(removed):
            short_id, note = fill_one(conn, niche)
            print(note)
            if not short_id:
                failed = True
                break
    return 1 if failed else 0


def cmd_learn(args: argparse.Namespace) -> int:
    conn = connect()
    niche = resolve_niche(args.project)
    if not niche:
        print(f"unknown project {args.project}", file=sys.stderr)
        return 1
    if args.url:
        result = strategies.learn_url(conn, niche.name, args.url, learn_download)
        print(json.dumps({k: v for k, v in result.items() if k != "pattern"}, indent=2))
        if result.get("ok"):
            print(strategies.sync_sheet(conn, niche.name).get("note") or "")
        return 0 if result.get("ok") else 1
    print(refresh_study(conn, niche, force=True))
    return 0


def cmd_serve(_: argparse.Namespace) -> int:
    server = ThreadingHTTPServer((SERVE_HOST, SERVE_PORT), DeskHandler)
    print(f"CEO desk API on http://{SERVE_HOST}:{SERVE_PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="Cut one short into the ready buffer (no upload)")
    run.add_argument(
        "--project",
        help='Niche folder name, e.g. "Aquarius Academy" or Gudasol',
    )
    fill = sub.add_parser("fill", help="Cut into the ready buffer until ready_min")
    fill.add_argument("--project", help='Niche folder name, e.g. "Aquarius Academy" or Gudasol')
    fill.add_argument("--all", action="store_true", help="Keep cutting until the buffer is full")
    sub.add_parser("status", help="Print data/ceo-status.md")
    review = sub.add_parser("review", help="Weekly effect prune/promote for a niche")
    review.add_argument(
        "--project",
        help='Niche folder name, e.g. "Aquarius Academy" or Gudasol (default: all)',
    )
    approve = sub.add_parser("approve", help="Mark a short rendered (ready to place)")
    approve.add_argument("short_id")
    post = sub.add_parser("post", help="Upload one short to every publishable destination now")
    post.add_argument("short_id")
    post.add_argument("--platform", default="", help="Retry one destination, e.g. youtube")
    qadd = sub.add_parser("queue-add", help="Add a YouTube URL as a source for fill")
    qadd.add_argument("--project", required=True)
    qadd.add_argument("--url", required=True)
    qadd.add_argument("--max", type=int, default=3, help="Shorts to cut from this video (default 3)")
    qrm = sub.add_parser("queue-remove", help="Remove a short from the ready queue")
    qrm.add_argument("short_id")
    fetch = sub.add_parser("hooks", help="Openings are cut from the source; this does not download clips")
    fetch.add_argument("--n", type=int, default=8, help="How many new clips to bring in")
    place = sub.add_parser("place", help="Post on cadence for one or every niche, then fill one if low")
    place.add_argument("--project", default=None, help="Niche folder; omit for every niche")
    sub.add_parser("skool-place", help="Post one ready Skool lesson speech for the Chicago day")
    skool_gen = sub.add_parser("skool-generate", help="Draft empty Skool lesson speeches without posting")
    skool_gen.add_argument("--piece-id", type=int, default=0, help="One piece id; omit for every empty row")
    sub.add_parser("serve", help="Local JSON API for the CEO desk (127.0.0.1:8765)")
    rescore = sub.add_parser(
        "rescore",
        help="Rerank unposted shorts, drop any with no course or density grip, and cut a replacement",
    )
    rescore.add_argument("--project", default="", help="Niche folder; omit for every niche")
    learn = sub.add_parser("learn", help="Find outlier Shorts, or measure one YouTube URL into a draft")
    learn.add_argument("--project", required=True)
    learn.add_argument("--url", default="", help="Measure this video into a draft strategy")
    args = parser.parse_args()
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "fill":
        return cmd_fill(args)
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "review":
        return cmd_review(args)
    if args.cmd == "hooks":
        return cmd_hooks(args)
    if args.cmd == "place":
        return cmd_place(args)
    if args.cmd == "skool-place":
        return cmd_skool_place(args)
    if args.cmd == "skool-generate":
        return cmd_skool_generate(args)
    if args.cmd == "post":
        return cmd_post(args)
    if args.cmd == "queue-add":
        return cmd_queue_add(args)
    if args.cmd == "queue-remove":
        return cmd_queue_remove(args)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "rescore":
        return cmd_rescore(args)
    if args.cmd == "learn":
        return cmd_learn(args)
    return cmd_approve(args)


if __name__ == "__main__":
    raise SystemExit(main())
