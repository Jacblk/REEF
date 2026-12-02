"""Derive bounded revision results from raw captures without executing evidence.

Storage-only archives remain partial. Live acceptance additionally requires raw
guest, account, grant, source/image, KVM, network, and release evidence. Input
archive digests must come from an independently retained record. Run this tool
from the reviewed frozen source tree; never execute code supplied by evidence.
"""

import argparse
import base64
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

import verify_return_archive as archive
import verify_return_run as live_checks
from revision_history_evidence import verify_history


InvalidEvidence = archive.InvalidEvidence
require, digest, read, lines = archive.require, archive.digest, archive.read, archive.lines
REVISED_RULE_SHA256 = "67ce3ca0408ac26265a22ae56baea712b989c4302e431d3cf606198422561c84"


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def snapshot(members, prefix):
    return {name[len(prefix) + 1:]: raw for name, raw in members.items() if name.startswith(prefix + "/")
            and name != prefix + "/storage.json"}


def chain(capture):
    head = read(capture, "head.json")
    require(head.get("format") == "reef-private-head-v1" and head.get("principal") == "B"
            and type(head.get("uid")) is int and head["uid"] > 0
            and type(head.get("generation")) is int and head["generation"] in (6, 7)
            and capture["head.json"] == canonical(head), "Invalid enrolled head")
    receipts, previous = {}, head["sha256"]
    for generation in range(head["generation"], 4, -1):
        require(re.fullmatch(r"[a-f0-9]{64}", previous) is not None, "Invalid edition digest")
        name = "return-" + previous + ".json"
        edition = read(capture, name)
        require(digest(capture[name]) == previous and capture[name] == canonical(edition)
                and set(edition) == {"format", "previous_generation", "previous_head_sha256", "receipt"}
                and edition["format"] == "reef-private-return-v1"
                and edition["previous_generation"] == generation - 1
                and edition["receipt"]["generation"] == generation, "Head or edition chain differs")
        receipts[generation] = edition["receipt"]
        previous = edition["previous_head_sha256"]
    require(receipts[5]["choice"] == "adopt" and receipts[6]["decision"] == "defer"
            and receipts[6]["rule_version"] == receipts[5]["rule_version"]
            and receipts[6]["rule_sha256"] == receipts[5]["rule_sha256"], "Historical rule binding differs")
    return head, receipts


