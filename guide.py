"""guide.py - the owner's own songwriting guide and songs, as the lyric writer sees them.

Two private files, both read when a song is written (edit them and the next song follows; no restart):
  craft/sources/*SONGWRITING-SKILL.md   the rules. Sections 1 to 4 and 9 always ride along, plus the genre notes that match.
  craft/sources/voice-songs.txt             verses from the owner's own songs, tagged by kind. One or two per song, as the voice.
Neither is in git or in a release: without them the built-in rules in llm.py and the cards in craft_notes.json do the work.
"""
from __future__ import annotations

import logging
import random
import re
from pathlib import Path
from typing import Any

LOG = logging.getLogger("tenforward.guide")
SOURCES = Path(__file__).resolve().parent / "craft" / "sources"
GUIDE_FILE = next(iter(sorted(SOURCES.glob("*SONGWRITING-SKILL.md"))), SOURCES / "SONGWRITING-SKILL.md")
SONGS_FILE = SOURCES / "voice-songs.txt"
_CACHE: dict[str, tuple[float, Any]] = {}

HOMELY = re.compile(r"\b(country|folk|bluegrass|americana|appalachian|outlaw|red dirt|southern|cowboy|western swing)\b", re.I)
# a genre note in section 5 rides along when the song's sound (or its channel) matches
GENRES = [
    ("country and country pop", re.compile(r"\b(country|americana|bluegrass|red dirt|outlaw)\b", re.I)),
    ("sad boy pop", re.compile(r"\b(sad|acoustic|bedroom|lo-?fi|emo pop|indie|breathy|hushed|whisper\w*|melancholic|tender)\b", re.I)),
    ("modern pop", re.compile(r"\b(pop|electropop|synth ?pop|r&b|dance|disco|funk|soul)\b", re.I)),
    ("pop punk", re.compile(r"\b(punk|rock|grunge|metal|hardcore)\b", re.I)),
    ("rap", re.compile(r"\b(rap|rapper|hip.?hop|drill|boom bap|g funk|gangsta)\b", re.I)),
    ("worship", re.compile(r"\b(worship|hymn|praise|gospel)\b", re.I)),
    ("blues", re.compile(r"\bblues\b", re.I)),
    ("comedy", re.compile(r"\b(comedy|parody|satire|funny|novelty)\b", re.I)),
]


def _read(path: Path, parse) -> Any:
    try:
        at = path.stat().st_mtime
        if path.name not in _CACHE or _CACHE[path.name][0] != at:
            _CACHE[path.name] = (at, parse(path.read_text(encoding="utf-8-sig")))
        return _CACHE[path.name][1]
    except OSError:
        return None
    except Exception:
        LOG.warning("could not read %s", path.name, exc_info=True)
        return None


def _sections(text: str) -> dict[int, str]:
    return {int(n): body.strip() for n, body in re.findall(r"^## (\d+)\.[^\n]*\n(.*?)(?=^## \d+\.|\Z)", text, re.M | re.S)}


def available() -> bool:
    s = _read(GUIDE_FILE, _sections)
    return bool(s and s.get(1) and s.get(4))


def _genre_notes(text: str, style: str) -> str:
    rows = [l for l in text.splitlines() if l.startswith("- ")]
    return "\n".join([r for key, rx in GENRES if rx.search(style or "") for r in rows if r.lower().lstrip("-* ").startswith(key)][:2])


def _voice_section(text: str, homely: bool, private: bool) -> str:
    """Section 2. The dialect, the subjects and the real places are for a country or folk song: on any other channel they would
    pull every song to the same back road. What a line sounds like, how it jokes and what it never does is for all of them."""
    out = []
    for l in text.splitlines():
        if l.startswith("- **Subjects:**") and (private or not homely):
            continue
        if l.startswith("- **Sound:**") and not homely:
            l = "- **Sound:** somebody talking who happens to rhyme: contractions, gonna, wanna, short plain words. No country accent and no dirt roads here."
        if l.startswith("- **Details:**"):
            l = re.sub(r"\s*real place names \([^)]*\),", "", l)
        out.append(l)
    return "\n".join(out)


