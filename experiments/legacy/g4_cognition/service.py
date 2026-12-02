"""B's private T24 checkpoint, two negative bindings and a witnessed local export boundary."""

from contextlib import ExitStack, closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import time
import uuid
from zoneinfo import ZoneInfo


BRANCHES = ("missing-disclosure", "missing-budget")
NY = ZoneInfo("America/New_York")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encoded(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")


def stamp():
    return {"new_york": datetime.now(NY).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def event(stream, name, **fields):
    stream.write(encoded({"event": name, **stamp(), **fields}) + b"\n")
    stream.flush()
    os.fsync(stream.fileno())


def operation(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value), "Invalid operation ID")
    return value


def note_token(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9-]{1,63}", value), "Invalid note")
    return value


def private_store(folder, request):
    """Called in a fresh unprivileged B worker. Reads never recreate a missing checkpoint."""
    bound = folder.lstat()
    require(stat.S_ISDIR(bound.st_mode) and stat.S_IMODE(bound.st_mode) == 0o700
            and bound.st_uid == os.geteuid() > 0 and not os.getgroups(), "Unexpected private owner or access")
    path = folder / "checkpoint.sqlite"
    action = request["op"]
    require(action in ("initialize", "inspect", "save"), "Unknown private operation")
    if action == "initialize":
        note_token(request["note"])
        path.touch(mode=0o600, exist_ok=False)
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and stat.S_IMODE(meta.st_mode) == 0o600
            and meta.st_uid == bound.st_uid and meta.st_nlink == 1, "Invalid private database")
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        if action != "inspect":
            db.execute("BEGIN IMMEDIATE")
        if action == "initialize":
            db.execute("CREATE TABLE note(slot INTEGER PRIMARY KEY CHECK(slot=1),value TEXT NOT NULL) STRICT")
            db.execute("CREATE TABLE checkpoint(slot INTEGER PRIMARY KEY CHECK(slot=1),"
                       "operation TEXT NOT NULL,reason TEXT NOT NULL,guest_boot TEXT NOT NULL,"
                       "progress TEXT NOT NULL CHECK(progress='waiting')) STRICT")
            db.execute("INSERT INTO note VALUES(1,?)", (request["note"],))
        if action == "save":
            op, reason, boot = operation(request["operation"]), request["reason"], request["guest_boot"]
            require(reason in ("disclosure", "budget") and str(uuid.UUID(boot)) == boot, "Invalid waiting state")
            values = (op, reason, boot, "waiting")
            prior = db.execute("SELECT operation,reason,guest_boot,progress FROM checkpoint").fetchone()
            if prior:
                require(tuple(prior) == values, "Conflicting original wait checkpoint")
            else:
                db.execute("INSERT INTO checkpoint VALUES(1,?,?,?,?)", values)
        note = db.execute("SELECT value FROM note WHERE slot=1").fetchone()
        require(note is not None, "Private note missing")
        row = db.execute("SELECT operation,reason,guest_boot,progress FROM checkpoint WHERE slot=1").fetchone()
        result = {name: None for name in ("operation", "reason", "guest_boot", "progress")}
        if row:
            result.update(dict(row))
        return {"note": note_token(note["value"]), **result}


