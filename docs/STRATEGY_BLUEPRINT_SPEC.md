# Strategy blueprint spec

Gemini runs once, upstream of this repo's renderer. It fills a Google Doc and `Render_Queue` rows. Every MP4 after that is local Python: MoviePy, OpenCV when it is installed, MediaPipe, Pillow, and faster-whisper. The render worker does not call Gemini.

## Sheet: Gudasol Shorts Strategies

`scripts/seed_strategies.py` upserts 40 blueprints into SQLite (`data/ceo.sqlite`) and pushes the Gudasol sheet. The desk sync keeps the same columns. Study stays the outlier inbox. Render_Queue is the offline batch list. A sync writes the queue header and does not clear queue rows.

### Strategies

`slug`, `name`, `pool`, `source_url`, `source_channel`, `source_kind`, `samples`, `median_views`, `median_likes`, `likes_per_view`, `avg_view_sec`, `lesson`, `strategy_doc_url`, `layout_mode`, `face_track_rule`, `caption_style_id`, `pacing_profile`, `timeline_blueprint_json`, `required_assets`

`layout_mode`: `full_bleed_broll`, `split_50_50_h`, `split_50_50_v`, `pip_bottom_right`, `pip_bottom_left`, `dual_speaker_pingpong`

`face_track_rule`: `mediapipe_center_lock`, `dual_speaker_auto_crop`, `static_crop`, `no_face_broll`

`caption_style_id`: `pop_yellow_stroke`, `box_highlight_red`, `speaker_color_coded`, `typewriter_mono`

`pacing_profile`: `fast_1.8s_zoom_punch`, `countdown_5x3.5s`, `dialogue_turn_swap`, `loop_cliffhanger_18s`

`required_assets` is a comma-separated list. Video slots are `talking_head`, `speaker_a_clip`, `speaker_b_clip`, `5_broll_clips`. Sound slots are `whoosh_sfx`, `pop_sfx`, `rewind_sfx`. The worker synthesizes a missing whoosh, pop, tick, rewind, or scratch tone under `data/sfx/`.

### Render_Queue

`queue_id`, `status`, `strategy_slug`, `topic_title`, `hook_text`, `beat_1_text`, `beat_2_text`, `beat_3_text`, `beat_4_text`, `beat_5_text`, `cta_text`, `speaker_a_ref`, `speaker_b_ref`, `voice_audio_path`, `output_mp4_path`, `youtube_url`

`status` moves `READY` → `RENDERED`. `BLOCKED` means a required video file was missing. `FAILED` means the local render raised. Neither status calls a model.

Paths:

- `speaker_a_ref` / `speaker_b_ref` are local video files. `talking_head` also accepts `speaker_a_ref`, or `<voice dir>/talking_head.mp4`.
- `5_broll_clips` is a `broll/` directory of mp4/mov files next to the voice file.
- Optional `bgm.wav` beside the voice is ducked at `-18 dB` when the blueprint asks for `auto_duck_bgm`.
- For `outlier-one-variable-ab-hook`, `hook_text` is `HOOK_A || HOOK_B`. One pass writes `*_hookA.mp4` and `*_hookB.mp4`.
- Myth/truth and question/answer beats split `beat_N_text` on `||`.

## Beat JSON

`timeline_blueprint_json` is an array:

```json
[{"beat":1,"dur":2.2,"handler":"render_persisted_header","params":{"y":230,"bg":"#FFCC00","slot":"hook_text","max_words":8}}]
```

`params.slot` selects the queue column. `params.also` is a list of extra handlers for that beat. `params.max_words` is the decomposer cap. `params.sfx` is `whoosh`, `pop`, `tick`, `rewind`, or `scratch`.

`beat_cut_sync` trims or loops each picture to those durations. Profiles other than `loop_cliffhanger_18s` add `0.12s` on the last beat when a beat asks for `beat_cut_sync`, so speech can finish. Loop profiles stay on the blueprint duration and do not fade the join.

## Handlers

Registered in `handlers.HANDLER_REGISTRY`. Text is a Pillow RGBA buffer cached by MD5 of the text plus style, then an `ImageClip`. MoviePy `TextClip` is not used.

