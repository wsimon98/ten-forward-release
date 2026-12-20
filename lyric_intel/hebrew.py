"""hebrew.py - the Hebrew a channel sings: only from a checked bank of real Tanakh lines.

The lyric model invents meanings for Hebrew words ("Hee-neh-nee" came out as "that is good"; "Ho-lah Ho-lah"
means nothing). So on a channel that sings Hebrew (station column `own_language` = hebrew) the model never writes a
word of it:

  * hebrew_bank.json holds the real lines: Hebrew (a word run of a cited verse, Miqra According to the Masorah via
    Sefaria), the same pointed, the phonetic singing spelling YuE2 can sing (derived from the pointed text by rule,
    then read through by hand), the English meaning, the verse, tags, syllables. tools/check_hebrew_bank.py re-checks
    every line against the verse text.
  * the model only PICKS and ORDERS bank lines by number to fit a song's meaning and a line's syllable budget;
  * every Hebrew-looking line in a lyric is checked against the bank before the song is rendered (check_text); a
    line that is not from the bank is swapped for the nearest bank line (enforce).

Divine names, as the channel allows: Adonai (sung Ah-doh-nai, or Yeh-ho-vah for the Name), Elohim, El Shaddai.
Nothing in the bank names Jesus, Yeshua or the Messiah, and no line uses "salvation" words or the word for spirit.

Also here: proper_title(), the titles of songs carry the usual transliteration (Baruch Adonai, Kadosh, Hineni) while
the sung lyrics keep the phonetic spelling.
"""
from __future__ import annotations

import json
import logging
import random
import re
from pathlib import Path
from typing import Any

LOG = logging.getLogger("tenforward.lyric_intel.hebrew")

BANK_PATH = Path(__file__).with_name("hebrew_bank.json")

_bank: list[dict[str, Any]] | None = None
_by_id: dict[str, dict[str, Any]] = {}
_words: set[str] = set()
_pairs: set[tuple[str, str]] = set()

# spellings the channel's older songs and glossary used, mapped onto the bank's own tokens
ALIASES = {
    "yeh-ho-vah": ["ah-doh-nai"], "yehovah": ["ah-doh-nai"], "yeh-ho-vah.": ["ah-doh-nai"], "adonai": ["ah-doh-nai"],
    "ha-le-lu-yah": ["ha-le-loo", "yah"], "ha-le-loo-yah": ["ha-le-loo", "yah"], "hallelujah": ["ha-le-loo", "yah"],
    "sh-ma": ["she-ma"], "eh-lo-hey-noo": ["eh-lo-hey-noo"], "ein": ["eyn"], "ah-mehn": ["ah-men"],
    "hee-neh-nee": ["hee-ne-nee"], "toh-dah": ["to-da"], "ah-doh-nai": ["ah-doh-nai"],
    "el": ["el"], "sha-dai": ["sha-dai"], "ba-rookh": ["ba-rookh"], "ka-dosh": ["ka-dosh"],
}
_COMMON_ENGLISH = {"am", "an", "or", "me", "he", "be", "to", "so", "no", "go", "do", "of", "on", "in", "it", "is", "as", "at", "by",
                   "my", "up", "us", "we", "ah", "oh", "al", "ad", "am", "et", "od", "ten", "ma", "lo", "hoo", "kol", "sa", "ra", "af",
                   "ha", "he", "hee", "kee", "tov", "yom", "dom", "gam", "gal", "ner", "bal", "bo", "dor", "ez", "oz", "ve", "va"}


_ENGLISH_PARTS = set("""all in on up out so my me go no to by of we he she it the a an and or hand heart well long ever self good bye sing song songs free
deep high low life soul day night fire love light come sun down own one two three half re non pre co un mid old new far near holy over under
heaven sent bound born made give giving take taking own sweet like most all-knowing seeing knowing loving living lasting ending dying blessed
spirit filled hearted minded fold time less ful ly ness ish est er ing ed felt full some ward wise worthy shaped written bearing keeping making working walking talking""".split())


