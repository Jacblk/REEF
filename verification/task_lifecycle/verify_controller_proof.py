"""Independently audit raw sealed evidence from the bounded guest controller.

Only the Python standard library and independent helpers from verify_task_proof
are used. Controller, workflow, Session, and adapter verdicts are never trusted.
"""

import argparse
import base64
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import UUID
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"

try:
    from verification.task_lifecycle.verify_task_proof import InvalidProof, _cognition, _memory, _messages, _native, _path, _rows, _sealed, canonical, decoded, digest, load, reference, require
except ImportError:
    from verify_task_proof import InvalidProof, _cognition, _memory, _messages, _native, _path, _rows, _sealed, canonical, decoded, digest, load, reference, require


CONTROLLER_LABELS = (
    "cognition", "result", "visit-2", "visit-3", "memory:decision",
    *(f"memory:{kind}:{slot}" for kind in ("intent", "observation", "reconciled")
      for slot in ("cognition", "result", "visit-2", "visit-3")),
    *(f"memory:{name}" for name in ("candidate", "result", "delivery", "acknowledgement", "completion")),
    "memory:checkpoint:1", "memory:checkpoint:2",
    "memory:waiting:1", "memory:waiting:2", "memory:waiting:3",
)
CAPABILITIES = {"memory", "cognition", "messaging", "rules", "wakeup"}
PERFORM_HISTORY = (
    ("decision", None), ("intent", "cognition"), ("observation", "cognition"),
    ("intent", "visit-2"), ("observation", "visit-2"), ("checkpoint", 1),
    ("candidate", None), ("result", None), ("intent", "result"),
    ("observation", "result"), ("delivery", None), ("intent", "visit-3"),
    ("observation", "visit-3"), ("checkpoint", 2),
    ("acknowledgement", None), ("completion", None),
)


def _identifier(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None


def _controller_memory(root, manifest):
    binding, history, single, intents, projection = _memory(root, manifest)
    require(binding["request_ref"] == reference(
        manifest["scope"], "messaging", manifest["operations"]["request"], "A"),
        "Original request reference differs")
    controller = binding.get("controller")
    require(type(controller) is dict and set(controller) == {"version", "operations"}
            and controller["version"] == 1 and type(controller["operations"]) is dict
            and set(controller["operations"]) == {"op:" + label for label in CONTROLLER_LABELS},
            "Finite controller operation catalogue differs")
    operations = controller["operations"]
    require(all(_identifier(value) for value in operations.values())
            and len(set(operations.values())) == len(operations),
            "Controller operation references are not distinct")
    for label in ("cognition", "result", "visit-2", "visit-3"):
        require(operations["op:" + label] == manifest["operations"][label],
                "Manifest and controller effect references differ")
    decision = single["decision"]["data"]
    require(set(decision) == {"basis", "choice", "reason"} and decision["basis"] == {
        "task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"],
        "request_operation": manifest["operations"]["request"], "rule_ref": binding["rule_ref"],
    }, "Persisted decision basis differs")
    actual = [(row["event"], row["data"].get("slot", row["data"].get("visit")))
              for row in history]
    require(actual == list(PERFORM_HISTORY), "Authorized perform history differs")
    for row, (kind, detail) in zip(history, PERFORM_HISTORY):
        if kind in ("intent", "observation"):
            label = f"memory:{kind}:{detail}"
        elif kind == "checkpoint":
            label = f"memory:checkpoint:{detail}"
        else:
            label = "memory:" + kind
        require(row["operation_id"] == operations["op:" + label],
                "Task history operation is outside its authorized catalogue entry")
    return binding, history, single, intents, projection


def _worker_response(receipt, principal, scope):
    return {
        "status": "known", "reason": None,
        "operation": reference(scope, "messaging", receipt["operation_id"], principal),
        "result": {"receipt": receipt},
    }


def _boot_time(root, visit, event):
    rows = [decoded(line) for line in _path(root, f"boot-{visit}/events.jsonl").read_bytes().splitlines()]
    matching = [row for row in rows if row.get("event") == event]
    require(len(matching) == 1, "Required Habitat event timestamp is missing")
    value = matching[0]["new_york"]
    parsed = datetime.fromisoformat(value)
    require(parsed.tzinfo is not None and parsed.utcoffset() is not None,
            "Habitat timestamp lacks an explicit UTC offset")
    return int(parsed.timestamp() * 1_000_000_000)


