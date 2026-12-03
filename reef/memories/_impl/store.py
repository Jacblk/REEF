"""Atomic immutable records, first adoption, initial selection and receipts.

All ordinary queries are observational. The bounded first milestone refuses
replacement and withdrawal until context invalidation is implemented with them.
"""

from contextlib import closing, contextmanager
from dataclasses import asdict
import json
from pathlib import Path
import re
import sqlite3
import time

from reef._foundation import canonical, digest, safe_directory
from reef.capabilities import Context
from reef.capabilities.contracts import Outcome, json_copy
from reef.memories.contracts import SyntheticMemoryProfile
from .capability import MemoriesAdapter


FORMAT = "reef-synthetic-memories-v1"
ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")


class MemoryStore:
    @classmethod
    def provision(cls, root, *, profile, scope):
        if not isinstance(profile, SyntheticMemoryProfile):
            raise ValueError("An explicit synthetic memory profile is required")
        Context("profile-validation", scope, "00000000-0000-0000-0000-000000000000")
        root = Path(root).absolute()
        safe_directory(root.parent)
        root.mkdir(mode=0o700)
        path = root / "memories.sqlite"
        with path.open("xb"):
            pass
        path.chmod(0o600)
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA synchronous=EXTRA")
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE configuration (singleton INTEGER PRIMARY KEY CHECK(singleton=1), value TEXT NOT NULL);
                CREATE TABLE collections (member_id TEXT PRIMARY KEY, head INTEGER NOT NULL,
                    current_ref TEXT, initial_refs TEXT NOT NULL);
                CREATE TABLE records (member_id TEXT NOT NULL, record_id TEXT NOT NULL,
                    revision TEXT NOT NULL, envelope TEXT NOT NULL,
                    PRIMARY KEY(member_id, record_id));
                CREATE TABLE operations (member_id TEXT NOT NULL, operation_id TEXT NOT NULL,
                    arguments_hash TEXT NOT NULL, receipt TEXT NOT NULL,
                    PRIMARY KEY(member_id, operation_id));
                PRAGMA user_version=1;
            """)
            db.execute("INSERT INTO configuration VALUES (1, ?)",
                (canonical({"format": FORMAT, "scope": scope, "profile": asdict(profile)}),))
            db.commit()
        return root

    def __init__(self, root, *, authorize, clock=time.time_ns, checkpoint=None):
        if not callable(authorize) or not callable(clock):
            raise ValueError("Trusted current authority and clock are required")
        self.root = safe_directory(root)
        self.path = self.root / "memories.sqlite"
        self.authorize, self.clock = authorize, clock
        self.checkpoint = checkpoint or (lambda event: None)
        with self._connect() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Unknown memory store version")
            self.config = json.loads(db.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()[0])
            if self.config.get("format") != FORMAT:
                raise ValueError("Unknown memory profile")
            self.profile = SyntheticMemoryProfile(**self.config["profile"])

    @contextmanager
    def _connect(self, *, write=False):
        safe_directory(self.root)
        if self.path.is_symlink() or self.path.resolve() != self.path or not self.path.is_file():
            raise ValueError("Memory store is unavailable or redirected")
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=EXTRA")
            # A catalog's head, references and selections belong to one read
            # snapshot even when a different connection commits concurrently.
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def _allowed(self, context, action, arguments, operation_id=None):
        try:
            return (isinstance(context, Context) and ID.fullmatch(context.principal) is not None
                and context.scope == self.config["scope"] and self.clock() < self.profile.expires_ns
                and self.authorize(context, "memories", action, json_copy(arguments), operation_id) is True)
        except Exception:
            return False

    @staticmethod
    def _collection(db, member):
        row = db.execute("SELECT * FROM collections WHERE member_id=?", (member,)).fetchone()
        return {"head": row["head"], "current": json.loads(row["current_ref"]),
                "initial": json.loads(row["initial_refs"])} if row else {"head": 0, "current": None, "initial": []}

    @staticmethod
    def _operation(db, member, operation_id):
        return db.execute("SELECT * FROM operations WHERE member_id=? AND operation_id=?",
                          (member, operation_id)).fetchone()

    @staticmethod
    def _record(record, member):
        if type(record) is not dict or set(record) != {"record_id", "kind", "body", "source"}:
            raise ValueError("Invalid record envelope")
        if (type(record["record_id"]) is not str or ID.fullmatch(record["record_id"]) is None
                or record["kind"] not in ("self_description", "experience")
                or type(record["body"]) is not str or not record["body"].strip()
                or len(record["body"].encode("utf-8")) > 4096):
            raise ValueError("Invalid memory content")
        source = record["source"]
        if (type(source) is not dict or set(source) != {"source_id", "revision", "content_sha256"}
                or type(source["source_id"]) is not str or not source["source_id"].startswith("synthetic:")
                or not 11 <= len(source["source_id"]) <= 128 or not source["source_id"].isprintable()
                or type(source["revision"]) is not str or not source["revision"].strip()
                or len(source["revision"]) > 128 or not source["revision"].isprintable()
                or type(source["content_sha256"]) is not str or HASH.fullmatch(source["content_sha256"]) is None):
            raise ValueError("An exact synthetic source reference is required")
        envelope = {"member_id": member, **record}
        return {**envelope, "revision": digest(envelope)}

    def execute(self, context, action, arguments, operation_id=None):
        try:
            arguments = json_copy(arguments, 16384)
            MemoriesAdapter.commands[action].validate(arguments)
            if action == "commit":
                if type(operation_id) is not str or ID.fullmatch(operation_id) is None:
                    raise ValueError("An original operation ID is required")
                record = self._record(arguments["record"], context.principal)
            elif operation_id is not None:
                raise ValueError("Queries do not accept operation IDs")
        except (ValueError, TypeError, KeyError, AttributeError):
            return Outcome("rejected", reason="invalid_arguments")
        if not self._allowed(context, action, arguments, operation_id):
            return Outcome("rejected", reason="not_authorized")
        if action == "commit":
            return self._commit(context, arguments, operation_id, record)
        with self._connect() as db:
            if not self._allowed(context, action, arguments):
                return Outcome("rejected", reason="not_authorized")
            if action == "catalog":
                state = self._collection(db, context.principal)
                rows = db.execute("SELECT record_id, revision FROM records WHERE member_id=? ORDER BY record_id",
                                  (context.principal,)).fetchall()
                return Outcome("known", {**state, "records": [dict(row) for row in rows]})
            row = db.execute("SELECT envelope FROM records WHERE member_id=? AND record_id=? AND revision=?",
                (context.principal, arguments["record_id"], arguments["revision"])).fetchone()
            return (Outcome("known", {"record": json.loads(row["envelope"])}) if row
                    else Outcome("rejected", reason="record_unavailable"))

    def _commit(self, context, arguments, operation_id, record):
        member, request_hash = context.principal, digest(arguments)
        reference = {"record_id": record["record_id"], "revision": record["revision"]}
        with self._connect(write=True) as db:
            if not self._allowed(context, "commit", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            original = self._operation(db, member, operation_id)
            if original:
                return (Outcome("known", json.loads(original["receipt"]))
                    if original["arguments_hash"] == request_hash else Outcome("rejected", reason="operation_conflict"))
            state = self._collection(db, member)
            if arguments["expected_head"] != state["head"]:
                return Outcome("rejected", reason="stale_head")
            existing = db.execute("SELECT revision FROM records WHERE member_id=? AND record_id=?",
                                  (member, record["record_id"])).fetchone()
            if existing and existing["revision"] != record["revision"]:
                return Outcome("rejected", reason="revision_replacement_unavailable")
            if arguments["adopt"] and state["current"] not in (None, reference):
                return Outcome("rejected", reason="current_replacement_unavailable")
            current = reference if arguments["adopt"] else state["current"]
            initial = state["initial"]
            if arguments["initial"] != "none":
                if current != reference:
                    return Outcome("rejected", reason="initial_requires_adoption")
                selected = [{**reference, "requirement": arguments["initial"]}]
                if initial and initial != selected:
                    return Outcome("rejected", reason="selection_replacement_unavailable")
                initial = selected
            receipt = {"operation_state": "completed", "committed_head": state["head"] + 1,
                       "record": reference, "current": current, "initial": initial}
            encoded_record, encoded_receipt = canonical(record), canonical(receipt)
            record_count = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            operation_count = db.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
            used = db.execute("SELECT COALESCE(SUM(LENGTH(envelope)),0) FROM records").fetchone()[0]
            used += db.execute("SELECT COALESCE(SUM(LENGTH(receipt)),0) FROM operations").fetchone()[0]
            added = len(encoded_receipt) + (len(encoded_record) if not existing else 0)
            if (record_count + (0 if existing else 1) > self.profile.max_records
                    or operation_count + 1 > self.profile.max_operations or used + added > self.profile.max_bytes):
                return Outcome("rejected", reason="memory_capacity_exhausted")
            if not existing:
                db.execute("INSERT INTO records VALUES (?, ?, ?, ?)",
                           (member, record["record_id"], record["revision"], encoded_record))
            db.execute("INSERT OR REPLACE INTO collections VALUES (?, ?, ?, ?)",
                       (member, receipt["committed_head"], canonical(current), canonical(initial)))
            db.execute("INSERT INTO operations VALUES (?, ?, ?, ?)",
                       (member, operation_id, request_hash, encoded_receipt))
            self.checkpoint("memory_before_commit")
            if not self._allowed(context, "commit", arguments, operation_id):
                raise PermissionError("Memory authority changed before commit")
        self.checkpoint("memory_committed")
        return Outcome("known", receipt)

    def lookup(self, context, operation_id):
        if type(operation_id) is not str or ID.fullmatch(operation_id) is None:
            return Outcome("rejected", reason="invalid_operation_id")
        if not self._allowed(context, "lookup", {}, operation_id):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as db:
            original = self._operation(db, context.principal, operation_id)
            return (Outcome("known", json.loads(original["receipt"])) if original
                    else Outcome("unknown", reason="original_operation_unavailable"))

    def operation_complete(self, context, operation_id, result):
        """Compare body-free original evidence without returning or dispatching data."""
        if not isinstance(context, Context) or context.scope != self.config["scope"]:
            return False
        with self._connect() as db:
            original = self._operation(db, context.principal, operation_id)
            return bool(original and json.loads(original["receipt"]) == result
                        and result.get("operation_state") == "completed")
