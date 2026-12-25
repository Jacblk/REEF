#!/usr/bin/python3 -I
"""Small Linux-only account broker. Install a root-owned copy outside the checkout."""

import argparse
from contextlib import closing, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import stat
import struct
import subprocess
import threading
import time

GROUP = "reef-users"
SHELL = "/usr/local/bin/reef-ssh"
RUNTIME = Path("/run/reef-access")
STATE = Path("/var/lib/reef-access")
LOGIN = re.compile(r"[a-z][a-z0-9_-]{0,30}\Z")
OPERATION = re.compile(r"[0-9a-f]{32}\Z")


def _reply(status="known", reason=None, **result):
    return {"status": status, "reason": reason, "result": result or None}


def _boot():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def _boundary():
    ticks = time.clock_gettime_ns(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK") // 10**9
    return _boot(), ticks


def _login_origin(pid):
    """Use the kernel's peer and its SSH session parent. Ignore all client-supplied timestamps."""
    def process(identity):
        fields = Path(f"/proc/{identity}/stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[1]), int(fields[19])

    parent, start = process(pid)
    if parent <= 1:
        raise ValueError("Unavailable session parent")
    _, login = process(parent)
    return _boot(), login, f"{pid}-{start}"


class LinuxUsers:
    """Only fixed system programs. Never pass password material in an argument."""

    @staticmethod
    def _run(program, *args, data=None):
        subprocess.run(["/usr/sbin/" + program, *args], input=data, check=True, timeout=12,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env={"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C.UTF-8"})

    def ssh_restricted(self, name):
        # A previous Match block can override settings later in sshd_config.
        # Inspect the actual account after useradd and before releasing credentials.
        policy = {"forcecommand": SHELL, "disableforwarding": "yes", "permittty": "no",
                  "permittunnel": "no", "permituserrc": "no", "x11forwarding": "no",
                  "maxsessions": "1", "authenticationmethods": "password",
                  "passwordauthentication": "yes", "pubkeyauthentication": "no"}
        try:
            result = subprocess.run(
                ["/usr/sbin/sshd", "-T", "-C", f"user={name},host=localhost,addr=127.0.0.1"],
                check=True, timeout=5, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError, UnicodeError):
            return False
        effective = {key: value for key, _, value in (row.partition(" ") for row in result.stdout.splitlines())}
        return all(effective.get(key) == value for key, value in policy.items())

    def uid(self, name, marker=None):
        import grp
        import pwd
        try:
            user = pwd.getpwnam(name)
        except KeyError:
            return None
        if (user.pw_shell != SHELL or user.pw_gid != grp.getgrnam(GROUP).gr_gid
                or user.pw_dir != "/var/empty/reef" or user.pw_name != name
                or marker is not None and user.pw_gecos != "REEF-" + marker):
            return -1
        return user.pw_uid

    def create(self, name, marker):
        self._run("useradd", "-M", "-N", "-g", GROUP, "-d", "/var/empty/reef", "-s", SHELL,
                  "-c", "REEF-" + marker, "--", name)

    def lock(self, name, locked):
        self._run("usermod", "-e", "1" if locked else "", "--", name)

    def password(self, name, password):
        self._run("chpasswd", data=f"{name}:{password}\n".encode())

    def delete(self, name):
        # Never recurse over a home directory, kill processes or force deletion.
        self._run("userdel", "--", name)


class AccountBroker:
    """Bind root operations to the installing UID and an immutable creation receipt."""

    def __init__(self, path, owner_uid, linux):
        if type(owner_uid) is not int or owner_uid <= 0:
            raise ValueError("A non-root Core owner is required")
        self.path = path
        self.owner = owner_uid
        self.linux = linux
        self.lock = threading.Lock()
        if not path.exists():
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise PermissionError("Unsafe broker storage")
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts(
                  login_name TEXT PRIMARY KEY, uid INTEGER UNIQUE, creation TEXT UNIQUE,
                  marker TEXT NOT NULL, epoch TEXT, initial_digest TEXT,
                  boot TEXT, issued_tick INTEGER, changing_process TEXT,
                  suspended INTEGER DEFAULT 0, deleting INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS receipts(
                  id TEXT, action TEXT, login_name TEXT, uid INTEGER, PRIMARY KEY(id,action));
                CREATE TABLE IF NOT EXISTS owner(uid INTEGER);
            """)
            owner = db.execute("SELECT uid FROM owner").fetchone()
            if owner is None:
                db.execute("INSERT INTO owner VALUES (?)", (owner_uid,))
                db.commit()
            elif owner[0] != owner_uid:
                raise PermissionError("Core owner changed")

    def call(self, peer_uid, action, **args):
        """In-process interface for local tests with a synthetic user table."""
        return self.handle(peer_uid, action, args, None)

    def handle(self, peer_uid, action, args, origin):
        if type(action) is not str or type(args) is not dict:
            return _reply("rejected", "invalid_account_request")
        # Mutations fence the target in SQLite before invoking Linux tools.
        # Read-only checks for other users can proceed during a slow password reset.
        guard = nullcontext() if action in ("login_ready", "session") else self.lock
        with guard, closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            try:
                with db:
                    if action in ("session", "change_password"):
                        return self._self(db, peer_uid, action, args, origin)
                    if peer_uid != self.owner:
                        return _reply("rejected", "admin_required")
                    if action == "login_ready":
                        if (set(args) != {"linux_uid", "login_name"} or type(args["linux_uid"]) is not int
                                or type(args["login_name"]) is not str):
                            return _reply("rejected", "invalid_account_request")
                        user = self._active(db, args["linux_uid"])
                        if not user or user["login_name"] != args["login_name"] or user["initial_digest"]:
                            return _reply("rejected", "session_revoked")
                        return _reply()
                    return self._manage(db, action, args)
            except (OSError, subprocess.SubprocessError, sqlite3.Error):
                return _reply("unknown", "account_operation_pending")

    def _active(self, db, uid):
        user = db.execute("SELECT * FROM accounts WHERE uid=?", (uid,)).fetchone()
        if (not user or not user["epoch"] or user["suspended"] or user["deleting"]
                or self.linux.uid(user["login_name"], user["marker"]) != uid):
            return None
        return user

    def _self(self, db, uid, action, args, origin):
        user = self._active(db, uid)
        if not user:
            return _reply("rejected", "session_revoked")
        if origin:
            boot, started, process = origin
            if (user["boot"] == boot and started <= user["issued_tick"]
                    and process != user["changing_process"]):
                return _reply("rejected", "session_revoked")
        epoch = user["epoch"]
        if action == "session" and not args:
            return _reply(epoch=epoch, password_change_required=bool(user["initial_digest"]))
        if action != "change_password" or set(args) != {"password", "epoch"} or args["epoch"] != epoch:
            return _reply("rejected", "session_revoked")
        password = args["password"]
        if (type(password) is not str or not 12 <= len(password) <= 128 or not password.isprintable()
                or ":" in password or not password.strip()
                or hashlib.sha256(password.encode()).hexdigest() == user["initial_digest"]):
            return _reply("rejected", "invalid_new_password")
        if not self.linux.ssh_restricted(user["login_name"]):
            return _reply("rejected", "ssh_policy_mismatch")
        db.execute("UPDATE accounts SET epoch=NULL WHERE uid=?", (uid,))
        db.commit()
        try:
            self.linux.password(user["login_name"], password)
        except subprocess.CalledProcessError as error:
            if error.returncode <= 0 or self.linux.uid(user["login_name"], user["marker"]) != uid:
                raise
            # Single-user helper reported a failure. Require fresh SSH
            # authentication, even if PAM changed state before returning.
            # Preserve the first-change requirement and fence every old login.
            db.execute("UPDATE accounts SET epoch=?,boot=?,issued_tick=?,changing_process=NULL "
                       "WHERE uid=?", (secrets.token_hex(16), *_boundary(), uid))
            return _reply("rejected", "invalid_new_password")
        epoch = secrets.token_hex(16)
        db.execute("UPDATE accounts SET epoch=?,initial_digest=NULL,boot=?,issued_tick=?,changing_process=? "
                   "WHERE uid=?", (epoch, *_boundary(), origin[2] if origin else None, uid))
        return _reply(epoch=epoch, password_change_required=False)

    def _manage(self, db, action, args):
        name, op, uid = args.get("login_name"), args.get("operation_id"), args.get("linux_uid")
        observe_only = action == "prepared"
        if observe_only:
            action = "prepare"
        required = {"operation_id", "login_name"}
        if action != "prepare":
            required.add("linux_uid")
        if (action not in ("prepare", "cancel", "issue", "reset", "suspend", "resume", "delete")
                or set(args) != required or type(name) is not str or not LOGIN.fullmatch(name)
                or type(op) is not str or not OPERATION.fullmatch(op)
                or action != "prepare" and (type(uid) is not int or uid <= 0 or uid == self.owner)):
            return _reply("rejected", "invalid_account_request")
        # Keep only a per-operation verifier in the replay journal. Plaintext
        # login names live in the active account table through confirmed userdel.
        verifier = hashlib.sha256(f"{op}/{name}".encode()).hexdigest()
        previous = db.execute("SELECT * FROM receipts WHERE id=? AND action=?", (op, action)).fetchone()
        user = db.execute("SELECT * FROM accounts WHERE login_name=?", (name,)).fetchone()
        if previous:
            if previous["login_name"] != verifier or uid is not None and previous["uid"] != uid:
                return _reply("rejected", "operation_conflict")
            if action == "prepare" and (not user or user["creation"] != op or self.linux.uid(name, user["marker"]) != user["uid"]):
                return _reply("rejected", "account_no_longer_available")
            return _reply(linux_uid=previous["uid"], replayed=True) if action != "prepare" else _reply(linux_uid=previous["uid"])
        result = {}
        if action == "cancel" and (not user or user["creation"] != op or user["epoch"] is not None or
                db.execute("SELECT 1 FROM receipts WHERE id=? AND action='issue'", (op,)).fetchone()):
            return _reply("rejected", "account_already_claimed")
        if action == "prepare":
            if observe_only and (not user or self.linux.uid(name) is None):
                return _reply("unknown", "account_reservation_pending")
            if user and user["creation"] != op:
                return _reply("rejected", "linux_login_in_use")
            if not user:
                if db.execute("SELECT 1 FROM accounts WHERE creation=?", (op,)).fetchone():
                    return _reply("rejected", "operation_conflict")
                if self.linux.uid(name) is not None:
                    return _reply("rejected", "linux_login_in_use")
                marker = secrets.token_hex(16)
                # Persist provenance before useradd. Recovery must never adopt a
                # pre-existing Linux user, even with a recycled name and UID.
                db.execute("INSERT INTO accounts(login_name,creation,marker) VALUES(?,?,?)", (name, op, marker))
                db.commit()
            else:
                marker = user["marker"]
            if self.linux.uid(name) is None:
                self.linux.create(name, marker)
            uid = self.linux.uid(name, marker)
            if uid == -1:
                return _reply("rejected", "linux_identity_changed")
            if not uid or uid <= 0 or uid == self.owner:
                return _reply("unknown", "account_creation_unverified")
            db.execute("UPDATE accounts SET uid=? WHERE login_name=?", (uid, name))
        elif not user or user["uid"] != uid or user["deleting"] and action not in ("cancel", "delete"):
            return _reply("rejected", "managed_account_required")
        elif action in ("cancel", "delete") and user["deleting"] and self.linux.uid(name) is None:
            db.execute("DELETE FROM accounts WHERE uid=?", (uid,))
        elif self.linux.uid(name, user["marker"]) != uid:
            return _reply("rejected", "linux_identity_changed")
        elif action in ("cancel", "delete"):
            db.execute("UPDATE accounts SET deleting=1,epoch=NULL WHERE uid=?", (uid,))
            db.commit()
            self.linux.lock(name, True)
            self.linux.delete(name)
            db.execute("DELETE FROM accounts WHERE uid=?", (uid,))
        elif action in ("resume", "issue", "reset") and not self.linux.ssh_restricted(name):
            return _reply("rejected", "ssh_policy_mismatch")
        elif action in ("suspend", "resume"):
            locked = action == "suspend"
            if locked:
                db.execute("UPDATE accounts SET suspended=1 WHERE uid=?", (uid,))
                db.commit()
            self.linux.lock(name, locked)
            db.execute("UPDATE accounts SET suspended=?,epoch=?,boot=?,issued_tick=?,changing_process=NULL "
                       "WHERE uid=?", (int(locked), secrets.token_hex(16) if user["epoch"] else None,
                                       *_boundary(), uid))
        else:
            if user["suspended"] or action == "issue" and (user["creation"] != op or user["epoch"]):
                return _reply("rejected", "account_not_ready")
            initial = "Aa9!" + secrets.token_urlsafe(24)
            # Fence active sessions before attempting a password write. A lost
            # reply can be resolved with a separate explicit reset, never replayed.
            db.execute("UPDATE accounts SET epoch=NULL WHERE uid=?", (uid,))
            db.commit()
            self.linux.password(name, initial)
            db.execute("UPDATE accounts SET initial_digest=?,epoch=?,boot=?,issued_tick=?,changing_process=NULL "
                       "WHERE uid=?", (hashlib.sha256(initial.encode()).hexdigest(), secrets.token_hex(16),
                                       *_boundary(), uid))
            result["initial_password"] = initial
        db.execute("INSERT INTO receipts VALUES(?,?,?,?)", (op, action, verifier, uid))
        return _reply(linux_uid=uid, **result)


def _exchange(broker, peer, pid, uid):
    with peer:
        deadline = time.monotonic() + 3
        try:
            line = bytearray()
            while b"\n" not in line and len(line) < 4096:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                peer.settimeout(remaining)
                part = peer.recv(4096 - len(line))
                if not part:
                    return
                line.extend(part)
            if not line.endswith(b"\n") or b"\n" in line[:-1]:
                return
            message = json.loads(line)
            action = message["action"]
            origin = _login_origin(pid) if action in ("session", "change_password") else None
            if time.monotonic() >= deadline:
                return
            answer = broker.handle(uid, action, message["arguments"], origin)
            peer.settimeout(3)
            peer.sendall(json.dumps(answer).encode() + b"\n")
        except (OSError, TypeError, ValueError, KeyError, IndexError, RecursionError, sqlite3.Error):
            return


def serve(owner_uid):
    import grp
    if os.geteuid() != 0:
        raise PermissionError("The account broker must run as root")
    os.umask(0o077)
    broker = AccountBroker(STATE / "accounts.db", owner_uid, LinuxUsers())
    gid = grp.getgrnam(GROUP).gr_gid
    core = RUNTIME / "core"
    core.mkdir(exist_ok=True, mode=0o700)
    os.chown(core, owner_uid, gid, follow_symlinks=False)
    core.chmod(0o2750)
    path = RUNTIME / "accounts.sock"
    if path.exists() and stat.S_ISSOCK(path.lstat().st_mode):
        path.unlink()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        os.chown(path, owner_uid, gid)
        path.chmod(0o660)
        server.listen(32)
        workers = {}
        while True:
            peer, _ = server.accept()
            try:
                pid, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                workers = {task: user for task, user in workers.items() if task.is_alive()}
                if (sum(value == uid for value in workers.values()) >= (24 if uid == owner_uid else 8)
                        or uid != owner_uid and sum(value != owner_uid for value in workers.values()) >= 48):
                    peer.close()
                    continue
                task = threading.Thread(target=_exchange, args=(broker, peer, pid, uid))
                task.start()
                workers[task] = uid
            except (OSError, RuntimeError):
                peer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-uid", required=True, type=int)
    serve(parser.parse_args().owner_uid)
