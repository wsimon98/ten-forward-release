#!/usr/bin/env python3
"""The radio address of a published 10FWD screen, run on the web server itself.

A published screen is a folder of plain files (index.html, config.js, tracks/...). This small program reads that
folder and sends its songs as one steady MP3 stream for radio apps. It needs nothing from 10FWD: only Python 3, ffmpeg
and the folder. So the stream keeps playing when the computer that runs 10FWD is off, and a standby web server
that holds a copy of the folder can run its own.

It follows the same clock as the page (see `inStep` in static/screen/screen.js, and `step_now` in screens.py): the
song, and the place in it, come from the time alone, so the stream, the page, and a second web server holding the
same folder are all on the same song.

    python3 screen_radio.py /var/www/site/screens            # listens on 127.0.0.1:8491, address /radio.mp3
    python3 screen_radio.py FOLDER --port 8491 --kbps 128 --max 20 --name "My screen"

The web server then passes one address on to it, for example in Apache:

    <LocationMatch "^/screens/radio\\.mp3$">
        ProxyPass http://127.0.0.1:8491/radio.mp3 flushpackets=on
        Header always set Cache-Control "no-store"
    </LocationMatch>

Each song is encoded a few seconds before it is due, and only while someone listens. The stream is made once,
whatever the number of listeners, and stops ten seconds after the last one leaves.
"""
import argparse
import collections
import json
import queue
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

EPOCH = 1767225600.0            # 2026-01-01 00:00 UTC, the same day the page counts from
ARGS = None


def log(*a):
    print(time.strftime("%F %T"), *a, flush=True)


# ------------------------------------------------------------------ the clock (the same sums as the page, bit for bit)
def _imul(a, b):
    return ((a & 0xFFFFFFFF) * (b & 0xFFFFFFFF)) & 0xFFFFFFFF


