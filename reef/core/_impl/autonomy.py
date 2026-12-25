"""Member wake rules and metadata-only autonomous opportunities.

The caller authenticates the member and supplies authoritative source metadata.
This module never calls a model, selects resources, or reads conversation bodies.
"""

from contextlib import contextmanager
import json
import os
import re
import shutil
import sqlite3
import stat
import threading
import time

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout
from reef.capabilities.contracts import CommandSpec, Field, Outcome
from .control_storage import RESERVE, headroom


_ID = re.compile(r"[0-9a-f]{32}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,192}\Z")
_KINDS = frozenset({"message", "invitation", "resource"})
_TERMINAL = frozenset({"ended", "refused"})
_DEFAULT = {"wake_on": [], "not_before_ns": 0, "wake_at_ns": None}
_MAX_NS = 9_223_372_036_854_775_807


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _identifier(value):
    if type(value) is not str or not _ID.fullmatch(value):
        raise ValueError("A stable autonomous activity identity is required")
    return value


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= _MAX_NS


def _private(path, *, directory=False):
    observed = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(observed.st_mode) or (not directory and observed.st_nlink != 1):
        raise PermissionError("Redirected autonomy storage")
    if os.name == "posix" and (observed.st_uid != os.geteuid() or observed.st_mode & 0o077):
        raise PermissionError("Autonomy storage must be owner-private")


def _timer(member, version):
    return {"kind": "timer", "source_id": member, "version": str(version),
            "sequence": version, "expires_ns": None}


def _operation(member, version, source):
    return digest({"member": member, "policy": version, "source": source})[:32]


def configuration_response(row):
    """Rebuild a compact receipt from immutable columns, never the current policy."""
    value = json.loads(row["response"])
    if "status" in value:
        return value
    if "reason" in value:
        return _reply("rejected", reason=value["reason"])
    return _reply("known", {"member_id": row["member_id"], "operation_id": row["operation_id"],
        "version": row["policy_version"] + 1, "policy": value["policy"], "adopted_at_ns": row["created_ns"]})


def _compact_configuration(response):
    if response["status"] == "rejected":
        return canonical({"reason": response["reason"]})
    return canonical({"policy": response["result"]["policy"]})


_SOURCE_KEYS = ("kind", "source_id", "version", "sequence", "expires_ns", "conversation_id", "membership_id")


def attempt_source(row):
    source = json.loads(row["source"])
    if type(source) is list:
        source = {key: value for key, value in zip(_SOURCE_KEYS, source, strict=True)
                  if value is not None or key == "expires_ns"}
        if digest(source) != row["fingerprint"]:
            raise ValueError("Autonomy source fingerprint mismatch")
    return source


