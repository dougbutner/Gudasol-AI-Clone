---
name: short-titles
description: >-
  Write high-converting YouTube Short titles, descriptions, and tags for the
  CEO loop. Use when titling niche shorts, editing post copy, or when ceo.py
  asks Gemini for a title from a transcript.
---

# Short titles

`tools/post_copy.py` sends this file, and for Aquarius Academy the Douglas voice skill with the rap section cut off, to Gemini through the local `agy` CLI (Google sign-in, not an API key). The model is `gemini-4-hydrogen`, then `gemini-4-carbon`, `gemini-4-neon`, and `gemini-4-argon` if that one does not answer. The model returns one title, one description, and a few tags. Most tags are this channel's own, from `data/tag-bank.txt`.

These are pattern notes from other channels and from title research. Do not copy their sentences, claims, or niche (business, money, hustle).

## What the title does

One idea. The viewer can tell the subject. One piece stays unfinished: the method, the answer, or the turn. The video then pays that off. A title that withholds the subject, or promises a result the clip does not contain, is a miss.

Put the hook in the first words. Aim under 70 characters before the channel prefix. First person (`I`, `my`) fits a Short. A specific number beats a round one when the transcript has one. A question only when the clip answers it. Prefer an open fact (`Why …`, `What happens when …`) over a bare question mark.

Words that earn a click when the clip supports them: revealed, secret, one trick, the move, nobody says, the part they skip, what I found, if I had one minute. Do not stack them. One is enough. No sales pitch, no price, no “link in bio”, no all-caps shouting.

## Patterns that held up

- Hormozi’s library: a specific number, “If I…”, and a countable path (“steps”) beat vague advice. On Shorts, first person with a number beat “you should”.
- Motivation channels such as Apollo Motivation: a short incomplete thought or a question the viewer already feels, then the clip finishes it. Emotional, not a product pitch.
- Title tests and large-library reads (2025–2026): curiosity that names the subject and hides one outcome wins. “You won’t believe” and “wait for it” lose because they hide the subject. Question marks alone lose more tests than they win. “Why” plus a concrete fact, “never / nobody”, and a result without the method convert without sounding like an ad. YouTube keeps the title that holds watch time, not the one that only gets the tap.

## Shape examples

Write in this shape. Do not reuse these lines.

- What chi does when you stop pushing
- The quiet trick behind a calm mind
- I asked where energy lives
- One line that changes how you sit
- Why the breath works when advice does not
- The part of the teaching nobody repeats
- If I had one minute to explain chi
- This is the move most people skip
- What happens when you stop naming it stress
- A secret the class only says once

## Tags

Most of the list is already ours. `data/tag-bank.txt` holds them under `# ours` for the niche. For Aquarius Academy those are the tags on this channel's own videos that drew views: universal consciousness, the densities, grids, the law of one, chi, prana, lightwork, life purpose. The code puts that set on first.

Add four to eight more tags in the JSON, only words this spoken passage actually uses. A tag of two or more words has to appear as that phrase in the spoken words. They sit alongside the description. Do not add a celebrity, another teacher's name, a trend, or a tag from a different niche. Do not repeat a tag already in the ours list.

## Description

Write to the viewer. Say the teaching in plain speech. The description is not a note about the video, the edit, the title, or what was left unfinished.

Never write any of these, or a sentence that means the same thing:

- the clip says
- the title leaves open
- the part about
- this video, this short, this clip
- the clip stops

The unfinished piece stays inside the wording. The sentence names the subject and does not give the method, the answer, or the turn. It does not mention the title.

For every niche except Aquarius Academy: two or three sentences in that voice, then one line on what is shown. No hashtag dump. No disclaimer. `ceo.py` appends the source link and the niche disclaimer on YouTube.

For Aquarius Academy, write in later Douglas: name the term, give the mechanism, stay warm, no altar call, no early-Purple sermon, no rap. The description is the shared body. Platform endings are added later. Follow `.cursor/skills/platform-closers/SKILL.md`. Do not write the call to action, the academy link, the subscribe line, the source link, or the disclaimer.

Shape:

1. One or two sentences a viewer can read on their own. Same subject as the title, slightly longer. No sales pitch. No sentence about how the title or the clip works.
2. A blank line, then only the densities the spoken words talk about. One line each. Use these names, and skip every density the spoken words do not touch. Do not list the rest. Do not write that the lesson stops before a density. The sentence stays on the same line as the name. A name with no sentence is a miss.

Write each kept density as `Density N — Name. One sentence from these spoken words.` The sentence has to use a fact these spoken words say. Do not borrow a sentence from anywhere else. This is the short form of the janitor density map: same names, only the densities in the spoken words.

## When the title is rejected

Write a different title from the spoken idea. Do not paste the opening words of the transcript after "The part about". A rejected or empty title does not replace the description. If the description is already speech to the viewer, keep it, including every link that was already added. Only a description that talks about the clip or the title is thrown out. The replacement is the spoken sentence itself, not a note that the clip finishes the title.

## Titles already used

The user message lists titles already on the queue or already posted. Do not repeat one. A later window of the same film still needs its own title. Match is case-insensitive.

## Output

JSON only: `{"title":"...","description":"...","tags":["..."]}`.
