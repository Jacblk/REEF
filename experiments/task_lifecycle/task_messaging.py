"""Three bounded message routes with durable sender receipts and recipient views.

This experiment does not form collaboration commitments. A request is explicitly
non-binding, and a queue receipt says nothing about the recipient's decision.
The embedding transport supplies a kernel-authenticated UID; a Context is never
used as identity evidence. No listener, guest path, SQL, or general mailbox API
is exposed here.
"""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time

from reef.capabilities.contracts import CommandSpec, Field, Outcome, fields_schema, json_copy, validate_fields


HEX_ID = "[0-9a-f]{32}"
HEX_DIGEST = "[0-9a-f]{64}"
ROUTES = {"request": ("A", "B"), "result": ("B", "A"), "acknowledgement": ("A", "B")}
TASK_FIELDS = {"task_id": Field(str, pattern=HEX_ID),
               "fixture_sha256": Field(str, pattern=HEX_DIGEST)}
RECEIPT_RESULT = {"receipt": Field(dict, max_length=12)}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


RESULT_FIELDS = {"operation": Field(str, choices=("compare", "sum")),
                 "value": Field(int, minimum=-2_000_000, maximum=2_000_000)}


class ResultSpec(CommandSpec):
    def validate(self, arguments):
        super().validate(arguments)
        validate_fields(RESULT_FIELDS, arguments["result"])
        if (arguments["result"]["operation"] == "compare"
                and arguments["result"]["value"] not in (-1, 0, 1)):
            raise ValueError("Invalid comparison result")
        if digest(arguments["result"]) != arguments["result_digest"]:
            raise ValueError("Result digest mismatch")

    def describe(self):
        description = super().describe()
        description["input_schema"]["properties"]["result"] = fields_schema(RESULT_FIELDS)
        return description


class MessageStore:
    """An explicitly provisioned finite ledger; reopening never creates a store."""

    @classmethod
    def provision(cls, path, *, scope, task_id, identities, fixture_sha256,
                  expires_at_ns, retention_until_ns, source_sha256=None,
                  max_message_bytes=2048, clock_ns=time.time_ns):
        Field(str, pattern=HEX_ID).validate(task_id)
        Field(str, pattern=HEX_DIGEST).validate(fixture_sha256)
        if source_sha256 is not None:
            Field(str, pattern=HEX_DIGEST).validate(source_sha256)
        now = clock_ns()
        if (type(scope) is not str or not scope.isprintable() or not 1 <= len(scope) <= 128
                or type(identities) is not dict or set(identities) != {"A", "B"}
                or any(type(uid) is not int or uid <= 0 for uid in identities.values())
                or len(set(identities.values())) != 2
                or type(now) is not int or type(expires_at_ns) is not int
                or type(retention_until_ns) is not int
                or not now < expires_at_ns <= retention_until_ns
                or retention_until_ns - now > 7 * 24 * 3600 * 1_000_000_000
                or type(max_message_bytes) is not int or not 256 <= max_message_bytes <= 4096):
            raise ValueError("Invalid finite route binding")
        binding = {"schema": 1, "scope": scope, "task_id": task_id, "identities": identities,
                   "fixture_sha256": fixture_sha256, "source_sha256": source_sha256,
                   "created_ns": now, "expires_at_ns": expires_at_ns,
                   "retention_until_ns": retention_until_ns,
                   "max_message_bytes": max_message_bytes}
        path = Path(path).absolute()
        with path.open("xb"):
            pass
        path.chmod(0o600)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("CREATE TABLE binding (slot INTEGER PRIMARY KEY CHECK(slot=1), value TEXT NOT NULL) STRICT")
            db.execute("INSERT INTO binding VALUES (1, ?)", (canonical(binding),))
            db.execute("""CREATE TABLE messages (
                kind TEXT PRIMARY KEY CHECK(kind IN ('request','result','acknowledgement')),
                sender TEXT NOT NULL, operation TEXT NOT NULL, payload TEXT NOT NULL,
                receipt TEXT NOT NULL, UNIQUE(sender, operation)) STRICT""")
            for table in ("binding", "messages"):
                for operation in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER forbid_{table}_{operation.lower()} BEFORE {operation} "
                               f"ON {table} BEGIN SELECT RAISE(ABORT, 'Append-only message evidence'); END")
        with path.open("r+b") as stream:
            os.fsync(stream.fileno())
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return cls(path, scope, clock_ns=clock_ns)

    def __init__(self, path, scope, *, clock_ns=time.time_ns):
        self.path = Path(path).absolute()
        self.uri = self.path.as_uri() + "?mode=rw"
        self.clock_ns = clock_ns
        with closing(self.connect()) as db:
            row = db.execute("SELECT value FROM binding WHERE slot=1").fetchone()
        if row is None:
            raise ValueError("Missing message binding")
        self.binding = json.loads(row[0])
        if self.binding.get("schema") != 1 or self.binding.get("scope") != scope:
            raise ValueError("Message binding mismatch")
        self.scope = scope

    def connect(self):
        db = sqlite3.connect(self.uri, uri=True, timeout=2)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def endpoint(self, *, authenticated_uid=None, authorize, available=lambda: True,
                 after_commit=None, admit_new=None):
        """Bind identity/access separately from optional new-delivery admission.

        Closing contact or exhausting admission capacity need not revoke access
        to an already admitted receipt. Neither callback grants wake authority.
        """
        if authenticated_uid is None:
            authenticated_uid = os.geteuid
        if (not callable(authenticated_uid) or not callable(authorize)
                or admit_new is not None and not callable(admit_new)):
            raise ValueError("Authenticated identity and current authority are required")
        return MessageEndpoint(self, authenticated_uid, authorize, available, after_commit, admit_new)


