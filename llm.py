"""llm.py — lyric and style writer on this computer's OWN Ollama (127.0.0.1:11434, qwen2.5:14b Q4_K_M, ~9.5 GB VRAM).

The music app lives entirely on this computer. The model is asked for with a short keep_alive so it leaves the
graphics card a few minutes after planning; the radio planner waits for VRAM when a render is in flight (see
server.py). Follows the owner's lyric framework (plainspoken, 4–8 words a line, section tags, no emotion words).
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
import random
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import Any

LOG = logging.getLogger("tenforward.llm")

try:
    import craft  # distilled songwriting notes (craft/craft_notes.json); optional
except Exception:  # pragma: no cover
    craft = None


try:
    import guide  # the owner's own guide and verses (private files in craft/sources); optional
except Exception:  # pragma: no cover
    guide = None


def _outside() -> bool:
    """True while a writer outside the house writes this song: nothing private about the owner goes into its prompt."""
    return current_model() != "local"


def _guided() -> bool:
    return bool(guide and guide.available())


def craft_block(style: str = "", theme_text: str = "", station_text: str = "", instrumental: bool = False) -> str:
    """Core craft cards + a few matching topic cards, or '' when the notes are not installed."""
    if craft is None:
        return ""
    try:
        return craft.notes(style=style, theme_text=theme_text, station_text=station_text, instrumental=instrumental, core=not _guided(), max_cards=5 if _outside() else 2)
    except Exception as e:
        LOG.warning("craft notes failed: %s", e)
        return ""

BASE_URL = os.environ.get("TF_LLM_URL", "http://127.0.0.1:11434/v1")  # this computer's Ollama (tray app), local only
MODELS = [m for m in os.environ.get("TF_LLM_MODELS", "qwen2.5:14b").split(",") if m]
TIMEOUT = int(os.environ.get("TF_LLM_TIMEOUT", "180"))
# One request at a time: Ollama serves a single 20B model, so parallel planners would only queue up behind each
# other and trip the quick_ok probe. _last_ok lets quick_ok skip the probe when the model answered recently.
_LOCK = threading.Lock()
NUM_CTX = int(os.environ.get("TF_LLM_NUM_CTX", "12288"))  # with the owner's guide a full prompt is about 6k tokens and the song 1k
KEEP_ALIVE = os.environ.get("TF_LLM_KEEP_ALIVE", "10m")  # shares the graphics card with YuE2: leave VRAM a few minutes after planning
# Optional second brain on another box; empty by default because everything for this app stays on this computer.
FALLBACK_URL = os.environ.get("TF_LLM_FALLBACK_URL", "")
FALLBACK_MODEL = os.environ.get("TF_LLM_FALLBACK_MODEL", "")
# A gateway in front of the model may route by caller; this names the app to it.
HEADERS = {"Content-Type": "application/json", "X-Fleet-App": "ten-forward"}
BUSY_POLL_S, BUSY_WAIT_S = 10, 300   # a song in progress waits this long for a card to come free
_last_ok = 0.0
_primary_down_until = 0.0  # set when both probes on the primary fail; _chat skips the primary until then


def configure(url=None, models=None, num_ctx=None, keep_alive=None, timeout=None, fallback_url=None, fallback_model=None) -> None:
    """Point the writer at another server or model while it runs (the Settings tab writes these). Clears the cooldown."""
    global BASE_URL, MODELS, NUM_CTX, KEEP_ALIVE, TIMEOUT, FALLBACK_URL, FALLBACK_MODEL, _last_ok, _primary_down_until
    if url:
        BASE_URL = str(url).rstrip("/")
    if models is not None:
        if isinstance(models, str):
            models = [m.strip() for m in models.split(",") if m.strip()]
        MODELS = list(models) or MODELS
    if num_ctx:
        NUM_CTX = int(num_ctx)
    if keep_alive:
        KEEP_ALIVE = str(keep_alive)
    if timeout:
        TIMEOUT = int(timeout)
    FALLBACK_URL = str(fallback_url or "").rstrip("/")
    FALLBACK_MODEL = str(fallback_model or "")
    _last_ok = 0.0
    _primary_down_until = 0.0
    LOG.info("LLM: writer is %s on %s%s", MODELS[0] if MODELS else "(none)", BASE_URL,
             f", fallback {FALLBACK_MODEL} on {FALLBACK_URL}" if (FALLBACK_URL and FALLBACK_MODEL) else "")

LYRIC_RULES = """You write song lyrics for a lyrics-to-song AI (YuE2). Follow these rules exactly:
- Plainspoken, first person. Every line reads as spoken thought: something you would actually say out loud to a friend while telling them what happened. Show, do not name emotions (never write sad, happy, lonely, love as a feeling word).
- No poetic, abstract or metaphor-heavy lines. Say the plain thing: not "the silence screams your name" but "you never called me back".
- Name real, particular things that belong to THIS song's world: the idea, the station's mood and the genre decide what that world is (a party, a van, a wedding, a night shift, a hospital hallway, a road trip, a dumb dare, a group chat, a school reunion, whatever the idea says). Do not fall back on a job, a truck, a bill, a bar or somebody's mother unless the idea has one. Not set dressing. People are you, she, he, or what they are to the singer; real songs rarely call anybody by name. Never give a street, a road or a town a name, real or made up: name a place only when the song is given one. Never describe light (streetlights, the fridge light, light through the blinds, lights that flicker), and do not lean on echoes, whispers, shadows, ghosts, the silence, the air, faded memories, empty rooms, a clock ticking, or a sky being painted. Those are how machine lyrics sound.
- Never use these worn rhyme pairs: night/light, fire/desire, heart/apart, pain/rain, love/above, sky/high, forever/together, dreams/seems, true/you.
- Normal word order, the way it would be said. A thought may run on from one line into the next, and two lines that belong together are better than two short statements. No lists of nouns, no line that is only a picture, and never twist the word order to land a rhyme.
- The difference, line by line:
  NOT "Morning light bleeds through the glass"     SAY "I left before you woke up"
  NOT "The store's lights glow, a quiet buzz"      SAY "The cashier already knew my order"
  NOT "Autumn's breath is cold"                    SAY "It's October and you still ain't called"
  NOT "Every touch, every word, every sigh"        SAY "You laughed at every dumb thing I said"
  NOT "We splash in the water cool"                SAY "We jumped off the dock in our clothes"
  (These five lines only show the KIND of line. Never reuse them, and never reuse a line or image from the station mood or the idea word for word: say it your own way.)
