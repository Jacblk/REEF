"""Queue one bounded ordinary invitation for a stopped B under B's live rest policy."""

import argparse
import json
import os
import re
import secrets
import socket
import sqlite3
import stat
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
if __package__:
    from .client import exchange
else:
    from client import exchange
if __package__:
    from .service import UCRED, publish_database, serve
else:
    from service import UCRED, publish_database, serve


BODY_BYTES = 256


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def evaluate_policy(path, custodian_uid, operation):
    """Ask the bound preference service as the ordinary evaluator. Record only its fixed decision."""
    peer = None
    allow = None
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
        conn.settimeout(2)
        try:
            conn.connect(str(path))
            pid, uid, gid = UCRED.unpack(conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, UCRED.size))
            peer = {"pid": pid, "uid": uid, "gid": gid}
            if uid == custodian_uid:
                value = exchange(conn, {"op": "evaluate"})
                if isinstance(value, dict) and set(value) == {"allow"} and type(value["allow"]) is bool:
                    allow = value["allow"]
        except (OSError, ValueError, RecursionError):
            pass
    print(json.dumps({"event": "policy", "operation": operation, "allow": allow, "peer": peer,
                      "evaluator_uid": os.geteuid(), "monotonic_ns": time.monotonic_ns(),
                      "time": datetime.now(ZoneInfo("America/New_York")).isoformat()}), flush=True)
    return allow


class Inbox:
    def __init__(self, database, sender_uid, recipient_uid, contact, evaluate):
        if min(sender_uid, recipient_uid) <= 0 or sender_uid == recipient_uid or not identifier(contact):
            raise ValueError("Invalid invitation participants or contact")
        # The shared packet transport admits two kernel-bound principals. B owns this inbox;
        # the second caller on this endpoint is A, not the preference evaluator.
        self.owner_uid = recipient_uid
        self.core_uid = sender_uid
        self.contact = contact
        self.evaluate = evaluate
        database = Path(database).absolute()
        self.uri = database.as_uri() + "?mode=rw"
        if not os.path.lexists(database):
            with tempfile.TemporaryDirectory(dir=database.parent, prefix=".inbox-") as scratch:
                staged = Path(scratch) / "new.sqlite"
                staged.touch(mode=0o600, exist_ok=False)
                with closing(sqlite3.connect(staged)) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("""CREATE TABLE route (
                        slot INTEGER PRIMARY KEY CHECK (slot=1), sender_uid INTEGER NOT NULL,
                        recipient_uid INTEGER NOT NULL, contact TEXT NOT NULL,
                        published INTEGER NOT NULL CHECK (published IN (0,1))) STRICT""")
                    db.execute("INSERT INTO route VALUES (1, ?, ?, ?, 0)", (sender_uid, recipient_uid, contact))
                    db.execute("""CREATE TABLE delivery (
                        slot INTEGER PRIMARY KEY CHECK (slot=1), operation TEXT NOT NULL UNIQUE,
                        body TEXT NOT NULL CHECK (length(CAST(body AS BLOB)) BETWEEN 1 AND 256),
                        receipt TEXT NOT NULL UNIQUE,
                        decision TEXT NOT NULL CHECK (decision IN ('unanswered','declined'))) STRICT""")
                with staged.open("r+b") as stream:
                    os.fsync(stream.fileno())
                try:
                    publish_database(staged, database)
                except FileExistsError:
                    pass
        with closing(self.connect()) as db:
            row = db.execute("SELECT sender_uid,recipient_uid,contact FROM route WHERE slot=1").fetchone()
            if row != (sender_uid, recipient_uid, contact):
                raise ValueError("Stored invitation participants or contact differ")

    def connect(self):
        return sqlite3.connect(self.uri, uri=True, timeout=3)

    def session(self, uid):
        return InboxSession(self, uid)


def queued(operation, receipt):
    return {"status": "queued", "operation": operation, "receipt": receipt}


