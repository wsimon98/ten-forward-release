"""covers.py — the channel sings somebody else's song, in its own sound.

The idea: the radio is private, nothing is published and most of it is swept in a few days, so now and
then a channel can just cover a real song. Two shapes:

  * a straight cover — the real words, cut into sections and trimmed to fit the channel's song length, sung
    in the channel's own style (a bedroom-pop song can come out as a porch waltz);
  * an interpolation — the real chorus is kept and the writer writes new verses around it. On a channel the
    verses are written under that channel's rules, the same ones its own songs get (radio.interpolation_writer);
    without one, under the plain lyric rules (plain_writer). Either way the chorus is put back word for word
    afterwards, and a verse line lifted from the original is sent back once.

Both are off unless the owner sets a covers share on a channel AND the outside lyric source is switched on.
A cover is tagged as one, carries who wrote it, is never written into a lyrics folder, and is kept out of the
repetition memory: a cover is not this radio's own habit.
"""
from __future__ import annotations

import logging
import random
import re
import time
from typing import Any

from . import features, lrclib

LOG = logging.getLogger("tenforward.lyric_intel.covers")

SECONDS_PER_LINE = 4.6      # measured from this radio's own finished songs, rounded up so a cover is not clipped
MIN_LINES = 12
JUNK = re.compile(r"^\s*[\[(]?\s*(verse|chorus|hook|bridge|intro|outro|pre.?chorus|refrain|instrumental|solo)[^\]\)]*[\])]?\s*:?\s*$", re.I)
CREDIT = re.compile(r"(lyrics?\s*(by|:)|written by|produced by|\bfeat\.?\b|\bft\.?\b|copyright|all rights reserved|©)", re.I)
TAG = re.compile(r"^\s*\[(.+?)\]\s*$")
CHORUS_TAG = re.compile(r"^(?:final |last )?(?:chorus|hook|refrain)\b", re.I)
PLAIN_PERSPECTIVE = ("First person throughout. The verses are about the same people the chorus sings to or about, "
                     "with the same he, she or you.")


def clean_title(track: str, artist: str) -> str:
    """lrclib often stores the title as 'Artist - Title' or with file junk ('11 - Take Me Under.flac/Three Days Grace - ...',
    'Backstreet_Boys_01__The_Call', 'Earlybird [Eagles, 1972]', 'Bury My Bones (Paused)'); the channel only wants the title."""
    t = (track or "a song").strip()
    a = (artist or "").strip()
    t = re.sub(r"\.(flac|mp3|wav|m4a|ogg)\b", "", t, flags=re.I)
    head = t.split("/")[0]
    if "/" in t and re.match(r"\s*\d", head) and "(" not in head:
        # a file path starts with its track number; "Thugz Mansion (2Pac Original/Acoustic)" is not one (it became "Acoustic)")
        t = t.split("/")[-1].strip()                       # '11 - Take Me Under.flac/Three Days Grace - X' -> the tail
    if "_" in t and " " not in t:
        t = t.replace("_", " ")
    t = re.sub(r"^\s*(0\d|\d{1,3}\s*[-.)])\s*(?=\D)", "", t)          # '09- Android', '11 - Take Me Under', '01 The Call'
    if a:
        la = a.lower().replace("*", "").strip()
        if t.lower().startswith(a.lower()):
            t = t[len(a):].lstrip(" -\u2013\u2014:\u00b7|").strip() or t
        words_a = set(re.findall(r"[a-z0-9]+", la)) - {"the", "and", "band"}
        parts = [p.strip() for p in re.split(r"\s+[-\u2013\u2014]\s+", t) if p.strip()]
        if len(parts) == 2 and words_a:
            def share(s: str) -> float:
                w = set(re.findall(r"[a-z0-9]+", s.lower()))
                return len(w & words_a) / max(1, len(w))
            if share(parts[1]) >= 0.5:
                t = parts[0]
            elif share(parts[0]) >= 0.5:
                t = parts[1]
        tail = re.sub(r"[^a-z0-9]", "", la)
        flat = re.sub(r"[^a-z0-9]", "", t.lower())
        if tail and len(tail) >= 4 and flat.endswith(tail) and len(flat) > len(tail) + 3:
            # the artist glued to the end of the title ('For the Girl Who Has Everythin*NSYNC')
            cut = t.lower().rfind(la[:3]) if la[:3] in t.lower() else -1
            t = re.sub(r"[\s*]*" + re.escape(a.replace("*", "")) + r"$", "", t, flags=re.I).strip(" *-") or t
    for _ in range(3):
        t = re.sub(r"\s*\[[^\]]*\]\s*$", "", t).strip()                  # '[Eagles, 1972]', '[bonus track]'
    t = re.sub(r"^\s*(0\d|\d{1,3}\s*[-.)])\s*(?=\D)", "", t)                 # a track number left once the artist was cut off
    # "(Official Video)", "[Official Lyric Video]", "(Audio)", "(Remastered 2011)" - any bracket that STARTS with
    # one of these words, however it goes on. The old pattern only matched a bare "(Official)" or "(Video)", so a
    # song reached the radio as "Last Train Home (Official Video) (cover)". Looped: some titles carry two.
    junk = re.compile(r"\s*[\(\[]\s*(official|audio|video|lyrics?|visuali[sz]er|hd|4k|remaster(ed)?|original mix|paused|acapella|a cappella|bonus track|demo|radio edit|explicit|clean)\b[^\)\]]*[\)\]]\s*$", re.I)
    mixes = re.compile(r"\s*[\(\[][^\)\]]*\b(mix|remix|version)\s*[\)\]]\s*$", re.I)
    prev = None
    while prev != t:
        prev, t = t, mixes.sub("", junk.sub("", t)).strip()
    t = re.sub(r"\s{2,}", " ", t).strip(" -")
    return t or "a song"


