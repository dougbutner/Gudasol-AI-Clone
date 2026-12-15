---
name: platform-closers
description: >-
  Fill Aquarius Academy and CEO-loop post captions per platform. Use when
  writing or posting a short description, a queue caption, a subscribe line,
  a call to action, or when ceo.py, post_copy.py, or the desk sends a short
  to YouTube, TikTok, Instagram, Facebook, X, Reddit, LinkedIn, Pinterest,
  Threads, or Snapchat.
---

# Platform closers

`tools/post_copy.py` stores one description on the short, including the YouTube subscribe line so the queue shows it. `caption_for` in `tools/ceo.py` calls `post_copy.fit` for the platform it is about to post. `fit` removes that subscribe line, then puts it back for YouTube only. Do not paste a YouTube ending onto the other platforms.

The shared description for Aquarius Academy is written by the short-titles skill:

1. One or two sentences, the same subject as the title, slightly longer. Speech to the viewer. It does not mention the title, the clip, or the edit.
2. Only the densities the spoken words talk about, one line each. Skip the rest.
3. One line from `END_CARD_LINES` in `tools/make_shorts.py`.
4. This line, exactly:

```
Skool of Consciousness 🗄 https://aquarius.academy
```

That mark is U+1F5C4. The code constant is `ACADEMY_CLOSE` in `tools/post_copy.py`.

The shared body is speech to the viewer. Before posting, drop a line that talks about the clip, the title, or the edit ("the clip says", "the title leaves open", "this video", "this short", "this clip"). Keep the lines that say the teaching. The call to action, the academy line, the YouTube subscribe line, and the source link stay when the title is rewritten. A failed title does not remove them.

## What each platform receives

| Platform | Text |
|---|---|
| YouTube | Shared description, then `Subscribe ⚕️` plus `https://www.youtube.com/channel/UCF51epB30pzzDuuC_VpgQ7Q?sub_confirmation=1`, then `@channel` when we have it, the official site only when it is listed on that channel’s YouTube about page, then `Source:` plus the watch URL, then the niche disclaimer. Title gets `YOUTUBE_TITLE_PREFIX`. Cap 5000. |
| TikTok | Title, then the shared description, in the caption field. No subscribe line. Cap 2200 including the title. |
| Instagram | Title, then the shared description. No subscribe line. Cap 2200 including the title. |
| Facebook | Title and the shared description. No subscribe line. |
| LinkedIn | Title and the shared description. No subscribe line. Cap 3000. |
| Pinterest | Title and the shared description. No subscribe line. Description cap 800. The academy line stays. |
| Threads | Shared description, no subscribe line. Cap 500. No publisher yet. |
| Snapchat | Shared description, no subscribe line. Cap 160. No publisher yet. |
| X | Title only. The publisher adds the video URL. No description. |
| Reddit | Title only, cut at 300 characters. No description. |

`Subscribe ⚕️[auto subscribe link]` is YouTube only, and only for Aquarius Academy. The link is the channel subscribe confirm above. Other niches do not get that line.

When a caption is longer than the cap, cut the opening and the density lines. Keep the call to action and `Skool of Consciousness 🗄 https://aquarius.academy`.

Gudasol and any other niche keep a plain description. YouTube still appends the source link and the disclaimer. They do not get the academy close or the subscribe line. Every niche that has a description gets `@channel` and, when the about page lists one, the official site.