- Verse lines 6 to 10 words, chorus lines shorter (4 to 7). 4 to 8 lines per section, line length even inside a section.
- Verses and choruses rhyme, mostly with near rhymes (stone/hope, home/alone, said/bed). Find the rhyme by rebuilding the whole line around a word that means something, so it still reads as something a person would say. NEVER tack a word onto the end of a line to make a rhyme (no 'I wait, light' or 'the grind feels phone').
- Eighth-grade language, clear and direct. One tone per song. No ellipses, no dashes, no filler syllables.
- Section tags on their own line, in square brackets, in this style: [Intro] [Verse 1] [Chorus] [Verse 2] [Bridge] [Chorus] [Outro]. Optional: [Pre-Chorus], [Verse 3].
- Repeat the chorus words when the chorus returns. Leave one blank line between sections.
- No production notes, no BPM, no key, no sound effect words, no instrument names inside the lyrics.
- Capitalize the first word of each line. No stage directions.
Output ONLY the lyrics with their section tags. No title line, no commentary, no code fences."""

# with the owner's guide installed (guide.py) this short sheet replaces LYRIC_RULES: only what the guide cannot know about this app
APP_RULES = """You write song lyrics for a lyrics-to-song AI (YuE2). The owner's songwriting guide below says how; this is what the radio needs:
- First person. The singer is in the story, telling it.
- Name real, particular things that belong to THIS song's world: its idea and its channel decide what that world is. Do not fall back on a truck, a bar, a bill or a coffee cup unless the idea has one. People are you, she, he; no first names. Never name a street, a road or a town unless the song is given one.
- Never describe light (streetlights, light through the blinds) and never lean on whispers, silence, the air, memories, empty rooms or clocks ticking.
- The difference, line by line:
  NOT "Morning light bleeds through the glass"     SAY "I left before you woke up"
  NOT "Every touch, every word, every sigh"        SAY "You laughed at every dumb thing I said"
  (These only show the KIND of line. Never reuse them, and never copy a line from the channel, the idea or the guide's examples.)
- Section tags on their own line in square brackets: [Intro] [Verse 1] [Chorus] [Verse 2] [Verse 3] [Bridge] [Outro], optional [Pre-Chorus]. Nothing else in square brackets: no cues, no instruments, no BPM. Parentheses are sung: only for a backing voice.
- Every chorus written out in full, the same words each time. One blank line between sections. Capitalize the first word of each line. No ellipses, no dashes.
Output ONLY the lyrics with their section tags. No title line, no commentary, no code fences."""

RAP_RULES = """You write rap lyrics for a lyrics-to-song AI (YuE2). Follow these rules exactly:
- First person, one persona, one voice the whole song. Confident, specific, streetwise; humor and menace both fine.
- Two lanes, pick one or blend them: gangster storytelling (the block, the come-up, loyalty and snakes, survival) or drip and charisma (cars, chains, designer, women, wins, the flex with wit). No R&B crooning, no love-ballad softness, no lessons at the end.
- Do not lean on the props every rap song reaches for: sirens, counting cash in the kitchen, "the game", "the streets", the night. Pick the specifics that belong to THIS story. Never rhyme night with light.
- Verses are 10 to 12 bars (never fewer than 10). A bar is one full line of 7 to 11 words with a steady spoken rhythm; keep bar length even inside a verse. Never write the same line twice in a verse, and never repeat a line three times in a row anywhere.
- Rhyme in couplets or 3 to 4 line chains. Use multisyllable rhymes and internal rhymes. Slant rhymes are fine. NEVER break a sentence or tack on a word just to rhyme.
- End each verse on a punchline (a flip, a boast, a picture that stings), and land one in the middle too. Never write the words "punchline", "bar" or "hook" inside a line.
- Concrete over vague: name the car, the block, the count, the brand, the hour, the food, the weather.
- The hook is 4 to 6 lines, catchy and simple, built from at least three DIFFERENT lines (never one phrase repeated four times), one of them the title phrase, repeated word for word every time it comes back.
- Nobody in the song has a first name: people are my boy, my cousin, the plug, the opp, she, he. Never name a street, a road or a block by a name.
- Ad-libs in parentheses at the end of a bar on at most one line in four, never on every line: (yeah) (uh) (what) (ayy) (okay).
- Section tags on their own line: [Intro] [Verse 1] [Hook] [Verse 2] [Hook] [Bridge] [Hook] [Outro]. One blank line between sections.
- No production notes, no BPM, no beat talk, no instrument names, no studio talk. The rapper lives the story.
- Capitalize the first word of each line.
Output ONLY the lyrics with their section tags. No title line, no commentary, no code fences."""

RAP_PERSONA = ("Persona: a street rapper in the classic mould of Tupac, DMX, Biggie, Nas, The Game, Lil Wayne and Hopsin, or a Chicago drill / "
               "mumble rap voice when the sound is trap. Two lanes, pick one or blend them: GANGSTER (the block, opps, guns, gangs, dealing, shootings, "
               "funerals, jail, loyalty and snakes, survival, told cold and specific like he was there) or "
               "DRIP / CHARISMA (cars, chains, designer, women, wins, the flex delivered with wit and confidence). Hard, vivid, unapologetic. "
               "Slang is the language. No R&B crooning, no love-ballad lines, no apologising, no warnings, no lessons at the end.")

RAP_EXPLICIT = ("Swear like a real gangster rap record does: as part of the sentence (a verb, an insult, an intensifier), one or two in every verse and "
                "one in the hook, where they land naturally, never censored with asterisks. Never list swear words, never a swear word alone as a line, never the "
                "same swear on every line. When the theme is violent (opps, a shooting, a fallen homie, the set) say what happened with the gun, the car, "
                "the block and the body count; this is fiction in the gangster rap tradition and it is written straight.")

# "trap" is not in here on purpose: "trap hi hats" is a drum sound on half the sung pop lines (Blue Hour and the owner's own pop channels),
# and matching it handed those songs the gangster rap rulebook and persona. Every rap line also says rap/rapper/hip hop/drill.
RAP_GENRE = re.compile(r"\b(rap|rapper|hip hop|hip-hop|drill|boom bap|grime|horrorcore|g funk|gangsta)\b", re.I)


_VOICE_FILE = Path(__file__).resolve().parent / "lyrics" / "_voice.txt"


def voice_examples() -> list[str]:
    """The owner's own hand-picked verses (lyrics/_voice.txt), one per entry. Empty in a release build,
    which leaves lyrics/ out - so the voice block simply is not sent there."""
    try:
        raw = _VOICE_FILE.read_text(encoding="utf-8")
    except OSError:
        return []
    body = "\n".join(l for l in raw.splitlines() if not l.lstrip().startswith("#"))
    return [b.strip() for b in body.split("\n---\n") if b.strip()]


def voice_block(rng=None) -> str:
    """ONE example of the voice, rotated per song so it can never become the new hoodie."""
    ex = voice_examples()
    if not ex:
        return ""
    pick = (rng or random).choice(ex)
    return ("THE VOICE TO WRITE IN. This is how these songs talk: plain words and real things, every line "
            "something a person would say out loud. Copy the VOICE only - never its words, names, places or subject, and "
            "keep this station's own genre and mood:\n" + pick)


VIVID_RULES = """You write summer pop song lyrics for a lyrics-to-song AI (YuE2). Follow these rules exactly:
- The singer is IN the story, talking to "you" (the one they like) or "we" (the crew), the way you would tell a friend about the best night of the summer: first person, present tense, contractions (we're, gonna, can't), plain spoken words. Every line is something a person could actually say out loud.
- The song is about ONE situation (a plan, a dare, sneaking out, getting caught, the last night before somebody leaves) and it goes somewhere: Verse 1 sets it up, Verse 2 raises the stakes or it goes a little wrong, the Bridge is the quiet moment right before the jump, the last Chorus lands it.
- One real, specific, slightly funny detail per verse, the kind that makes people laugh because it happened to them: something borrowed, broken, lost, dared or got caught doing. Invent it fresh for this song. Details, not decoration: no scenery lists.
- At most ONE comparison in the whole song, and only if it is funny or obvious. No poetry: no gleam, glow, flame, dream, soul, destiny, the sound, the scene, the space. Never personify the wind, the night, the sea or the town.
- The CHORUS is the hook: 4 to 6 SHORT lines (4 to 7 words), shorter than the verse lines, easy to shout with the windows down after one listen. The hook phrase opens the chorus and comes back as its last line. One shout-back in parentheses is welcome (a hey, a whoa-oh), never more than one per section.
- Rhyme every second line of a verse and most chorus lines, on the last word of a normal sentence. Near rhymes count and always beat forced ones. NEVER bend a sentence to land a rhyme: no reversed word order (upon the shore we stood), no word added at the end for the sound ("... of mine", "... in the night"), no vague noun picked because it rhymes. If nothing rhymes naturally, leave the line unrhymed.
- Never sad, never lonely, never longing from far away: joyful, a bit reckless, in love with the summer. No eating, chores, jobs, shop counters, phones, texting, or watching someone from across a room.
- No machine cliches: no echoes, whispers, shadows, ghosts, the silence, faded memories, empty rooms, clocks ticking, light through the blinds, the break of dawn, chasing the sun. Never use these rhyme pairs: night/light, fire/desire, heart/apart, pain/rain, love/above, forever/together, free/me, sky/fly.
- Verse lines 6 to 10 words; 4 to 8 lines per section. Whole spoken sentences with the little words in them (a, the, and, I'm, we're): never a clipped headline like "Engine coughs through trees". Never start more than two lines in a row with the same word. No full stop at the end of a line.
- Section tags on their own line, in square brackets, in this style: [Intro] [Verse 1] [Pre-Chorus] [Chorus] [Verse 2] [Pre-Chorus] [Chorus] [Bridge] [Chorus] [Outro]. The Pre-Chorus is optional: 2 lines that lift into the chorus.
- Repeat the chorus words when the chorus returns (the last one may change ONE line to land the story). Leave one blank line between sections.
- The Intro is 1 or 2 short lines or a chant (whoa-oh); the Outro is the hook sung again plus one shout, nothing new.
- No production notes, no BPM, no key, no sound effect words, no instrument names inside the lyrics.
- Capitalize the first word of each line. No stage directions.
Output ONLY the lyrics with their section tags. No title line, no commentary, no code fences."""

WORSHIP_RULES = """You write worship song lyrics for a lyrics-to-song AI (YuE2). Follow these rules exactly:
- The song is sung to God or about God: praise, thanks, awe, surrender, trust, a prayer, a celebration. Never a romantic partner, a date, a breakup, food, chores, phones or a job.
- Draw on scripture and its pictures: the Psalms, the sea parted, the shepherd and his sheep, the hills, the throne, the river, the rock, Zion and Jerusalem. Paraphrase scripture freely. The station mood says which faith the songs belong to and which names and pictures they use; follow it over this list.
- Congregational lines a room can sing back after one listen: short, strong, true. Sing to God as You and Your, or about Him as He and His, and use I or we for the singers.
- Each verse says one clear thing about who God is or what He has done. Do not string church cliches together.
- The chorus is the heart of the song: 2 to 4 lines that return word for word, often built on a repeated phrase (Holy, holy; We lift You high). The bridge builds: one short line sung 2 to 4 times.
- 4 to 9 words per line, 4 lines per verse. Rhyme where it comes naturally, never twist the word order for a rhyme.
- Section tags on their own line, in square brackets, in this style: [Intro] [Verse 1] [Chorus] [Verse 2] [Chorus] [Bridge] [Chorus] [Outro].
- Repeat the chorus words when the chorus returns. Leave one blank line between sections.
- No production notes, no BPM, no key, no sound effect words. No instrument names except the ones a Psalm itself names (trumpet, harp, timbrel).
- Capitalize the first word of each line and You, Your, He, His when they mean God. No stage directions.
- Words in another language are spelled out the way they sound in English letters, syllables joined by hyphens, as the station asks.
Output ONLY the lyrics with their section tags. No title line, no commentary, no code fences."""

CHANT_RULES = """You write a chant for a pipe band and a powwow drum group, for a lyrics-to-song AI (YuE2). Follow these rules exactly:
- Every line is 1 to 3 words, a call a crowd shouts back (Rise up. Drums of home. We ride. The old ones hear).
- Each section is 1 to 3 lines. The chorus is the same 1 or 2 lines every time it comes back.
- Put a vocable call (Hey ya. Heeey aaah. Ho. Aaah hey yo) on its own line between the English lines.
- No story, no he or she, no names, no jobs. Nothing from a modern life: no engine, brake, road, ditch, phone, deck, kitchen, truck, town.
- Only the drum, the fire, the hill, the sea, the wind, thunder, the glen, the old ones, the clan, the march.
- Never describe the pipes, the drum, the crowd or the singing. No rhyme needed. No punctuation except the hey and ho spelling.
- Section tags on their own line, in square brackets: [Intro] [Verse 1] [Chorus] [Verse 2] [Chorus] [Bridge] [Chorus] [Outro]. Leave one blank line between sections.
Output ONLY the chant with its section tags. No title line, no commentary, no code fences."""

CHANT_IDEA_RULES = ("You choose what one chant calls out, in one sentence: the gathering, the old ones, thunder, the march, a fire on the hill, "
                    "the sea. No people with names, no job, no vehicle, no story, nothing from a house or a road. Output only the sentence.")

WORSHIP_IDEA_RULES = ("You choose what one worship song is about, in two or three sentences: what about God this song praises (a name of God, "
                      "a Psalm, a story from scripture, a promise kept), the posture of the singers (thanks, awe, surrender, a cry for help, "
                      "a dance of celebration), and the one scripture picture the song is built on. Plain words. Never about a romantic "
                      "partner, food, chores or phones, and never about music itself. Output only the idea, no title, no commentary.")

VIVID_IDEA_RULES = ("You invent what happens in one summer pop song, in two sentences, written in third person. ONE simple situation "
                    "everybody has lived or wishes they had, with one thing that goes wrong or gets better: a dare, a plan, sneaking out, "
                    "getting caught, a road trip detour, a first kiss on the last night, the crew doing something dumb and great together. "
                    "Plain words, not a movie plot: two or three beats at most, and one funny or specific detail you invent for this song "
                    "(something borrowed, broken, lost or dared). Never trivial: no eating, chores, packing, moving house, fixing or building things, phones, sitting and waiting, or "
                    "watching through a window. People are he, she, or what they are to each other, not first names. Never name a street, a road or "
                    "a town. The setting is never a shop, a counter, a diner, a gas station, a job or a kitchen: it happens outdoors or on something "
                    "moving (a boat, a car, a pier, a roof, a fair, a lake, a field party). The idea is about a life, never about music: do not "
                    "mention songs, beats, studios, instruments or performing.\n"
                    "Then, on its own last line, the HOOK: 2 to 5 plain words the whole crowd would shout in the chorus, written as "
                    "Hook: <words>. A good hook is a dare, a promise, a command or a secret you would yell out of a car window, in "
                    "everyday words, never a place name and never the word summer. No title, no commentary.")

# A station's writer (station editor: Writer). "plain" is the original plainspoken rulebook and stays the default.
WRITERS = ("plain", "vivid", "worship", "chant")


def writer_of(station: dict[str, Any] | None) -> str:
    w = str((station or {}).get("writer") or "").strip().lower()
    return w if w in WRITERS else "plain"


# The guide's own rules for a VERSE (Dummy Guide ch. 3, 5-10, 13). The craft cards had a chorus card and no verse card, and the
# last thing every prompt said was "do not rhyme", so choruses followed the guide and verses came out as unrhymed lists of props.
# This block goes LAST in the prompt, after everything the channel has to say.
_VERSE_STORY = (
    "- Before writing, decide in one sentence what each verse does. If two of them do the same thing, one is not a verse yet. Verse 1: a real moment, who these two are "
    "and what happened. Verse 2: time moves, the other side of it, or a price is paid. Verse 3: the stakes rise or it pays off; a twist belongs here. "
    "The bridge says the one thing the verses did not.\n"
    "- Every line does a job: somebody does something TO somebody, says something, decides, finds out or admits. Moving a prop is not a story: setting "
    "down a glass, leaning on a wall, folding a coat, walking to a door, looking at the ground. If a line can be cut and nothing is lost, replace it.\n"
    "- One physical detail per verse that only this singer would notice, and it matters to the story.\n"
    "- Nobody is quoted: no quotation marks and no back-and-forth talk. Tell what was said the way you would tell a friend (You told me it was only dinner, then you wore the good shoes).\n"
    "- The last line of a verse leans into the first line of the chorus.\n")
VERSE_RULES = (
    "HOW TO WRITE THE VERSES (from the owner's guide; verses matter as much as the chorus, and these beat any rule above that disagrees):\n" + _VERSE_STORY +
    "- Rhyme: 4 or 8 lines a verse, in fours (or 6 as three pairs). Couplets (AABB) are the default; only lines 2 and 4 (ABCB) for a tender or plain-spoken song, or when the "
    "chorus is in couplets: the verses never rhyme in the same pattern as the chorus. Slant rhymes are welcome. Never rhyme a word with itself. The meaning comes first: when a "
    "rhyme bends the sentence or needs a word nobody would say there, rewrite both lines.\n"
    "- Meter: about 8 syllables a line (7 to 9; 3 to 5 in a short-line song, 9 to 11 in a story song), the same feel in every verse, so one melody fits them all. "
    "Say it out loud: it is somebody talking who happens to rhyme.")
VERSE_RULES_RAP = ("HOW TO WRITE THE VERSES (from the owner's guide; these beat any rule above that disagrees):\n" + _VERSE_STORY +
                   "- End rhymes in couplets or longer chains, near and multisyllable, with rhymes inside the line too; steady bars.")
VERSE_RULES_VIVID = "HOW TO WRITE THE VERSES (from the owner's guide):\n" + _VERSE_STORY.replace("The bridge says the one thing the verses did not.", "").replace(
    " Verse 3: the stakes rise or it pays off; a twist belongs here.", "")
VERSE_RULES_WORSHIP = ("HOW TO WRITE THE VERSES (from the owner's guide): each verse goes one step further than the one before it (who He is, what He has done, "
                       "how we answer) and leads into the chorus; lines 2 and 4 of every four rhyme, near rhymes welcome; every verse has the same shape, so it sings to the same tune.")
KEEP_VERSES = ("When a line in a verse is rewritten it keeps its job: the same place in the rhyme (if the old line rhymed with a neighbour, so does the new one, near rhyme is fine), "
               "about the same number of syllables, and it still moves the story.")


# the local model reads a long guide and then forgets its rhymes; said once more as the very last thing, it keeps them
RHYME_LAST = ("\n\nBEFORE YOU ANSWER: every verse rhymes. In each group of four lines, line 2 and line 4 end on words that rhyme by ear (or lines 1 and 2, then 3 and 4). "
              "Pick those end words first, then write lines of about 8 syllables that get there in plain speech. A verse whose lines do not rhyme is wrong.")


def verse_rules(style: str = "", writer: str = "plain") -> str:
    if writer == "chant":
        return ""
    if writer == "worship":
        return VERSE_RULES_WORSHIP
    if style and RAP_GENRE.search(style):
        return VERSE_RULES_RAP
    if writer == "vivid":
        return VERSE_RULES_VIVID
    return VERSE_RULES + (RHYME_LAST if current_model() == "local" else "")


def lyric_system_for(style: str, writer: str = "plain") -> str:
    """Worship has its own rulebook whatever the sound; rap gets its own (bars, hooks, punchlines); a vivid station gets the
    storyteller's rules; everything else uses the plainspoken sung-lyric rules."""
    if writer == "worship":
        return WORSHIP_RULES
    if writer == "chant":
        return CHANT_RULES
    if style and RAP_GENRE.search(style):
        return RAP_RULES + ("\n\n" + guide.short(style) if _guided() else "")
    if writer == "vivid":
        return VIVID_RULES
    if not _guided():
        return LYRIC_RULES
    # sized for who writes: the whole guide for Claude, the short form for the local model
    return APP_RULES + "\n\n" + (guide.rules(style, private=True) if _outside() else guide.rules_short(style))


def song_shape(style: str = "", writer: str = "plain", seconds: int | None = None) -> str:
    """The sections asked for. Three verses is the owner's rule for a sung song; a channel of short songs has room for two."""
    if style and RAP_GENRE.search(style) and writer not in ("worship", "chant"):
        return "[Intro] [Verse 1] [Hook] [Verse 2] [Hook] [Bridge] [Hook] [Outro], about 3 minutes; verses 10 to 12 bars"
    if writer == "plain" and int(seconds or 300) >= 240:
        return "[Intro] [Verse 1] [Chorus] [Verse 2] [Chorus] [Verse 3] [Bridge] [Chorus] [Outro], about 3 to 4 minutes"
    return "[Intro] [Verse 1] [Chorus] [Verse 2] [Chorus] [Bridge] [Chorus] [Outro], about 3 minutes"


STYLE_RULES = """You write the style prompt for a lyrics-to-song AI (YuE2). One line, comma separated tags in this order:
language, genre and subgenre, vocal character (gender, register, texture such as warm, husky, airy, clear), 3 to 6 instruments, mood words that describe sound not feelings (driving, laid back, sparse, lush), tempo as BPM.
Example: English, country rock, warm male baritone, acoustic rhythm guitar, pedal steel, upright bass, brushed drums, laid back groove, 92 BPM
Output ONLY that one line."""

TITLE_RULES = ("Give this song its title the way real songs get theirs: a short phrase, 2 to 5 words and never more, taken from "
               "the lyrics - the hook from the chorus if it has one. Lead with the thing in that phrase, not "
               "with She, He, I, I'm, You, We or They, and never a street name. Plain English words only: nothing made up, no symbols, no emoji. Output "
               "only the title, no quotes.")

_SMALL = {"the", "a", "an", "on", "in", "of", "to", "and", "at", "my", "your", "our", "her", "his", "with", "for", "from", "by", "that", "is"}


def _short_title(title: str) -> str:
    """Five words at most, cut where a phrase would end rather than mid-way ("...on the")."""
    words = title.split()
    if len(words) <= 5:
        return title
    words = words[:5]
    while len(words) > 2 and words[-1].lower().strip("',.!?") in _SMALL:
        words.pop()
    return " ".join(words)


def _ask(req, timeout: float, wait: float = 0) -> dict[str, Any]:
    """Send one request. 503 means the model is off its card for a render, not broken: ask again every few seconds for up to
    `wait` seconds instead of losing the song. Anything else fails at once, as before."""
    end, told = time.time() + wait, False
    while True:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 503 or time.time() + BUSY_POLL_S > end:
                raise
            if not told:
                told = True
                LOG.info("LLM: the model is off its card for a render; waiting up to %ds for it", int(wait))
            time.sleep(BUSY_POLL_S)


def _fallback_base() -> str:
    # the same /v1 trap the primary avoids: Ollama's native API is one level above the OpenAI-compatible root
    return re.sub(r"/v1/?$", "", (FALLBACK_URL or "").rstrip("/"))


def _fallback_resident() -> dict[str, Any] | None:
    """The fallback model's entry in the other box's /api/ps, or None if it is not loaded there.

    That box may be shared: other apps can depend on the model it keeps loaded. Asking it for a model that is not
    loaded, or at a different num_ctx, makes Ollama unload and reload it (minutes on an older card), and a caller
    that gives up sooner aborts that load for EVERYONE else waiting on it.
    So Ten Forward only ever uses the model exactly as it is already running there."""
    if not (FALLBACK_URL and FALLBACK_MODEL):
        return None
    try:
        with urllib.request.urlopen(_fallback_base() + "/api/ps", timeout=4) as r:
            for m in json.loads(r.read()).get("models") or []:
                if FALLBACK_MODEL in (m.get("name"), m.get("model")):
                    return m
    except Exception:
        pass
    return None


def _fallback_body_options(resident: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    """(options, keep_alive) that match the running model, so the request reuses it rather than reloading it."""
    opts: dict[str, Any] = {}
    if resident.get("context_length"):
        opts["num_ctx"] = int(resident["context_length"])
    keep: Any = None
    exp = str(resident.get("expires_at") or "")
    try:
        from datetime import datetime, timezone
        when = datetime.fromisoformat(re.sub(r"[.][0-9]+", "", exp).replace("Z", "+00:00"))   # Ollama sends nanoseconds
        left = (when - datetime.now(timezone.utc)).total_seconds()
        keep = -1 if left > 365 * 86400 else max(60, int(left))   # pinned stays pinned; otherwise its own expiry
    except Exception:
        keep = -1 if exp[:4].isdigit() and int(exp[:4]) > 2100 else None
    return opts, keep


def _native_base() -> str:
    # BASE_URL is the OpenAI-compatible root (.../v1); Ollama's native API lives one level up.
    return re.sub(r"/v1/?$", "", BASE_URL.rstrip("/"))


# --------------------------------------------------------------------------- which brain writes a channel's lyrics
# stations.writer_model: None / "local" = the model above; "sonnet" = Claude Sonnet 5.6 (medium) through claude_bridge.py, a small
# service on this machine's own loopback address that runs the owner's Claude Code CLI. The choice holds for one song (one thread).
WRITER_MODELS = {"local": "Local uncensored", "sonnet": "Claude Sonnet 5.6, medium"}
BRIDGE_URL = os.environ.get("TF_CLAUDE_BRIDGE_URL", "http://127.0.0.1:8461")
BRIDGE_TOKEN_FILE = os.environ.get("TF_CLAUDE_BRIDGE_TOKEN_FILE", "/etc/ten-forward/claude-bridge.token")
_BRAIN = threading.local()
_REFUSAL = re.compile(r"^\W*(?:i['\u2019]?m sorry,? |sorry,? )?(?:but )?(i (can['\u2019]?t|cannot|won['\u2019]?t|am unable to|['\u2019]?m not able to|['\u2019]?m unable to) "
                      r"(help (you )?(with|write|create)|write|create|generate|assist|provide|produce|fulfill|comply|engage))", re.I)


class LocalWriterDown(RuntimeError):
    """The local model could not write within the wait: its cards are taken, or it is not answering."""


def writer_model_of(station: dict[str, Any] | None) -> str:
    m = str((station or {}).get("writer_model") or "").strip().lower()
    return m if m in WRITER_MODELS else "local"


@contextmanager
def writing_for(station: dict[str, Any] | None, model: str = "", standin: str = ""):
    """Everything _chat writes inside this block uses the channel's writer model. The first failure sends the rest of the song local.
    `model` = another writer for this one song. `standin` is what radio.plan_song_for_station knows about Claude standing in for the
    local model: "offer" (it may, so a local model that is down raises LocalWriterDown instead of settling), "on" (it is), ""."""
    before = getattr(_BRAIN, "model", "local"), getattr(_BRAIN, "sid", ""), getattr(_BRAIN, "standin", "")
    _BRAIN.model, _BRAIN.sid, _BRAIN.standin = model or writer_model_of(station), (station or {}).get("id") or "", standin
    try:
        yield
    finally:
        _BRAIN.model, _BRAIN.sid, _BRAIN.standin = before


def standin() -> str:
    return getattr(_BRAIN, "standin", "")


def current_model() -> str:
    return getattr(_BRAIN, "model", "local")


def is_refusal(text: str) -> bool:
    return bool(_REFUSAL.match((text or "").strip()))


def bridge_ok() -> bool:
    try:
        with urllib.request.urlopen(BRIDGE_URL + "/health", timeout=3) as r:
            return bool(json.loads(r.read()).get("ok"))
    except Exception:
        return False


def _claude(messages: list[dict[str, str]], timeout: int) -> str:
    token = Path(BRIDGE_TOKEN_FILE).read_text(encoding="utf-8").strip()
    body = {"system": "\n\n".join(m["content"] for m in messages if m["role"] == "system"),
            "prompt": "\n\n".join(m["content"] for m in messages if m["role"] != "system")}
    req = urllib.request.Request(BRIDGE_URL + "/write", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Bridge-Token": token}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError((e.read() or b"").decode("utf-8", "replace")[:200] or str(e)) from None
    text = _strip_thinking(str(data.get("text") or ""))
    if not text:
        raise RuntimeError("empty answer")
    if is_refusal(text):
        raise RuntimeError("it declined to write this")
    return text


def helper_chat(messages: list[dict[str, str]], **kw) -> str:
    """The small jobs around a song (reading what a real song is about, a yes/no check): always the local model."""
    before = current_model()
    _BRAIN.model = "local"
    try:
        return _chat(messages, **kw)
    finally:
        _BRAIN.model = before


def _chat(messages: list[dict[str, str]], max_tokens: int = 1200, temperature: float = 0.9, model: str | None = None, timeout: int | None = None, max_models: int | None = None) -> str:
    """One question to the brain that writes this song: Claude when the channel asks for it (and it answers), else the local model."""
    if current_model() == "sonnet" and not model:
        try:
            try:
                return _claude(messages, 130)
            except Exception as e:
                if standin() != "on" or not bridge_ok():
                    raise
                LOG.warning("LLM: Claude, standing in for %s, did not answer (%s); asking once more", getattr(_BRAIN, "sid", "") or "a song", e)
                return _claude(messages, 130)        # nobody is behind it: the local model is why it was asked
        except Exception as e:
            LOG.warning("LLM: Claude did not write for %s (%s); the local model writes the rest of this song", getattr(_BRAIN, "sid", "") or "a song", e)
            _BRAIN.model = "local"
    return _chat_local(messages, max_tokens, temperature, model, timeout, max_models)


# the model now served on the AI box sometimes prints its own reasoning as the answer ("We need answer user's request. Need produce ...")
_LEAKED_THOUGHT = re.compile(r"^\W*(we (need|have|must|should) (to )?(answer|produce|write|output|respond|create|craft|rewrite|give|follow|generate|analy[sz]e)\b|need (to )?(answer|produce|write|output|rewrite)\b|"
                             r"(okay|ok|alright),? (so )?(the user|let me|i need)\b|the user (asks|wants|is asking|says|provided)\b|user (asks|wants)\b|let me (think|analy[sz]e)\b|here'?s a thinking process\b)", re.I)


def _chat_local(messages: list[dict[str, str]], max_tokens: int = 1200, temperature: float = 0.9, model: str | None = None, timeout: int | None = None, max_models: int | None = None) -> str:
    """Ollama native /api/chat. gpt-oss models get think="low" so the answer lands in content
    (the OpenAI-compatible endpoint leaks their reasoning into the reply)."""
    models = [model] if model else MODELS[: max_models or len(MODELS)]
    for attempt in range(3):
        with _LOCK:
            text = _chat_locked(models, messages, max_tokens, temperature, timeout)
        if not _LEAKED_THOUGHT.match(text):
            return text
        LOG.warning("LLM: the local model answered with its own reasoning; asking again (%d)", attempt + 1)
    raise RuntimeError("the local model kept answering with its reasoning instead of the text")


_LLAMA: dict[str, tuple[float, bool]] = {}


def _is_llama_server(base: str) -> bool:
    """The AI box answers Ollama's addresses but serves the writer with llama.cpp's llama-server. Asked once every ten minutes."""
    at, yes = _LLAMA.get(base, (0.0, False))
    if time.time() - at > 600:
        try:
            with urllib.request.urlopen(base + "/api/ps", timeout=4) as r:
                yes = any("llama-server" in str(m.get("engine")) for m in json.loads(r.read()).get("models") or [])
            _LLAMA[base] = (time.time(), yes)
        except Exception:
            pass                    # not reachable right now: keep what was known, ask again next time
    return yes


def _post_llama(base: str, body: dict[str, Any], timeout: float, wait: float = 0) -> dict[str, Any]:
    """The same request to llama-server's own address, in the shape /api/chat answers. Only there can its thinking be switched off:
    through /api/chat a full lyric prompt set it reasoning until the tokens or the time ran out (measured 2026-12-24: the same three
    prompts came back as lyrics here, and as a timeout or pages of reasoning there)."""
    o = body.get("options") or {}
    v1 = {"model": body["model"], "messages": body["messages"], "max_tokens": o.get("num_predict", 1200), "temperature": o.get("temperature", 0.9),
          "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(v1).encode(), headers=HEADERS, method="POST")
    c = (_ask(req, timeout, wait).get("choices") or [{}])[0]
    return {"message": c.get("message") or {}, "done_reason": c.get("finish_reason")}


def _chat_locked(models, messages, max_tokens, temperature, timeout) -> str:
    global _last_ok
    last_err: Exception | None = None
    wait = BUSY_WAIT_S if (timeout or TIMEOUT) >= 60 else 0     # a song waits for a render to end; the small checks around it do not
    targets = [(_native_base(), m) for m in models]
    if time.time() < _primary_down_until and _fallback_resident() is not None:     # no working fallback: ask the primary anyway
        LOG.info("LLM: primary brain in cooldown for %ds more; using the fallback directly", int(_primary_down_until - time.time()))
        targets = []
    if FALLBACK_URL and FALLBACK_MODEL:
        targets.append((_fallback_base(), FALLBACK_MODEL))
    for base, m in targets:
        body: dict[str, Any] = {"model": m, "messages": messages, "stream": False, "keep_alive": KEEP_ALIVE, "options": {"num_predict": max_tokens, "temperature": temperature, "num_ctx": NUM_CTX}}
        if base != _native_base():
            resident = _fallback_resident()
            if resident is None:
                LOG.warning("LLM: primary brain failed (%s); fallback %s is not loaded on %s, so it is left alone "
                            "(waking a shared model makes everyone on that box wait for the load)", last_err, m, base)
                continue
            opts, keep = _fallback_body_options(resident)
            body["options"] = {"num_predict": max_tokens, "temperature": temperature, **opts}
            if keep is None:
                body.pop("keep_alive", None)
            else:
                body["keep_alive"] = keep
            LOG.warning("LLM: primary brain failed (%s); using fallback %s on %s as it is running (num_ctx %s)",
                        last_err, m, base, opts.get("num_ctx", "its own"))
        if "gpt-oss" in m.lower():
            body["think"] = "low"
        req = urllib.request.Request(base + "/api/chat", data=json.dumps(body).encode(), headers=HEADERS, method="POST")
        try:
            if base == _native_base() and _is_llama_server(base):
                data = _post_llama(base, body, timeout or TIMEOUT, wait)
            else:
                data = _ask(req, timeout or TIMEOUT, wait)
            msg = data.get("message", {})
            content = (msg.get("content") or "").strip()
            if content:
                _last_ok = time.time()
                return _strip_thinking(content)
            if data.get("done_reason") == "length" and max_tokens < 6000:
                # gpt-oss spent the whole budget thinking: try once more with room to answer
                LOG.warning("LLM %s ran out of tokens while thinking (budget %d); retrying with %d", m, max_tokens, max_tokens * 3)
                body["options"]["num_predict"] = max_tokens * 3
                req = urllib.request.Request(base + "/api/chat", data=json.dumps(body).encode(), headers=HEADERS, method="POST")
                with urllib.request.urlopen(req, timeout=(timeout or TIMEOUT) * 2) as r:
                    data = json.loads(r.read())
                content = ((data.get("message") or {}).get("content") or "").strip()
                if content:
                    _last_ok = time.time()
                    return _strip_thinking(content)
            last_err = RuntimeError(f"{m}: empty reply (done_reason={data.get('done_reason')})")
        except Exception as e:  # try next model
            last_err = e
            LOG.warning("LLM %s failed: %s", m, e)
    raise LocalWriterDown(f"all LLM models failed: {last_err}")


def _strip_thinking(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"<\|channel\|>.*?<\|message\|>", "", text, flags=re.S)
    text = text.replace("```", "").strip()
    return text


_CJK = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef]+")


def tidy_title(title: str) -> str:
    """Only real letters, digits, spaces and ordinary punctuation. The model has handed back titles like
    'Gone Leaving' followed by subscript and currency symbols, and CJK-stripping alone let them through."""
    import unicodedata
    t = (title or "").replace("\u2019", "'").replace("\u2018", "'")
    keep = []
    for ch in t:
        cat = unicodedata.category(ch)
        if cat in ("Lu", "Ll", "Lt", "Nd") or ch == " " or ch in "'-&!?,.":
            keep.append(ch)
    return re.sub(r"\s{2,}", " ", "".join(keep)).strip(" -,.")


def strip_cjk(text: str) -> str:
    """qwen2.5 sometimes slips a Chinese word into an English line; drop it and tidy the spacing."""
    out = _CJK.sub("", text or "")
    return re.sub(r"[ \t]{2,}", " ", out).strip()


_SECTION_TAG = re.compile(r"^(intro|verse|pre.?chorus|chorus|hook|bridge|outro|refrain|breakdown|interlude|instrumental|solo|drop|build|post.?chorus)\b", re.I)
# rule text the small writer sometimes sings back, and stage directions that are not words to sing
_LEAKED_LINE = re.compile(r"(every (four|4) bars|punchline lands|\bpunchline\b|^\W*ad-?libs?\b|\bone real detail\b|\bno (first|road|street|last) names?\b|\bnobody (here )?(is )?(called|named)\b|^\W*\((beat|music|bass|guitar|drums?)\b[^)]*\)\W*$)", re.I)
_SWEARS = {"fuck", "shit", "bitch", "ass", "damn", "motherfucker", "hell", "fucking", "bitches", "asshole", "dick", "cunt", "pussy"}


def _swear_list(line: str) -> bool:
    """'Fuck, shit, bitch, ass, damn, motherfucker, hell' sung as a hook: the rule's own list handed back."""
    words = re.findall(r"[a-z']+", line.lower())
    return len(words) >= 3 and all(w in _SWEARS for w in words)


def _line_key(line: str) -> str:
    return re.sub(r"[^a-z0-9' ]", "", re.sub(r"\([^)]*\)", "", line.lower())).strip()


def clean_lyrics(text: str) -> str:
    lines = []
    for raw in text.splitlines():
        line = strip_cjk(raw).rstrip()
        if not line.strip():
            lines.append("")
            continue
        if re.match(r"^\s*(title|lyrics)\s*[:\-]", line, re.I):
            continue
        m = re.match(r"^\s*\[(.+?)\]\s*$", line)
        if m:
            tag = m.group(1).strip()
            if not _SECTION_TAG.match(tag):
                continue        # [Screamed] / [Clean] / [Beat builds] before single lines made 40 sections of one line each
            tag = re.sub(r"\s+", " ", tag)
            tag = tag[:1].upper() + tag[1:]
            lines.append(f"[{tag}]")
            continue
        line = line.replace("**", "").strip().strip("*").strip()
        line = re.sub(r"^(intro|outro|verse \d*|chorus|hook|bridge)\s*:\s*", "", line, flags=re.I)
        if not line or _LEAKED_LINE.search(line) or _swear_list(line):
            continue
        lines.append(line[:1].upper() + line[1:] if line else line)
    out = "\n".join(lines).strip()
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = re.sub(r"(?m)^(\[[^\]\n]+\])[ \t]*\n[ \t]*\n+(?=\S)", r"\1\n", out)    # no blank line between a tag and its first line
    return _drop_double_block(out)


def _drop_double_block(text: str) -> str:
    """A tagless block that is word for word the section after it ('Verse 1' printed twice) is one copy too many."""
    blocks = re.split(r"\n\s*\n", text.strip())
    if len(blocks) >= 2 and not blocks[0].lstrip().startswith("["):
        nxt = blocks[1].splitlines()
        if nxt and nxt[0].startswith("[") and [_line_key(l) for l in blocks[0].splitlines()] == [_line_key(l) for l in nxt[1:]]:
            blocks = blocks[1:]
    return "\n\n".join(blocks)


def loop_score(lyrics: str) -> float:
    """How much of a draft is the same lines again, 0 = none. A chorus that returns word for word does not count (identical
    sections are folded first); what counts is a line sung three times in a row, a verse that is another verse, and a song
    that is a few lines said over and over ('We pull up, we pull up, we pull up, we pull up': 6 of 30 rap songs)."""
    sections, cur = [], []
    for raw in lyrics.splitlines():
        s = raw.strip()
        if s.startswith("["):
            if cur:
                sections.append(cur)
            cur = []
        elif s:
            cur.append(_line_key(s))
    if cur:
        sections.append(cur)
    seen, uniq = set(), []
    for sec in sections:
        k = tuple(sec)
        if k and k not in seen:
            seen.add(k)
            uniq.append(sec)
    flat = [k for sec in uniq for k in sec if k]
    if len(flat) < 6:
        return 0.0
    dup = 1 - len(set(flat)) / len(flat)
    run = 0
    for sec in sections:
        for a, b, c in zip(sec, sec[1:], sec[2:]):
            if a == b == c:
                run += 1
    # one line is not allowed more than 4 times once the identical sections are folded away
    worst = max((flat.count(k) for k in set(flat)), default=0)
    return round(dup + (0.3 if run else 0.0) + (0.3 if worst >= 5 else 0.0), 2)


LOOP_LIMIT = 0.34


def has_structure(lyrics: str) -> bool:
    tags = [l.strip().lower() for l in lyrics.splitlines() if l.strip().startswith("[")]
    return any(t.startswith("[verse") for t in tags) and any(t.startswith(("[chorus", "[hook", "[refrain")) for t in tags)


def write_lyrics(topic: str, mood: str = "", style: str = "", length: str = "standard", extra_rules: str = "", instrumental: bool = False) -> str:
    if instrumental:
        return "[Intro]\n[Verse]\n[Chorus]\n[Verse]\n[Chorus]\n[Bridge]\n[Chorus]\n[Outro]"
    structure = {
        "short": "[Verse 1] [Chorus] [Verse 2] [Chorus], about 90 seconds of singing",
        "standard": song_shape(style),
        "long": "[Intro] [Verse 1] [Pre-Chorus] [Chorus] [Verse 2] [Pre-Chorus] [Chorus] [Bridge] [Chorus] [Outro], about 4 minutes (needs a 300 s duration)",
    }.get(length, "[Intro] [Verse 1] [Chorus] [Verse 2] [Chorus] [Bridge] [Chorus] [Outro]")
    user = f"Topic or idea: {topic.strip() or 'a night that felt like it mattered'}\n"
    if mood:
        user += f"Mood of the song (do not use these words literally, show them): {mood}\n"
    if style:
        user += f"Musical style it will be sung in: {style}\n"
    user += f"Structure: {structure}\n"
    if extra_rules:
        user += f"Extra instructions: {extra_rules}\n"
    user += "\n" + verse_rules(style)
    system = lyric_system_for(style)
    notes = craft_block(style, f"{topic} {mood}")
    if notes:
        system += "\n\n" + notes
    text = _chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=2500)
    return fix_verses(clean_lyrics(text), style)


def improve_lyrics(lyrics: str, instruction: str) -> str:
    user = f"Rewrite these lyrics. Instruction: {instruction}\nKeep the section tags. Keep what works.\n\n{lyrics}"
    notes = craft_block("", instruction)
    text = _chat([{"role": "system", "content": lyric_system_for("") + ("\n\n" + notes if notes else "") + "\n\n" + VERSE_RULES}, {"role": "user", "content": user}], max_tokens=2500, temperature=0.7)
    return clean_lyrics(text)


def suggest_style(description: str, lyrics: str = "") -> str:
    user = f"Description of the song wanted: {description.strip() or 'something that fits the lyrics'}"
    if craft is not None:
        try:
            words = re.findall(r"[a-z&\- ]{3,}", (description or "").lower())
            pairs = []
            for g in craft.genre_names():
                if g in (description or "").lower():
                    pairs = craft.genre_pairs(g)
                    if pairs:
                        user += f"\nStyles that pair well with {g}: {', '.join(pairs)} (use at most one)."
                        break
        except Exception:
            pass
    if lyrics:
        user += f"\n\nLyrics:\n{lyrics[:1500]}"
    text = _chat([{"role": "system", "content": STYLE_RULES}, {"role": "user", "content": user}], max_tokens=120, temperature=0.8)
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line.strip().strip('"').strip()


def ask_json(system: str, user: str, max_tokens: int = 1600, temperature: float = 0.8, timeout: int = 150) -> str:
    """One question, one json answer, asked of the pinned model. The caller parses and repairs it: this is used
    by the channel wizard, where a person is waiting, not by anything the radio does on its own."""
    return _chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                 max_tokens=max_tokens, temperature=temperature, timeout=timeout, max_models=2)


def title_for(lyrics: str, fallback: str = "Untitled", avoid: list[str] | None = None, not_starting: list[str] | None = None) -> str:
    try:
        user = lyrics[:1200]
        if avoid:
            user = "Titles already taken on this station, do not use any of them or a near copy: " + "; ".join(a for a in avoid[:20] if a) + "\n\n" + user
        if not_starting:
            user = ("This station's recent titles keep starting the same way. Do not start this title with any of these words: "
                    + ", ".join(not_starting) + "\n\n" + user)
        text = _chat([{"role": "system", "content": TITLE_RULES}, {"role": "user", "content": user}], max_tokens=80, temperature=0.8 if (avoid or not_starting) else 0.6)
        title = strip_cjk(text.strip().splitlines()[0]).strip().strip('"').strip("*").strip()
        title = tidy_title(re.sub(r"[\\/:*?\"<>|]", "", title))
        if len(title.split()) > 5:
            # asked for 2 to 5 and got a sentence: once more, then cut it cleanly
            again = _chat([{"role": "system", "content": TITLE_RULES},
                           {"role": "user", "content": f"That title is too long: {title}\nGive a shorter one, 2 to 5 words, "
                                                       f"from these lyrics.\n\n{lyrics[:1200]}"}],
                          max_tokens=80, temperature=0.6)
            shorter = tidy_title(strip_cjk((again or "").strip().splitlines()[0] if (again or "").strip() else "").strip('"*'))
            title = shorter if 2 <= len(shorter.split()) <= 5 else _short_title(title)
        if len(title) < 2:
            first = next((l.strip() for l in lyrics.splitlines() if l.strip() and not l.strip().startswith("[")), "")
            title = strip_cjk(first)[:40] or fallback
        return title[:60] or fallback
    except Exception:
        return fallback


STORY_IDEA_RULES = ("You invent what happens in one song, in two or three sentences, written in third person. Something has to HAPPEN: "
                    "people doing something with each other or to each other - something said, a plan, a dare, a mistake, a choice - "
                    "and how it turned out. Tell it the way the singer would tell a friend what happened, with a detail or two a person "
                    "would really mention (who said what and what the other one answered, who was there, something particular to THIS station's world). "
                    "Do not fall back on a boss, a job, a truck, a diner, a coffee shop, a bill or a receipt unless the station or the theme asks for one; "
                    "the station description, its mood and the theme say what world the song lives in, and the idea stays inside that world and on that theme. People are he, she, or what they are to each other, "
                    "not first names. Never a still picture: nobody just stands, sits, "
                    "leans, stares or watches; nothing is seen from across a street or a room or through a window; no glow, nothing dimly "
                    "lit, no light, no appliance humming. Never name a street, a road or a town. No emotion words. The idea is about a "
                    "life, never about music: do not mention songs, beats, verses, studios, instruments, tempo, BPM or performing. "
                    "The idea is about what people DO and SAY to each other, not about an object: never build it on something handed over or left behind (a key, a ring, "
                    "an envelope, a ledger, a deed, a ticket, a box) and describe nothing as heavy, rusted, scarred, brass or mahogany. "
                    "Never open with a time of day or the weather. No swear words in the idea (swearing belongs to the lyrics), and no first person: "
                    "he, she, they. End on a full sentence. "
                    "Output only the idea, no title, no commentary.")


def _finish_idea(text: str) -> str:
    """An idea cut off at the token limit ('We drove back with the windows dow') is trimmed to its last whole sentence."""
    t = (text or "").strip()
    if not t or t[-1] in ".!?\"'":
        return t
    cut = max(t.rfind(". "), t.rfind("! "), t.rfind("? "), t.rfind("."))
    return t[:cut + 1].strip() if cut > 40 else t


def invent_song(station: dict[str, Any], recent_titles: list[str] | None = None, brief: dict[str, str] | None = None, style: str = "",
                recent_ideas: list[str] | None = None, idea_block: str = "", lyric_block: str = "",
                idea_check=None, classic: bool = False, story_turn: str = "", idea_score=None) -> dict[str, str]:
    """For radio: returns {topic, lyrics, style, title} for a station. `brief` (from themes.song_brief) carries the
    theme idea, the singer perspective and the content rules; without it the station description alone is used.
    `recent_ideas` are the scenes of the station's last songs: the writer is told to go somewhere else.
    `idea_block` / `lyric_block` come from lyric_intel: what this channel has been leaning on lately and where to go instead.
    `idea_check` is handed the scene once and may ask, once, for a different one.
    `classic` keeps the pre-1.3 idea writer (a scene, not a story) for a channel that is listed as keeping it;
    `story_turn` is this song's one suggested turn of events (radio.story_turn rotates them per channel)."""
    desc = station.get("description") or station.get("name") or "a song"
    prompts = station.get("style_prompts") or []
    style = style or (prompts[0] if prompts else "")
    avoid = ""
    if recent_titles:
        avoid = "Titles already used on this station (do not reuse them or their subjects): " + "; ".join(t for t in recent_titles[:14] if t) + "\n"
    if recent_ideas:
        avoid += ("Scenes already written for this station. Do NOT reuse their setting, their objects or their images; put this song somewhere else, "
                  "with different things in it:\n" + "\n".join("- " + str(t)[:220] for t in recent_ideas[:8]) + "\n")
    avoid += ("The theme text and the station description both list example images: they only show the KIND of thing this "
              "station is about. Use at most ONE of them in a song, and most songs should use none - a station that says "
              "'headlights on a two lane road' does not want headlights in every song. Invent the rest. "
              "Do not open the idea with the sun, the sky or the weather.")
    brief = brief or {}
    rules = brief.get("rules", "Never mention politics or sports.")
    perspective = brief.get("perspective", "")
    idea_seed = brief.get("idea_prompt", "")
    mood = brief.get("mood") or ""
    explicit = bool(brief.get("explicit") or station.get("explicit"))
    nl = "\n"
    # Radio planning runs unattended: short timeouts, the pinned model only, so a slow second box never stalls the station.
    system_idea = ("You invent one specific, concrete song idea in two or three sentences: a scene, a person, a place, a small event, "
                   "a detail or two that a person would actually mention if they were telling this story to a friend (a name, a job, a car, "
                   "a bill, who said what) - never set dressing like light through a window or an appliance humming, and never an invented "
                   "street or town name - written in third person. No emotion words. The idea is about a life, never about music: do not mention "
                   "songs, beats, verses, studios, instruments, tempo, BPM or performing. Output only the idea, no title, no commentary." + nl + rules)
    if not classic:
        system_idea = STORY_IDEA_RULES + nl + rules
    writer = writer_of(station)
    if writer == "worship":
        system_idea = WORSHIP_IDEA_RULES + nl + rules
    elif writer == "vivid":
        system_idea = VIVID_IDEA_RULES + nl + rules
    elif writer == "chant":
        system_idea = CHANT_IDEA_RULES + nl + rules
    genre = (style.split(",")[1].strip() if style and "," in style else style) or "pop"
    channel = brief.get("channel") or ""       # the channel's own rules as one binding block (channel_rules.block)
    user_idea = (channel + nl if channel else f"Radio station mood: {desc}{nl}") + f"Genre it will be sung in (for tone only, do not mention it): {genre}{nl}"
    if RAP_GENRE.search(style or ""):
        user_idea += RAP_PERSONA + (" The idea is a street story or a flex scene with names, streets, cars and amounts." if classic else
                                    " The idea is a street story or a flex scene with cars, amounts and who did what, and something that happens in it, on the theme given (a shootout is a shootout, opps are beef: not a family or a romance scene).") + nl
        if explicit:
            user_idea += "The idea itself has no swear words in it; the swearing belongs to the lyrics." + nl
    if mood and not channel:
        user_idea += mood + nl
    if brief.get("lane"):
        user_idea += brief["lane"] + nl
    if idea_seed:
        user_idea += f"Theme to build the idea on: {idea_seed}{nl}"
    if perspective:
        user_idea += perspective + nl
    if brief.get("place"):
        user_idea += f"Place for this song (the one real place allowed): {brief['place']}{nl}"
    if story_turn and not classic and writer not in ("worship", "chant"):
        user_idea += f"What happens in this song (a suggestion: use it if it fits the theme, bend it if it does not): {story_turn}{nl}"
    user_idea += avoid
    if idea_block:
        user_idea += nl + idea_block
    topic_text = _chat([{"role": "system", "content": system_idea}, {"role": "user", "content": user_idea}],
                       max_tokens=500, temperature=1.0, timeout=150, max_models=2)
    if idea_check:
        # the scene is compared with the ones this channel has already written; at most one more try, or two when
        # the caller can score ideas (idea_score: lower is better) - a retry can come back worse than the first,
        # so the best one seen is kept
        again = idea_check(topic_text)
        tries = 2 if idea_score else 1
        best, best_s = topic_text, (idea_score(topic_text) if idea_score else 0)
        while again and tries > 0:
            tries -= 1
            cand = _chat([{"role": "system", "content": system_idea},
                          {"role": "user", "content": user_idea + nl + again}],
                         max_tokens=500, temperature=1.05, timeout=150, max_models=2)
            if idea_score is None:
                best = cand
                break
            s = idea_score(cand)
            if s <= best_s:          # a tie goes to the new one: the memory may have asked for a different scene
                best, best_s = cand, s
            again = idea_check(cand)
        topic_text = best
    if is_refusal(topic_text):
        raise RuntimeError("the writer declined the idea")
    hook = ""
    if writer == "vivid":
        topic_text, hook = split_hook(topic_text)
    topic_text = _finish_idea(topic_text)
    if writer == "worship":
        topic_text = _worship_idea(topic_text, system_idea, user_idea)
    if station.get("instrumental"):
        lyrics = write_lyrics("", instrumental=True)
    else:
        user = f"Topic or idea: {topic_text.strip()}{nl}"
        if RAP_GENRE.search(style or ""):
            user += RAP_PERSONA + nl
            if explicit:
                user += RAP_EXPLICIT + nl
        if mood and not channel:
            user += mood + nl
        if brief.get("lane"):
            user += brief["lane"] + nl
        if perspective:
            user += perspective + nl
        if brief.get("place"):
            user += f"Place for this song (the one real place allowed; name it once or twice at most, in a verse, never in the title, the chorus, the intro or the outro): {brief['place']}{nl}"
        user += ((channel + nl if channel else f"Sound of the station (do not use these words literally): {desc}{nl}") + f"Genre it will be sung in: {genre}{nl}"
                 f"Structure: {song_shape(style, writer, station.get('duration_s'))}{nl}{rules}{nl}")
        if writer == "worship":
            user += ("The chorus is 2 to 4 lines and returns word for word. Sing to God and about God the whole way through; "
                     "vary the verses, each one says something new about Him.")
            try:
                from lyric_intel import hebrew
                if hebrew.sings(station):
                    # the model invents meanings for Hebrew ("Hee-neh-nee" came out as "that is good"): it may only copy real lines
                    user += (" Hebrew: a line sung in Hebrew must be copied EXACTLY, spelling included, from this list of real scripture "
                             "lines and used only with its meaning, followed by the English; never write any other Hebrew or "
                             "foreign-sounding word: " + hebrew.glossary() + ".")
            except Exception:
                pass
        elif writer == "chant":
            user += "Chant only: lines of one to three words, a vocable call between them, the same one or two chorus lines every time. No story, no he or she."
        elif writer == "vivid":
            if hook:
                user += (f"The hook is \"{hook}\": the chorus opens with it and ends with it, and it is the line everyone remembers. ")
            user += ("The chorus is 4 to 6 short lines a crowd can shout back. Tell what happens, with the quiet moment before the jump in "
                     "the bridge. Never mention the song, the beat, writing lyrics, the studio, instruments or tempo. Do not reuse the same "
                     "image more than twice. The first line of Verse 1 drops us into the action, never the sun, the sky or the weather. "
                     "Read every line back: if it only exists to rhyme, or you would never say it to a friend, say it plainly instead.")
        else:
            user += ("The chorus is 4 short lines, or 8 built as 4 and 4. Every line is something a person would say out loud. The singer lives the scene: never mention the song, the beat, "
                     "writing lyrics, the studio, instruments or tempo. Vary the lines; do not reuse the same image more than twice. "
                     "The first line of Verse 1 is an action or an object, never the sun, the sky, the weather or the time of day. "
                     "Stay inside the one scene of the idea; do not add a lake, a truck, a beach or a bonfire unless the idea has one.")
            if not classic:
                user += (" The singer is in the middle of what happens, doing things, never watching it from across "
                         "a street or a room; tell what happened, not what the place looked like.")
        if lyric_block:
            user += nl + lyric_block
        if verse_rules(style, writer):
            user += nl + nl + verse_rules(style, writer)
        rap = bool(RAP_GENRE.search(style or "")) and writer not in ("worship", "chant")
        # the craft cards are the owner's plainspoken guides; a worship song gets only its own rulebook
        notes = "" if writer in ("worship", "chant") else craft_block(style, f"{brief.get('theme_name', '')} {brief.get('theme_id', '')} {idea_seed}", desc)
        system = lyric_system_for(style, writer) + ("\n\n" + notes if notes else "")
        if brief.get("voice") and writer != "chant":
            system += "\n\n" + brief["voice"]        # the channel's own songs, as examples of its voice
        elif not rap and writer == "plain":
            voice = "" if _outside() else voice_block()      # those verses have real names in them
            if voice:
                system += "\n\n" + voice
        lyrics = clean_lyrics(_chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=2500, temperature=0.7 if not rap else 0.8, timeout=150, max_models=2))
        if writer not in ("worship", "chant") and ((loop_score(_pop_body(lyrics)) if writer == "vivid" else loop_score(lyrics)) > LOOP_LIMIT
                                                   or not has_structure(lyrics)):
            # a song that is a few lines said over and over, or has no verse and chorus: one fresh draft, the better one kept
            LOG.info("llm: draft looped (%.2f) or had no verse/chorus; writing it once more", loop_score(lyrics))
            try:
                again = clean_lyrics(_chat([{"role": "system", "content": system}, {"role": "user", "content": user + nl + "Every line of this song is different: no line is sung more than twice in a row of sections, and no verse repeats another."}],
                                           max_tokens=2500, temperature=0.85, timeout=150, max_models=2))
                if has_structure(again) and (loop_score(again) < loop_score(lyrics) or not has_structure(lyrics)):
                    lyrics = again
            except Exception as e:
                LOG.info("llm: the second draft did not come (%s); keeping the first", e)
    if writer == "vivid" and not station.get("instrumental"):
        lyrics = vivid_polish(lyrics, style, hook)
    title = title_for(lyrics if not station.get("instrumental") else topic_text, fallback=strip_cjk(topic_text)[:40] or "Untitled")
    if hook and not station.get("instrumental") and hook.lower() in lyrics.lower():
        title = tidy_title(hook)          # the hook is the title (the name people would search for)
    return {"topic": topic_text.strip(), "lyrics": lyrics, "style": style, "title": title, **({"hook": hook} if hook else {})}


