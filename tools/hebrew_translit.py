"""Vowelled Hebrew word -> the phonetic Latin spelling YuE2 sings (Ba-rookh Ah-doh-nai). Mechanical, then reviewed by hand.
The phrase bank (lyric_intel/hebrew_bank.json) was derived with this; tools/check_hebrew_bank.py re-derives it and compares."""
import re
import unicodedata

SHVA, H_SEGOL, H_PATACH, H_QAMATS = 0x5B0, 0x5B1, 0x5B2, 0x5B3
HIRIQ, TSERE, SEGOL, PATACH, QAMATS, HOLAM, HOLAM_HASER, QUBUTS = 0x5B4, 0x5B5, 0x5B6, 0x5B7, 0x5B8, 0x5B9, 0x5BA, 0x5BB
DAGESH, SHIN_DOT, SIN_DOT, QAMATS_QATAN = 0x5BC, 0x5C1, 0x5C2, 0x5C7
VOWELS = {SHVA, H_SEGOL, H_PATACH, H_QAMATS, HIRIQ, TSERE, SEGOL, PATACH, QAMATS, HOLAM, HOLAM_HASER, QUBUTS, QAMATS_QATAN}
LONG = {QAMATS, TSERE, HOLAM, HOLAM_HASER}
GUTTURAL = set("אהחע")

CONS = {"א": "", "ב": "v", "ג": "g", "ד": "d", "ה": "h", "ו": "v", "ז": "z", "ח": "kh", "ט": "t", "י": "y", "כ": "kh", "ך": "kh",
        "ל": "l", "מ": "m", "ם": "m", "נ": "n", "ן": "n", "ס": "s", "ע": "", "פ": "f", "ף": "f", "צ": "ts", "ץ": "ts", "ק": "k",
        "ר": "r", "ש": "sh", "ת": "t"}
FINAL = {"ך": "כ", "ם": "מ", "ן": "נ", "ף": "פ", "ץ": "צ"}
DAGESH_CONS = {"ב": "b", "כ": "k", "פ": "p", "ת": "t"}


def tokens(raw: str) -> list[str]:
    """Words of a vowelled verse, in the same order and split points as verses*.json 'he' (letters only)."""
    s = re.sub(r"<[^>]+>", "", raw)
    s = re.sub(r"\{[^}]*\}", " ", s)
    out, cur = [], []
    for c in s:
        o = ord(c)
        if 0x5D0 <= o <= 0x5EA:
            cur.append(c)
        elif unicodedata.category(c) in ("Mn", "Cf") or (0x591 <= o <= 0x5C7 and o not in (0x5BE, 0x5C0, 0x5C3)):
            if cur and (0x5B0 <= o <= 0x5BC or o in (0x5C1, 0x5C2, 0x5C7, 0x5BA)):
                cur.append(c)           # niqqud stays with its letter; cantillation, meteg, rafe are dropped
        else:
            if cur:
                out.append("".join(cur))
                cur = []
    if cur:
        out.append("".join(cur))
    return out


def letters_of(tok: str) -> str:
    return "".join(c for c in tok if 0x5D0 <= ord(c) <= 0x5EA)


def parse(tok: str):
    """[{c, vowel, dagesh, sin}] one per letter."""
    out = []
    for c in tok:
        o = ord(c)
        if 0x5D0 <= o <= 0x5EA:
            out.append({"c": c, "v": None, "d": False, "sin": False})
        elif out:
            if o in VOWELS:
                out[-1]["v"] = out[-1]["v"] if out[-1]["v"] in (HOLAM,) and o == SHVA else o
            elif o == DAGESH:
                out[-1]["d"] = True
            elif o == SIN_DOT:
                out[-1]["sin"] = True
    return out


def vowel_text(v, closed: bool, initial_bare: bool, final_open: bool, onset: str = "") -> str:
    if v in (PATACH, H_PATACH, QAMATS):
        if (initial_bare and not closed) or (final_open and onset in ("", "v", "y", "h")):
            return "ah"
        return "a"
    if v == H_QAMATS or v == QAMATS_QATAN:
        return "o"
    if v in (SEGOL, H_SEGOL, TSERE):
        return "eh" if ((initial_bare and not closed) or final_open) else "e"
    if v == HIRIQ:
        return "i" if closed else "ee"
    if v in (HOLAM, HOLAM_HASER):
        return "o"
    if v == QUBUTS:
        return "oo"
    return ""


