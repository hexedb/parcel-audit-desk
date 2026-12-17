"""Append-only review decisions over immutable invoice snapshots."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime


class Conflict(Exception):
    pass


def connect(path):
    db = sqlite3.connect(path, timeout=6)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS audits (
          id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
          audit_id TEXT REFERENCES audits(id), line_id TEXT, version INTEGER,
          state TEXT NOT NULL, note TEXT NOT NULL, changed TEXT NOT NULL,
          PRIMARY KEY (audit_id,line_id,version)
        );
    """)
    return db


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def save(path, audit):
    with closing(connect(path)) as db, db:
        db.execute(
            "INSERT OR IGNORE INTO audits VALUES(?,?,?)",
            (audit["id"], now(), json.dumps(audit)),
        )
    return audit["id"]


def load(path, key):
    with closing(connect(path)) as db:
        db.execute("BEGIN")
        raw = db.execute("SELECT payload FROM audits WHERE id=?", (key,)).fetchone()
        if not raw:
            raise KeyError(key)
        audit = json.loads(raw[0])
        events = [
            dict(r)
            for r in db.execute(
                "SELECT line_id,version,state,note,changed FROM events WHERE audit_id=? ORDER BY rowid",
                (key,),
            )
        ]
    latest = {e["line_id"]: e for e in events}
    for row in audit["rows"]:
        row.update(latest.get(row["line_id"], {}))
    audit["events"] = events
    return audit


def decide(path, key, line_id, version, state, note):
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        raw = db.execute("SELECT payload FROM audits WHERE id=?", (key,)).fetchone()
        if not raw:
            raise KeyError(key)
        row = next(
            (r for r in json.loads(raw[0])["rows"] if r["line_id"] == line_id), None
        )
        if not row:
            raise KeyError(line_id)
        if row["delta"] <= 0:
            raise ValueError("Only positive variances can be reviewed")
        latest = (
            db.execute(
                "SELECT max(version) FROM events WHERE audit_id=? AND line_id=?",
                (key, line_id),
            ).fetchone()[0]
            or 0
        )
        if version != latest:
            raise Conflict
        db.execute(
            "INSERT INTO events VALUES(?,?,?,?,?,?)",
            (key, line_id, version + 1, state, note, now()),
        )
