"""themes.py — what radio songs are ABOUT, who sings them, and how instrumental prompts mutate.

Stations decide the sound (style prompts). Themes decide the subject. Every invented vocal song gets:
  * a theme (love, breakup, summer, money, the grind, night drive ...), weighted, never the same as the last few
  * a singer gender read from the style prompt, so a male voice sings about a woman and a female voice about a man
  * content rules: no politics, no sports (the radio's rule), plus any per-station bans
Instrumental stations get a fresh style line every song: base sound + 1..3 rotating fusions + tempo + texture.
"""
from __future__ import annotations

import json
import logging
import random
import re
from pathlib import Path
from typing import Any

LOG = logging.getLogger("tenforward.themes")

DEFAULT_BANNED = ["politics", "sports"]

BANNED_TEXT = {
    "politics": "politics, politicians, parties, elections, voting, government, laws, presidents, protests, war, soldiers, the news, flags or anything patriotic",
    "sports": "sports, teams, leagues, athletes, games, scores, coaches, stadiums or trophies",
    "religion": "religion, God, church, prayer, heaven or hell",
    "drugs": "drugs, weed, pills, getting high",
    "alcohol": "drinking, beer, whiskey, bars, being drunk",
    "profanity": "swear words",
    "death": "death, funerals, graves or dying",
}

