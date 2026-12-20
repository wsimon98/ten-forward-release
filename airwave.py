"""airwave.py — one steady MP3 stream for radio apps.

A radio app (VLC, a kitchen radio, a car) wants one address that never ends. This makes it: whoever owns the
station says what is due at a moment on the clock (`due`), and the sender turns that into one unbroken run of
constant-bit-rate MP3 frames, handed out at the speed they are heard. It is encoded once per station while anyone
listens, whatever the number of listeners (ffmpeg encodes each song in a few seconds, shortly before it is due),
and stops ten seconds after the last one leaves.

Used by live channels (live.py) and by Screens (screens.py). Neither is needed for the other.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

LOG = logging.getLogger("tenforward.airwave")

AHEAD_S = 12        # how long before it is due the next stretch is asked for and encoded
QUIET_S = 3         # with nothing to play: this much quiet, then look again
LEAVE_S = 10        # off the air this long after the last listener left

# What is due from the moment t0 on: (file or None for quiet, seconds into the file, the moment on the clock it
# runs to). None when there is nothing to play at all.
Due = Callable[[float], "tuple[Path | None, float, float] | None"]


class Seg:
    """One stretch of the stream, from `t0` to `end` on the clock: ffmpeg encodes it as fast as it can into
    memory, and the sender hands it out at the speed it is heard. Constant bit rate at 48 kHz makes every frame the
    same size (576 bytes at 192k, 384 at 128k), so time and bytes convert exactly."""

    def __init__(self, kbps: int, path: Path | None, at: float, t0: float, end: float):
        import audio_utils
        frame = kbps * 3                                              # bytes in one frame of 24 ms
        self.t0 = t0
        self.total = max(1, round((end - t0) * kbps * 125 / frame)) * frame
        self.end = t0 + self.total / (kbps * 125)                     # to the frame, so the next one starts exactly here
        self.buf, self.lock, self.done = bytearray(), threading.Lock(), False
        src = (["-ss", f"{at:.3f}"] if at >= 0.5 else []) + ["-i", str(path)] if path else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        # a little longer than needed: the cut to the frame is made here, not by ffmpeg
        cmd = [audio_utils.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", *src, "-t", f"{end - t0 + 0.5:.3f}", "-vn", "-sn",
               "-map", "0:a:0", "-map_metadata", "-1", "-af", "apad", "-c:a", "libmp3lame", "-b:a", f"{kbps}k", "-ar", "48000", "-ac", "2",
               "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "pipe:1"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, name="airwave-encode", daemon=True).start()

    def _read(self) -> None:
        try:
            while len(self.buf) < self.total:
                chunk = self.proc.stdout.read(65536)
                if not chunk:
                    break
                with self.lock:
                    self.buf += chunk
        except Exception:
            pass
        finally:
            self.done = True
            self.close()

    def have(self) -> int:
        return len(self.buf)

    def over(self) -> bool:
        return self.done

    def take(self, a: int, b: int) -> bytes:
        with self.lock:
            return bytes(self.buf[a:b])

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:
            pass


class Air:
    """One station on the air. `rev`, when given, is a number that changes when what is on changes out of turn (the
    owner moved the station on): the sender then drops what it had encoded and asks again from where it is."""

    def __init__(self, label: str, kbps: int, due: Due, rev: Callable[[], Any] | None = None):
        self.label, self.kbps, self.due, self.rev = label, kbps, due, rev
        self.lock = threading.Lock()
        self.listeners: dict[Any, Any] = {}           # queue -> its event loop
        self.recent: collections.deque[bytes] = collections.deque()
        self.recent_n = 0
        self.thread: threading.Thread | None = None
        self.dead = False

    # ---- listeners
    def join(self, loop: Any, q: Any) -> bytes:
        with self.lock:
            self.listeners[q] = loop
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name=f"airwave-{self.label}", daemon=True)
                self.thread.start()
            return b"".join(self.recent)          # the last three seconds, so a player starts at once

    def leave(self, q: Any) -> None:
        with self.lock:
            self.listeners.pop(q, None)

    def count(self) -> int:
        with self.lock:
            return len(self.listeners)

    def _send(self, chunk: bytes) -> None:
        with self.lock:
            self.recent.append(chunk)
            self.recent_n += len(chunk)
            while self.recent_n > self.kbps * 125 * 3 and len(self.recent) > 1:
                self.recent_n -= len(self.recent.popleft())
            them = list(self.listeners.items())
        for q, loop in them:
            try:
                loop.call_soon_threadsafe(_offer, q, chunk)
            except RuntimeError:                  # the app is shutting down
                self.leave(q)

    def _segment(self, t0: float) -> Seg:
        """The sound that is due from the moment t0."""
        try:
            d = self.due(t0)
        except Exception:
            LOG.exception("airwave: %s could not say what is due", self.label)
            d = None
        if not d:
            return Seg(self.kbps, None, 0, t0, t0 + QUIET_S)
        path, at, end = d
        return Seg(self.kbps, path, max(0.0, at), t0, max(end, t0 + 0.024))

    def _rev(self) -> Any:
        try:
            return self.rev() if self.rev else None
        except Exception:
            return None

    def _run(self) -> None:
        """One unbroken run of MP3 frames, sent at the speed they are heard. Each stretch is encoded a little
        before it is due and cut to the frame, so nothing is lost or added between songs and the stream stays on
        the clock."""
        rate, quiet_since, seg, nxt = self.kbps * 125, None, None, None
        LOG.info("airwave: %s is on the air", self.label)
        try:
            seen = self._rev()
            seg, pos = self._segment(time.time()), 0
            while True:
                with self.lock:
                    gone = not self.listeners
                quiet_since = (quiet_since or time.time()) if gone else None
                if gone and time.time() - quiet_since > LEAVE_S:
                    return
                now = time.time()
                upto = min(seg.total, seg.have(), int((now - seg.t0 + 0.3) * rate))
                upto -= (upto - pos) % (self.kbps * 3)                # whole frames only, so a cut never splits one
                if upto > pos:
                    self._send(seg.take(pos, upto))
                    pos = upto
                rev = self._rev()
                if rev != seen:                                       # moved on out of turn: carry on from what was sent
                    seen, sent = rev, seg.t0 + pos / rate
                    for s in (seg, nxt):
                        if s:
                            s.close()
                    seg, nxt, pos = self._segment(sent), None, 0
                    continue
                if nxt is None and seg.end - now < AHEAD_S:
                    nxt = self._segment(seg.end)                      # made ahead, so the change of song has no gap
                if pos >= seg.total or (seg.over() and seg.have() - pos < self.kbps * 3) or now > seg.end + 5:
                    seg.close()
                    seg, nxt, pos = nxt or self._segment(seg.end), None, 0
                    continue
                time.sleep(0.1)
        except Exception:
            LOG.exception("airwave: %s stopped", self.label)
        finally:
            for s in (seg, nxt):
                if s:
                    s.close()
            with self.lock:
                self.dead = True
                them = list(self.listeners.items())
            for q, loop in them:                  # whoever is still there is let go, and may tune in again
                try:
                    loop.call_soon_threadsafe(_end, q)
                except RuntimeError:
                    pass
            LOG.info("airwave: %s is off the air", self.label)


_airs: dict[Any, Air] = {}
_airs_lock = threading.Lock()


def _end(q: Any) -> None:
    while not q.empty():
        q.get_nowait()
    q.put_nowait(None)


def _offer(q: Any, chunk: bytes) -> None:
    try:
        q.put_nowait(chunk)
    except asyncio.QueueFull:                     # a listener who cannot keep up is let go
        _end(q)


def station(key: Any, *, label: str, kbps: int, due: Due, rev: Callable[[], Any] | None = None) -> Air:
    """The station on the air under this key, or a new one when it has gone off the air."""
    with _airs_lock:
        air = _airs.get(key)
        if not air or air.dead:
            air = _airs[key] = Air(label, kbps, due, rev)
        return air


def listeners(key: Any) -> int:
    with _airs_lock:
        air = _airs.get(key)
    return air.count() if air and not air.dead else 0


def respond(air: Air, *, title: str, limit: int) -> StreamingResponse:
    """The answer to a radio app. Call it from an `async def` route: it takes its place on the running event loop."""
    if air.count() >= limit:
        raise HTTPException(503, "This station is full. Try again in a while.")
    q: asyncio.Queue = asyncio.Queue(maxsize=600)
    first = air.join(asyncio.get_running_loop(), q)

    async def stream():
        try:
            if first:
                yield first
            while True:
                chunk = await q.get()
                if chunk is None:
                    break
                yield chunk
        finally:
            air.leave(q)

    name = title.encode("ascii", "ignore").decode().strip() or "10FWD"
    return StreamingResponse(stream(), media_type="audio/mpeg", headers={
        "Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no", "icy-name": name, "icy-br": str(air.kbps), "icy-pub": "0"})
