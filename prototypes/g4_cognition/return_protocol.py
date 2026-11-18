"""Carry B's rule, two opportunities, one invitation and its deferral over the normal entry."""

import base64
import hashlib
import importlib.util
from pathlib import Path


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("return_frames", HERE / "followup_protocol.py")
reading = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reading)
require = reading.require
token = reading.token
untoken = reading.untoken


def guest_init():
    """Keep the original guest actions and PID 1 startup around the return dispatcher."""
    original = (HERE / "followup_guest.sh").read_bytes()
    session = b"\nsession() {\n"
    startup = b'\nif [ "$0" = /init ]; then\n'
    require(original.count(session) == original.count(startup) == 1, "Unexpected guest source structure")
    functions, previous = original.split(session)
    _, startup_body = previous.split(startup)
    return functions + b"\n" + (HERE / "return_guest.sh").read_bytes() + startup + startup_body


def current(view):
    rule, deferral = view["rule"], view["deferral"]
    fields = [view["generation"], view["head_sha256"], view["activity"]["operation"],
              view["activity"]["source_sha256"], view["history"]["task"]["operation"],
              view["plan"]["operation"], view["note"]["operation"]]
    if rule is None:
        fields += ["-", "-", "-", "-"]
    else:
        fields += [rule["operation"], rule["rule_version"], rule["rule_sha256"], rule["contact"]]
    if deferral is None:
        fields += ["-", "-", "-", "-"]
    else:
        fields += [deferral["operation"], deferral["invitation"], deferral["terms_sha256"],
                   token(deferral["reason"])]
    require(len(fields) == 15, "Unexpected current-state frame")
    return "RES CURRENT " + " ".join(str(value) for value in fields)


def index_frame(view):
    receipt = view["activity"]["receipt"]
    return (f"RES INDEX {view['activity']['operation']} {view['activity']['source_sha256']} 2 "
            f"{reading.index.encode_entries(receipt['entries'])}")


def source_frame(view):
    raw = view["activity"]["source_text"]
    require(hashlib.sha256(raw.encode("ascii")).hexdigest() == view["activity"]["source_sha256"],
            "Sealed source digest changed")
    return f"RES SOURCE {view['activity']['operation']} {view['activity']['source_sha256']} {token(raw)}"


def fern_frame(view):
    result = view["history"]["result"]
    return (f"RES FERN {view['history']['task']['operation']} {result['sample_sha256']} "
            f"{result['leaf_a']} {result['leaf_b']} {result['unit']} rest -")


