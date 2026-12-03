"""SQLite state: per-tab checkpoints, seen item ids, media files, profile map."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    profile_key TEXT PRIMARY KEY,
    input_url TEXT, base_url TEXT, username TEXT, numeric_id TEXT,
    status TEXT, started_at REAL, updated_at REAL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS checkpoints (
    profile_key TEXT, tab TEXT,
    status TEXT,                -- pending | running | complete | stalled | partial | blocked | interrupted
    friendly_name TEXT, doc_id TEXT, end_cursor TEXT, has_next INTEGER,
    items_seen INTEGER DEFAULT 0, stalls INTEGER DEFAULT 0, reloads INTEGER DEFAULT 0,
    reason TEXT, started_at REAL, updated_at REAL,
    PRIMARY KEY (profile_key, tab)
);
CREATE TABLE IF NOT EXISTS seen (
    profile_key TEXT, tab TEXT, item_id TEXT,
    PRIMARY KEY (profile_key, tab, item_id)
);
CREATE TABLE IF NOT EXISTS media (
    profile_key TEXT, item_id TEXT, kind TEXT,   -- image | video | profile
    url TEXT, local_path TEXT, status TEXT,      -- pending | done | failed
    bytes INTEGER, sha256 TEXT, error TEXT, attempts INTEGER DEFAULT 0, updated_at REAL,
    PRIMARY KEY (profile_key, item_id, kind)
);
CREATE TABLE IF NOT EXISTS daily (day TEXT PRIMARY KEY, profiles INTEGER);
-- local-only facts about the crawling account, used to verify nothing of it is
-- written to data/ (package_output refuses to zip if it finds them)
CREATE TABLE IF NOT EXISTS local_secrets (k TEXT PRIMARY KEY, v TEXT);
"""


@dataclass
class Checkpoint:
    profile_key: str
    tab: str
    status: str = "pending"
    friendly_name: str | None = None
    doc_id: str | None = None
    end_cursor: str | None = None
    has_next: int | None = None
    items_seen: int = 0
    stalls: int = 0
    reloads: int = 0
    reason: str | None = None
    started_at: float | None = None
    updated_at: float | None = None


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # profiles -----------------------------------------------------------
    def upsert_profile(self, key: str, **kw) -> None:
        now = time.time()
        row = self.db.execute("SELECT 1 FROM profiles WHERE profile_key=?", (key,)).fetchone()
        if row is None:
            self.db.execute("INSERT INTO profiles (profile_key, started_at, updated_at) VALUES (?,?,?)", (key, now, now))
        if kw:
            cols = ", ".join(f"{k}=?" for k in kw)
            self.db.execute(f"UPDATE profiles SET {cols}, updated_at=? WHERE profile_key=?", (*kw.values(), now, key))
        self.db.commit()

    def get_profile(self, key: str) -> dict | None:
        r = self.db.execute("SELECT * FROM profiles WHERE profile_key=?", (key,)).fetchone()
        return dict(r) if r else None

    def find_profile_by_username(self, username: str) -> dict | None:
        r = self.db.execute("SELECT * FROM profiles WHERE lower(username)=lower(?)", (username,)).fetchone()
        return dict(r) if r else None

    def profiles(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM profiles ORDER BY started_at")]

    # checkpoints --------------------------------------------------------
    def get_checkpoint(self, key: str, tab: str) -> Checkpoint:
        r = self.db.execute("SELECT * FROM checkpoints WHERE profile_key=? AND tab=?", (key, tab)).fetchone()
        return Checkpoint(**dict(r)) if r else Checkpoint(key, tab)

    def save_checkpoint(self, cp: Checkpoint) -> None:
        cp.updated_at = time.time()
        cp.started_at = cp.started_at or cp.updated_at
        d = cp.__dict__
        cols = ", ".join(d)
        qs = ", ".join("?" for _ in d)
        self.db.execute(f"INSERT OR REPLACE INTO checkpoints ({cols}) VALUES ({qs})", tuple(d.values()))
        self.db.commit()

    def checkpoints(self, key: str | None = None) -> list[dict]:
        if key:
            rows = self.db.execute("SELECT * FROM checkpoints WHERE profile_key=? ORDER BY tab", (key,))
        else:
            rows = self.db.execute("SELECT * FROM checkpoints ORDER BY profile_key, tab")
        return [dict(r) for r in rows]

    # seen ids -----------------------------------------------------------
    def add_seen(self, key: str, tab: str, ids: set[str]) -> int:
        """Insert ids; return how many were new."""
        before = self.db.total_changes
        self.db.executemany("INSERT OR IGNORE INTO seen VALUES (?,?,?)", [(key, tab, i) for i in ids])
        self.db.commit()
        return self.db.total_changes - before

    def seen_count(self, key: str, tab: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM seen WHERE profile_key=? AND tab=?", (key, tab)).fetchone()[0]

    # media --------------------------------------------------------------
    def media_get(self, key: str, item_id: str, kind: str) -> dict | None:
        r = self.db.execute("SELECT * FROM media WHERE profile_key=? AND item_id=? AND kind=?", (key, item_id, kind)).fetchone()
        return dict(r) if r else None

    def media_set(self, key: str, item_id: str, kind: str, **kw) -> None:
        now = time.time()
        self.db.execute("INSERT OR IGNORE INTO media (profile_key, item_id, kind, status, updated_at) VALUES (?,?,?,?,?)",
                        (key, item_id, kind, "pending", now))
        if kw:
            cols = ", ".join(f"{k}=?" for k in kw)
            self.db.execute(f"UPDATE media SET {cols}, updated_at=? WHERE profile_key=? AND item_id=? AND kind=?",
                            (*kw.values(), now, key, item_id, kind))
        self.db.commit()

    def media_by_sha(self, key: str, sha: str) -> dict | None:
        r = self.db.execute("SELECT * FROM media WHERE profile_key=? AND sha256=? AND status='done'", (key, sha)).fetchone()
        return dict(r) if r else None

    def media_paths(self, key: str) -> dict[tuple[str, str], str]:
        return {(r["item_id"], r["kind"]): r["local_path"] for r in
                self.db.execute("SELECT item_id, kind, local_path FROM media WHERE profile_key=? AND status='done'", (key,))}

    def media_stats(self, key: str) -> dict:
        rows = self.db.execute("SELECT kind, status, COUNT(*) n, COALESCE(SUM(bytes),0) b FROM media WHERE profile_key=? GROUP BY kind, status", (key,))
        return {f"{r['kind']}:{r['status']}": {"files": r["n"], "bytes": r["b"]} for r in rows}

    # local secrets ----------------------------------------------------------
    def set_secret(self, k: str, v) -> None:
        import json
        self.db.execute("INSERT OR REPLACE INTO local_secrets VALUES (?,?)", (k, json.dumps(v)))
        self.db.commit()

    def get_secret(self, k: str):
        import json
        r = self.db.execute("SELECT v FROM local_secrets WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else None

    # daily cap ------------------------------------------------------------
    def bump_daily(self) -> int:
        day = time.strftime("%Y-%m-%d")
        self.db.execute("INSERT INTO daily VALUES (?,1) ON CONFLICT(day) DO UPDATE SET profiles=profiles+1", (day,))
        self.db.commit()
        return self.daily_count()

    def daily_count(self) -> int:
        r = self.db.execute("SELECT profiles FROM daily WHERE day=?", (time.strftime("%Y-%m-%d"),)).fetchone()
        return r[0] if r else 0
