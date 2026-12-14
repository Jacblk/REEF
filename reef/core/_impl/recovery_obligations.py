"""Check custody obligations against independently verified preserving copies.

Only fingerprints enter the disposable comparison database. Stream claims
from one member at a time, with no in-memory history of every receipt.
"""

from contextlib import closing
from pathlib import Path
import re
import sqlite3
import tempfile

from reef._foundation import digest
from .accounts import identifier
from .control_storage import headroom
from .recovery_io import _write
from .recovery_parts import TABLES, memory_reference


def _source_key(record):
    body = record.get("record")
    source = body.get("source") if type(body) is dict else None
    if source is None and record.get("body_omitted") is True:
        source = record.get("source")
    content_hash = source.get("content_sha256") if type(source) is dict else None
    if (type(source) is not dict or type(source.get("source_id")) is not str or not source["source_id"]
            or type(source.get("revision")) is not str or not source["revision"].strip()
            or type(content_hash) is not str or re.fullmatch(r"[0-9a-f]{64}", content_hash) is None):
        raise ValueError("unreadable")
    return source["source_id"], source["revision"], content_hash


def _required(collection):
    if type(collection) is not dict or type(collection.get("selection")) is not list:
        raise ValueError("Invalid selected memory collection")
    current = collection.get("current")
    refs = {memory_reference(current)} if current else set()
    for item in collection["selection"]:
        if type(item) is not dict or item.get("requirement") not in {"required", "optional"}:
            raise ValueError("Invalid memory selection")
        if item["requirement"] == "required":
            if item.get("mode") == "exact":
                refs.add(memory_reference(item))
            elif item.get("mode") != "current" or current is None:
                raise ValueError("Missing required memory")
    return refs


class _Claims:
    def __init__(self, add, automatic):
        self.add = add
        self.automatic = automatic
        self.required = set()

    def visit(self, table, row):
        if table == "memories.members":
            if self.required:
                raise ValueError("Missing selected revision")
            self.required = _required(row.get("collection"))
        elif table == "memories.records":
            ref = memory_reference(row.get("reference"))
            if ref not in self.required:
                return
            self.required.remove(ref)
            covered = row.get("record", row)
            source = None
            if not (row.get("personal") is True and type(covered) is dict
                    and "source" in covered and covered["source"] is None):
                source = _source_key(row)
            self.add(("memory", row["member_id"], ref, source, "record" in row))
        elif table == "memories.operations":
            op = identifier(row.get("operation_id"))
            arguments, head = row.get("arguments_hash"), row.get("committed_head")
            if (type(arguments) is not str or not re.fullmatch("[0-9a-f]{64}", arguments)
                    or type(head) is not int or head < 1 or row.get("operation_state") != "completed"):
                raise ValueError("Invalid memory operation")
            self.add(("receipt", row["member_id"], op, arguments, head))
        elif self.automatic:
            if table == "members.members":
                self.add(("identity", identifier(row.get("member_id"))))
            elif row.get("operation_id") is not None:
                # Changing the state of the same original is permitted. A
                # different actor, grant or request cannot stand in for it.
                self.add((table, {key: row[key] for key in (
                    "member_id", "actor", "actor_id", "target_id", "caller", "operation_id",
                    "arguments_hash", "request_hash", "fingerprint", "dispatch_id") if key in row}))

    def finish(self, manifest, payload):
        if self.required:
            raise ValueError("Missing selected revision")
        if "parts" in manifest:
            return
        memories = payload["memories"]
        if type(memories) is not dict or type(memories.get("members")) is not list:
            raise ValueError("Missing memory projection")
        if memories.get("format") != "reef-ordinary-memory-recovery-v1":
            if memories["members"] or memories.get("state") not in {"not_enabled", "not_selected"}:
                raise ValueError("Invalid memory projection")
        for member in memories["members"]:
            actor = identifier(member["member_id"])
            self.visit("memories.members", member)
            for key in ("records", "operations"):
                if type(member[key]) is not list:
                    raise ValueError("Missing memory evidence")
                for row in member[key]:
                    self.visit("memories." + key, dict(row, member_id=actor))
            if self.required:
                raise ValueError("Missing selected revision")
        if self.automatic:
            for domain, tables in TABLES.items():
                if domain in ("memories", "configuration"):
                    continue
                block = payload
                for name in domain.split("."):
                    block = block.get(name, {})
                if not isinstance(block, dict) and not block:
                    continue
                for table in tables:
                    for row in block.get(table, []):
                        self.visit(domain + "." + table, row)


def compare(ledger, backup, records, keepers, *, automatic):
    """Return verified scopes, copies with missing coverage, and unreadable copies."""
    try:
        with tempfile.TemporaryDirectory(dir=ledger, prefix=".review-") as temp:
            path = Path(temp) / "claims.sqlite3"
            _write(path, b"")
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    PRAGMA trusted_schema=OFF;
                    PRAGMA journal_mode=OFF;
                    CREATE TABLE claims(point TEXT, token BLOB, PRIMARY KEY(point, token)) WITHOUT ROWID;
                    CREATE TABLE kept(scope TEXT, token BLOB, PRIMARY KEY(scope, token)) WITHOUT ROWID;
                """)
                return _compare(db, ledger, backup, records, keepers, automatic)
    except sqlite3.Error as error:
        raise ValueError("Cannot compare recovery obligations") from error


def _compare(db, ledger, backup, records, keepers, automatic):
    scopes, damaged = {}, []
    for record in records:
        operation = record["operation_id"]

        def remember(key):
            if db.total_changes % 1024 == 0 and headroom(ledger)["admission_closed"]:
                raise OSError("Insufficient custody comparison space")
            db.execute("INSERT OR IGNORE INTO claims VALUES (?,?)", (operation, bytes.fromhex(digest(key))))

        claims = _Claims(remember, automatic)
        try:
            manifest, payload, _, _ = backup._open(operation, record["bundle_digest"], visit=claims.visit)
            claims.finish(manifest, payload)
            scope = record["scope_digest"]
            scopes[operation] = scope
            if operation in keepers:
                db.execute("INSERT OR IGNORE INTO kept SELECT ?,token FROM claims WHERE point=?", (scope, operation))
                db.execute("DELETE FROM claims WHERE point=?", (operation,))
        except (KeyError, TypeError, AttributeError, ValueError):
            damaged.append(operation)
    missing = {operation for operation, scope in scopes.items() if operation not in keepers and
               db.execute("SELECT 1 FROM claims WHERE point=? AND NOT EXISTS "
                          "(SELECT 1 FROM kept WHERE scope=? AND token=claims.token) LIMIT 1",
                          (operation, scope)).fetchone()}
    return scopes, missing, damaged
