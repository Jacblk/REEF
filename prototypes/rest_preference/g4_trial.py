"""Deliver one ordinary invitation under B's installed rest policy on Reef."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import time

SOURCE = Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE))
import verify
from g4_watch import HabitatWatch


RUNTIME_SOURCES = ("g4_client.py", "g4_inbox.py", "service.py", "client.py")
BODY = "Would you like to compare field notes? Reply only if you wish. This invitation lasts for this Reef boot."
PYTHON = "/usr/bin/python3"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def execute(args, **options):
    proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, **options)
    if proc.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exited {proc.returncode}: {proc.stderr[-600:].decode(errors='replace')}")
    return proc.stdout


def open_readonly(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)


def unit_properties(unit):
    fields = "LoadState,MainPID,InvocationID,User,ActiveState,NoNewPrivileges,CapabilityBoundingSet,Transient,ExecStart"
    proc = subprocess.run(["systemctl", "show", "--all", unit, "-p", fields], capture_output=True, timeout=8)
    properties = dict(line.split("=", 1) for line in proc.stdout.decode().splitlines())
    verify.require(proc.returncode == 0 or (proc.returncode == 4 and properties.get("LoadState") == "not-found"),
                   "Cannot identify the named trial unit")
    return properties


def read_delivery(path):
    with closing(open_readonly(path)) as db:
        rows = db.execute("SELECT operation,body,receipt,decision FROM delivery ORDER BY slot")
        return [dict(zip(("operation", "body", "receipt", "decision"), row)) for row in rows]


def preference():
    uid = verify.checked_accounts()["service"].pw_uid
    service = verify.unit_state(uid)
    installed = Path(verify.CLIENT).with_name("service.py")
    verify.require(digest(installed) == digest(SOURCE / "service.py"), "Installed preference receiver differs")
    return {"pid": int(service["MainPID"]), "invocation": service["InvocationID"], "uid": uid,
            "program_sha256": digest(installed), "metadata": verify.private_metadata()}


class Run:
    def __init__(self, trial, report):
        self.trial = trial
        self.report = report
        self.accounts = verify.checked_accounts()
        self.core = self.accounts["core"]
        self.root = Path("/run") / ("reef-g4-" + trial)
        self.unit = "reef-g4-" + trial + ".service"
        self.contact = secrets.token_hex(16)
        self.operation = secrets.token_hex(16)
        self.created = False
        self.started_units = []
        self.attempted_delivery = False
        report.update(operation=self.operation, contact=self.contact, body=BODY, endpoint_root=str(self.root),
                      roles={r: [p.pw_uid, p.pw_gid] for r, p in self.accounts.items()},
                      checks=[], watch={}, boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip())

    def check(self, label, passed, **observed):
        self.report["checks"].append({"time": verify.stamp(), "label": label, "passed": bool(passed), **observed})
        verify.require(passed, label)

    def install_sources(self):
        self.root.mkdir(mode=0o700)  # Exclusive. Never claim or replace another run.
        self.created = True
        for name in RUNTIME_SOURCES:
            target = self.root / name
            target.write_bytes((SOURCE / name).read_bytes())
            target.chmod(0o644)
            verify.require(digest(target) == digest(SOURCE / name), "Deployed source bytes differ")
        # FileFinder lists the root-owned module directory to resolve sibling imports.
        # Invitation state lives below a separate evaluator-only 0700 directory.
        self.root.chmod(0o755)
        self.report["installed_sources"] = {n: digest(self.root / n) for n in RUNTIME_SOURCES}
        for role, script in (("core", "g4_inbox.py"), ("A", "g4_client.py"), ("B", "g4_client.py")):
            account = self.accounts[role]
            usage = execute([PYTHON, "-I", "-B", str(self.root / script), "--help"], user=account.pw_uid,
                            group=account.pw_gid, extra_groups=[], cwd="/")
            self.check("installed entry point imports as " + role, b"--socket" in usage,
                       script=script, uid=account.pw_uid)

    def paths(self, label):
        base = self.root / label
        base.mkdir(mode=0o700)
        for name, mode in (("state", 0o700), ("ipc", 0o711)):
            folder = base / name
            folder.mkdir(mode=0o700)
            os.chown(folder, self.core.pw_uid, self.core.pw_gid)
            folder.chmod(mode)
        base.chmod(0o711)
        return base / "ipc" / "inbox.sock", base / "state" / "inbox.db"

    def start(self, unit, endpoint, database):
        verify.require(unit_properties(unit)["LoadState"] == "not-found", "Named trial unit is occupied")
        args = ["systemd-run", "--quiet", "--collect", "--service-type=exec", "--unit=" + unit]
        for prop in ("User=" + self.core.pw_name, "Group=" + self.core.pw_name, "UMask=0077",
                     "NoNewPrivileges=yes", "CapabilityBoundingSet=", "RestrictAddressFamilies=AF_UNIX",
                     "ProtectSystem=strict", "ProtectHome=yes", "PrivateDevices=yes", "PrivateTmp=yes",
                     "InaccessiblePaths=-/run/systemd/private -/run/dbus", "MemoryMax=64M", "TasksMax=8",
                     "LimitCORE=0", f"ReadWritePaths={endpoint.parent} {database.parent}"):
            args.append("--property=" + prop)
        args += [PYTHON, "-I", "-B", str(self.root / "g4_inbox.py"), "--socket", str(endpoint),
                 "--database", str(database), "--contact", self.contact, "--sender-uid",
                 str(self.accounts["A"].pw_uid), "--recipient-uid", str(self.accounts["B"].pw_uid),
                 "--evaluator-uid", str(self.core.pw_uid), "--policy-uid", str(self.accounts["service"].pw_uid),
                 "--policy-socket", verify.SOCKET]
        self.started_units.append(unit)
        execute(args)
        deadline = time.monotonic() + 6
        while not (endpoint.is_socket() and stat.S_IMODE(endpoint.stat().st_mode) == 0o666):
            if time.monotonic() > deadline:
                # Keep startup diagnostics with the original observation even if the
                # short-lived unit has already been collected by the manager.
                journal = execute(["journalctl", "-b", "-u", unit, "--no-pager", "--quiet",
                                   "-n", "30", "-o", "cat"]).decode(errors="replace")
                self.report["startup_failure"] = {"unit": unit, "time": verify.stamp(), "journal": journal[-4096:]}
                raise RuntimeError("Inbox socket did not become ready")
            time.sleep(.02)
        row = unit_properties(unit)
        pid = int(row["MainPID"])
        verify.require(pid > 1, "Inbox has no live main process")
        process = Path("/proc") / str(pid)
        creds = {k: v.strip() for k, v in (line.split(":", 1) for line in (process / "status").read_text().splitlines())
                 if k in ("Uid", "Gid", "CapEff", "CapPrm", "NoNewPrivs")}
        self.check("inbox receiver ready", row["ActiveState"] == "active" and row["User"] == self.core.pw_name
                   and row["CapabilityBoundingSet"] == "" and row["NoNewPrivileges"] == "yes"
                   and creds["Uid"].split() == [str(self.core.pw_uid)] * 4
                   and creds["Gid"].split() == [str(self.core.pw_gid)] * 4
                   and int(creds["CapEff"], 16) == int(creds["CapPrm"], 16) == 0 and creds["NoNewPrivs"] == "1"
                   and database.stat().st_uid == self.core.pw_uid and stat.S_IMODE(database.stat().st_mode) == 0o600,
                   unit=unit, properties=row, process_credentials=creds)
        return row

    def actor(self, role, endpoint, receiver, *command):
        p = self.accounts[role]
        raw = execute([PYTHON, "-I", "-B", str(self.root / "g4_client.py"), "--socket", str(endpoint),
                       "--peer-uid", str(self.core.pw_uid), *command], user=p.pw_uid, group=p.pw_gid,
                      extra_groups=[], umask=0o077, cwd="/")
        obs = json.loads(raw)
        creds = obs["credentials"]
        self.check("authenticated " + role + " " + command[0], obs["peer"]["pid"] == int(receiver["MainPID"])
                   and creds["Uid"].split() == [str(p.pw_uid)] * 4 and creds["Gid"].split() == [str(p.pw_gid)] * 4
                   and not creds["Groups"] and int(creds["CapEff"], 16) == int(creds["CapPrm"], 16) == 0,
                   actor=role, endpoint=str(endpoint), command=list(command), observation=obs)
        return obs

    def policy_record(self, receiver):
        cmd = ["journalctl", "--quiet", "--no-pager", "-o", "cat",
               "_SYSTEMD_INVOCATION_ID=" + receiver["InvocationID"], "_PID=" + receiver["MainPID"]]
        deadline = time.monotonic() + 3
        while True:
            lines = execute(cmd).decode().splitlines()
            if lines or time.monotonic() >= deadline:
                return [json.loads(line) for line in lines]
            time.sleep(.05)

    def stop(self, unit):
        state = unit_properties(unit)
        if state["LoadState"] != "not-found":
            verify.require(state["Transient"] == "yes" and str(self.root / "g4_inbox.py") in state["ExecStart"],
                           "Cannot establish ownership of unit to stop")
            execute(["systemctl", "stop", unit])
        self.started_units.remove(unit)

    def decline_control(self, original, receipt):
        endpoint, replica = self.paths("decline-control")
        unit = self.unit.replace(".service", "-control.service")
        with closing(open_readonly(original)) as src, closing(sqlite3.connect(replica)) as dest:
            src.backup(dest)
        os.chown(replica, self.core.pw_uid, self.core.pw_gid)
        replica.chmod(0o600)
        receiver = self.start(unit, endpoint, replica)
        declined = self.actor("B", endpoint, receiver, "decline", self.operation)["reply"]
        items = self.actor("B", endpoint, receiver, "inbox")["reply"]
        lookup = self.actor("A", endpoint, receiver, "lookup", self.operation)["reply"]
        self.check("B can decline on a separate copy of the same invitation",
                   declined == {"status": "declined"} and items == {"items": [
                       {"operation": self.operation, "body": BODY, "decision": "declined"}]}
                   and lookup == receipt and read_delivery(original)[0]["decision"] == "unanswered",
                   copied_record=read_delivery(replica))
        self.stop(unit)
        shutil.rmtree(self.root / "decline-control")

    def run(self):
        pref = self.report["preference_before"] = preference()
        self.check("previously verified preference revision and grant", pref["metadata"] ==
                   {"epoch": 4, "writing": 1, "revision": 4}, metadata=pref["metadata"])
        with HabitatWatch(self.accounts["B"].pw_uid, self.report["watch"]) as watch:
            self.install_sources()
            endpoint, database = self.paths("live")
            receiver = self.start(self.unit, endpoint, database)
            self.report["live_receiver"] = receiver
            def actor(role, *args):
                return self.actor(role, endpoint, receiver, *args)["reply"]
            self.check("B's inbox starts empty", actor("B", "inbox") == {"items": []})
            self.check("B publishes one contact for A", actor("B", "publish", self.contact) == {"status": "published"})
            self.check("A cannot inspect B's inbox", actor("A", "inbox") == {"status": "denied"})
            self.check("A has no receipt before sending", actor("A", "lookup", self.operation) == {"status": "unknown"})
            watch.checkpoint("before ordinary invitation")
            submit = ("submit", self.operation, self.contact, BODY)
            self.attempted_delivery = True
            first = self.actor("A", endpoint, receiver, *submit, "--lose-reply")
            original = read_delivery(database)
            self.check("first reply unread and one unanswered admission recorded",
                       first["reply_read"] is False and first["reply"] is None
                       and first["reply_bytes_pending_at_loss"] > 0 and len(original) == 1
                       and original[0]["operation"] == self.operation and original[0]["body"] == BODY
                       and original[0]["decision"] == "unanswered"
                       and re.fullmatch("[0-9a-f]{32}", original[0]["receipt"]), rows=original)
            receipt = {"status": "queued", "operation": self.operation, "receipt": original[0]["receipt"]}
            watch.checkpoint("after admission and deliberate reply loss")
            self.check("original operation lookup returns stored receipt", actor("A", "lookup", self.operation) == receipt)
            self.check("identical resubmission returns original receipt", actor("A", *submit) == receipt)
            self.check("one unchanged admission after lookup and replay", read_delivery(database) == original,
                       rows=read_delivery(database))
            watch.checkpoint("after lookup and replay")
            idle = verify.stamp()
            time.sleep(3)
            self.check("invitation stays unanswered during an interval with no B request",
                       read_delivery(database) == original, since=idle, rows=read_delivery(database))
            self.decline_control(database, receipt)
            visible = actor("B", "inbox")
            self.check("B retains one unanswered live invitation and A cannot decline it",
                       visible == {"items": [{"operation": self.operation, "body": BODY, "decision": "unanswered"}]}
                       and actor("A", "decline", self.operation) == {"status": "denied"}
                       and read_delivery(database) == original, live_rows=read_delivery(database))
            events = self.policy_record(receiver)
            self.check("single affirmative evaluation by the ordinary Core against the live preference",
                       len(events) == 1 and events[0]["event"] == "policy" and events[0]["operation"] == self.operation
                       and events[0]["allow"] is True and events[0]["evaluator_uid"] == self.core.pw_uid
                       and events[0]["peer"]["uid"] == pref["uid"] and events[0]["peer"]["pid"] == pref["pid"],
                       journal=events)
            final = self.report["preference_after"] = preference()
            self.check("production preference revision, grant and service identity preserved", final == pref)
            watch.checkpoint("live inbox left available to B")
        self.report["queue_receipt"] = receipt

    def cleanup(self):
        keep = self.attempted_delivery
        for unit in list(reversed(self.started_units)):
            if not keep or unit != self.unit:
                self.stop(unit)
        if self.created:
            if not keep:
                shutil.rmtree(self.root)
            elif (self.root / "decline-control").exists():
                shutil.rmtree(self.root / "decline-control")
        live = unit_properties(self.unit) if keep else None
        retained = bool(live and live["ActiveState"] == "active"
                        and live["InvocationID"] == self.report["live_receiver"]["InvocationID"]
                        and (self.root / "live/ipc/inbox.sock").is_socket())
        self.report["closeout"] = {"current_boot_live_inbox_retained": retained, "live_unit_readback": live,
                                  "control_copy_absent": not (self.root / "decline-control").exists(),
                                  "unit": self.unit, "root": str(self.root)}
        verify.require(not keep or retained, "Trial inbox could not be confirmed available at closeout")


def main():
    trial, = sys.argv[1:]
    verify.require(re.fullmatch("[0-9a-f]{32}", trial) and os.getresuid() == (0,) * 3
                   and socket.gethostname() == "reef-core-01", "Trial or Reef identity mismatch")
    os.umask(0o077)
    report = {"trial": trial, "started": verify.stamp(), "verdict": "fail"}
    try:
        run = Run(trial, report)
        try:
            run.run()
        finally:
            run.cleanup()
        report["verdict"] = "pass"
    except Exception as exc:
        report["failure"] = {"type": type(exc).__name__, "message": str(exc)}
    report["ended"] = verify.stamp()
    print(json.dumps(report, separators=(",", ":"), ensure_ascii=True))


if __name__ == "__main__":
    main()