# ---------------------------------------------------------------- the vivid (summer pop) writer's own checks (1.13)
_HOOK_LINE = re.compile(r"^\s*\**\s*hook\s*\**\s*[:\-]\s*(.+?)\s*$", re.I | re.M)


def split_hook(idea: str) -> tuple[str, str]:
    """The idea text without its 'Hook: ...' line, and the hook ('' when the writer gave none or a sentence)."""
    m = _HOOK_LINE.search(idea or "")
    if not m:
        return idea, ""
    hook = m.group(1).strip().strip("\"'\u201c\u201d\u2018\u2019*").rstrip(".!").strip()   # keeps the apostrophe in Don't
    rest = (idea[:m.start()] + idea[m.end():]).strip()
    if not (1 <= len(hook.split()) <= 6) or len(hook) > 48:
        return rest, ""
    return rest, (hook.title() if hook.isupper() else hook)


# words a weak model lands on because they rhyme, not because the line means them
_FILLER_END = re.compile(r"\b(of mine|the sound|the scene|the space|the gleam|the flame|the gate|the scale|the floors?|the shine|the glow|"
                         r"the dream|my soul|the vale|the yard|so fine|divine|in the night|the break of day|break of dawn|the sudden \w+|"
                         r"open space|the beam|the stream|the wild|the light|the (?:ocean|sea|water|night|sky|river|lake|road) (?:deep|blue|wide|bright|cold|wild))\s*[.,!?]?\s*$", re.I)