def _english_compound(w: str) -> bool:
    """A hyphenated ordinary English word (hand-in-hand, ever-lasting, heart-felt): not a singing spelling."""
    parts = [p for p in w.split("-") if p]
    return len(parts) >= 2 and all(p in _ENGLISH_PARTS for p in parts)


def _norm_word(w: str) -> str:
    return re.sub(r"[^a-z\-]", "", (w or "").lower().replace("’", "").replace("'", ""))


def _tokens(text: str) -> list[str]:
    """Sung words of a line, aliases resolved to the bank's tokens."""
    out: list[str] = []
    for w in re.split(r"[\s,;:.!?()\"]+", text or ""):
        w = _norm_word(w)
        if not w:
            continue
        out.extend(ALIASES.get(w, [w]))
    return out


def sings(station: dict[str, Any] | None) -> bool:
    """The channel sings the parts it writes in Hebrew (station column own_language)."""
    return str((station or {}).get("own_language") or "").strip().lower() == "hebrew"


def load() -> list[dict[str, Any]]:
    global _bank
    if _bank is None:
        try:
            data = json.loads(BANK_PATH.read_text(encoding="utf-8"))
            _bank = list(data.get("phrases") or [])
        except Exception:
            LOG.exception("hebrew: could not read the phrase bank %s", BANK_PATH)
            _bank = []
        _by_id.clear()
        _words.clear()
        _pairs.clear()
        for e in _bank:
            _by_id[e["id"]] = e
            toks = _tokens(e["phon"])
            e["_toks"] = toks
            _words.update(toks)
            _pairs.update(zip(toks, toks[1:]))
        # the glossary's own pair "ha-le-lu-yah" and a repeated word ("ka-dosh ka-dosh") are inside the bank already
    return _bank


def entry(pid: str) -> dict[str, Any] | None:
    load()
    return _by_id.get(pid)


# --------------------------------------------------------------------------- checking
def hebrew_looking(line: str) -> bool:
    """A line written in the phonetic singing spelling: a hyphenated syllable word, or only bank words (two or more,
    not just short words that are also English)."""
    load()
    s = (line or "").strip()
    if not s or re.match(r"^\[.*\]$", s) or s.startswith(("<!--", "#")):
        return False
    raw = [w for w in (_norm_word(x) for x in re.split(r"[\s,;:.!?()\"]+", s)) if w]
    if not raw:
        return False
    if any("-" in w and not _english_compound(w) for w in raw):
        return True
    toks = _tokens(s)
    return len(toks) >= 2 and all(t in _words for t in toks) and any(t not in _COMMON_ENGLISH for t in toks)


def check_line(line: str) -> str:
    """'' when the line is fine (not Hebrew, or Hebrew built only from the bank); else why it is not."""
    if not hebrew_looking(line):
        return ""
    raw = [w for w in (_norm_word(x) for x in re.split(r"[\s,;:.!?()\"]+", line)) if w]
    # every hyphenated word is a Hebrew word and has to be one of the bank's
    for w in raw:
        if "-" in w and not _english_compound(w) and not all(t in _words for t in ALIASES.get(w, [w])):
            return f"'{w}' is not in the Hebrew bank"
    # a clause that is all Hebrew (no English word in it): each neighbouring pair has to occur in some bank line
    for clause in re.split(r"[,;]", line):
        words = [w for w in (_norm_word(x) for x in re.split(r"[\s.!?()\"]+", clause)) if w]
        if words and any(("-" in w and not _english_compound(w)) or w in _words for w in words) and all(
                (("-" in w) and not _english_compound(w)) or (ALIASES.get(w, [w])[0] in _words) for w in words):
            toks = _tokens(clause)
            for a, b in zip(toks, toks[1:]):
                if a != b and (a, b) not in _pairs:
                    return f"'{a} {b}' is not a run of any bank line"
    return ""


def bad_lines(lyrics: str) -> list[tuple[str, str]]:
    out = []
    for l in (lyrics or "").splitlines():
        why = check_line(l.strip())
        if why:
            out.append((l.strip(), why))
    return out