class InboxSession:
    def __init__(self, service, uid):
        self.service = service
        self.uid = uid

    def request(self, command):
        if not isinstance(command, dict) or not isinstance(command.get("op"), str):
            return {"status": "invalid"}
        op = command["op"]
        if self.uid == self.service.owner_uid:
            return self.owner(op, command)
        if self.uid != self.service.core_uid or op not in ("submit", "lookup"):
            return {"status": "denied"}
        fields = {"op", "operation"} if op == "lookup" else {"op", "operation", "body", "contact"}
        if set(command) != fields or not identifier(command["operation"]):
            return {"status": "invalid"}
        operation = command["operation"]
        if op == "lookup":
            with closing(self.service.connect()) as db:
                row = db.execute("SELECT receipt FROM delivery WHERE operation=?", (operation,)).fetchone()
                return queued(operation, row[0]) if row else {"status": "unknown"}
        body, contact = command["body"], command["contact"]
        try:
            valid = isinstance(body, str) and 0 < len(body.encode("utf-8")) <= BODY_BYTES
        except UnicodeEncodeError:
            valid = False
        if not valid or not identifier(contact):
            return {"status": "invalid"}
        with closing(self.service.connect()) as db, db:
            # Serialize the idempotency check, capacity check and insertion for this one-slot trial.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT operation,body,receipt FROM delivery WHERE slot=1").fetchone()
            if row and row[0] == operation:
                if body != row[1] or contact != self.service.contact:
                    return {"status": "conflict"}
                return queued(operation, row[2])
            published, = db.execute("SELECT published FROM route WHERE slot=1").fetchone()
            if row or not published or contact != self.service.contact:
                return {"status": "not_queued"}
            allowed = self.service.evaluate(operation)
            if allowed is not True:
                return {"status": "not_queued" if allowed is False else "unknown"}
            receipt = secrets.token_hex(16)
            db.execute("INSERT INTO delivery VALUES (1, ?, ?, ?, 'unanswered')", (operation, body, receipt))
            return queued(operation, receipt)

    def owner(self, op, command):
        if op == "inbox" and set(command) == {"op"}:
            with closing(self.service.connect()) as db:
                rows = db.execute("SELECT operation,body,decision FROM delivery")
                return {"items": [{"operation": operation, "body": body, "decision": decision}
                                  for operation, body, decision in rows]}
        if op == "publish" and set(command) == {"op", "contact"} and command["contact"] == self.service.contact:
            with closing(self.service.connect()) as db, db:
                db.execute("UPDATE route SET published=1 WHERE slot=1 AND published=0")
            return {"status": "published"}
        if op == "decline" and set(command) == {"op", "operation"} and identifier(command["operation"]):
            with closing(self.service.connect()) as db, db:
                row = db.execute("UPDATE delivery SET decision='declined' WHERE operation=? RETURNING decision",
                                 (command["operation"],)).fetchone()
            return {"status": row[0] if row else "unknown"}
        return {"status": "denied"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("socket", "database", "policy-socket"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("sender-uid", "recipient-uid", "policy-uid", "evaluator-uid"):
        parser.add_argument("--" + name, type=int, required=True)
    parser.add_argument("--contact", required=True)
    args = parser.parse_args()
    uids = {args.sender_uid, args.recipient_uid, args.policy_uid, args.evaluator_uid}
    if len(uids) != 4 or min(uids) <= 0 or os.geteuid() != args.evaluator_uid:
        parser.error("Run under the bound evaluator with four distinct unprivileged principals")
    for path, forbidden in ((args.database, 0o077), (args.socket, 0o022)):
        directory = path.parent.lstat()
        if (not path.is_absolute() or path.parent.resolve() != path.parent or not stat.S_ISDIR(directory.st_mode)
                or directory.st_uid != args.evaluator_uid or directory.st_mode & forbidden):
            parser.error("Unsafe inbox directory")
    if os.path.lexists(args.socket):
        parser.error("Occupied inbox socket")
    if os.path.lexists(args.database):
        attr = args.database.lstat()
        if (not stat.S_ISREG(attr.st_mode) or attr.st_nlink != 1 or attr.st_uid != args.evaluator_uid
                or stat.S_IMODE(attr.st_mode) != 0o600):
            parser.error("Unsafe existing inbox database")
    os.umask(0o077)
    inbox = Inbox(args.database, args.sender_uid, args.recipient_uid, args.contact,
                  lambda operation: evaluate_policy(args.policy_socket, args.policy_uid, operation))
    serve(inbox, args.socket)


if __name__ == "__main__":
    main()