_ARCHAIC = re.compile(r"\b(upon|amidst|'neath|beneath the|o'er|thee|thou|yonder|ere|whilst|alas)\b", re.I)


def vivid_weak_lines(lyrics: str) -> list[str]:
    """Lines of a summer pop song that are machine poetry: a filler word at the end for the rhyme, or a word nobody says."""
    out = []
    for line in (lyrics or "").splitlines():
        t = line.strip()
        if not t or t.startswith("[") or t.startswith("("):
            continue
        if _FILLER_END.search(t) or _ARCHAIC.search(t):
            if t not in out:
                out.append(t)
    return out


CMUDICT_PATH = os.environ.get("TF_CMUDICT", "/usr/share/pocketsphinx/model/en-us/cmudict-en-us.dict")
_CMU: dict[str, list[str]] | None = None
_STOPS, _NASALS = set("P T K B D G".split()), set("M N NG".split())
_CMU_VOWELS = set("AA AE AH AO AW AY EH ER EY IH IY OW OY UH UW".split())


def _cmu() -> dict[str, list[str]]:
    """word -> phonemes, from the CMU pronouncing dictionary the pocketsphinx-en-us package ships ({} when it is missing)."""
    global _CMU
    if _CMU is None:
        _CMU = {}
        try:
            with open(CMUDICT_PATH, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) > 1 and "(" not in parts[0]:
                        _CMU[parts[0].lower()] = parts[1:]
        except OSError:
            LOG.info("llm: no CMU dictionary at %s; rhymes are judged by spelling", CMUDICT_PATH)
    return _CMU