def valid_text(lyrics: str) -> bool:
    return not bad_lines(lyrics)


# --------------------------------------------------------------------------- rendering a bank line
def render(e: dict[str, Any], rng: random.Random | None = None, name_variant: bool = True) -> str:
    """The line as it is sung: capitalised, Hallelujah in its usual spelling, and now and then the Name as Yeh-ho-vah."""
    rng = rng or random
    p = e["phon"]
    p = re.sub(r"\bha-le-loo yah\b", "ha-le-lu-yah", p)
    p = re.sub(r"\bha-le-loo ", "ha-le-lu ", p) if False else p
    if name_variant and "Ah-doh-nai" in p and rng.random() < 0.3:
        p = p.replace("Ah-doh-nai", "Yeh-ho-vah", 1)
    return p[:1].upper() + p[1:]


def syllables_of_english(line: str) -> int:
    n = 0
    for w in re.findall(r"[A-Za-z']+", line or ""):
        g = re.findall(r"[aeiouy]+", w.lower())
        k = len(g)
        if w.lower().endswith("e") and k > 1 and not w.lower().endswith(("le", "ee")):
            k -= 1
        n += max(1, k)
    return n


def line_syllables(line: str) -> int:
    return len([x for x in re.split(r"[-\s]+", line or "") if re.search(r"[A-Za-z]", x)])


# --------------------------------------------------------------------------- choosing lines (the model picks numbers; it never writes Hebrew)
_TAG_WORDS = {
    "shepherd": ("shepherd", "sheep", "pasture", "flock", "guide", "lead"), "light": ("light", "lamp", "shine", "dark", "star"),
    "strength": ("strength", "strong", "stronger", "power", "mighty", "shield", "fortress", "refuge", "weak", "weary"),
    "rock": ("rock", "solid", "foundation", "stand", "anchor"), "mercy": ("mercy", "kind", "grace", "love", "forgive", "compassion", "gentle"),
    "creation": ("earth", "heaven", "sky", "stars", "sea", "mountain", "hills", "created", "creator", "world"),
    "help": ("help", "rescue", "save", "deliver", "cry", "call"), "peace": ("peace", "rest", "calm", "still", "quiet"),
    "joy": ("joy", "dance", "sing", "glad", "rejoice", "celebrate", "happy", "praise"), "trust": ("trust", "faith", "believe", "fear", "afraid", "hope", "wait"),
    "holy": ("holy", "pure", "sacred", "glory", "worthy"), "king": ("king", "reign", "throne", "kingdom", "lord", "ruler"),
    "forever": ("forever", "always", "never", "eternal", "ever", "generation"), "longing": ("thirst", "long", "seek", "search", "need", "hunger", "come"),
    "bless": ("bless", "blessing", "blessed"), "thanks": ("thank", "grateful", "gratitude"), "name": ("name",),
    "humble": ("heart", "humble", "teach", "clean", "pure", "guide", "way", "lost", "broken"), "love": ("love", "loved", "beloved"),
    "healing": ("heal", "wound", "broken", "tears", "hurt", "pain"), "near": ("near", "close", "with me", "beside"),
    "wonders": ("wonder", "miracle", "amazing", "marvel"), "praise": ("praise", "worship", "hallelujah", "adore"),
    "one": ("one", "alone", "only", "no other"), "torah": ("word", "truth", "teach", "law", "scripture"),
}


def _wanted_tags(text: str) -> dict[str, int]:
    low = (text or "").lower()
    out: dict[str, int] = {}
    for tag, words in _TAG_WORDS.items():
        n = sum(low.count(w) for w in words)
        if n:
            out[tag] = n
    return out


