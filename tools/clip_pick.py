"""Rank transcript windows before a short is cut.

One Gemini call per source, cached in clip_picks. That call also returns the
opening lines (cloud and ask) and the thumbnail words. A window with no course and no density is not
cut. The Clip_Picks sheet can mark a row pick or skip.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import hooks

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".cursor" / "skills" / "clip-pick" / "SKILL.md"
CLASSROOM = "https://www.skool.com/aquarius-academy-activation-9690/classroom"
HEADERS = (
    "niche",
    "youtube_id",
    "channel",
    "handle",
    "site",
    "start_sec",
    "end_sec",
    "score",
    "course",
    "density",
    "why",
    "status",
    "short_id",
    "lines",
)
_SOCIAL = (
    "instagram.com",
    "facebook.com",
    "fb.com",
    "fb.me",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
    "linkedin.com",
    "patreon.com",
    "discord.gg",
    "discord.com",
    "spotify.com",
    "music.apple.com",
    "wikipedia.org",
    "linktr.ee",
    "t.me",
)
_BUMPER = re.compile(
    r"welcome to|presented by|my guest today|this is london real|check out our website|for more information about",
    re.I,
)
_CODE = re.compile(r"\b(POI\d{3}|[A-Z]\d{3})\b")


def _overlap(a0: float, a1: float, b0: float, b1: float) -> bool:
    return min(a1, b1) - max(a0, b0) > 5


def choose(rows: list[dict[str, Any]], used: list[tuple[float, float]]) -> dict[str, Any] | None:
    """Highest unused gripped window. A sheet pick beats the score."""
    open_rows: list[dict[str, Any]] = []
    for row in rows:
        status = str(row.get("status") or "")
        if status in ("skip", "cut"):
            continue
        gripped = bool(str(row.get("course") or "").strip() or str(row.get("density") or "").strip())
        if status != "pick" and not gripped:
            continue
        if any(_overlap(float(row["start"]), float(row["end"]), a, b) for a, b in used):
            continue
        open_rows.append(row)
    forced = [row for row in open_rows if str(row.get("status") or "") == "pick"]
    pool = forced or open_rows
    if not pool:
        return None
    return max(pool, key=lambda row: float(row.get("score") or 0))


def parse_rank(text: str) -> list[dict[str, Any]] | None:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        found = re.search(r"\{.*\}", raw, re.S)
        if not found:
            return None
        try:
            data = json.loads(found.group(0))
        except json.JSONDecodeError:
            return None
    picks = data.get("picks") if isinstance(data, dict) else data
    if not isinstance(picks, list):
        return None
    rows: list[dict[str, Any]] = []
    for item in picks:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
            score = float(item.get("score") or 0)
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        code = ""
        found_code = _CODE.search(str(item.get("course") or ""))
        if found_code:
            code = found_code.group(1)
        density = ""
        found_density = re.search(r"\b(1[0-3]|[1-9])\b", str(item.get("density") or ""))
        if found_density:
            density = found_density.group(1)
        if not code and not density:
            continue
        why = re.sub(r"\s+", " ", str(item.get("why") or "")).strip()
        packed: dict[str, list[str]] = {}
        blob = item.get("lines")
        if isinstance(blob, dict):
            for name in ("cloud", "ask"):
                got = hooks.lines_for(blob.get(name), name)
                if got:
                    packed[name] = got
            got = hooks.lines_for(blob.get("thumb"), "cloud")
            if got:
                packed["thumb"] = got
        elif isinstance(blob, list):
            got = hooks.lines_for(blob, "cloud")
            if got:
                packed["cloud"] = got
        rows.append(
            {
                "start": start,
                "end": end,
                "score": max(0.0, min(100.0, score)),
                "course": code,
                "density": density,
                "why": why[:300],
                "lines": packed,
                "status": "candidate",
            }
        )
    rows.sort(key=lambda row: row["score"], reverse=True)
    return rows[:6]


def worth_sending(text: str) -> bool:
    if _BUMPER.search(text or "") and len((text or "").split()) < 90:
        return False
    return True


def spread(windows: list[tuple[float, float]], limit: int = 12) -> list[tuple[float, float]]:
    if len(windows) <= limit:
        return list(windows)
    if limit < 2:
        return [windows[len(windows) // 2]]
    picked: list[tuple[float, float]] = []
    for i in range(limit):
        window = windows[round(i * (len(windows) - 1) / (limit - 1))]
        if window not in picked:
            picked.append(window)
    return picked


def fit_span(
    words: list[dict[str, Any]],
    start: float,
    end: float,
    candidates: list[tuple[float, float]],
) -> tuple[float, float] | None:
    mid = (float(start) + float(end)) / 2
    host = None
    for a, b in candidates:
        if a - 1 <= mid <= b + 1:
            host = (float(a), float(b))
            break
    if not host:
        return None
    a, b = host
    start = min(max(float(start), a), b)
    end = min(max(float(end), start), b)
    if end - start < 15:
        end = min(b, start + 15)
        start = max(a, end - 15)
    if end - start > 180:
        end = min(b, start + 180)
        start = max(a, end - 180)
    if end - start < 15:
        return None
    inside = [
        w
        for w in words
        if float(w.get("end") or 0) > start and float(w.get("start") or 0) < end
    ]
    if len(inside) < 8:
        return None
    start = max(a, float(inside[0].get("start") or start) - 0.08)
    end = min(b, float(inside[-1].get("end") or end) + 0.12)
    if end - start < 15 or end - start > 180:
        return None
    return (round(start, 2), round(end, 2))


def site_from_about(html: str) -> str:
    """Official site from a YouTube channel about page. Empty when none is listed."""
    found = re.findall(
        r'channelExternalLinkViewModel":\{"title":\{"content":"((?:\\.|[^"\\])*)"\},"link":\{"content":"((?:\\.|[^"\\])*)"',
        html or "",
    )
    if not found:
        same = re.search(r'"sameAs":\[(.*?)\]', html or "", re.S)
        if same:
            found = [("", item) for item in re.findall(r'"(https?:[^"]+)"', same.group(1))]
    sites: list[tuple[int, str]] = []
    for title, link in found:
        try:
            title = json.loads(f'"{title}"')
            link = json.loads(f'"{link}"')
        except json.JSONDecodeError:
            pass
        link = str(link or "").strip()
        if not link or link.startswith("/"):
            continue
        if "://" not in link:
            link = "https://" + link
        host = urllib.parse.urlparse(link).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        if any(host == name or host.endswith("." + name) for name in _SOCIAL):
            continue
        rank = 0 if re.search(r"website|official", str(title), re.I) else 1
        sites.append((rank, link))
    if not sites:
        return ""
    sites.sort(key=lambda item: item[0])
    return sites[0][1]


def comment_body(course_url: str, person_url: str) -> str:
    lines = ["The course that carries this is here.", course_url or CLASSROOM]
    if person_url:
        lines.extend(["", person_url])
    return "\n".join(lines)


def _courses() -> list[dict[str, str]]:
    import skool_promo

    rows = []
    try:
        published = skool_promo.published_courses()
    except Exception:
        published = []
    for row in published:
        rows.append(
            {
                "code": str(row.get("code") or ""),
                "title": str(row.get("title") or ""),
                "url": str(row.get("url") or ""),
            }
        )
    return rows


def course_url(code: str) -> str:
    want = (code or "").strip().lower()
    if not want:
        return CLASSROOM
    for row in _courses():
        if row["code"].lower() == want and row["url"]:
            return row["url"]
    return CLASSROOM


def _excerpt(words: list[dict[str, Any]], start: float, end: float) -> str:
    parts = [
        str(w.get("text") or "").strip()
        for w in words
        if float(w.get("end") or 0) > start and float(w.get("start") or 0) < end and str(w.get("text") or "").strip()
    ]
    text = re.sub(r"\s+", " ", " ".join(parts)).strip()
    if len(text) <= 700:
        return text
    return text[:699].rstrip() + "…"


def _load(conn: sqlite3.Connection, source_id: int) -> list[dict[str, Any]]:
    rows = []
    for row in conn.execute(
        """
        SELECT start_sec, end_sec, score, course, density, why, status, short_id
        FROM clip_picks WHERE source_id = ?
        """,
        (source_id,),
    ):
        rows.append(
            {
                "start": float(row["start_sec"]),
                "end": float(row["end_sec"]),
                "score": float(row["score"] or 0),
                "course": row["course"] or "",
                "density": row["density"] or "",
                "why": row["why"] or "",
                "status": row["status"] or "candidate",
                "short_id": row["short_id"],
            }
        )
    return rows


def _save(conn: sqlite3.Connection, source_id: int, rows: list[dict[str, Any]]) -> None:
    kept = {
        (round(float(row["start_sec"]), 2), round(float(row["end_sec"]), 2)): row["status"]
        for row in conn.execute(
            "SELECT start_sec, end_sec, status FROM clip_picks WHERE source_id = ? AND status IN ('pick', 'skip', 'cut')",
            (source_id,),
        )
    }
    conn.execute("DELETE FROM clip_picks WHERE source_id = ? AND status = 'candidate'", (source_id,))
    for row in rows:
        key = (round(float(row["start"]), 2), round(float(row["end"]), 2))
        encoded = json.dumps(row["lines"], ensure_ascii=False) if row.get("lines") else ""
        if key in kept:
            if encoded:
                conn.execute(
                    "UPDATE clip_picks SET lines = ? WHERE source_id = ? AND start_sec = ? AND end_sec = ?",
                    (encoded, source_id, key[0], key[1]),
                )
            continue
        conn.execute(
            """
            INSERT INTO clip_picks (source_id, start_sec, end_sec, score, course, density, why, lines, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'candidate')
            ON CONFLICT(source_id, start_sec, end_sec) DO UPDATE SET
                score = excluded.score,
                course = excluded.course,
                density = excluded.density,
                why = excluded.why,
                lines = excluded.lines
            """,
            (
                source_id,
                key[0],
                key[1],
                float(row["score"]),
                row.get("course") or "",
                row.get("density") or "",
                row.get("why") or "",
                encoded,
            ),
        )
    conn.commit()


def _ask(source_title: str, words: list[dict[str, Any]], windows: list[tuple[float, float]]) -> list[dict[str, Any]] | None:
    if not SKILL.is_file():
        return None
    sending = [window for window in windows if worth_sending(_excerpt(words, window[0], window[1]))]
    if not sending:
        sending = list(windows)
    chosen = spread(sending, 12)
    blocks = []
    for n, (a, b) in enumerate(chosen, start=1):
        blocks.append(f"{n}. {a:.2f}-{b:.2f}\n{_excerpt(words, a, b)}")
    catalog = "\n".join(f"- {row['code']} {row['title']}".rstrip() for row in _courses() if row["code"])
    user = (
        f"Source title: {source_title}\n\n"
        f"Published courses:\n{catalog or '- (none)'}\n\n"
        f"Windows:\n\n" + "\n\n".join(blocks)
    )
    from agy import ask

    text = ""
    for model in ("gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon", "gemini-4-argon"):
        try:
            text = ask(SKILL.read_text(encoding="utf-8"), user, model, timeout=180)
        except Exception:
            text = ""
        if text:
            break
    if not text:
        return None
    parsed = parse_rank(text)
    if parsed is None:
        return None
    fitted = []
    for row in parsed:
        span = fit_span(words, row["start"], row["end"], list(windows))
        if not span:
            continue
        row["start"], row["end"] = span
        fitted.append(row)
    return fitted


def _ssl() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=certifi.where() if certifi else None)


def _info(niche: Path, youtube_id: str) -> dict[str, Any]:
    folder = niche / "sources"
    for name in (f"{youtube_id}.info.json", f"{youtube_id}.mp4.info.json", f"{youtube_id}.m4a.info.json"):
        path = folder / name
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}
    return {}


def _ytdlp_identity(url: str) -> dict[str, str]:
    binary = shutil.which("yt-dlp") or "/opt/homebrew/bin/yt-dlp"
    if not binary or not Path(binary).is_file():
        return {}
    try:
        raw = subprocess.check_output(
            [
                binary, "--skip-download", "--no-warnings", "--print",
                "%(channel)s\t%(uploader_id)s\t%(uploader_url)s\t%(channel_url)s",
                url,
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=90,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return {}
    line = raw.strip().splitlines()[-1] if raw.strip() else ""
    parts = line.split("\t")
    if len(parts) < 4:
        return {}
    return {"channel": parts[0], "uploader_id": parts[1], "uploader_url": parts[2], "channel_url": parts[3]}


def _about(url: str) -> str:
    if not url:
        return ""
    about = url.rstrip("/")
    if not about.endswith("/about"):
        about += "/about"
    req = urllib.request.Request(about, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=30, context=_ssl()) as resp:
            return resp.read().decode("utf-8", "replace")
    except (OSError, urllib.error.URLError):
        return ""


def channel_credit(conn: sqlite3.Connection, niche: Path, source_id: int, youtube_id: str, watch: str) -> None:
    row = conn.execute(
        "SELECT uploader, handle, site FROM sources WHERE id = ?",
        (source_id,),
    ).fetchone()
    if not row:
        return
    handle = row["handle"] or ""
    uploader = row["uploader"] or ""
    page = ""
    if not handle:
        meta = _info(niche, youtube_id) or _ytdlp_identity(watch)
        uploader = str(meta.get("channel") or meta.get("uploader") or uploader)
        raw_handle = str(meta.get("uploader_id") or "")
        page = str(meta.get("uploader_url") or meta.get("channel_url") or "")
        if raw_handle.startswith("@"):
            handle = raw_handle
        elif "/@" in page:
            handle = "@" + page.split("/@", 1)[1].split("/", 1)[0]
        if handle or uploader:
            conn.execute(
                "UPDATE sources SET uploader = ?, handle = ? WHERE id = ?",
                (uploader, handle, source_id),
            )
            conn.commit()
    if row["site"] is not None:
        return
    if not page:
        meta = _info(niche, youtube_id) or _ytdlp_identity(watch)
        page = str(meta.get("uploader_url") or meta.get("channel_url") or "")
        if not page and handle:
            page = "https://www.youtube.com/" + handle
    html = _about(page)
    if not html:
        return
    conn.execute("UPDATE sources SET site = ? WHERE id = ?", (site_from_about(html), source_id))
    conn.commit()


def sync_sheet(conn: sqlite3.Connection, niche: str) -> None:
    import strategies

    try:
        sheet_id, info = strategies._google(niche)
        token = strategies._sheet_token(info)
    except Exception:
        return
    meta = strategies._sheet_request(
        token, "GET",
        f"https://sheets.googleapis.com/v4/spreadsheets/{urllib.parse.quote(sheet_id)}?fields=sheets.properties.title",
    )
    titles = {str((sheet.get("properties") or {}).get("title") or "") for sheet in meta.get("sheets") or []}
    if "Clip_Picks" not in titles:
        strategies._sheet_request(
            token, "POST",
            f"https://sheets.googleapis.com/v4/spreadsheets/{urllib.parse.quote(sheet_id)}:batchUpdate",
            {"requests": [{"addSheet": {"properties": {"title": "Clip_Picks"}}}]},
        )
    try:
        grid = strategies.read_tab(niche, "Clip_Picks", "A1:M")
    except Exception:
        grid = []
    header = [item.strip().lower() for item in (grid[0] if grid else [])]
    index = {name: i for i, name in enumerate(header)}
    if {"youtube_id", "start_sec", "status"} <= set(index):
        for raw in grid[1:]:
            def at(name: str, raw: list[str] = raw) -> str:
                i = index[name]
                return raw[i].strip() if i < len(raw) else ""

            status = at("status").lower()
            if status not in ("pick", "skip"):
                continue
            try:
                start = float(at("start_sec"))
            except ValueError:
                continue
            src = conn.execute(
                "SELECT id FROM sources WHERE niche = ? AND youtube_id = ?",
                (at("niche") if "niche" in index and at("niche") else niche, at("youtube_id")),
            ).fetchone()
            if not src:
                continue
            conn.execute(
                """
                UPDATE clip_picks SET status = ?
                WHERE source_id = ? AND ABS(start_sec - ?) < 1.5 AND status != 'cut'
                """,
                (status, int(src["id"]), start),
            )
        conn.commit()
    values = [list(HEADERS)]
    for row in conn.execute(
        """
        SELECT src.niche, src.youtube_id, src.uploader, src.handle, src.site,
               p.start_sec, p.end_sec, p.score, p.course, p.density, p.why, p.status, p.short_id, p.lines
        FROM clip_picks p JOIN sources src ON src.id = p.source_id
        ORDER BY src.niche, src.id, p.score DESC, p.start_sec
        """,
    ):
        values.append(
            [
                row["niche"] or "",
                row["youtube_id"] or "",
                row["uploader"] or "",
                row["handle"] or "",
                row["site"] or "",
                f"{float(row['start_sec']):.2f}",
                f"{float(row['end_sec']):.2f}",
                f"{float(row['score'] or 0):.0f}",
                row["course"] or "",
                row["density"] or "",
                re.sub(r"\s+", " ", row["why"] or ""),
                row["status"] or "",
                "" if row["short_id"] is None else str(row["short_id"]),
                row["lines"] or "",
            ]
        )
    strategies._sheet_request(
        token, "POST",
        "https://sheets.googleapis.com/v4/spreadsheets/"
        f"{urllib.parse.quote(sheet_id)}/values/{urllib.parse.quote('Clip_Picks!A1:N')}:clear",
        {},
    )
    strategies.write_range(niche, "Clip_Picks", "A1", values)


def best(
    conn: sqlite3.Connection,
    niche: Path,
    src: sqlite3.Row,
    words: list[dict[str, Any]],
    windows: list[tuple[float, float]],
    used: list[tuple[float, float]],
    refresh: bool = False,
) -> tuple[tuple[float, float] | None, str]:
    source_id = int(src["id"])
    if not windows:
        return None, "no grip"
    watch = src["url"] or f"https://www.youtube.com/watch?v={src['youtube_id']}"
    try:
        channel_credit(conn, niche, source_id, src["youtube_id"], watch)
    except Exception as exc:
        print(f"channel credit skipped: {exc}")
    rows = [] if refresh else _load(conn, source_id)
    if refresh or not rows:
        fresh = _ask(str(src["title"] or src["youtube_id"]), words, windows)
        if fresh is None:
            return None, "rank failed"
        _save(conn, source_id, fresh)
        rows = _load(conn, source_id)
    try:
        sync_sheet(conn, niche.name)
        rows = _load(conn, source_id)
    except Exception as exc:
        print(f"clip sheet skipped: {exc}")
    hit = choose(rows, used)
    if not hit:
        return None, "no grip"
    return (float(hit["start"]), float(hit["end"])), "ranked"


def pending(conn: sqlite3.Connection, source_id: int, used: list[tuple[float, float]]) -> bool:
    return choose(_load(conn, source_id), used) is not None


def mark_cut(conn: sqlite3.Connection, source_id: int, start: float, end: float, short_id: int) -> None:
    row = conn.execute(
        """
        SELECT id FROM clip_picks
        WHERE source_id = ? AND start_sec < ? AND end_sec > ?
        ORDER BY ABS((start_sec + end_sec) / 2 - ?)
        LIMIT 1
        """,
        (source_id, end, start, (start + end) / 2),
    ).fetchone()
    if not row:
        return
    conn.execute(
        "UPDATE clip_picks SET status = 'cut', short_id = ? WHERE id = ?",
        (short_id, int(row["id"])),
    )
    conn.commit()


def drop_weak(conn: sqlite3.Connection, source_id: int) -> list[int]:
    """Unposted shorts that match no gripped window. Does not delete the source file."""
    rows = _load(conn, source_id)
    removed: list[int] = []
    for short in conn.execute(
        """
        SELECT id, start_sec, end_sec FROM shorts
        WHERE source_id = ? AND status IN ('rendered', 'awaiting_approval')
          AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.short_id = shorts.id)
        """,
        (source_id,),
    ):
        start = float(short["start_sec"])
        end = float(short["end_sec"])
        keep = False
        for row in rows:
            if row["status"] == "skip":
                continue
            if row["status"] != "pick" and not (row["course"] or row["density"]):
                continue
            if _overlap(start, end, row["start"], row["end"]):
                keep = True
                break
        if keep:
            continue
        conn.execute("UPDATE shorts SET status = 'removed' WHERE id = ?", (int(short["id"]),))
        removed.append(int(short["id"]))
    conn.commit()
    return removed


def comment_for(conn: sqlite3.Connection, short_id: int) -> str:
    row = conn.execute(
        """
        SELECT src.handle, src.site, p.course
        FROM shorts s
        JOIN sources src ON src.id = s.source_id
        LEFT JOIN clip_picks p ON p.short_id = s.id
        WHERE s.id = ?
        ORDER BY p.score DESC
        LIMIT 1
        """,
        (short_id,),
    ).fetchone()
    if not row:
        return ""
    person = (row["site"] or "").strip()
    if not person and row["handle"]:
        person = "https://www.youtube.com/" + str(row["handle"])
    return comment_body(course_url(row["course"] or ""), person)