def clean_plain(plain: str) -> list[list[str]]:
    """The real lyric text as stanzas of lines, with the source's own section words and credits dropped.
    Text that arrives as one unbroken block is cut into four-line stanzas so it can still be shaped."""
    stanzas: list[list[str]] = []
    buf: list[str] = []
    for raw in (plain or "").splitlines():
        line = raw.strip()
        if not line:
            if buf:
                stanzas.append(buf)
                buf = []
            continue
        if JUNK.match(line) or CREDIT.search(line):
            continue
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            buf.append(line[:1].upper() + line[1:])
    if buf:
        stanzas.append(buf)
    stanzas = [s for s in stanzas if s]
    if len(stanzas) == 1 and len(stanzas[0]) >= 8:
        flat = stanzas[0]
        stanzas = [flat[i:i + 4] for i in range(0, len(flat), 4)]
    return stanzas


def tag_sections(stanzas: list[list[str]]) -> list[tuple[str, list[str]]]:
    """Work out which stanza is the chorus by which one comes back, and label the rest in order."""
    keys = [" | ".join(l.lower() for l in s) for s in stanzas]
    counts: dict[str, int] = {}
    for k in keys:
        counts[k] = counts.get(k, 0) + 1
    chorus_key = None
    repeated = [(k, c) for k, c in counts.items() if c >= 2]
    if repeated:
        chorus_key = max(repeated, key=lambda x: (x[1], len(x[0])))[0]
    out: list[tuple[str, list[str]]] = []
    verse_n = 0
    chorus_seen = 0
    for k, s in zip(keys, stanzas):
        if chorus_key and k == chorus_key:
            chorus_seen += 1
            out.append(("Chorus", s))
        elif len(out) and out[-1][0] == "Chorus" and chorus_seen >= 2 and len(s) <= 4 and verse_n >= 2:
            out.append(("Bridge", s))
        else:
            verse_n += 1
            out.append((f"Verse {verse_n}", s))
    if chorus_key is None and len(out) >= 3:
        # nothing repeats: make the shortest middle stanza the chorus so the song still has a centre
        mid = min(range(1, len(out) - 1), key=lambda i: len(out[i][1]))
        out[mid] = ("Chorus", out[mid][1])
    return out


