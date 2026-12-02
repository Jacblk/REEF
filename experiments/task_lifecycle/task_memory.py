"""A bounded, separate private task ledger behind the generic Session Interface.

This store never opens or modifies the enrolled rule entry. Each transition and
its original receipt commit together in SQLite; effects in other capabilities
require separate durable intents and reconciliation. Context is a trusted
supervisor binding, not authentication. Native workers must supply owner IDs.
"""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import time

from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy, validate_fields


HASH = Field(str, pattern="[0-9a-f]{64}")
ID = Field(str, pattern="[0-9a-f]{32}")
REASON = Field(str, max_length=160, pattern="[ -~]{1,160}")
SLOTS = ("cognition", "result", "visit-2", "visit-3")
SLOT = Field(str, choices=SLOTS)
REFERENCE = {"principal": Field(str, choices=("A", "B")),
             "scope": Field(str, max_length=128),
             "capability": Field(str, choices=("memory", "cognition", "messaging", "wakeup")),
             "version": Field(int, choices=(1,)), "operation_id": ID}
RULE = {"generation": Field(int, choices=(1, 7)), "head_sha256": HASH,
        "rule_version": Field(str, choices=("bounded-rest-deferral-v2", "task-controller-perform-v1",
                                            "task-controller-defer-v1", "task-controller-decline-v1")),
        "rule_sha256": HASH}
CONTROLLER_LABELS = (
    "cognition", "result", "visit-2", "visit-3", "memory:decision",
    *(f"memory:{kind}:{slot}" for kind in ("intent", "observation", "reconciled")
      for slot in ("cognition", "result", "visit-2", "visit-3")),
    *(f"memory:{name}" for name in ("candidate", "result", "delivery", "acknowledgement", "completion")),
    "memory:checkpoint:1", "memory:checkpoint:2",
    "memory:waiting:1", "memory:waiting:2", "memory:waiting:3",
)
CONTROLLER = {"version": Field(int, choices=(1,)),
              "operations": Field(dict, max_length=len(CONTROLLER_LABELS))}