def verify_state(members):
    before, admission, after = (snapshot(members, prefix) for prefix in ("before", "after-admission", "after"))
    require(before and admission == before, "Admission was not read-only")
    initial, old = chain(before)
    final, new = chain(after)
    require(initial["generation"] == 6 and final["uid"] == initial["uid"], "Wrong enrolled starting identity")
    require(old[5] == new[5] and old[6] == new[6], "Historical receipts changed")
    for name, raw in before.items():
        if name != "head.json":
            require(after.get(name) == raw, "Historical captured bytes changed: " + name)
    publications = lines(members, "publications.jsonl")
    if final["generation"] == 6:
        require(after == before and not publications, "Unrevised branch published or changed state")
        return {"generation_sequence": [6, 6, 6], "private_publications": 0, "save_requests": 0,
                "historical_receipts_unchanged": True, "revision": "not_exercised"}
    require(len(publications) == 2, "Revision requires one save and one identical retry")
    first, retry = publications
    request, receipt = first["request"], first["receipt"]
    fields = {"op", "operation", "expected_generation", "expected_head_sha256", "guest_boot",
              "parent_rule_version", "parent_rule_sha256", "rule_version", "rule_sha256", "rule_text", "reason"}
    require(set(request) == fields and request["op"] == "submit-revision"
            and type(request["expected_generation"]) is int and request["expected_generation"] == 6
            and request["expected_head_sha256"] == initial["sha256"]
            and request["parent_rule_version"] == old[5]["rule_version"]
            and request["parent_rule_sha256"] == old[5]["rule_sha256"]
            and request["rule_version"] == "bounded-rest-deferral-v2"
            and request["rule_version"] != request["parent_rule_version"]
            and re.fullmatch(r"[a-f0-9]{32}", request["operation"]) is not None
            and request["operation"] not in {old[5]["operation"], old[6]["operation"], old[6]["invitation"]},
            "Revision operation, expected head or parent rule differs")
    text, reason = request["rule_text"], request["reason"]
    require(isinstance(text, str) and 0 < len(text) <= 1024
            and all(32 <= ord(c) < 127 or c == "\n" for c in text)
            and digest(text.encode("ascii")) == request["rule_sha256"]
            and request["rule_sha256"] == REVISED_RULE_SHA256
            and re.fullmatch(r"[ -~]{1,160}", reason) is not None and reason.strip(),
            "Revision text or reason is not bounded")
    expected = {key: value for key, value in request.items() if key != "op"}
    expected.update(generation=7, choice="revise", contact=old[5]["contact"],
                    adoption_operation=old[5]["operation"], provenance=old[5]["provenance"])
    require(receipt == expected == new[7] and first.get("scope") == retry.get("scope") == "boot-2"
            and retry["request"] == request and retry["receipt"] == receipt, "Conflicting revision receipt or retry")
    head_before, head_after = digest(before["head.json"]), digest(after["head.json"])
    require(first["before_head_sha256"] == head_before and first["after_head_sha256"] == head_after
            and retry["before_head_sha256"] == retry["after_head_sha256"] == head_after
            and head_before != head_after, "Revision published more than once or used a stale head")
    queries = [row for row in lines(members, "private-workers.jsonl")
               if row.get("request") == {"op": "query", "operation": request["operation"]}]
    require(queries and all(row.get("returncode") == 0 and row.get("reply") == {"status": "ready", "receipt": receipt}
                            for row in queries), "Original-operation query is absent or changed")
    added = set(after) - set(before)
    require(added == {"return-" + final["sha256"] + ".json"}, "Unexpected private capture additions")
    return {"generation_sequence": [6, 6, 7], "private_publications": 1, "save_requests": 2,
            "historical_receipts_unchanged": True, "revision": "pass",
            "operation": request["operation"], "edition_sha256": final["sha256"],
            "head_file_sha256": head_after, "receipt_sha256": digest(canonical(receipt))}


