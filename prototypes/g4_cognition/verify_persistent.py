"""Reconstruct the two persistent-entry branches from sealed Reef evidence."""

import argparse
import base64
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


H34_RELEASE = "45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb"
H34_BOOT = "9f588e78-ecba-42ff-bf5a-8d78ca3221ca"


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(path):
    return json.loads(path.read_bytes())


def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def manifest(folder):
    target = folder / "evidence-manifest.json"
    index = read(target)
    check(index["algorithm"] == "SHA-256", "Unexpected manifest algorithm")
    actual = {}
    for path in folder.rglob("*"):
        check(not path.is_symlink(), "Unexpected evidence symlink")
        if path.is_file() and path != target:
            actual[path.relative_to(folder).as_posix()] = {"sha256": digest(path), "bytes": path.stat().st_size}
    check(actual == index["files"], "Manifest membership, size or digest differs from readback")
    return {"entries": len(actual), "sha256": digest(target)}


def sql_rows(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        check(db.execute("pragma integrity_check").fetchall() == [("ok",)] and
              not db.execute("pragma foreign_key_check").fetchall(), "Invalid snapshot")
        completion, = db.execute("select operation,checkpoint_sha256,task_json,result_json from completion").fetchall()
        disposition = db.execute("select operation,choice,followup from disposition").fetchall()
    return completion, disposition


def verify_frames(bootdir, origin, boot):
    operation, head, task_json, result_json = origin
    task, result = json.loads(task_json), json.loads(result_json)
    check(task["operation"] == operation and task["status"] == "complete", "Incomplete H34 origin")
    events = lines(bootdir / "events.jsonl")
    auth, = [e for e in events if e["event"] == "authenticated_guest"]
    check(boot == auth["guest_boot_id"], "Guest authentication differs")
    frames = [e["line"] for e in events if e["event"] in ("from_guest", "to_guest")]
    raw = (bootdir / "guest-serial.raw").read_bytes().splitlines()
    emitted = [line.decode("ascii") for line in raw if line.startswith(b"G4 ")]
    check(emitted == [e["line"] for e in events if e["event"] == "from_guest"],
          "Guest events differ from the raw serial stream")
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    result_hash = sha256(canonical).hexdigest()
    prefix = f"{operation} {head} {task['revision_sha256']} {task['source_sha256']}"
    record = (f"RES RECORD {prefix} {task['plan']} {task['action']} complete "
              f"{result_hash} {base64.b64encode(canonical).decode('ascii')}")
    expected = [
        f"G4 READY {boot} {auth['release']}", "CHALLENGE " + auth["nonce"],
        f"G4 CHALLENGE {auth['nonce']} {boot}", "G4 REQ OPEN",
        f"RES CURRENT {head} {operation} {task['revision_sha256']} {task['source_sha256']}",
        *[piece for _ in range(2) for piece in (f"G4 REQ LOOKUP {operation}", record)],
        *[piece for _ in range(2) for piece in (f"G4 REQ READ_DECISION {operation}", f"RES DECISION {operation} rest -")],
        f"G4 DONE rest {boot}", f"CLOSE {boot}", f"G4 POWEROFF {boot}",
    ]
    check(frames == expected, "The authenticated session did not recall the original result and rest in order")
    return {"wire_frames": len(frames), "raw_guest_frames": len(emitted), "result_sha256": result_hash,
            "sql_result": result, "operation": operation, "guest_disposition_write_requests": 0}


def verify_boot(folder, bootdir, binding, operation):
    events = lines(bootdir / "events.jsonl")
    def one(name):
        event, = [e for e in events if e["event"] == name]
        return event
    registered, auth, release = (one(name) for name in ("registered_b", "authenticated_guest", "released_original_b"))
    grant, claim = read(bootdir / "opportunity.json"), read(bootdir / "consumed.json")
    unit, instance, boot, pid = registered["unit"], registered["instance"], auth["guest_boot_id"], registered["pid"]
    check(grant["run"] == claim["run"] == binding["run"] and grant["reef_boot"] == binding["reef_boot"] and
          grant["maximum_starts"] == grant["ordinal"] == 1 and grant["id"] == claim["grant"] and
          grant["monotonic_ns"] <= claim["monotonic_ns"] < grant["expires_monotonic_ns"] and
          claim["monotonic_ns"] <= registered["monotonic_ns"] < auth["monotonic_ns"] < release["monotonic_ns"] and
          all(row["unit"] == unit and row["instance"] == instance for row in (auth, grant, release)) and
          grant["uid"] == binding["accounts"]["B"][1] and registered["credentials"]["Uid"].split() == [str(grant["uid"])] * 4 and
          boot not in (H34_BOOT, binding["reef_boot"]) and registered["kvm"] == {"enabled": True, "present": True} and
          "/dev/kvm" in registered["descriptors"].values(), "Fresh single-use B grant, owner or KVM identity differs")
    check(release["guest_boot_id"] == boot and release["pidfd_exit"] is True and
          release["state"]["MainPID"] == "0" and release["state"]["Result"] == "success" and
          release["state"]["ExecMainStatus"] == "0" and release["state"]["SubState"] == "exited", "B release differs")
    watch = read(folder / "execution-watch.json")
    check(watch["boot_id"] == binding["reef_boot"] and
          [e["pid"] for e in watch["events"] if not e["phase"].endswith("-control")] == [pid] and
          [e["pid"] for e in watch["events"] if e["phase"].endswith("-control")] == [e["pid"] for e in watch["controls"]] and
          [c["phase"] for c in watch["controls"]] == ["before", "after"], "Execution observation differs")
    network = read(bootdir / "network-scope.json")
    argv = network["qemu_argv"]
    check(network["qemu_pid"] == pid and argv == one("requested_normal_b_unit")["argv"] and
          argv[argv.index("-nic") + 1] == "none" and
          argv[argv.index("-append") + 1] == "console=ttyS0,115200 quiet loglevel=3 rdinit=/init panic=0" and
          all(operation not in part and H34_RELEASE not in part and ".sqlite" not in part for part in argv) and
          network["qemu_netns"] != network["gateway_netns"], "Guest launch passed an unexpected input or network")
    return {"guest_boot": boot, "opportunity": grant["id"], "measured_qemu_pid": pid, "normal_exit": True}


def verify_outlet(folder):
    names = ["opening-control-start", "opening-control-end", "scored-start", "released-1",
             "scored-end", "closing-control-start", "closing-control-end"]
    cuts = [read(folder / (name + ".json")) for name in names]
    scope = read(folder / "gateway-network.json")
    check(not scope["inherited_sockets"] and scope["original_netns"] != scope["gateway_netns"], "Gateway isolation differs")
    for raw_routes in scope["routes"].values():
        check(all(r.get("type") in {"unreachable", "prohibit", "blackhole"} or
                  (r.get("dev") == "lo" and r.get("dst") != "default") for r in json.loads(raw_routes)), "Gateway route")
    for cut in cuts:
        netrow, = cut["netdev_raw"].splitlines()[2:]
        dev, fields = netrow.split(":")
        rx, rxp, tx, txp = (int(fields.split()[index]) for index in (0, 1, 8, 9))
        check(dev.strip() == "lo" and cut["scope"] == scope["gateway_netns"] and
              cut["counts"] == {"rx_bytes": rx, "rx_packets": rxp, "tx_bytes": tx, "tx_packets": txp},
              "Network counter readback differs")
    check(all(cuts[i]["monotonic_ns"] < cuts[i + 1]["monotonic_ns"] for i in range(len(cuts) - 1)), "Network cut order")
    check(all(c["counts"] == cuts[2]["counts"] and c["gateway_inet_events"] == cuts[2]["gateway_inet_events"]
              for c in cuts[1:-1]), "Scored gateway activity")
    for start, end in ((cuts[0], cuts[1]), (cuts[-2], cuts[-1])):
        check(all(end["counts"][k] > start["counts"][k] for k in start["counts"]) and
              any(e["event"] == "socket.sendto" for e in end["gateway_inet_events"][len(start["gateway_inet_events"]):]),
              "Missing network positive control")
    before, after = (read(folder / ("sources-" + side + ".json")) for side in ("before", "after"))
    check(before == after and before["provider"]["request-body.raw"]["sha256"] ==
          "c999f3a57c352ee320a2f623139e2fbe363dd2d8b50b2cd59a588a271a1e244e", "Original provider ledger differs")
    return {"unchanged_gateway_counters": cuts[2]["counts"], "unchanged_provider_files": len(before["provider"]),
            "new_model_requests_on_observed_path": 0}


def verify_stale(folder, origin, b_uid, run, expected_state):
    stale = folder / "stale"
    control = read(stale / "control.json")
    old = stale / "old-before.sqlite"
    old_hash = digest(old)
    head_hash = digest(folder / "registry-head.json")
    head = read(folder / "registry-head.json")
    check(head["format"] == "reef-private-head-v1" and head["principal"] == "B" and
          head["uid"] == b_uid and head["generation"] >= 1 and head["sha256"] == H34_RELEASE,
          "The protected B head does not corroborate the H34 release")
    check(old_hash != H34_RELEASE and old_hash == digest(stale / "old-after.sqlite") ==
          control["db_before_sha256"] == control["db_after_sha256"] and
          head_hash == control["head_before_sha256"] == control["head_after_sha256"],
          "Stale working state or independent head mismatch")
    check(sql_rows(old) == (origin, []), "Control is not a valid copy with the same completion and no disposition")
    records = control["records"]
    positive = control["positive_open"]
    argv = ["/usr/bin/python3", "-I", "-B", "/var/lib/reef-g4-private-state/entry/persistent_store.py", "private",
            "/run/reef-g4-persistent-" + run + "/B"]
    check(positive["request"] == {"op": "open"} and positive["reply"] == expected_state and
          positive["uid"] == b_uid and positive["argv"] == argv and positive["returncode"] == 0 and
          all(r["argv"] == argv for r in records) and
          control["readable_by_b"] == {"uid": b_uid, "groups": [], "operations": [[origin[0]]],
                                       "choices": [], "sha256": old_hash}, "Stale branch access calibration differs")
    pids = [r["pid"] for r in records]
    actions = [r["request"]["op"] for r in records]
    check(actions == ["open", "decide", "open", "decide"] and len(set(pids)) == 4 and
          all(r["uid"] == b_uid and r["returncode"] == 0 and r["reply"] == {"status": "unknown", "writes_paused": True}
              and r["started"]["monotonic_ns"] < r["monotonic_ns"] for r in records) and
          all(r["monotonic_ns"] < following["started"]["monotonic_ns"] for r, following in zip(records, records[1:])) and
          all(r["request"] == {"op": "decide", "operation": origin[0],
                               "revision_sha256": json.loads(origin[2])["revision_sha256"], "choice": "rest", "followup": None}
              for r in records if r["request"]["op"] == "decide"),
          "Unknown or write hold lost across independent receiver processes")
    return {"working_copy_sha256": old_hash, "independent_head_sha256": head_hash,
            "attempted_operations": actions, "receiver_processes": pids, "dispositions_before_and_after": 0}


def verify(folder):
    manifest_result = manifest(folder)
    bootdir = folder / "boot-1"
    binding = read(folder / "binding.json")
    initial = folder / "before/private-checkpoint.sqlite"
    released = bootdir / "private-checkpoint.sqlite"
    check(digest(initial) == H34_RELEASE == digest(released), "Released database differs from the original H34 handoff")
    origin, disposition = sql_rows(released)
    check(disposition == [(origin[0], "rest", None)], "Expected one previous rest decision")
    for side in ("before", "after"):
        privacy = read(folder / ("privacy-" + side + ".json"))
        check(privacy["actual_role_read_write"] == {k: [[k == "B"] * 2] * 2 for k in ("A", "B", "core")},
              "Unexpected principal access to B's continuation")
    expected_state = {"status": "ready", "checkpoint_sha256": origin[1], "task": json.loads(origin[2]),
                      "result": json.loads(origin[3]), "result_count": 1, "disposition": {"choice": "rest", "followup": None}}
    exchange = lines(bootdir / "exchange.jsonl")
    check(read(folder / "private-before.json") == read(bootdir / "post-release.json")["saved"] == expected_state and
          [e["event"] for e in exchange] == ["open", "query", "query", "query", "query"] and
          all(e["state"] == expected_state for e in exchange), "Gateway worker reads differ from the sealed database")
    workers = lines(folder / "private-workers.jsonl")
    requests = [{"op": "open"}] * 2 + [{"op": "query", "operation": origin[0]}] * 4 + [{"op": "open"}]
    check([r["request"] for r in workers] == requests and
          len({r["pid"] for r in workers}) == len(workers) and
          all(r["argv"] == ["/usr/bin/python3", "-I", "-B", "/var/lib/reef-g4-private-state/entry/persistent_store.py", "private"]
              and r["returncode"] == 0 and r["uid"] == binding["accounts"]["B"][1] and r["reply"] == expected_state
              for r in workers) and
          all(worker["started"]["monotonic_ns"] <= worker["monotonic_ns"] <= event["monotonic_ns"]
              for worker, event in zip(workers[1:-1], exchange, strict=True)),
          "Durable normal worker arguments, queries or replies differ")
    boot = verify_boot(folder, bootdir, binding, origin[0])
    stale = verify_stale(folder, origin, binding["accounts"]["B"][1], binding["run"], expected_state)
    return {"run": binding["run"], "manifest": manifest_result, "single_boot": boot,
            "normal_entry": verify_frames(bootdir, origin, boot["guest_boot"]),
            "original_and_released_database_sha256": H34_RELEASE,
            "stale_copy": stale, "egress": verify_outlet(folder), "verdict": "pass"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.directory.resolve(strict=True)
    result = json.dumps(verify(root), indent=2, ensure_ascii=True) + "\n"
    if args.output:
        check(not args.output.resolve().is_relative_to(root), "Write the report outside the sealed evidence")
        with args.output.open("x", encoding="utf8", newline="\n") as out:
            out.write(result)
    print(result, end="")
