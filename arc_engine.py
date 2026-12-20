"""
arc_engine.py — the second music engine: songs made by a YuE2 music service on another computer.

Settings → Engine → "Music engine" picks where songs are made: "local" (this computer's graphics card, YuE2 in Wan2GP,
the default) or "remote" (a YuE2 service on another computer, reached at the "Remote music service" address with the
token in the TF_ARC_TOKEN environment variable). The service this was written for runs upstream YuE2 on an Intel Arc
card, which is where the names in this file come from. engine.generate_song sends a song there when the setting says
"remote" and the song is one the service can make:

    plain songs, covers (lyrics + new style), instrumentals (Wan2GP's mode 3: the instrumental planner LoRA at 1),
    melody-only / direct planning, a supplied ABC score, and LoRAs (uploaded once by sha256, merged per song).

Always made on this computer (Wan2GP), because only Wan2GP has them: Hum-to-Song, a cover made from a recording
(source_audio), extend-a-song, and a whole-model finetune picked in Settings → Music model. Re-voicing (Seed-VC), stem
splits, SheetSage2 scoring, Whisper and LoRA training also stay here: they are not song generation.

When the remote service cannot take a song (not answering, its card is full, a failed render) and "Fall back to this
computer" is on, the song is made here instead and the log says so. A cancelled song is never retried anywhere.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

LOG = logging.getLogger("tenforward.arc")
TF_ROOT = Path(__file__).resolve().parent
LORA_DIR = TF_ROOT / "loras"
INST_LORA = "ar_lora_inst_v3abc.bf16.safetensors"


class ArcUnavailable(Exception):
    """The remote engine could not make this song; the caller may make it on this computer instead."""


class ArcCancelled(Exception):
    pass


def _cfg(key: str, default: Any = None) -> Any:
    try:
        import config
        return config.cfg(key)
    except Exception:
        return default


def base_url() -> str:
    return str(_cfg("arc_url") or os.environ.get("TF_ARC_URL") or "").strip().rstrip("/")


def enabled() -> bool:
    # "arc" is the older word for "remote" (a saved setting or TF_MUSIC_ENGINE may still say it)
    return str(_cfg("music_engine") or os.environ.get("TF_MUSIC_ENGINE") or "local").strip().lower() in ("remote", "arc")


def fallback_ok() -> bool:
    v = _cfg("arc_fallback")
    return True if v is None else bool(v)


def _token() -> str:
    return os.environ.get("TF_ARC_TOKEN", "")


def _call(method: str, path: str, body: Any = None, data=None, headers: dict | None = None, timeout: float = 30) -> tuple[int, bytes]:
    h = {"X-Token": _token(), **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(base_url() + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read() or b""


_health_cache: dict[str, Any] = {"t": 0.0, "v": None}


def health(timeout: float = 3, max_age: float = 4.0) -> dict[str, Any] | None:
    """The remote service's /health (no token needed), cached a few seconds: the Systems tab polls it."""
    if time.time() - _health_cache["t"] < max_age:
        return _health_cache["v"]
    try:
        if not base_url():
            raise ValueError("no remote music service address is set")
        with urllib.request.urlopen(base_url() + "/health", timeout=timeout) as r:
            v = json.loads(r.read() or b"{}")
    except Exception:
        v = None
    _health_cache.update(t=time.time(), v=v)
    return v


def unload() -> bool:
    try:
        code, _ = _call("POST", "/unload", body={}, timeout=90)
        return code == 200
    except Exception:
        return False


# ------------------------------------------------------------------ LoRAs
_sha_cache: dict[str, tuple[int, float, str]] = {}
_upload_lock = threading.Lock()


def _sha256(path: Path) -> str:
    st = path.stat()
    hit = _sha_cache.get(str(path))
    if hit and hit[0] == st.st_size and hit[1] == st.st_mtime:
        return hit[2]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    _sha_cache[str(path)] = (st.st_size, st.st_mtime, h.hexdigest())
    return h.hexdigest()


