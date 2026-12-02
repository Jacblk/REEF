"""Independently audit native Habitat and live-provider recovery evidence."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"

from verification.task_lifecycle.verify_recovery_proof import candidate_adoption, canonical, decoded, digest, json_lines, load, memory, messages, requests_and_dispatches, require, rows, verify_outer_boot, windows


try:
    from .source_layout import validate_source_layout
except ImportError:
    from source_layout import validate_source_layout


ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
FAULTS = (
    "before-dispatch:cognition", "after-dispatch:cognition", "after-outcome:1", "after-claim:2",
    "after-dispatch:result", "after-outcome:2", "after-release-record:2", "after-dispatch:ack",
    "after-dispatch:completion", "after-summary-record",
)
PRESERVED = ("reef_boot", "hostname", "bios_uuid", "identities", "source_files", "source_sha256",
             "entry_files", "head", "head_file_sha256", "rule_ref", "enrolled_inventory", "entry_inventory", "images")


def sealed(root, manifest):
    require(manifest.get("format") == "reef-live-supervisor-recovery-proof-v1"
            and manifest.get("mode") == "native-habitat" and manifest.get("provider_mode") == "live"
            and manifest.get("scenario") == "INTEGRATED" and manifest.get("expected_state") == "completed"
            and manifest.get("fault_points") == list(FAULTS), "Unsupported live recovery evidence")
    members = manifest.get("members")
    require(type(members) is dict and members, "Live sealed members are missing")
    actual = {path.relative_to(root).as_posix(): path for path in root.rglob("*")
              if path.is_file() and path.name != "manifest.json"}
    require(set(actual) == set(members), "Live proof inventory differs")
    for name, record in members.items():
        path = actual[name]
        require(not path.is_symlink() and record == {"bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}, "Live sealed member bytes differ")
    inventory = load(root / "source-manifest.json")
    try:
        validate_source_layout(root, manifest, inventory)
    except ValueError as error:
        require(False, str(error))
    for name, record in inventory.items():
        path = root / "source" / name
        require(path.is_file() and not path.is_symlink()
                and record == {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
                "Live frozen source differs")
    run = load(root / "run.json")
    require(run["format"] == "reef-integrated-task-run-v1" and run["provider_mode"] == "live"
            and run["run_id"] == manifest["run_id"] and run["task_id"] == manifest["task_id"]
            and run["reef_boot"] == manifest["reef_boot"] and run["source_sha256"] == manifest["source_sha256"]
            and run["source_files"] == inventory and digest(inventory) == run["source_sha256"]
            and run["images"]["controller_sha256"] == manifest["controller_sha256"]
            and run["limits"] == manifest["limits"] and run["limits"]["starts"] == 3
            and run["limits"]["provider_calls"] == 1 and run["scope"] == run["run_id"] + ":" + run["reef_boot"]
            and verify_outer_boot(run), "Live run identity or current outer boot differs")
    require(hashlib.sha256((root / "source/experiments/task_lifecycle/task_guest.sh").read_bytes()).hexdigest()
            == manifest["controller_sha256"], "Live controller bytes differ")
    supervisor = "experiments/task_lifecycle/task_recovery.py"
    require(run["source_files"][supervisor]["sha256"] == manifest["supervisor_source_sha256"],
            "Live supervisor source binding differs")
    return run


def native_identity(root, run):
    admission = load(root / "admission.json")
    after = load(root / "native-after.json")
    preserved = load(root / "native-preservation.json")
    require(set(preserved) == set(PRESERVED), "Native preservation fields differ")
    for key in PRESERVED:
        require(canonical(admission[key]) == canonical(after[key])
                and canonical(preserved[key]) == canonical({"before": admission[key], "after": after[key],
                                                           "preserved": True}),
                "Native preservation differs: " + key)
    require(admission["hostname"] == run["hostname"] == "reef-core-01"
            and admission["identities"] == run["identities"] and admission["images"] == run["images"]
            and admission["entry_files"] == run["entry_files"]
            and admission["enrolled_inventory"]["tree_sha256"] == run["enrolled_inventory_sha256"]
            and admission["head_file_sha256"] == run["head_file_sha256"], "Native admission differs")
    require(Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower() == run["bios_uuid"],
            "Native BIOS identity differs")
    authority = load(root / "authority.json")
    require(authority["format"] == "reef-supervisor-authority-v1" and authority["run_id"] == run["run_id"]
            and authority["authorized"] is True and authority["revoked"] == []
            and authority["manifest_sha256"] == hashlib.sha256((root / "run.json").read_bytes()).hexdigest(),
            "Live current authority differs")
    report = load(root / "native-execution.json")
    require(report["verdict"] == "pass" and report["boot_id"] == run["reef_boot"]
            and report["b_uid"] == run["identities"]["B"]["uid"]
            and report["qemu_sha256"] == run["images"]["qemu_sha256"]
            and report["kvm_device"]["gid"] == run["identities"]["kvm_gid"]
            and report["closed"] and report["armed"], "Native execution observation is incomplete")
    for checkpoint in report["checkpoints"]:
        require(not checkpoint["qemu_matches"] and not checkpoint["b_kvm_descriptors"]
                and all("populated 0" in lines for lines in checkpoint["b_leaves"].values())
                and all(len(row) >= 4 and row[2] in ("inactive", "failed")
                        for row in checkpoint["systemd_units"]), "Unexpected native execution remains")
    controls = report["controls"]
    require([row["phase"] for row in controls] == ["before", "after"], "Native observer controls differ")
    for control in controls:
        require(control["uid"] == control["gid"] and control["uid"] not in (0, report["b_uid"])
                and control["supplementary_groups"] == [] and control["exit_code"] == 0
                and control["version"].startswith("QEMU emulator version "), "Native observer control identity differs")
    ready = load(root / "connector-ready.json")
    stat = (Path("/proc") / str(ready["pid"]) / "stat").read_text()
    current_start = stat[stat.rfind(") ") + 2:].split()[19]
    require(ready["run_id"] == run["run_id"] and ready["process_start"] == current_start
            and report["connector_pid"] == ready["pid"] and report["connector_process_start"] == current_start,
            "The original connector did not survive through independent audit")
    return report


def native_workers(root, run):
    records = json_lines(root / "observations/workers.jsonl")
    require(records, "Native identity-worker evidence is missing")
    for row in records:
        expected = run["identities"][row["role"]]
        identity = row["observed_identity"]
        require(row["requested_uid"] == identity["uid"] == expected["uid"]
                and row["requested_gid"] == identity["gid"] == expected["gid"]
                and identity["groups"] == [] and row["returncode"] == 0 and not row["stderr"]
                and not row.get("exception_type") and not row.get("timed_out"),
                "Native worker identity or normal exit differs")
    for action in ("send_request", "send_acknowledgement"):
        operation = run["operations"]["request" if action == "send_request" else "acknowledgement"]
        require(any(row["role"] == "A" and row["request"]["mode"] == "messaging"
                    and row["request"]["request"].get("method") == "execute"
                    and row["request"]["request"]["command"]["action"] == action
                    and row["request"]["request"]["command"]["operation_id"] == operation
                    and row["reply"]["status"] == "known"
                    for row in records), "Native A worker operation is missing: " + action)
    for mode in ("memory", "messaging"):
        require(any(row["role"] == "B" and row["request"]["mode"] == mode and row["reply"]["status"] == "known"
                    for row in records), "Native B worker mode is missing: " + mode)
    transports = json_lines(root / "observations/message-transport.jsonl")
    require(transports and all(row.get("peer", {}).get("uid") in
                               (run["identities"]["A"]["uid"], run["identities"]["B"]["uid"])
                               and row.get("peer", {}).get("gid") in
                               (run["identities"]["A"]["gid"], run["identities"]["B"]["gid"])
                               for row in transports), "Unauthenticated message-transport principal found")
    entries = json_lines(root / "observations/entry-workers.jsonl")
    require(entries and all(row.get("observed_identity", {}).get("uid") == run["identities"]["B"]["uid"]
                            and row.get("observed_identity", {}).get("gid") == run["identities"]["B"]["gid"]
                            and row.get("observed_identity", {}).get("groups") == []
                            and row.get("returncode") == 0 and not row.get("stderr")
                            for row in entries), "Native enrolled-entry reader identity differs")


def process_records(root, run):
    supervisors = rows(root, "supervisor.sqlite", "SELECT * FROM supervisors ORDER BY sequence")
    harness = json_lines(root / "harness-processes.jsonl")
    harness = [row for row in harness if row.get("kind") == "supervisor"]
    require(len(harness) == len(supervisors) == len(FAULTS) + 2
            and len({row["pid"] for row in supervisors}) == len(supervisors),
            "Live independent supervisor process inventory differs")
    by_pid = {row["pid"]: row for row in supervisors}
    kills = [row for row in harness if row["externally_killed"]]
    require([row["point"] for row in kills] == list(FAULTS), "Live fault chain differs")
    for row in harness:
        original = by_pid.get(row["pid"])
        require(original is not None and row["before"]["MainPID"] == str(row["pid"])
                and (row["before"]["InvocationID"] == row["after"]["InvocationID"]
                     or (row["after"]["InvocationID"] == "" and row["after"]["LoadState"] == "not-found")),
                "Systemd and supervisor PID identities differ")
        require(row["before"]["ControlGroup"] == "/system.slice/" + row["unit"]
                and row["before"]["NoNewPrivileges"] == "yes", "Native supervisor unit confinement differs")
        credentials = row["before"].get("credentials")
        if credentials is None:
            require(row["before"]["User"] == row["before"]["Group"] == "",
                    "Native supervisor default-root identity is missing")
        else:
            require(credentials["Uid"] == credentials["Gid"] == "0 0 0 0" and credentials["NoNewPrivs"] == "1",
                    "Native supervisor process credentials differ")
        journal = load(root / "processes" / (row["label"] + ".json"))
        require(journal["unit"] == row["unit"]
                and hashlib.sha256(journal["journal"].encode()).hexdigest() == row["journal_sha256"],
                "Supervisor journal bytes differ")
        if row["externally_killed"]:
            hold = row["hold"]
            require(row["pidfd_exit"] is True and row["returncode"] == -9
                    and hold["pid"] == row["pid"] and hold["process_start"] == original["process_start"]
                    and hold["supervisor_id"] == original["supervisor_id"] and hold["point"] == row["point"]
                    and hold["created_ns"] <= row["recorded_ns"] and row["after"]["MainPID"] == "0"
                    and row["after"]["ExecMainStatus"] == "9" and row["after"]["Result"] == "signal"
                    and "status=9/KILL" in journal["journal"], "Real supervisor SIGKILL is not established")
        else:
            require(row["returncode"] == 0 and row["after"]["Result"] == "success"
                    and row["after"]["ExecMainStatus"] == "0", "Final live supervisor did not exit normally")
    guests = rows(root, "connector.sqlite", "SELECT * FROM guests ORDER BY visit")
    visits = rows(root, "supervisor.sqlite", "SELECT * FROM visits ORDER BY visit")
    require(len(guests) == len(visits) == 3 and len({row["pid"] for row in guests}) == 3
            and len({row["guest_boot"] for row in guests}) == 3, "Live original B-start inventory differs")
    for guest, visit in zip(guests, visits):
        for key in ("visit", "launch_operation", "guest_boot", "unit", "invocation", "state"):
            require(guest[key] == visit[key], "Live supervisor/connector visit identity differs")
        require(guest["launch_operation"] == run["operations"][
            "bootstrap" if guest["visit"] == 1 else "visit-" + str(guest["visit"])]
            and guest["state"] == "released" and guest["release"] is not None, "Replacement or unreleased guest found")
        release = decoded(guest["release"])
        require(release["normal"] is True and release["returncode"] == 0 and release["process_absent"] is True
                and release["guest_boot"] == guest["guest_boot"] and release["unit"] == guest["unit"]
                and release["invocation"] == guest["invocation"]
                and release["management"]["LoadState"] == "not-found"
                and not (Path("/proc") / str(guest["pid"])).exists(), "Normal original QEMU release differs")
        for kind, final in (("guest-release-management", False), ("guest-release-final", True)):
            records = rows(root, "connector.sqlite", "SELECT data FROM events WHERE kind=?", (kind,))
            matched = [decoded(row["data"])["management"] for row in records
                       if decoded(row["data"])["visit"] == guest["visit"]]
            require(len(matched) == 1, "Core management observation is missing")
            management = matched[0]
            require(management["uid"] == run["identities"]["core"]["uid"] and management["groups"] == [],
                    "Core management identity differs")
            if final:
                require(management["properties"]["LoadState"] == "not-found"
                        and management["cgroup_present"] is False, "Final native unit was not removed")
            else:
                require(management["properties"]["Result"] == "success"
                        and management["properties"]["SubState"] == "exited"
                        and management["properties"]["MainPID"] == "0"
                        and management["properties"]["InvocationID"] == guest["invocation"],
                        "Native normal-exit management evidence differs")
    return supervisors, kills, guests, visits


def native_habitat(root, run, guests, execution):
    allowed_pids = {row["pid"] for row in guests}
    control_pids = {row["pid"] for row in execution["controls"]}
    for event in execution["events"]:
        require(event["pid"] in allowed_pids | control_pids and event["mask"] == 4096
                and (event["pid"] not in allowed_pids or event["phase"] == "expected normal B execution"),
                "Unexpected QEMU execution observed")
    for guest in guests:
        visit, pid, unit = guest["visit"], guest["pid"], guest["unit"]
        folder = root / ("boot-" + str(visit))
        events = json_lines(folder / "events.jsonl")
        requested, = [row for row in events if row.get("event") == "requested_normal_b_unit"]
        registered, = [row for row in events if row.get("event") == "registered_b"]
        qmp, = [row for row in events if row.get("event") == "recovery_qmp_identity"]
        released, = [row for row in events if row.get("event") == "released_original_b"]
        instance = requested["instance"]
        require(requested["unit"] == registered["unit"] == qmp["unit"] == released["unit"] == unit
                and registered["pid"] == pid and registered["start_ticks"] == guest["process_start"]
                and registered["status"]["MainPID"] == str(pid)
                and registered["status"]["InvocationID"] == guest["invocation"]
                and registered["status"]["ActiveState"] == "active", "QEMU/unit/process identity differs")
        require(qmp["query_uuid"] == {"UUID": instance} and qmp["query_name"] == {"name": unit[:-8]}
                and qmp["query_kvm"] == {"enabled": True, "present": True}
                and qmp["query_status"].get("running") is True and qmp["query_block"] == [],
                "Authenticated QMP identity, pause state, KVM, or devices differ")
        require("-uuid" in requested["argv"] and requested["argv"][requested["argv"].index("-uuid") + 1] == instance
                and requested["kernel_sha256"] == run["images"]["kernel_sha256"]
                and requested["image_sha256"] == run["images"]["image_sha256"]
                and "pc,accel=kvm" in requested["argv"] and "1" in requested["argv"] and "256" in requested["argv"],
                "QEMU image or resource arguments differ")
        expected_properties = {"User=reef-g2c-b", "Group=reef-g2c-b", "SupplementaryGroups=kvm", "UMask=0077",
            "ProtectSystem=strict", "ProtectHome=yes", "PrivateNetwork=yes", "RestrictAddressFamilies=AF_UNIX",
            "NoNewPrivileges=yes", "CapabilityBoundingSet=", "AmbientCapabilities=", "ProtectControlGroups=yes",
            "ProtectKernelTunables=yes", "ProtectKernelModules=yes", "DevicePolicy=closed", "DeviceAllow=/dev/kvm rw",
            "CPUQuota=100%", "CPUQuotaPeriodSec=100ms", "MemoryMax=512M", "MemorySwapMax=0", "TasksMax=32",
            "LimitCORE=0", "Restart=no", "KillMode=control-group", "RuntimeMaxSec=100s", "RemainAfterExit=yes",
            "StandardInput=null", "StandardOutput=null", "StandardError=journal"}
        require(expected_properties <= set(requested["properties"]), "QEMU systemd confinement differs")
        require(registered["limits"] == {"memory.max": "536870912", "memory.swap.max": "0", "pids.max": "32",
                                         "cpu.max": "100000 100000"} and registered["cgroup_members"] == [str(pid)]
                and "/dev/kvm" in registered["descriptors"].values() and registered["kvm"] == {"enabled": True, "present": True}
                and registered["qmp_status"].get("running") is False, "Actual cgroup/KVM evidence differs")
        credentials = registered["credentials"]
        require(credentials["Uid"].split() == [str(run["identities"]["B"]["uid"])] * 4
                and credentials["Gid"].split() == [str(run["identities"]["B"]["gid"])] * 4
                and set(map(int, credentials["Groups"].split())) == {run["identities"]["B"]["gid"],
                                                                     run["identities"]["kvm_gid"]}
                and int(credentials["CapEff"], 16) == int(credentials["CapPrm"], 16) == 0
                and credentials["NoNewPrivs"] == "1", "Actual QEMU credentials differ")
        for role in ("A", "core"):
            checks = [row for row in events if row.get("event") == "foreign_transport_check" and row.get("role") == role]
            require(len(checks) == 1 and checks[0]["observation"]["uid"] == [run["identities"][role]["uid"]] * 3
                    and checks[0]["observation"]["groups"] == []
                    and set(checks[0]["observation"]["connections"].values()) <= {1, 13}
                    and checks[0]["observation"]["connections"], "Foreign transport denial is missing")
        require(released["pidfd_exit"] is True and released["guest_boot_id"] == guest["guest_boot"]
                and released["state"]["Result"] == "success" and released["state"]["SubState"] == "exited"
                and released["state"]["MainPID"] == "0" and released["state"]["ExecMainStatus"] == "0"
                and released["state"]["InvocationID"] == guest["invocation"], "Original QEMU pidfd/release differs")
        journal = (folder / "unit-journal.raw").read_text(errors="replace")
        require("Starting " + unit in journal and "Started " + unit in journal
                and instance in journal and "qemu-system-x86_64" in journal,
                "Raw native unit launch journal differs")
        if visit == 1:
            bootstrap = load(root / "bootstrap.json")
            started_events = rows(root, "connector.sqlite", "SELECT data,created_ns FROM events WHERE kind='guest-started'")
            started = [row for row in started_events if decoded(row["data"])["visit"] == visit]
            require(len(started) == 1 and decoded(started[0]["data"])["guest_boot"] == guest["guest_boot"]
                    and decoded(started[0]["data"])["invocation"] == guest["invocation"]
                    and decoded(started[0]["data"])["pid"] == pid, "Authenticated guest-start event differs")
            require(bootstrap["grant_id"] == run["bootstrap"]["grant_id"] and bootstrap["run_id"] == run["run_id"]
                    and bootstrap["reef_boot"] == run["reef_boot"] and bootstrap["unit"] == unit
                    and bootstrap["instance"] == instance and bootstrap["uid"] == run["identities"]["B"]["uid"]
                    and bootstrap["maximum_starts"] == 1
                    and guest["started_ns"] <= bootstrap["consumed_ns"] <= started[0]["created_ns"]
                    and bootstrap["not_before_ns"] <= bootstrap["consumed_ns"] < bootstrap["expires_ns"],
                    "Original bootstrap consumption differs")
        else:
            consumed = load(folder / "consumed.json")
            require(consumed["index"] == visit and consumed["claim"]["operation"] == guest["launch_operation"]
                    and consumed["claim"]["state"] == "claimed" and consumed["claim"]["unit"] == unit,
                    "Original due-window consumption differs")
        raw_guest_frames(root, run, guest, folder, events)
    return True


def raw_guest_frames(root, run, guest, folder, events):
    stream = [(row["event"], row["line"]) for row in events if row.get("event") in ("to_guest", "from_guest")]
    raw_lines = [line.rstrip(b"\r").decode("ascii") for line in (folder / "guest-serial.raw").read_bytes().split(b"\n")
                 if line.startswith(b"G4 ")]
    require(raw_lines == [line for sender, line in stream if sender == "from_guest"], "Raw serial bytes differ from guest log")
    index = 0

    def take(sender, prefix=None):
        nonlocal index
        require(index < len(stream) and stream[index][0] == sender, "Guest/driver serial order differs")
        line = stream[index][1]
        index += 1
        if prefix is not None:
            require(line == prefix, "Guest/driver serial frame differs")
        return line

    ready = take("from_guest").split()
    require(len(ready) == 4 and ready[:2] == ["G4", "READY"] and ready[2] == guest["guest_boot"]
            and ready[3] == "7.0.0-30-generic", "Native READY identity differs")
    nonce = take("to_guest").split()
    require(len(nonce) == 2 and nonce[0] == "CHALLENGE" and ID.fullmatch(nonce[1]), "Native challenge differs")
    require(take("from_guest") == "G4 CHALLENGE " + nonce[1] + " " + guest["guest_boot"], "Native challenge reply differs")
    require(take("to_guest") == "BIND B " + guest["guest_boot"] + " " + run["scope"] + " " + run["source_sha256"],
            "Native controller binding differs")
    requests = rows(root, "connector.sqlite", "SELECT * FROM requests WHERE visit=? ORDER BY created_ns,correlation",
                    (guest["visit"],))
    correlations = set()
    for request in requests:
        header = take("from_guest").split()
        require(len(header) == 6 and header[:2] == ["G4", "REQ"] and ID.fullmatch(header[2])
                and header[2] not in correlations and HASH.fullmatch(header[4]), "Native request header differs")
        correlation, size, request_sha, count = header[2], int(header[3]), header[4], int(header[5])
        correlations.add(correlation)
        chunks = []
        for number in range(count):
            line = take("from_guest")
            prefix = "G4 DATA " + correlation + " " + str(number) + " "
            require(line.startswith(prefix) and 0 < len(line) - len(prefix) <= 768, "Native request chunk differs")
            chunks.append(line[len(prefix):])
        take("from_guest", "G4 END " + correlation)
        raw = base64.b64decode("".join(chunks), validate=True)
        require(len(raw) == size and hashlib.sha256(raw).hexdigest() == request_sha
                and raw == request["request"].encode() and canonical(decoded(raw)) == raw,
                "Native request bytes and connector record differ")
        response_header = take("to_guest").split()
        require(len(response_header) == 5 and response_header[:2] == ["RES", correlation]
                and int(response_header[2]) > 0 and HASH.fullmatch(response_header[3])
                and int(response_header[4]) > 0, "Native response header differs")
        response_chunks = []
        for number in range(int(response_header[4])):
            line = take("to_guest")
            prefix = "DATA " + correlation + " " + str(number) + " "
            require(line.startswith(prefix) and 0 < len(line) - len(prefix) <= 768, "Native response chunk differs")
            response_chunks.append(line[len(prefix):])
        take("to_guest", "END " + correlation)
        response_raw = base64.b64decode("".join(response_chunks), validate=True)
        require(len(response_raw) == int(response_header[2])
                and hashlib.sha256(response_raw).hexdigest() == response_header[3]
                and response_raw == request["response"].encode() and canonical(decoded(response_raw)) == response_raw,
                "Native response bytes and connector record differ")
        take("from_guest", "G4 RECEIVED " + correlation + " " + response_header[2] + " " + response_header[3])
    outcome = decoded(guest["outcome"])
    take("from_guest", "G4 DONE " + outcome["state"] + " " + guest["guest_boot"] + " "
         + (outcome["next_opportunity"] or "-") + " " + (outcome["reason"] or "-"))
    take("to_guest", "CLOSE " + guest["guest_boot"])
    take("from_guest", "G4 POWEROFF " + guest["guest_boot"])
    require(index == len(stream), "Unexpected native serial frames remain")
    frames = rows(root, "connector.sqlite", "SELECT data FROM frames WHERE visit=? ORDER BY sequence", (guest["visit"],))
    values = [decoded(row["data"]) for row in frames]
    logged = [row["line"] for row in values if row.get("event") == "frame" and row.get("from") == "guest"]
    require(logged == raw_lines[2:-1], "Connector raw-frame trace differs from serial")
    traced_requests = [row for row in values if row.get("event") == "guest-request"]
    traced_responses = [row for row in values if row.get("event") == "backend-response"]
    require(len(traced_requests) == len(traced_responses) == len(requests), "Connector request trace is incomplete")
    for original, traced, response in zip(requests, traced_requests, traced_responses):
        require(traced["guest_boot"] == guest["guest_boot"] and traced["request"] == decoded(original["request"])
                and response["response"] == decoded(original["response"]), "Connector Session trace differs")


def provider(root, run, guests):
    grant = load(root / "cognition/grant.json")
    from verification.task_lifecycle.verify_provider_diagnostics import optional_diagnostics
    optional_diagnostics(root / "cognition", grant, completed=True, require=require)
    require(grant == run["provider_grant"] and grant["authorized"] is True and all(grant["rights"].values())
            and grant["provider"] == "OpenAI" and grant["host"] == "api.openai.com"
            and grant["route"] == "/v1/chat/completions" and grant["model"] == "gpt-6-luna"
            and grant["scope"] == run["scope"] and grant["task_id"] == run["task_id"] and grant["max_calls"] == 1,
            "Live provider grant differs")
    reservation = load(root / "cognition/reservation.json")
    body_raw = (root / "cognition/request-body.raw").read_bytes()
    require(reservation["operation_id"] == run["operations"]["cognition"] and reservation["calls"] == 1
            and reservation["grant_sha256"] == digest(grant) and reservation["principal"] == "B"
            and reservation["scope"] == run["scope"] and reservation["guest_boot"] == guests[0]["guest_boot"]
            and reservation["request_sha256"] == grant["request_sha256"] == hashlib.sha256(body_raw).hexdigest()
            and reservation["arguments_sha256"] == digest({key: grant[key] for key in
                ("task_id", "fixture_sha256", "source_sha256", "rule_sha256", "projection")})
            and grant["not_before"] <= reservation["reserved_at"] < grant["expires_at"], "Provider reservation differs")
    prompt = ('Choose one operation for the synthetic measurements. Return only JSON '
              'with exactly one field, for example {"operation":"compare"}. '
              'Supported operations are compare and sum. Do not return code or instructions. '
              'Synthetic input: ' + canonical(run["fixture"]).decode("ascii"))
    expected = {"model": "gpt-6-luna", "messages": [{"role": "user", "content": prompt}],
                "max_completion_tokens": 128, "reasoning_effort": "none", "stream": False,
                "store": False, "service_tier": "default"}
    require(body_raw == canonical(expected), "Provider request exceeds the reviewed text-only profile")
    enter = load(root / "cognition/send-enter.json")
    require(enter == {"method": "POST", "host": "api.openai.com", "route": "/v1/chat/completions",
                      "body_sha256": hashlib.sha256(body_raw).hexdigest(), "body_bytes": len(body_raw)}
            and load(root / "cognition/send-return.json") == {"completed_tls_writes": 1}, "Provider send count/bytes differ")
    tls = load(root / "cognition/tls.json")
    require(tls["server_name"] == "api.openai.com" and tls["tls_version"].startswith("TLS")
            and HASH.fullmatch(tls["certificate_sha256"]), "Provider TLS evidence differs")
    headers = load(root / "cognition/response-headers.json")
    require(headers["status"] == 200 and set(headers) == {"status", "headers"}, "Provider response was not a bounded success")
    raw = (root / "cognition/response-body.raw").read_bytes()
    response = decoded(raw)
    require(len(raw) <= 16384 and decoded((root / "cognition/provider-response.json").read_bytes()) == response
            and response["service_tier"] == "default" and response["model"] == grant["model"]
            and type(response["id"]) is str and 0 < len(response["id"]) <= 128, "Provider raw response differs")
    choice, = response["choices"]
    message = choice["message"]
    require(choice["finish_reason"] == "stop" and message["role"] == "assistant"
            and not message.get("tool_calls") and not message.get("server_tool_calls")
            and not message.get("function_call") and not message.get("reasoning_content")
            and message.get("refusal") in (None, "") and decoded(message["content"]) in
            ({"operation": "compare"}, {"operation": "sum"}), "Provider candidate or tool boundary differs")
    usage = response["usage"]
    counts = {key: usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
    require(all(type(value) is int and value >= 0 for value in counts.values())
            and counts["prompt_tokens"] <= 4096 and counts["completion_tokens"] <= 128
            and counts["total_tokens"] == counts["prompt_tokens"] + counts["completion_tokens"]
            and counts["prompt_tokens"] * grant["input_rate_nusd"]
            + counts["completion_tokens"] * grant["output_rate_nusd"] <= grant["spending_limit_nusd"],
            "Provider token or spending bound differs")
    outcome = load(root / "cognition/outcome.json")
    require(outcome["status"] == "known" and outcome["operation_id"] == reservation["operation_id"]
            and outcome["reservation_sha256"] == digest(reservation), "Provider outcome binding differs")
    result = outcome["result"]
    canonical_response = (root / "cognition/provider-response.json").read_bytes()
    require(result["state"] == "candidate" and result["candidate"] == message["content"]
            and result["operation_id"] == reservation["operation_id"] and result["usage"] == counts
            and result["provenance"] == {"grant_id": grant["grant_id"], "request_sha256": grant["request_sha256"],
                "provider_id": response["id"], "provider_model": response["model"],
                "response_sha256": hashlib.sha256(canonical_response).hexdigest()}, "Provider candidate provenance differs")
    return 1


def original_a_dispatches(run, dispatches):
    by_correlation = {row["correlation"]: row for row in dispatches}
    for correlation, operation, action in (("A:request", "request", "send_request"),
                                           ("A:acknowledge:send", "acknowledgement", "send_acknowledgement")):
        row = by_correlation.get(correlation)
        require(row is not None, "Original request or acknowledgement dispatch is missing")
        request = decoded(row["request"])
        require(row["principal"] == "A" and request["capability"] == "messaging"
                and request["command"]["action"] == action
                and request["command"]["operation_id"] == run["operations"][operation]
                and decoded(row["response"])["status"] == "known",
                "Original request or acknowledgement dispatch differs")


def faults(root, run, kills, supervisors, guests, dispatches):
    observations = json_lines(root / "fault-observations.jsonl")
    require([row["point"] for row in observations] == list(FAULTS)
            and all(row["observed_ns"] <= kill["recorded_ns"] and row["pid"] == kill["pid"]
                    for row, kill in zip(observations, kills)), "Independent pre-kill observations differ")
    by_correlation = {row["correlation"]: row for row in dispatches}
    lookups = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='original-lookup'")
    f1, f2 = kills[:2]
    cognition = [row for row in dispatches if decoded(row["request"]).get("capability") == "cognition"]
    require(len(cognition) == 1 and cognition[0]["prepared_ns"] >= f1["recorded_ns"]
            and cognition[0]["supervisor_id"] != f1["hold"]["supervisor_id"], "F1 did not recover the original pending dispatch")
    dispatch = cognition[0]
    require(dispatch["supervisor_id"] == f2["hold"]["supervisor_id"]
            and dispatch["prepared_ns"] <= f2["hold"]["created_ns"] <= f2["recorded_ns"] <= dispatch["responded_ns"],
            "F2 original-dispatch recovery chronology differs")
    require(any(row["operation_id"] == run["operations"]["cognition"]
                and row["supervisor_id"] != f2["hold"]["supervisor_id"] and row["created_ns"] >= f2["recorded_ns"]
                for row in lookups), "F2 did not query the original cognition operation")
    provider_records = observations[1]["provider_records"]
    for name, record in provider_records.items():
        raw = (root / "cognition" / name).read_bytes()
        require(record == {"bytes": len(raw), "mtime_ns": record["mtime_ns"],
                           "sha256": hashlib.sha256(raw).hexdigest()}, "Pre-kill provider bytes differ: " + name)
    require(observations[0]["cognition_dispatches"] == 0 and observations[0]["cognition_intents"] == 1,
            "F1 durable-intent observation differs")
    require(observations[2]["state"] == "outcome" and observations[2]["release"] is None
            and observations[3]["window_state"] == "claimed" and observations[3]["guests"] == 1
            and observations[4]["messages"] == 1 and observations[4]["dispatch_response"] is None
            and observations[5]["state"] == "outcome" and observations[5]["release"] is None
            and observations[6]["visit_state"] == "released" and observations[6]["window_state"] == "claimed",
            "F3 claim/outcome/release boundaries differ")
    require(guests[1]["started_ns"] >= kills[3]["recorded_ns"]
            and decoded(guests[1]["release"])["finished_ns"] >= kills[5]["recorded_ns"]
            and any(row["operation_id"] == run["operations"]["visit-2"]
                    and row["created_ns"] >= kills[6]["recorded_ns"]
                    for row in rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='window-completed'")),
            "F3 did not reconcile the original claim, guest, release, and window")
    for index, correlation, operation in ((4, None, "result"), (7, "A:acknowledge:send", "acknowledgement"),
                                         (8, None, None)):
        kill = kills[index]
        if correlation is None:
            correlation = kill["hold"]["values"]["correlation"]
        dispatch = by_correlation[correlation]
        if operation is None:
            operation = run["memory_binding"]["controller"]["operations"]["op:memory:completion"]
        else:
            operation = run["operations"][operation]
        require(dispatch["supervisor_id"] == kill["hold"]["supervisor_id"]
                and dispatch["prepared_ns"] <= kill["hold"]["created_ns"] <= kill["recorded_ns"] <= dispatch["responded_ns"]
                and any(row["operation_id"] == operation and row["supervisor_id"] != kill["hold"]["supervisor_id"]
                        and row["created_ns"] >= kill["recorded_ns"] for row in lookups),
                "F4 original result/ACK/completion was not recovered")
    summary_kill = kills[9]
    require(observations[9]["journal_summaries"] == 1 and observations[9]["summary_file"] is False
            and load(root / "summary.json") == decoded(rows(root, "supervisor.sqlite",
                "SELECT value FROM summary WHERE slot=1")[0]["value"]), "F4 summary read model was not restored")
    replay_ids = {row["supervisor_id"] for row in supervisors[-2:]}
    later = [decoded(row["request"]) for row in dispatches if row["supervisor_id"] in replay_ids]
    require(not any(row.get("method") == "execute" and "operation_id" in row["command"] for row in later),
            "Terminal summary or replay created another effect")


def audit_live(directory, manifest=None, gates=None):
    root = Path(directory).resolve(strict=True)
    manifest = load(root / "manifest.json") if manifest is None else manifest
    gates = {name: False for name in ("sealed_source", "real_supervisor_restarts", "original_operations",
                                     "guest_reconciliation", "resource_ceilings", "functional", "native",
                                     "habitat", "provider")} if gates is None else gates
    run = sealed(root, manifest)
    gates["sealed_source"] = True
    execution = native_identity(root, run)
    native_workers(root, run)
    gates["native"] = True
    supervisors, kills, guests, visits = process_records(root, run)
    gates["real_supervisor_restarts"] = True
    native_habitat(root, run, guests, execution)
    gates["habitat"] = True
    binding, history, single, intents = memory(root, run, "completed")
    receipts = messages(root, run, "completed")
    requests, dispatches = requests_and_dispatches(root, run, history, "INTEGRATED")
    original_a_dispatches(run, dispatches)
    claims = windows(root, run, guests, "completed", "INTEGRATED")
    gates["guest_reconciliation"] = True
    faults(root, run, kills, supervisors, guests, dispatches)
    gates["original_operations"] = True
    submissions = provider(root, run, guests)
    candidate_adoption(root, run, single, requests, receipts)
    gates["provider"] = True
    summary = load(root / "summary.json")
    require(summary["run_id"] == run["run_id"] and summary["task_id"] == run["task_id"]
            and summary["task_state"] == "completed" and summary["guest_starts"] == len(guests) == 3
            and summary["provider_submissions"] == submissions == 1 and summary["original_claims"] == claims == 2
            and summary["created_ns"] <= run["expires_ns"] and len(receipts) == 3
            and [decoded(row["outcome"])["state"] for row in visits] == ["recoverable", "waiting", "completed"]
            and history[-1]["event"] == "completion" and load(root / "quiet-observation.json")["seconds"] == 5,
            "Live terminal outcome or resource accounting differs")
    gates["resource_ceilings"] = True
    gates["functional"] = True
    return {"status": "pass", "scope": "native-habitat-live-provider", "task_state": "completed",
            "gates": gates, "pending": [], "errors": [],
            "observations": {"supervisor_processes": len(supervisors), "external_kills": len(kills),
                             "guest_starts": len(guests), "provider_submissions": submissions,
                             "original_claims": claims, "messages": len(receipts), "task_records": len(history),
                             "run_id": run["run_id"], "task_id": run["task_id"], "reef_boot": run["reef_boot"],
                             "source_sha256": run["source_sha256"], "provider": "OpenAI", "model": "gpt-6-luna"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    args = parser.parse_args()
    from verification.task_lifecycle.verify_recovery_proof import audit
    result = audit(args.directory)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