def _native_a_events(root, manifest, receipts):
    rows = [decoded(line) for line in _path(root, "message-transport.jsonl").read_bytes().splitlines()]
    candidates = []
    correlations = set()
    for row in rows:
        raw = decoded(row["request_raw"])
        correlation = raw["transport_id"]
        require(_identifier(correlation)
                and correlation not in correlations and correlation not in set(manifest["operations"].values()),
                "A transport correlation is reused or conflicts with an operation")
        correlations.add(correlation)
        context = row["response"].get("context") or {}
        if context.get("principal") == "A" and context.get("scope") == manifest["scope"]:
            candidates.append(row)
    require(len(candidates) == 3, "Bounded A worker observations differ")
    events, by_kind = [], {}
    previous_started = -1
    for row, kind in zip(candidates, ("request", "result", "acknowledgement")):
        raw = decoded(row["request_raw"])
        request = raw["request"]
        response = row["response"]
        context = response["context"]
        expected_command = {
            "request": {"version": 1, "action": "send_request",
                        "operation_id": manifest["operations"]["request"],
                        "arguments": {"task_id": manifest["task_id"],
                                      "fixture_sha256": manifest["fixture_sha256"], "non_binding": True}},
            "result": {"version": 1, "action": "inbox", "arguments": {"kind": "result"}},
            "acknowledgement": {"version": 1, "action": "send_acknowledgement",
                                "operation_id": manifest["operations"]["acknowledgement"],
                                "arguments": {"task_id": manifest["task_id"],
                                              "result_operation": manifest["operations"]["result"],
                                              "result_digest": digest({"operation": receipts["result"]["payload"]["result"]["operation"],
                                                                       "value": receipts["result"]["payload"]["result"]["value"]}),
                                              "acknowledged": True}},
        }[kind]
        expected_response = ({"status": "known", "reason": None, "operation": None,
                              "result": {"items": [receipts["result"]]}} if kind == "result"
                             else _worker_response(receipts[kind], "A", manifest["scope"]))
        require(set(raw) == {"transport_id", "request"} and raw["transport_id"] == response["transport_id"]
                and request == {"method": "execute", "command": expected_command}
                and response["response"] == expected_response
                and row["peer"]["uid"] == manifest["identities"]["A"]["uid"]
                and row["peer"]["gid"] == manifest["identities"]["A"]["gid"]
                and row["started_ns"] <= row["finished_ns"] and previous_started <= row["started_ns"]
                and not row.get("exception_type") and not row.get("send_exception_type"),
                "Bounded A worker observations differ")
        previous_started = row["started_ns"]
        by_kind[kind] = row
        events.append({"sequence": 0, "visit": 0, "guest_boot": context["guest_boot"],
                       "principal": "A", "kind": "session",
                       "request": {"method": "execute", "capability": "messaging", "command": request["command"]},
                       "response": response["response"]})
    workers = [decoded(line) for line in _path(root, "workers.jsonl").read_bytes().splitlines()]
    for phase, kind in (("request", "request"), ("acknowledge", "acknowledgement")):
        matches = [row for row in workers if row.get("role") == "A" and row.get("purpose") == phase]
        require(len(matches) == 1, "Bounded A worker observations differ")
        worker = matches[0]
        transport = by_kind[kind]
        expected_request = {"mode": "a_worker", "socket": "/run/reef-task-" + manifest["run_id"] + "/messages.sock",
                            "context": transport["response"]["context"], "task_id": manifest["task_id"],
                            "fixture_sha256": manifest["fixture_sha256"], "phase": phase}
        require(worker["request"] == expected_request
                and worker["returncode"] == 0 and not worker.get("timed_out") and not worker.get("exception_type")
                and not worker["stderr"] and worker["requested_uid"] == manifest["identities"]["A"]["uid"]
                and worker["requested_gid"] == manifest["identities"]["A"]["gid"]
                and worker["observed_identity"]["uid"] == manifest["identities"]["A"]["uid"]
                and worker["observed_identity"]["gid"] == manifest["identities"]["A"]["gid"]
                and worker["observed_identity"]["groups"] == []
                and worker["observed_identity"]["pid"] == transport["peer"]["pid"]
                and worker["started_ns"] <= transport["started_ns"] <= transport["finished_ns"] <= worker["finished_ns"]
                and (kind != "acknowledgement" or worker["started_ns"] <= by_kind["result"]["started_ns"]
                     and by_kind["acknowledgement"]["finished_ns"] <= worker["finished_ns"])
                and worker["reply"] == _worker_response(receipts[kind], "A", manifest["scope"]),
                "Bounded A worker observations differ")
    require(by_kind["result"]["peer"]["pid"] == by_kind["acknowledgement"]["peer"]["pid"],
            "Acknowledgement inbox and send are not from the same A worker")
    require(by_kind["request"]["response"]["context"]
            == by_kind["result"]["response"]["context"]
            == by_kind["acknowledgement"]["response"]["context"],
            "A worker Session context differs")
    first_authenticated = _boot_time(root, 1, "authenticated_guest")
    second_released = _boot_time(root, 2, "released_original_b")
    third_authenticated = _boot_time(root, 3, "authenticated_guest")
    require(by_kind["request"]["finished_ns"] <= first_authenticated
            and second_released <= by_kind["result"]["started_ns"]
            and by_kind["result"]["finished_ns"] <= by_kind["acknowledgement"]["started_ns"]
            and by_kind["acknowledgement"]["finished_ns"] <= third_authenticated,
            "A worker request or acknowledgement is outside its Habitat visit sequence")
    return events


