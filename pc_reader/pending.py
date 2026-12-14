"""Sips read from the bottle and not yet confirmed by the server, kept in a JSON file.

Once a sip is acked on the bottle, this file is its only copy until the server answers 200,
so every write goes to a temp file first and is then renamed over the old one.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from protocol import MAX_SIP_ML, Sip

TS = "%Y-%m-%dT%H:%M:%S"   # always with seconds, as the server stores them


def load(path: Path) -> list[Sip]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    # A broken file is a bug, not "empty": fail loudly rather than lose sips.
    return [Sip(datetime.strptime(r["ts"], TS), int(r["ml"])) for r in rows]


def _save(path: Path, sips: list[Sip]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(body(sips)["sips"], f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def add(path: Path, sips: list[Sip]) -> list[Sip]:
    """Adds sips (skipping duplicates and junk the server would refuse); returns what is queued now.
    Junk records (0 ml, impossible amounts) would make the server reject the whole batch forever,
    so they are dropped here; they still get acked away on the bottle."""
    queued = load(path)
    seen = set(queued)
    for s in sips:
        if 0 < s.ml <= MAX_SIP_ML and s not in seen:
            queued.append(s)
            seen.add(s)
    _save(path, queued)
    return queued


def remove(path: Path, uploaded: list[Sip]) -> list[Sip]:
    done = set(uploaded)
    left = [s for s in load(path) if s not in done]
    _save(path, left)
    return left


def body(sips: list[Sip]) -> dict:
    """Body for the server's POST /bottle."""
    return {"sips": [{"ts": s.time.strftime(TS), "ml": s.ml} for s in sips]}
