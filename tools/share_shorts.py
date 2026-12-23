#!/usr/bin/env python3
"""Publish Shorts to social APIs through Nango.

Secrets stay in gitignored .env and nango/. Authorize each integration at
https://app.nango.dev, then put connection IDs in nango/connections.json.

  python3 tools/share_shorts.py platforms
  python3 tools/share_shorts.py status
  python3 tools/share_shorts.py share Shorts/clip.mp4 --to youtube,tiktok --title "Title"
  python3 tools/share_shorts.py share Shorts/clip.mp4 --to youtube --project Gudasol --socialbee --title "Title"
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import socialbee_webhook

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore


def https_opener() -> urllib.request.OpenerDirector:
    context = ssl.create_default_context(cafile=certifi.where() if certifi else None)
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))

ROOT = Path(__file__).resolve().parents[1]
os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")
NANGO_DIR = ROOT / "nango"
CONNECTIONS_PATH = NANGO_DIR / "connections.json"
EXAMPLE_CONNECTIONS = Path(__file__).resolve().parent / "share_connections.example.json"
ENV_PATH = ROOT / ".env"
DEFAULT_DISCLAIMER = (
    "This work was not created by Gudasol and was not explicitly authorized "
    "by Gudasol as an official release. AI-generated. Gudasol AI."
)

PLATFORMS: dict[str, dict[str, Any]] = {
    "youtube": {
        "label": "YouTube / YouTube Shorts",
        "aspects": ("9:16", "16:9"),
        "needs": "YouTube Data API resumable upload. 9:16 + Shorts in the title lands as a Short.",
        "public_url": False,
    },
    "tiktok": {
        "label": "TikTok",
        "aspects": ("9:16",),
        "needs": "tiktok-personal (or tiktok-accounts) with publish scope. Uploads the local file.",
        "public_url": False,
    },
    "instagram": {
        "label": "Instagram Reels",
        "aspects": ("9:16",),
        "needs": "Facebook Graph connection plus ig_user_id. Meta fetches a public --url.",
        "public_url": True,
    },
    "linkedin": {
        "label": "LinkedIn",
        "aspects": ("16:9", "9:16"),
        "needs": "linkedin with w_member_social. Uploads the local file, then creates a post.",
        "public_url": False,
    },
    "facebook": {
        "label": "Facebook Page",
        "aspects": ("16:9", "9:16"),
        "needs": "facebook connection plus page_id. create-page-video with a public --url.",
        "public_url": True,
    },
    "x": {
        "label": "X (Twitter)",
        "aspects": ("16:9", "9:16"),
        "needs": "twitter-v2 connection. Tweets text plus --url until chunked upload is added.",
        "public_url": True,
    },
    "pinterest": {
        "label": "Pinterest",
        "aspects": ("16:9", "9:16"),
        "needs": "pinterest connection plus board_id. Pin from a public --url.",
        "public_url": True,
    },
    "reddit": {
        "label": "Reddit",
        "aspects": ("9:16", "16:9"),
        "needs": "reddit connection plus subreddit. Uploads the local file to r/<subreddit>.",
        "public_url": False,
    },
}


def die(message: str, code: int = 1) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(message if code == 1 else f"{code}: {message}")


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key == "SOCIALBEE_WEBHOOK_URL":
            continue
        os.environ.setdefault(key, value.strip().strip("'").strip('"'))


def http_request(
    method: str,
    url: str,
    *,
    json_body: Any | None = None,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int = 120,
) -> tuple[int, dict[str, str], Any]:
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    hdrs: dict[str, str] = {}
    body = data
    if json_body is not None:
        hdrs["Content-Type"] = "application/json"
        body = json.dumps(json_body).encode("utf-8")
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with https_opener().open(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                parsed: Any = json.loads(raw.decode("utf-8") or "null")
            except json.JSONDecodeError:
                parsed = raw
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, parsed
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err)
        except json.JSONDecodeError:
            parsed = err
        raise RuntimeError(f"{method} {url} -> {exc.code}: {parsed}") from exc


def tiktok_access_token() -> str:
    load_env(ENV_PATH)
    token = os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip()
    refresh = os.environ.get("TIKTOK_REFRESH_TOKEN", "").strip()
    client_key = os.environ.get("TIKTOK_CLIENT_KEY", "").strip()
    client_secret = os.environ.get("TIKTOK_CLIENT_SECRET", "").strip()
    if refresh and client_key and client_secret:
        _, _, body = http_request(
            "POST",
            "https://open.tiktokapis.com/v2/oauth/token/",
            data=urllib.parse.urlencode(
                {
                    "client_key": client_key,
                    "client_secret": client_secret,
                    "grant_type": "refresh_token",
                    "refresh_token": refresh,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if isinstance(body, dict):
            nested = body.get("data") if isinstance(body.get("data"), dict) else body
            if nested.get("access_token"):
                return str(nested["access_token"])
    return token


class Nango:
    def __init__(self, api_key: str, host: str) -> None:
        self.api_key = api_key
        self.host = host.rstrip("/")

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any | None = None,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        timeout: int = 120,
    ) -> tuple[int, dict[str, str], Any]:
        url = path if path.startswith("http") else f"{self.host}{path}"
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        hdrs = {"Authorization": f"Bearer {self.api_key}"}
        body = data
        if json_body is not None:
            hdrs["Content-Type"] = "application/json"
            body = json.dumps(json_body).encode("utf-8")
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            with https_opener().open(req, timeout=timeout) as resp:
                raw = resp.read()
                try:
                    parsed: Any = json.loads(raw.decode("utf-8") or "null")
                except json.JSONDecodeError:
                    parsed = raw
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, parsed
        except urllib.error.HTTPError as exc:
            err = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(err)
            except json.JSONDecodeError:
                parsed = err
            raise RuntimeError(f"{method} {url} -> {exc.code}: {parsed}") from exc

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)[2]

    def list_connections(self) -> list[dict[str, Any]]:
        payload = self.get("/connections")
        if isinstance(payload, dict):
            return list(payload.get("connections") or payload.get("data") or [])
        return []

    def list_integrations(self) -> list[dict[str, Any]]:
        payload = self.get("/integrations")
        if isinstance(payload, dict):
            return list(payload.get("data") or payload.get("configs") or [])
        return []

    def trigger(
        self,
        integration_id: str,
        connection_id: str,
        action_name: str,
        input_data: dict[str, Any] | None = None,
    ) -> Any:
        return self.request(
            "POST",
            "/action/trigger",
            json_body={"action_name": action_name, "input": input_data or {}},
            headers={
                "Connection-Id": connection_id,
                "Provider-Config-Key": integration_id,
            },
        )[2]

    def proxy(
        self,
        method: str,
        integration_id: str,
        connection_id: str,
        endpoint: str,
        **kwargs: Any,
    ) -> tuple[int, dict[str, str], Any]:
        if not endpoint.startswith("/"):
            endpoint = "/" + endpoint
        extra = kwargs.pop("headers", {}) or {}
        headers = {
            "Connection-Id": connection_id,
            "Provider-Config-Key": integration_id,
            **extra,
        }
        return self.request(method, f"/proxy{endpoint}", headers=headers, **kwargs)


def ensure_local_dir() -> None:
    NANGO_DIR.mkdir(parents=True, exist_ok=True)
    if not CONNECTIONS_PATH.exists() and EXAMPLE_CONNECTIONS.exists():
        CONNECTIONS_PATH.write_text(EXAMPLE_CONNECTIONS.read_text(encoding="utf-8"), encoding="utf-8")


def load_connections(niche: Path | None = None) -> dict[str, Any]:
    ensure_local_dir()
    load_env(ENV_PATH)
    path = CONNECTIONS_PATH
    if niche is not None and (niche / "connections.json").is_file():
        path = niche / "connections.json"
    local: dict[str, Any] = {}
    if path.is_file():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            local = loaded
    local["_file"] = str(path)
    env_map = {
        "facebook": {"page_id": "FACEBOOK_PAGE_ID"},
        "linkedin": {"owner_id": "LINKEDIN_OWNER_ID"},
    }
    for name, fields in env_map.items():
        cfg = dict(local.get(name) or {}) if isinstance(local.get(name), dict) else {}
        for key, env_name in fields.items():
            value = os.environ.get(env_name, "").strip()
            if value:
                cfg[key] = value
        local[name] = cfg
    return local


def nango_client() -> Nango:
    load_env(ENV_PATH)
    key = os.environ.get("NANGO_API_KEY", "").strip()
    if not key:
        die("Missing NANGO_API_KEY. Put it in .env (gitignored).")
    host = os.environ.get("NANGO_HOST", "https://api.nango.dev").strip()
    return Nango(key, host)


PROVIDER_HINTS = {
    "youtube": ("youtube",),
    "tiktok": ("tiktok-personal", "tiktok-accounts", "tiktok"),
    "instagram": ("facebook", "instagram"),
    "linkedin": ("linkedin",),
    "facebook": ("facebook",),
    "x": ("twitter-v2", "twitter"),
    "pinterest": ("pinterest",),
    "reddit": ("reddit",),
}


def save_connections(local: dict[str, Any]) -> None:
    path = Path(str(local.get("_file") or CONNECTIONS_PATH))
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {key: value for key, value in local.items() if key != "_file"}
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def require_cfg(local: dict[str, Any], name: str, client: Nango | None = None) -> dict[str, Any]:
    cfg = local.get(name) or {}
    if not isinstance(cfg, dict):
        die(f"{name} in {CONNECTIONS_PATH} must be an object.")
    cfg = dict(cfg)
    if not (cfg.get("connection_id") or "").strip() and client is not None:
        hints = PROVIDER_HINTS.get(name, (name,))
        for row in client.list_connections():
            provider = str(row.get("provider") or "").lower()
            integration = str(
                row.get("provider_config_key") or row.get("providerConfigKey") or ""
            ).lower()
            if provider in hints or integration in hints or any(h in integration for h in hints):
                cfg["connection_id"] = str(row.get("connection_id") or row.get("connectionId") or "")
                cfg["integration_id"] = str(
                    row.get("provider_config_key")
                    or row.get("providerConfigKey")
                    or cfg.get("integration_id")
                    or ""
                )
                local[name] = {**cfg}
                save_connections(local)
                print(f"using Nango {name} connection {cfg['connection_id']} ({cfg['integration_id']})")
                break
    if not (cfg.get("connection_id") or "").strip():
        die(
            f"{name} is missing connection_id in {CONNECTIONS_PATH}. "
            "Authorize the app in Nango, then paste the connection ID."
        )
    if not (cfg.get("integration_id") or "").strip():
        die(f"{name} is missing integration_id in {CONNECTIONS_PATH}.")
    return cfg


def letterbox_16x9(src: Path) -> Path:
    out = Path(tempfile.mkdtemp(prefix="share-16x9-")) / (src.stem + "-16x9.mp4")
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vf",
        "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(out),
    ]
    subprocess.run(cmd, check=True)
    return out


def _yt_title_key(title: str) -> str:
    text = re.sub(r"\s+", " ", (title or "").strip().lower())
    return re.sub("^aquarius academy\\s*[|\u2a07]+\\s*", "", text).strip()


def youtube_same_title(client: Nango, cfg: dict[str, Any], title: str) -> dict[str, str] | None:
    """An upload this channel already has under this title. None when none matches."""
    want = _yt_title_key(title)
    if not want:
        return None
    try:
        _, _, data = client.proxy(
            "GET",
            cfg["integration_id"],
            cfg["connection_id"],
            "/youtube/v3/search",
            params={"part": "snippet", "forMine": "true", "type": "video", "q": title[:80], "maxResults": "15"},
        )
    except Exception as exc:
        print(f"youtube title check failed: {exc}")
        return None
    for item in (data or {}).get("items") or []:
        sn = item.get("snippet") or {}
        if _yt_title_key(sn.get("title") or "") != want:
            continue
        vid = str((item.get("id") or {}).get("videoId") or "")
        if not vid:
            continue
        return {"id": vid, "url": f"https://www.youtube.com/watch?v={vid}"}
    return None


def smaller_mp4(video: Path) -> Path:
    """This Mac's ffmpeg has VideoToolbox only, and several hosts refuse a file over 70MB."""
    size = video.stat().st_size
    if size <= 70_000_000:
        return video
    shrunk = Path(tempfile.gettempdir()) / f"yt-{video.stem}.mp4"
    try:
        listed = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-encoders"],
            text=True,
            stderr=subprocess.STDOUT,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        listed = ""
    codec = (
        ["-c:v", "libx264", "-preset", "veryfast", "-b:v", "2200k", "-maxrate", "2500k", "-bufsize", "5000k"]
        if "libx264" in listed
        else ["-c:v", "h264_videotoolbox", "-b:v", "2200k"]
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(video),
            *codec, "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
            str(shrunk),
        ],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if shrunk.is_file() and 0 < shrunk.stat().st_size < size:
        print(f"upload file {size} -> {shrunk.stat().st_size}", flush=True)
        return shrunk
    print(f"upload file left at {size}", flush=True)
    return video


