"""Assemble B's normal guest entry and serve a read-only completed-reading visit."""

import hashlib
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("reading_wire", HERE / "followup_protocol.py")
reading = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reading)
require = reading.require


def guest_init():
    """Keep the original guest's active actions and PID 1 startup around the new dispatcher."""
    original = (HERE / "followup_guest.sh").read_bytes()
    session = b"\nsession() {\n"
    startup = b'\nif [ "$0" = /init ]; then\n'
    require(original.count(session) == original.count(startup) == 1, "Unexpected guest source structure")
    functions, previous = original.split(session)
    _, startup_body = previous.split(startup)
    return functions + b"\n" + (HERE / "idle_guest.sh").read_bytes() + startup + startup_body


def exchange(guest, private, trace):
    """Only B-originated OPEN and original-operation queries reach the private worker."""
    def read(command, request):
        require(guest.line("G4 REQ ", 15) == "G4 REQ " + command, "Unexpected read-only guest request")
        state = private(request)
        trace({"event": "read", "command": command, "request": request, "state": state})
        require(state["status"] == "ready", "Cannot corroborate private state")
        return state

    def query(command, operation):
        return read(f"{command} {operation}", {"op": "query", "operation": operation})

    def send(frame):
        require(len(frame) <= 1400 and "\n" not in frame and "\r" not in frame, "Invalid bounded guest frame")
        guest.send(frame)

    def read_index():
        view = query("READ_INDEX", idx)
        require(view == initial, "State changed during the read-only visit")
        receipt = view["activity"]["receipt"]
        require((receipt["operation"], receipt["generation"], receipt["source_sha256"], receipt["choice"])
                == (idx, 2, source, "index"), "Invalid original index receipt")
        send(f"RES INDEX {idx} {source} 2 {reading.index.encode_entries(receipt['entries'])}")
        return view

    initial = read("OPEN", {"op": "open"})
    plan, note = initial["plan"], initial["note"]
    history, activity = initial["history"], initial["activity"]
    require(initial["generation"] == 4 and plan and note and activity["status"] == "complete"
            and history["task"]["status"] == "complete", "This grant requires completed private work")
    idx, source, fern = activity["operation"], activity["source_sha256"], history["task"]["operation"]
    require(len({idx, fern, plan["operation"], note["operation"], plan["window_operation"]}) == 5,
            "Overlapping operations")
    send(f"RES CURRENT 4 {initial['head_sha256']} {idx} {source} {fern} {plan['operation']} {note['operation']}")
    read_index()
    view = query("READ_SOURCE", idx)
    require(view == initial, "Source read returned a different head")
    raw = view["activity"]["source_text"]
    require(hashlib.sha256(raw.encode("ascii")).hexdigest() == source, "Sealed source digest changed")
    send(f"RES SOURCE {idx} {source} {reading.token(raw)}")
    retained = query("READ_FERN", fern)
    require(retained == history and retained["disposition"] == {"choice": "rest", "followup": None},
            "Historical fern decision changed")
    result = retained["result"]
    send(f"RES FERN {fern} {result['sample_sha256']} {result['leaf_a']} {result['leaf_b']} {result['unit']} rest -")
    for kind, receipt, frame in (("PLAN", plan, reading.plan_frame), ("NOTE", note, reading.note_frame)):
        lookup = query("LOOKUP_" + kind, receipt["operation"])
        require(lookup["receipt"] == receipt, "Original-operation lookup returned a different receipt")
        send(frame(lookup["receipt"]))
    final = read_index()
    expected = f"G4 DECISION rest no-pending {guest.boot} {plan['operation']} {note['operation']}"
    require(guest.line("G4 DECISION ", 15) == expected, "Missing guest's completed-work decision")
    trace({"event": "decision", "choice": "rest", "reason": "no-pending", "boot": guest.boot,
           "plan_operation": plan["operation"], "note_operation": note["operation"]})
    require(guest.line("G4 DONE ", 15) == f"G4 DONE rest {guest.boot}", "B did not finish its visit")
    return "rest", final