def _step_raw(songs, rnd):
    h = 2166136261
    for ch in ",".join(s["id"] for s in songs):
        h = _imul(h ^ ord(ch), 16777619)
    state = [(h + rnd) & 0xFFFFFFFF]

    def r():
        state[0] = (state[0] + 0x6D2B79F5) & 0xFFFFFFFF
        t = _imul(state[0] ^ (state[0] >> 15), 1 | state[0])
        t = ((t + _imul(t ^ (t >> 7), 61 | t)) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    each = []
    for c in sorted({int(s.get("ch") or 0) for s in songs}):
        a = [s for s in songs if int(s.get("ch") or 0) == c]
        for i in range(len(a) - 1, 0, -1):
            j = int(r() * (i + 1))
            a[i], a[j] = a[j], a[i]
        each.append(a)
    order = []
    for i in range(max(len(a) for a in each)):
        order += [a[i] for a in each if i < len(a)]
    return order


def step_order(songs, rnd):
    """The order of one round of the list; what `inStep` in the page gives, bit for bit. A song never plays twice
    running where one round meets the next: a round that would open with the song the last one closed on trades its
    first song for a later one of the same channel (never the last, so the next round can tell what this one closes
    on). Two songs simply take turns."""
    order = _step_raw(songs, rnd)
    n = len(order)
    if n == 2:
        return list(songs)
    if n > 2 and rnd > 0 and _step_raw(songs, rnd - 1)[n - 1]["id"] == order[0]["id"]:
        ch = int(order[0].get("ch") or 0)
        k = next((i for i in range(1, n - 1) if int(order[i].get("ch") or 0) == ch), 1)
        order[0], order[k] = order[k], order[0]
    return order


def step_now(songs, now=None):
    """The song the clock says is on, how far into it, and how long it still runs."""
    songs = sorted((s for s in songs if float(s.get("duration_s") or 0) > 5), key=lambda s: s["id"])
    if not songs:
        return None
    total = 0.0
    for s in songs:
        total += s["duration_s"]
    t = (time.time() if now is None else now) - EPOCH
    rnd = int(t // total)
    at = t - rnd * total
    order = step_order(songs, rnd)
    for s in order:
        if at < s["duration_s"]:
            return {"song": s, "at": at, "left": s["duration_s"] - at}
        at -= s["duration_s"]
    return {"song": order[0], "at": 0.0, "left": order[0]["duration_s"]}


# ------------------------------------------------------------------ the folder
_seen = {"stamp": None, "songs": [], "title": ""}


def read_folder():
    """The songs the copy holds, from its config.js. Read again only when that file has changed. A copy that is
    being replaced right now (no file for a moment) keeps the list it had."""
    f = ARGS.folder / "config.js"
    try:
        st = f.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp != _seen["stamp"]:
            text = f.read_text(encoding="utf-8")
            cfg = json.loads(text[text.index("{"):text.rindex("}") + 1])
            songs = []
            for s in cfg.get("playlist") or []:
                p = (ARGS.folder / str(s.get("url") or "")).resolve()
                if ARGS.folder not in p.parents:             # only files inside the folder
                    continue
                songs.append({"id": str(s["id"]), "duration_s": float(s.get("duration_s") or 0), "ch": int(s.get("ch") or 0), "path": p})
            _seen.update(stamp=stamp, songs=songs, title=str(cfg.get("title") or ""))
            log("the folder holds %d songs" % len(songs))
    except Exception as e:
        if _seen["stamp"] != "failed":
            log("could not read %s: %s" % (f, e))
        if not _seen["songs"]:
            _seen["stamp"] = "failed"
    return _seen["songs"]


# ------------------------------------------------------------------ the stream
class Seg:
    """One song's stretch of the stream, from `t0` to `end` on the clock: ffmpeg encodes it as fast as it can into
    memory, and the sender hands it out at the speed it is heard. Constant bit rate at 48 kHz makes every frame the
    same size (3 bytes per kbit/s), so time and bytes convert exactly."""

    def __init__(self, path, at, t0, end):
        frame = ARGS.kbps * 3
        self.t0 = t0
        self.total = max(1, round((end - t0) * ARGS.kbps * 125 / frame)) * frame
        self.end = t0 + self.total / (ARGS.kbps * 125)
        self.buf, self.lock, self.done = bytearray(), threading.Lock(), False
        if path is not None and path.is_file():
            src = (["-ss", "%.3f" % at] if at >= 0.5 else []) + ["-i", str(path)]
        else:                                                # a song that is not there is a stretch of quiet, to keep the clock
            src = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        cmd = [ARGS.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *src, "-t", "%.3f" % (end - t0 + 0.5), "-vn", "-sn",
               "-map", "0:a:0", "-map_metadata", "-1", "-af", "apad", "-c:a", "libmp3lame", "-b:a", "%dk" % ARGS.kbps, "-ar", "48000", "-ac", "2",
               "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "pipe:1"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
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

    def take(self, a, b):
        with self.lock:
            return bytes(self.buf[a:b])

    def close(self):
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:
            pass


def segment(t0):
    """The sound that is due from the moment t0 to the end of the song the clock has on then."""
    now = step_now(read_folder(), t0 + 0.05)
    if not now:
        return Seg(None, 0, t0, t0 + 3)                      # nothing to play: three seconds of quiet, then look again
    return Seg(now["song"]["path"], now["at"], t0, t0 + 0.05 + now["left"])


class Air:
    def __init__(self):
        self.lock = threading.Lock()
        self.listeners = set()
        self.recent, self.recent_n = collections.deque(), 0
        self.thread = None

    def join(self, q):
        with self.lock:
            self.listeners.add(q)
            first = b"".join(self.recent)                    # the last three seconds, so a player starts at once
            if not self.thread or not self.thread.is_alive():
                self.recent.clear()
                self.recent_n, first = 0, b""
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            return first

    def leave(self, q):
        with self.lock:
            self.listeners.discard(q)

    def _send(self, chunk):
        with self.lock:
            self.recent.append(chunk)
            self.recent_n += len(chunk)
            while self.recent_n > ARGS.kbps * 125 * 3 and len(self.recent) > 1:
                self.recent_n -= len(self.recent.popleft())
            them = list(self.listeners)
        for q in them:
            try:
                q.put_nowait(chunk)
            except queue.Full:                               # a listener who cannot keep up is let go
                self.leave(q)
                try:
                    while True:
                        q.get_nowait()
                except queue.Empty:
                    pass
                q.put(None)

    def _run(self):
        rate, quiet_since, seg, nxt = ARGS.kbps * 125, None, None, None
        log("on the air")
        try:
            seg, pos = segment(time.time()), 0
            while True:
                with self.lock:
                    gone = not self.listeners
                quiet_since = (quiet_since or time.time()) if gone else None
                if gone and time.time() - quiet_since > 10:
                    return
                now = time.time()
                upto = min(seg.total, len(seg.buf), int((now - seg.t0 + 0.3) * rate))
                if upto > pos:
                    self._send(seg.take(pos, upto))
                    pos = upto
                if nxt is None and seg.end - now < 12:
                    nxt = segment(seg.end)                   # made ahead, so the change of song has no gap
                if pos >= seg.total or (seg.done and pos >= len(seg.buf)) or now > seg.end + 5:
                    seg.close()
                    seg, nxt, pos = nxt or segment(seg.end), None, 0
                    continue
                time.sleep(0.1)
        except Exception as e:
            log("the stream stopped: %r" % (e,))
        finally:
            for s in (seg, nxt):
                if s:
                    s.close()
            with self.lock:
                them, self.listeners = list(self.listeners), set()
            for q in them:                                   # whoever is still there is let go, and may tune in again
                q.put(None)
            log("off the air")


AIR = Air()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"                            # the stream has no length: it ends when the connection does

    def log_message(self, *a):
        pass

    def _head(self, code, kind):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-cache, no-store")
        if code == 200:
            name = (ARGS.name or _seen["title"] or "10FWD screen").encode("ascii", "ignore").decode().strip() or "10FWD screen"
            self.send_header("icy-name", name)
            self.send_header("icy-br", str(ARGS.kbps))
            self.send_header("icy-pub", "0")
            self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def _ok(self):
        if self.path.split("?")[0] != "/radio.mp3":
            self._head(404, "text/plain")
            return False
        if not read_folder():
            self._head(404, "text/plain")
            self.wfile.write(b"This screen has no songs yet.\n")
            return False
        if len(AIR.listeners) >= ARGS.max:
            self._head(503, "text/plain")
            self.wfile.write(b"This station is full. Try again in a while.\n")
            return False
        return True

    def do_HEAD(self):
        if self._ok():
            self._head(200, "audio/mpeg")

    def do_GET(self):
        if not self._ok():
            return
        q = queue.Queue(maxsize=600)
        first = AIR.join(q)
        try:
            self._head(200, "audio/mpeg")
            if first:
                self.wfile.write(first)
            while True:
                chunk = q.get(timeout=30)
                if chunk is None:
                    break
                self.wfile.write(chunk)
        except (OSError, queue.Empty):
            pass
        finally:
            AIR.leave(q)


def main():
    global ARGS
    ap = argparse.ArgumentParser(description="The radio address of a published 10FWD screen.")
    ap.add_argument("folder", type=Path, help="the published screen's folder on this web server (the one holding config.js)")
    ap.add_argument("--bind", default="127.0.0.1", help="address to listen on (default: this computer only; the web server passes listeners on)")
    ap.add_argument("--port", type=int, default=8491)
    ap.add_argument("--kbps", type=int, default=128, choices=(96, 128, 160, 192, 256, 320))
    ap.add_argument("--max", type=int, default=20, help="listeners at once")
    ap.add_argument("--name", default="", help="the station's name shown in radio apps (default: the screen's title)")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--now", action="store_true", help="print the song the clock has on and stop")
    ARGS = ap.parse_args()
    ARGS.folder = ARGS.folder.resolve()
    songs = read_folder()
    if ARGS.now:
        n = step_now(songs)
        print(json.dumps({"time": time.time(), "id": n["song"]["id"], "at": round(n["at"], 2), "left": round(n["left"], 2)} if n else None))
        return
    srv = ThreadingHTTPServer((ARGS.bind, ARGS.port), Handler)
    srv.daemon_threads = True
    log("listening on %s:%d for %s (%d kbit/s, %d listeners at most)" % (ARGS.bind, ARGS.port, ARGS.folder, ARGS.kbps, ARGS.max))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
