"""Skool course lesson promotion: queue, draft, place to long-form hosts.

Reads published courses from the janitor checkout. Does not write that repo.
Separate from the shorts cadence in ceo.py place.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import sqlite3
import time
import urllib.parse
import urllib.request

from agy import ask
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
JANITOR = Path("/Users/fresh/Dropbox/htdocs/janitor")
COURSES = JANITOR / "content" / "courses"
ORDER = COURSES / "_end" / "order.md"
LEDGER = JANITOR / "state" / "ledger.json"
SKILL = ROOT / ".cursor" / "skills" / "skool-articles" / "SKILL.md"
JANITOR_ENV = JANITOR / ".env"
ACADEMY = ROOT / "Aquarius Academy"
CLASSROOM = "https://www.skool.com/aquarius-academy-activation-9690/classroom"
CHICAGO = ZoneInfo("America/Chicago")
HOSTS = ("hive", "reddit", "linkedin", "wordpress", "ghost", "devto", "hashnode")


def _env(path: Path, name: str) -> str:
    if not path.is_file():
        return ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip().strip("'").strip('"')
    return ""


def _utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _chicago_day() -> str:
    return datetime.now(CHICAGO).date().isoformat()


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS skool_pieces (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL,
            slug TEXT NOT NULL,
            lesson TEXT NOT NULL,
            lesson_title TEXT,
            youtube TEXT,
            position INTEGER NOT NULL,
            title TEXT,
            body TEXT,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(code, lesson)
        );
        CREATE TABLE IF NOT EXISTS skool_posts (
            id INTEGER PRIMARY KEY,
            piece_id INTEGER NOT NULL REFERENCES skool_pieces(id),
            platform TEXT NOT NULL,
            platform_id TEXT,
            url TEXT,
            error TEXT,
            posted_at TEXT,
            UNIQUE(piece_id, platform)
        );
        """
    )
    conn.commit()


