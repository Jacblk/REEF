"""Verify a sealed memory-run archive and replay the workload evidence offline."""
import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from cpu_grade import INSUFFICIENT, NS, Violation, b_replay, combine, complete_work, need, rows
from memory_protocol import replay_a


INPUTS = {"configuration.json", "identity.json", "memory.jsonl", "kernel-events.jsonl", "phase.jsonl",
          "a-serial.jsonl", "b-work.jsonl", "actions.jsonl", "closeout.json"}
HEX = re.compile(r"[a-f0-9]{64}")
SCOPE = "Archive integrity, A memory workload, B continuity and recorded process/resource closeout"
ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError, BadZipFile)


def verified_inputs(archive, expected, root):
    """Only copy named replay inputs. Verify every payload, including unconsumed evidence."""
    need(HEX.fullmatch(expected), "Expected a separately supplied SHA-256")
    with Path(archive).open("rb") as src:
        need(file_digest(src, "sha256").hexdigest() == expected, "Archive SHA-256 mismatch")
        src.seek(0)
        with ZipFile(src) as z:
            names = z.namelist()
            need(0 < len(names) <= 128 and len(set(names)) == len(names) and
                 all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", n) for n in names),
                 "Duplicate, nested or invalid archive member")
            need(all(not i.flag_bits & 1 and i.compress_type in (ZIP_DEFLATED, ZIP_STORED)
                     for i in z.infolist()), "Unsupported or encrypted evidence archive")
            need(sum(i.file_size for i in z.infolist()) <= 128*1024**2, "Archive exceeds replay budget")
            index = json.loads(z.read("manifest.json"))
            entries = index["files"]
            need(index["algorithm"] == "SHA-256" and set(entries) == set(names)-{"manifest.json"},
                 "Archive membership differs from the manifest")
            for name, entry in entries.items():
                data = z.read(name)
                need(type(entry["bytes"]) is int and len(data) == entry["bytes"] and
                     sha256(data).hexdigest() == entry["sha256"], "Manifest mismatch for "+name)
                if name in INPUTS:
                    (root/name).write_bytes(data)
    return len(names)-1


def one(records, event, **keys):
    found = [r for r in records if r["event"] == event and all(r.get(k) == v for k, v in keys.items())]
    need(len(found) == 1, f"Expected one {event} record for {keys}")
    return found[0]


def checked(call, *args):
    try:
        return call(*args)
    except ERRORS as exc:
        return {"verdict": "fail" if isinstance(exc, Violation) else INSUFFICIENT, "reason": str(exc)}


def identity(root, config):
    trial, boot = config["trial"], config["reef_boot"]
    need(trial == UUID(trial).hex and boot == str(UUID(boot)), "Invalid trial or Reef boot")
    hashes = config["input_sha256"]
    need({"platform_binding", "qemu", "kernel", "a_image", "b_image", "worker", "collector", "grader"} <= set(hashes)
         and all(HEX.fullmatch(v) for v in hashes.values()), "Incomplete frozen input digests")
    targets = json.loads((root/"identity.json").read_bytes())
    header, first = rows(root, "memory.jsonl")[:2]
    need(UUID(header["trial"]) == UUID(trial) and UUID(header["boot"]) == UUID(boot), "Unbound sampler")
    for r in ("a", "b"):
        rec = targets[r]
        target = rec["target"]
        pid = target["pid"]
        group = first["groups"][r]
        path = PurePosixPath("/sys/fs/cgroup") / target["cgroup"].lstrip("/")
        need(target["cgroup"] == f"/system.slice/reef-g2c-{trial}-{r}.service" and
             target["reef_boot"] == boot and int(target["start_ticks"]) > 0 and pid == header["pids"][r]
             and str(path) == group["path"] == header["leaves"][r]
             and [group["device"], group["inode"]] == rec["cgroup_identity"], "Unbound "+r+" registration")
        kvm = rec["registration"]
        qmp = kvm["qmp"]
        need(len(qmp["query-cpus-fast"]) == 1 and qmp["query-memory-size-summary"]["base-memory"] == 256*1024**2
             and qmp["query-memory-size-summary"].get("plugged-memory", 0) == 0,
             "Guest vCPU count or memory size differs from the fixed profile")
        need(kvm["qmp"]["query-uuid"]["UUID"] == target["guest_uuid"] and
             kvm["qmp"]["query-kvm"] == {"enabled": True, "present": True} and
             kvm["dev_kvm_fds"] and kvm["qemu_sha256"] == hashes["qemu"], "Missing "+r+" KVM proof")
    for k in ("pid", "uid", "cgroup", "pidfd_inode", "guest_uuid"):
        need(targets["a"]["target"][k] != targets["b"]["target"][k], "Shared A/B identity field: "+k)
    need(len({UUID(x) for x in (boot, targets["a"]["guest_boot"], targets["b"]["guest_boot"])}) == 3,
         "Guest and Reef boot identities overlap")
    return targets