def _overlaps(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """One line sits inside the other (Psalm 23:4 'I fear no evil' inside the longer verse), or it is the same Hebrew."""
    pa, pb = a["phon"].lower(), b["phon"].lower()
    return pa in pb or pb in pa


def _fits(e: dict[str, Any], taken: list[dict[str, Any]]) -> bool:
    return not any(_overlaps(e, t) for t in taken)


def _nearest(e: dict[str, Any] | None, syl: int, taken: list[dict[str, Any]], want: dict[str, int], rng: random.Random) -> dict[str, Any] | None:
    """The best unused bank line for a slot: among the lines about as long as the slot (when there are any), the one whose
    meaning tags match best (the wanted ones, and the replaced line's own); otherwise simply the closest in length."""
    own = set(e["tags"]) if e else set()
    tol = max(3, round(syl * 0.55))
    free = [x for x in load() if _fits(x, taken)]
    near = [x for x in free if abs(x["syl"] - syl) <= tol]
    pool = near or sorted(free, key=lambda x: abs(x["syl"] - syl))[:12]
    best, best_s = None, -1e9
    for x in pool:
        s = 2.0 * sum(min(2, want.get(t, 0)) for t in x["tags"]) + 2.0 * len(own & set(x["tags"])) - abs(x["syl"] - syl) * 0.8 + rng.random() * 2.0
        if s > best_s:
            best, best_s = x, s
    return best


def _fallback_pick(slots: list[dict[str, Any]], about: str, avoid: set[str], rng: random.Random) -> dict[str, list[str]]:
    """No model answer: the nearest bank lines by meaning tags and syllables, never the same line twice."""
    load()
    want = _wanted_tags(about)
    taken = [_by_id[i] for i in avoid if i in _by_id]
    out: dict[str, list[str]] = {}
    for slot in slots:
        ids = []
        for _ in range(slot["lines"]):
            best = _nearest(None, slot["syl"], taken, want, rng)
            if best:
                ids.append(best["id"])
                taken.append(best)
        out[slot["name"]] = ids
    return out


def _bank_listing(max_syl: int = 40) -> str:
    return "\n".join(f"{e['id']} ({e['syl']}) {e['en']}" for e in load() if e["syl"] <= max_syl)


PICK_SYSTEM = ("You choose lines of real Hebrew scripture for a worship song, from a numbered list. You NEVER write Hebrew or any "
               "foreign word yourself: you answer with line numbers only, in singing order. Each line in the list is one real "
               "verse fragment, written as (syllables) its meaning. Pick lines whose meaning answers what the song is about, and "
               "whose syllable count is close to what each section asks. Use a line at most once in the whole song, except that "
               "the bridge may repeat one line. Answer JSON only, section name to a list of line numbers.")


def pick_for_slots(slots: list[dict[str, Any]], about: str, context: str = "", avoid: set[str] | None = None,
                   rng: random.Random | None = None, use_llm: bool = True) -> dict[str, list[str]]:
    """slots: [{name, lines, syl}] -> {name: [bank ids]}. The model picks; anything it gets wrong is replaced by the
    deterministic nearest-line pick, so the result is always bank lines, the right number of them."""
    rng = rng or random
    avoid = set(avoid or ())
    bank = load()
    if not bank:
        return {s["name"]: [] for s in slots}
    chosen: dict[str, list[str]] = {}
    if use_llm:
        try:
            import llm
            ask = "\n".join(f'- "{s["name"]}": {s["lines"]} lines of about {s["syl"]} syllables each' for s in slots)
            user = (f"WHAT THE SONG IS ABOUT: {about or 'praise to the God of Israel'}\n"
                    + (f"{context}\n" if context else "")
                    + f"\nSections to fill:\n{ask}\n\nThe lines you may choose from:\n{_bank_listing()}\n\n"
                      'Answer like {"verse1": ["h012", "h101", ...], "verse2": [...]} using exactly these section names.')
            raw = llm._chat([{"role": "system", "content": PICK_SYSTEM}, {"role": "user", "content": user}],
                            max_tokens=700, temperature=0.6, timeout=120, max_models=2)
            m = re.search(r"\{.*\}", raw or "", re.S)
            data = json.loads(m.group(0)) if m else {}
            seen = set(avoid)
            for s in slots:
                ids = []
                for pid in data.get(s["name"]) or []:
                    pid = str(pid).strip()
                    if pid in _by_id and (pid not in seen or (s["name"] == "bridge" and pid in ids + [x for x in chosen.get("bridge", [])])):
                        ids.append(pid)
                        seen.add(pid)
                chosen[s["name"]] = ids[:s["lines"]]
        except Exception as e:
            LOG.info("hebrew: the model did not pick lines (%s); using the nearest-line pick", e)
            chosen = {}
    # fill whatever is missing or too short with the deterministic pick
    used = set(avoid) | {i for ids in chosen.values() for i in ids}
    need = [{**s, "lines": s["lines"] - len(chosen.get(s["name"], []))} for s in slots if len(chosen.get(s["name"], [])) < s["lines"]]
    if need:
        extra = _fallback_pick(need, about + " " + context, used, rng)
        for s in need:
            chosen[s["name"]] = chosen.get(s["name"], []) + extra.get(s["name"], [])
    want = _wanted_tags(about + " " + context)
    taken: list[dict[str, Any]] = [_by_id[i] for i in avoid if i in _by_id]
    for s in slots:
        chosen.setdefault(s["name"], [])
        tol = max(3, round(s["syl"] * 0.55))
        fixed = []
        for pid in chosen[s["name"]]:
            e = _by_id[pid]
            # a line far from the slot's length (a 17-syllable verse in a 7-syllable song) or one that sits inside a line already
            # chosen is swapped for the nearest line of the same kind
            clash = not _fits(e, taken) and not (s["name"] == "bridge" and e in taken[-3:])
            if abs(e["syl"] - s["syl"]) > tol or clash:
                alt = _nearest(e, s["syl"], taken, want, rng)
                if alt:
                    e = alt
            fixed.append(e["id"])
            taken.append(e)
        chosen[s["name"]] = fixed
    return chosen


def lines_for(ids: list[str], rng: random.Random | None = None) -> list[str]:
    return [render(_by_id[i], rng) for i in ids if i in _by_id]


# --------------------------------------------------------------------------- an interpolation: the new parts are Hebrew
def interpolation_text(hook: list[str], about: str, track: str = "", rng: random.Random | None = None) -> str:
    """The layout of an interpolation whose new verses, bridge and outro are Hebrew bank lines. The real chorus is a
    placeholder here; covers.keep_chorus puts it back word for word."""
    rng = rng or random
    target = max(5, min(14, round(sum(syllables_of_english(l) for l in hook) / max(1, len(hook))))) if hook else 8
    slots = [{"name": "verse1", "lines": 4, "syl": target}, {"name": "verse2", "lines": 4, "syl": target},
             {"name": "bridge", "lines": 3, "syl": max(4, target - 2)}, {"name": "outro", "lines": 2, "syl": max(4, target - 2)}]
    ctx = "The chorus the song comes back to (it stays as it is):\n" + "\n".join(hook[:6]) if hook else ""
    picks = pick_for_slots(slots, about, ctx, rng=rng)
    v1, v2, br, ou = (lines_for(picks[k], rng) for k in ("verse1", "verse2", "bridge", "outro"))
    # the bridge builds: its last line is sung twice
    if br:
        br = br + [br[-1]]
    ch = list(hook[:4]) or ["(chorus)"]
    parts = [("Verse 1", v1), ("Chorus", ch), ("Verse 2", v2), ("Chorus", ch), ("Bridge", br), ("Chorus", ch), ("Outro", ou)]
    return "\n\n".join("[" + t + "]\n" + "\n".join(ls) for t, ls in parts if ls)


# --------------------------------------------------------------------------- lines written in place of banned lines
def replacements(lines: list[str], context: dict[str, str] | None = None, rng: random.Random | None = None) -> dict[str, str]:
    """{banned line: a Hebrew bank line} - the line, said about the God of Israel in real Hebrew, near the same length."""
    rng = rng or random
    uniq = []
    for l in lines:
        if l not in uniq:
            uniq.append(l)
    if not uniq:
        return {}
    slots = [{"name": f"l{i}", "lines": 1, "syl": max(3, min(16, syllables_of_english(l)))} for i, l in enumerate(uniq)]
    about = " ".join(uniq)
    # what the lines mean, with the banned names taken out of the telling: the model is asked what each line is praising
    ctx = "Each section below stands in for one line of a song that cannot be sung here. The line it replaces (for its meaning only):\n" + \
          "\n".join(f"- l{i}: {l}" + (f"   [line before it: {context[l]}]" if context and context.get(l) else "") for i, l in enumerate(uniq))
    picks = pick_for_slots(slots, about, ctx, rng=rng)
    out = {}
    for i, l in enumerate(uniq):
        ids = picks.get(f"l{i}") or []
        if ids:
            out[l] = render(_by_id[ids[0]], rng)
    return out


# --------------------------------------------------------------------------- make a lyric safe: every Hebrew line from the bank
_STOP = set("the a an and or of to in on at for from with by is are was be it its my your our his her their his me you we i he she they them us this that "
            "these those not no yes so as but all who whom whose which what when where there here will shall may can do does did let".split())


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in _STOP and len(w) > 2}