def publish_youtube(
    client: Nango,
    cfg: dict[str, Any],
    video: Path,
    title: str,
    description: str,
    tags: list[str],
    privacy: str,
) -> Any:
    video = smaller_mp4(video)
    size = video.stat().st_size
    print(f"youtube file {size} bytes", flush=True)
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": "22",
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    status, headers, _ = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        json_body=body,
        headers={
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        },
    )
    location = headers.get("location") or ""
    if not location:
        die(f"YouTube did not return an upload Location header (HTTP {status}).")
    parsed = urllib.parse.urlparse(location)
    if "googleapis.com" not in (parsed.netloc or ""):
        path = parsed.path or ""
        if path.startswith("/proxy/"):
            path = path[len("/proxy"):]
        if not path.startswith("/"):
            path = "/" + path
        location = "https://www.googleapis.com" + path + (f"?{parsed.query}" if parsed.query else "")
    print(f"youtube upload host {urllib.parse.urlparse(location).netloc}", flush=True)
    try:
        with https_opener().open(
            urllib.request.Request(
                location,
                data=video.read_bytes(),
                method="PUT",
                headers={"Content-Type": "video/mp4", "Content-Length": str(size)},
            ),
            timeout=600,
        ) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", errors="replace")
        die(f"YouTube upload HTTP {exc.code}: {err[:400]}")
    try:
        return json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {"raw": raw}


