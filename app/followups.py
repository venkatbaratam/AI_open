"""One durable chat reminder, then a private Ops queue for unanswered openings."""

import asyncio
import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

from app.config import setting
from app.languages import render


def setup(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS followups (
            cid TEXT PRIMARY KEY REFERENCES conversations(id),
            opened_at REAL NOT NULL, reminded_at REAL, reminder TEXT,
            handed_off_at REAL, replied_at REAL
        );
        CREATE TABLE IF NOT EXISTS ops_replies (
            id INTEGER PRIMARY KEY, cid TEXT NOT NULL REFERENCES conversations(id),
            received_at REAL NOT NULL, text TEXT NOT NULL
        );
        CREATE VIEW IF NOT EXISTS ops_queue AS
            SELECT c.scope, c.id AS cid, c.awb, c.ndr_id, f.handed_off_at
            FROM conversations c JOIN followups f ON c.id = f.cid
            WHERE json_extract(c.state, '$.stage') = 'ops';
    """)


def opened(db: sqlite3.Connection, cid: str) -> None:
    db.execute("INSERT INTO followups (cid, opened_at) VALUES (?, ?)", (cid, time()))


def received(db: sqlite3.Connection, cid: str, text: str, *, for_ops: bool) -> None:
    now = time()
    db.execute("UPDATE followups SET replied_at=? WHERE cid=? AND replied_at IS NULL", (now, cid))
    if for_ops:
        db.execute("INSERT INTO ops_replies (cid, received_at, text) VALUES (?, ?, ?)",
                   (cid, now, text))


def reminder(path: Path, scope: str, cid: str) -> str | None:
    """One stable chat item. Polling never generates a message or advances a timer."""
    with closing(sqlite3.connect(path)) as db:
        row = db.execute("""
            SELECT f.reminder FROM followups f JOIN conversations c ON c.id=f.cid
            WHERE c.scope=? AND f.cid=? AND f.replied_at IS NULL
        """, (scope, cid)).fetchone()
    return row[0] if row else None


def advance(path: Path, remind_after: int, handoff_after: int) -> None:
    """Process due conversations atomically with respect to inbound messages."""
    if not path.is_file():
        return
    with closing(sqlite3.connect(path)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='followups'").fetchone():
            return
        db.execute("BEGIN IMMEDIATE")
        now = time()
        rows = db.execute("""
            SELECT f.cid, f.reminded_at, json_extract(c.state, '$.language')
            FROM followups f JOIN conversations c ON c.id=f.cid
            WHERE f.replied_at IS NULL AND f.handed_off_at IS NULL
              AND json_extract(c.state, '$.stage') = 'collecting'
              AND ((f.reminded_at IS NULL AND f.opened_at <= ?) OR f.reminded_at <= ?)
        """, (now - remind_after, now - handoff_after)).fetchall()
        for cid, reminded_at, language in rows:
            if reminded_at is None:
                db.execute("UPDATE followups SET reminded_at=?, reminder=? WHERE cid=?",
                           (now, render(language, "reminder"), cid))
            else:
                db.execute("UPDATE followups SET handed_off_at=? WHERE cid=?", (now, cid))
                db.execute("UPDATE conversations SET state=json_set(state,'$.stage','ops') WHERE id=?",
                           (cid,))


def delays() -> tuple[int, int]:
    remind = int(setting("REMINDER_MINUTES", "30"))
    handoff = int(setting("HANDOFF_MINUTES", "30"))
    if min(remind, handoff) <= 0:
        raise ValueError("Reminder and handoff intervals must be positive minutes")
    return remind * 60, handoff * 60


async def run(path: Path, remind_after: int, handoff_after: int) -> None:
    while True:
        try:
            await asyncio.to_thread(advance, path, remind_after, handoff_after)
        except sqlite3.Error:
            logging.getLogger(__name__).warning("Follow-up check failed. Retrying on the next tick.")
        await asyncio.sleep(10)
