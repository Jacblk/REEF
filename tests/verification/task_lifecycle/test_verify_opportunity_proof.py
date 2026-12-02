"""Generated two-guest proof controls, never observations of native execution."""

from copy import deepcopy
from contextlib import closing
from datetime import datetime, timezone
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from uuid import UUID, uuid5

from tests.verification.task_lifecycle.test_verify_native_terminal import encoded, digest, independent_fixture, reseal
from verification.task_lifecycle.verify_opportunity_proof import audit


def base_proof(root, choice="defer", *, explicit_enrolled_unpaused=False, extra_sources=()):
    """Construct protocol-shaped test data; no native process or Habitat runs."""
    root.mkdir()
    def write(name, value):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encoded(value) + b"\n")
    def lines(name, rows):
        (root / name).write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
    document, expected = independent_fixture(choice)
    run_id, task_id, scope = (expected[key] for key in ("run_id", "task_id", "scope"))
    outer_boot = scope.split(":")[1]
    guest_boot, replay_boot, host_boot = (f"{prefix}2345678-1234-1234-1234-123456789abc" for prefix in "234")
    state = {"defer": "deferred", "decline": "declined"}[choice]
    def operation(label):
        return uuid5(UUID(task_id), "reef-task-v1:" + label).hex
    operations = {label: operation(label) for label in ("request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}
    operations["bootstrap"] = "56" * 16
    from tests.experiments.task_lifecycle.test_task_controller import OPERATION_LABELS
    fixture = {"allowed_operations": ["compare", "sum"], "measurements": [17, 29]}
    from experiments.task_lifecycle.task_evidence import ROOT, source_inventory
    sources = source_inventory()
    for relative in sources:
        target = root / "source" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    for name in ("task_guest.sh", "task_rules.py", "task_live_terminal.py", "task_endpoint.py",
                 "task_opportunity.py", "task_live_opportunity.py", *extra_sources):
        relative = ("verification/task_lifecycle/" if name.startswith("verify_") else "experiments/task_lifecycle/") + name
        raw = (Path(__file__).resolve().parents[3] / relative).read_bytes()
        target = root / "source" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        sources[relative] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    source_sha = digest(sources)
    identities = {"A": {"name": "fixture-a", "uid": 1001, "gid": 1001},
                  "B": {"name": "fixture-b", "uid": 1002, "gid": 1002},
                  "core": {"name": "fixture-core", "uid": 1003, "gid": 1003}, "kvm_gid": 1004}
    binding = {"principal": "B", "scope": scope, "task_id": task_id, "fixture": fixture,
               "fixture_sha256": digest(fixture), "source_sha256": source_sha, "rule_ref": expected["rule_ref"],
               "request_ref": {"principal": "A", "scope": scope, "capability": "messaging", "version": 1,
                               "operation_id": operations["request"]},
               "controller": {"version": 1, "operations": {"op:" + label: operation(label) for label in OPERATION_LABELS}},
               "owner_uid": 1002, "owner_gid": 1002, "retention_until_ns": 1800086400000000000, "max_events": 64}
    initial_head = digest({"format": "reef-task-ledger-v1", "binding": binding})
    decision = {"basis": {"task_id": task_id, "fixture_sha256": digest(fixture),
                           "request_operation": operations["request"], "rule_ref": expected["rule_ref"]},
                "choice": choice, "reason": "Guest bounded rule and non-binding synthetic task."}
    request = {"task_id": task_id, "expected_version": 0, "event": "decision", "data": decision}
    receipt = {"task_id": task_id, "version": 1, "operation_id": operation("memory:decision"), "guest_boot": guest_boot,
               "request_sha256": digest(request), "previous_head_sha256": initial_head, "event": "decision", "data": decision}
    receipt["head_sha256"] = digest(receipt)
    readback = {"binding": binding, "task_id": task_id, "version": 1, "head_sha256": receipt["head_sha256"],
                "history": [receipt], "state": state, "decision": decision, "intents": {}, "observations": [],
                "candidate": None, "result": None, "delivery": None, "acknowledgement": None, "checkpoint": None}
    initial = {**readback, "version": 0, "head_sha256": initial_head, "history": [], "state": "received", "decision": None}
    write("memory/binding.json", binding)
    with closing(sqlite3.connect(root / "memory/task.sqlite")) as db, db:
        db.execute("CREATE TABLE meta(binding TEXT,version INTEGER,head TEXT)")
        db.execute("CREATE TABLE events(version INTEGER,operation TEXT,request TEXT,receipt TEXT)")
        db.execute("INSERT INTO meta VALUES(?,?,?)", (encoded(binding).decode(), 1, receipt["head_sha256"]))
        db.execute("INSERT INTO events VALUES(?,?,?,?)", (1, receipt["operation_id"], encoded(request).decode(), encoded(receipt).decode()))
    t0 = 1800000000000000000
    payload = {"task_id": task_id, "fixture_sha256": digest(fixture), "non_binding": True}
    message = {"kind": "request", "sender": "A", "recipient": "B", "scope": scope, "task_id": task_id,
               "operation_id": operations["request"], "payload": payload, "payload_sha256": digest(payload),
               "queued_ns": t0 + 2000000000, "receipt_id": "78" * 16}
    (root / "messaging").mkdir()
    with closing(sqlite3.connect(root / "messaging/messages.sqlite")) as db, db:
        db.execute("CREATE TABLE binding(value TEXT)")
        db.execute("CREATE TABLE messages(kind TEXT,sender TEXT,operation TEXT,payload TEXT,receipt TEXT)")
        db.execute("INSERT INTO binding VALUES(?)", (encoded({"schema": 1, "scope": scope, "task_id": task_id,
            "identities": {"A": 1001, "B": 1002}, "fixture_sha256": digest(fixture), "source_sha256": source_sha,
            "created_ns": t0, "expires_at_ns": t0 + 100000000000,
            "retention_until_ns": t0 + 86400000000000, "max_message_bytes": 2048}).decode(),))
        db.execute("INSERT INTO messages VALUES(?,?,?,?,?)", ("request", "A", operations["request"], encoded(payload).decode(), encoded(message).decode()))
    with closing(sqlite3.connect(root / "wakeup.sqlite")) as db, db:
        db.execute("CREATE TABLE scope(run_id TEXT,reef_boot TEXT)")
        db.execute("INSERT INTO scope VALUES(?,?)", (run_id, outer_boot))
        db.execute("CREATE TABLE windows(operation TEXT)")
    def known(result, op=None):
        return {"status": "known", "reason": None, "operation": op, "result": result}
    def execute(capability, action, arguments, op=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if op is not None:
            command["operation_id"] = op
        return {"method": "execute", "capability": capability, "command": command}
    decision_ref = {"principal": "B", "scope": scope, "capability": "memory", "version": 1, "operation_id": receipt["operation_id"]}
    guest_pairs = [
        ({"method": "describe"}, [{"name": name} for name in ("memory", "cognition", "messaging", "rules", "wakeup")]),
        (execute("memory", "discover", {}), known({"task_id": task_id, "version": 0, "head_sha256": initial_head, "state": "received"})),
        (execute("memory", "read", {"task_id": task_id}), known({"task": initial})),
        (execute("rules", "read", {}), known({key: document[key] for key in ("generation", "head_sha256", "rule")})),
        (execute("messaging", "inbox", {"kind": "request"}), known({"items": [message]})),
        (execute("memory", "transition", request, receipt["operation_id"]), known({"receipt": receipt}, decision_ref)),
        (execute("memory", "read", {"task_id": task_id}), known({"task": readback})),
    ]
    events, frames = [], []
    def frame(sender, line):
        frames.append({"visit": 1, "event": "frame", "from": sender, "line": line})
    frame("driver", f"BIND B {guest_boot} {scope} {source_sha}")
    for index, (call, reply) in enumerate(guest_pairs, 1):
        events.append({"sequence": index, "visit": 1, "guest_boot": guest_boot, "principal": "B", "kind": "session",
                       "request": call, "response": reply})
        correlation = f"{index:032x}"
        raw = encoded(call)
        b64 = base64.b64encode(raw).decode()
        chunks = [b64[start:start + 768] for start in range(0, len(b64), 768)]
        request_sha = hashlib.sha256(raw).hexdigest()
        frame("guest", f"G4 REQ {correlation} {len(raw)} {request_sha} {len(chunks)}")
        for number, chunk in enumerate(chunks):
            frame("guest", f"G4 DATA {correlation} {number} {chunk}")
        frame("guest", "G4 END " + correlation)
        frames.extend([{"visit": 1, "event": "guest-request", "guest_boot": guest_boot,
                        "correlation_id": correlation, "request_sha256": request_sha, "request": call},
                       {"visit": 1, "event": "backend-response", "correlation_id": correlation, "response": reply}])
        raw = encoded(reply)
        response_sha = hashlib.sha256(raw).hexdigest()
        b64 = base64.b64encode(raw).decode()
        chunks = [b64[start:start + 768] for start in range(0, len(b64), 768)]
        frame("driver", f"RES {correlation} {len(raw)} {response_sha} {len(chunks)}")
        for number, chunk in enumerate(chunks):
            frame("driver", f"DATA {correlation} {number} {chunk}")
        frame("driver", "END " + correlation)
        frame("guest", f"G4 RECEIVED {correlation} {len(raw)} {response_sha}")
        frames.append({"visit": 1, "event": "guest-response", "correlation_id": correlation,
                       "response_sha256": response_sha, "response": reply})
    outcome = {"state": state, "next_opportunity": None, "reason": None}
    frame("guest", f"G4 DONE {state} {guest_boot} - -")
    frames.append({"visit": 1, "event": "guest-finished", "guest_boot": guest_boot, **outcome})
    lines("events.jsonl", events)
    lines("guest-frames.jsonl", frames)
    write("completion-readback.json", readback)
    write("independent-rule.json", document)
    write("source-manifest.json", sources)
    write("source-after.json", sources)
    enrolled_head = {"generation": 7, "sha256": "aa" * 32}
    enrolled_ref = {"generation": 7, "head_sha256": "aa" * 32, "rule_version": "bounded-rest-deferral-v2", "rule_sha256": "bb" * 32}
    enrolled = {"entries": {"head.json": {"sha256": hashlib.sha256(encoded(enrolled_head) + b"\n").hexdigest()}}}
    enrolled["tree_sha256"] = digest(enrolled["entries"])
    entry = {"entries": {"persistent_store.py": {"sha256": "cc" * 32}}}
    entry["tree_sha256"] = digest(entry["entries"])
    for moment in ("before", "after"):
        write("enrolled-" + moment + ".json", enrolled)
        write("entry-" + moment + ".json", entry)
        write("enrolled-raw-" + moment + "/head.json", enrolled_head)
    images = {name: "dd" * 32 for name in ("kernel_sha256", "stock_initramfs_sha256", "qemu_sha256", "image_sha256")}
    images["controller_sha256"] = sources["experiments/task_lifecycle/task_guest.sh"]["sha256"]
    limits = {"starts": 1, "provider_calls": 0, "windows": 0, "requests": 1, "results": 0, "acknowledgements": 0,
              "wall_seconds": 180, "habitat_runtime_seconds": 100, "habitat_memory_bytes": 536870912,
              "guest_memory_mib": 256, "cpus": 1, "message_bytes": 2048, "retention_seconds": 86400, "quiet_seconds": 5}
    bootstrap = {"grant_id": operations["bootstrap"], "not_before_ns": t0, "expires_ns": t0 + 100000000000,
                 "approval_ref": "generated-test-only"}
    approved = {"format": "reef-native-terminal-run-v1", "run_id": run_id, "task_id": task_id,
        "reef_boot": outer_boot, "hostname": "reef-core-01", "bios_uuid": "52345678-1234-1234-1234-123456789abc",
        "identities": identities, "source_files": sources, "source_sha256": source_sha,
        "entry_files": {"persistent_store.py": "cc" * 32}, "enrolled_inventory_sha256": enrolled["tree_sha256"],
        "head_file_sha256": hashlib.sha256((root / "enrolled-raw-before/head.json").read_bytes()).hexdigest(),
        "images": images, "authorization": {"authorized": True, "reference": "generated-test-only", "scope": "native-terminal-task"},
        "enrolled_rule_ref": enrolled_ref, "rule_ref": expected["rule_ref"], "rule_document": document,
        "fixture": fixture, "fixture_sha256": digest(fixture), "bootstrap": bootstrap, "limits": limits,
        "not_before_ns": t0, "expires_ns": t0 + 100000000000, "retain_until_ns": t0 + 86400000000000}
    write("approved-binding.json", approved)
    admission = {key: approved[key] for key in ("reef_boot", "hostname", "bios_uuid", "identities", "source_files",
        "source_sha256", "entry_files", "enrolled_inventory_sha256", "head_file_sha256", "images")}
    admission.update(head=enrolled_head, rule_ref=enrolled_ref, enrolled_inventory=enrolled, entry_inventory=entry,
                     starts=0, provider_submissions=0, observed_ns=t0 + 100000000)
    write("admission.json", admission)
    unit, invocation, instance, pid = "reef-task-" + run_id + "-bootstrap-b.service", "fixture-invocation", "fixture-instance", 4321
    status = "Uid:\t1002 1002 1002 1002\nGid:\t1002 1002 1002 1002\nGroups:\t1002 1004\n"
    props = {"Result": "success", "SubState": "exited", "MainPID": "0", "ExecMainStatus": "0", "InvocationID": invocation}
    boot = {"visit": 1, "guest_boot": guest_boot, "principal": "B", "outcome": outcome,
        "start": {"authority": "bootstrap", "operation_id": operations["bootstrap"], "unit": unit,
                  "invocation": invocation, "uid": 1002, "gid": 1002, "groups": [1002, 1004], "outer_boot": outer_boot,
                  "pid": pid, **images, "authenticated": True, "kvm": True, "proc_status": status,
                  "guest_hello": "G4 READY " + guest_boot + " fixture"},
        "release": {"normal": True, "management": props, "process_absent": True, "unit_absent": True, "runtime_absent": True}}
    write("boots.json", [boot])
    write("bootstrap-consumed.json", {**bootstrap, "run_id": run_id, "reef_boot": outer_boot, "unit": unit,
                                      "instance": instance, "uid": 1002, "maximum_starts": 1, "consumed_ns": t0 + 3000000000})
    def stamp(seconds):
        return {"new_york": datetime.fromtimestamp(t0 / 1e9 + seconds, timezone.utc).isoformat()}
    nonce = "ab" * 16
    raw_events = [
        {"event": "registered_b", "pid": pid, "unit": unit, "instance": instance, "status": {"InvocationID": invocation},
         "kvm": {"enabled": True, "present": True}, "descriptors": {"5": "/dev/kvm"},
         "limits": {"memory.max": "536870912", "memory.swap.max": "0", "pids.max": "32", "cpu.max": "100000 100000"}, "cgroup_members": [str(pid)]},
        {"event": "authenticated_guest", "unit": unit, "guest_boot_id": guest_boot, "instance": instance, "nonce": nonce, **stamp(4)},
        {"event": "released_original_b", "unit": unit, "guest_boot_id": guest_boot, "instance": instance, "pidfd_exit": True,
         "state": {"InvocationID": invocation, "ExecMainCode": "1", "ExecMainStatus": "0", "Result": "success"}, **stamp(10)},
        {"event": "b_unit_cleanup", "unit": unit, "state_before_stop": {"InvocationID": invocation, "Transient": "yes", "User": "fixture-b"}},
        {"event": "requested_normal_b_unit", "kernel_sha256": images["kernel_sha256"], "image_sha256": images["image_sha256"],
         "argv": ["qemu", "-machine", "pc,accel=kvm", "-nic", "none"],
         "properties": ["RuntimeMaxSec=100s", "Restart=no", "MemoryMax=512M", "MemorySwapMax=0", "TasksMax=32"]},
        {"event": "from_guest", "line": boot["start"]["guest_hello"]}, {"event": "to_guest", "line": "CHALLENGE " + nonce},
        {"event": "from_guest", "line": f"G4 CHALLENGE {nonce} {guest_boot}"}, {"event": "from_guest", "line": "G4 POWEROFF " + guest_boot},
    ]
    raw_events[-1:-1] = [{"event": "to_guest" if row["from"] == "driver" else "from_guest", "line": row["line"]}
                         for row in frames if row["event"] == "frame"] + [{"event": "to_guest", "line": "CLOSE " + guest_boot}]
    write("boot-1/proc-status.json", {"pid": pid, "text": status})
    lines("boot-1/events.jsonl", raw_events)
    (root / "boot-1/guest-serial.raw").write_bytes(("\r\n".join(row["line"] for row in raw_events
        if row["event"] == "from_guest") + "\r\n").encode("ascii"))
    write("boot-1/management-release.json", {"uid": 1003, "groups": [], "properties": props})
    write("boot-1/management-final.json", {"uid": 1003, "groups": [], "properties": {"LoadState": "not-found"}, "cgroup_present": False})
    write("boot-1/release-status.json", {"normal": True, "unit": unit, "invocation": invocation, "guest_boot": guest_boot})
    replay_context = {"principal": "B", "scope": scope, "guest_boot": replay_boot}
    snapshot = {"memory_version": 1, "memory_head": receipt["head_sha256"], "messages": 1, "windows": 0, "provider_files": [], "starts": 1}
    replay_record = {"started_ns": t0 + 11000000000, "finished_ns": t0 + 14000000000,
        "started_monotonic_ns": 11000000000, "finished_monotonic_ns": 14000000000, "context": replay_context,
        "lookup": {"request": {"method": "lookup", "operation": decision_ref}, "response": known({"receipt": receipt}, decision_ref)},
        "replay": {"request": guest_pairs[5][0], "response": guest_pairs[5][1]},
        "read": {"request": guest_pairs[6][0], "response": guest_pairs[6][1]}, "before": snapshot, "after": deepcopy(snapshot),
        "coordinator": {**outcome, "starts": 0, "replayed": True}}
    write("terminal-replay.json", replay_record)
    write("wakeup-replays.json", [])
    write("quiet-observation.json", {"started_monotonic_ns": 15000000000, "finished_monotonic_ns": 21000000000,
                                      "starts_before": 1, "starts_after": 1})
    watcher = {"verdict": "pass", "boot_id": outer_boot, "b_uid": 1002, "kvm_device": {"gid": 1004},
        "qemu_sha256": images["qemu_sha256"], "launcher_device": 1, "launcher_inode": 2,
        "armed": {"monotonic_ns": 1}, "closed": {"monotonic_ns": 23000000000},
        "controls": [{"phase": phase, "pid": control_pid, "exit_code": 0, "argv": ["qemu", "--version"], "uid": 65534,
                      "supplementary_groups": [], "version": "QEMU emulator version fixture"} for phase, control_pid in (("before", 4320), ("after", 4322))],
        "events": [{"phase": phase, "pid": event_pid, "mask": 0x1000, "version": 3, "device": 1, "inode": 2,
                    "read": {"monotonic_ns": stamp_ns}} for phase, event_pid, stamp_ns in
                   (("before-control", 4320, 2), ("guest-start", pid, 3000000000), ("after-control", 4322, 22000000000))],
        "checkpoints": [{"qemu_matches": [], "b_kvm_descriptors": [], "b_leaves": {}, "systemd_units": []}]}
    write("execution.json", watcher)
    write("runtime-cleanup.json", {"runtime": "/run/reef-task-" + run_id, "observed_exists": False,
                                   "units": {unit: {"properties": {"LoadState": "not-found"}, "cgroup_exists": False}}})
    write("summary.json", {"verdict": "observations_complete", **outcome, "starts": 1, "replayed": False})
    # Native-shaped records below are generated controls, never host observations.
    worker_pid = 5000
    def worker(role, purpose, request, reply, start_seconds, output_key="response"):
        nonlocal worker_pid
        worker_pid += 1
        identity = {**{key: identities[role][key] for key in ("uid", "gid")}, "groups": [], "pid": worker_pid}
        return {"role": "Core" if role == "core" else role, "purpose": purpose, "request": request,
                "argv": ["python", "-I", "-B", "/fixture/experiments/task_lifecycle/task_endpoint.py", "worker"],
                "requested_uid": identity["uid"], "requested_gid": identity["gid"], "started_ns": t0 + int(start_seconds * 1e9),
                "finished_ns": t0 + int(start_seconds * 1e9) + 10000000, "returncode": 0,
                "stdout": encoded({"identity": identity, output_key: reply}).decode() + "\n", "stderr": "",
                "observed_identity": identity, "reply": reply}
    anchor = {key: binding[key] for key in ("principal", "scope", "task_id", "owner_uid", "owner_gid")}
    anchor["binding_sha256"] = digest(binding)
    def memory_request(call, context):
        return {"mode": "memory", "context": context, "database": "/fixture/" + run_id + "/private/task.sqlite",
                "anchor": anchor, "request": {key: value for key, value in call.items() if key != "capability"}}
    b_context = {"principal": "B", "scope": scope, "guest_boot": guest_boot}
    host_context = {**b_context, "guest_boot": host_boot}
    a_context = {"principal": "A", "scope": scope, "guest_boot": "62345678-1234-1234-1234-123456789abc"}
    workers = []
    for role in ("A", "core"):
        denied = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
        row = worker(role, "negative", memory_request(guest_pairs[1][0], host_context), denied, 0.5)
        row["expected_response"] = denied
        workers.append(row)
    socket = "/run/reef-task-" + run_id + "/messages.sock"
    denied = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
    row = worker("core", "negative", {"mode": "messaging", "context": host_context, "socket": socket,
                 "request": {"method": "execute", "command": guest_pairs[4][0]["command"]}}, denied, 0.6)
    row["expected_response"] = denied
    workers.append(row)
    message_workers = [row]
    workers.append(worker("B", "memory", memory_request(guest_pairs[2][0], host_context), known({"task": initial}), 1))
    request_ref = {"principal": "A", "scope": scope, "capability": "messaging", "version": 1, "operation_id": operations["request"]}
    row = worker("A", "request", {"mode": "a_worker", "context": a_context, "socket": socket,
                 "task_id": task_id, "fixture_sha256": digest(fixture), "phase": "request"}, known({"receipt": message}, request_ref), 2)
    workers.append(row)
    message_workers.append(row)
    for index in (1, 2, 5, 6):
        workers.append(worker("B", "memory", memory_request(guest_pairs[index][0], b_context), guest_pairs[index][1], 4.5 + index * .5))
    row = worker("B", "messaging", {"mode": "messaging", "context": b_context, "socket": socket,
                 "request": {"method": "execute", "command": guest_pairs[4][0]["command"]}}, guest_pairs[4][1], 6.5)
    workers.append(row)
    message_workers.append(row)
    for index, name in enumerate(("lookup", "replay", "read")):
        item = replay_record[name]
        workers.append(worker("B", "memory", memory_request(item["request"], replay_context), item["response"], 11 + index * .5))
    coordinator_context = {**host_context, "guest_boot": "72345678-1234-1234-1234-123456789abc"}
    workers.append(worker("B", "memory", memory_request(guest_pairs[6][0], coordinator_context), known({"task": readback}), 13))
    lines("workers.jsonl", sorted(workers, key=lambda row: row["started_ns"]))
    transports = []
    for index, row in enumerate(message_workers, 1):
        command = ({"method": "execute", "command": {"version": 1, "action": "send_request", "operation_id": operations["request"],
                   "arguments": payload}} if row["role"] == "A" else row["request"]["request"])
        correlation = f"{100 + index:032x}"
        transports.append({"peer": {key: row["observed_identity"][key] for key in ("pid", "uid", "gid")},
                           "request_raw": encoded({"transport_id": correlation, "request": command}).decode(),
                           "response": {"transport_id": correlation, "context": None if row["role"] == "Core" else row["request"]["context"],
                                        "response": row["reply"]}, "started_ns": row["started_ns"] + 1, "finished_ns": row["finished_ns"] - 1})
    lines("message-transport.jsonl", transports)
    rule_rows = []
    for role, seconds in (("B", .2), ("A", .3), ("core", .4), ("B", 3), ("B", 6)):
        reply = document if role == "B" else {"status": "unknown", "writes_paused": True}
        row = worker(role, "read", {"path": "/fixture/" + run_id + "/private/independent-rule.json", "binding": expected,
                     "owner_uid": 1002, "owner_gid": 1002}, reply, seconds, output_key="reply")
        row.update(kind="independent-rule-read", worker_sha256=sources["experiments/task_lifecycle/task_rules.py"]["sha256"],
                   argv=["python", "-I", "-B", "/fixture/experiments/task_lifecycle/task_rules.py", "worker"])
        rule_rows.append(row)
    lines("independent-rule-workers.jsonl", rule_rows)
    # The enrolled return_store ready view omits writes_paused. Its unknown
    # response includes True; the separate independent rule always includes False.
    enrolled_view = {"status": "ready", "generation": 7,
                     "head_sha256": enrolled_ref["head_sha256"],
                     "rule": {"rule_version": enrolled_ref["rule_version"], "rule_sha256": enrolled_ref["rule_sha256"]}}
    if explicit_enrolled_unpaused:
        enrolled_view["writes_paused"] = False
    write("rule-before.json", enrolled_view)
    def enrolled_worker(role, seconds):
        reply = enrolled_view if role == "B" else {"status": "unknown", "writes_paused": True}
        row = worker(role, "read", {"op": "open"}, reply, seconds)
        row.update(kind="worker", argv=["python", "-I", "-B", "-c", "fixture-script", "/installed/persistent_store.py", "private"])
        row["stdout"] = "REEF_ID " + encoded(row["observed_identity"]).decode() + "\n" + encoded(reply).decode() + "\n"
        return row
    admission["private_read_observations"] = [enrolled_worker("B", .05)]
    write("admission.json", admission)
    lines("entry-workers.jsonl", [enrolled_worker(role, seconds) for role, seconds in (("B", .1), ("A", .11), ("core", .12))])
    manifest = {"source_layout": "reef-source-layout-v2", "format": "reef-native-terminal-proof-v1", "mode": "habitat", "provider_mode": "none",
        "controller_sha256": images["controller_sha256"], "expected_state": state, "run_id": run_id, "task_id": task_id, "scope": scope,
        "fixture": fixture, "fixture_sha256": digest(fixture), "source_sha256": source_sha, "rule_sha256": document["rule"]["rule_sha256"],
        "approved_binding_sha256": hashlib.sha256((root / "approved-binding.json").read_bytes()).hexdigest(), "kvm_gid": 1004,
        "identities": {("Core" if key == "core" else key): {**value, "groups": []} for key, value in identities.items() if key != "kvm_gid"},
        "operations": operations}
    write("manifest.json", manifest)
    reseal(root)
    return manifest["approved_binding_sha256"]


def generated_proof(root, choice="defer", *, extra_sources=()):
    """Extend generated fixture records with a distinct policy guest and claim."""
    base_proof(root, choice, extra_sources=extra_sources)
    def read(name):
        return json.loads((root / name).read_bytes())
    def write(name, value):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encoded(value) + b"\n")
    def records(name):
        return [json.loads(row) for row in (root / name).read_bytes().splitlines()]
    def lines(name, rows):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
    def change(value, replacements):
        if isinstance(value, dict):
            return {key: change(item, replacements) for key, item in value.items()}
        if isinstance(value, list):
            return [change(item, replacements) for item in value]
        return replacements.get(value, value)
    t0, second = 1800000000000000000, 1_000_000_000
    manifest, approved = read("manifest.json"), read("approved-binding.json")
    run, task, scope = (manifest[key] for key in ("run_id", "task_id", "scope"))
    policy = {"format": "reef-stopped-opportunity-policy-v1", "run_id": run, "task_id": task,
        "reef_boot": approved["reef_boot"], "scope": scope, "fixture_sha256": manifest["fixture_sha256"],
        "source_sha256": manifest["source_sha256"], "identities": {"A": 1001, "B": 1002},
        "request_operation": manifest["operations"]["request"],
        **{name + "_operation": uuid5(UUID(task), "reef-task-v1:opportunity:" + name).hex for name in ("arm", "revoke", "claim", "launch")},
        "not_before_ns": t0, "expires_ns": t0 + 100 * second, "retention_until_ns": t0 + 86400 * second,
        "wake_enabled": True, "delay_seconds": 5, "width_seconds": 180, "maximum_starts": 1,
        "sender": "A", "recipient": "B", "event_kind": "opportunity"}
    policy_sha = digest(policy)
    manifest.update(format="reef-native-opportunity-proof-v1", policy_sha256=policy_sha)
    approved.update(format="reef-native-opportunity-run-v1", wake_policy=policy)
    approved["limits"].update(starts=2, wall_seconds=240)
    approved["authorization"]["scope"] = "native-opportunity-loop"
    write("approved-binding.json", approved)
    manifest["approved_binding_sha256"] = hashlib.sha256((root / "approved-binding.json").read_bytes()).hexdigest()
    write("opportunity-policy.json", policy)
    old_boot, = read("boots.json")
    first_boot = "82345678-1234-1234-1234-123456789abc"
    first_invocation, second_invocation = "ef" * 16, "dc" * 16
    first_unit = old_boot["start"]["unit"]
    second_unit = "reef-opportunity-" + run + "-" + policy["claim_operation"] + "-b.service"
    replacements = {"fixture-invocation": second_invocation, first_unit: second_unit,
                    t0 + 2 * second: t0 + 12 * second}
    # These are test-created records. Rebuild their source-generated protocol
    # frames below; this transformation is never applied to native evidence.
    for path in list(root.rglob("*.json")):
        if path.relative_to(root).parts[0] == "source" or path.name in ("manifest.json", "approved-binding.json", "bootstrap-consumed.json"):
            continue
        write(path.relative_to(root), change(json.loads(path.read_bytes()), replacements))
    for path in list(root.rglob("*.jsonl")):
        lines(path.relative_to(root), [change(row, replacements) for row in records(path.relative_to(root))])
    with closing(sqlite3.connect(root / "messaging/messages.sqlite")) as db, db:
        value, = db.execute("SELECT receipt FROM messages").fetchone()
        receipt = change(json.loads(value), replacements)
        db.execute("UPDATE messages SET receipt=?", (encoded(receipt).decode(),))
    second_guest = read("boots.json")[0]
    second_guest["visit"] = 2
    second_guest["start"].update(authority="wakeup", operation_id=policy["claim_operation"])
    first_guest = deepcopy(second_guest)
    first_guest.update(visit=1, guest_boot=first_boot, outcome={"state": "resting", "next_opportunity": None, "reason": None})
    first_guest["start"].update(authority="bootstrap", operation_id=manifest["operations"]["bootstrap"],
        unit=first_unit, invocation=first_invocation, pid=4324, guest_hello="G4 READY " + first_boot + " fixture")
    first_guest["release"]["management"]["InvocationID"] = first_invocation
    boots = [first_guest, second_guest]
    write("boots.json", boots)
    consumed = read("bootstrap-consumed.json")
    consumed.update(unit=first_unit, instance="first-instance")
    write("bootstrap-consumed.json", consumed)
    ledger = {
        "adoption": {"operation_id": policy["arm_operation"], "policy_sha256": policy_sha,
            "guest_boot": first_boot, "uid": 1002, "adopted_ns": t0 + 6 * second},
        "queue": {"policy_sha256": policy_sha, "operation_id": policy["request_operation"],
            "receipt_id": receipt["receipt_id"], "receipt_sha256": digest(receipt), "queued_ns": receipt["queued_ns"],
            "request_expires_ns": t0 + 100 * second,
            "observed_ns": t0 + 15 * second, "observed_monotonic_ns": 15 * second,
            "due_monotonic_ns": 17 * second, "expires_monotonic_ns": 197 * second},
        "claim": {"policy_sha256": policy_sha, "operation_id": policy["claim_operation"], "launch_id": policy["launch_operation"],
            "unit": second_unit, "receipt_id": receipt["receipt_id"], "receipt_sha256": digest(receipt),
            "claimed_ns": t0 + 25 * second, "claimed_monotonic_ns": 25 * second},
        "launch": {"policy_sha256": policy_sha, "operation_id": policy["launch_operation"], "claim_operation": policy["claim_operation"],
            "unit": second_unit, "reserved_ns": t0 + 26 * second, "reserved_monotonic_ns": 26 * second},
        "completion": {"policy_sha256": policy_sha, "operation_id": policy["launch_operation"], "unit": second_unit,
            "invocation": second_invocation, "guest_boot": second_guest["guest_boot"], "completed_ns": t0 + 40 * second + 100_000_000,
            "completed_monotonic_ns": 40 * second + 100_000_000, "normal_release": True, "process_absent": True}}
    with closing(sqlite3.connect(root / "opportunities.sqlite")) as db, db:
        db.execute("CREATE TABLE binding(slot INTEGER,policy TEXT)")
        db.execute("INSERT INTO binding VALUES(1,?)", (encoded(policy).decode(),))
        db.execute("CREATE TABLE events(kind TEXT PRIMARY KEY,value TEXT)")
        db.executemany("INSERT INTO events VALUES(?,?)", [(key, encoded(value).decode()) for key, value in ledger.items()])
    def known(value, operation=None):
        return {"status": "known", "reason": None, "result": value, "operation": operation}
    def call(action, args, operation=None):
        command = {"version": 1, "action": action, "arguments": args}
        if operation:
            command["operation_id"] = operation
        return {"method": "execute", "capability": "opportunities", "command": command}
    arm_ref = {"principal": "B", "scope": scope, "capability": "opportunities", "version": 1, "operation_id": policy["arm_operation"]}
    armed = {"state": "armed", "adopted": True, "policy_sha256": policy_sha,
             **{kind: ledger["adoption"] if kind == "adoption" else None for kind in (*ledger, "revocation")}}
    completed_state = {**armed, "state": "completed", **ledger}
    policy_pairs = [({"method": "describe"}, [{"name": "opportunities"}]),
        (call("read_policy", {}), known({"policy": policy, "policy_sha256": policy_sha, "arm_operation": policy["arm_operation"]})),
        (call("arm", {"expected_policy_sha256": policy_sha}, policy["arm_operation"]), known({"adopted": True, "receipt": ledger["adoption"]}, arm_ref)),
        (call("read_state", {}), known(armed))]
    events = [{"sequence": index, "visit": 1, "guest_boot": first_boot, "principal": "B", "kind": "session",
               "request": request, "response": response} for index, (request, response) in enumerate(policy_pairs, 1)]
    terminal_events = records("events.jsonl")
    for index, event in enumerate(terminal_events, 5):
        event.update(sequence=index, visit=2)
    events.extend(terminal_events)
    lines("events.jsonl", events)
    frames = []
    for boot in boots:
        number = boot["visit"]
        def frame(sender, value):
            frames.append({"visit": number, "event": "frame", "from": sender, "line": value})
        frame("driver", f"BIND B {boot['guest_boot']} {scope} {manifest['source_sha256']}")
        for index, event in enumerate([row for row in events if row["visit"] == number], 1):
            correlation = f"{number * 1000 + index:032x}"
            for outbound in (False, True):
                value = event["response"] if outbound else event["request"]
                raw = encoded(value)
                checksum = hashlib.sha256(raw).hexdigest()
                text = base64.b64encode(raw).decode()
                chunks = [text[start:start + 768] for start in range(0, len(text), 768)]
                frame("driver" if outbound else "guest", f"{'RES' if outbound else 'G4 REQ'} {correlation} {len(raw)} {checksum} {len(chunks)}")
                for chunk_index, chunk in enumerate(chunks):
                    frame("driver" if outbound else "guest", f"{'' if outbound else 'G4 '}DATA {correlation} {chunk_index} {chunk}")
                frame("driver" if outbound else "guest", ("" if outbound else "G4 ") + "END " + correlation)
                if outbound:
                    frame("guest", f"G4 RECEIVED {correlation} {len(raw)} {checksum}")
                    frames.append({"visit": number, "event": "guest-response", "correlation_id": correlation,
                                   "response_sha256": checksum, "response": value})
                else:
                    frames.extend([{"visit": number, "event": "guest-request", "guest_boot": boot["guest_boot"],
                        "correlation_id": correlation, "request_sha256": checksum, "request": value},
                        {"visit": number, "event": "backend-response", "correlation_id": correlation, "response": event["response"]}])
        frame("guest", f"G4 DONE {boot['outcome']['state']} {boot['guest_boot']} - -")
        frames.append({"visit": number, "event": "guest-finished", "guest_boot": boot["guest_boot"], **boot["outcome"]})
    lines("guest-frames.jsonl", frames)
    original_raw = records("boot-1/events.jsonl")
    for boot in boots:
        number, start = boot["visit"], boot["start"]
        prefix = "boot-" + str(number)
        mapping = {second_unit: start["unit"], second_invocation: start["invocation"],
                   second_guest["guest_boot"]: boot["guest_boot"], "fixture-instance": "first-instance" if number == 1 else "fixture-instance",
                   4321: start["pid"], "4321": str(start["pid"])}
        raw = [change(row, mapping) for row in original_raw if row["event"] not in ("from_guest", "to_guest")]
        for row in raw:
            if row["event"] in ("authenticated_guest", "released_original_b"):
                seconds = (4 if row["event"] == "authenticated_guest" else 10) if number == 1 else (30 if row["event"] == "authenticated_guest" else 40)
                row["new_york"] = datetime.fromtimestamp(t0 / second + seconds, timezone.utc).isoformat()
                row["monotonic_ns"] = seconds * second
            if row["event"] == "authenticated_guest":
                row["nonce"] = ("ac" if number == 1 else "ab") * 16
        nonce = ("ac" if number == 1 else "ab") * 16
        raw += [{"event": "from_guest", "line": start["guest_hello"]}, {"event": "to_guest", "line": "CHALLENGE " + nonce},
                {"event": "from_guest", "line": f"G4 CHALLENGE {nonce} {boot['guest_boot']}"}]
        raw += [{"event": "to_guest" if row["from"] == "driver" else "from_guest", "line": row["line"]}
                for row in frames if row["event"] == "frame" and row["visit"] == number]
        raw += [{"event": "to_guest", "line": "CLOSE " + boot["guest_boot"]}, {"event": "from_guest", "line": "G4 POWEROFF " + boot["guest_boot"]}]
        lines(prefix + "/events.jsonl", raw)
        (root / prefix / "guest-serial.raw").write_bytes(("\r\n".join(row["line"] for row in raw if row["event"] == "from_guest") + "\r\n").encode())
        write(prefix + "/proc-status.json", {"pid": start["pid"], "text": start["proc_status"]})
        write(prefix + "/management-release.json", {"uid": 1003, "groups": [], "properties": boot["release"]["management"]})
        write(prefix + "/management-final.json", {"uid": 1003, "groups": [], "properties": {"LoadState": "not-found"}, "cgroup_present": False})
        write(prefix + "/release-status.json", {"normal": True, "unit": start["unit"], "invocation": start["invocation"], "guest_boot": boot["guest_boot"]})
    replay = read("terminal-replay.json")
    for key in ("started_ns", "finished_ns", "started_monotonic_ns", "finished_monotonic_ns"):
        replay[key] += 30 * second
    replay["before"]["starts"] = replay["after"]["starts"] = 2
    write("terminal-replay.json", replay)
    workers = records("workers.jsonl")
    for row in workers:
        moment = row["started_ns"] - t0
        offset = (10 * second if row["request"]["mode"] == "a_worker" else
                  26 * second if 4 * second <= moment < 10 * second else 30 * second if moment >= 11 * second else 0)
        if row["request"]["mode"] == "a_worker":
            # The original exact timestamp replacement already moved its start.
            row["finished_ns"] += 10 * second
        else:
            row["started_ns"] += offset
            row["finished_ns"] += offset
        row["stdout"] = encoded({"identity": row["observed_identity"], "response": row["reply"]}).decode() + "\n"
    template = next(row for row in workers if row["request"]["mode"] == "a_worker")
    next_pid = 6000
    def worker(role, request, reply, seconds, purpose="messaging"):
        nonlocal next_pid
        next_pid += 1
        identity = {"uid": {"A": 1001, "B": 1002, "Core": 1003}[role], "gid": {"A": 1001, "B": 1002, "Core": 1003}[role], "groups": [], "pid": next_pid}
        return {"role": role, "purpose": purpose, "request": request, "argv": template["argv"],
            "requested_uid": identity["uid"], "requested_gid": identity["gid"], "started_ns": t0 + int(seconds * second),
            "finished_ns": t0 + int(seconds * second) + 10_000_000, "returncode": 0,
            "stdout": encoded({"identity": identity, "response": reply}).decode() + "\n", "stderr": "",
            "observed_identity": identity, "reply": reply}
    sent = template["reply"]
    for seconds in (13, 40.2):
        workers.append(worker("A", deepcopy(template["request"]), deepcopy(sent), seconds, "request"))
    query = {"mode": "messaging", "context": template["request"]["context"], "socket": template["request"]["socket"],
             "request": {"method": "lookup", "operation": sent["operation"]}}
    workers.append(worker("A", query, sent, 14))
    policy_socket = "/run/reef-task-" + run + "/opportunities.sock"
    denial = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
    # Exercise the real Session boundary for adapter denials. Mutating Session
    # calls preserve their operation reference even when the adapter denies A.
    from reef.capabilities import Context, Session
    from experiments.task_lifecycle.task_opportunity import OpportunityAdapter
    denial_context = Context("A", scope, "92345678-1234-1234-1234-123456789abc")
    denial_session = Session(denial_context, [OpportunityAdapter(denial_context,
        SimpleNamespace(policy=policy), authenticated_uid=lambda: 1001, authorize=lambda *args: True)],
        authorize=lambda *args: True)
    for index, role in enumerate(("A", "A", "Core", "Core")):
        request = policy_pairs[1 if index % 2 == 0 else 2][0]
        context = {"principal": "A" if role == "A" else "B", "scope": scope,
                   "guest_boot": "92345678-1234-1234-1234-123456789abc"}
        rejected = denial_session.execute("opportunities", request["command"]) if role == "A" else denial
        workers.append(worker(role, {"mode": "messaging", "context": context, "socket": policy_socket,
            "request": {key: value for key, value in request.items() if key != "capability"}}, rejected, 1.2 + index * .1))
    for index, (request, reply) in enumerate(policy_pairs[1:]):
        workers.append(worker("B", {"mode": "messaging", "context": {"principal": "B", "scope": scope, "guest_boot": first_boot},
            "socket": policy_socket, "request": {key: value for key, value in request.items() if key != "capability"}}, reply, 5 + index))
    workers.sort(key=lambda row: row["started_ns"])
    lines("workers.jsonl", workers)
    for name, socket in (("message-transport.jsonl", template["request"]["socket"]), ("opportunity-transport.jsonl", policy_socket)):
        transports = []
        for index, row in enumerate([row for row in workers if row["request"].get("socket") == socket]):
            request = row["request"]
            command = ({"method": "execute", "command": {"version": 1, "action": "send_request", "operation_id": manifest["operations"]["request"],
                "arguments": receipt["payload"]}} if request["mode"] == "a_worker" else request["request"])
            correlation = f"{index + (100 if name.startswith('message') else 200):032x}"
            transports.append({"peer": {key: row["observed_identity"][key] for key in ("pid", "uid", "gid")},
                "request_raw": encoded({"transport_id": correlation, "request": command}).decode(),
                "response": {"transport_id": correlation, "context": None if row["role"] == "Core" else request["context"], "response": row["reply"]},
                "started_ns": row["started_ns"] + 1, "finished_ns": row["finished_ns"] - 1})
        lines(name, transports)
    rules = records("independent-rule-workers.jsonl")
    last = rules[-1]
    last["started_ns"] += 26 * second
    last["finished_ns"] += 26 * second
    extra = deepcopy(rules[3])
    extra["started_ns"], extra["finished_ns"] = t0 + int(25.5 * second), t0 + int(25.5 * second) + 10_000_000
    extra["observed_identity"]["pid"] = 7000
    extra["stdout"] = encoded({"identity": extra["observed_identity"], "reply": extra["reply"]}).decode() + "\n"
    rules.insert(4, extra)
    lines("independent-rule-workers.jsonl", rules)
    dispatch = []
    def record(event, seconds, starts, **fields):
        row = {"event": event, "time_ns": t0 + int(seconds * second), "monotonic_ns": int(seconds * second), "starts": starts, **fields}
        dispatch.append(row)
    def observation(label, seconds, starts):
        record("observation", seconds, starts, label=label,
            observation={"reef_boot": approved["reef_boot"], "source_sha256": manifest["source_sha256"], "stopped": True, "resources_available": True},
            processes={"user_processes_examined": 100, "qemu_matches": [], "b_processes": [], "b_kvm_descriptors": []},
            units={boot["start"]["unit"]: {"uid": 1003, "groups": [], "properties": {"LoadState": "not-found"}, "cgroup_present": False}
                   for boot in (boots if label.startswith("replay-") else boots[:1])}, available_memory_bytes=2 << 30, available_disk_bytes=1 << 30)
    observation("before-delivery", 11, 1)
    observation("after-delivery", 14.1, 1)
    record("delivery", 14.2, 1, receipt=receipt, duplicate=sent, lookup=sent)
    observation("receipt-association", 14.3, 1)
    record("received", 15.1, 1, queue=ledger["queue"])
    observation("claim-boundary", 24.8, 1)
    record("claimed", 25.1, 1, claim=ledger["claim"])
    observation("launch-boundary", 25.8, 2)
    record("launch-reservation", 26.1, 2, result={"status": "known", "reason": None, "result": {"launch": ledger["launch"]}})
    record("completed", 40.11, 2, completion=ledger["completion"])
    observation("replay-claim", 40.3, 2)
    observation("replay-launch", 40.4, 2)
    lines("opportunity-dispatch.jsonl", dispatch)
    write("opportunity-replay.json", {"before": completed_state, "after": deepcopy(completed_state), "duplicate": sent,
        "claim": {"status": "known", "result": {"claim": ledger["claim"]}, "reason": None},
        "launch": {"status": "unknown", "result": None, "reason": "launch_already_reserved"}, "starts_before": 2, "starts_after": 2})
    quiet = read("quiet-observation.json")
    quiet.update(started_monotonic_ns=45 * second, finished_monotonic_ns=51 * second, starts_before=2, starts_after=2)
    write("quiet-observation.json", quiet)
    watcher = read("execution.json")
    watcher["closed"]["monotonic_ns"] = 53 * second
    watcher["events"][-1]["read"]["monotonic_ns"] = 52 * second
    watcher["events"][1]["read"]["monotonic_ns"] = 26 * second
    first_exec = deepcopy(watcher["events"][1])
    first_exec.update(pid=4324)
    first_exec["read"]["monotonic_ns"] = 3 * second
    watcher["events"].insert(1, first_exec)
    for row in watcher["events"][1:3]:
        row["read"]["new_york"] = datetime.fromtimestamp(t0 / second + row["read"]["monotonic_ns"] / second, timezone.utc).isoformat()
    write("execution.json", watcher)
    cleanup = read("runtime-cleanup.json")
    cleanup["units"][second_unit] = {"properties": {"LoadState": "not-found"}, "cgroup_exists": False}
    cleanup["units"][first_unit] = {"properties": {"LoadState": "not-found"}, "cgroup_exists": False}
    write("runtime-cleanup.json", cleanup)
    summary = read("summary.json")
    summary["starts"] = 2
    write("summary.json", summary)
    write("manifest.json", manifest)
    reseal(root)
    return manifest["approved_binding_sha256"]


class OpportunityProofTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-opportunity-audit-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "proof"
        self.pin = generated_proof(self.root)

    def check(self):
        return audit(self.root, expected_binding_sha256=self.pin)

    def rewrite(self, name, value):
        (self.root / name).write_bytes(encoded(value) + b"\n")
        reseal(self.root)

    def read(self, name):
        return json.loads((self.root / name).read_bytes())

    def test_complete_generated_proof_passes_without_becoming_native_run_evidence(self):
        result = self.check()
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(len(result["gates"]), 11)
        self.assertTrue(all(result["gates"].values()))
        other = self.root.parent / "decline-proof"
        pin = generated_proof(other, "decline")
        result = audit(other, expected_binding_sha256=pin)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["task_state"], "declined")

    def test_external_binding_is_required_and_cannot_be_replaced_by_a_resealed_policy(self):
        self.assertEqual(audit(self.root)["status"], "fail")
        policy = self.read("opportunity-policy.json")
        policy["wake_enabled"] = False
        self.rewrite("opportunity-policy.json", policy)
        self.assertEqual(self.check()["status"], "fail")

    def test_changed_durable_receipt_cannot_be_hidden_by_a_valid_dispatch_summary(self):
        with closing(sqlite3.connect(self.root / "opportunities.sqlite")) as db, db:
            raw, = db.execute("SELECT value FROM events WHERE kind='queue'").fetchone()
            row = json.loads(raw)
            row["receipt_sha256"] = "ff" * 32
            db.execute("UPDATE events SET value=? WHERE kind='queue'", (encoded(row).decode(),))
        reseal(self.root)
        self.assertEqual(self.check()["status"], "fail")

    def test_dispatch_before_stopped_observation_and_false_resource_summary_are_rejected(self):
        name = "opportunity-dispatch.jsonl"
        original = (self.root / name).read_bytes()
        for mutate in (lambda rows: rows[0]["processes"]["b_processes"].append({"pid": 2222}),
                       lambda rows: rows[7].update(available_disk_bytes=0),
                       lambda rows: rows[0].update(time_ns=rows[2]["time_ns"] + 1)):
            rows = [json.loads(line) for line in original.splitlines()]
            mutate(rows)
            (self.root / name).write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
            reseal(self.root)
            self.assertEqual(self.check()["status"], "fail")

    def test_monotonic_expiry_rejects_a_claim_even_if_wall_time_looks_valid(self):
        with closing(sqlite3.connect(self.root / "opportunities.sqlite")) as db, db:
            raw, = db.execute("SELECT value FROM events WHERE kind='claim'").fetchone()
            row = json.loads(raw)
            row["claimed_monotonic_ns"] = 198_000_000_000
            db.execute("UPDATE events SET value=? WHERE kind='claim'", (encoded(row).decode(),))
        reseal(self.root)
        self.assertEqual(self.check()["status"], "fail")

    def test_original_request_deadline_limits_launch_even_with_a_longer_wake_window(self):
        with closing(sqlite3.connect(self.root / "opportunities.sqlite")) as db, db:
            raw, = db.execute("SELECT value FROM events WHERE kind='launch'").fetchone()
            row = json.loads(raw)
            row["reserved_monotonic_ns"] = 101_000_000_000
            db.execute("UPDATE events SET value=? WHERE kind='launch'", (encoded(row).decode(),))
        reseal(self.root)
        self.assertEqual(self.check()["status"], "fail")

    def test_native_policy_denial_requires_normal_exact_worker_and_peer_evidence(self):
        name = "opportunity-transport.jsonl"
        rows = [json.loads(line) for line in (self.root / name).read_bytes().splitlines()]
        rows[0]["peer"]["uid"] = 1002
        (self.root / name).write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
        reseal(self.root)
        self.assertEqual(self.check()["status"], "fail")

    def test_denied_mutating_policy_call_retains_the_actual_a_session_reference(self):
        name = "workers.jsonl"
        rows = [json.loads(line) for line in (self.root / name).read_bytes().splitlines()]
        row = next(row for row in rows if row["role"] == "A" and row["request"]["mode"] == "messaging"
                   and row["request"]["request"].get("command", {}).get("action") == "arm")
        expected = {"principal": "A", "scope": self.read("manifest.json")["scope"], "capability": "opportunities",
                    "version": 1, "operation_id": self.read("opportunity-policy.json")["arm_operation"]}
        self.assertEqual(row["reply"]["operation"], expected)
        row["reply"]["operation"] = None
        row["stdout"] = encoded({"identity": row["observed_identity"], "response": row["reply"]}).decode() + "\n"
        (self.root / name).write_bytes(b"\n".join(encoded(item) for item in rows) + b"\n")
        reseal(self.root)
        self.assertEqual(self.check()["status"], "fail")

    def test_policy_guest_cannot_be_replaced_by_an_operator_authored_adoption(self):
        name = "guest-frames.jsonl"
        rows = [json.loads(line) for line in (self.root / name).read_bytes().splitlines()]
        rows = [row for row in rows if row["visit"] != 1]
        (self.root / name).write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
        reseal(self.root)
        self.assertEqual(self.check()["status"], "fail")

    def test_third_execution_is_rejected_even_with_two_valid_boot_records(self):
        watcher = self.read("execution.json")
        watcher["events"].insert(3, {**deepcopy(watcher["events"][2]), "pid": 9999})
        self.rewrite("execution.json", watcher)
        self.assertEqual(self.check()["status"], "fail")

    def test_execution_observation_cannot_predate_its_durable_launch_reservation(self):
        watcher = self.read("execution.json")
        watcher["events"][2]["read"]["monotonic_ns"] = 20_000_000_000
        self.rewrite("execution.json", watcher)
        result = self.check()
        self.assertEqual(result["status"], "fail")
        self.assertIn("reservation", result["errors"][0])

    def test_replay_cannot_claim_a_new_launch_or_change_original_records(self):
        value = self.read("opportunity-replay.json")
        value["launch"] = {"status": "known", "reason": None, "result": value["before"]["launch"]}
        self.rewrite("opportunity-replay.json", value)
        self.assertEqual(self.check()["status"], "fail")


if __name__ == "__main__":
    unittest.main()
