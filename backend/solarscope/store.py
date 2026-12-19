"""SQLite persistence for sites (geometry, assumptions, last layout and estimate as JSON).

The blueprint targets PostGIS; for the free single-container deployment we keep the same
logical schema in SQLite (one row per site, JSON columns) behind a tiny repository class so it
can be swapped for PostGIS without touching the API. On Hugging Face Spaces the disk is
ephemeral: sites survive restarts only if persistent storage is attached (SOLARSCOPE_DB).
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path

DEFAULT_DB = os.getenv("SOLARSCOPE_DB", str(Path(os.getenv("SOLARSCOPE_DATA", ".")) / "solarscope.db"))
MAX_SITES = int(os.getenv("SOLARSCOPE_MAX_SITES", "3000"))


class SiteStore:
    def __init__(self, path: str = DEFAULT_DB):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL") if path != ":memory:" else None
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS sites (
                    id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    data TEXT NOT NULL
                )"""
            )
            self._conn.commit()

    def create(self, data: dict) -> dict:
        sid = secrets.token_urlsafe(9)
        now = time.time()
        rec = {**data, "id": sid, "created_at": now, "updated_at": now}
        with self._lock:
            self._conn.execute("INSERT INTO sites VALUES (?,?,?,?)", (sid, now, now, json.dumps(rec)))
            self._prune()
            self._conn.commit()
        return rec

    def get(self, sid: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT data FROM sites WHERE id=?", (sid,)).fetchone()
        return json.loads(row[0]) if row else None

    def update(self, sid: str, patch: dict, expect=None) -> dict | None:
        """Merge `patch` into the site. With `expect`, a compare-and-set: the update only happens if
        expect(current_record) is true (checked under the lock); otherwise None is returned."""
        with self._lock:
            row = self._conn.execute("SELECT data FROM sites WHERE id=?", (sid,)).fetchone()
            if not row:
                return None
            current = json.loads(row[0])
            if expect is not None and not expect(current):
                return None
            rec = {**current, **patch, "id": sid, "updated_at": time.time()}
            self._conn.execute("UPDATE sites SET data=?, updated_at=? WHERE id=?",
                               (json.dumps(rec), rec["updated_at"], sid))
            self._conn.commit()
        return rec

    def count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM sites").fetchone()[0]

    def _prune(self) -> None:
        n = self._conn.execute("SELECT COUNT(*) FROM sites").fetchone()[0]
        if n > MAX_SITES:
            self._conn.execute(
                "DELETE FROM sites WHERE id IN (SELECT id FROM sites ORDER BY updated_at ASC LIMIT ?)",
                (n - MAX_SITES,),
            )