def _front(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    meta: dict[str, str] = {}
    for line in text[3:end].splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, text[end + 4 :].lstrip("\n")


def _order() -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    if not ORDER.is_file():
        return rows
    for raw in ORDER.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            rows.append((parts[0], parts[1]))
    return rows


def _ledger() -> dict[str, Any]:
    if not LEDGER.is_file():
        return {}
    data = json.loads(LEDGER.read_text(encoding="utf-8"))
    return data.get("courses") or {} if isinstance(data, dict) else {}


def published_courses() -> list[dict[str, Any]]:
    book = _ledger()
    out: list[dict[str, Any]] = []
    for code, slug in _order():
        saved = book.get(slug) or {}
        url = str(saved.get("url") or "").strip()
        course_md = COURSES / slug / "course.md"
        if not course_md.is_file():
            continue
        meta, body = _front(course_md.read_text(encoding="utf-8"))
        if int(saved.get("state") or 0) != 2 or not url:
            continue
        lessons = film_lessons(slug)
        out.append(
            {
                "code": code,
                "slug": slug,
                "title": meta.get("title") or slug,
                "url": url,
                "playlist": meta.get("playlist") or "",
                "blurb": body.strip(),
                "lessons": lessons,
            }
        )
    return out


def film_lessons(slug: str) -> list[dict[str, str]]:
    folder = COURSES / slug
    if not folder.is_dir():
        return []
    rows: list[dict[str, str]] = []
    for path in sorted(folder.glob("*.md")):
        if path.name == "course.md":
            continue
        stem = path.stem
        num = stem.split("-", 1)[0]
        if not num.isdigit() or int(num) < 1 or int(num) > 97:
            continue
        meta, body = _front(path.read_text(encoding="utf-8"))
        title = re.sub(r"^[^\w]+", "", meta.get("title") or stem).strip() or stem
        rows.append(
            {
                "lesson": path.name,
                "stem": stem,
                "title": title,
                "youtube": meta.get("youtube") or "",
                "body": body,
                "order": int(num),
            }
        )
    rows.sort(key=lambda row: row["order"])
    return rows


def sync_queue(conn: sqlite3.Connection) -> int:
    ensure_tables(conn)
    courses = published_courses()
    have = {
        (row["code"], row["lesson"]): int(row["id"])
        for row in conn.execute("SELECT id, code, lesson FROM skool_pieces")
    }
    queues = [film_lessons(course["slug"]) for course in courses]
    added = 0
    position = int(conn.execute("SELECT COALESCE(MAX(position), -1) FROM skool_pieces").fetchone()[0]) + 1
    depth = max((len(q) for q in queues), default=0)
    for i in range(depth):
        for course, lessons in zip(courses, queues):
            if i >= len(lessons):
                continue
            lesson = lessons[i]
            key = (course["code"], lesson["lesson"])
            if key in have:
                continue
            now = _utc()
            conn.execute(
                """
                INSERT INTO skool_pieces
                (code, slug, lesson, lesson_title, youtube, position, title, body, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'empty', ?, ?)
                """,
                (
                    course["code"],
                    course["slug"],
                    lesson["lesson"],
                    lesson["title"],
                    lesson["youtube"],
                    position,
                    f"{course['code']} · {lesson['title']}",
                    "",
                    now,
                    now,
                ),
            )
            have[key] = 0
            position += 1
            added += 1
    conn.commit()
    return added


def _transcript(slug: str, stem: str) -> str:
    path = COURSES / slug / "sources" / f"{stem}.gemini-prompt.json"
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return ""
    user = str(data.get("user") or "")
    mark = "What the teacher actually said"
    if mark in user:
        return user.split(mark, 1)[1][:12000]
    if "These are the public full texts" in user:
        return user[user.find("These are the public full texts") :][:8000]
    return user[:8000]


def _ask(code: str, lesson: dict[str, str], slug: str) -> tuple[str, str, str]:
    if not SKILL.is_file():
        return "", "", "missing skool-articles skill"
    tier = ["gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon", "gemini-4-argon"]
    main = _env(JANITOR_ENV, "GEMINI_MODEL")
    if not main:
        return "", "", "GEMINI_MODEL missing"
    models = [main] if main in tier else []
    models.extend(name for name in tier if name not in models)
    hearing = _transcript(slug, lesson["stem"])
    lesson_text = lesson["body"]
    if len(lesson_text) > 6000:
        lesson_text = lesson_text[:6000] + "\n\n[lesson continues; keep using only what is above]"
    user = (
        f"Write the speech JSON now. Follow the four movements exactly: open, three true accounts, "
        f"takeaway, invitation. Do not paste the lesson map. Do not use ## headings.\n\n"
        f"Course code: {code}\n"
        f"Lesson title: {lesson['title']}\n"
        f"Film URL: {lesson.get('youtube') or 'none'}\n"
        f"Classroom invite link (use exactly in the invitation): {CLASSROOM}\n\n"
        f"Lesson markdown (source only):\n{lesson_text}\n\n"
        f"Source hearing or texts (quote only from here when you quote):\n{(hearing or 'none')[:5000]}\n"
    )
    system = SKILL.read_text(encoding="utf-8")
    last = "Gemini did not answer"
    text = ""
    for model in models:
        for attempt in range(4):
            try:
                text = ask(system, user, model, timeout=180).strip()
            except Exception as exc:
                text = ""
                last = f"{model}: {exc}"
                if re.search(r"not signed in|agy not found", last, re.I):
                    return "", "", last
            if text:
                last = ""
                break
            last = last or f"{model}: empty reply"
            limited = bool(re.search(r"high demand|resource exhausted|quota|rate limit|usage limit|429|503", last, re.I))
            if re.search(r"per day|not found", last, re.I):
                break
            if limited and attempt < 3:
                time.sleep((10, 22, 33)[attempt])
                continue
            break
        if text:
            break
    if not text:
        return "", "", last or "generate failed"
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return "", "", "model returned non-JSON"
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return "", "", "model returned non-JSON"
    title = re.sub(r"\s+", " ", str(data.get("title") or "")).strip().strip('"')
    speech = str(data.get("body") or "").strip()
    if not speech:
        return "", "", "empty body from model"
    if not title:
        title = f"{code} · {lesson['title']}"
    if lesson.get("youtube") and lesson["youtube"] not in speech:
        speech = f"{lesson['youtube']}\n\n{speech}"
    if CLASSROOM not in speech:
        speech = (
            speech.rstrip()
            + "\n\nKeep going in the academy method on aquarius.academy: "
            + CLASSROOM
        )
    return title, speech, ""


def generate_empty(conn: sqlite3.Connection, piece_id: int = 0) -> dict[str, Any]:
    ensure_tables(conn)
    sync_queue(conn)
    if piece_id:
        rows = conn.execute("SELECT * FROM skool_pieces WHERE id = ?", (piece_id,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM skool_pieces WHERE body IS NULL OR body = '' OR status = 'empty' ORDER BY position"
        ).fetchall()
    done = 0
    errors: list[str] = []
    for row in rows:
        lessons = {item["lesson"]: item for item in film_lessons(row["slug"])}
        lesson = lessons.get(row["lesson"])
        if not lesson:
            errors.append(f"{row['code']} {row['lesson']}: missing lesson file")
            continue
        title, speech, err = _ask(row["code"], lesson, row["slug"])
        if not speech:
            errors.append(f"{row['code']} {row['lesson']}: {err or 'generate failed'}")
            continue
        now = _utc()
        conn.execute(
            """
            UPDATE skool_pieces
            SET title = ?, body = ?, status = 'draft', lesson_title = ?, youtube = ?, updated_at = ?
            WHERE id = ?
            """,
            (title, speech, lesson["title"], lesson.get("youtube") or "", now, int(row["id"])),
        )
        done += 1
    conn.commit()
    return {"ok": True, "generated": done, "errors": errors}


def save_piece(conn: sqlite3.Connection, piece_id: int, title: str, body: str) -> None:
    ensure_tables(conn)
    conn.execute(
        """
        UPDATE skool_pieces
        SET title = ?, body = ?, status = CASE WHEN status = 'posted' THEN status ELSE 'ready' END,
            updated_at = ?
        WHERE id = ?
        """,
        (title.strip(), body.strip(), _utc(), piece_id),
    )
    conn.commit()


def mark_ready(conn: sqlite3.Connection, piece_id: int) -> str:
    ensure_tables(conn)
    row = conn.execute("SELECT body, status FROM skool_pieces WHERE id = ?", (piece_id,)).fetchone()
    if not row:
        return "unknown piece"
    if not (row["body"] or "").strip():
        return "generate the speech first"
    if row["status"] == "posted":
        return "already posted"
    conn.execute(
        "UPDATE skool_pieces SET status = 'ready', updated_at = ? WHERE id = ?",
        (_utc(), piece_id),
    )
    conn.commit()
    return ""


def _stats(platform: str, url: str, platform_id: str) -> str:
    try:
        if platform == "reddit":
            found = re.search(r"/comments/([a-z0-9]+)", url, re.I)
            if not found:
                return ""
            import share_shorts as share

            local = _connections()
            client = share.nango_client()
            cfg = share.require_cfg(local, "reddit", client)
            _, _, info = client.proxy(
                "GET",
                cfg["integration_id"],
                cfg["connection_id"],
                "/api/info",
                params={"id": f"t3_{found.group(1)}"},
                headers={"User-Agent": "AquariusAcademy/1.0 by Aquarius_Academy"},
            )
            child = (((info or {}).get("data") or {}).get("children") or [{}])[0]
            data = (child or {}).get("data") or {}
            return f"{int(data.get('score') or 0)} up · {int(data.get('num_comments') or 0)} comments"
        if platform == "linkedin" and platform_id:
            import share_shorts as share

            local = _connections()
            client = share.nango_client()
            cfg = share.require_cfg(local, "linkedin", client)
            _, _, info = client.proxy(
                "GET",
                cfg["integration_id"],
                cfg["connection_id"],
                f"/rest/socialActions/{urllib.parse.quote(platform_id, safe='')}",
                headers={"LinkedIn-Version": "202405", "X-Restli-Protocol-Version": "2.0.0"},
            )
            likes = int(((info or {}).get("likesSummary") or {}).get("totalLikes") or 0)
            comments = int(((info or {}).get("commentsSummary") or {}).get("aggregatedTotalComments") or 0)
            return f"{likes} likes · {comments} comments"
        if platform == "hive" and "/@" in url:
            author, _, permlink = url.split("/@", 1)[-1].partition("/")
            req = urllib.request.Request(
                "https://api.hive.blog",
                data=json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "condenser_api.get_content",
                        "params": [author, permlink],
                        "id": 1,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20, context=ssl.create_default_context(cafile=certifi.where() if certifi else None)) as resp:
                info = json.loads(resp.read().decode("utf-8")).get("result") or {}
            if not info.get("author"):
                return ""
            return f"{int(info.get('net_votes') or 0)} votes · {int(info.get('children') or 0)} replies · {info.get('pending_payout_value') or ''}".strip()
    except Exception:
        return ""
    return ""


def payload(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure_tables(conn)
    sync_queue(conn)
    courses = published_courses()
    pieces = []
    for row in conn.execute("SELECT * FROM skool_pieces ORDER BY position, id"):
        posts = []
        for p in conn.execute(
            "SELECT platform, platform_id, url, error, posted_at FROM skool_posts WHERE piece_id = ?",
            (int(row["id"]),),
        ):
            posts.append(
                {
                    "platform": p["platform"],
                    "url": p["url"] or "",
                    "error": p["error"] or "",
                    "state": "error" if p["error"] and not p["url"] else ("posted" if p["url"] or p["posted_at"] else "pending"),
                    "stats": _stats(str(p["platform"]), str(p["url"] or ""), str(p["platform_id"] or "")) if p["url"] else "",
                }
            )
        pieces.append(
            {
                "id": int(row["id"]),
                "code": row["code"],
                "slug": row["slug"],
                "lesson": row["lesson"],
                "lesson_title": row["lesson_title"] or "",
                "youtube": row["youtube"] or "",
                "position": int(row["position"]),
                "title": row["title"] or "",
                "body": row["body"] or "",
                "status": row["status"],
                "platforms": posts,
            }
        )
    course_rows = []
    for course in courses:
        mine = [p for p in pieces if p["code"] == course["code"]]
        posted = sum(1 for p in mine if p["status"] == "posted")
        course_rows.append(
            {
                "code": course["code"],
                "slug": course["slug"],
                "title": course["title"],
                "url": course["url"],
                "total": len(mine) or len(course["lessons"]),
                "posted": posted,
            }
        )
    return {
        "ok": True,
        "courses": course_rows,
        "pieces": pieces,
        "hosts": list(HOSTS),
        "classroom": CLASSROOM,
        "day": _chicago_day(),
    }


def _linkedin_clip(title: str, body: str, canonical: str) -> str:
    parts = [p.strip() for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
    invite = ""
    for part in reversed(parts):
        if CLASSROOM in part or "aquarius.academy" in part.lower():
            invite = part
            break
    takeaway = ""
    for part in reversed(parts):
        if part == invite:
            continue
        takeaway = part
        break
    text = f"{title}\n\n{takeaway}\n\n{invite}".strip()
    if canonical and canonical not in text:
        text = f"{text}\n\n{canonical}"
    if len(text) > 2950:
        text = text[:2947].rstrip() + "..."
    return text


def _load_env_file(path: Path, *, overwrite: bool) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if overwrite or key not in os.environ:
            os.environ[key] = value


def _niche_env() -> None:
    _load_env_file(ROOT / ".env", overwrite=False)
    _load_env_file(ACADEMY / ".env", overwrite=True)


def _connections() -> dict[str, Any]:
    import share_shorts as share

    _niche_env()
    return share.load_connections(ACADEMY if (ACADEMY / "connections.json").is_file() else None)


def publish_hive(title: str, body: str) -> dict[str, str]:
    _niche_env()
    account = os.environ.get("HIVE_ACCOUNT", "").strip() or _env(ACADEMY / ".env", "HIVE_ACCOUNT")
    key = os.environ.get("HIVE_POSTING_KEY", "").strip() or _env(ACADEMY / ".env", "HIVE_POSTING_KEY")
    if not account or not key:
        raise RuntimeError("HIVE_ACCOUNT and HIVE_POSTING_KEY required in Aquarius Academy/.env")
    from beem import Hive

    hive = Hive(keys=[key], node=["https://api.hive.blog", "https://api.deathwing.me"])
    permlink = re.sub(r"[^a-z0-9-]+", "-", title.lower()).strip("-")[:200] or "aquarius-academy"
    permlink = f"{permlink}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}"
    hive.post(
        title=title[:255],
        body=body,
        author=account,
        permlink=permlink,
        tags=["aquariusacademy", "consciousness", "philosophy", "education", "skool"],
        self_vote=False,
        parse_body=True,
    )
    return {"id": permlink, "url": f"https://hive.blog/@{account}/{permlink}"}


def publish_reddit_text(title: str, body: str) -> dict[str, str]:
    import share_shorts as share

    local = _connections()
    client = share.nango_client()
    cfg = share.require_cfg(local, "reddit", client)
    sub = str(cfg.get("subreddit") or "").strip().strip("/")
    if "/r/" in sub:
        sub = sub.split("/r/", 1)[1].split("/", 1)[0]
    if sub.lower().startswith("r/"):
        sub = sub[2:]
    if not sub:
        raise RuntimeError("reddit.subreddit missing")
    agent = {"User-Agent": "AquariusAcademy/1.0 by Aquarius_Academy"}
    _, _, submitted = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/api/submit",
        params={
            "api_type": "json",
            "kind": "self",
            "sr": sub,
            "title": title[:300],
            "text": body,
            "resubmit": "true",
            "sendreplies": "true",
        },
        headers=agent,
    )
    payload = submitted.get("json") if isinstance(submitted, dict) else None
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if errors:
        raise RuntimeError(f"Reddit submit failed: {errors}")
    data = payload.get("data") if isinstance(payload, dict) else {}
    return {
        "id": str((data or {}).get("id") or (data or {}).get("name") or ""),
        "url": str((data or {}).get("url") or ""),
    }


def publish_linkedin_text(title: str, body: str, canonical: str) -> dict[str, str]:
    import share_shorts as share

    local = _connections()
    client = share.nango_client()
    cfg = share.require_cfg(local, "linkedin", client)
    owner_id = (cfg.get("owner_id") or "").strip()
    if not owner_id:
        me = client.proxy("GET", cfg["integration_id"], cfg["connection_id"], "/v2/userinfo")[2]
        owner_id = (me or {}).get("sub") if isinstance(me, dict) else ""
    if not owner_id:
        raise RuntimeError("LinkedIn owner_id missing")
    text = _linkedin_clip(title, body, canonical)
    _, _, posted = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/rest/posts",
        json_body={
            "author": f"urn:li:person:{owner_id}",
            "commentary": text,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        },
        headers={"LinkedIn-Version": "202405", "X-Restli-Protocol-Version": "2.0.0"},
    )
    urn = ""
    if isinstance(posted, dict):
        urn = str(posted.get("id") or posted.get("post") or "")
    return {"id": urn, "url": f"https://www.linkedin.com/feed/update/{urn}" if urn else "", "clipped": "1"}


def _cfg_ready(name: str) -> bool:
    local = _connections()
    cfg = local.get(name) or {}
    return isinstance(cfg, dict) and bool(str(cfg.get("connection_id") or "").strip())


def publish_wordpress(title: str, body: str, canonical: str) -> dict[str, str]:
    import share_shorts as share

    local = _connections()
    client = share.nango_client()
    cfg = share.require_cfg(local, "wordpress", client)
    content = body
    if canonical:
        content = f'{body}\n\n<p><link rel="canonical" href="{canonical}" /></p>'
    _, _, posted = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/wp/v2/posts",
        json_body={"title": title, "content": content, "status": "publish"},
    )
    return {
        "id": str((posted or {}).get("id") or ""),
        "url": str((posted or {}).get("link") or ""),
    }


def publish_ghost(title: str, body: str, canonical: str) -> dict[str, str]:
    import share_shorts as share

    local = _connections()
    client = share.nango_client()
    cfg = local.get("ghost") or local.get("ghost-admin") or {}
    if not isinstance(cfg, dict) or not str(cfg.get("connection_id") or "").strip():
        raise RuntimeError("ghost connection missing")
    integration = str(cfg.get("integration_id") or "ghost-admin")
    html = "<p>" + "</p><p>".join(part for part in body.split("\n\n") if part.strip()) + "</p>"
    payload: dict[str, Any] = {
        "posts": [{"title": title, "html": html, "status": "published", "tags": [{"name": "Aquarius Academy"}]}]
    }
    if canonical:
        payload["posts"][0]["canonical_url"] = canonical
    _, _, posted = client.proxy(
        "POST",
        integration,
        str(cfg["connection_id"]),
        "/ghost/api/admin/posts/?source=html",
        json_body=payload,
    )
    posts = (posted or {}).get("posts") if isinstance(posted, dict) else None
    row = posts[0] if isinstance(posts, list) and posts else {}
    return {"id": str(row.get("id") or ""), "url": str(row.get("url") or "")}


def _host_fns() -> dict[str, Any]:
    return {
        "hive": lambda title, body, canonical: publish_hive(title, body),
        "reddit": lambda title, body, canonical: publish_reddit_text(title, body),
        "linkedin": lambda title, body, canonical: publish_linkedin_text(title, body, canonical),
        "wordpress": lambda title, body, canonical: publish_wordpress(title, body, canonical),
        "ghost": lambda title, body, canonical: publish_ghost(title, body, canonical),
    }


def _wanted_hosts() -> list[str]:
    _niche_env()
    wanted: list[str] = []
    if os.environ.get("HIVE_ACCOUNT", "").strip() and os.environ.get("HIVE_POSTING_KEY", "").strip():
        wanted.append("hive")
    if _cfg_ready("reddit"):
        wanted.append("reddit")
    if _cfg_ready("linkedin"):
        wanted.append("linkedin")
    if _cfg_ready("wordpress"):
        wanted.append("wordpress")
    ghost = _connections()
    if isinstance(ghost.get("ghost"), dict) and str((ghost.get("ghost") or {}).get("connection_id") or "").strip():
        wanted.append("ghost")
    elif isinstance(ghost.get("ghost-admin"), dict) and str(
        (ghost.get("ghost-admin") or {}).get("connection_id") or ""
    ).strip():
        wanted.append("ghost")
    return wanted


def _record(
    conn: sqlite3.Connection,
    piece_id: int,
    platform: str,
    *,
    url: str = "",
    platform_id: str = "",
    error: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO skool_posts (piece_id, platform, platform_id, url, error, posted_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(piece_id, platform) DO UPDATE SET
            platform_id = excluded.platform_id,
            url = excluded.url,
            error = excluded.error,
            posted_at = excluded.posted_at
        """,
        (piece_id, platform, platform_id, url, error, _utc() if not error else None),
    )


def place_piece(conn: sqlite3.Connection, piece_id: int, platform: str = "") -> str:
    ensure_tables(conn)
    row = conn.execute("SELECT * FROM skool_pieces WHERE id = ?", (piece_id,)).fetchone()
    if not row:
        return "unknown piece"
    if row["status"] not in ("ready", "posted", "error"):
        return "piece is not ready"
    title = row["title"] or f"{row['code']} · {row['lesson_title']}"
    body = row["body"] or ""
    if not body.strip():
        return "empty body"
    hosts = [platform] if platform else _wanted_hosts()
    fns = _host_fns()
    have = {
        str(p["platform"]): {
            "platform": str(p["platform"]),
            "url": str(p["url"] or ""),
            "error": str(p["error"] or ""),
        }
        for p in conn.execute(
            "SELECT platform, url, error FROM skool_posts WHERE piece_id = ?", (piece_id,)
        )
    }
    canonical = next((have[h]["url"] for h in ("hive", "wordpress", "ghost") if have.get(h, {}).get("url")), "")
    for name in hosts:
        prior = have.get(name) or {}
        if prior.get("url") and not prior.get("error") and not platform:
            if name == "hive" and prior["url"]:
                canonical = prior["url"]
            continue
        if name not in fns:
            continue
        if name == "hive" and not (
            os.environ.get("HIVE_ACCOUNT") or _env(ACADEMY / ".env", "HIVE_ACCOUNT")
        ):
            _record(conn, piece_id, name, error="HIVE_ACCOUNT missing")
            have[name] = {"platform": name, "url": "", "error": "HIVE_ACCOUNT missing"}
            continue
        try:
            result = fns[name](title, body, canonical)
            url = str(result.get("url") or "")
            _record(conn, piece_id, name, url=url, platform_id=str(result.get("id") or ""))
            if name == "hive" and url:
                canonical = url
            have[name] = {"platform": name, "url": url, "error": ""}
        except Exception as exc:
            _record(conn, piece_id, name, error=str(exc)[:500])
            have[name] = {"platform": name, "url": "", "error": str(exc)[:500]}
    ok = any(row.get("url") for row in have.values())
    bad = any(row.get("error") and not row.get("url") for row in have.values())
    status = "posted" if ok else ("error" if bad else row["status"])
    conn.execute(
        "UPDATE skool_pieces SET status = ?, updated_at = ? WHERE id = ?",
        (status, _utc(), piece_id),
    )
    conn.commit()
    return f"piece {piece_id} {status}"


def _piece_day(conn: sqlite3.Connection, piece_id: int) -> str:
    for post in conn.execute(
        "SELECT posted_at FROM skool_posts WHERE piece_id = ? AND posted_at IS NOT NULL",
        (piece_id,),
    ):
        try:
            return (
                datetime.fromisoformat(str(post["posted_at"]).replace("Z", "+00:00"))
                .astimezone(CHICAGO)
                .date()
                .isoformat()
            )
        except ValueError:
            continue
    row = conn.execute("SELECT updated_at, status FROM skool_pieces WHERE id = ?", (piece_id,)).fetchone()
    if row and row["status"] in ("posted", "error") and row["updated_at"]:
        try:
            return (
                datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00"))
                .astimezone(CHICAGO)
                .date()
                .isoformat()
            )
        except ValueError:
            pass
    return ""


def place_day(conn: sqlite3.Connection) -> str:
    ensure_tables(conn)
    sync_queue(conn)
    day = _chicago_day()
    today_piece = 0
    for row in conn.execute(
        "SELECT id FROM skool_pieces WHERE status IN ('posted', 'error', 'ready') ORDER BY position, id"
    ):
        if _piece_day(conn, int(row["id"])) == day:
            today_piece = int(row["id"])
            break
    if today_piece:
        wanted = _wanted_hosts()
        have = {
            str(p["platform"]): {
                "url": str(p["url"] or ""),
                "error": str(p["error"] or ""),
            }
            for p in conn.execute(
                "SELECT platform, url, error FROM skool_posts WHERE piece_id = ?",
                (today_piece,),
            )
        }
        missing = [
            name
            for name in wanted
            if name not in have or (have[name]["error"] and not have[name]["url"])
        ]
        if missing:
            notes = [place_piece(conn, today_piece, name) for name in missing]
            return f"retry {today_piece}: " + "; ".join(notes)
        return f"already placed piece {today_piece} today"
    nxt = conn.execute(
        """
        SELECT id FROM skool_pieces
        WHERE status = 'ready' AND body IS NOT NULL AND trim(body) != ''
        ORDER BY position, id
        LIMIT 1
        """
    ).fetchone()
    if not nxt:
        return "waiting: no ready Skool piece"
    return place_piece(conn, int(nxt["id"]))