def _session_events(root, manifest, boots, history, single, intents, provider, receipts, binding):
    events = [decoded(line) for line in _path(root, "events.jsonl").read_bytes().splitlines()]
    require(events and [row.get("sequence") for row in events] == list(range(1, len(events) + 1)),
            "Raw event sequence has gaps")
    fields = {"sequence", "visit", "guest_boot", "principal", "kind", "request", "response"}
    require(all(set(row) == fields and row["kind"] == "session" for row in events),
            "Malformed Session evidence")
    a_events = [row for row in events if row["principal"] == "A"]
    if manifest["mode"] in ("native", "habitat"):
        native_events = _native_a_events(root, manifest, receipts)
        if a_events:
            projection = [{key: value for key, value in row.items() if key != "sequence"} for row in a_events]
            expected = [{key: value for key, value in row.items() if key != "sequence"} for row in native_events]
            require(projection == expected, "A Session observations differ from native transport")
        else:
            a_events = native_events
    require(len(a_events) == 3 and all(row["visit"] == 0 for row in a_events),
            "Bounded A worker observations differ")
    requester, result_reader, acknowledger = a_events
    require(requester["request"] == {"method": "execute", "capability": "messaging", "command": {
        "version": 1, "action": "send_request", "operation_id": manifest["operations"]["request"],
        "arguments": {"task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"],
                      "non_binding": True},
    }} and requester["response"] == _worker_response(receipts["request"], "A", manifest["scope"]),
            "Original A request Session observation differs")
    require(result_reader["request"] == {"method": "execute", "capability": "messaging", "command": {
        "version": 1, "action": "inbox", "arguments": {"kind": "result"},
    }} and result_reader["response"]["status"] == "known"
            and result_reader["response"]["result"] == {"items": [receipts["result"]]},
            "A did not read the original result before acknowledgement")
    require(acknowledger["request"] == {"method": "execute", "capability": "messaging", "command": {
        "version": 1, "action": "send_acknowledgement", "operation_id": manifest["operations"]["acknowledgement"],
        "arguments": {"task_id": manifest["task_id"],
                      "result_operation": manifest["operations"]["result"],
                      "result_digest": digest({"operation": single["result"]["data"]["operation"],
                                               "value": single["result"]["data"]["value"]}),
                      "acknowledged": True},
    }} and acknowledger["response"] == _worker_response(
        receipts["acknowledgement"], "A", manifest["scope"]),
            "Exact A acknowledgement Session observation differs")
    b_events = [row for row in events if row["principal"] == "B"]
    expected_total = len(b_events) if not any(row["principal"] == "A" for row in events) else len(a_events) + len(b_events)
    require(len(events) == expected_total and b_events,
            "Unexpected principal in Session evidence")
    boot_by_visit = {boot["visit"]: boot for boot in boots}
    for event in b_events:
        require(event["visit"] in boot_by_visit
                and event["guest_boot"] == boot_by_visit[event["visit"]]["guest_boot"],
                "Session is not bound to its actual visit boot")
    for visit, boot in boot_by_visit.items():
        rows = [row for row in b_events if row["visit"] == visit]
        require(rows, "Session visit has no B events")
        require(rows[0]["request"] == {"method": "describe"}
                and {item["name"] for item in rows[0]["response"]} == CAPABILITIES,
                "Fresh five-capability discovery is missing")
        discoveries = [row for row in rows if row["request"].get("capability") == "memory"
                       and row["request"].get("command", {}).get("action") == "discover"]
        require(len(discoveries) == 1 and discoveries[0]["request"] == {
            "method": "execute", "capability": "memory",
            "command": {"version": 1, "action": "discover", "arguments": {}},
        } and discoveries[0]["response"]["status"] == "known"
                and discoveries[0]["response"]["result"]["task_id"] == manifest["task_id"],
                "Task was not rediscovered by authenticated identity")
        rules = [row for row in rows if row["request"].get("capability") == "rules"]
        require(len(rules) == 1 and rules[0]["request"] == {
            "method": "execute", "capability": "rules",
            "command": {"version": 1, "action": "read", "arguments": {}},
        }, "Current rules were not rechecked exactly once")
        result = rules[0]["response"].get("result", {})
        require(rules[0]["response"].get("status") == "known"
                and result.get("generation") == binding["rule_ref"]["generation"]
                and result.get("head_sha256") == binding["rule_ref"]["head_sha256"]
                and result.get("rule", {}).get("rule_version") == binding["rule_ref"]["rule_version"]
                and result.get("rule", {}).get("rule_sha256") == manifest["rule_sha256"],
                "Rule binding changed during a visit")
        request_reads = [row for row in rows if row["request"].get("capability") == "messaging"
                         and row["request"].get("command", {}).get("action") == "inbox"]
        if visit < 3:
            require(len(request_reads) == 1, "Original request was not read once per recovery visit")
        else:
            require(len(request_reads) == 2, "Request and acknowledgement inboxes differ")
        original = [row for row in request_reads if row["request"]["command"]["arguments"] == {"kind": "request"}]
        require(len(original) == 1 and original[0]["response"]["status"] == "known"
                and original[0]["response"]["result"] == {"items": [receipts["request"]]},
                "Original non-binding request differs")
    committed = {row["operation_id"]: row for row in history}
    transitions = [row for row in b_events if row["request"].get("capability") == "memory"
                   and row["request"].get("command", {}).get("action") == "transition"]
    require({row["request"]["command"]["operation_id"] for row in transitions} == set(committed)
            and len(transitions) == len(committed), "Task history lacks original Session transitions")
    for event in transitions:
        command = event["request"]["command"]
        receipt = committed[command["operation_id"]]
        require(set(command) == {"version", "action", "operation_id", "arguments"}
                and command["version"] == 1 and digest(command["arguments"]) == receipt["request_sha256"]
                and event["guest_boot"] == receipt["guest_boot"]
                and event["response"].get("operation") == reference(
                    manifest["scope"], "memory", command["operation_id"]),
                "Task receipt differs from its authorized guest transition")
        if event["response"]["status"] == "unknown":
            recovered_memory = [row for row in b_events if row["request"].get("method") == "lookup"
                                and row["request"].get("operation") == event["response"]["operation"]
                                and row["sequence"] > event["sequence"]]
            require(len(recovered_memory) == 1 and recovered_memory[0]["response"].get("status") == "known"
                    and recovered_memory[0]["response"].get("result") == {"receipt": receipt},
                    "Committed memory reply did not recover by original lookup")
        else:
            require(event["response"]["status"] == "known"
                    and event["response"]["result"] == {"receipt": receipt},
                    "Task transition response differs from its original receipt")
        kind, data = receipt["event"], receipt["data"]
        expected_visit = (1 if kind == "decision" else
                          2 if kind in ("candidate", "result", "delivery") else
                          3 if kind in ("acknowledgement", "completion") else
                          data["visit"] if kind == "checkpoint" else
                          1 if data["slot"] in ("cognition", "visit-2") else 2)
        require(event["visit"] == expected_visit, "Task transition occurred in the wrong visit")
    for event in b_events:
        request = event["request"]
        if request.get("capability") == "memory" and request.get("command", {}).get("action") == "read":
            require(request["command"] == {"version": 1, "action": "read",
                                           "arguments": {"task_id": manifest["task_id"]}}
                    and event["response"]["status"] == "known", "Private task read differs")
            task = event["response"]["result"]["task"]
            version = task["version"]
            require(type(version) is int and 0 <= version <= len(history)
                    and task["binding"] == binding and task["history"] == history[:version]
                    and task["head_sha256"] == (history[version - 1]["head_sha256"] if version else
                                                digest({"format": "reef-task-ledger-v1", "binding": binding})),
                    "Recovered private task content differs from authoritative history")
    effects = [row for row in b_events if row["request"].get("capability") in ("cognition", "wakeup")
               or (row["request"].get("capability") == "messaging"
                   and row["request"].get("command", {}).get("action") == "send_result")]
    require(len(effects) == 4, "Effect request ceiling was exceeded or incomplete")
    transition_sequence = {row["request"]["command"]["operation_id"]: row["sequence"]
                           for row in transitions}
    for effect in effects:
        command = effect["request"]["command"]
        matches = [row for row in intents.values()
                   if row["data"]["operation"]["operation_id"] == command.get("operation_id")]
        require(len(matches) == 1 and command.get("version") == 1
                and matches[0]["data"]["request_sha256"] == digest(command.get("arguments"))
                and transition_sequence[matches[0]["operation_id"]] < effect["sequence"]
                and effect["response"].get("operation") == matches[0]["data"]["operation"],
                "Effect payload, ordering, or original reference differs")
        if (effect["request"]["capability"] == "messaging"
                and effect["request"]["command"]["action"] == "send_result"
                and effect["response"]["status"] == "unknown"):
            recovered_result = [row for row in b_events if row["request"].get("method") == "lookup"
                                and row["request"].get("operation") == effect["response"]["operation"]
                                and row["sequence"] > effect["sequence"]]
            require(len(recovered_result) == 1 and recovered_result[0]["response"].get("status") == "known"
                    and recovered_result[0]["response"].get("result") == {"receipt": receipts["result"]},
                    "Committed result reply did not recover by original lookup")
    submissions = [row for row in effects if row["request"]["capability"] == "cognition"]
    require(len(submissions) == 1 and submissions[0]["visit"] == 1
            and submissions[0]["request"]["command"]["action"] == "submit"
            and submissions[0]["response"]["status"] == "known"
            and submissions[0]["response"]["result"] == provider,
            "Exactly one durable original cognition submission is required")
    recovered = [row for row in b_events if row["request"].get("method") == "lookup"
                 and row["request"].get("operation") == intents["cognition"]["data"]["operation"]
                 and row["sequence"] > submissions[0]["sequence"]]
    require(len(recovered) == 1 and recovered[0]["visit"] == 2
            and recovered[0]["response"]["status"] == "known"
            and recovered[0]["response"]["result"] == provider,
            "Original cognition did not recover by lookup after the lost reply")
    candidate_sequence = next(row["sequence"] for row in transitions
                              if row["request"]["command"]["arguments"]["event"] == "candidate")
    require(candidate_sequence > recovered[0]["sequence"],
            "Candidate was activated before original outcome recovery")
    ack_reads = [row for row in b_events if row["visit"] == 3
                 and row["request"].get("capability") == "messaging"
                 and row["request"].get("command") == {
                     "version": 1, "action": "inbox", "arguments": {"kind": "acknowledgement"}}]
    require(len(ack_reads) == 1 and ack_reads[0]["response"]["status"] == "known"
            and ack_reads[0]["response"]["result"] == {"items": [receipts["acknowledgement"]]},
            "Visit 3 did not read the exact A acknowledgement")
    for event in b_events:
        request = event["request"]
        require(request.get("method") in ("describe", "execute", "lookup"), "Unsupported guest method")
        if request["method"] == "execute":
            require(request.get("capability") in CAPABILITIES, "Unsupported guest capability")
        if request["method"] == "lookup":
            operation = request.get("operation")
            require(type(operation) is dict and operation.get("scope") == manifest["scope"]
                    and operation.get("version") == 1 and operation.get("principal") in ("A", "B")
                    and operation.get("capability") in CAPABILITIES - {"rules"}
                    and event["response"].get("operation") == operation,
                    "Lookup reference isolation differs")
    if manifest["mode"] == "substituted":
        require(requester["sequence"] < min(row["sequence"] for row in b_events)
                and max(row["sequence"] for row in b_events if row["visit"] == 2)
                < result_reader["sequence"] < acknowledger["sequence"]
                < min(row["sequence"] for row in b_events if row["visit"] == 3),
                "A worker chronology differs")
    _guest_frames(root, manifest, boots, b_events, provider)