# {singer} / {partner} / {they} / {them} / {their} are filled from the singer gender.
THEMES: list[dict[str, Any]] = [
    {"id": "love-new", "name": "New love", "weight": 10, "kind": "love",
     "brief": "{Singer} has just started falling for {partner}. A specific first moment: a ride home that took the long way, a dumb joke that landed, the first time {partner_they} laughed at {their} worst joke. Sung to or about {them}."},
    {"id": "love-deep", "name": "Staying love", "weight": 7, "kind": "love",
     "brief": "{Singer} loves {partner} they have been with a long time. Ordinary proof: a hand on the back, finishing each other's sentences, showing up without being asked. Sung to {them}."},
    {"id": "love-far", "name": "Long distance", "weight": 5, "kind": "love",
     "brief": "{Singer} misses {partner} who is away for a while (work, school, a trip, a different city). A countdown on the wall, a different time zone, a plan for the next visit; a call may happen once but is never the main picture. Sung to {them}. Nobody died."},
    {"id": "breakup", "name": "Breakup", "weight": 10, "kind": "love",
     "brief": "{Singer} and {partner} are over. The day it ended and what actually happened: who said it, where they were, and what the other one said back. Sung about or to {them}."},
    {"id": "breakup-better", "name": "Better off", "weight": 6, "kind": "love",
     "brief": "{Singer} is over {partner} and doing better: new routine, new city, a song {they} would hate. Confident, not bitter."},
    {"id": "reunion", "name": "Ran into you", "weight": 4, "kind": "love",
     "brief": "{Singer} runs into {partner} (an ex) somewhere ordinary: a grocery aisle, a gas pump, a wedding. What is said and what is not."},
    {"id": "waiting", "name": "Waiting", "weight": 5, "kind": "love",
     "brief": "{Singer} is waiting for {partner} to show up or answer: a ride that is late, a plan that may not happen, an answer that should have come by now. Use no phone and no text in the song. Sung to {them}."},
    {"id": "summer-love", "name": "Summer love", "weight": 8, "kind": "summer",
     "brief": "{Singer} and {partner} in one summer. Pick ONE setting and stay in it: a lake, a county fair, a boardwalk, a back road, a rooftop, a pool after it closes, a drive-in, a diner at 2 a.m., a porch in a thunderstorm. One object that becomes theirs (a lighter, a photo strip, a hair tie on a gear shift, a borrowed cassette). Sung to {them}."},
    {"id": "summer-fun", "name": "Summer fun", "weight": 7, "kind": "summer",
     "brief": "A summer day with friends in ONE place: a boat, a river float, the fair, a bonfire, a backyard sprinkler, a parking lot show, a rope swing, a water tower climb, a gas station on the way. Coolers and fireworks at most once, not every time. No politics, no teams."},
    {"id": "summer-night", "name": "Summer night", "weight": 6, "kind": "summer",
     "brief": "One summer night after dark: a late swim nobody planned, fireflies, the drive home with the windows down and the heat still in the seats. {Singer} and whoever is there, and what they got up to."},
    {"id": "summer-end", "name": "End of summer", "weight": 5, "kind": "summer",
     "brief": "The last weekend of summer: a lake house closing up, a car packed for school, a lifeguard chair stacked, a promise about next year that both of them know. {Singer} to {partner} or to a friend."},
    {"id": "heat-wave", "name": "Heat wave", "weight": 4, "kind": "summer",
     "brief": "A heat wave that breaks: a hydrant opened on the block, everybody running for the lake, a thunderstorm after eleven days of nothing, {singer} and {partner} too hot to argue until the rain. Sticky, funny, then loud."},
    {"id": "summer-job", "name": "Summer job", "weight": 5, "kind": "summer",
     "brief": "{Singer}'s summer job: an ice cream stand, a lifeguard chair, a mowing route, a boat rental dock, a fireworks tent. The regulars, the tip jar, the sunburn, and {partner}, a regular who finally says more than an order."},
    {"id": "vacation", "name": "One week away", "weight": 4, "kind": "summer",
     "brief": "A week away: a motel pool, a boardwalk, a rental car with sand in it, a photo booth strip, the wrong exit. {Singer} with {partner} or the crew; the trip is the story."},
    {"id": "summer-crush", "name": "Summer crush", "weight": 6, "kind": "summer",
     "brief": "{Singer} has a crush that only lasts the summer: the neighbor's cousin visiting for July, the lifeguard on the late shift, the one who always sits at the end of the dock. The day {singer} finally does something about it, and how that went. Light, funny, over by September."},
    {"id": "money-up", "name": "Getting money", "weight": 7, "kind": "money",
     "brief": "{Singer} is finally getting money: a check that clears, new chains, new drip, a car with the tags still fresh, paying back the people who held {them} down. Flexing, specific brands and numbers allowed."},
    {"id": "drip", "name": "Drip", "weight": 5, "kind": "money",
     "brief": "{Singer} on how {they} dresses and moves: fits, shoes, watch, the way the room turns. Swagger, humor, specifics."},
    {"id": "grind", "name": "The grind", "weight": 8, "kind": "money",
     "brief": "{Singer} is broke and working: overtime, a second job, a bill on the counter, a check that does not stretch, still standing. Personal money only, no politics, nobody to blame but the math."},
    {"id": "self-made", "name": "Self made", "weight": 5, "kind": "money",
     "brief": "{Singer} looks back at where {they} started and where {they} is now. Old apartment, old car, the people who doubted. Earned, not given."},
    {"id": "night-drive", "name": "Night drive", "weight": 7, "kind": "scene",
     "brief": "{Singer} driving alone at night: dashboard light, gas station glow, a highway with nobody on it, a town asleep. Where {they} is going or what {they} is leaving."},
    {"id": "hometown", "name": "Hometown", "weight": 6, "kind": "scene",
     "brief": "{Singer} back in the small town {they} grew up in: the water tower, the one stoplight, a diner, someone who still knows {their} name."},
    {"id": "party", "name": "Friday night", "weight": 6, "kind": "scene",
     "brief": "Friday night out: the pregame, the ride, the floor, the lights, someone {singer} keeps looking for. Fun, loud, alive."},
    {"id": "morning-after", "name": "Morning after", "weight": 4, "kind": "scene",
     "brief": "{Singer} the morning after a big night: sunglasses inside, something {they} should not have said, a borrowed jacket, piecing it together. Light, funny."},
    {"id": "road-trip", "name": "Road trip", "weight": 5, "kind": "scene",
     "brief": "{Singer} and friends on a road trip: a bad map, a wrong exit that turned out right, a playlist fight, a state line at dawn."},
    {"id": "crew", "name": "The crew", "weight": 5, "kind": "scene",
     "brief": "{Singer} on {their} friends: the ones who show up when you move, who know the old stories, who never call first but always answer."},
    {"id": "rainy-day", "name": "Rainy day", "weight": 4, "kind": "scene",
     "brief": "A rainy day off: a window, a kitchen, a record, {partner} or nobody. Small, warm, unhurried."},
    {"id": "sunday", "name": "Sunday morning", "weight": 5, "kind": "scene",
     "brief": "Sunday morning at home: coffee, kids or a dog in the yard, a porch, something on the stove, a slow start. Sung by {singer}."},
    {"id": "late-shift", "name": "Late shift", "weight": 5, "kind": "scene",
     "brief": "{Singer} working the late shift: a gas station or a hospital or a warehouse at 3 a.m., the regulars, the drive home at sunrise. Personal, not about bosses or systems."},
    {"id": "glow-up", "name": "Glow up", "weight": 4, "kind": "money",
     "brief": "{Singer} shows up changed: new hair, new car, new confidence, and the moment {partner} finally says something about it."},
    {"id": "first-place", "name": "First place of my own", "weight": 3, "kind": "scene",
     "brief": "{Singer} moving into a first apartment or house: a mattress on the floor, one pan, a key that is finally {theirs}."},
    # ---- street (gangster rap). Fiction in the Tupac / DMX / Biggie / The Game / Nas / drill tradition: violence is subject matter here.
    {"id": "the-block", "name": "The block", "weight": 7, "kind": "street",
     "brief": "{Singer} on the block on an ordinary day: the corner store, lookouts, a cruiser rolling slow, the count in a shoebox, who owes what, the OGs on the steps. Hustle and survival told straight."},
    {"id": "opps", "name": "Opps", "weight": 6, "kind": "street",
     "brief": "{Singer} has beef with rivals from another block: the disrespect that started it, the strap under the seat, a warning sent and one not heeded. Threats are real and specific; nobody backs down."},
    {"id": "shootout", "name": "Shots fired", "weight": 4, "kind": "street",
     "brief": "One night that ends in gunfire: the car pulling up, who fired first, who got hit, the getaway, the sirens after, and what it cost. Told cold like a news report from inside the car. A gangster rap story, not a lesson."},
    {"id": "fallen-homie", "name": "Fallen homie", "weight": 4, "kind": "street",
     "brief": "{Singer} lost a close friend to a shooting: the last call, the candles and the bottles on the corner, the funeral fits, the promise of payback on whoever did it. Grief as anger."},
    {"id": "gang", "name": "The set", "weight": 5, "kind": "street",
     "brief": "{Singer} on {their} gang: the colors, how {they} got put on, the code, brothers who would take a case for you and the ones who folded. Loyalty and the price of it."},
    {"id": "trap-house", "name": "Trap house", "weight": 5, "kind": "street",
     "brief": "{Singer} moving product: the scale, the stash spot, the phones, customers at 4 a.m., a raid that almost happened, cash rubber banded in a duffel. Business, danger and money."},
    {"id": "locked-up", "name": "Locked up", "weight": 4, "kind": "street",
     "brief": "{Singer} did time or is doing it: county intake, letters that stopped coming, a brother who kept money on the books, the day {they} came home and who was there."},
    {"id": "paranoia", "name": "Watching the mirrors", "weight": 3, "kind": "street",
     "brief": "{Singer} cannot sleep: every headlight is somebody, the gun on the nightstand, a text from a number {they} does not know, moving spots every week. Tension the whole song."},
    {"id": "my-city", "name": "My city", "weight": 5, "kind": "street",
     "brief": "{Singer} reps {their} city and neighborhood: the corner store, the summer everybody was outside, who made it out and who did not. Pride with an edge."},
    {"id": "no-love", "name": "No love", "weight": 4, "kind": "street",
     "brief": "{Singer} on trusting nobody: a woman who talked to the police, a partner who took the bag and ran, family asking for money now that {they} has it. Cold and unbothered, not heartbroken."},
    # ---- late (moody pop after dark: the Bieber / Joji / Billie Eilish lane). Small hours, small details, cool on the surface.
    {"id": "toxic-love", "name": "Bad for me", "weight": 7, "kind": "late",
     "brief": "{Singer} knows {partner} is bad for {them} and goes back anyway: the 2 a.m. knock, the car idling outside, the friends who stopped asking. Cool about it, not sorry, not a lesson."},
    {"id": "ghosted", "name": "Ghosted", "weight": 6, "kind": "late",
     "brief": "{Partner_they} stopped answering. {Singer} keeps meeting the quiet where {partner_they} used to be: a saved seat, a mutual friend who looks away, plans that quietly never happened. Dry and specific, no begging. No phone screens, no typing dots."},
    {"id": "three-am", "name": "3 a.m.", "weight": 6, "kind": "late",
     "brief": "{Singer} awake at 3 a.m. with one thought that will not stop, a name {they} should not say out loud, work in four hours. Nothing happens; the song is the not sleeping."},
    {"id": "almost", "name": "Almost", "weight": 5, "kind": "late",
     "brief": "{Singer} and {partner} almost happened: a ride home that ended at the door, a hand that did not move, a sentence started and swallowed. What it would have been, told in small pictures."},
    {"id": "growing-up", "name": "Growing up fast", "weight": 5, "kind": "late",
     "brief": "{Singer} at the age when everything moves: friends leaving town, a childhood bedroom half packed, being called an adult before feeling like one. One specific room, one specific night."},
    {"id": "fake-smile", "name": "Everyone thinks I'm fine", "weight": 5, "kind": "late",
     "brief": "{Singer} being fine in public: a party, a family dinner, the bathroom mirror, the laugh that comes a beat late, the quiet ride home. Show it through what {they} does, never what {they} feels."},
    # id kept as "hoodie" so every channel's theme list still finds it; the song no longer leads with one
    {"id": "hoodie", "name": "Something of yours", "weight": 5, "kind": "late",
     "brief": "{Singer} still has something of {partner}'s - pick ONE small, specific thing that is not clothing: a key, a lighter, a book with {partner_their} handwriting in it, a mug, a phone charger, a spot in the passenger seat. Whether to give it back, and what giving it back would mean."},
    {"id": "city-lonely", "name": "Lonely in a crowd", "weight": 4, "kind": "late",
     "brief": "{Singer} in a loud place feeling alone: a rooftop party, a club bathroom, a group chat blowing up while {they} sits in a parked car. The one person {they} came to talk to leaves with somebody else."},
    # ---- heavy (angry rock and metal: the Seether / Staind / Nickelback / Three Doors Down / Rise Against / Atreyu /
    # Cannibal Corpse lane). Divorced dad rock, payback, the old man, the bottle, horror. Violence is subject matter here.
    {"id": "custody", "name": "Every other weekend", "weight": 5, "kind": "heavy", "lover": True,
     "brief": "{Singer} gets {their} kid every other weekend: the hand-off in a parking lot, the ex's new partner waiting in the car, child support out of every check, the Sunday night drive back. Tough on the outside, busted inside."},
    {"id": "the-divorce", "name": "The divorce", "weight": 4, "kind": "heavy", "lover": True,
     "brief": "The divorce took everything from {Singer}: the house, the dog, the friends who picked a side, half of every check. What {they} said in the lawyer's office, and what {they} did the night it was final."},
    {"id": "the-old-man", "name": "The old man", "weight": 5, "kind": "heavy",
     "brief": "{Singer} and the father who drank, hit, or walked out: one thing he did that {they} still carries, and the day {they} finally stood up to him or put him in the ground."},
    {"id": "the-bottle", "name": "The bottle", "weight": 4, "kind": "heavy",
     "brief": "{Singer} and the drink: the night it won, who saw it, what got broken, and the morning after. No lesson, no recovery speech."},
    {"id": "burn-it-down", "name": "Burn it down", "weight": 5, "kind": "heavy",
     "brief": "{Singer} has had enough and walks out swinging: the job, the boss, the house, the town that wrote {them} off. What {they} said on the way out and what {they} left burning behind {them}."},
    {"id": "sold-out", "name": "Sold me out", "weight": 5, "kind": "heavy",
     "brief": "Somebody {Singer} trusted sold {them} out: the best friend, the brother, the business partner. What they took, how {they} found out, and what {they} is going to do about it."},
    {"id": "payback", "name": "Payback", "weight": 5, "kind": "heavy",
     "brief": "{Singer} finally gets even with the one who wronged {them}: what was done to {them}, the plan, the night it happened, how it went down. Told straight, no apology, no moral."},
    {"id": "last-call", "name": "Last call", "weight": 4, "kind": "heavy",
     "brief": "A fight after last call: who said what, who swung first, the parking lot, then the cops, the hospital or the drive home with split knuckles, and what it was really about."},
    {"id": "hate-the-mirror", "name": "Hate what I see", "weight": 4, "kind": "heavy",
     "brief": "{Singer} cannot stand {their} own reflection: what {they} did that cannot be taken back, who {they} hurt, the promises {they} broke. Bitter and honest, no self-pity speech."},
    {"id": "not-done", "name": "Not done yet", "weight": 4, "kind": "heavy",
     "brief": "{Singer} got knocked flat (the divorce, the layoff, the DUI, the diagnosis) and gets back up: the day {they} decided {they} was done losing, and the first thing {they} did about it."},
    {"id": "breaking-my-back", "name": "Breaking my back", "weight": 4, "kind": "heavy",
     "brief": "{Singer} works a job that is grinding {them} down: the overtime, the boss, a body that hurts at forty, the bills on the counter, and the one thing {they} is still working for."},
    {"id": "horror-story", "name": "Horror story", "weight": 4, "kind": "heavy",
     "brief": "A horror story told straight in the old death metal tradition: a killer, a basement, an empty road at night, what was done and what was found. Fiction, graphic, told from inside it, no moral."},
]

