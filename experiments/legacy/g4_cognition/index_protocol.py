"""Relay B's bounded identity-based private reads and page-index submissions."""

import base64
import hashlib
import re


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def encode_entries(entries):
    if not entries:
        return "-"
    text = "\n".join(f"{row['page']}\t{row['title']}" for row in entries)
    return base64.b64encode(text.encode("ascii")).decode("ascii")


def decode_entries(token):
    if token == "-":
        return []
    raw = base64.b64decode(token, validate=True).decode("ascii")
    titles = []
    for n, row in enumerate(raw.split("\n"), 1):
        number, title = row.split("\t")
        require(number == str(n) and re.fullmatch(r"[A-Za-z][A-Za-z ]{0,47}", title), "Invalid guest row")
        titles.append({"page": n, "title": title})
    require(len(titles) == 3 and encode_entries(titles) == token, "Invalid or noncanonical guest index")
    return titles


def receipt_frame(receipt):
    return (f"RES RECEIPT {receipt['operation']} {receipt['source_sha256']} {receipt['generation']} "
            f"{receipt['choice']} {encode_entries(receipt['entries'])}")


def exchange(guest, private, submit, trace):
    def expect(command):
        require(guest.line("G4 REQ ", 15) == "G4 REQ " + command, "Unexpected guest request")

    def read(command, request):
        expect(command)
        state = private(request)
        trace({"event": "read", "command": command, "request": request, "state": state})
        require(state.get("status") == "ready", "B could not corroborate its private head")
        return state

    def send(frame):
        require(len(frame) <= 1024 and "\n" not in frame and "\r" not in frame, "Unbounded private frame")
        guest.send(frame)

    initial = read("OPEN", {"op": "open"})
    activity, history = initial["activity"], initial["history"]
    op, src, status = activity["operation"], activity["source_sha256"], activity["status"]
    head, gen = initial["head_sha256"], initial["generation"]
    previous = history["task"]["operation"]
    send(f"RES CURRENT {gen} {head} {op} {src} {status} {previous}")
    req = {"op": "query", "operation": op}
    source = read("READ_SOURCE " + op, req)
    require(source == initial, "Private head changed during source read")
    raw = source["activity"]["source_text"].encode("ascii")
    require(hashlib.sha256(raw).hexdigest() == src, "Sealed source changed")
    send(f"RES SOURCE {op} {src} {base64.b64encode(raw).decode('ascii')}")
    saved_history = read("READ_HISTORY " + previous, {"op": "query", "operation": previous})
    require(saved_history == history, "Historical record changed during authenticated read")
    result = saved_history["result"]
    choice = history["disposition"]["choice"]
    require(history["disposition"]["followup"] is None, "Unexpected follow-up on the released fern result")
    send(f"RES HISTORY {previous} {result['sample_sha256']} {result['leaf_a']} {result['leaf_b']} "
         f"{result['unit']} {choice} -")

    if status == "pending":
        announcement = guest.line("G4 CHOICE ", 15).split()
        require(len(announcement) == 4 and announcement[2] == op and announcement[3] in ("index", "defer"),
                "Unbound guest choice")
        choice = announcement[3]
        line = guest.line("G4 REQ SAVE ", 15)
        fields = line.split()
        require(len(fields) == 9 and fields[3:8] == [op, str(gen), head, src, choice],
                "Save does not bind the observed source and generation")
        entries = decode_entries(fields[8])
        require(bool(entries) == (choice == "index"), "Disposition does not match the guest's entries")
        submission = {"op": "submit-index", "operation": op, "expected_generation": gen, "expected_head_sha256": head,
                      "source_sha256": src, "choice": choice, "entries": entries}
        receipt = submit(submission, "first")
        trace({"event": "committed-reply-withheld", "command": line.removeprefix("G4 REQ "),
               "request": submission, "receipt": receipt})
        require(guest.line("G4 RECEIPT_TIMEOUT ", 15) == "G4 RECEIPT_TIMEOUT " + op, "No guest receipt timeout")
        current = read("LOOKUP " + op, req)
        require(current["activity"]["receipt"] == receipt, "Original-operation receipt differs")
        send(receipt_frame(receipt))
        require(guest.line("G4 REQ SAVE ", 15) == line, "Retry differs from first guest submission")
        replay = submit(submission, "retry")
        require(replay == receipt, "Retry yielded a different receipt")
        trace({"event": "identical-retry", "command": line.removeprefix("G4 REQ "),
               "request": submission, "receipt": replay})
        send(receipt_frame(replay))
        outcome = "indexed" if choice == "index" else "deferred"
    else:
        require(status in ("complete", "deferred"), "Unknown prior outcome")
        current = read("LOOKUP " + op, req)
        require(current == initial and current["activity"]["receipt"] is not None, "Recall lost the original result")
        send(receipt_frame(current["activity"]["receipt"]))
        outcome = "recalled-index" if status == "complete" else "recalled-deferred"
    require(guest.line("G4 DONE ", 15) == f"G4 DONE {outcome} {guest.boot}", "Guest did not validate its readback")
    return outcome, current
