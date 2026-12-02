"""Audit actual connector death and resumption of the original guest byte stream."""

import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from uuid import UUID, uuid5

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"

import verification.task_lifecycle.verify_native_terminal as terminal

from_path = terminal._path
read_rows = terminal._rows
canonical = terminal.canonical
decoded = terminal.decoded
digest = terminal.digest
require = terminal.require
DB = "connector-loss/connector.sqlite"
CUT = f"{6:032x}"


def records(root, name):
    return [decoded(row) for row in from_path(root, name).read_bytes().splitlines()]


def read(root, name):
    return terminal.load(from_path(root, name))


def identity(row):
    pid, start = row["pid"], row["process_start"]
    require(type(pid) is int and pid > 0 and type(start) is str and start.isdecimal(),
            "Incomplete process PID/start identity")
    return pid, start


def packet(request, correlation, payload):
    """Reconstruct every bounded wire byte from the independently saved canonical payload."""
    raw = canonical(payload)
    require(0 < len(raw) <= 32768, "Session payload exceeds its wire budget")
    encoded = base64.b64encode(raw).decode("ascii")
    chunks = [encoded[i:i + 768] for i in range(0, len(encoded), 768)]
    length_and_hash = f"{len(raw)} {sha256(raw).hexdigest()}"
    prefix = "G4 " if request else ""
    header = "G4 REQ" if request else "RES"
    lines = [f"{header} {correlation} {length_and_hash} {len(chunks)}"]
    lines.extend(f"{prefix}DATA {correlation} {i} {chunk}" for i, chunk in enumerate(chunks))
    lines.append(f"{prefix}END {correlation}")
    return lines


def one_event(events, kind, generation):
    matches = [event for event in events if event["kind"] == kind and event["generation"] == generation]
    require(len(matches) == 1, f"Missing or repeated generation {generation} {kind} event")
    return matches[0]


def process_evidence(root, events, requests, binding, transport):
    processes = records(root, "connector-loss/connector-processes.jsonl")
    require([(row["kind"], row["generation"]) for row in processes] ==
            [("start", 1), ("kill", 1), ("start", 2), ("exit", 2)],
            "Expected one original connector kill and one clean replacement")
    old, kill, new, exited = processes
    require(identity(old) == identity(kill) and identity(new) == identity(exited)
            and old["pid"] != new["pid"] and type(kill["returncode"]) is int and kill["returncode"] != 0
            and type(exited["returncode"]) is int and exited["returncode"] == 0,
            "Connector process exit or replacement identity differs")
    times = [row["recorded_ns"] for row in processes]
    require(all(type(t) is int and t > 0 for t in times) and times == sorted(set(times)),
            "Connector exit and restart order differs")
    for row in (old, new):
        online = one_event(events, "online", row["generation"])
        require(identity(online["data"]) == identity(row), "Connector ready identity differs from external witness")
        row["online_ns"] = online["created_ns"]
    require(all(event["generation"] in (1, 2) and type(event["created_ns"]) is int
                and ((old["recorded_ns"] <= event["created_ns"] <= kill["recorded_ns"]) if event["generation"] == 1
                     else (new["recorded_ns"] <= event["created_ns"] <= exited["recorded_ns"])) for event in events),
            "Journal contains a connector acting outside its generation")
    held = one_event(events, "held", 1)
    resumed = one_event(events, "resumed", 2)
    command = requests[5]
    for row in (held["data"], resumed["data"]):
        require(row["correlation"] == CUT and row["request_sha"] == command["request_sha"]
                and row["response_sha"] == command["response_sha"], "Lost response binding differs")
    nonce = resumed["data"]["nonce"]
    require(terminal._identifier(nonce) and resumed["data"]["guest_boot"] == binding["guest_boot"]
            and held["created_ns"] < kill["recorded_ns"] < resumed["created_ns"],
            "Connector challenge or cut timing differs")
    supervisor = records(root, "connector-loss/supervisor.jsonl")
    expected = []
    for i in range(1, 8):
        expected.extend(("dispatch", "response"))
        if i == 6:
            expected.extend(("held", "resumed"))
    expected.append("outcome")
    require([row["kind"] for row in supervisor] == expected
            and len({identity(row) for row in supervisor}) == 1
            and len({old["pid"], new["pid"], supervisor[0]["pid"], transport["guest_pid"]}) == 4,
            "Supervisor changed or dispatched extra business requests")
    require(all(type(row["ns"]) is int and row["ns"] > 0 for row in supervisor)
            and [row["ns"] for row in supervisor] == sorted(row["ns"] for row in supervisor),
            "Supervisor chronology differs")
    for kind, field in (("dispatch", "request_sha"), ("response", "response_sha")):
        observed = [row for row in supervisor if row["kind"] == kind]
        require(all(row["correlation"] == original["wire_id"] and row[field] == original[field]
                    for row, original in zip(observed, requests)), "Supervisor dispatch or response bytes differ")
    before, after = [row for row in supervisor if row["kind"] in ("held", "resumed")]
    require(before["ns"] <= kill["recorded_ns"] < after["ns"]
            and all(row["correlation"] == CUT and row["guest_pid"] == transport["guest_pid"]
                    and row["guest_process_start"] == transport["process_start"]
                    and all(row[key] == binding[key] for key in ("guest_boot", "reef_boot", "unit", "invocation"))
                    for row in (before, after)), "Original active guest or outer boot changed at takeover")
    require(supervisor[-1]["guest_boot"] == binding["guest_boot"] and supervisor[-1]["state"] == "declined",
            "Original supervisor did not observe terminal guest outcome")
    return nonce, old, new, kill


