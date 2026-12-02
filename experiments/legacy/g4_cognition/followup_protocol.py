"""Carry B's page choice, grant and note between its guest and its stable private entry."""

import base64
import hashlib
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("index_frames", Path(__file__).with_name("index_protocol.py"))
index = importlib.util.module_from_spec(spec)
spec.loader.exec_module(index)
require = index.require


def token(text):
    return base64.b64encode(text.encode("ascii")).decode("ascii")


def untoken(value):
    text = base64.b64decode(value, validate=True).decode("ascii")
    require(0 < len(text) <= 160 and token(text) == value, "Unexpected bounded text encoding")
    return text


def plan_frame(receipt):
    r = receipt
    return (f"RES PLAN {r['generation']} {r['operation']} {r['index_operation']} {r['source_sha256']} "
            f"{r['guest_boot']} {r['choice']} {r['page'] or '-'} {token(r['reason'])} "
            f"{r['window_operation'] or '-'} {r['delay_seconds']} {r['width_seconds']}")


def note_frame(receipt):
    r = receipt
    return (f"RES NOTE {r['generation']} {r['operation']} {r['index_operation']} {r['source_sha256']} "
            f"{r['guest_boot']} {r['plan_operation']} {r['window_operation']} {r['page']} {token(r['quote'])}")


def exchange(guest, private, submit, register, claim, trace):
    def receive():
        return guest.line("G4 REQ ", 15).removeprefix("G4 REQ ")

    def expect(command):
        require(receive() == command, "Unbound guest request")

    def read(command, request):
        expect(command)
        state = private(request)
        trace({"event": "read", "command": command, "request": request, "state": state})
        require(state["status"] == "ready", "Current private state could not be corroborated")
        return state

    def query(command, operation):
        return read(command + " " + operation, {"op": "query", "operation": operation})

    def receipt_query(kind, op):
        receipt = query("LOOKUP_" + kind, op)["receipt"]
        require(receipt["operation"] == op, "Wrong original receipt")
        return receipt

    def send(frame):
        require(len(frame) <= 1400 and "\r" not in frame and "\n" not in frame, "Oversized frame")
        guest.send(frame)

    def read_index():
        view = query("READ_INDEX", idx)
        record = view["activity"]["receipt"]
        require(record == initial["activity"]["receipt"] and record["choice"] == "index" and
                record["generation"] == 2, "Original index receipt changed")
        send(f"RES INDEX {idx} {source} 2 {index.encode_entries(record['entries'])}")
        return view

    def checked_save(kind, extra):
        line = receive()
        verb, generation, previous, operation, original, source_sha, boot, *parts = line.split()
        require((verb, generation, previous, original, source_sha, boot) ==
                ("SAVE_" + kind, str(gen), head, idx, source, guest.boot), "Unbound publication")
        request = {"op": "submit-" + kind.lower(), "operation": operation, "expected_generation": gen,
                   "expected_head_sha256": head, "index_operation": idx, "source_sha256": source, "guest_boot": boot}
        if kind == "PLAN":
            choice, page, reason64, window, delay, width = parts
            request.update(choice=choice, page=None if page == "-" else int(page), reason=untoken(reason64),
                           window_operation=None if window == "-" else window, delay_seconds=int(delay), width_seconds=int(width))
        else:
            plan, window, page, quote64 = parts
            require((plan, window, int(page)) == (extra["operation"], extra["window_operation"], extra["page"]),
                    "Note differs from B's persisted plan")
            request.update(plan_operation=plan, window_operation=window, page=int(page), quote=untoken(quote64))
        frame = plan_frame if kind == "PLAN" else note_frame
        receipt = submit(request, "first")
        trace({"event": "first-save", "command": line, "request": request, "receipt": receipt})
        send(frame(receipt))
        lookup = receipt_query(kind, operation)
        require(lookup == receipt, "Saved receipt differs at original-operation lookup")
        send(frame(lookup))
        expect(line)
        replay = submit(request, "retry")
        trace({"event": "replay-save", "command": line, "request": request, "receipt": replay})
        require(replay == receipt, "Exact retry changed the receipt")
        send(frame(replay))
        return receipt

    initial = read("OPEN", {"op": "open"})
    gen, head = initial["generation"], initial["head_sha256"]
    history, activity = initial["history"], initial["activity"]
    idx, source, fern = activity["operation"], activity["source_sha256"], history["task"]["operation"]
    plan, note = initial["plan"], initial["note"]
    require((gen, bool(plan), bool(note)) in ((2, False, False), (3, True, False)), "Unexpected start state")
    send(f"RES CURRENT {gen} {head} {idx} {source} {fern} {plan['operation'] if plan else '-'} -")
    require(read_index() == initial, "Private head changed during opening")
    source_view = query("READ_SOURCE", idx)
    raw = source_view["activity"]["source_text"]
    require(source_view == initial and hashlib.sha256(raw.encode("ascii")).hexdigest() == source,
            "Private source changed during opening")
    send(f"RES SOURCE {idx} {source} {token(raw)}")
    retained = query("READ_FERN", fern)
    require(retained == history and retained["disposition"] == {"choice": "rest", "followup": None},
            "Historical disposition changed")
    result = retained["result"]
    send(f"RES FERN {fern} {result['sample_sha256']} {result['leaf_a']} {result['leaf_b']} {result['unit']} rest -")

    if gen == 2:
        saved = checked_save("PLAN", None)
        outcome = "rest"
        if saved["choice"] == "review":
            window, delay, width = saved["window_operation"], saved["delay_seconds"], saved["width_seconds"]
            expect(f"REGISTER {window} {delay} {width}")
            row = register(window, delay, width)
            require(row["operation"] == window and row["issued_guest"] == guest.boot and row["state"] == "pending"
                    and row["delay_seconds"] == delay and row["width_seconds"] == width, "Scheduler changed B's window")
            trace({"event": "register", "row": row})
            send(f"RES WINDOW {window} pending {guest.boot} {row['issued_ns']} {row['due_ns']} {row['expires_ns']}")
            outcome = "planned"
    else:
        saved = receipt_query("PLAN", plan["operation"])
        require(saved == plan and plan["choice"] == "review" and plan["guest_boot"] != guest.boot,
                "B's own prior decision to return is missing")
        send(plan_frame(saved))
        window = plan["window_operation"]
        expect("READ_CLAIM " + window)
        row = claim(window)
        require(row["operation"] == window and row["state"] == "claimed" and row["issued_guest"] == plan["guest_boot"]
                and row["unit"] == guest.unit and row["due_ns"] <= row["claim_ns"] < row["expires_ns"],
                "No effective opportunity for this Habitat")
        trace({"event": "read-claim", "row": row})
        send(f"RES CLAIM {window} claimed {row['issued_guest']}")
        saved = checked_save("NOTE", plan)
        outcome = "noted"
    final = read_index()
    require(final["history"] == history and final["generation"] == gen+1 and
            final["note" if outcome == "noted" else "plan"] == saved, "Final private state changed")
    require(guest.line("G4 DONE ", 15) == f"G4 DONE {outcome} {guest.boot}", "Guest did not finish its chosen activity")
    return outcome, final
