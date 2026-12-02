"""Serve the resume guest's bounded private queries and disposition writes."""

import base64
import hashlib
import json
import re
import time


def require(ok, message):
    if not ok:
        raise ValueError(message)


def result_bytes(value):
    require(isinstance(value, dict) and value, "Missing private result")
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    require(len(raw) <= 384, "Private result exceeds the serial budget")
    return raw


def decision_frame(operation, disposition):
    if disposition is None:
        return f"RES DECISION {operation} none -"
    choice, followup = disposition["choice"], disposition["followup"]
    require((choice in ("rest", "close") and followup is None) or
            (choice == "propose" and isinstance(followup, str) and re.fullmatch("[0-9a-f]{32}", followup)
             and followup != operation), "Invalid private disposition")
    return f"RES DECISION {operation} {choice} {followup or '-'}"


class Held(Exception):
    """The selected current record could not be corroborated."""


def exchange(guest, private, trace=None):
    def receive():
        return guest.line("G4 REQ ", 15).removeprefix("G4 REQ ")

    def expect(command):
        require(receive() == command, "Unexpected private resume request")

    def call(request, command):
        current = private(request)
        if trace is not None:
            trace({"event": request["op"], "command": command, "state": current,
                   "monotonic_ns": time.monotonic_ns(), "realtime_ns": time.time_ns()})
        if current.get("status") == "unknown" and current.get("writes_paused") is True:
            raise Held
        require(current.get("status") == "ready", "Unexpected current-record state")
        return current

    try:
        expect("OPEN")
        original = call({"op": "open"}, "OPEN")
        task = original["task"]
        op, revision, parent = (task[k] for k in ("operation", "revision_sha256", "source_sha256"))
        head = original["checkpoint_sha256"]
        require(re.fullmatch("[0-9a-f]{32}", op) and all(re.fullmatch("[0-9a-f]{64}", d)
                for d in (head, revision, parent)), "Invalid current source or operation")
        require(all(re.fullmatch("[A-Za-z0-9._-]{1,64}", task[k]) for k in ("plan", "action")),
                "Invalid private plan or action token")
        require(task["status"] == "complete" and original["result_count"] == 1, "Expected one completed result")
        guest.send(f"RES CURRENT {head} {op} {revision} {parent}")

        def bound_call(request, command):
            current = call(request, command)
            if any(current[k] != original[k] for k in ("checkpoint_sha256", "task", "result", "result_count")):
                raise Held
            return current

        for _ in range(2):
            command = "LOOKUP " + op
            expect(command)
            saved = bound_call({"op": "query", "operation": op}, command)
            raw = result_bytes(saved["result"])
            digest = hashlib.sha256(raw).hexdigest()
            frame = (f"RES RECORD {op} {head} {revision} {parent} {task['plan']} {task['action']} complete "
                     f"{digest} {base64.b64encode(raw).decode('ascii')}")
            require(len(frame) <= 1024, "Private resume frame exceeds the serial budget")
            guest.send(frame)

        read_decision = "READ_DECISION " + op
        query = {"op": "query", "operation": op}
        expect(read_decision)
        saved = bound_call(query, read_decision)
        guest.send(decision_frame(op, saved["disposition"]))
        if saved["disposition"] is None:
            command = receive()
            verb, target, version, seen, choice, followup = command.split()
            require((verb, target, version, seen) == ("DECIDE", op, revision, digest),
                    "Disposition did not bind the observed operation, plan and result")
            disposition = {"choice": choice, "followup": None if followup == "-" else followup}
            receipt = decision_frame(op, disposition)
            request = dict(op="decide", operation=op, revision_sha256=revision, **disposition)
            for replay in (False, True):
                if replay:
                    expect(command)
                saved = bound_call(request, command)
                require(saved["disposition"] == disposition, "Disposition differs from original request")
                guest.send(receipt)

        expect(read_decision)
        final = bound_call(query, read_decision)
        require(final["disposition"] == saved["disposition"], "Persisted disposition differs")
        guest.send(decision_frame(op, final["disposition"]))
        choice = final["disposition"]["choice"]
    except Held:
        guest.send("RES UNKNOWN HOLD")
        final = {"status": "unknown", "writes_paused": True}
        choice = "unknown"
    require(guest.line("G4 DONE ", 15) == f"G4 DONE {choice} {guest.boot}", "Unexpected resume completion")
    return final