BUILTIN_THEMES: list[dict[str, Any]] = [dict(t) for t in THEMES]
THEME_BY_ID: dict[str, dict[str, Any]] = {t["id"]: t for t in THEMES}
THEME_KINDS = ["love", "summer", "money", "scene", "street", "late", "heavy"]
CATALOG_PATH = Path(__file__).resolve().parent / "data" / "themes.json"


def _read_catalog_file() -> dict[str, Any]:
    try:
        if CATALOG_PATH.exists():
            data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception as e:  # a broken file must never take the radio down
        LOG.warning("themes: could not read %s: %s", CATALOG_PATH, e)
    return {}


def load_catalog() -> None:
    """Built-in themes, overlaid with data/themes.json: {"themes": [edited or new theme dicts], "removed": [ids]}.
    An edited built-in keeps its id; a custom theme is any id not in the built-in list."""
    data = _read_catalog_file()
    merged: dict[str, dict[str, Any]] = {t["id"]: dict(t) for t in BUILTIN_THEMES}
    for t in data.get("themes") or []:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        base = merged.get(t["id"], {"id": t["id"], "kind": "scene", "weight": 5})
        base.update({k: t[k] for k in ("name", "brief", "kind", "weight") if k in t})
        base["custom"] = t["id"] not in {b["id"] for b in BUILTIN_THEMES}
        merged[t["id"]] = base
    for rid in data.get("removed") or []:
        merged.pop(rid, None)
    THEMES[:] = list(merged.values())
    THEME_BY_ID.clear()
    THEME_BY_ID.update({t["id"]: t for t in THEMES})


def _write_catalog_file(data: dict[str, Any]) -> None:
    CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def catalog() -> list[dict[str, Any]]:
    """Every theme with an `edited` / `custom` flag for the editor."""
    builtin = {b["id"]: b for b in BUILTIN_THEMES}
    out = []
    for t in THEMES:
        b = builtin.get(t["id"])
        row = dict(t)
        row["custom"] = b is None
        row["edited"] = bool(b) and any(b.get(k) != t.get(k) for k in ("name", "brief", "kind", "weight"))
        out.append(row)
    for rid in _read_catalog_file().get("removed") or []:  # hidden built-ins stay listed so the editor can restore them
        b = builtin.get(rid)
        if b and rid not in THEME_BY_ID:
            out.append({**b, "custom": False, "edited": False, "hidden": True})
    return out


def save_theme(theme: dict[str, Any]) -> dict[str, Any]:
    """Create or edit a theme (id, name, brief, kind, weight). Pronoun slots {Singer} {singer} {partner} {they} {them}
    {their} {theirs} are allowed in the brief. Persists to data/themes.json and reloads."""
    tid = re.sub(r"[^a-z0-9]+", "-", str(theme.get("id") or theme.get("name") or "").lower()).strip("-")[:40]
    if not tid:
        raise ValueError("a theme needs an id or a name")
    name = str(theme.get("name") or tid).strip()[:60]
    brief = str(theme.get("brief") or "").strip()[:1200]
    if not brief:
        raise ValueError("a theme needs a brief (what the song is about, in a sentence or three)")
    kind = str(theme.get("kind") or "scene").strip().lower()
    if kind not in THEME_KINDS:
        THEME_KINDS.append(kind[:20])
    try:
        weight = max(1, min(20, int(theme.get("weight") or 5)))
    except (TypeError, ValueError):
        weight = 5
    row = {"id": tid, "name": name, "brief": brief, "kind": kind, "weight": weight}
    data = _read_catalog_file()
    rows = [t for t in (data.get("themes") or []) if isinstance(t, dict) and t.get("id") != tid]
    rows.append(row)
    data["themes"] = rows
    data["removed"] = [r for r in (data.get("removed") or []) if r != tid]
    _write_catalog_file(data)
    load_catalog()
    return THEME_BY_ID[tid]


def delete_theme(tid: str) -> bool:
    """A custom theme is removed; a built-in is hidden (listed in `removed`) and can come back with reset_theme."""
    data = _read_catalog_file()
    data["themes"] = [t for t in (data.get("themes") or []) if isinstance(t, dict) and t.get("id") != tid]
    if tid in {b["id"] for b in BUILTIN_THEMES}:
        removed = list(data.get("removed") or [])
        if tid not in removed:
            removed.append(tid)
        data["removed"] = removed
    _write_catalog_file(data)
    load_catalog()
    return tid not in THEME_BY_ID


def reset_theme(tid: str) -> dict[str, Any] | None:
    """Drop the edit / un-hide a built-in theme."""
    data = _read_catalog_file()
    data["themes"] = [t for t in (data.get("themes") or []) if isinstance(t, dict) and t.get("id") != tid]
    data["removed"] = [r for r in (data.get("removed") or []) if r != tid]
    _write_catalog_file(data)
    load_catalog()
    return THEME_BY_ID.get(tid)


load_catalog()

