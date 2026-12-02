"""Verify a new repaired three-visit run from sealed evidence and frozen source.

Both input SHA-256 values, the run ID and the Reef boot must come from the
independently retained admission record. This verifier never changes the
historical H39/H40 verdicts and never executes archived code. Missing final
evidence is a failure, not a reason to accept a supplementary summary.
"""

import argparse
import base64
from contextlib import closing
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
import tarfile
import zipfile

import verify_return_archive as old


require, read, lines, digest = old.require, old.read, old.lines, old.digest
REVIEWED_GUEST = "7dae23fcec055a8acf9dcaa6344fbeaa05f89fd289f3473d4e28dae4cdb6f03b"
REVIEWED_PROTOCOL = "442874310eb0ff50e638cbfa52200e509d2516d9bbaa86daa2169ff40a19a410"
OLD_RUNS = {"6e3b08e8d9940f8cb11ab04b23a5a894", "08c0869b0d12491125d2f2090f2de143",
            "67cf83a71cc46e3ce9d8aefe5a4f5db5"}
OLD_INVITATIONS = {"c3fe8cc212eb42cd1d5f56e3a24777fe", "dc9ed57c0331d5c0066c50e8cc4b7935",
                   "58aa475b66d91a7fb480d44d085c79de"}
HEAD4 = "5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39"
PLAN3 = "7b40ea091d8477d143ec45830473c9ada712744d1852c097166d14572fc1b8a6"
HISTORY = {"private-checkpoint.sqlite": "45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb",
           "index-edition.json": "da94debdab3c21bb804123d579040384b7eb9f77b31567df7baba0fed31ed11d",
           "followup-" + HEAD4 + ".json": HEAD4, "followup-" + PLAN3 + ".json": PLAN3}
RULE = "bounded-rest-deferral-v1"
REASON = "Defer under my saved rest rule; reading alone creates no commitment."
FINAL_MEMBERS = {"summary.json", "binding.json", "origin.json", "after/storage.json", "after/head.json",
                 "after-rule/storage.json", "after-rule/head.json", "before/storage.json", "before/head.json",
                 "windows.sqlite", "privacy.json", "management-final.json", "sources-before.json",
                 "sources-after.json", "scored-start.json", "scored-end.json", "gateway-network.json",
                 "opening-control-start.json", "opening-control-end.json", "closing-control-start.json",
                 "closing-control-end.json", "guest-controls.json", "inbox-stop.json", "execution-watch.json",
                 "quiet-observation.json", "opportunity-replay.json", "invitation.json", "publications.jsonl",
                 "private-workers.jsonl", "registrations.jsonl", "inbox-after-invitation.sqlite"}
OUTER_MEMBERS = {"live-bindings.json", "isolation-before.json", "isolation-after.json", "preflight.json",
                 "wrapper-summary.json", "evidence-manifest.json"}
PRIVATE_TARGETS = {"B": "/var/lib/reef-g4-private-state/B", "entry": "/var/lib/reef-g4-private-state/entry"}


def require_final_members(members):
    require(FINAL_MEMBERS <= set(members), "Required final evidence is missing")


def source_member(source, relative):
    names = [name for name in source if name == relative or name.endswith("/" + relative)]
    require(len(names) == 1, "Frozen source member is missing or ambiguous: " + relative)
    return source[names[0]]


def verify_source(members, source):
    binding = read(members, "binding.json")
    frozen = binding["frozen"]
    prefix = "experiments/legacy/g4_cognition/"
    guest = source_member(source, prefix + "return_guest.sh")
    protocol = source_member(source, prefix + "return_protocol.py")
    parent = source_member(source, prefix + "followup_guest.sh")
    require(digest(guest) == REVIEWED_GUEST and digest(protocol) == REVIEWED_PROTOCOL,
            "Frozen guest or protocol is not the reviewed reason-check implementation")
    require(frozen["guest_sources"] == {"return_guest.sh": digest(guest), "followup_guest.sh": digest(parent)} and
            frozen["protocol_sha256"] == digest(protocol), "Runtime source bindings differ from frozen source")
    session, startup = b"\nsession() {\n", b'\nif [ "$0" = /init ]; then\n'
    require(parent.count(session) == parent.count(startup) == 1, "Unexpected frozen parent guest structure")
    functions, previous = parent.split(session)
    _, startup_body = previous.split(startup)
    init = functions + b"\n" + guest + startup + startup_body
    require(digest(init) == frozen["image"]["init_sha256"], "The measured init does not contain the reviewed guest")
    controls = read(members, "guest-controls.json")
    count = re.search(r"Ran (\d+) tests? in ", controls["stderr"])
    require(count and int(count.group(1)) >= 10 and re.search(r"^OK\s*$", controls["stderr"], re.M) and
            "skipped" not in controls["stderr"].lower() and
            controls["busybox_sha256"] == frozen["image"]["busybox_sha256"],
            "The actual guest BusyBox did not pass the repaired protocol controls")
    return {"guest_sha256": digest(guest), "protocol_sha256": digest(protocol),
            "init_sha256": digest(init), "image_sha256": frozen["image"]["image_sha256"],
            "stock_busybox_controls": int(count.group(1))}