def _english_of(line: str) -> str:
    """The English in a line that mixes a Hebrew phrase with its meaning: 'Ba-rookh Ah-doh-nai (Blessed be the Lord)'."""
    return " ".join(w for w in re.split(r"[\s,;:.!?()\"]+", line or "") if w and "-" not in w)


def enforce(lyrics: str, rng: random.Random | None = None) -> tuple[str, list[str]]:
    """Swap every Hebrew-looking line that is not from the bank for the bank line that means the same thing. The meaning is read
    from the English the writer put next to it ('Ba-rookh Ah-ahm (Blessed be the Lord)', or the line after), then meaning tags,
    then syllables. Returns (lyrics, [what was swapped])."""
    rng = rng or random
    swapped: list[str] = []
    bad = {l for l, _ in bad_lines(lyrics)}
    if not bad:
        return lyrics, swapped
    bank = load()
    lines = lyrics.splitlines()
    taken: list[dict[str, Any]] = []
    cache: dict[str, str] = {}
    out_lines = list(lines)
    for i, line in enumerate(lines):
        s = line.strip()
        if s not in bad:
            continue
        if s not in cache:
            gloss = _english_of(s)
            if len(_content_words(gloss)) < 1:
                nxt = next((l for l in lines[i + 1:i + 3] if l.strip() and not l.strip().startswith("[") and not hebrew_looking(l)), "")
                prv = next((l for l in reversed(lines[max(0, i - 2):i]) if l.strip() and not l.strip().startswith("[") and not hebrew_looking(l)), "")
                gloss = nxt + " " + prv
            gw = _content_words(gloss)
            want = _wanted_tags(gloss) or {"praise": 1, "bless": 1}
            heb_part = " ".join(w for w in re.split(r"[\s,;:.!?()\"]+", s) if "-" in w)
            n = line_syllables(heb_part or s)
            tol = max(3, round(n * 0.6))
            best, best_s = None, -1e9
            for e in bank:
                if not _fits(e, taken):
                    continue
                sc = (5.0 * len(gw & _content_words(e["en"])) + 2.0 * sum(min(2, want.get(t, 0)) for t in e["tags"])
                      - 0.8 * max(0, abs(e["syl"] - n) - tol) - 0.25 * abs(e["syl"] - n) + rng.random())
                if sc > best_s:
                    best, best_s = e, sc
            e = best or bank[0]
            taken.append(e)
            cache[s] = render(e, rng, name_variant=False)
            swapped.append(f"{s} -> {cache[s]}")
        out_lines[i] = cache[s]
    return "\n".join(out_lines), swapped