class MessageEndpoint:
    def __init__(self, store, authenticated_uid, authorize, available, after_commit, admit_new=None):
        self.store = store
        self.authenticated_uid = authenticated_uid
        self.authorize = authorize
        self.available = available
        self.after_commit = after_commit
        self.admit_new = admit_new

    def _receipt(self, row):
        kind, sender, operation_id, raw_payload, raw_receipt = row
        receipt = json_copy(json.loads(raw_receipt), 8192)
        payload = json.loads(raw_payload)
        fields = {"sender": Field(str, choices=("A", "B")),
                  "recipient": Field(str, choices=("A", "B")),
                  "scope": Field(str, max_length=128), "kind": Field(str, choices=tuple(ROUTES)),
                  "operation_id": Field(str, pattern=HEX_ID), "task_id": Field(str, pattern=HEX_ID),
                  "payload": Field(dict), "payload_sha256": Field(str, pattern=HEX_DIGEST),
                  "receipt_id": Field(str, pattern=HEX_ID), "queued_ns": Field(int)}
        validate_fields(fields, receipt)
        MessagingAdapter.commands["send_" + kind].validate(payload)
        if (receipt["sender"] != sender or ROUTES[kind] != (sender, receipt["recipient"])
                or receipt["kind"] != kind or receipt["operation_id"] != operation_id
                or receipt["scope"] != self.store.scope or receipt["payload"] != payload
                or receipt["payload_sha256"] != digest(payload)
                or receipt["task_id"] != self.store.binding["task_id"]
                or payload["task_id"] != receipt["task_id"]
                or not self.store.binding["created_ns"] <= receipt["queued_ns"] < self.store.binding["expires_at_ns"]
                or ("fixture_sha256" in payload
                    and payload["fixture_sha256"] != self.store.binding["fixture_sha256"])):
            raise ValueError("Message receipt evidence mismatch")
        return receipt

    def _admit(self, context, action, arguments, operation_id):
        try:
            uid = self.authenticated_uid()
            if (context.scope != self.store.scope or type(uid) is not int
                    or self.store.binding["identities"].get(context.principal) != uid):
                return Outcome("rejected", reason="identity_denied")
            if self.authorize(context.principal, action, json_copy(arguments), operation_id) is not True:
                return Outcome("rejected", reason="not_authorized")
        except Exception:
            return Outcome("rejected", reason="not_authorized")
        if self.available() is not True:
            return Outcome("unknown", reason="inbox_unavailable")
        if self.store.clock_ns() >= self.store.binding["retention_until_ns"]:
            return Outcome("unknown", reason="retention_expired")
        return None

    def execute(self, context, action, arguments, operation_id):
        denied = self._admit(context, action, arguments, operation_id)
        if denied is not None:
            return denied
        if action == "inbox":
            kind = arguments["kind"]
            if ROUTES[kind][1] != context.principal:
                return Outcome("rejected", reason="recipient_denied")
            with closing(self.store.connect()) as db:
                rows = db.execute("SELECT kind,sender,operation,payload,receipt FROM messages WHERE kind=?",
                                  (kind,)).fetchall()
            return Outcome("known", {"items": [self._receipt(row) for row in rows]})
        kind = action.removeprefix("send_")
        if kind not in ROUTES or ROUTES[kind][0] != context.principal:
            return Outcome("rejected", reason="sender_denied")
        if arguments["task_id"] != self.store.binding["task_id"]:
            return Outcome("rejected", reason="task_binding_mismatch")
        if "fixture_sha256" in arguments and arguments["fixture_sha256"] != self.store.binding["fixture_sha256"]:
            return Outcome("rejected", reason="fixture_binding_mismatch")
        payload = canonical(arguments)
        if len(payload.encode("utf-8")) > self.store.binding["max_message_bytes"]:
            return Outcome("rejected", reason="message_too_large")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            denied = self._admit(context, action, arguments, operation_id)
            if denied is not None:
                return denied
            row = db.execute("SELECT kind,sender,operation,payload,receipt FROM messages WHERE sender=? AND operation=?",
                             (context.principal, operation_id)).fetchone()
            if row is not None:
                original = self._receipt(row)
                if row[0] != kind or row[3] != payload:
                    return Outcome("rejected", reason="operation_conflict")
                return Outcome("known", {"receipt": original})
            if self.admit_new is not None:
                try:
                    admission = self.admit_new(context.principal, action, json_copy(arguments), operation_id)
                except Exception:
                    return Outcome("unknown", reason="admission_unconfirmed")
                if admission is False:
                    return Outcome("rejected", reason="admission_denied")
                if admission is not True:
                    return Outcome("unknown", reason="admission_unconfirmed")
            if db.execute("SELECT 1 FROM messages WHERE kind=?", (kind,)).fetchone():
                return Outcome("rejected", reason="inbox_full")
            if self.store.clock_ns() >= self.store.binding["expires_at_ns"]:
                return Outcome("rejected", reason="route_expired")
            if kind == "acknowledgement":
                result_row = db.execute("SELECT kind,sender,operation,payload,receipt FROM messages WHERE kind='result'").fetchone()
                if result_row is None:
                    return Outcome("rejected", reason="result_unavailable")
                result_receipt = self._receipt(result_row)
                result_payload = result_receipt["payload"]
                if (arguments["result_operation"] != result_receipt["operation_id"]
                        or arguments["result_digest"] != result_payload["result_digest"]):
                    return Outcome("rejected", reason="result_reference_conflict")
            receipt = {"sender": context.principal, "recipient": ROUTES[kind][1],
                       "scope": context.scope, "kind": kind, "operation_id": operation_id,
                       "task_id": arguments["task_id"], "payload": json_copy(arguments),
                       "payload_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
                       "receipt_id": secrets.token_hex(16), "queued_ns": self.store.clock_ns()}
            db.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?)",
                       (kind, context.principal, operation_id, payload, canonical(receipt)))
        if self.after_commit is not None:
            self.after_commit(json_copy(receipt))
        return Outcome("known", {"receipt": receipt})

    def lookup(self, context, operation_id):
        denied = self._admit(context, "lookup", {}, operation_id)
        if denied is not None:
            return denied
        with closing(self.store.connect()) as db:
            row = db.execute("SELECT kind,sender,operation,payload,receipt FROM messages WHERE sender=? AND operation=?",
                             (context.principal, operation_id)).fetchone()
        if row is None:
            return Outcome("unknown", reason="operation_not_found")
        return Outcome("known", {"receipt": self._receipt(row)})