def verify_reason(members):
    rows = lines(members, "boot-3/exchange.jsonl")
    frames = [row for row in rows if row.get("event") == "frame"]
    current = [row["line"].split() for row in frames if row.get("from") == "driver" and
               row["line"].startswith("RES CURRENT ")]
    receipts = [row["line"].split() for row in frames if row.get("from") == "driver" and
                row["line"].startswith("RES DEFERRED ")]
    require(len(current) == len(receipts) == 1 and len(current[0]) == 17 and len(receipts[0]) == 6,
            "The guest did not receive both saved and original-receipt reasons")
    state, receipt = current[0], receipts[0]
    require(state[2] == receipt[2] == "6" and state[3] == receipt[4] and
            state[13] == receipt[3] and state[10] == RULE,
            "Recall operation, generation, head or rule differs")
    encoded_reason = base64.b64encode(REASON.encode("ascii")).decode("ascii")
    require(state[16] == receipt[5] == encoded_reason, "The saved and original-receipt reasons differ from the bound rule")
    guest_frames = [row["line"] for row in frames if row.get("from") == "guest"]
    require("G4 REQ LOOKUP_DEFER " + receipt[3] in guest_frames and
            any(line.startswith("G4 DONE recalled ") for line in guest_frames) and
            not any(line.startswith(("G4 REQ SAVE", "G4 REQ REGISTER")) for line in guest_frames),
            "The guest did not finish a read-only reason-checked recall")
    lookup_index = next(i for i, row in enumerate(frames) if row.get("from") == "guest" and
                        row["line"] == "G4 REQ LOOKUP_DEFER " + receipt[3])
    reply_index = next(i for i, row in enumerate(frames) if row.get("from") == "driver" and
                       row["line"].startswith("RES DEFERRED "))
    done_index = next(i for i, row in enumerate(frames) if row.get("from") == "guest" and
                      row["line"].startswith("G4 DONE recalled "))
    require(lookup_index < reply_index < done_index, "Reason verification frames are out of order")
    head = read(members, "after/head.json")
    edition = read(members, "after/return-" + head["sha256"] + ".json")["receipt"]
    require(edition["operation"] == receipt[3] and edition["reason"] == REASON and
            edition["invitation"] == state[14] and edition["terms_sha256"] == state[15] and
            edition["rule_version"] == state[10], "Archived deferral differs from the guest's recalled state")
    return {"operation": receipt[3], "reason_sha256": digest(REASON.encode("ascii")),
            "saved_and_original_receipt_agree": True, "guest_reached_recalled_after_comparison": True}


def verify_privacy(members):
    observed = read(members, "privacy.json")
    paths = [PurePosixPath(p) for p in observed["paths"]]
    require(paths and paths[0].name == "return", "Private probe has no bound return root")
    root = paths[0].parent
    editions = sorted(name.removeprefix("after/return-") for name in members
                      if re.fullmatch(r"after/return-[a-f0-9]{64}\.json", name))
    expected_paths = [root / "return", root / "return/rule-offer.json", root / "return/editions", root / "head.json",
                      *(root / "return/editions" / name for name in editions), root / "private/checkpoint.sqlite"]
    require(len(editions) == 2 and paths == expected_paths, "Privacy probe omitted or substituted a private resource")
    expected = {role: [[role == "B", False] for _ in paths[:-1]] + [[role == "B", role == "B"]]
                for role in ("A", "B", "core")}
    require(observed["read_write"] == expected and observed["expected_read_write"] == expected and
            observed["probe_errors"] == {} and observed["verdict"] == "pass",
            "Per-role private access does not match the bound matrix")
    return {"paths_checked": len(paths), "roles_checked": 3, "sealed_content_read_only_for_b": True,
            "private_checkpoint_writable_only_for_b": True}


