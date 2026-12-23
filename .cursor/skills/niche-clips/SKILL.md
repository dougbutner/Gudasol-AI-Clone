---
name: niche-clips
description: >-
  Run the repo-wide niche clip CEO loop: scout sources from a niche
  search-terms file, cut one short, post to YouTube, and learn from
  stored stats. Use when the user mentions niche clips, the CEO loop,
  Aquarius Academy shorts posting, ceo.py, or scheduled clip posting.
---

# Niche clips

Commands:

```bash
python3 tools/ceo.py run
python3 tools/ceo.py run --project "Aquarius Academy"
python3 tools/ceo.py fill --project Gudasol --all
python3 tools/ceo.py status
python3 tools/ceo.py review
python3 tools/ceo.py review --project Gudasol
python3 tools/ceo.py approve <short_id>
python3 tools/ceo.py post <short_id>
python3 tools/ceo.py post <short_id> --platform youtube
python3 tools/ceo.py queue-add --project Gudasol --url "https://youtu.be/..." --max 3
python3 tools/ceo.py queue-remove <short_id>
python3 tools/ceo.py place
python3 tools/ceo.py place --project "Aquarius Academy"
python3 tools/ceo.py skool-generate
python3 tools/ceo.py skool-place
python3 tools/ceo.py serve
python3 tools/ceo.py learn --project Gudasol
python3 tools/ceo.py learn --project Gudasol --url "https://youtu.be/..."
python3 tools/ceo.py rescore
python3 tools/ceo.py rescore --project "Aquarius Academy"
```

Skool lesson speeches are separate from shorts. The desk `#skool` page lists published janitor courses, generates reviewable drafts (`tools/skool_promo.py` + `.cursor/skills/skool-articles/SKILL.md`), and posts one ready piece per Chicago day through `skool-place` after the shorts `place` in `tools/ceo-place.sh`. The desk `#promo` page is separate from that poster: it finds recent posts on Reddit, Medium, Hive, and YouTube and drafts comments you copy (`tools/promo.py` + `.cursor/skills/promo-comments/SKILL.md`). It does not post.

`run` / `fill` scout and cut into a ready buffer (`ready_min`, default 50). They do not upload. `fill --all` cuts until the buffer is full. The desk can render one, render a chosen count, or render one source out of order. `approve` only marks a short `rendered`. `place` is the poster. It runs from crontab every 15 minutes, from LaunchAgent `earth.gudasol.ceo-place` every 15 minutes, and at boot, via `tools/ceo-place.sh`, whenever this Mac is on. If an open short is missing a destination that can publish, every place check retries the oldest one. It posts the next `rendered` or `awaiting_approval` short (top of `queue_pos`) when Chicago time is at least `gap_hours` after the last short’s first post and fewer than `posts_per_day` shorts have started today. The post lock is released before the fill. `place` then cuts until `ready_min`. A render does not block the next post. `post <id>` uploads that short immediately, ignoring the clock. `post <id> --platform <name>` retries one destination. On the desk, Past opens a posted short into the same card, and an orange platform chip retries only that platform. One short counts as one post no matter how many apps it reaches. A row is written to `posts` only after that app accepts it. Last publish errors live in `post_errors` (no tokens). The destination list for a niche lives in `destinations` (seeded for every niche, including Gudasol). Snapchat and Threads stay on the list until a publisher exists. Reddit posts into the subreddit named in that niche's connections.json. YouTube uses the YouTube connection in `<niche>/connections.json` through Nango. Each niche’s `.env` `NANGO_API_KEY` wins over the repo-root key. `<niche>/connections.json` wins over `nango/connections.json`. The desk is `ceo-desk/` (Vite). `npm run dev` there also starts `python3 tools/ceo.py serve` on `127.0.0.1:8765` when that port is free. A playlist URL (`list=`) expands to every video and is stored in source order (`source_pos`); the file downloads when that video is rendered. A queued source is cut until it reaches `shorts_max` (default 3, from `queue-add --max` or a number after that URL on the desk), then the next source in `source_pos`. The 🎬 row is the one Render one will cut. Each new short is pinned to `queue_pos` 0 so it is the next one posted. `place` posts in `queue_pos` order. A short that is still missing a destination is retried on every place check, oldest first, and does not hold the next rendered short past the gap. The same check may post that retry and a new short. `GET /api/render` is the live render percent while a fill is running.

