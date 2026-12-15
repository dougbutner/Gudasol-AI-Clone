"""Title, description, and tags for a short, stored before anything is posted.

Gemini goes through the local agy CLI (Google sign-in). The system prompt is
the short-titles skill. Tags are picked from data/tag-bank.txt so the same
bank is reused and a core set is always on.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from agy import ask

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".cursor" / "skills" / "short-titles" / "SKILL.md"
BANK = ROOT / "data" / "tag-bank.txt"
TAG_BUDGET = 480


def load_bank() -> tuple[dict[str, list[str]], dict[str, list[str]], list[str]]:
    always: dict[str, list[str]] = {}
    ours: dict[str, list[str]] = {}
    bank: list[str] = []
    section = ""
    niche = ""
    if not BANK.is_file():
        return always, ours, bank
    for raw in BANK.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# always "):
            section = "always"
            niche = line[len("# always ") :].strip()
            always.setdefault(niche, [])
            continue
        if line.startswith("# ours "):
            section = "ours"
            niche = line[len("# ours ") :].strip()
            ours.setdefault(niche, [])
            continue
        if line.startswith("#"):
            section = "bank"
            niche = ""
            continue
        if section == "always" and niche:
            always[niche].append(line)
        elif section == "ours" and niche:
            ours[niche].append(line)
        else:
            bank.append(line)
    return always, ours, bank


def _tag_cost(tags: list[str]) -> int:
    total = 0
    for tag in tags:
        total += len(tag) + (2 if " " in tag else 0)
    if len(tags) > 1:
        total += len(tags) - 1
    return total


def pick_tags(niche: str, subject: str, generated: list[str] | None = None) -> list[str]:
    always, ours, bank = load_bank()
    chosen: list[str] = []
    seen: set[str] = set()

    def add(tag: str) -> bool:
        text = re.sub(r"\s+", " ", (tag or "").strip())
        key = text.lower()
        if not text or key in seen or len(text) > 40:
            return False
        trial = chosen + [text]
        if _tag_cost(trial) > TAG_BUDGET:
            return False
        seen.add(key)
        chosen.append(text)
        return True

    for tag in always.get(niche, always.get("Aquarius Academy", ["shorts"])):
        add(tag)
    words = {w for w in re.findall(r"[a-z0-9]{4,}", (subject or "").lower())}
    owned = list(ours.get(niche, []))
    owned.sort(
        key=lambda tag: (
            -len(set(re.findall(r"[a-z0-9]{4,}", tag.lower())) & words),
            tag.lower(),
        )
    )
    for tag in owned:
        add(tag)
    spoken = set(re.findall(r"[a-z0-9']{3,}", (subject or "").lower()))
    spoken_text = re.sub(r"\s+", " ", (subject or "").lower())
    extra = 0
    for tag in generated or []:
        if extra >= 8:
            break
        text = re.sub(r"\s+", " ", str(tag).strip().lower())
        bits = re.findall(r"[a-z0-9']{3,}", text)
        if not bits or any(bit not in spoken for bit in bits):
            continue
        if len(bits) >= 2 and text not in spoken_text:
            continue
        if add(str(tag)):
            extra += 1
    ranked: list[tuple[int, str]] = []
    for tag in bank:
        if tag.lower() in seen:
            continue
        bits = set(re.findall(r"[a-z0-9]{4,}", tag.lower()))
        score = len(bits & words)
        if score:
            ranked.append((score, tag))
    ranked.sort(key=lambda item: (-item[0], item[1].lower()))
    added = 0
    for _score, tag in ranked:
        if added >= 4:
            break
        text = re.sub(r"\s+", " ", tag.strip().lower())
        bits = re.findall(r"[a-z0-9']{3,}", text)
        if len(bits) >= 2 and text not in spoken_text:
            continue
        if add(tag):
            added += 1
    return chosen


def title_key(title: str) -> str:
    return re.sub(r"\s+", " ", (title or "").strip().lower())


def _fallback(subject: str) -> tuple[str, str]:
    words = re.sub(r"\s+", " ", subject or "").strip()
    clip = " ".join(
        w for w in re.findall(r"[A-Za-z0-9']+", words)
        if w.lower() not in {"a", "an", "the", "so", "we", "our", "and", "or", "to", "of"}
    )
    clip = " ".join(clip.split()[:6]).strip(" .,")
    title = (clip[:1].upper() + clip[1:]) if clip else "What this class says once"
    if len(title) > 70:
        title = title[:67].rstrip() + "..."
    description = re.split(r"(?<=[.?!])\s+", words, maxsplit=1)[0].strip()
    if len(description) > 240:
        description = description[:237].rstrip() + "..."
    if description and description[-1] not in ".?!":
        description += "."
    return title, description or f"{title}."


SUBSCRIBE = (
    "Subscribe ⚕️ https://www.youtube.com/channel/UCF51epB30pzzDuuC_VpgQ7Q?sub_confirmation=1"
)
ACADEMY_CLOSE = "Skool of Consciousness \U0001f5c4 https://aquarius.academy"


def _ask(
    niche: str,
    subject: str,
    source_title: str,
    taken: list[str] | None = None,
    rejected: str = "",
) -> tuple[str, str, list[str]]:
    if not SKILL.is_file():
        return "", "", []
    skill = SKILL.read_text(encoding="utf-8")
    voice = Path.home() / ".cursor" / "skills" / "my-voice-douglas-gudasol" / "SKILL.md"
    if niche == "Aquarius Academy" and voice.is_file():
        skill = skill + "\n\n" + voice.read_text(encoding="utf-8").split("INTERNAL ONLY", 1)[0]
    used = ""
    if taken:
        used = "Titles already used. Do not repeat any of them:\n" + "\n".join(
            f"- {item}" for item in taken[:80]
        )
    if rejected:
        used += f"\nYour last title was already used: {rejected}. Write a different one.\n"
    names = ""
    if niche == "Aquarius Academy":
        names = (
            "\nUse a density name exactly as written here, and only when the spoken words touch it: "
            "Element and pattern; Organism and environment; Self-awareness and choice; "
            "Shared now through unconditional love; Seeing from every angle and timeline; "
            "Shedding separation; A planet, the oversoul; A sun; A galaxy; "
            "Collectives of galaxies; This universe as a mind; "
            "Universes incarnate and disincarnate; Source. "
            "One sentence on that same line. Do not rename a density.\n"
        )
    user = (
        f"Niche: {niche}\n"
        f"Source title: {source_title}\n"
        f"{used}\n"
        f"Spoken words:\n{(subject or source_title)[:4000]}\n"
        f"{names}"
    )
    text = ""
    for model in ("gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon", "gemini-4-argon"):
        try:
            text = ask(skill, user, model, timeout=120)
        except Exception:
            text = ""
        if text:
            break
    if not text:
        return "", "", []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return "", "", []
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return "", "", []
    title = re.sub(r"\s+", " ", str(data.get("title") or "")).strip().strip('"')
    raw = str(data.get("description") or "").strip()
    if niche == "Aquarius Academy":
        lines: list[str] = []
        blank = False
        for line in raw.splitlines():
            line = re.sub(r"[ \t]+", " ", line).strip()
            if not line:
                blank = True
                continue
            if blank and lines:
                lines.append("")
            blank = False
            lines.append(line)
        description = "\n".join(lines)
    else:
        description = re.sub(r"\s+", " ", raw).strip()
    if len(title) > 90:
        title = title[:87].rstrip() + "..."
    raw_tags = data.get("tags") if isinstance(data, dict) else None
    tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()] if isinstance(raw_tags, list) else []
    return title, description, tags


def write_copy(
    niche: str,
    subject: str,
    source_title: str,
    taken: list[str] | None = None,
    short_id: int = 0,
) -> tuple[str, str, list[str]]:
    used = [item.strip() for item in (taken or []) if str(item).strip()]
    keys = {title_key(item) for item in used}
    title, description, generated = _ask(niche, subject, source_title, used)
    if title and title_key(title) in keys:
        title, description, generated = _ask(niche, subject, source_title, used, title)
    if not title or title_key(title) in keys:
        held = description
        title, description = _fallback(subject or source_title)
        stem = title
        n = 2
        while title_key(title) in keys and n < 30:
            title = f"{stem} {n}"
            n += 1
        if held.strip():
            description = held
    description = "\n".join(
        line for line in description.splitlines()
        if not re.search(r"the clip says|the title leaves|this (video|short|clip)\b", line, re.I)
    ).strip() or _fallback(subject or source_title)[1]
    if niche == "Aquarius Academy":
        kept: list[str] = []
        for line in description.splitlines():
            low = line.lower()
            if (
                "aquarius.academy" in low
                or "sub_confirmation" in low
                or line.strip().startswith("Subscribe")
                or line.strip().startswith(ACADEMY_CLOSE)
            ):
                continue
            kept.append(line)
        canon = (
            (10, "Collectives of galaxies"),
            (12, "Universes incarnate and disincarnate"),
            (11, "This universe as a mind"),
            (4, "Shared now through unconditional love"),
            (5, "Seeing from every angle and timeline"),
            (3, "Self-awareness and choice"),
            (2, "Organism and environment"),
            (1, "Element and pattern"),
            (6, "Shedding separation"),
            (7, "A planet, the oversoul"),
            (9, "A galaxy"),
            (8, "A sun"),
            (13, "Source"),
        )
        fixed: list[str] = []
        for line in kept:
            low = line.lower()
            found = None
            for num, name in canon:
                if name.lower() in low and (
                    line.startswith("Density ") or low.startswith(name.lower())
                ):
                    found = (num, name)
                    break
            if not found:
                if not line.startswith("Density "):
                    fixed.append(line)
                continue
            num, name = found
            after = re.sub(
                r"(?i)^the clip stops the lesson at ",
                "",
                line[low.find(name.lower()) + len(name) :].lstrip(" .:—-–"),
            ).strip()
            if after:
                after = after[0].upper() + after[1:]
            if after and not after.endswith("."):
                after += "."
            fixed.append(
                f"Density {num} — {name}. {after}".rstrip() if after else f"Density {num} — {name}."
            )
        kept = fixed
        if kept and "" not in kept:
            for i, line in enumerate(kept):
                if line.startswith("Density "):
                    kept.insert(i, "")
                    break
        description = "\n".join(kept).strip()
        import make_shorts

        cta = make_shorts.END_CARD_LINES[int(short_id) % len(make_shorts.END_CARD_LINES)].strip()
        description = f"{description}\n\n{cta}\n{ACADEMY_CLOSE}\n\n{SUBSCRIBE}".strip()
    tags = pick_tags(niche, f"{subject}\n{source_title}\n{title}", generated)
    return title, description, tags


def fit(
    niche: str,
    platform: str,
    title: str,
    body: str,
    youtube_id: str,
    disclaimer: str,
    handle: str = "",
    site: str = "",
) -> str:
    """Platform caption. YouTube keeps the source line. Aquarius Academy adds Subscribe there only."""
    text = "\n".join(
        line for line in (body or "").splitlines()
        if not re.search(r"the clip says|the title leaves|this (video|short|clip)\b", line, re.I)
    ).strip()
    if niche == "Aquarius Academy":
        kept: list[str] = []
        for line in text.splitlines():
            if "sub_confirmation" in line or line.strip().startswith("Subscribe ⚕️"):
                continue
            kept.append(line)
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
        if platform == "youtube":
            text = f"{text}\n\n{SUBSCRIBE}".strip()
    credit: list[str] = []
    shown = (handle or "").strip()
    if shown and not shown.startswith("@"):
        shown = "@" + shown
    if shown and shown not in text:
        credit.append(shown)
    if (site or "").strip() and (site or "").strip() not in text:
        credit.append(site.strip())
    if platform == "youtube" and youtube_id:
        block = "\n".join(credit)
        source = f"Source: https://www.youtube.com/watch?v={youtube_id}"
        if block:
            text = f"{text}\n\n{block}\n\n{source}\n\n{disclaimer}".strip()
        else:
            text = f"{text}\n\n{source}\n\n{disclaimer}".strip()
    elif credit:
        text = f"{text}\n\n" + "\n".join(credit)
    cap = {
        "youtube": 5000,
        "tiktok": 2200,
        "instagram": 2200,
        "facebook": 5000,
        "linkedin": 3000,
        "pinterest": 800,
        "threads": 500,
        "snapchat": 160,
    }.get(platform, 5000)
    if platform in ("x", "reddit"):
        return ""
    if platform in ("tiktok", "instagram"):
        cap = max(0, cap - len(title) - 2)
    if cap and len(text) > cap:
        marker = ACADEMY_CLOSE if ACADEMY_CLOSE in text else ""
        at = text.find(marker) if marker else -1
        tail = ""
        head = text
        if at > 0:
            previous = text[:at].rstrip()
            split = previous.rfind("\n")
            head = previous[:split].strip() if split != -1 else ""
            tail = text[split + 1 if split != -1 else at :].strip()
        if tail and len(tail) + 2 < cap:
            text = f"{head[: cap - len(tail) - 2].rstrip()}\n\n{tail}".strip()
        else:
            text = text[:cap].rstrip()
    return text
