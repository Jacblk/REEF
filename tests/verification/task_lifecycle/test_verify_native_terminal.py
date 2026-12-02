"""Generated proof controls are not observations of a native Habitat run."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import closing
import sqlite3
import base64
from datetime import datetime, timezone
from uuid import UUID, uuid5

from verification.task_lifecycle.verify_native_terminal import InvalidProof, independent_rule, zero_effects, replay, functional, worker_observation, audit
from tests.experiments.task_lifecycle.test_task_controller import capture_controller_local


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def independent_fixture(choice="defer"):
    run_id, task_id = "12" * 16, "34" * 16
    scope = run_id + ":12345678-1234-1234-1234-123456789abc"
    rule = {"rule_version": "task-controller-" + choice + "-v1",
            "rule_text": "REEF bounded task controller fixture: " + choice + " a new non-binding task.",
            "task_choice": choice}
    rule["rule_sha256"] = digest(rule)
    document = {"format": "reef-independent-task-rule-v1", "run_id": run_id,
                "task_id": task_id, "scope": scope, "generation": 1,
                "rule": rule, "status": "ready", "writes_paused": False,
                "adoption": None, "revision": None}
    document["head_sha256"] = digest(document)
    expected = {"run_id": run_id, "task_id": task_id, "scope": scope,
                "rule_ref": {"generation": 1, "head_sha256": document["head_sha256"],
                             "rule_version": rule["rule_version"], "rule_sha256": rule["rule_sha256"]}}
    return document, expected


def generated_proof(root, choice="defer", *, explicit_enrolled_unpaused=False):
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
    for name in ("task_guest.sh", "task_rules.py", "task_live_terminal.py", "task_endpoint.py"):
        relative = "experiments/task_lifecycle/" + name
        raw = (Path(__file__).resolve().parents[3] / "experiments/task_lifecycle" / name).read_bytes()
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


def reseal(root):
    path = root / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["members"] = {item.relative_to(root).as_posix(): {"bytes": item.stat().st_size,
        "sha256": hashlib.sha256(item.read_bytes()).hexdigest()} for item in root.rglob("*") if item.is_file() and item != path}
    path.write_bytes(encoded(manifest) + b"\n")


class IndependentRuleProofTests(unittest.TestCase):
    def test_rule_choice_is_recomputed_from_the_complete_approved_document(self):
        for choice in ("defer", "decline"):
            document, expected = independent_fixture(choice)
            with self.subTest(choice=choice):
                self.assertEqual(independent_rule(document, expected), expected["rule_ref"])
                document["rule"]["task_choice"] = "decline" if choice == "defer" else "defer"
                with self.assertRaises(InvalidProof):
                    independent_rule(document, expected)

    def test_rehashed_foreign_rule_or_task_cannot_replace_the_approved_binding(self):
        document, expected = independent_fixture()
        changed, _ = independent_fixture("decline")
        with self.assertRaises(InvalidProof):
            independent_rule(changed, expected)
        for key, value in (("task_id", "56" * 16), ("generation", True),
                           ("writes_paused", 0), ("writes_paused", None),
                           ("writes_paused", True), ("extra", "unapproved")):
            changed = deepcopy(document)
            changed[key] = value
            changed["head_sha256"] = digest({name: item for name, item in changed.items()
                                               if name != "head_sha256"})
            with self.subTest(key=key), self.assertRaises(InvalidProof):
                independent_rule(changed, expected)
        changed = deepcopy(document)
        del changed["writes_paused"]
        changed["head_sha256"] = digest({name: item for name, item in changed.items() if name != "head_sha256"})
        with self.assertRaises(InvalidProof):
            independent_rule(changed, expected)

    def test_timeout_or_recorded_identity_without_matching_raw_output_is_not_native_evidence(self):
        identity = {"uid": 981, "gid": 981, "groups": [], "pid": 1234}
        reply = {"status": "unknown", "writes_paused": True}
        row = {"requested_uid": 981, "requested_gid": 981, "started_ns": 10, "finished_ns": 20,
               "returncode": 0, "stdout": encoded({"identity": identity, "reply": reply}).decode() + "\n",
               "stderr": "", "observed_identity": identity, "reply": reply}
        self.assertEqual(worker_observation(row, {"uid": 981, "gid": 981}, output_key="reply"), reply)
        for key, value in (("timed_out", True), ("returncode", -9), ("exception_type", "TimeoutExpired"),
                           ("stdout", encoded({"identity": {**identity, "uid": 0}, "reply": reply}).decode())):
            with self.subTest(key=key), self.assertRaises(InvalidProof):
                worker_observation({**row, key: value}, {"uid": 981, "gid": 981}, output_key="reply")


class TerminalEffectProofTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-terminal-audit-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.document, self.binding = independent_fixture()
        self.manifest = {**self.binding, "expected_state": "deferred"}
        (self.root / "memory").mkdir()
        (self.root / "messaging").mkdir()
        for name, statements in {
            "wakeup.sqlite": ["CREATE TABLE scope(run_id TEXT,reef_boot TEXT)",
                              "CREATE TABLE windows(operation TEXT)"],
            "memory/task.sqlite": ["CREATE TABLE meta(version INTEGER,head TEXT)"],
            "messaging/messages.sqlite": ["CREATE TABLE messages(kind TEXT)"],
        }.items():
            with closing(sqlite3.connect(self.root / name)) as db, db:
                for statement in statements:
                    db.execute(statement)
        with closing(sqlite3.connect(self.root / "wakeup.sqlite")) as db, db:
            db.execute("INSERT INTO scope VALUES(?,?)", self.binding["scope"].split(":"))
        with closing(sqlite3.connect(self.root / "memory/task.sqlite")) as db, db:
            db.execute("INSERT INTO meta VALUES(1,?)", ("ab" * 32,))
        with closing(sqlite3.connect(self.root / "messaging/messages.sqlite")) as db, db:
            db.execute("INSERT INTO messages VALUES('request')")
        self.boot = {"guest_boot": "22345678-1234-1234-1234-123456789abc"}
        self.receipt = {"operation_id": "cd" * 16, "data": {"choice": "defer"},
                        "head_sha256": "ab" * 32}
        self.readback = {"task_id": self.binding["task_id"], "state": "deferred"}
        ref = {"principal": "B", "scope": self.binding["scope"], "capability": "memory",
               "version": 1, "operation_id": self.receipt["operation_id"]}
        known = {"status": "known", "reason": None, "operation": ref,
                 "result": {"receipt": self.receipt}}
        snapshot = {"memory_version": 1, "memory_head": "ab" * 32, "messages": 1,
                    "windows": 0, "provider_files": [], "starts": 1}
        self.record = {"started_ns": 20, "finished_ns": 30,
            "started_monotonic_ns": 200, "finished_monotonic_ns": 300,
            "context": {"principal": "B", "scope": self.binding["scope"],
                        "guest_boot": "32345678-1234-1234-1234-123456789abc"},
            "lookup": {"request": {"method": "lookup", "operation": ref}, "response": known},
            "replay": {"request": {"method": "execute", "capability": "memory", "command": {
                "version": 1, "action": "transition", "operation_id": self.receipt["operation_id"],
                "arguments": {"task_id": self.binding["task_id"], "expected_version": 0,
                              "event": "decision", "data": self.receipt["data"]}}}, "response": known},
            "read": {"request": {"method": "execute", "capability": "memory", "command": {
                "version": 1, "action": "read", "arguments": {"task_id": self.binding["task_id"]}}},
                "response": {"status": "known", "reason": None, "operation": None,
                             "result": {"task": self.readback}}},
            "before": snapshot, "after": deepcopy(snapshot),
            "coordinator": {"state": "deferred", "starts": 0, "next_opportunity": None,
                            "reason": None, "replayed": True}}

    def write(self, name, value):
        (self.root / name).write_bytes(encoded(value))

    def test_any_provider_artifact_or_window_disqualifies_the_zero_effect_profile(self):
        self.assertEqual(zero_effects(self.root, self.manifest), {
            "memory_version": 1, "memory_head": "ab" * 32, "messages": 1,
            "windows": 0, "provider_files": [], "starts": 1})
        (self.root / "cognition").mkdir()
        self.write("cognition/reservation.json", {"calls": 0})
        with self.assertRaises(InvalidProof):
            zero_effects(self.root, self.manifest)
        (self.root / "cognition/reservation.json").unlink()
        with closing(sqlite3.connect(self.root / "wakeup.sqlite")) as db, db:
            db.execute("INSERT INTO windows VALUES(?)", ("ef" * 16,))
        with self.assertRaises(InvalidProof):
            zero_effects(self.root, self.manifest)

    def test_terminal_replay_requires_original_receipt_and_unchanged_raw_effects(self):
        self.write("terminal-replay.json", self.record)
        self.assertEqual(replay(self.root, self.manifest, self.boot, [self.receipt], self.readback), self.record)
        for name, mutate in (
            ("new_start", lambda row: row["coordinator"].update(starts=1)),
            ("new_effect", lambda row: row["after"].update(messages=2)),
            ("replacement", lambda row: row["lookup"]["request"]["operation"].update(operation_id="ef" * 16)),
            ("false_readback", lambda row: row["read"]["response"]["result"]["task"].update(state="completed")),
            ("boolean_count", lambda row: row["before"].update(starts=True)),
        ):
            changed = deepcopy(self.record)
            mutate(changed)
            self.write("terminal-replay.json", changed)
            with self.subTest(name=name), self.assertRaises(InvalidProof):
                replay(self.root, self.manifest, self.boot, [self.receipt], self.readback)


class TerminalGuestProofTests(unittest.TestCase):
    def test_actual_shell_requests_are_required_even_when_private_outcome_is_valid(self):
        with tempfile.TemporaryDirectory(prefix="reef-terminal-raw-") as folder:
            root = Path(folder) / "proof"
            capture_controller_local(root, "defer")
            manifest = json.loads((root / "manifest.json").read_bytes())
            boot, = json.loads((root / "boots.json").read_bytes())
            events = [json.loads(raw) for raw in (root / "events.jsonl").read_bytes().splitlines()]
            rule = next(row["response"]["result"] for row in events
                        if row["request"].get("capability") == "rules")
            # These shell observations exercise only the functional helper. They
            # cannot satisfy this auditor's separate native approval/profile gates.
            binding, history, receipts, readback, b_events = functional(root, manifest, boot, rule)
            self.assertEqual(readback["state"], "deferred")
            self.assertEqual(len(b_events), 7)
            frames = [json.loads(raw) for raw in (root / "guest-frames.jsonl").read_bytes().splitlines()]
            index = next(i for i, row in enumerate(frames) if row.get("line", "").startswith("G4 REQ "))
            frames[index]["line"] = frames[index]["line"].replace("G4 REQ ", "G4 RPC ", 1)
            (root / "guest-frames.jsonl").write_bytes(b"\n".join(encoded(row) for row in frames) + b"\n")
            with self.assertRaises(InvalidProof):
                functional(root, manifest, boot, rule)


class CompleteTerminalProofTests(unittest.TestCase):
    def test_enrolled_ready_view_accepts_omitted_or_explicit_false_pause_flag(self):
        for explicit in (False, True):
            with self.subTest(explicit=explicit), tempfile.TemporaryDirectory(prefix="reef-enrolled-ready-") as folder:
                root = Path(folder) / "proof"
                approved_hash = generated_proof(root, explicit_enrolled_unpaused=explicit)
                view = json.loads((root / "rule-before.json").read_bytes())
                self.assertEqual("writes_paused" in view, explicit)
                report = audit(root, expected_binding_sha256=approved_hash)
                self.assertEqual(report["status"], "pass", report)
                self.assertTrue(report["gates"]["preservation"], report)

    def test_enrolled_ready_view_rejects_paused_or_malformed_pause_flag(self):
        import shutil
        with tempfile.TemporaryDirectory(prefix="reef-enrolled-pause-") as folder:
            original = Path(folder) / "original"
            approved_hash = generated_proof(original)
            for index, value in enumerate((True, None, 0, 1, "false", [], {})):
                with self.subTest(value=value):
                    root = Path(folder) / str(index)
                    shutil.copytree(original, root)
                    path = root / "rule-before.json"
                    view = json.loads(path.read_bytes())
                    view["writes_paused"] = value
                    path.write_bytes(encoded(view) + b"\n")
                    reseal(root)
                    report = audit(root, expected_binding_sha256=approved_hash)
                    self.assertEqual(report["status"], "fail", report)
                    self.assertEqual(report["pending"], ["preservation"], report)
                    self.assertEqual(report["errors"], ["Enrolled read differs from its preserved reference"], report)

    def test_generated_profile_requires_every_gate_and_an_external_approval_pin(self):
        for choice in ("defer", "decline"):
            with self.subTest(choice=choice), tempfile.TemporaryDirectory(prefix="reef-terminal-complete-") as folder:
                root = Path(folder) / "proof"
                approved_hash = generated_proof(root, choice)
                report = audit(root, expected_binding_sha256=approved_hash)
                self.assertEqual(report["status"], "pass", report)
                self.assertEqual(report["scope"], "native-habitat-no-provider")
                self.assertTrue(all(report["gates"].values()))
                self.assertEqual(report["pending"], [])
                self.assertEqual(audit(root)["status"], "fail")
                self.assertEqual(audit(root, expected_binding_sha256="00" * 32)["status"], "fail")

    def test_resealed_native_and_binding_tampering_cannot_pass(self):
        import shutil
        with tempfile.TemporaryDirectory(prefix="reef-terminal-tamper-") as folder:
            original = Path(folder) / "original"
            approved_hash = generated_proof(original)
            mutations = (
                ("rule_choice", "independent-rule.json", lambda row: row["rule"].update(task_choice="decline")),
                ("additional_start", "execution.json", lambda row: row["events"].insert(2, {**row["events"][1], "pid": 9999})),
                ("missing_release", "boots.json", lambda rows: rows[0]["release"].update(normal=False)),
                ("fake_identity", "boot-1/proc-status.json", lambda row: row.update(text=row["text"].replace("1002", "0"))),
                ("early_quiet", "quiet-observation.json", lambda row: row.update(started_monotonic_ns=1)),
                ("replay_start", "terminal-replay.json", lambda row: row["coordinator"].update(starts=1)),
                ("changed_enrolled", "enrolled-after.json", lambda row: row["entries"].update(extra={"sha256": "ab" * 32})),
                ("runtime_left", "runtime-cleanup.json", lambda row: row.update(observed_exists=True)),
            )
            for name, member, mutate in mutations:
                with self.subTest(name=name):
                    root = Path(folder) / name
                    shutil.copytree(original, root)
                    path = root / member
                    data = json.loads(path.read_bytes())
                    mutate(data)
                    path.write_bytes(encoded(data) + b"\n")
                    reseal(root)
                    report = audit(root, expected_binding_sha256=approved_hash)
                    self.assertEqual(report["status"], "fail", report)
                    self.assertTrue(report["gates"]["sealed_source"], report)

    def test_resealed_missing_coordinator_read_and_unaccounted_workers_are_rejected(self):
        import shutil
        with tempfile.TemporaryDirectory(prefix="reef-terminal-workers-") as folder:
            original = Path(folder) / "original"
            approved_hash = generated_proof(original)
            for name, member, mutate in (
                ("missing_coordinator", "workers.jsonl", lambda rows: rows.pop()),
                ("extra_memory", "workers.jsonl", lambda rows: rows.append(deepcopy(rows[-1]))),
                ("extra_rule", "independent-rule-workers.jsonl", lambda rows: rows.append(deepcopy(rows[0]))),
                ("missing_rule_denial", "independent-rule-workers.jsonl", lambda rows: rows.pop(1)),
                ("wrong_worker_program", "workers.jsonl", lambda rows: rows[0].update(argv=["/bin/false"])),
            ):
                with self.subTest(name=name):
                    root = Path(folder) / name
                    shutil.copytree(original, root)
                    path = root / member
                    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
                    mutate(rows)
                    path.write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
                    reseal(root)
                    report = audit(root, expected_binding_sha256=approved_hash)
                    self.assertEqual(report["status"], "fail", report)
                    self.assertTrue(report["gates"]["sealed_source"], report)

    def test_resealed_false_route_or_missing_enrolled_read_is_rejected(self):
        import shutil
        with tempfile.TemporaryDirectory(prefix="reef-terminal-route-") as folder:
            original = Path(folder) / "original"
            approved_hash = generated_proof(original)
            for name in ("source_route", "missing_enrolled_read", "boolean_start"):
                with self.subTest(name=name):
                    root = Path(folder) / name
                    shutil.copytree(original, root)
                    if name == "source_route":
                        with closing(sqlite3.connect(root / "messaging/messages.sqlite")) as db, db:
                            route = json.loads(db.execute("SELECT value FROM binding").fetchone()[0])
                            route["source_sha256"] = "00" * 32
                            db.execute("UPDATE binding SET value=?", (encoded(route).decode(),))
                    elif name == "missing_enrolled_read":
                        (root / "entry-workers.jsonl").unlink()
                    else:
                        path = root / "summary.json"
                        row = json.loads(path.read_bytes())
                        row["starts"] = True
                        path.write_bytes(encoded(row))
                    reseal(root)
                    report = audit(root, expected_binding_sha256=approved_hash)
                    self.assertEqual(report["status"], "fail", report)

    def test_resealed_relay_transcript_cannot_replace_the_original_native_serial(self):
        import shutil
        with tempfile.TemporaryDirectory(prefix="reef-terminal-native-serial-") as folder:
            original = Path(folder) / "original"
            approved_hash = generated_proof(original)
            for name in ("missing_serial", "extra_serial", "extra_native_event", "relay_only_request"):
                with self.subTest(name=name):
                    root = Path(folder) / name
                    shutil.copytree(original, root)
                    path = root / "boot-1/guest-serial.raw"
                    if name == "missing_serial":
                        path.unlink()
                    elif name == "extra_serial":
                        path.write_bytes(path.read_bytes() + b"G4 unaccounted request\n")
                    else:
                        event_path = root / "boot-1/events.jsonl"
                        rows = [json.loads(line) for line in event_path.read_bytes().splitlines()]
                        if name == "extra_native_event":
                            rows.append({"event": "from_guest", "line": "G4 unaccounted request"})
                        else:
                            rows = [row for row in rows if not row.get("line", "").startswith("G4 REQ ")]
                            path.write_bytes(b"\n".join(row["line"].encode("ascii") for row in rows
                                                       if row["event"] == "from_guest") + b"\n")
                        event_path.write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
                    reseal(root)
                    report = audit(root, expected_binding_sha256=approved_hash)
                    self.assertEqual(report["status"], "fail", report)


if __name__ == "__main__":
    unittest.main()
