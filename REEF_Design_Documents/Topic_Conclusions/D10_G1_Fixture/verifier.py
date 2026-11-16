"""Fixture-only observer. Read one committed SQLite view on a separate connection."""

import hashlib
import json
import sqlite3
import time
from contextlib import closing


def digest(data):
    return hashlib.sha256(data).hexdigest()


def observe(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True,
                                 isolation_level=None, timeout=2)) as reader:
        reader.row_factory = sqlite3.Row
        reader.execute("PRAGMA query_only=ON")
        reader.execute("BEGIN")
        state = reader.execute("SELECT * FROM state WHERE singleton=1").fetchone()
        versions = [
            {"version": row["id"], "candidate": row["candidate"],
             "body_sha256": digest(row["body"]), "part_sha256": digest(row["part"]),
             "adoption": bool(row["adopted"])}
            for row in reader.execute("SELECT * FROM versions ORDER BY id")
        ]
        candidates = {
            row["id"]: {
                "sealed": bool(row["sealed"]),
                "body_bytes": len(row["body"]), "part_bytes": len(row["part"]),
                "body_sha256": digest(row["body"]), "part_sha256": digest(row["part"]),
                "receive_correlation": row["receive_correlation"],
                "seal_correlation": row["seal_correlation"],
            }
            for row in reader.execute("SELECT * FROM candidates ORDER BY id")
        }
        receipts = {op: json.loads(value) for op, value in reader.execute(
            "SELECT op,receipt FROM receipts ORDER BY op")}
        refs = dict(reader.execute("SELECT version,attachment FROM refs ORDER BY version"))
        charges = dict(reader.execute("SELECT version,bytes FROM charges ORDER BY version"))
        return {
            "domain": state["domain"], "head": state["head"],
            "held": bool(state["restored"]),
            "window_open": bool(state["window_open"]) and time.monotonic() < state["deadline_monotonic"],
            "write_grant": bool(state["write_grant"]), "query_grant": bool(state["query_grant"]),
            "expiry": state["expires_at"], "versions": versions, "receipts": receipts,
            "candidates": candidates, "reserved": len(candidates),
            "references": len(refs), "ref_by_version": refs,
            "charges": len(charges), "charge_bytes_by_version": charges,
        }