def rules_short(style: str = "") -> str:
    """The same rules for the local model: a long prompt costs it its rhymes. The ten rules, the verse section and the genre note stay whole;
    the voice is cut to how it sounds and what it never does, the song shape to one line, and the checklist to what the other parts do not say."""
    s = _read(GUIDE_FILE, _sections)
    if not s or not s.get(1):
        return ""
    homely = bool(HOMELY.search(style or ""))
    voice = "\n".join(l for l in _voice_section(s.get(2, ""), homely, False).splitlines() if re.match(r"- \*\*(Sound|Subjects|Metaphor|Endings|Never)", l))
    verses = re.sub(r"\*\*Telling versus showing\*\*.*", "", s.get(4, ""), flags=re.S).strip()
    parts = ["THE OWNER'S SONGWRITING GUIDE. These rules win over everything except this channel's own rules.", s[1], "The voice:\n" + voice,
             "Song shape: verses 4 or 8 lines; chorus 4 short lines, or 8 as two fours, with the title in its first line; the bridge is 4 lines and says something new.",
             "Verses:\n" + verses, "This genre:\n" + _genre_notes(s.get(5, ""), style) if _genre_notes(s.get(5, ""), style) else "",
             "Before you answer: every verse has its own job and one physical detail, no word rhymes with itself, nothing a person would not say out loud."]
    return "\n\n".join(p for p in parts if p.strip())


def rules(style: str = "", private: bool = False) -> str:
    """The guide as part of the writer's system prompt. `private` = it goes to a writer outside the house: nothing about the
    owner's life rides along, only how a song is written. '' when the guide is not installed."""
    s = _read(GUIDE_FILE, _sections)
    if not s or not s.get(1):
        return ""
    homely = bool(HOMELY.search(style or ""))
    parts = ["THE OWNER'S SONGWRITING GUIDE. These rules win over everything except this channel's own rules.",
             "The rules that matter most:\n" + s[1],
             "The voice:\n" + _voice_section(s.get(2, ""), homely, private),
             "Song shape:\n" + s.get(3, ""),
             "Verses:\n" + s.get(4, "")]
    note = _genre_notes(s.get(5, ""), style)
    if note:
        parts.append("This genre:\n" + note)
    if s.get(9):
        parts.append("Check every line before you answer:\n" + "\n".join(l for l in s[9].splitlines() if "exclude prompt" not in l.lower()))
    return "\n\n".join(p for p in parts if p.strip())


def short(style: str = "") -> str:
    """For a writer with its own rulebook (rap): the ten rules and the genre's note only."""
    s = _read(GUIDE_FILE, _sections) or {}
    return "\n\n".join(p for p in (("THE OWNER'S TEN RULES:\n" + s[1]) if s.get(1) else "", _genre_notes(s.get(5, ""), style)) if p)


# --------------------------------------------------------------------------- the owner's own verses
def _songs(text: str) -> list[dict[str, Any]]:
    out = []
    for block in re.split(r"^---\s*$", text, flags=re.M):
        m = re.search(r"^# kinds:\s*(.+)$", block, re.M)
        body = "\n".join(l.rstrip() for l in block.splitlines() if l.strip() and not l.startswith("#"))
        if m and body:
            out.append({"kinds": set(re.split(r"[\s,]+", m.group(1).strip().lower())), "text": body})
    return out


KINDS = [
    ("sad", re.compile(r"\b(sad|heart(break|ache|broken)|break-?up|broken?|ex\b|ghosted|miss\w*|almost|lonely|hurt\w*|gone|goodbye|bad for you|toxic|waiting|left)", re.I)),
    ("love", re.compile(r"\b(new love|in love|crush|devotion|staying love|romance|wedding|falling for|cheek to cheek|slow danc\w*)", re.I)),
    ("country", HOMELY),
    ("summer", re.compile(r"\b(summer|beach|lake|sunny|tailgate|carefree)\b", re.I)),
    ("funny", re.compile(r"\b(funny|comedy|parody|satire|joke\w*|silly)\b", re.I)),
    ("story", re.compile(r"\b(work\w*|bills|struggle|hard times|family|faith)\b", re.I)),
]


def songs(style: str, about: str, n: int = 1, clean: bool = True, private: bool = False) -> list[str]:
    """Verses the owner wrote, of the kind this song is. What this song is about decides (sad, love, funny...); a country song also
    takes country ones, and no other song does."""
    have = _read(SONGS_FILE, _songs) or []
    want = {k for k, rx in KINDS if k != "country" and rx.search(about or "")}
    homely = bool(HOMELY.search(style or ""))
    pool = []
    for s in have:
        k = s["kinds"]
        if ("country" in k and not homely) or ("explicit" in k and clean) or ("private" in k and private):
            continue
        score = 2 * len(k & want) + (1 if homely and "country" in k else 0)
        pool.append((-score, random.random(), s["text"]))
    if not pool:
        return []
    top = sorted(pool)
    best = [p for p in top if p[0] == top[0][0]] if top[0][0] < 0 else top
    random.shuffle(best)
    return [p[2] for p in best[:n]]