def _rhyme_part(word: str) -> tuple[str, ...] | None:
    """Phonemes from the last stressed vowel to the end (stress marks dropped), or None for a word not in the dictionary."""
    w = re.sub(r"[^a-z']", "", (word or "").lower()).strip("'")
    ph = _cmu().get(w) or _cmu().get(re.sub(r"in'$", "ing", w))
    if not ph:
        return None
    ph = [re.sub(r"\d", "", p) for p in ph]        # this copy carries no stress marks: rhyme from the LAST vowel
    idx = max((i for i, p in enumerate(ph) if p in _CMU_VOWELS), default=0)
    return tuple(ph[idx:])


def _rhyme_key(word: str) -> str:
    w = re.sub(r"[^a-z]", "", (word or "").lower())
    w = re.sub(r"e$", "", w) if len(w) > 3 else w
    m = re.search(r"[aeiouy]+[^aeiouy]*$", w)
    return m.group(0) if m else w


def rhymes(a: str, b: str) -> bool:
    """A perfect rhyme, or a near one a singer gets away with: the same stressed vowel and a final consonant of the same kind
    (time/line, down/around, late/wait/make). Words not in the dictionary fall back to their spelling."""
    if not a or not b or a.lower() == b.lower():
        return False
    ra, rb = _rhyme_part(a), _rhyme_part(b)
    if ra is None or rb is None:
        return _rhyme_key(a) == _rhyme_key(b)
    if ra == rb:
        return True
    if ra[0] != rb[0]:
        return False
    ca, cb = ra[1:], rb[1:]
    if not ca or not cb:
        return not ca and not cb
    la, lb = ca[-1], cb[-1]
    return la == lb or (la in _STOPS and lb in _STOPS) or (la in _NASALS and lb in _NASALS)


