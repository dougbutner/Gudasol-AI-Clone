"""Find recent posts about published courses and draft comments to copy.

Does not post. Does not change the Skool speech poster.
"""

from __future__ import annotations

import html
import json
import random
import re
import ssl
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import skool_promo
import share_shorts as share
from agy import ask

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".cursor" / "skills" / "promo-comments" / "SKILL.md"
VOICE = Path.home() / ".cursor" / "skills" / "my-voice-douglas-gudasol" / "SKILL.md"
LABELS = (
    ("answer", "Answer"),
    ("core", "Core"),
    ("humor", "Short & humorous"),
    ("questions", "Questions"),
    ("referential", "Referential"),
    ("reddit_humor", "Reddit humor"),
    ("reddit_helpful", "Reddit helpful"),
)
TIERS = ("short", "medium", "long", "very long")
CLICHE = (
    "delve",
    "tapestry",
    "it's worth noting",
    "in today's",
    "game-changer",
    "unlock",
    "dive into",
    "realm",
    "nestled",
    "furthermore",
    "moreover",
    "in conclusion",
    "as an ai",
)


def _utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _when(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and str(value).isdigit()):
        num = float(value)
        if num > 10_000_000_000:
            num /= 1000
        try:
            return datetime.fromtimestamp(num, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip().replace("Z", "+00:00")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", text):
        text += "+00:00"
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    if found.tzinfo is None:
        found = found.replace(tzinfo=timezone.utc)
    return found.astimezone(timezone.utc)


def _read(req: urllib.request.Request, timeout: int = 25) -> bytes:
    ctx = ssl.create_default_context(cafile=certifi.where() if certifi else None)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read()


def ensure_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS promo_hits (
            id INTEGER PRIMARY KEY,
            platform TEXT NOT NULL,
            url TEXT NOT NULL UNIQUE,
            title TEXT,
            excerpt TEXT,
            author TEXT,
            posted_at TEXT,
            course_code TEXT,
            course_title TEXT,
            link_url TEXT,
            link_label TEXT,
            comments TEXT,
            status TEXT NOT NULL,
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            body TEXT,
            stats TEXT,
            rank INTEGER
        );
        """
    )
    cols = {row[1] for row in conn.execute("PRAGMA table_info(promo_hits)")}
    if "body" not in cols:
        try:
            conn.execute("ALTER TABLE promo_hits ADD COLUMN body TEXT")
        except Exception:
            pass
    if "stats" not in cols:
        try:
            conn.execute("ALTER TABLE promo_hits ADD COLUMN stats TEXT")
        except Exception:
            pass
    if "rank" not in cols:
        try:
            conn.execute("ALTER TABLE promo_hits ADD COLUMN rank INTEGER")
        except Exception:
            pass
    conn.commit()


def _query(course: dict[str, Any]) -> str:
    text = re.sub(r"[^\w\s'-]", " ", str(course.get("title") or course.get("slug") or ""))
    return re.sub(r"\s+", " ", text).strip()[:80]


def _tag(course: dict[str, Any]) -> str:
    skip = {"intro", "to", "the", "of", "and", "full", "works", "traditions"}
    words = [
        word
        for word in re.findall(r"[a-z0-9]+", str(course.get("slug") or "").lower())
        if word not in skip and len(word) > 2
    ]
    return words[0] if words else ""


def _match(course: dict[str, Any], title: str, excerpt: str) -> tuple[str, str]:
    hay = f"{title} {excerpt}".lower()
    for lesson in course.get("lessons") or []:
        cleaned = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", str(lesson.get("title") or "").lower())).strip()
        word = max(cleaned.split(), key=len) if cleaned else ""
        if (len(cleaned) >= 8 and cleaned in hay) or (len(word) >= 6 and re.search(rf"\b{re.escape(word)}\b", hay)):
            film = str(lesson.get("youtube") or "").strip()
            if film:
                return film, str(lesson.get("title") or course.get("title") or "")
    return str(course.get("url") or ""), str(course.get("title") or "")


def _insert(
    conn,
    course: dict[str, Any],
    platform: str,
    url: str,
    title: str,
    excerpt: str,
    author: str,
    when: datetime,
    body: str = "",
    stats: str = "",
    rank: int = 0,
) -> int:
    link, label = _match(course, title, excerpt)
    now = _utc()
    existed = conn.execute("SELECT 1 FROM promo_hits WHERE url = ?", (url,)).fetchone()
    conn.execute(
        """
        INSERT INTO promo_hits (
            platform, url, title, excerpt, author, posted_at, course_code, course_title,
            link_url, link_label, comments, status, note, created_at, updated_at, body, stats, rank
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'found', '', ?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET
            stats = excluded.stats,
            rank = excluded.rank,
            updated_at = excluded.updated_at
        """,
        (
            platform,
            url,
            title[:300],
            re.sub(r"\s+", " ", excerpt).strip()[:500],
            author[:80],
            when.astimezone(timezone.utc).replace(microsecond=0).isoformat(),
            course.get("code") or "",
            course.get("title") or "",
            link,
            label,
            now,
            now,
            body.strip()[:20000],
            stats,
            rank,
        ),
    )
    return 0 if existed else 1


def _words(query: str) -> list[str]:
    skip = {"full", "works", "intro", "with", "from", "this", "that", "your", "into", "course", "the", "and", "for", "king"}
    return [word.lower() for word in re.findall(r"[A-Za-z0-9']+", query) if len(word) >= 3 and word.lower() not in skip]


def _about(course: dict[str, Any], title: str, excerpt: str) -> bool:
    hay = f"{title} {excerpt}".lower()
    for lesson in course.get("lessons") or []:
        cleaned = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", str(lesson.get("title") or "").lower())).strip()
        if len(cleaned) >= 8 and cleaned in hay:
            return True
    hit = 0
    for word in _words(_query(course)):
        if re.search(rf"\b{re.escape(word)}\b", hay):
            hit += 1
            if hit >= 2:
                return True
    return False


def _reddit(client, integration: str, connection: str, query: str, cutoff: datetime, course: dict[str, Any]) -> list[dict[str, Any]]:
    _, _, payload = client.proxy(
        "GET",
        integration,
        connection,
        "/search",
        params={"q": query, "sort": "top", "t": "month", "type": "link", "limit": "25"},
        headers={"User-Agent": "AquariusAcademy/1.0 by Aquarius_Academy"},
    )
    rows = []
    for child in ((payload or {}).get("data") or {}).get("children") or []:
        post = child.get("data") or {}
        when = _when(post.get("created_utc"))
        link = str(post.get("permalink") or "")
        title = str(post.get("title") or "")
        excerpt = str(post.get("selftext") or "")
        score = int(post.get("score") or 0)
        comments = int(post.get("num_comments") or 0)
        if (
            not when
            or when < cutoff
            or not link
            or score < 2
            or (datetime.now(timezone.utc) - when > timedelta(days=14) and comments < 1)
            or not _about(course, title, excerpt)
        ):
            continue
        if link.startswith("/"):
            link = "https://www.reddit.com" + link
        rows.append(
            {
                "url": link.split("?")[0],
                "title": title,
                "excerpt": excerpt,
                "body": excerpt,
                "author": str(post.get("author") or ""),
                "when": when,
                "stats": f"{score} up · {comments} comments",
                "rank": score,
            }
        )
    rows.sort(key=lambda row: row["rank"], reverse=True)
    return rows[:5]


def _medium_nodes(node: Any, found: list[dict[str, Any]]) -> None:
    if isinstance(node, dict):
        if node.get("title") and node.get("uniqueSlug") and (node.get("createdAt") or node.get("firstPublishedAt")):
            found.append(node)
        for value in node.values():
            _medium_nodes(value, found)
    elif isinstance(node, list):
        for value in node:
            _medium_nodes(value, found)


def _medium_feed(query: str, tag: str, cutoff: datetime, course: dict[str, Any]) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime

    req = urllib.request.Request(
        f"https://medium.com/feed/tag/{urllib.parse.quote(tag)}",
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/rss+xml, application/xml"},
    )
    root = ET.fromstring(_read(req))
    rows = []
    for item in root.findall("./channel/item"):
        title = item.findtext("title") or ""
        link = (item.findtext("link") or "").split("?")[0]
        try:
            when = parsedate_to_datetime(item.findtext("pubDate") or "")
        except (TypeError, ValueError):
            when = None
        if when and when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        excerpt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", item.findtext("description") or "")).strip()
        if not when or when < cutoff or not link or not _about(course, title, excerpt):
            continue
        rows.append(
            {
                "url": link,
                "title": title,
                "excerpt": excerpt,
                "author": item.findtext("{http://purl.org/dc/elements/1.1/}creator") or "",
                "when": when.astimezone(timezone.utc),
                "stats": "",
                "rank": 0,
            }
        )
        if len(rows) >= 5:
            break
    return rows


def _medium(query: str, tag: str, cutoff: datetime, notes: list[str], course: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        req = urllib.request.Request(
            "https://medium.com/search/posts?" + urllib.parse.urlencode({"q": query}),
            headers={
                "Accept": "application/json",
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            },
        )
        raw = _read(req).decode("utf-8", errors="replace")
        if raw.lstrip().startswith("<!") or raw.lstrip().lower().startswith("<html"):
            raise RuntimeError("medium search returned HTML")
        raw = re.sub(r"^.*?(\{)", r"\1", raw, count=1, flags=re.S) if raw.lstrip().startswith("])}") else raw
        payload = json.loads(raw)
    except Exception:
        if not any(note.startswith("medium:") for note in notes):
            notes.append("medium: search blocked, using the tag feed")
        return _medium_feed(query, tag, cutoff, course) if tag else []
    nodes: list[dict[str, Any]] = []
    _medium_nodes(payload, nodes)
    users = {}
    refs = payload.get("payload", {}).get("references", {}).get("User") if isinstance(payload, dict) else None
    if isinstance(refs, dict):
        users = refs
    rows = []
    seen = set()
    for node in nodes:
        slug = str(node.get("uniqueSlug") or "")
        if slug in seen:
            continue
        when = _when(node.get("createdAt") or node.get("firstPublishedAt"))
        title = str(node.get("title") or "")
        virtuals = node.get("virtuals") if isinstance(node.get("virtuals"), dict) else {}
        preview = str(virtuals.get("subtitle") or "")
        claps = int(virtuals.get("recommends") or node.get("clapCount") or 0)
        if not when or when < cutoff or not _about(course, title, preview) or (("recommends" in virtuals or "clapCount" in node) and claps < 1):
            continue
        user = users.get(str(node.get("creatorId") or "")) if isinstance(users, dict) else None
        name = str((user or {}).get("username") or "") if isinstance(user, dict) else ""
        url = str(node.get("mediumUrl") or "")
        if not url:
            url = f"https://medium.com/@{name}/{slug}" if name else f"https://medium.com/p/{slug}"
        rows.append(
            {
                "url": url.split("?")[0],
                "title": title,
                "excerpt": preview,
                "author": name,
                "when": when,
                "stats": f"{claps} claps" if claps else "",
                "rank": claps,
            }
        )
        seen.add(slug)
    rows.sort(key=lambda row: row["rank"], reverse=True)
    return rows[:5]


def _hive(tag: str, account: str, cutoff: datetime, course: dict[str, Any]) -> list[dict[str, Any]]:
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "method": "bridge.get_ranked_posts",
            "params": {"sort": "created", "tag": tag, "limit": 20},
            "id": 1,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.hive.blog",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    payload = json.loads(_read(req).decode("utf-8"))
    rows = []
    for post in payload.get("result") or []:
        if not isinstance(post, dict):
            continue
        author = str(post.get("author") or "")
        if account and author.lower() == account:
            continue
        when = _when(post.get("created"))
        permlink = str(post.get("permlink") or "")
        votes = int(((post.get("stats") if isinstance(post.get("stats"), dict) else {}) or {}).get("total_votes") or len(post.get("active_votes") or []) or 0)
        children = int(post.get("children") or 0)
        title = str(post.get("title") or "")
        text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", str(post.get("body") or ""))
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if not when or when < cutoff or not author or not permlink or (votes < 1 and children < 1) or not _about(course, title, text):
            continue
        rows.append(
            {
                "url": f"https://hive.blog/@{author}/{permlink}",
                "title": title,
                "excerpt": text,
                "body": text,
                "author": author,
                "when": when,
                "stats": f"{votes} votes · {children} replies",
                "rank": votes + children,
            }
        )
    rows.sort(key=lambda row: row["rank"], reverse=True)
    return rows[:5]


def _youtube(client, integration: str, connection: str, query: str, cutoff: datetime, mine: str, course: dict[str, Any], notes: list[str] | None = None) -> list[dict[str, Any]]:
    _, _, payload = client.proxy(
        "GET",
        integration,
        connection,
        "/youtube/v3/search",
        params={
            "part": "snippet",
            "type": "video",
            "order": "viewCount",
            "maxResults": "15",
            "publishedAfter": cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "q": query,
        },
    )
    rows = []
    for item in (payload or {}).get("items") or []:
        snippet = item.get("snippet") or {}
        video = str((item.get("id") or {}).get("videoId") or "")
        when = _when(snippet.get("publishedAt"))
        channel = str(snippet.get("channelId") or "")
        title = str(snippet.get("title") or "")
        excerpt = str(snippet.get("description") or "")
        if not video or not when or when < cutoff or (mine and channel == mine) or not _about(course, title, excerpt):
            continue
        rows.append(
            {
                "id": video,
                "url": f"https://www.youtube.com/watch?v={video}",
                "title": title,
                "excerpt": excerpt,
                "author": str(snippet.get("channelTitle") or ""),
                "when": when,
                "stats": "",
                "rank": 0,
            }
        )
    if not rows:
        return []
    try:
        _, _, data = client.proxy(
            "GET",
            integration,
            connection,
            "/youtube/v3/videos",
            params={"part": "statistics", "id": ",".join(row["id"] for row in rows)},
        )
        by = {}
        for item in (data or {}).get("items") or []:
            counts = item.get("statistics") or {}
            views = int(counts.get("viewCount") or 0)
            likes = int(counts.get("likeCount") or 0)
            comments = int(counts.get("commentCount") or 0)
            if views < 1 and comments < 1:
                continue
            by[str(item.get("id") or "")] = (
                f"{views:,} views · {likes:,} likes · {comments:,} comment{'s' if comments != 1 else ''}",
                views,
            )
        kept = []
        for row in rows:
            got = by.get(row.pop("id"))
            if not got:
                continue
            row["stats"], row["rank"] = got
            kept.append(row)
        rows = kept
    except Exception as exc:
        for row in rows:
            row.pop("id", None)
        if notes is not None and not any(str(note).startswith("youtube stats") for note in notes):
            notes.append(f"youtube stats: {exc}"[:240])
    rows.sort(key=lambda row: row["rank"], reverse=True)
    return rows[:5]


def find(conn) -> dict[str, Any]:
    ensure_tables(conn)
    courses = skool_promo.published_courses()
    notes: list[str] = []
    added = 0
    if not courses:
        return {"ok": True, "added": 0, "notes": ["no published courses"]}
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    account = skool_promo._env(skool_promo.ACADEMY / ".env", "HIVE_ACCOUNT").lstrip("@").lower()
    client = None
    integration = ""
    connection = ""
    mine = ""
    reddit_id = ""
    reddit_key = ""
    try:
        skool_promo._niche_env()
        client = share.nango_client()
    except (SystemExit, Exception) as exc:
        notes.append(f"nango: {exc}"[:300])
    if client:
        local = skool_promo._connections()
        cfg = local.get("youtube") if isinstance(local.get("youtube"), dict) else {}
        integration = str(cfg.get("integration_id") or "")
        connection = str(cfg.get("connection_id") or "")
        reddit = local.get("reddit") if isinstance(local.get("reddit"), dict) else {}
        reddit_id = str(reddit.get("integration_id") or "")
        reddit_key = str(reddit.get("connection_id") or "")
        if integration and connection:
            try:
                _, _, me = client.proxy(
                    "GET",
                    integration,
                    connection,
                    "/youtube/v3/channels",
                    params={"part": "id", "mine": "true"},
                )
                items = me.get("items") if isinstance(me, dict) else None
                mine = str((items or [{}])[0].get("id") or "") if items else ""
            except Exception as exc:
                notes.append(f"youtube channel: {exc}"[:240])
        else:
            notes.append("youtube: connection missing")
        if not (reddit_id and reddit_key):
            notes.append("reddit: connection missing")
    for course in courses:
        query = _query(course)
        if not query:
            continue
        if client and reddit_id and reddit_key:
            try:
                for row in _reddit(client, reddit_id, reddit_key, query, cutoff, course):
                    added += _insert(conn, course, "reddit", row["url"], row["title"], row["excerpt"], row["author"], row["when"], row.get("body") or "", row.get("stats") or "", int(row.get("rank") or 0))
            except Exception as exc:
                notes.append(f"reddit {course.get('code')}: {exc}"[:240])
        try:
            for row in _medium(query, _tag(course), cutoff, notes, course):
                added += _insert(conn, course, "medium", row["url"], row["title"], row["excerpt"], row["author"], row["when"], "", row.get("stats") or "", int(row.get("rank") or 0))
        except Exception as exc:
            notes.append(f"medium {course.get('code')}: {exc}"[:240])
        tag = _tag(course)
        if tag:
            try:
                for row in _hive(tag, account, cutoff, course):
                    added += _insert(conn, course, "hive", row["url"], row["title"], row["excerpt"], row["author"], row["when"], row.get("body") or "", row.get("stats") or "", int(row.get("rank") or 0))
            except Exception as exc:
                notes.append(f"hive {course.get('code')}: {exc}"[:240])
        if client and integration and connection:
            try:
                for row in _youtube(client, integration, connection, query, cutoff, mine, course, notes):
                    added += _insert(conn, course, "youtube", row["url"], row["title"], row["excerpt"], row["author"], row["when"], "", row.get("stats") or "", int(row.get("rank") or 0))
            except Exception as exc:
                notes.append(f"youtube {course.get('code')}: {exc}"[:240])
    conn.commit()
    return {"ok": True, "added": added, "notes": notes}


def _versions(raw: str) -> list[dict[str, str]]:
    try:
        data = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    lengths = data.get("lengths") if isinstance(data.get("lengths"), dict) else {}
    mentions = data.get("mentions") if isinstance(data.get("mentions"), dict) else {}
    return [
        {
            "key": key,
            "label": label,
            "text": str(data.get(key) or ""),
            "length": str(lengths.get(key) or ""),
            "mention": str(mentions.get(key) or ""),
        }
        for key, label in LABELS
    ]


def _live(platform: str, url: str, client=None, links: dict | None = None) -> str:
    links = links or {}
    try:
        if platform == "reddit":
            pair = links.get("reddit") or ("", "")
            found = re.search(r"/comments/([a-z0-9]+)", url, re.I)
            if not client or not pair[0] or not pair[1] or not found:
                return ""
            _, _, data = client.proxy(
                "GET",
                pair[0],
                pair[1],
                f"/comments/{found.group(1)}",
                params={"raw_json": "1", "limit": "1"},
                headers={"User-Agent": "AquariusAcademy/1.0 by Aquarius_Academy"},
            )
            post = (((data or [None])[0] or {}).get("data") or {}).get("children") or [{}]
            return str((post[0].get("data") or {}).get("selftext") or "").strip()
        if platform == "hive":
            found = re.search(r"@([^/]+)/([^/?#]+)", url)
            if not found:
                return ""
            req = urllib.request.Request(
                "https://api.hive.blog",
                data=json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "bridge.get_post",
                        "params": {"author": found.group(1), "permlink": found.group(2)},
                        "id": 1,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
            )
            payload = json.loads(_read(req, 12).decode("utf-8", errors="replace"))
            text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", str((payload.get("result") or {}).get("body") or ""))
            text = re.sub(r"[ \t]+", " ", text)
            return re.sub(r"\n{3,}", "\n\n", text).strip()
        if platform == "youtube" and client and (links.get("youtube") or ("", ""))[0]:
            found = re.search(r"(?:v=|youtu\.be/)([\w-]{6,})", url)
            if not found:
                return ""
            _, _, data = client.proxy(
                "GET",
                links["youtube"][0],
                links["youtube"][1],
                "/youtube/v3/videos",
                params={"part": "snippet", "id": found.group(1)},
            )
            items = (data or {}).get("items") or []
            return str(((items[0].get("snippet") if items else {}) or {}).get("description") or "").strip()
        if platform == "medium":
            req = urllib.request.Request(
                url.split("?")[0] + "?format=json",
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
                    "Accept": "application/json",
                },
            )
            raw = _read(req, 12).decode("utf-8", errors="replace")
            start = raw.find("{")
            if start < 0:
                return ""
            data = json.loads(raw[start:])
            best: list[str] = []
            stack = [data]
            while stack:
                node = stack.pop()
                if isinstance(node, dict):
                    paras = node.get("paragraphs")
                    if isinstance(paras, list):
                        texts = [
                            str(para.get("text") or "").strip()
                            for para in paras
                            if isinstance(para, dict) and str(para.get("text") or "").strip()
                        ]
                        if len(texts) > len(best):
                            best = texts
                    stack.extend(node.values())
                elif isinstance(node, list):
                    stack.extend(node)
            return "\n\n".join(best).strip()
    except Exception:
        return ""
    return ""


def payload(conn) -> dict[str, Any]:
    ensure_tables(conn)
    rows = list(
        conn.execute(
            """
            SELECT * FROM promo_hits
            WHERE status != 'dismissed'
            ORDER BY CASE platform WHEN 'youtube' THEN 0 ELSE 1 END, COALESCE(rank, 0) DESC, posted_at DESC, id DESC
            """
        )
    )
    pending = [
        row
        for row in rows
        if not str(row["body"] or "").strip()
        and (
            (row["platform"] in ("youtube", "medium"))
            or (row["platform"] in ("reddit", "hive") and len(row["excerpt"] or "") >= 500)
        )
    ]
    client = None
    links: dict[str, tuple[str, str]] = {}
    if any(row["platform"] == "youtube" for row in rows) or any(row["platform"] in ("youtube", "reddit") for row in pending):
        try:
            skool_promo._niche_env()
            client = share.nango_client()
            local = skool_promo._connections()
            for name in ("youtube", "reddit"):
                cfg = local.get(name) if isinstance(local.get(name), dict) else {}
                integration = str(cfg.get("integration_id") or "")
                connection = str(cfg.get("connection_id") or "")
                if integration and connection:
                    links[name] = (integration, connection)
        except Exception:
            client = None
    found: dict[int, str] = {}
    if pending:
        pool = ThreadPoolExecutor(max_workers=8)
        futs = [
            pool.submit(
                lambda row=row: (
                    int(row["id"]),
                    _live(str(row["platform"] or ""), str(row["url"] or ""), client, links),
                )
            )
            for row in pending
        ]
        try:
            for fut in as_completed(futs, timeout=40):
                hit_id, text = fut.result()
                if text.strip():
                    found[hit_id] = text.strip()[:20000]
        except Exception:
            pass
        pool.shutdown(wait=False, cancel_futures=True)
        for hit_id, text in found.items():
            conn.execute("UPDATE promo_hits SET body = ? WHERE id = ?", (text, hit_id))
        if found:
            conn.commit()
    ranks: dict[int, tuple[str, int]] = {}
    pair = links.get("youtube") or ("", "")
    if client and pair[0]:
        ids = []
        for row in rows:
            if row["platform"] != "youtube":
                continue
            found_id = re.search(r"(?:v=|youtu\.be/)([\w-]{6,})", str(row["url"] or ""))
            if found_id:
                ids.append(found_id.group(1))
        if ids:
            try:
                _, _, data = client.proxy(
                    "GET",
                    pair[0],
                    pair[1],
                    "/youtube/v3/videos",
                    params={"part": "statistics", "id": ",".join(list(dict.fromkeys(ids))[:50])},
                )
                by = {}
                for item in (data or {}).get("items") or []:
                    counts = item.get("statistics") or {}
                    views = int(counts.get("viewCount") or 0)
                    comments = int(counts.get("commentCount") or 0)
                    by[str(item.get("id") or "")] = (
                        f"{views:,} views · {int(counts.get('likeCount') or 0):,} likes · {comments:,} comment{'s' if comments != 1 else ''}",
                        views,
                    )
                for row in rows:
                    if row["platform"] != "youtube":
                        continue
                    found_id = re.search(r"(?:v=|youtu\.be/)([\w-]{6,})", str(row["url"] or ""))
                    got = by.get(found_id.group(1) if found_id else "")
                    if not got:
                        continue
                    ranks[int(row["id"])] = got
                    conn.execute(
                        "UPDATE promo_hits SET stats = ?, rank = ? WHERE id = ?",
                        (got[0], got[1], int(row["id"])),
                    )
                if ranks:
                    conn.commit()
            except Exception:
                pass
    hits = []
    for row in rows:
        text = found.get(int(row["id"])) or str(row["body"] or "").strip() or str(row["excerpt"] or "")
        stat = ranks.get(int(row["id"])) or (row["stats"] or "", int(row["rank"] or 0))
        hits.append(
            {
                "id": int(row["id"]),
                "platform": row["platform"],
                "url": row["url"],
                "title": html.unescape(row["title"] or ""),
                "excerpt": html.unescape(row["excerpt"] or ""),
                "post": html.unescape(text),
                "author": row["author"] or "",
                "posted_at": row["posted_at"] or "",
                "course_code": row["course_code"] or "",
                "course_title": row["course_title"] or "",
                "link_url": row["link_url"] or "",
                "link_label": row["link_label"] or "",
                "status": row["status"],
                "note": row["note"] or "",
                "stats": stat[0],
                "rank": stat[1],
                "versions": _versions(row["comments"] or ""),
            }
        )
    hits.sort(key=lambda hit: hit["posted_at"] or "", reverse=True)
    hits.sort(key=lambda hit: (hit["platform"] != "youtube", -int(hit["rank"] or 0)))
    return {"ok": True, "hits": hits}


def _course(code: str) -> dict[str, Any] | None:
    for course in skool_promo.published_courses():
        if course.get("code") == code:
            return course
    return None


def _source(course: dict[str, Any] | None, title: str, excerpt: str) -> tuple[str, str, str, bool]:
    if not course:
        return "", "", "", True
    hay = set(re.findall(r"[a-z0-9']{4,}", f"{title} {excerpt}".lower()))
    best = None
    best_n = 0
    hearing = ""
    for lesson in course.get("lessons") or []:
        heard = skool_promo._transcript(str(course.get("slug") or ""), str(lesson.get("stem") or ""))
        n = len(hay & set(re.findall(r"[a-z0-9']{4,}", f"{lesson.get('body') or ''}\n{heard}".lower())))
        if n > best_n:
            best_n = n
            best = lesson
            hearing = heard
    if not best or not best_n:
        return str(course.get("playlist") or ""), str(course.get("url") or ""), str(course.get("blurb") or "")[:4000], True
    span = " ".join(
        sent
        for sent in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", hearing))
        if hay & set(re.findall(r"[a-z0-9']{4,}", sent.lower()))
    )[:1500]
    return (
        str(best.get("youtube") or "").strip() or str(course.get("playlist") or ""),
        str(course.get("url") or ""),
        f"{str(best.get('body') or '')[:2000]}\n{span}".strip(),
        len(hearing) < 400,
    )


def _mention() -> str:
    roll = random.random()
    if roll < 0.5:
        return "domain"
    if roll < 0.9:
        return "video"
    return "course"


def _gate(text: str, platform: str, mention: str, url: str, source: str, check_quote: bool) -> list[str]:
    reasons = []
    if "—" in text or "–" in text:
        reasons.append("em dash or en dash")
    low = text.lower()
    for phrase in CLICHE:
        if phrase in low:
            reasons.append(phrase)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and re.fullmatch(r"https?://\S+|\[[^\]]+\]\(https?://[^)\s]+\)", lines[-1]):
        reasons.append("link is the last line")
    markdown = re.findall(r"\[[^\]]+\]\((https?://[^)\s]+)\)", text)
    if platform in ("reddit", "hive") and len(markdown) > 1:
        reasons.append("more than one markdown link")
    if platform in ("medium", "youtube") and markdown:
        reasons.append("markdown link on a plaintext platform")
    if mention == "domain":
        if "aquarius.academy" not in low:
            reasons.append("missing aquarius.academy")
        if markdown or "https://aquarius.academy" in low or "http://aquarius.academy" in low:
            reasons.append("domain mention must be plain aquarius.academy")
    elif url and platform in ("reddit", "hive") and url not in markdown:
        reasons.append("mention must be one markdown link")
    elif url and platform in ("medium", "youtube") and url not in text:
        reasons.append("missing the bare url")
    if check_quote and source:
        hay = re.sub(r"\s+", " ", source)
        for quote in re.findall(r"[\"“]([^\"”]{12,})[\"”]", text):
            if re.sub(r"\s+", " ", quote).strip() not in hay:
                reasons.append("quote is not in the source")
                break
    return reasons


def _plain(text: str) -> str:
    text = text.replace("—", ", ").replace("–", ", ")
    lines = text.strip().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return text.strip()
    last = lines[-1].strip()
    if re.fullmatch(r"https?://\S+|\[[^\]]+\]\(https?://[^)\s]+\)", last):
        lines = lines[:-1]
        body = "\n".join(lines).strip()
        if not body:
            text = last
        else:
            parts = re.split(r"(?<=[.!?])\s+", body, maxsplit=1)
            text = (parts[0] + " " + last + " " + parts[1]) if len(parts) == 2 else (body + " " + last)
    return text.strip()


def _strip_markdown(text: str) -> str:
    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\2", text)


def _model(system: str, user: str) -> tuple[str, str]:
    main = skool_promo._env(skool_promo.JANITOR_ENV, "GEMINI_MODEL")
    if not main:
        return "", "GEMINI_MODEL missing"
    tier = ["gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon", "gemini-4-argon"]
    models = [main] if main in tier else []
    models.extend(name for name in tier if name not in models)
    last = "Gemini did not answer"
    for model in models:
        for attempt in range(4):
            try:
                text = ask(system, user, model, timeout=240).strip()
            except Exception as exc:
                text = ""
                last = f"{model}: {exc}"
                if re.search(r"not signed in|agy not found", last, re.I):
                    return "", last
            if text:
                return text, ""
            last = last or f"{model}: empty reply"
            limited = bool(re.search(r"high demand|resource exhausted|quota|rate limit|usage limit|429|503", last, re.I))
            if re.search(r"per day|not found", last, re.I):
                break
            if limited and attempt < 3:
                time.sleep((10, 22, 33)[attempt])
                continue
            break
    return "", last or "generate failed"


def _json(text: str) -> dict[str, Any] | None:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def _draft(system: str, user: str) -> tuple[dict[str, Any] | None, str]:
    text, err = _model(system, user)
    if not text:
        return None, err or "generate failed"
    data = _json(text)
    if not data:
        return None, "model returned non-JSON"
    return data, ""


def _lengths(raw: str, shuffle: bool) -> tuple[dict[str, str], dict[str, str]]:
    try:
        data = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    old_len = data.get("lengths") if isinstance(data.get("lengths"), dict) else {}
    old_men = data.get("mentions") if isinstance(data.get("mentions"), dict) else {}
    if shuffle or not all(old_len.get(key) in TIERS for key, _label in LABELS):
        old_len = {key: random.choice(TIERS) if shuffle or old_len.get(key) not in TIERS else old_len[key] for key, _label in LABELS}
    if not all(old_men.get(key) in ("domain", "video", "course") for key, _label in LABELS):
        old_men = {key: old_men[key] if old_men.get(key) in ("domain", "video", "course") else _mention() for key, _label in LABELS}
    return old_len, old_men


def generate(conn, hit_id: int = 0, shuffle: bool = False, key: str = "", instruction: str = "") -> dict[str, Any]:
    ensure_tables(conn)
    if not SKILL.is_file() or not VOICE.is_file():
        return {"ok": False, "error": "promo skill or voice skill missing", "generated": 0, "errors": []}
    if hit_id:
        rows = conn.execute("SELECT * FROM promo_hits WHERE id = ? AND status != 'dismissed'", (hit_id,)).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM promo_hits
            WHERE status = 'found' AND (comments IS NULL OR comments = '' OR comments = '{}')
            ORDER BY posted_at DESC, id
            LIMIT 5
            """
        ).fetchall()
    system = VOICE.read_text(encoding="utf-8") + "\n\n" + SKILL.read_text(encoding="utf-8")
    if key:
        label = dict(LABELS).get(key) or ""
        if not label:
            return {"ok": False, "error": "unknown version", "generated": 0, "errors": []}
        instruction = instruction.strip()
        if not instruction:
            return {"ok": False, "error": "write how this comment should change", "generated": 0, "errors": []}
        if not rows:
            return {"ok": False, "error": "unknown hit", "generated": 0, "errors": []}
        row = rows[0]
        try:
            stored = json.loads(row["comments"] or "{}")
        except json.JSONDecodeError:
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        course = _course(str(row["course_code"] or ""))
        shown = str(row["body"] or "").strip() or str(row["excerpt"] or "")
        video, classroom, source, thin = _source(course, str(row["title"] or ""), shown)
        if not video and "youtu" in str(row["link_url"] or ""):
            video = str(row["link_url"])
        if not classroom and "skool.com" in str(row["link_url"] or ""):
            classroom = str(row["link_url"])
        lengths, mentions = _lengths(str(row["comments"] or ""), False)
        prior = stored.get("mentions") if isinstance(stored.get("mentions"), dict) else {}
        if prior.get(key) not in ("domain", "video", "course"):
            mentions[key] = "video" if video and not thin else ("course" if classroom else "domain")
            if not re.search(r"\?|\bhow do i\b|\bstuck\b|\bhelp\b", f"{row['title']}\n{shown}", re.I):
                mentions[key] = "domain"
        elif mentions[key] == "video" and not video:
            mentions[key] = "domain"
        elif mentions[key] == "course" and not classroom:
            mentions[key] = "domain"
        platform = str(row["platform"] or "")
        kind = mentions[key]
        target = "the plain text aquarius.academy" if kind == "domain" else (video if kind == "video" else classroom)
        syntax = (
            "Plain text. A video or course mention is the bare URL inside a sentence. No markdown brackets."
            if platform in ("medium", "youtube")
            else "Video or course mentions are one markdown link [anchor](URL). Domain mentions are the plain characters aquarius.academy."
        )
        user = (
            f"Platform: {platform}\n"
            f"Link syntax: {syntax}\n"
            f"Course: {row['course_code']} {row['course_title']}\n"
            f"Post title: {row['title']}\n"
            f"Post author: {row['author']}\n"
            f"Post:\n{shown or '(no body)'}\n\n"
            f"Source text for a verbatim quote. Do not quote anything outside this text:\n{source or '(none)'}\n\n"
            f"Rewrite only {key} ({label}). Length {lengths[key]}. Mention {kind}: {target}.\n"
            f"Current comment:\n{str(stored.get(key) or '').strip() or '(none)'}\n\n"
            f"Instruction:\n{instruction}\n\n"
            'Return JSON only: {"comment": ""}. The comment field is the new text for this one version.'
        )
        single = system + '\n\nThis call rewrites one comment. Return {"comment": ""} and nothing else.\n'
        data, err = _draft(single, user)
        comment = ""
        if isinstance(data, dict):
            if isinstance(data.get("comment"), str):
                comment = data["comment"].strip()
            elif isinstance(data.get("comments"), dict):
                comment = str(data["comments"].get(key) or "").strip()
        if not comment:
            return {"ok": False, "error": err or "model returned no comment", "generated": 0, "errors": [err or "model returned no comment"]}
        why = _gate(comment, platform, kind, target if kind != "domain" else "", source, key == "referential")
        if why:
            again, _again_err = _draft(single, user + "\n\nFix this comment:\n" + comment + "\n" + ", ".join(why))
            if isinstance(again, dict):
                if isinstance(again.get("comment"), str) and again["comment"].strip():
                    comment = again["comment"].strip()
                elif isinstance(again.get("comments"), dict) and str(again["comments"].get(key) or "").strip():
                    comment = str(again["comments"].get(key) or "").strip()
        comment = _plain(comment)
        if platform in ("medium", "youtube"):
            comment = _strip_markdown(comment)
        why = _gate(comment, platform, kind, video if kind == "video" else classroom, source, key == "referential")
        stored[key] = comment
        stored["lengths"] = lengths
        stored["mentions"] = mentions
        conn.execute(
            """
            UPDATE promo_hits
            SET comments = ?, status = 'drafted', note = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(stored, ensure_ascii=False), "; ".join(f"{key}: {item}" for item in why)[:500], _utc(), int(row["id"])),
        )
        conn.commit()
        return {"ok": True, "generated": 1, "errors": [f"{key}: {', '.join(why)}"] if why else []}
    done = 0
    errors: list[str] = []
    for row in rows:
        course = _course(str(row["course_code"] or ""))
        shown = str(row["body"] or "").strip() or str(row["excerpt"] or "")
        video, classroom, source, thin = _source(course, str(row["title"] or ""), shown)
        if not video and "youtu" in str(row["link_url"] or ""):
            video = str(row["link_url"])
        if not classroom and "skool.com" in str(row["link_url"] or ""):
            classroom = str(row["link_url"])
        lengths, mentions = _lengths(str(row["comments"] or ""), shuffle)
        kind = "domain"
        if re.search(r"\?|\bhow do i\b|\bstuck\b|\bhelp\b", f"{row['title']}\n{shown}", re.I):
            kind = "video" if video and not thin else ("course" if classroom else "domain")
        for key, _label in LABELS:
            mentions[key] = kind
        platform = str(row["platform"] or "")
        syntax = (
            "Plain text. A video or course mention is the bare URL inside a sentence. No markdown brackets."
            if platform in ("medium", "youtube")
            else "Video or course mentions are one markdown link [anchor](URL). Domain mentions are the plain characters aquarius.academy."
        )
        lines = []
        for key, label in LABELS:
            kind = mentions[key]
            target = "the plain text aquarius.academy" if kind == "domain" else (video if kind == "video" else classroom)
            lines.append(f"{key} ({label}): length {lengths[key]}; mention {kind}: {target}")
        user = (
            f"Platform: {platform}\n"
            f"Link syntax: {syntax}\n"
            f"Course: {row['course_code']} {row['course_title']}\n"
            f"Post title: {row['title']}\n"
            f"Post author: {row['author']}\n"
            f"Post:\n{shown or '(no body)'}\n\n"
            f"Source text for a verbatim quote. Do not quote anything outside this text:\n{source or '(none)'}\n\n"
            "Versions:\n"
            + "\n".join(lines)
        )
        data, err = _draft(system, user)
        if not data:
            errors.append(f"{row['id']}: {err}")
            conn.execute(
                "UPDATE promo_hits SET note = ?, updated_at = ? WHERE id = ?",
                ((err or "generate failed")[:500], _utc(), int(row["id"])),
            )
            continue
        if data.get("skip"):
            conn.execute(
                "UPDATE promo_hits SET status = 'skip', note = ?, comments = '', updated_at = ? WHERE id = ?",
                (str(data.get("reason") or "off topic")[:500], _utc(), int(row["id"])),
            )
            done += 1
            continue
        got = data.get("comments") if isinstance(data.get("comments"), dict) else {}
        comments = {key: str(got.get(key) or "").strip() for key, _label in LABELS}
        problems = {
            key: _gate(comments[key], platform, mentions[key], video if mentions[key] == "video" else classroom, source, key == "referential")
            for key, _label in LABELS
            if comments[key]
        }
        missing = [key for key, _label in LABELS if not comments[key]]
        if any(problems.values()) or missing:
            fix = (
                "Rewrite only the versions listed. Keep each length and put the mention in the middle, not on the last line.\n"
                + "\n".join(
                    f"{key}: {', '.join(problems.get(key) or ['empty'])}\n{comments.get(key) or ''}"
                    for key, _label in LABELS
                    if key in problems or key in missing
                )
            )
            again, _again_err = _draft(system, user + "\n\n" + fix)
            if again and isinstance(again.get("comments"), dict):
                for key, _label in LABELS:
                    if key in problems or key in missing:
                        comments[key] = str(again["comments"].get(key) or comments[key]).strip()
        for key, _label in LABELS:
            comments[key] = _plain(comments[key])
            if platform in ("medium", "youtube"):
                comments[key] = _strip_markdown(comments[key])
        left = []
        for key, _label in LABELS:
            target = video if mentions[key] == "video" else classroom
            why = _gate(comments[key], platform, mentions[key], target, source, key == "referential")
            if why:
                left.append(f"{key}: {', '.join(why)}")
        comments["lengths"] = lengths
        comments["mentions"] = mentions
        conn.execute(
            """
            UPDATE promo_hits
            SET comments = ?, status = 'drafted', note = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(comments, ensure_ascii=False), "; ".join(left)[:500], _utc(), int(row["id"])),
        )
        done += 1
    conn.commit()
    return {"ok": True, "generated": done, "errors": errors}


def save_hit(conn, hit_id: int, key: str, body: str) -> str:
    ensure_tables(conn)
    if key not in {name for name, _label in LABELS}:
        return "unknown version"
    row = conn.execute("SELECT comments, status FROM promo_hits WHERE id = ?", (hit_id,)).fetchone()
    if not row:
        return "unknown hit"
    try:
        data = json.loads(row["comments"] or "{}")
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[key] = body.strip()
    drafted = any(str(data.get(name) or "").strip() for name, _label in LABELS)
    conn.execute(
        "UPDATE promo_hits SET comments = ?, status = ?, updated_at = ? WHERE id = ?",
        (json.dumps(data, ensure_ascii=False), "drafted" if drafted else "found", _utc(), hit_id),
    )
    conn.commit()
    return ""


def dismiss(conn, hit_id: int) -> str:
    ensure_tables(conn)
    cur = conn.execute(
        "UPDATE promo_hits SET status = 'dismissed', updated_at = ? WHERE id = ?",
        (_utc(), hit_id),
    )
    conn.commit()
    return "" if cur.rowcount else "unknown hit"
