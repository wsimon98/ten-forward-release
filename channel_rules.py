"""channel_rules.py - what makes a song belong to ITS channel.

The writer used to get a channel's description as "Sound of the station (do not use these words literally)" in the middle of a long
prompt, the theme as one line, and one fixed example verse for every channel on the dial. So songs drifted to whatever the model likes
to write. This module turns a channel's row into one binding block (rules), adds the owner's custom topics, words and themes, and picks
a few of the channel's own songs as examples of its voice.

Custom entries (stations.custom_topics / custom_words / custom_themes, JSON lists):
  topics  what a song can be about: each is a theme in the channel's rotation, next to the built-in ones
  words   words or phrases that should be sung: a couple are handed to each song and checked for afterwards
  themes  a thread that runs through the writing whatever the song is about: one per song, in turn
"""
from __future__ import annotations

import logging
import random
import re
from pathlib import Path
from typing import Any

LOG = logging.getLogger("tenforward.channel")
FIELDS = ("custom_topics", "custom_words", "custom_themes")
MAX_ITEMS, MAX_LEN = 60, 160
WORDS_PER_SONG = 2
EXAMPLES_PER_SONG = 2

# This block makes the model follow a channel's rules hard. It is not used to push a writer toward slurs or mocking people for their
# race: a channel whose rules ask for that is written the way it was before this module, and slurs are never handed on as examples or words.
_DEMEANS = re.compile(r"\b(slurs?|racis[mt]\w*|racial(?:ly)?)\b", re.I)
_SLUR = re.compile(r"\b(n[i1]gg[e3]r\w*|sp[i1]cs?|ch[i1]nks?|k[i1]kes?|wetbacks?|gooks?|beaners?|towelheads?|ragheads?|redskins?|darkies|darky|jigaboos?|japs?)\b", re.I)


def clean_list(raw: Any) -> list[str]:
    """What the editor or the API sent (a list, or text with one entry per line / commas) as a tidy list."""
    items = re.split(r"[\n,;]", raw) if isinstance(raw, str) else list(raw or [])
    out, seen = [], set()
    for x in items:
        t = " ".join(str(x or "").replace("{", "(").replace("}", ")").split())[:MAX_LEN]
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:MAX_ITEMS]


def _list(station: dict[str, Any] | None, field: str) -> list[str]:
    v = (station or {}).get(field)
    return [x for x in clean_list(v) if not _SLUR.search(x)] if v else []


def topics(station) -> list[str]:
    return _list(station, "custom_topics")


def words(station) -> list[str]:
    return _list(station, "custom_words")


def threads(station) -> list[str]:
    return _list(station, "custom_themes")


def binds(station: dict[str, Any] | None) -> bool:
    st = station or {}
    text = " ".join(str(st.get(k) or "") for k in ("description", "mood", "themes") + FIELDS)
    return not (_DEMEANS.search(text) or _SLUR.search(text))


def pick(db, station: dict[str, Any]) -> dict[str, Any]:
    """This song's custom words and running theme, in turn, so every entry gets used before one comes back."""
    out: dict[str, Any] = {"words": [], "thread": ""}
    for key, pool, n in (("words", words(station), WORDS_PER_SONG), ("thread", threads(station), 1)):
        if not pool:
            continue
        name = f"custom_used:{key}:{station['id']}"
        used = [u for u in (db.setting(name, []) or []) if u in pool]
        fresh = [p for p in pool if p not in used]
        random.shuffle(fresh)
        got = (fresh + used)[:n]                       # `used` is oldest first
        db.set_setting(name, [u for u in used if u not in got] + got)
        out[key] = got if key == "words" else got[0]
    return out