def _guest_frames(root, manifest, boots, events, provider):
    rows = [decoded(line) for line in _path(root, "guest-frames.jsonl").read_bytes().splitlines()]
    delivered = []
    withheld = 0
    nonces = set()
    for boot in boots:
        visit = boot["visit"]
        frames = [row for row in rows if row.get("visit") == visit]
        index = 0
        correlations = set()

        def take(event=None):
            nonlocal index
            require(index < len(frames), "Guest transport evidence is incomplete")
            row = frames[index]
            index += 1
            if event is not None:
                require(row.get("event") == event, "Guest transport summary order differs")
            return row

        def frame(sender, expected=None):
            row = take("frame")
            require(set(row) == {"visit", "event", "from", "line"} and row["from"] == sender
                    and type(row["line"]) is str and len(row["line"]) <= 1024
                    and (expected is None or row["line"] == expected),
                    "Raw guest/driver frame differs")
            return row["line"]

        if (manifest["mode"] in ("substituted", "native")
                or frames and frames[0].get("line", "").startswith("G4 READY ")):
            require(frame("guest") == f"G4 READY {boot['guest_boot']} fixture",
                    "Local guest READY evidence differs")
            challenge = frame("driver").split()
            require(len(challenge) == 2 and challenge[0] == "CHALLENGE"
                    and _identifier(challenge[1]) and challenge[1] not in nonces,
                    "Local guest challenge differs")
            nonces.add(challenge[1])
            require(frame("guest") == f"G4 CHALLENGE {challenge[1]} {boot['guest_boot']}",
                    "Local guest challenge response differs")
        require(frame("driver") == f"BIND B {boot['guest_boot']} {manifest['scope']} {manifest['source_sha256']}",
                "Authenticated controller binding frame differs")

        def header(sender, label, correlation=None):
            parts = frame(sender).split()
            require(len(parts) == 5 and parts[0] == label
                    and _identifier(parts[1]) and re.fullmatch("[0-9a-f]{64}", parts[3])
                    and (correlation is None or parts[1] == correlation),
                    "Invalid bounded transport header")
            try:
                size, count = int(parts[2]), int(parts[4])
            except ValueError:
                raise InvalidProof("Invalid transport size or chunk count")
            require(str(size) == parts[2] and str(count) == parts[4]
                    and 0 < size <= 32768 and 0 < count <= 57,
                    "Unbounded guest transport frame")
            return parts[1], size, parts[3], count

        def receive_driver(correlation, size, expected_sha, count):
            chunks = []
            for number in range(count):
                raw = frame("driver")
                prefix = f"DATA {correlation} {number} "
                require(raw.startswith(prefix) and len(raw) - len(prefix) <= 768,
                        "Driver response chunk correlation differs")
                chunks.append(raw[len(prefix):])
            frame("driver", "END " + correlation)
            encoded = "".join(chunks)
            try:
                raw = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise InvalidProof("Invalid driver response encoding")
            require(base64.b64encode(raw).decode("ascii") == encoded
                    and len(raw) == size and sha256(raw).hexdigest() == expected_sha,
                    "Driver response payload bytes differ")
            value = decoded(raw)
            require(canonical(value) == raw, "Driver response is not canonical JSON")
            frame("guest", f"G4 RECEIVED {correlation} {size} {expected_sha}")
            return value

        while index < len(frames) and frames[index].get("line", "").startswith("G4 REQ "):
            line = frame("guest")
            parts = line.split()
            require(len(parts) == 6 and parts[:2] == ["G4", "REQ"]
                    and _identifier(parts[2]) and parts[2] not in correlations
                    and parts[2] not in set(manifest["operations"].values())
                    and re.fullmatch("[0-9a-f]{64}", parts[4]),
                    "Guest request header or correlation differs")
            correlation = parts[2]
            correlations.add(correlation)
            try:
                size, count = int(parts[3]), int(parts[5])
            except ValueError:
                raise InvalidProof("Invalid guest request size or chunk count")
            require(str(size) == parts[3] and str(count) == parts[5]
                    and 0 < size <= 32768 and 0 < count <= 57,
                    "Guest request exceeds its finite bound")
            request_sha = parts[4]
            chunks = []
            for number in range(count):
                raw = frame("guest")
                prefix = f"G4 DATA {correlation} {number} "
                require(raw.startswith(prefix) and 0 < len(raw) - len(prefix) <= 768,
                        "Guest request chunk order or size differs")
                chunks.append(raw[len(prefix):])
            frame("guest", "G4 END " + correlation)
            encoded = "".join(chunks)
            try:
                raw = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise InvalidProof("Invalid guest request encoding")
            require(base64.b64encode(raw).decode("ascii") == encoded
                    and len(raw) == size and sha256(raw).hexdigest() == request_sha,
                    "Guest request bytes differ")
            request = decoded(raw)
            require(canonical(request) == raw and type(request) is dict
                    and ((request.get("method") == "describe" and set(request) == {"method"})
                         or (request.get("method") == "execute"
                             and set(request) == {"method", "capability", "command"})
                         or (request.get("method") == "lookup"
                             and set(request) == {"method", "reference"})),
                    "Guest request is not a canonical bounded Session request")
            issued = take("guest-request")
            require(issued == {"visit": visit, "event": "guest-request", "guest_boot": boot["guest_boot"],
                               "correlation_id": correlation, "request_sha256": request_sha,
                               "request": request}, "Guest request summary differs from raw guest bytes")
            backend = take("backend-response")
            require(set(backend) == {"visit", "event", "correlation_id", "response"}
                    and backend["correlation_id"] == correlation,
                    "Backend response is missing after its guest request")
            expected_response = backend["response"]
            if index < len(frames) and frames[index].get("event") == "guest-reply-withheld":
                loss = take("guest-reply-withheld")
                withheld += 1
                require(provider is not None and visit == 1 and request.get("method") == "execute"
                        and request.get("capability") == "cognition"
                        and request["command"].get("action") == "submit"
                        and expected_response.get("status") == "known"
                        and expected_response.get("result") == provider,
                        "Only the original cognition reply may be withheld")
                expected_response = {"status": "unknown", "reason": "guest_cognition_reply_withheld",
                                     "operation": expected_response["operation"], "result": None}
                require(loss == {"visit": visit, "event": "guest-reply-withheld",
                                 "correlation_id": correlation, "operation": expected_response["operation"],
                                 "response": expected_response}, "Lost cognition reply evidence differs")
            response_correlation, response_size, response_sha, response_count = header("driver", "RES", correlation)
            response = receive_driver(response_correlation, response_size, response_sha, response_count)
            require(response == expected_response, "Guest response differs from backend or deliberate lost reply")
            received = take("guest-response")
            require(received == {"visit": visit, "event": "guest-response", "correlation_id": correlation,
                                 "response_sha256": response_sha, "response": response},
                    "Guest response summary differs from raw bytes")
            normalized = request if request["method"] != "lookup" else {
                "method": "lookup", "operation": request["reference"]}
            delivered.append((visit, normalized, backend["response"]))
        outcome = boot["outcome"]
        opportunity = outcome["next_opportunity"] or "-"
        reason = outcome["reason"] or "-"
        frame("guest", f"G4 DONE {outcome['state']} {boot['guest_boot']} {opportunity} {reason}")
        finished = take("guest-finished")
        require(finished == {"visit": visit, "event": "guest-finished", "guest_boot": boot["guest_boot"],
                             **outcome} and index == len(frames),
                "Guest did not finish exactly its bounded visit")
    require({row.get("visit") for row in rows} == {boot["visit"] for boot in boots}
            and withheld == (1 if provider is not None else 0),
            "Guest reply-loss or visit evidence differs")
    require(delivered == [(row["visit"], row["request"], row["response"]) for row in events],
            "Guest-origin requests and responses do not exactly match Session observations")