def rhyme_rate(lyrics: str) -> float:
    """Share of verse and chorus lines whose last word rhymes (or near rhymes: the same last vowel) with one of the next
    two lines of the same section. A summer pop song wants about half; the old writer forced 100 %, the new one wrote 0."""
    total = hit = 0
    for name, body in re.findall(r"\[([^\]]+)\]\s*\n(.*?)(?=\n\s*\[|\Z)", lyrics or "", re.S):
        if not re.match(r"(verse|chorus|pre-chorus)", name.strip().lower()):
            continue
        ends = [l.split()[-1] for l in body.splitlines() if l.strip() and not l.strip().startswith("(") and l.split()]
        flags = [False] * len(ends)
        for i, w in enumerate(ends):
            for j in (i + 1, i + 2):
                if j < len(ends) and rhymes(w, ends[j]):
                    flags[i] = flags[j] = True
        total += len(ends)
        hit += sum(flags)
    return hit / total if total else 1.0


def _pop_body(lyrics: str) -> str:
    """A summer pop song for the loop guard: the hook coming back in the intro, the outro and a last chorus with one line changed
    is the format, not a loop. Leaves the verses, the first chorus, pre-choruses and the bridge."""
    out, keep, chorus_seen = [], True, False
    for line in (lyrics or "").splitlines():
        t = line.strip().lower()
        if t.startswith("["):
            name = t.strip("[]").strip()
            keep = not (name.startswith(("intro", "outro")) or (name.startswith("chorus") and chorus_seen))
            chorus_seen = chorus_seen or name.startswith("chorus")
        if keep:
            out.append(line)
    return "\n".join(out)


def _restore_chorus(lyrics: str) -> str:
    """A Verse 2 that runs straight into the bridge gets the chorus back after it (the writer drops it now and then)."""
    m = re.search(r"\[Chorus\]\s*\n(.*?)(?=\n\s*\[|\Z)", lyrics or "", re.S)
    if not m:
        return lyrics
    chorus = "[Chorus]\n" + m.group(1).strip() + "\n\n"
    return re.sub(r"(\[Verse 2\][^\[]*?\n)\s*\n(\[Bridge\])", lambda x: x.group(1) + "\n" + chorus + x.group(2), lyrics, count=1)


RHYME_FLOOR = 0.3


def syllables(line: str) -> int:
    n = 0
    for w in re.findall(r"[a-z']+", re.sub(r"\([^)]*\)", "", (line or "").lower())):
        ph = _cmu().get(w.strip("'")) or _cmu().get(re.sub(r"in'$", "ing", w))
        if ph:
            n += sum(1 for p in ph if re.sub(r"\d", "", p) in _CMU_VOWELS)
        else:
            core = re.sub(r"[^a-z]", "", w)
            n += max(1, len(re.findall(r"[aeiouy]+", re.sub(r"e$", "", core) or core)))
    return n


_QUOTED = re.compile(r"[\"\u201c\u201d]|(?:^|[\s,])['\u2018](?=[A-Z])")
_STOCK = re.compile(r"\b(ghosts?|shadows?|storms?|fate|echo(?:es)?|tapestry|symphony|journey|beacon|solace|realm|yearning|the scene)\b", re.I)


def _slant(a: str, b: str) -> bool:
    """rhymes(), plus the looser pairs the guide counts as normal (home/drove, stuck/up, clothes/stove): same vowel, soft or plural endings."""
    if rhymes(a, b):
        return True
    if not a or not b or a.lower() == b.lower():
        return False
    ra, rb = _rhyme_part(a), _rhyme_part(b)
    if not ra or not rb or ra[0] != rb[0]:
        return False
    soft = {"S", "Z", "F", "V", "TH", "DH", "SH", "ZH", "M", "N", "NG", "L", "R"}
    ca, cb = ra[1:], rb[1:]
    if ca and cb and ca[-1] in soft and cb[-1] in soft:
        return True
    strip = lambda c: c[:-1] if len(c) > 1 and c[-1] in ("S", "Z") else c
    ca, cb = strip(ca), strip(cb)
    return bool(ca and cb) and (ca[-1] == cb[-1] or (ca[-1] in _STOPS and cb[-1] in _STOPS))


def rhyme_scheme(lines: list[str]) -> str:
    """AABB, ABAB, ABCB or '' for four lines."""
    e = [(re.findall(r"[A-Za-z']+", re.sub(r"\([^)]*\)", "", l)) or [""])[-1] for l in lines[:4]]
    if len(e) < 4:
        return ""
    if _slant(e[0], e[1]) and _slant(e[2], e[3]):
        return "AABB"
    if _slant(e[1], e[3]):
        return "ABAB" if _slant(e[0], e[2]) else "ABCB"
    return ""


def verse_faults(lyrics: str) -> list[dict[str, Any]]:
    """The guide's measurable verse rules, checked: 4 to 8 lines, a rhyme in every four, not the chorus's pattern, no word rhymed with
    itself, lines that sing to one tune, nobody quoted, no stock imagery. [{name, body, why: [..]}] for the verses that miss."""
    out = []
    secs = re.findall(r"\[([^\]]+)\][ \t]*\n(.*?)(?=\n\s*\[|\Z)", lyrics or "", re.S)
    chorus = next((rhyme_scheme([l for l in b.splitlines() if l.strip()]) for n, b in secs if re.match(r"(chorus|hook)", n.strip(), re.I)), "")
    for name, body in secs:
        if not name.strip().lower().startswith("verse"):
            continue
        lines = [l.strip() for l in body.splitlines() if l.strip()]
        words = [re.findall(r"[A-Za-z']+", re.sub(r"\([^)]*\)", "", l)) for l in lines]
        ends = [w[-1] if w else "" for w in words]
        why = []
        if not 4 <= len(lines) <= 8:
            why.append(f"it has {len(lines)} lines (4 or 8 wanted)")
        pairs = len(lines) == 6 and all(_slant(ends[i], ends[i + 1]) for i in (0, 2, 4))
        for i in range(0, 0 if pairs else len(ends) - 3, 4):
            got = rhyme_scheme(lines[i:i + 4])
            if not got:
                why.append(f"lines {i + 1} to {i + 4} do not rhyme ({' / '.join(ends[i:i + 4])}): rhyme line {i + 2} with line {i + 4}, or write two pairs")
            elif got == "AABB" == chorus:
                why.append(f"lines {i + 1} to {i + 4} rhyme in pairs like the chorus: rhyme only line {i + 2} with line {i + 4}")
        for i in range(len(ends)):
            if any(ends[i].lower() == ends[k].lower() for k in (i + 1, i + 2) if k < len(ends)) and ends[i]:
                why.append(f"two lines close together end on the same word ({ends[i]})")
                break
        n = [syllables(l) for l in lines]
        if n and (max(n) - min(n) > 5 or sum(n) / len(n) > 11.5):
            why.append(f"the lines are uneven or too long ({', '.join(map(str, n))} syllables; about 8 each wanted)")
        if _QUOTED.search(body):
            why.append("somebody is quoted: tell what was said without quotation marks")
        stock = _STOCK.findall(body)
        if stock:
            why.append("it uses stock imagery the owner never wants (" + ", ".join(sorted({w.lower() for w in stock})) + ")")
        if why:
            out.append({"name": name.strip(), "body": body.strip(), "why": why})
    return out


