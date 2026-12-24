"""shrink.py — keeps the library's uncompressed audio as FLAC: the same samples, a little over half the space.

It runs in its own thread inside the server, so every database write goes through the server's own connection, and only
while the line is empty: nothing queued, nothing rendering. One file at a time:

  1. master.wav -> master.flac beside it, in a low-priority process;
  2. both are read back and compared sample for sample; any difference and the FLAC is dropped, the WAV stays;
  3. the song's record is pointed at the FLAC. The WAV stays where it is for KEEP_WAV_S, for anything still reading it;
  4. a later pass compares the two once more and only then removes the WAV.

Audio FLAC cannot hold exactly (floating point) is left alone."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import soundfile as sf

from audio_utils import ffmpeg_bin

LOG = logging.getLogger("tenforward.shrink")
KEEP_WAV_S = 3600.0
PCM = {"PCM_16": "s16", "PCM_24": "s32"}


def same_audio(a: Path, b: Path) -> bool:
    """Every sample equal, and the same rate, channels and length."""
    with sf.SoundFile(str(a)) as x, sf.SoundFile(str(b)) as y:
        if (x.samplerate, x.channels, x.frames, x.subtype) != (y.samplerate, y.channels, y.frames, y.subtype) or not x.frames:
            return False
        left = x.frames
        while left > 0:
            p, q = x.read(1 << 18, dtype="int32", always_2d=True), y.read(1 << 18, dtype="int32", always_2d=True)
            if not len(p) or p.shape != q.shape or not (p == q).all():
                return False
            left -= len(p)
    return True


def to_flac(wav: Path) -> Path | None:
    """A checked FLAC beside the WAV, or None (and nothing left behind) when it cannot be exact."""
    flac, tmp = wav.with_suffix(".flac"), wav.with_suffix(".flac.part")
    try:
        fmt = PCM.get(sf.info(str(wav)).subtype)
        if not fmt:
            return None
        low = ["nice", "-n", "19"] if os.name != "nt" else []
        subprocess.run([*low, ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav), "-map", "0:a:0", "-c:a", "flac",
                        "-compression_level", "8", "-sample_fmt", fmt, "-threads", "1", "-f", "flac", str(tmp)], check=True, capture_output=True, timeout=600)
        if not same_audio(wav, tmp):
            LOG.warning("%s did not come back sample for sample: the WAV stays", wav)
            return None
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, flac)
        return flac
    except Exception as e:
        LOG.warning("could not shrink %s: %s", wav, e)
        return None
    finally:
        tmp.unlink(missing_ok=True)


class Shrinker(threading.Thread):
    def __init__(self, db, library: Path, idle: Callable[[], bool], enabled: Callable[[], bool]):
        super().__init__(daemon=True, name="tf-shrink")
        self.db, self.library, self.idle, self.enabled = db, Path(library), idle, enabled
        self.skip: set[str] = set()     # could not be made exact: not tried again until a restart

    def run(self):
        time.sleep(60)
        while True:
            n = 0
            try:
                n = self.sweep()
            except Exception:
                LOG.exception("shrink pass failed")
            time.sleep(60 if n else 600)

    def sweep(self) -> int:
        """One pass over the library. Stops the moment there is a song to make. Returns how many files it dealt with."""
        made = gone = 0
        saved = 0
        for song in self.db.query("songs", "status='ready'", order="created ASC"):
            d = self.library / song["id"]
            for key, name in list((song.get("files") or {}).items()):
                if not self.enabled() or not self.idle():
                    return self._report(made, gone, saved)
                name = str(name)
                path = d / name
                if name.endswith(".wav") and str(path) not in self.skip and path.is_file():
                    if self.convert(song["id"], key, path):
                        made += 1
                    else:
                        self.skip.add(str(path))
                elif name.endswith(".flac"):
                    size = self.drop_wav(path)
                    gone, saved = gone + (size > 0), saved + size
        return self._report(made, gone, saved)

    def _report(self, made: int, gone: int, saved: int) -> int:
        if made or gone:
            LOG.info("shrink: %d file(s) now FLAC, %d checked original(s) removed, %.2f GB back", made, gone, saved / 1e9)
        return made + gone

    def convert(self, song_id: str, key: str, wav: Path) -> bool:
        flac = to_flac(wav)
        if flac is None:
            return False
        with self.db._lock:      # read and write in one go: nobody else's change to this song is lost
            song = self.db.get("songs", song_id)
            files = dict((song or {}).get("files") or {})
            if files.get(key) != wav.name:
                flac.unlink(missing_ok=True)      # deleted or changed meanwhile
                return False
            for k, v in files.items():
                if v == wav.name:
                    files[k] = flac.name
            self.db.update("songs", song_id, files=files)
        self._meta(wav.parent, files)
        return True

    @staticmethod
    def _meta(folder: Path, files: dict[str, Any]) -> None:
        p = folder / "meta.json"
        try:
            meta = json.loads(p.read_text(encoding="utf-8"))
            meta["files"] = files
            tmp = p.with_suffix(".json.part")
            tmp.write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            LOG.debug("meta.json not updated in %s", folder, exc_info=True)

    def drop_wav(self, flac: Path) -> int:
        """Remove the WAV a FLAC replaced, once it is an hour old and still the same audio. Returns the bytes given back."""
        wav = flac.with_suffix(".wav")
        try:
            if not wav.is_file() or not flac.is_file() or time.time() - flac.stat().st_mtime < KEEP_WAV_S:
                return 0
            if self.db.count("jobs", "status IN ('queued','running') AND params LIKE ?", (f"%{flac.parent.name}%",)):
                return 0
            if not same_audio(wav, flac):
                LOG.error("%s no longer matches its FLAC: both stay", wav)
                return 0
            size = wav.stat().st_size - flac.stat().st_size
            wav.unlink()
            return max(1, size)
        except Exception:
            LOG.exception("could not check %s", wav)
            return 0