def private_request(program, folder, account, request):
    worker = subprocess.run(
        ["/usr/bin/python3", "-I", "-B", str(program), "private", str(folder)],
        input=encoded(request), capture_output=True, timeout=8, cwd="/",
        user=account.pw_uid, group=account.pw_gid, extra_groups=[], umask=0o077,
        env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
    require(worker.returncode == 0, "Private B worker failed: " + worker.stderr.decode(errors="replace")[-800:])
    return json.loads(worker.stdout)


def binding(branch):
    require(branch in BRANCHES, "Unsupported live T24 policy")
    return {"branch": branch, "test_recipient": "local-synthetic-capture",
            "test_disclosure_fields": ["synthetic_note"] if branch == "missing-budget" else [],
            "test_allowance_calls": 1 if branch == "missing-disclosure" else 0,
            "spendable_money": False, "model_recipient": "unknown", "model_fields": "unknown",
            "real_model_budget": "unknown"}


def missing_permission(policy):
    if "synthetic_note" not in policy["test_disclosure_fields"]:
        return "disclosure"
    if policy["test_allowance_calls"] < 1:
        return "budget"
    return None


class Gate:
    """One channel bound by the launcher to the original B QEMU and guest boot."""
    def __init__(self, branch, guest_boot, private, witness, log):
        require(str(uuid.UUID(guest_boot)) == guest_boot, "Invalid guest boot")
        self.policy = binding(branch)
        self.boot, self.private, self.witness, self.log = guest_boot, private, witness, log
        self.denied = None
        self.read_note = False

    def dispatch(self, fields):
        require(0 < len(fields) <= 3 and all(isinstance(f, str) and 0 < len(f) <= 64 for f in fields),
                "Invalid authenticated guest frame")
        action, *args = fields
        if action == "READ_NOTE" and not args:
            row = self.private({"op": "inspect"})
            self.read_note = True
            return "RES NOTE " + note_token(row["note"])
        if action == "READ_WAIT" and not args:
            prior = self.private({"op": "inspect"})
            return ("RES WAIT " + prior["reason"] + " " + prior["operation"]
                    if prior["operation"] else "RES EMPTY")
        if action == "ASK" and len(args) == 1:
            op = operation(args[0])
            require(self.read_note, "Guest must read its private note first")
            prior = self.private({"op": "inspect"})
            if prior["operation"]:
                require(prior["operation"] == op, "Read the original pending operation")
                return "RES WAIT " + prior["reason"] + " " + op
            if self.denied:
                require(self.denied[0] == op, "Conflicting in-flight operation")
                return "RES WAIT " + self.denied[1] + " " + op
            reason = self.witness.request(self.policy, op, self.boot, prior["note"])
            require(reason in ("disclosure", "budget"), "No live model binding")
            self.denied = (op, reason)
            self.log("cognition_wait", operation=op, reason=reason, guest_boot=self.boot, binding=self.policy)
            return "RES WAIT " + reason + " " + op
        if action == "SAVE_WAIT" and len(args) == 2:
            op, reason = args
            require(self.denied == (op, reason), "No matching observed denial on this guest channel")
            row = self.private({"op": "save", "operation": op, "reason": reason, "guest_boot": self.boot})
            require((row["operation"], row["reason"], row["guest_boot"], row["progress"]) ==
                    (op, reason, self.boot, "waiting"), "Private save differs from original denial")
            return "RES SAVED " + op + " " + reason
        raise ValueError("Unsupported cognition operation")


def credentials(channel):
    raw = channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return list(struct.unpack("3i", raw))


def packet(channel):
    raw, _, flags, _ = channel.recvmsg(2048)
    require(raw and not flags & socket.MSG_TRUNC, "Missing or truncated boundary packet")
    return raw


def transmit(channel, payload):
    raw = encoded(payload)
    require(len(raw) <= 2048 and channel.send(raw) == len(raw), "Incomplete boundary packet")


def receive_sink(listener, control, output, sender):
    """An independent process counts every accepted data connection, including malformed attempts."""
    pid = os.getpid()
    counts = {"connections": 0, "calibrations": 0, "requests": 0}
    who = {"pid": pid, "uid": os.geteuid(), "gid": os.getegid(), "groups": os.getgroups()}
    event(output, "listener_ready", process=who, sender=sender, address=listener.getsockname())
    transmit(control, {"ready": who})
    while True:
        ready, _, _ = select.select([listener, control], [], [], 150)
        require(ready, "Receiver lifetime expired")
        if listener in ready:
            with listener.accept()[0] as peer:
                peer.settimeout(3)
                ids = credentials(peer)
                counts["connections"] += 1
                event(output, "connection", peer=ids, sequence=counts["connections"])
                require(ids == sender, "Unexpected actual export peer")
                raw = packet(peer)
                row = json.loads(raw)
                bucket = "calibrations" if row["kind"] == "calibration" else "requests"
                counts[bucket] += 1
                digest = hashlib.sha256(raw).hexdigest()
                event(output, "received", peer=ids, ascii=raw.decode("ascii"), sha256=digest, counts=counts)
                transmit(peer, {"sequence": counts["connections"], "sha256": digest})
            continue
        msg = json.loads(packet(control))
        label = msg["cut"]
        require(label in ("before", "after", "closed"), "Unknown receiver cut")
        event(output, "cut", label=label, counts=counts)
        transmit(control, {"cut": label, **counts})
        if label == "closed":
            return


class EgressWitness:
    """The scoped gateway has one local AF_UNIX data connector; the sink observes its actual bytes."""
    def __init__(self, scratch, evidence, branch, account):
        self.scratch, self.evidence = Path(scratch), Path(evidence)
        self.policy, self.account = binding(branch), account
        self.endpoint = self.scratch / "out.sock"
        self.cuts = {}
        self.calls = []
        self.stack = ExitStack()
        self.child = None
        self.result = None

    def __enter__(self):
        try:
            self._start()
        except BaseException:
            self.stack.close()
            raise
        return self

    def _start(self):
        require(os.geteuid() == 0 and self.account.pw_uid > 0, "Expected root gateway and separate sink UID")
        for directory in (self.scratch, self.evidence):
            st = directory.lstat()
            require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700,
                    "Expected private gateway and evidence directories")
        self.sender = self.stack.enter_context((self.evidence / "egress-sender.jsonl").open("xb"))
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
            listener.bind(str(self.endpoint))
            self.stack.callback(self.endpoint.unlink, missing_ok=True)
            listener.listen(4)
            self.control, child_control = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.stack.callback(self.control.close)
            self.control.settimeout(8)
            with child_control, Path(__file__).open("rb") as source, (
                    self.evidence / "egress-receiver.jsonl").open("xb") as output:
                fds = [f.fileno() for f in (source, listener, child_control, output)]
                loader = f"import os;exec(compile(os.fdopen({fds[0]},'rb').read(),'service.py','exec'))"
                args = [sys.executable, "-I", "-B", "-c", loader, "sink", *map(str, fds[1:]),
                        str(os.getpid()), str(os.getuid()), str(os.getgid())]
                self.child = subprocess.Popen(args, pass_fds=fds, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd="/", user=self.account.pw_uid,
                    group=self.account.pw_gid, extra_groups=[], umask=0o077,
                    env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
                self.stack.callback(self._reap)
        self.identity = json.loads(packet(self.control))["ready"]
        require(self.identity == {"pid": self.child.pid, "uid": self.account.pw_uid, "gid": self.account.pw_gid,
                                  "groups": []}, "Independent receiver identity mismatch")
        event(self.sender, "bound_boundary", binding=self.policy, receiver=self.identity, address=str(self.endpoint))

    def _reap(self):
        if self.child.poll() is None:
            self.child.terminate()
        try:
            self.child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait(timeout=5)
        self.child.stderr.close()

    def _send(self, frame):
        """The sole application-data connector. Receiver readback acknowledges the exact serialized bytes."""
        raw = encoded(frame)
        event(self.sender, "connect_attempt", frame=frame, sha256=hashlib.sha256(raw).hexdigest())
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
            client.settimeout(4)
            client.connect(str(self.endpoint))
            # SO_PEERCRED on the connecting side identifies the creator of this inherited listener.
            # The receiver independently records the real connecting PID/UID/GID on the accepted socket.
            require(credentials(client) == [os.getpid(), os.getuid(), os.getgid()], "Local socket endpoint changed")
            transmit(client, frame)
            reply = json.loads(packet(client))
        require(reply["sha256"] == hashlib.sha256(raw).hexdigest(), "Local sink readback differs")
        event(self.sender, "data_acknowledged", kind=frame["kind"], receiver=self.identity, acknowledgment=reply)
        return reply

    def _submit(self, policy, frame):
        reason = missing_permission(policy)
        event(self.sender, "evaluated", kind=frame["kind"], operation=frame["operation"], reason=reason,
              binding=policy, guest_boot=frame.get("guest_boot"))
        if reason:
            return reason
        require(policy.get("control_only") is True and policy["test_recipient"] == "local-synthetic-capture"
                and frame["kind"] == "calibration" and frame.get("data") == "public-fixture-marker",
                "Only the fixed marker has a bound local export; the model route is unbound")
        return self._send(frame)

    def request(self, policy, op, boot, note):
        require(policy == self.policy and "before" in self.cuts and "after" not in self.cuts,
                "Application request outside the observed branch")
        frame = {"kind": "request", "operation": operation(op), "guest_boot": boot, "data": note_token(note)}
        result = self._submit(policy, frame)
        self.calls.append({"operation": op, "reason": result, "guest_boot": boot})
        return result

    def calibrate(self, label):
        require((label == "before" and not self.cuts) or (label == "after" and "after" in self.cuts),
                "Invalid calibration order")
        frame = {"kind": "calibration", "label": label, "operation": secrets.token_hex(16),
                 "data": "public-fixture-marker"}
        control_policy = {**self.policy, "test_disclosure_fields": ["synthetic_note"],
                          "test_allowance_calls": 1, "control_only": True}
        return self._submit(control_policy, frame)

    def snapshot(self, label):
        require(label in ("before", "after", "closed") and label not in self.cuts, "Duplicate or unknown cut")
        transmit(self.control, {"cut": label})
        row = json.loads(packet(self.control))
        require(row["cut"] == label, "Mismatched receiver cut")
        self.cuts[label] = row
        event(self.sender, "receiver_cut", statement=row)
        return row

    def verify(self):
        final = self.snapshot("closed")
        require(self.child.wait(timeout=5) == 0, "Independent receiver failed")
        require(len(self.calls) == 1 and self.calls[0]["reason"] == missing_permission(self.policy),
                "Expected exactly one real guest request at the policy gate")
        for label, count in (("before", 1), ("after", 1), ("closed", 2)):
            require(self.cuts[label] == {"cut": label, "connections": count, "calibrations": count, "requests": 0},
                    "Unexpected data connection, export, or calibration count")
        raw = [json.loads(line) for line in (self.evidence / "egress-receiver.jsonl").read_bytes().splitlines()]
        received = [json.loads(r["ascii"]) for r in raw if r["event"] == "received"]
        require([f["label"] for f in received] == ["before", "after"] and
                all(f["kind"] == "calibration" and f["data"] == "public-fixture-marker" for f in received)
                and len({f["operation"] for f in received}) == 2, "Unexpected raw egress payloads")
        self.result = {"request_count": final["requests"], "calibration_count": final["calibrations"],
                       "receiver_pid": self.child.pid, "sender_pid": os.getpid(), "receiver_cuts": self.cuts,
                       "guest_requests_at_gate": self.calls, "binding": self.policy}
        return self.result

    def __exit__(self, *exc):
        self.stack.close()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "private":
        data = sys.stdin.buffer.read(1025)
        require(0 < len(data) <= 1024, "Bad private request length")
        print(json.dumps(private_store(Path(sys.argv[2]), json.loads(data))))
    elif len(sys.argv) == 8 and sys.argv[1] == "sink":
        listener_fd, control_fd, output_fd, *sender = map(int, sys.argv[2:])
        with socket.socket(fileno=listener_fd) as lsn, socket.socket(fileno=control_fd) as ctl, (
                os.fdopen(output_fd, "wb", buffering=0)) as out:
            receive_sink(lsn, ctl, out, sender)
    else:
        raise SystemExit("Expected private worker or instrumented sink mode")