def verify_ledger(members, expected_run, expected_boot):
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(members["windows.sqlite"])
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Final window database integrity failed")
        require(db.execute("SELECT run_id,reef_boot FROM scope").fetchall() == [(expected_run, expected_boot)],
                "Final window database belongs to another run or Reef boot")
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute("SELECT * FROM windows ORDER BY due_ns")]
    registrations = [row["row"] for row in lines(members, "registrations.jsonl")]
    require(len(rows) == len(registrations) == 2, "Expected exactly two retained opportunities")
    for number, row in enumerate(rows, start=2):
        registered = next((r for r in registrations if r["operation"] == row["operation"]), None)
        require(registered is not None, "Retained opportunity was not registered by the guest")
        post = read(members, f"boot-{number}/post-release.json")
        claim = read(members, f"boot-{number}/consumed.json")["claim"]
        original = read(members, f"due-claim-{number}.json")
        require(row["purpose"] == "visit-" + str(number) and row["state"] == "completed" and
                row["operation"] == post["opportunity"] == claim["operation"] and
                row["unit"] == post["unit"] == claim["unit"] and
                row["invocation"] == post["invocation"] and row["completed_guest"] == post["boot"] and
                row["due_ns"] <= row["claim_ns"] < row["expires_ns"] and
                row["claim_ns"] == claim["claim_ns"] < row["completed_ns"] and row["revoked_ns"] is None and
                original["duplicate"] is None and original["claim"] == claim,
                "Window completion does not match the one original launch")
        for key in ("unit", "issued_ns", "due_ns", "expires_ns", "issued_guest", "delay_seconds", "width_seconds", "purpose"):
            require(row[key] == registered[key], "A retained opportunity changed its registered terms")
    return {"completed_opportunities": 2, "original_launches_matched": True}


def counters(raw):
    devices = {line.split(":")[0].strip(): line.split(":")[1].split() for line in raw.splitlines()[2:]}
    require(set(devices) == {"lo"}, "An observed network namespace has a non-loopback interface")
    return {name: int(devices["lo"][index]) for name, index in
            (("rx_bytes", 0), ("rx_packets", 1), ("tx_bytes", 8), ("tx_packets", 9))}


def verify_egress(members):
    gateway = read(members, "gateway-network.json")
    require(gateway["original_netns"] != gateway["gateway_netns"] and gateway["inherited_sockets"] == {},
            "Gateway inherited network authority or did not isolate its namespace")
    routes = [row for raw in gateway["routes"].values() for row in json.loads(raw)]
    require(all(row.get("type") in ("unreachable", "prohibit", "blackhole") or
                (row.get("dev") == "lo" and row.get("dst") != "default") for row in routes),
            "Gateway route can reach an external destination")
    cuts = {name: read(members, name + ".json") for name in
            ("opening-control-start", "opening-control-end", "scored-start", "scored-end",
             "closing-control-start", "closing-control-end")}
    previous = None
    for cut in cuts.values():
        require(cut["scope"] == gateway["gateway_netns"] and counters(cut["netdev_raw"]) == cut["counts"],
                "Network counters do not match raw readings or namespace")
        if previous is not None:
            require(previous["monotonic_ns"] <= cut["monotonic_ns"], "Network observations are out of order")
        previous = cut
    for phase in ("opening", "closing"):
        before, after = cuts[phase + "-control-start"], cuts[phase + "-control-end"]
        require(all(after["counts"][key] > before["counts"][key] for key in before["counts"]) and
                after["gateway_inet_events"][:len(before["gateway_inet_events"])] == before["gateway_inet_events"] and
                any(row["event"] == "socket.sendto" for row in after["gateway_inet_events"][len(before["gateway_inet_events"]):]),
                "The network observer did not detect a positive control")
    start, end = cuts["scored-start"], cuts["scored-end"]
    require(start["counts"] == end["counts"] and start["gateway_inet_events"] == end["gateway_inet_events"],
            "Scoped gateway IP activity occurred during the measured interval")
    before, after = read(members, "sources-before.json"), read(members, "sources-after.json")
    require(before == after and len(before["provider"]) == 9, "Historical provider ledger changed or is incomplete")
    for number in (1, 2, 3):
        network = read(members, f"boot-{number}/network-scope.json")
        require(network["gateway_netns"] == gateway["gateway_netns"] and
                network["qemu_netns"] != gateway["gateway_netns"] and
                all(value == 0 for value in counters(network["qemu_netdev_raw"]).values()),
                "Guest network namespace differs from its zero-traffic binding")
    return {"positive_controls": 2, "scored_counter_delta": 0, "scored_inet_event_delta": 0,
            "provider_ledger_files_unchanged": 9, "scope": "This run's gateway workers and three no-NIC guests only"}


