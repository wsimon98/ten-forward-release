"""lyric_lock.py — "Only these lyrics" channels (1.9).

A channel with lyrics_lock on never gets new words. Its owner pastes one song or a few (lock_text), and every song
it sings is made from those words alone, put together a new way each time (lock_shape):

  sections  one of the pasted songs with its sections re-arranged: verse order, how many choruses, where the bridge
            goes, a chorus to open. The lines inside a section never change.
  chant     every pasted line goes in one pool and each song is a new chant built only from those lines: plain
            lines are the lead, "(...)" lines are the group's answer. Made for call-and-response songs.

The radio skips covers, rewrites, themes, the lyric writer and the lyric files for such a channel (radio.py,
plan_song_for_station); its style lines still change from song to song, which is where the variety comes from.

Pasted text: section tags like [Verse 1] [Chorus] [Chant 2] [Hook] [Bridge] [Intro] [Outro] (anything YuE2 does not
know is sung as a verse). Suno-style [instruction: ...] lines are production notes and are dropped. Several songs:
start each with a "# Title" line, or put a line of --- between them. Untagged text is split into verses at blank lines.
"""
from __future__ import annotations

import random
import re
from typing import Any

SHAPES = ("sections", "chant")
MAX_TEXT = 20000           # characters kept from the box; a few songs fit easily
MAX_LINES = {"chant": 56, "sections": 80}   # long renders wander (the powwow lesson), so songs are kept to this

SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")
INSTRUCTION = re.compile(r"^\s*\[\s*(instruction|instructions|inst|note|sfx|fx|production)\s*:.*\]\s*$", re.I)
SEPARATOR = re.compile(r"^\s*([-=*_~])\1{2,}\s*$")
PATTERNS = ("alternate", "pairs", "answer_pairs", "lead_heavy", "free")


# --------------------------------------------------------------------------- reading what was pasted

def clean_text(text: Any) -> str:
    """What is stored: Windows line ends gone, the production notes gone, capped."""
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in s.split("\n") if not INSTRUCTION.match(ln)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:MAX_TEXT]


def yue_tag(name: str) -> str:
    """Any section name -> one of the tags YuE2 knows (Chant 3 -> Verse, Hook -> Chorus, Verse 2: rap -> Verse)."""
    n = re.split(r"[:(\-–—|/]", name.strip().lower(), maxsplit=1)[0]
    n = re.sub(r"[\s\d.#x]+$", "", n.strip()).strip()
    if n in ("intro", "opening", "intro chant"):
        return "Intro"
    if n in ("pre", "pre chorus", "prechorus", "build", "lift", "pre hook", "prehook"):
        return "Pre-Chorus"
    if name.strip().lower().startswith(("pre-chorus", "pre-hook")):
        return "Pre-Chorus"
    if n in ("chorus", "hook", "refrain", "final chorus", "post", "post chorus", "postchorus", "drop"):
        return "Chorus"
    if n in ("bridge", "breakdown", "middle", "middle eight", "interlude"):
        return "Bridge"
    if n in ("outro", "ending", "end", "coda", "outro chant", "fade"):
        return "Outro"
    return "Verse"


def parse(text: Any) -> list[dict[str, Any]]:
    """[{title, sections: [(Tag, [lines])]}], one per pasted song; songs with no words are left out."""
    songs: list[dict[str, Any]] = []
    cur: dict[str, Any] = {"title": "", "sections": [], "auto": False, "brk": False}

    def close():
        nonlocal cur
        secs = [(t, ls) for t, ls in cur["sections"] if ls]
        if secs:
            songs.append({"title": cur["title"], "sections": secs})
        cur = {"title": "", "sections": [], "auto": False, "brk": False}

    for raw in clean_text(text).split("\n"):
        line = raw.strip()
        if SEPARATOR.match(line):
            close()
            continue
        if line.startswith("#"):
            if any(ls for _, ls in cur["sections"]):
                close()
            cur["title"] = line.lstrip("#").strip()
            continue
        if not line:
            if cur["auto"] and cur["sections"] and cur["sections"][-1][1]:
                cur["brk"] = True    # untagged words: a blank line starts the next verse
            continue
        if line.startswith("<!--"):
            continue
        m = SECTION.match(line)
        if m:
            cur["sections"].append((yue_tag(m.group(1)), []))
            cur["auto"] = cur["brk"] = False
            continue
        if not cur["sections"] or cur["brk"]:
            cur["sections"].append(("Verse", []))
            cur["auto"], cur["brk"] = True, False
        cur["sections"][-1][1].append(line)
    close()
    for s in songs:
        if not s["title"]:
            s["title"] = _title_case(_lead_lines(s)[0] if _lead_lines(s) else s["sections"][0][1][0])
    return songs


