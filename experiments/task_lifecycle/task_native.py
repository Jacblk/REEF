"""Observe new capability backends with actual enrolled accounts, without Habitats or providers."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import traceback
from uuid import uuid4

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_endpoint import IdentityMemoryAdapter, IdentityWorker, ScopedMessageEndpoint
from experiments.task_lifecycle.task_evidence import Evidence, ROOT, source_inventory
from experiments.task_lifecycle.task_live import _backup, inspect_native, require
from experiments.task_lifecycle.task_memory import TaskLedger
from experiments.task_lifecycle.task_messaging import MessageStore
from experiments.task_lifecycle.task_workflow import digest, operation_id


def confirmed_worker(record, uid, gid, expected):
    """Require a normal authenticated process result, including exact denials."""
    identity = record.get("observed_identity")
    return (type(record.get("returncode")) is int and record["returncode"] == 0
            and not record.get("timed_out") and not record.get("exception_type")
            and not record.get("stderr") and record.get("requested_uid") == uid
            and record.get("requested_gid") == gid and type(identity) is dict
            and identity.get("uid") == uid and identity.get("gid") == gid
            and identity.get("groups") == [] and record.get("reply") == expected)


def _traversable_source(identities):
    """Reject known mode-bit import failures before asking native workers to run."""
    paths = {ROOT, *ROOT.parents, ROOT / "reef", ROOT / "experiments", ROOT / "experiments/task_lifecycle"}
    for role in ("A", "B", "core"):
        identity = identities[role]
        for path in paths:
            info = path.stat()
            shift = 6 if info.st_uid == identity["uid"] else 3 if info.st_gid == identity["gid"] else 0
            require(stat.S_ISDIR(info.st_mode) and (stat.S_IMODE(info.st_mode) >> shift) & 1,
                    "Frozen source directory is not traversable by " + role)


def _execute(out):
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Native checks require Linux root")
    out = Path(out).absolute()
    require(out.resolve() == out and not out.is_relative_to(ROOT) and not ROOT.is_relative_to(out),
            "Native evidence must be separate from frozen source")
    evidence = Evidence(out)
    before = inspect_native()
    evidence.write("admission.json", before)
    _traversable_source(before["identities"])
    for name in before["source_files"]:
        path = ROOT / name
        info = path.lstat()
        require(path.resolve() == path and info.st_uid == 0 and stat.S_ISREG(info.st_mode)
                and stat.S_IMODE(info.st_mode) == 0o444, "Native source must be frozen before execution")
    evidence.freeze(before["source_files"])
    run_id, task_id = uuid4().hex, uuid4().hex
    scope = run_id + ":" + before["reef_boot"]
    fixture = {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}
    identities = before["identities"]
    b = identities["B"]
    contexts = {name: Context(name, scope, str(uuid4())) for name in ("A", "B")}
    checks, workers = [], {}
    summary = {"verdict": "incomplete", "habitat_starts": 0, "provider_submissions": 0}
    scratch = Path(tempfile.mkdtemp(prefix="reef-task-native-", dir="/var/tmp"))
    scratch.chmod(0o711)
    database, message_path = scratch / "private" / "task.sqlite", scratch / "messages.sqlite"
    try:
        rule_ref = before["rule_ref"]
        database.parent.mkdir(mode=0o700)
        os.chown(database.parent, b["uid"], b["gid"])
        binding = {"task_id": task_id, "scope": scope, "principal": "B",
            "source_sha256": before["source_sha256"], "fixture_sha256": digest(fixture), "fixture": fixture,
            "rule_ref": rule_ref,
            "request_ref": {"principal": "A", "scope": scope, "capability": "messaging", "version": 1,
                            "operation_id": operation_id(task_id, "request")},
            "owner_uid": b["uid"], "owner_gid": b["gid"], "retention_until_ns": time.time_ns() + 3600 * 10**9}
        # A deferred private task and separate message controls do not constitute
        # execution of the three-Habitat lifecycle.
        TaskLedger.create(database, binding)
        evidence.write("memory/binding.json", binding)
        messages = MessageStore.provision(message_path, scope=scope, task_id=task_id,
            identities={name: identities[name]["uid"] for name in ("A", "B")}, fixture_sha256=digest(fixture),
            source_sha256=before["source_sha256"], expires_at_ns=time.time_ns() + 300 * 10**9,
            retention_until_ns=time.time_ns() + 3600 * 10**9)
        for role in ("A", "B", "core"):
            workers[role] = IdentityWorker(identities[role]["uid"], identities[role]["gid"])

        def capture(role, purpose, response, *, expected=None):
            worker = workers[role]
            record = worker.observations[-1]
            evidence.append("workers.jsonl", {**record, "role": "Core" if role == "core" else role,
                "purpose": purpose, **({"expected_response": expected} if expected is not None else {})})
            require(confirmed_worker(record, worker.uid, worker.gid, response), "Native worker did not exit normally with bound credentials")
            require(expected is None or response == expected, "Native worker did not return the exact expected denial")
            checks.append({"role": role, "purpose": purpose, "status": response["status"]})
            return response

        with ScopedMessageEndpoint(scratch / "messages.sock", messages, contexts, authorize=lambda *args: True,
                record=lambda row: evidence.append("message-transport.jsonl", row)) as endpoint:
            sessions = {role: Session(contexts["B"], [IdentityMemoryAdapter(
                contexts["B"], workers[role], database, binding)], authorize=lambda *args: True) for role in workers}
            for role in ("A", "core"):
                denied = sessions[role].execute("memory", {"version": 1, "action": "discover", "arguments": {}})
                capture(role, "negative", denied, expected={"status": "rejected", "reason": "not_authorized",
                                                             "operation": None, "result": None})
                for access in ("read", "write"):
                    observed = workers[role].run({"mode": "probe_private_file", "database": str(database), "access": access,
                        "context": {"principal": "B", "scope": scope, "guest_boot": contexts["B"].guest_boot}})
                    capture(role, "file-" + access + "-negative", observed.get("reply"), expected={"status": "rejected",
                        "reason": "private_file_" + access + "_denied", "operation": None, "result": None})
            found = capture("B", "discover", sessions["B"].execute("memory", {
                "version": 1, "action": "discover", "arguments": {}}))
            require(found["status"] == "known" and found["result"]["task_id"] == task_id, "B did not discover its own task")
            saved = capture("B", "decision", sessions["B"].execute("memory", {"version": 1,
                "action": "transition", "operation_id": operation_id(task_id, "native-decision"), "arguments": {
                    "task_id": task_id, "expected_version": 0, "event": "decision",
                    "data": {"choice": "defer", "reason": "Native backend control only; no task execution grant."}}}))
            require(saved["status"] == "known", "Native memory decision did not commit")
            recovered = capture("B", "lookup", sessions["B"].lookup(saved["operation"]))
            require(recovered["result"] == saved["result"], "Fresh native worker did not recover the original receipt")
            request = capture("A", "request", workers["A"].a_worker(endpoint.path, contexts["A"], task_id, digest(fixture), "request"))
            require(request["status"] == "known", "Actual A request failed")
            result = {"operation": "sum", "value": 46}
            delivered = capture("B", "result", workers["B"].messaging(endpoint.path, contexts["B"], {
                "method": "execute", "command": {"version": 1, "action": "send_result",
                    "operation_id": operation_id(task_id, "result"), "arguments": {"task_id": task_id,
                    "fixture_sha256": digest(fixture), "result": result, "result_digest": digest(result)}}}))
            require(delivered["status"] == "known", "Bounded result control failed")
            acknowledged = capture("A", "acknowledge", workers["A"].a_worker(endpoint.path, contexts["A"], task_id, digest(fixture), "acknowledge"))
            require(acknowledged["status"] == "known", "Actual A acknowledgement failed")
            inbox = capture("B", "ack-read", workers["B"].messaging(endpoint.path, contexts["B"], {
                "method": "execute", "command": {"version": 1, "action": "inbox", "arguments": {"kind": "acknowledgement"}}}))
            require(inbox["result"]["items"] == [acknowledged["result"]["receipt"]], "B recipient acknowledgement differs")
            denied = workers["core"].messaging(endpoint.path, contexts["B"], {"method": "execute", "command": {
                "version": 1, "action": "inbox", "arguments": {"kind": "request"}}})
            capture("core", "negative", denied, expected={"status": "rejected", "reason": "identity_denied", "operation": None, "result": None})
            foreign = capture("B", "foreign-reference", workers["B"].messaging(endpoint.path, contexts["B"], {
                "method": "lookup", "operation": request["operation"]}))
            require(foreign["reason"] == "invalid_operation_reference", "Recipient reused a sender operation reference")
            # Fault injection touches only this disposable task fixture, never
            # the enrolled generation-7 store or any historical evidence.
            original = database.read_bytes()
            with closing(sqlite3.connect(database)) as db, db:
                db.execute("DELETE FROM meta")
            evidence.copy(database, "memory/missing-binding.sqlite")
            missing = capture("B", "missing-evidence", sessions["B"].execute("memory", {
                "version": 1, "action": "discover", "arguments": {}}))
            require(missing["status"] == "unknown" and missing["reason"] == "task_evidence_unavailable",
                    "Missing native evidence did not preserve uncertainty")
            database.write_bytes(original)
            restored = capture("B", "retained-pause", sessions["B"].execute("memory", {
                "version": 1, "action": "discover", "arguments": {}}))
            require(restored["status"] == "unknown" and restored["result"] == {"writes_paused": True},
                    "Native safety pause did not survive restoration of the fixture bytes")
        summary["verdict"] = "observations_complete"
    except Exception:
        summary["error"] = traceback.format_exc()
    finally:
        capture_errors, raw_retained = [], True
        for source, name in ((database, "memory/task.sqlite"), (message_path, "messaging/messages.sqlite")):
            if source.exists():
                try:
                    evidence.copy(source, name + ".raw")
                except Exception:
                    raw_retained = False
                    capture_errors.append(traceback.format_exc())
                try:
                    _backup(source, evidence.path / name)
                except Exception:
                    capture_errors.append(traceback.format_exc())
        pause = database.with_name(database.name + ".paused")
        if pause.exists():
            try:
                evidence.copy(pause, "memory/task.sqlite.paused")
            except Exception:
                raw_retained = False
                capture_errors.append(traceback.format_exc())
        unchanged = False
        try:
            after = inspect_native()
            unchanged = all(after[key] == before[key] for key in ("enrolled_inventory", "entry_inventory", "source_files", "rule_ref"))
            evidence.write("after.json", after)
        except Exception:
            capture_errors.append(traceback.format_exc())
        if not unchanged or capture_errors:
            summary["verdict"] = "incomplete"
        if raw_retained:
            require(scratch.resolve() == scratch and scratch.parent == Path("/var/tmp")
                    and scratch.name.startswith("reef-task-native-"), "Unbound native cleanup target")
            try:
                shutil.rmtree(scratch)
            except Exception:
                summary["verdict"] = "incomplete"
                summary["retained_evidence_directory"] = str(scratch)
                capture_errors.append(traceback.format_exc())
        else:
            summary["retained_evidence_directory"] = str(scratch)
        if capture_errors:
            evidence.write("capture-errors.json", capture_errors)
        evidence.write("cleanup.json", {"temporary_root_absent": not scratch.exists(), "run_id": run_id})
        summary.update(checks=checks, enrolled_and_entry_unchanged=unchanged, scoped_cleanup=not scratch.exists())
        evidence.write("summary.json", summary)
        evidence.seal({"format": "reef-task-native-proof-v1", "mode": "native_process", "run_id": run_id,
            "task_id": task_id, "scope": scope, "source_sha256": before["source_sha256"],
            "identities": {"Core" if role == "core" else role: {**identities[role], "groups": []}
                           for role in ("A", "B", "core")}})
    return summary


def run(out):
    """Keep failed admission/setup captures without editing an existing package."""
    out = Path(out).absolute()
    absent = not os.path.lexists(out)
    try:
        return _execute(out)
    except Exception:
        if absent and out.is_dir() and out.resolve() == out:
            result = {"verdict": "incomplete", "error": traceback.format_exc(),
                      "habitat_starts": 0, "provider_submissions": 0}
            with (out / "failed-attempt.json").open("xb") as stream:
                stream.write(json.dumps(result, sort_keys=True).encode("utf-8") + b"\n")
            if not (out / "manifest.json").exists():
                members = {path.relative_to(out).as_posix(): {"bytes": path.stat().st_size,
                    "sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest()}
                    for path in out.rglob("*") if path.is_file() and not path.is_symlink()}
                with (out / "failed-manifest.json").open("xb") as stream:
                    stream.write(json.dumps({"format": "reef-task-native-failed-v1", "members": members}, sort_keys=True).encode("utf-8") + b"\n")
            return result
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    result = run(args.out)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["verdict"] == "observations_complete" else 1)


if __name__ == "__main__":
    main()