Titles and descriptions are written before a short is posted (`shorts.post_title`, `post_description`, `post_tags`). The writer is `tools/post_copy.py`: Gemini `gemini-4-hydrogen` through the local `agy` CLI, using the short-titles skill and, for Aquarius Academy, the Douglas voice skill. Most tags are that niche's own set in `data/tag-bank.txt`; the model adds a few from the spoken words. YouTube is not uploaded when this file's hash, or this exact title, is already on the channel. A title that matches another queued or already posted title in that niche, ignoring case, is rejected and written again. The desk save does the same check. Follow `.cursor/skills/short-titles/SKILL.md` when a title is written by hand. Aquarius Academy descriptions name only the densities the clip talks about, then a call to action and the academy link. Each platform gets its own ending from `.cursor/skills/platform-closers/SKILL.md`. YouTube is the only place that adds `Subscribe ⚕️` and the channel subscribe link.

Before a short is cut, one Gemini call per source ranks the unused windows (`tools/clip_pick.py`, prompt in `.cursor/skills/clip-pick/SKILL.md`). The call is cached in `clip_picks` and mirrored to the sheet tab `Clip_Picks`. A window is cut only when that rank names a published course code or a 7-11-12 density. On the sheet, `pick` forces a window and `skip` blocks one. What “worked” means is fixed in that skill: top results from this channel, Dr. Joe Dispenza, and Mantak Chia. `rescore` reranks every source that still has an unposted short, removes a short that matches no gripped window, and cuts a replacement. It does not change the picture pipeline.

YouTube descriptions keep `Source:` plus the watch URL. They also list `@channel`, and the official site when that site is listed on the source channel’s YouTube about page. After a YouTube upload, a comment posts the matching Skool course first, then one link for the person (their site, or their YouTube channel when no site is listed). Aquarius Academy and Gudasol both use the Skool course link.

Do not invent a second pipeline. Call `tools/ceo.py`.

The Mac is the only writer. `tools/ceo-place.sh` posts on the cadence and fills until `ready_min`. GitHub Actions must not fill and must not commit `data/ceo.sqlite`. The mp4s are gitignored, so a store pushed from a hosted runner points at files this Mac does not have. The workflow only compiles `tools/` when someone runs it by hand. Under the desk’s YouTube URL box, `GET /api/suggestions` reads live view counts for this niche’s posted shorts, then lists up to 8 videos from the last 30 days on those subjects. Add to list puts the URL in the box. It does not queue it until the existing Add to list on the form is used.

The desk `#learn` page is a separate arm. It does not replace the layout, the moviepy effect, the hook, the captions, or the logo. A strategy is a 2.4 second card along the bottom of the finished short. It is burned only when that short’s slot in the next 10 is testing or rotation, the pool for that slot has a strategy, and HyperFrames actually renders the card. If the pool is empty, Node is missing, or the render fails, the file that was already rendered is the one that posts, and `shorts.strategy` stays empty. Testing defaults to 20% and rotation to 0%. Drafts stay off the quota until someone moves them to testing on `#learn`. The moviepy hint on a strategy is a note. `choose_effect` still picks the preset.

Pass 1 lists Shorts that have at least twice the median views of the other Shorts on the same channel (at least five others, and at least 48 hours old). It looks at this niche’s posted Shorts and up to three channels found from `search-terms.md`. It does not download. Pass 2 runs only for rows marked Learn, and for a URL pasted on the page: yt-dlp saves the first 60 seconds, ffprobe and a scene cut count write `hyperframes/strategies/<niche>/<slug>/` (`index.html`, `pattern.json`, `SKILL.md`), then the download is deleted. `python3 tools/ceo.py learn --project <niche>` runs pass 1. `--url` runs pass 2 for one video.

