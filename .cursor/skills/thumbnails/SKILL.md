---
name: thumbnails
description: >-
  Make a YouTube Shorts thumbnail that shows the speaker's face and hands
  plus a short surprising line. Use when ceo.py, thumbnails.py, or a post
  asks for a custom Shorts cover, thumbnail text, or a face-and-hands frame.
---

# Thumbnails

The cover is a 1080×1920 jpg next to the short (`clip.mp4` → `clip.jpg`). `tools/thumbnails.py` picks the frame and paints the words. YouTube gets that file after the Short uploads.

## Frame

Keep a frame only when it has **both** a human face and at least one hand. Hands holding, pointing, covering, or open in a gesture all count. A face alone is the fallback when no sampled frame has hands.

The face is large enough to read on a phone. Prefer a genuine look: tight jaw, raised brow, eyes on the camera or on the hands. Skip a turned-away head. Do not hunt for a staged scream.

Crop 9:16 so the face and the hands stay inside. If they will not fit in one cover crop, place that pair on a darkened blur of the same frame. Do not cut the hands off to make the face bigger.

Safe zone: keep the face, the hands, and the words out of the top 140 px and the bottom 360 px. YouTube covers those bands with the title and the buttons.

## Words

Two to four words. Bebas Neue, gold, black stroke. The line is surprising and true of this spoken window. It does not repeat the title. It does not hide the subject.

Write the line the way a salesman writes a headline:

1. Name the one viewer this Short can move, and the one reason that will move them.
2. Put the biggest benefit, or the unfinished piece, in the words. Money, time, or status is the end result when the spoken words actually go there.
3. Hit one Life-Force 8 desire the words support: survival, food, freedom from fear, companionship, comfort, standing, care of loved ones, or social approval.
4. Be specific. A practice, a body part, a number the speaker said. Vague “better” and “secret trick” lose.
5. Open a loop. One piece stays unfinished: the method, the answer, or the turn. The Short pays that off.
6. Clear beats clever. Short words. No emoji, no hashtag, no price, no “link in bio”, no “you won’t believe”.

One of these may appear when the window supports it: revealed, secret, the move, nobody, the part, what happens. Do not stack them.

Shape only. Do not reuse these lines.

- CHI IN THE HANDS
- WHERE BREATH GOES
- MATTER FROM MIND
- THE PUMP THEY SKIP

`clip_pick` returns these as `lines.thumb`. If that list is missing, the renderer falls back to the opening hook words.

## What the research actually said

vidIQ’s July 2026 read of 500 breakout thumbnails: a face is on 69% of them and 80% of the top 50. Overlay text is common; among those with text the median is five words, and most breakouts use three or fewer. Only about 5% used an exaggerated shock face. Search Engine Land’s December 2026 roundup found the same thin gap: faces, shock, and thumbnail text barely separate winners from the rest, and YouTube’s own test picks on watch time. ClickTheory’s paired tests: a face can raise the click and still lose the watch; hands holding, pointing, or covering something flipped several losing face thumbnails. Shorts covers are 9:16, read at postage-stamp size, and lose the bottom of the frame to UI.

Do not invent a CTR, a rating, or a test result for this channel. After four Shorts with a 24-hour read, compare likes/views of covers that had face+hands+text against covers that did not. Keep the winner.

## Output

The jpg, plus a sidecar `.json` with the source frame, whether a face was found, how many hands, and the words.
