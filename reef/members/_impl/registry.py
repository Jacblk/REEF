"""Durable member admission; effects stay behind the members capability.

The registry holds metadata and input digests, never the private initial note.
Only explicit mutation execution advances an operation. Read and lookup
observe existing state. All callers are authenticated by the embedding program.
"""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from reef.capabilities.contracts import Outcome, json_copy
from reef._foundation import allocated_storage, canonical, digest, safe_directory, sqlite_busy_timeout
from .capability import MembersAdapter
from .runtime import LEGACY_MANAGED_SECONDS, LocalRuntime, _canonical, _sync_directory, retention_deadline


FORMAT = "reef-members-v1"
PROFILE = "local-bootstrap-v1"


@dataclass(frozen=True)
class _Occupancy:
    members: int
    reserved_bytes: int
    historical: int
    preparing: int


def retention_allows_activity(member, now_ns, *, legacy_managed=False):
    """An explicit null means no age cutoff. Missing or malformed metadata fails closed."""
    if "retention_until_ns" not in member:
        return False
    deadline = retention_deadline(member, legacy_managed)
    return deadline is None or (type(deadline) is int and now_ns < deadline)


class MemberRegistry:
    @classmethod
    def provision(cls, root, *, max_members=8, capacity_bytes=8 * 1048576,
                  max_active=1, max_retention_seconds=86400, managed=False):
        """Explicitly create an empty local registry; never overwrite an old one."""
        limits = {"max_members": max_members, "capacity_bytes": capacity_bytes, "max_active": max_active}
        if managed:
            if (max_retention_seconds is not None or capacity_bytes is not None or max_active != max_members
                    or max_members is not None and (type(max_members) is not int or max_members < 1)):
                raise ValueError("Invalid managed enrollment limit")
        elif (any(type(value) is not int or value <= 0 for value in limits.values())
                or max_members > 1000 or max_active > max_members
                or capacity_bytes < 1048576 or capacity_bytes > 2**50
                or max_retention_seconds is not None and (
                    type(max_retention_seconds) is not int or not 60 <= max_retention_seconds <= 2678400)):
            raise ValueError("Invalid local admission limits")
        limits["max_retention_seconds"] = max_retention_seconds
        root = Path(root).absolute()
        safe_directory(root.parent)
        root.mkdir(mode=0o700)
        (root / "private").mkdir(mode=0o700)
        path = root / "registry.sqlite"
        with path.open("xb"):
            pass
        path.chmod(0o600)
        with closing(sqlite3.connect(path, isolation_level=None)) as database:
            database.execute("PRAGMA trusted_schema=OFF")
            database.execute("PRAGMA synchronous=FULL")
            database.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE configuration (singleton INTEGER PRIMARY KEY CHECK(singleton=1), value TEXT NOT NULL);
                CREATE TABLE members (
                    member_id TEXT PRIMARY KEY, creator TEXT NOT NULL, scope TEXT NOT NULL,
                    definition TEXT NOT NULL, identity_state TEXT NOT NULL,
                    activation_key TEXT UNIQUE);
                CREATE TABLE operations (
                    operation_key TEXT PRIMARY KEY, caller TEXT NOT NULL, scope TEXT NOT NULL,
                    operation_id TEXT NOT NULL, action TEXT NOT NULL, arguments_hash TEXT NOT NULL,
                    member_id TEXT NOT NULL REFERENCES members(member_id), phase TEXT NOT NULL,
                    activation_id TEXT UNIQUE,
                    UNIQUE(caller, scope, operation_id));
                PRAGMA user_version=1;
                COMMIT;
            """)
            database.execute("INSERT INTO configuration VALUES (1, ?)",
                (canonical({"format": FORMAT, "registry_id": uuid4().hex, **limits}),))
        return root

    def __init__(self, root, *, authorize, runtime=None, clock=time.time_ns, checkpoint=None,
                 legacy_managed=False, closed_enrollments=None):
        if not callable(authorize):
            raise ValueError("An explicit current-authority check is required")
        self.root = safe_directory(root)
        self.path = self.root / "registry.sqlite"
        self.authorize, self.clock = authorize, clock
        self.checkpoint = checkpoint or (lambda event: None)
        self.legacy_managed = legacy_managed is True
        self.closed_enrollments = closed_enrollments
        self.runtime = runtime or LocalRuntime(self.root / "private", legacy_managed=self.legacy_managed)
        with self._connect() as database:
            if database.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Unknown member registry version")
            self.config = self._configuration(database)
            if self.config["format"] != FORMAT:
                raise ValueError("Unknown member registry format")

    @contextmanager
    def _connect(self, *, write=False):
        safe_directory(self.root)
        if self.path.is_symlink() or self.path.resolve() != self.path or not self.path.is_file():
            raise ValueError("Member registry is missing or redirected")
        database = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True,
                                   timeout=sqlite_busy_timeout(5), isolation_level=None)
        database.row_factory = sqlite3.Row
        try:
            database.execute("PRAGMA trusted_schema=OFF")
            database.execute("PRAGMA foreign_keys=ON")
            database.execute("PRAGMA synchronous=EXTRA")
            if write:
                database.execute("BEGIN IMMEDIATE")
            yield database
            if write:
                database.commit()
        except BaseException:
            if write:
                database.rollback()
            raise
        finally:
            database.close()

    def _allowed(self, context, action, arguments, operation_id, *, observe=False):
        try:
            return self.authorize(context, "members", action, json_copy(arguments), operation_id) is True
        except Exception:
            if observe:
                raise
            return False

    def _configuration(self, database):
        configuration = json.loads(database.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()[0])
        # Old Core registries derived this figure from seats. It was never
        # evidence of either disk use or the operator's retained-data ceiling.
        if (self.closed_enrollments is not None and configuration["max_members"] is not None
                and configuration["capacity_bytes"] == configuration["max_members"] * 1048576):
            configuration["capacity_bytes"] = None
        if self.legacy_managed and configuration["max_retention_seconds"] == LEGACY_MANAGED_SECONDS:
            configuration["max_retention_seconds"] = None
        return configuration

    def creation_hashes(self, arguments):
        """Match a v1 managed creation intent even if it preceded registry admission."""
        current = digest(arguments)
        if self.legacy_managed and "retention_seconds" not in arguments and arguments["storage_bytes"] == 1048576:
            return current, digest({**arguments, "retention_seconds": LEGACY_MANAGED_SECONDS})
        return (current,)

    def _eligible(self, definition, now_ns):
        return retention_allows_activity(definition, now_ns, legacy_managed=self.legacy_managed)

    @staticmethod
    def _limits(configuration):
        return {key: configuration[key] for key in (
            "max_members", "capacity_bytes", "max_active", "max_retention_seconds")}

    @staticmethod
    def _capacity_operation(database, key):
        if database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='capacity_operations'").fetchone():
            return database.execute("SELECT * FROM capacity_operations WHERE operation_key=?", (key,)).fetchone()
        return None

    def _capacity_operator(self, database, context, configuration):
        return (context.scope == "members:" + configuration["registry_id"]
                and self._member(database, context.principal) is None)

    def inspect_capacity(self, context):
        """Observe current limits without changing configuration or audit schema."""
        if not self._allowed(context, "capacity", {}, None):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as database:
            configuration = self._configuration(database)
            if (not self._capacity_operator(database, context, configuration)
                    or not self._allowed(context, "capacity", {}, None)):
                return Outcome("rejected", reason="not_authorized")
            return Outcome("known", {"capacity": self._limits(configuration)})

    @staticmethod
    def _retention_admitted(configuration, seconds):
        maximum = configuration["max_retention_seconds"]
        return maximum is None or (seconds is not None and seconds <= maximum)

    def enrollment_closed(self, context, member_id):
        """Verify exit under registry read authority, including a durable Core seal."""
        observed = self.execute(context, "read", {"member_id": member_id}, None)
        if observed.status != "known" or context.principal == member_id:
            raise PermissionError("Enrollment is not visible")
        return (observed.result["member"]["identity_state"] == "removed" or
                self.closed_enrollments is not None and member_id in self.closed_enrollments())

    def removed_identities(self, context):
        """Only the trusted registry operator can inventory logical exits."""
        with self._connect() as db:
            if (not self._capacity_operator(db, context, self._configuration(db))
                    or not self._allowed(context, "capacity", {}, None)):
                raise PermissionError("Enrollment inventory is not visible")
            return {row[0] for row in db.execute(
                "SELECT member_id FROM members WHERE scope=? AND identity_state='removed'", (context.scope,))}

    def _occupancy(self, database, configuration):
        """Count a pending reservation once. Historical evidence owns no live place."""
        closed = self.closed_enrollments() if self.closed_enrollments else ()
        count = occupied = historical = preparing = 0
        # A managed profile without a reservation ceiling uses measured
        # storage. Its immutable definitions need not be parsed to count seats.
        reserve = configuration["capacity_bytes"] is not None
        fields = "member_id,identity_state" + (",definition" if reserve else "")
        for row in database.execute(f"SELECT {fields} FROM members"):
            if self.closed_enrollments is not None and (row["identity_state"] == "removed" or row["member_id"] in closed):
                historical += 1
                continue
            count += 1
            preparing += row["identity_state"] == "preparing"
            if reserve:
                occupied += json.loads(row["definition"])["storage_bytes"]
        return _Occupancy(count, occupied, historical, preparing)

    @staticmethod
    def _full(configuration, used, requested):
        seats, storage = configuration["max_members"], configuration["capacity_bytes"]
        return ((seats is not None and used.members >= seats)
                or (storage is not None and used.reserved_bytes + requested > storage))

    def inspect_admission(self, context, *, storage_bytes=1048576, retention_seconds=None):
        """Check current registry headroom without mutating configuration or state."""
        if (type(storage_bytes) is not int or storage_bytes <= 0
                or retention_seconds is not None and (type(retention_seconds) is not int or retention_seconds <= 0)):
            raise ValueError("Positive admission probe dimensions are required")
        if not self._allowed(context, "capacity", {}, None):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as database:
            configuration = self._configuration(database)
            if (not self._capacity_operator(database, context, configuration)
                    or not self._allowed(context, "capacity", {}, None)):
                return Outcome("rejected", reason="not_authorized")
            used = self._occupancy(database, configuration)
            reason = None
            if self._full(configuration, used, storage_bytes):
                reason = "capacity_unavailable"
            elif not self._retention_admitted(configuration, retention_seconds):
                reason = "retention_not_admitted"
            return Outcome("known", {
                "admissible": reason is None,
                "reason": reason,
                "occupied_members": used.members,
                "historical_members": used.historical,
                "preparing_members": used.preparing,
                "max_members": configuration["max_members"],
                "occupied_bytes": (allocated_storage(self.root) if configuration["capacity_bytes"] is None
                                   else used.reserved_bytes),
                "capacity_bytes": configuration["capacity_bytes"],
                "max_retention_seconds": configuration["max_retention_seconds"],
            })

    def recovery_snapshot(self, context, *, emit=None, defer=False):
        """Hold a write barrier while yielding bounded operator recovery metadata.

        With emit(section, row), return counts in place of the streamed lists.
        With defer=True, call the yielded reader within the context after
        acquiring all other source barriers.
        """
        from reef.members._impl.recovery import snapshot

        return snapshot(self, context, emit=emit, defer=defer)

    def inspect_private_state(self, context, member_id):
        """Inspect one member's private runtime health without mutating storage."""
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            return Outcome("rejected", reason="invalid_arguments")
        if not self._allowed(context, "read", {"member_id": member_id}, None):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as database:
            row = self._member(database, member_id)
            if not self._visible(context, row):
                return Outcome("rejected", reason="member_unavailable")
            definition = json.loads(row["definition"])
            identity_state = row["identity_state"]
        status = self.runtime.inspect_private_state(member_id, definition)
        return Outcome("known", {
            "member_id": member_id,
            "identity_state": identity_state,
            "private_runtime": status,
        })

    @contextmanager
    def state_loss_bindings(self, context):
        """Freeze registered identities and original bindings across a recovery."""
        with self._connect(write=True) as db:
            if (not self._capacity_operator(db, context, self._configuration(db))
                    or not self._allowed(context, "list", {"cursor": "", "limit": 32}, None)):
                raise PermissionError("Member inventory unavailable")
            yield {row["member_id"]: digest(json.loads(row["definition"])) for row in db.execute(
                "SELECT member_id, definition FROM members WHERE scope=? AND creator=? "
                "AND identity_state='registered' ORDER BY member_id", (context.scope, context.principal))}

    def continue_after_private_state_loss(self, context, member_id, disclosure, *, recovery=None):
        """Reinitialize an active registered member's lost private store under the same ID."""
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            return Outcome("rejected", reason="invalid_arguments")
        if not self._allowed(context, "read", {"member_id": member_id}, None):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as database:
            configuration = self._configuration(database)
            if not self._capacity_operator(database, context, configuration):
                return Outcome("rejected", reason="not_authorized")
            row = self._member(database, member_id)
            if not self._visible(context, row):
                return Outcome("rejected", reason="member_unavailable")
            if row["identity_state"] == "removed":
                return Outcome("rejected", reason="member_removed")
            if row["identity_state"] != "registered":
                return Outcome("rejected", reason="member_not_registered")
            definition = json.loads(row["definition"])
        result = self.runtime.reinitialize_after_loss(member_id, definition, disclosure, recovery=recovery)
        return Outcome("known", {
            "member_id": member_id,
            "identity_state": "registered",
            **result,
        })

    def set_enrollment(self, context, max_members, operation_id, *, replace=False):
        """Change only the managed enrollment policy, with a durable operator receipt."""
        if (self.closed_enrollments is None or type(replace) is not bool
                or max_members is not None and (type(max_members) is not int or max_members < 1)):
            return Outcome("rejected", reason="invalid_capacity_limits")
        limits = {"max_members": max_members, "max_active": max_members,
                  "capacity_bytes": self.config["capacity_bytes"]}
        return self._change_limits(context, limits, operation_id, replace=replace)

    def expand_capacity(self, context, *, max_members, capacity_bytes, max_active, operation_id):
        """Atomically grow admission limits and retain an operator audit receipt.

        This trusted operator interface is deliberately absent from the member
        capability catalog. Repeating an original request observes current
        limits; it never shrinks later growth or changes member operation rows.
        """
        limits = {"max_members": max_members, "capacity_bytes": capacity_bytes, "max_active": max_active}
        if (any(type(value) is not int or value <= 0 for value in limits.values())
                or max_members > 1000 or max_active > max_members
                or not 1048576 <= capacity_bytes <= 2**50):
            return Outcome("rejected", reason="invalid_capacity_limits")
        return self._change_limits(context, limits, operation_id, replace=False)

    def _change_limits(self, context, limits, operation_id, *, replace):
        if type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None:
            return Outcome("rejected", reason="invalid_operation_id")
        if not self._allowed(context, "expand_capacity", limits, operation_id):
            return Outcome("rejected", reason="not_authorized")
        key = self._key(context, operation_id)
        request_hash = digest({"set_enrollment": limits} if replace else limits)
        with self._connect(write=True) as database:
            configuration = self._configuration(database)
            if (not self._capacity_operator(database, context, configuration)
                    or not self._allowed(context, "expand_capacity", limits, operation_id)):
                return Outcome("rejected", reason="not_authorized")
            if self._operation(database, key) is not None:
                return Outcome("rejected", reason="operation_conflict")
            original = self._capacity_operation(database, key)
            if original is not None:
                hashes = {request_hash}
                if self.legacy_managed and not replace and limits["max_members"] is not None:
                    hashes.add(digest({**limits, "capacity_bytes": limits["max_members"] * 1048576}))
                if original["arguments_hash"] not in hashes:
                    return Outcome("rejected", reason="operation_conflict")
                return Outcome("known", {"capacity": self._limits(configuration), "operation_state": "completed"})
            if (replace and limits["max_members"] is not None
                    and self._occupancy(database, configuration).members > limits["max_members"]):
                return Outcome("rejected", reason="enrollment_in_use")
            if not replace and any(value is not None and (configuration[name] is None or value < configuration[name])
                                   for name, value in limits.items()):
                return Outcome("rejected", reason="capacity_decrease_not_allowed")
            updated = {**configuration, **limits}
            self.checkpoint("capacity_prepared")
            if not self._allowed(context, "expand_capacity", limits, operation_id):
                return Outcome("rejected", reason="not_authorized")
            database.execute("""CREATE TABLE IF NOT EXISTS capacity_operations (
                operation_key TEXT PRIMARY KEY, caller TEXT NOT NULL, scope TEXT NOT NULL,
                operation_id TEXT NOT NULL, arguments_hash TEXT NOT NULL,
                previous_limits TEXT NOT NULL, resulting_limits TEXT NOT NULL, created_at_ns INTEGER NOT NULL,
                UNIQUE(caller, scope, operation_id))""")
            database.execute("INSERT INTO capacity_operations VALUES (?,?,?,?,?,?,?,?)",
                (key, context.principal, context.scope, operation_id, request_hash,
                 canonical(self._limits(configuration)), canonical(self._limits(updated)), self.clock()))
            database.execute("UPDATE configuration SET value=? WHERE singleton=1", (canonical(updated),))
        self.config = updated
        self.checkpoint("capacity_committed")
        return Outcome("known", {"capacity": self._limits(updated), "operation_state": "completed"})

    @staticmethod
    def _key(context, operation_id):
        return digest([context.principal, context.scope, operation_id])

    @staticmethod
    def _visible(context, row):
        return row is not None and row["scope"] == context.scope and context.principal in (
            row["creator"], row["member_id"])

    def _member(self, database, member_id):
        return database.execute("SELECT * FROM members WHERE member_id=?", (member_id,)).fetchone()

    def _operation(self, database, key):
        return database.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone()

    def _identity(self, row):
        definition = json.loads(row["definition"])
        view = {name: definition[name] for name in (
            "member_id", "name", "created_at_ns", "storage_bytes", "runtime_profile")}
        view["retention_until_ns"] = retention_deadline(definition, self.legacy_managed)
        return view

    def activity_eligible(self, context, member_id, *, clock=None):
        """Observe identity and retention under a fresh read grant.

        A private first activity and display name are independent of this
        decision. Surface an unavailable authority separately from a denial.
        """
        if not self._allowed(context, "read", {"member_id": member_id}, None, observe=True):
            return False
        with self._connect() as database:
            row = self._member(database, member_id)
            if not self._visible(context, row) or row["identity_state"] != "registered":
                return False
            member = self._identity(row)
            now = self.clock() if clock is None else clock()
            return member["member_id"] == member_id and retention_allows_activity(member, now)

    def _view(self, database, row):
        view = self._identity(row)
        if database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='display_names'").fetchone():
            display = database.execute("SELECT name FROM display_names WHERE member_id=?", (row["member_id"],)).fetchone()
            if display is not None:
                view["name"] = display["name"]
        view.update(identity_state=row["identity_state"], activity_state="not_started")
        if row["activation_key"] is not None:
            operation = self._operation(database, row["activation_key"])
            observed = self.runtime.observe(row["member_id"], operation["activation_id"])
            state = observed["state"]
            if state == "not_started":
                state = "pending" if operation["phase"] == "reserved" else "unknown"
            view.update(activity_state=state, activation_id=operation["activation_id"])
            if state == "unknown":
                view["reason"] = "original_activity_unresolved"
        return view

    def _observation(self, database, row, operation=None):
        result = {"member": self._view(database, row)}
        if operation is not None:
            state = operation["phase"]
            if operation["action"] == "activate":
                state = result["member"]["activity_state"]
            result["operation_state"] = state
        return Outcome("known", result)

    def execute(self, context, action, arguments, operation_id):
        if not self._allowed(context, action, arguments, operation_id):
            return Outcome("rejected", reason="not_authorized")
        if action == "list":
            with self._connect() as database:
                rows = database.execute("""SELECT * FROM members
                    WHERE scope=? AND (creator=? OR member_id=?) AND member_id>?
                    ORDER BY member_id LIMIT ?""", (context.scope, context.principal,
                    context.principal, arguments["cursor"], arguments["limit"] + 1)).fetchall()
                page = rows[:arguments["limit"]]
                return Outcome("known", {"members": [self._view(database, row) for row in page],
                    "next_cursor": page[-1]["member_id"] if len(rows) > len(page) else ""})
        if action == "create":
            return self._create(context, arguments, operation_id)
        if action == "read":
            with self._connect() as database:
                row = self._member(database, arguments["member_id"])
                if not self._visible(context, row):
                    return Outcome("rejected", reason="member_unavailable")
                return self._observation(database, row)
        if action == "activate":
            return self._activate(context, arguments, operation_id)
        if action == "rename":
            return self._rename(context, arguments, operation_id)
        if action == "remove":
            return self._remove(context, arguments, operation_id)
        return Outcome("rejected", reason="invalid_action")

    def lookup(self, context, operation_id):
        if not self._allowed(context, "lookup", {}, operation_id):
            return Outcome("rejected", reason="not_authorized")
        return self._original(context, operation_id)

    def inspect_identity_change(self, context, operation_id, action, member_id):
        """Prove a committed rename or retirement without applying the command again."""
        if action not in {"rename", "remove"} or not self._allowed(context, "lookup", {}, operation_id):
            return Outcome("rejected", reason="not_authorized")
        with self._connect() as database:
            original = self._operation(database, self._key(context, operation_id))
            if original is None or original["phase"] != "completed":
                return Outcome("unknown", reason="operation_not_found")
            if original["action"] != action or original["member_id"] != member_id:
                return Outcome("rejected", reason="operation_conflict")
            row = self._member(database, member_id)
            if not self._visible(context, row) or context.principal != row["creator"]:
                return Outcome("rejected", reason="not_authorized")
            return Outcome("known", {"member": self._view(database, row),
                                     "arguments_hash": original["arguments_hash"]})

    def inspect_creation(self, context, operation_id, arguments):
        """Verify the exact original creation without preparing or committing it."""
        refusal = self.creation_refusal(arguments, operation_id)
        if refusal:
            return Outcome("rejected", reason=refusal)
        if (not self._allowed(context, "lookup", {}, operation_id)
                or not self._allowed(context, "create", arguments, operation_id)):
            return Outcome("rejected", reason="not_authorized")
        key = self._key(context, operation_id)
        with self._connect() as database:
            operation = self._operation(database, key)
            if self._capacity_operation(database, key) is not None:
                return Outcome("rejected", reason="operation_conflict")
            if operation is None:
                return Outcome("unknown", reason="operation_not_found")
            if operation["action"] != "create" or operation["arguments_hash"] not in self.creation_hashes(arguments):
                return Outcome("rejected", reason="operation_conflict")
            row = self._member(database, operation["member_id"])
            if not self._visible(context, row):
                return Outcome("rejected", reason="member_unavailable")
            return self._observation(database, row, operation)

    def creation_operation(self, context, member_id):
        """Return the original creation ID only to its currently authorized owner."""
        if not self._allowed(context, "read", {"member_id": member_id}, None):
            raise PermissionError("Registration lookup unavailable")
        with self._connect() as database:
            row = self._member(database, member_id)
            if row is None:
                return None
            if not self._visible(context, row) or row["creator"] != context.principal:
                raise PermissionError("Registration owner required")
            key = json.loads(row["definition"])["creation_key"]
            operation = self._operation(database, key)
            if (operation is None or operation["action"] != "create" or operation["member_id"] != member_id
                    or key != self._key(context, operation["operation_id"])
                    or not self._allowed(context, "lookup", {}, operation["operation_id"])):
                raise PermissionError("Unverified registration receipt")
            return operation["operation_id"]

    def _original(self, context, operation_id):
        with self._connect() as database:
            operation = self._operation(database, self._key(context, operation_id))
            if operation is None:
                return Outcome("unknown", reason="operation_not_found")
            row = self._member(database, operation["member_id"])
            if not self._visible(context, row):
                return Outcome("rejected", reason="member_unavailable")
            return self._observation(database, row, operation)

    @staticmethod
    def _initial_seed(initial_note):
        return {
            "note": initial_note,
            "provenance": {
                "source": "creator_initial_note",
                "personal_experience": False,
                "binding": "non_binding",
                "implicit_inheritance": "none",
            },
        }

    @classmethod
    def creation_refusal(cls, arguments, operation_id):
        """Validate the complete capability frame and exact private record before admission."""
        if type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None:
            return "invalid_operation_id"
        try:
            MembersAdapter.commands["create"].validate(arguments)
            json_copy({"version": 1, "action": "create", "arguments": arguments,
                       "operation_id": operation_id}, 16384)
            _canonical(cls._initial_seed(arguments["initial_note"]))
        except (TypeError, ValueError, RecursionError):
            return "invalid_command"
        name = arguments["name"]
        if not name.isprintable() or (name != "" and not name.strip()):
            return "invalid_name"
        return None

    def _create(self, context, arguments, operation_id):
        refusal = self.creation_refusal(arguments, operation_id)
        if refusal:
            return Outcome("rejected", reason=refusal)
        name = arguments["name"]
        seed = self._initial_seed(arguments["initial_note"])
        key, request_hashes = self._key(context, operation_id), self.creation_hashes(arguments)
        with self._connect(write=True) as database:
            configuration = self._configuration(database)
            if self._capacity_operation(database, key) is not None:
                return Outcome("rejected", reason="operation_conflict")
            operation = self._operation(database, key)
            if operation is not None:
                if operation["action"] != "create" or operation["arguments_hash"] not in request_hashes:
                    return Outcome("rejected", reason="operation_conflict")
                row = self._member(database, operation["member_id"])
                if row["identity_state"] in {"registered", "removed"}:
                    return self._observation(database, row, operation)
            else:
                bounded = configuration["max_members"] is not None or configuration["capacity_bytes"] is not None
                if bounded:
                    used = self._occupancy(database, configuration)
                    if self._full(configuration, used, arguments["storage_bytes"]):
                        return Outcome("rejected", reason="capacity_unavailable")
                seconds = arguments.get("retention_seconds")
                if not self._retention_admitted(configuration, seconds):
                    return Outcome("rejected", reason="retention_not_admitted")
                if not self._allowed(context, "create", arguments, operation_id):
                    return Outcome("rejected", reason="not_authorized")
                now = self.clock()
                definition = {"member_id": uuid4().hex, "name": name,
                    "created_at_ns": now, "retention_until_ns": None if seconds is None else now + seconds * 10**9,
                    "storage_bytes": arguments["storage_bytes"], "runtime_profile": PROFILE,
                    "registry_id": configuration["registry_id"], "creation_key": key,
                    "initial_sha256": digest(seed)}
                database.execute("INSERT INTO members VALUES (?,?,?,?,?,NULL)",
                    (definition["member_id"], context.principal, context.scope, _canonical(definition), "preparing"))
                database.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,NULL)",
                    (key, context.principal, context.scope, operation_id, "create", request_hashes[0],
                     definition["member_id"], "preparing"))
                row = self._member(database, definition["member_id"])
        self.checkpoint("create_reserved")
        definition = json.loads(row["definition"])
        if not self._eligible(definition, self.clock()):
            return Outcome("rejected", reason="retention_expired")
        if not self._allowed(context, "create", arguments, operation_id):
            return Outcome("rejected", reason="not_authorized")
        legacy_seed = {"note": arguments["initial_note"]}
        prepared_seed = legacy_seed if definition["initial_sha256"] == digest(legacy_seed) else seed
        receipt = self.runtime.prepare(row["member_id"], prepared_seed, definition)
        if (receipt["member_id"] != row["member_id"] or receipt["seed_sha256"] != definition["initial_sha256"]
                or receipt["binding_sha256"] != digest(definition)):
            return Outcome("unknown", reason="private_preparation_unconfirmed")
        self.checkpoint("create_prepared")
        with self._connect(write=True) as database:
            current = self._member(database, row["member_id"])
            if current["identity_state"] == "removed":
                return self._observation(database, current, self._operation(database, key))
            if (not self._allowed(context, "create", arguments, operation_id)
                    or not self._eligible(definition, self.clock())):
                return Outcome("rejected", reason="creation_conditions_changed")
            database.execute("UPDATE members SET identity_state='registered' WHERE member_id=?", (row["member_id"],))
            database.execute("UPDATE operations SET phase='completed' WHERE operation_key=?", (key,))
        self.checkpoint("create_committed")
        return self._original(context, operation_id)

    def _remove(self, context, arguments, operation_id):
        if type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None:
            return Outcome("rejected", reason="invalid_operation_id")
        key, request_hash = self._key(context, operation_id), digest(arguments)
        with self._connect(write=True) as database:
            row = self._member(database, arguments["member_id"])
            if not self._visible(context, row):
                return Outcome("rejected", reason="member_unavailable")
            if self._member(database, context.principal) is not None:
                return Outcome("rejected", reason="management_required")
            if not self._allowed(context, "remove", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            if self._capacity_operation(database, key) is not None:
                return Outcome("rejected", reason="operation_conflict")
            original = self._operation(database, key)
            if original is not None:
                if original["action"] != "remove" or original["arguments_hash"] != request_hash:
                    return Outcome("rejected", reason="operation_conflict")
                return self._observation(database, row, original)
            if row["identity_state"] == "removed":
                return Outcome("rejected", reason="member_removed")
            self.checkpoint("remove_prepared")
            if not self._allowed(context, "remove", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            # Retain the definition, private material and prior receipts.
            # Expired identities can still be retired by their operator.
            database.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,'completed',NULL)",
                (key, context.principal, context.scope, operation_id, "remove", request_hash, row["member_id"]))
            database.execute("UPDATE members SET identity_state='removed' WHERE member_id=?", (row["member_id"],))
            observed = self._observation(database, self._member(database, row["member_id"]),
                                         self._operation(database, key))
        self.checkpoint("remove_committed")
        return observed

    def _rename(self, context, arguments, operation_id):
        name = arguments["name"]
        if type(name) is not str or not 1 <= len(name) <= 80 or not name.strip() or not name.isprintable():
            return Outcome("rejected", reason="invalid_name")
        if type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None:
            return Outcome("rejected", reason="invalid_operation_id")
        key, request_hash = self._key(context, operation_id), digest(arguments)
        with self._connect(write=True) as database:
            row = self._member(database, arguments["member_id"])
            if not self._visible(context, row):
                return Outcome("rejected", reason="member_unavailable")
            if self._member(database, context.principal) is not None:
                return Outcome("rejected", reason="management_required")
            if not self._allowed(context, "rename", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            if self._capacity_operation(database, key) is not None:
                return Outcome("rejected", reason="operation_conflict")
            original = self._operation(database, key)
            if original is not None:
                if original["action"] != "rename" or original["arguments_hash"] != request_hash:
                    return Outcome("rejected", reason="operation_conflict")
                # An acknowledged rename is never applied again. Observations
                # show current metadata, including any later authorized name.
                return self._observation(database, row, original)
            if row["identity_state"] != "registered":
                return Outcome("rejected", reason="member_not_registered")
            definition = json.loads(row["definition"])
            if not self._eligible(definition, self.clock()):
                return Outcome("rejected", reason="retention_expired")
            self.checkpoint("rename_prepared")
            if not self._allowed(context, "rename", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            now = self.clock()
            if not self._eligible(definition, now):
                return Outcome("rejected", reason="retention_expired")
            # Keep definition byte-for-byte unchanged: private initialization
            # and runtime receipts pin its digest, including its original name.
            database.execute("""CREATE TABLE IF NOT EXISTS display_names (
                member_id TEXT PRIMARY KEY REFERENCES members(member_id), name TEXT NOT NULL,
                operation_key TEXT NOT NULL REFERENCES operations(operation_key), updated_at_ns INTEGER NOT NULL)""")
            database.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,'completed',NULL)",
                (key, context.principal, context.scope, operation_id, "rename", request_hash, row["member_id"]))
            database.execute("""INSERT INTO display_names VALUES (?,?,?,?) ON CONFLICT(member_id)
                DO UPDATE SET name=excluded.name,operation_key=excluded.operation_key,updated_at_ns=excluded.updated_at_ns""",
                (row["member_id"], name, key, now))
            observed = self._observation(database, row, self._operation(database, key))
        self.checkpoint("rename_committed")
        return observed

    def _activity_full(self, database, limit):
        """Prove capacity under the reservation lock without caching runtime state."""
        if limit is None:
            return False
        possible = database.execute(
            "SELECT count(*) FROM members WHERE activation_key IS NOT NULL").fetchone()[0]
        if possible < limit:
            return False
        occupied = 0
        for row in database.execute("SELECT * FROM members WHERE activation_key IS NOT NULL"):
            if self._view(database, row)["activity_state"] == "completed":
                possible -= 1
                if possible < limit:
                    return False
            else:
                # Pending and unknown activities each retain their place.
                occupied += 1
                if occupied >= limit:
                    return True
        return occupied >= limit

    def _activate(self, context, arguments, operation_id):
        key, request_hash = self._key(context, operation_id), digest(arguments)
        with self._connect(write=True) as database:
            configuration = self._configuration(database)
            if self._capacity_operation(database, key) is not None:
                return Outcome("rejected", reason="operation_conflict")
            row = self._member(database, arguments["member_id"])
            if not self._visible(context, row):
                return Outcome("rejected", reason="member_unavailable")
            operation = self._operation(database, key)
            if operation is not None:
                if operation["action"] != "activate" or operation["arguments_hash"] != request_hash:
                    return Outcome("rejected", reason="operation_conflict")
                if operation["phase"] != "reserved":
                    return self._observation(database, row, operation)
                if row["identity_state"] != "registered":
                    return Outcome("rejected", reason="member_not_registered")
            else:
                if row["identity_state"] != "registered":
                    return Outcome("rejected", reason="member_not_registered")
                if row["activation_key"] is not None:
                    return Outcome("rejected", reason="first_activity_already_reserved")
                definition = json.loads(row["definition"])
                if not self._eligible(definition, self.clock()):
                    return Outcome("rejected", reason="retention_expired")
                if self._activity_full(database, configuration["max_active"]):
                    return Outcome("rejected", reason="activity_capacity_unavailable")
                activation_id = uuid4().hex
                database.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?)",
                    (key, context.principal, context.scope, operation_id, "activate", request_hash,
                     row["member_id"], "reserved", activation_id))
                database.execute("UPDATE members SET activation_key=? WHERE member_id=?", (key, row["member_id"]))
                operation = self._operation(database, key)
        self.checkpoint("activate_reserved")
        definition = json.loads(row["definition"])
        if not self._eligible(definition, self.clock()):
            return Outcome("rejected", reason="retention_expired")
        verify = getattr(self.runtime, "recover_prepared", self.runtime.inspect_prepared)
        if not verify(row["member_id"], definition):
            return Outcome("unknown", reason="private_preparation_unconfirmed")
        # This durable dispatch decision is one-way. A successor may observe it,
        # but cannot infer that a missing process means Popen was never reached.
        with self._connect(write=True) as database:
            current = self._operation(database, key)
            member = self._member(database, row["member_id"])
            if member["identity_state"] != "registered":
                return Outcome("rejected", reason="member_not_registered")
            if current["phase"] != "reserved":
                return self._observation(database, member, current)
            if not self._allowed(context, "activate", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            database.execute("UPDATE operations SET phase='dispatched' WHERE operation_key=?", (key,))
        self.checkpoint("activate_dispatch_intent")
        # Serialize native launch with removal. The dispatch intent above stays
        # durable if launch acknowledgement is lost, while a committed tombstone
        # can never be followed by this original request starting a process.
        with self._connect(write=True) as database:
            if self._member(database, row["member_id"])["identity_state"] != "registered":
                return Outcome("rejected", reason="member_not_registered")
            if not self._allowed(context, "activate", arguments, operation_id):
                return Outcome("rejected", reason="not_authorized")
            try:
                # The v1 one-shot worker journal requires a positive SQLite INTEGER.
                deadline = retention_deadline(definition, self.legacy_managed)
                self.runtime.start(row["member_id"], operation["activation_id"],
                    expires_ns=deadline if deadline is not None else 2**63 - 1,
                    authorize=lambda: self._allowed(context, "activate", arguments, operation_id))
            except PermissionError:
                return Outcome("rejected", reason="not_authorized")
        self.checkpoint("activate_dispatched")
        return self._original(context, operation_id)

    def purge_member_private_state(self, context, member_id):
        """Remove a departed human's member private directory while keeping its minimal B17 tombstone."""
        import shutil
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            raise ValueError("A stable member identifier is required")
        with self._connect(write=True) as database:
            configuration = self._configuration(database)
            if (not self._capacity_operator(database, context, configuration)
                    or not self._allowed(context, "remove", {"member_id": member_id}, None)):
                return Outcome("rejected", reason="not_authorized")
            row = self._member(database, member_id)
            if row is not None and row["identity_state"] != "removed":
                database.execute("UPDATE members SET identity_state='removed' WHERE member_id=?", (member_id,))
        private_root = safe_directory(self.root / "private")
        target = private_root / member_id
        try:
            target.lstat()
        except FileNotFoundError:
            private_purged = False
        else:
            shutil.rmtree(safe_directory(target))
            private_purged = True
        _sync_directory(private_root)
        try:
            target.lstat()
        except FileNotFoundError:
            pass
        else:
            return Outcome("unknown", reason="private_purge_unconfirmed")
        return Outcome("known", {
            "member_id": member_id,
            "identity_state": "removed" if row is not None else "absent",
            "private_purged": private_purged,
        })