_PRONOUNS = {
    "male": {"singer": "a man", "Singer": "A man", "partner": "a woman", "they": "he", "them": "him", "their": "his", "theirs": "his",
             "partner_they": "she", "partner_them": "her", "partner_their": "her", "Partner_they": "She"},
    "female": {"singer": "a woman", "Singer": "A woman", "partner": "a man", "they": "she", "them": "her", "their": "her", "theirs": "hers",
               "partner_they": "he", "partner_them": "him", "partner_their": "his", "Partner_they": "He"},
}


_DUET = re.compile(r"\bduet\b|\bduo\b|\bmale and female\b|\bfemale and male\b", re.I)


def is_duet(style: str) -> bool:
    """A line written for two voices. It is left as written: neither singer's gender is forced onto it."""
    return bool(_DUET.search(style or ""))


def singer_from_style(style: str) -> str | None:
    """'male' / 'female' if the style prompt names the vocal gender, else None (a duet names both: None)."""
    if is_duet(style):
        return None
    s = (style or "").lower()
    if re.search(r"\b(female|woman|girl|soprano|alto)\b", s):
        return "female"
    if re.search(r"\b(male|man|boy|tenor|baritone|bass vocal)\b", s):
        return "male"
    return None


_SWAP = {"male": {"female": "male", "woman": "man", "girl": "boy", "soprano": "tenor", "alto": "tenor"},
         "female": {"male": "female", "man": "woman", "boy": "girl", "tenor": "alto", "baritone": "alto"}}


def force_singer(style: str, singer: str) -> str:
    """Make sure the style prompt states the singer gender: a tag naming the other gender is rewritten in place
    ('breathy female vocal' -> 'breathy male vocal', 'male tenor' -> 'female alto'); a prompt with no vocal tag gets one."""
    if singer_from_style(style) == singer or is_duet(style):
        return style
    parts = [p.strip() for p in (style or "").split(",") if p.strip()]
    other = "female" if singer == "male" else "male"
    changed = False
    for i, part in enumerate(parts):
        if singer_from_style(part) == other:
            q = part
            for a, b in _SWAP[singer].items():
                q = re.sub(rf"\b{a}\b", b, q, flags=re.I)
            parts[i] = q
            changed = True
    if not changed:
        word = "warm male vocal" if singer == "male" else "clear female vocal"
        if len(parts) >= 2:
            parts.insert(2, word)
        else:
            parts.append(word)
    return ", ".join(parts)


def _fill(text: str, singer: str) -> str:
    p = _PRONOUNS[singer]
    out = text
    for k, v in p.items():
        out = out.replace("{" + k + "}", v)
    return out


def adhoc_theme(text: str) -> dict[str, Any]:
    """A theme typed straight into a station's list ("drive by shootings", "Good day") that is neither an id nor a group:
    it becomes a theme of its own with the text as the brief, so what you type is what the station sings about."""
    text = str(text).strip()
    tid = "adhoc-" + re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40]
    # it used to ask for "a place, an hour of the day and one or two objects", and every idea came back as the same
    # still picture: "At 11:30 PM, a man stands in the abandoned X, gripping a jagged piece of Y"
    return {"id": tid, "name": text[:60], "kind": "custom", "weight": 5,
            "brief": f"A song about: {text}. Something happens in it: {{Singer}} does something, or has something done to {{them}}, says it out loud, makes a choice, and it turns out some way. Told from inside it, never a summary of the topic."}


def allowed_themes(station: dict[str, Any]) -> list[dict[str, Any]]:
    """The channel's pool: its ticked themes (none ticked = the whole catalog) plus the owner's custom topics for this channel.
    Custom topics share about half the turns however long the built-in list is, so one that was just typed in is heard soon."""
    pool = _ticked_themes(station)
    import channel_rules
    mine = [adhoc_theme(t) for t in channel_rules.topics(station)]
    mine = [t for t in {t["id"]: t for t in mine}.values() if t["id"] not in {p["id"] for p in pool}]
    if mine:
        each = max(1.0, sum(t.get("weight", 5) for t in pool) / len(mine))
        pool = pool + [{**t, "weight": each} for t in mine]
    return pool


def _ticked_themes(station: dict[str, Any]) -> list[dict[str, Any]]:
    wanted = station.get("themes") or []
    if not wanted or "*" in wanted:
        return list(THEMES)
    picked = []
    by_name = {t["name"].lower(): t for t in THEMES}
    for w in wanted:
        w = str(w).strip()
        if not w:
            continue
        if w in THEME_BY_ID:
            picked.append(THEME_BY_ID[w])
        elif any(t["kind"] == w for t in THEMES):  # a kind: love / summer / money / scene / street / late
            picked.extend(t for t in THEMES if t["kind"] == w and t not in picked)
        elif w.lower() in by_name:
            picked.append(by_name[w.lower()])
        else:
            picked.append(adhoc_theme(w))
    seen: set[str] = set()
    out = []
    for t in picked:
        if t["id"] not in seen:
            seen.add(t["id"])
            out.append(t)
    return out or list(THEMES)


def theme_for(station: dict[str, Any], theme_id: str | None) -> dict[str, Any] | None:
    """A theme by id from the station's own pool first (ad-hoc themes live only there), then the catalog."""
    if not theme_id:
        return None
    for t in allowed_themes(station):
        if t["id"] == theme_id:
            return t
    return THEME_BY_ID.get(theme_id)


def pick_theme(station: dict[str, Any], recent_theme_ids: list[str] | None = None, rng: random.Random | None = None) -> dict[str, Any]:
    rng = rng or random
    pool = allowed_themes(station)
    # the last few themes (rendered AND still in the render line) are skipped; with a small pool skip fewer so something is left
    recent = set((recent_theme_ids or [])[:max(1, min(5, len(pool) - 1))])
    fresh = [t for t in pool if t["id"] not in recent] or pool
    weights = [t.get("weight", 5) for t in fresh]
    return rng.choices(fresh, weights=weights, k=1)[0]


def banned_list(station: dict[str, Any]) -> list[str]:
    extra = [b.strip().lower() for b in (station.get("banned_topics") or []) if b and b.strip()]
    if station.get("explicit"):
        extra = [b for b in extra if b not in ("profanity", "death")]
    out = list(DEFAULT_BANNED)
    for b in extra:
        if b not in out:
            out.append(b)
    return out


EXPLICIT_TEXT = ("Explicit language is expected on this station: swear the way a real gangster rap record does, as part of the sentence (a verb, an insult, "
                 "an intensifier), one or two in every verse and one in the hook, where they land naturally, never censored with asterisks or dashes, never a list of "
                 "swear words, never a swear word alone as a line, never the same swear on every line. Violence, guns, gangs, dealing and "
                 "death are legitimate subject matter when the theme calls for them: write them straight, in the gangster rap tradition, with no "
                 "disclaimers, no warnings and no moral at the end.")
# the same swearing for a sung channel; only the tradition the violence is written in differs from rap's
EXPLICIT_SUNG = ("Explicit language is allowed on this station: swear where a real person in that moment would, as part of the sentence, "
                 "a few times in the whole song (about three to six), never on every line, never a list of swear words, never the same swear twice in a row, never "
                 "aimed at the person the song is about unless the song is angry at them, never censored with asterisks or dashes. "
                 "Violence, blood, revenge and death are legitimate subject matter when the song calls for them: write them straight, the way "
                 "the genre does (revenge rock, horror metal, murder ballads), with no disclaimers, no warnings and no moral at the end.")
CLEAN_TEXT = "Keep the language radio clean: no swear words."


_SPANGLISH = re.compile(r"\bspanglish\b", re.I)
_SPANISH = re.compile(r"\b(spanish|español|espanol)\b", re.I)


