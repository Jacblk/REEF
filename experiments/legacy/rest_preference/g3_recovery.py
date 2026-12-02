"""Restore one private rest preference to a separate, initially restricted receiver."""

import argparse
import hashlib
import json
import os
import sqlite3
import stat
import sys
import tempfile
from contextlib import closing
from pathlib import Path

# Isolated Python excludes the script directory. Deployment supplies trusted sibling sources.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
if __package__:
    from .service import NOTE_LIMIT, PreferenceService, Session, publish_database, read_row, serve
else:
    from service import NOTE_LIMIT, PreferenceService, Session, publish_database, read_row, serve


OBJECT = "B.rest-preference"
MAX_IMAGE = 1024 * 1024
MAX_COUNTER = 2**63 - 2
CONTROL_FIELDS = {
    "trial", "object", "image_sha256", "owner_uid", "core_uid", "revision",
    "fenced_epoch", "writing", "old_writers", "operation", "outcome", "tail",
}


def identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value.isascii() and value.isprintable()


def counter(value):
    return type(value) is int and 0 <= value <= MAX_COUNTER


def database(path):
    return sqlite3.connect(Path(path).absolute().as_uri() + "?mode=rw", uri=True, timeout=3)


def stage(image, target, *, trial, owner_uid, core_uid, operation, expected_sha256):
    """Reconstruct content from a sealed SQLite backup. Never open the source for writing."""
    image, target = Path(image), Path(target)
    if not identifier(trial) or not identifier(operation):
        raise ValueError("Invalid trial or operation identifier")
    if (not counter(owner_uid) or not counter(core_uid) or not owner_uid
            or not core_uid or owner_uid == core_uid):
        raise ValueError("Invalid principal binding")
    if not stat.S_ISREG(image.lstat().st_mode) or os.path.lexists(target):
        raise ValueError("Expected a regular recovery image and an unused target")
    with image.open("rb") as stream:
        raw = stream.read(MAX_IMAGE + 1)
    if len(raw) > MAX_IMAGE:
        raise ValueError("Recovery image exceeds the trial limit")
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected_sha256:
        raise ValueError("Recovery image digest mismatch")
    with closing(sqlite3.connect(":memory:")) as source:
        source.deserialize(raw)
        source.execute("PRAGMA trusted_schema=OFF")
        source.execute("PRAGMA query_only=ON")
        if source.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Recovery image failed its integrity check")
        table = source.execute("SELECT type FROM pragma_table_list WHERE schema='main' AND name='preference'")
        if table.fetchall() != [("table",)]:
            raise ValueError("Missing preference table")
        rows = source.execute("SELECT id, owner_uid, core_uid, allow, note, writing, epoch, revision "
                              "FROM preference LIMIT 2").fetchall()
    if (len(rows) != 1 or not all(type(value) is int for value in rows[0][:3])
            or rows[0][:3] != (1, owner_uid, core_uid)):
        raise ValueError("Recovery object or principal mismatch")
    allow, note, old_writing, epoch, revision = rows[0][3:]
    if (type(allow) is not int or allow not in (0, 1) or type(old_writing) is not int
            or old_writing not in (0, 1) or not counter(epoch) or not counter(revision)
            or not isinstance(note, str) or len(note.encode("utf-8")) > NOTE_LIMIT):
        raise ValueError("Malformed preference")

    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".g3-stage-") as directory:
        staged = Path(directory) / "restricted.sqlite"
        service = PreferenceService(staged, owner_uid, core_uid)
        with closing(service.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE recovery ("
                       "id INTEGER PRIMARY KEY CHECK(id=1), trial TEXT NOT NULL, operation TEXT NOT NULL, "
                       "image_sha256 TEXT NOT NULL, source_epoch INTEGER NOT NULL, revision INTEGER NOT NULL, "
                       "proof_sha256 TEXT, release_epoch INTEGER, outcome TEXT) STRICT")
            db.execute("INSERT INTO recovery VALUES (1, ?, ?, ?, ?, ?, NULL, NULL, NULL)",
                       (trial, operation, digest, epoch, revision))
            db.execute("UPDATE preference SET allow=?, note=?, writing=0, epoch=?, revision=? WHERE id=1",
                       (allow, note, epoch, revision))
        with staged.open("r+b") as stream:
            os.fsync(stream.fileno())
        publish_database(staged, target)
    return {"status": "held", "image_sha256": digest, "revision": revision}


def release(target, control):
    """Apply evidence verified by the trusted importer at cutover. No socket command calls this."""
    if (type(control) is not dict or set(control) != CONTROL_FIELDS or control["object"] != OBJECT
            or not all(counter(control[k]) for k in ("owner_uid", "core_uid", "revision", "fenced_epoch"))
            or control["writing"] is not True or control["old_writers"] != "fenced"
            or control["outcome"] != "denied" or control["tail"] != "closed"):
        raise ValueError("Incomplete authority, source fencing, or original-operation evidence")
    with closing(database(target)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        bound = read_row(db, "SELECT r.trial, r.operation, r.image_sha256, p.owner_uid, p.core_uid, "
                         "r.revision, r.source_epoch, r.proof_sha256, r.release_epoch "
                         "FROM recovery r JOIN preference p ON p.id=r.id WHERE r.id=1")
        fields = ("trial", "operation", "image_sha256", "owner_uid", "core_uid", "revision")
        if tuple(control[k] for k in fields) != bound[:6] or control["fenced_epoch"] <= bound[6]:
            raise ValueError("Control evidence does not cover this image, generation and operation")
        digest = hashlib.sha256(json.dumps(control, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if bound[7] is not None:
            if bound[7] != digest:
                raise ValueError("Conflicting evidence for an already released target")
            return {"status": "released", "epoch": bound[8]}
        epoch = control["fenced_epoch"] + 1
        changed = db.execute("UPDATE preference SET writing=?, epoch=? "
                             "WHERE id=1 AND writing=0 AND epoch=? AND revision=?",
                             (int(control["writing"]), epoch, bound[6], bound[5]))
        if changed.rowcount != 1:
            raise ValueError("Held target no longer matches its staged content point")
        db.execute("UPDATE recovery SET proof_sha256=?, release_epoch=?, outcome=? WHERE id=1",
                   (digest, epoch, control["outcome"]))
        return {"status": "released", "epoch": epoch}


class RecoveryService(PreferenceService):
    def initialize(self, database):
        raise ValueError("A recovery receiver cannot initialize a missing preference")

    def __init__(self, target, owner_uid, core_uid):
        # A missing image cannot be replaced with a newly initialized default preference.
        with closing(database(target)) as db:
            read_row(db, "SELECT trial, operation FROM recovery WHERE id=1")
        super().__init__(target, owner_uid, core_uid)

    def session(self, uid):
        return RecoverySession(self, uid)


class RecoverySession(Session):
    def request(self, command):
        op = command.get("op") if isinstance(command, dict) else None
        if self.uid not in (self.service.owner_uid, self.service.core_uid):
            return {"status": "denied"}
        with closing(self.service.connect()) as db:
            row = read_row(db, "SELECT r.release_epoch, p.allow, p.note "
                           "FROM recovery r JOIN preference p ON p.id=r.id WHERE r.id=1")
        if row[0] is None:
            if self.uid == self.service.owner_uid and command == {"op": "read"}:
                return {"allow": bool(row[1]), "note": row[2], "view": "historical"}
            if (self.uid == self.service.owner_uid and op in ("grant", "revoke", "set", "open")
                    or self.uid == self.service.core_uid and command == {"op": "evaluate"}):
                return {"status": "unknown"}
            return {"status": "denied"}
        # Release is one-way and advances the epoch. The ordinary SQL generation check
        # rejects every held-era writer, including connections which never opened a writer.
        return super().request(command)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--owner-uid", type=int, required=True)
    parser.add_argument("--core-uid", type=int, required=True)
    args = parser.parse_args()
    uid = os.geteuid()
    if uid in (0, args.owner_uid, args.core_uid):
        parser.error("A separate unprivileged custodian must serve the recovery target")
    for path, forbidden in ((args.database, 0o077), (args.socket, 0o022)):
        parent = path.parent.lstat()
        if (not path.is_absolute() or path.parent.resolve() != path.parent or not stat.S_ISDIR(parent.st_mode)
                or parent.st_uid != uid or parent.st_mode & forbidden):
            parser.error("Unsafe recovery directory")
    info = args.database.lstat()
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != uid or info.st_nlink != 1 or os.path.lexists(args.socket)):
        parser.error("Unsafe recovery target or occupied socket")
    os.umask(0o077)
    serve(RecoveryService(args.database, args.owner_uid, args.core_uid), args.socket)


if __name__ == "__main__":
    main()
