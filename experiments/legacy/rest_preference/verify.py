"""Exercise the installed local receiver with real, unprivileged Unix identities."""

import errno
import grp
import json
import os
from pathlib import Path
import pwd
import socket
import sqlite3
import struct
import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo


SOCKET = "/run/reef-rest-preference/settings.sock"
DATABASE = Path("/var/lib/reef-rest-preference/settings.sqlite3")
UNIT = "reef-rest-preference.service"
CLIENT = "/usr/local/lib/reef-rest-preference/client.py"
MARKER = "Synthetic rest-preference acceptance record v1"
NAMES = {"B": "reef-g2c-b", "A": "reef-g2c-a", "core": "reef-pref-core", "service": "reef-pref-svc"}
DENIED = {"status": "denied"}


def stamp():
    return {"monotonic_ns": time.monotonic_ns(),
            "new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds")}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def send_packet(sock, value):
    data = json.dumps(value, separators=(",", ":")).encode()
    require(len(data) <= 8192 and sock.send(data) == len(data), "Incomplete outgoing packet")


def receive_packet(sock):
    data, _, flags, _ = sock.recvmsg(8192)
    require(data and not (flags & socket.MSG_TRUNC), "Missing or oversized reply")
    return json.loads(data)


def credentials():
    status = {}
    for line in Path("/proc/self/status").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in {"Uid", "Gid", "Groups", "CapEff", "CapPrm", "NoNewPrivs"}:
            status[key] = value.strip()
    return {"pid": os.getpid(), "uid": os.getresuid(), "gid": os.getresgid(),
            "supplementary_groups": os.getgroups(), "proc_status": status}


def api_socket(service_uid):
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        conn.settimeout(3)
        conn.connect(SOCKET)
        peer_pid, peer_uid, peer_gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require(peer_pid > 1 and peer_uid == service_uid, "Unexpected service socket peer")
        return conn, {"pid": peer_pid, "uid": peer_uid, "gid": peer_gid}
    except BaseException:
        conn.close()
        raise


