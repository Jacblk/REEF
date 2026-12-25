"""Durable execution behind the brains capability, with no read-side dispatch."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import threading
import time
from uuid import uuid4

from reef.capabilities.contracts import Outcome, json_copy
from reef._foundation import canonical, digest, safe_directory, sqlite_busy_timeout, status_deadline
from reef.members import retention_allows_activity
from reef.brains.contracts import BackendCall, BackendResult, BrainConnection, LegacyRequestLimits, TERMINAL
from reef.brains._impl import operation_receipts, transcripts
from reef.brains._impl.event_capacity import can_admit


class BrainManager:
    @classmethod
    def recovery_snapshot(cls, root, context, *, members, authorize, emit=None, defer=False):
        """Hold a journal barrier and export metadata without creating a manager.

        With emit(section, row), return counts in place of the streamed lists.
        With defer=True, call the yielded reader within the context after
        acquiring all other source barriers.
        """
        from reef.brains._impl.recovery import snapshot

        return snapshot(root, context, members=members, authorize=authorize, emit=emit, defer=defer)

    @classmethod
    def provision(cls, root):
        root = Path(root).absolute()
        safe_directory(root.parent)
        root.mkdir(mode=0o700)
        path = root / "brains.sqlite"
        with path.open("xb"):
            pass
        path.chmod(0o600)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.executescript("""
                PRAGMA synchronous=FULL;
                CREATE TABLE bindings (
                    member_id TEXT PRIMARY KEY, generation INTEGER NOT NULL,
                    connection_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    fingerprint TEXT NOT NULL, profile TEXT NOT NULL,
                    session_id TEXT, turn_id TEXT, state TEXT NOT NULL,
                    active_key TEXT, usage TEXT, reason TEXT);
                CREATE TABLE operations (
                    operation_key TEXT PRIMARY KEY, caller TEXT NOT NULL, scope TEXT NOT NULL,
                    operation_id TEXT NOT NULL, action TEXT NOT NULL, arguments_hash TEXT NOT NULL,
                    member_id TEXT NOT NULL, generation INTEGER NOT NULL,
                    phase TEXT NOT NULL, state TEXT NOT NULL, owner TEXT,
                    target_key TEXT, prompt TEXT, answer TEXT, result TEXT,
                    UNIQUE(caller, scope, operation_id));
                CREATE TABLE events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, member_id TEXT NOT NULL,
                    generation INTEGER NOT NULL, operation_key TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE permissions (
                    member_id TEXT NOT NULL, generation INTEGER NOT NULL, request_id TEXT NOT NULL,
                    operation_key TEXT NOT NULL, options TEXT NOT NULL, resolved INTEGER NOT NULL,
                    PRIMARY KEY(member_id, generation, request_id));
                CREATE INDEX member_events ON events(member_id, generation, sequence);
                PRAGMA user_version=1;
            """)
        return root

    def __init__(self, root, *, members, connections, protocols, authorize,
                 checkpoint=None, clock=time.time_ns, transcript_retention_seconds=None, clear_terminal_content=False):
        if not callable(authorize):
            raise ValueError("An explicit authorization policy is required")
        self.root = safe_directory(root)
        self.path = self.root / "brains.sqlite"
        self.members, self.protocols, self.authorize = members, protocols, authorize
        self.clock, self.checkpoint = clock, checkpoint or (lambda event: None)
        if (transcript_retention_seconds is not None and not callable(transcript_retention_seconds)
                and (type(transcript_retention_seconds) not in (int, float)
                     or not 0 < transcript_retention_seconds <= transcripts.MAX_AGE_SECONDS)):
            raise ValueError("Invalid ordinary transcript retention")
        self.transcript_retention_seconds = transcript_retention_seconds
        if type(clear_terminal_content) is not bool:
            raise ValueError("Invalid terminal retention policy")
        self.clear_terminal_content = clear_terminal_content
        self.instance = uuid4().hex
        self.connections = {}
        self._recovery_only = {}
        for connection in connections:
            if not isinstance(connection, BrainConnection):
                raise ValueError("Invalid connection")
            key = (connection.connection_id, connection.revision)
            if key in self.connections or key in self._recovery_only:
                raise ValueError("Duplicate connection revision")
            try:
                protocols.resolve(connection)
            except LegacyRequestLimits:
                # A pinned pre-upgrade route must not block opening the whole
                # store. Exclude it from new bindings, rotations and repairs.
                with self._connect(opening=True) as db:
                    if not db.execute("SELECT 1 FROM bindings WHERE connection_id=? AND revision=? "
                                      "AND fingerprint=? LIMIT 1", (*key, digest(asdict(connection)))).fetchone():
                        raise
                protocols.resolve(connection, recovery=True)
                self._recovery_only[key] = connection
            else:
                self.connections[key] = connection
        self._ensure_schema()
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="reef-brain")
        # Permission replies and cancellation must not queue behind blocked prompts.
        self._controls = ThreadPoolExecutor(max_workers=4, thread_name_prefix="reef-brain-control")
        self._lock, self._closed = threading.Lock(), False
        self._workers, self._lost_workers = set(), set()

    def _ensure_schema(self):
        # A fresh Core observation constructs a short-lived manager. Check
        # the last migration's index and legacy rows in one read snapshot.
        with self._connect(opening=True) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Unknown brain store version")
            installed = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
            if ({"transcript_retention", "receipt_profiles", "event_identity", "unindexed_events"} <= installed
                    and not db.execute("SELECT 1 FROM events WHERE item_id IS NULL LIMIT 1").fetchone()):
                return
        with self._connect(write=True) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Unknown brain store version")
            transcripts.manager_schema(db)
            operation_receipts.install(db)
            db.execute("CREATE INDEX IF NOT EXISTS operation_events ON events(operation_key)")
            if not any(row["name"] == "item_id" for row in db.execute("PRAGMA table_info(events)")):
                db.execute("ALTER TABLE events ADD COLUMN item_id TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS event_identity ON events(operation_key,item_id)")
            # A pre-upgrade writer omits the identity column. Backfill only
            # those rows, keeping cursor order and the original event intact.
            db.execute("CREATE INDEX IF NOT EXISTS unindexed_events ON events(sequence) WHERE item_id IS NULL")
            while rows := db.execute("SELECT sequence,payload FROM events WHERE item_id IS NULL LIMIT 128").fetchall():
                db.executemany("UPDATE events SET item_id=? WHERE sequence=?",
                               ((json.loads(row["payload"]).get("item_id") or "", row["sequence"]) for row in rows))

    def close(self, wait=True):
        with self._lock:
            self._closed = True
        self._pool.shutdown(wait=wait)
        self._controls.shutdown(wait=wait)

    @classmethod
    def reclaim_outputs(cls, root, harness_root, context, member_id, successor, *, settled):
        """Release superseded Core output only after both journals agree on completion."""
        from reef.brains._impl.output_history import reclaim

        return reclaim(root, harness_root, context, member_id, cls._key(context, successor), settled)

    @classmethod
    def expire_transcripts(cls, root, operations=(), *, now=None):
        """Remove eligible ordinary bodies without ending unresolved effects."""
        with transcripts.database(root, "brains.sqlite") as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                transcripts.manager_schema(db)
                result = transcripts.expire_manager(db, operations, time.time() if now is None else now)
                db.commit()
                return result
            except BaseException:
                db.rollback()
                raise

    @contextmanager
    def _connect(self, write=False, *, opening=False):
        # Retry only snapshot acquisition. No capability, reservation or
        # caller-supplied transaction may be replayed after the yield.
        deadline = status_deadline(5)
        while True:
            timeout = sqlite_busy_timeout(5)
            try:
                db = self._begin(write, opening, timeout)
            except sqlite3.OperationalError as error:
                remaining = deadline - time.monotonic()
                code = getattr(error, "sqlite_errorcode", 0) & 255
                if timeout or remaining <= 0 or code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                time.sleep(min(.01, remaining))
            else:
                break
        with closing(db):
            yield db
            if write:
                db.commit()

    def _begin(self, write, opening, timeout):
        safe_directory(self.root)
        if self.path.is_symlink() or self.path.resolve() != self.path or not self.path.is_file():
            raise ValueError("Brain store is missing or redirected")
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=timeout, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='transcript_retention'").fetchone():
                    transcripts.expire_manager(db, None, self.clock() / 1_000_000_000)
            else:
                # Check expiry in the very snapshot we return. Only due work
                # competes for a writer. Recheck after changing transactions.
                while True:
                    db.execute("BEGIN")
                    if opening and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                                  "AND name='transcript_retention'").fetchone():
                        break
                    if not db.execute("SELECT 1 FROM transcript_retention t "
                                      "JOIN operations o ON o.operation_key=t.operation_key "
                                      "WHERE t.expired=0 AND t.expires<=? LIMIT 1",
                                      (self.clock() / 1_000_000_000,)).fetchone():
                        break
                    db.rollback()
                    db.execute("BEGIN IMMEDIATE")
                    transcripts.expire_manager(db, None, self.clock() / 1_000_000_000)
                    db.commit()
            return db
        except BaseException:
            db.close()
            raise

    def _allowed(self, context, action, arguments, operation_id=None, *, observe=False):
        try:
            return self.authorize(context, "brains", action, json_copy(arguments), operation_id) is True
        except Exception:
            if observe:
                raise
            return False

    def _member(self, context, member_id, *, effect=False, observe=False):
        result = self.members.execute(context, "read", {"member_id": member_id}, None)
        if observe and result.status == "unknown":
            raise OSError("Member authority unavailable")
        if result.status != "known":
            return None
        member = result.result["member"]
        if member["identity_state"] not in ({"registered"} if effect else {"registered", "removed"}):
            return None
        if effect and not retention_allows_activity(member, self.clock()):
            return None
        return member

    @staticmethod
    def _key(context, operation_id):
        return digest([context.principal, context.scope, operation_id])

    @staticmethod
    def _binding(db, member_id):
        return db.execute("SELECT * FROM bindings WHERE member_id=?", (member_id,)).fetchone()

    @staticmethod
    def _operation(db, key):
        return db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone()

    def _profile(self, binding):
        key = (binding["connection_id"], binding["revision"])
        connection = self.connections.get(key) or self._recovery_only.get(key)
        if connection is None or digest(asdict(connection)) != binding["fingerprint"]:
            raise ValueError("Pinned connection configuration unavailable")
        return connection

    def _original_backend(self, connection):
        if (connection.connection_id, connection.revision) in self._recovery_only:
            return self.protocols.resolve(connection, recovery=True)
        return self.protocols.resolve(connection)

    def _can_dispatch(self, binding, action):
        return (action in {"interrupt", "resume"}
                or (binding["connection_id"], binding["revision"]) not in self._recovery_only)

    def _dispatch_lost(self, operation):
        if operation["phase"] != "dispatched":
            return False
        if operation["owner"] != self.instance:
            return True
        # The worker may have lost its final write after an external effect.
        # Preserve the dispatch record and require original-turn recovery.
        with self._lock:
            return operation["operation_key"] in self._lost_workers

    def _view(self, db, binding):
        state = binding["state"]
        if binding["active_key"]:
            operation = self._operation(db, binding["active_key"])
            if self._dispatch_lost(operation):
                state = "unknown"
        return {"member_id": binding["member_id"], "generation": binding["generation"],
                "connection": json.loads(binding["profile"]), "state": state,
                "session_id": binding["session_id"], "turn_id": binding["turn_id"],
                "usage": json.loads(binding["usage"]) if binding["usage"] else None,
                "reason": binding["reason"]}

    def _observe(self, db, operation):
        if operation["phase"] == "settled" and operation["result"]:
            return Outcome("known", operation_receipts.decode(db, operation))
        binding = self._binding(db, operation["member_id"])
        state = operation["state"]
        if self._dispatch_lost(operation):
            state = "unknown"
        return Outcome("known", {"brain": self._view(db, binding), "operation_state": state})

    def lookup(self, context, operation_id):
        if not self._allowed(context, "lookup", {}, operation_id):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as db:
            operation = self._operation(db, self._key(context, operation_id))
            if operation is None:
                return Outcome("unknown", reason="operation_not_found")
            if self._member(context, operation["member_id"]) is None:
                return Outcome("rejected", reason="member_unavailable")
            return self._observe(db, operation)

    def execute(self, context, action, arguments, operation_id):
        if not self._allowed(context, action, arguments, operation_id):
            return Outcome("rejected", reason="not_authorized")
        member_id = arguments["member_id"]
        if self._member(context, member_id, effect=action not in {"read", "events"}) is None:
            return Outcome("rejected", reason="member_unavailable")
        if action in {"read", "events"}:
            return self._read(action, arguments)
        key = self._key(context, operation_id)
        with self._connect(write=action == "open") as db:
            original = self._operation(db, key)
            if original:
                if original["action"] != action or original["arguments_hash"] != digest(arguments):
                    return Outcome("rejected", reason="operation_conflict")
                if original["phase"] != "queued":
                    if not self._recheck_local_open(db, original):
                        return self._observe(db, original)
        if original is None:
            result = self._reserve(context, action, arguments, operation_id, key)
            if result is not None:
                return result
        self.checkpoint("reserved")
        self._schedule(context, action, arguments, operation_id, key)
        return self.lookup(context, operation_id)

    def _recheck_local_open(self, db, original):
        """An explicit same-ID open may repeat a purely local session check.

        Never retry a dispatched intent, a remote open, or a turn. Only the
        trusted embedding that owns the session factory can opt into this.
        """
        if (original["action"] != "open" or original["phase"] != "settled"
                or original["state"] != "unknown" or not original["result"]):
            return False
        binding = self._binding(db, original["member_id"])
        if (not binding or binding["active_key"] != original["operation_key"]
                or binding["generation"] != original["generation"]
                or binding["state"] != "unknown" or binding["reason"] != "backend_outcome_unavailable"
                or binding["turn_id"] is not None or binding["session_id"] is not None):
            return False
        if not self._can_dispatch(binding, "open"):
            return False
        backend = self.protocols.resolve(self._profile(binding))
        if getattr(backend, "local_open_check", False) is not True:
            return False
        db.execute("UPDATE operations SET phase='queued',state='queued',owner=NULL WHERE operation_key=?",
                   (original["operation_key"],))
        db.execute("UPDATE bindings SET state='queued',reason=NULL WHERE member_id=?", (original["member_id"],))
        return True

    def _read(self, action, arguments):
        with self._connect() as db:
            binding = self._binding(db, arguments["member_id"])
            if binding is None:
                if action == "events":
                    return Outcome("rejected", reason="brain_unbound")
                return Outcome("known", {"brain": {"member_id": arguments["member_id"],
                                                    "generation": 0, "state": "unbound"}})
            if action == "read":
                return Outcome("known", {"brain": self._view(db, binding)})
            if arguments["generation"] > binding["generation"]:
                return Outcome("rejected", reason="stale_generation")
            rows = db.execute("SELECT sequence,payload FROM events WHERE member_id=? AND generation=? "
                              "AND sequence>? ORDER BY sequence LIMIT ?", (arguments["member_id"],
                              arguments["generation"], arguments["cursor"], arguments["limit"] + 1)).fetchall()
            events, size = [], 0
            for row in rows[:arguments["limit"]]:
                event = {"cursor": row["sequence"], **json.loads(row["payload"])}
                length = len(json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                if size + length > 20000:
                    break
                events.append(event)
                size += length
            return Outcome("known", {"events": events,
                "next_cursor": events[-1]["cursor"] if events else arguments["cursor"],
                "has_more": len(rows) > len(events)})

    def _reserve(self, context, action, arguments, operation_id, key):
        member_id = arguments["member_id"]
        with self._connect(write=True) as db:
            prior = self._operation(db, key)
            if prior:
                if prior["action"] != action or prior["arguments_hash"] != digest(arguments):
                    return Outcome("rejected", reason="operation_conflict")
                return self._observe(db, prior)
            binding = self._binding(db, member_id)
            if action == "bind":
                return self._bind(db, context, arguments, operation_id, key, binding)
            if action == "rotate":
                return self._rotate(db, context, arguments, operation_id, key, binding)
            if action == "repair":
                return self._repair(db, context, arguments, operation_id, key, binding)
            if binding is None:
                return Outcome("rejected", reason="brain_unbound")
            if binding["generation"] != arguments["generation"]:
                return Outcome("rejected", reason="stale_generation")
            if not self._can_dispatch(binding, action):
                return Outcome("rejected", reason="connection_unavailable")
            try:
                connection = self._profile(binding)
                self._original_backend(connection)
            except ValueError:
                return Outcome("rejected", reason="connection_unavailable")
            capability = {"interrupt": "interrupt", "respond": "permissions", "resume": "resume"}.get(action)
            if capability and capability not in connection.capabilities:
                return Outcome("rejected", reason="unsupported_capability")
            active = self._operation(db, binding["active_key"]) if binding["active_key"] else None
            if (action in {"interrupt", "resume"} and "expected_turn_id" in arguments
                    and (active is None or active["operation_id"] != arguments["expected_turn_id"])):
                return Outcome("rejected", reason="stale_turn")
            busy = active is not None and active["state"] not in TERMINAL | {"ready"}
            if action == "open" and (binding["session_id"] is not None or busy):
                return Outcome("rejected", reason="session_already_open")
            if action == "submit" and (binding["session_id"] is None or busy):
                return Outcome("rejected", reason="session_not_ready")
            if action in {"interrupt", "respond"} and not busy:
                return Outcome("rejected", reason="no_active_turn")
            if action == "respond":
                permission = db.execute("SELECT * FROM permissions WHERE member_id=? AND generation=? "
                    "AND request_id=?", (member_id, binding["generation"], arguments["request_id"])).fetchone()
                if (permission is None or permission["resolved"] or
                        permission["operation_key"] != binding["active_key"]):
                    return Outcome("rejected", reason="stale_permission")
                response = arguments["response"]
                options = json.loads(permission["options"])
                if not (response == {"cancelled": True} or
                        set(response) == {"option_id"} and response["option_id"] in options):
                    return Outcome("rejected", reason="invalid_permission_response")
            if action not in {"open", "submit", "interrupt", "respond", "resume"}:
                return Outcome("rejected", reason="invalid_action")
            target = binding["active_key"] if action in {"interrupt", "respond", "resume"} else None
            if target and action != "interrupt" and transcripts.manager_expired(db, target):
                return Outcome("rejected", reason="transcript_expired")
            if target and db.execute("SELECT 1 FROM operations WHERE target_key=? AND "
                    "action=? AND phase!='settled'", (target, action)).fetchone():
                return Outcome("rejected", reason="control_operation_pending")
            if action == "submit":
                # Let an old journal shrink before charging the next turn.
                # Only advance legacy storage on a new submission attempt.
                headroom = transcripts.MANAGER_RESERVE_BYTES + transcripts.MANAGER_TURN_BYTES
                operation_receipts.compact_legacy(db, member_id, self.root, headroom)
            seconds = None
            if action == "submit" and self.transcript_retention_seconds is not None:
                seconds = (self.transcript_retention_seconds(member_id)
                           if callable(self.transcript_retention_seconds) else self.transcript_retention_seconds)
                if seconds is not None:
                    if type(seconds) not in (int, float) or not 0 < seconds <= transcripts.MAX_AGE_SECONDS:
                        raise ValueError("Invalid ordinary transcript retention")
            if not self._output_fits(db, action, key, active):
                return Outcome("rejected", reason="event_storage_unavailable")
            db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                key, context.principal, context.scope, operation_id, action, digest(arguments),
                member_id, binding["generation"], "queued", "queued", None, target,
                None if self.clear_terminal_content else arguments.get("prompt"), None, None))
            if seconds is not None:
                db.execute("INSERT INTO transcript_retention(operation_key,expires) VALUES (?,?)",
                           (key, self.clock() / 1_000_000_000 + seconds))
            if action == "respond":
                db.execute("UPDATE permissions SET resolved=1 WHERE member_id=? AND generation=? AND request_id=?",
                           (member_id, binding["generation"], arguments["request_id"]))
            if action in {"open", "submit"}:
                db.execute("UPDATE bindings SET active_key=?,state='queued',turn_id=?,usage=NULL,reason=NULL "
                           "WHERE member_id=?", (key, operation_id if action == "submit" else None, member_id))
        return None

    def _bind(self, db, context, arguments, operation_id, key, binding):
        member_id = arguments["member_id"]
        if context.principal == member_id:
            return Outcome("rejected", reason="management_required")
        generation = binding["generation"] if binding else 0
        if arguments["expected_generation"] != generation:
            return Outcome("rejected", reason="stale_generation")
        if binding and binding["active_key"]:
            active = self._operation(db, binding["active_key"])
            if active["state"] not in TERMINAL | {"ready"}:
                return Outcome("rejected", reason="active_brain_unresolved")
        if binding and db.execute("SELECT 1 FROM operations WHERE member_id=? AND generation=? "
                                  "AND phase!='settled'", (member_id, generation)).fetchone():
            return Outcome("rejected", reason="control_operation_pending")
        connection = self.connections.get((arguments["connection_id"], arguments["revision"]))
        if connection is None:
            return Outcome("rejected", reason="connection_unavailable")
        if not self._allowed(context, "bind", arguments, operation_id):
            return Outcome("rejected", reason="not_authorized")
        # A generation change fences all callbacks and approvals from the old runtime.
        db.execute("INSERT OR REPLACE INTO bindings VALUES (?,?,?,?,?,?,NULL,NULL,'bound',NULL,NULL,NULL)",
                   (member_id, generation + 1, connection.connection_id, connection.revision,
                    digest(asdict(connection)), canonical(connection.public())))
        result = {"brain": self._view(db, self._binding(db, member_id)), "operation_state": "completed"}
        db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            key, context.principal, context.scope, operation_id, "bind", digest(arguments), member_id,
            generation + 1, "settled", "completed", self.instance, None, None, None,
            operation_receipts.encode(db, result)))
        return Outcome("known", result)

    def recover_inference(self, context, member_id, original, generation, effect, *, resume_id=None):
        """Reconcile a lost worker under exclusive host ownership. Dispatch remains unknown."""
        if context.principal == member_id or self._member(context, member_id, effect=True) is None:
            return False
        key = self._key(context, original)
        with self._connect(write=True) as db:
            binding, active = self._binding(db, member_id), self._operation(db, key)
            if (not binding or binding["generation"] != generation or binding["active_key"] != key
                    or binding["turn_id"] != original or not active or active["action"] != "submit"
                    or active["member_id"] != member_id or active["generation"] != generation
                    or active["state"] in TERMINAL or transcripts.manager_expired(db, key)):
                return False
            worker = self._operation(db, self._key(context, resume_id)) if resume_id else active
            if resume_id and (not worker or worker["target_key"] != key or worker["action"] != "resume"
                              or worker["member_id"] != member_id or worker["generation"] != generation):
                return False
            lost = self._dispatch_lost(worker) and worker["state"] == "running" and not worker["result"]
            unreported = (worker["phase"] == "settled" and worker["state"] == active["state"] == "unknown"
                          and binding["reason"] == "backend_outcome_unavailable" and effect["state"] == "active")
            if (not (lost or unreported) or db.execute(
                        "SELECT 1 FROM operations WHERE member_id=? AND generation=? AND phase!='settled' "
                        "AND operation_key NOT IN (?,?)", (member_id, generation, key, worker["operation_key"])).fetchone()):
                return False
            connection = self._profile(binding)
            args = {"member_id": member_id, "connection_id": connection.connection_id,
                    "revision": connection.revision, "expected_generation": generation}
            recover = getattr(self._original_backend(connection), "recover_inference", None)
            if not callable(recover) or not self._allowed(context, "rotate", args, worker["operation_id"]):
                return False
            call = BackendCall(connection, member_id, generation, binding["session_id"], original,
                               worker["operation_id"], context=context, original_operation_id=original)
            result = recover(call, effect)
            if (not isinstance(result, BackendResult) or result.state != "unknown" or not result.confirms_turn
                    or result.turn_id != original):
                return False
            if lost:
                self._finish(worker["operation_key"], generation, result, transaction=db)
            return True

    def _rotate(self, db, context, arguments, operation_id, key, binding):
        """Retain an unknown receipt while a trusted local adapter fences dispatch.

        This is separate from ordinary binding: unknown never becomes terminal.
        The optional adapter hook must perform only bounded local synchronization,
        never model, guest, credential, or network work while this transaction holds.
        """
        member_id = arguments["member_id"]
        if context.principal == member_id:
            return Outcome("rejected", reason="management_required")
        if binding is None or arguments["expected_generation"] != binding["generation"]:
            return Outcome("rejected", reason="stale_generation")
        active = self._operation(db, binding["active_key"]) if binding["active_key"] else None
        if (active is None or active["action"] != "submit" or active["state"] != "unknown"
                or active["phase"] != "settled" or not active["result"]):
            return Outcome("rejected", reason="rotation_requires_settled_unknown")
        if db.execute("SELECT 1 FROM operations WHERE member_id=? AND generation=? AND phase!='settled'",
                      (member_id, binding["generation"])).fetchone():
            return Outcome("rejected", reason="control_operation_pending")
        connection = self.connections.get((arguments["connection_id"], arguments["revision"]))
        try:
            original_connection = self._profile(binding)
            backend = self._original_backend(original_connection)
            if connection is None:
                raise ValueError("Missing target connection")
            self.protocols.resolve(connection)
        except ValueError:
            return Outcome("rejected", reason="connection_unavailable")
        fence = getattr(backend, "fence", None)
        if not callable(fence):
            return Outcome("rejected", reason="runtime_fencing_unsupported")

        def guard(action, details):
            return (action == "rotate" and details == {}
                    and self._allowed(context, "rotate", arguments, operation_id))

        if not guard("rotate", {}):
            return Outcome("rejected", reason="not_authorized")
        call = BackendCall(original_connection, member_id, binding["generation"], binding["session_id"],
            binding["turn_id"], operation_id, context=context, original_operation_id=active["operation_id"])
        try:
            fenced = fence(call, guard=guard)
        except Exception:
            return Outcome("rejected", reason="runtime_fence_unavailable")
        if fenced is not True:
            return Outcome("rejected", reason="runtime_not_quiescent")
        if not guard("rotate", {}):
            return Outcome("rejected", reason="not_authorized")
        previous = operation_receipts.decode(db, active)
        # A confirmed fence ends local work. The original unknown result
        # and effect identities must survive even when its content is cleared.
        if self.clear_terminal_content:
            transcripts.close_manager(db, active["operation_key"])
        db.execute("INSERT OR REPLACE INTO bindings VALUES (?,?,?,?,?,?,NULL,NULL,'bound',NULL,NULL,NULL)",
            (member_id, binding["generation"] + 1, connection.connection_id, connection.revision,
             digest(asdict(connection)), canonical(connection.public())))
        result = {"brain": self._view(db, self._binding(db, member_id)), "operation_state": "completed",
            "previous_brain": previous["brain"], "previous_operation": {
                "principal": active["caller"], "scope": active["scope"], "capability": "brains",
                "version": 1, "operation_id": active["operation_id"]}}
        db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            key, context.principal, context.scope, operation_id, "rotate", digest(arguments), member_id,
            binding["generation"] + 1, "settled", "completed", self.instance, active["operation_key"],
            None, None, operation_receipts.encode(db, result)))
        return Outcome("known", result)

    def _repair(self, db, context, arguments, operation_id, key, binding):
        """Prepare a local held-turn repair, then atomically publish its binding.

        The adapter hook may record an idempotent local preparation. It must not
        invoke a model or credentials, resume work, or read this manager while
        its transaction is held. Preparation alone cannot authorize a new route;
        the committed binding and a later explicit resume are both required.
        """
        member_id = arguments["member_id"]
        if context.principal == member_id:
            return Outcome("rejected", reason="management_required")
        if binding is None or arguments["expected_generation"] != binding["generation"]:
            return Outcome("rejected", reason="stale_generation")
        active = self._operation(db, binding["active_key"]) if binding["active_key"] else None
        if (active is None or active["action"] != "submit" or active["state"] != "held"
                or active["phase"] != "settled" or not active["result"]):
            return Outcome("rejected", reason="repair_requires_settled_hold")
        if db.execute("SELECT 1 FROM operations WHERE member_id=? AND generation=? AND phase!='settled'",
                      (member_id, binding["generation"])).fetchone():
            return Outcome("rejected", reason="control_operation_pending")
        connection = self.connections.get((arguments["connection_id"], arguments["revision"]))
        try:
            original_connection = self._profile(binding)
            backend = self._original_backend(original_connection)
            if connection is None:
                raise ValueError("Missing target connection")
            if self.protocols.resolve(connection) is not backend:
                return Outcome("rejected", reason="runtime_repair_unsupported")
        except ValueError:
            return Outcome("rejected", reason="connection_unavailable")
        repair = getattr(backend, "repair", None)
        if not callable(repair):
            return Outcome("rejected", reason="runtime_repair_unsupported")

        def guard(action, details):
            return (action == "repair" and details == {}
                    and self._allowed(context, "repair", arguments, operation_id)
                    and self._member(context, member_id, effect=True) is not None)

        if not guard("repair", {}):
            return Outcome("rejected", reason="not_authorized")
        call = BackendCall(original_connection, member_id, binding["generation"], binding["session_id"],
            binding["turn_id"], operation_id, context=context, original_operation_id=active["operation_id"])
        try:
            prepared = repair(call, connection, guard=guard)
        except Exception:
            return Outcome("rejected", reason="runtime_repair_unavailable")
        if prepared is not True:
            return Outcome("rejected", reason="runtime_not_quiescent")
        self.checkpoint("repair_prepared")
        if not guard("repair", {}):
            return Outcome("rejected", reason="not_authorized")
        db.execute("UPDATE bindings SET connection_id=?,revision=?,fingerprint=?,profile=? WHERE member_id=?",
            (connection.connection_id, connection.revision, digest(asdict(connection)),
             canonical(connection.public()), member_id))
        result = {"brain": self._view(db, self._binding(db, member_id)), "operation_state": "completed",
            "previous_connection": original_connection.public(), "previous_operation": {
                "principal": active["caller"], "scope": active["scope"], "capability": "brains",
                "version": 1, "operation_id": active["operation_id"]}}
        db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            key, context.principal, context.scope, operation_id, "repair", digest(arguments), member_id,
            binding["generation"], "settled", "completed", self.instance, active["operation_key"],
            None, None, operation_receipts.encode(db, result)))
        return Outcome("known", result)

    def _schedule(self, context, action, arguments, operation_id, key):
        with self._lock:
            if self._closed or key in self._workers:
                return
            pool = self._controls if action in {"interrupt", "respond", "resume"} else self._pool
            pool.submit(self._worker, context, action, arguments, operation_id, key)
            self._workers.add(key)

    def _worker(self, context, action, arguments, operation_id, key):
        try:
            self._run(context, action, arguments, operation_id, key)
        except BaseException:
            # Preserve the loss signal without retaining a Future, its
            # traceback and the request body for the life of this manager.
            with self._lock:
                self._lost_workers.add(key)
            raise
        finally:
            with self._lock:
                self._workers.discard(key)

    def _guard(self, context, action, arguments, operation_id, generation, check_action, check_arguments):
        observe = check_action == "model_request"
        if not self._allowed(context, action, arguments, operation_id, observe=observe):
            return False
        if self._member(context, arguments["member_id"], effect=True, observe=observe) is None:
            return False
        with self._connect() as db:
            binding = self._binding(db, arguments["member_id"])
            if binding is None or binding["generation"] != generation:
                return False
            operation = self._operation(db, self._key(context, operation_id))
            if operation is None or operation["phase"] != "dispatched" or operation["state"] in TERMINAL:
                return False
            if (transcripts.manager_expired(db, operation["target_key"] or operation["operation_key"])
                    and not (action == "interrupt" and check_action == "interrupt")):
                return False
            if action in {"open", "submit"} and binding["active_key"] != operation["operation_key"]:
                return False
            if action == "resume" and "expected_turn_id" in arguments and (
                    operation["target_key"] != binding["active_key"]):
                return False
            if action in {"respond", "interrupt"}:
                original = self._operation(db, operation["target_key"])
                if original is None or original["state"] in TERMINAL or binding["active_key"] != original["operation_key"]:
                    return False
            try:
                self._profile(binding)
            except ValueError:
                return False
        if check_action == "tool":
            return self._allowed(context, "tool", {**check_arguments,
                "member_id": arguments["member_id"], "generation": generation}, operation_id)
        return True

    def _output_fits(self, db, action, key, original):
        if action == "submit":
            return can_admit(db, self.root, key)
        if (action in {"respond", "resume"} and original and original["action"] == "submit"
                and original["state"] not in TERMINAL):
            return can_admit(db, self.root, original["operation_key"], continuing=True)
        return True

    def _history(self, db, member_id, generation):
        history = []
        for row in db.execute("""
                SELECT operation_key,prompt,answer FROM operations
                WHERE member_id=? AND generation=? AND action='submit'
                  AND state='completed' AND prompt IS NOT NULL ORDER BY rowid
                """, (member_id, generation)):
            # Old journals have a materialized answer. New turns keep one
            # copy in ordered events until their transcript is reclaimed.
            answer = row["answer"]
            if answer is None:
                answer = self._answer(db, row["operation_key"])
            history.extend(({"role": "user", "content": row["prompt"]},
                            {"role": "assistant", "content": answer}))
        return tuple(history)

    def _run(self, context, action, arguments, operation_id, key):
        with self._connect(write=True) as db:
            operation = self._operation(db, key)
            if operation["phase"] != "queued":
                return
            # Only an actual queued retry can supersede a failed worker.
            # A duplicate scheduled after a lost dispatch must leave it unknown.
            with self._lock:
                self._lost_workers.discard(key)
            binding = self._binding(db, operation["member_id"])
            generation = operation["generation"]
            if generation != binding["generation"]:
                return
            target = self._operation(db, operation["target_key"]) if operation["target_key"] else None
            if not self._can_dispatch(binding, action):
                # A pre-upgrade reservation can outlive its process. It is
                # still queued, so no adapter has received this operation.
                return self._finish(key, generation, BackendResult("failed",
                    session_id=binding["session_id"], turn_id=binding["turn_id"],
                    reason="connection_unavailable"), transaction=db)
            if not self._output_fits(db, action, key, target):
                # Space can disappear after queuing, including during credential
                # recovery. Record a known failure before any dispatch intent.
                if action == "respond" and target["state"] == "waiting_permission":
                    db.execute("UPDATE permissions SET resolved=0 WHERE operation_key=? AND request_id=?",
                               (operation["target_key"], arguments["request_id"]))
                return self._finish(key, generation, BackendResult("failed",
                    session_id=binding["session_id"], turn_id=binding["turn_id"],
                    reason="event_storage_unavailable"), transaction=db)
            connection = self._profile(binding)
            history = (self._history(db, operation["member_id"], generation)
                       if action == "submit" and not self.clear_terminal_content else ())
            turn_id = binding["turn_id"]
            original_operation_id = operation_id if action == "submit" else None
            if target and target["action"] == "submit":
                original_operation_id = target["operation_id"]
            if action == "resume" and target and target["state"] in TERMINAL | {"ready", "auth_required"}:
                turn_id = None
            call = BackendCall(connection, operation["member_id"], generation, binding["session_id"],
                               turn_id, operation_id, history, context, original_operation_id)
            db.execute("UPDATE operations SET phase='dispatched',state='running',owner=? WHERE operation_key=?",
                       (self.instance, key))
            if action in {"open", "submit"}:
                db.execute("UPDATE bindings SET state='running' WHERE member_id=?", (operation["member_id"],))
        # Deliberately outside the handler: external process loss here leaves a one-way intent.
        self.checkpoint("dispatch_intent")
        guard = lambda check_action, check_arguments: self._guard(context, action, arguments, operation_id,
                                                                generation, check_action, check_arguments)
        def emit(event):
            self._emit(context, key, generation, event)

        def emit_outputs(events):
            with self._connect(write=True) as db:
                for event in events:
                    self._emit(context, key, generation, event, transaction=db)

        emit.outputs = emit_outputs
        try:
            if not guard(action, arguments):
                result = BackendResult("failed", reason="not_authorized")
            else:
                backend = self._original_backend(connection)
                if action == "submit":
                    result = backend.submit(call, arguments["prompt"], emit, guard)
                elif action == "respond":
                    result = backend.respond(call, arguments["request_id"], arguments["response"], emit, guard)
                else:
                    result = getattr(backend, action)(call, emit, guard)
                if not isinstance(result, BackendResult):
                    raise ValueError("Invalid adapter result")
        except Exception:
            result = BackendResult("unknown", reason="backend_outcome_unavailable")
        self.checkpoint("backend_returned")
        self._finish(key, generation, result)

    def _emit(self, context, key, generation, event, *, transaction=None):
        event = json_copy(event, 8192)
        kind = event.get("kind")
        if kind == "output":
            if (set(event) not in ({"kind", "text"}, {"kind", "text", "item_id"})
                    or type(event["text"]) is not str):
                raise ValueError("Invalid output event")
            if "item_id" in event and (type(event["item_id"]) is not str
                    or not 1 <= len(event["item_id"]) <= 200
                    or not event["item_id"].isprintable()):
                raise ValueError("Invalid output identity")
        elif kind == "permission":
            if (set(event) != {"kind", "request_id", "description", "options"}
                    or type(event["request_id"]) is not str or not event["request_id"]
                    or len(event["request_id"]) > 200 or type(event["description"]) is not str
                    or type(event["options"]) is not list or not 1 <= len(event["options"]) <= 16):
                raise ValueError("Invalid permission event")
            for option in event["options"]:
                if (type(option) is not dict or set(option) != {"option_id", "kind", "label"}
                        or any(type(value) is not str or len(value) > 500 for value in option.values())):
                    raise ValueError("Invalid permission option")
        else:
            raise ValueError("Unsupported event kind")
        with self._connect(write=True) if transaction is None else nullcontext(transaction) as db:
            source = self._operation(db, key)
            operation = source
            if source["action"] in {"respond", "resume", "interrupt"}:
                operation = self._operation(db, source["target_key"]) if source["target_key"] else None
            if operation is None:
                raise PermissionError("Missing original turn")
            if transcripts.manager_expired(db, operation["operation_key"]):
                return
            binding = self._binding(db, operation["member_id"])
            key = operation["operation_key"]
            if binding["generation"] != generation or binding["active_key"] != key:
                raise PermissionError("Stale runtime event")
            if source["phase"] != "dispatched" or operation["state"] in TERMINAL:
                raise PermissionError("Closed operation")
            if kind == "output" and self.clear_terminal_content:
                event.pop("text")
                event["content_cleared"] = True
            if kind == "output" and "item_id" in event:
                for row in db.execute("SELECT payload FROM events WHERE operation_key=? AND item_id=?",
                                      (key, event["item_id"])):
                    previous = json.loads(row[0])
                    if previous.get("item_id") == event["item_id"]:
                        if previous != event:
                            raise ValueError("Conflicting output identity")
                        return
            if self._member(context, operation["member_id"], effect=True) is None:
                raise ValueError("Member unavailable")
            if kind == "permission":
                options = [option["option_id"] for option in event["options"]]
                if len(set(options)) != len(options):
                    raise ValueError("Duplicate permission option")
                db.execute("INSERT INTO permissions VALUES (?,?,?,?,?,0)", (operation["member_id"], generation,
                    event["request_id"], key, canonical(options)))
                db.execute("UPDATE bindings SET state='waiting_permission' WHERE member_id=?", (operation["member_id"],))
                db.execute("UPDATE operations SET state='waiting_permission' WHERE operation_key=?", (key,))
            # Store the same UTF-8 representation that passed the frame check.
            # Event JSON is read as data, never used as an operation digest.
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            db.execute("INSERT INTO events(member_id,generation,operation_key,payload,item_id) VALUES (?,?,?,?,?)",
                       (operation["member_id"], generation, key, payload, event.get("item_id", "")))

    def _finish(self, key, generation, result, *, transaction=None):
        with self._connect(write=True) if transaction is None else nullcontext(transaction) as db:
            operation = self._operation(db, key)
            binding = self._binding(db, operation["member_id"])
            if binding["generation"] != generation:
                return
            if operation["phase"] == "settled" and operation["state"] in TERMINAL:
                return
            target = operation["target_key"]
            controls = operation["action"] in {"respond", "interrupt", "resume"}
            original = self._operation(db, target) if target else None
            # Expiry scrubs the prompt, but cannot make an undelivered
            # reservation uncertain. There is no harness turn to resume.
            unsent_failure = (operation["action"] == "submit" and operation["phase"] == "queued"
                              and result.state == "failed")
            if (not unsent_failure and transcripts.manager_expired(db, target or key)
                    and not (operation["action"] == "interrupt" and result.state == "cancelled" and result.confirms_turn)):
                retained = original or operation
                result = BackendResult(retained["state"] if retained["state"] in TERMINAL else "held",
                    session_id=result.session_id, turn_id=result.turn_id, usage=result.usage,
                    reason="transcript_expired", confirms_turn=result.confirms_turn)
            if (operation["action"] == "resume" and original and original["action"] == "submit"
                    and original["state"] not in TERMINAL | {"auth_required"} and result.state == "ready"):
                result = BackendResult("unknown", session_id=result.session_id, turn_id=result.turn_id,
                                       reason="original_turn_unresolved")
            apply = not controls
            if (original and target == binding["active_key"] and original["state"] not in TERMINAL
                    and result.confirms_turn):
                apply = operation["action"] == "resume" or result.state in TERMINAL | {"held"}
            # A ready session already has its own final receipt. A later
            # recovery observes the session under its own operation ID.
            reconcile = controls and apply and original["state"] != "ready"
            if apply:
                db.execute("UPDATE bindings SET state=?,session_id=COALESCE(?,session_id),"
                    "turn_id=COALESCE(?,turn_id),usage=?,reason=? WHERE member_id=?", (result.state,
                    result.session_id, result.turn_id, canonical(result.usage) if result.usage is not None else None,
                    result.reason, operation["member_id"]))
                if controls and not reconcile:
                    db.execute("UPDATE bindings SET active_key=? WHERE member_id=?", (key, operation["member_id"]))
                if reconcile:
                    # A confirmed resume can move an auth-required submit past
                    # its unsent state. The original must no longer be queued
                    # for replay after the adapter records an uncertain send.
                    resolved_queue = original["phase"] == "queued" and result.state in {"unknown", "held", "waiting_permission"}
                    phase = "settled" if resolved_queue or result.state in TERMINAL | {"ready"} else original["phase"]
                    db.execute("UPDATE operations SET state=?,phase=?,owner=? WHERE operation_key=?",
                               (result.state, phase, self.instance, target))
            # auth_required is an adapter guarantee that no task effect was sent.
            # Only explicit replay of this exact operation may retry after login.
            phase = "queued" if result.state == "auth_required" else "settled"
            db.execute("UPDATE operations SET state=?,phase=? WHERE operation_key=?",
                       (result.state, phase, key))
            if result.state in TERMINAL and apply:
                db.execute("UPDATE permissions SET resolved=1 WHERE operation_key=?", (target or key,))
                if self.clear_terminal_content:
                    transcripts.close_manager(db, target or key)
            snapshot = {"brain": self._view(db, self._binding(db, operation["member_id"])),
                        "operation_state": result.state}
            if result.provider_observation is not None:
                snapshot["provider_observation"] = result.provider_observation
            saved = operation_receipts.encode(db, snapshot)
            db.execute("UPDATE operations SET result=? WHERE operation_key=?", (saved, key))
            if reconcile:
                db.execute("UPDATE operations SET result=? WHERE operation_key=?", (saved, target))
        if reconcile and transaction is None:
            # Clear a lost-worker marker only after the confirmation commits.
            with self._lock:
                self._lost_workers.discard(target)

    @staticmethod
    def _answer(db, key):
        return "".join(json.loads(row[0]).get("text", "") for row in db.execute(
            "SELECT payload FROM events WHERE operation_key=? ORDER BY sequence", (key,)))

    @classmethod
    def purge_member(cls, root, harness_root, member_id):
        """Delete durable brain, harness, and opt-in session data for a departed human's member."""
        import os
        import re
        import shutil
        import stat
        from reef._foundation import check_sqlite_sidecars
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            raise ValueError("A stable member identifier is required")
        root = safe_directory(root)
        harness_root = safe_directory(harness_root)

        def _verify_db(db_path):
            info = db_path.lstat()
            if (db_path.is_symlink() or db_path.resolve() != db_path
                    or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                raise PermissionError("Brain database is missing or redirected")
            if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
                raise PermissionError("Brain database permissions differ")
            check_sqlite_sidecars(db_path)

        brains_db = root / "brains.sqlite"
        if os.path.lexists(brains_db):
            _verify_db(brains_db)
            with closing(sqlite3.connect(brains_db.as_uri() + "?mode=rw", uri=True, timeout=5,
                                         isolation_level=None)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA synchronous=FULL")
                db.execute("PRAGMA secure_delete=ON")
                db.execute("BEGIN IMMEDIATE")
                try:
                    op_keys = [row[0] for row in db.execute(
                        "SELECT operation_key FROM operations WHERE member_id=?", (member_id,))]
                    tables = {row[0] for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")}
                    if "transcript_retention" in tables and op_keys:
                        db.executemany("DELETE FROM transcript_retention WHERE operation_key=?",
                                       [(key,) for key in op_keys])
                    if "receipt_profiles" in tables and op_keys:
                        operation_receipts.purge_profiles(db, member_id)
                    db.execute("DELETE FROM permissions WHERE member_id=?", (member_id,))
                    db.execute("DELETE FROM events WHERE member_id=?", (member_id,))
                    db.execute("DELETE FROM operations WHERE member_id=?", (member_id,))
                    db.execute("DELETE FROM bindings WHERE member_id=?", (member_id,))
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
        harness_db = harness_root / "harness.sqlite"
        if os.path.lexists(harness_db):
            _verify_db(harness_db)
            with closing(sqlite3.connect(harness_db.as_uri() + "?mode=rw", uri=True, timeout=5,
                                         isolation_level=None)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA synchronous=FULL")
                db.execute("PRAGMA secure_delete=ON")
                db.execute("BEGIN IMMEDIATE")
                try:
                    turn_keys = []
                    for row in db.execute("SELECT turn_key, identity FROM turns"):
                        ident = json.loads(row["identity"])
                        if isinstance(ident, list) and len(ident) >= 3:
                            owner = ident[2]
                        elif isinstance(ident, dict) and "member_id" in ident:
                            owner = ident["member_id"]
                        else:
                            raise ValueError("Harness turn ownership unavailable")
                        if owner == member_id:
                            turn_keys.append((row["turn_key"],))
                    tables = {row[0] for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")}
                    if turn_keys:
                        if "interruptions" in tables:
                            db.executemany("DELETE FROM interruptions WHERE turn_key=?", turn_keys)
                        if "turn_audit" in tables:
                            db.executemany("DELETE FROM turn_audit WHERE turn_key=?", turn_keys)
                        db.executemany("DELETE FROM turns WHERE turn_key=?", turn_keys)
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
        session_dir = root.parent / "sessions" / member_id
        if os.path.lexists(session_dir):
            if session_dir.is_symlink():
                raise PermissionError("Member session directory cannot be a symlink")
            if session_dir.resolve().parent == (root.parent / "sessions").resolve():
                shutil.rmtree(session_dir)
        return {"member_id": member_id, "purged": True}
