"""
loras.py — runtime LoRA support for YuE2 inside Wan2GP.

Community YuE2 LoRAs (Mothersuperior et al.) ship as safetensors with keys like

    layers.{i}.nar_self_attn.q_proj.lora_A   [rank, in]      (acoustic / NAR branch)
    layers.{i}.nar_self_attn.q_proj.lora_B   [out, rank]
    layers.{i}.nar_mlp.gate_proj.lora_A / lora_B
    layers.{i}.self_attn.q_proj.lora_A / lora_B                (planner / AR branch)
    layers.{i}.mlp.up_proj.lora_A / lora_B
    vae2llm.weight / vae2llm.bias / llm2vae.weight / llm2vae.bias   (FULL replacement weights)

Wan2GP splits the model into `pipeline.text_encoder` (AR, Qwen3ForCausalLM: .model.layers[i].self_attn.*)
and `pipeline.transformer` (YuE2Acoustic: .model.layers[i].nar_self_attn.*, .vae2llm, .llm2vae).
The base weights are INT8 (QLinearInt8ConvRot subclasses nn.Linear), so we never fold deltas into
weights. Instead each target Linear gets a forward hook adding  scale * (x @ A.T) @ B.T .
Full replacement weights are swapped in (and restored afterwards) when dtype/shape allow.

Hooks are applied for one job and removed afterwards, so any combination of LoRAs and scales can be
used per song without reloading the model.

Limitation: the AR branch under Wan2GP's CUDA-graph LM engine replays captured graphs, so Python
hooks are bypassed there. engine.py switches the LM engine to "legacy" for jobs that use an AR LoRA.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

import torch
from safetensors import safe_open

TF_ROOT = Path(__file__).resolve().parent
LORA_DIR = TF_ROOT / "loras"
_META_FILE = LORA_DIR / "loras.json"

_KEY_RE = re.compile(r"^(?:model\.)?layers\.(\d+)\.(nar_self_attn|nar_mlp|self_attn|mlp)\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)\.(lora_A|lora_B|lora_down|lora_up)(?:\.weight)?$")
_FULL_RE = re.compile(r"^(?:model\.)?(vae2llm|llm2vae)\.(weight|bias)$")
# (1.7.3, lora_convert.py) a LoRA on the decoder's two bridge layers, and a ComfyUI "diff" patch on them (added, not swapped)
_IO_RE = re.compile(r"^(vae2llm|llm2vae)\.(lora_A|lora_B)$")
_DELTA_RE = re.compile(r"^(vae2llm|llm2vae)\.(delta_weight|delta_bias)$")

# Curated descriptions for the LoRAs we ship. Anything else found in loras/ is listed generically.
KNOWN = {
    "nar_lora_joint_v4.bf16.safetensors": {
        "name": "Real-audio decoder (Mothersuperior v4)",
        "kind": "nar",
        "blurb": "Makes the acoustic decoder render like real productions instead of YuE2's own house sound. Good default for covers and voice work.",
        "default_scale": 1.0,
        "trigger": "",
        "source": "https://huggingface.co/Mothersuperior/yue2-mothersuperior-realaudio-tokenizer-v4",
    },
    "ar_lora_inst_v3abc.bf16.safetensors": {
        "name": "Instrumental planner (Mothersuperior v3)",
        "kind": "ar",
        "blurb": "Planner LoRA for instrumental tracks with section tags. Use lyrics like [intro] [verse] [chorus] [outro] on their own lines, or just [instrumental]. Works best with Melody and chords planning.",
        "default_scale": 1.0,
        "trigger": "[instrumental]",
        "source": "https://huggingface.co/Mothersuperior/YuE2-instrumental-cot-full-loras",
    },
    "hum_adapter_v1_combined.safetensors": {
        "name": "Hum adapter (experimental)",
        "kind": "nar",
        "blurb": "Rank-96 decoder LoRA from the hum-to-song adapter. Only the LoRA part is applied here (the hum carrier projections are not wired), so treat it as an alternative decoder flavour.",
        "default_scale": 0.7,
        "trigger": "",
        "source": "https://huggingface.co/Mothersuperior/YuE2-hum-to-song",
    },
}


def _load_meta() -> dict[str, Any]:
    if _META_FILE.exists():
        try:
            return json.loads(_META_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def triggers_for(plan: dict[str, float]) -> list[str]:
    """The trigger words of the LoRAs in a plan (those switched on), in plan order, each once. A trigger in brackets
    ('[instrumental]') belongs in the lyrics, not the style, and is left out."""
    meta = _load_meta()
    out: list[str] = []
    for fname, scale in (plan or {}).items():
        if not scale:
            continue
        info = {**KNOWN.get(fname, {}), **meta.get(fname, {})}
        t = str(info.get("trigger") or "").strip()
        if t and not t.startswith("[") and t.lower() not in (o.lower() for o in out):
            out.append(t)
    return out


def with_triggers(style: str, plan: dict[str, float]) -> tuple[str, list[str]]:
    """The style with each LoRA's trigger word put in front (the words were trained at the start of the tags, and
    YuE2 hands the tags to both halves). A trigger already in the style is not added twice. An instrumental style
    keeps 'instrumental' as its first word. Returns (style, triggers added)."""
    style = style or ""
    added = [t for t in triggers_for(plan) if not re.search(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])", style, re.I)]
    if not added:
        return style, []
    lead = ", ".join(added)
    m = re.match(r"\s*instrumental\b\s*,?\s*", style, re.I)
    if m:
        rest = style[m.end():]
        return f"instrumental, {lead}" + (f", {rest}" if rest.strip() else ""), added
    return f"{lead}, {style}" if style.strip() else lead, added


def scan() -> list[dict[str, Any]]:
    """List LoRA files with metadata (kind detection reads only the key names)."""
    LORA_DIR.mkdir(parents=True, exist_ok=True)
    user_meta = _load_meta()
    out = []
    for path in sorted(LORA_DIR.glob("*.safetensors")):
        info = dict(KNOWN.get(path.name, {}))
        info.update(user_meta.get(path.name, {}))
        kind = info.get("kind")
        n_pairs = 0
        unknown = 0
        full = 0
        try:
            with safe_open(str(path), framework="pt", device="cpu") as f:
                keys = list(f.keys())
            ar = nar = 0
            for k in keys:
                m = _KEY_RE.match(k)
                if m:
                    if m.group(2).startswith("nar_"):
                        nar += 1
                    else:
                        ar += 1
                elif _FULL_RE.match(k):
                    full += 1
                elif _IO_RE.match(k) or _DELTA_RE.match(k):
                    nar += 1
                else:
                    unknown += 1
            n_pairs = (ar + nar) // 2
            if not kind:
                kind = "nar" if nar >= ar else "ar"
            if ar and nar:
                kind = "both"
        except Exception as e:  # unreadable file
            info["error"] = str(e)
        out.append({
            "file": path.name,
            "name": info.get("name", path.stem),
            "kind": kind or "unknown",
            "blurb": info.get("blurb", ""),
            "default_scale": float(info.get("default_scale", 1.0)),
            "trigger": info.get("trigger", ""),
            "source": info.get("source", ""),
            "size_mb": round(path.stat().st_size / 1e6, 1),
            "pairs": n_pairs,
            "full_replacements": full,
            "unknown_keys": unknown,
            "error": info.get("error"),
            "group": group_for(path.name, info),
            "family": family(path.name),
            "sound_copy": path.name.endswith(".sound.safetensors"),
        })
    return out


# --------------------------------------------------------------------------- groups (1.7.4)
# the owner: "the number of loras, and them not being organized is annoying ... pick a lora for a channel, it be like a bulk
# of loras in that selection that get randomly used each new song ... group the loras, like acoustic, EDM, blues".
# A channel can hold "group:<name>" instead of one file: every song draws one LoRA of that group (never the same one
# twice running when the group has another). A LoRA's group is its own `group` in loras.json if it has one (set from
# the LoRA groups panel), else the table below, else "My LoRAs" for ones trained here, else "Other".
GROUP_PREFIX = "group:"
GROUPS: list[tuple[str, str]] = [
    ("Acoustic, Folk & Country", "fingerpicked and strummed guitars, small rooms, twang"),
    ("Rock", "guitar bands: indie, pop punk, industrial"),
    ("Metal", "heavy riffs, death metal"),
    ("Raspy rock-soul (female voice)", "GRVL: one raspy female lead over rock and soul; brings that voice with it"),
    ("Pop", "polished hooks: pop, K-pop, J-pop"),
    ("Chill & Lo-fi", "dream pop, lo-fi, soft and spacious"),
    ("EDM & Dance", "house, disco funk, club"),
    ("Hip-Hop & Phonk", "rap, boom bap, drift phonk"),
    ("Latin", "reggaeton, dembow"),
    ("Reggae & Dancehall", "roots, steppers, soundclash (MLTNT)"),
    ("R&B & Soul", "warm keys and deep pocket"),
    ("Chanson & Italian crooners", "French chanson and Italian ballad voices (CHNSN, CNZN)"),
    ("World & Choir", "Bulgarian choir and throat singing, qawwali, Indian classical voice, afrobeats"),
    ("Cinematic & Orchestral", "trailer orchestra, strings, taiko, choir"),
    ("Singer", "pushes a male or a female lead"),
    ("Sound quality", "real-audio decoders: change how it sounds, not what it plays"),
    ("My LoRAs", "the ones made in the Train tab"),
    ("Other", "not sorted yet"),
    ("Tools", "used by Ten Forward itself; never drawn at random"),
]
GROUP_NAMES = [g for g, _ in GROUPS]
NOT_RANDOM = {"Tools"}
_DEFAULT_GROUP = {
    "slider_acoustic_folk": "Acoustic, Folk & Country", "slider_country": "Acoustic, Folk & Country",
    "industrial_rock": "Rock", "slider_indie_rock": "Rock", "slider_pop_punk": "Rock",
    "death_metal": "Metal", "slider_metal": "Metal",
    "slider_pop": "Pop", "slider_kpop": "Pop", "yue2_jpop_t4": "Pop",
    "dreampop_sv_dreampop": "Chill & Lo-fi", "slider_lofi": "Chill & Lo-fi",
    "slider_house": "EDM & Dance", "slider_disco_funk": "EDM & Dance",
    "slider_hiphop": "Hip-Hop & Phonk", "sv_oldschoolhiphop": "Hip-Hop & Phonk", "phonk": "Hip-Hop & Phonk",
    "slider_reggaeton": "Latin", "slider_rnb": "R&B & Soul",
    "qwwl_mehfil": "World & Choir", "drksf_midnight": "World & Choir", "slider_afrobeats": "World & Choir",
    "epic_orchestral": "Cinematic & Orchestral",
    "slider_female": "Singer", "slider_male": "Singer",
    "nar_lora_joint_v4.bf16": "Sound quality", "nar_lora_joint_v9.bf16": "Sound quality",
    "ar_lora_inst_v3abc.bf16": "Tools", "hum_adapter_v1_combined": "Tools",
}
_PREFIX_GROUP = {"grvl_": "Raspy rock-soul (female voice)", "mltnt_": "Reggae & Dancehall", "blgr_": "World & Choir",
                 "chnsn_": "Chanson & Italian crooners", "cnzn_": "Chanson & Italian crooners"}


def family(fname: str) -> str:
    """'grvl_ember.sound.safetensors' and 'grvl_ember.safetensors' are one LoRA: 'grvl_ember'."""
    n = Path(fname).name
    for suffix in (".sound.safetensors", ".safetensors"):
        if n.endswith(suffix):
            return n[: -len(suffix)]
    return n


def group_for(fname: str, info: dict[str, Any] | None = None) -> str:
    info = info or {}
    g = str(info.get("group") or "").strip()
    if g:
        return g
    fam = family(fname)
    if fam in _DEFAULT_GROUP:
        return _DEFAULT_GROUP[fam]
    for p, grp in _PREFIX_GROUP.items():
        if fam.startswith(p):
            return grp
    if str(info.get("source") or "").startswith("trained here"):
        return "My LoRAs"
    return "Other"


def groups(listing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every group that has a LoRA in it, in the GROUPS order (unknown names after): {name, about, random, members}.
    Members are one entry per LoRA (a `.sound` copy is not a second member) with the file a draw uses."""
    listing = listing if listing is not None else scan()
    by_group: dict[str, list[dict[str, Any]]] = {}
    for l in listing:
        if l.get("sound_copy") or l.get("error") or is_training(l["file"]):
            continue
        by_group.setdefault(l["group"], []).append({"file": l["file"], "name": l["name"], "kind": l["kind"],
                                                    "default_scale": l["default_scale"], "family": l["family"]})
    about = dict(GROUPS)
    order = GROUP_NAMES + sorted(g for g in by_group if g not in about)
    return [{"name": g, "about": about.get(g, ""), "random": g not in NOT_RANDOM,
             "members": sorted(by_group[g], key=lambda m: m["name"].lower())}
            for g in order if by_group.get(g)]


