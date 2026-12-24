"""screens.py — screens: a full-screen page for a TV.

A screen loops a background video, shows slides over it (words, pictures, a folder of pictures such as a menu or a
PowerPoint exported as images, a link drawn as a QR code) and plays one channel's finished songs. Scenes inside a
screen are picked by date, day and hour, so a season or a lunch menu is just a scene with dates on it.

A screen is a folder:

    screens/<name>/screen.json     the settings
    screens/<name>/media/          its own videos and pictures

Pages (open, read-only, like the public dial):
    /screen/                       the list
    /screen/<name>/                the page for the TV

Settings (admin only): /api/screens...   The Screens tab is static/screens.js.

A screen does NOT count as a listener unless it is told to (`keep_generating`): it plays what the channel already
has. It only asks for songs to bring a thin channel up to `min_songs` (10), one at a time, and never when the
owner has switched song-making off (power, auto stock, or the channel's own switch).

The same page runs from a plain folder with no server: `export_bundle` writes one (page, videos, pictures, a set
of finished songs, a start file). That folder is also what goes on a web host, so visitors there never reach
this computer and cannot cause a song to be made.

    python screens.py export <name> <folder> [--songs 30]
"""
from __future__ import annotations

import ftplib
import hashlib
import html
import json
import logging
import re
import shlex
import shutil
import ssl
import subprocess
import tarfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

import airwave
import auth
import qrgen
import radio