def lora_plan(plan: dict[str, float]) -> list[dict[str, Any]]:
    """Ten Forward's {file: scale} -> the remote engine's [{file, ar, nar}]: which half of each file plays, how strongly.

    Same result as the local path on Wan2GP 18: a planner-and-sound ("both") LoRA plays its planner half at its scale and
    its sound half at its scale too, unless its .sound copy is named in the plan, which then sets the sound strength
    (0 = sound half off). The remote engine reads the two-half file directly, so the .sound copy itself is never sent for that case."""
    import loras as loras_mod
    kinds = {l["file"]: l["kind"] for l in loras_mod.scan()}
    out: dict[str, dict[str, Any]] = {}
    for fname, scale in plan.items():
        scale = float(scale)
        if fname.startswith("hum_adapter"):
            LOG.warning("skipping %s: Hum-to-Song is only made on this computer", fname)
            continue
        if not (LORA_DIR / fname).exists():
            LOG.warning("LoRA %s not found in %s", fname, LORA_DIR)
            continue
        kind = kinds.get(fname, "nar")
        if fname.endswith(".sound.safetensors"):
            parent = fname[: -len(".sound.safetensors")] + ".safetensors"
            if parent in plan and kinds.get(parent) == "both":
                continue                                   # handled with its parent below
            if scale:
                out[fname] = {"file": fname, "ar": 0.0, "nar": scale}
            continue
        if kind == "both":
            sound = fname[: -len(".safetensors")] + ".sound.safetensors"
            nar = float(plan[sound]) if sound in plan else scale
            if scale or nar:
                out[fname] = {"file": fname, "ar": scale, "nar": nar}
        elif kind == "ar":
            if scale:
                out[fname] = {"file": fname, "ar": scale, "nar": 0.0}
        else:
            if scale:
                out[fname] = {"file": fname, "ar": 0.0, "nar": scale}
    return list(out.values())


def ensure_loras(items: list[dict[str, Any]], on_progress: Callable[..., None] | None = None) -> None:
    """Upload any LoRA the remote engine does not have yet (or has an older copy of). Fills in each item's sha256."""
    if not items:
        return
    for it in items:
        it["sha256"] = _sha256(LORA_DIR / it["file"])
    with _upload_lock:
        code, raw = _call("GET", "/loras", timeout=15)
        if code != 200:
            raise ArcUnavailable(f"remote LoRA list: HTTP {code}")
        have = {x["file"]: x.get("sha256") for x in json.loads(raw or b"[]")}
        for it in items:
            if have.get(it["file"]) == it["sha256"]:
                continue
            path = LORA_DIR / it["file"]
            size = path.stat().st_size
            if on_progress:
                on_progress(frac=0.02, phase="load", status=f"Sending LoRA {it['file']} to the remote engine ({size / 2**20:.0f} MB)")
            t = time.time()
            with open(path, "rb") as f:
                code, raw = _call("PUT", f"/loras/{it['file']}", data=f,
                                  headers={"X-Sha256": it["sha256"], "Content-Length": str(size), "Content-Type": "application/octet-stream"},
                                  timeout=600)
            if code != 200:
                raise ArcUnavailable(f"LoRA upload {it['file']}: HTTP {code} {raw[:200]!r}")
            LOG.info("LoRA %s sent to the remote engine (%.0f MB in %.1fs)", it["file"], size / 2**20, time.time() - t)


# ------------------------------------------------------------------ instrumental plans (Wan2GP's mode 3 rules)
_SECTION_TAG = re.compile(r"\[(intro|verse|pre-chorus|chorus|bridge|outro)(?:[ \t]+[0-9]+)?"
                          r"(?:[ \t]+([0-9]+:[0-5][0-9]-[0-9]+:[0-5][0-9]))?[ \t]*\]", re.IGNORECASE)


def _norm_inst(prompt: str) -> str:
    prompt = re.sub(r"\[instrumental\]", "[instrumental]", prompt, flags=re.IGNORECASE)
    return _SECTION_TAG.sub(lambda m: "[" + m[1].lower() + (" " + m[2] if m[2] else "") + "]", prompt)