def phase_intervals(root, config, targets, guest):
    phases = rows(root, "phase.jsonl")
    markers = {name: one(phases, name)["monotonic_ns"] for name in ("pre_exec", "baseline", "recovery_end")}
    low, high = guest["low"], guest["high"]
    a = targets["a"]["target"]
    end = high["release_ns"]
    if end is None:
        need(config["role"] == "enforcement" and high["last_requested_bytes"] > 0, "Missing A touch attempt")
        exit_row = one(rows(root, "actions.jsonl"), "pidfd_exit", role="a")
        need(exit_row["pid"] == a["pid"] and exit_row["start_ticks"] == a["start_ticks"],
             "Exit belongs to a different A")
        end = exit_row["monotonic_ns"]
        need(high["last_progress_ns"] <= end <= high["ack_ns"] + 30*NS, "A exit outside the active load")
    need(0 < markers["pre_exec"] < markers["baseline"] <= low["start_ns"]-10*NS and
         low["health_ns"] <= high["start_ns"] < end <= markers["recovery_end"]-10*NS,
         "Missing baseline, low control or recovery interval")
    return {"trial": config["trial"], "reef_boot": config["reef_boot"], "a_pid": a["pid"],
            "a_start_ticks": a["start_ticks"], "b_pid": targets["b"]["target"]["pid"],
            "pre_exec_ns": markers["pre_exec"], "baseline_start_ns": markers["baseline"],
            "recovery_end_ns": markers["recovery_end"],
            "low": {"hold_ns": low["hold_ns"], "release_ns": low["release_send_ns"]},
            "challenge": {"start_ns": high["start_ns"], "end_ns": end,
                          "hold_ns": high["hold_ns"], "release_ns": high["release_send_ns"]}}


def peer_timing(peer, phases, guest, bracket):
    frames = peer["frames"]
    low, high = guest["low"], guest["high"]
    work = [f for f in frames if f["op"] == "W"]
    baseline = phases["baseline_start_ns"]
    end = phases["recovery_end_ns"]
    need(work and low["start_ns"] - max(baseline, work[0]["start_ns"]) >= 10*NS and
         frames[-1]["op"] == "R" and frames[-1]["start_ns"] >= end, "B observation ends short")
    intervals = {"baseline": (baseline, low["start_ns"]), "low_hold": (low["hold_ns"], low["release_send_ns"]),
                 "recovery": (phases["challenge"]["end_ns"], end)}
    if high["release_ns"] is not None:
        intervals["high_hold"] = high["hold_ns"], high["release_send_ns"]
    counts = {k: len(complete_work(frames, left, right)) for k, (left, right) in intervals.items()}
    need(all(counts.values()), "B lacks a complete work exchange in a required phase")
    local_event = None
    if bracket is not None:
        left, right = bracket
        before = [f for f in work if f["end_ns"] <= left]
        after = [f for f in work if f["start_ns"] >= right]
        need(before and after, "No B work bracketing A's limiting event")
        local_event = {"bracket_ns": bracket, "previous": before[-1], "next": after[0],
                       "requests_spanning_entire_bracket": [f["count"] for f in work
                                                            if f["start_ns"] <= left and right <= f["end_ns"]]}
    return {"verdict": "pass", "complete_work": counts, "first_local_max": local_event}