def transliterate(tok: str) -> str:
    L = parse(tok)
    n = len(L)
    out: list = []
    prev_shva_nach = False
    i = 0
    while i < n:
        ch = L[i]
        c, v, d = ch["c"], ch["v"], ch["d"]
        last = i == n - 1
        pv = L[i - 1]["v"] if i > 0 else None
        nx = L[i + 1] if i + 1 < n else None
        # shuruk: a vav with a dagesh and no vowel, after a consonant that has no vowel
        if c == "ו" and v is None and d and (i == 0 or pv in (None, SHVA)):
            out.append(("V", "oo")); i += 1; prev_shva_nach = False; continue
        # vav holam (male): the vowel of the consonant before it
        if c == "ו" and v in (HOLAM, HOLAM_HASER) and i > 0 and pv is None:
            out.append(("V", "o")); i += 1; prev_shva_nach = False; continue
        # -ayv: qamats + yod + vav at the end of a word is said "av" (eh-lav)
        if c == "י" and v is None and pv == QAMATS and i + 2 == n and nx and nx["c"] == "ו" and nx["v"] is None and not nx["d"]:
            out.append(("K", "v")); i += 2; continue
        # a final he or aleph with no vowel is silent
        if c in "הא" and v is None and not d and last and i > 0:
            i += 1; continue
        # mappiq he: sounded
        if c == "ה" and d and last:
            out.append(("K", "h")); i += 1; continue
        base = CONS[c]
        if c == "ש" and ch["sin"]:
            base = "s"
        if (d or i == 0) and c in DAGESH_CONS:
            base = DAGESH_CONS[c]
        # a final ח / ע with patach: said vowel first only after a long vowel; otherwise ע is silent and ח is a plain coda
        if last and v == PATACH and c in "חע" and i > 0:
            if pv in LONG or (pv is None and i > 1 and L[i - 1]["c"] in "וי"):
                out.append(("V", "a"))
                if base:
                    out.append(("K", base))
            else:
                out.append(("V", "a")) if False else None
                if base:
                    out.append(("K", base))
                else:
                    out.append(("V", PATACH))
            i += 1; continue
        # -ayv: qamats + yod + vav at the end of a word is said "av" (eh-lav)
        if v == QAMATS and nx and nx["c"] == "י" and nx["v"] is None and i + 3 == n and L[i + 2]["c"] == "ו" and L[i + 2]["v"] is None and not L[i + 2]["d"]:
            if base:
                out.append(("C", base))
            out.append(("V", QAMATS)); out.append(("K", "v")); i += 3; prev_shva_nach = False; continue
        # a vowel followed by its yod (hiriq-yod, tsere-yod, segol-yod, patach/qamats-yod)
        if v in (HIRIQ, TSERE, SEGOL, PATACH, QAMATS, HOLAM) and nx and nx["c"] == "י" and nx["v"] is None and not nx["d"] and \
                not (v in (PATACH, QAMATS) and i + 2 == n and False):
            if base:
                out.append(("C", base))
            mater = {HIRIQ: "ee", TSERE: "ey", SEGOL: "ey", PATACH: "ai", QAMATS: "ai", HOLAM: "oy"}[v]
            out.append(("V", mater)); i += 2; prev_shva_nach = False; continue
        if v == SHVA:
            if i == 0:
                na = True
            elif last:
                na = False
            elif d:
                na = True
            elif pv in LONG:
                na = True
            elif nx and FINAL.get(nx["c"], nx["c"]) == FINAL.get(c, c):
                na = True
            elif i > 0 and L[i - 1]["v"] is None and L[i - 1]["c"] in "וי":
                na = True
            elif prev_shva_nach:
                na = True
            else:
                na = False
            if na:
                if base:
                    out.append(("C", base))
                out.append(("V", "e"))
            elif base:
                out.append(("K", base))
            prev_shva_nach = not na
            i += 1
            continue
        if base:
            out.append(("C", base))
        if v is not None:
            out.append(("V", v))
        prev_shva_nach = False
        i += 1
    return render(out)


def render(items) -> str:
    out_syl: list[list] = []     # [onset, nucleus, coda]
    cons_run: list[str] = []
    for kind, val in items:
        if kind == "C":
            cons_run.append(val)
        elif kind == "K":
            if cons_run:
                if out_syl:
                    out_syl[-1][2] += "".join(cons_run)
                else:
                    cons_run.append(val)
                    continue
                cons_run = []
            if out_syl:
                out_syl[-1][2] += val
            else:
                cons_run.append(val)
        else:
            if out_syl and len(cons_run) > 1:
                out_syl[-1][2] += "".join(cons_run[:-1])
                cons_run = cons_run[-1:]
            out_syl.append(["".join(cons_run), val, ""])
            cons_run = []
    tail = "".join(cons_run)
    if tail:
        if out_syl:
            out_syl[-1][2] += tail
        else:
            out_syl.append([tail, "", ""])
    res = []
    for si, (on, nuc, coda) in enumerate(out_syl):
        if isinstance(nuc, int):
            nuc = vowel_text(nuc, bool(coda), si == 0 and not on, si == len(out_syl) - 1 and not coda, on)
        elif nuc in ("ee", "ey", "ai", "oy", "oo", "o", "a", "e"):
            if nuc == "ey" and si == len(out_syl) - 1 and not coda:
                nuc = "ey"
        res.append(on + nuc + coda)
    return "-".join(x for x in res if x)


# the divine names are sung as the channel names them
OVERRIDES = {
    "אדני": "Ah-doh-nai", "אדנינו": "Ah-do-ney-noo", "אעלוזה": "eh-eh-lo-za", "ארחמך": "er-kham-kha",
    "וכוכבים": "ve-ko-kha-veem", "לכוכבים": "la-ko-kha-veem", "וכנור": "ve-kee-nor", "וקוי": "ve-ko-vey",
    "כל": "kol", "אין": "eyn", "יחסיון": "ye-khe-sa-yoon", "ישליו": "yish-la-yoo", "ירושלם": "ye-roo-sha-la-yim",
    "לישרים": "la-ye-sha-reem", "לעצבותם": "le-ats-voo-tam",
}


def phon_word(tok: str) -> str:
    L = letters_of(tok)
    if L in OVERRIDES:
        return OVERRIDES[L]
    if L == "יהוה":
        return "Ah-doh-nai"
    if L.endswith("יהוה") and len(L) > 4:                       # ליהוה, ביהוה: prefix + the Name
        pre = transliterate(tok[: tok.index("י" if False else "י")]) if False else None
        # split the raw token at the first 'י' that begins the tetragram
        cut = len(L) - 4
        idx = 0
        seen = 0
        for pos, c in enumerate(tok):
            if 0x5D0 <= ord(c) <= 0x5EA:
                if seen == cut:
                    idx = pos
                    break
                seen += 1
        pre = transliterate(tok[:idx])
        return pre + "-doh-nai"
    if L == "שדי":
        return "Sha-dai"
    return transliterate(tok)