def validate_instrumental_prompt(prompt: str) -> str | None:
    """The same check Wan2GP's mode 3 makes (models/TTS/yue2/instrumental.py)."""
    lines = [(n, line) for n, line in enumerate(prompt.splitlines(), 1) if line.strip()]
    if not lines:
        return "Instrumental plan is empty. Enter [Instrumental] or one section tag per line."
    if len(lines) == 1 and _norm_inst(lines[0][1].strip()) == "[instrumental]":
        return None
    for n, line in lines:
        norm = _norm_inst(line.strip())
        if norm == "[instrumental]":
            return f"Invalid instrumental plan at line {n}: {line!r}. [Instrumental] must be used alone."
        if not _SECTION_TAG.fullmatch(norm):
            return f"Invalid instrumental plan at line {n}: {line!r}. Expected one tag: [Intro], [Verse], [Pre-Chorus], [Chorus], [Bridge] or [Outro]."
    return None


# ------------------------------------------------------------------ one song
# The same stage ranges server._stage_fraction gives the local path, so the queue bar moves the same way.
def _frac(phase: str, step, total) -> float:
    inner = 0.0
    if step is not None and total:
        try:
            inner = max(0.0, min(1.0, float(step) / float(total)))
        except Exception:
            inner = 0.0
    return {"loading": 0.02 + 0.03 * inner, "score": 0.06 + 0.08 * min(1.0, (step or 0) / 1500.0),
            "semantic": 0.15 + 0.45 * inner, "synthesis": 0.62 + 0.28 * inner, "decoding": 0.91 + 0.06 * inner}.get(phase, 0.03)


class _Handle:
    """What engine.current_job holds while the remote engine renders: Ten Forward's Stop button calls cancel()."""

    def __init__(self, ev: threading.Event):
        self.ev = ev

    def cancel(self):
        self.ev.set()


