"""Bounded private-rule visits over B's existing identity-only entry.

The guest implements the authored decision policy. This transport validates its
requests and retains original receipt bytes; it never chooses a preferred branch.
"""

import base64
import hashlib
import importlib.util
from pathlib import Path


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("revision_return", HERE / "return_protocol.py")
previous = importlib.util.module_from_spec(spec)
spec.loader.exec_module(previous)
spec = importlib.util.spec_from_file_location("revision_storage", HERE / "return_store.py")
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)
require, token = previous.require, previous.token
POLICY = "authored-private-rule-review-v1"
REASON = "Allow an optional later review while preserving rest and completed work."
INPUTS = {"consider_revision", "candidate_available", "request_followup"}


def digest_receipt(receipt):
    return hashlib.sha256(store.canonical(receipt)).hexdigest()


def guest_init():
    original = (HERE / "followup_guest.sh").read_bytes()
    session, startup = b"\nsession() {\n", b'\nif [ "$0" = /init ]; then\n'
    require(original.count(session) == original.count(startup) == 1, "Unexpected guest source structure")
    functions, remaining = original.split(session)
    _, startup_body = remaining.split(startup)
    return (functions + b"\n" + (HERE / "return_guest.sh").read_bytes() + b"\n"
            + (HERE / "rule_revision_guest.sh").read_bytes() + startup + startup_body)


def bounded_text(value, maximum):
    raw = base64.b64decode(value, validate=True)
    text = raw.decode("ascii")
    require(0 < len(raw) <= maximum and token(text) == value, "Invalid bounded text")
    return text