| Handler | Role |
| --- | --- |
| `face_center_lock(clip, zoom=1.15, smooth_alpha=0.15)` | MediaPipe face box every 15 frames, EMA-smoothed, crop `1080x1920` or `1080x960` |
| `dual_speaker_crop(clip_a, clip_b, active_speaker, layout="split_50_50_h")` | `1080x960` stack or `540x1920` split. Inactive pane ×0.55. Active pane ×1.06. `active_speaker` may be `"a"`, `"b"`, `"both"`, or `[{"speaker","dur"}]` |
| `object_focus_crop(clip, bbox_norm, pad=0.15)` | `bbox_norm` is `[ymin, xmin, ymax, xmax]` in 0–1 |
| `pip_circle_cam(face_clip, bg_clip, diameter=340, pos=("right","bottom"))` | Anti-aliased circular mask. Bottom placement sits above the 380px Shorts UI |
| `render_persisted_header(text, y_pos=230, bg_pill="#FFCC00", text_color="#000000")` | Rounded pill |
| `render_speaker_tag(name, topic_label, side="top", accent_color="#00E5FF")` | `PERSON A` / `PERSON B` pill |
| `render_word_karaoke(words_with_timestamps, style_preset)` | Active word `#FFFF00` or `#00FF88`, 4px black stroke |
| `render_list_counter_badge(index, total, label, enter_t)` | 0.18s slide-in, `pop.wav` at `enter_t` |
| `render_redacted_reveal(full_text, reveal_t)` | Gaussian blur until `reveal_t`, then scale `1.22 → 1.0` |
| `apply_zoom_punch(clip, scale_start=1.0, scale_end=1.12, curve="ease_out")` | `resize` / MoviePy 2 `resized` lambda, then center crop. `curve` may be `ease_out`, `ease_in`, `linear`, or `whip` (reaches the end scale in 0.4s) |
| `beat_cut_sync(clips, beat_durations)` | Fit each clip to its duration |
| `dialogue_turn_stitch(segments_a, segments_b, interleave_order, crossfade_audio=0.05)` | `0.15s` whoosh on a speaker change. The token `freeze` holds a 0.4s grayscale frame with a scratch tone |
| `auto_duck_bgm(voice_clip, bgm_clip, duck_db=-18)` | Drop music while speech RMS is hot |

Canvas constants used by every blueprint doc: `1080x1920`, `top_safe: 220px`, `bottom_safe: 380px`, Bebas Neue / Montserrat ExtraBold, 4px stroke.

## One-shot decomposer

The same prompt is section 3 of each strategy Google Doc. `{topic_or_transcript}` is the only input. The model returns a JSON array of `Render_Queue` objects and nothing else.

```text
You decompose one topic into Render_Queue rows for strategy {slug} ({name}).
Input: {topic_or_transcript}
Output only a JSON array. No markdown. No prose. No code fence.
Each object uses exactly these keys: queue_id, status, strategy_slug, topic_title, hook_text, beat_1_text, beat_2_text, beat_3_text, beat_4_text, beat_5_text, cta_text, speaker_a_ref, speaker_b_ref, voice_audio_path, output_mp4_path, youtube_url.
Set status to READY and strategy_slug to {slug}. Leave speaker refs, voice_audio_path, output_mp4_path, and youtube_url empty.
Word caps come from that strategy's beats.
The hook is 1.2s–2.2s, opens on motion or speech inside 0.5s, and stays clear with the sound off.
```

## Commands

```bash
python3 scripts/seed_strategies.py
python3 scripts/render_queue_worker.py
python3 scripts/render_queue_worker.py --fps 60
python3 scripts/render_queue_worker.py --watch 60
python3 scripts/render_queue_worker.py --fixture queue.json --allow-missing
```

`--allow-missing` draws a void plate when a video slot is empty so a blueprint can be exercised before the clips land. A normal batch leaves those rows `BLOCKED`.

Voice: `voice_audio_path` when it exists, otherwise macOS `say` from the beat text. Word times: faster-whisper `tiny.en` on CPU. If whisper cannot load, words are spread evenly across the beat durations. The logo is `Token Images/EASY.png` at the top-right, 36px inset, matching the shorts renderer.