def glossary(limit: int = 24) -> str:
    """Short real phrases a worship writer may use for its Hebrew praise line, with their meanings."""
    short = [e for e in load() if e["syl"] <= 9 and ("praise" in e["tags"] or "bless" in e["tags"] or "holy" in e["tags"] or "name" in e["tags"]
                                                      or "king" in e["tags"] or "thanks" in e["tags"] or "here" in e["tags"])]
    random.shuffle(short)
    return "; ".join(f"{render(e, name_variant=False)} ({e['en'].rstrip('.')})" for e in short[:limit])


# --------------------------------------------------------------------------- titles: the usual transliteration
_TITLE_FORMS = {
    "barookh": "Baruch", "barukh": "Baruch", "barukh,": "Baruch", "baruch": "Baruch", "baroukh": "Baruch",
    "ahdohnai": "Adonai", "adohnai": "Adonai", "adonai": "Adonai", "adonay": "Adonai",
    "yehhovah": "Yehovah", "yehovah": "Yehovah", "yehohvah": "Yehovah", "yehhohvah": "Yehovah",
    "ehlohheem": "Elohim", "ehloheem": "Elohim", "elohim": "Elohim", "elohheem": "Elohim",
    "kadosh": "Kadosh", "kadoshh": "Kadosh",
    "heenehnee": "Hineni", "hineni": "Hineni", "henini": "Hineni",
    "haleluyah": "Hallelujah", "halelooyah": "Hallelujah", "halleluyah": "Hallelujah", "halelu": "Hallelu", "haleloo": "Hallelu",
    "shadai": "Shaddai", "shaddai": "Shaddai",
    "tohdah": "Todah", "todah": "Todah", "toda": "Todah",
    "ahmehn": "Amen", "ahmen": "Amen",
    "ehkhad": "Echad", "echad": "Echad", "ehchad": "Echad",
    "shema": "Shema", "shehma": "Shema", "shma": "Shema",
    "yisrael": "Yisrael", "yisraeel": "Yisrael", "yisrael,": "Yisrael",
    "ehlohehnoo": "Eloheinu", "ehloheynoo": "Eloheinu", "eloheinu": "Eloheinu",
    "kamokha": "Kamokha", "kamokhah": "Kamokha", "ein": "Ein", "eyn": "Ein",
    "tsevaot": "Tzevaot", "tzevaot": "Tzevaot", "shalom": "Shalom", "shehlom": "Shalom",
    "ahdonai": "Adonai", "ohlam": "Olam", "ohlahm": "Olam",
}


