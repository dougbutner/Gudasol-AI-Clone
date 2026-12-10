#!/usr/bin/env python3
"""Unit tests for the SocialBee webhook adapter. No live HTTP."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import socialbee_webhook as sb  # noqa: E402


class Response:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.headers = headers or {}
        self._body = body

    def getcode(self) -> int:
        return self.status

    def read(self, _n: int = -1) -> bytes:
        return self._body

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


class Opener:
    def __init__(self, result: Response | Exception) -> None:
        self.result = result
        self.calls: list[tuple[object, object]] = []

    def open(self, req: object, timeout: object = None) -> Response:
        self.calls.append((req, timeout))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class WebhookTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = os.environ.get("SOCIALBEE_WEBHOOK_URL")
        os.environ["SOCIALBEE_WEBHOOK_URL"] = "https://example.test/hook"

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop("SOCIALBEE_WEBHOOK_URL", None)
        else:
            os.environ["SOCIALBEE_WEBHOOK_URL"] = self._saved

    def test_dry_run_prints_payload_without_http(self) -> None:
        opener = Opener(Response(200, b"ok"))
        with patch.object(sb, "https_opener", return_value=opener):
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                sent = sb.deliver(Path("clip.mp4"), "Title", "Caption", ["a", "b"], dry_run=True)
        self.assertEqual(opener.calls, [])
        self.assertEqual(sent["media_url"], "")
        self.assertEqual(json.loads(out.getvalue()), sent)

    def test_success_200(self) -> None:
        opener = Opener(Response(200, b"Accepted"))
        body = {"title": "Title", "caption": "Caption", "media_url": "https://litterbox.catbox.moe/x.mp4", "tags": ["a"]}
        with patch.object(sb, "https_opener", return_value=opener):
            sent = sb.post_webhook(body)
        self.assertEqual(sent, body)
        req, timeout = opener.calls[0]
        self.assertEqual(timeout, 15)
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.full_url, "https://example.test/hook")
        self.assertEqual(json.loads(req.data.decode()), body)

    def test_non_2xx(self) -> None:
        err = urllib.error.HTTPError(
            "https://example.test/hook",
            412,
            "Precondition Failed",
            hdrs={},
            fp=io.BytesIO(b'Could not identify media type application/octet-stream'),
        )
        opener = Opener(err)
        with patch.object(sb, "https_opener", return_value=opener):
            with self.assertRaises(RuntimeError) as caught:
                sb.post_webhook({"title": "T", "caption": "C", "media_url": "https://example.test/v.mp4", "tags": []})
        self.assertIn("HTTP 412", str(caught.exception))
        self.assertNotIn("example.test/hook", str(caught.exception))

    def test_timeout(self) -> None:
        opener = Opener(urllib.error.URLError(TimeoutError("timed out")))
        with patch.object(sb, "https_opener", return_value=opener):
            with self.assertRaises(RuntimeError) as caught:
                sb.post_webhook({"title": "T", "caption": "", "media_url": "", "tags": []})
        self.assertEqual(str(caught.exception), "socialbee webhook timed out")

    def test_missing_url(self) -> None:
        os.environ.pop("SOCIALBEE_WEBHOOK_URL", None)
        with self.assertRaises(RuntimeError) as caught:
            sb.post_webhook({"title": "T", "caption": "", "media_url": "", "tags": []})
        self.assertIn("SOCIALBEE_WEBHOOK_URL is not set", str(caught.exception))

    def test_upload_requires_video_mp4(self) -> None:
        hosted = Response(200, b"https://litterbox.catbox.moe/abc.mp4\n")
        probe = Response(206, b"", {"Content-Type": "application/octet-stream"})
        opener = Opener(hosted)
        opener.open = lambda req, timeout=None: probe if req.get_method() == "GET" else hosted  # type: ignore[method-assign]
        with tempfile.NamedTemporaryFile(suffix=".mp4") as handle:
            handle.write(b"fake")
            handle.flush()
            with patch.object(sb, "https_opener", return_value=opener):
                with self.assertRaises(RuntimeError) as caught:
                    sb.upload(Path(handle.name))
        self.assertIn("application/octet-stream", str(caught.exception))


class FanoutTests(unittest.TestCase):
    def test_root_env_cannot_install_webhook(self) -> None:
        import share_shorts

        saved_hook = os.environ.pop("SOCIALBEE_WEBHOOK_URL", None)
        saved_host = os.environ.pop("NANGO_HOST", None)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / ".env"
                path.write_text(
                    "SOCIALBEE_WEBHOOK_URL=https://root.example/hook\nNANGO_HOST=https://api.nango.dev\n",
                    encoding="utf-8",
                )
                share_shorts.load_env(path)
                self.assertFalse(os.environ.get("SOCIALBEE_WEBHOOK_URL", "").strip())
                self.assertEqual(os.environ.get("NANGO_HOST"), "https://api.nango.dev")
        finally:
            if saved_hook is None:
                os.environ.pop("SOCIALBEE_WEBHOOK_URL", None)
            else:
                os.environ["SOCIALBEE_WEBHOOK_URL"] = saved_hook
            if saved_host is None:
                os.environ.pop("NANGO_HOST", None)
            else:
                os.environ["NANGO_HOST"] = saved_host

    def test_share_fanout_swallows_webhook_errors(self) -> None:
        import share_shorts

        with patch.object(share_shorts, "smaller_mp4", side_effect=lambda video: video):
            with patch.object(sb, "deliver", side_effect=RuntimeError("HTTP 500")):
                with patch("sys.stderr", new_callable=io.StringIO) as err:
                    share_shorts.socialbee_fanout(Path("clip.mp4"), "Title", "Caption", ["a"], False)
        self.assertIn("socialbee warning: HTTP 500", err.getvalue())

    def test_niche_webhook_does_not_leak(self) -> None:
        import types

        for name in ("effects", "hooks", "make_shorts", "post_copy", "promo", "skool_promo"):
            sys.modules.setdefault(name, types.ModuleType(name))
        import ceo

        saved = os.environ.get("SOCIALBEE_WEBHOOK_URL")
        os.environ.pop("SOCIALBEE_WEBHOOK_URL", None)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("SOCIALBEE_WEBHOOK_URL=https://root.example/hook\n", encoding="utf-8")
            aqua = root / "Aquarius Academy"
            aqua.mkdir()
            (aqua / ".env").write_text("SOCIALBEE_WEBHOOK_URL=https://aqua.example/hook\n", encoding="utf-8")
            other = root / "Gudasol"
            other.mkdir()
            (other / ".env").write_text("NANGO_HOST=https://api.nango.dev\n", encoding="utf-8")
            with patch.object(ceo, "ROOT", root):
                ceo.load_project_env(aqua)
                self.assertEqual(os.environ.get("SOCIALBEE_WEBHOOK_URL"), "https://aqua.example/hook")
                ceo.load_project_env(other)
                self.assertFalse(os.environ.get("SOCIALBEE_WEBHOOK_URL", "").strip())
        if saved is None:
            os.environ.pop("SOCIALBEE_WEBHOOK_URL", None)
        else:
            os.environ["SOCIALBEE_WEBHOOK_URL"] = saved


if __name__ == "__main__":
    unittest.main()