def wire_evidence(root, manifest, binding, native):
    meta, = read_rows(root, DB, "SELECT binding,transport_identity,deadline_ns,outer_boot FROM meta")
    metadata, transport = decoded(meta["binding"]), decoded(meta["transport_identity"])
    require(all(metadata[key] == value for key, value in binding.items())
            and transport["kind"] == ("native" if native else "local")
            and type(meta["deadline_ns"]) is int and meta["deadline_ns"] > 0,
            "Transport metadata does not bind this run and guest")
    observation = decoded(meta["outer_boot"])
    if observation["kind"] == "windows-boot-filetime":
        require(not native and type(observation["boot_filetime"]) is int and observation["boot_filetime"] > 0
                and type(observation["observed_uptime_ms"]) is int and observation["observed_uptime_ms"] >= 0,
                "Missing Windows boot witness")
    else:
        require(observation == {"kind": "linux-proc-boot-id", "value": binding["reef_boot"]},
                "Connector boot witness and manifest differ")
    identity({"pid": transport["guest_pid"], "process_start": transport["process_start"]})
    requests = read_rows(root, DB, "SELECT * FROM requests ORDER BY wire_id")
    require(len(requests) == 7, "Expected seven original requests")
    for i, row in enumerate(requests, 1):
        require(row["wire_id"] == f"{i:032x}" and row["stage"] == "received"
                and row["accepted_generation"] == (1 if i <= 6 else 2)
                and row["sent_generation"] == (1 if i <= 5 else 2), "Request crossed the wrong generation")
        for key in ("request", "response"):
            value = decoded(row[key])
            require(canonical(value).decode("ascii") == row[key] and row[key + "_sha"] == digest(value),
                    "Journal contains conflicting request or response bytes")
    events = read_rows(root, DB, "SELECT * FROM events ORDER BY sequence")
    for event in events:
        event["data"] = decoded(event["data"])
    require([row["sequence"] for row in events] == list(range(1, len(events) + 1))
            and len(events) <= 2048 and events[-1]["created_ns"] <= meta["deadline_ns"],
            "Journal sequence or original visit deadline differs")
    control_order = ([(1, "online")] + [(1, "delivery-authorized")] * 5
                     + [(1, "held"), (2, "online"), (2, "resumed"), (2, "delivery-authorized"),
                        (2, "delivery-authorized"), (2, "outcome"), (2, "release")])
    require([(e["generation"], e["kind"]) for e in events if e["kind"] != "frame"] == control_order,
            "Unexpected journal generation, cut, outcome, or terminal event")
    nonce, old, new, kill = process_evidence(root, events, requests, binding, transport)
    require(kill["returncode"] == (1 if observation["kind"] == "windows-boot-filetime" else -9),
            "Original connector did not exit by the expected external termination")
    authorizations = [i for i, e in enumerate(events) if e["kind"] == "delivery-authorized"]
    for index, row in zip(authorizations, requests):
        approval = events[index]
        require(approval["data"] == {"correlation": row["wire_id"], "request_sha": row["request_sha"],
                                    "response_sha": row["response_sha"]}
                and approval["generation"] == row["sent_generation"]
                and events[index + 1]["kind"] == "frame"
                and events[index + 1]["data"]["line"].startswith("RES " + row["wire_id"] + " "),
                "Delivery was not authorized for this exact original response before its first byte")
    frames = [(row["generation"], row["data"]["direction"], row["data"]["line"])
              for row in events if row["kind"] == "frame"]
    boot, scope, source = (binding[key] for key in ("guest_boot", "scope", "source_sha256"))
    expected = []
    if not native:
        challenge = frames[1][2].removeprefix("CHALLENGE ")
        require(terminal._identifier(challenge) and challenge != nonce, "Initial guest challenge differs")
        expected.extend([(1, "guest", f"G4 READY {boot} fixture"), (1, "connector", "CHALLENGE " + challenge),
                         (1, "guest", f"G4 CHALLENGE {challenge} {boot}")])
    expected.append((1, "connector", f"BIND B {boot} {scope} {source} RECONNECT1"))
    resume_reply = (f"G4 RESUME {nonce} {boot} {scope} {source} {CUT} "
                    + requests[5]["request_sha"] + " awaiting-response")
    for row in requests:
        correlation = row["wire_id"]
        request, response = decoded(row["request"]), decoded(row["response"])
        expected.extend((row["accepted_generation"], "guest", line) for line in packet(True, correlation, request))
        if correlation == CUT:
            expected.extend([(2, "connector", "RESUME " + nonce), (2, "guest", resume_reply)])
        expected.extend((row["sent_generation"], "connector", line) for line in packet(False, correlation, response))
        expected.append((row["sent_generation"], "guest",
                         f"G4 RECEIVED {correlation} {len(canonical(response))} " + row["response_sha"]))
    outcome = {"state": "declined", "next_opportunity": None, "reason": None}
    expected.extend([(2, "guest", f"G4 DONE declined {boot} - -"), (2, "connector", "CLOSE " + boot),
                     (2, "guest", "G4 POWEROFF " + boot)])
    require(expected == frames and one_event(events, "outcome", 2)["data"] == outcome
            and one_event(events, "release", 2)["data"]["guest_boot"] == boot,
            "Wire bytes, original request, guest resume, or release differ")
    for marker, previous in (("held", "G4 END " + CUT), ("resumed", resume_reply),
                             ("outcome", f"G4 DONE declined {boot} - -"), ("release", "G4 POWEROFF " + boot)):
        index = next(i for i, row in enumerate(events) if row["kind"] == marker)
        require(index > 0 and events[index - 1]["kind"] == "frame"
                and events[index - 1]["data"]["line"] == previous, "Checkpoint does not follow its actual wire frame")
    if not native:
        for sender, name in (("guest", "guest-serial.raw"), ("connector", "connector-input.raw")):
            stream = from_path(root, "connector-loss/" + name).read_bytes()
            lines = [line for _, direction, line in frames if direction == sender]
            require(stream in (("\n".join(lines) + "\n").encode("ascii"),
                               ("\r\n".join(lines) + "\r\n").encode("ascii")),
                    "Raw shell byte stream disagrees with connector journals")
    return requests, frames, transport, (old, new, kill), meta["deadline_ns"]