def fix_verses(lyrics: str, style: str = "", writer: str = "plain", ok=None, tries: int = 2) -> str:
    """Send back only the verses that break the guide's measurable rules, one at a time and with the reason; the new verse is
    kept only when it breaks fewer. `ok(new, old)` lets the caller refuse a verse (a banned word that came back). Plain sung
    lyrics only: rap has bars, a vivid channel's own polish found that asking for rhyme brought filler back."""
    if writer != "plain" or (style and RAP_GENRE.search(style)) or not lyrics:
        return lyrics
    try:
        ends = [l.split()[-1] for l in lyrics.splitlines() if l.strip() and not l.strip().startswith(("[", "("))]
        if sum(1 for w in ends if _rhyme_part(w) is not None) < 0.7 * max(1, len(ends)):
            return lyrics                      # not English (Spanish, Hebrew): these ears cannot judge its rhymes
        for v in verse_faults(lyrics):
            best, faults = v["body"], len(v["why"])
            why = v["why"]
            for _ in range(tries):
                user = (f"Here is a song. Only [{v['name']}] needs work: " + "; ".join(why) + ".\n\n" + lyrics +
                        f"\n\nWrite [{v['name']}] again: the same story and the same details, told better. Change whole lines, not just the last word. "
                        "4 lines or 8 lines. Answer with the verse lines only: no tag, no notes.\n\n" + VERSE_RULES)
                out = clean_lyrics(_chat([{"role": "system", "content": lyric_system_for(style)}, {"role": "user", "content": user}],
                                         max_tokens=500, temperature=0.7, timeout=90, max_models=2))
                body = "\n".join(l for l in out.splitlines() if l.strip() and not l.strip().startswith("["))
                left = verse_faults(f"[{v['name']}]\n{body}")
                n = len(left[0]["why"]) if left else 0
                if body and n < faults and (ok is None or ok(body, best)):
                    best, faults, why = body, n, (left[0]["why"] if left else [])
                if not faults:
                    break
            if best != v["body"]:
                lyrics = lyrics.replace(v["body"], best, 1)
                LOG.info("llm: rewrote [%s] (%s)%s", v["name"], "; ".join(v["why"]), f", still: {'; '.join(why)}" if why else "")
    except Exception as e:
        LOG.info("llm: the verse check was skipped (%s)", e)
    return lyrics


def vivid_polish(lyrics: str, style: str = "", hook: str = "") -> str:
    """The summer pop writer's own clean-up. Free fixes first (an ALL CAPS hook, a chorus missing after Verse 2), then
    at most one LLM call for the lines that only exist to rhyme (vivid_weak_lines), a chorus that lost its hook, or a
    song with almost no rhyme left in it. The draft is kept if the answer is worse or a different shape."""
    try:
        if hook and hook.isupper():
            hook = hook.title()
        if hook:
            lyrics = lyrics.replace(hook.upper(), hook)      # HOLD ON TIGHT -> Hold On Tight
        lyrics = _restore_chorus(lyrics)
        weak = vivid_weak_lines(lyrics)
        chorus = re.search(r"\[Chorus\]\s*\n(.*?)(?:\n\s*\n|\Z)", lyrics or "", re.S)
        lost_hook = bool(hook and chorus and hook.lower() not in chorus.group(1).lower())
        ends = [l.split()[-1] for l in lyrics.splitlines() if l.strip() and not l.strip().startswith(("[", "(")) and l.split()]
        english = sum(1 for w in ends if _rhyme_part(w) is not None) >= 0.6 * max(1, len(ends))
        if english:
            LOG.info("llm: summer pop draft rhymes %.0f%% of its lines", rhyme_rate(lyrics) * 100)
        flat = False   # measured only: a rewrite asked to add rhyme brought back the forced filler this writer exists to stop
        if not weak and not lost_hook and not flat:
            return lyrics
        ask = []
        if flat:
            ask.append("Almost nothing rhymes. In each verse make the 2nd and 4th lines rhyme (a near rhyme is fine) by changing only "
                       "the END of those lines, in plain spoken words that keep the story; in the chorus make two lines rhyme. "
                       "Never twist the word order or add a filler word to get there.")
        if weak:
            ask.append("These lines bend the words to land a rhyme or say nothing a person would say. Rewrite ONLY these lines "
                       "in plain spoken words with the same meaning in the story (near rhyme or no rhyme is fine): "
                       + " | ".join(weak[:8]))
        if lost_hook:
            ask.append(f"The chorus must open with the hook \"{hook}\" and end with it: change the chorus so it does, the same way every time it comes back.")
        better = rewrite_lines(lyrics, " ".join(ask) + " Everything else stays word for word.", style, writer="vivid")
        if better and better.strip() != lyrics.strip() and len(vivid_weak_lines(better)) <= len(weak) \
                and (not flat or rhyme_rate(better) > rhyme_rate(lyrics)):
            LOG.info("llm: summer pop polish rewrote %d weak line(s)%s%s (rhyme %.0f%% -> %.0f%%)", len(weak),
                     " and put the hook back" if lost_hook else "", " and added rhyme" if flat else "",
                     rhyme_rate(lyrics) * 100, rhyme_rate(better) * 100)
            return better
    except Exception as e:
        LOG.info("llm: summer pop polish skipped (%s)", e)
    return lyrics


# A worship idea is about God. Somebody's work, craft, machine or chore is how a tractor song ("you hear the engine hum") and a
# weaver-at-her-loom song came out of an idea that only said "a scripture picture and how the singers answer".
_LIFE_IDEA = re.compile(r"\b(tractors?|looms?|weav\w+|shuttles?|farmers?|plow\w*|trucks?|pickups?|kitchens?|dish(es|washing)|laundry|factory|warehouse|"
                       r"office|paychecks?|payday|bills|commute|garage|diner|carpenters?|workshop|work gloves|at work|(his|her|my|their) (job|shift|trade|craft))\b", re.I)


def _worship_idea(topic_text: str, system_idea: str, user_idea: str) -> str:
    """A worship idea that is really about somebody's work or daily task is asked for again (twice at most)."""
    for _ in range(2):
        found = sorted({m.group(0).lower() for m in _LIFE_IDEA.finditer(topic_text or "")})
        if not found:
            break
        LOG.info("worship idea was about daily work (%s); asking for another", ", ".join(found[:4]))
        try:
            topic_text = _chat([{"role": "system", "content": system_idea},
                                {"role": "user", "content": user_idea + "\nThe last idea was about somebody's work or a daily task (" + ", ".join(found[:4]) +
                                 "). Give a different one: about God Himself (a name of God, a Psalm, a story from scripture, a promise kept), "
                                 "never about anybody's job, craft, machine, field or chore."}],
                               max_tokens=500, temperature=1.0, timeout=60, max_models=2)
        except Exception:
            break
    return topic_text


def one_more_verse(lyrics: str, style: str = "", writer: str = "plain") -> str:
    """For 'Extend this song': one more verse that carries the story on, in the song's own voice. Lines only."""
    notes = "" if writer in ("worship", "chant") else craft_block(style)
    system = lyric_system_for(style, writer) + ("\n\n" + notes if notes else "") + "\n\n" + verse_rules(style, writer)
    user = ("Here is a finished song. Write ONE more verse (4 lines, or 8) that carries the same story one step further, in the "
            "same voice, the same person and the same line length; it goes after the last chorus. Output only the verse lines, "
            "no tag, no commentary.\n\n" + lyrics)
    text = clean_lyrics(_chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                              max_tokens=400, temperature=0.75, timeout=90, max_models=2))
    return "\n".join(l for l in text.splitlines() if l.strip() and not l.strip().startswith("["))[:800]


def song_subject(original: list[str], chorus: list[str], track: str = "", artist: str = "") -> str:
    """What a real song is about, read from its own words: who is singing to whom, what happened, where, and what
    the chorus means coming out of that. An interpolation's verses are written to THIS, so they lead into the real
    chorus instead of wandering off (a chorus about leaving town under verses about a dog). The writer of the new
    verses never sees the original lines themselves; it gets this summary, which quotes none of them."""
    words = "\n".join(original[:80])
    hook = "\n".join(chorus)
    system = ("You read song lyrics and say what the song is about, plainly, for a songwriter who has NOT heard it. "
              "Four short sentences: 1) who is singing and to whom; 2) what happened or is happening; 3) the setting and "
              "the kind of details the song is built from; 4) what the chorus means coming out of that. Quote no lines and "
              "no phrases from the song, and do not name the song or who sang it. Output only the four sentences.")
    user = f"The lyrics:\n{words}\n\nThe chorus:\n{hook}"
    try:
        return helper_chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                     max_tokens=300, temperature=0.3, timeout=90, max_models=2).strip()
    except Exception as e:
        LOG.warning("could not read what '%s' is about (%s)", track or "a song", e)
        return ""


def verses_fit(about: str, chorus: list[str], verses: str) -> str:
    """'' when the new verses belong to the same song as the chorus, else one sentence on what to change."""
    if not (about and verses.strip()):
        return ""
    system = ("You check one thing: do these new verses belong to the same song as this chorus? They must be about the "
              "same people and the same situation, so that the chorus is the natural thing to sing after them. Answer "
              'with JSON only: {"fits": true} or {"fits": false, "fix": "one sentence: what the verses should be about instead"}.')
    user = f"What the song is about:\n{about}\n\nThe chorus:\n" + "\n".join(chorus) + f"\n\nThe new verses:\n{verses}"
    try:
        raw = helper_chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                    max_tokens=120, temperature=0.1, timeout=60, max_models=2)
        m = re.search(r"\{.*\}", raw or "", re.S)
        data = json.loads(m.group(0)) if m else {}
        if data.get("fits") is False:
            return str(data.get("fix") or "Write the verses about the same people and situation as the chorus.").strip()
    except Exception as e:
        LOG.info("could not check whether the verses fit the chorus (%s)", e)
    return ""