def block(station: dict[str, Any], mood: str = "", picks: dict[str, Any] | None = None, about: str = "", real_chorus: bool = False) -> str:
    """The channel's rules as one block. '' for a channel this must not push (binds). `mood` is the mood as prepared for this song."""
    if not binds(station):
        return ""
    import themes
    picks = picks or {}
    desc = str(station.get("description") or station.get("name") or "").strip()
    rows = [f"- What this channel is: {desc}"]
    if mood or station.get("mood"):
        rows.append(f"- Its attitude, in every song (shown, never said): {mood or station.get('mood')}")
    if real_chorus:
        rows.append("- What this song is about is set by the real chorus. The channel decides the voice, the attitude and the kind of detail.")
    else:
        if station.get("themes") or topics(station):
            names = [t["name"] for t in themes.allowed_themes(station)]
            rows.append("- What its songs are about: " + "; ".join(names[:30]))
        if about:
            rows.append(f"- This song: {about}")
    bans = [b for b in themes.banned_list(station) if b not in themes.DEFAULT_BANNED]
    if bans:
        rows.append("- Never on this channel: " + ", ".join(bans))
    if picks.get("thread"):
        rows.append(f"- A theme that runs through the writing here; let it show in what happens: {picks['thread']}")
    if picks.get("words"):
        rows.append("- Sing these words, each at least once, inside a line that would make sense without them being asked for: "
                    + "; ".join(f'"{w}"' for w in picks["words"]))
    return ("THIS CHANNEL'S RULES. They are binding: the people, the situation, the attitude and the words of this song all fit them, and "
            "a line that could sit on any other channel is made to belong here. Artists named below only say what lane this is; never name "
            "them, and never sing a rule back.\n" + "\n".join(rows))


# --------------------------------------------------------------------------- the channel's own songs as examples
def _verses(lyrics: str) -> str:
    """The first two verses of a song: enough to hear its voice. Not the chorus: shown one, the local model sang it back word for word."""
    out, seen = [], set()
    for name, body in re.findall(r"\[([^\]]+)\][ \t]*\n(.*?)(?=\n\s*\[|\Z)", lyrics or "", re.S):
        kind = re.sub(r"[^a-z]", "", name.lower())
        lines = [l.strip() for l in body.splitlines() if l.strip()][:8]
        if kind == "verse" and body.strip() not in seen and len(lines) >= 2:
            seen.add(body.strip())
            out.append(f"[{name.strip()}]\n" + "\n".join(lines))
        if len(out) >= 2:
            break
    return "\n".join(out)


def examples(db, station: dict[str, Any], style: str = "", about: str = "", n: int = EXAMPLES_PER_SONG) -> list[str]:
    """What the writer is shown: verses from the owner's own songs of this kind (guide.songs), then the channel's own."""
    if not binds(station) or station.get("instrumental"):
        return []
    import guide
    import llm
    mine = []
    if llm.writer_of(station) == "plain" and not llm.RAP_GENRE.search(style or ""):
        about = " ".join([about, str(station.get("description") or "")]) if about else str(station.get("description") or "")
        outside = llm.current_model() != "local"
        mine = guide.songs(style, about, 3 if outside else 2, clean=not station.get("explicit"), private=outside)
        n = n if outside else 1
    return mine + _channel_songs(db, station, n)


def _channel_songs(db, station: dict[str, Any], n: int = EXAMPLES_PER_SONG) -> list[str]:
    """A few of the channel's own songs, best evidence first: the owner's own words (a lyric file he put in the folder, or a song made
    from his lyrics on this channel), then hearted songs the writer made, if their verses hold up. Files the writer saved itself are not
    examples: feeding it its own leftovers is how a channel repeats itself."""
    import llm
    import radio
    own, loved, seen = [], [], set()

    def add(to: list, text: str, style: str | None = None) -> None:
        """`style` given = a song the writer made: it is ranked by how well its verses hold up (rap and worship have their own shapes)."""
        text = radio._strip_meta(text or "")
        v = _verses(text)
        key = llm._line_key(v)[:120]
        if len(v.splitlines()) < 6 or key in seen or _SLUR.search(text):
            return
        if style is None:
            to.append(v)
        else:
            free = bool(llm.RAP_GENRE.search(style)) or llm.writer_of(station) == "worship"
            weak = (0 if free else sum(len(f["why"]) for f in llm.verse_faults(text)) + len(llm.vivid_weak_lines(text)))
            if weak > 2 or radio._dirt(text):
                return
            to.append((weak, random.random(), v))
        seen.add(key)
    try:
        folder = Path(radio.LYRICS_ROOT) / (station.get("lyrics_folder") or station["id"])
        for p in sorted(folder.glob("*.txt")) + sorted(folder.glob("*.md")) if folder.exists() else []:
            raw = p.read_text(encoding="utf-8-sig", errors="replace")
            if not re.search(r"^<!-- (theme|idea|singer|style):", raw, re.M):      # the planner's own header: a file it wrote
                add(own, radio.read_lyrics_file(p)[1])
        rows = db.query("songs", "station_id=? AND cover_of IS NULL AND lyrics IS NOT NULL AND (topic='your own lyrics' OR liked=1)", (station["id"],), limit=120)
        for s in rows:
            if s.get("topic") == "your own lyrics":
                add(own, s["lyrics"])
            elif not s.get("instrumental"):
                add(loved, s["lyrics"], s.get("style") or "")
    except Exception:
        LOG.warning("channel: could not read example songs for %s", station.get("id"), exc_info=True)
    if llm.standin() == "on":
        own = []                                       # Claude is only standing in here: the owner's own words stay in the house
    random.shuffle(own)
    # next to the owner's own words only a hearted song with sound verses; on a channel without any, its best few will do
    best = [v for weak, _, v in sorted(loved)[:6] if not own or weak == 0]
    random.shuffle(best)
    return (own + best)[:n]