def native_attachments(root, binding, transport, processes, approved, boot):
    first, second, kill = processes
    attachments = records(root, "connector-loss/native-attachments.jsonl")
    require([row["generation"] for row in attachments] == [1, 2], "Expected two actual native attachments")
    raw = records(root, "boot-1/events.jsonl")
    registered, = [row for row in raw if row["event"] == "registered_b"]
    attached_sockets = [row for row in raw if row["event"] == "bound_transport"]
    inodes = {Path(row["path"]).name: row["inode"] for row in attached_sockets}
    require(set(inodes) == {"control.sock", "serial.sock"} and len(attached_sockets) == 2
            and len(set(inodes.values())) == 2, "Original native socket identities are incomplete")
    peer = [boot["start"]["pid"], approved["identities"]["B"]["uid"], approved["identities"]["B"]["gid"]]
    require(transport["guest_pid"] == peer[0] and transport["process_start"] == str(registered["start_ticks"])
            and all(row["peer"] == peer for row in attached_sockets), "Original QEMU launch identity differs")
    for attachment, process in zip(attachments, (first, second)):
        require(identity(attachment) == identity(process)
                and process["recorded_ns"] <= attachment["observed_ns"] <= process["online_ns"]
                and all(attachment[k] == binding[k] for k in ("guest_boot", "reef_boot", "unit", "invocation"))
                and attachment["guest_pid"] == peer[0] and attachment["guest_process_start"] == transport["process_start"]
                and attachment["qmp_uuid"] == registered["instance"]
                and attachment["qmp_name"] == binding["unit"][:-8]
                and attachment["qmp_status"]["running"] is True and attachment["qmp_status"]["status"] == "running"
                and canonical(attachment["qmp_kvm"]) == canonical({"enabled": True, "present": True})
                and attachment["qmp_block"] == [] and attachment["serial_peer"] == attachment["qmp_peer"] == peer
                and attachment["qmp_inode"] == inodes["control.sock"] and attachment["serial_inode"] == inodes["serial.sock"],
                "Replacement connector was not attached to the original running QEMU and both socket peers")
    require(terminal._boot_time(root, 1, "authenticated_guest") <= attachments[0]["observed_ns"]
            < kill["recorded_ns"] < attachments[1]["observed_ns"] <= terminal._boot_time(root, 1, "released_original_b"),
            "Actual native socket attachments do not bracket the connector kill")