# --------------------------------------------------------------------------- the catalog (1.8)
# the owner: "these loras organized better for the user". /api/loras lists every FILE (110 of them for ~45 LoRAs: each
# two-half LoRA twice, plus training leftovers). The pickers read this instead: one entry per LoRA, named plainly,
# with what it does. A two-half LoRA is picked as itself; the engine finds its sound half (the .sound copy) on its own.
_TRAINING_RE = re.compile(r"^(try-[0-9a-f]+-\d+|.+-mid)$")
ADVANCED_GROUPS = {"Tools", "Sound quality"}
ROLES = {"ar": "Arrangement", "nar": "Sound", "both": "Arrangement + sound"}
ROLE_ABOUT = {"ar": "steers what gets played: genre feel, instruments, the shape of the song",
              "nar": "changes how it sounds: voice, tone and production",
              "both": "steers what gets played and how it sounds"}


def is_training(fname: str) -> bool:
    """A Train-tab leftover: a 'Try it' copy (try-<run>-<step>) or the mid-run checkpoint (<name>-mid)."""
    return bool(_TRAINING_RE.match(family(fname)))


def display_name(name: str, fam: str) -> str:
    """'tavern-songs (planner + sound)' -> 'Tavern songs'; names someone wrote by hand are kept."""
    n = re.sub(r"\s*\((planner \+ sound|sound half, full speed|sound half)\)\s*$", "", (name or "").strip()) or fam
    if n == fam and re.fullmatch(r"[a-z0-9_-]+", n):
        n = re.sub(r"[_-]+", " ", n).strip().capitalize()
    return n