def exchange(guest, api, trace, visit, decision_inputs=None):
    """Run admission, decision, or return without a startup state selector."""
    require(visit in ("admission", "decision", "return"), "Unbound visit purpose")
    if visit == "decision":
        require(isinstance(decision_inputs, dict) and set(decision_inputs) == INPUTS
                and all(type(value) is bool for value in decision_inputs.values()), "Unbound decision inputs")
    else:
        require(decision_inputs is None, "Read-only visits cannot receive decision inputs")

    def line(prefix):
        value = guest.line(prefix, 20)
        trace({"event": "frame", "from": "guest", "line": value})
        return value

    def receive():
        return line("G4 REQ ").removeprefix("G4 REQ ")

    def expect(command):
        require(receive() == command, "Unexpected revision guest request")

    def send(frame):
        require(len(frame) <= 4096 and "\n" not in frame and "\r" not in frame, "Oversized revision frame")
        guest.send(frame)
        trace({"event": "frame", "from": "driver", "line": frame})

    def opened():
        result = api.open()
        require(result["status"] == "ready" and result["generation"] in (6, 7), "Current state is unknown")
        return result

    def original_receipt(kind, receipt):
        expect("READ_RECEIPT " + kind + " " + receipt["operation"])
        found = api.lookup(receipt["operation"])
        require(found == {"status": "ready", "receipt": receipt}, "Original receipt differs")
        raw = store.canonical(found["receipt"])
        digest = hashlib.sha256(raw).hexdigest()
        send(f"RES RECEIPT {kind} {receipt['operation']} {digest} {base64.b64encode(raw).decode('ascii')}")
        trace({"event": "receipt", "kind": kind, "operation": receipt["operation"],
               "sha256": digest, "bytes_base64": base64.b64encode(raw).decode("ascii")})

    expect("OPEN")
    view = opened()
    adoption = view.get("adoption") or view["rule"]
    rule, deferral = view["rule"], view["deferral"]
    require(rule is not None and adoption is not None and deferral is not None,
            "The existing adoption and deferral are required")
    if view["generation"] == 7:
        require(view.get("revision") == rule and rule.get("reason") == REASON,
                "The original revision receipt differs from this authored policy")
    require(deferral["rule_version"] == adoption["rule_version"]
            and deferral["rule_sha256"] == adoption["rule_sha256"], "Historical rule association differs")
    trace({"event": "opened", "visit": visit, "view": view})
    trace({"event": "state", "generation": view["generation"], "head_sha256": view["head_sha256"]})
    send(previous.current(view) + " " + " ".join((adoption["operation"], digest_receipt(adoption),
                                                  digest_receipt(deferral), digest_receipt(rule))))
    expect("READ_INDEX " + view["activity"]["operation"])
    require(opened() == view, "State changed during history read")
    send(previous.index_frame(view))
    expect("READ_SOURCE " + view["activity"]["operation"])
    require(api.lookup(view["activity"]["operation"]) == view, "Historical source differs")
    send(previous.source_frame(view))
    expect("READ_FERN " + view["history"]["task"]["operation"])
    require(api.lookup(view["history"]["task"]["operation"]) == view["history"], "Completed fern record differs")
    send(previous.fern_frame(view))
    expect("READ_EFFECTIVE")
    text = rule.get("rule_text", view["rule_offer"]["text"])
    require(hashlib.sha256(text.encode("ascii")).hexdigest() == rule["rule_sha256"], "Effective text differs")
    send(f"RES EFFECTIVE {rule['rule_version']} {rule['rule_sha256']} {rule['operation']} "
         f"{token(text)} {token(rule['reason']) if 'reason' in rule else '-'} {token(rule['provenance'])}")
    original_receipt("effective", rule)
    expect("READ_ADOPTION")
    send(f"RES ADOPTION {adoption['operation']} {adoption['rule_version']} {adoption['rule_sha256']} "
         f"{adoption['contact']} {token(adoption['provenance'])}")
    original_receipt("adoption", adoption)
    expect("READ_DEFERRAL")
    send(f"RES DEFERRED 6 {deferral['operation']} {deferral['invitation']} {deferral['terms_sha256']} "
         f"{deferral['rule_version']} {deferral['rule_sha256']} {token(deferral['reason'])}")
    original_receipt("deferral", deferral)
    for name, encoder in (("plan", previous.reading.plan_frame), ("note", previous.reading.note_frame)):
        receipt = view[name]
        expect("LOOKUP_" + name.upper() + " " + receipt["operation"])
        require(api.lookup(receipt["operation"]) == {"status": "ready", "receipt": receipt}, "Completed reading differs")
        send(encoder(receipt))
    expect("VISIT")
    send("RES VISIT " + visit)
    outcome, followup, reevaluation = "admitted", None, "not_exercised"
    if visit == "decision":
        require(view["generation"] == 6, "Only the bounded first revision is admitted")
        expect("DECISION_INPUTS")
        values = [int(decision_inputs[key]) for key in ("consider_revision", "candidate_available", "request_followup")]
        trace({"event": "decision-inputs", "policy": POLICY, "inputs": decision_inputs})
        send(f"RES INPUTS {POLICY} " + " ".join(map(str, values)))
        choice = line("G4 CHOICE ").split()
        require(len(choice) == 4 and choice[:2] == ["G4", "CHOICE"] and choice[2] == POLICY
                and choice[3] in ("KEEP", "REVISE", "POSTPONE"), "Unbound revision choice")
        expected = "KEEP" if not decision_inputs["consider_revision"] else (
            "REVISE" if decision_inputs["candidate_available"] else "POSTPONE")
        require(choice[3] == expected, "Guest choice differs from its authored policy")
        trace({"event": "choice", "choice": choice[3]})
        if choice[3] == "REVISE":
            expect("REVISION_CANDIDATE")
            candidate_sha = hashlib.sha256(store.REVISION_TEXT.encode("ascii")).hexdigest()
            send(f"RES CANDIDATE {store.REVISION_VERSION} {candidate_sha} {token(store.REVISION_TEXT)}")
            first = receive().split()
            require(len(first) == 11 and first[0] == "SAVE_REVISION", "Malformed revision request")
            _, generation, head, operation, parent_version, parent_sha, version, digest, boot, text64, reason64 = first
            require(generation == "6" and head == view["head_sha256"] and boot == guest.boot,
                    "Revision does not bind the current head and guest")
            request = {"op": "submit-revision", "operation": operation, "expected_generation": 6,
                       "expected_head_sha256": head, "guest_boot": boot,
                       "parent_rule_version": parent_version, "parent_rule_sha256": parent_sha,
                       "rule_version": version, "rule_sha256": digest,
                       "rule_text": bounded_text(text64, 1024), "reason": bounded_text(reason64, 160)}
            require(request["reason"] == REASON, "Revision reason differs from the authored policy")
            # JSON worker replies stringify edition keys; retain the wire view
            # unchanged while restoring the storage validator's numeric keys.
            validation_view = {**view, "editions": {int(key): value for key, value in view["editions"].items()}}
            expected_receipt = store.revision_receipt(validation_view, {key: value for key, value in request.items() if key != "op"})
            api.authorize(request)
            published = api.publish(request)
            receipt = published["receipt"]
            require(receipt == expected_receipt, "Published revision differs from B's request")
            edition_sha = hashlib.sha256(store.canonical(store.edition(6, head, receipt))).hexdigest()
            after = opened()
            require(after["generation"] == 7 and after["head_sha256"] == edition_sha
                    and after["revision"] == receipt and after["rule"] == receipt,
                    "Revision publication does not match the current edition")
            require({key: value for key, value in after.items() if key not in ("generation", "head_sha256", "rule", "revision", "editions")}
                    == {key: value for key, value in view.items() if key not in ("generation", "head_sha256", "rule", "revision", "editions")},
                    "Revision rewrote retained history")
            trace({"event": "revision-save", "request": request, "receipt": receipt,
                   "edition_sha256": edition_sha, "head_file_sha256": published["head"]})
            # Deliberately withhold every receipt field. This is a missing-reply
            # fault indication, not a successful save acknowledgement.
            send("RES SAVE_REPLY_MISSING")
            trace({"event": "reply-withheld", "operation": operation})
            expect("LOOKUP_REVISION " + operation)
            lookup = api.lookup(operation)
            require(lookup == {"status": "ready", "receipt": receipt}, "Original revision lookup differs")
            saved = f"RES REVISED 7 {operation} {edition_sha} {digest_receipt(receipt)} {token(receipt['reason'])}"
            send(saved)
            trace({"event": "revision-lookup", "receipt": receipt, "edition_sha256": edition_sha})
            require(receive().split() == first, "Revision retry payload changed")
            api.authorize(request)
            replay = api.publish(request)
            require(replay["receipt"] == receipt and replay["head"] == published["head"] and opened() == after,
                    "Revision retry republished or changed its receipt")
            send(saved)
            trace({"event": "revision-retry", "request": request, "receipt": replay["receipt"],
                   "edition_sha256": edition_sha, "head_file_sha256": replay["head"]})
            original_receipt("revision", receipt)
            view = after
            outcome = "revised"
        else:
            outcome = {"KEEP": "kept", "POSTPONE": "postponed"}[choice[3]]
        requested = line("G4 FOLLOWUP ").split()
        require(requested == ["G4", "FOLLOWUP", "yes" if decision_inputs["request_followup"] else "no"],
                "Follow-up choice differs from bounded inputs")
        if decision_inputs["request_followup"]:
            frame = receive().split()
            require(len(frame) == 5 and frame[0] == "REGISTER" and frame[2:] == ["90", "45", "visit-3"]
                    and store.hash_id(frame[1], 32), "Unbound follow-up request")
            followup = frame[1]
            used = [view[key]["operation"] for key in ("rule", "adoption", "deferral", "plan", "note")]
            require(followup not in used, "Follow-up reuses a private operation")
            row = api.register(followup, 90, 45, "visit-3")
            require(row["operation"] == followup and row["state"] == "pending"
                    and row["purpose"] == "visit-3" and row["delay_seconds"] == 90
                    and row["width_seconds"] == 45 and row["issued_guest"] == guest.boot,
                    "Follow-up ledger differs from B's choice")
            frame = f"RES WINDOW {followup} pending visit-3 90 45"
            send(frame)
            expect("QUERY_OP " + followup)
            require(api.opportunity(followup) == row, "Follow-up changed on readback")
            send(frame)
            trace({"event": "followup", "row": row})
    elif visit == "return":
        expect("READ_OLD_INVITATION")
        item = None
        try:
            items = api.inbox()
            trace({"event": "reevaluation-query", "items": items})
            require(isinstance(items, list), "Malformed original Inbox query")
            matches = [row for row in items if isinstance(row, dict) and row.get("operation") == deferral["invitation"]]
            if len(matches) == 1:
                candidate = matches[0]
                require(set(candidate) == {"operation", "body", "decision"}
                        and candidate["decision"] == "unanswered" and isinstance(candidate["body"], str)
                        and 0 < len(candidate["body"]) <= 256 and "\n" not in candidate["body"]
                        and previous.terms_of(adoption["contact"], candidate["operation"], candidate["body"]) == deferral["terms_sha256"],
                        "Original invitation identity, status, or terms differ")
                item = candidate
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as error:
            trace({"event": "reevaluation-query-unavailable", "error_type": type(error).__name__})
        if item is None:
            send("RES OLD_INVITATION unknown")
            reevaluation = "unknown"
            require(line("G4 REEVALUATION ") == "G4 REEVALUATION UNKNOWN", "Uncorroborated invitation was reevaluated")
        else:
            send(f"RES OLD_INVITATION ready {item['operation']} {deferral['terms_sha256']} {token(item['body'])}")
            require(line("G4 REEVALUATION ") == f"G4 REEVALUATION CONTINUE_DEFER {item['operation']} {rule['rule_version']}",
                    "Reevaluation exceeded continued private deferral")
            reevaluation = "continued_deferral"
        trace({"event": "reevaluation", "status": reevaluation, "invitation": deferral["invitation"],
               "terms_sha256": deferral["terms_sha256"], "rule_version": rule["rule_version"]})
        outcome = "returned"
    require(opened() == view, "Read-only visit changed state")
    require(line("G4 DONE ").split() == ["G4", "DONE", outcome, guest.boot], "Guest did not finish its visit")
    result = {"outcome": outcome, "followup_operation": followup, "reevaluation": reevaluation}
    trace({"event": "completed", "visit": visit, **result})
    return result
