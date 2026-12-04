"""Frozen milestone-1 SQLite fixture, independent of the current memory store.

The schema and receipt shape come from commit 18127f57. This is migration input,
not an alternate implementation or an oracle for current memory behavior.
"""

from contextlib import closing
from dataclasses import asdict
import hashlib
import json
import sqlite3


def legacy_store(root, *, profile, context, record, operation_id):
    def encoded(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    arguments = {"expected_head": 0, "record": record, "adopt": True, "initial": "required"}
    envelope = {"member_id": context.principal, **record}
    revision = hashlib.sha256(encoded(envelope).encode("ascii")).hexdigest()
    envelope["revision"] = revision
    reference = {"record_id": record["record_id"], "revision": revision}
    receipt = {"operation_state": "completed", "committed_head": 1, "record": reference,
               "current": reference, "initial": [{**reference, "requirement": "required"}]}
    operation = {"principal": context.principal, "scope": context.scope, "capability": "memories",
                 "version": 1, "operation_id": operation_id}
    root.mkdir(mode=0o700)
    path = root / "memories.sqlite"
    with closing(sqlite3.connect(path)) as database:
        database.executescript("""
            CREATE TABLE configuration (singleton INTEGER PRIMARY KEY CHECK(singleton=1), value TEXT NOT NULL);
            CREATE TABLE collections (member_id TEXT PRIMARY KEY, head INTEGER NOT NULL,
                current_ref TEXT, initial_refs TEXT NOT NULL);
            CREATE TABLE records (member_id TEXT NOT NULL, record_id TEXT NOT NULL,
                revision TEXT NOT NULL, envelope TEXT NOT NULL, PRIMARY KEY(member_id, record_id));
            CREATE TABLE operations (member_id TEXT NOT NULL, operation_id TEXT NOT NULL,
                arguments_hash TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(member_id, operation_id));
            PRAGMA user_version=1;
        """)
        database.execute("INSERT INTO configuration VALUES (1, ?)", (encoded({
            "format": "reef-synthetic-memories-v1", "scope": context.scope, "profile": asdict(profile)}),))
        database.execute("INSERT INTO records VALUES (?, ?, ?, ?)",
                         (context.principal, record["record_id"], revision, encoded(envelope)))
        database.execute("INSERT INTO collections VALUES (?, 1, ?, ?)",
                         (context.principal, encoded(reference), encoded(receipt["initial"])))
        database.execute("INSERT INTO operations VALUES (?, ?, ?, ?)",
            (context.principal, operation_id, hashlib.sha256(encoded(arguments).encode("ascii")).hexdigest(),
             encoded(receipt)))
        database.commit()
    path.chmod(0o600)
    return {"status": "known", "reason": None, "operation": operation, "result": receipt}
