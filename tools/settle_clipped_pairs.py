"""One-off: the radio kept both takes of every clipped song (the clipped one and its retry). List the pairs and
which take goes; --apply removes it. A hearted song is never removed. Same rule as server.clipped_pair_loser.

    python tools/settle_clipped_pairs.py            # dry run, read-only
    python tools/settle_clipped_pairs.py --apply    # remove the losing takes
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = (ROOT / "data").resolve() / "tenforward.db"
LIBRARY = (ROOT / "library").resolve()
KEEP_FRACTION = 0.6   # server.RETRY_KEEP_FRACTION


def tags(row) -> list[str]:
    try:
        return json.loads(row["tags"] or "[]") or []
    except Exception:
        return []


def loser(original, retry):
    if original["liked"]:
        return retry
    if retry["liked"]:
        return original
    if "clipped" in tags(retry):
        return retry
    if float(retry["duration_s"] or 0) < KEEP_FRACTION * float(original["duration_s"] or 0):
        return retry
    return original


def main() -> int:
    apply = "--apply" in sys.argv
    uri = f"file:{DB_PATH}" + ("" if apply else "?mode=ro")
    c = sqlite3.connect(uri, uri=True, timeout=30)
    c.row_factory = sqlite3.Row
    pairs, seen = [], set()
    for job in c.execute("SELECT song_id, params FROM jobs WHERE type='song' AND status='done' AND song_id IS NOT NULL "
                         "AND params LIKE '%_clipped_retry%' ORDER BY created"):
        retry = c.execute("SELECT * FROM songs WHERE id=?", (job["song_id"],)).fetchone()
        if not retry:
            continue
        p = json.loads(job["params"] or "{}")
        original = c.execute("SELECT * FROM songs WHERE id=?", (p.get("_clipped_of"),)).fetchone() if p.get("_clipped_of") else None
        if original is None:
            for cand in c.execute("SELECT * FROM songs WHERE station_id IS ? AND title=? AND id<>? AND created<=? ORDER BY created DESC",
                                  (retry["station_id"], retry["title"], retry["id"], retry["created"])):
                if "clipped" in tags(cand):
                    original = cand
                    break
        if original is None or original["id"] in seen:
            continue
        seen.add(original["id"])
        pairs.append((original, retry, loser(original, retry)))
    gone = 0
    for original, retry, lose in pairs:
        keep = retry if lose is original else original
        print(f"{original['station_id'] or '-':<18} {original['title'][:38]:<38} keep {'retry' if keep is retry else 'clipped'} "
              f"{keep['duration_s']:>5}s{' (hearted)' if keep['liked'] else ''}  drop {lose['id']} {lose['duration_s']:>5}s")
        if apply and not lose["liked"]:
            c.execute("DELETE FROM songs WHERE id=?", (lose["id"],))
            c.execute("DELETE FROM play_queue WHERE song_id=?", (lose["id"],))
            shutil.rmtree(LIBRARY / lose["id"], ignore_errors=True)
            gone += 1
    if apply:
        c.commit()
    print(f"{len(pairs)} pairs; {'removed ' + str(gone) if apply else 'dry run, nothing changed'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