def render(*, lyrics: str, style: str, mode: int, duration: int, steps: int, seed: int, cfg: float, temperature: float,
           top_k: int, top_p: float, abc_text: str | None, instrumental: bool, loras: list[dict[str, Any]], out_dir: Path,
           on_progress: Callable[..., None] | None, cancel: threading.Event, handle_cb: Callable[[Any], None] | None = None) -> dict[str, Any]:
    """Make one song on the remote engine. Returns the same dict engine.generate_song returns. Raises ArcUnavailable
    when it could not make it (the caller may fall back), ArcCancelled when it was stopped."""
    def say(phase: str, status: str, step=None, total=None):
        if on_progress:
            on_progress(frac=_frac(phase, step, total), phase=phase, status=status if "remote" in status else status + " · remote")

    if not base_url():
        raise ArcUnavailable("no address is set for the remote music service (Settings, Engine)")
    if not _token():
        raise ArcUnavailable("TF_ARC_TOKEN is not set")
    h = health(max_age=0)
    if not h or not h.get("ok"):
        raise ArcUnavailable(f"the remote music service at {base_url()} is not answering")
    cot = {0: "full", 1: "melody", 2: "off", 3: "full"}.get(int(mode), "full")
    if abc_text and cot == "off":
        cot = "full"
    say("loading", "Sending the song to the remote engine")
    try:
        ensure_loras(loras, on_progress)
    except ArcUnavailable:
        raise
    except Exception as e:
        raise ArcUnavailable(f"LoRA upload failed: {e}") from e
    req = {"style": style, "lyrics": lyrics, "cot": cot, "seed": int(seed), "abc": abc_text or None,
           "cfg_scale": float(cfg), "steps": int(steps), "temperature": float(temperature), "top_k": int(top_k),
           "top_p": float(top_p), "max_seconds": int(duration), "instrumental": bool(instrumental), "loras": loras}
    try:
        code, raw = _call("POST", "/jobs", body=req, timeout=30)
        if code == 412:                                   # the service's LoRA cache dropped one since we listed it
            ensure_loras(loras, on_progress)
            code, raw = _call("POST", "/jobs", body=req, timeout=30)
    except Exception as e:
        raise ArcUnavailable(f"submit failed: {e}") from e
    if code != 200:
        raise ArcUnavailable(f"submit refused: HTTP {code} {raw[:300]!r}")
    jid = json.loads(raw)["id"]
    if handle_cb:
        handle_cb(_Handle(cancel))
    LOG.info("song on the remote engine: job %s (%s, cap %ss, %d LoRA%s)", jid, cot, duration, len(loras), "" if len(loras) == 1 else "s")
    cancelled_sent = False
    errors_since = None
    job: dict[str, Any] = {}
    while True:
        if cancel.is_set() and not cancelled_sent:
            try:
                _call("POST", f"/jobs/{jid}/cancel", body={}, timeout=15)
            except Exception:
                pass
            cancelled_sent = True
        try:
            code, raw = _call("GET", f"/jobs/{jid}", timeout=15)
            if code == 404:
                raise ArcUnavailable("the remote engine forgot the job (service restarted?)")
            job = json.loads(raw)
            errors_since = None
        except ArcUnavailable:
            raise
        except Exception as e:
            errors_since = errors_since or time.time()
            if time.time() - errors_since > 90:
                raise ArcUnavailable(f"lost touch with the remote engine for 90 s: {e}") from e
            time.sleep(2)
            continue
        st = job.get("status")
        if st == "queued":
            say("loading", f"Waiting for the remote engine ({job.get('position') or 1} in line there)")
        elif st == "running":
            say(job.get("phase") or "loading", job.get("message") or "Working", job.get("step"), job.get("total"))
        elif st == "done":
            break
        elif st == "cancelled":
            _forget(jid)
            raise ArcCancelled("cancelled")
        elif st == "failed":
            _forget(jid)
            if cancel.is_set():
                raise ArcCancelled("cancelled")
            raise ArcUnavailable("the remote render failed: " + str(job.get("message") or job.get("error") or "")[:400])
        time.sleep(1.0)
    res = job.get("result") or {}
    say("decoding", "Fetching the song from the remote engine", 1, 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    used_seed = res.get("seed")
    stem = out_dir / f"{time.strftime('%Y-%m-%d-%Hh%Mm%Ss')}_arc_seed{used_seed}"
    flac = Path(str(stem) + ".flac")
    try:
        code, raw = _call("GET", f"/jobs/{jid}/audio", timeout=300)
        if code != 200 or not raw:
            raise ArcUnavailable(f"audio download: HTTP {code}")
        flac.write_bytes(raw)
    except ArcUnavailable:
        raise
    except Exception as e:
        raise ArcUnavailable(f"audio download failed: {e}") from e
    wav = Path(str(stem) + ".wav")
    # the same master the local path writes: 48 kHz stereo 16-bit WAV
    import audio_utils
    subprocess.run([audio_utils.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(flac), "-ar", "48000",
                    "-ac", "2", "-c:a", "pcm_s16le", str(wav)], check=True, timeout=300)
    flac.unlink(missing_ok=True)
    abc = None
    if res.get("abc"):
        abc = str(stem) + ".abc"
        Path(abc).write_text(res["abc"], encoding="utf-8")
    _forget(jid)
    sem = (res.get("timing") or {}).get("semantic") or {}
    LOG.info("remote song done: %.0fs of audio in %.0fs (%.1f tok/s), truncated %s", res.get("audio_seconds") or 0,
             res.get("seconds") or 0, sem.get("output_tps") or 0, res.get("truncated"))
    plan = {"request": {**(res.get("request") or {}), "seed": used_seed}, "abc": res.get("abc"), "engine": "arc",
            "timing": res.get("timing"), "steps": res.get("steps")}
    return {"audio": str(wav), "abc": abc, "mid": None, "plan": plan, "lora_report": res.get("lora_report"), "seed": used_seed,
            "files": [str(wav)] + ([abc] if abc else []), "truncated": dict(res.get("truncated") or {}), "model_type": "yue2",
            "engine": "arc"}


def _forget(jid: str) -> None:
    try:
        _call("DELETE", f"/jobs/{jid}", timeout=15)
    except Exception:
        pass