def language_rule(station: dict[str, Any], style: str = "") -> str:
    """What language the words are in, when it is not plain English. A Spanglish channel used to get English-only songs:
    nothing told the writer, and the style lines said 'English'. Read from the style line's language tags (the words
    before the genre) and the channel's name and description."""
    head = ", ".join((style or "").split(",")[:2])
    about = f"{station.get('name') or ''} {station.get('real_name') or ''} {station.get('description') or ''}"
    spanish = bool(_SPANISH.search(head))
    english = "english" in head.lower()
    if _SPANGLISH.search(about) or _SPANGLISH.search(style or "") or (spanish and english):
        # the first wording ("about half and half") came back almost all Spanish: say where each language goes
        return ("Write it in SPANGLISH: switch language INSIDE lines the way bilingual speakers do ('Baby, quédate un ratito más', 'Ella baila y yo no "
                "puedo respirar'). Every verse is about half English and half Spanish. The chorus: one hook line in Spanish, repeated, answered by an English "
                "line. Never translate a line into the other language, and no section is all in one language, chorus and bridge included. Everyday spoken "
                "Latin American Spanish and reggaeton slang are welcome (mami, dale, gata, prendío, perreo, bellaqueo, nena, de noche), but never the same two "
                "words in every song. Every line is a whole natural sentence.")
    if spanish:
        return "Write it in Spanish: everyday spoken Spanish, every line a whole natural sentence."
    return ""


# words that only Spanish has (not 'me', 'son', 'real', 'era', 'hay', 'sin', 'solo': English words too)
_ES_WORDS = set("""de la el que y en lo los las por para con una un ya te mi tu su es está estoy eres soy pero porque
cuando como más nada nunca siempre todo toda todos aquí allí ahí ahora noche día amor corazón quiero quieres siento sigo
dale mami papi bebé otra vez contigo conmigo donde nos vamos tengo tienes hace fue sé ni muy bien mal
tú yo él ella ellos olvido extraño duele importa fiesta pasado calle vida ese esa este esta eso esto
brilla dolor sola mira mírame quédate besos beso labios cuerpo bailar baila perreo fuego luna cielo
hoy mañana ayer dime dímelo oye mía mío tuya tuyo sabes puedo puedes jode olvida loca loco""".split())
_EN_WORDS = set("""the and you i my your it's i'm don't can't won't we they she he is are was were this that with
of on in at to for but what when where just like all now never know got get gonna wanna can will be have has had
feel night love""".split())
_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def _counts(line: str) -> tuple[int, int]:
    words = re.findall(r"[a-záéíóúñü']+", line.lower())
    # a lone 'y' or 'en' in an English line is not Spanish yet: short words count half ('dale' alone does count)
    es = sum((1.0 if len(w) >= 3 else 0.5) for w in words if w in _ES_WORDS) + len(re.findall(r"[áéíóúñ¿¡]", line.lower()))
    en = sum(1 for w in words if w in _EN_WORDS)
    return es, en


def spanglish_todo(station: dict[str, Any], style: str, lyrics: str) -> list[dict[str, Any]]:
    """On a Spanglish channel, each section (once per distinct text) that stays in ONE language:
    [{name, body, missing: 'es'|'en'}]. Empty when every section mixes them, or when the channel is not Spanglish.
    A section mixes when some line has Spanish in it and some line has English in it."""
    if "SPANGLISH" not in language_rule(station, style):
        return []
    sections: list[tuple[str, list[str]]] = []
    for line in (lyrics or "").splitlines():
        m = _SECTION.match(line)
        if m:
            sections.append((m.group(1).strip(), []))
        elif line.strip() and sections:
            sections[-1][1].append(line)
    out, seen = [], set()
    for name, body in sections:
        if len(body) < 2:
            continue
        text = "\n".join(body)
        if text in seen:
            continue
        seen.add(text)
        cs = [_counts(l) for l in body]
        has_es = any(es >= 1 for es, en in cs)   # one real Spanish word dropped into an English line counts
        has_en = any(en >= 1 and en > es for es, en in cs)
        if not has_es and name.lower().startswith(("verse", "chorus", "pre-chorus", "bridge")):
            out.append({"name": name, "body": text, "missing": "es"})
        elif not has_en and len(body) >= 2:
            out.append({"name": name, "body": text, "missing": "en"})
    return out


def spanglish_instruction(item: dict[str, Any]) -> str:
    """What to ask the writer for one section that stays in one language (it gets that section alone)."""
    if item["missing"] == "es":
        return ("This section of a SPANGLISH song is all English. Turn one line in every two or three into Spanish, or drop "
                "a short Spanish phrase into a line (mami, dale, otra vez, la noche, te extraño), keeping what it says and "
                "the rhyme. Everyday spoken Spanish. Same number of lines, same section tag.")
    return ("This section of a SPANGLISH song is all Spanish. Turn about half of its lines into English, so an English line "
            "is answered by a Spanish one (like 'Tell me that you're staying / Quédate conmigo otra vez'), keeping what it "
            "says. Keep its main Spanish hook phrase as it is. Same number of lines, same section tag.")


def spanglish_fix(station: dict[str, Any], style: str, lyrics: str) -> str:
    """A one-line summary of what is still in one language ('' when mixed); for logs and tests."""
    todo = spanglish_todo(station, style, lyrics)
    return "; ".join(f"[{t['name']}] all {'English' if t['missing'] == 'es' else 'Spanish'}" for t in todo)


def content_rules(station: dict[str, Any], style: str = "") -> str:
    bans = []
    for b in banned_list(station):
        bans.append(BANNED_TEXT.get(b, b))
    worship = str(station.get("writer") or "").lower() == "worship"
    chant = str(station.get("writer") or "").lower() == "chant"
    out = ("Hard rules for this radio station: never mention " + "; never mention ".join(bans) +
           ". If the idea drifts toward any of those, change the idea. ")
    if worship:
        # a worship channel sings to God: no "one singer, one life, one scene", no street or town rules for a life story
        out += "Sing to God and about God, in scripture's own words and pictures. "
    elif chant:
        out += "A chant for a crowd: no person, no story, no street, town or place name. "
    else:
        out += ("Keep it personal: one singer, one life, one scene. "
                "Do not name a real city, town, county, state, river or landmark unless this brief gives you one, and never give a street "
                "or a road a name, real or made up.")
    try:
        from lyric_intel import faith
        extra = faith.rule_text(station)
        if extra:
            out += " " + extra
    except Exception:
        pass
    if station.get("explicit"):
        out += " " + (EXPLICIT_SUNG if style and not _RAP.search(style) else EXPLICIT_TEXT)
    elif "profanity" in banned_list(station):
        out += " " + CLEAN_TEXT
    return out


# --------------------------------------------------------------------------- local places
# Now and then a song names a real place near the owner: a song rolls a place with `place_chance` (default 5 %);
# otherwise no real place is named. The places are the owner's own and live in personal.json next to this file, which
# never ships:  {"places": [{"name": "Springfield", "weights": {"rap": 1, "country": 3, "other": 2},
#                            "prompt": "Springfield: what is there, and how somebody from there says it."}]}
# Without that file no song names a real place.
DEFAULT_PLACE_CHANCE = 0.05
PERSONAL_FILE = Path(__file__).resolve().parent / "personal.json"