Views and likes come from the reads the loop already stores. Average watch time is filled only when YouTube Analytics answers for our own video; otherwise the cell stays empty. After four 24-hour reads, the page can suggest moving a testing strategy to rotation. The move is a click. Nothing in this arm retires `none`.

Both niches share one Google Sheet, `STRATEGY_SHEET_GUDASOL_ID`, plus `GOOGLE_APPLICATION_CREDENTIALS`. The Strategies tab is one list: a pool edit applies to every niche that has that slug, and a sync copies any missing slug onto the other niche. Study rows keep a niche column. SQLite stays the record. Pool edits already on the sheet are applied before the next push. Render_Queue stays on that same spreadsheet. Strategies columns are the performance fields plus `strategy_doc_url`, `layout_mode`, `face_track_rule`, `caption_style_id`, `pacing_profile`, `timeline_blueprint_json`, and `required_assets`. `python3 scripts/seed_strategies.py` upserts the 40 beat blueprints. `python3 scripts/render_queue_worker.py` renders rows whose status is READY with local handlers only. It does not call Gemini.

## Niche folder

A niche is any repo folder with both `config.json` and `search-terms.md`.
Current projects: `Aquarius Academy/` and `Gudasol/`. Music videos stay on
the music-videos skill.

Each niche posts YouTube through the `youtube` connection in
`<niche>/connections.json`. Title prefix and tags still come from
`<niche>/.env`. Do not reuse one channel’s Nango connection for another project.

Before any search, read that niche’s `search-terms.md`. That file is the only
term list. Expand or retire terms only by the rules written there, and write
changes back into that file with the date and evidence.

## Memory

`data/ceo.sqlite` is the record of every project, source, short, YouTube post
(with `channel_id` / `channel_title`), and stats read. `data/ceo-status.md` is
the human summary. Never invent view or like numbers; leave cells empty when a
read fails. YouTube does not return shares here; decisions use likes/views.

Pauses, layouts, and term misses are per niche. Posts from Aquarius Academy
and Gudasol stay separate in the same store.

## Captions and audio

Keep the niche caption look from `config.json` / `render-styles.json`
(gold chip, Bebas Neue, up to three words, 220px above the bottom). Title
prefix and tags come from that niche’s `.env`
(`YOUTUBE_TITLE_PREFIX`, `YOUTUBE_TAGS`). The main video is the only audio and the only talking head. Support is a
fractal or sacred still, never a second video. The opening two seconds are
full frame from this same video, aimed at an expressive face, with the
short's own audio playing. Art beats follow the caption times. Every beat runs the kaleidoscope,
plus one of prism, wedges, hue, rings, or mirror, plus an edge. The hub
is a solid point on that picture, not an empty middle. Fractal pictures
walk the whole set before one repeats. The next beat keeps one of the
fractal, the effect pair, or the edge, and swaps the others, so a look
holds for a short stretch. When the words name water, leaf, stone, sky,
fire, or flower, that nature still joins the beat.

Layouts under test: `full`, `art-top`, `art-bottom`, `art-frame`.

A dual layout never overlays art on the speaker and never covers the fractal. The source is scaled to the short’s full width and kept at the height that scale produces. That is the most vertical the picture can take without a further zoom or crop. The leftover height is fractal (and sacred) art, fully visible.

- `art-top` — art above, fitted video below.
- `art-bottom` — fitted video above, art below.
- `art-frame` — art above and below, fitted video in the middle. Letterbox uses this same stack, so the art is a frame around the picture instead of a sheet the picture sits on.

`main-bottom` still renders as `art-top`. `cutaway` still renders as `art-bottom`. If the source already fills 9:16 at full width, a dual layout falls back to the face crop. Captions sit in the art band. The opening two seconds stay a full-frame slice of this same video.