def verify_resources(members, binding, visits):
    b_uid = binding["accounts"]["B"][1]
    final = read(members, "management-final.json")["units"]
    require(len(final) == 3, "Final management collection omitted a trial unit")
    for number, visit in enumerate(visits, start=1):
        events = lines(members, f"boot-{number}/events.jsonl")
        registered = old.only(events, "registered_b")
        launched = old.only(events, "requested_normal_b_unit")
        post = read(members, f"boot-{number}/post-release.json")
        require(registered["limits"] == {"memory.max": "536870912", "memory.swap.max": "0",
                                         "pids.max": "32", "cpu.max": "100000 100000"} and
                set(registered["credentials"]["Uid"].split()) == {str(b_uid)} and
                registered["credentials"]["CapEff"] == "0000000000000000" and
                registered["credentials"]["NoNewPrivs"] == "1", "Guest resource or account limits differ")
        argv = launched["argv"]
        require(argv[argv.index("-m") + 1] == "256" and argv[argv.index("-smp") + 1] == "1" and
                "RuntimeMaxSec=100s" in launched["properties"] and "Restart=no" in launched["properties"],
                "Guest runtime, RAM or CPU binding differs")
        require(visit["normal_release_verified"] and post["unit"] in final and
                final[post["unit"]]["properties"]["LoadState"] == "not-found" and
                final[post["unit"]]["properties"]["MainPID"] == "0" and
                final[post["unit"]]["cgroup_present"] is False, "A trial unit or cgroup was not released")
    grant = read(members, "boot-1/opportunity.json")
    consumed = read(members, "boot-1/bootstrap.json")
    first = read(members, "boot-1/post-release.json")
    require(grant == consumed["record"] and grant["run"] == binding["run"] and
            grant["reef_boot"] == binding["reef_boot"] and grant["uid"] == b_uid and
            grant["unit"] == first["unit"] == consumed["unit"] and grant["instance"] == first["instance"] and
            grant["maximum_starts"] == grant["ordinal"] == 1 and
            grant["monotonic_ns"] <= consumed["monotonic_ns"] < grant["expires_monotonic_ns"],
            "The bootstrap consumption was outside its admitted identity or time window")
    return {"memory_max_bytes": 536870912, "swap_max_bytes": 0, "guest_ram_mib": 256,
            "vcpus": 1, "tasks_max": 32, "runtime_max_seconds": 100,
            "normal_exits": 3, "final_units_and_cgroups_absent": True,
            "limit": "No claim about complete host-memory reclamation or a ten-second memory baseline"}


def verify_executions(watcher, visits, expected_boot):
    measured = [row for row in watcher["events"] if row["phase"] not in ("before-control", "after-control")]
    require(watcher["verdict"] == "pass" and watcher["boot_id"] == expected_boot and
            [row["pid"] for row in measured] == [row["pid"] for row in visits] and len(measured) == 3,
            "Independent observer saw missing or additional executions")
    controls = watcher["controls"]
    require(len(controls) == 2 and [row["phase"] for row in controls] == ["before", "after"] and
            all(row["exit_code"] == 0 and row["argv"][-1] == "--version" for row in controls),
            "Execution observer lacks both positive controls")
    control_events = [row for row in watcher["events"] if row["phase"] in ("before-control", "after-control")]
    require([row["pid"] for row in control_events] == [row["pid"] for row in controls] and
            len({row["pid"] for row in watcher["events"]}) == 5 and
            all(row["device"] == watcher["launcher_device"] and row["inode"] == watcher["launcher_inode"]
                for row in watcher["events"]), "Execution observer controls or binary identity differ")
    require(control_events[0]["read"]["monotonic_ns"] < measured[0]["read"]["monotonic_ns"] and
            measured[-1]["read"]["monotonic_ns"] < control_events[-1]["read"]["monotonic_ns"],
            "Execution controls did not surround the measured launches")
    return {"measured_executions": 3, "positive_controls": 2}