def _title_word(w: str) -> str | None:
    key = re.sub(r"[^a-z]", "", w.lower())
    return _TITLE_FORMS.get(key)


def proper_title(title: str) -> str:
    """Phonetic singing spellings out of a title: Barookh Ahdohnai -> Baruch Adonai, Ka-dosh -> Kadosh, Hee-neh-nee ->
    Hineni, Yeh-ho-vah is my Shepherd -> Yehovah Is My Shepherd. English words are left alone."""
    if not title:
        return title
    out = []
    changed = False
    for tok in re.split(r"(\s+)", title):
        if not tok.strip():
            out.append(tok)
            continue
        m = re.match(r"^([^A-Za-z]*)([A-Za-z][A-Za-z\-’']*)([^A-Za-z]*)$", tok)
        if not m:
            out.append(tok)
            continue
        pre, word, post = m.groups()
        proper = _title_word(word)
        if proper is None and "-" in word:
            parts = [p for p in word.split("-") if p]
            if len(parts) >= 2 and all(re.match(r"^[A-Za-z]{1,6}$", p) for p in parts) and (word.lower() in {t.replace(" ", "") for t in _words} or
                                                                                                  _norm_word(word) in _words or "".join(parts).lower() in _TITLE_FORMS or True):
                # any hyphenated syllable word in a title is a singing spelling: join it, capitalised
                joined = "".join(parts)
                proper = _title_word(joined) or (joined[:1].upper() + joined[1:].lower())
        if proper is None:
            out.append(tok)
            continue
        changed = True
        out.append(pre + proper + post)
    res = "".join(out)
    # "Baruch Adonai Blessed be the Lord" reads as two titles run together
    res = re.sub(r"\b(Baruch Adonai) (Blessed\b)", r"\1, \2", res) if changed else res
    return res if changed else title


def is_phonetic_title(title: str) -> bool:
    return proper_title(title) != title
