"""Audit stopped-period coordinator replacement from a sealed capture."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from uuid import UUID, uuid5

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"

import verification.task_lifecycle.verify_opportunity_proof as opportunity
from verification.task_lifecycle.verify_connector_loss import packet
from verification.task_lifecycle.verify_task_proof import InvalidProof, _path, _rows, _sealed, canonical, decoded, digest, load, require


def read(root, name):
    return load(_path(root, name))


def ordered(values, message):
    require(all(type(value) is int and value > 0 for value in values)
            and values == sorted(values), message)


def process_history(record, checkpoint, boot, native):
    observer, old, new = (record[key] for key in ("observer", "receiver", "successor"))
    kill = record["kill"]
    require(record["format"] == "reef-opportunity-coordinator-handoff-v1"
            and len({(p["pid"], p["process_start"]) for p in (observer, old, new)}) == 3
            and observer["pid"] not in (old["pid"], new["pid"])
            and all(type(p["pid"]) is int and p["pid"] > 0
                    and type(p["process_start"]) is str and p["process_start"].isdecimal()
                    and p["reef_boot"] == boot for p in (observer, old, new)),
            "Observer, receiver and successor process identities differ from the bound handoff")
    observations = [p["outer_boot_observation"] for p in (observer, old, new)]
    if observations[0]["kind"] == "windows-boot-filetime":
        require(not native and all(p["kind"] == "windows-boot-filetime" for p in observations)
                and max(p["boot_filetime"] for p in observations) - min(p["boot_filetime"] for p in observations)
                <= 20_000_000, "Local Windows boot identity changed")
        exit_code = 1
    else:
        require(all(p == {"kind": "linux-proc-boot-id", "value": boot} for p in observations),
                "Original Linux boot is unconfirmed")
        exit_code = -9
    require(kill["pid"] == old["pid"] and kill["process_start"] == old["process_start"]
            and type(kill["returncode"]) is int and kill["returncode"] == exit_code
            and type(record["successor_returncode"]) is int and record["successor_returncode"] == 0,
            "Missing external termination or normal successor exit")
    ordered([observer["monotonic_ns"], old["monotonic_ns"], record["checked_ns"],
             kill["requested_ns"], kill["exited_ns"], new["monotonic_ns"],
             record["dispatch_released_ns"], record["completed_ns"]], "Coordinator handoff order differs")
    require(record["checkpoint"] == checkpoint, "Pre-claim checkpoint differs from original receipt")


def stored_events(root, case, policy, receipt):
    binding, = _rows(root, "opportunities.sqlite", "SELECT slot,policy FROM binding")
    require(binding["slot"] == 1 and binding["policy"] == canonical(policy).decode(),
            "Original policy bytes differ")
    rows = _rows(root, "opportunities.sqlite", "SELECT kind,value FROM events ORDER BY rowid")
    kinds = ["adoption", "queue"]
    if case == "valid":
        kinds += ["claim", "launch", "completion"]
    elif case == "revoked":
        kinds.append("revocation")
    require([row["kind"] for row in rows] == kinds, "Original ledger contains missing or extra wake effects")
    events = {row["kind"]: decoded(row["value"]) for row in rows}
    policy_hash = digest(policy)
    adoption, queue = events["adoption"], events["queue"]
    require(all(event["policy_sha256"] == policy_hash for event in events.values())
            and adoption["operation_id"] == policy["arm_operation"] and adoption["uid"] == policy["identities"]["B"]
            and queue["operation_id"] == receipt["operation_id"] == policy["request_operation"]
            and queue["receipt_id"] == receipt["receipt_id"] and queue["receipt_sha256"] == digest(receipt)
            and queue["queued_ns"] == receipt["queued_ns"] and policy["wake_enabled"] is True
            and type(policy["maximum_starts"]) is int and policy["maximum_starts"] == 1,
            "Policy adoption, receipt association or wake ceiling differs")
    ordered([policy["not_before_ns"], adoption["adopted_ns"], receipt["queued_ns"], queue["observed_ns"]],
            "Policy adoption or stopped delivery order differs")
    due_wall = receipt["queued_ns"] + policy["delay_seconds"] * 10**9
    end_wall = due_wall + policy["width_seconds"] * 10**9
    require(queue["due_monotonic_ns"] == queue["observed_monotonic_ns"] + due_wall - queue["observed_ns"]
            and queue["expires_monotonic_ns"] == queue["due_monotonic_ns"] + policy["width_seconds"] * 10**9,
            "Original wake window changed")
    if case == "valid":
        claim, launch, completion = (events[k] for k in ("claim", "launch", "completion"))
        require(claim["receipt_sha256"] == digest(receipt) and claim["receipt_id"] == receipt["receipt_id"]
                and launch["claim_operation"] == claim["operation_id"] == policy["claim_operation"]
                and launch["operation_id"] == completion["operation_id"] == claim["launch_id"] == policy["launch_operation"]
                and claim["unit"] == launch["unit"] == completion["unit"] and completion["normal_release"] is True
                and completion["process_absent"] is True and completion["guest_boot"] != adoption["guest_boot"],
                "Claim, launch, completion and second guest did not share one original operation")
        ordered([due_wall, claim["claimed_ns"], launch["reserved_ns"], completion["completed_ns"]],
                "Launch wall-clock order differs")
        ordered([queue["due_monotonic_ns"], claim["claimed_monotonic_ns"], launch["reserved_monotonic_ns"],
                 completion["completed_monotonic_ns"]], "Launch monotonic order differs")
        require(launch["reserved_ns"] < min(end_wall, policy["expires_ns"], queue["request_expires_ns"])
                and launch["reserved_monotonic_ns"] < queue["expires_monotonic_ns"], "Late launch")
    return events


def private_state(root, manifest, guest_boot=None):
    binding = read(root, "memory/binding.json")
    if guest_boot is not None:
        return opportunity._terminal_memory(root, manifest, {"guest_boot": guest_boot})[1]
    meta, = _rows(root, "memory/task.sqlite", "SELECT binding,version,head FROM meta")
    require(decoded(meta["binding"]) == binding and meta["version"] == 0
            and meta["head"] == digest({"format": "reef-task-ledger-v1", "binding": binding})
            and not _rows(root, "memory/task.sqlite", "SELECT version FROM events"),
            "Unexpected private decision in stopped guest")
    return []


def local_visit(root, number, manifest, guest_boot, coordinator, expected_state):
    prefix = f"visits/{number}/"
    start, released = (read(root, prefix + name + ".json") for name in ("start", "release"))
    require(all(start[k] == released[k] for k in ("pid", "process_start", "guest_boot", "coordinator_pid"))
            and type(start["pid"]) is int and start["pid"] > 0 and start["process_start"].isdecimal()
            and start["coordinator_pid"] == coordinator["pid"] and start["guest_boot"] == guest_boot
            and released["process_absent"] is True and released["returncode"] == 0
            and released["outcome"] == {"state": expected_state, "next_opportunity": None, "reason": None},
            "Local guest process or normal release differs")
    require(_path(root, prefix + "guest/guest.sh").read_bytes() ==
            _path(root, "source/experiments/task_lifecycle/task_guest.sh").read_bytes().replace(b"\r\n", b"\n"),
            "Local guest ran another shell script")
    inbound = _path(root, prefix + "connector-input.raw").read_bytes().decode("ascii").splitlines()
    serial = _path(root, prefix + "guest-serial.raw").read_bytes().decode("ascii").splitlines()
    _, nonce = inbound[0].split()
    require(opportunity._identifier(nonce), "Local guest lacks its fresh challenge")
    sent = [f"CHALLENGE {nonce}", f"BIND B {guest_boot} {manifest['scope']} {manifest['source_sha256']}"]
    received = [f"G4 READY {guest_boot} fixture", f"G4 CHALLENGE {nonce} {guest_boot}"]
    trace = opportunity.lines(root, prefix + "trace.jsonl")
    requests = [row for row in trace if row["event"] == "guest-request"]
    responses = [row for row in trace if row["event"] == "guest-response"]
    require(len(requests) == len(responses) == (4 if number == 1 else 7), "Local guest RPC count differs")
    calls = []
    for index, (req, res) in enumerate(zip(requests, responses), 1):
        correlation = f"{index:032x}"
        request, response = req["request"], res["response"]
        require(req["correlation_id"] == res["correlation_id"] == correlation
                and req["guest_boot"] == guest_boot and req["request_sha256"] == digest(request)
                and res["response_sha256"] == digest(response), "Local guest RPC identity differs")
        received.extend(packet(True, correlation, request))
        sent.extend(packet(False, correlation, response))
        received.append(f"G4 RECEIVED {correlation} {len(canonical(response))} {digest(response)}")
        calls.append({"request": request, "response": response})
    received += [f"G4 DONE {expected_state} {guest_boot} - -", f"G4 POWEROFF {guest_boot}"]
    sent.append(f"CLOSE {guest_boot}")
    require(inbound == sent and serial == received, "Saved local guest bytes differ from the complete RPC exchange")
    return start, released, calls


def verify_local(root, manifest, case, policy, events, receipt, handoff):
    valid = case == "valid"
    state = {"valid": "declined", "revoked": "policy_revoked", "expired": "policy_expired"}[case]
    binding = read(root, "memory/binding.json")
    manifest = {**manifest, "rule_sha256": binding["rule_ref"]["rule_sha256"],
                "expected_state": "declined", "fixture": binding["fixture"]}
    document = read(root, "independent-rule.json")
    opportunity.independent_rule(document, {**manifest, "rule_ref": binding["rule_ref"],
                                            "rule_document": document})
    require(binding["rule_ref"]["rule_version"] == "task-controller-decline-v1", "Unexpected local decision rule")
    require({p.name for p in (root / "visits").iterdir()} == ({"1", "2"} if valid else {"1"}),
            "Unexpected actual visits")
    first, released, calls = local_visit(root, 1, manifest, events["adoption"]["guest_boot"],
                                         handoff["receiver"], "resting")
    opportunity.policy_calls(root, manifest, calls, policy, events)
    ordered([first["ns"], events["adoption"]["adopted_ns"], released["ns"], receipt["queued_ns"]],
            "Original message was not received while B was stopped")
    interval = read(root, "offline-interval.json")
    require(interval["case"] == case, "Wrong offline control")
    ordered([handoff["kill"]["exited_ns"], interval["start_monotonic_ns"], interval["end_monotonic_ns"],
             handoff["successor"]["monotonic_ns"]], "Policy control was outside coordinator downtime")
    ordered([receipt["queued_ns"], interval["start_ns"], interval["end_ns"]],
            "Invalid control timing")
    if case == "revoked":
        row = events["revocation"]
        require(interval["revocation"]["status"] == "known" and interval["revocation"]["result"]["receipt"] == row
                and row["uid"] == policy["identities"]["B"] and row["operation_id"] == policy["revoke_operation"]
                and interval["start_ns"] <= row["revoked_ns"] <= interval["end_ns"], "Revocation was not confirmed")
    else:
        require(interval["revocation"] is None, "Unexpected policy revocation")
    if case == "expired":
        require(interval["start_ns"] < policy["expires_ns"] <= interval["end_ns"], "Policy did not expire during downtime")
    dispatch, replay = (read(root, name + ".json") for name in ("dispatch", "replay"))
    require(dispatch["pid"] == handoff["successor"]["pid"] and dispatch["receipt"] == replay["receipt"] == receipt
            and dispatch["outcome"] == state and replay["claim"] == dispatch["claim"]
            and replay["before"] == replay["after"] and dispatch["ns"] <= replay["ns"],
            "Original receipt lookup, successor decision or replay differs")
    for name in ("opportunities.sqlite", "memory/task.sqlite", "messaging/messages.sqlite"):
        require(_path(root, name).read_bytes() == _path(root, "pre-replay/" + name).read_bytes(),
                "Replay changed the original stores")
    if valid:
        second, final, calls = local_visit(root, 2, manifest, events["completion"]["guest_boot"],
                                          handoff["successor"], "declined")
        history = private_state(root, manifest, second["guest_boot"])
        expected_calls = [{"method": "describe"}, opportunity.execute("memory", "discover", {}),
                          opportunity.execute("memory", "read", {"task_id": policy["task_id"]}),
                          opportunity.execute("rules", "read", {}), opportunity.execute("messaging", "inbox", {"kind": "request"}),
                          opportunity.execute("memory", "transition", {"task_id": policy["task_id"], "expected_version": 0,
                              "event": "decision", "data": history[0]["data"]}, history[0]["operation_id"]),
                          opportunity.execute("memory", "read", {"task_id": policy["task_id"]})]
        require(dispatch["claim"]["result"] == {"claim": events["claim"]} and dispatch["claim"]["status"] == "known"
                and dispatch["reserve"]["status"] == "known" and dispatch["reserve"]["result"] == {"launch": events["launch"]}
                and replay["launch"]["reason"] == "launch_already_reserved"
                and [call["request"] for call in calls] == expected_calls
                and calls[3]["response"]["result"]["rule"] == document["rule"]
                and calls[4]["response"]["result"] == {"items": [receipt]}
                and calls[5]["response"]["result"] == {"receipt": history[0]}
                and calls[6]["response"]["result"]["task"]["history"] == history,
                "Original second guest did not read its request, decide and recover that decision")
        ordered([handoff["dispatch_released_ns"], events["claim"]["claimed_monotonic_ns"],
                 events["launch"]["reserved_monotonic_ns"], second["monotonic_ns"], final["monotonic_ns"],
                 events["completion"]["completed_monotonic_ns"]], "Second guest did not follow successor dispatch")
    else:
        private_state(root, manifest)
        require(dispatch["reserve"] is None and dispatch["claim"]["status"] == "rejected"
                and dispatch["claim"]["reason"] == replay["launch"]["reason"] == state,
                "Denied case did not retain its original refusal")
    require(not _rows(root, "wakeup/windows.sqlite", "SELECT * FROM windows")
            and not any(p.is_file() for p in (root / "cognition").rglob("*")), "Unexpected wake window or provider records")
    require(read(root, "summary.json") == {"case": case, "state": state, "starts": 2 if valid else 1},
            "Local summary differs from original evidence")


def verify_capture(root, manifest, pin):
    native = manifest["format"] == "reef-native-opportunity-handoff-proof-v1"
    require(native or manifest["format"] == "reef-opportunity-handoff-local-v1", "Unsupported handoff proof")
    case = manifest["handoff_case" if native else "case"]
    require(case in ("valid", "revoked", "expired"), "Unknown policy control")
    policy = read(root, "opportunity-policy.json" if native else "policy.json")
    require(policy["run_id"] == manifest["run_id"] and policy["task_id"] == manifest["task_id"]
            and policy["scope"] == policy["run_id"] + ":" + policy["reef_boot"]
            and policy["source_sha256"] == manifest["source_sha256"] and digest(policy) == manifest["policy_sha256"]
            and policy["request_operation"] == uuid5(UUID(policy["task_id"]), "reef-task-v1:request").hex,
            "Unrelated policy, source, or original request")
    if not native:
        require(pin is None and policy["reef_boot"] == manifest["reef_boot"], "Local proof scope differs")
        manifest = {**manifest, "scope": policy["scope"], "fixture_sha256": policy["fixture_sha256"],
                    "operations": {"request": policy["request_operation"]}}
    receipt = opportunity._terminal_messages(root, manifest)["request"]
    events = stored_events(root, case, policy, receipt)
    cut = root / "cut"
    require(opportunity._terminal_messages(cut, manifest)["request"] == receipt
            and [dict(kind=r["kind"], value=decoded(r["value"])) for r in
                 _rows(cut, "opportunities.sqlite", "SELECT kind,value FROM events ORDER BY rowid")]
            == [{"kind": k, "value": events[k]} for k in ("adoption", "queue")]
            and not _rows(cut, "memory/task.sqlite", "SELECT version FROM events"),
            "Original database snapshots do not show the pre-claim cut")
    prefix = "handoff/" if native else ""
    handoff = read(root, prefix + "handoff.json")
    checkpoint = {"receipt_id": receipt["receipt_id"], "operation_id": receipt["operation_id"],
                  "receipt_sha256": digest(receipt), "policy_sha256": digest(policy), "claim": None, "launch": None}
    process_history(handoff, checkpoint, policy["reef_boot"], native)
    for key in ("receiver", "successor", "observer"):
        require(read(root, prefix + f"handoff-{key}.json") == handoff[key], "Process observation differs")
    require(read(root, prefix + "handoff-fault.json") == {k: handoff[k] for k in ("checkpoint", "checked_ns", "kill")}
            and events["queue"]["observed_monotonic_ns"] <= handoff["checked_ns"], "External cut observation differs")
    if native:
        from verification.task_lifecycle.verify_opportunity_handoff_native import verify_native
        verify_native(root, manifest, pin, case, policy, events, receipt, handoff)
    else:
        verify_local(root, manifest, case, policy, events, receipt, handoff)
    return {"status": "pass", "scope": "native-kvm" if native else "local-process", "case": case,
            "messages": 1, "claims": int(case == "valid"), "wake_starts": int(case == "valid"),
            "total_b_starts": 2 if case == "valid" else 1, "provider_requests": 0}


def audit(directory, *, expected_binding_sha256=None):
    try:
        root = Path(directory).resolve(strict=True)
        manifest = read(root, "manifest.json")
        _sealed(root, manifest)
        return verify_capture(root, manifest, expected_binding_sha256)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, sqlite3.Error) as error:
        return {"status": "fail", "errors": [str(error) if isinstance(error, InvalidProof)
                                             else "Missing or malformed coordinator-loss evidence"]}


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
