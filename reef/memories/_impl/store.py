"""Immutable retained revisions and atomic current-use changes with original receipts."""

from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
import time

from reef._foundation import canonical, digest, safe_directory, sqlite_busy_timeout
from reef._state_storage import database_files, inspect_database, publish, replace_after_loss, sync_directory
from reef.capabilities import Context
from reef.capabilities.contracts import Outcome, json_copy
from reef.memories.contracts import INITIAL_RECORD_BYTES, OrdinaryMemoryProfile, SyntheticMemoryProfile
from .capability import MemoriesAdapter
from . import capacity, influence, practice, recall, sources, storage_leases, trials


FORMAT = "reef-synthetic-memories-v1"
ORDINARY_FORMAT = "reef-ordinary-memories-v1"
ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
_ADMISSIONS = threading.local()


_WAKE_SOURCES = frozenset(("manual", "startup", "private", "mention",
                           "timer", "message", "invitation", "resource"))


def _check_schema(db, version):
    if version not in (1, 2, 3, 4, 5):
        raise ValueError("Unknown memory store version")
    # Verify the columns used by this generation before admitting any writes.
    db.execute("SELECT member_id, head, current_ref, initial_refs FROM collections LIMIT 0")
    db.execute("SELECT member_id, record_id, revision, envelope FROM records LIMIT 0")
    db.execute("SELECT member_id, operation_id, arguments_hash, receipt FROM operations LIMIT 0")
    if version >= 2:
        db.execute("SELECT withdrawn FROM records LIMIT 0")
    if version >= 3:
        db.execute("SELECT member_id, epoch FROM source_epochs LIMIT 0")
        db.execute("SELECT member_id, source_id, observation FROM sources LIMIT 0")
    if version >= 4:
        db.execute("SELECT key_bytes FROM records LIMIT 0")
        db.execute("SELECT member_id, used, records, operations, emergency, extra FROM memory_usage LIMIT 0")
        db.execute("SELECT owner, baseline_ns, baseline_bytes, latest_ns, latest_bytes FROM growth LIMIT 0")
        db.execute("SELECT member_id, term, record_id, revision FROM memory_terms LIMIT 0")
    if version >= 5:
        db.execute("SELECT member_id, grant_id, bytes, purpose, acquired_ns, renewed_ns, expires_at_ns, "
                   "operation_id FROM storage_leases LIMIT 0")