def _boots(root, manifest):
    boots = load(_path(root, "boots.json"))
    require(len(boots) == 3 and [boot.get("visit") for boot in boots] == [1, 2, 3]
            and len({boot.get("guest_boot") for boot in boots}) == 3,
            "Exactly three distinct B guest boots are required")
    expected = (
        ("recoverable", manifest["operations"]["visit-2"]),
        ("waiting", manifest["operations"]["visit-3"]),
        ("completed", None),
    )
    common = {"visit", "guest_boot", "principal", "outcome"}
    for boot, (state, opportunity) in zip(boots, expected):
        if manifest["mode"] == "substituted":
            shape = set(boot) == common | {"mode"} and boot["mode"] == "substituted"
        elif manifest["mode"] == "habitat":
            shape = set(boot) == common | {"start", "release"}
        else:
            shape = common <= set(boot) <= common | {"mode", "start", "release"}
            shape = shape and ("start" in boot) == ("release" in boot)
            shape = shape and boot.get("mode", "native") == "native"
        require(shape and boot["principal"] == "B"
                and str(UUID(boot["guest_boot"])) == boot["guest_boot"]
                and boot["outcome"] == {"state": state, "next_opportunity": opportunity, "reason": None},
                "Guest boot identity or bounded perform outcome differs")
    return boots


