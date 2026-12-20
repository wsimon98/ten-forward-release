"""live.py — live channels: everyone tuned in hears the same song at the same moment, like a real station.

An ordinary channel hands each listener their own next song. A channel with Live ticked keeps ONE schedule here:
the song on now, the moment it started, and the song after it. Every listener asks what is on (`now`) and plays
it at that place; nobody pulls a song of their own.

How the schedule moves:

- It moves only when somebody asks (a listener's page, or the stream for radio apps). There is no thread.
- The song after the current one is picked when the current one starts, by the same picker the radio always used
  (`radio.next_song`), so new songs join at once and nothing repeats early. It is checked again at the change: a
  song that was deleted or banned in the meantime is replaced.
- A song is counted as played once, when it starts, however many are listening.
- A song that is banned or deleted while it is on is cut, and the channel moves on for everyone. So does the
  owner's Skip (`skip`).
- With nobody listening the channel does not play to an empty room: the next listener gets a song from its start.
  (A song still running when they arrive is joined where it is.)
- The schedule is kept in the settings table too, so a restart carries on in the same song.
- The owner's own play queue is never read here.

`/api/radio/now` (server.py) and `/listen/api/now` (listen.py) are the two doors; the stream for radio apps is
made by airwave.py from the same schedule.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

import airwave
import radio

LOG = logging.getLogger("tenforward.live")

GAP_S = 1.0             # quiet between two songs, so every listener has the next one loaded and starts it at 0 together
IDLE_S = 45.0           # nobody asked for this long: nobody is listening
TUNED_EVERY_S = 20.0    # how often a channel being listened to is written down as tuned in
MIN_SONG_S = 5.0        # anything shorter is not a song
STREAM_KBPS = 192
STREAM_MAX = 40         # radio apps on one channel at a time

clock = time.time       # the checks put their own clock here

_ctx: dict[str, Any] = {}
_lock = threading.RLock()
_chans: dict[str, "_Chan"] = {}
_lengths: dict[str, tuple[tuple[str, int, int], float]] = {}


def setup(*, db, library: Path) -> None:
    """Wired by server.py once the database exists (this module never imports server)."""
    _ctx.update(db=db, library=library)


def _db():
    return _ctx["db"]


def is_live(st: dict[str, Any] | None) -> bool:
    return bool(st) and bool(st.get("live"))


class _Chan:
    """One live channel. `cur` is {"id", "start", "dur"}: the song on now, the moment it starts on the clock and
    how long it runs. `nxt` is {"id", "dur"}: the one after it, which starts GAP_S after `cur` ends."""

    def __init__(self) -> None:
        self.cur: dict[str, Any] | None = None
        self.nxt: dict[str, Any] | None = None
        self.rev = 0                          # goes up when the channel moves on out of turn (a skip, a ban)
        self.heard: float | None = None       # the last time anybody asked what is on
        self.seen: dict[str, float] = {}      # listener -> the last time they asked
        self.tuned = 0.0


# --------------------------------------------------------------------------- songs
def best_file(song: dict[str, Any]) -> Path | None:
    files = song.get("files") or {}
    for key in ("mp3", "voiced", "master"):
        if files.get(key):
            p = _ctx["library"] / song["id"] / files[key]
            if p.exists():
                return p
    return None


def _length(song: dict[str, Any], p: Path) -> float:
    """How long the file really runs: the clock is read against it, so the number in the database is not enough."""
    try:
        st = p.stat()
        key = (p.name, st.st_size, int(st.st_mtime))
    except OSError:
        return 0.0
    hit = _lengths.get(song["id"])
    if hit and hit[0] == key:
        return hit[1]
    d = 0.0
    try:
        import audio_utils
        d = float(audio_utils.duration_seconds(p))
    except Exception:
        d = 0.0
    if d <= 0:
        d = float(song.get("duration_s") or 0)
    if len(_lengths) > 4000:
        _lengths.clear()
    _lengths[song["id"]] = (key, round(d, 3))
    return round(d, 3)


def _row(song_id: str) -> dict[str, Any] | None:
    """The song, if it may be on the radio right now."""
    s = _db().get("songs", song_id) if song_id else None
    if not s or s.get("status") != "ready" or s.get("banned"):
        return None
    return s


def _item(song_id: str) -> dict[str, Any] | None:
    """{"id", "dur"} for a song that can be played, or None."""
    s = _row(song_id)
    p = best_file(s) if s else None
    if not p:
        return None
    d = _length(s, p)
    return {"id": s["id"], "dur": d} if d > MIN_SONG_S else None


def _belongs(sid: str, song_id: str) -> bool:
    """Is the song still one of this channel's? Only Favorites can lose a song that was neither banned nor deleted:
    the heart came off while it waited its turn."""
    if radio.is_favorites(_db().get("stations", sid)):
        s = _db().get("songs", song_id)
        return bool(s and s.get("liked"))
    return True


def _pick(sid: str, avoid: list[str]) -> dict[str, Any] | None:
    """The radio's own pick for this channel, leaving out `avoid` and any song whose file is missing. A channel
    with one song plays it again rather than going silent."""
    db, exclude = _db(), [a for a in avoid if a]
    for _ in range(40):
        s = radio.next_song(db, sid, exclude)
        if s is None:
            break
        it = _item(s["id"])
        if it:
            return it
        exclude.append(s["id"])
    for a in avoid:
        it = _item(a)
        if it:
            return it
    return None


# --------------------------------------------------------------------------- the schedule
def _load(sid: str) -> _Chan:
    ch = _chans.get(sid)
    if ch is None:
        ch = _chans[sid] = _Chan()
        try:
            kept = _db().setting(f"live_now:{sid}", None) or {}
            cur, nxt = kept.get("cur"), kept.get("next")
            if isinstance(cur, dict) and cur.get("id"):
                ch.cur = {"id": str(cur["id"]), "start": float(cur["start"]), "dur": float(cur["dur"])}
            if isinstance(nxt, dict) and nxt.get("id"):
                ch.nxt = {"id": str(nxt["id"]), "dur": float(nxt.get("dur") or 0)}
            ch.rev = int(kept.get("rev") or 0)
        except Exception:
            LOG.warning("live: could not read where %s was; it starts afresh", sid, exc_info=True)
            ch.cur = ch.nxt = None
    return ch


def _save(sid: str, ch: _Chan) -> None:
    _db().set_setting(f"live_now:{sid}", {"cur": ch.cur, "next": ch.nxt, "rev": ch.rev})


def _listening(sid: str, ch: _Chan, t: float) -> bool:
    return (ch.heard is not None and t - ch.heard <= IDLE_S) or airwave.listeners(("live", sid)) > 0


def _advance(sid: str, ch: _Chan, t: float) -> None:
    """Bring the channel up to the moment t."""
    for _ in range(3):                        # a current song that has gone is cut, then the next one starts
        cur = ch.cur
        if cur and cur["start"] > t + GAP_S + 5:
            cur = ch.cur = None               # it starts in the future: the computer's clock was set back. Start afresh.
        if cur and t < cur["start"] + cur["dur"]:
            if _row(cur["id"]):
                return                        # still on
            cur["dur"] = max(0.0, t - cur["start"] - 0.001)      # banned or deleted while it was on: it ends here, for everyone
            ch.rev += 1
            LOG.info("live: %s: the song on now was banned or deleted; moving on", sid)
        # checked again at the change: it may have gone since it was picked (banned, deleted, or unhearted on Favorites)
        nxt = _item(ch.nxt["id"]) if ch.nxt and _belongs(sid, ch.nxt["id"]) else None
        if not nxt:
            nxt = _pick(sid, [cur["id"]] if cur else [])
        if not nxt:
            if ch.cur or ch.nxt:
                ch.cur = ch.nxt = None
                _save(sid, ch)
            return                            # nothing to play on this channel
        start = cur["start"] + cur["dur"] + GAP_S if cur else None
        if start is None or not _listening(sid, ch, t) or t >= start + nxt["dur"]:
            start = t + GAP_S                 # nobody was here: pick up from now, not from a song played to an empty room
        ch.cur = {"id": nxt["id"], "start": round(start, 3), "dur": nxt["dur"]}
        _db().mark_played(nxt["id"])          # one play for the song, however many hear it
        _db().note_play(sid)
        ch.nxt = _pick(sid, [nxt["id"]])
        _save(sid, ch)
        LOG.info("live: %s: on now %s (%.0f s), then %s", sid, nxt["id"], nxt["dur"], ch.nxt["id"] if ch.nxt else "nothing")
    return


def _tuned(sid: str, ch: _Chan, t: float) -> None:
    """A live channel somebody is on counts as tuned in, so the radio keeps it stocked."""
    if t - ch.tuned >= TUNED_EVERY_S:
        ch.tuned = t
        _db().set_setting(f"station_last_tuned:{sid}", time.time())


def _count(sid: str, ch: _Chan, t: float) -> int:
    for who in [w for w, seen in ch.seen.items() if t - seen > IDLE_S]:
        ch.seen.pop(who, None)
    return len(ch.seen) + airwave.listeners(("live", sid))


def now(sid: str, who: str = "") -> dict[str, Any] | None:
    """What is on this channel at this moment, or None when the channel is not live. `who` is anything that tells
    one listener from another (it is only counted). `song` and `next` are database rows; `song` is None when the
    channel has nothing to play. `at` is negative in the quiet before a song starts."""
    st = _db().get("stations", sid) if sid else None
    if not is_live(st):
        return None
    with _lock:
        ch, t = _load(sid), clock()
        _advance(sid, ch, t)
        ch.heard = t
        if who:
            ch.seen[str(who)[:80]] = t
        _tuned(sid, ch, t)
        out: dict[str, Any] = {"song": None, "next": None, "rev": ch.rev, "server_time": t, "listeners": _count(sid, ch, t), "gap": GAP_S}
        cur = ch.cur
        if not cur:
            return out
        end = cur["start"] + cur["dur"]
        out.update(song=_db().get("songs", cur["id"]), started=cur["start"], duration=cur["dur"], at=round(t - cur["start"], 3),
                   left=round(end - t, 3), next=_row(ch.nxt["id"]) if ch.nxt else None, next_starts=round(end + GAP_S, 3))
        return out


def view(n: dict[str, Any], song_view: Any) -> dict[str, Any]:
    """`now` as the answer a client gets: the two songs drawn by `song_view`, the numbers as they are."""
    out = {k: v for k, v in n.items() if k not in ("song", "next")}
    out["live"] = True
    out["song"] = song_view(n["song"]) if n.get("song") else None
    out["next"] = song_view(n["next"]) if n.get("next") else None
    return out


def skip(sid: str) -> dict[str, Any] | None:
    """The owner moves the channel on: the song ends here for everyone and the next one starts after the usual
    second of quiet. None when the channel is not live."""
    st = _db().get("stations", sid) if sid else None
    if not is_live(st):
        return None
    with _lock:
        ch, t = _load(sid), clock()
        _advance(sid, ch, t)
        ch.heard = t
        cur = ch.cur
        if cur and t < cur["start"] + cur["dur"]:
            cur["dur"] = max(0.0, t - cur["start"] - 0.001)
            ch.rev += 1
            _advance(sid, ch, t)
            _save(sid, ch)
            LOG.info("live: %s was moved on by the owner", sid)
    return now(sid)


def listeners(sid: str) -> int:
    with _lock:
        ch = _chans.get(sid)
        return _count(sid, ch, clock()) if ch else airwave.listeners(("live", sid))


# --------------------------------------------------------------------------- the stream for radio apps
def _path(item: dict[str, Any] | None) -> Path | None:
    s = _row(item["id"]) if item else None
    return best_file(s) if s else None


def _due(sid: str):
    def due(t0: float):
        """What the stream plays from the moment t0 (the sender asks up to twelve seconds ahead)."""
        if not is_live(_db().get("stations", sid)):
            return None
        with _lock:
            ch, t = _load(sid), clock()
            _advance(sid, ch, t)
            _tuned(sid, ch, t)
            cur, nxt, edge = ch.cur, ch.nxt, 0.013      # the sender cuts to the frame, so a moment early is on time
            if not cur:
                return None
            end = cur["start"] + cur["dur"]
            if t0 < cur["start"] - edge:
                return None, 0.0, cur["start"]
            if t0 < end - edge:
                return _path(cur), max(0.0, t0 - cur["start"]), end
            if not nxt:
                return None
            ns = end + GAP_S
            if t0 < ns - edge:
                return None, 0.0, ns
            if t0 < ns + nxt["dur"] - edge:
                return _path(nxt), max(0.0, t0 - ns), ns + nxt["dur"]
            return None
    return due


def _rev(sid: str) -> int:
    ch = _chans.get(sid)
    return ch.rev if ch else 0


def stream(sid: str, title: str):
    """The channel as one endless MP3 for a radio app. Call from an `async def` route."""
    air = airwave.station(("live", sid), label=f"live-{sid}", kbps=STREAM_KBPS, due=_due(sid), rev=lambda: _rev(sid))
    return airwave.respond(air, title=title, limit=STREAM_MAX)
