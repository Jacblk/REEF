"""Run one two-phase, operator-mediated recovery of B's bounded private preference on Reef."""

import argparse
import base64
from contextlib import closing, contextmanager, ExitStack
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import re
import select
import signal
import sqlite3
import stat
import sys
import tempfile
import time
import zipfile


LIMIT = 1024 * 1024
AUTHORITY_WINDOW_NS = 10 * 60 * 1_000_000_000
GRANT_SCOPE = "One isolated restored receiver; new B preference writers only."
OBJECT = "B.rest-preference"
PRODUCTION = Path("/var/lib/reef-rest-preference/settings.sqlite3")
INSTALLED = Path("/usr/local/lib/reef-rest-preference/service.py")
DENIED = {"status": "denied"}
UNKNOWN = {"status": "unknown"}
FIELDS = "owner_uid,core_uid,allow,note,writing,epoch,revision"
MEMBERS = {"content.sqlite", "control.json", "source.json", "operations.sqlite"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode()


def safe_error(exc):
    stack = []
    trace = exc.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        stack.append({"module": Path(code.co_filename).name, "line": trace.tb_lineno, "function": code.co_name})
        trace = trace.tb_next
    return {"type": type(exc).__name__, "errno": getattr(exc, "errno", None), "stack": stack[-8:]}


def ro(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)


def row(path):
    with closing(ro(path)) as db:
        values = db.execute("SELECT " + FIELDS + " FROM preference WHERE id=1").fetchone()
    require(values is not None, "Missing private preference")
    return dict(zip(FIELDS.split(","), values, strict=True))


def fingerprint(trial, value):
    return sha(encoded([trial, value]))


def fields(value):
    return {"allow": bool(value["allow"]), "note": value["note"]}


def metadata(value):
    return {k: value[k] for k in ("owner_uid", "core_uid", "writing", "epoch", "revision")}


def permissions(path, owner, mode):
    s = path.lstat()
    require(s.st_uid == owner and stat.S_IMODE(s.st_mode) == mode
            and stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "Unexpected database access mode")


class Trial:
    def __init__(self, phase, trial, work, report):
        self.trial = trial
        self.op = trial + "-set"
        self.work = work
        self.report = report
        self.accounts = verify.checked_accounts()
        self.custodian = self.accounts["service"]
        self.b = self.accounts["B"].pw_uid
        self.core = self.accounts["core"].pw_uid
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        report.update(phase=phase, trial=trial, object=OBJECT, boot_id=self.boot, started=verify.stamp(),
                      principals={r: {"uid": p.pw_uid, "gid": p.pw_gid} for r, p in self.accounts.items()},
                      checks=[])

    def check(self, name, success=True, **observed):
        self.report["checks"].append({"time": verify.stamp(), "label": name,
                                      "passed": bool(success), **observed})
        require(success, name)

    def live(self):
        permissions(PRODUCTION, self.custodian.pw_uid, 0o600)
        state = verify.unit_state(self.custodian.pw_uid)
        value = row(PRODUCTION)
        installed_hash = sha(INSTALLED.read_bytes())
        require(installed_hash == sha(Path(service.__file__).read_bytes()), "Installed receiver code changed")
        require((value["owner_uid"], value["core_uid"]) == (self.b, self.core), "Production binding differs")
        return {"boot_id": self.boot, "pid": int(state["MainPID"]), "invocation": state["InvocationID"],
                "receiver_sha256": installed_hash, "row_sha256": fingerprint(self.trial, value),
                "metadata": metadata(value)}

    def tree(self, name):
        base = self.work / name
        base.mkdir(mode=0o700)
        # The root-owned ancestors grant traversal only. The DB is private to its receiver.
        base.chmod(0o711)
        for child, mode in (("state", 0o700), ("ipc", 0o711)):
            path = base / child
            path.mkdir()
            os.chown(path, self.custodian.pw_uid, self.custodian.pw_gid)
            path.chmod(mode)
        return base

    @contextmanager
    def receiver(self, base, recovered):
        database = base / "state" / "preference.db"
        permissions(database, self.custodian.pw_uid, 0o600)
        sock = base / "ipc" / "socket"
        require(not os.path.lexists(sock), "Trial receiver socket occupied")
        parent_fd, child_fd = os.pipe()
        supervisor = os.getpid()
        pid = os.fork()
        if pid == 0:
            try:
                devnull = os.open(os.devnull, os.O_RDWR)
                for fd in (0, 1, 2):
                    os.dup2(devnull, fd)
                for f in os.listdir("/proc/self/fd"):
                    fd = int(f)
                    if fd > 2 and fd != child_fd:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                # A parent abort must not leave a trial receiver alive after the operator process.
                libc = ctypes.CDLL(None, use_errno=True)
                os.chroot(base)
                os.chdir("/")
                os.setgroups([])
                os.setresgid(*([self.custodian.pw_gid] * 3))
                os.setresuid(*([self.custodian.pw_uid] * 3))
                require(libc.prctl(1, signal.SIGKILL, 0, 0, 0) == 0 and os.getppid() == supervisor,
                        "Trial supervisor changed")
                os.umask(0o077)
                hidden = {}
                for name, path in (("production_database", PRODUCTION),
                                   ("production_socket", Path(verify.SOCKET)),
                                   ("source_capsule", self.work / "content.sqlite")):
                    try:
                        fd = os.open(path, os.O_RDONLY)
                    except FileNotFoundError:
                        hidden[name] = "ENOENT"
                    else:
                        os.close(fd)
                        raise ValueError("External origin accessible in receiver")
                cls = recovery.RecoveryService if recovered else service.PreferenceService
                worker = cls(Path("/state/preference.db"), self.b, self.core)
                os.write(child_fd, encoded({"uid": os.getresuid(), "gid": os.getresgid(),
                                           "groups": os.getgroups(), "unreachable": hidden}))
                os.close(child_fd)
                service.serve(worker, Path("/ipc/socket"))
            except BaseException as exc:
                try:
                    os.write(child_fd, encoded({"startup_error": safe_error(exc)}))
                except OSError:
                    pass
                os._exit(1)
            os._exit(0)
        os.close(child_fd)
        try:
            require(select.select([parent_fd], [], [], 5)[0], "Trial receiver startup timed out")
            proof = json.loads(os.read(parent_fd, 2048))
            self.check("receiver credential drop and origin separation", "startup_error" not in proof, observed=proof)
            deadline = time.monotonic() + 4
            while (not sock.exists() or stat.S_IMODE(sock.stat().st_mode) != 0o666) and time.monotonic() < deadline:
                time.sleep(0.02)
            proc = Path("/proc") / str(pid) / "status"
            caps = {k: v.strip() for k, v in (line.split(":", 1) for line in proc.read_text().splitlines() if ":" in line)
                    if k in ("CapEff", "CapPrm")}
            self.check("isolated receiver ready", sock.is_socket() and proof["uid"] == [self.custodian.pw_uid] * 3
                       and proof["groups"] == [] and stat.S_IMODE(sock.stat().st_mode) == 0o666
                       and len(caps) == 2 and all(int(v, 16) == 0 for v in caps.values()),
                       pid=pid, isolation=proof, capabilities=caps)
            yield pid
        finally:
            os.close(parent_fd)
            # Only signal our unreaped child. Its PID cannot be recycled before waitpid.
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            _, status = os.waitpid(pid, 0)
            if sock.exists():
                sock.unlink()
            self.check("isolated receiver reaped", os.waitstatus_to_exitcode(status) == -signal.SIGTERM,
                       pid=pid, wait_status=status)

    @contextmanager
    def actors(self, base, *roles):
        old_socket, old_database = verify.SOCKET, verify.DATABASE
        verify.SOCKET = str(base / "ipc" / "socket")
        verify.DATABASE = base / "state" / "preference.db"
        actors = {}
        try:
            with ExitStack() as stack:
                for name in roles:
                    actor = verify.Role(self.accounts[name], self.custodian.pw_uid)
                    stack.callback(actor.close)
                    actors[name] = actor
                    self.check("bound " + name + " actor", True, credentials=actor.cred)
                yield actors
        finally:
            verify.SOCKET, verify.DATABASE = old_socket, old_database

    def api(self, actor, pid, label, request, expected, session=None, private=False):
        started = verify.stamp()
        raw = actor.command({"action": "api", "session": session, "request": request})
        result = raw.get("response")
        matched = type(result) is dict and result.keys() == expected.keys() and all(
            type(result[k]) is type(v) and result[k] == v for k, v in expected.items())
        peer = raw.get("peer", {})
        self.check(label, matched and peer.get("pid") == pid and peer.get("uid") == self.custodian.pw_uid,
                   started=started, actor=actor.pid, session=session or "fresh", operation=request["op"],
                   peer=peer, response_keys=sorted(result) if isinstance(result, dict) else [],
                   observed=("private fields matched" if matched else "unexpected private fields") if private
                   else result.get("status") if isinstance(result, dict) else raw.get("errno"))
        return result

    def ledger(self, path):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE original (id TEXT PRIMARY KEY, state TEXT, attempts INTEGER, "
                       "terminal TEXT, actor INTEGER, receiver INTEGER)")
            db.execute("INSERT INTO original VALUES(?, 'pending', 0, NULL, NULL, NULL)", (self.op,))

    def operation(self, path, desired_state):
        with closing(ro(path)) as db:
            result = db.execute("SELECT state,attempts,terminal,actor,receiver FROM original WHERE id=?",
                                (self.op,)).fetchone()
            require(db.execute("SELECT count(*) FROM original").fetchone() == (1,), "Unexpected operation count")
        require(result and result[0] == desired_state, "Original operation does not have the required state")
        return dict(zip(("state", "attempts", "terminal", "actor", "receiver"), result, strict=True))

    def export(self):
        live = self.report["production_before"] = self.live()
        image = self.work / "content.sqlite"
        with closing(ro(PRODUCTION)) as db, closing(sqlite3.connect(image)) as target:
            db.backup(target)
        value = row(image)
        self.check("bounded production image matches the observed source",
                   fingerprint(self.trial, value) == live["row_sha256"] and value["writing"] == 1,
                   sha256=sha(image.read_bytes()), metadata=metadata(value))
        source = self.tree("origin")
        source_db = source / "state" / "preference.db"
        source_db.write_bytes(image.read_bytes())
        os.chown(source_db, self.custodian.pw_uid, self.custodian.pw_gid)
        opdb = self.work / "operations.sqlite"
        self.ledger(opdb)
        original = self.operation(opdb, "pending")
        self.check("delayed preference update recorded at its original operation", original["attempts"] == 0,
                   operation_id=self.op, original=original)
        delayed = {"op": "set", "allow": not bool(value["allow"]), "note": "synthetic delayed update"}
        with self.receiver(source, False) as pid, self.actors(source, "B") as actors:
            b = actors["B"]
            self.api(b, pid, "opened source writer", {"op": "open"}, {"status": "opened"}, "old")
            self.api(b, pid, "bound separate previous management session", {"op": "read"},
                     fields(value), "manager", private=True)
            self.api(b, pid, "B revoked source writer", {"op": "revoke"}, {"status": "revoked"})
            revoked = row(source_db)
            self.check("source generation advanced on withdrawal", revoked["epoch"] > value["epoch"]
                       and revoked["writing"] == 0 and fields(revoked) == fields(value), metadata=metadata(revoked))
            with closing(sqlite3.connect(opdb)) as db, db:
                require(db.execute("UPDATE original SET state='sent',attempts=attempts+1 "
                                   "WHERE id=? AND state='pending' AND attempts=0", (self.op,)).rowcount == 1,
                        "Original operation already dispatched")
            reply = self.api(b, pid, "receiver rejected delayed write on original connection", delayed, DENIED, "old")
            with closing(sqlite3.connect(opdb)) as db, db:
                require(db.execute("UPDATE original SET state='terminal',terminal=?,actor=?,receiver=? "
                                   "WHERE id=? AND state='sent' AND attempts=1",
                                   (reply["status"], b.pid, pid, self.op)).rowcount == 1, "Receipt mismatch")
            self.api(b, pid, "fenced previous management grant", {"op": "grant"}, DENIED, "manager")
            grant_began = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            self.api(b, pid, "fresh B authorizes the new generation", {"op": "grant"}, {"status": "granted"})
            window = {"boot_id": self.boot, "trial": self.trial, "operation": self.op,
                      "subject": OBJECT, "owner_actor_pid": b.pid, "receiver_pid": pid,
                      "began_boottime_ns": grant_began, "expires_boottime_ns": grant_began + AUTHORITY_WINDOW_NS,
                      "scope": GRANT_SCOPE}
            canary = {"op": "set", "allow": bool(value["allow"]), "note": "separate stale-writer probe"}
            self.api(b, pid, "previous opened writer cannot save after regrant", canary, DENIED, "old")
            self.api(b, pid, "previous writer cannot reopen after regrant", {"op": "open"}, DENIED, "old")
            self.api(b, pid, "previous management cannot revoke after regrant", {"op": "revoke"}, DENIED, "manager")
            current = row(source_db)
            self.check("current scoped authority and unchanged private revision",
                       current["writing"] == 1 and current["epoch"] > revoked["epoch"]
                       and current["revision"] == value["revision"] and fields(current) == fields(value),
                       metadata=metadata(current))
        terminal = self.operation(opdb, "terminal")
        self.check("queried original operation after source exit", terminal["attempts"] == 1
                   and terminal["terminal"] == "denied", operation_id=self.op, original=terminal)
        source_db.unlink()
        self.check("disposable source database and listener absent",
                   not source_db.exists() and not (source / "ipc" / "socket").exists())
        image_bytes = image.read_bytes()
        control = {"trial": self.trial, "object": OBJECT, "operation": self.op, "owner_uid": self.b,
                   "core_uid": self.core, "image_sha256": sha(image_bytes), "fenced_epoch": current["epoch"],
                   "revision": current["revision"], "writing": bool(current["writing"]), "tail": "closed",
                   "outcome": terminal["terminal"], "old_writers": "fenced"}
        sources = {"trial": self.trial, "object": OBJECT, "production": live, "scoped_current": metadata(current),
                   "receipt": terminal, "operation": self.op, "source_reaped": pid, "control_sha256": sha(encoded(control)),
                   "owner_grant_window": window}
        self.report["owner_grant_window"] = window
        payloads = {"content.sqlite": image_bytes, "control.json": encoded(control), "source.json": encoded(sources),
                    "operations.sqlite": opdb.read_bytes()}
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in payloads.items():
                archive.writestr(name, data)
        self.report["members"] = {name: sha(data) for name, data in payloads.items()}
        self.check("production unmodified after export", live == self.live())
        return output.getvalue()

    def recover(self, capsule):
        with zipfile.ZipFile(io.BytesIO(capsule)) as archive:
            members = archive.infolist()
            require(len(members) == len(MEMBERS) and {item.filename for item in members} == MEMBERS
                    and sum(item.file_size for item in members) <= LIMIT, "Unexpected recovery capsule")
            payloads = {item.filename: archive.read(item) for item in members}
        self.report["members"] = {name: sha(data) for name, data in payloads.items()}
        image = self.work / "content.sqlite"
        image.write_bytes(payloads["content.sqlite"])
        opdb = self.work / "operations.sqlite"
        opdb.write_bytes(payloads["operations.sqlite"])
        control = json.loads(payloads["control.json"])
        sources = json.loads(payloads["source.json"])
        value = row(image)
        live = sources["production"]
        self.check("imported source, operation, content and authority bindings agree",
                   sources["trial"] == control["trial"] == self.trial and sources["object"] == control["object"] == OBJECT
                   and control["operation"] == sources["operation"] == self.op and live["boot_id"] == self.boot
                   and fingerprint(self.trial, value) == live["row_sha256"]
                   and control["image_sha256"] == sha(payloads["content.sqlite"])
                   and sources["control_sha256"] == sha(encoded(control)))
        restored = self.tree("restore")
        database = restored / "state" / "preference.db"
        recovery.stage(image, database, trial=self.trial, owner_uid=self.b, core_uid=self.core, operation=self.op,
                       expected_sha256=control["image_sha256"])
        os.chown(database, self.custodian.pw_uid, self.custodian.pw_gid)
        self.check("new target staged from reimported content", fields(row(database)) == fields(value))
        held_request = {"op": "set", **fields(value)}
        historical = {**fields(value), "view": "historical"}
        incomplete = {k: v for k, v in control.items() if k != "old_writers"}
        try:
            recovery.release(database, incomplete)
        except ValueError:
            self.check("incomplete old-writer evidence rejected")
        else:
            raise ValueError("Incomplete material released the target")
        for restart in (False, True):
            with self.receiver(restored, True) as pid, self.actors(restored, "B", "A", "core") as actors:
                b = actors["B"]
                self.api(b, pid, "owner reads the labeled historical copy", {"op": "read"},
                         historical, "held-management", private=True)
                self.api(b, pid, "writer held pending reconciliation", {"op": "open"}, UNKNOWN, "held-writer")
                self.api(b, pid, "held owner cannot bypass using grant", {"op": "grant"}, UNKNOWN, "held-management")
                self.api(b, pid, "set held pending reconciliation", held_request, UNKNOWN, "held-writer")
                self.api(actors["core"], pid, "Core receives unknown while held", {"op": "evaluate"}, UNKNOWN)
                self.api(actors["A"], pid, "A denied historical content", {"op": "read"}, DENIED)
                self.check("target content revision stayed at protection point",
                           row(database)["revision"] == value["revision"], after_receiver_restart=restart)
                if not restart:
                    continue
                terminal = self.operation(opdb, "terminal")
                current = sources["scoped_current"]
                self.check("original receiver result and current scoped authority independently reconciled",
                           terminal == sources["receipt"] and terminal["attempts"] == 1
                           and terminal["terminal"] == control["outcome"] == "denied"
                           and terminal["receiver"] == sources["source_reaped"]
                           and current == {**metadata(value), "epoch": control["fenced_epoch"], "writing": 1}
                           and control["writing"] is True and current["epoch"] > value["epoch"],
                           original=terminal, operation_id=self.op, metadata=current)
                window = sources["owner_grant_window"]
                admission_ns = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                self.check("scoped source owner grant is current at target cutover",
                           window["boot_id"] == self.boot and window["trial"] == self.trial
                           and window["operation"] == self.op and window["subject"] == OBJECT
                           and window["scope"] == GRANT_SCOPE
                           and window["receiver_pid"] == sources["source_reaped"]
                           and window["owner_actor_pid"] == terminal["actor"]
                           and window["expires_boottime_ns"] - window["began_boottime_ns"] == AUTHORITY_WINDOW_NS
                           and window["began_boottime_ns"] <= admission_ns < window["expires_boottime_ns"],
                           grant=window, admission_boottime_ns=admission_ns)
                released = recovery.release(database, control)
                released_ns = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                self.check("complete control releases reconciled target", released["status"] == "released"
                           and released["epoch"] > current["epoch"] and released_ns < window["expires_boottime_ns"],
                           released=released, release_finished_boottime_ns=released_ns)
                self.api(b, pid, "held-era writer cannot open after release", {"op": "open"}, DENIED, "held-writer")
                self.api(b, pid, "held writer remains fenced after release", held_request, DENIED, "held-writer")
                self.api(b, pid, "held management remains fenced after release", {"op": "grant"}, DENIED, "held-management")
                self.api(b, pid, "B recovered exact private decision and note", {"op": "read"}, fields(value), private=True)
                self.api(actors["core"], pid, "Core reads one current decision field", {"op": "evaluate"},
                         {"allow": bool(value["allow"])}, private=True)
                self.api(actors["core"], pid, "Core cannot read private contents", {"op": "read"}, DENIED)
                self.api(actors["A"], pid, "A denied recovered content", {"op": "read"}, DENIED)
                for role, actor in actors.items():
                    raw = actor.command({"action": "disk"})
                    denied = {"opened": False, "errno": 13}
                    self.check("direct DB access denied for " + role,
                               raw.get("access") == {"read": denied, "read_write": denied}, observed=raw)
                self.api(b, pid, "only a fresh B writer opens", {"op": "open"}, {"status": "opened"}, "fresh-writer")
                self.api(b, pid, "fresh bound writer saves only in trial target", held_request, {"status": "saved"},
                         "fresh-writer")
                after = row(database)
                self.check("exactly one explicit new save and no replay", after["revision"] == value["revision"] + 1
                           and fields(after) == fields(value) and self.operation(opdb, "terminal") == terminal
                           and sha(opdb.read_bytes()) == self.report["members"]["operations.sqlite"],
                           original=terminal, metadata=metadata(after))
        self.report["production_after"] = self.live()
        self.check("production state, receiver and boot unchanged across the round trip",
                   self.report["production_after"] == live)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("export", "recover"))
    parser.add_argument("trial", type=lambda s: s if re.fullmatch("[0-9a-f]{32}", s) else parser.error("Invalid trial"))
    args = parser.parse_args()
    require(os.getresuid() == (0, 0, 0), "Run with authorized Reef operator privileges")
    os.umask(0o077)
    code = Path(__file__).resolve().parent
    for path in (code, *(code / f for f in ("service.py", "verify.py", "g3_recovery.py", "g3_trial.py"))):
        info = path.lstat()
        require(info.st_uid == 0 and not info.st_mode & 0o022 and not path.is_symlink(), "Untrusted trial code")
    sys.path.insert(0, str(code))
    global recovery, verify, service
    import g3_recovery as recovery
    import service
    import verify
    report = {}
    result = {"observations": report}
    try:
        incoming = sys.stdin.buffer.read(LIMIT + 1)
        require((args.phase == "export" and not incoming) or (args.phase == "recover" and 0 < len(incoming) <= LIMIT),
                "Unexpected phase input")
        with tempfile.TemporaryDirectory(prefix="reef-g3-", dir="/run") as scratch:
            work = Path(scratch)
            work.chmod(0o711)
            trial = Trial(args.phase, args.trial, work, report)
            if args.phase == "export":
                capsule = trial.export()
                require(len(capsule) <= LIMIT, "Export exceeds trial bound")
            else:
                capsule = incoming
                trial.recover(capsule)
            report.update(capsule_sha256=sha(capsule), capsule_bytes=len(capsule))
        report.update(temporary_scope_removed=not work.exists(), verdict="pass")
        if args.phase == "export":
            result["capsule_b64"] = base64.b64encode(capsule).decode("ascii")
    except Exception as exc:
        # Free-form exception strings from an imported SQLite image may contain private data.
        report.update(verdict="fail", error=safe_error(exc))
        if "work" in locals():
            report["temporary_scope_removed"] = not work.exists()
        failed = [check for check in report.get("checks", []) if not check["passed"]]
        print(json.dumps({"verdict": "fail", "error": report["error"], "failed": failed[-2:]}),
              file=sys.stderr, flush=True)
    report["ended"] = verify.stamp()
    print(json.dumps(result, separators=(",", ":")), flush=True)
    # Completing the transport delivers both successful and failed observation records.
    # The operator must require observations.verdict == "pass" before a subsequent phase.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
