"""
Long-term storage for the home energy screen: every 30-minute Dominion reading, kept in SQLite.

The screen itself only needs the last 9 days, but Dominion keeps a much longer history
and only shows it through its website. This keeps a permanent copy on the Pi for your
own analysis:

    intervals         one row per 30-minute reading (kWh used, kWh sent back)
    bills             each "last bill" Dominion reports (only the latest is ever available,
                      so this fills in from the day storage was switched on)
    cycle_snapshots   once a day: the current billing cycle and Dominion's raw response
    meta              backfill progress

File: /data/dominion/usage.db (the same Docker volume as the login tokens).

Backfill: on startup the bridge walks backwards 30 days at a time, pausing between
requests, until Dominion has returned nothing for 3 chunks in a row (about 90 days)
or it reaches DOMINION_BACKFILL_YEARS. Progress is saved after each chunk, so a
restart carries on where it stopped. When it finishes it never runs again unless you
set DOMINION_BACKFILL_RESTART=1 for one start.

Readings are upserted by their UTC start time, so re-fetching a day (Dominion sometimes
revises readings) just replaces the old values.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from common import flag, setting

log = logging.getLogger("energy.store")

DB_FILE = Path(setting("DOMINION", "DB_FILE", "/data/dominion/usage.db"))
BACKFILL = flag("DOMINION", "BACKFILL", "1")
BACKFILL_RESTART = flag("DOMINION", "BACKFILL_RESTART")
BACKFILL_YEARS = max(1, int(setting("DOMINION", "BACKFILL_YEARS", "6") or 6))
BACKFILL_CHUNK_DAYS = 30
BACKFILL_PAUSE_SECONDS = max(5, int(setting("DOMINION", "BACKFILL_PAUSE_SECONDS", "20") or 20))
EMPTY_CHUNKS_TO_STOP = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS intervals (
    start_utc       INTEGER PRIMARY KEY,   -- Unix seconds, start of the half hour
    local_start     TEXT NOT NULL,         -- e.g. 2026-11-27T18:30:00-05:00
    local_date      TEXT NOT NULL,         -- e.g. 2026-11-27 (the day it counts toward)
    kwh             REAL NOT NULL,         -- used from the grid
    generation_kwh  REAL NOT NULL DEFAULT 0,  -- sent back (solar); 0 without it
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS intervals_by_day ON intervals(local_date);

CREATE TABLE IF NOT EXISTS bills (
    period_start TEXT PRIMARY KEY,
    period_end   TEXT,
    charges      REAL,
    kwh          REAL,
    first_seen   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cycle_snapshots (
    day             TEXT PRIMARY KEY,      -- one per day, the latest refresh wins
    taken_at        TEXT NOT NULL,
    period_start    TEXT,
    period_end      TEXT,
    end_estimated   INTEGER,
    usage_kwh       REAL,
    is_tou          INTEGER,
    raw_json        TEXT
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, path: Path = DB_FILE, tz: ZoneInfo | None = None) -> None:
        self.path = path
        self.tz = tz or ZoneInfo("America/New_York")
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    # ── connection ──
    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA)
            self._conn = conn
            log.info("Usage database: %s", self.path)
        return self._conn

    # ── writes ──
    def add_readings(self, readings: Iterable[Any]) -> int:
        """Upsert readings (anything with .timestamp, .consumption, .generation). Returns rows written."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        rows = []
        for r in readings:
            ts = r.timestamp if r.timestamp.tzinfo else r.timestamp.replace(tzinfo=self.tz)
            local = ts.astimezone(self.tz)
            rows.append((
                int(ts.timestamp()),
                local.isoformat(timespec="seconds"),
                local.date().isoformat(),
                float(r.consumption),
                float(getattr(r, "generation", 0) or 0),
                now,
            ))
        if not rows:
            return 0
        with self._lock, self._db() as db:
            db.executemany(
                """INSERT INTO intervals (start_utc, local_start, local_date, kwh, generation_kwh, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(start_utc) DO UPDATE SET
                     kwh = excluded.kwh, generation_kwh = excluded.generation_kwh,
                     local_start = excluded.local_start, local_date = excluded.local_date,
                     updated_at = excluded.updated_at""",
                rows,
            )
        return len(rows)

    def add_bill(self, start: date | None, end: date | None, charges: float, kwh: float) -> None:
        if not start or (not charges and not kwh):
            return
        with self._lock, self._db() as db:
            db.execute(
                """INSERT INTO bills (period_start, period_end, charges, kwh, first_seen) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(period_start) DO UPDATE SET
                     period_end = excluded.period_end, charges = excluded.charges, kwh = excluded.kwh""",
                (start.isoformat(), end.isoformat() if end else None, charges, kwh,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )

    def add_snapshot(self, now: datetime, cycle: Any, end_estimated: bool, raw: dict[str, Any] | None) -> None:
        with self._lock, self._db() as db:
            db.execute(
                """INSERT INTO cycle_snapshots (day, taken_at, period_start, period_end, end_estimated, usage_kwh, is_tou, raw_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(day) DO UPDATE SET
                     taken_at = excluded.taken_at, period_start = excluded.period_start,
                     period_end = excluded.period_end, end_estimated = excluded.end_estimated,
                     usage_kwh = excluded.usage_kwh, is_tou = excluded.is_tou, raw_json = excluded.raw_json""",
                (now.date().isoformat(), now.isoformat(timespec="seconds"), cycle.start.isoformat(),
                 cycle.end.isoformat(), int(end_estimated), cycle.usage_kwh, int(cycle.is_tou),
                 json.dumps(raw) if raw is not None else None),
            )

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._db().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, **values: Any) -> None:
        with self._lock, self._db() as db:
            db.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [(k, None if v is None else str(v)) for k, v in values.items()],
            )

    # ── reads ──
    def oldest_day(self) -> date | None:
        with self._lock:
            row = self._db().execute("SELECT MIN(local_date) FROM intervals").fetchone()
        return date.fromisoformat(row[0]) if row and row[0] else None

    def summary(self) -> dict[str, Any]:
        with self._lock:
            db = self._db()
            n, first, last = db.execute("SELECT COUNT(*), MIN(local_date), MAX(local_date) FROM intervals").fetchone()
            days = db.execute("SELECT COUNT(DISTINCT local_date) FROM intervals").fetchone()[0]
            partial = db.execute(
                "SELECT COUNT(*) FROM (SELECT local_date FROM intervals GROUP BY local_date HAVING COUNT(*) < 46)"
            ).fetchone()[0]
            total = db.execute("SELECT ROUND(SUM(kwh), 1) FROM intervals").fetchone()[0]
            bills = db.execute("SELECT COUNT(*) FROM bills").fetchone()[0]
            snaps = db.execute("SELECT COUNT(*) FROM cycle_snapshots").fetchone()[0]
            meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
        span = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1 if first and last else 0
        size = self.path.stat().st_size if self.path.exists() else 0
        return {
            "file": str(self.path),
            "size_mb": round(size / 1_048_576, 2),
            "readings": n,
            "first_day": first,
            "last_day": last,
            "days_with_data": days,
            "days_missing": max(0, span - days),
            "days_partial": partial,
            "total_kwh": total,
            "bills": bills,
            "cycle_snapshots": snaps,
            "backfill": {k.removeprefix("backfill_"): v for k, v in meta.items() if k.startswith("backfill_")},
        }

    def _rows(self, sql: str, params: tuple) -> Iterator[tuple]:
        with self._lock:
            rows = self._db().execute(sql, params).fetchall()
        yield from rows

    def csv(self, kind: str, start: str | None, end: str | None) -> Iterator[str]:
        start = start or "0000-01-01"
        end = end or "9999-12-31"
        if kind == "intervals":
            header = ["local_start", "local_date", "kwh", "generation_kwh"]
            sql = ("SELECT local_start, local_date, kwh, generation_kwh FROM intervals "
                   "WHERE local_date BETWEEN ? AND ? ORDER BY start_utc")
        elif kind == "daily":
            header = ["date", "kwh", "generation_kwh", "readings", "peak_half_hour_kwh", "min_half_hour_kwh"]
            sql = ("SELECT local_date, ROUND(SUM(kwh), 2), ROUND(SUM(generation_kwh), 2), COUNT(*), MAX(kwh), MIN(kwh) "
                   "FROM intervals WHERE local_date BETWEEN ? AND ? GROUP BY local_date ORDER BY local_date")
        elif kind == "bills":
            header = ["period_start", "period_end", "charges", "kwh", "first_seen"]
            sql = ("SELECT period_start, period_end, charges, kwh, first_seen FROM bills "
                   "WHERE period_start BETWEEN ? AND ? ORDER BY period_start")
        else:
            raise ValueError(kind)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        yield buf.getvalue()
        for row in self._rows(sql, (start, end)):
            buf.seek(0)
            buf.truncate()
            w.writerow(row)
            yield buf.getvalue()


def backfill_plan(store: Store, today: date, recent_days: int) -> tuple[date, int] | None:
    """Where the next backfill chunk ends and the current empty streak, or None when finished."""
    if BACKFILL_RESTART:
        store.set_meta(backfill_status="running", backfill_cursor=None, backfill_empty_streak=0)
    if store.get_meta("backfill_status") == "done":
        return None
    cursor = store.get_meta("backfill_cursor")
    if cursor:
        next_end = date.fromisoformat(cursor) - timedelta(days=1)
    else:
        oldest = store.oldest_day() or today
        next_end = min(oldest, today - timedelta(days=recent_days)) - timedelta(days=1)
    streak = int(store.get_meta("backfill_empty_streak", "0") or 0)
    return next_end, streak
