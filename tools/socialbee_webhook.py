#!/usr/bin/env python3
"""Fan a short out to SocialBee through a Make.com custom webhook.

The webhook URL is SOCIALBEE_WEBHOOK_URL. This module never prints it.
The mp4 is uploaded to Litterbox for 72 hours with Content-Type video/mp4,
then the public URL is posted as media_url. SocialBee rejects hosts that
serve application/octet-stream.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore

LITTERBOX = "https://litterbox.catbox.moe/resources/internals/api.php"


def https_opener() -> urllib.request.OpenerDirector:
    context = ssl.create_default_context(cafile=certifi.where() if certifi else None)
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))


def use_project_url(path: Path) -> None:
    """Set SOCIALBEE_WEBHOOK_URL from one env file when that file has a value."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip() != "SOCIALBEE_WEBHOOK_URL":
            continue
        found = value.strip().strip("'").strip('"')
        if found:
            os.environ["SOCIALBEE_WEBHOOK_URL"] = found
        return


def upload(video: Path) -> str:
    """Host the mp4 on Litterbox for 72h and require Content-Type video/mp4."""
    boundary = "sb" + os.urandom(8).hex()
    filename = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in video.name)
    if not filename.lower().endswith(".mp4"):
        filename = "short.mp4"
    chunks = [
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="reqtype"\r\n\r\n'
            "fileupload\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="time"\r\n\r\n'
            "72h\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="fileToUpload"; filename="{filename}"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode(),
        video.read_bytes(),
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    req = urllib.request.Request(
        LITTERBOX,
        data=b"".join(chunks),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with https_opener().open(req, timeout=180) as resp:
            text = resp.read().decode("utf-8", "replace").strip()
            status = resp.getcode()
    except TimeoutError:
        raise RuntimeError("litterbox upload timed out") from None
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"litterbox HTTP {exc.code}: {exc.read(300).decode('utf-8', 'replace')[:300]}"
        ) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise RuntimeError("litterbox upload timed out") from None
        raise RuntimeError(f"litterbox upload failed: {exc.reason}") from None
    hosted = next((line.strip() for line in text.splitlines() if line.strip().startswith("https://")), "")
    if status < 200 or status >= 300 or not hosted:
        raise RuntimeError(f"litterbox upload failed: {text[:300]}")
    probe = urllib.request.Request(hosted, headers={"Range": "bytes=0-0"}, method="GET")
    try:
        with https_opener().open(probe, timeout=15) as resp:
            ctype = (resp.headers.get("Content-Type") or "").split(",")[0].split(";")[0].strip().lower()
            resp.read(1)
    except urllib.error.HTTPError as exc:
        if exc.code not in (200, 206):
            raise RuntimeError(f"hosted file probe HTTP {exc.code}") from None
        ctype = (exc.headers.get("Content-Type") or "").split(",")[0].split(";")[0].strip().lower()
    except urllib.error.URLError as exc:
        raise RuntimeError(f"hosted file probe failed: {exc.reason}") from None
    if ctype != "video/mp4":
        raise RuntimeError(f"hosted file Content-Type is {ctype or 'missing'}")
    print(f"socialbee media {hosted}", flush=True)
    return hosted


def post_webhook(body: dict[str, Any], *, dry_run: bool = False, timeout: int = 15) -> dict[str, Any]:
    """POST the SocialBee payload. dry_run prints it and does not call the network."""
    if dry_run:
        print(json.dumps(body))
        return body
    url = os.environ.get("SOCIALBEE_WEBHOOK_URL", "").strip()
    if not url:
        raise RuntimeError("SOCIALBEE_WEBHOOK_URL is not set")
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with https_opener().open(req, timeout=timeout) as resp:
            status = resp.getcode()
            raw = resp.read(400)
    except TimeoutError:
        raise RuntimeError("socialbee webhook timed out") from None
    except urllib.error.HTTPError as exc:
        detail = exc.read(400).decode("utf-8", "replace")
        if url in detail:
            detail = detail.replace(url, "[redacted]")
        raise RuntimeError(f"socialbee webhook HTTP {exc.code}: {detail[:300]}") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise RuntimeError("socialbee webhook timed out") from None
        reason = str(exc.reason)
        if url in reason:
            reason = reason.replace(url, "[redacted]")
        raise RuntimeError(f"socialbee webhook failed: {reason}") from None
    text = raw.decode("utf-8", "replace")
    if url in text:
        text = text.replace(url, "[redacted]")
    if status < 200 or status >= 300:
        raise RuntimeError(f"socialbee webhook HTTP {status}: {text[:300]}")
    print(f"socialbee webhook HTTP {status} {text[:80]}", flush=True)
    if text.strip() == "Accepted":
        print(
            "Make stored the webhook. SocialBee creates the post only when that scenario is on and runs.",
            flush=True,
        )
    return body


def deliver(
    video: Path,
    title: str,
    caption: str,
    tags: list[str],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    if not dry_run and not os.environ.get("SOCIALBEE_WEBHOOK_URL", "").strip():
        raise RuntimeError("SOCIALBEE_WEBHOOK_URL is not set")
    media = "" if dry_run else upload(video)
    body = {
        "title": title,
        "caption": caption,
        "text": caption,
        "media_url": media,
        "mediaUrl": media,
        "privacyStatus": 0,
        "tags": [str(tag) for tag in tags],
    }
    return post_webhook(body, dry_run=dry_run)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", help="Path to an mp4")
    parser.add_argument("--title", default="")
    parser.add_argument("--caption", default="")
    parser.add_argument("--tags", default="", help="Comma-separated tags")
    parser.add_argument("--project", default="Aquarius Academy", help="Niche folder whose .env holds the webhook URL")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    video = Path(args.video).expanduser()
    if not args.dry_run and not video.is_file():
        raise SystemExit(f"Video not found: {video}")
    root = Path(__file__).resolve().parents[1]
    use_project_url(root / args.project / ".env")
    deliver(
        video,
        args.title or video.stem,
        args.caption,
        [tag.strip() for tag in args.tags.split(",") if tag.strip()],
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