def original_operations(task_id):
    return {name: uuid5(UUID(task_id), "reef-task-v1:" + name).hex for name in
            ("request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}


def original_native_deadline(approved, consumed_ns, deadline_ns):
    require(deadline_ns == min(approved["expires_ns"], approved["bootstrap"]["expires_ns"],
                               consumed_ns + approved["limits"]["habitat_runtime_seconds"] * 10**9),
            "Original native visit deadline changed")


def local_replay(root, manifest, history, recovered, transport, deadline_ns):
    route, = read_rows(root, "messaging/messages.sqlite", "SELECT value FROM binding")
    require(decoded(route["value"])["expires_at_ns"] == deadline_ns,
            "Original local authority and connector deadlines differ")
    scope, = read_rows(root, "wakeup/windows.sqlite", "SELECT run_id,reef_boot FROM scope")
    require(scope == {"run_id": manifest["run_id"], "reef_boot": manifest["reef_boot"]}
            and not read_rows(root, "wakeup/windows.sqlite", "SELECT * FROM windows")
            and not any(path.is_file() for path in (root / "cognition").rglob("*")),
            "Unexpected wake window, claim, or provider artifact")
    release = read(root, "local-release.json")
    require(identity(release) == (transport["guest_pid"], transport["process_start"])
            and type(release["returncode"]) is int and release["returncode"] == 0
            and release["process_absent"] is True, "Normal original shell exit is missing")
    record = read(root, "terminal-replay.json")
    decision, = history
    snapshot = {"memory_version": 1, "memory_head": decision["head_sha256"], "messages": 1}
    ref = terminal.reference(manifest["scope"], "memory", decision["operation_id"])
    require(canonical(record["before"]) == canonical(record["after"]) == canonical(snapshot)
            and canonical(record["lookup"]) == canonical({
                "status": "known", "reason": None, "operation": ref, "result": {"receipt": decision}})
            and canonical(record["read"]) == canonical({
                "status": "known", "reason": None, "operation": None, "result": {"task": recovered}}),
            "Terminal replay or original decision receipt differs from the durable state")


def audit(directory, *, expected_binding_sha256=None):
    gates = {}
    try:
        root = Path(directory).resolve(strict=True)
        manifest = read(root, "manifest.json")
        native = manifest["format"] == "reef-native-connector-loss-proof-v1"
        require(native or manifest["format"] == "reef-connector-loss-local-v1", "Unsupported connector proof profile")
        gates = dict.fromkeys(("sealed_source", "connector_takeover", "original_guest_session",
                               "functional", "terminal_replay"), False)
        terminal._sealed(root, manifest)
        frozen = read(root, "source-manifest.json")
        sources = {"connector_transport.py", "task_connector_loss.py", "task_protocol.py", "task_guest.sh"}
        if native:
            sources.update(("connector_native_transport.py", "task_live_connector_loss.py"))
        else:
            sources.add("connector_bridge.py")
        require(all("experiments/task_lifecycle/" + name in frozen for name in sources)
                and sha256(from_path(root, "source/experiments/task_lifecycle/task_guest.sh").read_bytes()).hexdigest()
                == manifest["controller_sha256"], "Frozen guest or connector source is missing")
        require(all(terminal._identifier(manifest[k]) for k in ("run_id", "task_id"))
                and manifest["run_id"] != manifest["task_id"], "Task or run identity is malformed")
        operations = original_operations(manifest["task_id"])
        document = read(root, "independent-rule.json")
        if native:
            gates.update(dict.fromkeys(("native_identity", "habitat", "preservation"), False))
            require(manifest["mode"] == "habitat" and manifest["provider_mode"] == "none"
                    and manifest["expected_state"] == "declined"
                    and manifest["operations"] == {**operations, "bootstrap": manifest["operations"]["bootstrap"]},
                    "Native connector profile or original operations differ")
            ids = [manifest["run_id"], manifest["task_id"], *manifest["operations"].values()]
            require(all(terminal._identifier(value) for value in ids) and len(set(ids)) == len(ids),
                    "Native identifiers overlap")
            approved = terminal.approved_binding(root, manifest, expected_binding_sha256, connector_loss=True)
            boot, = read(root, "boots.json")
            require(boot["visit"] == 1 and boot["principal"] == "B"
                    and boot["outcome"] == {"state": "declined", "next_opportunity": None, "reason": None}
                    and canonical(document) == canonical(approved["rule_document"]),
                    "Original guest, decision or approved rule differs")
            extra = {"reef_boot": approved["reef_boot"], "guest_boot": boot["guest_boot"], "visit": 1,
                     "unit": boot["start"]["unit"], "invocation": boot["start"]["invocation"]}
        else:
            require(expected_binding_sha256 is None, "A native binding pin cannot promote a local proof")
            require(from_path(root, "connector-loss/guest/guest.sh").read_bytes()
                    == from_path(root, "source/experiments/task_lifecycle/task_guest.sh").read_bytes(),
                    "Executed local guest script differs from the frozen controller")
            extra = {key: manifest[key] for key in ("reef_boot", "guest_boot", "visit", "unit", "invocation")}
            boot = {"visit": 1, "guest_boot": extra["guest_boot"], "principal": "B",
                    "outcome": {"state": "declined", "next_opportunity": None, "reason": None}}
            fixture = {"allowed_operations": ["compare", "sum"], "measurements": [17, 29]}
            manifest.update(expected_state="declined", fixture=fixture, fixture_sha256=digest(fixture),
                            operations=operations, rule_sha256=document["rule"]["rule_sha256"])
        require(str(UUID(extra["reef_boot"])) == extra["reef_boot"] and str(UUID(extra["guest_boot"])) == extra["guest_boot"]
                and extra["guest_boot"] != extra["reef_boot"] and type(extra["visit"]) is int and extra["visit"] == 1
                and manifest["scope"] == manifest["run_id"] + ":" + extra["reef_boot"],
                "Original run scope or guest boot differs")
        binding = {**{key: manifest[key] for key in ("run_id", "task_id", "scope", "source_sha256", "controller_sha256")},
                   **extra}
        gates["sealed_source"] = True
        requests, frames, transport, processes, deadline_ns = wire_evidence(root, manifest, binding, native)
        gates["connector_takeover"] = gates["original_guest_session"] = True

        def match_wire(_root, _manifest, _boots, events, _provider):
            require(canonical([(r["request"], r["response"]) for r in events]) ==
                    canonical([(decoded(row["request"]), decoded(row["response"])) for row in requests]),
                    "Independent Session dispatch and actual wire payloads disagree")

        memory, history, receipts, recovered, sessions = terminal.functional(
            root, manifest, boot, document, frame_verifier=match_wire)
        expected_rule = {"scope": binding["scope"], "run_id": binding["run_id"], "task_id": binding["task_id"],
                         "rule_ref": memory["rule_ref"]}
        reference = terminal.independent_rule(document, expected_rule)
        require(reference["rule_sha256"] == manifest["rule_sha256"] and document["rule"]["task_choice"] == "decline"
                and all(operation == uuid5(UUID(manifest["task_id"]), "reef-task-v1:" + name.removeprefix("op:")).hex
                        for name, operation in memory["controller"]["operations"].items()),
                "Rule or original task operation binding differs")
        if native:
            terminal.native_store_bindings(root, manifest, approved, memory)
            terminal.zero_effects(root, manifest)
            require(reference == approved["rule_ref"], "Rule differs from the external approval")
        gates["functional"] = True
        if native:
            replay = terminal.replay(root, manifest, boot, history, recovered)
            consumed = read(root, "bootstrap-consumed.json")["consumed_ns"]
            original_native_deadline(approved, consumed, deadline_ns)
            require(replay["finished_ns"] - read(root, "admission.json")["observed_ns"]
                    <= approved["limits"]["wall_seconds"] * 10**9, "Original native wall budget changed")
            terminal.rule_workers(root, manifest, approved, document, boot)
            terminal.native_workers(root, manifest, approved, boot, memory, history, receipts, sessions, replay)
            gates["native_identity"] = True
            relay = [("from_guest" if direction == "guest" else "to_guest", line) for _, direction, line in frames[:-2]]
            terminal.habitat(root, manifest, approved, boot, replay, relay_stream=relay)
            native_attachments(root, binding, transport, processes, approved, boot)
            gates["habitat"] = True
            terminal.preservation(root, manifest, approved)
            require(canonical(read(root, "summary.json")) == canonical({
                "verdict": "observations_complete", "state": "declined", "next_opportunity": None,
                "reason": None, "starts": 1, "replayed": False}), "Native driver reported partial execution")
            gates["preservation"] = True
        else:
            require(len(records(root, "events.jsonl")) == 8, "The local originating A Session is missing")
            local_replay(root, manifest, history, recovered, transport, deadline_ns)
        gates["terminal_replay"] = True
        return {"status": "pass", "scope": "native-habitat-no-provider" if native else "local-process",
                "task_state": "declined", "gates": gates, "pending": [], "errors": []}
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, sqlite3.Error) as error:
        return {"status": "fail", "scope": None, "task_state": None, "gates": gates,
                "pending": [name for name in gates if not gates[name]],
                "errors": [str(error) if isinstance(error, terminal.InvalidProof) else "Malformed or missing evidence"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--expected-binding-sha256")
    args = parser.parse_args()
    result = audit(args.directory, expected_binding_sha256=args.expected_binding_sha256)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