LOG = logging.getLogger("tenforward.screens")
TF_ROOT = Path(__file__).resolve().parent
ROOT = TF_ROOT / "screens"
PAGE = TF_ROOT / "static" / "screen"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SEG_RE = re.compile(r"^[A-Za-z0-9 ._()'&,+\-\[\]]+$")
VIDEO_EXT = {".mp4", ".webm", ".m4v", ".mov"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
AUDIO_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac"}
MEDIA_TYPES = {".mp4": "video/mp4", ".webm": "video/webm", ".m4v": "video/mp4", ".mov": "video/quicktime", ".png": "image/png",
               ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
APP_TYPES = {".js": "application/javascript", ".css": "text/css", ".html": "text/html", ".ttf": "font/ttf", ".txt": "text/plain",
             ".png": "image/png", ".jpg": "image/jpeg", ".mp4": "video/mp4", ".webm": "video/webm", ".json": "application/json"}
EFFECTS = ("snow", "snowball-kids", "fireflies", "leaves")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SLIDE_TYPES = ("text", "image", "folder", "qr")
MAX_UPLOAD = 4 * 1024 ** 3
MIN_SONGS_DEFAULT = 10            # a screen wants at least this many songs to rotate
LIVE_PLAYLIST = 200
ASK_EVERY_S = 90                  # the least time between two songs asked for to fill a thin channel

public = APIRouter(prefix="/screen")
admin = APIRouter(prefix="/api/screens", dependencies=[Depends(auth.admin_only)])
_ctx: dict[str, Any] = {}
_asking: set[str] = set()
_lock = threading.Lock()


def setup(*, db, library: Path, enqueue: Callable, power_on: Callable, cfg: Callable, version: str,
          hold: Callable | None = None) -> APIRouter:
    """Wired by server.py once the database and the job line exist (this module never imports server). `hold` says
    whether songs nobody asked for by hand are being held back, and why (server.background_hold)."""
    _ctx.update(db=db, library=library, enqueue=enqueue, power_on=power_on, cfg=cfg, version=version, hold=hold)
    # the TV is not signed in: the pages are open, the settings are not
    if "/screen/" not in auth.PUBLIC_PREFIX:
        auth.PUBLIC_PREFIX = tuple(auth.PUBLIC_PREFIX) + ("/screen/",)
        auth.PUBLIC_EXACT = set(auth.PUBLIC_EXACT) | {"/screen"}
    first = not ROOT.exists()
    ROOT.mkdir(parents=True, exist_ok=True)
    if first:
        try:
            seed_example()
        except Exception:
            LOG.exception("screens: could not write the example screen")
    threading.Thread(target=_pub_auto, name="screen-publish-timer", daemon=True).start()
    threading.Thread(target=_keep_auto, name="screen-song-timer", daemon=True).start()
    router = APIRouter()
    router.include_router(public)
    router.include_router(admin)
    return router


def _db():
    return _ctx["db"]


# --------------------------------------------------------------------------- names and paths
def check_name(name: str) -> str:
    if not NAME_RE.fullmatch(name or ""):
        raise HTTPException(404, "no such screen")
    return name


def screen_dir(name: str) -> Path:
    return ROOT / check_name(name)


def media_dir(name: str) -> Path:
    return screen_dir(name) / "media"


def safe_rel(rel: str) -> str | None:
    """A path inside a media folder, or None when it is not a plain one (no .., no drive, no odd characters)."""
    rel = str(rel or "").replace("\\", "/").strip().strip("/")
    parts = [p for p in rel.split("/") if p]
    if not parts or len(parts) > 6 or any(p in (".", "..") or p.startswith(".") or not SEG_RE.fullmatch(p) for p in parts):
        return None
    return "/".join(parts)


def _inside(base: Path, rel: str) -> Path | None:
    rel = safe_rel(rel) or ""
    if not rel:
        return None
    p = (base / rel).resolve()
    try:
        p.relative_to(base.resolve())
    except ValueError:
        return None
    return p


def _natural(s: str) -> list[Any]:
    """Slide2 before Slide10."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def themes() -> list[str]:
    names = sorted(p.stem for p in (PAGE / "themes").glob("*.css"))
    return (["clean"] if "clean" in names else []) + [n for n in names if n != "clean"]


def pack_dirs() -> list[Path]:
    """Videos every screen can pick: the ones that ship with the app (static/screen/pack) and this install's own
    shared ones (screens/_pack: the owner's clips, for example stock footage, which must never ship)."""
    return [PAGE / "pack", ROOT / "_pack"]


def pack_file(fname: str) -> Path | None:
    for d in pack_dirs():
        p = _inside(d, fname)
        if p and p.is_file() and p.suffix.lower() in VIDEO_EXT:
            return p
    return None


def pack_videos() -> list[str]:
    return sorted({p.name for d in pack_dirs() if d.exists() for p in d.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT})


def list_screens() -> list[str]:
    return sorted(p.name for p in ROOT.iterdir() if p.is_dir() and NAME_RE.fullmatch(p.name) and (p / "screen.json").exists()) if ROOT.exists() else []


# --------------------------------------------------------------------------- the settings file
def _txt(v: Any, n: int) -> str:
    return str(v if v is not None else "").replace("\r", "").strip()[:n]


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _when(v: Any) -> str:
    s = _txt(v, 10)
    return s if re.fullmatch(r"(\d{4}-)?(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", s) else ""


def _hours(v: Any) -> str:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", str(v or ""))
    if not m or int(m[1]) > 24 or int(m[3]) > 24 or int(m[2]) > 59 or int(m[4]) > 59:
        return ""
    return f"{int(m[1]):02d}:{m[2]}-{int(m[3]):02d}:{m[4]}"


def clean_slide(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("type") not in SLIDE_TYPES:
        return None
    s: dict[str, Any] = {"type": raw["type"], "seconds": round(_num(raw.get("seconds"), 2, 3600, 12))}
    lines = raw.get("lines")
    if isinstance(lines, str):
        lines = lines.split("\n")
    lines = [_txt(x, 300) for x in (lines or []) if _txt(x, 300)][:12]
    if s["type"] == "text":
        s.update(title=_txt(raw.get("title"), 200), lines=lines)
        if not s["title"] and not lines:
            return None
    elif s["type"] == "qr":
        url = _txt(raw.get("url"), 400)
        if not re.match(r"^(https?://|mailto:|tel:)\S+$", url, re.I):
            raise HTTPException(400, "a link slide needs a web address that starts with http:// or https://")
        try:
            qrgen.matrix(url)
        except qrgen.TooLong as e:
            raise HTTPException(400, str(e))
        s.update(title=_txt(raw.get("title"), 200), lines=lines, url=url, caption=_txt(raw.get("caption"), 120))
    elif s["type"] == "image":
        f = safe_rel(raw.get("file"))
        if not f or Path(f).suffix.lower() not in IMAGE_EXT:
            return None
        s.update(file=f, fit="cover" if raw.get("fit") == "cover" else "contain", caption=_txt(raw.get("caption"), 200))
    else:
        f = safe_rel(raw.get("folder"))
        if not f:
            return None
        s.update(folder=f, fit="cover" if raw.get("fit") == "cover" else "contain")
    return s


def clean_scene(raw: Any, n: int) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    videos = []
    for v in raw.get("videos") or []:
        v = str(v or "")
        if v.startswith("pack:"):
            if re.fullmatch(r"[A-Za-z0-9 ._-]+", v[5:]) and Path(v).suffix.lower() in VIDEO_EXT:
                videos.append(v)
        elif safe_rel(v) and Path(v).suffix.lower() in VIDEO_EXT:
            videos.append(safe_rel(v))
    return {
        "name": _txt(raw.get("name"), 60) or f"scene {n}",
        "from": _when(raw.get("from")), "to": _when(raw.get("to")),
        "days": [d for d in DAYS if d in [str(x).lower()[:3] for x in (raw.get("days") or [])]],
        "hours": _hours(raw.get("hours")),
        "videos": videos[:24],
        "video_order": "random" if raw.get("video_order") == "random" else "in_order",
        "video_minutes": _num(raw.get("video_minutes"), 0, 1440, 10),
        "effects": [e for e in (raw.get("effects") or []) if e in EFFECTS],
        "effects_when": "always" if raw.get("effects_when") == "always" else "slides",   # slides = only while a slide is up
        "slides": [s for s in (clean_slide(x) for x in (raw.get("slides") or [])[:200]) if s],
    }


KEEP_MODES = ("off", "always", "hours", "until")


def _clean_keep(raw: dict[str, Any]) -> dict[str, Any]:
    """New songs for a screen: off (fill to the minimum only), always (while it is open on a TV), hours (every day
    between two times) or until (for the next few hours, counted from the save that asked for them)."""
    mode = raw.get("keep_mode") if raw.get("keep_mode") in KEEP_MODES else ("always" if raw.get("keep_generating") else "off")
    until = _num(raw.get("keep_until"), 0, 4e9, 0)
    if mode == "until" and raw.get("keep_for_hours") not in (None, ""):
        until = time.time() + _num(raw.get("keep_for_hours"), 0, 24, 0) * 3600
    tz = str(raw.get("keep_tz") or "")
    return {"keep_mode": mode, "keep_hours": _hours(raw.get("keep_hours")), "keep_until": round(until),
            "keep_tz": tz if re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", tz) else "",      # the owner's time zone, sent by the Screens tab
            "keep_generating": mode == "always"}


def _owner_now(cfg: dict[str, Any]) -> datetime:
    """The time where the screen's owner is; this computer's own clock when the zone is unknown."""
    if cfg.get("keep_tz"):
        try:
            from zoneinfo import ZoneInfo
            return datetime.now(ZoneInfo(cfg["keep_tz"]))
        except Exception:
            pass
    return datetime.now()


def keep_mode(cfg: dict[str, Any]) -> str:
    return cfg.get("keep_mode") or ("always" if cfg.get("keep_generating") else "off")


def keeping(cfg: dict[str, Any]) -> bool:
    """Is this screen keeping its channels cooking right now?"""
    mode = keep_mode(cfg)
    if mode == "always":
        return True
    if mode == "until":
        return time.time() < float(cfg.get("keep_until") or 0)
    if mode == "hours":
        m = re.fullmatch(r"(\d\d):(\d\d)-(\d\d):(\d\d)", cfg.get("keep_hours") or "")
        if not m:
            return False
        now = _owner_now(cfg)
        t, a, b = now.hour * 60 + now.minute, int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
        return a <= t < b if a < b else (t >= a or t < b) if a > b else False      # 22:00-06:00 runs over midnight
    return False


def clean(raw: Any) -> dict[str, Any]:
    """Whatever was typed or uploaded, made into a settings file the page can trust."""
    raw = raw if isinstance(raw, dict) else {}
    th = _txt(raw.get("theme"), 40)
    scenes = [clean_scene(s, i + 1) for i, s in enumerate((raw.get("scenes") or [])[:40])]
    return {
        "title": _txt(raw.get("title"), 120),
        "theme": th if th in themes() else "clean",
        "station": _txt(raw.get("station"), 64),
        "station2": _txt(raw.get("station2"), 64),            # optional second channel: the two take turns, song by song
        "volume": round(_num(raw.get("volume"), 0, 1, 0.6), 2),
        "min_songs": int(_num(raw.get("min_songs"), 0, 200, MIN_SONGS_DEFAULT)),
        **_clean_keep(raw),
        "show_song": bool(raw.get("show_song")),
        "in_step": raw.get("in_step") is not False,   # like a radio: every TV and visitor hears the same song at the same moment, by the clock
        "slide_order": "random" if raw.get("slide_order") == "random" else "in_order",
        "gap_seconds": round(_num(raw.get("gap_seconds"), 0, 3600, 20)),
        "scenes": scenes or [clean_scene({"name": "all year"}, 1)],
    }


def load(name: str) -> dict[str, Any]:
    p = screen_dir(name) / "screen.json"
    if not p.exists():
        raise HTTPException(404, "no such screen")
    try:
        return clean(json.loads(p.read_text(encoding="utf-8-sig")))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"screens/{name}/screen.json could not be read: {e}")


def save(name: str, raw: Any) -> dict[str, Any]:
    cfg = clean(raw)
    d = screen_dir(name)
    (d / "media").mkdir(parents=True, exist_ok=True)
    tmp = d / "screen.json.tmp"
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(d / "screen.json")
    return cfg


def media_list(name: str) -> list[dict[str, Any]]:
    base = media_dir(name)
    out = []
    if base.exists():
        for p in sorted(base.rglob("*"), key=lambda x: _natural(x.relative_to(base).as_posix())):
            ext = p.suffix.lower()
            if p.is_file() and (ext in VIDEO_EXT or ext in IMAGE_EXT):
                rel = p.relative_to(base).as_posix()
                out.append({"file": rel, "folder": str(Path(rel).parent.as_posix()) if "/" in rel else "", "kind": "video" if ext in VIDEO_EXT else "image", "size": p.stat().st_size})
    return out


# --------------------------------------------------------------------------- songs
def best_file(song: dict[str, Any]) -> Path | None:
    files = song.get("files") or {}
    for key in ("mp3", "voiced", "master"):
        if files.get(key):
            p = _ctx["library"] / song["id"] / files[key]
            if p.exists():
                return p
    return None


def _station_songs(station_id: str, limit: int) -> list[dict[str, Any]]:
    """The channel's finished songs, hearted first, then newest. Never a banned one."""
    db = _db()
    if not station_id or not db.get("stations", station_id):
        return []
    where, params = radio.station_songs_where(db, station_id)
    where = (f"({where}) AND " if where else "") + "status='ready' AND COALESCE(banned,0)=0"
    return db.query("songs", where, params, order="COALESCE(liked,0) DESC, created DESC", limit=limit)


def _seconds(song: dict[str, Any], p: Path) -> float:
    """How long the song runs. A screen in step reads its place in the song off the clock, so this has to be there."""
    d = float(song.get("duration_s") or 0)
    if d <= 0:
        try:
            import audio_utils
            d = float(audio_utils.duration_seconds(p))
        except Exception:
            d = 0
    return round(d, 2)


def stations_of(cfg: dict[str, Any]) -> list[str]:
    """The screen's channels: one, or two that take turns."""
    out: list[str] = []
    for sid in (cfg.get("station") or "", cfg.get("station2") or ""):
        if sid and sid not in out:
            out.append(sid)
    return out


def _in_screen(cfg: dict[str, Any], song_id: str) -> bool:
    return any(s["id"] == song_id for sid in stations_of(cfg) for s in _station_songs(sid, 2000))


def playlist(cfg: dict[str, Any], limit: int = LIVE_PLAYLIST) -> tuple[list[dict[str, Any]], list[Path]]:
    """`limit` songs in all, shared evenly between the screen's channels. `ch` says which channel a song is from so
    the page can take turns; the page never shows it."""
    out, files = [], []
    sids = stations_of(cfg)
    seen: set[str] = set()
    for ch, sid in enumerate(sids):
        per = -(-limit // len(sids))                        # half each, rounded up
        n = 0
        for s in _station_songs(sid, per * 2 + len(seen)):
            p = best_file(s)
            if n >= per or len(out) >= limit:
                break
            if s["id"] in seen or not p or p.suffix.lower() not in AUDIO_TYPES:
                continue
            seen.add(s["id"])
            out.append({"id": s["id"], "title": s.get("title") or "", "duration_s": _seconds(s, p), "url": f"tracks/{s['id']}{p.suffix.lower()}", "ch": ch})
            files.append(p)
            n += 1
    return out, files


def status(cfg: dict[str, Any]) -> dict[str, Any]:
    """Where the screen's music stands, in words the Screens tab can show as they are. With two channels the counts
    are added up and each channel is also listed by itself (the minimum is per channel)."""
    sids = stations_of(cfg)
    if len(sids) < 2:
        one = _status_one(cfg, sids[0] if sids else "")
        out = {**one, "channels": [one] if one["station"] else []}
    else:
        each = [_status_one(cfg, sid) for sid in sids]
        live = [x for x in each if x["station"]]
        out = {"station": " + ".join(x["station"] for x in live) or None, "ready": sum(x["ready"] for x in each), "want": each[0]["want"],
               "queued": sum(x["queued"] for x in each), "can_make": any(x["can_make"] for x in each), "note": " ".join(x["note"] for x in each if x["note"]), "channels": each}
    out["keeping"] = keeping(cfg)
    return out


def _status_one(cfg: dict[str, Any], sid: str) -> dict[str, Any]:
    db = _db()
    st = db.get("stations", sid) if sid else None
    want = int(cfg.get("min_songs") or 0)
    if not st:
        return {"station": None, "ready": 0, "want": want, "queued": 0, "can_make": False, "note": "No channel picked: this screen is silent." if not sid else "That channel is gone: pick another."}
    where, params = radio.station_songs_where(db, sid)
    ready = db.count("songs", (f"({where}) AND " if where else "") + "status='ready' AND COALESCE(banned,0)=0", params)
    queued = radio.queued_count(db, sid)
    why = ""
    if radio.is_favorites(st):
        why = "Favorites holds hearted songs and never makes its own."
    elif not st.get("enabled", 1):
        why = "The channel is off the dial."
    elif not st.get("auto_generate", 1):
        why = "The channel is set not to make songs."
    elif not _ctx["power_on"]():
        why = "The power switch is off."
    elif not db.setting("radio_autofill", True):
        why = "Auto stock is off."
    elif _ctx.get("hold") and _ctx["hold"]()[0]:
        why = _ctx["hold"]()[1]
    note = ""
    if ready < want:
        note = f"{st.get('name')} has {ready} of the {want} songs this screen wants. " + (why or ("More are being made." if queued else "More will be made."))
    elif keeping(cfg) and why:
        note = f"New songs are switched on for this screen, but: {why}"
    return {"id": sid, "station": st.get("name"), "ready": ready, "want": want, "queued": queued, "can_make": not why, "note": note}


def heartbeat(name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Called while a screen is on a TV (and when its settings are saved). Fills a thin channel up to the screen's
    minimum, one song at a time, and counts as a listener only when the screen is told to keep the channel cooking."""
    for sid in stations_of(cfg):
        _beat_one(name, cfg, sid)
    return status(cfg)


def _beat_one(name: str, cfg: dict[str, Any], sid: str, more: bool = False) -> dict[str, Any]:
    """`more` is the clock asking (a screen set to make songs between two hours, or for the next few): one new song
    at a time, however many the channel already has."""
    stt = _status_one(cfg, sid)
    if not stt["station"] or not stt["can_make"]:
        return stt
    db = _db()
    if keeping(cfg):
        db.set_setting(f"station_last_tuned:{sid}", time.time())
    if (stt["ready"] + stt["queued"] < stt["want"] and stt["queued"] < 2) or (more and stt["queued"] < 1):
        with _lock:
            last = float(db.setting(f"screen_asked:{sid}", 0) or 0)
            if sid in _asking or time.time() - last < ASK_EVERY_S:
                return stt
            _asking.add(sid)
            db.set_setting(f"screen_asked:{sid}", time.time())

        def ask() -> None:
            try:
                st = db.get("stations", sid)
                _ctx["enqueue"]("song", radio.plan_song_for_station(db, st), priority=3)
                LOG.info("screens: %s %s on %s (it has %d, wants %d); asked for one", name, "is making songs by the clock" if more else "is short", sid, stt["ready"], stt["want"])
            except Exception:
                LOG.warning("screens: could not ask for a song on %s", sid, exc_info=True)
            finally:
                _asking.discard(sid)

        threading.Thread(target=ask, name=f"screen-ask-{sid}", daemon=True).start()
        stt["queued"] += 1
    return stt


# --------------------------------------------------------------------------- what the page gets
def _url(prefix: str, rel: str) -> str:
    return prefix + "/".join(quote(p) for p in rel.split("/"))


def resolve(name: str, cfg: dict[str, Any] | None = None, *, live: bool = True, songs: int = LIVE_PLAYLIST) -> dict[str, Any]:
    """The settings as the page wants them: files that exist, folders opened up into one slide a picture, links
    drawn as QR codes, and the songs to play. `used` lists every file the page will ask for (for an export)."""
    cfg = cfg or load(name)
    base = media_dir(name)
    used: dict[str, Path] = {}
    missing: list[str] = []

    def video(v: str) -> str | None:
        if v.startswith("pack:"):
            p = pack_file(v[5:])
            if p:
                used["app/pack/" + v[5:]] = p
                return _url("app/pack/", v[5:])
        else:
            p = _inside(base, v)
            if p and p.is_file():
                used["media/" + v] = p
                return _url("media/", v)
        missing.append(v)
        return None

    def picture(rel: str) -> str | None:
        p = _inside(base, rel)
        if p and p.is_file() and p.suffix.lower() in IMAGE_EXT:
            used["media/" + rel] = p
            return _url("media/", rel)
        missing.append(rel)
        return None

    scenes = []
    for sc in cfg["scenes"]:
        slides: list[dict[str, Any]] = []
        for s in sc["slides"]:
            if s["type"] == "image":
                src = picture(s["file"])
                if src:
                    slides.append({"type": "image", "seconds": s["seconds"], "src": src, "fit": s["fit"], "caption": s.get("caption") or ""})
            elif s["type"] == "folder":
                d = _inside(base, s["folder"])
                pics = sorted((p for p in d.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT), key=lambda p: _natural(p.name)) if d and d.is_dir() else []
                if not pics:
                    missing.append(s["folder"] + "/")
                for p in pics:
                    src = picture(s["folder"] + "/" + p.name)
                    if src:
                        slides.append({"type": "image", "seconds": s["seconds"], "src": src, "fit": s["fit"], "caption": ""})
            elif s["type"] == "qr":
                slides.append({**s, "qr": qrgen.matrix(s["url"])})
            else:
                slides.append(dict(s))
        scenes.append({**sc, "videos": [u for u in (video(v) for v in sc["videos"]) if u], "slides": slides})

    pl, files = playlist(cfg, songs)
    for item, p in zip(pl, files):
        used[item["url"]] = p
    out = {k: cfg[k] for k in ("title", "theme", "volume", "show_song", "slide_order", "gap_seconds")}
    out["in_step"] = cfg.get("in_step") is not False
    out.update(name=name, live=live, scenes=scenes, playlist=pl, missing=sorted(set(missing)))
    # a video or picture swapped for another of the same name, or a changed page file, must change the version too: the
    # page puts it in their addresses
    stamps = sorted((k, p.stat().st_size, int(p.stat().st_mtime)) for k, p in used.items() if not k.startswith("tracks/"))
    stamps += sorted((p.relative_to(PAGE).as_posix(), p.stat().st_size, int(p.stat().st_mtime)) for p in PAGE.rglob("*") if p.is_file() and p.relative_to(PAGE).parts[0] != "pack")
    out["rev"] = hashlib.sha1(json.dumps([{k: v for k, v in out.items() if k != "playlist"}, _ctx.get("version"), stamps], sort_keys=True).encode()).hexdigest()[:12]
    out["keep_generating"] = keeping(cfg)        # after the version: a clock ticking over must not restart the page
    out["_used"] = used
    return out


def page_config(name: str, *, beat: bool) -> dict[str, Any]:
    cfg = load(name)
    out = resolve(name, cfg)
    out.pop("_used")
    out["status"] = heartbeat(name, cfg) if beat else status(cfg)
    return out


# --------------------------------------------------------------------------- the open pages
NO_CACHE = {"Cache-Control": "no-cache"}


@public.get("")
def index_redirect():
    return RedirectResponse("screen/", status_code=301)


@public.get("/")
def index():
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    rows = []
    for n in list_screens():
        try:
            title = load(n)["title"] or n
        except HTTPException:
            title = n
        rows.append(f'<li><a href="{quote(n)}/">{esc(title)}</a></li>')
    body = "".join(rows) or "<li>No screens yet. Make one in the Screens tab.</li>"
    return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Screens</title>'
                        "<style>body{background:#05070c;color:#f4f6fa;font:600 20px system-ui,sans-serif;padding:8vh 8vw}a{color:#7fd6ff}li{margin:.6em 0}</style>"
                        f"<h1>Screens</h1><ul>{body}</ul>", headers=NO_CACHE)


@public.get("/{name}")
def page_redirect(name: str):
    check_name(name)
    return RedirectResponse(f"{name}/", status_code=301)


@public.get("/{name}/")
def page(name: str):
    load(name)
    return FileResponse(str(PAGE / "index.html"), media_type="text/html", headers=NO_CACHE)


@public.get("/{name}/config.js")
def config_js(name: str):
    body = "window.SCREEN = " + json.dumps(page_config(name, beat=True), ensure_ascii=False).replace("</", "<\\/") + ";\n"
    return Response(body, media_type="application/javascript", headers=NO_CACHE)


@public.get("/{name}/api/config")
def config_json(name: str):
    return JSONResponse(page_config(name, beat=True), headers=NO_CACHE)


@public.post("/{name}/api/played")
def played(name: str, body: dict[str, Any]):
    """Only a screen that keeps its channel cooking counts a play (which is what makes the radio restock it)."""
    cfg = load(name)
    if not keeping(cfg):
        return {"ok": True, "counted": False}
    sid = str((body or {}).get("id") or "")
    if not _in_screen(cfg, sid):
        raise HTTPException(404, "no such song")
    _db().mark_played(sid)
    return {"ok": True, "counted": True}


@public.api_route("/{name}/app/{path:path}", methods=["GET", "HEAD"])
def app_file(name: str, path: str):
    check_name(name)
    p = _inside(PAGE, path)
    if (not p or not p.is_file()) and path.startswith("pack/"):
        p = pack_file(path[5:])                              # this install's own shared videos
    if not p or not p.is_file() or p.suffix.lower() not in APP_TYPES:
        raise HTTPException(404)
    big = p.suffix.lower() in VIDEO_EXT
    return FileResponse(str(p), media_type=APP_TYPES[p.suffix.lower()], headers={"Cache-Control": "private, max-age=3600"} if big else NO_CACHE)


@public.api_route("/{name}/media/{path:path}", methods=["GET", "HEAD"])
def media_file(name: str, path: str):
    p = _inside(media_dir(name), path)
    if not p or not p.is_file() or p.suffix.lower() not in MEDIA_TYPES:
        raise HTTPException(404)
    return FileResponse(str(p), media_type=MEDIA_TYPES[p.suffix.lower()], headers={"Cache-Control": "private, max-age=3600"})


@public.api_route("/{name}/tracks/{fname}", methods=["GET", "HEAD"])
def track(name: str, fname: str):
    cfg = load(name)
    sid = Path(fname).stem
    if not re.fullmatch(r"[A-Za-z0-9_]+", sid):
        raise HTTPException(404)
    s = _db().get("songs", sid)
    if not s or s.get("status") != "ready" or s.get("banned") or not _in_screen(cfg, sid):
        raise HTTPException(404, "no such song")
    p = best_file(s)
    if not p:
        raise HTTPException(404, "file missing")
    return FileResponse(str(p), media_type=AUDIO_TYPES.get(p.suffix.lower(), "application/octet-stream"), headers={"Cache-Control": "private, max-age=3600"})


# --------------------------------------------------------------------------- the settings (admin)
def _summary(name: str) -> dict[str, Any]:
    try:
        cfg = load(name)
    except HTTPException as e:
        return {"name": name, "title": name, "error": str(e.detail)}
    size = sum(m["size"] for m in media_list(name))
    return {"name": name, "title": cfg["title"] or name, "theme": cfg["theme"], "station": cfg["station"], "scenes": len(cfg["scenes"]),
            "slides": sum(len(s["slides"]) for s in cfg["scenes"]), "media_bytes": size, "status": status(cfg), "url": f"/screen/{name}/"}


# --------------------------------------------------------------------------- the radio address
# /screen/<name>/radio.mp3 is one steady MP3 stream for radio apps. It follows the same clock as the page (see
# `in step` in static/screen/screen.js): the song, and the place in it, come from the time alone, so the stream, every
# TV and every web visitor are on the same song. It is made once per screen while anyone listens, whatever the
# number of listeners (ffmpeg encodes each song in a few seconds, shortly before it is due), and stops ten seconds
# after the last one leaves.
RADIO_EPOCH = 1767225600.0          # 2026-01-01 00:00 UTC, the same day the page counts from
RADIO_MAX = {"live": 40, "web": 20}       # listeners on one stream; each web one also holds a place on the web server
RADIO_KBPS = {"live": 192, "web": 128}      # the web one leaves this building, so it is lighter


def _imul(a: int, b: int) -> int:
    return ((a & 0xFFFFFFFF) * (b & 0xFFFFFFFF)) & 0xFFFFFFFF


def _step_raw(songs: list[dict[str, Any]], rnd: int) -> list[dict[str, Any]]:
    """One round's shuffle. This must give what `inStep` in the page gives, bit for bit: the same hash, the same
    number generator, the same shuffle."""
    h = 2166136261
    for ch in ",".join(s["id"] for s in songs):
        h = _imul(h ^ ord(ch), 16777619)
    state = (h + rnd) & 0xFFFFFFFF

    def r() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = _imul(state ^ (state >> 15), 1 | state)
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


def step_now(songs: list[dict[str, Any]], now: float | None = None) -> dict[str, Any] | None:
    """The song the clock says is on, how far into it, and how long it still runs."""
    songs = sorted((s for s in songs if float(s.get("duration_s") or 0) > 5), key=lambda s: s["id"])
    if not songs:
        return None
    total = 0.0
    for s in songs:
        total += s["duration_s"]
    t = (time.time() if now is None else now) - RADIO_EPOCH
    rnd = int(t // total)
    at = t - rnd * total
    order = step_order(songs, rnd)
    for s in order:
        if at < s["duration_s"]:
            return {"song": s, "at": at, "left": s["duration_s"] - at}
        at -= s["duration_s"]
    return {"song": order[0], "at": 0.0, "left": order[0]["duration_s"]}


def _radio_songs(name: str, which: str) -> tuple[list[dict[str, Any]], dict[str, Path]]:
    if which == "web":
        # what the website copy holds, so a visitor's page and the stream agree
        try:
            listed = json.loads((screen_dir(name) / "published.json").read_text(encoding="utf-8"))["playlist"]
        except Exception:
            listed = []
        db, paths = _db(), {}
        for s in listed:
            row = db.get("songs", s["id"])
            p = best_file(row) if row and row.get("status") == "ready" and not row.get("banned") else None
            if p:
                paths[s["id"]] = p
        if listed:
            return listed, paths              # a song that has gone since is a stretch of silence, to keep the clock
    pl, files = playlist(load(name))
    return pl, {s["id"]: p for s, p in zip(pl, files)}


def _radio_due(name: str, which: str):
    def due(t0: float):
        """The sound that is due from the moment t0 to the end of the song the clock has on then."""
        songs, paths = _radio_songs(name, which)
        now = step_now(songs, t0 + 0.05)
        if not now:
            return None                       # nothing to play: a little quiet, then the sender looks again
        return paths.get(now["song"]["id"]), now["at"], t0 + 0.05 + now["left"]
    return due


def _radio(name: str, which: str):
    """The sender itself (one unbroken, clock-paced run of MP3 frames, one encode whatever the number of
    listeners) is airwave.py, shared with live channels."""
    cfg = load(name)
    if not playlist(cfg)[0]:
        raise HTTPException(404, "This screen has no songs yet, so there is nothing to play.")
    air = airwave.station(("screen", name, which), label=f"screen-{name}-{which}", kbps=RADIO_KBPS[which], due=_radio_due(name, which))
    return airwave.respond(air, title=cfg["title"] or name, limit=RADIO_MAX[which])


@public.get("/{name}/radio.mp3")
async def radio_live(name: str):
    """The screen as a radio station, for radio apps on the network."""
    return _radio(name, "live")


@public.get("/{name}/web-radio.mp3")
async def radio_web(name: str):
    """The same for the website copy: it plays what was last published, so the page there and the stream agree. A web
    server forwards one address of the site to this one."""
    return _radio(name, "web")



@admin.get("")
def api_list():
    db = _db()
    stations = []
    for st in db.query("stations", "enabled=1", order="sort ASC, created ASC"):
        where, params = radio.station_songs_where(db, st["id"])
        stations.append({"id": st["id"], "name": st.get("name"), "real_name": st.get("real_name"), "explicit": bool(st.get("explicit")), "instrumental": bool(st.get("instrumental")),
                         "ready": db.count("songs", (f"({where}) AND " if where else "") + "status='ready' AND COALESCE(banned,0)=0", params)})
    return {"screens": [_summary(n) for n in list_screens()], "themes": themes(), "effects": list(EFFECTS), "pack": pack_videos(),
            "stations": stations, "min_songs_default": MIN_SONGS_DEFAULT}


@admin.get("/{name}")
def api_get(name: str):
    cfg = load(name)
    res = resolve(name, cfg)
    return {"name": name, "config": cfg, "media": media_list(name), "missing": res["missing"], "status": status(cfg), "url": f"/screen/{name}/"}


@admin.post("/{name}")
def api_save(name: str, body: dict[str, Any]):
    if not NAME_RE.fullmatch(name or ""):
        raise HTTPException(400, "a screen's name is lower-case letters, numbers and dashes, 40 at most")
    cfg = save(name, (body or {}).get("config") if isinstance((body or {}).get("config"), dict) else body)
    return {"name": name, "config": cfg, "status": heartbeat(name, cfg), "missing": resolve(name, cfg)["missing"], "url": f"/screen/{name}/"}


@admin.delete("/{name}")
def api_delete(name: str):
    d = screen_dir(name)
    if not d.exists():
        raise HTTPException(404, "no such screen")
    trash = ROOT / "_trash"
    trash.mkdir(exist_ok=True)
    dest = trash / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    d.rename(dest)                      # moved aside, not destroyed: empty screens/_trash by hand when sure
    return {"ok": True, "kept_in": f"screens/_trash/{dest.name}"}


@admin.post("/{name}/media")
async def api_upload(name: str, files: list[UploadFile] = File(...), folder: str = Form("")):
    load(name)
    base = media_dir(name)
    sub = safe_rel(folder) if folder.strip() else ""
    if folder.strip() and not sub:
        raise HTTPException(400, "that folder name has characters a file name cannot hold")
    dest = base / sub if sub else base
    dest.mkdir(parents=True, exist_ok=True)
    added, skipped = [], []
    for f in files:
        fname = re.sub(r"[^A-Za-z0-9 ._()'&,+\-\[\]]+", "_", Path(f.filename or "").name).strip(" .")
        ext = Path(fname).suffix.lower()
        if not fname or (ext not in VIDEO_EXT and ext not in IMAGE_EXT):
            skipped.append(f.filename or "?")
            continue
        tmp = dest / (fname + ".part")
        size = 0
        with tmp.open("wb") as out:
            while chunk := await f.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    break
                out.write(chunk)
        if size > MAX_UPLOAD:
            tmp.unlink(missing_ok=True)
            skipped.append(f"{fname} (over 4 GB)")
            continue
        tmp.replace(dest / fname)
        added.append(f"{sub}/{fname}" if sub else fname)
    return {"added": added, "skipped": skipped, "media": media_list(name)}


@admin.delete("/{name}/media/{path:path}")
def api_media_delete(name: str, path: str):
    p = _inside(media_dir(name), path)
    if not p or not p.is_file():
        raise HTTPException(404, "no such file")
    p.unlink()
    if p.parent != media_dir(name).resolve() and not any(p.parent.iterdir()):
        p.parent.rmdir()
    return {"ok": True, "media": media_list(name)}


@admin.get("/{name}/bundle.zip")
def api_bundle(name: str, songs: int = 30):
    load(name)
    out = ROOT / "_bundles"
    folder = out / name
    info = export_bundle(name, folder, songs=max(0, min(int(songs), 500)))
    z = out / f"{name}.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED) as zf:       # videos and mp3s do not squeeze: store, do not compress
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                zf.write(p, f"{name}-screen/{p.relative_to(folder).as_posix()}")
    shutil.rmtree(folder, ignore_errors=True)
    LOG.info("screens: bundle of %s: %d songs, %d files", name, info["songs"], info["files"])
    return FileResponse(str(z), media_type="application/zip", filename=f"{name}-screen.zip")


# --------------------------------------------------------------------------- a folder that runs by itself
START_BAT = """@echo off
rem Full-screen with sound, no internet needed. Alt+F4 to quit. Keys: 1-9 slide, 0 hide, F video, N song, M mute.
set "browser=%ProgramFiles%\\Google\\Chrome\\Application\\chrome.exe"
if not exist "%browser%" set "browser=%ProgramFiles(x86)%\\Google\\Chrome\\Application\\chrome.exe"
if not exist "%browser%" set "browser=%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe"
if not exist "%browser%" set "browser=%ProgramFiles(x86)%\\Microsoft\\Edge\\Application\\msedge.exe"
start "" "%browser%" --user-data-dir="%LOCALAPPDATA%\\ScreenTV-{name}" --kiosk --autoplay-policy=no-user-gesture-required --no-first-run --no-default-browser-check --disable-session-crashed-bubble --disable-features=Translate --noerrdialogs "file:///%~dp0index.html"
"""
START_SH = """#!/bin/sh
# Full-screen with sound, no internet needed. Keys: 1-9 slide, 0 hide, F video, N song, M mute.
here="$(cd "$(dirname "$0")" && pwd)"
for b in chromium chromium-browser google-chrome; do command -v "$b" >/dev/null 2>&1 && browser="$b" && break; done
exec "${browser:-chromium}" --user-data-dir="$HOME/.screen-tv-{name}" --kiosk --autoplay-policy=no-user-gesture-required --no-first-run --noerrdialogs "file://$here/index.html"
"""
README_TXT = """{title}

This folder is a whole screen: the page, its videos and pictures, and {songs} songs. It needs no internet.

On a TV computer:   double-click "Start screen.bat" (Windows) or run start-screen.sh (Linux).
On a web host:      copy the folder as it is. Visitors tap once for sound.

Keys: 1-9 show a slide, 0 hide it, F next video, N next song, M sound off / on, Alt+F4 quit.
Scenes change by date on their own. To change the words, pictures or songs, export the screen again.
"""


def export_bundle(name: str, dest: Path, songs: int = 30) -> dict[str, Any]:
    """Writes the screen as a folder that runs with no server: page, config baked in, media, and `songs` finished
    songs from its channel (hearted first, then newest). Whatever was in `dest` is replaced."""
    cfg = load(name)
    res = resolve(name, cfg, live=False, songs=songs)
    used: dict[str, Path] = res.pop("_used")
    res["keep_generating"] = False
    dest = Path(dest)
    if dest.exists():
        if not (dest / "config.js").exists() and any(dest.iterdir()):
            raise ValueError(f"{dest} holds something that is not an exported screen; pick an empty folder")
        shutil.rmtree(dest)
    (dest / "app").mkdir(parents=True)
    shutil.copy2(PAGE / "index.html", dest / "index.html")
    for p in PAGE.iterdir():                                # the page's own files; pack videos only when a scene uses them
        if p.is_file() and p.name != "index.html":
            shutil.copy2(p, dest / "app" / p.name)
    shutil.copytree(PAGE / "themes", dest / "app" / "themes")
    nbytes = 0
    for rel, src in used.items():
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
        nbytes += src.stat().st_size
    (dest / "config.js").write_text("window.SCREEN = " + json.dumps(res, ensure_ascii=False).replace("</", "<\\/") + ";\n", encoding="utf-8")
    (dest / "Start screen.bat").write_text(START_BAT.replace("{name}", name), encoding="utf-8", newline="\r\n")
    sh = dest / "start-screen.sh"
    sh.write_text(START_SH.replace("{name}", name), encoding="utf-8", newline="\n")
    sh.chmod(0o755)
    (dest / "README.txt").write_text(README_TXT.format(title=cfg["title"] or name, songs=len(res["playlist"])), encoding="utf-8")
    return {"name": name, "folder": str(dest), "songs": len(res["playlist"]), "files": sum(1 for p in dest.rglob("*") if p.is_file()), "bytes": nbytes, "missing": res["missing"]}


# --------------------------------------------------------------------------- put a screen on a website
# The copy that goes up is the same plain folder as the download (page, videos, pictures, songs): visitors never
# reach this computer. Two ways in: SSH with a key this computer makes for itself (no password is kept), or FTP
# with a password for hosts that offer nothing else. The folder on the server must be new, empty, or an earlier
# copy of a screen (it carries a marker file); anything else is refused, so a site's own files are never touched.
PUB_DIR = TF_ROOT / "data" / "screens_publish"
PUB_MARK = ".10fwd-screen"
PUB_EVERY = {"off": 0, "hour": 3600, "day": 86400, "week": 7 * 86400}
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
USER_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
RPATH_RE = re.compile(r"^/?[A-Za-z0-9._~+-]+(/[A-Za-z0-9._~+-]+)*$")
_pub_lock = threading.Lock()
_pub_now: dict[str, dict[str, Any]] = {}
_NO_WINDOW = {"creationflags": 0x08000000} if hasattr(subprocess, "STARTUPINFO") else {}   # no console flash on Windows


class PublishError(Exception):
    pass


def pub_clean(raw: Any, old: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    old = old or {}
    method = "ftp" if raw.get("method") == "ftp" else "ssh"
    pw = str(raw.get("password") or "")
    return {
        "method": method,
        "host": _txt(raw.get("host"), 253).lower(),
        "port": int(_num(raw.get("port"), 1, 65535, 21 if method == "ftp" else 22)),
        "user": _txt(raw.get("user"), 64),
        "path": _txt(raw.get("path"), 300).rstrip("/"),
        "password": (pw or old.get("password") or "") if method == "ftp" else "",   # an empty box keeps the saved one
        "tls": raw.get("tls") is not False,
        "songs": int(_num(raw.get("songs"), 0, 500, 30)),
        "every": raw.get("every") if raw.get("every") in PUB_EVERY else "off",
        "url": _txt(raw.get("url"), 300),
        # the link preview: what Facebook, a text message and the like show when the screen's address is shared
        "share_title": _txt(raw.get("share_title"), 120),
        "share_text": _txt(raw.get("share_text"), 300),
        "share_image": safe_rel(str(raw.get("share_image") or "")) or "",
    }


def pub_check(s: dict[str, Any]) -> None:
    if not HOST_RE.fullmatch(s["host"]):
        raise PublishError("Give the server's name or address, like example.org or 192.168.1.20.")
    if not USER_RE.fullmatch(s["user"]):
        raise PublishError("Give the account name you log in to the server with.")
    p = s["path"]
    if not RPATH_RE.fullmatch(p) or ".." in p.split("/") or len(p.strip("/")) < 2:
        raise PublishError("Give the folder on the server, like /var/www/html/screen. Letters, numbers, dots and dashes only.")
    if s["method"] == "ssh" and not p.startswith("/"):
        raise PublishError("Over SSH the folder must be a full path that starts with /, like /var/www/html/screen.")
    if s["method"] == "ssh" and len(p) < 6:
        raise PublishError("That folder is too close to the top of the server. Use a folder made for this screen.")
    if s["url"] and not re.match(r"^https?://[^\s\"'<>]+$", s["url"]):
        raise PublishError("The public address must start with http:// or https://")
    if s["method"] == "ftp" and not s["password"]:
        raise PublishError("FTP needs the account's password.")


def pub_load(name: str) -> dict[str, Any]:
    p = screen_dir(name) / "publish.json"
    try:
        return pub_clean(json.loads(p.read_text(encoding="utf-8")), None) if p.exists() else pub_clean({})
    except Exception:
        return pub_clean({})


def pub_state(name: str) -> dict[str, Any]:
    p = screen_dir(name) / "publish_state.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        return {}


def _pub_write(name: str, fname: str, data: dict[str, Any]) -> None:
    p = screen_dir(name) / fname
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)                                    # it may hold an FTP password
    except OSError:
        pass
    tmp.replace(p)


def pub_key(make: bool = True) -> dict[str, Any]:
    """This computer's own key for publishing. The public half is what the owner puts on the web server."""
    key = PUB_DIR / "id_ed25519"
    have = bool(shutil.which("ssh") and shutil.which("ssh-keygen"))
    if have and make and not key.exists():
        PUB_DIR.mkdir(parents=True, exist_ok=True)
        try:
            PUB_DIR.chmod(0o700)
        except OSError:
            pass
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "10fwd-screens", "-f", str(key)], capture_output=True, text=True, **_NO_WINDOW)
        if r.returncode:
            LOG.warning("screens: could not make a publish key: %s", r.stderr.strip())
    pub = key.with_suffix(".pub")
    return {"ssh": have, "rsync": bool(shutil.which("rsync")), "public": pub.read_text(encoding="utf-8").strip() if pub.exists() else ""}


def _ssh_cmd(s: dict[str, Any]) -> list[str]:
    return ["ssh", "-i", str(PUB_DIR / "id_ed25519"), "-p", str(s["port"]), "-l", s["user"], "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={PUB_DIR / 'known_hosts'}", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=20", "-o", "LogLevel=ERROR"]


def _ssh_why(err: str) -> str:
    e = err.strip().splitlines()[-1] if err.strip() else "no answer"
    if "Permission denied" in err:
        return "The server refused this computer's key. Add the key shown here to that account's authorized_keys file on the server, then try again."
    if "REMOTE HOST IDENTIFICATION HAS CHANGED" in err or "Host key verification failed" in err:
        return f"The server's identity is not the one seen before. If the server was rebuilt, delete {PUB_DIR / 'known_hosts'} and try again."
    if "Could not resolve" in err or "Name or service not known" in err:
        return "That server name was not found."
    if "timed out" in err or "Connection refused" in err or "No route" in err:
        return f"Could not reach the server on that port ({e})."
    return e[:300]


def _ssh_look(s: dict[str, Any]) -> dict[str, Any]:
    """What is in the folder now: new, empty, ours (an earlier copy), or foreign (somebody's files)."""
    if not pub_key()["public"]:
        raise PublishError("This computer has no ssh program, so it cannot publish over SSH. Use FTP, or install OpenSSH.")
    q = shlex.quote(s["path"])
    script = (f"d={q}; if [ ! -e \"$d\" ]; then echo state=new; elif [ ! -d \"$d\" ]; then echo state=notdir; elif [ -e \"$d/{PUB_MARK}\" ]; then echo state=ours; "
              f"elif [ -z \"$(ls -A \"$d\" 2>/dev/null)\" ]; then echo state=empty; else echo state=foreign; fi; "
              "command -v rsync >/dev/null 2>&1 && echo has=rsync; command -v tar >/dev/null 2>&1 && echo has=tar; true")
    try:
        r = subprocess.run(_ssh_cmd(s) + [s["host"], "sh -c " + shlex.quote(script)], capture_output=True, text=True, timeout=45, **_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise PublishError("The server did not answer in time.") from None
    if r.returncode:
        raise PublishError(_ssh_why(r.stderr))
    out = r.stdout.split()
    state = next((x[6:] for x in out if x.startswith("state=")), "")
    if not state:
        raise PublishError("The server answered, but not in a way this understands (it needs an ordinary Linux shell).")
    return {"state": state, "rsync": "has=rsync" in out, "tar": "has=tar" in out}


def _pub_refuse(state: str, path: str) -> None:
    if state == "foreign":
        raise PublishError(f"{path} already holds files that are not a screen. Pick a new or empty folder; nothing was changed.")
    if state == "notdir":
        raise PublishError(f"{path} is a file, not a folder.")


def _ssh_send(s: dict[str, Any], src: Path, look: dict[str, Any], step: Callable[[str], None]) -> str:
    q = shlex.quote(s["path"])
    if look["rsync"] and shutil.which("rsync"):
        step("sending what changed")
        subprocess.run(_ssh_cmd(s) + [s["host"], "mkdir -p " + q], capture_output=True, text=True, timeout=45, **_NO_WINDOW)
        r = subprocess.run(["rsync", "-a", "--delete", "--chmod=D755,F644", "-e", shlex.join(_ssh_cmd(s)), f"{src}/", f"{s['host']}:{s['path']}/"],
                           capture_output=True, text=True, timeout=3 * 3600)
        if r.returncode:
            raise PublishError("Sending failed: " + _ssh_why(r.stderr))
        return "rsync"
    if not look["tar"]:
        raise PublishError("The server has neither rsync nor tar, so files cannot be sent over SSH. Use FTP for this server.")
    step("sending everything")
    # no rsync on one side: send the whole folder as one stream into a new folder, then swap it in
    script = (f"set -e; d={q}; t=\"$d.new.$$\"; o=\"$d.old.$$\"; rm -rf \"$t\"; mkdir -p \"$t\"; tar xf - -C \"$t\"; chmod -R a+rX \"$t\"; "
              "if [ -e \"$d\" ]; then mv \"$d\" \"$o\"; fi; mv \"$t\" \"$d\"; rm -rf \"$o\"")
    proc = subprocess.Popen(_ssh_cmd(s) + [s["host"], "sh -c " + shlex.quote(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_NO_WINDOW)
    try:
        with tarfile.open(fileobj=proc.stdin, mode="w|") as tf:
            for p in sorted(src.rglob("*")):
                ti = tf.gettarinfo(str(p), arcname=p.relative_to(src).as_posix())
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = ""
                ti.mode = 0o755 if p.is_dir() else 0o644
                if p.is_file():
                    with open(p, "rb") as fh:
                        tf.addfile(ti, fh)
                else:
                    tf.addfile(ti)
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    err = proc.stderr.read().decode("utf-8", "replace")
    if proc.wait(timeout=600):
        raise PublishError("Sending failed: " + _ssh_why(err))
    return "tar"


def _ftp_open(s: dict[str, Any]):
    try:
        ftp = ftplib.FTP_TLS(timeout=40) if s["tls"] else ftplib.FTP(timeout=40)
        ftp.connect(s["host"], s["port"])
        if s["tls"]:
            try:
                ftp.auth()
            except ftplib.error_perm:
                raise PublishError("That server does not offer an encrypted connection. If plain FTP is all it has, untick the encrypted box.") from None
        ftp.login(s["user"], s["password"])
        if s["tls"]:
            ftp.prot_p()
        return ftp
    except ftplib.error_perm as e:
        raise PublishError(f"The server refused the login ({str(e)[:120]}).") from None
    except ssl.SSLError as e:
        raise PublishError(f"The server would not make an encrypted connection ({str(e)[:120]}). If it only offers plain FTP, untick the encrypted box.") from None
    except (OSError, EOFError, ftplib.Error) as e:
        raise PublishError(f"Could not reach the FTP server ({str(e)[:160]}). If it only offers plain FTP, untick the encrypted box.") from None


def _ftp_cd(ftp, path: str, make: bool) -> bool:
    if path.startswith("/"):
        ftp.cwd("/")
    for seg in [x for x in path.split("/") if x]:
        try:
            ftp.cwd(seg)
        except ftplib.error_perm:
            if not make:
                return False
            ftp.mkd(seg)
            ftp.cwd(seg)
    return True


def _ftp_names(ftp) -> list[str]:
    try:
        return [n.rsplit("/", 1)[-1] for n in ftp.nlst() if n.rsplit("/", 1)[-1] not in (".", "..")]
    except ftplib.error_perm:                               # some servers answer "no files" as an error
        return []


def _ftp_look(s: dict[str, Any]) -> dict[str, Any]:
    ftp = _ftp_open(s)
    try:
        if not _ftp_cd(ftp, s["path"], make=False):
            return {"state": "new"}
        names = _ftp_names(ftp)
        return {"state": "ours" if PUB_MARK in names else ("empty" if not names else "foreign")}
    finally:
        try:
            ftp.quit()
        except Exception:
            pass


def _ftp_send(s: dict[str, Any], src: Path, step: Callable[[str], None]) -> str:
    ftp = _ftp_open(s)
    try:
        _ftp_cd(ftp, s["path"], make=True)
        top = ftp.pwd()
        with open(src / PUB_MARK, "rb") as fh:              # first, so a copy cut short still counts as ours next time
            ftp.storbinary(f"STOR {PUB_MARK}", fh)
        ftp.voidcmd("TYPE I")
        dirs = [src] + sorted(p for p in src.rglob("*") if p.is_dir())
        files = [p for p in src.rglob("*") if p.is_file()]
        done = 0
        for d in dirs:
            ftp.cwd(top)
            rel = d.relative_to(src).as_posix()
            if rel != ".":
                _ftp_cd(ftp, rel, make=True)
            local = {p.name: p for p in d.iterdir()}
            there = _ftp_names(ftp)
            for nm, p in sorted(local.items()):
                if not p.is_file():
                    continue
                done += 1
                size = p.stat().st_size
                if size > 1_000_000 and nm in there:        # songs and videos keep their names: skip the ones already up
                    try:
                        if ftp.size(nm) == size:
                            continue
                    except ftplib.Error:
                        pass
                step(f"sending {done} of {len(files)}")
                with open(p, "rb") as fh:
                    ftp.storbinary(f"STOR {nm}", fh)
            for nm in there:                                # old songs and pictures that are no longer part of the screen
                if nm not in local:
                    try:
                        ftp.delete(nm)
                    except ftplib.Error:
                        pass                                # a folder, or not ours to remove
        return "ftp"
    except PublishError:
        raise
    except (OSError, EOFError, ftplib.Error) as e:
        raise PublishError(f"Sending failed ({str(e)[:200]}).") from None
    finally:
        try:
            ftp.quit()
        except Exception:
            pass


def pub_test(name: str, s: dict[str, Any] | None = None) -> dict[str, Any]:
    s = s or pub_load(name)
    pub_check(s)
    look = _ssh_look(s) if s["method"] == "ssh" else _ftp_look(s)
    _pub_refuse(look["state"], s["path"])
    words = {"new": "the folder does not exist yet and will be made", "empty": "the folder is empty", "ours": "the folder holds an earlier copy of a screen, which will be replaced"}
    return {"ok": True, "message": "Connected: " + words.get(look["state"], look["state"]) + "."}


def _share_tags(name: str, s: dict[str, Any], folder: Path) -> None:
    """Writes the link preview into the copy's page: a title, a line of words and a picture. The picture needs the
    screen's address on the site, because a preview picture must be given as a full address."""
    cfg = load(name)
    esc = lambda v: html.escape(str(v), quote=True)
    title = s.get("share_title") or cfg["title"] or name
    url = s["url"].rstrip("/") + "/" if re.match(r"https?://", s.get("url") or "") else ""
    tags = [f"<title>{esc(title)}</title>", '<meta property="og:type" content="website">', f'<meta property="og:title" content="{esc(title)}">']
    if s.get("share_text"):
        tags += [f'<meta name="description" content="{esc(s["share_text"])}">', f'<meta property="og:description" content="{esc(s["share_text"])}">']
    if url:
        tags.append(f'<meta property="og:url" content="{esc(url)}">')
    pic = _inside(media_dir(name), s.get("share_image") or "")
    if url and pic and pic.is_file() and pic.suffix.lower() in IMAGE_EXT:
        dest = folder / "media" / s["share_image"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pic, dest)
        src = url + _url("media/", s["share_image"]) + f"?v={int(pic.stat().st_mtime)}"
        tags += [f'<meta property="og:image" content="{esc(src)}">', '<meta name="twitter:card" content="summary_large_image">']
    page = folder / "index.html"
    page.write_text(page.read_text(encoding="utf-8").replace("<title>Screen</title>", "\n".join(tags), 1), encoding="utf-8")


def publish(name: str) -> dict[str, Any]:
    """Export the screen and put it in its folder on the web server. One at a time."""
    s = pub_load(name)
    t0 = time.time()
    step = lambda msg: _pub_now.__setitem__(name, {"step": msg, "since": t0})
    out: dict[str, Any] = {"at": t0, "ok": False, "tried": t0}
    with _pub_lock:
        step("getting ready")
        try:
            pub_check(s)
            look = _ssh_look(s) if s["method"] == "ssh" else _ftp_look(s)
            _pub_refuse(look["state"], s["path"])
            step("packing the screen")
            folder = ROOT / "_bundles" / f"{name}.web"
            info = export_bundle(name, folder, songs=s["songs"])
            for extra in ("Start screen.bat", "start-screen.sh", "README.txt"):     # those are for a TV's computer, not a website
                (folder / extra).unlink(missing_ok=True)
            _share_tags(name, s, folder)
            baked = (folder / "config.js").read_text(encoding="utf-8")
            sent = [{k: x.get(k) for k in ("id", "duration_s", "ch")} for x in json.loads(baked[baked.index("{"):baked.rindex("}") + 1])["playlist"]]
            (folder / PUB_MARK).write_text(f"{name} {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n", encoding="utf-8")
            how = _ssh_send(s, folder, look, step) if s["method"] == "ssh" else _ftp_send(s, folder, step)
            shutil.rmtree(folder, ignore_errors=True)
            _pub_write(name, "published.json", {"at": t0, "playlist": sent})        # the web radio plays exactly this
            out.update(ok=True, how=how, songs=info["songs"], bytes=info["bytes"], seconds=round(time.time() - t0, 1),
                       message=f"Published {info['songs']} songs and {info['files'] - 3} files.", last_ok=t0)
            LOG.info("screens: published %s to %s:%s by %s in %.0f s", name, s["host"], s["path"], how, time.time() - t0)
        except PublishError as e:
            out["message"] = str(e)
        except HTTPException as e:
            out["message"] = str(e.detail)
        except Exception as e:
            LOG.exception("screens: publishing %s failed", name)
            out["message"] = f"Publishing failed: {e}"
        finally:
            _pub_now.pop(name, None)
    if not out["ok"]:
        out["last_ok"] = pub_state(name).get("last_ok")
        LOG.warning("screens: publishing %s did not work: %s", name, out.get("message"))
    _pub_write(name, "publish_state.json", out)
    return out


def _pub_view(name: str) -> dict[str, Any]:
    s = pub_load(name)
    shown = {k: v for k, v in s.items() if k != "password"}
    shown["has_password"] = bool(s["password"])
    return {"settings": shown, "state": pub_state(name), "running": _pub_now.get(name), "key": pub_key()}


def _keep_auto() -> None:
    """Screens set to make new songs by the clock do so whether or not a TV is showing them: once a minute, each of
    their channels with nothing in the queue is asked for one song. The power switch, Auto stock and the channel's
    own settings still decide whether anything is made."""
    while True:
        time.sleep(60)
        try:
            for name in list_screens():
                cfg = load(name)
                if keep_mode(cfg) in ("hours", "until") and keeping(cfg):
                    for sid in stations_of(cfg):
                        _beat_one(name, cfg, sid, more=True)
        except Exception:
            LOG.exception("screens: the song timer tripped")


def _pub_auto() -> None:
    """Screens set to refresh by themselves: publish again when their time is up. Checked every five minutes."""
    while True:
        time.sleep(300)
        try:
            for name in list_screens():
                s = pub_load(name)
                gap = PUB_EVERY.get(s["every"], 0)
                if not gap or not s["host"]:
                    continue
                st = pub_state(name)
                if time.time() - float(st.get("last_ok") or 0) >= gap and time.time() - float(st.get("tried") or 0) >= min(gap, 1800):
                    publish(name)
        except Exception:
            LOG.exception("screens: the publish timer tripped")


@admin.get("/{name}/publish")
def api_pub_get(name: str):
    load(name)
    return _pub_view(name)


@admin.post("/{name}/publish/settings")
def api_pub_save(name: str, body: dict[str, Any]):
    load(name)
    s = pub_clean(body.get("settings"), pub_load(name))
    if s["host"] or s["path"] or s["user"]:
        try:
            pub_check(s)
        except PublishError as e:
            raise HTTPException(400, str(e))
    _pub_write(name, "publish.json", s)
    return _pub_view(name)


@admin.post("/{name}/publish/test")
def api_pub_test(name: str):
    load(name)
    try:
        return pub_test(name)
    except PublishError as e:
        return {"ok": False, "message": str(e)}


@admin.post("/{name}/publish/go")
def api_pub_go(name: str):
    load(name)
    try:
        pub_check(pub_load(name))
    except PublishError as e:
        raise HTTPException(400, str(e))
    if name in _pub_now:
        return {"started": False, "message": "Already publishing."}
    _pub_now[name] = {"step": "waiting its turn", "since": time.time()}
    threading.Thread(target=publish, args=(name,), name=f"screen-publish-{name}", daemon=True).start()
    return {"started": True}


# --------------------------------------------------------------------------- the example a new install starts with
def seed_example() -> None:
    pack = pack_videos()
    if list_screens() or not pack:
        return
    pick = lambda word: [f"pack:{v}" for v in pack if word in v][:2]
    seasons = [("winter", "12-01", "02-29", ["snow"]), ("spring", "03-01", "05-31", []), ("summer", "06-01", "08-31", ["fireflies"]), ("autumn", "09-01", "11-30", ["leaves"])]
    slides = [{"type": "text", "seconds": 12, "title": "Welcome", "lines": ["This is a screen.", "*Change it in the Screens tab.*"]}]
    scenes = [{"name": n, "from": a, "to": b, "videos": pick(n), "effects": fx, "slides": slides} for n, a, b, fx in seasons if pick(n)]
    scenes.append({"name": "all year", "videos": pick("calm") or [f"pack:{pack[0]}"], "slides": slides})
    save("welcome", {"title": "Welcome", "theme": "clean", "station": "", "scenes": scenes})


if __name__ == "__main__":
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Screens: write a screen as a folder that runs by itself, or publish it.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="write <name> into <folder> (page, media, songs)")
    ex.add_argument("name")
    ex.add_argument("folder")
    ex.add_argument("--songs", type=int, default=30)
    sub.add_parser("list", help="the screens there are")
    sub.add_parser("publish", help="put <name> on its website, as Publish now in the Screens tab does").add_argument("name")
    a = ap.parse_args()
    from db import get_db
    _ctx.update(db=get_db(), library=TF_ROOT / "library", enqueue=lambda *x, **k: None, power_on=lambda: False, cfg=lambda k: None, version="cli")
    try:
        if a.cmd == "list":
            print("\n".join(list_screens()))
        elif a.cmd == "publish":
            res = publish(a.name)
            print(res.get("message"))
            sys.exit(0 if res["ok"] else 1)
        else:
            print(json.dumps(export_bundle(a.name, Path(a.folder), songs=a.songs), indent=2))
    except HTTPException as e:
        sys.exit(f"screens: {e.detail}")