def publish_youtube_thumbnail(client: Nango, cfg: dict[str, Any], video_id: str, image: Path) -> Any:
    """Set the custom thumbnail. Shorts want a 9:16 jpg."""
    payload = image.read_bytes()
    _, _, data = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/upload/youtube/v3/thumbnails/set",
        params={"videoId": video_id},
        data=payload,
        headers={"Content-Type": "image/jpeg", "Content-Length": str(len(payload))},
    )
    return data


def publish_youtube_comment(client: Nango, cfg: dict[str, Any], video_id: str, text: str) -> Any:
    """Top comment: the Skool course, then one link for the person who was clipped."""
    _, _, data = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/youtube/v3/commentThreads",
        params={"part": "snippet"},
        json_body={
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {"snippet": {"textOriginal": text}},
            }
        },
    )
    return data


def tiktok_init_body(video: Path, title: str, privacy: str, inbox: bool) -> dict[str, Any]:
    size = video.stat().st_size
    chunk = size if size <= 64 * 1024 * 1024 else 10_000_000
    source = {
        "source": "FILE_UPLOAD",
        "video_size": size,
        "chunk_size": chunk,
        "total_chunk_count": max(1, size // chunk),
    }
    if inbox:
        return {"source_info": source}
    return {
        "post_info": {
            "title": title[:2200],
            "privacy_level": privacy,
            "disable_duet": False,
            "disable_comment": False,
            "disable_stitch": False,
            "video_cover_timestamp_ms": 1000,
        },
        "source_info": source,
        "post_mode": "DIRECT_POST",
        "media_type": "VIDEO",
    }


def tiktok_upload_url_from(init: Any) -> str | None:
    if not isinstance(init, dict):
        return None
    data = init.get("data") if isinstance(init.get("data"), dict) else init
    return data.get("upload_url") or init.get("upload_url")


def tiktok_put_video(upload_url: str, video: Path) -> str:
    size = video.stat().st_size
    chunk = size if size <= 64 * 1024 * 1024 else 10_000_000
    raw = video.read_bytes()
    start = 0
    last = ""
    for i in range(max(1, size // chunk)):
        end = size if i == max(1, size // chunk) - 1 else start + chunk
        piece = raw[start:end]
        req = urllib.request.Request(
            upload_url,
            data=piece,
            method="PUT",
            headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(len(piece)),
                "Content-Range": f"bytes {start}-{end - 1}/{size}",
            },
        )
        with https_opener().open(req, timeout=600) as resp:
            last = resp.read().decode("utf-8", errors="replace") or "ok"
        start = end
    return last


def publish_tiktok_direct(video: Path, title: str, privacy: str) -> Any:
    token = tiktok_access_token()
    if not token:
        die("Missing TIKTOK_ACCESS_TOKEN in .env")
    attempts = (
        ("/v2/post/publish/video/init/", False),
        ("/v2/post/publish/inbox/video/init/", True),
    )
    last: Any = None
    for path, inbox in attempts:
        try:
            _, _, init = http_request(
                "POST",
                f"https://open.tiktokapis.com{path}",
                json_body=tiktok_init_body(video, title, privacy, inbox),
                headers={"Authorization": f"Bearer {token}"},
            )
        except RuntimeError as exc:
            last = str(exc)
            continue
        upload_url = tiktok_upload_url_from(init)
        if not upload_url:
            last = init
            continue
        raw = tiktok_put_video(upload_url, video)
        return {"mode": "inbox" if inbox else "direct", "init": init, "upload_status": raw}
    die(f"TikTok init did not return upload_url: {last}")


def publish_tiktok(client: Nango, cfg: dict[str, Any], video: Path, title: str) -> Any:
    privacy = cfg.get("privacy_level") or "SELF_ONLY"
    attempts = (
        ("/v2/post/publish/video/init/", False),
        ("/v2/post/publish/inbox/video/init/", True),
    )
    last: Any = None
    for path, inbox in attempts:
        try:
            _, _, init = client.proxy(
                "POST",
                cfg["integration_id"],
                cfg["connection_id"],
                path,
                json_body=tiktok_init_body(video, title, privacy, inbox),
            )
        except RuntimeError as exc:
            last = str(exc)
            continue
        upload_url = tiktok_upload_url_from(init)
        if not upload_url:
            last = init
            continue
        raw = tiktok_put_video(upload_url, video)
        return {"mode": "inbox" if inbox else "direct", "init": init, "upload_status": raw}
    die(f"TikTok init did not return upload_url: {last}")


def publish_linkedin(client: Nango, cfg: dict[str, Any], video: Path, title: str, text: str) -> Any:
    owner_id = (cfg.get("owner_id") or "").strip()
    if not owner_id:
        me = client.proxy("GET", cfg["integration_id"], cfg["connection_id"], "/v2/userinfo")[2]
        owner_id = (me or {}).get("sub") if isinstance(me, dict) else ""
        if not owner_id:
            die("LinkedIn owner_id missing and /v2/userinfo did not return sub.")
    size = video.stat().st_size
    init_body = {
        "initializeUploadRequest": {
            "owner": f"urn:li:person:{owner_id}",
            "fileSizeBytes": size,
            "uploadCaptions": False,
            "uploadThumbnail": False,
        }
    }
    _, _, init = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/rest/videos",
        params={"action": "initializeUpload"},
        json_body=init_body,
        headers={"LinkedIn-Version": "202405", "X-Restli-Protocol-Version": "2.0.0"},
    )
    value = (init or {}).get("value") if isinstance(init, dict) else {}
    upload_url = (value or {}).get("uploadUrl")
    video_urn = (value or {}).get("video")
    if not upload_url or not video_urn:
        die(f"LinkedIn initializeUpload missing uploadUrl/video: {init}")
    req = urllib.request.Request(
        upload_url,
        data=video.read_bytes(),
        method="PUT",
        headers={"Content-Type": "application/octet-stream"},
    )
    with urllib.request.urlopen(req, timeout=600):
        pass
    posted = client.trigger(
        cfg["integration_id"],
        cfg["connection_id"],
        "post",
        {"text": text, "videoURN": video_urn, "videoTitle": title, "ownerId": owner_id},
    )
    return {"video_urn": video_urn, "post": posted}


def publish_instagram(client: Nango, cfg: dict[str, Any], public_url: str, caption: str) -> Any:
    ig_user_id = (cfg.get("ig_user_id") or "").strip()
    if not ig_user_id:
        die("instagram.ig_user_id is required in nango/connections.json")
    _, _, container = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        f"/{ig_user_id}/media",
        params={
            "media_type": "REELS",
            "video_url": public_url,
            "caption": caption,
            "share_to_feed": "true",
        },
    )
    creation_id = (container or {}).get("id") if isinstance(container, dict) else None
    if not creation_id:
        die(f"Instagram media container missing id: {container}")
    _, _, published = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        f"/{ig_user_id}/media_publish",
        params={"creation_id": creation_id},
    )
    return {"container": container, "published": published}


