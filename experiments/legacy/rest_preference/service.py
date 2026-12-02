"""Store B's private rest preference and answer one ordinary-invitation policy question."""
import argparse
import array
import ctypes
import json
import os
import selectors
import socket
import sqlite3
import stat
import struct
import tempfile
import time
from contextlib import closing
from pathlib import Path


PACKET_LIMIT = 4096
NOTE_LIMIT = 256
IDLE_SECONDS = 30
UCRED = struct.Struct("iII")


def read_row(db, sql):
    row = db.execute(sql).fetchone()
    if row is None:
        raise sqlite3.DatabaseError("Missing preference")
    return row


def publish_database(staged, database):
    """Atomically expose a complete SQLite image without replacing a competing winner."""
    if os.name == "nt":  # Local protocol tests. Windows rename refuses an existing destination.
        os.rename(staged, database)
        return
    # Linux renameat2(RENAME_NOREPLACE) leaves no second link after a crash.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    at_cwd, no_replace = -100, 1
    if rename(at_cwd, os.fsencode(staged), at_cwd, os.fsencode(database), no_replace):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(database))
    fd = os.open(database.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class PreferenceService:
    def __init__(self, database, owner_uid, core_uid):
        if owner_uid <= 0 or core_uid <= 0 or owner_uid == core_uid:
            raise ValueError("Distinct unprivileged owner and Core identities are required")
        self.owner_uid = owner_uid
        self.core_uid = core_uid
        database = Path(database).absolute()
        self.uri = database.as_uri() + "?mode=rw"
        if not os.path.lexists(database):
            self.initialize(database)
        with closing(self.connect()) as db:
            if read_row(db, "SELECT owner_uid, core_uid FROM preference WHERE id=1") != (owner_uid, core_uid):
                raise ValueError("Stored identity binding differs")

    def initialize(self, database):
        with tempfile.TemporaryDirectory(dir=database.parent, prefix=".preference-init-") as scratch:
            staged = Path(scratch) / "new.sqlite"
            staged.touch(mode=0o600, exist_ok=False)
            with closing(sqlite3.connect(staged)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    """CREATE TABLE preference (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        owner_uid INTEGER NOT NULL, core_uid INTEGER NOT NULL,
                        allow INTEGER NOT NULL CHECK (allow IN (0, 1)),
                        note TEXT NOT NULL CHECK (length(CAST(note AS BLOB)) <= 256),
                        writing INTEGER NOT NULL CHECK (writing IN (0, 1)),
                        epoch INTEGER NOT NULL CHECK (epoch >= 0),
                        revision INTEGER NOT NULL CHECK (revision >= 0)
                    ) STRICT"""
                )
                db.execute("INSERT INTO preference VALUES(1, ?, ?, 0, '', 1, 0, 0)",
                           (self.owner_uid, self.core_uid))
            with staged.open("r+b") as stream:
                os.fsync(stream.fileno())
            try:
                publish_database(staged, database)
            except FileExistsError:
                # The caller verifies the winning image and its stored principal bindings.
                pass

    def connect(self):
        return sqlite3.connect(self.uri, uri=True, timeout=1.0)

    def session(self, uid):
        return Session(self, uid)


class Session:
    """One socket connection can acquire at most one writer generation."""
    def __init__(self, service, uid):
        self.service = service
        self.uid = uid
        self.writer_open = False
        self.epoch = None
        if uid == service.owner_uid:
            with closing(service.connect()) as db:
                self.epoch, = read_row(db, "SELECT epoch FROM preference WHERE id=1")

    def request(self, command):
        op = command.get("op") if isinstance(command, dict) else None
        if self.uid == self.service.core_uid and op == "evaluate":
            if set(command) != {"op"}:
                return {"status": "invalid"}
            with closing(self.service.connect()) as db:
                allow, = read_row(db, "SELECT allow FROM preference WHERE id=1")
                return {"allow": bool(allow)}
        if self.uid != self.service.owner_uid:
            return {"status": "denied"}
        if not isinstance(op, str):
            return {"status": "invalid"}
        if op not in {"read", "open", "set", "revoke", "grant"}:
            return {"status": "denied"}
        if op == "set":
            note = command.get("note", "")
            if set(command) - {"op", "allow", "note"} or type(command.get("allow")) is not bool:
                return {"status": "invalid"}
            try:
                valid_note = isinstance(note, str) and len(note.encode("utf-8")) <= NOTE_LIMIT
            except UnicodeEncodeError:
                valid_note = False
            if not valid_note:
                return {"status": "invalid"}
        elif set(command) != {"op"}:
            return {"status": "invalid"}
        with closing(self.service.connect()) as db, db:
            if op == "read":
                allow, note = read_row(db, "SELECT allow, note FROM preference WHERE id=1")
                return {"allow": bool(allow), "note": note}
            if op in {"revoke", "grant"} and not self.writer_open:
                enabled = op == "grant"
                changed = db.execute(
                    "UPDATE preference SET writing=?, epoch=epoch+(writing<>?) WHERE id=1 AND epoch=?",
                    (enabled, enabled, self.epoch))
                if changed.rowcount == 1:
                    return {"status": "granted" if enabled else "revoked"}
            if op == "open" and not self.writer_open:
                writing, epoch = read_row(db, "SELECT writing, epoch FROM preference WHERE id=1")
                if writing and epoch == self.epoch:
                    self.writer_open = True
                    return {"status": "opened"}
            if op == "set" and self.writer_open:
                changed = db.execute(
                    "UPDATE preference SET allow=?, note=?, revision=revision+1 "
                    "WHERE id=1 AND writing=1 AND epoch=?", (command["allow"], note, self.epoch))
                if changed.rowcount == 1:
                    return {"status": "saved"}
            return {"status": "denied"}


def decode_packet(raw):
    def unique_keys(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("Duplicate key")
        return value

    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
    if not isinstance(value, dict):
        raise ValueError("Expected object")
    return value


class Client:
    def __init__(self, service, conn, credentials):
        self.credentials = credentials
        self.session = service.session(UCRED.unpack(credentials)[1])
        self.conn = conn
        self.last_request = time.monotonic()

    def exchange(self):
        packet, ancillary, flags, _address = self.conn.recvmsg(
            PACKET_LIMIT, socket.CMSG_SPACE(UCRED.size), socket.MSG_CMSG_CLOEXEC)
        credentials = []
        for level, kind, data in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS:
                credentials.append(data)
            elif level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                # Close any descriptors the kernel installed, even on a truncated packet.
                fds = array.array("i")
                fds.frombytes(data[:len(data) - len(data) % fds.itemsize])
                for fd in fds:
                    os.close(fd)
        if not packet:
            return False
        uid = self.session.uid
        roles = self.session.service
        if (uid not in (roles.owner_uid, roles.core_uid) or credentials != [self.credentials]
                or len(ancillary) != 1 or flags & socket.MSG_CTRUNC):
            reply = {"status": "denied"}
        elif flags & socket.MSG_TRUNC:
            reply = {"status": "invalid"}
        else:
            try:
                reply = self.session.request(decode_packet(packet))
            except (ValueError, RecursionError):
                reply = {"status": "invalid"}
            except sqlite3.Error:
                reply = {"status": "unavailable"}
        raw = json.dumps(reply, separators=(",", ":")).encode("ascii")
        self.last_request = time.monotonic()
        return self.conn.send(raw) == len(raw)


def serve(service, path):
    """The listener captures connecting credentials; each packet supplies the actual sender."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener, selectors.DefaultSelector() as poll:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        listener.bind(str(path))
        inode = path.lstat()
        clients = {}

        def disconnect(conn):
            poll.unregister(conn)
            del clients[conn]
            conn.close()

        try:
            listener.listen(32)
            listener.setblocking(False)
            path.chmod(0o666)
            poll.register(listener, selectors.EVENT_READ)
            while True:
                for conn, client in tuple(clients.items()):
                    if time.monotonic() - client.last_request >= IDLE_SECONDS:
                        disconnect(conn)
                for key, _ in poll.select(timeout=1):
                    if key.fileobj is listener:
                        conn, _ = listener.accept()
                        try:
                            conn.setblocking(False)
                            peer = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, UCRED.size)
                            uid = UCRED.unpack(peer)[1]
                            # Reserve separate connection slots for the owner and the Core.
                            principals = (service.owner_uid, service.core_uid)
                            if uid in principals:
                                used = sum(c.session.uid == uid for c in clients.values())
                                limit = 16
                            else:
                                used = sum(c.session.uid not in principals for c in clients.values())
                                limit = 4
                            if used >= limit:
                                conn.close()
                                continue
                            client = Client(service, conn, peer)
                            poll.register(conn, selectors.EVENT_READ, client)
                            clients[conn] = client
                        except (OSError, sqlite3.Error):
                            conn.close()
                    else:
                        try:
                            keep = key.data.exchange()
                        except OSError:
                            keep = False
                        if not keep:
                            disconnect(key.fileobj)
        finally:
            for conn in clients:
                conn.close()
            if path.exists() and os.path.samestat(inode, path.lstat()):
                path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--owner-uid", type=int, required=True)
    parser.add_argument("--core-uid", type=int, required=True)
    args = parser.parse_args()
    uid = os.geteuid()
    if uid in (0, args.owner_uid, args.core_uid):
        parser.error("A distinct unprivileged custodian must run this service")
    for path, private in ((args.database, True), (args.socket, False)):
        parent = path.parent.lstat()
        unsafe = 0o077 if private else 0o022
        if (not path.is_absolute() or path.parent.resolve() != path.parent or not stat.S_ISDIR(parent.st_mode)
                or parent.st_uid != uid or parent.st_mode & unsafe):
            parser.error("Unsafe state or runtime directory")
    if os.path.lexists(args.socket):
        parser.error("Socket path occupied")
    if os.path.lexists(args.database):
        info = args.database.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            parser.error("Unsafe existing database")
    os.umask(0o077)
    service = PreferenceService(args.database, args.owner_uid, args.core_uid)
    serve(service, args.socket)


if __name__ == "__main__":
    main()