def sources(station: dict[str, Any] | None) -> list[dict[str, Any]]:
    return parse((station or {}).get("lock_text"))


def active(station: dict[str, Any] | None) -> bool:
    """Ticked and holding at least one line to sing."""
    st = station or {}
    try:
        on = int(st.get("lyrics_lock") or 0)
    except (TypeError, ValueError):
        on = 0
    return bool(on) and bool(sources(st))


def shape_of(station: dict[str, Any] | None) -> str:
    s = str((station or {}).get("lock_shape") or "").strip().lower()
    return s if s in SHAPES else "sections"


def summary(songs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the box was read as, for the editors: songs, sections, lines, distinct lines, answer lines."""
    leads, answers = _pool(songs)
    return {
        "songs": [{"title": s["title"], "sections": [t for t, _ in s["sections"]],
                   "lines": sum(len(ls) for _, ls in s["sections"])} for s in songs],
        "lines": sum(len(ls) for s in songs for _, ls in s["sections"]),
        "distinct": len(leads) + len(answers),
        "answers": len(answers),
    }


# --------------------------------------------------------------------------- making one song

def make(station: dict[str, Any], number: int = 1, rng: random.Random | None = None) -> dict[str, str]:
    """{title, lyrics, how} for the next song of a locked channel. number goes on the title (No. 7)."""
    rng = rng or random.Random()
    songs = sources(station)
    if not songs:
        raise RuntimeError("this channel sings only its own lyrics, and none are pasted in")
    shape = shape_of(station)
    if shape == "chant":
        lyrics, how, base = _chant_song(songs, rng, MAX_LINES["chant"])
    else:
        lyrics, how, base = _sections_song(songs, rng, MAX_LINES["sections"])
    return {"title": f"{base} No. {max(1, int(number))}", "lyrics": lyrics, "how": how}


def _is_answer(line: str) -> bool:
    return line.startswith("(") and line.endswith(")")


def _lead_lines(song: dict[str, Any]) -> list[str]:
    return [ln for _, ls in song["sections"] for ln in ls if not _is_answer(ln)]


def _title_case(line: str) -> str:
    small = {"a", "an", "the", "so", "of", "and", "or", "to", "in", "on", "at", "for"}
    words = line.strip("()[] .,!?").split()
    return " ".join(w if (i and w.lower() in small) else w[:1].upper() + w[1:] for i, w in enumerate(words))[:60] or "Untitled"


def _pool(songs: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    seen: dict[str, str] = {}
    for s in songs:
        for _, lines in s["sections"]:
            for ln in lines:
                seen.setdefault(ln.lower(), ln)
    lines = list(seen.values())
    return [ln for ln in lines if not _is_answer(ln)], [ln for ln in lines if _is_answer(ln)]


def _line_run(n: int, leads: list[str], answers: list[str], rng: random.Random, pattern: str,
              start_answer: bool = False, end_answer: bool = False) -> list[str]:
    answers = answers or leads
    leads = leads or answers
    out: list[str] = []
    for i in range(n):
        if pattern == "alternate":
            ans = (i % 2 == 0) == start_answer
        elif pattern == "pairs":            # lead, lead, answer
            ans = i % 3 == 2
        elif pattern == "answer_pairs":     # answer, lead, lead
            ans = i % 3 == 0
        elif pattern == "lead_heavy":
            ans = rng.random() < 0.2
        else:                               # free
            ans = rng.random() < 0.45
        if i == 0 and start_answer:
            ans = True
        if i == n - 1 and end_answer:
            ans = True
        pick = answers if ans else leads
        ln = pick[0]
        for _ in range(12):
            ln = rng.choice(pick)
            # the same line twice is a chant; three times running is a skip
            if len(out) >= 2 and out[-1] == ln and out[-2] == ln:
                continue
            if len(pick) > 2 and out and out[-1] == ln and rng.random() < 0.6:
                continue
            break
        out.append(ln)
    return out


def _chant_song(songs: list[dict[str, Any]], rng: random.Random, max_lines: int) -> tuple[str, str, str]:
    # most songs draw on one pasted song's lines; some mix every song's lines together
    use = [rng.choice(songs)] if (len(songs) > 1 and rng.random() < 0.6) else songs
    leads, answers = _pool(use)
    shape = rng.choice(["chant", "chant", "hook", "hook", "prehook", "chorus_first", "short"])

    def verse_n():
        return rng.choice([4, 6, 6, 8, 8])

    def sec(n, **kw):
        return _line_run(n, leads, answers, rng, kw.pop("pattern", rng.choice(PATTERNS)), **kw)

    intro = sec(rng.choice([4, 4, 6, 8]), start_answer=rng.random() < 0.7, end_answer=rng.random() < 0.6)
    outro = sec(rng.choice([4, 6, 8]), end_answer=rng.random() < 0.7)
    bridge = sec(4, pattern="alternate", start_answer=rng.random() < 0.5)
    chorus = sec(4, pattern=rng.choice(["alternate", "pairs", "lead_heavy"]))
    pre = sec(2, pattern=rng.choice(["alternate", "free"]))
    if shape == "chant":                     # chant after chant, a bridge near the end
        k = rng.choice([3, 4, 5])
        verses = [("Verse", sec(verse_n())) for _ in range(k)]
        at = rng.choice([k - 1, k - 2])
        plan = [("Intro", intro)] + verses[:at] + [("Bridge", bridge)] + verses[at:] + [("Outro", outro)]
    elif shape == "hook":
        plan = [("Intro", intro), ("Verse", sec(verse_n())), ("Chorus", chorus), ("Verse", sec(verse_n())),
                ("Chorus", chorus), ("Bridge", bridge), ("Chorus", chorus), ("Outro", outro)]
    elif shape == "prehook":
        plan = [("Intro", intro), ("Verse", sec(4)), ("Pre-Chorus", pre), ("Chorus", chorus), ("Verse", sec(4)),
                ("Pre-Chorus", pre), ("Chorus", chorus), ("Bridge", bridge), ("Chorus", chorus), ("Outro", outro)]
    elif shape == "chorus_first":
        plan = [("Chorus", chorus), ("Verse", sec(verse_n())), ("Chorus", chorus), ("Verse", sec(verse_n())),
                ("Bridge", bridge), ("Chorus", chorus), ("Chorus", chorus), ("Outro", outro)]
    else:                                    # short
        plan = [("Intro", intro), ("Verse", sec(8)), ("Chorus", chorus), ("Verse", sec(8)), ("Chorus", chorus), ("Outro", outro)]
    plan = _fit(plan, max_lines, rng, trim=True)
    base = _title_case(rng.choice(leads)) if leads else use[0]["title"]
    return _render(plan), "chant:" + shape, base


def _sections_song(songs: list[dict[str, Any]], rng: random.Random, max_lines: int) -> tuple[str, str, str]:
    src = rng.choice(songs)
    secs = src["sections"]
    intro = [s for s in secs if s[0] == "Intro"][:1]
    outro = [s for s in secs if s[0] == "Outro"][-1:]
    chorus = next((s for s in secs if s[0] == "Chorus"), None)
    pre = next((s for s in secs if s[0] == "Pre-Chorus"), None)
    bridge = next((s for s in secs if s[0] == "Bridge"), None)
    verses = [s for s in secs if s[0] == "Verse"]
    if not chorus:
        # no chorus marked: a section that comes back word for word stands in for one
        counts: dict[tuple, int] = {}
        for _, ls in verses:
            counts[tuple(ls)] = counts.get(tuple(ls), 0) + 1
        if counts:
            best = max(counts.items(), key=lambda kv: kv[1])
            if best[1] > 1:
                chorus = ("Chorus", list(best[0]))
                verses = [v for v in verses if tuple(v[1]) != best[0]]
    uniq: list[tuple[str, list[str]]] = []
    for v in verses:
        if all(v[1] != u[1] for u in uniq):
            uniq.append(v)
    verses = uniq
    moves: list[str] = []
    if len(verses) >= 2 and rng.random() < 0.5:
        first, rest = verses[0], verses[1:]
        rng.shuffle(rest)
        verses = [first] + rest if rng.random() < 0.5 else rest + [first]
        moves.append("verses shuffled")
    if len(verses) >= 3 and rng.random() < 0.3:
        verses.pop(rng.randrange(1, len(verses)))
        moves.append("one verse out")
    plan: list[tuple[str, list[str]]] = []
    if intro and rng.random() < 0.8:
        plan += intro
    elif chorus and rng.random() < 0.5:
        plan.append(("Intro", chorus[1][: rng.choice([2, len(chorus[1])])]))
        moves.append("chorus intro")
    if chorus and rng.random() < 0.25:
        plan.append(chorus)
        moves.append("chorus first")
    for i, v in enumerate(verses):
        plan.append(("Verse", v[1]))
        if pre and rng.random() < 0.85:
            plan.append(pre)
        if chorus and (i < len(verses) - 1 or rng.random() < 0.9):
            plan.append(chorus)
        if bridge and i == len(verses) - 2:
            plan.append(bridge)
    if bridge and not any(t == "Bridge" for t, _ in plan):
        plan.append(bridge)
    if chorus:
        if not plan or plan[-1][1] != chorus[1]:
            plan.append(chorus)
        if rng.random() < 0.35:
            plan.append(chorus)
            moves.append("double chorus out")
    if outro:
        plan += outro
    elif chorus and rng.random() < 0.5:
        plan.append(("Outro", chorus[1][-2:]))
    if not plan:
        plan = list(secs)
    plan = _fit(plan, max_lines, rng, trim=False)
    return _render(plan), "sections" + (": " + ", ".join(moves) if moves else ""), src["title"]


def _fit(plan: list[tuple[str, list[str]]], max_lines: int, rng: random.Random, trim: bool) -> list[tuple[str, list[str]]]:
    """Make it fit: shorten long chant verses (trim) or drop a repeated chorus, then a middle verse."""
    def total():
        return sum(len(ls) for _, ls in plan)
    for _ in range(60):
        if total() <= max_lines:
            break
        if trim:
            long_verses = [i for i, (t, ls) in enumerate(plan) if t == "Verse" and len(ls) > 4]
            if long_verses:
                i = rng.choice(long_verses)
                plan[i] = (plan[i][0], plan[i][1][:-2])
                continue
        choruses = [i for i, (t, _) in enumerate(plan) if t == "Chorus"]
        if len(choruses) > 2:
            plan.pop(choruses[-2])
            continue
        verses = [i for i, (t, _) in enumerate(plan) if t == "Verse"]
        if len(verses) > 1:
            plan.pop(rng.choice(verses[1:]))
            continue
        break
    return plan


def _render(plan: list[tuple[str, list[str]]]) -> str:
    out, n = [], 0
    for tag, lines in plan:
        if tag == "Verse":
            n += 1
            tag = f"Verse {n}"
        out.append(f"[{tag}]\n" + "\n".join(lines))
    return "\n\n".join(out)