def publish_facebook(client: Nango, cfg: dict[str, Any], public_url: str, title: str, description: str) -> Any:
    page_id = (cfg.get("page_id") or "").strip()
    if not page_id:
        die("facebook.page_id is required in nango/connections.json")
    return client.trigger(
        cfg["integration_id"],
        cfg["connection_id"],
        "create-page-video",
        {"page_id": page_id, "file_url": public_url, "title": title, "description": description},
    )


def publish_x(client: Nango, cfg: dict[str, Any], public_url: str, text: str) -> Any:
    _, _, result = client.proxy(
        "POST",
        cfg["integration_id"],
        cfg["connection_id"],
        "/2/tweets",
        json_body={"text": f"{text}\n{public_url}".strip()},
    )
    return result


def publish_pinterest(
    client: Nango,
    cfg: dict[str, Any],
    public_url: str,
    title: str,
    description: str,
    video: Path | None = None,
) -> Any:
    board_id = (cfg.get("board_id") or "").strip()
    if not board_id:
        die("pinterest.board_id is required in nango/connections.json")
    if video is not None and video.is_file():
        _, _, media = client.proxy(
            "POST",
            cfg["integration_id"],
            cfg["connection_id"],
            "/v5/media",
            json_body={"media_type": "video"},
        )
        if not isinstance(media, dict) or not media.get("upload_url") or not media.get("media_id"):
            die(f"Pinterest media register missing upload_url: {media}")
        boundary = "----PinBoundary7a3"
        chunks: list[bytes] = []
        for key, value in (media.get("upload_parameters") or {}).items():
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            )
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{video.name}"\r\n'
                "Content-Type: video/mp4\r\n\r\n"
            ).encode()
        )
        chunks.append(video.read_bytes())
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            str(media["upload_url"]),
            data=b"".join(chunks),
            method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with https_opener().open(req, timeout=600) as resp:
            resp.read()
        media_id = str(media["media_id"])
        state = ""
        status_body: Any = None
        for _ in range(36):
            _, _, status_body = client.proxy(
                "GET",
                cfg["integration_id"],
                cfg["connection_id"],
                f"/v5/media/{media_id}",
            )
            state = str(status_body.get("status") or "") if isinstance(status_body, dict) else ""
            if state in ("succeeded", "failed"):
                break
            time.sleep(5)
        if state != "succeeded":
            die(f"Pinterest media not ready ({state}): {status_body}")
        body: dict[str, Any] = {
            "board_id": board_id,
            "title": title[:100],
            "description": description[:800],
            "media_source": {
                "source_type": "video_id",
                "media_id": media_id,
                "cover_image_key_frame_time": 1,
            },
        }
        if public_url:
            body["link"] = public_url
        return client.proxy(
            "POST",
            cfg["integration_id"],
            cfg["connection_id"],
            "/v5/pins",
            json_body=body,
        )[2]
    registered = client.trigger(
        cfg["integration_id"],
        cfg["connection_id"],
        "register-media-upload",
        {"media_type": "video"},
    )
    return client.trigger(
        cfg["integration_id"],
        cfg["connection_id"],
        "create-pin",
        {
            "board_id": board_id,
            "title": title,
            "description": description,
            "media_source": {"source_type": "video_id", "url": public_url},
            "link": public_url,
            "registered": registered,
        },
    )