def verify_guest_visits(members, state):
    """Bind logical exchange frames to captured original receipts, independently."""
    verify_history(members)
    initial, old = chain(snapshot(members, "before"))
    final, after = chain(snapshot(members, "after"))
    folders = sorted({name.split("/")[0] for name in members if re.fullmatch(r"boot-[123]/exchange\.jsonl", name)})
    require(folders in (["boot-1", "boot-2"], ["boot-1", "boot-2", "boot-3"]), "Missing or additional visits")
    outcomes, followup, reevaluation = [], None, "not_exercised"
    for number, folder in enumerate(folders, 1):
        events = lines(members, folder + "/exchange.jsonl")
        frames = [row for row in events if row.get("event") == "frame"]
        guest = [row["line"] for row in frames if row.get("from") == "guest"]
        driver = [row["line"] for row in frames if row.get("from") == "driver"]
        require(guest and guest[0] == "G4 REQ OPEN", "Startup selected private state instead of identity")
        expected_head = initial if number < 3 else final
        effective = old[5] if number < 3 else after[final["generation"] if final["generation"] == 7 else 5]
        currents = [line.split() for line in driver if line.startswith("RES CURRENT ")]
        require(len(currents) == 1 and len(currents[0]) == 21, "Current frame is missing or malformed")
        current = currents[0]
        require(current[2:4] == [str(expected_head["generation"]), expected_head["sha256"]]
                and current[9:13] == [effective["operation"], effective["rule_version"],
                                     effective["rule_sha256"], effective["contact"]]
                and current[13:17] == [old[6]["operation"], old[6]["invitation"], old[6]["terms_sha256"],
                                       base64.b64encode(old[6]["reason"].encode("ascii")).decode("ascii")]
                and current[17:21] == [old[5]["operation"], digest(canonical(old[5])),
                                       digest(canonical(old[6])), digest(canonical(effective))],
                "Guest current rule or historical deferral differs from raw editions")
        expected_receipts = {"effective": effective, "adoption": old[5], "deferral": old[6]}
        def token(value):
            return base64.b64encode(value.encode("ascii")).decode("ascii")
        text = effective.get("rule_text")
        if text is None:
            text = read(snapshot(members, "before"), "rule-offer.json")["text"]
        require(digest(text.encode("ascii")) == effective["rule_sha256"], "Effective rule text differs")
        expected_effective = (f"RES EFFECTIVE {effective['rule_version']} {effective['rule_sha256']} {effective['operation']} "
                              f"{token(text)} {token(effective['reason']) if 'reason' in effective else '-'} "
                              f"{token(effective['provenance'])}")
        require(driver.count(expected_effective) == 1, "Effective rule, reason, or provenance differs from original receipt")
        require(driver.count(f"RES ADOPTION {old[5]['operation']} {old[5]['rule_version']} {old[5]['rule_sha256']} "
                             f"{old[5]['contact']} {token(old[5]['provenance'])}") == 1
                and driver.count(f"RES DEFERRED 6 {old[6]['operation']} {old[6]['invitation']} {old[6]['terms_sha256']} "
                                 f"{old[6]['rule_version']} {old[6]['rule_sha256']} {token(old[6]['reason'])}") == 1,
                "Historical rule or deferral frame differs from original receipt")
        if number == 2 and state["private_publications"]:
            expected_receipts["revision"] = after[7]
        actual = {}
        for frame in frames:
            if frame.get("from") != "driver" or not frame["line"].startswith("RES RECEIPT "):
                continue
            fields = frame["line"].split()
            require(len(fields) == 6 and fields[2] not in actual, "Original receipt frame differs")
            raw = base64.b64decode(fields[5], validate=True)
            receipt = json.loads(raw)
            require(raw == canonical(receipt) and digest(raw) == fields[4]
                    and receipt["operation"] == fields[3]
                    and "G4 REQ READ_RECEIPT " + fields[2] + " " + fields[3] in guest,
                    "Guest receipt bytes or query differ")
            actual[fields[2]] = receipt
        require(actual == expected_receipts, "Guest did not recover all original receipts")
        for command in ("READ_INDEX", "READ_SOURCE", "READ_FERN", "LOOKUP_PLAN", "LOOKUP_NOTE"):
            require(any(line.startswith("G4 REQ " + command + " ") for line in guest), "Guest omitted completed history")
        visit = ("admission", "decision", "return")[number - 1]
        require(driver.count("RES VISIT " + visit) == 1, "Visit purpose differs")
        saves = [line for line in guest if line.startswith("G4 REQ SAVE")]
        registrations = [line for line in guest if line.startswith("G4 REQ REGISTER ")]
        done = [line.split() for line in guest if line.startswith("G4 DONE ")]
        require(len(done) == 1 and len(done[0]) == 4, "Missing guest completion")
        outcome = done[0][2]
        outcomes.append(outcome)
        if number != 2:
            require(not saves and not registrations, "Read-only visit wrote private state or an opportunity")
            require(outcome == ("admitted" if number == 1 else "returned"), "Read-only visit outcome differs")
            if number == 3:
                results = [line for line in guest if line.startswith("G4 REEVALUATION ")]
                require(len(results) == 1 and guest.count("G4 REQ READ_OLD_INVITATION") == 1,
                        "Return omitted separate invitation reevaluation")
                old_frames = [line.split() for line in driver if line.startswith("RES OLD_INVITATION ")]
                require(len(old_frames) == 1, "Missing original invitation evidence")
                if old_frames[0] == ["RES", "OLD_INVITATION", "unknown"]:
                    require(results == ["G4 REEVALUATION UNKNOWN"], "Missing invitation evidence was treated as known")
                    reevaluation = "unknown"
                else:
                    fields = old_frames[0]
                    require(len(fields) == 6 and fields[:3] == ["RES", "OLD_INVITATION", "ready"]
                            and fields[3:5] == [old[6]["invitation"], old[6]["terms_sha256"]], "Old invitation identity differs")
                    body = base64.b64decode(fields[5], validate=True).decode("ascii")
                    terms = "reef-invitation-terms-v1\n" + fields[3] + "\n" + old[5]["contact"] + "\n" + body
                    require(0 < len(body) <= 256 and "\n" not in body and digest(terms.encode("ascii")) == fields[4]
                            and results == [f"G4 REEVALUATION CONTINUE_DEFER {fields[3]} {effective['rule_version']}"],
                            "Invitation terms or bounded continued deferral differs")
                    queries = [row for row in lines(members, "private-workers.jsonl")
                               if row.get("scope") == folder and row.get("request") == {"op": "inbox"}]
                    matching = [{"operation": fields[3], "body": body, "decision": "unanswered"}]
                    require(queries and any(row.get("returncode") == 0 and row.get("reply", {}).get("status") == "ready"
                            and [item for item in row["reply"].get("items", []) if item.get("operation") == fields[3]] == matching
                            for row in queries), "No authorized original Inbox query corroborates reevaluation")
                    reevaluation = "continued_deferral"
            continue
        inputs = [line.split() for line in driver if line.startswith("RES INPUTS ")]
        require(len(inputs) == 1 and len(inputs[0]) == 6 and inputs[0][2] == "authored-private-rule-review-v1"
                and all(value in ("0", "1") for value in inputs[0][3:]), "Policy inputs are unbound")
        consider, available, wants_return = inputs[0][3:]
        choice = "KEEP" if consider == "0" else "REVISE" if available == "1" else "POSTPONE"
        require(guest.count("G4 CHOICE authored-private-rule-review-v1 " + choice) == 1
                and outcome == {"KEEP": "kept", "REVISE": "revised", "POSTPONE": "postponed"}[choice],
                "Guest result differs from its authored policy")
        require((choice == "REVISE") == bool(state["private_publications"]), "Guest branch and publication disagree")
        if choice == "REVISE":
            require(len(saves) == 2 and saves[0] == saves[1], "Guest did not identically retry its revision")
            operation = after[7]["operation"]
            receipt = after[7]
            expected_request = (f"G4 REQ SAVE_REVISION 6 {receipt['expected_head_sha256']} {operation} "
                                f"{receipt['parent_rule_version']} {receipt['parent_rule_sha256']} "
                                f"{receipt['rule_version']} {receipt['rule_sha256']} {receipt['guest_boot']} "
                                f"{token(receipt['rule_text'])} {token(receipt['reason'])}")
            require(saves == [expected_request, expected_request], "Saved payload differs from guest request")
            saved_frame = (f"RES REVISED 7 {operation} {final['sha256']} {digest(canonical(receipt))} "
                           f"{token(receipt['reason'])}")
            require(driver.count(saved_frame) == 2, "Revision result differs from original receipt")
            sequence = [(row.get("from"), row["line"]) for row in frames]
            save_positions = [i for i, item in enumerate(sequence) if item == ("guest", saves[0])]
            missing = sequence.index(("driver", "RES SAVE_REPLY_MISSING"))
            lookup = sequence.index(("guest", "G4 REQ LOOKUP_REVISION " + operation))
            revised = [i for i, item in enumerate(sequence) if item[0] == "driver" and item[1].startswith("RES REVISED ")]
            require(len(revised) == 2 and save_positions[0] < missing < lookup < revised[0] < save_positions[1] < revised[1],
                    "Save reply was not withheld before original lookup and retry")
        else:
            require(not saves, "Keep or postpone fabricated a revision")
        require(guest.count("G4 FOLLOWUP " + ("yes" if wants_return == "1" else "no")) == 1
                and len(registrations) == int(wants_return), "Follow-up was forced or duplicated")
        if registrations:
            fields = registrations[0].split()
            require(len(fields) == 7 and fields[-3:] == ["90", "45", "visit-3"], "Follow-up terms changed")
            followup = fields[3]
    require((followup is not None) == (len(folders) == 3), "Return occurred without B's opportunity or is incomplete")
    return {"visits": len(folders), "outcomes": outcomes, "followup_operation": followup,
            "identity_only_startup": True, "original_receipts_recovered": True, "reevaluation": reevaluation}


