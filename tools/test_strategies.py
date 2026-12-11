"""Tests for the HyperFrames strategy arm. No network."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import strategies


def memory() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY,
            niche TEXT,
            youtube_id TEXT
        );
        CREATE TABLE shorts (
            id INTEGER PRIMARY KEY,
            source_id INTEGER,
            status TEXT,
            created_at TEXT
        );
        CREATE TABLE posts (
            id INTEGER PRIMARY KEY,
            short_id INTEGER,
            platform TEXT,
            posted_at TEXT,
            platform_id TEXT
        );
        CREATE TABLE reads (
            id INTEGER PRIMARY KEY,
            post_id INTEGER,
            read_at TEXT,
            views INTEGER,
            likes INTEGER,
            comments INTEGER,
            shares INTEGER,
            stuck INTEGER
        );
        CREATE TABLE decisions (
            id INTEGER PRIMARY KEY,
            decided_at TEXT,
            niche TEXT,
            reason TEXT
        );
        """
    )
    strategies.ensure(conn)
    return conn


def _old(hours: int = 72) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).replace(microsecond=0).isoformat()


def _video(vid: str, views: int, **extra: object) -> dict:
    row = {
        "id": vid,
        "title": extra.pop("title", vid),
        "views": views,
        "likes": extra.pop("likes", 10),
        "uploaded": extra.pop("uploaded", _old()),
        "duration": extra.pop("duration", 40),
        "url": extra.pop("url", f"https://www.youtube.com/shorts/{vid}"),
        "is_short": True,
    }
    row.update(extra)
    return row


class SlotTests(unittest.TestCase):
    def test_quota_is_two_testing_and_one_rotation(self) -> None:
        kinds = [strategies.slot(i, 20, 10) for i in range(10)]
        self.assertEqual(kinds, ["testing", "testing", "rotation", "", "", "", "", "", "", ""])

    def test_empty_percent_stays_on_the_current_render(self) -> None:
        self.assertEqual([strategies.slot(i, 0, 0) for i in range(10)], [""] * 10)

    def test_percents_shrink_rotation_when_they_would_pass_100(self) -> None:
        conn = memory()
        saved = strategies.set_percents(conn, "Gudasol", 80, 40)
        self.assertEqual(saved, {"test_percent": 80, "rotation_percent": 20})


class OutlierTests(unittest.TestCase):
    def test_leave_one_out_median_flags_only_the_hit(self) -> None:
        videos = [_video(f"abc1234567{i}", 10) for i in range(5)]
        videos.append(_video("abc12345679", 100, title="hit"))
        hits = strategies.score_outliers(videos)
        self.assertEqual([hit["id"] for hit in hits], ["abc12345679"])
        self.assertEqual(hits[0]["median_views"], 10)
        self.assertEqual(hits[0]["multiplier"], 10.0)

    def test_young_and_long_videos_are_ignored(self) -> None:
        videos = [_video(f"abc1234567{i}", 10) for i in range(5)]
        videos.append(_video("youngvideo1", 5000, uploaded=datetime.now(timezone.utc).isoformat()))
        videos.append(_video("longvideo01", 5000, duration=600, url="https://www.youtube.com/watch?v=longvideo01"))
        self.assertEqual(strategies.score_outliers(videos), [])

    def test_discover_writes_found_rows_and_a_second_pass_does_not_duplicate(self) -> None:
        conn = memory()
        own = [_video(f"own1234567{i}", 10) for i in range(5)]
        own.append(_video("ownhit12345", 80, title="ours"))

        def fetch(url: str, limit: int) -> list[dict]:
            if url.startswith("ytsearch"):
                return [{"id": "chvideo1234", "channel_id": "UC123", "channel": "Other", "title": "x"}]
            return [_video(f"oth1234567{i}", 20) for i in range(5)] + [
                _video("othhit12345", 200, title="theirs")
            ]

        note = strategies.discover(conn, "Gudasol", ["grids"], own, fetch, force=True)
        self.assertIn("study added 2", note)
        again = strategies.discover(conn, "Gudasol", ["grids"], own, fetch, force=True)
        self.assertIn("study added 0", again)
        rows = strategies._study_rows(conn, "Gudasol")
        self.assertEqual(sorted(row["youtube_id"] for row in rows), ["othhit12345", "ownhit12345"])
        self.assertIsNone(strategies.mark(conn, "Gudasol", rows[0]["id"], "learn"))
        self.assertEqual(
            conn.execute("SELECT status FROM study WHERE id = ?", (rows[0]["id"],)).fetchone()["status"],
            "learn",
        )
        empty = strategies.discover(conn, "Gudasol", [], own, fetch, force=True)
        self.assertIn("No search terms", empty)


class AssignTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._templates = strategies.TEMPLATES
        strategies.TEMPLATES = Path(self.tmp.name)

    def tearDown(self) -> None:
        strategies.TEMPLATES = self._templates
        self.tmp.cleanup()

    def test_empty_pool_keeps_the_current_render(self) -> None:
        conn = memory()
        strategies.set_percents(conn, "Gudasol", 20, 10)
        slug, reason = strategies.assign(conn, "Gudasol")
        self.assertEqual(slug, "")
        self.assertIn("pool empty", reason)

    def test_testing_slot_uses_the_least_posted_strategy(self) -> None:
        conn = memory()
        strategies.set_percents(conn, "Gudasol", 20, 0)
        strategies.write_template(conn, "Gudasol", "alpha", {"techniques": "a"})
        strategies.write_template(conn, "Gudasol", "beta", {"techniques": "b"})
        strategies.set_pool(conn, "Gudasol", "alpha", "testing")
        strategies.set_pool(conn, "Gudasol", "beta", "testing")
        conn.execute("INSERT INTO sources (niche, youtube_id) VALUES ('Gudasol', 'src')")
        slug, reason = strategies.assign(conn, "Gudasol")
        self.assertEqual(slug, "alpha")
        self.assertIn("rotates", reason)

    def test_after_four_reads_the_higher_ratio_wins(self) -> None:
        conn = memory()
        strategies.set_percents(conn, "Gudasol", 100, 0)
        strategies.write_template(conn, "Gudasol", "alpha", {"techniques": "a"})
        strategies.write_template(conn, "Gudasol", "beta", {"techniques": "b"})
        strategies.set_pool(conn, "Gudasol", "alpha", "testing")
        strategies.set_pool(conn, "Gudasol", "beta", "testing")
        conn.execute("INSERT INTO sources (id, niche, youtube_id) VALUES (1, 'Gudasol', 'src')")
        posted = _old(48)
        read = _old(1)
        for n, slug, views, likes in (
            (1, "alpha", 100, 1),
            (2, "alpha", 100, 1),
            (3, "alpha", 100, 1),
            (4, "alpha", 100, 1),
            (5, "beta", 100, 9),
            (6, "beta", 100, 9),
            (7, "beta", 100, 9),
            (8, "beta", 100, 9),
        ):
            conn.execute(
                "INSERT INTO shorts (id, source_id, status, strategy, created_at) VALUES (?, 1, 'rendered', ?, ?)",
                (n, slug, posted),
            )
            conn.execute(
                "INSERT INTO posts (id, short_id, platform, posted_at, platform_id) VALUES (?, ?, 'youtube', ?, ?)",
                (n, n, posted, f"vid{n:07d}aa"),
            )
            conn.execute(
                "INSERT INTO reads (post_id, read_at, views, likes, comments, shares, stuck) VALUES (?, ?, ?, ?, 0, NULL, 0)",
                (n, read, views, likes),
            )
        slug, reason = strategies.assign(conn, "Gudasol")
        self.assertEqual(slug, "beta")
        self.assertIn("likes/views", reason)

    def test_suggestion_asks_to_elevate_when_views_and_ratio_are_ahead(self) -> None:
        rows = [
            {"slug": "", "samples": 4, "median_views": 100, "likes_per_view": 0.02},
            {"slug": "beta", "samples": 4, "median_views": 250, "likes_per_view": 0.04},
            {"slug": "low", "samples": 4, "median_views": 50, "likes_per_view": 0.01},
        ]
        notes = strategies.suggestions(rows)
        self.assertEqual(len(notes), 1)
        self.assertIn("beta", notes[0])


class TemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._templates = strategies.TEMPLATES
        strategies.TEMPLATES = Path(self.tmp.name)

    def tearDown(self) -> None:
        strategies.TEMPLATES = self._templates
        self.tmp.cleanup()

    def test_draft_writes_html_pattern_and_skill(self) -> None:
        conn = memory()
        slug = strategies.write_template(
            conn, "Aquarius Academy", "Kinetic hold",
            {"cuts": 0, "duration": 12, "width": 1080, "height": 1920, "cuts_per_10s": 0},
            source_url="https://www.youtube.com/watch?v=abcdefghijk",
            source_kind="pasted",
        )
        folder = strategies.template_dir("Aquarius Academy", slug)
        self.assertTrue((folder / "index.html").is_file())
        self.assertTrue((folder / "pattern.json").is_file())
        self.assertTrue((folder / "SKILL.md").is_file())
        self.assertIn("data-duration=\"2.4\"", (folder / "index.html").read_text(encoding="utf-8"))

    def test_sheet_grids_and_pool_pull(self) -> None:
        conn = memory()
        strategies.write_template(conn, "Gudasol", "alpha", {"techniques": "hold"})
        strategies_grid, study_grid = strategies.grids(conn, "Gudasol")
        self.assertEqual(strategies_grid[0][0], "slug")
        self.assertEqual(strategies_grid[0], list(strategies.STRATEGY_HEADERS))
        self.assertNotIn("techniques", strategies_grid[0])
        self.assertNotIn("moviepy_hint", strategies_grid[0])
        self.assertIn("timeline_blueprint_json", strategies_grid[0])
        self.assertEqual(strategies_grid[1][0], "alpha")
        self.assertEqual(strategies_grid[1][2], "draft")
        self.assertEqual(study_grid[0][0], "status")
        changed = strategies.apply_sheet_pools(conn, "Gudasol", [
            ["slug", "pool"],
            ["alpha", "rotation"],
            ["missing", "testing"],
        ])
        self.assertEqual(changed, 1)
        self.assertEqual(
            conn.execute("SELECT pool FROM strategies WHERE slug = 'alpha'").fetchone()["pool"],
            "rotation",
        )
        strategies.write_template(conn, "Aquarius Academy", "alpha", {"techniques": "hold"})
        changed = strategies.apply_sheet_pools(conn, "Gudasol", [
            ["slug", "pool", "niche"],
            ["alpha", "retired", "Aquarius Academy"],
            ["alpha", "testing", "Gudasol"],
        ])
        self.assertEqual(changed, 2)
        self.assertEqual(
            conn.execute("SELECT pool FROM strategies WHERE niche = 'Aquarius Academy'").fetchone()["pool"],
            "retired",
        )
        self.assertEqual(
            conn.execute("SELECT pool FROM strategies WHERE niche = 'Gudasol'").fetchone()["pool"],
            "testing",
        )
        changed = strategies.apply_sheet_pools(conn, "Gudasol", [
            ["slug", "pool"],
            ["alpha", "draft"],
        ])
        self.assertEqual(changed, 2)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM strategies WHERE slug = 'alpha' AND pool = 'draft'").fetchone()[0],
            2,
        )

    def test_sheet_sync_without_credentials_is_a_note(self) -> None:
        conn = memory()
        note = strategies.sync_sheet(conn, "Gudasol")
        self.assertFalse(note["ok"])
        self.assertIn("STRATEGY_SHEET_GUDASOL_ID", note["note"])

    def test_watch_pair_reads_analytics_rows(self) -> None:
        sec, pct = strategies.watch_pair({"rows": [[12.5, 40]]})
        self.assertEqual((sec, pct), (12.5, 40.0))
        self.assertEqual(strategies.watch_pair({}), (None, None))


class MediaTests(unittest.TestCase):
    def setUp(self) -> None:
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg is not installed")

    def _clip(self, folder: Path, name: str, color: str, seconds: int, size: str) -> Path:
        path = folder / name
        subprocess.run(
            [
                "ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={color}:s={size}:d={seconds}",
                "-f", "lavfi", "-i", f"sine=f=440:d={seconds}",
                "-shortest", "-c:a", "aac", "-pix_fmt", "yuv420p", str(path),
            ],
            check=True,
            capture_output=True,
        )
        return path

    def test_learn_url_deletes_the_download(self) -> None:
        conn = memory()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = self._clip(folder, "in.mp4", "black", 2, "320x180")
            inbox = folder / "inbox"
            previous = strategies.INBOX
            previous_templates = strategies.TEMPLATES
            strategies.INBOX = inbox
            strategies.TEMPLATES = folder / "templates"

            def download(url: str, dest: Path) -> bool:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())
                return True

            try:
                result = strategies.learn_url(
                    conn, "Gudasol", "https://youtu.be/abcdefghijk", download, name="Hold card",
                )
                self.assertTrue(result["ok"], result)
                self.assertFalse((inbox / "abcdefghijk.mp4").exists())
                self.assertTrue((strategies.template_dir("Gudasol", result["slug"]) / "pattern.json").is_file())
            finally:
                strategies.INBOX = previous
                strategies.TEMPLATES = previous_templates
        with tempfile.TemporaryDirectory() as tmp:
            path = self._clip(Path(tmp), "in.mp4", "black", 2, "320x180")
            pattern = strategies.measure(path)
        self.assertTrue(pattern["ok"])
        self.assertGreater(pattern["duration"], 1.5)
        self.assertEqual(pattern["width"], 320)
        self.assertIn("moviepy_hint", pattern)

    def test_failed_burn_leaves_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dest = self._clip(folder, "short.mp4", "blue", 2, "320x180")
            before = dest.read_bytes()
            (folder / "index.html").write_text("<html></html>", encoding="utf-8")
            ok, note = strategies.burn(dest, folder, runner=lambda index, overlay: (False, "no renderer"))
            self.assertFalse(ok)
            self.assertEqual(note, "no renderer")
            self.assertEqual(dest.read_bytes(), before)

    def test_burn_keeps_the_short_longer_than_the_card(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dest = self._clip(folder, "short.mp4", "blue", 2, "1080x1920")
            (folder / "index.html").write_text("<html></html>", encoding="utf-8")

            def runner(index: Path, overlay: Path) -> tuple[bool, str]:
                self._clip(folder, overlay.name, "green", 1, "1080x150")
                overlay_path = folder / overlay.name
                if overlay_path != overlay:
                    overlay_path.replace(overlay)
                return True, "ok"

            ok, note = strategies.burn(dest, folder, runner=runner)
            self.assertTrue(ok, note)
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(dest)],
                check=True,
                capture_output=True,
                text=True,
            )
            duration = float(json.loads(probe.stdout)["format"]["duration"])
            self.assertGreater(duration, 1.8)


if __name__ == "__main__":
    unittest.main()