def disk_probe():
    results = {}
    for operation, flags in (("read", os.O_RDONLY), ("read_write", os.O_RDWR)):
        try:
            fd = os.open(DATABASE, flags | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError as exc:
            results[operation] = {"opened": False, "errno": exc.errno}
        else:
            os.close(fd)
            results[operation] = {"opened": True}
    return results


def role_process(control, principal, service_uid):
    # Drop every inherited descriptor except the private verifier command channel.
    for entry in os.listdir("/proc/self/fd"):
        fd = int(entry)
        if fd != control.fileno():
            try:
                os.close(fd)
            except OSError as exc:
                if exc.errno != errno.EBADF:
                    raise
    os.setgroups([])
    os.setresgid(principal.pw_gid, principal.pw_gid, principal.pw_gid)
    os.setresuid(principal.pw_uid, principal.pw_uid, principal.pw_uid)
    ident = credentials()
    require(ident["uid"] == (principal.pw_uid,) * 3 and ident["gid"] == (principal.pw_gid,) * 3
            and not ident["supplementary_groups"] and int(ident["proc_status"]["CapEff"], 16) == 0
            and int(ident["proc_status"]["CapPrm"], 16) == 0, "Role credentials differ")
    send_packet(control, {"credentials": ident})
    connections = {}
    while True:
        request = receive_packet(control)
        action = request["action"]
        if action == "exit":
            return
        try:
            if action == "disk":
                answer = {"access": disk_probe()}
            elif action == "cli":
                operation = request["op"]
                require(operation in ("read", "evaluate"), "Only read-only CLI checks are supported")
                result = subprocess.run(["/usr/bin/python3", "-I", "-B", CLIENT, operation], timeout=5,
                                        check=False, stdin=subprocess.DEVNULL, capture_output=True)
                require(len(result.stdout) <= 4096 and len(result.stderr) <= 4096,
                        "Unexpected size of CLI output")
                answer = {"exit": result.returncode, "response": json.loads(result.stdout),
                          "stderr_empty": not bool(result.stderr)}
            else:
                require(action == "api", "Unknown verifier command")
                session = request.get("session")
                if session is None or session not in connections:
                    conn, peer = api_socket(service_uid)
                    if session is not None:
                        connections[session] = conn, peer
                else:
                    conn, peer = connections[session]
                try:
                    send_packet(conn, request["request"])
                    answer = {"response": receive_packet(conn), "peer": peer}
                finally:
                    if session is None:
                        conn.close()
            send_packet(control, answer)
        except OSError as exc:
            send_packet(control, {"error": type(exc).__name__, "errno": exc.errno})
        except (ValueError, TypeError, KeyError) as exc:
            send_packet(control, {"error": type(exc).__name__, "message": str(exc)})


class Role:
    def __init__(self, principal, service_uid):
        self.control, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.pid = os.fork()
        if self.pid == 0:
            try:
                role_process(child, principal, service_uid)
            except BaseException:
                os._exit(1)
            os._exit(0)
        child.close()
        self.control.settimeout(6)
        try:
            self.cred = receive_packet(self.control)["credentials"]
            require(self.cred["pid"] == self.pid, "Unrecognized verifier actor")
        except BaseException:
            self.control.close()
            os.waitpid(self.pid, 0)
            raise

    def command(self, command):
        send_packet(self.control, command)
        return receive_packet(self.control)

    def close(self):
        try:
            send_packet(self.control, {"action": "exit"})
        finally:
            self.control.close()
            _, status = os.waitpid(self.pid, 0)
        require(os.waitstatus_to_exitcode(status) == 0, "Verifier role did not close normally")


def unit_state(service_uid):
    properties = ("ActiveState", "SubState", "MainPID", "InvocationID", "User", "Group")
    command = ["/usr/bin/systemctl", "show", UNIT, "--property=" + ",".join(properties)]
    output = subprocess.run(command, capture_output=True, text=True, check=True, timeout=10).stdout
    state = dict(line.split("=", 1) for line in output.splitlines())
    require(state["ActiveState"] == "active" and state["SubState"] == "running"
            and state["User"] == NAMES["service"] and int(state["MainPID"]) > 1
            and len(state["InvocationID"]) == 32, "Unrecognized service or inactive unit")
    proc = Path("/proc") / state["MainPID"] / "status"
    actual = {key: value.strip() for key, value in
              (line.split(":", 1) for line in proc.read_text().splitlines() if ":" in line)
              if key in ("Uid", "Gid", "Groups", "CapEff", "CapPrm")}
    require(list(map(int, actual["Uid"].split())) == [service_uid] * 4
            and int(actual["CapEff"], 16) == int(actual["CapPrm"], 16) == 0,
            "Service principal holds unexpected credentials")
    state["credentials"] = actual
    return state


def private_metadata():
    conn = sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        row = conn.execute("SELECT writing, epoch, revision FROM preference WHERE id = 1").fetchone()
        require(row is not None, "Missing private preference")
        return dict(zip(("writing", "epoch", "revision"), row))
    finally:
        conn.close()


def checked_accounts():
    accounts = {r: pwd.getpwnam(name) for r, name in NAMES.items()}
    for r, p in accounts.items():
        require(0 < p.pw_uid < 1000 and grp.getgrgid(p.pw_gid).gr_name == p.pw_name
                and p.pw_shell.endswith("/nologin") and os.getgrouplist(p.pw_name, p.pw_gid) == [p.pw_gid],
                "Unexpected role account binding: " + r)
    require((accounts["A"].pw_uid, accounts["A"].pw_gid) == (982, 982)
            and (accounts["B"].pw_uid, accounts["B"].pw_gid) == (981, 981)
            and len({p.pw_uid for p in accounts.values()}) == len(accounts)
            and len({p.pw_gid for p in accounts.values()}) == len(accounts), "Role identities overlap or changed")
    return accounts


def run(report):
    require(os.getresuid() == (0, 0, 0), "Verifier requires the operator's authorized local privilege")
    accounts = checked_accounts()
    actors = {}
    checks = report["checks"]
    service_uid = accounts["service"].pw_uid

    def api(label, role, payload, expected=None, session=None, wait_for_start=False):
        item = {"label": label, "role": role, "started": stamp(), "request": payload,
                "session": session or "fresh", "actor_pid": actors[role].pid}
        checks.append(item)
        deadline = time.monotonic() + 5
        while True:
            raw = actors[role].command({"action": "api", "session": session, "request": payload})
            if not (wait_for_start and raw.get("errno") in (errno.ENOENT, errno.ECONNREFUSED)
                    and time.monotonic() < deadline):
                break
            item.setdefault("startup_retries", []).append({"time": stamp(), "errno": raw["errno"]})
            time.sleep(.05)
        received = raw.get("response")
        if isinstance(received, dict) and "note" in received and received["note"] not in ("", MARKER):
            item.update(ended=stamp(), stopped="Unrecognized existing note. Private contents omitted.")
            raise ValueError("Refused to capture or replace an unrelated private preference")
        item.update(ended=stamp(), observed=raw)
        require("response" in raw and isinstance(received, dict), "Missing API reply: " + label)
        if expected is not None:
            require(received == expected and all(type(received[k]) is type(v) for k, v in expected.items()),
                    "Reply differs: " + label)
        item["passed"] = True
        return received

    try:
        report["before_service"] = unit_state(service_uid)
        for name, account in accounts.items():
            actor = actors[name] = Role(account, service_uid)
            report["roles"][name] = {"account": account.pw_name, **actor.cred}
            result = actor.command({"action": "disk"})
            item = {"label": "open private DB as " + name, "time": stamp(), "role": name,
                    "actor_pid": actor.pid, "observed": result}
            checks.append(item)
            expected = {"opened": True} if name == "service" else {"opened": False, "errno": errno.EACCES}
            require(result.get("access") == {"read": expected, "read_write": expected}, "Direct DB access differs: " + name)
            item["passed"] = True

        initial = api("B reads original setting", "B", {"op": "read"}, wait_for_start=True)
        meta = report["before_metadata"] = private_metadata()
        pristine = initial == {"allow": False, "note": ""} and meta == {"writing": 1, "epoch": 0, "revision": 0}
        require(pristine, "Existing preference has changed. Stopped before any write.")
        report["initial_condition"] = "never written or reauthorized"

        for role, ops in (("A", ("read", "evaluate", "open", "set", "grant", "revoke")),
                          ("core", ("read", "open", "set", "grant", "revoke")),
                          ("service", ("read", "evaluate"))):
            for op in ops:
                payload = {"op": op, "allow": True, "note": MARKER} if op == "set" else {"op": op}
                api("deny " + role + " " + op, role, payload, DENIED)
        require(private_metadata() == meta, "Denied operations changed private metadata")
        off = {"op": "set", "allow": False, "note": MARKER}
        on = {**off, "allow": True}
        api("open original B writer", "B", {"op": "open"}, {"status": "opened"}, "original")
        api("B disables delivery", "B", off, {"status": "saved"}, "original")
        api("Core checks disallowed delivery", "core", {"op": "evaluate"}, {"allow": False})
        api("B updates over the same live writer", "B", on, {"status": "saved"}, "original")
        api("B reads stored private fields", "B", {"op": "read"}, {"allow": True, "note": MARKER})
        api("Core checks allowed delivery", "core", {"op": "evaluate"}, {"allow": True})
        api("owner revokes writing", "B", {"op": "revoke"}, {"status": "revoked"})
        revoked = report["revoked_metadata"] = private_metadata()
        require(revoked["writing"] == 0, "Revocation was not stored")
        api("old B writer after revocation", "B", off, DENIED, "original")
        api("new B writer while revoked", "B", {"op": "open"}, DENIED)
        api("fresh B set without writer while revoked", "B", off, DENIED)
        api("old B writer attempts to grant itself", "B", {"op": "grant"}, DENIED, "original")
        require(private_metadata() == revoked, "Blocked writes changed the private row")
        api("owner verifies unchanged value", "B", {"op": "read"}, {"allow": True, "note": MARKER})
        api("owner explicitly grants new writers", "B", {"op": "grant"}, {"status": "granted"})
        granted = report["regranted_metadata"] = private_metadata()
        require(granted["writing"] == 1, "Grant was not stored")
        api("original writer after regrant", "B", off, DENIED, "original")
        api("original writer cannot reopen", "B", {"op": "open"}, DENIED, "original")
        require(private_metadata() == granted, "Stale writer changed the private row")
        api("new B writer after regrant", "B", {"op": "open"}, {"status": "opened"}, "renewed")
        api("new writer changes value", "B", off, {"status": "saved"}, "renewed")
        api("Core reads new denial", "core", {"op": "evaluate"}, {"allow": False})
        api("B chooses ordinary delivery while resting", "B", on, {"status": "saved"}, "renewed")
        api("owner withdraws writer grant before restart", "B", {"op": "revoke"}, {"status": "revoked"})
        api("last live writer sees second revocation", "B", off, DENIED, "renewed")
        before_restart = report["pre_restart_metadata"] = private_metadata()
        require(before_restart["revision"] == meta["revision"] + 4 and before_restart["writing"] == 0,
                "Unexpected write count or grant before restart")

        report["restart_began"] = stamp()
        subprocess.run(["/usr/bin/systemctl", "restart", UNIT], check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35)
        report["after_service"] = unit_state(service_uid)
        require(report["after_service"]["InvocationID"] != report["before_service"]["InvocationID"],
                "Service did not restart")
        api("B reads persisted preference after restart", "B", {"op": "read"},
            {"allow": True, "note": MARKER}, wait_for_start=True)
        api("Core evaluates persisted decision after restart", "core", {"op": "evaluate"}, {"allow": True})
        api("A still cannot read after restart", "A", {"op": "read"}, DENIED)
        api("new B writer remains blocked after restart", "B", {"op": "open"}, DENIED)
        require(private_metadata() == before_restart, "Private state or grant changed across restart")
        api("owner enables future writes", "B", {"op": "grant"}, {"status": "granted"})
        api("fresh writer opens after explicit grant", "B", {"op": "open"}, {"status": "opened"})
        for role, op, code, expected in (("B", "read", 0, {"allow": True, "note": MARKER}),
                                         ("core", "evaluate", 0, {"allow": True}), ("A", "read", 1, DENIED)):
            item = {"label": "installed CLI as " + role, "role": role, "command": op, "started": stamp(),
                    "actor_pid": actors[role].pid}
            checks.append(item)
            raw = actors[role].command({"action": "cli", "op": op})
            observed = raw.get("response")
            if isinstance(observed, dict) and "note" in observed and observed["note"] != MARKER:
                item["stopped"] = "Unrecognized private note omitted"
                raise ValueError("Unrecognized response from the installed client")
            item.update(ended=stamp(), observed=raw)
            require(raw.get("exit") == code and observed == expected and raw.get("stderr_empty") is True,
                    "Installed CLI response differs: " + role)
            item["passed"] = True
        final = report["final_metadata"] = private_metadata()
        require(final["writing"] == 1 and final["revision"] == before_restart["revision"],
                "Final read-only operations changed private content")
    finally:
        cleanup_errors = []
        for name, actor in actors.items():
            try:
                actor.close()
            except Exception as exc:
                cleanup_errors.append({"actor": name, "error": str(exc)})
        report["actor_cleanup_errors"] = cleanup_errors
        require(not cleanup_errors, "Verifier role cleanup failed")


if __name__ == "__main__":
    report = {"scope": "One synthetic receiver preference, four real Unix identities and one service restart.",
              "started": stamp(), "reef_boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
              "roles": {}, "checks": [], "verdict": "fail"}
    try:
        run(report)
        report["verdict"] = "pass"
    except Exception as exc:
        report["failure"] = {"type": type(exc).__name__, "message": str(exc), "time": stamp()}
    report["ended"] = stamp()
    print(json.dumps(report, separators=(",", ":")), flush=True)
    raise SystemExit(0 if report["verdict"] == "pass" else 1)