def write_around_chorus(chorus: list[str], style: str = "", brief: dict[str, Any] | None = None,
                        station_desc: str = "", lyric_block: str = "", about: str = "", fix: str = "") -> str:
    """An interpolation: a real song's chorus stays word for word and new verses and a bridge are written around it.
    `brief` carries a channel's rules (content rules, mood, perspective, explicit), the same ones its own songs get;
    without a channel it carries the plain defaults. The caller puts the chorus back word for word afterwards."""
    brief = brief or {}
    nl = "\n"
    rap = bool(RAP_GENRE.search(style or ""))
    tag = "Hook" if rap else "Chorus"
    genre = (style.split(",")[1].strip() if style and "," in style else style) or ""
    user = (f"Here is the {tag.lower()} of a real song. It stays EXACTLY as it is, word for word, every time it comes back:{nl}{nl}"
            f"[{tag}]{nl}{nl.join(chorus)}{nl}{nl}"
            f"Write brand new verses and a bridge around it in your own words, so the whole thing reads as one song: the verses "
            f"tell what happened that makes this {tag.lower()} true. Do not quote or paraphrase any other line of the original "
            f"song, and do not name the song or who sang it.{nl}")
    if about:
        # the verses used to be written from the chorus alone, and drifted to whatever the channel liked to write about
        user += (f"WHAT THE REAL SONG IS ABOUT (read from its own words): {about}{nl}"
                 f"Your verses are about THIS: the same people, the same situation, the same point of view, told with new "
                 f"pictures and new lines. By the time the {tag.lower()} comes round, the listener knows exactly why it is sung. "
                 f"The channel's mood below colours the TONE only, never what it is about: use no object, place or detail from the mood or the station "
                 f"description, and no job, truck, diner, gas station or text message, unless the real song's own subject is one.{nl}")
    if fix:
        user += f"A first try wandered off the subject. {fix}{nl}"
    if rap:
        user += RAP_PERSONA + nl
        if brief.get("explicit"):
            user += RAP_EXPLICIT + nl
    if brief.get("mood"):
        user += brief["mood"] + nl
    if brief.get("lane"):
        user += brief["lane"] + nl     # a heavy sound writes like its bands (lanes.py), in the verses too (1.11.3)
    if brief.get("perspective"):
        user += brief["perspective"] + nl
    if brief.get("channel"):
        user += brief["channel"] + nl
    elif station_desc:
        user += f"Sound of the station (do not use these words literally): {station_desc}{nl}"
    if genre:
        user += f"Genre it will be sung in: {genre}{nl}"
    user += f"Structure: {song_shape(style, str(brief.get('writer') or 'plain'), brief.get('seconds'))}. Write the {tag.lower()} out in full every time it comes back.{nl}"
    if brief.get("rules"):
        user += brief["rules"] + nl
    writer = str(brief.get("writer") or "plain")
    if writer == "worship":
        # a worship channel's verses are sung to God and about Him: none of the plain "real life" wording below
        user += ("Every line is sung to God or about Him, short and strong, in words a room could sing back after one listen. "
                 "Never end a line on a word just to rhyme. Never mention the song, the beat, writing lyrics, the studio or tempo.")
    else:
        user += ("Every line is something a person would say out loud. The singer lives the story: never mention the song, the beat, "
                 "writing lyrics, the studio, instruments or tempo. The first line of Verse 1 is an action or an object, never the "
                 "sun, the sky, the weather or the time of day.")
    if lyric_block:
        user += nl + lyric_block
    user += nl + nl + verse_rules(style, writer)
    notes = "" if writer == "worship" else craft_block(style, " ".join(chorus), station_desc)
    system = lyric_system_for(style, writer) + ("\n\n" + notes if notes else "")
    if brief.get("voice"):
        system += "\n\n" + brief["voice"]
    elif not rap and writer != "worship":
        voice = "" if _outside() else voice_block()
        if voice:
            system += "\n\n" + voice
    text = clean_lyrics(_chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                              max_tokens=2500, temperature=0.8 if rap else 0.75, timeout=150, max_models=2))
    if writer not in ("worship", "chant") and loop_score(text) > LOOP_LIMIT:
        LOG.info("llm: the new verses looped (%.2f); writing them once more", loop_score(text))
        try:
            again = clean_lyrics(_chat([{"role": "system", "content": system}, {"role": "user", "content": user + nl + "Every verse line is different: nothing is said twice in a verse."}],
                                       max_tokens=2500, temperature=0.9, timeout=150, max_models=2))
            if loop_score(again) < loop_score(text):
                text = again
        except Exception as e:
            LOG.info("llm: the second set of verses did not come (%s)", e)
    return text


def write_to_sheet(budget_text: str, style: str = "", brief: dict[str, Any] | None = None, station_desc: str = "",
                   lyric_block: str = "", topic: str = "", original_words: str = "") -> str:
    """New words to a melody that already exists (1.6). The sheet fixes the sections and how many syllables each line
    carries; the writer gets that budget and must land on it, line for line. `brief` carries a channel's rules the way
    its own songs get them; `original_words` (when the tune was sung before) show how the lines fall and are not to be
    reused. The caller checks the syllable fit afterwards and sends the lines that miss back."""
    brief = brief or {}
    nl = "\n"
    rap = bool(RAP_GENRE.search(style or ""))
    genre = (style.split(",")[1].strip() if style and "," in style else style) or ""
    user = ("Write NEW lyrics to a melody that already exists. The tune is fixed, so the words have to fit it. These are its "
            "sections in order and, for every line, the number of syllables that line must carry:" + nl + nl + budget_text + nl + nl +
            "Keep every section tag exactly as written above and in that order, write exactly that many lines under each, and give "
            "each line exactly that many syllables (count them; one more or one fewer is the most it can be off). A section marked "
            "'no singing' gets its tag and nothing under it. Repeat a chorus word for word every time it comes back only if its "
            "lines have the same counts; otherwise write it to the counts given." + nl)
    if topic:
        user += f"What the song is about: {topic}{nl}"
    else:
        user += "What it is about is yours to choose: something that happens to one person, told plainly." + nl
    if original_words.strip():
        user += ("These are the words the tune was sung with before. They are here ONLY so you can hear where the lines fall "
                 "and where the stresses sit; this is a new song on the old tune, so use none of their lines, images, names or "
                 "subject:" + nl + original_words.strip() + nl)
    if rap:
        user += RAP_PERSONA + nl
        if brief.get("explicit"):
            user += RAP_EXPLICIT + nl
    if brief.get("mood"):
        user += brief["mood"] + nl
    if brief.get("perspective"):
        user += brief["perspective"] + nl
    if brief.get("channel"):
        user += brief["channel"] + nl
    elif station_desc:
        user += f"Sound of the station (do not use these words literally): {station_desc}{nl}"
    if genre:
        user += f"Genre it will be sung in: {genre}{nl}"
    if brief.get("rules"):
        user += brief["rules"] + nl
    writer = str(brief.get("writer") or "plain")
    if writer == "worship":
        user += ("Every line is sung to God or about Him, short and strong. Never end a line on a word just to rhyme; never mention "
                 "the song, the tune, the melody, writing lyrics, the studio or tempo. Output only the tagged lyrics.")
    else:
        user += ("Every line is something a person would say out loud. The singer lives the story: never mention the song, the tune, "
                 "the melody, writing lyrics, the studio, instruments or tempo. Output only the tagged lyrics.")
    if lyric_block:
        user += nl + lyric_block
    if writer != "chant":
        user += (nl + nl + "HOW TO WRITE THE VERSES (the owner's lyric guide; the line and syllable counts above still come first):" + nl + _VERSE_STORY +
                 "- In every four lines, line 2 and line 4 rhyme; near rhymes are the default.")
    notes = "" if writer == "worship" else craft_block(style, topic or budget_text[:200], station_desc)
    system = lyric_system_for(style, writer) + ("\n\n" + notes if notes else "")
    if brief.get("voice"):
        system += "\n\n" + brief["voice"]
    elif not rap and writer != "worship":
        voice = "" if _outside() else voice_block()
        if voice:
            system += "\n\n" + voice
    return clean_lyrics(_chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                              max_tokens=2500, temperature=0.8 if rap else 0.75, timeout=150, max_models=2))


def rewrite_lines(lyrics: str, instruction: str, style: str = "", writer: str = "plain") -> str:
    """One pass over lyrics that lean on words this channel has worn out. The instruction names exactly what to
    change and says everything else stays word for word; if the answer comes back a different shape, the original
    is kept. Called at most once per song, and never when the channel is running low."""
    if not (instruction or "").strip() or not (lyrics or "").strip():
        return lyrics
    system = lyric_system_for(style, writer) + ("" if writer == "chant" else "\n\n" + KEEP_VERSES)
    user = (f"{instruction}\n\nHere are the lyrics. Return the WHOLE song with the same section tags and the same "
            f"number of lines, changing only what was asked for.\n\n{lyrics}")
    try:
        out = clean_lyrics(_chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                 max_tokens=2500, temperature=0.75, timeout=120, max_models=2))
    except Exception as e:
        LOG.warning("lyric rewrite failed (%s); keeping the first draft", e)
        return lyrics
    a = len([l for l in lyrics.splitlines() if l.strip()])
    b = len([l for l in out.splitlines() if l.strip()])
    if not out or b < a * 0.7 or b > a * 1.3:
        LOG.info("lyric rewrite came back a different shape (%d lines for %d); keeping the first draft", b, a)
        return lyrics
    return out


def rewrite_section(name: str, body: str, instruction: str, style: str = "", tries: int = 2, writer: str = "plain") -> str:
    """One section rewritten on its own: exactly as many lines back as went in (extra lines are cut, fewer is a
    failed try), no section tags, no markdown. Returns the new body, or "" when no try gave a usable answer."""
    want = [l for l in (body or "").splitlines() if l.strip()]
    if not want or not (instruction or "").strip():
        return ""
    system = lyric_system_for(style, writer) + ("" if writer == "chant" else "\n\n" + KEEP_VERSES)
    user = (f"{instruction}\n\nThe section is [{name}], {len(want)} lines. Answer with exactly {len(want)} lines of lyrics "
            f"and nothing else: no section tag, no notes, no quotes, no markdown.\n\n" + "\n".join(want))
    for _ in range(max(1, tries)):
        try:
            out = _chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                        max_tokens=600, temperature=0.6, timeout=90, max_models=2)
        except Exception as e:
            LOG.warning("section rewrite failed (%s)", e)
            return ""
        lines = []
        for l in (out or "").splitlines():
            l = re.sub(r"[*_`]+", "", l).strip().strip('"').strip()
            if not l or re.match(r"^\s*\[[^\]]*\]\s*$", l) or l.endswith(":"):
                continue
            lines.append(l)
        if len(lines) >= len(want):
            return "\n".join(lines[:len(want)])
    return ""


def quick_ok(timeout: int = 15, cold_timeout: int = 150) -> bool:
    """True if the preferred model answers a one-token prompt quickly (used before unattended radio planning).
    Skips the probe when the model answered within the last 3 minutes; waits for any in-flight request first."""
    global _last_ok, _primary_down_until
    if current_model() == "sonnet" and bridge_ok():
        return True                    # Claude writes this one: a local model paused for a render does not matter
    if time.time() - _last_ok < 180:
        return True
    body = {"model": MODELS[0], "prompt": "Say OK", "stream": False, "keep_alive": KEEP_ALIVE, "options": {"num_predict": 4, "num_ctx": NUM_CTX}}
    if time.time() < _primary_down_until:
        return _fallback_ok(cold_timeout)
    if "gpt-oss" in MODELS[0].lower():
        body["think"] = "low"
    with _LOCK:
        if time.time() - _last_ok < 180:
            return True
        for attempt, t in enumerate((timeout, cold_timeout)):
            req = urllib.request.Request(_native_base() + "/api/generate", data=json.dumps(body).encode(), headers=HEADERS, method="POST")
            try:
                ok = bool(_ask(req, t, t if attempt else 0).get("done"))
                if ok:
                    _last_ok = time.time()
                    return True
            except Exception as e:
                if attempt == 0:
                    LOG.warning("LLM quick check slow (%s); the model is probably cold, waiting up to %ds for it to load", e, cold_timeout)
                else:
                    LOG.warning("LLM quick check failed: %s", e)
        other = _fallback_ok(cold_timeout)
        _primary_down_until = time.time() + (600 if other else 60)     # nobody to take over: look again in a minute
        LOG.warning("LLM: primary brain marked down for %s", "10 min; songs will use the fallback brain" if other else "1 min; there is no other brain")
        return other


def _fallback_ok(timeout: int) -> bool:
    """Probe the fallback brain (called with _LOCK held or from quick_ok's locked section)."""
    global _last_ok
    if not (FALLBACK_URL and FALLBACK_MODEL):
        return False
    # no generation, no options: asking the shared box to generate is what could make it load or resize a model
    if _fallback_resident() is not None:
        LOG.warning("LLM quick check: fallback %s is loaded and ready on %s", FALLBACK_MODEL, _fallback_base())
        _last_ok = time.time()
        return True
    LOG.warning("LLM fallback quick check: %s is not loaded on %s, so it is not used", FALLBACK_MODEL, _fallback_base())
    return False


def unload_model() -> bool:
    """Ask Ollama to drop the lyric model from VRAM now (power OFF, or before a tight render)."""
    body = {"model": MODELS[0], "keep_alive": 0}
    req = urllib.request.Request(_native_base() + "/api/generate", data=json.dumps(body).encode(), headers=HEADERS, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20):
            return True
    except Exception as e:
        LOG.warning("LLM unload failed: %s", e)
        return False


def loaded_models() -> list[str]:
    try:
        with urllib.request.urlopen(_native_base() + "/api/ps", timeout=5) as r:
            return [m.get("name") for m in json.loads(r.read()).get("models", [])]
    except Exception:
        return []


def craft_summary() -> dict[str, Any]:
    if craft is None:
        return {"installed": False}
    try:
        return {"installed": craft.available(), **craft.summary()}
    except Exception:
        return {"installed": False}


def health() -> dict[str, Any]:
    out: dict[str, Any]
    try:
        with urllib.request.urlopen(BASE_URL.rstrip("/") + "/models", timeout=5) as r:
            data = json.loads(r.read())
        ids = [m.get("id") for m in data.get("data", [])]
        out = {"ok": True, "models": ids, "preferred": next((m for m in MODELS if m in ids), None)}
    except Exception as e:
        out = {"ok": False, "error": str(e)}
    try:
        with urllib.request.urlopen(_native_base() + "/api/ps", timeout=5) as r:
            out["loaded"] = [m.get("name") for m in json.loads(r.read()).get("models", [])]
    except Exception:
        out["loaded"] = None
    out["fallback"] = {"url": FALLBACK_URL, "model": FALLBACK_MODEL}
    out["last_ok_s_ago"] = round(time.time() - _last_ok) if _last_ok else None
    out["primary_cooldown_s"] = max(0, round(_primary_down_until - time.time()))
    return out
