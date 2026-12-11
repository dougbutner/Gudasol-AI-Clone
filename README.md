# Gudasol-AI-Clone
🜛 Clone Gudasol and use his likeness to promote EASY and Guda projects with AI (Legally)

## License

**Gudasol** is **Douglas James Butner**. Throughout this agreement, “Gudasol” and “Douglas James Butner” are synonymous and refer to the same person.

This repository grants a **limited, royalty-free, non-exclusive, revocable license** to use the included images, audio, likeness, and related assets **only** to promote:

1. **Easy Token** (EASY), and
2. **projects of which Gudasol is a founder**.

Any other use is **not allowed**. That includes promoting projects, tokens, brands, or people that Gudasol is **not** involved with as a founder. Permissive reuse of these files does **not** mean the persona may be used for unrelated marketing, third-party campaigns, or general-purpose AI content.

### Allowed media

You may create images, audio, video, and **music** that use these assets, provided every work stays inside this agreement.

**Music** is allowed only if it is clearly identified as **AI-generated** and **not created by Gudasol**. Make that clear by doing all of the following:

- publishing the work on **your** channel (not presenting it as Gudasol’s official channel or release);
- including the tag **“Gudasol AI”** in the title; and
- stating in the description of the post that the work was **not created by Gudasol** and was **not explicitly authorized by Gudasol** as an official release.

**Video** must display **one of the logos from this repository in a corner of the frame**, unadulterated (not cropped, recolored, distorted, covered, or otherwise altered).

### Use outside this agreement

Any media created **outside** this agreement that uses these images and/or audio combined with AI tools **requires prior written consent from Gudasol** before it may be used, published, or distributed.

### Alignment and prohibited uses

The likeness of Gudasol must be used in a light aligned with the project objective of **uniting humanity**.

The following are **not permitted**:

- using the likeness to **attack others**;
- using the likeness to **spread false information**;
- implying official endorsement, authorship, or authorization where none exists;
- using the assets for projects Gudasol did not found or is not involved with.

Violation of these terms terminates this license. Rights not expressly granted are reserved by Gudasol (Douglas James Butner).

## Beat blueprints

A reference Short or a raw idea is decomposed once into a strategy Google Doc and `Render_Queue` rows. Renders after that stay on this machine.

`python3 scripts/seed_strategies.py` writes 40 blueprints into `data/ceo.sqlite` and the Gudasol Shorts Strategies sheet (`Strategies`, `Study`, `Render_Queue`). `python3 scripts/render_queue_worker.py` polls `status = READY`, runs the beat handlers in `handlers/`, and marks the row `RENDERED`. It does not call Gemini. The column contract, handler arguments, and the one-shot decomposer prompt are in `docs/STRATEGY_BLUEPRINT_SPEC.md`.
