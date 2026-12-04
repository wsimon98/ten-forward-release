"""faith.py - what a channel will not sing: banned IDEAS, not only banned words.

A channel can ban "Jesus", "the Lamb of God", "the cross" ... by name (station banned_topics). The writer then
sings a line about a lamb at a feast that was broken for us: no banned
name, the whole doctrine. This module reads a channel's bans as ideas.

  active(station)            the channel bans the Christian family of names (Jesus, Christ, the Messiah, the Son,
                             the cross, the Lamb, the Trinity, the Holy Spirit, the resurrection)
  hits(text)                 lines the regex families catch: names, the lamb, "broken for me", a sacrifice for sins,
                             the blood that saves, the risen one, the cross, the Word made flesh, the Trinity ...
  check(station, lyrics)     regex AND one yes/no read by the lyric writer with the channel's own rules (it catches
                             what no word list can: "He took my place on the tree"). {ok, lines, why}
  fix(station, lyrics, ...)  the offending lines rewritten (worship writer) and read again, twice at most
  worship_fit(plain)         is a real song's text about God at all (a cover on a worship channel must be)

Everything here is deterministic python except the one optional read. A failure of that read never blocks a song
by itself: the regex families are the floor.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

LOG = logging.getLogger("tenforward.lyric_intel.faith")

# a channel that lists any of these in banned_topics bans the whole Christian family of ideas below
ROOT_TOPICS = {"jesus", "yeshua", "christ", "the messiah", "messiah", "the son of god", "the son", "the cross", "the lamb of god",
               "the lamb", "the blood of the lamb", "the trinity", "the holy spirit", "the resurrection", "the risen one"}

# The ideas, not just the names. Each is (label, regex). Lines are matched one at a time, case-insensitive.
_SIN = r"(sins?|guilt|shame|debt|transgressions?|iniquit\w*)"
FAMILIES: list[tuple[str, re.Pattern]] = [(label, re.compile(rx, re.I)) for label, rx in (
    ("a name of Jesus", r"\b(jes[uú]s|jesucristo|cristo|yeshua|yeh-?shoo-?ah|y'?shua|christ\w*|messiah\w*|mashiach|nazarene|emmanuel|immanuel)\b"),
    ("the Lamb", r"\blamb\b"),
    ("a title of Jesus", r"\b(prince of peace|good shepherd|lion of judah|man of sorrows|suffering servant|king of kings|(bright and )?morning star|bread of life|light of the world|root of jesse|bridegroom|alpha and omega)\b"),
    ("the Son", r"\b(son of god|son of man|god'?s (only )?son|(his|your) (only|holy|precious|own) son|only begotten)\b"),
    ("broken for me", r"\b(broken|bruised|pierced|crushed|wounded|beaten|bled|bleed(s|ing)?|nailed|hung|hanged)\b[^.\n]{0,40}"
                      r"\b(for (me|us|you|my|our|your)\b|so that (i|we)\b|that (i|we) (might|could|may)\b|in (my|our) place|on (my|our) behalf)"),
    ("a sacrifice for sins", r"\b(sacrific\w*|died|dying|paid|ransom\w*|atone\w*|atonement|payment|punish\w*)\b"
                             r"[^.\n]{0,40}\b(for|of|away|upon|on)\b[^.\n]{0,25}\b(my|our|the world'?s|all|your|their)\s+" + _SIN + r"\b"),
    ("a sacrifice for sins", r"\b(he|who|him|she|that man|the man|the one)\b[^.\n]{0,40}\b(carr(y|ied|ies)|took|bore|bears?|paid for|pays for)\b"
                             r"[^.\n]{0,25}\b(my|our|all (my|our)|the world'?s|every)\s+(sins?|guilt|shame|debt|transgressions?)\b"),
    ("a sacrifice for sins", r"\b(my|our|your|the world'?s) " + _SIN + r" (were|was|are|is|has been|have been) (paid|carried|borne|taken|nailed|washed away|covered) (for|by|on|in)\b"),
    ("the blood that saves", r"\b(washed|cleansed|saved|covered|redeemed|bought|purchased|sprinkled|healed|forgiven|ransomed)\b[^.\n]{0,30}\bblood\b"
                             r"|\bblood\b[^.\n]{0,30}\b(save[sd]?|saving|cleans\w*|wash\w*|cover\w*|redeem\w*|pay\w*|buy|bought|purchase\w*|heal\w*|forgiv\w*)\b"
                             r"|\bshed (his|your|the) blood\b|\b(his|your|the) (precious |holy |innocent )?blood\b"),
    ("the risen one", r"\b(risen (one|king|lord|savior|saviour|christ|from)|he is risen|rose again|rise again|rose from the (dead|grave|tomb)|"
                      r"rising from the (dead|grave|tomb)|empty (tomb|grave)|(tomb|grave) (is|was|stands) empty|resurrect\w*)\b"),
    ("the cross", r"\b((the|a|an|his|your|my|that|this|old rugged|wooden|rugged|bloody|heavy) cross(es)?\b|crucif\w*|calvary|golgotha|"
                  r"(on|to|from|at|under|beneath|before) the tree\b)"),
    ("a savior who is a person", r"\b(our|my|the|a|your|his|their) (savior|saviour|mediator|intercessor)\b|\b(savior|saviour) of the world\b|\bworld'?s (savior|saviour)\b"),
    ("the Word made flesh", r"\b(the )?word (became|made|was made) flesh|you are the word\b|\bthe word\b[^.\n]{0,15}\b(dwelt|dwelled|lived) among us|\blogos\b"),
    ("the Trinity / Holy Spirit", r"\b(holy (spirit|ghost)|trinity|triune|three in one|father,? son|son,? and (the )?(holy )?(spirit|ghost)|spirit of (christ|jesus))\b"),
    ("born of a virgin / incarnation", r"\b(virgin (birth|born|mary|mother)|born of a virgin|mary'?s (son|child|baby)|manger|incarnat\w*)\b"),
    ("grace through faith in a person", r"\b(born again|saved by (grace|faith)|accept (him|jesus|christ)\b|personal (savior|lord)|by his stripes)\b"),
    ("a work scene", r"\b(tractors?|looms?|shuttles?|weavers?|farmers?|plowing|ploughing|work gloves|paychecks?|warehouse|my shift|clock(ed)? in|engine hum\w*)\b"),
    ("a church setting", r"\b(church|churches|chapel|pastor|pulpit|altar call|communion|eucharist|baptis\w*|baptiz\w*|sinner'?s prayer)\b"),
)]

_TAG = re.compile(r"^\s*\[[^\]]*\]\s*$")


def banned_names(station: dict[str, Any] | None) -> list[str]:
    return [str(b).strip().lower() for b in ((station or {}).get("banned_topics") or []) if str(b).strip()]


def active(station: dict[str, Any] | None) -> bool:
    """True when the channel bans the Christian family of ideas (any of the root topics is in its banned list)."""
    return any(b in ROOT_TOPICS for b in banned_names(station))


def lines_of(text: str) -> list[str]:
    return [l.strip() for l in (text or "").splitlines() if l.strip() and not _TAG.match(l)]


def hits(text: str, cover: bool = False) -> list[tuple[str, str]]:
    """[(line, label)] for every sung line that carries one of the banned ideas (each line once, first family wins)."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in lines_of(text):
        if line in seen:
            continue
        for label, rx in FAMILIES:
            if cover and label == "a work scene":
                continue
            if rx.search(line):
                out.append((line, label))
                seen.add(line)
                break
    return out