def sound_file(fname: str) -> str | None:
    """The .sound copy of a two-half LoRA, when there is one."""
    f = family(fname) + ".sound.safetensors"
    return f if f != fname and (LORA_DIR / f).exists() else None


def catalog(listing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """One entry per LoRA, in group order: {file, family, name, role, role_about, kind, group, blurb, trigger,
    default_scale, sound_file, training, advanced}. `file` is what a channel stores; for a two-half LoRA a second key,
    its `sound_file`, may be stored beside it to give the sound half its own strength."""
    listing = listing if listing is not None else scan()
    files = {l["file"] for l in listing}
    order = {g: i for i, g in enumerate(GROUP_NAMES)}
    out = []
    for l in listing:
        if l.get("error"):
            continue
        if l.get("sound_copy") and (l["family"] + ".safetensors") in files:
            continue                      # its two-half parent stands for it
        kind = l.get("kind") or "unknown"
        out.append({
            "file": l["file"], "family": l["family"], "name": display_name(l.get("name") or "", l["family"]),
            "role": ROLES.get(kind, "LoRA"), "role_about": ROLE_ABOUT.get(kind, ""), "kind": kind,
            "group": l["group"], "blurb": l.get("blurb") or "", "trigger": l.get("trigger") or "",
            "default_scale": l.get("default_scale") or 1.0,
            "sound_file": sound_file(l["file"]) if kind == "both" else None,
            "training": is_training(l["file"]), "advanced": l["group"] in ADVANCED_GROUPS,
        })
    out.sort(key=lambda e: (e["training"], e["advanced"], order.get(e["group"], len(order)), e["group"], e["name"].lower()))
    return out


def set_group(fname: str, group: str) -> dict[str, Any]:
    """Move a LoRA (both its files) to a group, or back to its default with group ''. Saved in loras.json."""
    group = (group or "").strip()[:60]
    fam = family(fname)
    data = _load_meta()
    files = [p.name for p in LORA_DIR.glob("*.safetensors") if family(p.name) == fam]
    if not files:
        raise FileNotFoundError(fname)
    for f in files:
        entry = dict(data.get(f) or {})
        if group:
            entry["group"] = group
        else:
            entry.pop("group", None)
        data[f] = entry
    _META_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"family": fam, "files": files, "group": group_for(files[0], data.get(files[0]))}