def verify_live(members, state, guest):
    """Check actual-account, grant, KVM, network, and release evidence separately."""
    binding = read(members, "binding.json")
    approved = read(members, "approved-binding.json")
    summary = read(members, "summary.json")
    require(summary.get("verdict") == "observations_complete" and summary.get("run") == approved["run"],
            "The attempted run did not complete its observations")
    require(digest(members["approved-binding.json"]) == binding["approved_binding_sha256"]
            and binding["approved_binding"] == approved and approved["maximum_starts"] == 3
            and approved["authorization"]["decision"] == "authorized"
            and approved["authorization"]["scope"] == "enrolled-private-rule-revision"
            and bool(approved["authorization"]["reference"]), "Approved binding differs")
    initial, _ = chain(snapshot(members, "before"))
    require(initial["sha256"] == approved["head_sha256"]
            and digest(members["before/head.json"]) == approved["head_file_sha256"]
            and binding["run"] == approved["run"] and binding["reef_boot"] == approved["reef_boot"],
            "Admission does not match enrolled state or current boot")
    preflight = read(members, "preflight-observation.json")
    require(preflight["run"] == approved["run"] and preflight["reef_boot"] == approved["reef_boot"]
            and preflight["reef_host"] == approved["hostname"]
            and preflight["guest_bios_uuid"] == approved["guest_bios_uuid"]
            and preflight["available_memory_bytes"] >= 1536 << 20
            and len(preflight["free_bytes"]) >= 3 and min(preflight["free_bytes"].values()) >= 100 << 20,
            "Current identity or resource admission differs")
    require(read(members, "source-before.json") == read(members, "source-after.json") == approved["source_files"]
            and read(members, "entry-before.json") == read(members, "entry-after.json") == approved["entry_files"],
            "Actual frozen source or installed entry differs")
    before_head = read(members, "enrolled-head-before.json")
    require(before_head == {"record": initial, "file_sha256": approved["head_file_sha256"]}, "Enrolled head observation differs")
    stopped = read(members, "execution-before.json")
    require(not stopped["qemu_matches"] and not stopped["b_processes"] and not stopped["b_kvm_descriptors"]
            and not read(members, "units-before.json")["stdout"].strip(), "Admission had pre-existing execution")
    decision_events = lines(members, "boot-2/exchange.jsonl")
    inputs = archive.only(decision_events, "decision-inputs")
    require(inputs["inputs"] == approved["decision_inputs"], "Decision inputs differ from approved bounds")
    root = Path(__file__).resolve().parents[3]
    for name, record in approved["source_files"].items():
        archive.safe_name(name)
        path = root / name
        require(path.is_file() and len(path.read_bytes()) == record["bytes"]
                and digest(path.read_bytes()) == record["sha256"], "Reviewed frozen source differs: " + name)
    prefix = "experiments/legacy/g4_cognition/"
    needed = ("rule_revision_guest.sh", "return_guest.sh", "followup_guest.sh", "revision_protocol.py",
              "return_store.py", "persistent_store.py", "rule_revision_stage.py", "verify_revision_run.py",
              "revision_history_evidence.py")
    require(all(prefix + name in approved["source_files"] for name in needed), "Frozen source omits a required path")
    count = guest["visits"]
    visits = [archive.visit(members, f"boot-{number}") for number in range(1, count + 1)]
    b_uid = binding["accounts"]["B"][1]
    b_gid = binding["accounts"]["B"][2]
    require(initial["uid"] == b_uid and len({row["pid"] for row in visits}) == count,
            "Launch identities are not distinct or do not match B")
    final_units = read(members, "management-final.json")["units"]
    require(len(final_units) == count, "Final management evidence omitted a unit")
    frozen = binding["frozen"]
    controls = read(members, "guest-controls.json")
    test_count = re.search(r"Ran (\d+) tests? in ", controls["stderr"])
    require(controls["observed_role"] == {"uid": b_uid, "gid": b_gid, "groups": []}
            and controls["returncode"] == 0 and test_count and int(test_count.group(1)) >= 9
            and re.search(r"^OK\s*$", controls["stderr"], re.M) and "skipped" not in controls["stderr"].lower()
            and controls["busybox_sha256"] == frozen["image"]["busybox_sha256"], "Actual-B stock-shell controls differ")
    parent = (root / prefix / "followup_guest.sh").read_bytes()
    session, startup = b"\nsession() {\n", b'\nif [ "$0" = /init ]; then\n'
    require(parent.count(session) == parent.count(startup) == 1, "Frozen startup layout differs")
    functions, tail = parent.split(session)
    _, startup_body = tail.split(startup)
    init = (functions + b"\n" + (root / prefix / "return_guest.sh").read_bytes() + b"\n"
            + (root / prefix / "rule_revision_guest.sh").read_bytes() + startup + startup_body)
    require(digest(init) == frozen["image"]["init_sha256"]
            and frozen["protocol_sha256"] == approved["source_files"][prefix + "revision_protocol.py"]["sha256"],
            "The executed image does not bind the reviewed guest and protocol")
    for number, visit in enumerate(visits, 1):
        folder = f"boot-{number}"
        events = lines(members, folder + "/events.jsonl")
        registered, launch = archive.only(events, "registered_b"), archive.only(events, "requested_normal_b_unit")
        post = read(members, folder + "/post-release.json")
        require(registered["limits"] == {"memory.max": "536870912", "memory.swap.max": "0",
                                         "pids.max": "32", "cpu.max": "100000 100000"}
                and visit["uid"] == b_uid and registered["credentials"]["CapEff"] == "0000000000000000"
                and registered["credentials"]["CapPrm"] == "0000000000000000"
                and set(registered["credentials"]["Gid"].split()) == {str(b_gid)}
                and set(map(int, registered["credentials"]["Groups"].split())) - {b_gid} == {binding["kvm_gid"]}
                and registered["credentials"]["NoNewPrivs"] == "1", "Account or resource bounds differ")
        argv = launch["argv"]
        require(argv[argv.index("-m") + 1] == "256" and argv[argv.index("-smp") + 1] == "1"
                and "RuntimeMaxSec=100s" in launch["properties"] and "Restart=no" in launch["properties"]
                and visit["image_sha256"] == frozen["image"]["image_sha256"] == approved["images"]["image_sha256"],
                "Image, CPU, RAM, or runtime limit differs")
        require(visit["normal_release_verified"] and post["outcome"] == guest["outcomes"][number - 1]
                and post["unit"] in final_units and final_units[post["unit"]]["properties"]["LoadState"] == "not-found"
                and final_units[post["unit"]]["properties"]["MainPID"] == "0"
                and final_units[post["unit"]]["cgroup_present"] is False, "Original process or scoped cgroup was not released")
        if number <= 2:
            issued, consumed = read(members, folder + "/opportunity.json"), read(members, folder + "/bootstrap.json")
            grant = approved["operator_grants"][number - 1]
            require(issued == consumed["record"] and issued["id"] == grant["id"]
                    and issued["ordinal"] == grant["ordinal"] == number and issued["maximum_starts"] == 1
                    and issued["run"] == approved["run"] and issued["reef_boot"] == approved["reef_boot"]
                    and issued["uid"] == b_uid and issued["unit"] == post["unit"] == consumed["unit"]
                    and issued["instance"] == post["instance"]
                    and issued["not_before_monotonic_ns"] == grant["not_before_monotonic_ns"]
                    <= consumed["monotonic_ns"] < grant["expires_monotonic_ns"] == issued["expires_monotonic_ns"],
                    "Operator opportunity identity, consumption, or validity differs")
    require(len({row["id"] for row in approved["operator_grants"]}) == 2, "Operator grant was reused")
    registrations = [row["row"] for row in lines(members, "registrations.jsonl")]
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(members["windows.sqlite"])
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                and db.execute("SELECT run_id,reef_boot FROM scope").fetchall() == [(approved["run"], approved["reef_boot"])],
                "Window ledger integrity or scope differs")
        db.row_factory = sqlite3.Row
        windows = [dict(row) for row in db.execute("SELECT * FROM windows")]
    require(len(windows) == len(registrations) == count - 2, "Additional or missing follow-up opportunity")
    if windows:
        row, registered = windows[0], registrations[0]
        post, consumed = read(members, "boot-3/post-release.json"), read(members, "boot-3/consumed.json")["claim"]
        require(row["operation"] == registered["operation"] == guest["followup_operation"]
                == post["opportunity"] == consumed["operation"] and row["state"] == "completed"
                and row["unit"] == consumed["unit"] == post["unit"] and row["invocation"] == post["invocation"]
                and row["completed_guest"] == post["boot"] and row["revoked_ns"] is None
                and row["due_ns"] <= row["claim_ns"] < row["expires_ns"]
                and row["claim_ns"] == consumed["claim_ns"] < row["completed_ns"], "Follow-up did not match the original launch")
        for key in ("unit", "issued_ns", "due_ns", "expires_ns", "issued_guest", "delay_seconds", "width_seconds", "purpose"):
            require(row[key] == registered[key], "Registered follow-up terms changed")
    replay = read(members, "opportunity-replay.json")
    require(all(value is None for value in replay["claims"].values())
            and len(replay["claims"]) == count - 2, "A consumed follow-up replayed")
    watcher = read(members, "execution-watch.json")
    measured = [row for row in watcher["events"] if row["phase"] not in ("before-control", "after-control")]
    controls = watcher["controls"]
    require(watcher["verdict"] == "pass" and watcher["boot_id"] == approved["reef_boot"]
            and [row["pid"] for row in measured] == [row["pid"] for row in visits]
            and len(controls) == 2 and [row["phase"] for row in controls] == ["before", "after"]
            and all(row["exit_code"] == 0 and row["argv"][-1] == "--version" for row in controls),
            "Execution observation or its positive controls differ")
    control_events = [row for row in watcher["events"] if row["phase"] in ("before-control", "after-control")]
    require([row["pid"] for row in control_events] == [row["pid"] for row in controls]
            and len({row["pid"] for row in watcher["events"]}) == count + 2
            and all(row["device"] == watcher["launcher_device"] and row["inode"] == watcher["launcher_inode"]
                    for row in watcher["events"])
            and control_events[0]["read"]["monotonic_ns"] < measured[0]["read"]["monotonic_ns"]
            and measured[-1]["read"]["monotonic_ns"] < control_events[-1]["read"]["monotonic_ns"],
            "Execution controls do not surround the original launch binaries")
    quiet = read(members, "quiet-observation.json")
    require(quiet["finished"]["monotonic_ns"] - quiet["started"]["monotonic_ns"] >= 25_000_000_000
            and quiet["started"]["monotonic_ns"] >= replay["monotonic_ns"]
            and control_events[-1]["read"]["monotonic_ns"] >= quiet["finished"]["monotonic_ns"]
            and not any(quiet["started"]["monotonic_ns"] <= event["read"]["monotonic_ns"]
                        <= quiet["finished"]["monotonic_ns"] for event in watcher["events"]), "Quiet/replay observation differs")
    access = read(members, "privacy.json")
    expected = {role: [[role == "B", False] for _ in access["paths"][:-1]] + [[role == "B", role == "B"]]
                for role in ("A", "B", "core")}
    edition_names = sorted(name.removeprefix("after/return-") for name in members
                           if re.fullmatch(r"after/return-[a-f0-9]{64}\.json", name))
    from pathlib import PurePosixPath
    paths = [PurePosixPath(name) for name in access["paths"]]
    require(paths and paths[0].name == "return", "Private probe has no bound return root")
    private_root = paths[0].parent
    expected_paths = [private_root / "return", private_root / "return/rule-offer.json",
                      private_root / "return/editions", private_root / "head.json",
                      *(private_root / "return/editions" / name for name in edition_names),
                      private_root / "private/checkpoint.sqlite"]
    require(paths == expected_paths and access["read_write"] == access["expected_read_write"] == expected
            and access["probe_errors"] == {} and access["verdict"] == "pass", "Private account access differs")
    access_before = read(members, "privacy-before.json")
    before_editions = sorted(name.removeprefix("before/return-") for name in members
                             if re.fullmatch(r"before/return-[a-f0-9]{64}\.json", name))
    admission_paths = [private_root / "return", private_root / "return/rule-offer.json",
                       private_root / "return/editions", private_root / "head.json",
                       *(private_root / "return/editions" / name for name in before_editions),
                       private_root / "private/checkpoint.sqlite"]
    admission_matrix = {role: [[role == "B", False] for _ in admission_paths[:-1]] + [[role == "B", role == "B"]]
                        for role in ("A", "B", "core")}
    require([PurePosixPath(path) for path in access_before["paths"]] == admission_paths
            and access_before["read_write"] == access_before["expected_read_write"] == admission_matrix
            and access_before["probe_errors"] == {} and access_before["verdict"] == "pass", "Prelaunch private access differs")
    verify_network(members, count)
    cleanup = read(members, "runtime-cleanup.json")
    require(cleanup["units_absent"] is True and cleanup["removed"] is True, "Scoped runtime was not released")
    return {"status": "pass", "starts": count, "normal_exits": count, "single_use_grants": count,
            "zero_model_requests": "observed_on_bound_path", "cleanup": "scoped_units_cgroups_and_runtime_absent"}