def _terminal_boots(root, manifest):
    boots = load(_path(root, "boots.json"))
    require(len(boots) == 1 and set(boots[0]) == {"visit", "guest_boot", "principal", "mode", "outcome"},
            "Terminal branches require exactly one B guest boot")
    boot = boots[0]
    require(boot["visit"] == 1 and boot["principal"] == "B" and boot["mode"] == "substituted"
            and str(UUID(boot["guest_boot"])) == boot["guest_boot"]
            and boot["outcome"] == {"state": manifest["expected_state"],
                                    "next_opportunity": None, "reason": None},
            "Terminal guest boot or outcome differs")
    return boots


def _terminal_memory(root, manifest, boot):
    binding = load(_path(root, "memory/binding.json"))
    choice = {"deferred": "defer", "declined": "decline"}[manifest["expected_state"]]
    require(binding["task_id"] == manifest["task_id"] and binding["scope"] == manifest["scope"]
            and binding["principal"] == "B" and binding["source_sha256"] == manifest["source_sha256"]
            and binding["fixture"] == manifest["fixture"]
            and binding["fixture_sha256"] == manifest["fixture_sha256"] == digest(binding["fixture"])
            and binding["request_ref"] == reference(
                manifest["scope"], "messaging", manifest["operations"]["request"], "A")
            and binding["rule_ref"]["generation"] == 1
            and binding["rule_ref"]["rule_version"] == "task-controller-" + choice + "-v1"
            and binding["rule_ref"]["rule_sha256"] == manifest["rule_sha256"],
            "Terminal private task binding differs")
    controller = binding.get("controller")
    require(type(controller) is dict and controller.get("version") == 1
            and set(controller.get("operations", {})) == {"op:" + label for label in CONTROLLER_LABELS},
            "Terminal controller operation catalogue differs")
    operations = controller["operations"]
    require(all(_identifier(value) for value in operations.values())
            and len(set(operations.values())) == len(operations),
            "Terminal controller operation references are not distinct")
    require(not (root / "memory/task.sqlite.paused").exists(), "Task retained its safety pause")
    meta, = _rows(root, "memory/task.sqlite", "SELECT binding,version,head FROM meta")
    require(decoded(meta["binding"]) == binding and meta["version"] == 1,
            "Terminal private metadata differs")
    records = _rows(root, "memory/task.sqlite", "SELECT version,operation,request,receipt FROM events ORDER BY version")
    require(len(records) == 1, "Terminal branch contains later private effects")
    row = records[0]
    request, receipt = decoded(row["request"]), decoded(row["receipt"])
    initial_head = digest({"format": "reef-task-ledger-v1", "binding": binding})
    decision = {
        "basis": {"task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"],
                  "request_operation": manifest["operations"]["request"], "rule_ref": binding["rule_ref"]},
        "choice": choice, "reason": "Guest bounded rule and non-binding synthetic task.",
    }
    expected_request = {"task_id": manifest["task_id"], "expected_version": 0,
                        "event": "decision", "data": decision}
    require(row["version"] == 1 and row["operation"] == operations["op:memory:decision"]
            and request == expected_request and canonical(request).decode() == row["request"]
            and canonical(receipt).decode() == row["receipt"]
            and set(receipt) == {"task_id", "version", "operation_id", "guest_boot", "request_sha256",
                                 "previous_head_sha256", "event", "data", "head_sha256"}
            and receipt["task_id"] == manifest["task_id"] and receipt["version"] == 1
            and receipt["operation_id"] == row["operation"] and receipt["guest_boot"] == boot["guest_boot"]
            and receipt["request_sha256"] == digest(request)
            and receipt["previous_head_sha256"] == initial_head
            and receipt["event"] == "decision" and receipt["data"] == decision
            and receipt["head_sha256"] == digest({key: value for key, value in receipt.items()
                                                  if key != "head_sha256"})
            and meta["head"] == receipt["head_sha256"],
            "Terminal decision basis or original memory chain differs")
    return binding, [receipt]


def _terminal_messages(root, manifest):
    binding, = _rows(root, "messaging/messages.sqlite", "SELECT value FROM binding")
    binding = decoded(binding["value"])
    require(binding["scope"] == manifest["scope"] and binding["task_id"] == manifest["task_id"]
            and binding["fixture_sha256"] == manifest["fixture_sha256"], "Terminal message route binding differs")
    rows = _rows(root, "messaging/messages.sqlite", "SELECT kind,sender,operation,payload,receipt FROM messages")
    require(len(rows) == 1, "Terminal branch contains a result or acknowledgement")
    row = rows[0]
    receipt, payload = decoded(row["receipt"]), decoded(row["payload"])
    require(row["kind"] == "request" and row["sender"] == "A"
            and row["operation"] == manifest["operations"]["request"]
            and payload == {"task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"],
                            "non_binding": True}
            and receipt == {"kind": "request", "sender": "A", "recipient": "B", "scope": manifest["scope"],
                            "task_id": manifest["task_id"], "operation_id": row["operation"],
                            "payload": payload, "payload_sha256": digest(payload),
                            "queued_ns": receipt["queued_ns"], "receipt_id": receipt["receipt_id"]}
            and _identifier(receipt["receipt_id"])
            and binding["created_ns"] <= receipt["queued_ns"] < binding["expires_at_ns"],
            "Original terminal request receipt differs")
    return {"request": receipt}