def arrange(secs: list[tuple[str, list[str]]], duration_s: float) -> list[tuple[str, list[str]]]:
    """Build a song this radio can actually sing out of whatever shape the source came in.

    Real lyric text is ragged: nine stanzas and no chorus, or one block with no breaks at all. So instead of
    trimming the source's own running order, the parts are taken out and a plain song is put together from
    them — verse, chorus, verse, chorus, and a bridge and a last chorus when the channel's song length has
    room. Verses come out numbered in order, which is what the section tags have to be for YuE2."""
    budget = max(MIN_LINES, int(float(duration_s or 180) / SECONDS_PER_LINE))
    chorus: list[str] = []
    verses: list[list[str]] = []
    bridge: list[str] = []
    seen: set[str] = set()
    for tag, lines in secs:
        if not lines:
            continue
        key = " | ".join(l.lower() for l in lines)
        if tag == "Chorus" and not chorus:
            chorus = lines[:6]
            seen.add(key)
            continue
        if key in seen:
            continue
        seen.add(key)
        if tag == "Bridge" and not bridge:
            bridge = lines[:4]
        else:
            verses.append(lines[:8])
    if not verses:
        return []
    if not chorus:
        chorus = verses.pop(len(verses) // 2)[:6] if len(verses) > 1 else verses[0][:4]
    if not bridge and len(verses) > 2:
        bridge = verses.pop(2)[:4]

    out: list[tuple[str, list[str]]] = [("Verse 1", verses[0]), ("Chorus", chorus)]
    if len(verses) > 1:
        out.append(("Verse 2", verses[1]))
        out.append(("Chorus", chorus))

    def total(rows):
        return sum(len(l) for _, l in rows)

    if bridge and total(out) + len(bridge) + len(chorus) <= budget:
        out.append(("Bridge", bridge))
        out.append(("Chorus", chorus))
    # over the channel's song length: drop the tail, then shorten the longest verse rather than lose the song
    while total(out) > budget and len(out) > 2:
        out.pop()
    while total(out) > budget:
        i = max(range(len(out)), key=lambda i: len(out[i][1]))
        if len(out[i][1]) <= 4:
            break
        out[i] = (out[i][0], out[i][1][:-2])
    return out


# --------------------------------------------------------------------------- the whole song (1.9.1)
WHOLE_VERSE_LINES = 8       # YuE2 sings a section in one go; a 16-bar rap verse is cut into two numbered verses of 8
WHOLE_CHORUS_LINES = 12     # a hook that really comes back is kept whole up to this; longer, or never repeated, it is verse
WHOLE_CHORUS_MAX = 3        # a hook that comes back six times is sung three times, then the last time round: four in all
WHOLE_MAX_LINES = 110       # past this the song would not fit the engine's longest take; the last verses are what give way


def _chunks(lines: list[str], size: int) -> list[list[str]]:
    """Split into the fewest pieces of at most `size` lines, as even as possible (no one-line tail)."""
    n = -(-len(lines) // size)
    base, extra = divmod(len(lines), n)
    out, i = [], 0
    for k in range(n):
        take = base + (1 if k < extra else 0)
        out.append(lines[i:i + take])
        i += take
    return out


def arrange_whole(stanzas: list[list[str]], max_lines: int = WHOLE_MAX_LINES) -> list[tuple[str, list[str]]]:
    """The song as it was, in its own running order: every verse, the hook where it comes back, the bridge.

    arrange() keeps two verses of eight lines and a short hook, which is a fine 3-minute radio song and a third of a
    rap record (a 16-bar verse loses half its bars, the third verse is gone). Here nothing is dropped except
    word-for-word repeats of a verse, the hook past WHOLE_CHORUS_MAX times, and, only when the song is longer than
    the engine can take, the last verses. Long stanzas are cut into numbered sections the engine can sing."""
    merged = tag_sections(stanzas)
    out: list[tuple[str, list[str]]] = []
    seen: set[str] = set()
    hooks = 0
    n_hooks = sum(1 for t, _ in merged if t == "Chorus")
    # tag_sections names a stanza "Chorus" even when nothing comes back (the shortest middle one), and a stanza that
    # comes back but is longer than a hook is a verse that repeats. Neither may be cut: they are plain verse.
    real_hook = n_hooks >= 2 and all(len(l) <= WHOLE_CHORUS_LINES for t, l in merged if t == "Chorus")
    run: list[str] = []

    def flush():
        # stanzas that follow each other without a hook between them are one run of verse: cut into even pieces
        nonlocal run
        if run:
            out.extend(("Verse", part) for part in _chunks(run, WHOLE_VERSE_LINES))
        run = []

    for tag, lines in merged:
        key = " | ".join(l.lower() for l in lines)
        if tag == "Chorus" and real_hook:
            hooks += 1
            if hooks > WHOLE_CHORUS_MAX and hooks != n_hooks:
                continue          # the middle ones give way; the last time round always stays
            flush()
            out.append(("Chorus", lines))
            continue
        if key in seen:
            continue
        seen.add(key)
        run += lines
    flush()
    # a short bridge after the second hook keeps its name; everything else is a numbered verse
    def total(rows):
        return sum(len(l) for _, l in rows)
    while total(out) > max_lines:
        # give way from the end: the last verse that is not the final hook
        idx = [i for i, (t, _) in enumerate(out) if t == "Verse"]
        if len(idx) <= 2:
            break
        out.pop(idx[-1])
    # drop two hooks in a row (a verse that was dropped between them)
    clean: list[tuple[str, list[str]]] = []
    for tag, lines in out:
        if clean and tag == "Chorus" and clean[-1][0] == "Chorus":
            continue
        clean.append((tag, lines))
    n = 0
    final: list[tuple[str, list[str]]] = []
    for tag, lines in clean:
        if tag == "Verse":
            n += 1
            final.append((f"Verse {n}", lines))
        else:
            final.append((tag, lines))
    return final


def render(secs: list[tuple[str, list[str]]]) -> str:
    out = []
    for tag, lines in secs:
        out.append(f"[{tag}]")
        out.extend(lines)
        out.append("")
    return "\n".join(out).strip()


def hook_of(secs: list[tuple[str, list[str]]]) -> list[str]:
    for tag, lines in secs:
        if tag == "Chorus":
            return lines[:6] if len(lines) <= 6 else lines[:4]
    return []


# --------------------------------------------------------------------------- interpolation: the chorus stays
def sections(text: str) -> list[tuple[str, list[str]]]:
    """Written lyrics as (tag, lines). Lines before the first tag count as Verse 1."""
    out: list[tuple[str, list[str]]] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = TAG.match(line)
        if m:
            out.append((m.group(1).strip(), []))
            continue
        if not out:
            out.append(("Verse 1", []))
        out[-1][1].append(line)
    return out


def is_chorus(tag: str) -> bool:
    return bool(CHORUS_TAG.match(tag or ""))


def _pull_inline_chorus(secs: list[tuple[str, list[str]]], hook: list[str]) -> list[tuple[str, list[str]]]:
    """A rap writer often sings the hook at the bottom of a verse instead of giving it its own section, so the verse
    runs long and the hook is never tagged. Those lines come out of the verse and become the chorus after it."""
    theirs = {_plain(h) for h in hook}
    tag = next((t for t, _ in secs if is_chorus(t)), "Chorus")
    out: list[tuple[str, list[str]]] = []
    for i, (t, lines) in enumerate(secs):
        if is_chorus(t) or not t.lower().startswith(("verse", "bridge", "pre")):
            out.append((t, lines))
            continue
        own = [l for l in lines if _plain(l) not in theirs]
        if len(lines) - len(own) < 2:
            out.append((t, lines))
            continue
        out.append((t, own))
        if not (i + 1 < len(secs) and is_chorus(secs[i + 1][0])):
            out.append((tag, list(hook)))
    return out


def keep_chorus(text: str, hook: list[str]) -> str | None:
    """Every chorus in a draft becomes the real chorus, word for word. None when the draft has no chorus to put
    it in, or did not write at least two verses of its own (the point of the thing)."""
    secs = _pull_inline_chorus(sections(text), hook)
    if not any(is_chorus(t) for t, _ in secs):
        return None
    if sum(1 for t, l in secs if t.lower().startswith("verse") and len(l) >= 2) < 2:
        return None
    return render([(t, list(hook) if is_chorus(t) else l) for t, l in secs])


def without_chorus(text: str) -> str:
    """The draft with its choruses taken out, so a review only ever touches the new lines."""
    return render([(t, l) for t, l in sections(text) if not is_chorus(t)])


def with_chorus(layout: str, verses: str, hook: list[str]) -> str | None:
    """Put the real chorus back between reviewed verses. None when the review changed the shape."""
    lay = sections(layout)
    new = sections(verses)
    if len(new) != sum(1 for t, _ in lay if not is_chorus(t)):
        return None
    it = iter(new)
    return render([(t, list(hook)) if is_chorus(t) else (t, next(it)[1]) for t, _ in lay])


def _plain(line: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (line or "").lower().replace("'", "")).split())


def copied(text: str, original: list[str], hook: list[str]) -> list[str]:
    """New lines that are really lines of the original song (outside its chorus)."""
    theirs = {_plain(l) for l in original if len(_plain(l).split()) >= 3} - {_plain(h) for h in hook}
    return [l for t, ls in sections(text) if not is_chorus(t) for l in ls if _plain(l) in theirs]


_ABOUT: dict[str, str] = {}


def around_chorus(hook: list[str], original: list[str], style: str = "", brief: dict[str, Any] | None = None,
                  station_desc: str = "", lyric_block: str = "", tries: int = 2, track: str = "", artist: str = "") -> str | None:
    """New verses and a bridge around a real chorus. The verses are written to what the real song is about (read
    from its own words by llm.song_subject; the writer never sees the lines themselves), checked against it once and
    redone once if they wandered. The chorus is put back word for word whatever the writer did with it, and lines
    lifted from the original are sent back once. None when no draft had verses of its own."""
    import llm
    key = "\n".join(hook) + "|" + str(len(original))
    about = _ABOUT.get(key)
    if about is None:                       # a fresh draft of the same interpolation asks again; read the song once
        about = llm.song_subject(original, hook, track, artist)
        _ABOUT[key] = about
        while len(_ABOUT) > 50:
            _ABOUT.pop(next(iter(_ABOUT)))
    if about:
        LOG.info("covers: '%s' is about: %s", track or "the song", about[:200])
    fix = ""
    first = ""
    for attempt in range(tries):
        try:
            draft = llm.write_around_chorus(hook, style=style, brief=brief, station_desc=station_desc, lyric_block=lyric_block,
                                            about=about, fix=fix)
        except Exception as e:
            LOG.warning("covers: the writer did not answer for an interpolation (%s)", e)
            return None
        text = keep_chorus(draft, hook)
        if not text:
            LOG.info("covers: interpolation draft %d had no chorus or no verses of its own; %s", attempt + 1,
                     "trying again" if attempt + 1 < tries else "giving up")
            continue
        if about and not fix and attempt + 1 < tries:
            first = text
            fix = llm.verses_fit(about, hook, without_chorus(text))
            if fix:
                LOG.info("covers: the verses around '%s' wandered off (%s); writing them again", track or "the chorus", fix)
                continue
        if about and fix:
            # this is the redo after verses that wandered: if they still do not belong to the chorus, there is no interpolation
            again_fix = llm.verses_fit(about, hook, without_chorus(text))
            if again_fix:
                LOG.info("covers: the second set of verses around '%s' still does not fit the chorus (%s); giving it up", track or "the chorus", again_fix)
                return None
        lifted = copied(text, original, hook)
        if lifted:
            swap = ("These lines are copied from the original song. Replace each one with a new line of your own that fits "
                    "the story, and change nothing else:\n" + "\n".join(f"- {l}" for l in lifted))
            again = keep_chorus(llm.rewrite_lines(text, swap, style, writer=str((brief or {}).get("writer") or "plain")), hook)
            if again and len(copied(again, original, hook)) < len(lifted):
                text = again
            LOG.info("covers: interpolation lifted %d line(s) from the original; %d left", len(lifted), len(copied(text, original, hook)))
        if len(features.lyric_lines(text)) >= MIN_LINES:
            return text
    # the redo after a wandering first draft did not come back usable: no interpolation (a first draft that
    # was already judged not to belong to the chorus used to be sent out anyway)
    return None


def tidy_new_lines(text: str, hook: list[str], style: str = "") -> str:
    """With no channel there is no channel review, but the radio-wide worn-out words, the tired rhymes and made-up
    street names still go: one rewrite of the new lines only, kept when it is cleaner."""
    import llm
    from . import novelty

    def found(verses: str) -> tuple[list[str], dict[str, list[str]], list[str]]:
        return (novelty.worn_found(verses), novelty.people_places(verses, True, True, ""), novelty.cliche_rhymes(verses))

    def dirt(f) -> int:
        return len(f[0]) + len(novelty.people_places_flat(f[1])) + len(f[2])

    verses = without_chorus(text)
    before = found(verses)
    if not dirt(before):
        return text
    fix = novelty.focused_instruction(before[0], before[1])
    if before[2]:
        fix = ((fix[:-1] + ". Also, ") if fix else "Change ONLY the lines that contain the things listed below; every other "
               "line stays exactly as it is. ") + "these rhymes are worn out, so end those lines differently: " + ", ".join(before[2]) + "."
    better = llm.rewrite_lines(verses, fix, style)
    if better.strip() == verses.strip() or dirt(found(better)) >= dirt(before):
        return text
    LOG.info("covers: rewrote the new lines that reached for %s", ", ".join(before[0] + novelty.people_places_flat(before[1]) + before[2]))
    return with_chorus(text, better, hook) or text


def _apply_lines(lyrics: str, mapping: dict[str, str]) -> str:
    out = []
    for raw in (lyrics or "").splitlines():
        out.append(mapping.get(raw.strip(), raw))
    return "\n".join(out)


BANNED_SHARE = 0.45     # a song with more than this share of its lines banned is not a song this channel can sing


def scrub(station: dict[str, Any], lyrics: str, style: str = "") -> tuple[str, int] | None:
    """The words of a cover or interpolation made fit for a channel that bans ideas (faith.active): every line that names
    or means a banned thing is rewritten, the rest stay as they are. On a channel that sings Hebrew the line written in its
    place is a real Hebrew line from the bank (hebrew.py); otherwise the worship writer rewrites it. A line that comes back
    twice (a chorus) gets the same replacement. Returns (text, lines changed), or None when the song cannot be cleaned
    (too many of its lines are banned, or something banned is left)."""
    from . import faith, hebrew
    if not faith.active(station):
        return lyrics, 0
    res = faith.check(station, lyrics, cover=True)      # a real song: its subject is not judged, only the banned ideas
    bad = list(dict.fromkeys(res["lines"]))
    if not bad:
        return lyrics, 0
    sung = list(dict.fromkeys(faith.lines_of(lyrics)))
    if len(bad) > BANNED_SHARE * max(1, len(sung)):
        LOG.info("covers: %d of %d lines are banned on %s; the song is skipped", len(bad), len(sung), station.get("id"))
        return None
    if hebrew.sings(station):
        lines = faith.lines_of(lyrics)
        before: dict[str, str] = {}
        for i, l in enumerate(lines):
            if l in bad and i and lines[i - 1] not in bad:
                before.setdefault(l, lines[i - 1])
        mapping = hebrew.replacements(bad, before)
        if len(mapping) < len(bad):
            return None
        text = _apply_lines(lyrics, mapping)
    else:
        text, after = faith.fix(station, lyrics, style, cover=True)
        if not after["ok"]:
            return None
    if faith.hits(text, cover=True):
        return None
    return text, len(bad)


def plain_writer(style: str = ""):
    """Verses around a chorus with no channel behind them: the plain lyric rules and the default content rules."""
    def write(hook: list[str], original: list[str], track: str, artist: str) -> str | None:
        import themes
        brief = {"rules": themes.content_rules({}) + " Swear only if the chorus does.", "perspective": PLAIN_PERSPECTIVE}
        text = around_chorus(hook, original, style, brief=brief, track=track, artist=artist)
        return tidy_new_lines(text, hook, style) if text else None
    return write


# --------------------------------------------------------------------------- picking one
def unused(db, station_id: str, lane: str) -> list[dict[str, Any]]:
    """Cached songs with words kept that this channel has not sung yet."""
    rows = db.query("lrclib_cache", "plain IS NOT NULL AND (lane=? OR lane IS NULL)", (lane,), order="fetched DESC", limit=600)
    if not rows:
        return []
    from .pick import _sung_ids
    sung = _sung_ids(db)     # finished songs and the ones still in the render line
    return [r for r in rows if int(r.get("id") or 0) not in sung]


def fetch_one(db, query: str, lane: str = "search") -> dict[str, Any] | None:
    """Look a song up on demand and keep its words (used by the search box in Create)."""
    from . import corpus
    for rec in lrclib.search(q=query)[:10]:
        if corpus.store(db, rec, lane, keep_text=True):
            h = corpus.text_hash((rec.get("plainLyrics") or "").strip())
            rows = db.query("lrclib_cache", "text_hash=?", (h,), order="fetched DESC", limit=1)
            if rows:
                return rows[0]
    return None


def plan(db, station: dict[str, Any], style: str, duration_s: float, row: dict[str, Any] | None = None,
         interpolate: bool | None = None, rng: random.Random | None = None, writer=None,
         fallback: bool = True, whole: bool | None = None) -> dict[str, Any] | None:
    """Turn a cached real song into something the channel can sing. Returns None when there is nothing to sing.
    `writer(hook, original_lines, track, artist)` writes the verses of an interpolation (plain_writer when not
    given). With `fallback` off, an interpolation whose verses did not get written returns None instead of
    quietly becoming a straight cover: somebody asked for new verses.
    `whole` (default: the channel's own "Sing the whole song" setting) keeps every verse in the real running order
    instead of the radio-length cut (arrange_whole)."""
    from . import corpus, pick
    rng = rng or random
    if row is None:
        if pick.active(station):
            # the owner told this channel what to cover (artists, a genre, years): only those, never its own lane
            pool = pick.unused(db, station)
            pick.ensure(db, station)          # not read yet, or nearly sung out: read it (again) in the background
        else:
            pool = unused(db, station["id"], corpus.lane_of(station))
        row = rng.choice(pool) if pool else None
        if row and str(station.get("writer") or "").lower() == "worship":
            # a worship channel only covers songs that are about God at all (a love song with one "Lord" in it is not)
            from . import faith
            tries = rng.sample(pool, min(len(pool), 40))
            row = next((r for r in tries if faith.worship_fit(r.get("plain") or "")), None)
    if not row or not row.get("plain"):
        return None
    stanzas = clean_plain(row["plain"])
    if sum(len(s) for s in stanzas) < MIN_LINES:
        return None
    secs = tag_sections(stanzas)
    if interpolate is None:
        interpolate = rng.random() < 0.35
    artist = row.get("artist") or "unknown"
    track = clean_title(row.get("track") or "a song", artist)
    if interpolate:
        hook = hook_of(secs)
        # a "chorus" that is really a rap verse (long lines) or a garbled stanza gives verses that cannot lead into it
        if len(hook) >= 2 and max(len(l.split()) for l in hook) <= 14:
            original = [l for s in stanzas for l in s]
            written = (writer or plain_writer(style))(hook, original, track, artist)
            if written:
                return interpolation_plan(row, written)
        if not fallback:
            return None
    if whole is None:
        whole = bool(int(station.get("cover_whole") or 0))
    secs = arrange_whole(stanzas) if whole else arrange(secs, duration_s)
    if not secs:
        return None
    lyrics = render(secs)
    if len(features.lyric_lines(lyrics)) < MIN_LINES:
        return None
    out = {"title": f"{track} (cover)", "lyrics": lyrics, "topic": f"a cover of '{track}' by {artist}",
           "cover_of": {"id": row.get("id"), "track": track, "artist": artist, "kind": "cover"}}
    from . import faith
    if faith.active(station):
        # the Karaite rewrite, built in: lines naming Jesus, the Lamb, the cross ... are sung as the God of Israel (real Hebrew on
        # a channel that sings it); a cover with nothing to change stays a cover, a changed one is an interpolation
        clean = scrub(station, lyrics, style)
        if clean is None:
            return None
        if clean[1]:
            out.update({"title": f"{track} (interpolation)", "lyrics": clean[0],
                        "topic": f"built around '{track}' by {artist}, the lines about a banned idea sung as the God of Israel",
                        "cover_of": {"id": row.get("id"), "track": track, "artist": artist, "kind": "interpolation", "rewrote": clean[1]}})
    if whole:
        out["whole"] = True
    return out


def interpolation_plan(row: dict[str, Any], lyrics: str) -> dict[str, Any]:
    """An interpolation of this cached song with these words (written just now, or read and passed back by the owner)."""
    artist = row.get("artist") or "unknown"
    track = clean_title(row.get("track") or "a song", artist)
    return {"title": f"{track} (interpolation)", "lyrics": lyrics, "topic": f"built around the hook of '{track}' by {artist}",
            "cover_of": {"id": row.get("id"), "track": track, "artist": artist, "kind": "interpolation"}}


def rolled(station: dict[str, Any], chance: float, rng: random.Random | None = None) -> bool:
    rng = rng or random
    try:
        c = float(chance or 0)
    except (TypeError, ValueError):
        c = 0.0
    return c > 0 and rng.random() < min(1.0, c)


def recent(db, limit: int = 50) -> list[dict[str, Any]]:
    out = []
    for s in db.query("songs", "cover_of IS NOT NULL", limit=limit):
        c = s.get("cover_of") or {}
        out.append({"song_id": s["id"], "title": s.get("title"), "station_id": s.get("station_id"),
                    "created": s.get("created"), **(c if isinstance(c, dict) else {})})
    return out


def touch(db) -> float:
    return time.time()
