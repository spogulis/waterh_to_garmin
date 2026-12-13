"""Sips read straight from the bottle over BLE (see docs/BLE_PROTOCOL.md).

The phone reader uploads every sip record it reads; the bottle replays
unacked records, so storage is idempotent on (timestamp, ml). Timestamps are
local wall-clock time as the reader sends them (it corrects bottle clock
drift before upload).
"""
import os
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

GARMIN_TOKENSTORE = Path(
    os.environ.get("GARMIN_TOKENSTORE", str(Path.home() / ".garminconnect"))
)
DB_PATH = GARMIN_TOKENSTORE / "bottle_sips.db"

MAX_SIP_ML = 2000                 # more than any WaterH bottle holds
EARLIEST = datetime(2024, 1, 1)   # a reset bottle clock reports year 2000


@contextmanager
def _connect():
    """One transaction on the sip database; always closed afterwards."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    try:
        with db:                      # commit, or roll back on error
            db.execute(
                "CREATE TABLE IF NOT EXISTS sips ("
                " ts TEXT NOT NULL, ml INTEGER NOT NULL,"
                " received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                " PRIMARY KEY (ts, ml))"
            )
            yield db
    finally:
        db.close()


def _validate(sip):
    ml = sip.get("ml") if isinstance(sip, dict) else None
    if type(ml) is not int or not 0 < ml <= MAX_SIP_ML:
        raise ValueError(f"bad ml in sip {sip!r}")
    try:
        ts = datetime.fromisoformat(sip["ts"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"bad ts in sip {sip!r}") from None
    if ts.tzinfo is not None or ts < EARLIEST:
        raise ValueError(f"ts must be local time after {EARLIEST:%Y}: {sip!r}")
    return ts.isoformat(timespec="seconds"), ml


def store_sips(sips):
    """Store sip records, all or nothing. Returns how many were new."""
    rows = [_validate(s) for s in sips]     # raises before anything is written
    with _connect() as db:
        before = db.total_changes
        db.executemany("INSERT OR IGNORE INTO sips (ts, ml) VALUES (?, ?)", rows)
        return db.total_changes - before


def daily_totals():
    """{local date: total ml} over every stored sip."""
    totals = defaultdict(int)
    with _connect() as db:
        for day, ml in db.execute("SELECT substr(ts, 1, 10), SUM(ml) FROM sips GROUP BY 1"):
            totals[date.fromisoformat(day)] = ml
    return dict(totals)