def resolve(plan: dict[str, float], last: dict[str, str] | None = None, rng=None) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """A song's LoRA plan with every "group:<name>" key drawn as one real LoRA of that group, at the group's strength
    times that LoRA's own default strength. `last` = {group: file drawn last time}, never drawn twice running when the
    group holds another. Returns (plan of files, [{group, file, name, scale}])."""
    import random as _random
    rng = rng or _random
    plan = dict(plan or {})
    picks: list[dict[str, Any]] = []
    if not any(str(k).startswith(GROUP_PREFIX) for k in plan):
        return plan, picks
    gs = {g["name"]: g for g in groups()}
    out: dict[str, float] = {}
    for key, mult in plan.items():
        if not str(key).startswith(GROUP_PREFIX):
            out[key] = mult
            continue
        name = str(key)[len(GROUP_PREFIX):]
        g = gs.get(name)
        if not g or not g["random"] or not g["members"]:
            continue
        pool = [m for m in g["members"] if m["file"] != (last or {}).get(name)] or g["members"]
        m = rng.choice(pool)
        scale = round(float(mult or 1.0) * float(m["default_scale"] or 1.0), 3)
        if scale > 0:
            out[m["file"]] = scale
            picks.append({"group": name, "file": m["file"], "name": m["name"], "scale": scale})
    return out, picks


