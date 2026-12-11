#!/usr/bin/env python3
"""Upsert the 40 beat blueprints into SQLite and the Gudasol Shorts Strategies sheet.

Gemini is not called. One Google Doc per strategy is created when the service
account can use the Docs API. The doc holds the canvas spec, the timing rules,
and the one-shot decomposer prompt.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import strategies  # noqa: E402
from handlers import HANDLER_REGISTRY  # noqa: E402

NICHE = "Gudasol"


def b(dur: float, handler: str, **params: Any) -> dict[str, Any]:
    return {"dur": dur, "handler": handler, "params": params}


def numbered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"beat": i, **row} for i, row in enumerate(rows, start=1)]


def S(
    slug: str,
    name: str,
    layout: str,
    face: str,
    caption: str,
    pacing: str,
    assets: str,
    timeline: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "slug": slug,
        "name": name,
        "pool": "draft",
        "source_kind": "blueprint",
        "layout_mode": layout,
        "face_track_rule": face,
        "caption_style_id": caption,
        "pacing_profile": pacing,
        "required_assets": assets,
        "timeline": numbered(timeline),
    }


def _ranks(handler: str, dur: float, n: int = 5, start: int = 5, step: int = -1, **extra: Any) -> list[dict[str, Any]]:
    rows = []
    index = start
    cap = extra.pop("max_words", 6)
    y = extra.pop("y", 420)
    for i in range(n):
        rows.append(b(
            dur, handler,
            slot=f"beat_{i + 1}_text", index=index, total=n, max_words=cap, y=y, **extra,
        ))
        index += step
    return rows


_HEADER = dict(slot="hook_text", y=230, bg="#FFCC00", text_color="#000000", max_words=8)
_ZOOM = ["apply_zoom_punch"]

STRATEGIES: list[dict[str, Any]] = [
    S("top5-countdown-header-broll", "Classic #5 to #1 Countdown", "full_bleed_broll", "no_face_broll", "pop_yellow_stroke", "countdown_5x3.5s", "5_broll_clips,whoosh_sfx,pop_sfx", [
        b(2.0, "render_persisted_header", also=_ZOOM, **_HEADER),
        *_ranks("render_list_counter_badge", 3.5, also=_ZOOM, sfx="whoosh"),
    ]),
    S("top5-split-face-top-visual-bottom", "50/50 Face Top + Proof Bottom", "split_50_50_h", "mediapipe_center_lock", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "talking_head,5_broll_clips", [
        b(2.0, "render_word_karaoke", slot="hook_text", max_words=8, also=["face_center_lock", "apply_zoom_punch"]),
        *_ranks("render_word_karaoke", 4.0, also=["dual_speaker_crop", "face_center_lock"], active="both", layout="split_50_50_h"),
    ]),
    S("top5-reverse-1-to-5-hook", "#1 First Shock Hook", "full_bleed_broll", "no_face_broll", "pop_yellow_stroke", "countdown_5x3.5s", "5_broll_clips,rewind_sfx,whoosh_sfx", [
        b(2.0, "render_redacted_reveal", slot="hook_text", reveal_t=2.0, max_words=8, sfx="rewind"),
        *_ranks("render_list_counter_badge", 3.75, n=4, start=5, also=["beat_cut_sync"], sfx="whoosh"),
        b(4.0, "render_redacted_reveal", slot="beat_5_text", reveal_t=0.15, index=1, total=5, max_words=6),
    ]),
    S("top5-rapid-fire-12sec", "Ultra-Fast 12-Second Micro-List", "full_bleed_broll", "no_face_broll", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "5_broll_clips", [
        b(1.5, "render_word_karaoke", slot="hook_text", max_words=3, also=_ZOOM),
        *_ranks("render_word_karaoke", 2.0, max_words=3, also=["apply_zoom_punch", "beat_cut_sync"]),
    ]),
    S("top5-pip-react-tierlist", "Tier-List / Checklist Overlay", "pip_bottom_right", "mediapipe_center_lock", "pop_yellow_stroke", "countdown_5x3.5s", "talking_head,5_broll_clips,pop_sfx", [
        b(3.5, "render_list_counter_badge", slot=f"beat_{i}_text", index=i, total=5, max_words=6, y=420, sfx="pop", also=["pip_circle_cam", "object_focus_crop"] + (["render_persisted_header"] if i == 1 else []), bg="#FFCC00", text_color="#000000")
        for i in range(1, 6)
    ]),
    S("top5-object-macro-zoom", "Physical Object / Artifact Showcase", "full_bleed_broll", "static_crop", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "5_broll_clips,whoosh_sfx",
      _ranks("object_focus_crop", 4.2, also=["apply_zoom_punch", "render_list_counter_badge"], curve="whip", scale_end=1.35, bbox_norm=[0.2, 0.2, 0.8, 0.8])),
    S("top5-myth-vs-reality-5x", "5 Myths vs. 5 Truths", "full_bleed_broll", "no_face_broll", "box_highlight_red", "countdown_5x3.5s", "5_broll_clips,whoosh_sfx", [
        item
        for i in range(5)
        for item in (
            b(1.5, "render_persisted_header", slot=f"beat_{i + 1}_text", part="myth", y=230, bg="#E10600", text_color="#FFFFFF", max_words=8, also=["render_word_karaoke", "auto_duck_bgm"], sfx="whoosh"),
            b(2.5, "render_persisted_header", slot=f"beat_{i + 1}_text", part="truth", y=230, bg="#22C55E", text_color="#04120A", max_words=8, also=["render_word_karaoke", "auto_duck_bgm"]),
        )
    ]),
    S("top5-progressive-blur-reveal", "Blurred Ranked List Reveal", "pip_bottom_right", "mediapipe_center_lock", "pop_yellow_stroke", "countdown_5x3.5s", "talking_head",
      _ranks("render_redacted_reveal", 3.0, reveal_t=0.2, also=["face_center_lock", "pip_circle_cam"])),
    S("top5-green-screen-article-highlight", "Receipt / Text Highlight Breakdown", "pip_bottom_left", "mediapipe_center_lock", "pop_yellow_stroke", "countdown_5x3.5s", "talking_head,5_broll_clips",
      _ranks("render_persisted_header", 4.4, y=230, bg="#FFCC00", text_color="#000000", also=["pip_circle_cam", "object_focus_crop"], bbox_norm=[0.25, 0.1, 0.75, 0.9])),
    S("top5-stat-counter-escalation", "Escalating Metric / Level List", "full_bleed_broll", "no_face_broll", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "5_broll_clips",
      _ranks("render_list_counter_badge", 3.8, start=1, step=1, also=["apply_zoom_punch", "auto_duck_bgm"], sfx="tick")),
    S("top5-silent-visual-asmr-text", "No-Voiceover Text + Ambient Loop", "full_bleed_broll", "no_face_broll", "typewriter_mono", "countdown_5x3.5s", "5_broll_clips",
      _ranks("render_persisted_header", 3.2, y=780, bg="#050705", text_color="#F4F7F4", also=["render_word_karaoke", "beat_cut_sync"])),
    S("top5-before-after-5-shifts", "5 Shifts: Old Way vs. New Way", "split_50_50_h", "dual_speaker_auto_crop", "pop_yellow_stroke", "countdown_5x3.5s", "speaker_a_clip,speaker_b_clip",
      _ranks("dual_speaker_crop", 4.0, layout="split_50_50_h", active=[{"speaker": "a", "dur": 1.5}, {"speaker": "b", "dur": 2.5}], also=["render_persisted_header", "beat_cut_sync"], y=860, bg="#FFCC00", text_color="#000000")),
    S("top5-question-answer-pingpong", "5 Rapid Questions Answered", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "talking_head", [
        item
        for i in range(5)
        for item in (
            b(1.5, "render_persisted_header", slot=f"beat_{i + 1}_text", part="myth", y=230, bg="#00E5FF", text_color="#04120A", max_words=8, also=["face_center_lock", "apply_zoom_punch"], scale_end=1.2),
            b(3.0, "render_word_karaoke", slot=f"beat_{i + 1}_text", part="truth", max_words=12, also=["face_center_lock", "apply_zoom_punch"], scale_end=1.0),
        )
    ]),
    S("top5-diagram-node-lighting", "5 Nodes on One Master Diagram", "pip_bottom_right", "static_crop", "pop_yellow_stroke", "countdown_5x3.5s", "talking_head,5_broll_clips",
      _ranks("object_focus_crop", 4.0, also=["pip_circle_cam", "render_list_counter_badge"], bbox_norm=[0.3, 0.3, 0.7, 0.7], pad=0.15)),
    S("top5-back-and-forth-debate-5", "5-Round Rapid Back-and-Forth", "dual_speaker_pingpong", "dual_speaker_auto_crop", "speaker_color_coded", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip,pop_sfx", [
        b(20.0, "dialogue_turn_stitch", order=["a", "b"] * 5, turn_dur=2.0, max_words=12, also=["face_center_lock", "render_speaker_tag"], sfx="pop"),
    ]),
    S("top5-micro-story-5-chapters", "5-Step Chronological Arc", "full_bleed_broll", "no_face_broll", "pop_yellow_stroke", "countdown_5x3.5s", "5_broll_clips", [
        b(4.0, "render_list_counter_badge", slot="beat_1_text", index=1, total=5, label="DAY 1", max_words=6, also=_ZOOM + ["auto_duck_bgm"]),
        b(4.0, "render_list_counter_badge", slot="beat_2_text", index=2, total=5, label="DAY 7", max_words=6, also=_ZOOM),
        b(4.0, "render_list_counter_badge", slot="beat_3_text", index=3, total=5, label="DAY 30", max_words=6, also=_ZOOM),
        b(4.0, "render_list_counter_badge", slot="beat_4_text", index=4, total=5, label="DAY 90", max_words=6, also=_ZOOM),
        b(4.0, "render_list_counter_badge", slot="beat_5_text", index=5, total=5, label="YEAR 1", max_words=6, also=_ZOOM),
    ]),
    S("top5-quote-author-stack", "5 Primary-Source Truths", "full_bleed_broll", "static_crop", "typewriter_mono", "countdown_5x3.5s", "5_broll_clips,talking_head",
      _ranks("render_persisted_header", 4.2, y=980, bg="#111411", text_color="#F4F7F4", also=["object_focus_crop", "render_word_karaoke"], bbox_norm=[0.05, 0.2, 0.55, 0.8])),
    S("top5-tool-stack-workflow", "5-Step Actionable Stack", "split_50_50_h", "mediapipe_center_lock", "pop_yellow_stroke", "countdown_5x3.5s", "talking_head,5_broll_clips", [
        b(3.5, "render_list_counter_badge", slot=f"beat_{i}_text", index=i, total=5, label=f"STEP {i}/5", max_words=6, also=["dual_speaker_crop", "face_center_lock", "object_focus_crop"], active="both", layout="split_50_50_h")
        for i in range(1, 6)
    ]),
    S("top5-unpopular-opinion-ladder", "5 Takes: Mild to Spicy", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "countdown_5x3.5s", "talking_head",
      _ranks("render_list_counter_badge", 3.5, start=1, step=1, also=["face_center_lock", "auto_duck_bgm"], sfx="whoosh")),
    S("top5-looping-cliffhanger-5", "Seamless Loop 5-Point Synthesis", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "loop_cliffhanger_18s", "talking_head", [
        b(3.6, "render_persisted_header", slot="hook_text", y=230, bg="#FFCC00", text_color="#000000", max_words=8, also=["face_center_lock", "beat_cut_sync"]),
        *_ranks("render_word_karaoke", 3.6, n=4, also=["face_center_lock", "beat_cut_sync"]),
    ]),
    S("duo-split-agree-then-twist", "Split-Screen: Common Ground -> Divergence", "split_50_50_h", "dual_speaker_auto_crop", "speaker_color_coded", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip", [
        b(18.0, "dialogue_turn_stitch", order=["a", "b", "a", "b", "a", "b"], turn_dur=3.0, layout="split_50_50_h", max_words=12, also=["dual_speaker_crop", "render_speaker_tag", "render_persisted_header"], y=230, bg="#FFCC00", text_color="#000000", slot="hook_text"),
    ]),
    S("duo-pingpong-thesis-antithesis", "Full-Screen Thesis / Antithesis Ping-Pong", "dual_speaker_pingpong", "mediapipe_center_lock", "speaker_color_coded", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip,whoosh_sfx", [
        b(18.0, "dialogue_turn_stitch", order=["a", "b"] * 3, turn_dur=3.0, max_words=12, also=["face_center_lock", "render_speaker_tag"], sfx="whoosh"),
    ]),
    S("duo-sentence-finisher-mashup", "Cross-Video Sentence Finisher", "dual_speaker_pingpong", "mediapipe_center_lock", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "speaker_a_clip,speaker_b_clip", [
        b(14.0, "dialogue_turn_stitch", order=["a", "b"] * 4, turn_dur=1.75, max_words=8, also=["render_word_karaoke", "beat_cut_sync", "apply_zoom_punch"]),
    ]),
    S("duo-side-by-side-reaction-nod", "Simultaneous Split-Screen Reaction", "split_50_50_v", "dual_speaker_auto_crop", "pop_yellow_stroke", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip", [
        b(18.0, "dual_speaker_crop", layout="split_50_50_v", active=[{"speaker": "a", "dur": 9.0}, {"speaker": "b", "dur": 9.0}], max_words=12, also=["face_center_lock", "render_persisted_header"], slot="hook_text", y=230, bg="#FFCC00", text_color="#000000"),
    ]),
    S("duo-steelman-vs-critique", "Steelman Claim vs. Direct Rebuttal", "split_50_50_h", "dual_speaker_auto_crop", "speaker_color_coded", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip", [
        b(18.0, "dialogue_turn_stitch", order=["a", "b"], turn_durs=[7.0, 11.0], layout="split_50_50_h", max_words=16, also=["dual_speaker_crop", "render_speaker_tag"], active=[{"speaker": "a", "dur": 7.0}, {"speaker": "b", "dur": 11.0}]),
    ]),
    S("duo-century-gap-dialogue", "Archival Voice vs. Modern Commentary", "split_50_50_h", "dual_speaker_auto_crop", "pop_yellow_stroke", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip", [
        b(18.0, "dialogue_turn_stitch", order=["a", "b", "a", "b"], turn_durs=[4.0, 5.0, 4.0, 5.0], layout="split_50_50_h", max_words=14, also=["dual_speaker_crop", "render_persisted_header"], slot="hook_text", y=230, bg="#FFCC00", text_color="#000000"),
    ]),
    S("duo-fact-check-interrupt", "Mid-Sentence Pause & Counter-Clip", "dual_speaker_pingpong", "mediapipe_center_lock", "pop_yellow_stroke", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip,rewind_sfx", [
        b(18.0, "dialogue_turn_stitch", order=["a", "freeze", "b", "a"], turn_durs=[5.0, 0.4, 10.6, 2.0], max_words=14, also=["face_center_lock", "render_word_karaoke"], sfx="scratch"),
    ]),
    S("duo-3-round-micro-debate", "3-Round Structured Debate", "split_50_50_h", "dual_speaker_auto_crop", "pop_yellow_stroke", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip", [
        b(6.0, "dialogue_turn_stitch", order=["a", "b"], turn_dur=3.0, layout="split_50_50_h", label="ROUND 1: DEFINITION", index=1, total=3, slot="beat_1_text", max_words=12, also=["dual_speaker_crop", "render_list_counter_badge"]),
        b(6.0, "dialogue_turn_stitch", order=["a", "b"], turn_dur=3.0, layout="split_50_50_h", label="ROUND 2: EVIDENCE", index=2, total=3, slot="beat_2_text", max_words=12, also=["dual_speaker_crop", "render_list_counter_badge"]),
        b(6.0, "dialogue_turn_stitch", order=["a", "b"], turn_dur=3.0, layout="split_50_50_h", label="ROUND 3: VERDICT", index=3, total=3, slot="beat_3_text", max_words=12, also=["dual_speaker_crop", "render_list_counter_badge"]),
    ]),
    S("duo-blind-quote-reveal", "Blind Quote Attribution Test", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "loop_cliffhanger_18s", "speaker_a_clip,speaker_b_clip", [
        b(5.0, "render_redacted_reveal", slot="hook_text", reveal_t=5.0, max_words=12, also=["render_word_karaoke"]),
        b(3.0, "render_redacted_reveal", slot="beat_1_text", reveal_t=0.05, max_words=8, also=["render_speaker_tag"]),
        b(10.0, "dialogue_turn_stitch", order=["b"], turn_dur=10.0, slot="beat_2_text", max_words=24, also=["render_speaker_tag"]),
    ]),
    S("duo-synthesis-third-way", "Thesis + Antithesis = Synthesis", "split_50_50_h", "dual_speaker_auto_crop", "pop_yellow_stroke", "dialogue_turn_swap", "speaker_a_clip,speaker_b_clip", [
        b(6.5, "dual_speaker_crop", layout="split_50_50_h", active="a", slot="beat_1_text", max_words=14, also=["dialogue_turn_stitch", "render_speaker_tag"], order=["a"], turn_dur=6.5),
        b(6.5, "dual_speaker_crop", layout="split_50_50_h", active="b", slot="beat_2_text", max_words=14, also=["dialogue_turn_stitch", "render_speaker_tag"], order=["b"], turn_dur=6.5),
        b(6.0, "render_persisted_header", slot="cta_text", y=780, bg="#FFCC00", text_color="#000000", max_words=12),
    ]),
    S("outlier-first-frame-outcome", "Outcome-First Reverse Proof", "full_bleed_broll", "static_crop", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "5_broll_clips,talking_head", [
        b(1.8, "render_persisted_header", slot="hook_text", y=230, bg="#FFCC00", text_color="#000000", max_words=5, also=["object_focus_crop", "apply_zoom_punch"], bbox_norm=[0.1, 0.1, 0.9, 0.9]),
        b(4.733, "object_focus_crop", slot="beat_1_text", max_words=8, bbox_norm=[0.2, 0.2, 0.8, 0.8], also=["render_persisted_header"], y=230, bg="#FFCC00", text_color="#000000"),
        b(4.733, "object_focus_crop", slot="beat_2_text", max_words=8, bbox_norm=[0.25, 0.15, 0.75, 0.85], also=["apply_zoom_punch"]),
        b(4.734, "object_focus_crop", slot="beat_3_text", max_words=8, bbox_norm=[0.15, 0.25, 0.85, 0.75]),
        b(2.0, "render_persisted_header", slot="hook_text", y=230, bg="#FFCC00", text_color="#000000", max_words=5, also=["apply_zoom_punch"]),
    ]),
    S("outlier-background-detail-loop", '"90% Miss This" Inspection Loop', "full_bleed_broll", "static_crop", "pop_yellow_stroke", "loop_cliffhanger_18s", "5_broll_clips", [
        b(11.5, "render_word_karaoke", slot="hook_text", max_words=8, also=["object_focus_crop", "beat_cut_sync"], bbox_norm=[0.2, 0.2, 0.8, 0.8]),
        b(2.0, "object_focus_crop", slot="beat_1_text", max_words=6, bbox_norm=[0.35, 0.35, 0.65, 0.65], pad=0.05, also=["apply_zoom_punch"], curve="whip", scale_end=1.35),
    ]),
    S("outlier-wrong-vs-right-split", "Wrong Way (Red X) vs. Right Way (Green Check)", "split_50_50_h", "dual_speaker_auto_crop", "box_highlight_red", "fast_1.8s_zoom_punch", "speaker_a_clip,speaker_b_clip", [
        b(4.0, "dual_speaker_crop", layout="split_50_50_h", active="a", slot="hook_text", max_words=6, also=["render_persisted_header", "object_focus_crop"], y=860, bg="#E10600", text_color="#FFFFFF"),
        b(11.0, "dual_speaker_crop", layout="split_50_50_h", active="b", slot="beat_1_text", max_words=10, also=["render_persisted_header", "object_focus_crop"], y=860, bg="#22C55E", text_color="#04120A"),
    ]),
    S("outlier-14day-experiment-log", '"I Tested X So You Don\'t Have To"', "pip_bottom_right", "mediapipe_center_lock", "pop_yellow_stroke", "countdown_5x3.5s", "talking_head,5_broll_clips", [
        b(2.0, "render_persisted_header", slot="hook_text", y=230, bg="#FFCC00", text_color="#000000", max_words=8, also=["pip_circle_cam"]),
        b(3.5, "render_list_counter_badge", slot="beat_1_text", index=1, total=3, label="DAY 1", max_words=8, also=["pip_circle_cam", "object_focus_crop"]),
        b(3.5, "render_list_counter_badge", slot="beat_2_text", index=2, total=3, label="DAY 7", max_words=8, also=["object_focus_crop"]),
        b(5.0, "render_list_counter_badge", slot="beat_3_text", index=3, total=3, label="DAY 14", max_words=10, also=["pip_circle_cam"]),
    ]),
    S("outlier-pattern-reset-every-4s", "4-Second Visual Pattern Reset", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "talking_head,5_broll_clips", [
        b(4.0, "face_center_lock", slot="hook_text", zoom=1.0, max_words=8, also=["beat_cut_sync"]),
        b(4.0, "face_center_lock", slot="beat_1_text", zoom=1.25, max_words=8, also=["apply_zoom_punch"]),
        b(4.0, "object_focus_crop", slot="beat_2_text", bbox_norm=[0.1, 0.1, 0.9, 0.9], max_words=8),
        b(4.0, "object_focus_crop", slot="beat_3_text", bbox_norm=[0.25, 0.2, 0.75, 0.8], max_words=8, also=["apply_zoom_punch"]),
        b(4.0, "face_center_lock", slot="beat_4_text", zoom=1.08, max_words=8, also=["beat_cut_sync"]),
    ]),
    S("outlier-mute-first-kinetic-card", "Mute-First High-Contrast Explainer", "full_bleed_broll", "no_face_broll", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "5_broll_clips", [
        b(1.5, "render_persisted_header", slot="hook_text", y=700, bg="#FFCC00", text_color="#000000", max_words=4, also=["apply_zoom_punch"]),
        *_ranks("render_word_karaoke", 3.0, max_words=4, also=["object_focus_crop", "render_persisted_header"], y=230, bg="#FFCC00", text_color="#000000"),
    ]),
    S("outlier-costly-mistake-postmortem", "Costly Mistake Post-Mortem", "pip_bottom_left", "mediapipe_center_lock", "box_highlight_red", "fast_1.8s_zoom_punch", "talking_head,5_broll_clips", [
        b(2.2, "render_persisted_header", slot="hook_text", y=230, bg="#E10600", text_color="#FFFFFF", max_words=6, also=["pip_circle_cam", "object_focus_crop"]),
        b(9.8, "render_word_karaoke", slot="beat_1_text", max_words=24, also=["object_focus_crop", "pip_circle_cam"]),
        b(5.0, "render_persisted_header", slot="beat_2_text", y=230, bg="#FFCC00", text_color="#000000", max_words=10, also=["render_word_karaoke"]),
    ]),
    S("outlier-comment-reply-trigger", "Specific Question -> Keyword Trigger", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "talking_head", [
        b(3.0, "render_persisted_header", slot="hook_text", y=240, bg="#FFFFFF", text_color="#000000", max_words=12, also=["face_center_lock"]),
        b(4.7, "render_word_karaoke", slot="beat_1_text", max_words=10, also=["face_center_lock"]),
        b(4.7, "render_word_karaoke", slot="beat_2_text", max_words=10, also=["face_center_lock"]),
        b(4.6, "render_word_karaoke", slot="beat_3_text", max_words=10, also=["face_center_lock"]),
        b(2.5, "render_persisted_header", slot="cta_text", y=230, bg="#FFCC00", text_color="#000000", max_words=5, also=["render_word_karaoke"]),
    ]),
    S("outlier-one-variable-ab-hook", "Twin-Hook A/B Batch Template", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "fast_1.8s_zoom_punch", "talking_head", [
        b(2.2, "render_persisted_header", slot="hook_text", y=230, bg="#FFCC00", text_color="#000000", max_words=8, variants=["hook_a", "hook_b"], also=["face_center_lock"]),
        b(0.8, "face_center_lock", slot="hook_text", zoom=1.06, max_words=8, also=["beat_cut_sync"]),
        b(5.0, "render_word_karaoke", slot="beat_1_text", max_words=12, also=["face_center_lock", "render_persisted_header"], y=230, bg="#FFCC00", text_color="#000000"),
        b(5.0, "render_word_karaoke", slot="beat_2_text", max_words=12, also=["beat_cut_sync"]),
        b(5.0, "render_word_karaoke", slot="beat_3_text", max_words=12, also=["face_center_lock"]),
    ]),
    S("outlier-sentence-bridge-loop", "Grammatical Bridge Infinite Loop", "full_bleed_broll", "mediapipe_center_lock", "pop_yellow_stroke", "loop_cliffhanger_18s", "talking_head", [
        b(1.8, "render_word_karaoke", slot="hook_text", max_words=8, also=["face_center_lock", "beat_cut_sync"]),
        b(4.9, "render_word_karaoke", slot="beat_1_text", max_words=12, also=["face_center_lock"]),
        b(4.9, "render_word_karaoke", slot="beat_2_text", max_words=12, also=["beat_cut_sync"]),
        b(4.9, "render_word_karaoke", slot="beat_3_text", max_words=12, also=["face_center_lock"]),
        b(1.5, "render_word_karaoke", slot="cta_text", max_words=6, also=["beat_cut_sync"]),
    ]),
]


def decomposer_prompt(spec: dict[str, Any]) -> str:
    caps = []
    for beat in spec["timeline"]:
        params = beat.get("params") or {}
        cap = params.get("max_words")
        slot = params.get("slot") or "beat"
        if cap:
            caps.append(f"{slot} beat {beat['beat']}: {cap} words, {beat['dur']}s")
    cap_text = "; ".join(caps) or "hook 8 words; each beat 6 words; cta 5 words"
    return (
        "You decompose one topic into Render_Queue rows for strategy "
        f"{spec['slug']} ({spec['name']}).\n"
        "Input: {topic_or_transcript}\n"
        "Output only a JSON array. No markdown. No prose. No code fence.\n"
        "Each object uses exactly these keys: queue_id, status, strategy_slug, "
        "topic_title, hook_text, beat_1_text, beat_2_text, beat_3_text, beat_4_text, "
        "beat_5_text, cta_text, speaker_a_ref, speaker_b_ref, voice_audio_path, "
        "output_mp4_path, youtube_url.\n"
        f"Set status to READY and strategy_slug to {spec['slug']}. Leave speaker refs, "
        "voice_audio_path, output_mp4_path, and youtube_url empty.\n"
        f"Word caps: {cap_text}.\n"
        "The hook is 1.2s–2.2s, opens on motion or speech inside 0.5s, and stays "
        "clear with the sound off. For outlier-one-variable-ab-hook, hook_text is "
        "HOOK_A || HOOK_B. For myth/truth and question/answer beats, beat text is "
        "left || right.\n"
        "Layout " + spec["layout_mode"] + ". Pacing " + spec["pacing_profile"] + ". "
        "Caption " + spec["caption_style_id"] + ". Face " + spec["face_track_rule"] + ".\n"
        "Required assets: " + spec["required_assets"] + "."
    )


def doc_body(spec: dict[str, Any]) -> str:
    handlers = []
    for beat in spec["timeline"]:
        handlers.append(beat["handler"])
        for name in (beat.get("params") or {}).get("also") or []:
            handlers.append(name)
    stack = []
    for name in handlers:
        if name not in stack:
            stack.append(name)
    return (
        "Canvas & Safe-Zone Spec (1080x1920)\n"
        "top_safe: 220px\n"
        "bottom_safe: 380px\n"
        "Font family: Bebas Neue / Montserrat ExtraBold\n"
        "Stroke width: 4px on karaoke and reveal text\n"
        "Palette: #FFCC00 pill, #000000 ink, #FFFFFF type, #E10600 myth, #22C55E truth, "
        "#00E5FF speaker A, #FFB300 speaker B, #050705 void\n"
        f"layout_mode: {spec['layout_mode']}\n"
        f"face_track_rule: {spec['face_track_rule']}\n"
        f"caption_style_id: {spec['caption_style_id']}\n"
        f"Handler stack: {', '.join(stack)}\n"
        "\n"
        "Timing, Pacing & Audio Rules\n"
        f"pacing_profile: {spec['pacing_profile']}\n"
        "Hook duration: 1.2s–2.2s max. Open on motion or speech in the first 0.5s.\n"
        "Beat cut cadence follows timeline_blueprint_json durations exactly.\n"
        "SFX triggers: whoosh.wav on hard cuts, pop.wav on badge entry, rewind.wav on the reverse-rank teaser, scratch on a fact-check freeze.\n"
        "Loop profiles (loop_cliffhanger_18s) cut on a zero crossing and do not add the 0.12s breath. Other profiles may extend the last beat so the picture matches audio duration + 0.12s.\n"
        f"Required assets: {spec['required_assets']}\n"
        "timeline_blueprint_json:\n"
        + json.dumps(spec["timeline"], indent=2)
        + "\n\n"
        "One-Shot Idea Decomposer Prompt\n"
        + decomposer_prompt(spec)
        + "\n"
    )


def _load_env() -> None:
    for path in (ROOT / ".env", ROOT / "Gudasol" / ".env"):
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ[key.strip()] = value.strip().strip("'").strip('"')


def _create_doc(info: dict[str, Any], title: str, body: str) -> str:
    token = strategies._sheet_token(info, "https://www.googleapis.com/auth/documents")
    req = urllib.request.Request(
        "https://docs.googleapis.com/v1/documents",
        data=json.dumps({"title": title}).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        created = json.loads(resp.read().decode("utf-8"))
    doc_id = str(created.get("documentId") or "")
    if not doc_id:
        raise RuntimeError("doc id was empty")
    update = urllib.request.Request(
        f"https://docs.googleapis.com/v1/documents/{urllib.parse.quote(doc_id)}:batchUpdate",
        data=json.dumps({"requests": [{"insertText": {"location": {"index": 1}, "text": body}}]}).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(update, timeout=40) as resp:
        resp.read()
    return f"https://docs.google.com/document/d/{doc_id}/edit"


def _attach_docs(conn: Any) -> str:
    try:
        _sheet_id, info = strategies._google(NICHE)
    except Exception as exc:
        return f"Docs skipped: {exc}"
    made = 0
    try:
        for spec in STRATEGIES:
            url = _create_doc(info, f"{spec['name']} ({spec['slug']})", doc_body(spec))
            stored = dict(spec)
            stored["timeline_blueprint_json"] = json.dumps(spec["timeline"], separators=(",", ":"))
            stored["strategy_doc_url"] = url
            strategies.upsert_blueprint(conn, NICHE, stored)
            made += 1
    except Exception as exc:
        text = str(exc)
        text = text.replace(os.environ.get("STRATEGY_SHEET_GUDASOL_ID", "unused"), "[sheet]")
        return f"Docs wrote {made}, then stopped: {text[:180]}"
    return f"Docs wrote {made}."


def seed(conn: Any) -> int:
    known = set(HANDLER_REGISTRY)
    for spec in STRATEGIES:
        for beat in spec["timeline"]:
            names = [beat["handler"], *((beat.get("params") or {}).get("also") or [])]
            missing = [name for name in names if name not in known]
            if missing:
                raise SystemExit(f"{spec['slug']} uses unknown handler {missing}")
            json.dumps(beat)
        row = dict(spec)
        row["timeline_blueprint_json"] = json.dumps(spec["timeline"], separators=(",", ":"))
        strategies.upsert_blueprint(conn, NICHE, row)
    return len(STRATEGIES)


def main() -> None:
    import sqlite3

    _load_env()
    db = ROOT / "data" / "ceo.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    count = seed(conn)
    docs = _attach_docs(conn)
    note = strategies.sync_sheet(conn, NICHE)
    print(f"Seeded {count} strategies into {db.name}. {docs} {note.get('note')}")


if __name__ == "__main__":
    main()
