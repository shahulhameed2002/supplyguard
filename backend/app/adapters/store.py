"""SQLite storage (async): incidents, step checkpoints and idempotency keys."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    incident_id   TEXT PRIMARY KEY,
    status        TEXT NOT NULL,
    title         TEXT DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    report_json   TEXT,
    state_json    TEXT
);
CREATE TABLE IF NOT EXISTS checkpoints (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id   TEXT NOT NULL,
    step          TEXT NOT NULL,
    saved_at      TEXT NOT NULL,
    state_json    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_incident ON checkpoints(incident_id, id);
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key           TEXT PRIMARY KEY,
    body_hash     TEXT NOT NULL,
    incident_id   TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.db: Optional[aiosqlite.Connection] = None

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self.db.executescript(SCHEMA)
        await self.db.commit()

    async def close(self) -> None:
        if self.db:
            await self.db.close()
            self.db = None

    async def ping(self) -> bool:
        try:
            await (await self.db.execute("SELECT 1")).fetchone()
            return True
        except Exception:
            return False

    # ---------------------------------------------------------------- idempotency
    async def claim_key(self, key: str, body_hash: str, incident_id: str) -> Optional[dict]:
        """Try to reserve a key. Returns None if reserved now, else the existing row."""
        cur = await self.db.execute(
            "INSERT OR IGNORE INTO idempotency_keys(key, body_hash, incident_id, created_at) VALUES (?,?,?,?)",
            (key, body_hash, incident_id, now_iso()))
        await self.db.commit()
        if cur.rowcount == 1:
            return None
        row = await (await self.db.execute("SELECT * FROM idempotency_keys WHERE key=?", (key,))).fetchone()
        return dict(row) if row else None

    async def release_key(self, key: str) -> None:
        await self.db.execute("DELETE FROM idempotency_keys WHERE key=?", (key,))
        await self.db.commit()

    # ---------------------------------------------------------------- incidents
    async def create_incident(self, incident_id: str, title: str, state_json: str) -> None:
        ts = now_iso()
        await self.db.execute(
            "INSERT INTO incidents(incident_id, status, title, created_at, updated_at, report_json, state_json) "
            "VALUES (?,?,?,?,?,?,?)", (incident_id, "PROCESSING", title, ts, ts, None, state_json))
        await self.db.commit()

    async def save_incident(self, incident_id: str, status: str, report_json: str, state_json: str) -> None:
        await self.db.execute(
            "UPDATE incidents SET status=?, report_json=?, state_json=?, updated_at=? WHERE incident_id=?",
            (status, report_json, state_json, now_iso(), incident_id))
        await self.db.commit()

    async def get_incident(self, incident_id: str) -> Optional[dict]:
        row = await (await self.db.execute("SELECT * FROM incidents WHERE incident_id=?", (incident_id,))).fetchone()
        return dict(row) if row else None

    async def list_incidents(self, limit: int = 200) -> list[dict]:
        rows = await (await self.db.execute(
            "SELECT incident_id, status, title, created_at, updated_at, report_json FROM incidents "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))).fetchall()
        return [dict(r) for r in rows]

    async def set_status_if(self, incident_id: str, expected: str, new: str) -> bool:
        """Atomic status change (used by approve so two approvals cannot both resume)."""
        cur = await self.db.execute(
            "UPDATE incidents SET status=?, updated_at=? WHERE incident_id=? AND status=?",
            (new, now_iso(), incident_id, expected))
        await self.db.commit()
        return cur.rowcount == 1

    # ---------------------------------------------------------------- checkpoints
    async def checkpoint(self, incident_id: str, step: str, state_json: str) -> None:
        await self.db.execute(
            "INSERT INTO checkpoints(incident_id, step, saved_at, state_json) VALUES (?,?,?,?)",
            (incident_id, step, now_iso(), state_json))
        await self.db.commit()

    async def latest_checkpoint(self, incident_id: str) -> Optional[dict]:
        row = await (await self.db.execute(
            "SELECT * FROM checkpoints WHERE incident_id=? ORDER BY id DESC LIMIT 1", (incident_id,))).fetchone()
        return dict(row) if row else None

    async def trace(self, incident_id: str) -> list[dict]:
        rows = await (await self.db.execute(
            "SELECT step, saved_at FROM checkpoints WHERE incident_id=? ORDER BY id", (incident_id,))).fetchall()
        return [dict(r) for r in rows]


def dumps(obj) -> str:
    return json.dumps(obj, default=str)