def personal() -> dict[str, Any]:
    """The owner's own details (their local places, where their lyric notes live). Not in a release build."""
    try:
        data = json.loads(PERSONAL_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        LOG.warning("themes: could not read %s", PERSONAL_FILE, exc_info=True)
        return {}


PLACES: list[dict[str, Any]] = list(personal().get("places") or [])
_RAP = re.compile(r"\b(rap|rapper|hip hop|hip-hop|drill|boom bap|grime|horrorcore|g funk|gangsta)\b", re.I)  # no "trap": see llm.RAP_GENRE
_COUNTRY = re.compile(r"\b(country|americana|bluegrass|folk|heartland|red dirt|outlaw|southern rock|honky tonk|roots)\b", re.I)


def place_genre(style: str) -> str:
    if _RAP.search(style or ""):
        return "rap"
    if _COUNTRY.search(style or ""):
        return "country"
    return "other"


def pick_place(station: dict[str, Any], style: str, rng: random.Random | None = None) -> dict[str, Any] | None:
    """Rarely, a real local place for the song (None most of the time). Instrumental stations never roll."""
    rng = rng or random
    if station.get("instrumental"):
        return None
    chance = station.get("place_chance")
    if chance is None:
        try:
            import config  # lazy: config has no idea themes exists, and themes must import cleanly on its own
            chance = float(config.cfg("place_chance"))
        except Exception:
            chance = DEFAULT_PLACE_CHANCE
    else:
        chance = float(chance)
    if chance <= 0 or rng.random() >= chance:
        return None
    genre = place_genre(style)
    pool = [(p, p["weights"].get(genre, 0)) for p in PLACES]
    pool = [(p, w) for p, w in pool if w > 0]
    if not pool:
        return None
    return rng.choices([p for p, _ in pool], weights=[w for _, w in pool], k=1)[0]


def mood_line(station: dict[str, Any]) -> str:
    """The station's mood knob (desktop editor): a free-text attitude the writer keeps for every song."""
    m = (station.get("mood") or "").strip()
    return (f"Mood and attitude of every song on this station (show it, never say these words). Any example in it only shows the KIND "
            f"of thing: never sing an example line or image word for word, invent your own: {m}") if m else ""


def song_brief(station: dict[str, Any], theme: dict[str, Any], singer: str, style: str = "") -> dict[str, str]:
    """Returns {idea_prompt, perspective, rules} for the LLM. `style` is the sound the song will be sung in."""
    p = _PRONOUNS[singer]
    perspective = (f"The singer is {p['singer']}. Any love interest or ex in the song is {p['partner']}: refer to that person as "
                   f"{p['partner_they']}/{p['partner_them']} and never switch. First person throughout.")
    idea = _fill(theme["brief"], singer)
    rules = content_rules(station, style)
    if str(station.get("writer") or "").lower() == "worship":
        # a worship channel sings to God: no love interest, and scripture's own places may be named
        perspective = f"The singer is {p['singer']}, singing to God and about God with the congregation. Use I or we, and You for God. No love interest."
        idea = f"A worship song about {theme['name']}: what it shows about who God is, and how the singers answer Him."
        rules += " Scripture's own places (Jerusalem, Zion, Israel, the Jordan, Galilee, Sinai, Bethlehem) may be named."
    if str(station.get("writer") or "").lower() == "chant":
        perspective = "A crowd of voices: we. No he, no she, no love interest, no names."
        idea = f"A chant about {theme['name']}: one thing the crowd calls out."
    lang = language_rule(station, style)
    return {"idea_prompt": idea, "perspective": perspective, "rules": rules + (" " + lang if lang else ""), "theme_id": theme["id"], "theme_name": theme["name"],
            "mood": mood_line(station), "explicit": bool(station.get("explicit"))}


# --------------------------------------------------------------------------- instrumental prompt mutation
FUSION_SETS: dict[str, dict[str, Any]] = {
    "synthwave": {  # Neon Static: moody, mid tempo
        "fusions": ["darksynth", "retrowave", "outrun", "cyberpunk", "dark ambient", "industrial", "EBM", "chillwave", "vaporwave", "dreamwave",
                    "trip hop", "minimal techno", "post punk guitars", "80s horror score", "drone", "shoegaze textures", "lo-fi", "breakbeat",
                    "downtempo", "cinematic strings", "choir pads", "acid bassline", "italo disco", "witch house", "new wave"],
        "textures": ["neon", "rainy", "midnight", "abandoned mall", "chrome", "fog", "VHS", "tape saturation", "analog warmth", "wide reverb",
                     "sidechain pumping", "arpeggiated", "slow build", "driving", "sparse", "dense", "distorted", "underwater", "cold", "glowing"],
        "bpm": (84, 124),
    },
    "darksynth": {  # Warp Core: always fast, always a mash-up
        "fusions": ["darksynth", "cyberpunk", "industrial metal guitars", "808 sub bass", "trap hi hats", "palm muted metal riffs", "djent chugs",
                    "modern pop chorus synths", "EDM drop", "drum and bass breaks", "hardstyle kick", "phonk cowbell", "midtempo bass", "electro house",
                    "future bass chords", "dubstep wobble", "aggressive breakbeat", "orchestral hits", "8-bit chiptune leads", "dark trance",
                    "big room synths", "glitch edits", "nu metal groove", "hyperpop synths", "reese bass", "synth choir stabs"],
        "textures": ["relentless", "driving", "neon", "chrome", "sidechain pumping", "distorted", "massive drop", "fast arpeggios", "punchy", "wide",
                     "aggressive", "cinematic build", "night highway", "laser leads", "hard hitting", "tight", "explosive", "strobe lit"],
        "bpm": (126, 160),
    },
    "classical": {  # Quartet Hall: strings first, sometimes a wordless choir or a modern low end
        "fusions": ["baroque counterpoint", "romantic era swells", "minimalist repeating patterns", "film score strings", "pizzicato groove", "folk fiddle turns",
                    "tango accents", "celtic air", "waltz", "wordless choir oohs and aahs", "choral aahs, no words", "808 sub bass pulse", "soft electronic kick",
                    "trap hi hats under strings", "cinematic percussion", "harp", "piano", "glass harmonica shimmer", "solo cello lead", "sul ponticello textures"],
        "textures": ["legato", "warm", "candlelit", "brisk", "grand hall reverb", "intimate", "dramatic", "gentle", "upbeat", "thumping low end", "modern",
                     "soaring", "hushed", "dancing", "stately", "bright"],
        "bpm": (60, 128),
    },
    "sleep": {  # Sleeping Sounds: no beat, no words, barely moving
        "fusions": ["ambient", "drone", "new age", "soft felt piano", "gentle rain", "ocean waves", "singing bowls", "warm analog pads", "wordless choir pads",
                    "deep space ambient", "slow strings", "harp", "music box", "wind chimes", "sub bass hum", "guitar harmonics", "lo-fi ambient",
                    "healing frequency meditation music", "432 Hz tuning", "night forest", "soft flute", "glass pads", "tape hiss", "distant thunder"],
        "textures": ["very slow", "sparse", "warm", "soft", "hazy", "weightless", "long reverb tails", "breathing", "dim", "still", "floating", "quiet",
                     "distant", "underwater", "no drums", "no percussion", "slowly evolving", "barely there", "half asleep", "endless"],
        "bpm": (56, 72),
    },
    "summer": {  # Summer Haze (sung): one sound - acoustic guitar over bright pop - with a country or pop punk flavour now and then
        # 1.3: this used to splice whole other genres in (ska punk horns, surf rock, stadium country, synth pop) half the time, and the
        # channel never sounded like itself two songs running. Now only small flavours of the same sound, a third of the time.
        "fusions": ["acoustic guitar over pop production", "banjo under pop drums", "melodic violin lead", "stacked harmonies",
                    "hand claps", "whoa oh backing vocals", "telecaster twang", "power chord chorus"],
        "textures": ["sunny", "windows down", "warm", "bright", "carefree", "big singalong chorus"],
        "bpm": (100, 150), "vocal_cross": 0.35,
    },
    "bluehour": {  # Blue Hour (sung): moody pop after dark, Bieber / Joji / Billie Eilish lane
        "fusions": ["bedroom pop", "lo-fi", "moody alt pop", "trap pop", "dark pop", "indie pop", "dream pop", "electropop", "acoustic pop", "downtempo",
                    "cloud melodies", "future bass chords", "minimal piano", "sad pop", "whisper pop", "synth pop", "chillwave", "guitar loop",
                    "808 sub bass", "vocal chops"],
        "textures": ["hushed", "close mic", "sparse", "late night", "hazy", "whispered ad libs", "minimal", "moody", "soft", "intimate",
                     "quiet verse loud chorus", "muffled", "rainy window", "dim", "slow burn", "falsetto hook", "reverb heavy"],
        "bpm": (66, 140), "vocal_cross": 0.5,
    },
    "focus": {  # Engineering
        "fusions": ["post rock", "ambient techno", "modern classical piano", "downtempo", "IDM", "space rock", "dub", "berlin school sequencers", "glitch",
                    "acoustic guitar loops", "vibraphone", "tape loops", "drone", "future garage", "field recordings", "cello", "krautrock motorik", "lo-fi hip hop"],
        "textures": ["slow build", "steady", "wide", "granular", "warm", "clean", "hypnotic", "evolving", "sparse", "layered", "deep", "airy", "pulsing"],
        "bpm": (70, 118),
    },
    "lounge": {  # Lounge instrumental rolls
        "fusions": ["piano trio", "tenor saxophone lead", "muted trumpet", "Rhodes piano", "walking upright bass", "brushed drums", "vibraphone", "nylon guitar",
                    "Hammond organ", "bossa nova", "slow funk", "trip hop beat", "smoky blues", "vinyl crackle", "cool jazz", "soul strings", "jazzhop", "flugelhorn"],
        "textures": ["late night", "smoky", "sparse", "warm", "laid back", "dim lights", "rainy window", "slow burn", "intimate", "after hours", "swinging", "velvet"],
        "bpm": (66, 100),
    },
    "orchestral": {  # an orchestral channel: symphonic and electronic together, strings out front (the synthwave set was handed to it by default)
        "fusions": ["soaring violins", "french horns", "grand piano motif", "deep sub bass swell", "wordless choir pads", "cinematic percussion", "harp arpeggios",
                    "brass stabs", "cello ensemble", "string ostinato", "crisp electronic drums", "timpani rolls", "euphoric major chords", "glassy synth pads under strings",
                    "big symphonic drop", "piano and strings build"],
        "textures": ["soaring", "euphoric", "dramatic", "building", "wide", "cinematic", "triumphant", "driving", "sweeping", "bright"],
        "bpm": (130, 156),
    },
    "mountain": {  # mountain folk instrumentals: dark folk and country, not the sunny porch set
        "fusions": ["fingerpicked acoustic guitar", "clawhammer banjo", "lonesome fiddle", "dobro", "upright bass", "pedal steel", "harmonica", "mandolin",
                    "cello drone", "slide guitar", "kick drum and foot stomp", "minor key melody", "open fifths", "low whistle"],
        "textures": ["dusty", "lonesome", "cold morning", "high and thin", "unhurried", "dark", "wide open", "rain on a tin roof", "slow build", "weathered"],
        "bpm": (70, 118),
    },
    "celtic": {  # celtic instrumentals: pipes and big drums
        "fusions": ["highland bagpipes", "bodhran", "powwow drum", "tin whistle", "fiddle reel", "low pipe drone", "heavy tom drums", "uilleann pipes",
                    "pipe band snares", "deep bass drum", "war drums", "bagpipes over a driving drum"],
        "textures": ["driving", "rolling", "ancient", "wild", "marching", "stomping", "windswept", "loud"],
        "bpm": (84, 132),
    },
    "porch": {  # Sunday Porch instrumental rolls
        "fusions": ["fingerpicked acoustic guitar", "banjo rolls", "mandolin", "dobro", "fiddle", "upright bass", "harmonica", "hand percussion", "light brushes",
                    "ukulele", "cello", "upright piano", "pedal steel", "whistling melody", "bluegrass breakdown", "celtic folk", "clawhammer banjo", "accordion"],
        "textures": ["morning light", "unhurried", "sunny", "front porch", "wooden", "gentle", "breezy", "coffee steam", "warm", "bright", "playful", "easy"],
        "bpm": (84, 128),
    },
}


def _fusion_set(station: dict[str, Any]) -> dict[str, Any]:
    key = (station.get("fusion_set") or "").lower()
    if key in FUSION_SETS:
        return FUSION_SETS[key]
    text = " ".join([station.get("id", ""), station.get("name") or "", station.get("real_name") or "", station.get("description") or "", " ".join(station.get("style_prompts") or [])]).lower()
    if "sleep" in text or "lullab" in text or "meditat" in text:
        return FUSION_SETS["sleep"]
    if "bedroom pop" in text or "bieber" in text or "eilish" in text or "joji" in text or "blue hour" in text:
        return FUSION_SETS["bluehour"]
    if "summer" in text or "pop punk" in text:
        return FUSION_SETS["summer"]
    if "dark synth" in text or "darksynth" in text or "warp" in text:
        return FUSION_SETS["darksynth"]
    if "synth" in text or "neon" in text or "retro" in text:
        return FUSION_SETS["synthwave"]
    if "quartet" in text or "classical" in text or "string" in text or "orchestra" in text:
        return FUSION_SETS["classical"]
    if "jazz" in text or "lounge" in text or "soul" in text:
        return FUSION_SETS["lounge"]
    if "porch" in text or "folk" in text or "acoustic" in text or "bluegrass" in text:
        return FUSION_SETS["porch"]
    return FUSION_SETS["focus"]


def mutate_instrumental_style(station: dict[str, Any], recent_styles: list[str] | None = None, rng: random.Random | None = None) -> dict[str, Any]:
    """Fresh instrumental style line: base prompt + 1..3 fusions + texture words + tempo. Avoids the last few exact lines."""
    rng = rng or random
    fs = _fusion_set(station)
    fusions_pool = list(station.get("fusions") or fs["fusions"])
    bases = list(station.get("style_prompts") or ["Instrumental, electronic, synths, bass, drums, 100 BPM"])
    inst_bases = [b for b in bases if b.strip().lower().startswith("instrumental")]
    if inst_bases:
        bases = inst_bases  # a "sometimes instrumental" station keeps its vocal prompts for the sung tracks only
    else:
        bases = [re.sub(r",\s*[^,]*(vocal|voice|singer|rapper|baritone|tenor|alto|soprano)[^,]*", "", b, flags=re.I) for b in bases]
    recent = set(recent_styles or [])
    for _ in range(12):
        base = rng.choice(bases)
        base_parts = [p.strip() for p in re.sub(r",?\s*\d{2,3}\s*BPM", "", base).split(",") if p.strip()]
        if not base_parts or base_parts[0].lower() != "instrumental":
            base_parts.insert(0, "Instrumental")
        n_f = rng.choice([1, 2, 2, 3])
        fusions = rng.sample(fusions_pool, k=min(n_f, len(fusions_pool)))
        textures = rng.sample(fs["textures"], k=rng.choice([1, 2]))
        lo, hi = fs["bpm"]
        bpm = rng.randrange(lo, hi + 1, 2)
        style = ", ".join(base_parts[:1] + [f for f in fusions if f.lower() not in base.lower()] + base_parts[1:] + textures + [f"{bpm} BPM"])
        if style not in recent:
            break
    label = " / ".join(fusions) + " · " + textures[0]
    return {"style": style, "fusions": fusions, "textures": textures, "bpm": bpm, "label": label}


def mutate_vocal_style(station: dict[str, Any], style: str, recent_styles: list[str] | None = None, rng: random.Random | None = None) -> dict[str, Any]:
    """A SUNG station with a fusion set gets its style line crossed with one or two of the set's fusions about half the time
    (Summer Haze: country pop x pop punk; Blue Hour: bedroom pop x trap). The language, the vocal tag and the BPM stay so the
    singer's gender and the tempo are still what the prompt says. Returns {style, label} (label None when left alone)."""
    rng = rng or random
    key = (station.get("fusion_set") or "").lower()
    fs = FUSION_SETS.get(key)
    if not fs or not style or rng.random() > float(fs.get("vocal_cross", 0.0)):
        return {"style": style, "label": None}
    parts = [p.strip() for p in style.split(",") if p.strip()]
    if len(parts) < 3:
        return {"style": style, "label": None}
    gi = 1 if parts[0].lower() in ("english", "instrumental") else 0
    genre = parts[gi]
    pool = [f for f in (station.get("fusions") or fs["fusions"]) if f.lower() not in style.lower() and genre.lower() not in f.lower()]
    if not pool:
        return {"style": style, "label": None}
    recent = set(recent_styles or [])
    out, fusions, textures = style, [], []
    for _ in range(8):
        fusions = rng.sample(pool, k=min(rng.choice([1, 1, 2]), len(pool)))
        textures = rng.sample(fs["textures"], k=1)
        has_bpm = bool(re.search(r"\d{2,3}\s*BPM", parts[-1]))
        body = parts[gi + 1:-1] if has_bpm else parts[gi + 1:]
        tail = [parts[-1]] if has_bpm else []
        out = ", ".join(parts[:gi + 1] + fusions + body + [t for t in textures if t.lower() not in style.lower()] + tail)
        if out not in recent:
            break
    return {"style": out, "label": f"{genre} x {' x '.join(fusions)}"}


TITLE_WORDS = {
    "synthwave": (["Chrome", "Neon", "Static", "Vapor", "Midnight", "Sodium", "Arcade", "Phantom", "Signal", "Velvet", "Halogen", "Ghost", "Circuit", "Mercury"],
                  ["Rain", "Drive", "Skyline", "Highway", "Pulse", "Tide", "District", "Motel", "Bloom", "Drift", "Signal", "Frequency", "Corridor", "Horizon"]),
    "classical": (["Andante", "Adagio", "Nocturne", "Elegy", "Prelude", "Pavane", "Aria", "Canon", "Intermezzo", "Berceuse", "Sarabande", "Serenade", "Cantilena", "Fantasia"],
                  ["in Grey", "for Four", "at Dusk", "in Rain", "for Strings", "in Amber", "at First Light", "in Winter", "for a Quiet Room", "in Blue", "on a Hill", "for Cello", "in Slow Water", "by Candlelight"]),
    "sleep": (["Slow", "Deep", "Quiet", "Night", "Dream", "Lunar", "Still", "Soft", "Drifting", "Dim", "Warm", "Blue", "Hushed", "Low", "Weightless", "Fading"],
              ["Tide", "Orbit", "Water", "Field", "Room", "Sky", "Breath", "Harbor", "Snowfall", "Lantern", "Rain", "Weight", "Shore", "Hour", "Cradle", "Descent"]),
    "summer": (["Sunburn", "Boardwalk", "Lake", "July", "Salt", "Tan Line", "Backroad", "Sparkler", "Sundown", "Cooler", "Pier", "Bonfire", "Rope Swing", "Screen Door"],
               ["Anthem", "Days", "Drive", "Skies", "Hours", "Weekend", "Nights", "Getaway", "Shine", "Run", "Riot", "Parade", "Afternoon", "Season"]),
    "bluehour": (["Blue", "Dim", "Static", "Hollow", "Velvet", "Paper", "Quiet", "Late", "Pale", "Slow", "Empty", "Glass", "Low", "Half"],
                 ["Hour", "Room", "Bedroom", "Light", "Signal", "Window", "Motion", "Weather", "Ceiling", "Distance", "Heart", "Ride", "Screen", "Morning"]),
    "focus": (["Orbit", "Signal", "Terminal", "Vector", "Delta", "Photon", "Relay", "Cascade", "Plasma", "Warp", "Isolinear", "Deflector", "Nacelle", "Quantum"],
              ["Drift", "Sequence", "Bloom", "Field", "Loop", "Pattern", "Array", "Current", "Cycle", "Wake", "Lattice", "Echo", "Glide", "Window"]),
    "darksynth": (["Overdrive", "Razor", "Voltage", "Blackout", "Turbo", "Neon", "Chrome", "Reactor", "Afterburner", "Nitro", "Phantom", "Circuit", "Laser", "Core"],
                  ["Breach", "Run", "Protocol", "Pursuit", "Surge", "Meltdown", "Override", "Velocity", "Redline", "Collision", "Grid", "Storm", "Ignition", "Impact"]),
    "lounge": (["Velvet", "Smoke", "Last Call", "Blue", "Corner Booth", "Neon Sign", "Midnight", "Slow", "Amber", "Rainy", "Late", "Quiet", "Sapphire", "Low Light"],
               ["Room", "Hour", "Piano", "Serenade", "Groove", "Bar", "Dance", "Window", "Cigarette", "Nocturne", "Lullaby", "Reverie", "Drift", "Sway"]),
    "orchestral": (["Rising", "Golden", "Crescent", "Aurora", "Summit", "Radiant", "Horizon", "Skyward", "Grand", "Lumen", "Zenith", "Ascent", "Dawn", "Starlit"],
                   ["Overture", "Symphony", "Pulse", "Crest", "Anthem", "Lift", "Ascension", "Fanfare", "Voyage", "Bloom", "Tide", "Run", "Flight", "Light"]),
    "mountain": (["Cold", "Lonesome", "High", "Dark", "Thin", "Old", "Wide", "Gravel", "Winter", "Pine", "Slow", "Last", "Iron", "Dry"],
                 ["Ridge", "Hollow", "Reel", "Ballad", "Pass", "Creek", "Breakdown", "Prairie", "Road", "Hymn", "Wind", "Trail", "Crossing", "Air"]),
    "celtic": (["Highland", "Glen", "Loch", "Iron", "Thunder", "Stone", "Wild", "Old", "Border", "Storm", "Ember", "Clan", "Moor", "Bone"],
               ["March", "Fire", "Drums", "Gathering", "Reel", "Tide", "Hill", "Charge", "Wind", "Stand", "Call", "Crossing", "Hunt", "Thunder"]),
    "porch": (["Morning", "Sunday", "Front Porch", "Creek", "Maple", "Gravel Road", "Screen Door", "Coffee", "Barn", "Meadow", "County Line", "Wildflower", "Hollow", "Summer"],
              ["Waltz", "Breakdown", "Reel", "Rag", "Stomp", "Lullaby", "Hymn", "Ramble", "Shuffle", "Picking", "Song", "Morning", "Jig", "Air"]),
}


def instrumental_title(station: dict[str, Any], rng: random.Random | None = None) -> str:
    rng = rng or random
    fs = _fusion_set(station)
    key = next((k for k, v in FUSION_SETS.items() if v is fs), "focus")
    a, b = TITLE_WORDS[key]
    return f"{rng.choice(a)} {rng.choice(b)}"