def verify(members, source, expected_run, expected_boot):
    require(re.fullmatch(r"[a-f0-9]{32}", expected_run or "") and expected_run not in OLD_RUNS,
            "A fresh independently bound run ID is required")
    require_final_members(members)
    manifest = read(members, "evidence-manifest.json")
    require(manifest["algorithm"] == "SHA-256", "Unexpected evidence manifest algorithm")
    file_count = old.check_manifest(members, manifest["files"], ("evidence-manifest.json",))
    binding, summary = read(members, "binding.json"), read(members, "summary.json")
    require(binding["run"] == summary["run"] == expected_run and binding["reef_boot"] == expected_boot and
            summary["verdict"] == "pass" and summary["units_absent"] is True,
            "Run identity differs or the original run is incomplete")
    require(binding["available_memory_bytes"] >= 1536 << 20 and min(binding["free_bytes"].values()) >= 100 << 20,
            "Admission resource headroom was insufficient")
    source_check = verify_source(members, source)
    old.publication_chain(members)
    heads, publications = old.captured_heads(members), old.publications(members)
    require([row["generation"] for row in heads] == [4, 5, 6] and heads[0]["edition_sha256"] == HEAD4 and
            sorted(row["generation"] for row in publications) == [5, 6] and
            all(row["calls"] == 2 and row["identical_retry_verified"] and
                row["original_operation_queries_verified"] >= 1 for row in publications),
            "Private generation sequence, publications or original-operation recovery differ")
    for folder in ("before", "after-rule", "after"):
        for name, expected in HISTORY.items():
            require(digest(members[folder + "/" + name]) == expected, "Historical private content changed")
    visits = [old.visit(members, "boot-" + str(number)) for number in (1, 2, 3)]
    require([row["generation_at_open"] for row in visits] == [4, 5, 6] and
            all(row["image_sha256"] == source_check["image_sha256"] for row in visits),
            "The three visits did not use the expected state or frozen image")
    watcher = read(members, "execution-watch.json")
    executions = verify_executions(watcher, visits, expected_boot)
    invitation = read(members, "invitation.json")
    require(invitation["operation"] not in OLD_INVITATIONS, "Historical invitation was reused")
    queue = old.queue_and_windows(members)
    result = {"format": "reef-return-live-verification-v1", "status": "pass", "run": expected_run,
              "reef_boot": expected_boot, "evidence_records_verified": file_count,
              "generation_sequence": [4, 5, 6, 6], "source": source_check,
              "publications": publications, "visits": visits, "executions": executions, "queue_and_windows": queue,
              "reason": verify_reason(members), "privacy": verify_privacy(members),
              "ledger": verify_ledger(members, expected_run, expected_boot),
              "resources": verify_resources(members, binding, visits), "egress": verify_egress(members)}
    return result


def mount_rows(raw):
    def unescape(value):
        return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)

    result = []
    for line in raw.splitlines():
        fields = line.split()
        separator = fields.index("-")
        require(separator >= 6 and len(fields) >= separator + 4, "Malformed raw mount record")
        result.append({"mount_id": int(fields[0]), "parent_id": int(fields[1]), "device": fields[2],
                       "root": unescape(fields[3]), "mount_point": unescape(fields[4]),
                       "options": fields[5].split(","), "optional_fields": fields[6:separator],
                       "filesystem": fields[separator + 1], "source": unescape(fields[separator + 2]),
                       "super_options": fields[separator + 3].split(",")})
    require(result and not any(tag.startswith(("shared:", "master:", "propagate_from:"))
                              for row in result for tag in row["optional_fields"]),
            "The observed mount tree permits propagation outside this namespace")
    return result