def _terminal_events(root, manifest, boot, binding, history, receipts, recovery):
    events = [decoded(line) for line in _path(root, "events.jsonl").read_bytes().splitlines()]
    require(len(events) == 8 and [row.get("sequence") for row in events] == list(range(1, 9))
            and all(set(row) == {"sequence", "visit", "guest_boot", "principal", "kind", "request", "response"}
                    and row["kind"] == "session" for row in events),
            "Terminal branch has missing or later Session effects")
    requester, *b_events = events
    require(requester["principal"] == "A" and requester["visit"] == 0
            and requester["request"] == {"method": "execute", "capability": "messaging", "command": {
                "version": 1, "action": "send_request", "operation_id": manifest["operations"]["request"],
                "arguments": {"task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"],
                              "non_binding": True},
            }} and requester["response"] == _worker_response(receipts["request"], "A", manifest["scope"]),
            "Terminal A request Session observation differs")
    require(all(row["principal"] == "B" and row["visit"] == 1
                and row["guest_boot"] == boot["guest_boot"] for row in b_events),
            "Terminal Session calls are not bound to the sole guest boot")
    decision = history[0]
    initial_head = digest({"format": "reef-task-ledger-v1", "binding": binding})
    requests = [
        {"method": "describe"},
        {"method": "execute", "capability": "memory",
         "command": {"version": 1, "action": "discover", "arguments": {}}},
        {"method": "execute", "capability": "memory",
         "command": {"version": 1, "action": "read", "arguments": {"task_id": manifest["task_id"]}}},
        {"method": "execute", "capability": "rules",
         "command": {"version": 1, "action": "read", "arguments": {}}},
        {"method": "execute", "capability": "messaging",
         "command": {"version": 1, "action": "inbox", "arguments": {"kind": "request"}}},
        {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "transition", "operation_id": decision["operation_id"],
            "arguments": {"task_id": manifest["task_id"], "expected_version": 0,
                          "event": "decision", "data": decision["data"]},
        }},
        {"method": "execute", "capability": "memory",
         "command": {"version": 1, "action": "read", "arguments": {"task_id": manifest["task_id"]}}},
    ]
    require([row["request"] for row in b_events] == requests,
            "Terminal branch exceeded discover/read/rules/inbox/decision calls")
    require({item["name"] for item in b_events[0]["response"]} == CAPABILITIES,
            "Terminal capability discovery differs")
    require(b_events[1]["response"] == {"status": "known", "reason": None, "operation": None, "result": {
        "task_id": manifest["task_id"], "version": 0, "head_sha256": initial_head, "state": "received"}},
            "Terminal identity-based discovery differs")
    initial_task = b_events[2]["response"].get("result", {}).get("task", {})
    require(b_events[2]["response"].get("status") == "known" and initial_task["binding"] == binding
            and initial_task["version"] == 0 and initial_task["history"] == []
            and initial_task["head_sha256"] == initial_head and initial_task["state"] == "received",
            "Terminal initial private read differs")
    rule_result = b_events[3]["response"].get("result", {})
    require(b_events[3]["response"].get("status") == "known"
            and rule_result.get("generation") == binding["rule_ref"]["generation"]
            and rule_result.get("head_sha256") == binding["rule_ref"]["head_sha256"]
            and rule_result.get("rule", {}).get("rule_version") == binding["rule_ref"]["rule_version"]
            and rule_result.get("rule", {}).get("rule_sha256") == manifest["rule_sha256"]
            and rule_result.get("rule", {}).get("task_choice") == decision["data"]["choice"],
            "Terminal decision did not come from the bound rule")
    require(b_events[4]["response"]["status"] == "known"
            and b_events[4]["response"]["result"] == {"items": [receipts["request"]]},
            "Terminal request inbox differs")
    require(b_events[5]["response"] == {
        "status": "known", "reason": None,
        "operation": reference(manifest["scope"], "memory", decision["operation_id"]),
        "result": {"receipt": decision},
    }, "Terminal decision transition response differs")
    require(b_events[6]["response"] == {"status": "known", "reason": None, "operation": None,
                                        "result": {"task": recovery}},
            "Terminal final private read differs")
    _guest_frames(root, manifest, [boot], b_events, None)


def _controller_windows(root, manifest, boots):
    scope, = _rows(root, "wakeup.sqlite", "SELECT run_id,reef_boot FROM scope")
    require(scope["run_id"] == manifest["run_id"]
            and manifest["scope"] == scope["run_id"] + ":" + scope["reef_boot"],
            "Wake-up run/outer-boot scope differs")
    windows = _rows(root, "wakeup.sqlite", "SELECT * FROM windows ORDER BY issued_ns")
    require(len(windows) == 2, "Expected exactly two original opportunities")
    for index, window in enumerate(windows, 2):
        require(window["purpose"] == "visit-" + str(index)
                and window["operation"] == manifest["operations"][window["purpose"]]
                and window["state"] == "completed" and window["revoked_ns"] is None
                and window["issued_guest"] == boots[index - 2]["guest_boot"]
                and window["completed_guest"] == boots[index - 1]["guest_boot"]
                and window["due_ns"] <= window["claim_ns"] < window["expires_ns"]
                and window["completed_ns"] >= window["claim_ns"],
                "Original single-use wake-up lifecycle differs")
    return windows


def _preservation(root, manifest):
    before = load(_path(root, "enrolled-before.json"))
    after = load(_path(root, "enrolled-after.json"))
    entry_before = load(_path(root, "entry-before.json"))
    entry_after = load(_path(root, "entry-after.json"))
    require(before == after and before and entry_before == entry_after,
            "Enrolled generation-7 history or installed entry changed")
    if manifest["mode"] in ("native", "habitat"):
        require(entry_before, "Actual installed-entry inventory is missing")