class _LoraHook:
    """Forward hook adding scale * (x @ A.T) @ B.T to a Linear's output."""

    def __init__(self, A: torch.Tensor, B: torch.Tensor, scale: float):
        self.A = A  # [rank, in]
        self.B = B  # [out, rank]
        self.scale = float(scale)
        self._cache: dict[tuple, tuple[torch.Tensor, torch.Tensor]] = {}
        self.calls = 0

    def _ab(self, device, dtype):
        key = (str(device), dtype)
        ab = self._cache.get(key)
        if ab is None:
            ab = (self.A.to(device=device, dtype=dtype), self.B.to(device=device, dtype=dtype))
            self._cache[key] = ab
        return ab

    def __call__(self, module, inputs, output):
        x = inputs[0]
        if x is None:
            return output
        A, B = self._ab(x.device, x.dtype if x.dtype in (torch.bfloat16, torch.float16, torch.float32) else torch.bfloat16)
        if x.dtype != A.dtype:
            x = x.to(A.dtype)
        delta = torch.matmul(torch.matmul(x, A.t()), B.t())
        if self.scale != 1.0:
            delta = delta * self.scale
        self.calls += 1
        if output.dtype != delta.dtype:
            delta = delta.to(output.dtype)
        return output + delta


class _DeltaHook:
    """Forward hook adding scale * (x @ dW.T + db): a ComfyUI 'diff' patch, the change to a layer's weight and bias."""

    def __init__(self, dW: torch.Tensor | None, db: torch.Tensor | None, scale: float):
        self.dW, self.db, self.scale = dW, db, float(scale)
        self._cache: dict[tuple, tuple] = {}
        self.calls = 0

    def __call__(self, module, inputs, output):
        x = inputs[0]
        if x is None:
            return output
        dtype = x.dtype if x.dtype in (torch.bfloat16, torch.float16, torch.float32) else torch.bfloat16
        key = (str(x.device), dtype)
        wb = self._cache.get(key)
        if wb is None:
            wb = (self.dW.to(device=x.device, dtype=dtype) if self.dW is not None else None,
                  self.db.to(device=x.device, dtype=dtype) if self.db is not None else None)
            self._cache[key] = wb
        dW, db = wb
        if dW is not None:
            delta = torch.nn.functional.linear(x.to(dtype), dW, db)
        else:
            delta = db.expand(*output.shape[:-1], db.shape[0])
        if self.scale != 1.0:
            delta = delta * self.scale
        self.calls += 1
        return output + delta.to(output.dtype)