def publish_reddit(client: Nango, cfg: dict[str, Any], video: Path, title: str) -> Any:
    sub = str(cfg.get("subreddit") or "").strip().strip("/")
    if "/r/" in sub:
        sub = sub.split("/r/", 1)[1].split("/", 1)[0]
    if sub.lower().startswith("r/"):
        sub = sub[2:]
    if not sub:
        die("reddit.subreddit is required in the project connections.json")
    agent = {"User-Agent": "AquariusAcademy/1.0 by Aquarius_Academy"}
    try:
        _, _, me = client.proxy(
            "GET",
            cfg["integration_id"],
            cfg["connection_id"],
            "/api/v1/me",
            headers=agent,
        )
    except RuntimeError as exc:
        if "403" in str(exc):
            die(
                "Reddit refused /api/v1/me. Reconnect the Nango reddit connection "
                "with scopes identity, submit, read, and mysubreddits, logged in as Aquarius_Academy."
            )
        raise
    who = str((me or {}).get("name") or "") if isinstance(me, dict) else ""
    if who != "Aquarius_Academy":
        die(f"reddit connection is u/{who or '?'}, not Aquarius_Academy")
    poster = Path(tempfile.mkdtemp(prefix="reddit-poster-")) / "poster.jpg"
    subprocess.run(
        ["ffmpeg", "-y", "-ss", "1", "-i", str(video), "-frames:v", "1", str(poster)],
        check=True,
        capture_output=True,
    )
    urls: dict[str, str] = {}
    for label, file, mime in (("video", video, "video/mp4"), ("poster", poster, "image/jpeg")):
        _, _, lease = client.proxy(
            "POST",
            cfg["integration_id"],
            cfg["connection_id"],
            "/api/media/asset",
            params={"filepath": file.name, "mimetype": mime},
            headers=agent,
        )
        args = (lease or {}).get("args") if isinstance(lease, dict) else None
        fields = (args or {}).get("fields") if isinstance(args, dict) else None
        action = str((args or {}).get("action") or "")
        if action.startswith("//"):
            action = "https:" + action
        if not action or not isinstance(fields, list):
            die(f"Reddit media lease missing upload target: {lease}")
        boundary = "----RedditBoundary7a3"
        chunks: list[bytes] = []
        key = ""
        for field in fields:
            name = str(field.get("name") or "")
            value = str(field.get("value") or "")
            if name == "key":
                key = value
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            )
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{file.name}"\r\n'
                f"Content-Type: {mime}\r\n\r\n"
            ).encode()
        )
        chunks.append(file.read_bytes())
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            action,
            data=b"".join(chunks),
            method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}", **agent},
        )
        with https_opener().open(req, timeout=600) as resp:
            resp.read()
        if not key:
            die(f"Reddit media lease had no key: {lease}")
        host = urllib.parse.urlparse(action).netloc
        urls[label] = key if key.startswith("http") else f"https://{host}/{key}"
    last: Any = None
    for _ in range(8):
        try:
            _, _, submitted = client.proxy(
                "POST",
                cfg["integration_id"],
                cfg["connection_id"],
                "/api/submit",
                params={
                    "api_type": "json",
                    "kind": "video",
                    "sr": sub,
                    "title": title[:300],
                    "url": urls["video"],
                    "video_poster_url": urls["poster"],
                    "resubmit": "true",
                    "sendreplies": "true",
                },
                headers=agent,
            )
        except RuntimeError as exc:
            last = str(exc)
            time.sleep(5)
            continue
        payload = submitted.get("json") if isinstance(submitted, dict) else None
        errors = payload.get("errors") if isinstance(payload, dict) else submitted
        if errors:
            last = errors
            time.sleep(5)
            continue
        data = payload.get("data") if isinstance(payload, dict) else {}
        return {
            "id": (data or {}).get("id") or (data or {}).get("name"),
            "url": (data or {}).get("url"),
            "user": who,
        }
    die(f"Reddit submit failed: {last}")