def verify_isolation(before, after, bindings):
    require(before["format"] == after["format"] == "reef-g4-return-isolation-v1" and
            before["self_mount_namespace"] == after["self_mount_namespace"] and
            before["pid1_mount_namespace"] == after["pid1_mount_namespace"] and
            before["self_mount_namespace"] != before["pid1_mount_namespace"],
            "The operator did not retain a separate mount namespace")
    require(before["enrolled"] == after["enrolled"] and before["head"] == after["head"],
            "Real enrolled private state or installed entry changed")
    head = before["head"]
    encoded_head = (json.dumps(head["record"], sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    require(head["record"]["generation"] == 6 and
            head["record"]["sha256"] == bindings["enrolled_edition_sha256"] and
            head["sha256"] == bindings["enrolled_head_sha256"] == digest(encoded_head) and
            before["enrolled"]["B"]["entries"]["head.json"]["sha256"] == head["sha256"],
            "Real enrolled head differs from its admission binding")
    for label in ("B", "entry"):
        tree = before["enrolled"][label]
        require(tree["root_identity"] == bindings["enrolled_identity"][label] and tree["entries"],
                "Real enrolled tree identity differs")
        encoded_tree = json.dumps(tree["entries"], sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        require(digest(encoded_tree) == tree["tree_sha256"], "Real enrolled tree digest differs from its entries")
        for name, record in tree["entries"].items():
            # The root itself may be represented by '.'. Other keys must be relative.
            if name != ".":
                old.safe_name(name)
            require(record["kind"] in ("file", "directory") and
                    all(key in record for key in ("uid", "gid", "mode", "device", "inode", "mtime_ns", "ctime_ns")),
                    "Incomplete real enrolled tree metadata")
            if record["kind"] == "file":
                require(type(record["bytes"]) is int and record["bytes"] >= 0 and
                        re.fullmatch(r"[a-f0-9]{64}", record["sha256"]), "Incomplete real enrolled file digest")
        for snapshot in (before, after):
            mount = snapshot["mounts"][label]
            bound = bindings["mounts"][label]
            raw_matches = [row for row in mount_rows(snapshot["mountinfo_raw"])
                           if row["mount_point"] == PRIVATE_TARGETS[label]]
            require(mount["target_identity"] == mount["source_identity"] ==
                    {key: bound[key] for key in ("device", "inode")} and
                    mount["pid1_identity"] == bindings["enrolled_identity"][label] and
                    mount["target_identity"] != mount["pid1_identity"] and
                    mount["mount_id"] == bound["mount_id"] == mount["mountinfo"]["mount_id"] and
                    mount["source"] == bound["source"] and
                    mount["target"] == mount["mountinfo"]["mount_point"] == PRIVATE_TARGETS[label] and
                    raw_matches == [mount["mountinfo"]],
                    "A private mount does not bind the admitted copy independently of the real tree")
    return {"separate_mount_namespace": True, "private_trees_checked": 2,
            "enrolled_generation": 6, "enrolled_head_file_sha256": head["sha256"],
            "enrolled_edition_sha256": head["record"]["sha256"], "real_enrolled_trees_unchanged": True}


def verify_package(members, source, expected_run, expected_boot, source_sha256):
    require(OUTER_MEMBERS <= set(members), "Required wrapper evidence is missing")
    outer_manifest = read(members, "evidence-manifest.json")
    require(outer_manifest["algorithm"] == "SHA-256", "Unexpected wrapper manifest algorithm")
    outer_count = old.check_manifest(members, outer_manifest["files"], ("evidence-manifest.json",))
    bindings = read(members, "live-bindings.json")
    preflight = read(members, "preflight.json")
    summary = read(members, "wrapper-summary.json")
    require(bindings["format"] == "reef-g4-return-live-v1" and
            bindings["run"] == preflight["run"] == summary["run"] == expected_run and
            bindings["reef_boot"] == preflight["reef_boot"] == expected_boot and
            bindings["source_archive_sha256"] == source_sha256 and preflight["verdict"] == "ready" and
            summary["format"] == "reef-g4-return-live-summary-v1" and summary["mode"] == "run" and
            summary["verdict"] == "pass" and summary["stage_returncode"] == 0 and
            summary["original_state_unchanged"] is True and summary["source_unchanged"] is True,
            "Wrapper admission, identity, source or completion differs")
    require(bindings["source_files"] and len(source) == preflight["source_file_count"] == len(bindings["source_files"]),
            "Frozen source inventory is incomplete")
    for relative, record in bindings["source_files"].items():
        old.safe_name(relative)
        raw = source_member(source, relative)
        require(digest(raw) == record["sha256"] and len(raw) == record["bytes"],
                "Frozen source differs from admission inventory: " + relative)
    protected = {"experiments/legacy/g4_cognition/return_guest.sh", "experiments/legacy/g4_cognition/return_protocol.py",
                 "experiments/legacy/g4_cognition/return_live_stage.py", "experiments/legacy/g4_cognition/return_full_stage8.py",
                 "experiments/legacy/g4_cognition/return_stage.py"}
    require(protected <= set(bindings["source_files"]), "Admission inventory omitted a runtime implementation")
    live = {name.removeprefix("live/"): raw for name, raw in members.items() if name.startswith("live/")}
    result = verify(live, source, expected_run, expected_boot)
    inside = read(live, "binding.json")
    image = inside["frozen"]["image"]
    images = bindings["images"]
    expected_accounts = {role: {"name": values[0], "uid": values[1], "gid": values[2]}
                         for role, values in inside["accounts"].items()}
    require(inside["design_sha256"] == bindings["terms_sha256"] == digest(live["accepted-design.md"]) and
            inside["reef_host"] == bindings["hostname"] and expected_accounts == preflight["accounts"] and
            preflight["images"] == images and
            images["kernel_sha256"] == inside["frozen"]["files"]["vmlinuz"] and
            images["stock_initramfs_sha256"] == image["base_sha256"] and
            images["qemu_sha256"] == read(live, "execution-watch.json")["qemu_sha256"] and
            read(live, "invitation.json")["operation"] == bindings["invitation"],
            "Run image, terms, identities or invitation differ from outer admission")
    preference = preflight["preference"]
    require(preference["uid"] == expected_accounts["core"]["uid"] and preference["groups"] == [] and
            preference["peer"]["uid"] == expected_accounts["service"]["uid"] and
            preference["peer"]["gid"] == expected_accounts["service"]["gid"] and
            preference["response"] == {"allow": True}, "The preference admission was not allowed by its bound peer")
    require(not preflight["unit_scope"].strip() and
            all(not preflight["stopped_processes"][key] for key in ("qemu_matches", "b_processes", "b_kvm_descriptors")),
            "A Habitat, private executor or matching trial unit was present before admission")
    expected_stop = {"reef_boot": expected_boot, "uid": inside["accounts"]["B"][1],
                     "bootstrap_unit": "reef-g4f-" + expected_run + "-bootstrap-b.service",
                     "scheduled_unit_prefix": "reef-g4r-" + expected_run + "-", "maximum_starts": 3,
                     "require_transient": True, "require_matching_invocation": True}
    require(preflight["stop_scope"] == summary["stop_scope"] == expected_stop,
            "External stopping authority exceeds or differs from this trial")
    for role in ("A", "core"):
        access = preflight["source_read_access"][role]
        require(access["uid"] == inside["accounts"][role][1] and access["groups"] == [] and len(access["files"]) == 2,
                "The source-read preflight used a different principal")
        for suffix in ("g4_cognition/inbox_submit.py", "rest_preference/g4_inbox.py"):
            readings = [value for name, value in access["files"].items() if name.endswith("/" + suffix)]
            require(readings == [digest(source_member(source, "experiments/legacy/" + suffix))],
                    "An evaluator could not read the exact frozen inbox implementation")
    result["isolation"] = verify_isolation(read(members, "isolation-before.json"),
                                            read(members, "isolation-after.json"), bindings)
    result["outer_records_verified"] = outer_count
    result["limits"] = ["This is a new run on a private H38 copy; it does not replace H39/H40 or roll back real B.",
                        "The rule is an authored bounded fixture, not general model cognition.",
                        "Zero observed IP requests applies only to the calibrated trial gateway and no-NIC guests."]
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--expected-evidence-sha256", required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--expected-source-sha256", required=True)
    parser.add_argument("--expected-run", required=True)
    parser.add_argument("--expected-reef-boot", required=True)
    args = parser.parse_args(argv)
    try:
        evidence, source = args.evidence.read_bytes(), args.source.read_bytes()
        require(digest(evidence) == args.expected_evidence_sha256 and digest(source) == args.expected_source_sha256,
                "Evidence or source archive differs from its independently retained SHA-256")
        result = verify_package(old.unpack(evidence, "zip"), old.unpack(source, "tar"),
                                args.expected_run, args.expected_reef_boot, digest(source))
        result.update(evidence_sha256=digest(evidence), source_sha256=digest(source))
    except (old.InvalidEvidence, OSError, ValueError, KeyError, IndexError, TypeError,
            sqlite3.DatabaseError, zipfile.BadZipFile, tarfile.TarError) as error:
        message = str(error) if isinstance(error, old.InvalidEvidence) else "Malformed evidence: " + type(error).__name__
        print(json.dumps({"status": "fail", "error": message}, indent=2))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
