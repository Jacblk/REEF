"""Verify a read-only Habitat visit to B's completed H37 activity from the sealed Reef evidence."""

import argparse
from contextlib import closing
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import sqlite3


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("verify_h37", HERE / "verify_followup.py")
h37 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h37)
h36 = h37.h36
check, read, lines, digest = h37.check, h37.read, h37.lines, h37.digest

# Digests of exact members of the H37 sealed Reef readback. Keep the edition
# digest (the value in the protected head) distinct from the head file digest.
H37_RUN = "fa07039093e342099b576c8ce4f3f7e7"
H37_STATE = "6e35659439df4ca3d9cc0dab56890c70cced98114070587746bb5ddcf0606463"
H37_WINDOWS = "8cd415a3ffd13262e301a5b1954468d5a7484f8e4f5a3a620b64448ed140496b"
H37_PLAN = "7b40ea091d8477d143ec45830473c9ada712744d1852c097166d14572fc1b8a6"
H37_NOTE = "5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39"
H37_HEAD = "01b742f21d6a67b919e9a5fc40c3238559d57938e8bfe44cfccd2a59cf3d238a"
H37_INITIAL_GRANT = "549cdac8d1982a3f6fe12a42ff4dfbaa"


def verify_storage(root, uid, gid):
    initial = read(root / "private-before.json")
    original_encoding = (json.dumps(initial, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    check(sha256(original_encoding).hexdigest() == H37_STATE and
          (root / "private-before.json").read_bytes() == (root / "private-after.json").read_bytes(),
          "Identity-only preflight and postflight must recover the exact H37 final view")
    activity, plan, note, history = (initial[k] for k in ("activity", "plan", "note", "history"))
    pages = (root / "sealed-source.txt").read_bytes()
    index = activity["receipt"]
    check(digest(root / "sealed-source.txt") == h37.SOURCE and
          activity["source_text"] == pages.decode("ascii") and index["entries"] == h36.index_from_source(pages),
          "The original index does not describe the sealed H37 pages")
    number = plan["page"]
    heading, quote = pages.decode("ascii").rstrip("\n").split("\n\n")[number - 1].split("\n")
    check(heading == "# " + index["entries"][number - 1]["title"] and note["page"] == number and
          note["quote"] == quote and plan["source_sha256"] == note["source_sha256"] == h37.SOURCE and
          plan["operation"] == note["plan_operation"] and plan["window_operation"] == note["window_operation"] and
          plan["index_operation"] == note["index_operation"] == index["operation"] == h37.INDEX_OP,
          "Page, quote, source or operation associations differ from the original receipts")
    files = {"head": ("registry-head.json", H37_HEAD), "index": ("index-edition.json", h37.BASE),
             "plan": ("plan-edition.json", H37_PLAN), "note": ("note-edition.json", H37_NOTE),
             "legacy": ("private-checkpoint.sqlite", h36.prior.H34_RELEASE)}
    before = read(root / "before/storage.json")
    check(before == read(root / "boot-1/storage.json") and
          set(before["edition_files"]) == {H37_PLAN + ".json", H37_NOTE + ".json"} and
          len(before["edition_files"]) == 2, "Edition inventory, file identity or modification time changed")
    for folder in (root / "before", root / "boot-1"):
        for key, (file_name, expected) in files.items():
            path = folder / file_name
            stat = before[key]
            owner, mode = (uid, 0o600) if key == "legacy" else (0, 0o440)
            check(digest(path) == stat["sha256"] == expected and stat["bytes"] == path.stat().st_size and
                  stat["uid"] == owner and stat["gid"] == gid and stat["mode"] == mode and
                  stat["inode"] > 0 and stat["mtime_ns"] > 0, "Incorrect private storage capture for " + key)
        check(read(folder / "registry-head.json") ==
              {"format": "reef-private-head-v1", "generation": 4, "uid": uid, "principal": "B", "sha256": H37_NOTE},
              "The protected head is not bound to the H37 note")
        for key, receipt in (("index", index), ("plan", plan), ("note", note)):
            check(read(folder / files[key][0])["receipt"] == receipt, "Original receipt differs from " + key)
    fern_row, rest_rows = h36.prior.sql_rows(root / "before/private-checkpoint.sqlite")
    check(fern_row[0] == history["task"]["operation"] and json.loads(fern_row[3]) == history["result"] and
          rest_rows == [(fern_row[0], "rest", None)] and history["disposition"] == {"choice": "rest", "followup": None},
          "Original fern result or rest disposition changed")
    return initial


def verify_guest(root, state, binding):
    activity, plan, note, history = (state[k] for k in ("activity", "plan", "note", "history"))
    index_op, fern_op = activity["operation"], history["task"]["operation"]
    plan_op, note_op, window = plan["operation"], note["operation"], plan["window_operation"]
    excluded = [index_op, fern_op, plan_op, note_op, window, h37.SOURCE, H37_PLAN, H37_NOTE, ".sqlite"]
    boot, frames = h37.boot_record(root, 1, binding, None, excluded)
    events = lines(root / "boot-1/events.jsonl")
    registered = h37.one(events, "registered_b")
    user, uid, gid = binding["accounts"]["B"]
    check(registered["status"]["User"] == user and int(registered["status"]["MainPID"]) == boot["pid"] and
          registered["credentials"]["Gid"].split() == [str(gid)] * 4 and
          "anon_inode:kvm-vm" in registered["descriptors"].values() and
          registered["status"]["InvocationID"] == boot["invocation"], "KVM descriptors, GID or invocation differ")
    foreign = {r["role"]: r["observation"] for r in events if r["event"] == "foreign_transport_check"}
    check(set(foreign) == {"A", "core"} and all(
          value["uid"] == [binding["accounts"][role][1]] * 3 and len(value["connections"]) == 2 and
          set(value["connections"].values()) == {13} for role, value in foreign.items()),
          "The guest control channel admitted another principal")
    check(boot["boot"] not in {plan["guest_boot"], note["guest_boot"]} and
          re.fullmatch(r"[0-9a-f]{32}", boot["opportunity"]) and
          boot["opportunity"] not in {H37_INITIAL_GRANT, *excluded}, "Reused Habitat or authorization")

    rows = "\n".join(f"{p['page']}\t{p['title']}" for p in activity["receipt"]["entries"])
    index_frame = f"RES INDEX {index_op} {h37.SOURCE} 2 {h37.b64(rows)}"
    fern = history["result"]
    commands = [
        ("OPEN", f"RES CURRENT 4 {H37_NOTE} {index_op} {h37.SOURCE} {fern_op} {plan_op} {note_op}", state),
        (f"READ_INDEX {index_op}", index_frame, state),
        (f"READ_SOURCE {index_op}", f"RES SOURCE {index_op} {h37.SOURCE} {h37.b64(activity['source_text'])}", state),
        (f"READ_FERN {fern_op}", f"RES FERN {fern_op} {fern['sample_sha256']} "
         f"{fern['leaf_a']} {fern['leaf_b']} mm rest -", history),
        (f"LOOKUP_PLAN {plan_op}", "RES PLAN 3 " + h37.plan_fields(plan), {"status": "ready", "receipt": plan}),
        (f"LOOKUP_NOTE {note_op}", "RES NOTE 4 " + h37.note_fields(note), {"status": "ready", "receipt": note}),
        (f"READ_INDEX {index_op}", index_frame, state),
    ]
    expected_frames = []
    expected_reads = []
    for command, answer, reply in commands:
        expected_frames.extend([("from_guest", "G4 REQ " + command), ("to_guest", answer)])
        request = {"op": "open"} if command == "OPEN" else {"op": "query", "operation": command.split()[1]}
        expected_reads.append((command, request, reply))
    guest = boot["boot"]
    expected_frames.extend([("from_guest", f"G4 DECISION rest no-pending {guest} {plan_op} {note_op}"),
                            ("from_guest", f"G4 DONE rest {guest}"), ("to_guest", "CLOSE " + guest),
                            ("from_guest", "G4 POWEROFF " + guest)])
    check(frames == expected_frames, "Original receipts, quoted source, zero-write visit or guest decision differs on serial")
    return boot, expected_reads


def verify_worker(root, state, boot, expected_reads, uid):
    rows = lines(root / "private-workers.jsonl")
    check(len({r["pid"] for r in rows}) == len(rows) and
          all(r["uid"] == uid and r["returncode"] == 0 and r["argv"] == h36.WORKER for r in rows),
          "A private read did not run as a fresh normal B worker")
    trace = lines(root / "boot-1/exchange.jsonl")
    reads = [(r["command"], r["request"], r["state"]) for r in trace if r["event"] == "read"]
    check(reads == expected_reads and [r["event"] for r in trace] == ["read"] * len(reads) + ["decision"],
          "Private read trace does not match the authenticated read-only transcript")
    decision = trace[-1]
    check(decision["choice"] == "rest" and decision["reason"] == "no-pending" and decision["boot"] == boot["boot"] and
          decision["plan_operation"] == state["plan"]["operation"] and
          decision["note_operation"] == state["note"]["operation"], "The current guest's choice differs")
    opened = ({"op": "open"}, state)
    check(rows[0]["scope"] == "before" and rows[-1]["scope"] == "after" and
          (rows[0]["request"], rows[0]["reply"]) == (rows[-1]["request"], rows[-1]["reply"]) == opened,
          "Missing independent pre- and postflight reads")
    check(all(r["request"]["op"] in ("open", "query") for r in rows) and
          all(r["scope"] == "boot-1" for r in rows[1:-1]), "Unexpected worker action or source")
    observed = [(r["request"], r["reply"]) for r in rows[1:-1]]
    expected = [(request, reply) for _, request, reply in expected_reads]
    check(observed == expected, "Private worker operations differ from the guest's reads")
    check(not any((root / n).exists() for n in ("publications.jsonl", "boot-1/registrations.jsonl", "boot-2")),
          "Unexpected publication, registration or second Habitat")
    return len(rows)


def historical_window(path, binding, state):
    check(digest(path) == H37_WINDOWS, "The scheduler ledger bytes differ from the H37 archive")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and
              db.execute("SELECT run_id,reef_boot FROM scope").fetchall() == [(H37_RUN, binding["reef_boot"])],
              "Original ledger has the wrong run or Reef boot")
        db.row_factory = sqlite3.Row
        row, = [dict(r) for r in db.execute("SELECT * FROM windows")]
    plan, note = state["plan"], state["note"]
    check(row["state"] == "completed" and row["revoked_ns"] is None and
          row["operation"] == note["window_operation"] == plan["window_operation"] and
          row["issued_guest"] == plan["guest_boot"] and row["completed_guest"] == note["guest_boot"] and
          row["issued_ns"] < row["due_ns"] <= row["claim_ns"] < row["expires_ns"] and row["completed_ns"] >= row["claim_ns"],
          "No completed H37 return corresponding to the saved plan and note")
    return row


def verify_watch(root, binding, boot, start, finish):
    watch = read(root / "execution-watch.json")
    controls, events = watch["controls"], watch["events"]
    check(watch["verdict"] == "pass" and watch["b_uid"] == binding["accounts"]["B"][1] and
          watch["boot_id"] == binding["reef_boot"] and
          [c["phase"] for c in controls] == ["before", "after"] and
          all(c["exit_code"] == 0 and c["argv"] == [watch["launcher"], "--version"] and
              c["uid"] not in (0, watch["b_uid"]) for c in controls) and
          [e["pid"] for e in events] == [controls[0]["pid"], boot["pid"], controls[1]["pid"]] and
          [e["phase"] for e in events] == ["before-control", "expected normal B execution", "after-control"] and
          all(e["mask"] == 4096 and e["version"] == 3 and e["device"] == watch["launcher_device"] and
              e["inode"] == watch["launcher_inode"] for e in events),
          "Executable watcher did not capture the single bound guest between both independent controls")
    check(watch["armed"]["monotonic_ns"] < boot["consumed_ns"] < boot["released_ns"] <= start <= finish <
          controls[1]["start"]["monotonic_ns"] < watch["closed"]["monotonic_ns"],
          "The executable observer does not enclose release and the entire replay observation")
    for r in watch["checkpoints"]:
        check(not r["b_kvm_descriptors"] and not r["qemu_matches"] and
              all("populated 0" in events_list for events_list in r["b_leaves"].values()) and
              all(unit_row[2] in ("inactive", "failed") for unit_row in r["systemd_units"]),
              "QEMU execution or a populated leaf remained at a stopped checkpoint")
    return watch


def verify_replay(root, binding, state, boot):
    original = historical_window(root / "before/windows.sqlite", binding, state)
    check(historical_window(root / "boot-1/windows.sqlite", binding, state) == original and
          boot["unit"] != original["unit"] and boot["invocation"] != original["invocation"] and
          boot["opportunity"] != original["operation"], "The new start reused historical authority")
    replay = read(root / "old-window-replay.json")
    quiet = read(root / "quiet-observation.json")
    origin = read(root / "h37-origin.json")
    info = replay["ledger_before"]
    check(info == origin["ledger"] == replay["ledger_after"] and origin["rows"] == [original] and
          origin["head"] == read(root / "before/registry-head.json") and
          origin["reef_boot"] == binding["reef_boot"] and info["name"] == "windows.sqlite" and
          info["sha256"] == H37_WINDOWS and info["mode"] == 0o600 and info["uid"] == 0 and
          info["inode"] > 0 and info["mtime_ns"] > 0 and info["bytes"] == (root / "before/windows.sqlite").stat().st_size,
          "The original live ledger identity or bytes changed")
    check(replay["original_run"] == H37_RUN and replay["operation"] == original["operation"] and
          replay["before"] == replay["after"] == [original] and replay["claim"] is None and
          quiet["claim_after"] is None and quiet["seconds"] >= 20, "Completed window replay or observation differs")
    start, end = quiet["started"]["monotonic_ns"], quiet["finished"]["monotonic_ns"]
    attempted, returned = replay["started"]["monotonic_ns"], replay["finished"]["monotonic_ns"]
    check(end - start >= quiet["seconds"] * 1_000_000_000 and attempted <= returned <= start,
          "Quiet interval or replay time is insufficient")
    watch = verify_watch(root, binding, boot, min(start, attempted), end)
    return {"operation": original["operation"], "original_run": H37_RUN, "ledger_sha256": H37_WINDOWS,
            "state": original["state"], "claim": replay["claim"], "quiet_ns": end - start}, watch


def verify_management(root, binding, boot, watch):
    release = read(root / "management-release.json")
    closed = read(root / "management-final-raw.json")
    status = read(root / "management-status.json")
    uid = binding["accounts"]["core"][1]
    fields = {"LoadState", "ActiveState", "SubState", "MainPID", "ExecMainCode", "ExecMainStatus", "Result", "InvocationID"}
    for record in (release, closed):
        check(record["unit"] == boot["unit"] and record["uid"] == uid > 0 and record["groups"] == [] and
              set(record["properties"]) <= fields and
              set(record) == {"unit", "uid", "groups", "properties", "cgroup_present", "new_york", "monotonic_ns"},
              "The management probe did not run within its declared field and account scope")
    props = release["properties"]
    check(props["LoadState"] == "loaded" and props["Result"] == "success" and props["SubState"] == "exited" and
          props["MainPID"] == props["ExecMainStatus"] == "0" and props["InvocationID"] == boot["invocation"] and
          release["monotonic_ns"] >= boot["released_ns"], "Core's systemd read does not establish normal release")
    quiet = read(root / "quiet-observation.json")
    check(closed["properties"]["LoadState"] == "not-found" and closed["cgroup_present"] is False and
          closed["monotonic_ns"] >= quiet["finished"]["monotonic_ns"], "Core's final raw unit or cgroup is still present")
    quiet_cut, = [c for c in watch["checkpoints"] if c["phase"] == "end of quiet interval"]
    check(status == {"role": "core", "uid": uid, "habitat": "B", "release": "normal", "current_execution": False,
                     "unit": boot["unit"], "cgroup_present": False, "kvm_count": 0, "qemu_count": 0,
                     "observed": status["observed"]} and
          set(status["observed"]) == {"monotonic_ns", "new_york"} and
          status["observed"]["monotonic_ns"] >= closed["monotonic_ns"] and
          quiet_cut["end"]["monotonic_ns"] <= closed["monotonic_ns"] and
          not quiet_cut["b_kvm_descriptors"] and not quiet_cut["qemu_matches"] and
          boot["unit"] not in quiet_cut["b_leaves"], "The public management result disagrees with the execution observations")
    for when in ("before", "after"):
        capture = read(root / ("privacy-" + when + ".json"))
        check(all(capture[key] == {r: [[r == "B", False]] * len(capture[names]) for r in ("A", "B", "core")}
                  for key, names in (("sealed_role_read_write", "sealed_resources"),
                                     ("followup_read_write", "followup_resources"))) and
              capture["ledger"] == {r: [False, False] for r in ("A", "B", "core")},
              "Sealed editions or the window ledger were accessible to an unintended account")
    return status


def verify_frozen(binding):
    frozen = binding["frozen"]
    original = (HERE / "followup_guest.sh").read_bytes()
    start = original.index(b"\nsession() {\n")
    end = original.index(b'\nif [ "$0" = /init ]; then\n', start)
    init = original[:start] + b"\n" + (HERE / "idle_guest.sh").read_bytes() + original[end:]
    modules = ("persistent_store.py", "review_store.py", "resume_store.py", "index_store.py", "followup_store.py")
    check(frozen["files"] == {"vmlinuz": h36.KERNEL, **{p: digest(HERE / p) for p in modules}} and
          frozen["guest_sources"] == {p: digest(HERE / p) for p in ("idle_guest.sh", "followup_guest.sh")} and
          frozen["image"]["init_sha256"] == sha256(init).hexdigest() and frozen["sealed_source_sha256"] == h37.SOURCE and
          frozen["image"]["base_sha256"] == "1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0" and
          frozen["image"]["busybox_sha256"] == "df12634c17fcdca839ae5dc47d7627b7558511f7645de7c99ccf097a0f28ed5b" and
          frozen["protocol_sha256"] == digest(HERE / "idle_protocol.py"),
          "The private entry, sealed source, normal client or protocol does not match the trial source")


def verify(root):
    root = root.resolve(strict=True)
    manifest = h36.prior.manifest(root)
    binding = read(root / "binding.json")
    _, uid, gid = binding["accounts"]["B"]
    state = verify_storage(root, uid, gid)
    boot, reads = verify_guest(root, state, binding)
    workers = verify_worker(root, state, boot, reads, uid)
    replay, watch = verify_replay(root, binding, state, boot)
    management = verify_management(root, binding, boot, watch)
    verify_frozen(binding)
    network = h36.prior.verify_outlet(root)
    begin, released, end = [read(root / (n + ".json")) for n in ("scored-start", "released-1", "scored-end")]
    check(begin["monotonic_ns"] < boot["consumed_ns"] < boot["released_ns"] < released["monotonic_ns"] <
          end["monotonic_ns"] and end["monotonic_ns"] > read(root / "quiet-observation.json")["finished"]["monotonic_ns"] and
          network["unchanged_provider_files"] == 9, "Model observation does not cover the guest or replay interval")
    summary = read(root / "summary.json")
    check(summary["run"] == binding["run"] and binding["run"] != H37_RUN and summary["verdict"] == "pass" and
          summary["runtime_removed"] and summary["units_absent"] and summary["measured_qemu_pids"] == [boot["pid"]],
          "Incomplete run, incomplete cleanup or unexpected scored Habitat")
    return {"verdict": "pass", "run": binding["run"], "manifest": manifest, "boot": boot, "choice": "rest",
            "reason": "no-pending", "generation_before": 4, "generation_after": 4, "current_head_sha256": H37_NOTE,
            "original_plan": state["plan"], "original_note": state["note"], "original_index": state["activity"]["receipt"],
            "new_private_editions": 0, "new_scheduled_windows": 0, "managed_bootstrap_starts": 1,
            "private_worker_processes": workers, "replay": replay, "management": management, "egress": network}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    live = args.directory.resolve(strict=True)
    result = json.dumps(verify(live), indent=2, ensure_ascii=True) + "\n"
    if args.output:
        check(not args.output.resolve().is_relative_to(live), "Write the report outside sealed evidence")
        with args.output.open("x", encoding="utf8", newline="\n") as stream:
            stream.write(result)
    print(result, end="")
