"""mix.py - what a channel's songs are made of, as one three-way choice that always adds up to 100.

  cover     a full cover: a real song's own words, sung in this channel's sound
  interp    the real chorus word for word, with new verses written around it
  original  a new song, every line written for this channel

Stored in the two columns the radio has always rolled (`cover_chance`, `interp_chance`); this module only turns them into the
three numbers a person sees, and back. The two cover kinds need something to cover: an artist, genre, year or song list, or
acts named in the channel's description. Without that a channel is all original, whatever its columns say."""
from __future__ import annotations

from typing import Any

from . import corpus, pick

KINDS = ("cover", "interp", "original")
OLD_SPLIT = 0.35     # a channel that never set interp_chance: covers.plan turns about a third of its covers into interpolations


def source(station: dict[str, Any]) -> dict[str, Any]:
    """Has this channel anything to cover? {"ok", "why", "from"}"""
    if int(station.get("instrumental") or 0):
        return {"ok": False, "from": None, "why": "An instrumental channel has no words to sing."}
    if pick.active(station):
        return {"ok": True, "from": pick.choice(station)[0], "why": ""}
    if corpus.artists_for(station):
        return {"ok": True, "from": "description", "why": ""}
    return {"ok": False, "from": None, "why": "This channel has no cover list yet, so every song is original. Name artists, songs, a genre or years under 'Covers come from'."}


def of(station: dict[str, Any]) -> dict[str, Any]:
    """The three shares in whole percent, always 100 together."""
    from . import _cfg, outside_on
    src = source(station)
    out = {"cover": 0, "interp": 0, "original": 100, "covers_ok": src["ok"], "why": src["why"], "from": src["from"]}
    if not src["ok"]:
        return out
    c = station.get("cover_chance")
    c = float(_cfg("cover_chance", 0.0) or 0.0) if c is None else float(c)
    i = station.get("interp_chance")
    if i is None:
        c, i = c * (1 - OLD_SPLIT), c * OLD_SPLIT
    cover = max(0, min(100, round(c * 100)))
    interp = max(0, min(100 - cover, round(float(i) * 100)))
    out.update(cover=cover, interp=interp, original=100 - cover - interp)
    if cover + interp and not outside_on():
        out["why"] = "Covers wait until 'Learn from real songs' is switched on in Settings."
    return out


def read(raw: Any) -> tuple[int, int, int]:
    """The three shares somebody sent. Raises ValueError with a sentence for them when they do not make 100."""
    if not isinstance(raw, dict):
        raise ValueError("Send the mix as {\"cover\": 40, \"interp\": 30, \"original\": 30}.")
    try:
        got = {k: int(round(float(raw[k]))) for k in KINDS if raw.get(k) not in (None, "")}
    except (TypeError, ValueError, OverflowError):
        raise ValueError("The three shares of the mix are whole numbers from 0 to 100.") from None
    if len(got) == 2:      # two of them say the third
        got[next(k for k in KINDS if k not in got)] = 100 - sum(got.values())
    if len(got) < 3 or any(v < 0 or v > 100 for v in got.values()) or sum(got.values()) != 100:
        raise ValueError("Full covers, real chorus with new verses, and original have to add up to 100.")
    return got["cover"], got["interp"], got["original"]