def voice(songs: list[str]) -> str:
    if not songs:
        return ""
    return ("THE VOICE OF THIS CHANNEL. These are songs the owner wrote or picked for it. Learn from them how a verse is built, how long the "
            "lines are, how plainly it talks and how it rhymes. They are examples of style: use none of their lines, pictures, names or "
            "stories.\n\n" + "\n---\n".join(songs))


def copied(lyrics: str, songs: list[str]) -> list[str]:
    """Lines of the new song that are really lines of an example."""
    import llm
    theirs = {llm._line_key(l) for s in songs for l in s.splitlines() if not l.startswith("[") and len(l.split()) >= 4}
    return [l.strip() for l in (lyrics or "").splitlines() if llm._line_key(l) in theirs and len(l.split()) >= 4]


def missing(lyrics: str, wanted: list[str]) -> list[str]:
    flat = " " + re.sub(r"[^a-z0-9' ]+", " ", (lyrics or "").lower()) + " "
    flat = re.sub(r"\s+", " ", flat)

    def there(w: str) -> bool:
        k = " ".join(re.sub(r"[^a-z0-9' ]+", " ", w.lower()).split())
        return not k or re.search(rf"(?<![a-z0-9']){re.escape(k)}(?:s|es|'s)?(?![a-z0-9])", flat) is not None
    return [w for w in wanted or [] if not there(w)]


def settle(lyrics: str, station: dict[str, Any], picks: dict[str, Any], songs: list[str], style: str, writer: str, verses_only: bool = False) -> str:
    """After the song is written: the custom words that did not make it in, and any line taken from an example, in one rewrite."""
    import llm
    gone, taken = missing(lyrics, picks.get("words") or []), copied(lyrics, songs)
    if not gone and not taken:
        return lyrics
    ask = []
    if gone:
        ask.append("These words have to be sung and are not in the song yet: " + "; ".join(f'"{w}"' for w in gone) + ". Work each into one "
                   + ("verse or bridge" if verses_only else "verse") + " line where it makes sense, by rewriting that line.")
    if taken:
        ask.append("These lines belong to another song; say something else in their place: " + " | ".join(taken[:6]))
    better = llm.rewrite_lines(lyrics, " ".join(ask) + " Everything else stays word for word.", style, writer=writer)
    if len(missing(better, gone)) + len(copied(better, songs)) < len(gone) + len(taken):
        left = missing(better, gone)
        LOG.info("channel: %s got its words in (%s)%s", station.get("id"), ", ".join(gone) or "copied lines replaced", f"; still missing: {left}" if left else "")
        return better
    LOG.info("channel: %s could not place %s", station.get("id"), gone or taken)
    return lyrics


def off_channel(station: dict[str, Any], idea: str, channel_block: str) -> str:
    """'' when the invented story belongs on this channel, else one sentence on what to change. One short question to the local model."""
    if not channel_block or not (idea or "").strip():
        return ""
    import json
    import llm
    system = ("You check one thing: does this song idea belong on this radio channel? It must fit what the channel is, its attitude and what its "
              'songs are about. A story that would fit any channel does not. Answer with JSON only: {"fits": true} or {"fits": false, '
              '"fix": "one sentence: what kind of story it should be instead"}.')
    try:
        raw = llm.helper_chat([{"role": "system", "content": system}, {"role": "user", "content": channel_block + "\n\nThe idea:\n" + idea}], max_tokens=120, temperature=0.1, timeout=30)
        m = re.search(r"\{.*\}", raw or "", re.S)
        data = json.loads(m.group(0)) if m else {}
        if data.get("fits") is False:
            return str(data.get("fix") or "Tell a story this channel would tell.").strip()[:300]
    except Exception as e:
        LOG.info("channel: could not check an idea for %s (%s)", station.get("id"), e)
    return ""