EVENTS = {
    "decision": {"choice": Field(str, choices=("perform", "defer", "decline")), "reason": REASON,
                 "basis": Field(dict, required=False)},
    "intent": {"slot": SLOT, "operation": Field(dict), "request_sha256": HASH},
    "observation": {"slot": SLOT, "status": Field(str, choices=("known", "unknown", "rejected")),
                    "reason": REASON, "receipt_sha256": Field(str, pattern="[0-9a-f]{64}", required=False)},
    "candidate": {"operation": Field(str, choices=("compare", "sum")), "input_sha256": HASH,
                  "candidate_sha256": HASH, "provenance": Field(dict)},
    "result": {"operation": Field(str, choices=("compare", "sum")),
               "value": Field(int, minimum=-1000000, maximum=1000000), "result_sha256": HASH,
               "candidate_sha256": HASH},
    "delivery": {"message": Field(dict), "result_sha256": HASH, "receipt_sha256": HASH},
    "acknowledgement": {"sender": Field(str, choices=("A",)), "task_id": ID,
                        "result_operation": Field(dict), "result_sha256": HASH,
                        "message_operation": Field(dict), "receipt_sha256": HASH},
    "checkpoint": {"visit": Field(int, choices=(1, 2, 3)),
                   "state": Field(str, choices=("recoverable", "waiting", "unknown")), "reason": REASON},
    "completion": {"acknowledgement_sha256": HASH, "result_sha256": HASH},
    "waiting": {"state": Field(str, choices=("waiting", "unknown")), "reason": REASON},
}
TASK_RESULT = {"task": Field(dict)}
RECEIPT_RESULT = {"receipt": Field(dict)}
DISCOVERY_RESULT = {"task_id": ID, "version": Field(int, minimum=0), "head_sha256": HASH,
                    "state": Field(str)}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _sync_directory(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _pause_file(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "wb") as stream:
        stream.write(b'{"status":"unknown","writes_paused":true}\n')
        stream.flush()
        os.fsync(stream.fileno())
    _sync_directory(path.parent)


def _reference(value, *, scope=None, principal=None, capability=None):
    validate_fields(REFERENCE, value)
    if ((scope is not None and value["scope"] != scope)
            or (principal is not None and value["principal"] != principal)
            or (capability is not None and value["capability"] != capability)):
        raise ValueError("Invalid operation binding")


def _binding(value):
    value = json_copy(value, 8192)
    validate_fields({"task_id": ID, "scope": Field(str, max_length=128),
                     "principal": Field(str, choices=("B",)), "source_sha256": HASH,
                     "fixture_sha256": HASH, "fixture": Field(dict), "rule_ref": Field(dict),
                     "request_ref": Field(dict), "controller": Field(dict, required=False),
                     "owner_uid": Field(int, minimum=0, required=False),
                     "owner_gid": Field(int, minimum=0, required=False),
                     "retention_until_ns": Field(int, minimum=1, required=False),
                     "max_events": Field(int, minimum=1, maximum=64, required=False)}, value)
    if ("owner_uid" in value) != ("owner_gid" in value):
        raise ValueError("Both native owner IDs are required")
    validate_fields(RULE, value["rule_ref"])
    if "controller" in value:
        validate_fields(CONTROLLER, value["controller"])
        operations = value["controller"]["operations"]
        if set(operations) != {"op:" + label for label in CONTROLLER_LABELS}:
            raise ValueError("Finite controller operation catalogue differs")
        for operation in operations.values():
            ID.validate(operation)
        if len(set(operations.values())) != len(operations):
            raise ValueError("Controller operation references are not distinct")
    elif value["rule_ref"]["generation"] != 7:
        raise ValueError("Synthetic controller rules require a finite operation catalogue")
    _reference(value["request_ref"], scope=value["scope"], principal="A", capability="messaging")
    fixture = value["fixture"]
    if (fixture != {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}
            or digest(fixture) != value["fixture_sha256"]):
        raise ValueError("Invalid bounded synthetic fixture")
    return value


def _initial(binding):
    return {"binding": binding, "task_id": binding["task_id"], "version": 0,
            "head_sha256": digest({"format": "reef-task-ledger-v1", "binding": binding}),
            "state": "received", "decision": None, "intents": {}, "observations": [],
            "candidate": None, "result": None, "delivery": None, "acknowledgement": None,
            "checkpoint": None, "history": []}


def _apply(task, event, data):
    """Validate typed records; the guest controller chooses when to request them."""
    if event not in EVENTS:
        raise ValueError("Unsupported task event")
    validate_fields(EVENTS[event], data)
    if task["state"] in ("completed", "deferred", "declined"):
        raise ValueError("Task is terminal")
    if event == "decision":
        if task["decision"] is not None:
            raise ValueError("Task decision is immutable")
        if "basis" in data:
            expected = {"task_id": task["task_id"], "fixture_sha256": task["binding"]["fixture_sha256"],
                        "request_operation": task["binding"]["request_ref"]["operation_id"],
                        "rule_ref": task["binding"]["rule_ref"]}
            if data["basis"] != expected:
                raise ValueError("Decision basis differs from the task and current rule")
        task["decision"] = data
        task["state"] = {"perform": "intake", "defer": "deferred", "decline": "declined"}[data["choice"]]
        return
    if task["decision"] is None or task["decision"]["choice"] != "perform":
        raise ValueError("A private task decision is required")
    if event == "intent":
        slot = data["slot"]
        capability = {"cognition": "cognition", "result": "messaging",
                      "visit-2": "wakeup", "visit-3": "wakeup"}[slot]
        _reference(data["operation"], scope=task["binding"]["scope"], principal="B", capability=capability)
        controller = task["binding"].get("controller")
        if (controller is not None and data["operation"]["operation_id"]
                != controller["operations"]["op:" + slot]):
            raise ValueError("Effect reference differs from the finite controller catalogue")
        if slot in task["intents"]:
            raise ValueError("An effect slot cannot be replaced")
        task["intents"][slot] = data
    elif event == "observation":
        if data["slot"] not in task["intents"]:
            raise ValueError("An observation requires its original intent")
        if len(task["observations"]) >= 12:
            raise ValueError("The observation budget is exhausted")
        task["observations"].append(data)
    elif event == "candidate":
        _reference(data["provenance"], scope=task["binding"]["scope"], principal="B", capability="cognition")
        if (task["candidate"] is not None or "cognition" not in task["intents"]
                or data["provenance"] != task["intents"]["cognition"]["operation"]
                or data["input_sha256"] != task["binding"]["fixture_sha256"]):
            raise ValueError("Candidate lacks its original intent or input binding")
        task["candidate"] = data
        task["state"] = "candidate"
    elif event == "result":
        candidate = task["candidate"]
        projection = {key: data[key] for key in ("operation", "value")}
        if (task["result"] is not None or candidate is None
                or data["candidate_sha256"] != candidate["candidate_sha256"]
                or data["operation"] != candidate["operation"] or digest(projection) != data["result_sha256"]):
            raise ValueError("Result lacks candidate or digest binding")
        task["result"] = data
        task["state"] = "result_ready"
    elif event == "delivery":
        _reference(data["message"], scope=task["binding"]["scope"], principal="B", capability="messaging")
        if (task["delivery"] is not None or task["result"] is None or "result" not in task["intents"]
                or data["message"] != task["intents"]["result"]["operation"]
                or data["result_sha256"] != task["result"]["result_sha256"]):
            raise ValueError("Delivery lacks the original result intent")
        task["delivery"] = data
        task["state"] = "waiting"
    elif event == "acknowledgement":
        _reference(data["result_operation"], scope=task["binding"]["scope"], principal="B", capability="messaging")
        _reference(data["message_operation"], scope=task["binding"]["scope"], principal="A", capability="messaging")
        if (task["acknowledgement"] is not None or task["delivery"] is None or task["result"] is None
                or data["task_id"] != task["task_id"]
                or data["result_operation"] != task["delivery"]["message"]
                or data["result_sha256"] != task["result"]["result_sha256"]):
            raise ValueError("Acknowledgement does not identify the delivered result")
        task["acknowledgement"] = data
    elif event == "checkpoint":
        if task["checkpoint"] is not None and task["checkpoint"]["visit"] >= data["visit"]:
            raise ValueError("Checkpoint must belong to a later visit")
        task["checkpoint"] = data
        task["state"] = data["state"]
    elif event == "completion":
        if (task["acknowledgement"] is None or task["result"] is None
                or data["acknowledgement_sha256"] != digest(task["acknowledgement"])
                or data["result_sha256"] != task["result"]["result_sha256"]):
            raise ValueError("Completion requires the exact acknowledgement")
        task["state"] = "completed"
    elif event == "waiting":
        task["state"] = data["state"]


class LedgerUncertain(Exception):
    """Evidence cannot establish the current task; retain the write pause."""


class TaskLedger:
    def __init__(self, path, binding, *, after_commit=None, clock=time.time_ns):
        self.path = Path(path)
        self.binding = _binding(binding)
        self.pause = self.path.with_name(self.path.name + ".paused")
        self.after_commit = after_commit
        self.clock = clock

    @classmethod
    def from_anchor(cls, path, anchor, **kwargs):
        """Recover private bytes locally; a supervisor supplies only locators and hashes."""
        validate_fields({"principal": Field(str, choices=("B",)), "task_id": ID,
                         "scope": Field(str, max_length=128), "owner_uid": Field(int, minimum=1),
                         "owner_gid": Field(int, minimum=1), "binding_sha256": HASH}, anchor)
        path = Path(path).absolute()
        if os.name == "posix":
            if (os.geteuid(), os.getegid()) != (anchor["owner_uid"], anchor["owner_gid"]):
                raise PermissionError("Authenticated worker identity mismatch")
            folder = path.parent.lstat()
            if (path.parent.resolve() != path.parent or not stat.S_ISDIR(folder.st_mode)
                    or (folder.st_uid, folder.st_gid, stat.S_IMODE(folder.st_mode)) != (
                        anchor["owner_uid"], anchor["owner_gid"], 0o700)):
                raise LedgerUncertain("Unsafe anchored private directory")
        pause = path.with_name(path.name + ".paused")
        try:
            if os.path.lexists(pause):
                raise LedgerUncertain("Task writes are paused")
            info = path.lstat()
            if path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise LedgerUncertain("Invalid anchored task object")
            if os.name == "posix" and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (
                    anchor["owner_uid"], anchor["owner_gid"], 0o600):
                raise LedgerUncertain("Invalid anchored task owner")
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                rows = db.execute("SELECT binding FROM meta").fetchall()
            if len(rows) != 1 or type(rows[0][0]) is not str or len(rows[0][0]) > 8192:
                raise LedgerUncertain("Missing anchored binding")
            binding = _binding(json.loads(rows[0][0]))
            if (digest(binding) != anchor["binding_sha256"]
                    or any(binding[key] != anchor[key] for key in ("principal", "task_id", "scope", "owner_uid", "owner_gid"))):
                raise LedgerUncertain("Anchored task binding differs")
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, LedgerUncertain) as error:
            # Actual owner and the private parent were admitted before this
            # point. A foreign worker or unsafe parent can never create a pause.
            _pause_file(pause)
            failure = LedgerUncertain("Anchored task evidence unavailable")
            failure.writes_paused = True
            raise failure from error
        return cls(path, binding, **kwargs)

    @classmethod
    def create(cls, path, binding, **kwargs):
        """Provision only a fresh ledger; never reset or repair existing state."""
        ledger = cls(path, binding, **kwargs)
        fd = os.open(ledger.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(ledger.path)) as db, db:
                db.execute("PRAGMA journal_mode=DELETE")
                db.execute("PRAGMA synchronous=FULL")
                db.execute("CREATE TABLE meta (binding TEXT NOT NULL, version INTEGER NOT NULL, head TEXT NOT NULL)")
                db.execute("CREATE TABLE events (version INTEGER PRIMARY KEY, operation TEXT NOT NULL UNIQUE, "
                           "request TEXT NOT NULL, receipt TEXT NOT NULL)")
                task = _initial(ledger.binding)
                db.execute("INSERT INTO meta VALUES (?,?,?)", (canonical(ledger.binding).decode(), 0,
                                                               task["head_sha256"]))
            if os.name == "posix" and "owner_uid" in ledger.binding:
                os.chown(ledger.path, ledger.binding["owner_uid"], ledger.binding["owner_gid"])
            _sync_directory(ledger.path.parent)
            return ledger
        except Exception:
            # A failed provisioning attempt is evidence and is never recycled.
            raise

    def _identity(self, context):
        if context.principal != self.binding["principal"] or context.scope != self.binding["scope"]:
            raise PermissionError("Authenticated principal or scope mismatch")
        if os.name == "posix" and "owner_uid" in self.binding:
            if (os.geteuid(), os.getegid()) != (self.binding["owner_uid"], self.binding["owner_gid"]):
                raise PermissionError("Authenticated worker identity mismatch")
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or self.path.is_symlink() or info.st_nlink != 1:
            raise LedgerUncertain("Invalid task ledger object")
        if os.name == "posix" and "owner_uid" in self.binding:
            if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (
                    self.binding["owner_uid"], self.binding["owner_gid"], 0o600):
                raise LedgerUncertain("Invalid task ledger owner or permissions")
            folder = self.path.parent.lstat()
            if (self.path.parent.is_symlink() or not stat.S_ISDIR(folder.st_mode)
                    or (folder.st_uid, folder.st_gid, stat.S_IMODE(folder.st_mode)) != (
                        self.binding["owner_uid"], self.binding["owner_gid"], 0o700)):
                raise LedgerUncertain("Invalid private task directory")
        if self.clock() >= self.binding.get("retention_until_ns", 2 ** 63 - 1):
            raise LedgerUncertain("Task retention has expired")

    def _latch(self):
        _pause_file(self.pause)

    @contextmanager
    def _open(self, context):
        try:
            self._identity(context)
            if self.pause.exists():
                raise LedgerUncertain("Task writes are paused")
            with closing(sqlite3.connect(self.path, timeout=3, isolation_level=None)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA synchronous=FULL")
                yield db
        except PermissionError:
            raise
        except (OSError, sqlite3.Error, LedgerUncertain, KeyError, TypeError, ValueError) as error:
            self._latch()
            raise LedgerUncertain("Task evidence unavailable") from error

    def _reconstruct(self, db):
        metas = db.execute("SELECT binding,version,head FROM meta").fetchall()
        if len(metas) != 1:
            raise LedgerUncertain("Missing task head")
        saved_binding, version, head = metas[0]
        if saved_binding != canonical(self.binding).decode():
            raise LedgerUncertain("Task binding changed")
        task = _initial(self.binding)
        rows = db.execute("SELECT version,operation,request,receipt FROM events ORDER BY version").fetchall()
        if len(rows) != version or len(rows) > self.binding.get("max_events", 64):
            raise LedgerUncertain("Missing task history")
        for index, operation, request_raw, receipt_raw in rows:
            request, receipt = json.loads(request_raw), json.loads(receipt_raw)
            ID.validate(operation)
            if (index != task["version"] + 1 or request["expected_version"] != task["version"]
                    or request["task_id"] != task["task_id"] or receipt["operation_id"] != operation
                    or receipt["request_sha256"] != digest(request)
                    or receipt["previous_head_sha256"] != task["head_sha256"]
                    or receipt["event"] != request["event"] or receipt["data"] != request["data"]
                    or receipt["version"] != index or receipt["task_id"] != task["task_id"]
                    or receipt["head_sha256"] != digest({k: v for k, v in receipt.items() if k != "head_sha256"})
                    or canonical(request).decode() != request_raw or canonical(receipt).decode() != receipt_raw):
                raise LedgerUncertain("Task history mismatch")
            _apply(task, request["event"], request["data"])
            task.update(version=index, head_sha256=receipt["head_sha256"])
            task["history"].append(receipt)
        if (task["version"], task["head_sha256"]) != (version, head):
            raise LedgerUncertain("Task head mismatch")
        return task

    def read(self, context):
        with self._open(context) as db:
            db.execute("BEGIN")
            return self._reconstruct(db)

    def lookup(self, context, operation):
        with self._open(context) as db:
            db.execute("BEGIN")
            task = self._reconstruct(db)
            return next((row for row in task["history"] if row["operation_id"] == operation), None)

    def transition(self, context, operation, request):
        with self._open(context) as db:
            db.execute("BEGIN IMMEDIATE")
            task = self._reconstruct(db)
            original = db.execute("SELECT request,receipt FROM events WHERE operation=?", (operation,)).fetchone()
            if original is not None:
                return ("known", json.loads(original[1]), None) if original[0] == canonical(request).decode() else (
                    "rejected", None, "operation_conflict")
            if request["task_id"] != task["task_id"]:
                return "rejected", None, "task_not_found"
            if request["expected_version"] != task["version"]:
                return "rejected", None, "stale_task_version"
            if task["version"] >= self.binding.get("max_events", 64):
                return "rejected", None, "task_ledger_full"
            try:
                _apply(task, request["event"], request["data"])
            except ValueError:
                return "rejected", None, "invalid_task_transition"
            receipt = {"task_id": task["task_id"], "version": task["version"] + 1,
                       "operation_id": operation, "guest_boot": context.guest_boot,
                       "request_sha256": digest(request), "previous_head_sha256": task["head_sha256"],
                       "event": request["event"], "data": request["data"]}
            receipt["head_sha256"] = digest(receipt)
            task["history"].append(receipt)
            if len(canonical(task)) > 27000:
                return "rejected", None, "task_ledger_full"
            db.execute("INSERT INTO events VALUES (?,?,?,?)", (receipt["version"], operation,
                       canonical(request).decode(), canonical(receipt).decode()))
            db.execute("UPDATE meta SET version=?,head=?", (receipt["version"], receipt["head_sha256"]))
            db.execute("COMMIT")
        if self.after_commit is not None:
            self.after_commit(receipt)
        return "known", receipt, None


class TransitionSpec(CommandSpec):
    def validate(self, arguments):
        super().validate(arguments)
        validate_fields(EVENTS[arguments["event"]], arguments["data"])


class MemoryAdapter:
    name = "memory"
    version = 1
    lookup_fields = RECEIPT_RESULT
    lookup_effects = ("private_task_read", "safety_pause")
    commands = {
        "discover": CommandSpec("Discover the task by authenticated identity.", {},
                                effects=("private_task_read", "safety_pause"), result_fields=DISCOVERY_RESULT),
        "read": CommandSpec("Read the bounded task and append-only history.", {"task_id": ID},
                            effects=("private_task_read", "safety_pause"), result_fields=TASK_RESULT),
        "transition": TransitionSpec("Conditionally append one typed task record and its receipt.",
                                     {"task_id": ID, "expected_version": Field(int, minimum=0, maximum=64),
                                      "event": Field(str, choices=tuple(EVENTS)), "data": Field(dict)},
                                     mutating=True, effects=("private_task_append", "safety_pause"),
                                     result_fields=RECEIPT_RESULT),
    }

    def __init__(self, context, ledger):
        self.context = context
        self.ledger = ledger

    def _observe(self, function):
        try:
            return function()
        except PermissionError:
            return Outcome("rejected", reason="not_authorized")
        except LedgerUncertain:
            return Outcome("unknown", {"writes_paused": True}, reason="task_evidence_unavailable")

    def execute(self, action, arguments, operation_id):
        def dispatch():
            if action == "transition":
                status, receipt, reason = self.ledger.transition(self.context, operation_id, arguments)
                return Outcome(status, {"receipt": receipt} if receipt is not None else None, reason)
            task = self.ledger.read(self.context)
            if action == "discover":
                return Outcome("known", {key: task[key] for key in DISCOVERY_RESULT})
            if arguments["task_id"] != task["task_id"]:
                return Outcome("rejected", reason="task_not_found")
            return Outcome("known", {"task": task})
        return self._observe(dispatch)

    def lookup(self, operation_id):
        def dispatch():
            receipt = self.ledger.lookup(self.context, operation_id)
            return (Outcome("known", {"receipt": receipt}) if receipt is not None
                    else Outcome("unknown", reason="operation_not_found"))
        return self._observe(dispatch)