def _readback(root, binding, history, state):
    """Compare the complete read model with independently verified records."""
    recovery = load(_path(root, "completion-readback.json"))
    expected = {
        "binding": binding, "task_id": binding["task_id"], "version": len(history),
        "head_sha256": history[-1]["head_sha256"], "history": history,
        "state": "received", "decision": None, "intents": {}, "observations": [],
        "candidate": None, "result": None, "delivery": None, "acknowledgement": None,
        "checkpoint": None,
    }
    for receipt in history:
        event, data = receipt["event"], receipt["data"]
        if event == "intent":
            expected["intents"][data["slot"]] = data
        elif event == "observation":
            expected["observations"].append(data)
        elif event == "completion":
            expected["state"] = "completed"
        else:
            require(event in ("decision", "candidate", "result", "delivery", "acknowledgement", "checkpoint"),
                    "Unsupported event in terminal task history")
            expected[event] = data
            if event == "decision":
                expected["state"] = {"perform": "intake", "defer": "deferred", "decline": "declined"}[data["choice"]]
            elif event == "checkpoint":
                expected["state"] = data["state"]
            elif event in ("candidate", "result", "delivery"):
                expected["state"] = {"candidate": "candidate", "result": "result_ready", "delivery": "waiting"}[event]
    require(expected["state"] == state and canonical(recovery) == canonical(expected),
            "Independent post-release recovery differs from the original task projection")
    return recovery


def audit(directory, *, require_live=False, expected_binding_sha256=None):
    """Return separate gates; a local pass can never be promoted to a live pass."""
    gates = {name: False for name in ("sealed_source", "functional", "native", "habitat", "provider")}
    try:
        root = Path(directory).resolve(strict=True)
        manifest = load(root / "manifest.json")
        require(manifest["format"] == "reef-task-controller-proof-v1"
                and manifest["mode"] in ("substituted", "native", "habitat")
                and manifest["provider_mode"] in ("substituted", "live")
                and manifest["expected_state"] in ("completed", "deferred", "declined"),
                "Unsupported controller proof scope")
        operations = {"request", "cognition", "result", "acknowledgement", "visit-2", "visit-3"}
        if manifest["mode"] in ("native", "habitat"):
            operations.add("bootstrap")
        require(set(manifest["operations"]) == operations,
                "Controller manifest operation catalogue differs")
        identifiers = [manifest["task_id"], manifest["run_id"], *manifest["operations"].values()]
        require(all(_identifier(value) for value in identifiers)
                and len(set(identifiers)) == len(identifiers),
                "Task, run, and capability IDs are not distinct")
        _sealed(root, manifest)
        controller_raw = _path(root, "source/experiments/task_lifecycle/task_guest.sh").read_bytes()
        require(manifest["controller_sha256"] == sha256(controller_raw).hexdigest(),
                "Frozen controller source digest differs")
        gates["sealed_source"] = True
        state = manifest["expected_state"]
        if state == "completed":
            boots = _boots(root, manifest)
            binding, history, single, intents, projection = _controller_memory(root, manifest)
            receipts = _messages(root, manifest, single, projection)
            provider = _cognition(root, manifest, binding, single)
            _session_events(root, manifest, boots, history, single, intents, provider, receipts, binding)
            windows = _controller_windows(root, manifest, boots)
            _readback(root, binding, history, state)
            _preservation(root, manifest)
            if manifest["mode"] == "substituted":
                workers = [decoded(line) for line in _path(root, "workers.jsonl").read_bytes().splitlines()]
                require(workers == [{"mode": "substituted"}], "Substituted worker evidence differs")
            gates["functional"] = True
            if manifest["mode"] in ("native", "habitat"):
                _native(root, manifest, boots, windows, receipts, expected_binding_sha256)
                gates["native"] = True
                gates["habitat"] = manifest["mode"] == "habitat"
            gates["provider"] = manifest["provider_mode"] == "live"
        else:
            require(manifest["mode"] == "substituted" and manifest["provider_mode"] == "substituted",
                    "A negative local proof cannot claim native, Habitat, or provider acceptance")
            boot, = _terminal_boots(root, manifest)
            binding, history = _terminal_memory(root, manifest, boot)
            receipts = _terminal_messages(root, manifest)
            recovery = _readback(root, binding, history, state)
            _terminal_events(root, manifest, boot, binding, history, receipts, recovery)
            scope, = _rows(root, "wakeup.sqlite", "SELECT run_id,reef_boot FROM scope")
            require(scope["run_id"] == manifest["run_id"]
                    and manifest["scope"] == scope["run_id"] + ":" + scope["reef_boot"]
                    and _rows(root, "wakeup.sqlite", "SELECT * FROM windows") == [],
                    "Terminal branch contains a wake-up opportunity")
            require({path.relative_to(root / "cognition").as_posix()
                     for path in (root / "cognition").rglob("*") if path.is_file()} == {"grant.json"},
                    "Terminal branch contains cognition reservation or provider evidence")
            workers = [decoded(line) for line in _path(root, "workers.jsonl").read_bytes().splitlines()]
            require(workers == [{"mode": "substituted"}], "Substituted worker evidence differs")
            _preservation(root, manifest)
            gates["functional"] = True
        complete = all(gates.values())
        return {
            "status": "incomplete" if require_live and not complete else "pass",
            "scope": "live" if complete else manifest["mode"], "gates": gates,
            "pending": [name for name, passed in gates.items() if not passed],
            "task_state": state, "errors": [],
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, sqlite3.Error, StopIteration) as error:
        return {
            "status": "fail", "scope": None, "gates": gates,
            "pending": [name for name, passed in gates.items() if not passed],
            "task_state": None,
            "errors": [str(error) if isinstance(error, InvalidProof) else "Missing or malformed raw evidence"],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument("--approved-binding-sha256")
    args = parser.parse_args()
    result = audit(args.directory, require_live=args.require_live,
                   expected_binding_sha256=args.approved_binding_sha256)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