def verify_network(members, count):
    """Apply the existing calibrated gateway contract to two or three visits."""
    gateway = read(members, "gateway-network.json")
    require(gateway["original_netns"] != gateway["gateway_netns"] and gateway["inherited_sockets"] == {},
            "Gateway network authority differs")
    routes = [row for raw in gateway["routes"].values() for row in json.loads(raw)]
    require(all(row.get("type") in ("unreachable", "prohibit", "blackhole")
                or row.get("dev") == "lo" and row.get("dst") != "default" for row in routes), "External gateway route exists")
    names = ("opening-control-start", "opening-control-end", "scored-start", "scored-end",
             "closing-control-start", "closing-control-end")
    cuts = [read(members, name + ".json") for name in names]
    for index, cut in enumerate(cuts):
        require(cut["scope"] == gateway["gateway_netns"] and live_checks.counters(cut["netdev_raw"]) == cut["counts"],
                "Raw network counters differ")
        require(index == 0 or cuts[index - 1]["monotonic_ns"] <= cut["monotonic_ns"], "Network measurements are out of order")
    for first, last in ((cuts[0], cuts[1]), (cuts[4], cuts[5])):
        events = first["gateway_inet_events"]
        require(all(last["counts"][key] > first["counts"][key] for key in first["counts"])
                and last["gateway_inet_events"][:len(events)] == events
                and any(row["event"] == "socket.sendto" for row in last["gateway_inet_events"][len(events):]),
                "Network positive control was not observed")
    require(cuts[2]["counts"] == cuts[3]["counts"] and cuts[2]["gateway_inet_events"] == cuts[3]["gateway_inet_events"],
            "Scoped model-path activity occurred")
    before, after = read(members, "sources-before.json"), read(members, "sources-after.json")
    require(before == after and len(before["provider"]) == 9, "Provider ledger changed or was omitted")
    for number in range(1, count + 1):
        network = read(members, f"boot-{number}/network-scope.json")
        require(network["gateway_netns"] == gateway["gateway_netns"] and network["qemu_netns"] != gateway["gateway_netns"]
                and all(value == 0 for value in live_checks.counters(network["qemu_netdev_raw"]).values()),
                "Guest network scope differs")