def cmd_platforms(_: argparse.Namespace) -> None:
    print("Platforms this repo can publish to through Nango:\n")
    for key, meta in PLATFORMS.items():
        aspects = ", ".join(meta["aspects"])
        print(f"  {key:12} {meta['label']}")
        print(f"               aspect {aspects}")
        print(f"               {meta['needs']}\n")
    print("Shorts in this project are 9:16. Use --aspect 16:9 to letterbox for landscape feeds.")
    print("Instagram, Facebook, X, and Pinterest need a public --url the platform can fetch.")


def cmd_status(_: argparse.Namespace) -> None:
    client = nango_client()
    local = load_connections()
    print("Nango integrations:")
    try:
        rows = client.list_integrations()
        if not rows:
            print("  none yet — add them at https://app.nango.dev/dev/integrations")
        for row in rows:
            key = row.get("unique_key") or row.get("uniqueKey")
            provider = row.get("provider")
            print(f"  {key}  (provider={provider})")
    except Exception as exc:
        print(f"  could not list integrations: {exc}")
    print("\nNango connections:")
    try:
        conns = client.list_connections()
        if not conns:
            print("  none yet — add them at https://app.nango.dev/dev/connections")
        for row in conns:
            print(
                f"  {row.get('provider_config_key') or row.get('providerConfigKey')}  "
                f"connection_id={row.get('connection_id') or row.get('connectionId')}  "
                f"provider={row.get('provider')}"
            )
    except Exception as exc:
        print(f"  could not list connections: {exc}")
    print(f"\nLocal map: {CONNECTIONS_PATH}")
    for name in PLATFORMS:
        cfg = local.get(name) or {}
        cid = (cfg.get("connection_id") or "").strip() if isinstance(cfg, dict) else ""
        print(f"  {name:12} {'ready' if cid else 'needs connection_id'}")


