"""Immutable retained revisions and atomic current-use changes with original receipts."""

from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time

from reef._foundation import canonical, digest, safe_directory
from reef.capabilities import Context
from reef.capabilities.contracts import Outcome, json_copy
from reef.memories.contracts import OrdinaryMemoryProfile, SyntheticMemoryProfile
from .capability import MemoriesAdapter
from . import sources


FORMAT = "reef-synthetic-memories-v1"
ORDINARY_FORMAT = "reef-ordinary-memories-v1"
ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
_ADMISSIONS = threading.local()


def _sync_directory(path):
    if os.name == "posix":
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _initialize_database(path, *, profile, scope):
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA synchronous=EXTRA")
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE configuration (singleton INTEGER PRIMARY KEY CHECK(singleton=1), value TEXT NOT NULL);
            CREATE TABLE collections (member_id TEXT PRIMARY KEY, head INTEGER NOT NULL,
                current_ref TEXT, initial_refs TEXT NOT NULL);
            CREATE TABLE records (member_id TEXT NOT NULL, record_id TEXT NOT NULL,
                revision TEXT NOT NULL, envelope TEXT NOT NULL, withdrawn INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(member_id, record_id, revision));
            CREATE TABLE operations (member_id TEXT NOT NULL, operation_id TEXT NOT NULL,
                arguments_hash TEXT NOT NULL, receipt TEXT NOT NULL,
                PRIMARY KEY(member_id, operation_id));
            CREATE TABLE source_epochs (member_id TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
            CREATE TABLE sources (member_id TEXT NOT NULL, source_id TEXT NOT NULL,
                observation TEXT NOT NULL, PRIMARY KEY(member_id, source_id));
            PRAGMA user_version=3;
        """)
        db.execute("INSERT INTO configuration VALUES (1, ?)",
            (canonical({"format": ORDINARY_FORMAT if type(profile) is OrdinaryMemoryProfile else FORMAT,
                        "scope": scope, "profile": asdict(profile)}),))
        db.commit()


class MemoryStore:
    @classmethod
    def provision(cls, root, *, profile, scope):
        if type(profile) not in (SyntheticMemoryProfile, OrdinaryMemoryProfile):
            raise ValueError("An explicit memory custody profile is required")
        Context("profile-validation", scope, "00000000-0000-0000-0000-000000000000")
        root = Path(root).absolute()
        safe_directory(root.parent)
        root.mkdir(mode=0o700)
        path = root / "memories.sqlite"
        with path.open("xb"):
            pass
        path.chmod(0o600)
        _initialize_database(path, profile=profile, scope=scope)
        return root

    @classmethod
    def inspect_store(cls, root, *, profile, scope):
        """Inspect memory-store health without mutating or creating files."""
        if type(profile) not in (SyntheticMemoryProfile, OrdinaryMemoryProfile):
            raise ValueError("An explicit memory custody profile is required")
        expected_format = ORDINARY_FORMAT if type(profile) is OrdinaryMemoryProfile else FORMAT
        root = Path(root).absolute()
        safe_directory(root.parent)
        if not os.path.lexists(root):
            return {"state": "missing", "healthy": False, "reason": "memory_store_missing"}
        safe_directory(root)
        path = root / "memories.sqlite"
        for candidate in (path, path.with_name(path.name + "-journal"), path.with_name(path.name + "-wal"),
                          path.with_name(path.name + "-shm")):
            if not os.path.lexists(candidate):
                continue
            info = candidate.lstat()
            if (candidate.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or candidate.resolve(strict=True) != candidate):
                raise ValueError("Memory store is unavailable or redirected")
            if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
                raise ValueError("Memory store permissions differ")
        if not os.path.lexists(path):
            return {"state": "missing", "healthy": False, "reason": "memory_store_missing"}
        if path.lstat().st_size == 0:
            return {"state": "empty", "healthy": False, "reason": "memory_store_empty"}
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True,
                                         timeout=5, isolation_level=None)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in (1, 2, 3):
                    return {"state": "corrupt", "healthy": False, "reason": "memory_store_unreadable"}
                row = db.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()
                if row is None:
                    return {"state": "corrupt", "healthy": False, "reason": "memory_store_unreadable"}
                config = json.loads(row[0])
                if type(config) is not dict:
                    return {"state": "corrupt", "healthy": False, "reason": "memory_store_unreadable"}
                db.execute("SELECT COUNT(*) FROM collections").fetchone()
                db.execute("SELECT COUNT(*) FROM records").fetchone()
                db.execute("SELECT COUNT(*) FROM operations").fetchone()
        except (OSError, sqlite3.Error, json.JSONDecodeError, TypeError, KeyError):
            return {"state": "corrupt", "healthy": False, "reason": "memory_store_unreadable"}
        if (config.get("format") != expected_format or config.get("scope") != scope
                or config.get("profile") != asdict(profile)):
            raise ValueError("Memory store differs from its original custody")
        return {"state": "ok", "healthy": True, "reason": None}

    @classmethod
    def reinitialize_after_loss(cls, root, *, profile, scope, event_id):
        """Reinitialize a missing, empty, or corrupt store to a verified empty baseline.

        Never overwrites a healthy store and never deletes pre-existing corrupt bytes
        (preserving them in a private sibling directory).
        """
        if type(event_id) is not str or ID.fullmatch(event_id) is None:
            raise ValueError("A stable state-loss event identifier is required")
        status = cls.inspect_store(root, profile=profile, scope=scope)
        if status["healthy"]:
            return {"reinitialized": False, "quarantined": False}
        root = Path(root).absolute()
        safe_directory(root.parent)
        if not os.path.lexists(root):
            root.mkdir(mode=0o700)
            _sync_directory(root.parent)
        safe_directory(root)
        path = root / "memories.sqlite"
        quarantined = False
        sidecars = (path, path.with_name(path.name + "-journal"), path.with_name(path.name + "-wal"),
                    path.with_name(path.name + "-shm"))
        existing_corrupt = [item for item in sidecars if os.path.lexists(item)]
        if existing_corrupt:
            quarantine_root = root / "preserved_corrupt"
            if not os.path.lexists(quarantine_root):
                quarantine_root.mkdir(mode=0o700)
            safe_directory(quarantine_root)
            target_dir = quarantine_root / event_id
            if not os.path.lexists(target_dir):
                target_dir.mkdir(mode=0o700)
            safe_directory(target_dir)
            for item in existing_corrupt:
                item.rename(target_dir / item.name)
            _sync_directory(target_dir)
            _sync_directory(quarantine_root)
            _sync_directory(root)
            quarantined = True
        temporary = Path(tempfile.mkdtemp(prefix=".memories-", suffix=".continuing", dir=root))
        temporary_path = temporary / "memories.sqlite"
        try:
            descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
            _initialize_database(temporary_path, profile=profile, scope=scope)
            _sync_directory(temporary)
            if os.path.lexists(path):
                raise FileExistsError(path)
            temporary_path.rename(path)
            _sync_directory(root)
            return {"reinitialized": True, "quarantined": quarantined}
        finally:
            if temporary.exists():
                if temporary_path.exists():
                    temporary_path.unlink()
                journal = temporary_path.with_name("memories.sqlite-journal")
                if journal.exists():
                    journal.unlink()
                temporary.rmdir()

    def __init__(self, root, *, authorize, clock=time.time_ns, checkpoint=None, source_authority=None,
                 source_admission=None):
        if not callable(authorize) or not callable(clock):
            raise ValueError("Trusted current authority and clock are required")
        self.root = safe_directory(root)
        self.path = self.root / "memories.sqlite"
        self.authorize, self.clock = authorize, clock
        self.source_authority = source_authority
        self.source_admission = source_admission
        self.checkpoint = checkpoint or (lambda event: None)
        with self._connect() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (1, 2, 3):
                raise ValueError("Unknown memory store version")
            self.config = json.loads(db.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()[0])
            if self.config.get("format") not in (FORMAT, ORDINARY_FORMAT):
                raise ValueError("Unknown memory profile")
            profile_type = OrdinaryMemoryProfile if self.config["format"] == ORDINARY_FORMAT else SyntheticMemoryProfile
            self.profile = profile_type(**self.config["profile"])

    @property
    def ordinary(self):
        return type(self.profile) is OrdinaryMemoryProfile

    def recovery_snapshot(self, contexts, *, export_authorize=None):
        """Hold selected custody under current export-only authority.

        A trusted ``export_authorize(context)`` hook applies only to this cut;
        it does not change ordinary reads, writes or member capability grants.
        Without it, the store's existing authority must grant recovery_export.
        """
        from .recovery import snapshot
        return snapshot(self, contexts, export_authorize=export_authorize)

    @contextmanager
    def _connect(self, *, write=False):
        if write and self._admitting():
            raise PermissionError("A memory admission cannot mutate its observed state")
        safe_directory(self.root)
        if self.path.is_symlink() or self.path.resolve() != self.path or not self.path.is_file():
            raise ValueError("Memory store is unavailable or redirected")
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=EXTRA")
            if hasattr(self, "profile") and self.ordinary:
                page = db.execute("PRAGMA page_size").fetchone()[0]
                db.execute("PRAGMA max_page_count=" + str(self.profile.max_physical_bytes // page))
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
                and context.scope == self.config["scope"]
                and (self.ordinary or self.clock() < self.profile.expires_ns)
                and self.authorize(context, "memories", action, json_copy(arguments), operation_id) is True)
        except Exception:
            return False

    @staticmethod
    def _ordinary_usage(db, member=None):
        suffix = " WHERE member_id=?" if member is not None else ""
        parameters = (member,) if member is not None else ()
        records, record_bytes = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(envelope)+384),0) FROM records"
                                          + suffix, parameters).fetchone()
        operations, receipt_bytes = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(receipt)+384),0) FROM operations"
                                               + suffix, parameters).fetchone()
        source_bytes = db.execute("SELECT COALESCE(SUM(LENGTH(observation)+LENGTH(source_id)+256),0) FROM sources"
                                  + suffix, parameters).fetchone()[0]
        collection_bytes = db.execute("SELECT COALESCE(SUM(LENGTH(current_ref)+LENGTH(initial_refs)+256),0) FROM collections"
                                      + suffix, parameters).fetchone()[0]
        return {"used_bytes": record_bytes + receipt_bytes + source_bytes + collection_bytes,
                "records": records, "operations": operations}

    def _ordinary_capacity(self, db, member, *, added_bytes=0, added_records=0, added_operations=0,
                           control=False):
        local, total = self._ordinary_usage(db, member), self._ordinary_usage(db)
        member_reserve = min(16384, self.profile.max_member_bytes // 8)
        pool_reserve = min(65536, self.profile.max_bytes // 8)
        member_limit = self.profile.max_member_bytes - (0 if control else member_reserve)
        pool_limit = self.profile.max_bytes - (0 if control else pool_reserve)
        member_operations = self.profile.max_member_operations - (
            0 if control else min(16, self.profile.max_member_operations // 8))
        pool_operations = self.profile.max_operations - (
            0 if control else min(64, self.profile.max_operations // 8))
        if (local["used_bytes"] + added_bytes > member_limit
                or total["used_bytes"] + added_bytes > pool_limit
                or local["records"] + added_records > self.profile.max_member_records
                or total["records"] + added_records > self.profile.max_records
                or local["operations"] + added_operations > member_operations
                or total["operations"] + added_operations > pool_operations):
            return "memory_capacity_exhausted"
        size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        growth = max(0, added_bytes) * 4 + 65536
        physical_limit = self.profile.max_physical_bytes - (
            0 if control else min(65536, self.profile.max_physical_bytes // 8))
        if size + growth > physical_limit:
            return "memory_physical_capacity_exhausted"
        # A rollback journal may temporarily duplicate existing pages. Reserve
        # the full database plus conservative growth before any mutation.
        if shutil.disk_usage(self.root).free < self.profile.reserve_bytes + size + growth:
            return "memory_storage_headroom_unavailable"
        return None

    def capacity(self, context):
        """Body-free member accounting; global totals require trusted authority."""
        if not self.ordinary or not self._allowed(context, "capacity", {}):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as db:
            if not self._allowed(context, "capacity", {}):
                return Outcome("rejected", reason="not_authorized")
            member, total = self._ordinary_usage(db, context.principal), self._ordinary_usage(db)
            return Outcome("known", {"member_id": context.principal,
                "member_used_bytes": member["used_bytes"], "member_records": member["records"],
                "member_operations": member["operations"], "member_ceiling_bytes": self.profile.max_member_bytes,
                "member_control_reserve_bytes": min(16384, self.profile.max_member_bytes // 8),
                "global_used_bytes": total["used_bytes"], "global_records": total["records"],
                "global_operations": total["operations"], "global_ceiling_bytes": self.profile.max_bytes,
                "global_control_reserve_bytes": min(65536, self.profile.max_bytes // 8),
                "physical_bytes": self.path.stat().st_size, "physical_ceiling_bytes": self.profile.max_physical_bytes,
                "reserve_bytes": self.profile.reserve_bytes, "observed_ns": self.clock()})

    @classmethod
    def _collection(cls, db, member):
        row = db.execute("SELECT * FROM collections WHERE member_id=?", (member,)).fetchone()
        if row is None:
            return {"head": 0, "current": None, "selection": []}
        current, selection = json.loads(row["current_ref"]), json.loads(row["initial_refs"])
        # Legacy selections follow the old adopted self-description, while
        # experience and explicit historical references retain their exact version.
        projected = []
        for item in selection:
            if "mode" in item:
                projected.append(item)
                continue
            reference = {name: item[name] for name in ("record_id", "revision")}
            retained = db.execute("SELECT envelope FROM records WHERE member_id=? AND record_id=? AND revision=?",
                                 (member, reference["record_id"], reference["revision"])).fetchone()
            mode = ("current" if reference == current and retained
                    and json.loads(retained["envelope"])["kind"] == "self_description" else "exact")
            projected.append({"mode": mode, "requirement": item["requirement"],
                              **(reference if mode == "exact" else {})})
        return {"head": row["head"], "current": current, "selection": projected}

    @staticmethod
    def _records(db, member):
        legacy = db.execute("PRAGMA user_version").fetchone()[0] == 1
        rows = db.execute("SELECT record_id, revision, envelope, "
            + ("0 AS withdrawn" if legacy else "withdrawn") + " FROM records WHERE member_id=?",
            (member,)).fetchall()
        return {(row["record_id"], row["revision"]):
                {"record": json.loads(row["envelope"]), "withdrawn": bool(row["withdrawn"])} for row in rows}

    @staticmethod
    def _reference(value):
        if (type(value) is not dict or set(value) != {"record_id", "revision"}
                or type(value["record_id"]) is not str or ID.fullmatch(value["record_id"]) is None
                or type(value["revision"]) is not str or HASH.fullmatch(value["revision"]) is None):
            raise ValueError("An exact memory revision is required")
        return dict(value)

    @classmethod
    def _selection(cls, value):
        result = []
        seen = set()
        for entry in value:
            if (type(entry) is not dict or entry.get("mode") not in ("exact", "current")
                    or entry.get("requirement") not in ("required", "optional")):
                raise ValueError("Invalid initial memory selection")
            fields = {"mode", "requirement"}
            if entry["mode"] == "exact":
                fields |= {"record_id", "revision"}
                cls._reference({name: entry.get(name) for name in ("record_id", "revision")})
            key = (entry["mode"], entry.get("record_id"), entry.get("revision"))
            if set(entry) != fields or key in seen:
                raise ValueError("Invalid or duplicate memory selector")
            seen.add(key)
            result.append(dict(entry))
        return result

    @staticmethod
    def _resolved(state, records):
        resolved = []
        for item in state["selection"]:
            reference = state["current"] if item["mode"] == "current" else {
                name: item[name] for name in ("record_id", "revision")}
            retained = records.get((reference["record_id"], reference["revision"])) if reference else None
            resolved.append({**item, **(reference or {}), "available": bool(
                retained and not retained["withdrawn"] and retained.get("eligible", True))})
        initial = [{name: item[name] for name in ("record_id", "revision", "requirement")}
                   for item in resolved if item["available"]]
        return {"initial": initial, "resolved_initial": resolved}

    def _upgrade(self, db):
        if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
        # DDL remains in the admitted write transaction. No read or replay
        # upgrades a store, and rollback also restores the old schema.
        db.execute("ALTER TABLE records RENAME TO records_v1")
        db.execute("CREATE TABLE records (member_id TEXT NOT NULL, record_id TEXT NOT NULL, "
                   "revision TEXT NOT NULL, envelope TEXT NOT NULL, withdrawn INTEGER NOT NULL DEFAULT 0, "
                   "PRIMARY KEY(member_id, record_id, revision))")
        db.execute("INSERT INTO records SELECT member_id, record_id, revision, envelope, 0 FROM records_v1")
        db.execute("DROP TABLE records_v1")
        db.execute("PRAGMA user_version=2")
        self.checkpoint("memory_schema_migrated")

    def _upgrade_sources(self, db):
        self._upgrade(db)
        if db.execute("PRAGMA user_version").fetchone()[0] == 3:
            return
        db.execute("CREATE TABLE source_epochs (member_id TEXT PRIMARY KEY, epoch INTEGER NOT NULL)")
        db.execute("CREATE TABLE sources (member_id TEXT NOT NULL, source_id TEXT NOT NULL, "
                   "observation TEXT NOT NULL, PRIMARY KEY(member_id, source_id))")
        db.execute("PRAGMA user_version=3")
        self.checkpoint("memory_sources_migrated")

    @staticmethod
    def _source_state(db, member):
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            return 0, {}
        row = db.execute("SELECT epoch FROM source_epochs WHERE member_id=?", (member,)).fetchone()
        observed = db.execute("SELECT source_id, observation FROM sources WHERE member_id=?", (member,)).fetchall()
        return (row[0] if row else 0), {item[0]: json.loads(item[1]) for item in observed}

    def _admitting(self):
        return self.path in getattr(_ADMISSIONS, "paths", set())

    @contextmanager
    def admission(self, context):
        """Order an exact final check against source changes and memory commits.

        The callback's successful decision is the local admission point. No
        network I/O or cancellation guarantee is implied by releasing this lock.
        Trusted callbacks must be bounded and cannot mutate this store.
        """
        if not self._allowed(context, "admission", {}):
            raise PermissionError("Memory admission is not authorized")
        if self._admitting():
            if not self.ordinary:
                raise PermissionError("A memory admission cannot mutate its observed state")
            if getattr(_ADMISSIONS, "contexts", {}).get(self.path) != context:
                raise PermissionError("Nested memory admission changed its member context")
            yield
            if not self._allowed(context, "admission", {}):
                raise PermissionError("Memory admission authority changed")
            return
        with self._connect(write=True):
            if not self._allowed(context, "admission", {}):
                raise PermissionError("Memory admission is not authorized")
            paths = getattr(_ADMISSIONS, "paths", set())
            _ADMISSIONS.paths = paths
            paths.add(self.path)
            contexts = getattr(_ADMISSIONS, "contexts", {})
            _ADMISSIONS.contexts = contexts
            contexts[self.path] = context
            try:
                yield
                if not self._allowed(context, "admission", {}):
                    raise PermissionError("Memory admission authority changed")
            finally:
                del contexts[self.path]
                paths.remove(self.path)

    def update_source(self, context, source_id, observation, *, expected_epoch):
        """Record trusted synthetic evidence; never exposed as a member tool."""
        try:
            source_id = sources.source_id(source_id, ordinary=self.ordinary)
            observation = sources.observation(source_id, json_copy(observation, 32768), ordinary=self.ordinary)
            if type(expected_epoch) is not int or expected_epoch < 0:
                raise ValueError("An expected source epoch is required")
        except (ValueError, TypeError, KeyError, RecursionError):
            return Outcome("rejected", reason="invalid_arguments")
        arguments = {"source_id": source_id, "observation": observation, "expected_epoch": expected_epoch}
        if not self._allowed(context, "update_source", arguments):
            return Outcome("rejected", reason="not_authorized")
        if self._admitting():
            return Outcome("rejected", reason="admission_in_progress")
        with self._connect(write=True) as db:
            if not self._allowed(context, "update_source", arguments):
                return Outcome("rejected", reason="not_authorized")
            epoch, observed = self._source_state(db, context.principal)
            # Ordinary grants are acquired only with a real readable source at
            # retention. This maintenance route can restrict an existing grant;
            # it cannot mint source authority or replace its exact evidence.
            if self.ordinary:
                existing = observed.get(source_id)
                if (existing is None or any(existing[key] != observation[key]
                        for key in ("revision", "content_sha256"))):
                    return Outcome("rejected", reason="source_unavailable")
            if epoch != expected_epoch:
                return Outcome("rejected", reason="stale_source_epoch")
            encoded = canonical(observation)
            existing = observed.get(source_id)
            if db.execute("PRAGMA user_version").fetchone()[0] >= 3:
                count, used = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(observation)),0) FROM sources").fetchone()
            else:
                count, used = 0, 0
            used += db.execute("SELECT COALESCE(SUM(LENGTH(envelope)),0) FROM records").fetchone()[0]
            used += db.execute("SELECT COALESCE(SUM(LENGTH(receipt)),0) FROM operations").fetchone()[0]
            added = len(encoded) - (len(canonical(existing)) if existing else 0)
            if self.ordinary:
                restriction = all(existing[key] or not observation[key]
                                  for key in ("current", "readable", "use_allowed"))
                reason = self._ordinary_capacity(db, context.principal, added_bytes=added, control=restriction)
                if reason:
                    return Outcome("rejected", reason=reason)
            elif (count + (existing is None) > self.profile.max_records or used + added > self.profile.max_bytes):
                return Outcome("rejected", reason="memory_capacity_exhausted")
            self._upgrade_sources(db)
            db.execute("INSERT OR REPLACE INTO sources VALUES (?, ?, ?)", (context.principal, source_id, encoded))
            db.execute("INSERT OR REPLACE INTO source_epochs VALUES (?, ?)", (context.principal, epoch + 1))
            self.checkpoint("memory_source_before_commit")
            if not self._allowed(context, "update_source", arguments):
                raise PermissionError("Memory source authority changed before commit")
        return Outcome("known", {"source_epoch": epoch + 1, "source_id": source_id, "observation": observation})

    def source_snapshot(self, context, references, recipient=None):
        """Evaluate exact support and optional recipient rights within a bound."""
        try:
            if type(references) is not list:
                raise ValueError("Source references must be a list")
            if len(references) > 32:
                return Outcome("rejected", reason="source_evaluation_incomplete")
            references = [sources.reference(item, ordinary=self.ordinary) for item in json_copy(references, 16384)]
            destination = sources.recipient(recipient) if recipient is not None else None
        except (ValueError, TypeError, KeyError, RecursionError):
            return Outcome("rejected", reason="invalid_arguments")
        arguments = {"references": references, "recipient": destination}
        if not self._allowed(context, "source_snapshot", arguments):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as db:
            if not self._allowed(context, "source_snapshot", arguments):
                return Outcome("rejected", reason="not_authorized")
            epoch, observed = self._source_state(db, context.principal)
            projected = []
            for reference in references:
                reason = sources.eligibility(reference, observed.get(reference["source_id"]),
                    None if self.ordinary else destination)
                projected.append({"source": reference, "eligible": reason is None, "reason": reason})
            return Outcome("known", {"epoch": epoch, "complete": True, "observations": projected})

    @staticmethod
    def _operation(db, member, operation_id):
        return db.execute("SELECT * FROM operations WHERE member_id=? AND operation_id=?",
                          (member, operation_id)).fetchone()

    def _record(self, record, member):
        if type(record) is not dict or set(record) != {"record_id", "kind", "body", "source"}:
            raise ValueError("Invalid record envelope")
        if (type(record["record_id"]) is not str or ID.fullmatch(record["record_id"]) is None
                or record["kind"] not in ("self_description", "experience")
                or type(record["body"]) is not str or not record["body"].strip()
                or len(record["body"].encode("utf-8")) > 4096):
            raise ValueError("Invalid memory content")
        sources.reference(record["source"], ordinary=self.ordinary)
        envelope = {"member_id": member, **record}
        return {**envelope, "revision": digest(envelope)}

    def execute(self, context, action, arguments, operation_id=None):
        try:
            arguments = json_copy(arguments, 16384)
            MemoriesAdapter.commands[action].validate(arguments)
            if action == "commit":
                if type(operation_id) is not str or ID.fullmatch(operation_id) is None:
                    raise ValueError("An original operation ID is required")
                record = self._record(arguments["record"], context.principal) if "record" in arguments else None
                if (not set(arguments) & {"record", "current", "selection", "withdraw"}
                        or "current" in arguments and "adopt" in arguments
                        or "selection" in arguments and "initial" in arguments
                        or record is None and (arguments.get("adopt") or arguments.get("initial", "none") != "none")):
                    raise ValueError("An explicit unambiguous memory change is required")
                if arguments.get("current"):
                    self._reference(arguments["current"])
                if "selection" in arguments:
                    self._selection(arguments["selection"])
                for reference in arguments.get("withdraw", []):
                    self._reference(reference)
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
                if arguments.get("expected_head", state["head"]) != state["head"]:
                    return Outcome("rejected", reason="stale_head")
                epoch, observed = self._source_state(db, context.principal)
                if arguments.get("expected_source_epoch", epoch) != epoch:
                    return Outcome("rejected", reason="stale_source_epoch")
                cursor, limit = arguments.get("cursor", 0), arguments.get("limit", 32)
                records = self._records(db, context.principal)
                if (cursor and not {"expected_head", "expected_source_epoch"} <= set(arguments)) or cursor > len(records):
                    return Outcome("rejected", reason="invalid_cursor")
                for retained in records.values():
                    source = retained["record"]["source"]
                    retained["eligible"] = sources.eligibility(source, observed.get(source["source_id"])) is None
                page = sorted(records)[cursor:cursor + limit]
                next_cursor = cursor + len(page) if cursor + len(page) < len(records) else None
                refs = lambda withdrawn: [{"record_id": key[0], "revision": key[1]}
                                         for key in page if records[key]["withdrawn"] == withdrawn
                                         and (withdrawn or records[key]["eligible"])]
                return Outcome("known", {**state, **self._resolved(state, records), "source_epoch": epoch,
                    "records": refs(False), "withdrawn": refs(True),
                    "next_cursor": next_cursor, "complete": next_cursor is None})
            retained = self._records(db, context.principal).get((arguments["record_id"], arguments["revision"]))
            if not retained or retained["withdrawn"]:
                return Outcome("rejected", reason="record_unavailable")
            epoch, observed = self._source_state(db, context.principal)
            source = retained["record"]["source"]
            if sources.eligibility(source, observed.get(source["source_id"])) is not None:
                return Outcome("rejected", reason="source_unavailable")
            return Outcome("known", {"record": retained["record"], "source_epoch": epoch})

    def _commit(self, context, arguments, operation_id, record):
        if self._admitting():
            return Outcome("rejected", reason="admission_in_progress")
        member, request_hash = context.principal, digest(arguments)
        reference = {"record_id": record["record_id"], "revision": record["revision"]} if record else None
        source_guard = (self.source_admission(context) if self.ordinary and callable(self.source_admission)
                        else nullcontext())
        with self._connect(write=True) as db, source_guard:
            if not self._allowed(context, "commit", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            original = self._operation(db, member, operation_id)
            if original:
                return (Outcome("known", json.loads(original["receipt"]))
                    if original["arguments_hash"] == request_hash else Outcome("rejected", reason="operation_conflict"))
            state = self._collection(db, member)
            if arguments["expected_head"] != state["head"]:
                return Outcome("rejected", reason="stale_head")
            records = self._records(db, member)
            existing = records.get((record["record_id"], record["revision"])) if record else None
            source_grant = None
            if self.ordinary and record and not existing:
                try:
                    authorized = (callable(self.source_authority)
                        and self.source_authority(context, json_copy(record["source"])) is True)
                except Exception:
                    authorized = False
                if not authorized:
                    return Outcome("rejected", reason="source_unavailable")
                source = record["source"]
                source_grant = {key: source[key] for key in ("revision", "content_sha256")}
                source_grant.update(current=True, readable=True, use_allowed=True, recipients=[])
                epoch, observations = self._source_state(db, member)
                previous_source = observations.get(source["source_id"])
                if previous_source is not None:
                    if previous_source != source_grant:
                        return Outcome("rejected", reason="source_unavailable")
                    source_grant = None
            if record:
                if existing and existing["withdrawn"]:
                    return Outcome("rejected", reason="record_withdrawn")
                records[(record["record_id"], record["revision"])] = {"record": record, "withdrawn": False}
            adopt_self = arguments.get("adopt", False) and record["kind"] == "self_description"
            current = (arguments["current"] or None) if "current" in arguments else (
                reference if adopt_self else state["current"])
            if current:
                adopted = records.get((current["record_id"], current["revision"]))
                if adopted is None or adopted["withdrawn"] and ("current" in arguments or adopt_self):
                    return Outcome("rejected", reason="record_unavailable")
                if "current" in arguments and adopted["record"]["kind"] != "self_description":
                    return Outcome("rejected", reason="current_requires_self_description")
            selection = arguments.get("selection", state["selection"])
            if arguments.get("initial", "none") != "none":
                if current != reference and not (record["kind"] == "experience" and arguments.get("adopt", False)):
                    return Outcome("rejected", reason="initial_requires_adoption")
                selection = [{"mode": "current" if record["kind"] == "self_description" else "exact",
                              "requirement": arguments["initial"],
                              **({} if record["kind"] == "self_description" else reference)}]
            for selected in selection:
                if selected["mode"] == "exact":
                    retained = records.get((selected["record_id"], selected["revision"]))
                    if retained is None:
                        return Outcome("rejected", reason="record_unavailable")
                elif current and records[(current["record_id"], current["revision"])]["record"]["kind"] != "self_description":
                    return Outcome("rejected", reason="current_selection_requires_self_description")
            for withdrawn in arguments.get("withdraw", []):
                retained = records.get((withdrawn["record_id"], withdrawn["revision"]))
                if retained is None:
                    return Outcome("rejected", reason="record_unavailable")
                retained["withdrawn"] = True
            state = {"head": state["head"], "current": current, "selection": selection}
            receipt = {"operation_state": "completed", "committed_head": state["head"] + 1,
                       "record": reference, "current": current, "selection": selection,
                       "withdrawn": arguments.get("withdraw", []),
                       **self._resolved(state, records)}
            encoded_record, encoded_receipt = canonical(record) if record else None, canonical(receipt)
            record_count = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            operation_count = db.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
            used = db.execute("SELECT COALESCE(SUM(LENGTH(envelope)),0) FROM records").fetchone()[0]
            used += db.execute("SELECT COALESCE(SUM(LENGTH(receipt)),0) FROM operations").fetchone()[0]
            if db.execute("PRAGMA user_version").fetchone()[0] >= 3:
                used += db.execute("SELECT COALESCE(SUM(LENGTH(observation)),0) FROM sources").fetchone()[0]
            added = len(encoded_receipt) + (len(encoded_record) if record and not existing else 0)
            if self.ordinary:
                # ASCII canonical payloads have exact byte lengths. Fixed
                # attribution covers row keys, collection and B-tree indexes;
                # a separate physical bound covers actual SQLite growth.
                added += 384 + (384 if record and not existing else 0)
                if source_grant is not None:
                    added += len(canonical(source_grant)) + len(record["source"]["source_id"]) + 256
                old_collection = db.execute("SELECT current_ref,initial_refs FROM collections WHERE member_id=?",
                                            (member,)).fetchone()
                added += len(canonical(current)) + len(canonical(selection)) + 256
                if old_collection is not None:
                    added -= len(old_collection[0]) + len(old_collection[1]) + 256
                reason = self._ordinary_capacity(db, member, added_bytes=added,
                    added_records=int(bool(record and not existing)), added_operations=1,
                    control=(record is None and not arguments.get("current")
                        and not arguments.get("selection") and not arguments.get("adopt")
                        and bool(arguments.get("withdraw") or "selection" in arguments or "current" in arguments)))
                if reason:
                    return Outcome("rejected", reason=reason)
            elif (record_count + (1 if record and not existing else 0) > self.profile.max_records
                    or operation_count + 1 > self.profile.max_operations or used + added > self.profile.max_bytes):
                return Outcome("rejected", reason="memory_capacity_exhausted")
            self._upgrade(db)
            if source_grant is not None:
                self._upgrade_sources(db)
                db.execute("INSERT INTO sources VALUES (?, ?, ?)",
                           (member, record["source"]["source_id"], canonical(source_grant)))
                db.execute("INSERT OR REPLACE INTO source_epochs VALUES (?, ?)", (member, epoch + 1))
            if record and not existing:
                db.execute("INSERT INTO records VALUES (?, ?, ?, ?, 0)",
                           (member, record["record_id"], record["revision"], encoded_record))
            for withdrawn in arguments.get("withdraw", []):
                db.execute("UPDATE records SET withdrawn=1 WHERE member_id=? AND record_id=? AND revision=?",
                           (member, withdrawn["record_id"], withdrawn["revision"]))
            db.execute("INSERT OR REPLACE INTO collections VALUES (?, ?, ?, ?)",
                       (member, receipt["committed_head"], canonical(current), canonical(selection)))
            db.execute("INSERT INTO operations VALUES (?, ?, ?, ?)",
                       (member, operation_id, request_hash, encoded_receipt))
            self.checkpoint("memory_before_commit")
            if self.ordinary and record and not existing:
                if self.source_authority(context, json_copy(record["source"])) is not True:
                    raise PermissionError("Conversation source authority changed before retention")
            if not self._allowed(context, "commit", arguments, operation_id):
                raise PermissionError("Memory authority changed before commit")
            if self.ordinary:
                # Commit while the source guard remains held. Its release must
                # not let cleanup/revocation precede durable retention.
                db.commit()
        self.checkpoint("memory_committed")
        return Outcome("known", receipt)

    def read_retained(self, context, reference):
        """Trusted audit read under a distinct grant; absent from member tools."""
        try:
            reference = self._reference(json_copy(reference))
        except (ValueError, TypeError, RecursionError):
            return Outcome("rejected", reason="invalid_arguments")
        if not self._allowed(context, "read_retained", reference):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as db:
            if not self._allowed(context, "read_retained", reference):
                return Outcome("rejected", reason="not_authorized")
            retained = self._records(db, context.principal).get((reference["record_id"], reference["revision"]))
            return Outcome("known", retained) if retained else Outcome("rejected", reason="record_unavailable")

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
