#!/usr/bin/env python3
"""Check the Hebrew phrase bank (lyric_intel/hebrew_bank.json) line by line.

  python3 -I tools/check_hebrew_bank.py            offline: everything below that needs no network
  python3 -I tools/check_hebrew_bank.py --online   also fetch every cited verse from Sefaria and compare it with the stored verse

For every line:
  1. the Hebrew (he) is a run of consecutive words of the stored verse text (verse_he), at the stated word positions;
  2. the pointed text (vowels, no cantillation) has the same letters as he;
  3. the phonetic singing spelling (phon) is what tools/hebrew_translit.py makes of the pointed text (the reviewed rule);
  4. syl is the number of sung syllables; ids are unique; no line names Jesus, Yeshua, Christ, the Messiah, a lamb, a cross ...;
  5. online: verse_he equals the verse as Sefaria serves it now (Miqra According to the Masorah, vowels and cantillation stripped).
Exit 0 only when every line passes.
"""
import json
import re
import sys
import unicodedata
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hebrew_translit as T  # noqa: E402

BANK = HERE.parent / "lyric_intel" / "hebrew_bank.json"
BAN = re.compile(r"jesus|yeshua|christ|messiah|\blamb\b|\bcross\b|trinity|holy spirit|resurrect|savior|saviour|\bblood\b|ye-?shoo|mash-?ee-?akh", re.I)


def norm(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\{[^}]*\}", " ", s)
    out = []
    for c in s:
        o = ord(c)
        if 0x5D0 <= o <= 0x5EA:
            out.append(c)
        elif unicodedata.category(c) in ("Mn", "Cf") or (0x591 <= o <= 0x5C7 and o not in (0x5BE, 0x5C0, 0x5C3)):
            pass
        else:
            out.append(" ")
    return " ".join("".join(out).split())


def main() -> int:
    online = "--online" in sys.argv
    data = json.loads(BANK.read_text(encoding="utf-8"))
    bank = data["phrases"]
    bad = 0
    ids = set()
    verses: dict[str, str] = {}
    for e in bank:
        errs = []
        if e["id"] in ids:
            errs.append("duplicate id")
        ids.add(e["id"])
        words = e["verse_he"].split()
        a, b = e["words"]
        if " ".join(words[a:b + 1]) != e["he"]:
            errs.append("he is not the word run verse_he[%d:%d]" % (a, b + 1))
        toks = T.tokens(e["pointed"]) if e["pointed"] else []
        if " ".join(T.letters_of(t) for t in toks) != e["he"]:
            errs.append("pointed text has other letters than he")
        else:
            phon = " ".join(T.phon_word(t) for t in toks)
            if phon != e["phon"]:
                errs.append(f"phon {e['phon']!r} is not what the rule makes of the pointed text ({phon!r})")
        if e["syl"] != len([x for x in re.split(r"[-\s]+", e["phon"]) if x]):
            errs.append("syllable count is wrong")
        if BAN.search(e["phon"] + " " + e["en"]):
            errs.append("names a banned idea")
        if not e.get("ref") or not e.get("en") or not e.get("tags"):
            errs.append("missing ref, meaning or tags")
        verses[e["ref"]] = e["verse_he"]
        if errs:
            bad += 1
            print("FAIL", e["id"], e["ref"], "; ".join(errs))
    if online:
        for ref, he in sorted(verses.items()):
            url = "https://www.sefaria.org/api/texts/" + ref.replace(" ", "_") + "?context=0&commentary=0"
            try:
                d = json.load(urllib.request.urlopen(url, timeout=30))
                got = norm(d["he"] if isinstance(d["he"], str) else " ".join(d["he"]))
            except Exception as ex:
                print("FAIL", ref, "could not fetch:", ex)
                bad += 1
                continue
            if got != he:
                print("FAIL", ref, "stored verse differs from Sefaria")
                bad += 1
    print(f"{len(bank)} lines, {len(verses)} verses, {'online' if online else 'offline'}: {'all pass' if not bad else str(bad) + ' failed'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