def socialbee_fanout(
    video: Path,
    title: str,
    description: str,
    tags: list[str],
    dry_run: bool,
) -> None:
    """Send one short to SocialBee. Failures are logged and do not stop publishing."""
    try:
        socialbee_webhook.deliver(
            video if dry_run else smaller_mp4(video),
            title,
            description,
            tags,
            dry_run=dry_run,
        )
    except (Exception, SystemExit) as exc:
        print(f"socialbee warning: {exc}", file=sys.stderr)


def cmd_share(args: argparse.Namespace) -> None:
    video = Path(args.video).expanduser()
    if not video.is_file():
        die(f"Video not found: {video}")
    names = [n.strip().lower() for n in args.to.split(",") if n.strip()]
    if names == ["all"]:
        names = list(PLATFORMS)
    unknown = [n for n in names if n not in PLATFORMS]
    if unknown:
        die(f"Unknown platform(s): {', '.join(unknown)}")
    title = args.title or video.stem.replace("-", " ")
    if "Gudasol AI" not in title:
        title = f"Gudasol AI | {title}"
    description = (args.description or args.caption or "").strip()
    if DEFAULT_DISCLAIMER.lower() not in description.lower():
        description = f"{description}\n\n{DEFAULT_DISCLAIMER}".strip()
    tags = [t.strip() for t in (args.tags or "Gudasol AI,EASY").split(",") if t.strip()]
    work = video
    if args.aspect == "16:9":
        print("Letterboxing to 16:9…")
        work = letterbox_16x9(video)
    load_env(ENV_PATH)
    if args.socialbee:
        socialbee_webhook.use_project_url(ROOT / (args.project or "Aquarius Academy") / ".env")
    socialbee = args.socialbee or bool(os.environ.get("SOCIALBEE_WEBHOOK_URL", "").strip())
    if args.dry_run:
        print(f"dry-run {work} -> {', '.join(names)}")
        print(f"title: {title}")
        print(f"description:\n{description}")
        if socialbee:
            socialbee_fanout(work, title, description, tags, True)
        return
    tiktok_direct = bool(os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip() or os.environ.get("TIKTOK_REFRESH_TOKEN", "").strip())
    needs_nango = any(not (n == "tiktok" and tiktok_direct) for n in names)
    client = nango_client() if needs_nango else None
    local = load_connections()
    results: dict[str, Any] = {}
    try:
        for name in names:
            meta = PLATFORMS[name]
            if meta["public_url"] and not args.url:
                print(f"skip {name}: needs --url (public HTTPS file the platform can fetch)")
                continue
            print(f"publishing {name}…")
            try:
                if name == "youtube":
                    cfg = require_cfg(local, name, client)
                    results[name] = publish_youtube(client, cfg, work, title, description, tags, args.privacy)
                elif name == "tiktok" and tiktok_direct:
                    print("using TIKTOK_ACCESS_TOKEN from .env")
                    privacy = (local.get("tiktok") or {}).get("privacy_level") if isinstance(local.get("tiktok"), dict) else None
                    results[name] = publish_tiktok_direct(work, title, privacy or "SELF_ONLY")
                elif name == "tiktok":
                    cfg = require_cfg(local, name, client)
                    results[name] = publish_tiktok(client, cfg, work, title)
                elif name == "linkedin":
                    results[name] = publish_linkedin(client, cfg, work, title, description)
                elif name == "instagram":
                    results[name] = publish_instagram(client, cfg, args.url, f"{title}\n\n{description}")
                elif name == "facebook":
                    results[name] = publish_facebook(client, cfg, args.url, title, description)
                elif name == "x":
                    results[name] = publish_x(client, cfg, args.url, title)
                elif name == "pinterest":
                    results[name] = publish_pinterest(client, cfg, args.url, title, description)
                elif name == "reddit":
                    cfg = require_cfg(local, name, client)
                    results[name] = publish_reddit(client, cfg, work, title)
                print(json.dumps({name: results[name]}, default=str, indent=2)[:2000])
            except Exception as exc:
                results[name] = {"error": str(exc)}
                print(f"  failed: {exc}")
    finally:
        if socialbee:
            socialbee_fanout(work, title, description, tags, False)
    log_dir = NANGO_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    out = log_dir / f"share-{video.stem}.json"
    out.write_text(json.dumps(results, default=str, indent=2), encoding="utf-8")
    print(f"wrote {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("platforms", help="List supported social APIs and aspect ratios")
    sub.add_parser("status", help="Show Nango integrations, connections, and local IDs")
    share = sub.add_parser("share", help="Publish a local short")
    share.add_argument("video", help="Path to an mp4 (usually under Shorts/)")
    share.add_argument("--to", default="youtube", help="Comma list, or 'all'")
    share.add_argument("--title")
    share.add_argument("--caption")
    share.add_argument("--description")
    share.add_argument("--tags", help="Comma-separated YouTube tags")
    share.add_argument("--privacy", default="public", choices=("public", "unlisted", "private"))
    share.add_argument("--url", help="Public HTTPS URL required by Instagram/Facebook/X/Pinterest")
    share.add_argument("--aspect", choices=("9:16", "16:9"), default="9:16")
    share.add_argument("--project", default="", help="Niche folder whose .env holds SOCIALBEE_WEBHOOK_URL")
    share.add_argument("--socialbee", action="store_true", help="Fan out through that niche's SocialBee webhook")
    share.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.cmd == "platforms":
        cmd_platforms(args)
    elif args.cmd == "status":
        cmd_status(args)
    else:
        cmd_share(args)


if __name__ == "__main__":
    main()