class MessagingAdapter:
    name = "messaging"
    version = 1
    lookup_effects = ("sender_receipt_read",)
    lookup_fields = RECEIPT_RESULT
    commands = {
        "send_request": CommandSpec(
            "Queue one non-binding A-to-B task request; no acceptance or wake-up is implied.",
            {**TASK_FIELDS, "non_binding": Field(bool, choices=(True,))},
            mutating=True, effects=("bounded_message_delivery",), result_fields=RECEIPT_RESULT),
        "send_result": ResultSpec(
            "Queue one bounded B-to-A result, without manufacturing recipient acknowledgement.",
            {**TASK_FIELDS, "result_digest": Field(str, pattern=HEX_DIGEST),
             "result": Field(dict, max_length=2)},
            mutating=True, effects=("bounded_message_delivery",), result_fields=RECEIPT_RESULT),
        "send_acknowledgement": CommandSpec(
            "Queue A's receipt of one identified result; this creates no further commitment.",
            {"task_id": Field(str, pattern=HEX_ID), "result_operation": Field(str, pattern=HEX_ID),
             "result_digest": Field(str, pattern=HEX_DIGEST),
             "acknowledged": Field(bool, choices=(True,))},
            mutating=True, effects=("bounded_message_delivery",), result_fields=RECEIPT_RESULT),
        "inbox": CommandSpec(
            "Read the authorized recipient view without treating delivery as acknowledgement.",
            {"kind": Field(str, choices=tuple(ROUTES))}, effects=("recipient_message_read",),
            result_fields={"items": Field(list, max_length=1)}),
    }

    def __init__(self, context, endpoint):
        self.context = context
        self.endpoint = endpoint

    def execute(self, action, arguments, operation_id):
        return self.endpoint.execute(self.context, action, arguments, operation_id)

    def lookup(self, operation_id):
        return self.endpoint.lookup(self.context, operation_id)