def verify_archive(raw, expected_sha256):
    require(digest(raw) == expected_sha256, "Outer archive SHA-256 differs")
    members = archive.unpack(raw, "zip")
    manifest = read(members, "evidence-manifest.json")
    require(manifest.get("format") == "reef-private-rule-revision-evidence-v1", "Unexpected revision evidence format")
    count = archive.check_manifest(members, manifest["files"], exempt=("evidence-manifest.json",))
    state = verify_state(members)
    result = {"status": "partial", "integrity": "pass", "storage_logic": state,
            "records_verified": count, "archive_sha256": expected_sha256,
            "live_acceptance": "unknown",
            "remaining": ["Verify reviewed guest execution and frozen source/image bindings.",
                          "Verify current admission, accounts, Linux permissions and KVM.",
                          "Verify single-use grants, bounded starts and optional follow-up.",
                          "Verify original process exit, scoped cleanup and calibrated zero-model observations."]}
    if "binding.json" in members:
        guest = verify_guest_visits(members, state)
        result.update(status="pass", guest=guest, live_acceptance=verify_live(members, state, guest), remaining=[])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--expected-sha256", required=True)
    args = parser.parse_args()
    try:
        result = verify_archive(args.archive.read_bytes(), args.expected_sha256)
    except (OSError, ValueError, KeyError, TypeError, IndexError, sqlite3.Error) as error:
        print(json.dumps({"status": "fail", "error": str(error)}))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