class _FullReplaceHook:
    """Forward hook that recomputes a Linear layer from replacement weights (ignores the module's output)."""

    def __init__(self, weight: torch.Tensor, bias: torch.Tensor | None):
        self.W = weight
        self.b = bias
        self._cache: dict[tuple, tuple[torch.Tensor, torch.Tensor | None]] = {}
        self.calls = 0

    def __call__(self, module, inputs, output):
        x = inputs[0]
        if x is None:
            return output
        dtype = x.dtype if x.dtype in (torch.bfloat16, torch.float16, torch.float32) else torch.bfloat16
        key = (str(x.device), dtype)
        wb = self._cache.get(key)
        if wb is None:
            wb = (self.W.to(device=x.device, dtype=dtype), self.b.to(device=x.device, dtype=dtype) if self.b is not None else None)
            self._cache[key] = wb
        self.calls += 1
        y = torch.nn.functional.linear(x.to(dtype), wb[0], wb[1])
        return y.to(output.dtype) if output.dtype != y.dtype else y


class LoraSession:
    """Apply a set of LoRAs (file -> scale) onto a YuE2 pipeline; call .remove() afterwards."""

    def __init__(self):
        self.handles: list[Any] = []
        self.hooks: list[_LoraHook] = []
        self.restores: list[tuple[torch.nn.Module, str, torch.Tensor]] = []
        self.report: dict[str, Any] = {"applied": [], "skipped": [], "unknown_keys": 0}
        self._lock = threading.Lock()

    @staticmethod
    def _find_module(root: torch.nn.Module, layer: int, block: str, proj: str):
        try:
            layers = root.model.layers
        except AttributeError:
            return None
        if layer >= len(layers):
            return None
        blk = getattr(layers[layer], block, None)
        if blk is None:
            return None
        return getattr(blk, proj, None)

    def apply(self, pipeline, plan: dict[str, float]) -> dict[str, Any]:
        """plan: {filename: scale}. Returns a report dict."""
        text_encoder = getattr(pipeline, "text_encoder", None)
        transformer = getattr(pipeline, "transformer", None)
        for fname, scale in plan.items():
            path = LORA_DIR / fname
            if not path.exists() or scale == 0:
                self.report["skipped"].append({"file": fname, "reason": "missing" if not path.exists() else "scale 0"})
                continue
            pairs: dict[str, dict[str, torch.Tensor]] = {}
            fulls: dict[str, torch.Tensor] = {}
            io_pairs: dict[str, dict[str, torch.Tensor]] = {}
            deltas: dict[str, dict[str, torch.Tensor]] = {}
            with safe_open(str(path), framework="pt", device="cpu") as f:
                for k in f.keys():
                    m3 = _IO_RE.match(k)
                    if m3:
                        io_pairs.setdefault(m3.group(1), {})["A" if m3.group(2) == "lora_A" else "B"] = f.get_tensor(k)
                        continue
                    m4 = _DELTA_RE.match(k)
                    if m4:
                        deltas.setdefault(m4.group(1), {})["W" if m4.group(2) == "delta_weight" else "b"] = f.get_tensor(k)
                        continue
                    m = _KEY_RE.match(k)
                    if m:
                        layer, block, proj, which = m.groups()
                        key = f"{layer}.{block}.{proj}"
                        side = "A" if which in ("lora_A", "lora_down") else "B"
                        pairs.setdefault(key, {})[side] = f.get_tensor(k)
                        continue
                    m2 = _FULL_RE.match(k)
                    if m2:
                        fulls[f"{m2.group(1)}.{m2.group(2)}"] = f.get_tensor(k)
                        continue
                    self.report["unknown_keys"] += 1
            applied = 0
            missing_modules = 0
            for key, ab in pairs.items():
                if "A" not in ab or "B" not in ab:
                    continue
                layer_s, block, proj = key.split(".")
                root = transformer if block.startswith("nar_") else text_encoder
                if root is None:
                    missing_modules += 1
                    continue
                mod = self._find_module(root, int(layer_s), block, proj)
                if mod is None:
                    missing_modules += 1
                    continue
                A, B = ab["A"], ab["B"]
                # Guard against orientation mistakes: A must be [rank, in], B [out, rank].
                if A.shape[1] != getattr(mod, "in_features", A.shape[1]):
                    if A.shape[0] == getattr(mod, "in_features", -1):
                        A = A.t().contiguous()
                if B.shape[0] != getattr(mod, "out_features", B.shape[0]):
                    if B.shape[1] == getattr(mod, "out_features", -1):
                        B = B.t().contiguous()
                hook = _LoraHook(A.to(torch.bfloat16), B.to(torch.bfloat16), scale)
                self.handles.append(mod.register_forward_hook(hook))
                self.hooks.append(hook)
                applied += 1
            # Full replacement layers (vae2llm / llm2vae): never touch the module's own weights, which
            # mmgp keeps offloaded (writing to them segfaults). A forward hook recomputes the layer
            # from the replacement weights instead.
            replaced = 0
            by_module: dict[str, dict[str, torch.Tensor]] = {}
            for key, tensor in fulls.items():
                name, attr = key.split(".")
                by_module.setdefault(name, {})[attr] = tensor
            for name, parts in by_module.items():
                mod = getattr(transformer, name, None) if transformer is not None else None
                if mod is None or "weight" not in parts:
                    self.report["skipped"].append({"file": fname, "reason": f"{name}: module not found or weight missing"})
                    continue
                w = parts["weight"]
                if (getattr(mod, "out_features", w.shape[0]), getattr(mod, "in_features", w.shape[1])) != tuple(w.shape):
                    self.report["skipped"].append({"file": fname, "reason": f"{name}: shape mismatch {tuple(w.shape)}"})
                    continue
                hook = _FullReplaceHook(w.to(torch.bfloat16), parts.get("bias").to(torch.bfloat16) if parts.get("bias") is not None else None)
                self.handles.append(mod.register_forward_hook(hook))
                self.hooks.append(hook)
                replaced += 1
            # the decoder's bridge layers: a LoRA on them, or a "diff" patch added to their output
            for name, ab in io_pairs.items():
                mod = getattr(transformer, name, None) if transformer is not None else None
                if mod is None or "A" not in ab or "B" not in ab:
                    missing_modules += 1
                    continue
                A, B = ab["A"], ab["B"]
                if A.shape[1] != getattr(mod, "in_features", A.shape[1]) and A.shape[0] == getattr(mod, "in_features", -1):
                    A = A.t().contiguous()
                if B.shape[0] != getattr(mod, "out_features", B.shape[0]) and B.shape[1] == getattr(mod, "out_features", -1):
                    B = B.t().contiguous()
                hook = _LoraHook(A.to(torch.bfloat16), B.to(torch.bfloat16), scale)
                self.handles.append(mod.register_forward_hook(hook))
                self.hooks.append(hook)
                applied += 1
            for name, wb in deltas.items():
                mod = getattr(transformer, name, None) if transformer is not None else None
                W = wb.get("W")
                if mod is None or (W is not None and tuple(W.shape) != (getattr(mod, "out_features", W.shape[0]), getattr(mod, "in_features", W.shape[1]))):
                    self.report["skipped"].append({"file": fname, "reason": f"{name}: diff does not fit"})
                    continue
                hook = _DeltaHook(W.to(torch.bfloat16) if W is not None else None,
                                  wb["b"].to(torch.bfloat16) if wb.get("b") is not None else None, scale)
                self.handles.append(mod.register_forward_hook(hook))
                self.hooks.append(hook)
                replaced += 1
            self.report["applied"].append({"file": fname, "scale": scale, "hooks": applied, "missing_modules": missing_modules, "replaced": replaced})
        return self.report

    def calls(self) -> int:
        return sum(h.calls for h in self.hooks)

    def remove(self):
        with self._lock:
            for h in self.handles:
                try:
                    h.remove()
                except Exception:
                    pass
            self.handles.clear()
            with torch.no_grad():
                for mod, attr, original in self.restores:
                    try:
                        getattr(mod, attr).data.copy_(original.to(getattr(mod, attr).data.device))
                    except Exception:
                        pass
            self.restores.clear()


def uses_ar(plan: dict[str, float]) -> bool:
    """True if any LoRA in the plan touches the AR / planner branch."""
    kinds = {l["file"]: l["kind"] for l in scan()}
    return any(kinds.get(f) in ("ar", "both") for f, s in plan.items() if s)