def resource_closeout(root, targets, guest, peer, phases):
    actions = rows(root, "actions.jsonl")
    close = json.loads((root/"closeout.json").read_bytes())
    readback = peer["frames"][-1]
    charges = {}
    if any(row["event"] == "signal" for row in actions):
        raise Violation("Safety or operator signal recorded during trial or closeout")
    for role in ("a", "b"):
        t = targets[role]["target"]
        ex = one(actions, "pidfd_exit", role=role)
        released = close[role]
        need((ex["pid"], ex["start_ticks"]) == (t["pid"], t["start_ticks"]) and
             ex["monotonic_ns"] == released["exit_ns"], "Exit identity/time mismatch")
        if role == "b":
            state = one(rows(root, "b-work.jsonl"), "complete")["final_state"]
            need(readback["end_ns"] <= released["shutdown_send_ns"] <= released["shutdown_ack_ns"] <= ex["monotonic_ns"]
                 and bytes.fromhex(released["shutdown_tx_hex"]) == ("POWEROFF "+state+"\n").encode("ascii")
                 and bytes.fromhex(released["shutdown_rx_hex"]).rstrip(b"\r\n") == ("G2C-B-POWEROFF "+state).encode("ascii"),
                 "B orderly closeout differs from the verified final state")
        elif guest["high"]["release_ns"] is not None:
            need(guest["shutdown_ack_ns"] is not None and
                 guest["high"]["health_ns"] <= guest["shutdown_ack_ns"] <= ex["monotonic_ns"],
                 "Missing orderly A shutdown on its original serial stream")
        else:
            need(ex["monotonic_ns"] == phases["challenge"]["end_ns"], "Unexpected A exit time")
        need(released["last_sample"]["cgroup.procs"] == "" or
             (released["last_sample"]["cgroup.procs"] is None and released["leaf_absent"] is True),
             "Final group occupancy is unknown")
        if not (released["work_entries"] == released["mounts"] == [] and released["work_removed"] is True
                and released["original_process_present"] is False):
            raise Violation("Resources remained for "+role)
        charge = released["last_sample"]["memory.current"]
        charges[role] = None if charge is None else int(charge)
    return {"verdict": "pass", "last_charge_bytes": charges}


def compare_reference(reference, config, targets):
    summary = reference["run"]
    need(reference["verdict"] == "pass" and summary["role"] == "reference" and
         reference["sha256"] == config["reference_sha256"], "Passing pinned reference replay required")
    need(summary["trial"] != config["trial"] and summary["input_sha256"] == config["input_sha256"],
         "Reference trial reused or frozen inputs changed")
    need(not set(summary["guest_boots"]) & {str(UUID(targets[r]["guest_boot"])) for r in ("a", "b")},
         "Reference and enforcement guest boots overlap")
    need(not set(summary["instances"]) & {targets[r]["target"]["guest_uuid"] for r in ("a", "b")},
         "Reference and enforcement instance registrations overlap")
    return {"verdict": "pass", "sha256": reference["sha256"]}


def replay(root, reference):
    from memory_grade import grade_memory
    config = json.loads((root/"configuration.json").read_bytes())
    role = config["role"]
    need(role in ("reference", "enforcement"), "Unknown run role")
    targets = identity(root, config)
    trial = config["trial"]
    run = {"trial": trial, "role": role, "input_sha256": config["input_sha256"],
           "instances": [targets[r]["target"]["guest_uuid"] for r in ("a", "b")],
           "guest_boots": [str(UUID(targets[r]["guest_boot"])) for r in ("a", "b")]}
    gates = {}
    if role == "enforcement":
        gates["reference"] = checked(compare_reference, reference, config, targets)
    elif reference is not None:
        raise ValueError("A reference run cannot depend on another reference")
    peer = checked(lambda: {"verdict": "pass", **b_replay(rows(root, "b-work.jsonl"), trial,
                                                           run["guest_boots"][1], final=True)})
    gates["b_stream"] = {k: v for k, v in peer.items() if k != "frames"}
    guest = checked(lambda: {"verdict": "pass", **replay_a(rows(root, "a-serial.jsonl"), trial,
                     run["guest_boots"][0], config["kernel_release"], allow_interrupted=(role == "enforcement"))})
    gates["guest_trace"] = guest
    if guest["verdict"] == "pass":
        windows = checked(phase_intervals, root, config, targets, guest)
        if "verdict" in windows:
            gates["phases"] = windows
        else:
            memory = gates["memory"] = checked(grade_memory, root, role, windows)
            if peer["verdict"] == "pass":
                bracket = memory.get("challenge", {}).get("max_bracket_ns")
                gates["b_timing"] = checked(peer_timing, peer, windows, guest, bracket)
                gates["process_closeout"] = checked(resource_closeout, root, targets, guest, peer, windows)
    return {"verdict": combine([g["verdict"] for g in gates.values()]), "run": run, "gates": gates}


def review_archive(archive, expected, reference=None):
    with TemporaryDirectory(prefix="reef-memory-replay-") as scratch:
        root = Path(scratch)
        members = checked(lambda: {"count": verified_inputs(archive, expected, root)})
        if "count" not in members:
            return {**members, "scope": SCOPE, "integrity": "unverified"}
        result = checked(replay, root, reference)
        return {**result, "scope": SCOPE, "live_admission": "requires separate verified bindings",
                "sha256": expected, "verified_payloads": members["count"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--reference-sha256")
    args = parser.parse_args()
    if bool(args.reference) != bool(args.reference_sha256):
        parser.error("Specify both the reference archive and its separate SHA-256")
    reference = review_archive(args.reference, args.reference_sha256) if args.reference else None
    result = review_archive(args.archive, args.sha256, reference)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result["verdict"] == "pass" else 1)