class AutonomyStore:
    """One transaction orders rules, coalescing, original claims and fences.

    Three source watermarks per member survive expiry and consumption. Original
    operations survive compaction. Reads do not schedule model activity.
    """

    def __init__(self, root, *, clock=time.time_ns, max_members=None,
                 headroom_bytes=RESERVE, disk_free=None, fresh_id=None):
        self.root = safe_directory(root)
        if not callable(clock):
            raise ValueError("An autonomy clock is required")
        if fresh_id is not None and not callable(fresh_id):
            raise ValueError("Invalid autonomous operation ID issuer")
        self._fresh_id = fresh_id
        if (max_members is not None and not _integer(max_members, 1)) or not _integer(headroom_bytes):
            raise ValueError("Invalid autonomy capacity")
        self.clock, self.max_members = clock, max_members
        self.headroom_bytes = headroom_bytes
        self.disk_free = disk_free or (lambda: shutil.disk_usage(self.root).free)
        self._local = threading.local()
        folder = self.root / "autonomy"
        folder.mkdir(mode=0o700, exist_ok=True)
        safe_directory(folder)
        _private(folder, directory=True)
        self.path = folder / "opportunities.sqlite3"
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self._database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS settings (value TEXT NOT NULL)")
            settings = canonical({"version": 3, "max_members": max_members, "headroom_bytes": headroom_bytes})
            previous = canonical({"version": 2, "max_members": max_members or 4096, "headroom_bytes": headroom_bytes})
            legacy = canonical({"version": 1, "max_members": max_members or 4096, "max_receipts": 65536,
                                "physical_bytes": 32 * 1024**2, "headroom_bytes": headroom_bytes})
            old = db.execute("SELECT value FROM settings").fetchone()
            if old is None:
                db.execute("INSERT INTO settings VALUES (?)", (settings,))
            elif old[0] in (legacy, previous):
                db.execute("UPDATE settings SET value=?", (settings,))
            elif old[0] != settings:
                raise ValueError("Autonomy custody settings differ from their original store")
            db.execute("""CREATE TABLE IF NOT EXISTS policies (
                member_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                policy TEXT NOT NULL, adopted_ns INTEGER NOT NULL, updated_ns INTEGER NOT NULL,
                reason TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS streams (
                member_id TEXT NOT NULL, kind TEXT NOT NULL, watermark INTEGER NOT NULL,
                source TEXT, last_version TEXT NOT NULL, PRIMARY KEY(member_id,kind))""")
            if "ready_ns" not in {row["name"] for row in db.execute("PRAGMA table_info(streams)")}:
                db.execute("ALTER TABLE streams ADD COLUMN ready_ns INTEGER")
                db.execute("UPDATE streams SET ready_ns=? WHERE source IS NOT NULL", (self.clock(),))
            db.execute("""CREATE TABLE IF NOT EXISTS operations (
                operation_id TEXT PRIMARY KEY, member_id TEXT NOT NULL, kind TEXT NOT NULL,
                fingerprint TEXT NOT NULL, policy_version INTEGER NOT NULL,
                source TEXT, response TEXT, state TEXT NOT NULL, reason TEXT,
                created_ns INTEGER NOT NULL, updated_ns INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS member_operations ON operations(member_id,kind,state)")
            db.execute("CREATE INDEX IF NOT EXISTS attempt_identity ON operations(member_id,policy_version,fingerprint) "
                       "WHERE kind='attempt'")
            db.execute("CREATE INDEX IF NOT EXISTS open_attempts ON operations(member_id,created_ns) "
                       "WHERE kind='attempt' AND state NOT IN ('ended','refused')")
            db.execute("""CREATE INDEX IF NOT EXISTS detailed_operations ON operations(updated_ns)
                WHERE state IN ('ended','refused') AND
                (substr(source,1,1)='{' OR instr(response,'"status":')>0)""")

    @contextmanager
    def _database(self, *, snapshot=False):
        current = getattr(self._local, "database", None)
        if current is not None:
            yield current
            return
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db = sqlite3.connect(self.path, timeout=sqlite_busy_timeout(10), isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            if not snapshot:
                db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN" if snapshot else "BEGIN IMMEDIATE")
            self._local.database = db
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            self._local.database = None
            db.close()

    @contextmanager
    def admission(self, member_id):
        """Hold after memory/conversation locks and before resource admission.

        No I/O to a provider or another store belongs inside this transaction.
        Source authority remains the caller's responsibility.
        """
        _identifier(member_id)
        with self._database():
            yield

    def _capacity(self, db, member):
        if headroom(self.path, disk_free=self.disk_free, reserve=self.headroom_bytes)["admission_closed"]:
            return "storage_headroom"
        db.execute("UPDATE policies SET reason=NULL,updated_ns=? WHERE member_id=? "
                   "AND reason IN ('storage_headroom','storage_capacity','control_capacity')", (self.clock(), member))
        return None

    def compact(self):
        """Migrate old configurations and pack only final source records in small batches."""
        if headroom(self.path, disk_free=self.disk_free, reserve=self.headroom_bytes)["admission_closed"]:
            return
        with self._database() as db:
            rows = db.execute("""SELECT * FROM operations WHERE state IN ('ended','refused')
                AND (substr(source,1,1)='{' OR instr(response,'"status":')>0) ORDER BY updated_ns LIMIT 128""").fetchall()
            for row in rows:
                if row["kind"] == "configure":
                    db.execute("UPDATE operations SET response=? WHERE operation_id=?",
                               (_compact_configuration(configuration_response(row)), row["operation_id"]))
                else:
                    source = attempt_source(row)
                    db.execute("UPDATE operations SET source=? WHERE operation_id=?",
                               (canonical([source.get(key) for key in _SOURCE_KEYS]), row["operation_id"]))

    def _ensure_member(self, db, member_id):
        row = db.execute("SELECT * FROM policies WHERE member_id=?", (member_id,)).fetchone()
        if row is not None:
            return row
        if self.max_members is not None and db.execute("SELECT count(*) FROM policies").fetchone()[0] >= self.max_members:
            return None
        now = self.clock()
        db.execute("INSERT INTO policies VALUES (?,0,?,?,?,NULL)",
                   (member_id, canonical(_DEFAULT), now, now))
        return db.execute("SELECT * FROM policies WHERE member_id=?", (member_id,)).fetchone()

    def _policy(self, value):
        if type(value) is not dict or set(value) != set(_DEFAULT):
            raise ValueError("An exact wake policy is required")
        wake_on = value["wake_on"]
        if (type(wake_on) is not list or len(wake_on) > 3
                or any(type(item) is not str or item not in _KINDS for item in wake_on)
                or len(set(wake_on)) != len(wake_on)
                or not _integer(value["not_before_ns"])
                or (value["wake_at_ns"] is not None and not _integer(value["wake_at_ns"], 1))):
            raise ValueError("Invalid wake policy")
        return {**value, "wake_on": sorted(wake_on)}

    @staticmethod
    def _prior_attempt(db, member, version, source):
        # Issued IDs may change with resource ledger generations. The policy
        # and exact source still identify the original one-shot opportunity.
        return db.execute("SELECT state FROM operations WHERE member_id=? AND kind='attempt' "
                          "AND policy_version=? AND fingerprint=? LIMIT 1",
                          (member, version, digest(source))).fetchone()

    def read(self, member_id):
        _identifier(member_id)
        with self._database(snapshot=True) as db:
            row = db.execute("SELECT * FROM policies WHERE member_id=?", (member_id,)).fetchone()
            if row is None:
                return _reply("known", {"member_id": member_id, "policy": {**_DEFAULT, "wake_on": []},
                    "version": 0, "adopted_at_ns": None, "state": "resting", "next_at_ns": None,
                    "reason": None, "operation_id": None, "updated_at_ns": None})
            policy = json.loads(row["policy"])
            # Writers retire invalid candidates. An observation filters those
            # same candidates without consuming a source or claiming work.
            attempts = db.execute("SELECT * FROM operations WHERE member_id=? AND kind='attempt' "
                "AND state NOT IN ('ended','refused') ORDER BY created_ns", (member_id,))
            active = next((item for item in attempts if item["state"] != "pending" or self._valid(db, item)), None)
            state = "resting" if active is None else ("ready" if active["state"] == "pending" else active["state"])
            reason = row["reason"] if active is None else active["reason"]
            if row["reason"] and (active is None or active["state"] == "pending"):
                reason = row["reason"]
                state = "blocked"
            next_at = policy["wake_at_ns"]
            if next_at is not None:
                next_at = max(next_at, policy["not_before_ns"])
                timer = self._prior_attempt(db, member_id, row["version"], _timer(member_id, row["version"]))
                if timer is not None and timer[0] != "pending":
                    next_at = None
            return _reply("known", {"member_id": member_id, "policy": policy, "version": row["version"],
                "adopted_at_ns": row["adopted_ns"], "state": state, "next_at_ns": next_at,
                "reason": reason, "operation_id": None if active is None else active["operation_id"],
                "updated_at_ns": row["updated_ns"] if active is None else max(row["updated_ns"], active["updated_ns"])})

    def block(self, member_id, reason):
        """Expose an objective wait without consuming or replacing an opportunity."""
        _identifier(member_id)
        if reason is not None and (type(reason) is not str or not re.fullmatch(r"[a-z0-9_]{1,100}", reason)):
            raise ValueError("A bounded objective reason is required")
        with self._database() as db:
            db.execute("UPDATE policies SET reason=?,updated_ns=? WHERE member_id=? AND reason IS NOT ?",
                       (reason, self.clock(), member_id, reason))
            return self.read(member_id)

    def purge_member(self, member_id):
        """Drop wake choices and pending opportunities after a durable departure seal."""
        _identifier(member_id)
        with self._database() as db:
            for table in ("operations", "streams", "policies"):
                db.execute(f"DELETE FROM {table} WHERE member_id=?", (member_id,))

    def configured_members(self):
        with self._database(snapshot=True) as db:
            return [row[0] for row in db.execute("SELECT member_id FROM policies WHERE version>0 ORDER BY member_id")]

    def configure(self, member_id, policy, expected_version, operation_id):
        _identifier(member_id)
        _identifier(operation_id)
        policy = self._policy(policy)
        if not _integer(expected_version):
            raise ValueError("An expected policy version is required")
        fingerprint = digest({"policy": policy, "expected_version": expected_version})
        with self._database() as db:
            old = db.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
            if old is not None:
                if old["member_id"] != member_id or old["kind"] != "configure" or old["fingerprint"] != fingerprint:
                    return _reply("rejected", reason="operation_conflict")
                return configuration_response(old)
            reason = self._capacity(db, member_id)
            if reason:
                self.block(member_id, reason)
                return _reply("rejected", reason=reason)
            row = self._ensure_member(db, member_id)
            if row is None:
                return _reply("rejected", reason="member_capacity")
            now = self.clock()
            if row["version"] != expected_version:
                result = _reply("rejected", reason="policy_version_conflict")
            else:
                version = expected_version + 1
                db.execute("UPDATE policies SET version=?,policy=?,adopted_ns=?,updated_ns=?,reason=NULL WHERE member_id=?",
                           (version, canonical(policy), now, now, member_id))
                db.execute("UPDATE streams SET source=NULL,ready_ns=NULL WHERE member_id=?", (member_id,))
                # A resource wake reacts to a change since the first sample
                # under this rule. Other streams retain their deduplication IDs.
                db.execute("DELETE FROM streams WHERE member_id=? AND kind='resource'", (member_id,))
                db.execute("UPDATE operations SET state='refused',reason='policy_changed',updated_ns=? "
                           "WHERE member_id=? AND kind='attempt' AND state='pending'", (now, member_id))
                result = _reply("known", {"member_id": member_id, "operation_id": operation_id,
                    "policy": policy, "version": version, "adopted_at_ns": now})
            db.execute("INSERT INTO operations VALUES (?,?, 'configure',?,?,NULL,?,'ended',NULL,?,?)",
                       (operation_id, member_id, fingerprint, expected_version, _compact_configuration(result), now, now))
            return result

    def invitation_watermark(self):
        """Lift a migrated invitation stream above previously consumed, deleted rows."""
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=sqlite_busy_timeout(5))
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            return db.execute("SELECT coalesce(max(watermark),0) FROM streams WHERE kind='invitation'").fetchone()[0]
        finally:
            db.close()

    def _event(self, value):
        fields = {"kind", "source_id", "version", "expires_ns", "sequence"}
        if type(value) is not dict or not fields <= set(value) or set(value) - fields - {"conversation_id", "membership_id"}:
            raise ValueError("Exact source metadata is required")
        if (type(value["kind"]) is not str or value["kind"] not in _KINDS or not _integer(value["sequence"], 1)
                or not _integer(value["expires_ns"], 1)
                or any(type(value[key]) is not str or not _TOKEN.fullmatch(value[key])
                       for key in ("source_id", "version"))):
            raise ValueError("Invalid opportunity metadata")
        for key in ("conversation_id", "membership_id"):
            if key in value:
                _identifier(value[key])
        return dict(value)

    def observe(self, member_id, events, *, expected_version=None):
        _identifier(member_id)
        if type(events) is not list or len(events) > 128:
            raise ValueError("A bounded source batch is required")
        events = [self._event(event) for event in events]
        with self._database() as db:
            reason = self._capacity(db, member_id)
            if reason:
                self.block(member_id, reason)
                return _reply("rejected", reason=reason)
            policy = self._ensure_member(db, member_id)
            if policy is None:
                return _reply("rejected", reason="member_capacity")
            if expected_version is not None and policy["version"] != expected_version:
                return _reply("rejected", reason="policy_version_conflict")
            changed = 0
            for event in sorted(events, key=lambda item: item["sequence"]):
                old = db.execute("SELECT * FROM streams WHERE member_id=? AND kind=?",
                                 (member_id, event["kind"])).fetchone()
                if old is not None and event["sequence"] <= old["watermark"]:
                    continue
                source = canonical(event) if event["expires_ns"] > self.clock() else None
                if event["kind"] == "resource":
                    if old is None:
                        source = None
                    elif old["last_version"] == event["version"]:
                        source = old["source"]
                # A newer sample replaces the payload of a live signal, not its place in line.
                now = self.clock()
                pending = old is not None and old["source"] and json.loads(old["source"])["expires_ns"] > now
                ready = old["ready_ns"] if pending else now
                db.execute("INSERT INTO streams VALUES (?,?,?,?,?,?) ON CONFLICT(member_id,kind) DO UPDATE "
                           "SET watermark=excluded.watermark,source=excluded.source,last_version=excluded.last_version,"
                           "ready_ns=excluded.ready_ns",
                           (member_id, event["kind"], event["sequence"], source, event["version"],
                            ready if source else None))
                changed += 1
            return _reply("known", {"observed": changed})

    def _attempt(self, row, *, claimed=False):
        return {"member_id": row["member_id"], "candidate_id": row["operation_id"],
                "operation_id": row["operation_id"], "policy_version": row["policy_version"],
                "source": attempt_source(row), "state": row["state"],
                "reason": row["reason"], "claimed": claimed,
                "created_at_ns": row["created_ns"], "updated_at_ns": row["updated_ns"]}

    def candidates(self):
        with self._database() as db:
            candidates = []
            for row in db.execute("SELECT * FROM policies WHERE version>0 ORDER BY member_id").fetchall():
                member = row["member_id"]
                reason = self._capacity(db, member)
                if reason:
                    self.block(member, reason)
                    continue
                self._refresh_pending(db, member)
                active = db.execute("SELECT * FROM operations WHERE member_id=? AND kind='attempt' "
                    "AND state NOT IN ('ended','refused') ORDER BY created_ns LIMIT 1", (member,)).fetchone()
                if active is not None:
                    if active["state"] == "pending":
                        candidates.append(self._attempt(active))
                    continue
                policy = json.loads(row["policy"])
                now = self.clock()
                if now < policy["not_before_ns"]:
                    continue
                sources = []
                for ready, raw in db.execute(
                        "SELECT ready_ns,source FROM streams WHERE member_id=? AND source IS NOT NULL", (member,)):
                    event = json.loads(raw)
                    if event["kind"] in policy["wake_on"] and event["expires_ns"] > now:
                        sources.append((ready, event))
                if policy["wake_at_ns"] is not None and policy["wake_at_ns"] <= now:
                    sources.append((policy["wake_at_ns"], _timer(member, row["version"])))
                for _, source in sorted(sources, key=lambda item: (item[0], item[1]["kind"] != "timer",
                                                                   item[1]["sequence"], item[1]["kind"])):
                    if self._prior_attempt(db, member, row["version"], source) is not None:
                        continue
                    operation = _operation(member, row["version"], source)
                    if self._fresh_id is not None:
                        operation = _identifier(self._fresh_id(operation))
                    if db.execute("SELECT 1 FROM operations WHERE operation_id=?", (operation,)).fetchone():
                        continue
                    db.execute("INSERT INTO operations VALUES (?,?,'attempt',?,?,?,NULL,'pending',NULL,?,?)",
                               (operation, member, digest(source), row["version"], canonical(source), now, now))
                    active = db.execute("SELECT * FROM operations WHERE operation_id=?", (operation,)).fetchone()
                    candidates.append(self._attempt(active))
                    break
            return _reply("known", {"candidates": candidates})

    def lookup(self, member_id, operation_id):
        _identifier(member_id)
        _identifier(operation_id)
        with self._database(snapshot=True) as db:
            row = db.execute("SELECT * FROM operations WHERE operation_id=? AND member_id=?",
                             (operation_id, member_id)).fetchone()
            if row is None:
                return _reply("unknown", reason="operation_not_found")
            if row["kind"] == "configure":
                result = configuration_response(row)
                if result["status"] == "rejected":
                    return _reply("known", {"member_id": member_id, "operation_id": operation_id,
                        "state": "refused", "reason": result["reason"]})
                return result
            return _reply("known", self._attempt(row))

    def _valid(self, db, row):
        if row is None or row["kind"] != "attempt" or row["state"] not in {"pending", "claimed", "admitted"}:
            return False
        source = json.loads(row["source"])
        if source["expires_ns"] is not None and source["expires_ns"] <= self.clock():
            return False
        if row["state"] == "admitted":
            return True
        policy = db.execute("SELECT * FROM policies WHERE member_id=?", (row["member_id"],)).fetchone()
        if policy is None or policy["version"] != row["policy_version"]:
            return False
        if row["state"] == "pending" and source["kind"] != "timer":
            current = db.execute("SELECT source FROM streams WHERE member_id=? AND kind=?",
                                 (row["member_id"], source["kind"])).fetchone()
            if current is None or current[0] != row["source"]:
                return False
        return self.clock() >= json.loads(policy["policy"])["not_before_ns"]

    def _refresh_pending(self, db, member_id):
        for row in db.execute("SELECT * FROM operations WHERE member_id=? AND kind='attempt' AND state='pending'",
                              (member_id,)).fetchall():
            if not self._valid(db, row):
                self._consume(db, row)
                db.execute("UPDATE operations SET state='refused',reason='candidate_invalid',updated_ns=? "
                           "WHERE operation_id=?", (self.clock(), row["operation_id"]))

    def valid(self, member_id, operation_id):
        _identifier(member_id)
        _identifier(operation_id)
        with self._database(snapshot=True) as db:
            row = db.execute("SELECT * FROM operations WHERE operation_id=? AND member_id=?",
                             (operation_id, member_id)).fetchone()
            return self._valid(db, row)

    def _consume(self, db, row):
        source = json.loads(row["source"])
        if source["kind"] != "timer":
            db.execute("UPDATE streams SET source=NULL,ready_ns=NULL WHERE member_id=? AND kind=? AND source=?",
                       (row["member_id"], source["kind"], row["source"]))

    def claim(self, member_id, candidate_id):
        _identifier(member_id)
        _identifier(candidate_id)
        with self._database() as db:
            row = db.execute("SELECT * FROM operations WHERE operation_id=? AND member_id=? AND kind='attempt'",
                             (candidate_id, member_id)).fetchone()
            if row is None:
                return _reply("unknown", reason="operation_not_found")
            if row["state"] == "pending" and self._capacity(db, member_id):
                self.block(member_id, "storage_headroom")
                return _reply("known", self._attempt(row))
            claimed = row["state"] == "pending" and self._valid(db, row)
            if row["state"] == "pending":
                state, reason = ("claimed", None) if claimed else ("refused", "candidate_invalid")
                db.execute("UPDATE operations SET state=?,reason=?,updated_ns=? WHERE operation_id=?",
                           (state, reason, self.clock(), candidate_id))
                self._consume(db, row)
                row = db.execute("SELECT * FROM operations WHERE operation_id=?", (candidate_id,)).fetchone()
            return _reply("known", self._attempt(row, claimed=claimed))

    def reconcile(self, member_id, operation_id, state, reason=None):
        """Record original activity evidence, never authorize a replacement.

        The trusted caller establishes the evidence for a terminal observation.
        An uncertain operation cannot return to admission through this method.
        """
        _identifier(member_id)
        _identifier(operation_id)
        if state not in {"admitted", "held", "unknown", "ended", "refused"}:
            raise ValueError("Invalid autonomous activity observation")
        if reason is not None and (type(reason) is not str or not re.fullmatch(r"[a-z0-9_]{1,100}", reason)):
            raise ValueError("A bounded objective reason is required")
        with self._database() as db:
            row = db.execute("SELECT * FROM operations WHERE operation_id=? AND member_id=? AND kind='attempt'",
                             (operation_id, member_id)).fetchone()
            if row is None:
                return _reply("unknown", reason="operation_not_found")
            allowed = row["state"] not in _TERMINAL
            if state == "admitted" and row["state"] not in {"claimed", "admitted"}:
                allowed = False
            if row["state"] == "unknown" and state not in {"unknown", "ended"}:
                allowed = False
            if allowed:
                self._consume(db, row)
                db.execute("UPDATE operations SET state=?,reason=?,updated_ns=? WHERE operation_id=?",
                           (state, reason, self.clock(), operation_id))
                row = db.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
            return _reply("known", self._attempt(row))

    def recover(self):
        with self._database() as db:
            changed = db.execute("UPDATE operations SET state='unknown',reason='restart_reconciliation',updated_ns=? "
                "WHERE kind='attempt' AND state IN ('claimed','admitted','held')", (self.clock(),)).rowcount
            return _reply("known", {"recovered": changed})

    def resume(self, member_id, operation_id):
        """Record explicit operator resume after Core's original resource resume.

        This is not a member capability or scheduler action. Core must reconcile
        original effects and recheck source/stop fences before any dispatch.
        """
        _identifier(member_id)
        _identifier(operation_id)
        with self._database() as db:
            row = db.execute("SELECT * FROM operations WHERE operation_id=? AND member_id=? AND kind='attempt'",
                             (operation_id, member_id)).fetchone()
            if row is None:
                return _reply("unknown", reason="operation_not_found")
            if row["state"] in {"held", "unknown"}:
                source = json.loads(row["source"])
                if source["expires_ns"] is not None and source["expires_ns"] <= self.clock():
                    return _reply("rejected", self._attempt(row), "autonomous_source_expired")
                db.execute("UPDATE operations SET state='admitted',reason=NULL,updated_ns=? WHERE operation_id=?",
                           (self.clock(), operation_id))
                row = db.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
            return _reply("known", self._attempt(row))


class AutonomyAdapter:
    """A member can change only its own future wake policy, never another's."""

    name, version = "autonomy", 1
    commands = {
        "read": CommandSpec("Read your wake policy, activity state and one-time Core startup invitation.", {}),
        "configure": CommandSpec(
            "Set your future wake rules: policy has wake_on (message, invitation, resource), "
            "not_before_ns (Unix nanoseconds, zero for no delay), and wake_at_ns "
            "(one-shot Unix nanoseconds or null). Empty wake_on and null wake_at_ns "
            "mean indefinite rest. New rules do not replay old events or stop this activity. "
            "Private messages and explicit group mentions from humans or members wake directly.",
            {"policy": Field(dict, max_length=3),
             "expected_version": Field(int, minimum=0, maximum=_MAX_NS - 1)},
            mutating=True, effects=("wake_policy",)),
    }

    def __init__(self, context, core):
        self.context, self.core = context, core

    def execute(self, action, arguments, operation_id):
        if action not in self.commands:
            return Outcome("rejected", reason="unknown_command")
        self.commands[action].validate(arguments)
        member = self.context.principal
        if not self.core._member_available(member):
            return Outcome("rejected", reason="member_unavailable")
        if action == "read":
            value = self.core.autonomy_status(member)
            value["result"]["startup_wake"] = self.core.startup_wake(member)
        else:
            value = self.core._autonomy.configure(member, arguments["policy"],
                                                 arguments["expected_version"], operation_id)
        return Outcome(value["status"], value.get("result"), value.get("reason"))

    def lookup(self, operation_id):
        if not self.core._member_available(self.context.principal):
            return Outcome("rejected", reason="member_unavailable")
        value = self.core._autonomy.lookup(self.context.principal, operation_id)
        if "source" in (value.get("result") or {}):
            return Outcome("unknown", reason="operation_not_found")
        return Outcome(value["status"], value.get("result"), value.get("reason"))

    def operation_complete(self, operation_id, observed):
        original = self.core._autonomy.lookup(self.context.principal, operation_id)
        receipt, value = original.get("result") or {}, observed.get("result") or {}
        return (original["status"] == "known" and observed.get("status") == "known"
                and "source" not in receipt and receipt.get("operation_id") == operation_id
                and receipt.get("member_id") == self.context.principal
                and value == receipt)