def _initialize_database(path, *, profile, scope):
    with closing(sqlite3.connect(path, isolation_level=None, timeout=sqlite_busy_timeout(5))) as db:
        db.execute("PRAGMA trusted_schema=OFF")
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
    def provision(cls, root, *, profile, scope, pending=False):
        if type(profile) not in (SyntheticMemoryProfile, OrdinaryMemoryProfile):
            raise ValueError("An explicit memory custody profile is required")
        Context("profile-validation", scope, "00000000-0000-0000-0000-000000000000")
        root = Path(root).absolute()
        safe_directory(root.parent)
        path = root / "memories.sqlite"
        with tempfile.TemporaryDirectory(prefix=".memories-", dir=root.parent) as folder:
            stage = Path(folder) / path.name
            os.close(os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            _initialize_database(stage, profile=profile, scope=scope)
            if type(profile) is OrdinaryMemoryProfile:
                profile.validate_initial()
                reason = capacity.check(profile, capacity.Usage(), capacity.Usage(), stage.stat().st_size,
                                        shutil.disk_usage(folder).free, INITIAL_RECORD_BYTES)
                if reason:
                    raise ValueError(reason)
            if not cls.inspect_store(folder, profile=profile, scope=scope)["healthy"]:
                raise OSError("Memory initialization could not be verified")
            sync_directory(folder)
            try:
                root.mkdir(mode=0o700)
            except FileExistsError:
                # Older first opens could leave just a directory or an empty
                # file. A pending profile never authorizes replacing other data.
                if not pending:
                    raise
                status = cls.inspect_store(root, profile=profile, scope=scope)
                if status["state"] not in ("missing", "empty") or set(root.iterdir()) - {path}:
                    raise
                if status["state"] == "empty":
                    saved = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=root.parent))
                    if database_files(path) != (status["original"], False):
                        raise
                    publish(path, saved / path.name)
                    sync_directory(saved)
            if database_files(path) != (None, False):
                raise FileExistsError(path)
            publish(stage, path)
            sync_directory(root)
            sync_directory(root.parent)
        return root

    @classmethod
    def inspect_store(cls, root, *, profile, scope):
        """Inspect memory-store health without mutating or creating files."""
        if type(profile) not in (SyntheticMemoryProfile, OrdinaryMemoryProfile):
            raise ValueError("An explicit memory custody profile is required")
        expected_format = ORDINARY_FORMAT if type(profile) is OrdinaryMemoryProfile else FORMAT
        root = Path(root).absolute()

        def read(db, version):
            _check_schema(db, version)
            row = db.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()
            config = json.loads(row[0])
            if type(config) is not dict:
                raise ValueError("Invalid memory configuration")
            stored_profile = config.get("profile")
            if type(profile) is OrdinaryMemoryProfile and type(stored_profile) is dict:
                stored_profile = asdict(OrdinaryMemoryProfile.from_config(stored_profile))
            if (config.get("format") != expected_format or config.get("scope") != scope
                    or stored_profile != asdict(profile)):
                raise ValueError("Memory store differs from its original custody")
            db.execute("SELECT COUNT(*) FROM collections").fetchone()
            db.execute("SELECT COUNT(*) FROM records").fetchone()
            db.execute("SELECT COUNT(*) FROM operations").fetchone()
            return {}

        return inspect_database(root / "memories.sqlite", "memory", read)

    @classmethod
    def reinitialize_after_loss(cls, root, *, profile, scope, event_id, recovery=None):
        """Reinitialize a missing, empty, or corrupt store to a verified empty baseline.

        Never overwrites a healthy store and never deletes pre-existing corrupt bytes
        (preserving them in a private sibling directory).
        """
        if type(event_id) is not str or ID.fullmatch(event_id) is None:
            raise ValueError("A stable state-loss event identifier is required")
        return replace_after_loss(
            Path(root).absolute() / "memories.sqlite", event_id, recovery,
            lambda path: cls.inspect_store(path.parent, profile=profile, scope=scope),
            lambda path: _initialize_database(path, profile=profile, scope=scope),
        )

    def __init__(self, root, *, authorize, clock=time.time_ns, checkpoint=None, source_authority=None,
                 source_admission=None, keys=None, growth_guard=None, member_slots=None, memory_uses=None):
        if not callable(authorize) or not callable(clock):
            raise ValueError("Trusted current authority and clock are required")
        self.root = safe_directory(root)
        self.path = self.root / "memories.sqlite"
        self.authorize, self.clock = authorize, clock
        self.keys = keys
        self.growth_guard = growth_guard
        self.member_slots = member_slots
        self.memory_uses = memory_uses
        self.source_authority = source_authority
        self.source_admission = source_admission
        self.checkpoint = checkpoint or (lambda event: None)
        with self._connect() as db:
            self.config = json.loads(db.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()[0])
            if self.config.get("format") not in (FORMAT, ORDINARY_FORMAT):
                raise ValueError("Unknown memory profile")
            self.profile = (OrdinaryMemoryProfile.from_config(self.config["profile"])
                            if self.config["format"] == ORDINARY_FORMAT
                            else SyntheticMemoryProfile(**self.config["profile"]))

    @property
    def ordinary(self):
        return type(self.profile) is OrdinaryMemoryProfile

    def migration(self, destination, *, profile):
        """Hold a verified private copy for the trusted host to switch over."""
        from .migration import migrate
        return migrate(self, destination, profile)

    def recovery_snapshot(self, contexts, *, export_authorize=None, emit=None, defer=False):
        """Hold selected custody under current export-only authority.

        A trusted ``export_authorize(context)`` hook applies only to this cut;
        it does not change ordinary reads, writes or member capability grants.
        Without it, the store's existing authority must grant recovery_export.
        With emit(section, row), return counts instead of lists. Rows are
        provisional until the context exits and rechecks authority.
        With defer=True, call the yielded reader within the context after
        acquiring all other source barriers.
        """
        from .recovery import snapshot
        return snapshot(self, contexts, export_authorize=export_authorize, emit=emit, defer=defer)

    @contextmanager
    def _connect(self, *, write=False):
        if write and self._admitting():
            raise PermissionError("A memory admission cannot mutate its observed state")
        identity, sidecars = database_files(self.path, allow_snapshot=True)
        if sidecars:
            # A normal concurrent commit may still be removing its journal.
            # Leave unresolved files to their owner, even for an old session.
            deadline = time.monotonic() + 0.1
            while sidecars and time.monotonic() < deadline:
                time.sleep(0.005)
                identity, sidecars = database_files(self.path, allow_snapshot=True)
        if identity is None or not identity[2] or sidecars:
            raise ValueError("Memory store is unavailable or redirected")
        mode = "rw" if write else "ro"
        db = sqlite3.connect(self.path.as_uri() + "?mode=" + mode, uri=True,
                             timeout=sqlite_busy_timeout(5 if write else 0.1), isolation_level=None)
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
            _check_schema(db, db.execute("PRAGMA user_version").fetchone()[0])
            if hasattr(self, "config") and (
                    json.loads(db.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()[0])
                    != self.config):
                raise ValueError("Memory store version or custody changed")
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

    def _uncommitted(self, total):
        if self.member_slots is None:
            return 0
        base = self.member_slots() * self.profile.max_member_bytes
        pool_reserve = min(65536, self.profile.max_bytes // 8)
        return max(0, self.profile.max_bytes - base - pool_reserve - total.extra)

    def _ordinary_capacity(self, db, member, *, added_bytes, control=False, reserve_change=0,
                           expansion=0, key_bytes=0, withheld=0):
        size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        local, total = capacity.usage(db, member), capacity.usage(db)
        if reserve_change:
            local = replace(local, emergency=local.emergency + reserve_change)
            total = replace(total, emergency=total.emergency + reserve_change)
        if expansion > 0 and expansion > self._uncommitted(total):
            return "memory_expansion_unavailable"
        local = replace(local, extra=local.extra + expansion - withheld)
        try:
            free = shutil.disk_usage(self.root).free
            if key_bytes:
                path = self.keys.directory
                key_free = shutil.disk_usage(path if path.exists() else path.parent).free
                if key_free < self.profile.reserve_bytes + key_bytes + 65536:
                    return "memory_storage_headroom_unavailable"
                free -= key_bytes
        except OSError:
            return "memory_storage_headroom_unavailable"
        committed = total.used + total.emergency + added_bytes
        if expansion > 0 and (committed + expansion > self.profile.max_bytes
                or size + 4 * expansion + 65536 > self.profile.max_physical_bytes
                or free < self.profile.reserve_bytes + size + 4 * expansion + 65536):
            return "memory_expansion_unavailable"
        if not control and self.growth_guard and added_bytes + expansion + reserve_change > 0:
            reason = self.growth_guard(committed + expansion)
            if reason:
                return reason
        return capacity.check(self.profile, local, total, size, free, added_bytes, control)

    def capacity(self, context):
        """Return the member's usage and shared headroom without memory content."""
        if not self.ordinary or not self._allowed(context, "capacity", {}):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as db:
            if not self._allowed(context, "capacity", {}):
                return Outcome("rejected", reason="not_authorized")
            try:
                free = shutil.disk_usage(self.root).free
            except OSError:
                free = None
            now = self.clock()
            lease = storage_leases.current(db, context.principal)
            expired = lease and not storage_leases.active(lease, now)
            result = capacity.snapshot(db, context.principal, self.profile, free, now,
                                       withheld=lease["bytes"] if expired else 0)
            result["storage_lease"] = {**lease, "state": "expired" if expired else "active"} if lease else None
            total = capacity.usage(db)
            result["uncommitted_pool_bytes"] = self._uncommitted(total)
            if self.keys:
                try:
                    path = self.keys.directory
                    key_free = shutil.disk_usage(path if path.exists() else path.parent).free
                except OSError:
                    key_free = None
                result["key_filesystem_free_bytes"] = key_free
                if key_free is None or key_free <= self.profile.reserve_bytes + 65536:
                    result.update(growth_available_bytes=0, pressure="unknown" if key_free is None else "full")
            if self.growth_guard:
                reason = self.growth_guard(total.used + total.emergency + 1)
                if reason:
                    result.update(growth_available_bytes=0, pressure="full", growth_blocked=reason)
            return Outcome("known", result)

    def _collection(self, db, member):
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
        return {"head": row["head"], "current": current, "selection": self._selection(projected)}

    @staticmethod
    def _references(state):
        return [state.get("current"), *(item for item in state.get("selection", ())
                                        if item["mode"] == "exact")]

    def _records(self, db, member, references):
        """Read only the revisions needed for this selection or operation."""
        legacy = db.execute("PRAGMA user_version").fetchone()[0] == 1
        query = ("SELECT envelope, " + ("0" if legacy else "withdrawn")
                 + " FROM records WHERE member_id=? AND record_id=? AND revision=?")
        records = {}
        for key in dict.fromkeys((ref["record_id"], ref["revision"]) for ref in references if ref):
            row = db.execute(query, (member, *key)).fetchone()
            if row:
                item = json.loads(row[0])
                if row[1] == 3:
                    records[key] = {"record": None, "withdrawn": True, "sealed": True, "eligible": False}
                    continue
                if row[1] == 2:
                    records[key] = {"record": None, "withdrawn": True, "forgotten": True}
                    continue
                if "key_id" in item:
                    try:
                        item = self.keys.read(item) if self.keys else None
                    except (OSError, ValueError):
                        item = None
                if item is not None and (item["member_id"], item["record_id"], item["revision"]) != (member, *key):
                    raise ValueError("Memory identity changed")
                records[key] = {"record": item, "withdrawn": bool(row[1]), "eligible": item is not None}
        return records

    @staticmethod
    def _reference(value):
        if (type(value) is not dict or set(value) != {"record_id", "revision"}
                or type(value["record_id"]) is not str or ID.fullmatch(value["record_id"]) is None
                or type(value["revision"]) is not str or HASH.fullmatch(value["revision"]) is None):
            raise ValueError("An exact memory revision is required")
        return dict(value)

    def _selection(self, value):
        result = []
        seen = set()
        for entry in value:
            if (type(entry) is not dict or entry.get("mode") not in ("exact", "current")
                    or entry.get("requirement") not in ("required", "optional")):
                raise ValueError("Invalid initial memory selection")
            fields = {"mode", "requirement"}
            if self.ordinary and "require_on" in entry:
                triggers = entry["require_on"]
                if (entry["requirement"] != "optional" or type(triggers) is not list
                        or not 1 <= len(triggers) <= len(_WAKE_SOURCES)
                        or any(type(value) is not str or value not in _WAKE_SOURCES for value in triggers)
                        or len(set(triggers)) != len(triggers)):
                    raise ValueError("Specify distinct wake sources for an optional selection")
                fields.add("require_on")
            if entry["mode"] == "exact":
                fields |= {"record_id", "revision"}
                self._reference({name: entry.get(name) for name in ("record_id", "revision")})
                if self.ordinary and entry.get("presentation") == "cue":
                    fields.add("presentation")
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

    def _eligibility(self, db, member, records, *, grants=None, changes=()):
        """Resolve each selection against one source, dependency and standing snapshot."""
        epoch, observed = self._source_state(db, member, (
            item["record"]["source"]["source_id"] for item in records.values()
            if item["record"] and item["record"]["source"]))
        if grants:
            observed.update(grants)
        view = influence.Perspective(self, db, member) if self.ordinary else None
        revised = {item["influence"]["target"]["revision"] for item in changes}
        for retained in records.values():
            record = retained["record"]
            if record is None:
                continue
            source = record["source"]
            eligible = source is None or sources.eligibility(source, observed.get(source["source_id"])) is None
            if view and record.get("influence"):
                eligible &= all(view.fetch(ref) for ref in influence.dependencies(record))
            if view and record["kind"] in influence.VIEWS and record["revision"] not in revised:
                eligible &= view.standing(influence.reference(record)) is not None
            retained["eligible"] = eligible
        return epoch

    def _project_selection(self, db, member, state, records, grants, changes, flags):
        # Measure the exact receipt before reserving capacity or writing any
        # keys. Evaluate pending visibility changes in a reversible savepoint.
        selected = {(ref["record_id"], ref["revision"]) for ref in self._references(state) if ref}
        if not selected:
            return
        if flags:
            db.execute("SAVEPOINT selection_visibility")
        try:
            if flags:
                db.executemany("UPDATE records SET withdrawn=? WHERE member_id=? AND record_id=? AND revision=?", flags)
            self._eligibility(db, member, {key: records[key] for key in selected if key in records},
                              grants=grants, changes=changes)
        finally:
            if flags:
                db.execute("ROLLBACK TO selection_visibility")
                db.execute("RELEASE selection_visibility")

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
        if db.execute("PRAGMA user_version").fetchone()[0] >= 3:
            return
        db.execute("CREATE TABLE source_epochs (member_id TEXT PRIMARY KEY, epoch INTEGER NOT NULL)")
        db.execute("CREATE TABLE sources (member_id TEXT NOT NULL, source_id TEXT NOT NULL, "
                   "observation TEXT NOT NULL, PRIMARY KEY(member_id, source_id))")
        db.execute("PRAGMA user_version=3")
        self.checkpoint("memory_sources_migrated")

    @staticmethod
    def _source_state(db, member, identities):
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            return 0, {}
        row = db.execute("SELECT epoch FROM source_epochs WHERE member_id=?", (member,)).fetchone()
        observed = {}
        for identity in set(identities):
            grant = db.execute("SELECT observation FROM sources WHERE member_id=? AND source_id=?",
                               (member, identity)).fetchone()
            if grant:
                observed[identity] = json.loads(grant[0])
        return (row[0] if row else 0), observed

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
            epoch, observed = self._source_state(db, context.principal, [source_id])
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
            if not self.ordinary:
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
                capacity.charge(db, context.principal, added, self.clock())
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
            epoch, observed = self._source_state(db, context.principal, (ref["source_id"] for ref in references))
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

    def _record(self, record, member, *, retained=False):
        if self.ordinary and type(record) is dict and "source" not in record:
            record = {**record, "source": None}
        optional = {"event_id", "possible_repeat_of", "topics", "influence"} if self.ordinary else set()
        if type(record) is not dict or set(record) - optional != {"record_id", "kind", "body", "source"}:
            raise ValueError("Invalid record envelope")
        if "event_id" in record and (type(record["event_id"]) is not str or not ID.fullmatch(record["event_id"])):
            raise ValueError("An event needs an exact identifier")
        if "possible_repeat_of" in record and ("event_id" not in record
                or type(record["possible_repeat_of"]) is not str or not ID.fullmatch(record["possible_repeat_of"])
                or record["possible_repeat_of"] == record["event_id"]):
            raise ValueError("A possible repeat needs two distinct event identifiers")
        if "topics" in record:
            recall.terms(member, record["topics"])
        kinds = {"self_description", "experience"}
        if self.ordinary:
            kinds.update(("observation", "feeling", "wish", "reflection", "change", "relationship",
                          "working_index"))
            kinds.update(influence.VIEWS)
            kinds.update(influence.HISTORY)
            kinds.update(practice.KINDS)
            influence.validate(self, record, retained=retained)
        if (type(record["record_id"]) is not str or ID.fullmatch(record["record_id"]) is None
                or record["kind"] not in kinds
                or type(record["body"]) is not str or not record["body"].strip()
                or len(record["body"].encode("utf-8")) > 4096):
            raise ValueError("Invalid memory content")
        if not self.ordinary or record["source"] is not None:
            sources.reference(record["source"], ordinary=self.ordinary)
        envelope = {"member_id": member, **record}
        return {**envelope, "revision": digest(envelope)}

    def execute(self, context, action, arguments, operation_id=None):
        try:
            arguments = json_copy(arguments, 16384)
            commands = MemoriesAdapter.ordinary_commands if self.ordinary else MemoriesAdapter.commands
            commands[action].validate(arguments)
            if action == "recall":
                if ("topic" in arguments) == ("topics" in arguments) or operation_id is not None:
                    raise ValueError("Specify topics once")
                topics = arguments.get("topics", [arguments.get("topic")])
                recall.terms(context.principal, topics)
            elif action in {"forget", "review_forgetting"}:
                self._reference(arguments["reference"])
                if action == "forget" and (type(operation_id) is not str or not ID.fullmatch(operation_id)
                        or not arguments["accept_irreversible_loss"]):
                    raise ValueError("Explicit confirmation is required")
                if action == "review_forgetting" and operation_id is not None:
                    raise ValueError("Review does not change a memory")
            elif action == "commit":
                if type(operation_id) is not str or ID.fullmatch(operation_id) is None:
                    raise ValueError("An original operation ID is required")
                record = self._record(arguments["record"], context.principal) if "record" in arguments else None
                batch = [self._record(item, context.principal) for item in arguments.get("records", [])]
                if "records" in arguments and (not batch or record or not batch[0].get("event_id")
                        or any(item.get("event_id") != batch[0]["event_id"] for item in batch)
                        or len({item["record_id"] for item in batch}) != len(batch)):
                    raise ValueError("A group must describe a single event with distinct records")
                if "views" in arguments:
                    if (not arguments["views"] or arguments.get("adopt")
                            or any(name in arguments for name in ("seal", "unseal", "withdraw"))):
                        raise ValueError("Specify each change once")
                    influence.validate_views(self, arguments["views"])
                if "storage_lease" in arguments:
                    storage_leases.validate(arguments["storage_lease"])
                if (not set(arguments) & {"record", "records", "current", "selection", "withdraw", "views",
                            "emergency_bytes", "additional_bytes", "storage_lease", "seal", "unseal"}
                        or {"emergency_bytes", "additional_bytes", "storage_lease"} & arguments.keys() and len(arguments) != 2
                        or arguments.get("use_emergency") and not (record or batch)
                        or "current" in arguments and "adopt" in arguments
                        or "selection" in arguments and "initial" in arguments
                        or record is None and (arguments.get("adopt") or arguments.get("initial", "none") != "none")):
                    raise ValueError("An explicit unambiguous memory change is required")
                if arguments.get("current"):
                    self._reference(arguments["current"])
                if "selection" in arguments:
                    self._selection(arguments["selection"])
                changes = set()
                for action_name in ("withdraw", "seal", "unseal"):
                    for ref in arguments.get(action_name, []):
                        self._reference(ref)
                        key = (ref["record_id"], ref["revision"])
                        if key in changes:
                            raise ValueError("Conflicting memory changes")
                        changes.add(key)
            elif operation_id is not None:
                raise ValueError("Queries do not accept operation IDs")
        except (ValueError, TypeError, KeyError, AttributeError):
            return Outcome("rejected", reason="invalid_arguments")
        if not self._allowed(context, action, arguments, operation_id):
            return Outcome("rejected", reason="not_authorized")
        if action == "commit":
            return self._commit(context, arguments, operation_id, record, batch)
        if action == "capacity":
            return self.capacity(context)
        if action in {"review_forgetting", "forget"}:
            from .forgetting import execute
            return execute(self, context, action, arguments, operation_id)
        with self._connect() as db:
            if not self._allowed(context, action, arguments):
                return Outcome("rejected", reason="not_authorized")
            if action == "recall":
                return Outcome("known", recall.find(self, db, context.principal, topics, arguments.get("limit", 8),
                    perspectives=arguments.get("perspectives", False)))
            if action == "catalog":
                state = self._collection(db, context.principal)
                if arguments.get("expected_head", state["head"]) != state["head"]:
                    return Outcome("rejected", reason="stale_head")
                cursor, limit = arguments.get("cursor", 0), arguments.get("limit", 32)
                visible = " AND withdrawn IN (0,1)" if self.ordinary else ""
                if cursor and (not {"expected_head", "expected_source_epoch"} <= set(arguments)
                        or cursor > db.execute("SELECT COUNT(*) FROM records WHERE member_id=?" + visible,
                                               (context.principal,)).fetchone()[0]):
                    return Outcome("rejected", reason="invalid_cursor")
                rows = db.execute("SELECT record_id, revision FROM records WHERE member_id=? " + visible +
                    " ORDER BY record_id, revision LIMIT ? OFFSET ?", (context.principal, limit + 1, cursor)).fetchall()
                page = [tuple(row) for row in rows[:limit]]
                next_cursor = cursor + limit if len(rows) > limit else None
                records = self._records(db, context.principal, [*rows[:limit], *self._references(state)])
                epoch = self._eligibility(db, context.principal, records)
                if arguments.get("expected_source_epoch", epoch) != epoch:
                    return Outcome("rejected", reason="stale_source_epoch")
                refs = lambda withdrawn: [{"record_id": key[0], "revision": key[1]}
                                         for key in page if records[key]["withdrawn"] == withdrawn
                                         and (withdrawn or records[key]["eligible"])]
                return Outcome("known", {**state, **self._resolved(state, records), "source_epoch": epoch,
                    "records": refs(False), "withdrawn": refs(True),
                    "next_cursor": next_cursor, "complete": next_cursor is None})
            retained = self._records(db, context.principal, [arguments]).get((arguments["record_id"], arguments["revision"]))
            if not retained or retained["withdrawn"]:
                return Outcome("rejected", reason="record_unavailable")
            if not retained["record"]:
                return Outcome("rejected", reason="memory_key_unavailable")
            source = retained["record"]["source"]
            epoch, observed = self._source_state(db, context.principal, [source["source_id"]] if source else [])
            if source is not None and sources.eligibility(source, observed.get(source["source_id"])) is not None:
                return Outcome("rejected", reason="source_unavailable")
            result = {"record": retained["record"], "source_epoch": epoch}
            if self.ordinary:
                view = influence.Perspective(self, db, context.principal)
                if not view.allowed(retained["record"]):
                    return Outcome("rejected", reason="record_unavailable")
                guidance = view.guidance(retained["record"])
                if "standing" in guidance and guidance["standing"] is None:
                    return Outcome("rejected", reason="record_unavailable")
                if guidance:
                    result.update(guidance=guidance)
                if "history_limit" in arguments:
                    result.update(history=view.history(retained["record"], arguments["history_limit"]))
            return Outcome("known", result)

    def _commit(self, context, arguments, operation_id, record, batch):
        if self._admitting():
            return Outcome("rejected", reason="admission_in_progress")
        member, request_hash = context.principal, digest(arguments)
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
            proposed = [record] if record else batch
            if self.ordinary:
                view = influence.Perspective(self, db, member)
                try:
                    proposed = view.prepare(proposed, arguments)
                except ValueError:
                    return Outcome("rejected", reason="record_unavailable")
                if record:
                    record = proposed[0]
                else:
                    batch = proposed
            reference = influence.reference(record) if record else None
            records = self._records(db, member, [*proposed, *self._references(state),
                *self._references(arguments), *arguments.get("withdraw", []),
                *arguments.get("seal", []), *arguments.get("unseal", [])])
            fresh, grants = {}, {}
            for item in proposed:
                key = (item["record_id"], item["revision"])
                if key in records:
                    if records[key]["withdrawn"]:
                        return Outcome("rejected", reason="record_withdrawn")
                    if records[key]["record"] != item:
                        return Outcome("rejected", reason="memory_key_unavailable")
                    continue
                records[key] = {"record": item, "withdrawn": False}
                fresh[key] = item
            changes, reasons = [], []
            if self.ordinary:
                try:
                    if (arguments.get("adopt") and record["kind"] in influence.VIEWS
                            and (arguments.get("seal") or arguments.get("withdraw")
                                 or not fresh and not view.fetch(reference))):
                        raise ValueError("Unavailable view")
                    changes, reasons = view.changes(arguments, record, state["head"] + 1)
                except ValueError:
                    return Outcome("rejected", reason="record_unavailable")
                for change in changes + reasons:
                    fresh[(change["record_id"], change["revision"])] = change
            acquired = [item["source"] for item in fresh.values() if self.ordinary and item["source"]]
            if acquired:
                epoch, observations = self._source_state(db, member, (ref["source_id"] for ref in acquired))
                for source in acquired:
                    try:
                        authorized = (callable(self.source_authority)
                            and self.source_authority(context, json_copy(source)) is True)
                    except Exception:
                        authorized = False
                    if not authorized:
                        return Outcome("rejected", reason="source_unavailable")
                    identity = source["source_id"]
                    grant = {key: source[key] for key in ("revision", "content_sha256")}
                    grant.update(current=True, readable=True, use_allowed=True, recipients=[])
                    previous = observations.get(identity, grants.get(identity))
                    if previous is None:
                        grants[identity] = grant
                    elif previous != grant:
                        return Outcome("rejected", reason="source_unavailable")
            adopt_self = arguments.get("adopt", False) and record["kind"] == "self_description"
            current = (arguments["current"] or None) if "current" in arguments else (
                reference if adopt_self else state["current"])
            if current:
                adopted = records.get((current["record_id"], current["revision"]))
                if adopted is None or (("current" in arguments or adopt_self)
                        and (not adopted["record"] or adopted["withdrawn"])):
                    return Outcome("rejected", reason="record_unavailable")
                if "current" in arguments and adopted["record"]["kind"] != "self_description":
                    return Outcome("rejected", reason="current_requires_self_description")
                if (self.ordinary and "current" in arguments and adopted["record"].get("influence")
                        and not view.allowed(adopted["record"])):
                    return Outcome("rejected", reason="record_unavailable")
            selection = arguments.get("selection", state["selection"])
            if arguments.get("initial", "none") != "none":
                if current != reference and not (record["kind"] != "self_description" and arguments.get("adopt", False)):
                    return Outcome("rejected", reason="initial_requires_adoption")
                selection = [{"mode": "current" if record["kind"] == "self_description" else "exact",
                              "requirement": arguments["initial"],
                              **({} if record["kind"] == "self_description" else reference)}]
            elif (record and record["kind"] == "working_index" and arguments.get("adopt")
                    and "selection" not in arguments):
                kept = []
                for item in selection:
                    retained = (records.get((item["record_id"], item["revision"]))
                                if item["mode"] == "exact" else None)
                    if retained and retained.get("record") and retained["record"]["kind"] == "working_index":
                        continue
                    kept.append(item)
                if len(kept) >= 32:
                    return Outcome("rejected", reason="invalid_arguments")
                selection = [*kept, {"mode": "exact", "requirement": "optional", **reference}]
            for selected in selection:
                if selected["mode"] == "exact":
                    retained = records.get((selected["record_id"], selected["revision"]))
                    if retained is None or retained.get("forgotten") or retained.get("sealed"):
                        return Outcome("rejected", reason="record_unavailable")
                    if (selected.get("presentation") == "cue" and selected not in state["selection"]
                            and (retained["withdrawn"] or not retained["record"]
                                 or not retained["record"].get("influence", {}).get("cue"))):
                        return Outcome("rejected", reason="memory_cue_unavailable")
                    if (self.ordinary and selected not in state["selection"]
                            and retained["record"] and retained["record"].get("influence")
                            and any(not view.fetch(ref) for ref in influence.dependencies(retained["record"]))):
                        return Outcome("rejected", reason="record_unavailable")
                elif current and adopted["record"] and adopted["record"]["kind"] != "self_description":
                    return Outcome("rejected", reason="current_selection_requires_self_description")
            restricted = ((not current and state["current"] is not None)
                          or (not selection and bool(state["selection"])))
            for withdrawn in arguments.get("withdraw", []):
                retained = records.get((withdrawn["record_id"], withdrawn["revision"]))
                if retained is None or retained.get("forgotten") or retained.get("sealed"):
                    return Outcome("rejected", reason="record_unavailable")
                restricted |= not retained["withdrawn"]
                retained["withdrawn"] = True
            state = {"head": state["head"], "current": current, "selection": selection}
            seals = []
            for name in ("seal", "unseal"):
                for ref in arguments.get(name, []):
                    key = (ref["record_id"], ref["revision"])
                    retained = records.get(key)
                    if not retained or (not retained.get("sealed") if name == "unseal" else retained["withdrawn"]):
                        return Outcome("rejected", reason="record_unavailable")
                    if name == "seal":
                        pinned = {item["revision"] for item in self._references(state) if item}
                        if pinned or proposed:
                            restricted_refs = {ref["revision"], *(item["revision"] for item in view.dependents(ref))}
                            if restricted_refs & pinned:
                                return Outcome("rejected", reason="selection_decision_required")
                            if any(dep["revision"] in restricted_refs for item in proposed
                                   for dep in influence.dependencies(item)):
                                return Outcome("rejected", reason="record_unavailable")
                    seals.append((3 if name == "seal" else 0, member, *key))
            flags = seals + [(1, member, ref["record_id"], ref["revision"]) for ref in arguments.get("withdraw", [])]
            if self.ordinary and selection:
                self._project_selection(db, member, state, records, grants, changes, flags)
            receipt = {"operation_state": "completed", "committed_head": state["head"] + 1,
                       "record": reference, "current": current, "selection": selection,
                       "withdrawn": arguments.get("withdraw", []),
                       **self._resolved(state, records)}
            if changes:
                receipt["changes"] = [influence.reference(change) for change in changes]
            if reasons:
                receipt["reasons"] = [influence.reference(reason) for reason in reasons]
            if batch:
                receipt["records"] = [{name: item[name] for name in ("record_id", "revision")} for item in batch]
            expansion = arguments.get("additional_bytes", 0)
            lease_change, lease_bytes = None, 0
            current_lease = storage_leases.current(db, member) if self.ordinary else None
            if expansion:
                receipt["additional_bytes"] = expansion
            elif "storage_lease" in arguments:
                lease_change = storage_leases.propose(db, member, current_lease, arguments["storage_lease"],
                                                      operation_id, self.clock())
                if lease_change is None:
                    return Outcome("rejected", reason="memory_lease_unavailable")
                if current_lease is None:
                    expansion, lease_bytes = lease_change["bytes"], capacity.LEASE_BYTES
                elif lease_change["state"] != "active":
                    lease_bytes = -capacity.LEASE_BYTES
                    if lease_change["state"] == "released":
                        expansion = -lease_change["bytes"]
                receipt["storage_lease"] = lease_change
            if "emergency_bytes" in arguments:
                receipt["emergency_bytes"] = arguments["emergency_bytes"]
            terms = [(member, term, *key) for key, item in fresh.items()
                     for term in influence.indexes(member, item)]
            if self.ordinary:
                terms.extend(trials.completions(view, fresh.values()))
            encoded, pending, key_sizes = {}, {}, {}
            for key, item in fresh.items():
                if self.ordinary and self.keys is not None:
                    item, pad = self.keys.prepare(item, scope=self.config["scope"])
                    pending[item["key_id"]] = pad
                    key_sizes[key] = len(pad)
                encoded[key] = canonical(item)
            encoded_receipt = canonical(receipt)
            if not self.ordinary:
                record_count = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
                operation_count = db.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
                used = db.execute("SELECT COALESCE(SUM(LENGTH(envelope)),0) FROM records").fetchone()[0]
                used += db.execute("SELECT COALESCE(SUM(LENGTH(receipt)),0) FROM operations").fetchone()[0]
                if db.execute("PRAGMA user_version").fetchone()[0] >= 3:
                    used += db.execute("SELECT COALESCE(SUM(LENGTH(observation)),0) FROM sources").fetchone()[0]
            added = len(encoded_receipt) + sum(map(len, encoded.values())) + lease_bytes
            if self.ordinary:
                # ASCII canonical payloads have exact byte lengths. Fixed
                # attribution covers row keys, collection and B-tree indexes;
                # a separate physical bound covers actual SQLite growth.
                added += len(terms) * capacity.TERM_BYTES
                added += 384 * (1 + len(fresh)) + sum(key_sizes.values())
                added += sum(len(canonical(grant)) + len(identity) + 256 for identity, grant in grants.items())
                old_collection = db.execute("SELECT current_ref,initial_refs FROM collections WHERE member_id=?",
                                            (member,)).fetchone()
                added += len(canonical(current)) + len(canonical(selection)) + 256
                if old_collection is not None:
                    added -= len(old_collection[0]) + len(old_collection[1]) + 256
                reserve = capacity.usage(db, member).emergency
                requested = arguments.get("emergency_bytes", reserve)
                if arguments.get("use_emergency"):
                    if not fresh or added > reserve:
                        return Outcome("rejected", reason="memory_emergency_capacity_exhausted")
                    requested -= added
                control = (not proposed and not changes and not arguments.get("current")
                    and not arguments.get("selection") and not arguments.get("adopt")
                    and not arguments.get("unseal") and (restricted or bool(arguments.get("seal"))))
                # An expired lease remains charged to the pool. Preserve space
                # for withdrawal and emergency writes. Never create a permanent
                # emergency reserve from a temporary extension.
                growth_lease = current_lease if not (control or lease_change or requested < reserve) else None
                withheld = (growth_lease["bytes"] if growth_lease and (
                    requested > reserve or not storage_leases.active(growth_lease, self.clock())) else 0)
                reason = self._ordinary_capacity(db, member, added_bytes=added, reserve_change=requested-reserve,
                    expansion=expansion, key_bytes=sum(len(key) + 4096 for key in pending.values()),
                    control=control, withheld=withheld)
                if reason:
                    return Outcome("rejected", reason=reason)
                capacity.charge(db, member, added, self.clock(), records=len(fresh), operations=1)
                if requested != reserve or expansion:
                    db.execute("UPDATE memory_usage SET emergency=?,extra=extra+? WHERE member_id=?",
                               (requested, expansion, member))
                if lease_change:
                    storage_leases.publish(db, member, lease_change)
                elif (db.execute("PRAGMA user_version").fetchone()[0] < 5
                      and (any("presentation" in item or "require_on" in item for item in selection)
                           or any(item["kind"] in influence.HISTORY for item in proposed))):
                    # Older projections ignore qualifiers and could disclose
                    # a full record or omit required material on downgrade.
                    storage_leases.install(db)
            elif (record_count + len(fresh) > self.profile.max_records
                    or operation_count + 1 > self.profile.max_operations or used + added > self.profile.max_bytes):
                return Outcome("rejected", reason="memory_capacity_exhausted")
            self._upgrade(db)
            if grants:
                self._upgrade_sources(db)
                db.executemany("INSERT INTO sources VALUES (?, ?, ?)",
                               [(member, identity, canonical(grant)) for identity, grant in grants.items()])
                db.execute("INSERT OR REPLACE INTO source_epochs VALUES (?, ?)", (member, epoch + 1))
            if self.ordinary:
                db.executemany("INSERT INTO records(member_id,record_id,revision,envelope,key_bytes) VALUES(?,?,?,?,?)",
                    [(member, *key, value, key_sizes.get(key, 0)) for key, value in encoded.items()])
            else:
                db.executemany("INSERT INTO records VALUES (?, ?, ?, ?, 0)",
                               [(member, *key, value) for key, value in encoded.items()])
            if terms:
                db.executemany("INSERT INTO memory_terms VALUES (?,?,?,?)", terms)
            if flags:
                db.executemany("UPDATE records SET withdrawn=? WHERE member_id=? AND record_id=? AND revision=?", flags)
            db.execute("INSERT OR REPLACE INTO collections VALUES (?, ?, ?, ?)",
                       (member, receipt["committed_head"], canonical(current), canonical(selection)))
            db.execute("INSERT INTO operations VALUES (?, ?, ?, ?)",
                       (member, operation_id, request_hash, encoded_receipt))
            self.checkpoint("memory_before_commit")
            for source in acquired:
                if self.source_authority(context, json_copy(source)) is not True:
                    raise PermissionError("Conversation source authority changed before retention")
            if not self._allowed(context, "commit", arguments, operation_id):
                raise PermissionError("Memory authority changed before commit")
            if self.ordinary:
                check_lease = lease_change if lease_change and lease_change["state"] == "active" else None
                if growth_lease and not withheld:
                    check_lease = growth_lease
                if check_lease and not storage_leases.active(check_lease, self.clock()):
                    db.rollback()
                    return Outcome("rejected", reason="memory_lease_expired")
                if pending:
                    self.keys.persist(pending)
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
            retained = self._records(db, context.principal, [reference]).get((reference["record_id"], reference["revision"]))
            return Outcome("known", retained) if retained and retained["record"] else Outcome("rejected", reason="record_unavailable")

    def lookup(self, context, operation_id):
        if type(operation_id) is not str or ID.fullmatch(operation_id) is None:
            return Outcome("rejected", reason="invalid_operation_id")
        if not self._allowed(context, "lookup", {}, operation_id):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as db:
            original = self._operation(db, context.principal, operation_id)
            if original is None:
                return Outcome("unknown", reason="original_operation_unavailable")
            receipt = json.loads(original["receipt"])
            if receipt.get("operation_state") != "completed":
                return Outcome("unknown", reason="memory_removal_pending")
            return Outcome("known", receipt)

    def operation_complete(self, context, operation_id, result):
        """Compare body-free original evidence without returning or dispatching data."""
        if not isinstance(context, Context) or context.scope != self.config["scope"]:
            return False
        with self._connect() as db:
            original = self._operation(db, context.principal, operation_id)
            return bool(original and json.loads(original["receipt"]) == result
                        and result.get("operation_state") == "completed")

    def _erase_member_keys(self, db, member_id):
        # The durable departure task authorizes erasure. Keep the key references
        # until every unlink and directory sync succeeds, including on retry.
        for row in db.execute("SELECT record_id, revision, envelope FROM records WHERE member_id=?",
                              (member_id,)):
            envelope = json.loads(row["envelope"])
            if "key_id" not in envelope:
                continue
            if self.keys is None:
                raise ValueError("Revision key custody unavailable")
            if (envelope.get("member_id"), envelope.get("record_id"), envelope.get("revision")) != (
                    member_id, row["record_id"], row["revision"]):
                raise ValueError("Memory key ownership differs")
            self.keys.remove_revision(envelope)
        # An interrupted forget moves its key reference from the envelope
        # to the receipt before removing the host key.
        for row in db.execute("SELECT receipt FROM operations WHERE member_id=? AND instr(receipt,?)",
                              (member_id, "key_removal_pending")):
            pending = json.loads(row[0])
            if pending.get("operation_state") == "key_removal_pending":
                if self.keys is None:
                    raise ValueError("Revision key custody unavailable")
                self.keys.finish_removal(pending["key_id"])
        if self.keys is not None:
            self.keys.purge_uncommitted(self.config["scope"], member_id)

    def purge_member(self, context, member_id):
        """Securely delete all retained memory records and indexes for a departed human's member."""
        if type(member_id) is not str or ID.fullmatch(member_id) is None:
            raise ValueError("A stable member identifier is required")
        if (not isinstance(context, Context) or context.scope != self.config["scope"]
                or context.principal == member_id
                or self.authorize(context, "memories", "purge_member", {"member_id": member_id}, None) is not True):
            return Outcome("rejected", reason="not_authorized")
        with self._connect(write=True) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            db.execute("PRAGMA secure_delete=ON")
            if self.ordinary:
                self._erase_member_keys(db, member_id)
            for table in ("records", "operations", "sources", "source_epochs", "collections", "storage_leases"):
                if table in tables:
                    db.execute(f"DELETE FROM {table} WHERE member_id=?", (member_id,))
            if "memory_terms" in tables:
                db.execute("DELETE FROM memory_terms WHERE member_id=?", (member_id,))
            if "memory_usage" in tables:
                db.execute("DELETE FROM memory_usage WHERE member_id=?", (member_id,))
            if "growth" in tables:
                db.execute("DELETE FROM growth WHERE owner=?", (member_id,))
        return Outcome("known", {"member_id": member_id, "purged": True})