Each short also writes a thumbnail jpg beside the mp4. Follow `.cursor/skills/thumbnails/SKILL.md`: a frame with the face and the hands, plus two to four surprising words. After the YouTube upload, that jpg is set as the custom thumbnail.

## Effects (second arm)

After the spoken section is found and the picture is cut with a layout,
`tools/effects.py` picks one active moviepy preset (`none` is the control).
The effect runs on the picture only; logo and captions are composited after
so they stay sharp and the corner logo is not recolored.

Each short stores `layout`, `subject` (spoken text of the window),
`effect`, and `hook` in `data/ceo.sqlite`. `run` calls a weekly effect
review when the niche’s last review is older than 7 days; `review` runs it
on demand. Weak effects (under 60% of `none` median likes/views after 4
qualified reads) are retired and the oldest bench preset is promoted.
Never retire `none`.

## Hooks

Every short opens with a hook. The letters are Bebas Neue, big, and stacked
close enough to read as one caption. They ease in (a short scale and fade, no
bounce). Once the letters are readable, a half-second glimmer crosses the
glyphs: a narrow warm light on the ink only, plus a slight scale. It does not
fade the words and it does not cover the picture. Then the words hold and fade.
Two kinds:

- `cloud` — the claim, one line each, the main word a little larger.
  About two seconds, then a short fade.
- `ask` — a short question or a choice this window settles. About two
  seconds, then a short fade.

The lines are written for that window. The clip-pick call returns both
kinds (`lines.cloud` and `lines.ask` in `.cursor/skills/clip-pick/SKILL.md`,
under Opening lines). Render uses the kind it picked. When that call did
not return lines, one Gemini call writes them from the spoken window with
that same prompt: name the subject, leave one piece unfinished, one
technique (a claim, a practice, an open fact, a number the words actually
say, an unfinished feeling, or a contrast). When that call does not answer,
the letters fall back to his content words.

Under the text, the first two seconds are a full-frame slice of the video
this short is cut from. No stock clip and no other file. The slice prefers a
moment in that window where the face is large, toward the camera, and the
mouth or brows are open. If no face qualifies, the slice is the start of the
window, centered. The slice has no audio of its own. The short's audio plays
from the first frame. Gold captions begin when that slice ends. The corner
logo fades in at 1 second and stays until the end card.

The callout look is one of six editor styles: `stroke`, `pill`, `invert`,
`marker`, `neon`, `shadow`. `run` rotates the least-posted kind and style.
`review` retires a style under 60% of the best style after 4 qualified
reads, and never leaves fewer than 5 styles or 2 kinds. `viral` stays retired.

## End card

Aquarius Academy shorts end on a 1.5 second card. The picture fades out
over 0.5 seconds onto the same fractal and sacred art, centered full frame.
Audio continues to the end of the file. The corner logo leaves with that
fade. The centered logo stays, with `Aquarius.Academy` under it (white, thin
black outline, shadow) and `School of Consciousness` plus a caduceus on the
next line (yellow, dark purple outline, shadow). One freemium-skool line
from the list in `tools/make_shorts.py` sits under that. With 0.8 seconds
left, a smaller gold line rolls on and dissolves off over 0.5 seconds, left
to right. The last 0.1 seconds keep only the centered logo and
`Aquarius.Academy`.

```bash
python3 tools/ceo.py hooks
```

`hooks` does not download clips. The opening is cut from the source while the
short is rendered.

## Guardrails

- `place` posts the next waiting short on the cadence, including one
  still marked `awaiting_approval`. `approve` only moves a short to
  `rendered`. `post` or `place` uploads.
- Cadence is per niche in `settings`: default 5 shorts a Chicago day, 2 hours
  between shorts, ready buffer of 50.
- Ask before paying, signing up, messaging anyone, or changing a profile.
- Do not delete `sources/`. Clean render temps.
- Secrets stay in each niche’s `.env` / Actions secrets and are never printed.