def _json_of(raw: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except Exception:
        return {}


def rule_text(station: dict[str, Any] | None) -> str:
    """The banned ideas as a rule the writer is given, for a channel that bans the Christian family of names ('' otherwise)."""
    if not active(station):
        return ""
    return ("The bans are about IDEAS, not only the words: never sing of a lamb (the Lamb, a Passover lamb as a person), of anyone broken, "
            "pierced, bled or sacrificed for our sins or so that we might be saved, of a blood that saves or cleanses, of a cross, of a "
            "risen or resurrected one, of a savior who is a person, of the Word made flesh, of being born again, of a church, pastor or "
            "pulpit. God Himself saves, forgives and redeems His people, directly.")


def rules_text(station: dict[str, Any] | None) -> str:
    st = station or {}
    bans = ", ".join(str(b) for b in (st.get("banned_topics") or []))
    mood = str(st.get("mood") or "").strip()
    return (f"This channel's banned topics: {bans}. " if bans else "") + (f"Its mood and rules: {mood[:700]}" if mood else "")


CHECK_BASE = ("You check song lyrics against one channel's faith rules and answer with JSON only. The channel sings Jewish (Karaite, "
              "Tanakh only) worship to the God of Israel alone. A line FAILS when it names, points at or doctrinally means: Jesus, "
              "Yeshua, Christ, the Messiah, the Son of God, a lamb or the Lamb (a sacrifice, Passover or otherwise, as a person or "
              "as God), someone broken, pierced, bled or sacrificed for our sins or so that we might be saved, a blood that saves "
              "or cleanses, the cross, a risen / resurrected one or an empty tomb, a savior who is a person, the Trinity, the Holy "
              "Spirit, the Word made flesh, born again, a church, pastor, pulpit or sermon, or any idea the channel's rules ban. ")
# only for songs the channel writes itself: a real song's subject is not ours to judge (the worship_fit gate decides what is covered)
SUBJECT_CLAUSE = ("A song whose subject is a person's own work, craft, machine or tractor, a weaver at a loom, a farmer in a field, a "
                  "truck, a chore, food, a phone, a romance or an ordinary day, instead of God, also FAILS even if it says God "
                  "supplies the strength or ends in praise: if the verses describe the singer doing a job, a craft or a chore, give "
                  "those lines. ")
CHECK_TAIL = ("Scripture's own pictures (the shepherd, the rock, the sea parted, Sinai, Passover as the exodus, God saving or "
              "redeeming His people, God's mercy forgiving sin) are fine. Answer exactly "
              '{"ok": true} or {"ok": false, "lines": ["the exact failing line", ...], "why": "one short sentence"}.')
CHECK_SYSTEM = CHECK_BASE + SUBJECT_CLAUSE + CHECK_TAIL
CHECK_SYSTEM_COVER = CHECK_BASE + CHECK_TAIL


def llm_check(station: dict[str, Any] | None, lyrics: str, cover: bool = False) -> dict[str, Any] | None:
    """One yes/no read by the lyric writer. None when the writer did not answer (the regex is then the only check)."""
    try:
        import llm
        user = rules_text(station) + "\n\nThe lyrics:\n" + "\n".join(lines_of(lyrics))[:6000]
        raw = llm._chat([{"role": "system", "content": CHECK_SYSTEM_COVER if cover else CHECK_SYSTEM}, {"role": "user", "content": user}],
                        max_tokens=500, temperature=0.1, timeout=90, max_models=2)
        data = _json_of(raw)
        if "ok" not in data:
            return None
        if data.get("ok") is False:
            mine = set(lines_of(lyrics))
            bad = [str(l).strip() for l in (data.get("lines") or []) if str(l).strip() in mine]
            return {"ok": False, "lines": bad, "why": str(data.get("why") or "")[:200]}
        return {"ok": True, "lines": [], "why": ""}
    except Exception as e:
        LOG.info("faith: the yes/no read did not answer (%s); the word families are the only check this time", e)
        return None


def check(station: dict[str, Any] | None, lyrics: str, use_llm: bool = True, cover: bool = False) -> dict[str, Any]:
    """{ok, lines, why, regex, llm}: lines = every failing sung line. Always ok for a channel that bans nothing of the kind."""
    if not active(station):
        return {"ok": True, "lines": [], "why": "", "regex": [], "llm": None}
    rx = hits(lyrics, cover)
    res = llm_check(station, lyrics, cover) if use_llm else None
    lines = [l for l, _ in rx]
    llm_fail = bool(res and not res.get("ok"))
    if llm_fail:
        lines += [l for l in res.get("lines", []) if l not in lines]
    why = "; ".join(sorted({lab for _, lab in rx}))
    if llm_fail and res.get("why"):
        why = (why + "; " if why else "") + res["why"]
    # an LLM "fail" that quoted no line of ours still fails the song (the regex could not place it)
    return {"ok": not lines and not llm_fail, "lines": lines, "why": why, "regex": rx, "llm": res}


FIX_INSTRUCTION = ("These lines carry an idea this channel does not sing (the rules above). Rewrite ONLY these lines so that they praise "
                   "the God of Israel directly: His names (Ah-doh-nai, Eh-lo-heem, Yeh-ho-vah, El Sha-dai), the Creator, the Rock, "
                   "the King, the Shepherd, the One who brought us out of Egypt; scripture's own pictures; never a lamb, a sacrifice "
                   "for sins, a blood that saves, a cross, a risen one, a savior who is a person, a church. Keep each rewritten line "
                   "about the same length and keep its rhyme. Every other line stays word for word.\nLines to change:\n")


def fix(station: dict[str, Any], lyrics: str, style: str = "", rounds: int = 2, cover: bool = False) -> tuple[str, dict[str, Any]]:
    """The failing lines of a written song rewritten under the worship rules and read again; (lyrics, last check).
    Gives back the cleanest version it reached; callers refuse a song that still fails."""
    import llm
    cur = lyrics
    res = check(station, cur, cover=cover)
    best, best_res = cur, res
    for _ in range(max(0, rounds)):
        if res["ok"]:
            break
        try:
            new = llm.rewrite_lines(cur, rules_text(station) + "\n" + FIX_INSTRUCTION + "\n".join(res["lines"] or [res["why"]]), style, writer="worship")
        except Exception as e:
            LOG.warning("faith: could not rewrite the failing lines (%s)", e)
            break
        if not new or new.strip() == cur.strip():
            break
        cur = new
        res = check(station, cur, cover=cover)
        if res["ok"] or len(res["lines"]) < len(best_res["lines"]):
            best, best_res = cur, res
    return best, best_res


# --------------------------------------------------------------------------- is a real song about God at all?
_GOD_WORDS = re.compile(r"\b(god|lord|jehovah|yahweh|adonai|elohim|holy|hallelujah|alleluia|praise|worship|heaven\w*|glory|"
                        r"father|king|savior|saviour|redeemer|creator|almighty|mercy|grace|faith|amen|psalm|zion|shepherd|"
                        r"spirit|prayer|pray|bless\w*|temple|angels?|throne|jesus|christ|messiah)\b", re.I)


def worship_fit(plain: str, minimum: int = 6) -> bool:
    """A real song a worship channel may cover: enough of its words speak of God or praise. A love song, a breakup song or a
    rock song with one 'Lord' in it does not make it."""
    n = len(_GOD_WORDS.findall(plain or ""))
    lines = [l for l in (plain or "").splitlines() if l.strip()]
    return n >= max(minimum, len(lines) // 6)
