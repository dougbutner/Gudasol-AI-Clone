"""Blueprint contract. No network, no model, no sheet."""

from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import strategies  # noqa: E402
from handlers import HANDLER_REGISTRY  # noqa: E402
from scripts.seed_strategies import STRATEGIES, doc_body, seed  # noqa: E402

REQUIRED = {
    "face_center_lock",
    "dual_speaker_crop",
    "object_focus_crop",
    "pip_circle_cam",
    "render_persisted_header",
    "render_speaker_tag",
    "render_word_karaoke",
    "render_list_counter_badge",
    "render_redacted_reveal",
    "apply_zoom_punch",
    "beat_cut_sync",
    "dialogue_turn_stitch",
    "auto_duck_bgm",
}


class BlueprintTests(unittest.TestCase):
    def test_registry_covers_every_blueprint_handler(self) -> None:
        self.assertTrue(REQUIRED <= set(HANDLER_REGISTRY))
        slugs = [row["slug"] for row in STRATEGIES]
        self.assertEqual(len(slugs), 40)
        self.assertEqual(len(slugs), len(set(slugs)))
        for row in STRATEGIES:
            self.assertTrue(row["timeline"])
            for beat in row["timeline"]:
                self.assertGreater(beat["dur"], 0)
                names = [beat["handler"], *((beat.get("params") or {}).get("also") or [])]
                for name in names:
                    self.assertIn(name, HANDLER_REGISTRY)
            json.loads(json.dumps(row["timeline"]))
            body = doc_body(row)
            self.assertIn("Canvas & Safe-Zone Spec (1080x1920)", body)
            self.assertIn("Timing, Pacing & Audio Rules", body)
            self.assertIn("One-Shot Idea Decomposer Prompt", body)
            self.assertIn("{topic_or_transcript}", body)

    def test_worker_source_has_no_gemini(self) -> None:
        text = (ROOT / "scripts" / "render_queue_worker.py").read_text(encoding="utf-8").lower()
        self.assertNotIn("generativelanguage", text)
        self.assertNotIn("google.generativeai", text)
        self.assertNotIn("import agy", text)

    def test_seed_writes_machine_columns(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE shorts (id INTEGER PRIMARY KEY);
            CREATE TABLE decisions (id INTEGER PRIMARY KEY);
            CREATE TABLE reads (id INTEGER PRIMARY KEY);
            """
        )
        count = seed(conn)
        self.assertEqual(count, 40)
        grid, study = strategies.grids(conn, "Gudasol")
        self.assertEqual(grid[0], list(strategies.STRATEGY_HEADERS))
        self.assertEqual(study[0][0], "status")
        slugs = {row[0] for row in grid[1:]}
        self.assertEqual(len(slugs), 40)
        encoded = grid[1][grid[0].index("timeline_blueprint_json")]
        parsed = json.loads(encoded)
        self.assertIsInstance(parsed, list)
        self.assertIn("handler", parsed[0])


if __name__ == "__main__":
    unittest.main()
