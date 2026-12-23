"""Clip ranking. No network, no model, no sheet."""

from __future__ import annotations

import random
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import clip_pick  # noqa: E402
import hooks  # noqa: E402
import post_copy  # noqa: E402


class ClipPickTests(unittest.TestCase):
    def test_choose_skips_a_window_with_no_grip(self) -> None:
        rows = [
            {"start": 0, "end": 40, "score": 90, "course": "", "density": "", "status": "candidate"},
            {"start": 40, "end": 80, "score": 40, "course": "G210", "density": "2", "status": "candidate"},
        ]
        hit = clip_pick.choose(rows, [])
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit["course"], "G210")

    def test_choose_sheet_pick_beats_score_and_skip_blocks(self) -> None:
        rows = [
            {"start": 0, "end": 30, "score": 99, "course": "A101", "density": "3", "status": "skip"},
            {"start": 30, "end": 70, "score": 10, "course": "", "density": "", "status": "pick"},
            {"start": 70, "end": 110, "score": 80, "course": "G210", "density": "2", "status": "candidate"},
        ]
        hit = clip_pick.choose(rows, [])
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit["status"], "pick")

    def test_choose_skips_a_span_already_cut(self) -> None:
        rows = [
            {"start": 10, "end": 50, "score": 90, "course": "G210", "density": "2", "status": "candidate"},
            {"start": 80, "end": 120, "score": 70, "course": "A101", "density": "3", "status": "candidate"},
        ]
        hit = clip_pick.choose(rows, [(12, 48)])
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit["course"], "A101")

    def test_parse_rank_drops_a_window_with_neither_grip(self) -> None:
        text = '{"picks":[{"start":1,"end":20,"score":10,"course":"","density":"","why":"no"},{"start":20,"end":60,"score":88,"course":"intro G210","density":"Density 2","why":"Chi in the hands."}]}'
        rows = clip_pick.parse_rank(text)
        self.assertIsNotNone(rows)
        assert rows is not None
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["course"], "G210")
        self.assertEqual(rows[0]["density"], "2")

    def test_parse_rank_rejects_prose(self) -> None:
        self.assertIsNone(clip_pick.parse_rank("I would cut the middle."))

    def test_parse_rank_keeps_opening_lines(self) -> None:
        text = (
            '{"picks":[{"start":20,"end":60,"score":88,"course":"G210","density":"2",'
            '"why":"Chi in the hands.","lines":{"cloud":["One pump","in the hands"],'
            '"ask":["Where does chi live"]}}]}'
        )
        rows = clip_pick.parse_rank(text)
        self.assertIsNotNone(rows)
        assert rows is not None
        self.assertEqual(rows[0]["lines"]["cloud"], ["ONE", "PUMP", "HANDS"])
        self.assertEqual(rows[0]["lines"]["ask"][0], "WHERE")
        self.assertTrue(rows[0]["lines"]["ask"][-1].endswith("?"))

    def test_parse_rank_keeps_thumbnail_words(self) -> None:
        text = (
            '{"picks":[{"start":20,"end":60,"score":88,"course":"G210","density":"2",'
            '"why":"Chi in the hands.","lines":{"cloud":["ONE","PUMP"],'
            '"ask":["WHERE","CHI"],"thumb":["HANDS","HOLD","CHI"]}}]}'
        )
        rows = clip_pick.parse_rank(text)
        self.assertIsNotNone(rows)
        assert rows is not None
        self.assertEqual(rows[0]["lines"]["thumb"], ["HANDS", "HOLD", "CHI"])

    def test_written_lines_replace_the_word_cloud(self) -> None:
        words, spot = hooks.phrase(
            "chi chi chi chi energy body field hands",
            "cloud",
            random.Random(1),
            ["WHY", "BREATH", "WORKS"],
        )
        self.assertEqual(words, ["WHY", "BREATH", "WORKS"])
        self.assertEqual(spot, 1)

    def test_bumper_stays_out_of_the_prompt(self) -> None:
        self.assertFalse(clip_pick.worth_sending("Welcome to the Michael Singer podcast, presented by Sounds True."))
        long = "Welcome to the idea. " + " ".join(["breath"] * 90)
        self.assertTrue(clip_pick.worth_sending(long))

    def test_spread_samples_the_whole_film(self) -> None:
        windows = [(float(i), float(i + 20)) for i in range(0, 400, 20)]
        picked = clip_pick.spread(windows, 4)
        self.assertEqual(picked[0], windows[0])
        self.assertEqual(picked[-1], windows[-1])
        self.assertLess(len(picked), len(windows))

    def test_fit_span_stays_inside_the_window(self) -> None:
        words = [{"start": i, "end": i + 0.4, "text": "word"} for i in range(0, 80)]
        span = clip_pick.fit_span(words, 5, 25, [(0, 100)])
        self.assertIsNotNone(span)
        assert span is not None
        self.assertGreaterEqual(span[0], 0)
        self.assertLessEqual(span[1], 100)
        self.assertGreaterEqual(span[1] - span[0], 15)

    def test_site_from_about_keeps_the_website_and_drops_social(self) -> None:
        html = (
            'channelExternalLinkViewModel":{"title":{"content":"Unlimited Website"},'
            '"link":{"content":"drjoedispenza.com","x":1}'
            'channelExternalLinkViewModel":{"title":{"content":"Instagram"},'
            '"link":{"content":"instagram.com/drjoedispenza","x":1}'
        )
        self.assertEqual(clip_pick.site_from_about(html), "https://drjoedispenza.com")

    def test_site_from_about_empty_when_only_social(self) -> None:
        html = (
            'channelExternalLinkViewModel":{"title":{"content":"Instagram"},'
            '"link":{"content":"https://instagram.com/someone","x":1}'
        )
        self.assertEqual(clip_pick.site_from_about(html), "")

    def test_comment_is_course_then_one_person_link(self) -> None:
        text = clip_pick.comment_body("https://www.skool.com/aquarius-academy-activation-9690/classroom/4777c2bb", "https://drjoedispenza.com")
        lines = text.splitlines()
        self.assertTrue(lines[1].startswith("https://www.skool.com/"))
        self.assertEqual(lines[-1], "https://drjoedispenza.com")
        self.assertEqual(text.count("https://"), 2)

    def test_caption_keeps_the_source_url_and_adds_handle_and_site(self) -> None:
        text = post_copy.fit(
            "Gudasol",
            "youtube",
            "Title",
            "The breath moves.",
            "abc123def45",
            "Fair use.",
            "@MantakChiaOfficial",
            "https://www.universaltao.com",
        )
        self.assertIn("Source: https://www.youtube.com/watch?v=abc123def45", text)
        self.assertIn("@MantakChiaOfficial", text)
        self.assertIn("https://www.universaltao.com", text)
        self.assertIn("Fair use.", text)
        self.assertLess(text.index("@MantakChiaOfficial"), text.index("Source:"))

    def test_drop_weak_removes_only_the_ungripped_short(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE sources (id INTEGER PRIMARY KEY, niche TEXT, youtube_id TEXT, url TEXT, title TEXT, uploader TEXT, handle TEXT, site TEXT);
            CREATE TABLE shorts (id INTEGER PRIMARY KEY, source_id INTEGER, start_sec REAL, end_sec REAL, status TEXT);
            CREATE TABLE posts (id INTEGER PRIMARY KEY, short_id INTEGER);
            CREATE TABLE clip_picks (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL,
                start_sec REAL NOT NULL,
                end_sec REAL NOT NULL,
                score REAL NOT NULL,
                course TEXT,
                density TEXT,
                why TEXT,
                status TEXT NOT NULL,
                short_id INTEGER,
                UNIQUE(source_id, start_sec, end_sec)
            );
            """
        )
        conn.execute("INSERT INTO sources (id, niche, youtube_id) VALUES (1, 'Aquarius Academy', 'abc')")
        conn.execute("INSERT INTO shorts (id, source_id, start_sec, end_sec, status) VALUES (10, 1, 0, 20, 'rendered')")
        conn.execute("INSERT INTO shorts (id, source_id, start_sec, end_sec, status) VALUES (11, 1, 40, 80, 'rendered')")
        conn.execute(
            "INSERT INTO clip_picks (source_id, start_sec, end_sec, score, course, density, why, status) VALUES (1, 40, 80, 80, 'G210', '2', 'chi', 'candidate')"
        )
        conn.commit()
        gone = clip_pick.drop_weak(conn, 1)
        self.assertEqual(gone, [10])
        self.assertEqual(conn.execute("SELECT status FROM shorts WHERE id = 11").fetchone()["status"], "rendered")


if __name__ == "__main__":
    unittest.main()