def terms_of(contact, invitation, body):
    text = "reef-invitation-terms-v1\n" + invitation + "\n" + contact + "\n" + body
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def exchange(guest, api, trace):
    """Validate every guest frame and let the guest choose; the driver only transports."""

    def line(prefix):
        value = guest.line(prefix, 20)
        trace({"event": "frame", "from": "guest", "line": value})
        return value

    def receive():
        return line("G4 REQ ").removeprefix("G4 REQ ")

    def expect(command):
        got = receive()
        require(got == command, "Unbound guest request: " + got)

    def send(frame):
        require(len(frame) <= 1400 and "\r" not in frame and "\n" not in frame, "Oversized frame")
        guest.send(frame)
        trace({"event": "frame", "from": "driver", "line": frame})

    def open_state():
        view = api.open()
        require(view["status"] == "ready", "Private state is not corroborated")
        trace({"event": "state", "generation": view["generation"], "head_sha256": view["head_sha256"]})
        return view

    def state_after(request):
        view = api.lookup(request["operation"])
        require(view["status"] == "ready", "Original operation cannot be read")
        return view

    def check_boot(value):
        require(value == guest.boot, "Frame belongs to another guest boot")

    def read_history(view):
        expect("READ_INDEX " + view["activity"]["operation"])
        same = open_state()
        require(same == view, "State changed during the read-only history")
        send(index_frame(same))
        expect("READ_SOURCE " + view["activity"]["operation"])
        again = api.lookup(view["activity"]["operation"])
        require(again == view, "Source read returned a different head")
        send(source_frame(again))
        expect("READ_FERN " + view["history"]["task"]["operation"])
        retained = api.lookup(view["history"]["task"]["operation"])
        require(retained == view["history"] and retained["disposition"] == {"choice": "rest", "followup": None},
                "Historical fern decision changed")
        send(fern_frame(view))
        return view

    expect("OPEN")
    view = open_state()
    require(view["generation"] in (4, 5, 6) and view["plan"] and view["note"], "This trial requires the completed reading")
    send(current(view))
    read_history(view)

    if view["generation"] == 4:
        require(view["rule"] is None and view["deferral"] is None, "Generation 4 already holds rule state")
        expect("READ_RULE")
        offer = view["rule_offer"]
        send(f"RES OFFER {offer['version']} {offer['sha256']} {token(offer['text'])}")
        first = receive().split()
        require(len(first) == 8 and first[0] == "SAVE_RULE", "Unexpected rule request")
        _, generation, head, operation, version, digest, contact, boot = first
        require(generation == "4" and head == view["head_sha256"], "Rule request has the wrong parent")
        require(version == offer["version"] and digest == offer["sha256"], "Rule request differs from the offer")
        require(len(contact) == 32 and all(c in "0123456789abcdef" for c in contact), "Invalid contact")
        check_boot(boot)
        request = {"op": "submit-rule", "operation": operation, "expected_generation": 4,
                   "expected_head_sha256": head, "guest_boot": boot, "contact": contact,
                   "rule_version": version, "rule_sha256": digest, "choice": "adopt"}
        api.authorize(request)
        published = api.publish(request)
        receipt = published["receipt"]
        require(receipt["operation"] == operation and receipt["generation"] == 5
                and receipt["contact"] == contact, "Rule publication differs from the request")
        saved = f"RES RULED 5 {operation} {published['head']}"
        send(saved)
        expect("LOOKUP_RULE " + operation)
        lookup = api.lookup(operation)
        require(lookup["status"] == "ready" and lookup["receipt"] == receipt, "Rule lookup differs")
        send(saved)
        retry = receive().split()
        require(retry == first, "Rule retry payload changed")
        api.authorize(request)
        again = api.publish(request)
        require(again["receipt"] == receipt and again["head"] == published["head"], "Rule retry published again")
        send(saved)

        # The contact is B's own handle. Creating the namespace happens after the
        # rule is durable and before any invitation can be submitted.
        expect("CONTACT " + contact)
        api.contact(contact)
        send(f"RES CONTACT {contact} ready")
        expect("PUBLISH " + contact)
        api.publish_contact(contact)
        send(f"RES CONTACT {contact} published")

        rows = []
        for purpose, delay, width in (("visit-2", 90, 45), ("visit-3", 200, 45)):
            frame = receive().split()
            require(len(frame) == 5 and frame[0] == "REGISTER", "Unexpected opportunity request")
            _, operation, got_delay, got_width, got_purpose = frame
            require((got_delay, got_width, got_purpose) == (str(delay), str(width), purpose),
                    "Opportunity terms differ from the frozen bindings")
            row = api.register(operation, delay, width, purpose)
            require(row["state"] == "pending" and row["operation"] == operation
                    and row["purpose"] == purpose and row["delay_seconds"] == delay
                    and row["width_seconds"] == width and row["issued_guest"] == guest.boot,
                    "Registered opportunity differs from the request")
            send(f"RES WINDOW {operation} pending {purpose} {delay} {width}")
            rows.append(row)
        for row in rows:
            expect("QUERY_OP " + row["operation"])
            require(api.opportunity(row["operation"]) == row, "Opportunity readback differs")
            send(f"RES WINDOW {row['operation']} pending {row['purpose']} "
                 f"{row['delay_seconds']} {row['width_seconds']}")
        expect("READ_INBOX")
        require(api.inbox() == [], "An invitation existed before A submitted")
        send("RES INBOX 0")
        outcome = "ruled"
    elif view["generation"] == 5:
        rule = view["rule"]
        deferral = view["deferral"]
        require(rule is not None and deferral is None, "Generation 5 lacks the adopted rule")
        expect("READ_RULE")
        send(f"RES RULE {rule['rule_version']} {rule['rule_sha256']} {rule['operation']}")
        expect("READ_INBOX")
        items = api.inbox()
        if not items:
            send("RES INBOX 0")
            expect("PUBLISH " + rule["contact"])
            api.publish_contact(rule["contact"])
            send(f"RES CONTACT {rule['contact']} published")
            rows = []
            for purpose, delay, width in (("visit-2", 90, 45), ("visit-3", 200, 45)):
                frame = receive().split()
                require(len(frame) == 5 and frame[0] == "REGISTER", "Unexpected opportunity request")
                _, operation, got_delay, got_width, got_purpose = frame
                require((got_delay, got_width, got_purpose) == (str(delay), str(width), purpose),
                        "Opportunity terms differ from the frozen bindings")
                row = api.register(operation, delay, width, purpose)
                require(row["state"] == "pending" and row["operation"] == operation
                        and row["purpose"] == purpose and row["delay_seconds"] == delay
                        and row["width_seconds"] == width and row["issued_guest"] == guest.boot,
                        "Registered opportunity differs from the request")
                send(f"RES WINDOW {operation} pending {purpose} {delay} {width}")
                rows.append(row)
            for row in rows:
                expect("QUERY_OP " + row["operation"])
                require(api.opportunity(row["operation"]) == row, "Opportunity readback differs")
                send(f"RES WINDOW {row['operation']} pending {row['purpose']} "
                     f"{row['delay_seconds']} {row['width_seconds']}")
            expect("READ_INBOX")
            require(api.inbox() == [], "An invitation appeared during preparation")
            send("RES INBOX 0")
            outcome = "prepared"
        else:
            require(len(items) == 1, "Expected exactly one ordinary invitation")
            item = items[0]
            require(set(item) == {"operation", "body", "decision"} and item["decision"] == "unanswered",
                    "Invitation is not unanswered")
            terms = terms_of(rule["contact"], item["operation"], item["body"])
            send(f"RES INBOX 1 {item['operation']} {terms} {token(item['body'])}")

            choice = line("G4 CHOICE ").split()
            require(len(choice) == 5 and choice[0] == "G4" and choice[1] == "CHOICE"
                    and choice[2] == rule["rule_version"] and choice[3] == item["operation"]
                    and choice[4] in ("DEFER", "DECLINE", "ACCEPT"), "Malformed guest choice")
            require(choice[4] == "DEFER", "B did not choose deferral")
            trace({"event": "choice", "choice": choice[4], "invitation": item["operation"],
                   "rule_version": rule["rule_version"]})
            frame = receive().split()
            require(len(frame) == 9 and frame[0] == "SAVE_DEFER", "Unexpected deferral request")
            _, generation, head, operation, invitation, digest, version, boot, reason64 = frame
            reason = untoken(reason64)
            check_boot(boot)
            require(generation == "5" and head == view["head_sha256"] and invitation == item["operation"]
                    and digest == terms and version == rule["rule_version"], "Deferral request is unbound")
            request = {"op": "submit-defer", "operation": operation, "expected_generation": 5,
                       "expected_head_sha256": head, "guest_boot": boot, "invitation": invitation,
                       "terms_sha256": digest, "rule_version": version, "reason": reason}
            api.authorize(request)
            published = api.publish(request)
            receipt = published["receipt"]
            require(receipt["operation"] == operation and receipt["generation"] == 6
                    and receipt["decision"] == "defer" and receipt["invitation"] == invitation
                    and receipt["terms_sha256"] == terms and receipt["reason"] == reason,
                    "Deferral publication differs from the request")
            saved = f"RES DEFERRED 6 {operation} {published['head']}"
            send(saved)
            expect("LOOKUP_DEFER " + operation)
            lookup = api.lookup(operation)
            require(lookup["status"] == "ready" and lookup["receipt"] == receipt, "Deferral lookup differs")
            send(saved)
            retry = receive().split()
            require(retry == frame, "Deferral retry payload changed")
            api.authorize(request)
            again = api.publish(request)
            require(again["receipt"] == receipt and again["head"] == published["head"], "Deferral retry published again")
            send(saved)
            expect("LOOKUP_DEFER " + operation)
            require(api.lookup(operation)["receipt"] == receipt, "Deferral changed after retry")
            send(saved)
            expect("READ_INBOX")
            after = api.inbox()
            require(after == items, "The invitation changed during the deferral")
            send(f"RES INBOX 1 {item['operation']} {terms} {token(item['body'])}")
            outcome = "deferred"
    else:
        rule, deferral = view["rule"], view["deferral"]
        require(rule is not None and deferral is not None, "Generation 6 lacks the deferral")
        expect("READ_RULE")
        send(f"RES RULE {rule['rule_version']} {rule['rule_sha256']} {rule['operation']}")
        expect("LOOKUP_DEFER " + deferral["operation"])
        lookup = api.lookup(deferral["operation"])
        require(lookup["status"] == "ready" and lookup["receipt"] == deferral, "Deferral recall differs")
        send(f"RES DEFERRED 6 {deferral['operation']} {view['head_sha256']}")
        expect("READ_INBOX")
        items = api.inbox()
        require(len(items) == 1, "Expected the unanswered invitation")
        item = items[0]
        require(item["operation"] == deferral["invitation"] and item["decision"] == "unanswered"
                and terms_of(rule["contact"], item["operation"], item["body"]) == deferral["terms_sha256"],
                "Recalled invitation differs from the saved deferral")
        send(f"RES INBOX 1 {item['operation']} {deferral['terms_sha256']} {token(item['body'])}")
        expect("READ_INDEX " + view["activity"]["operation"])
        require(open_state() == view, "Private state changed during recall")
        send(index_frame(view))
        expect("LOOKUP_PLAN " + view["plan"]["operation"])
        plan_lookup = api.lookup(view["plan"]["operation"])
        require(plan_lookup["status"] == "ready" and plan_lookup["receipt"] == view["plan"], "Plan lookup differs")
        send(reading.plan_frame(view["plan"]))
        expect("LOOKUP_NOTE " + view["note"]["operation"])
        note_lookup = api.lookup(view["note"]["operation"])
        require(note_lookup["status"] == "ready" and note_lookup["receipt"] == view["note"], "Note lookup differs")
        send(reading.note_frame(view["note"]))
        outcome = "recalled"

    require(line("G4 DONE ").split() == ["G4", "DONE", outcome, guest.boot], "B did not finish its visit")
    return outcome
