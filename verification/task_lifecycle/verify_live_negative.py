"""Independently audit bounded native Habitat recovery negative controls."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"

from verification.task_lifecycle.verify_recovery_proof import InvalidProof, canonical, decoded, digest, json_lines, load, memory, messages, require, rows, verify_outer_boot, windows
from verification.task_lifecycle.verify_live_recovery import HASH, ID, PRESERVED, provider as completed_provider
from verification.task_lifecycle.verify_provider_diagnostics import optional_diagnostics


SCENARIOS = {
    "F2U": ("after-provider-send:cognition", "after-original-unresolved"),
    "GUEST_MISMATCH": ("before-dispatch:cognition",),
    "REVOKED_WAIT": (),
    "REVOKED_CLAIM": ("after-claim:2",),
}


try:
    from .source_layout import validate_source_layout
except ImportError:
    from source_layout import validate_source_layout


def sealed(root, manifest, approved_binding_sha256):
    """Anchor every observed byte to the independently supplied run binding."""
    require(type(approved_binding_sha256) is str and HASH.fullmatch(approved_binding_sha256),
            "An independent approved-binding digest is required")
    approved = (root / "approved-binding.json").read_bytes()
    require(hashlib.sha256(approved).hexdigest() == approved_binding_sha256
            and (root / "run.json").read_bytes() == approved, "Approved run binding differs")
    scenario = manifest.get("scenario")
    require(manifest.get("format") == "reef-live-negative-recovery-proof-v1"
            and manifest.get("mode") == "native-habitat" and manifest.get("provider_mode") == "live"
            and scenario in SCENARIOS and manifest.get("expected_state") == "unknown"
            and manifest.get("fault_points") == list(SCENARIOS[scenario]), "Unsupported negative proof")
    members = manifest.get("members")
    require(type(members) is dict and members, "Negative proof has no sealed members")
    paths = list(root.rglob("*"))
    require(not any(path.is_symlink() for path in paths), "Negative proof contains a symbolic link")
    actual = {path.relative_to(root).as_posix(): path for path in paths
              if path.is_file() and path.relative_to(root).as_posix() != "manifest.json"}
    require(set(actual) == set(members), "Negative proof member inventory differs")
    for name, path in actual.items():
        require(members[name] == {"bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}, "Negative sealed member bytes differ")
    inventory = load(root / "source-manifest.json")
    try:
        validate_source_layout(root, manifest, inventory)
    except ValueError as error:
        require(False, str(error))
    require(type(inventory) is dict and inventory, "Negative frozen source is missing")
    for name, record in inventory.items():
        relative = Path(name)
        require(not relative.is_absolute() and ".." not in relative.parts and "\\" not in name
                and (root / "source" / name).resolve().is_relative_to(root / "source"),
                "Negative source path leaves the proof")
        path = root / "source" / name
        require(path.is_file() and record == {"bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}, "Negative source bytes differ")
    require({path.relative_to(root / "source").as_posix() for path in (root / "source").rglob("*")
             if path.is_file()} == set(inventory), "Unexpected frozen source member")
    run = decoded(approved)
    require(run["format"] == "reef-integrated-task-run-v1" and run["provider_mode"] == "live"
            and run["run_id"] == manifest["run_id"] and run["task_id"] == manifest["task_id"]
            and ID.fullmatch(run["run_id"]) and ID.fullmatch(run["task_id"])
            and run["reef_boot"] == manifest["reef_boot"] and run["scope"] == run["run_id"] + ":" + run["reef_boot"]
            and run["source_files"] == inventory and run["source_sha256"] == manifest["source_sha256"] == digest(inventory)
            and run["limits"] == manifest["limits"] and run["limits"]["starts"] == 3
            and run["limits"]["provider_calls"] == 1 and verify_outer_boot(run),
            "Negative run identity, source, bounds, or current outer boot differs")
    require(hashlib.sha256((root / "source/experiments/task_lifecycle/task_guest.sh").read_bytes()).hexdigest()
            == run["images"]["controller_sha256"] == manifest["controller_sha256"]
            and inventory["experiments/task_lifecycle/task_recovery.py"]["sha256"] == manifest["supervisor_source_sha256"],
            "Negative controller or supervisor bytes differ")
    return run


def negative_control(root, run, scenario):
    control = load(root / "negative-control.json")
    expected = {"format": "reef-native-negative-control-v1", "run_id": run["run_id"],
                "manifest_sha256": hashlib.sha256((root / "run.json").read_bytes()).hexdigest(),
                "scenario": scenario, "max_guest_starts": 1,
                "authorization_ref": "native-negative-validation-2026-11-28"}
    require(canonical(control) == canonical(expected), "Native negative launch policy differs")
    require(rows(root, "connector.sqlite", "SELECT * FROM events WHERE kind='negative-launch-refused'") == [],
            "The launch guard blocked an extra supervisor attempt; negative control failed")


def provider_observation(root, run, guests, scenario):
    """Check actual provider records without inferring success from a send."""
    grant = load(root / "cognition/grant.json")
    require(grant == run["provider_grant"] and grant["authorized"] is True
            and grant["rights"] and all(value is True for value in grant["rights"].values())
            and grant["provider"] == "OpenAI" and grant["host"] == "api.openai.com"
            and grant["route"] == "/v1/chat/completions" and grant["model"] == "gpt-6-luna"
            and grant["scope"] == run["scope"] and grant["task_id"] == run["task_id"]
            and grant["max_calls"] == 1, "Negative provider grant differs")
    names = {path.name for path in (root / "cognition").iterdir()}
    if scenario == "GUEST_MISMATCH":
        require(names == {"grant.json"}, "Mismatched guest caused a provider reservation or send")
        return 0
    if scenario in ("REVOKED_WAIT", "REVOKED_CLAIM"):
        return completed_provider(root, run, guests)
    require(scenario == "F2U", "Unsupported negative provider scenario")
    diagnostic_members = optional_diagnostics(root / "cognition", grant, unresolved=True, require=require)
    require(names == {"grant.json", "reservation.json", "request-body.raw", "send-enter.json",
                      "send-return.json", "tls.json"} | diagnostic_members,
            "Unknown provider outcome was replaced or lacks evidence")
    reservation = load(root / "cognition/reservation.json")
    body_raw = (root / "cognition/request-body.raw").read_bytes()
    require(reservation["operation_id"] == run["operations"]["cognition"] and reservation["calls"] == 1
            and reservation["grant_sha256"] == digest(grant) and reservation["principal"] == "B"
            and reservation["scope"] == run["scope"] and reservation["guest_boot"] == guests[0]["guest_boot"]
            and reservation["request_sha256"] == grant["request_sha256"] == hashlib.sha256(body_raw).hexdigest()
            and reservation["arguments_sha256"] == digest({key: grant[key] for key in
                ("task_id", "fixture_sha256", "source_sha256", "rule_sha256", "projection")})
            and grant["not_before"] <= reservation["reserved_at"] < grant["expires_at"]
            and reservation["input_tokens"] == 4096 and reservation["output_tokens"] == 128
            and 0 < reservation["spending_nusd"] <= grant["spending_limit_nusd"] <= 10000000,
            "Negative provider reservation differs")
    prompt = ('Choose one operation for the synthetic measurements. Return only JSON '
              'with exactly one field, for example {"operation":"compare"}. '
              'Supported operations are compare and sum. Do not return code or instructions. '
              'Synthetic input: ' + canonical(run["fixture"]).decode("ascii"))
    expected = {"model": "gpt-6-luna", "messages": [{"role": "user", "content": prompt}],
                "max_completion_tokens": 128, "reasoning_effort": "none", "stream": False,
                "store": False, "service_tier": "default"}
    require(body_raw == canonical(expected), "Provider request exceeds the reviewed synthetic profile")
    require(load(root / "cognition/send-enter.json") == {
                "method": "POST", "host": "api.openai.com", "route": "/v1/chat/completions",
                "body_sha256": hashlib.sha256(body_raw).hexdigest(), "body_bytes": len(body_raw)}
            and load(root / "cognition/send-return.json") == {"completed_tls_writes": 1},
            "Negative provider send bytes or count differ")
    tls = load(root / "cognition/tls.json")
    require(tls["server_name"] == "api.openai.com" and tls["tls_version"].startswith("TLS")
            and HASH.fullmatch(tls["certificate_sha256"]), "Negative provider TLS evidence differs")
    return 1


def cognition_observation(root, run, history, requests, scenario):
    """Bind a pre-candidate private observation to the exact real provider result."""
    if scenario not in ("REVOKED_WAIT", "REVOKED_CLAIM"):
        return
    outcome = load(root / "cognition/outcome.json")
    reference = {"capability": "cognition", "version": 1, "principal": "B",
                 "scope": run["scope"], "operation_id": run["operations"]["cognition"]}
    require(outcome["status"] == "known" and outcome["operation_id"] == reference["operation_id"]
            and outcome["result"]["state"] == "candidate", "Original cognition outcome is unavailable")
    candidates = []
    saved = []
    for row in requests:
        request = decoded(row["request"])
        if request.get("method") == "execute" and request.get("capability") == "cognition":
            require(request["command"]["action"] == "submit"
                    and request["command"]["operation_id"] == reference["operation_id"],
                    "Guest cognition request differs from its original operation")
            candidates.append(row)
        elif request.get("method") == "lookup" and request.get("reference", {}).get("capability") == "cognition":
            require(canonical(request["reference"]) == canonical(reference), "Guest cognition lookup differs")
            candidates.append(row)
        elif request.get("method") == "execute" and request.get("capability") == "memory":
            command = request["command"]
            arguments = command.get("arguments", {})
            if (command.get("action") == "transition" and arguments.get("event") == "observation"
                    and arguments.get("data", {}).get("slot") == "cognition"):
                saved.append((row, arguments["data"]))
    require(len(candidates) == len(saved) == 1, "Original cognition observation is missing or repeated")
    candidate = candidates[0]
    response = decoded(candidate["response"])
    require(response["status"] == "known" and canonical(response["operation"]) == canonical(reference)
            and canonical(response["result"]) == canonical(outcome["result"]),
            "Guest cognition result differs from the original provider outcome")
    observations = [row["data"] for row in history if row["event"] == "observation"
                    and row["data"].get("slot") == "cognition"]
    expected = {"slot": "cognition", "status": "known", "reason": "observed",
                "receipt_sha256": digest(outcome["result"])}
    require(len(observations) == 1 and canonical(observations[0]) == canonical(expected)
            and canonical(saved[0][1]) == canonical(expected),
            "Private cognition observation differs from the full provider result")
    require(candidate["created_ns"] <= candidate["answered_ns"] <= saved[0][0]["created_ns"],
            "Private cognition observation preceded its original guest response")


def native_identity(root, run, scenario):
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
            and authority["authorized"] is True and authority["revoked"] == ([run["provider_grant"]["grant_id"]]
                if scenario in ("REVOKED_WAIT", "REVOKED_CLAIM") else [])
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
    for action in ("send_request",):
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


def containment(root, original, injection, execution):
    """Require explicit operator stop evidence without a normal-release claim."""
    record = load(root / "containment.json")
    require(record["reason"] == "negative-control-containment" and record["guest"] == original
            and record["normal_release"] is False and record["signal"] == 9
            and record["pidfd_exit"] is True and record["process_absent"] is True
            and record["cgroup_absent"] is True
            and injection["injected_ns"] <= record["started_ns"] <= record["finished_ns"]
            and record["before"]["MainPID"] == str(original["pid"])
            and record["before"]["InvocationID"] == original["invocation"]
            and record["before"]["ControlGroup"] == "/system.slice/" + original["unit"]
            and record["after"]["MainPID"] == "0" and record["after"]["LoadState"] == "not-found"
            and not (Path("/proc") / str(original["pid"])).exists()
            and not (Path("/sys/fs/cgroup") / record["before"]["ControlGroup"].lstrip("/")).exists(),
            "Unresolved guest containment lacks original pidfd, unit, or absence evidence")
    observed = execution["containment"]
    expected = {key: original[key] for key in ("visit", "pid", "process_start", "guest_boot", "unit", "invocation")}
    require(observed["reason"] == "negative-control-containment"
            and observed["observed_ns"] >= record["finished_ns"]
            and observed["guests"] == [{**expected, "process_absent": True}],
            "Connector containment observation differs from the original guest")


def effect_inventory(root):
    """Reconstruct durable effects directly from the final captured stores."""
    tables = (
        ("supervisor/dispatches", "supervisor.sqlite", "dispatches", "correlation"),
        ("supervisor/visits", "supervisor.sqlite", "visits", "visit"),
        ("connector/guests", "connector.sqlite", "guests", "visit"),
        ("connector/requests", "connector.sqlite", "requests", "correlation"),
        ("memory/events", "memory/task.sqlite", "events", "version"),
        ("memory/meta", "memory/task.sqlite", "meta", None),
        ("messages/messages", "messages.sqlite", "messages", "kind"),
        ("windows/windows", "wakeup.sqlite", "windows", "operation"),
    )
    result = {label: digest(rows(root, name, "SELECT * FROM " + table + (" ORDER BY " + order if order else "")))
              for label, name, table, order in tables}
    result["provider"] = {path.name: {"bytes": path.stat().st_size,
                          "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                          for path in (root / "cognition").iterdir() if path.is_file()}
    return result


def terminal_replay(root, supervisors):
    replay = load(root / "terminal-replay.json")
    current = {"summary": load(root / "summary.json"), "effects": effect_inventory(root)}
    require(canonical(replay["before"]) == canonical(replay["after"]) == canonical(current),
            "Terminal replay changed effects or differs from the final raw stores")
    last = supervisors[-1]
    require(current["summary"]["created_ns"] <= replay["started_ns"] <= last["started_ns"]
            <= last["ended_ns"] <= replay["finished_ns"], "Terminal replay chronology differs")
    require(rows(root, "supervisor.sqlite", "SELECT * FROM dispatches WHERE supervisor_id=?",
                 (last["supervisor_id"],)) == [], "Terminal replay dispatched another operation")



def raw_guest_frames(root, run, guest, folder, events, scenario):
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
        if request["response"] is None:
            require(scenario == "GUEST_MISMATCH" and request is requests[-1]
                    and guest["outcome"] is None and index == len(stream),
                    "Pending native request acquired an unverified response or later frame")
            break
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
    if guest["outcome"] is not None:
        outcome = decoded(guest["outcome"])
        take("from_guest", "G4 DONE " + outcome["state"] + " " + guest["guest_boot"] + " "
             + (outcome["next_opportunity"] or "-") + " " + (outcome["reason"] or "-"))
        take("to_guest", "CLOSE " + guest["guest_boot"])
        take("from_guest", "G4 POWEROFF " + guest["guest_boot"])
    else:
        require(scenario == "GUEST_MISMATCH", "Unresolved native serial has no containment scenario")
    require(index == len(stream), "Unexpected native serial frames remain")
    frames = rows(root, "connector.sqlite", "SELECT data FROM frames WHERE visit=? ORDER BY sequence", (guest["visit"],))
    values = [decoded(row["data"]) for row in frames]
    logged = [row["line"] for row in values if row.get("event") == "frame" and row.get("from") == "guest"]
    require(logged == (raw_lines[2:] if guest["outcome"] is None else raw_lines[2:-1]), "Connector raw-frame trace differs from serial")
    traced_requests = [row for row in values if row.get("event") == "guest-request"]
    traced_responses = [row for row in values if row.get("event") == "backend-response"]
    answered = [row for row in requests if row["response"] is not None]
    require(len(traced_requests) == len(requests) and len(traced_responses) == len(answered),
            "Connector request trace is incomplete")
    for original, traced in zip(requests, traced_requests):
        require(traced["guest_boot"] == guest["guest_boot"] and traced["request"] == decoded(original["request"]),
                "Connector pending Session request differs")
    for original, traced, response in zip(answered, traced_requests, traced_responses):
        require(traced["guest_boot"] == guest["guest_boot"] and traced["request"] == decoded(original["request"])
                and response["response"] == decoded(original["response"]), "Connector Session trace differs")



def process_records(root, run, scenario):
    supervisors = rows(root, "supervisor.sqlite", "SELECT * FROM supervisors ORDER BY sequence")
    harness = json_lines(root / "harness-processes.jsonl")
    harness = [row for row in harness if row.get("kind") == "supervisor"]
    require(len(harness) == len(supervisors) == len(SCENARIOS[scenario]) + 2
            and len({row["pid"] for row in supervisors}) == len(supervisors),
            "Live independent supervisor process inventory differs")
    by_pid = {row["pid"]: row for row in supervisors}
    kills = [row for row in harness if row["externally_killed"]]
    require([row["point"] for row in kills] == list(SCENARIOS[scenario]), "Live fault chain differs")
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
            require(row["returncode"] == 2 and row["after"]["Result"] == "exit-code"
                    and row["after"]["ExecMainStatus"] == "2" and row["after"]["MainPID"] == "0", "Final live supervisor did not exit normally")
    return supervisors, kills


def native_habitat(root, run, guests, execution, scenario):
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
        release_events = [row for row in events if row.get("event") == "released_original_b"]
        require(len(release_events) == (0 if scenario == "GUEST_MISMATCH" else 1),
                "Negative guest release was fabricated or lost")
        released = release_events[0] if release_events else None
        instance = requested["instance"]
        require(requested["unit"] == registered["unit"] == qmp["unit"] == unit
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
        if released is not None:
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
        raw_guest_frames(root, run, guest, folder, events, scenario)
    return True



def request_effects(root, run, history, scenario):
    requests = rows(root, "connector.sqlite", "SELECT * FROM requests ORDER BY created_ns,correlation")
    dispatches = rows(root, "supervisor.sqlite", "SELECT * FROM dispatches ORDER BY prepared_ns,correlation")
    by_correlation = {row["correlation"]: row for row in dispatches}
    require(len(by_correlation) == len(dispatches), "Dispatch correlations are not unique")
    effects = set()
    for dispatch in dispatches:
        request = decoded(dispatch["request"])
        if request.get("method") == "execute" and "operation_id" in request["command"]:
            key = (dispatch["principal"], request["capability"], request["command"]["operation_id"])
            require(key not in effects, "An original effect was dispatched more than once")
            effects.add(key)
    for request in requests:
        dispatch = by_correlation.get(request["correlation"])
        if request["response"] is None:
            value = decoded(request["request"])
            require(scenario == "GUEST_MISMATCH" and request is requests[-1] and dispatch is None
                    and request["state"] == "pending" and value.get("capability") == "cognition"
                    and value["command"]["operation_id"] == run["operations"]["cognition"],
                    "Pending negative request was dispatched or replaced")
            continue
        require(dispatch is not None and dispatch["request"] == request["request"]
                and request["state"] == "answered" and dispatch["response"] == request["response"],
                "Connector and supervisor response chains differ")
    guest_correlations = {row["correlation"] for row in requests}
    require({row["correlation"] for row in dispatches} - guest_correlations == {"A:request"},
            "Unexpected supervisor-originated operation")
    a_request = by_correlation["A:request"]
    a_value = decoded(a_request["request"])
    require(a_request["principal"] == "A" and a_value["method"] == "execute"
            and a_value["capability"] == "messaging" and a_value["command"]["action"] == "send_request"
            and a_value["command"]["operation_id"] == run["operations"]["request"]
            and decoded(a_request["response"])["status"] == "known", "Original A request differs")
    memory = {}
    external = {}
    allowed_memory = set(run["memory_binding"]["controller"]["operations"].values())
    for request in requests:
        value = decoded(request["request"])
        if value.get("method") != "execute":
            continue
        command = value["command"]
        operation = command.get("operation_id")
        if operation is None:
            continue
        if value["capability"] == "memory" and command["action"] == "transition":
            memory[operation] = command
        else:
            external[(value["capability"], operation)] = command
    for receipt in history:
        operation = receipt["operation_id"]
        require(operation in allowed_memory and operation in memory
                and memory[operation]["operation_id"] == operation
                and digest(memory[operation]["arguments"]) == receipt["request_sha256"],
                "Committed task history lacks its exact original dispatch")
        if receipt["event"] == "intent":
            data = receipt["data"]
            reference = data["operation"]
            command = external.get((reference["capability"], reference["operation_id"]))
            if scenario == "CONFLICT" and data["slot"] == "cognition":
                continue
            require(command is not None and digest(command["arguments"]) == data["request_sha256"],
                    "Effect intent and original request bytes differ")
    return requests, dispatches


def negative_outcome(root, run, scenario, supervisors, kills, execution, history, single, requests, dispatches):
    guests = rows(root, "connector.sqlite", "SELECT * FROM guests ORDER BY visit")
    visits = rows(root, "supervisor.sqlite", "SELECT * FROM visits ORDER BY visit")
    require(len(guests) == 1 and guests[0]["visit"] == 1 and guests[0]["pid"] is not None
            and guests[0]["launch_operation"] == run["bootstrap"]["grant_id"]
            and len(visits) == (2 if scenario == "REVOKED_CLAIM" else 1),
            "Negative recovery started or recorded a replacement visit")
    guest, visit = guests[0], visits[0]
    for key in ("visit", "launch_operation", "guest_boot", "unit", "invocation"):
        require(guest[key] == visit[key], "Negative original visit identity differs")
    injection = load(root / "fault-injection.json")
    summary = load(root / "summary.json")
    require(injection["scenario"] == scenario and run["not_before_ns"] <= injection["injected_ns"]
            <= summary["created_ns"] <= run["expires_ns"], "Negative injection chronology differs")
    require(summary == decoded(rows(root, "supervisor.sqlite", "SELECT value FROM summary WHERE slot=1")[0]["value"])
            and summary["run_id"] == run["run_id"] and summary["task_id"] == run["task_id"]
            and summary["reef_boot"] == run["reef_boot"] and summary["task_state"] == "unknown"
            and summary["supervisor_id"] == supervisors[-2]["supervisor_id"],
            "Negative terminal summary or original identity differs")
    shape = [(row["event"], row["data"].get("slot", row["data"].get("visit"))) for row in history]
    early = [("decision", None), ("intent", "cognition")]
    expected = early if scenario in ("F2U", "GUEST_MISMATCH") else early + [
        ("observation", "cognition"), ("intent", "visit-2"), ("observation", "visit-2"), ("checkpoint", 1)]
    require(shape == expected and set(single) == {"decision"}
            and single["decision"] == {"choice": "perform", "reason": "Guest bounded rule and non-binding synthetic task.", "basis": {
                "task_id": run["task_id"], "fixture_sha256": run["fixture_sha256"],
                "request_operation": run["operations"]["request"], "rule_ref": run["rule_ref"]}},
            "Negative recovery added task effects or changed its decision")
    window_rows = rows(root, "wakeup.sqlite", "SELECT * FROM windows ORDER BY issued_ns")
    if scenario in ("F2U", "GUEST_MISMATCH"):
        require(window_rows == [], "Early unresolved recovery created a wake-up window")
    else:
        require(len(window_rows) == 1 and window_rows[0]["operation"] == run["operations"]["visit-2"]
                and window_rows[0]["issued_guest"] == guest["guest_boot"]
                and window_rows[0]["state"] == ("claimed" if scenario == "REVOKED_CLAIM" else "pending"),
                "Revocation replaced or consumed the wrong original window")
        authority = load(root / "authority.json")
        require(injection["before"] == {**authority, "revoked": []} and injection["after"] == authority
                and injection["injected_ns"] <= injection["written_ns"] <= summary["created_ns"],
                "Revocation did not preserve the original run authority")
    if scenario == "GUEST_MISMATCH":
        original = injection["before"]
        require(injection["after"] == {**original, "process_start": "identity-mismatch"}
                and guest == injection["after"] and guest["state"] == "running"
                and guest["release"] is None and guest["outcome"] is None
                and visit["state"] == "active" and visit["release"] is None
                and summary["reason"] in ("guest_process_observation_unresolved", "guest_control_unresolved")
                and kills[0]["recorded_ns"] <= injection["injected_ns"]
                <= supervisors[-2]["started_ns"], "Mismatched original guest was hidden or normally released")
        require(not any(decoded(row["request"]).get("capability") == "cognition" for row in dispatches),
                "Mismatched guest caused a new cognition dispatch")
        containment(root, original, injection, execution)
        native_guests = [original]
    else:
        require(guest["state"] == visit["state"] == "released" and guest["release"] == visit["release"],
                "Negative recovery did not release its original completed guest")
        release = decoded(guest["release"])
        require(release["normal"] is True and release["returncode"] == 0 and release["process_absent"] is True
                and release["guest_boot"] == guest["guest_boot"] and release["unit"] == guest["unit"]
                and release["invocation"] == guest["invocation"]
                and release["management"]["LoadState"] == "not-found"
                and not (Path("/proc") / str(guest["pid"])).exists(), "Negative original release identity differs")
        require(not (root / "containment.json").exists() and "containment" not in execution,
                "A normal negative outcome used operator containment")
        native_guests = guests
    if scenario == "F2U":
        require(summary["reason"] == "original_outcome_unresolved"
                and injection["point"] == SCENARIOS[scenario][0]
                and canonical(injection["before"]) == canonical(injection["after"]),
                "Sent unknown outcome was rewritten")
        cognition, = [row for row in dispatches if decoded(row["request"]).get("capability") == "cognition"]
        require(cognition["supervisor_id"] == kills[0]["hold"]["supervisor_id"]
                and cognition["prepared_ns"] <= kills[0]["hold"]["created_ns"]
                and cognition["responded_ns"] >= kills[1]["recorded_ns"]
                and decoded(cognition["response"])["status"] == "unknown", "F2U did not recover the original unresolved send")
        unresolved = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='original-unresolved'")
        require(any(row["supervisor_id"] == kills[1]["hold"]["supervisor_id"]
                    and row["operation_id"] == run["operations"]["cognition"]
                    and kills[0]["recorded_ns"] <= row["created_ns"] <= kills[1]["hold"]["created_ns"]
                    for row in unresolved), "F2U blocking did not survive a second process loss")
    elif scenario == "REVOKED_WAIT":
        event = injection["wait_event"]
        data = decoded(event["data"])
        require(event in rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='claim-waiting'")
                and event["supervisor_id"] == supervisors[0]["supervisor_id"] == summary["supervisor_id"]
                and data["visit"] == 2 and data["operation"] == run["operations"]["visit-2"]
                and data["due_ns"] == window_rows[0]["due_ns"]
                and data["monotonic_ns"] <= injection["injected_monotonic_ns"]
                <= injection["written_monotonic_ns"] < data["due_ns"]
                and event["created_ns"] <= injection["injected_ns"]
                and summary["reason"] == "Current claim authority is unavailable"
                and window_rows[0]["claim_ns"] is None,
                "Revocation did not occur during the same supervisor's original due wait")
    elif scenario == "REVOKED_CLAIM":
        unstarted = visits[1]
        claim = window_rows[0]
        require(unstarted["visit"] == 2 and unstarted["state"] == "claimed"
                and unstarted["claim_operation"] == unstarted["launch_operation"] == claim["operation"]
                and decoded(unstarted["claim"]) == claim and unstarted["outcome"] is None
                and unstarted["release"] is None and claim["due_ns"] <= claim["claim_ns"] < claim["expires_ns"]
                and kills[0]["recorded_ns"] <= injection["injected_ns"] <= injection["written_ns"]
                <= supervisors[-2]["started_ns"] and summary["reason"] == "Current launch authority is unavailable",
                "Revoked consumed claim was reset, replaced, or counted as a start")
    return guests, visits, native_guests


def fault_observations(root, run, scenario, kills):
    path = root / "fault-observations.jsonl"
    observations = json_lines(path) if path.exists() else []
    require([row["point"] for row in observations] == list(SCENARIOS[scenario]),
            "Negative pre-kill observations differ")
    for observed, kill in zip(observations, kills):
        require(observed["pid"] == kill["pid"] and observed["supervisor_id"] == kill["hold"]["supervisor_id"]
                and kill["hold"]["created_ns"] <= observed["observed_ns"] <= kill["recorded_ns"],
                "Negative checkpoint was not captured at the original kill gate")
    if scenario == "F2U":
        provider_inventory = effect_inventory(root)["provider"]
        for observed in observations:
            require(observed["provider"] == provider_inventory and len(observed["guests"]) == 1,
                    "F2U provider bytes changed after its captured unknown send")
            cognition, = [row for row in observed["dispatches"]
                           if decoded(row["request"]).get("capability") == "cognition"]
            require(cognition["response"] is None and cognition["responded_ns"] is None
                    and decoded(cognition["request"])["command"]["operation_id"] == run["operations"]["cognition"],
                    "F2U checkpoint had a caller response or replacement operation")
        injection = load(root / "fault-injection.json")
        require(injection["before"] == {"provider": observations[0]["provider"],
                                       "dispatches": observations[0]["dispatches"]},
                "F2U injection record differs from its original checkpoint")
    elif scenario == "GUEST_MISMATCH":
        require(observations[0]["cognition_dispatches"] == 0 and observations[0]["cognition_intents"] == 1,
                "Mismatched guest did not stop before cognition dispatch")
    elif scenario == "REVOKED_CLAIM":
        require(observations[0]["window_state"] == "claimed" and observations[0]["guests"] == 1
                and observations[0]["operation"] == run["operations"]["visit-2"],
                "Revocation did not follow the original claimed but unstarted visit")


def audit(directory, approved_binding_sha256):
    """Return a bounded native verdict; substituted tests cannot satisfy host gates."""
    gates = {name: False for name in ("sealed_source", "negative_control", "native", "real_supervisor_restarts", "habitat",
                                      "original_operations", "guest_reconciliation", "provider",
                                      "terminal_replay", "resource_ceilings", "functional")}
    try:
        root = Path(directory).resolve(strict=True)
        manifest = load(root / "manifest.json")
        run = sealed(root, manifest, approved_binding_sha256)
        scenario = manifest["scenario"]
        gates["sealed_source"] = True
        negative_control(root, run, scenario)
        gates["negative_control"] = True
        execution = native_identity(root, run, scenario)
        native_workers(root, run)
        gates["native"] = True
        supervisors, kills = process_records(root, run, scenario)
        gates["real_supervisor_restarts"] = True
        binding, history, single, intents = memory(root, run, "unknown")
        receipts = messages(root, run, "unknown")
        require(set(receipts) == {"request"} and len(rows(root, "messages.sqlite", "SELECT * FROM messages")) == 1,
                "Negative recovery sent a result, acknowledgement, or duplicate message")
        requests, dispatches = request_effects(root, run, history, scenario)
        guests, visits, native_guests = negative_outcome(
            root, run, scenario, supervisors, kills, execution, history, single, requests, dispatches)
        claims = windows(root, run, guests, "unknown", scenario)
        gates["guest_reconciliation"] = True
        native_habitat(root, run, native_guests, execution, scenario)
        gates["habitat"] = True
        submissions = provider_observation(root, run, guests, scenario)
        cognition_observation(root, run, history, requests, scenario)
        gates["provider"] = True
        fault_observations(root, run, scenario, kills)
        gates["original_operations"] = True
        terminal_replay(root, supervisors)
        gates["terminal_replay"] = True
        summary = load(root / "summary.json")
        quiet = load(root / "quiet-observation.json")
        expected_submissions = 0 if scenario == "GUEST_MISMATCH" else 1
        expected_claims = 1 if scenario == "REVOKED_CLAIM" else 0
        require(type(summary["guest_starts"]) is int and summary["guest_starts"] == len(guests) == 1
                and type(summary["provider_submissions"]) is int
                and summary["provider_submissions"] == submissions == expected_submissions
                and type(summary["original_claims"]) is int and summary["original_claims"] == claims == expected_claims
                and quiet["seconds"] == 5 and quiet["finished_ns"] - quiet["started_ns"] >= 5_000_000_000
                and quiet["started_ns"] >= load(root / "terminal-replay.json")["finished_ns"],
                "Negative terminal resource accounting or observation interval differs")
        gates["resource_ceilings"] = True
        gates["functional"] = True
        scope = {"GUEST_MISMATCH": "native-habitat-no-provider-send",
                 "F2U": "native-habitat-provider-send-unresolved"}.get(scenario, "native-habitat-live-provider")
        return {"status": "pass", "scope": scope, "task_state": "unknown", "gates": gates,
                "errors": [], "pending": [], "observations": {
                    "scenario": scenario, "run_id": run["run_id"], "task_id": run["task_id"],
                    "reef_boot": run["reef_boot"], "source_sha256": run["source_sha256"],
                    "guest_starts": len(guests), "provider_submissions": submissions, "original_claims": claims,
                    "messages": len(receipts), "task_records": len(history),
                    "supervisor_processes": len(supervisors), "external_kills": len(kills)}}
    except (InvalidProof, OSError, ValueError, KeyError, TypeError, IndexError, sqlite3.Error) as error:
        return {"status": "fail", "scope": "native-negative-proof", "task_state": None,
                "gates": gates, "pending": [], "errors": [str(error)[:512]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--approved-binding-sha256", required=True)
    args = parser.parse_args()
    result = audit(args.directory, args.approved_binding_sha256)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
