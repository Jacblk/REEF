"""Independently audit raw same-outer-boot supervisor recovery evidence."""

import argparse
import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import UUID
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"


try:
    from .source_layout import validate_source_layout
except ImportError:
    from source_layout import validate_source_layout


ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
PERFORM_HISTORY = (
    ("decision", None), ("intent", "cognition"), ("observation", "cognition"),
    ("intent", "visit-2"), ("observation", "visit-2"), ("checkpoint", 1),
    ("candidate", None), ("result", None), ("intent", "result"),
    ("observation", "result"), ("delivery", None), ("intent", "visit-3"),
    ("observation", "visit-3"), ("checkpoint", 2), ("acknowledgement", None), ("completion", None),
)


class InvalidProof(Exception):
    pass


def require(value, message):
    if not value:
        raise InvalidProof(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def decoded(value):
    if type(value) is bytes:
        value = value.decode("utf-8")
    return json.loads(value)


def load(path):
    return decoded(Path(path).read_bytes())


def rows(root, name, query, parameters=()):
    path = root / name
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as database:
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA query_only=ON")
        return [dict(row) for row in database.execute(query, parameters)]


def json_lines(path):
    return [decoded(line) for line in Path(path).read_bytes().splitlines()]


def sealed(root, manifest):
    require(manifest.get("format") == "reef-supervisor-recovery-proof-v1"
            and manifest.get("mode") == "local-process"
            and manifest.get("provider_mode") == "substituted", "Unsupported recovery evidence level")
    members = manifest.get("members")
    require(type(members) is dict and members, "Sealed members are missing")
    actual = {path.relative_to(root).as_posix(): path for path in root.rglob("*")
              if path.is_file() and path.name != "manifest.json"}
    require(set(actual) == set(members), "Proof file inventory differs")
    for name, record in members.items():
        path = actual[name]
        require(not path.is_symlink() and record == {"bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}, "Sealed member bytes differ")
    inventory = load(root / "source-manifest.json")
    try:
        validate_source_layout(root, manifest, inventory)
    except ValueError as error:
        require(False, str(error))
    require(type(inventory) is dict and inventory, "Frozen source inventory is missing")
    for name, record in inventory.items():
        path = root / "source" / name
        require(path.is_file() and not path.is_symlink()
                and record == {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
                "Frozen source file bytes differ")
    controller = root / "source/experiments/task_lifecycle/task_guest.sh"
    require(hashlib.sha256(controller.read_bytes()).hexdigest() == manifest["controller_sha256"],
            "Frozen controller bytes differ")


def verify_outer_boot(run):
    observation = run.get("outer_boot_observation")
    if observation == {"kind": "linux-proc-boot-id", "value": run["reef_boot"]}:
        try:
            return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip() == run["reef_boot"]
        except OSError:
            return False
    if os.name == "nt" and type(observation) is dict and observation.get("kind") == "windows-boot-filetime":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetTickCount64.restype = ctypes.c_ulonglong
        kernel.GetSystemTimeAsFileTime.argtypes = [wintypes.LPVOID]
        value = wintypes.FILETIME()
        kernel.GetSystemTimeAsFileTime(ctypes.byref(value))
        uptime = kernel.GetTickCount64()
        now = (value.dwHighDateTime << 32) | value.dwLowDateTime
        return (uptime >= observation["observed_uptime_ms"]
                and abs((now - uptime * 10000) - observation["boot_filetime"]) <= 20_000_000)
    return False


def validate_identity(root, manifest):
    run = load(root / "run.json")
    for key in ("run_id", "task_id", "scope", "reef_boot", "source_sha256", "controller_sha256",
                "fixture", "fixture_sha256", "operations", "limits"):
        require(run[key] == manifest[key], "Run and proof identities differ")
    require(run["format"] == "reef-supervisor-run-v1" and ID.fullmatch(run["run_id"])
            and ID.fullmatch(run["task_id"]) and str(UUID(run["reef_boot"])) == run["reef_boot"]
            and run["scope"] == run["run_id"] + ":" + run["reef_boot"]
            and verify_outer_boot(run), "Invalid run/outer-boot identity")
    require(set(run.get("stores", {})) == {"memory", "messaging", "wakeup", "grants", "supervisor", "connector"}
            and all(type(value) is str and value and not value.startswith("/") and "\\" not in value
                    and ":" not in value and ".." not in value.split("/") and value != "."
                    for value in run["stores"].values()), "Store locators differ")
    require(digest(run["source_files"]) == run["source_sha256"]
            and load(root / "source-manifest.json") == run["source_files"], "Frozen source inventory digest differs")
    require(run["limits"]["starts"] == 3 and run["limits"]["provider_calls"] == 1,
            "Original resource ceilings differ")
    require(rows(root, "supervisor.sqlite", "SELECT binding FROM meta") == [{"binding": digest(run)}]
            and rows(root, "connector.sqlite", "SELECT binding FROM meta") == [{"binding": digest(run)}],
            "Supervisor or connector journal binding differs")
    before, after = load(root / "enrolled-before.json"), load(root / "enrolled-after.json")
    require(before and before == after, "Enrolled history preservation failed during supervisor recovery")
    require(all(type(record.get("mode")) is int and type(record.get("uid")) is int
                and type(record.get("gid")) is int for record in before.values()),
            "Enrolled permission metadata is missing")
    for name in ("installed", "failed", "grant"):
        require(load(root / (name + "-before.json")) == load(root / (name + "-after.json"))
                and load(root / (name + "-before.json")), name + " preservation failed")
        saved = load(root / (name + "-before.json"))
        records = [saved] if name == "grant" else saved.values()
        require(all(type(record.get("mode")) is int and type(record.get("uid")) is int
                    and type(record.get("gid")) is int for record in records),
                name + " permission metadata is missing")
    rule = load(root / "rule.json")
    require(rule["status"] == "ready" and not rule.get("writes_paused")
            and {"generation": rule["generation"], "head_sha256": rule["head_sha256"],
                 "rule_version": rule["rule"]["rule_version"], "rule_sha256": rule["rule"]["rule_sha256"]}
            == run["rule_ref"], "Current rule or preservation binding differs")
    authority = load(root / "authority.json")
    expected_revoked = ([run["provider_grant"]["grant_id"]]
                        if manifest["scenario"] in ("REVOKED", "REVOKED_CLAIM") else [])
    require(authority.get("format") == "reef-supervisor-authority-v1"
            and authority.get("run_id") == run["run_id"] and authority.get("authorized") is True
            and authority.get("manifest_sha256") == hashlib.sha256((root / "run.json").read_bytes()).hexdigest()
            and authority.get("revoked") == expected_revoked, "Current authority binding differs")
    return run


def memory(root, run, expected_state):
    meta, = rows(root, "memory/task.sqlite", "SELECT * FROM meta")
    binding = decoded(meta["binding"])
    require(binding == run["memory_binding"] and type(meta["version"]) is int and meta["version"] >= 0,
            "Private task binding differs")
    records = rows(root, "memory/task.sqlite", "SELECT * FROM events ORDER BY version")
    require(len(records) == meta["version"], "Private task versions have gaps")
    operations = set()
    previous = digest({"format": "reef-task-ledger-v1", "binding": binding})
    history = []
    single = {}
    intents = {}
    actual_history = []
    for index, row in enumerate(records, 1):
        request, receipt = decoded(row["request"]), decoded(row["receipt"])
        require(row["version"] == index and row["operation"] not in operations
                and canonical(request).decode() == row["request"] and canonical(receipt).decode() == row["receipt"]
                and receipt["version"] == index and receipt["operation_id"] == row["operation"]
                and receipt["request_sha256"] == digest(request)
                and receipt["previous_head_sha256"] == previous
                and receipt["event"] == request["event"] and receipt["data"] == request["data"]
                and receipt["head_sha256"] == digest({key: value for key, value in receipt.items()
                                                      if key != "head_sha256"}), "Private task chain differs")
        require(request["expected_version"] == index - 1 and request["task_id"] == run["task_id"],
                "Private task conditional write differs")
        operations.add(row["operation"])
        previous = receipt["head_sha256"]
        history.append(receipt)
        kind = request["event"]
        actual_history.append((kind, request["data"].get("slot", request["data"].get("visit"))))
        if kind == "intent":
            intents[request["data"]["slot"]] = request["data"]
        if kind in ("decision", "candidate", "result", "delivery", "acknowledgement", "completion"):
            require(kind not in single, "A singleton task record was replaced")
            single[kind] = request["data"]
    require(meta["head"] == previous, "Private task head differs")
    if expected_state == "completed":
        require(actual_history == list(PERFORM_HISTORY), "Authorized perform history differs")
        require(single["decision"]["choice"] == "perform" and single["decision"]["basis"] == {
            "task_id": run["task_id"], "fixture_sha256": run["fixture_sha256"],
            "request_operation": run["operations"]["request"], "rule_ref": run["rule_ref"]},
            "Recovered decision basis differs")
        require(single["candidate"]["operation"] in ("compare", "sum")
                and single["candidate"]["input_sha256"] == run["fixture_sha256"]
                and single["candidate"]["provenance"] == intents["cognition"]["operation"], "Candidate provenance differs")
        operation = single["candidate"]["operation"]
        value = -1 if operation == "compare" else 46
        projection = {"operation": operation, "value": value}
        require(single["result"] == {"operation": operation, "value": value,
                "result_sha256": digest(projection), "candidate_sha256": single["candidate"]["candidate_sha256"]},
                "Recovered arithmetic differs")
        require(single["delivery"]["message"] == intents["result"]["operation"]
                and single["delivery"]["result_sha256"] == digest(projection), "Result delivery binding differs")
        acknowledgement = single["acknowledgement"]
        require(acknowledgement["sender"] == "A" and acknowledgement["task_id"] == run["task_id"]
                and acknowledgement["result_operation"] == intents["result"]["operation"]
                and acknowledgement["result_sha256"] == digest(projection), "Exact acknowledgement differs")
        require(single["completion"] == {"acknowledgement_sha256": digest(acknowledgement),
                "result_sha256": digest(projection)}, "Completion does not bind the exact ACK")
    if expected_state in ("deferred", "declined"):
        choice = "defer" if expected_state == "deferred" else "decline"
        require(actual_history == [("decision", None)] and single["decision"]["choice"] == choice,
                "Terminal decision history differs")
    return binding, history, single, intents


def messages(root, run, expected_state):
    binding, = rows(root, "messages.sqlite", "SELECT value FROM binding")
    binding = decoded(binding["value"])
    require(binding["scope"] == run["scope"] and binding["task_id"] == run["task_id"]
            and binding["fixture_sha256"] == run["fixture_sha256"], "Message route binding differs")
    records = rows(root, "messages.sqlite", "SELECT * FROM messages")
    expected = {"request": ("A", "B"), "result": ("B", "A"), "acknowledgement": ("A", "B")}
    kinds = {row["kind"] for row in records}
    require("request" in kinds and kinds <= set(expected), "Message kinds or duplicate routes differ")
    if expected_state == "completed":
        require(kinds == set(expected), "Completed task lacks an original message route")
    else:
        require("result" in kinds or "acknowledgement" not in kinds, "ACK exists without its original result")
    receipts = {}
    for row in records:
        receipt, payload = decoded(row["receipt"]), decoded(row["payload"])
        kind = row["kind"]
        require(receipt["kind"] == kind and receipt["sender"] == row["sender"] == expected[kind][0]
                and receipt["recipient"] == expected[kind][1] and receipt["scope"] == run["scope"]
                and receipt["task_id"] == run["task_id"] and receipt["operation_id"] == row["operation"]
                and receipt["payload"] == payload and receipt["payload_sha256"] == digest(payload)
                and row["operation"] == run["operations"][kind], "Original message receipt differs")
        receipts[kind] = receipt
    require(receipts["request"]["payload"] == {"task_id": run["task_id"],
            "fixture_sha256": run["fixture_sha256"], "non_binding": True}, "Original request payload differs")
    if expected_state == "completed":
        result = receipts["result"]["payload"]
        require(result["result_digest"] == digest(result["result"])
                and receipts["acknowledgement"]["payload"] == {"task_id": run["task_id"],
                "result_operation": receipts["result"]["operation_id"],
                "result_digest": result["result_digest"], "acknowledged": True}, "Result/ACK payload differs")
    return receipts


def provider(root, run, expected_state):
    grant = load(root / "cognition/grant.json")
    require(grant["grant_id"] == run["provider_grant"]["grant_id"] and grant == run["provider_grant"],
            "Original provider grant differs")
    reservation_path = root / "cognition/reservation.json"
    calls_path = root / "provider-calls.jsonl"
    calls = json_lines(calls_path) if calls_path.exists() else []
    if not reservation_path.exists():
        require(expected_state in ("unknown", "deferred", "declined") and not calls
                and not (root / "cognition/send-enter.json").exists()
                and not (root / "cognition/outcome.json").exists(), "Provider evidence exists without its reservation")
        return 0
    reservation = load(reservation_path)
    require(reservation["operation_id"] == run["operations"]["cognition"] and reservation["calls"] == 1
            and reservation["grant_sha256"] == digest(grant), "Provider reservation was replenished")
    require(len(calls) == 1 and calls[0]["operation_id"] == run["operations"]["cognition"]
            and calls[0]["mode"] == "substituted", "Substituted provider submission count differs")
    send = load(root / "cognition/send-enter.json")
    request_raw = (root / "cognition/request-body.raw").read_bytes()
    require(send["body_sha256"] == calls[0]["body_sha256"] and send["body_bytes"] == len(request_raw)
            and hashlib.sha256(request_raw).hexdigest() == reservation["request_sha256"]
            == grant["request_sha256"] == calls[0]["body_sha256"], "Provider request/send bytes differ")
    require(load(root / "cognition/send-return.json") == {"completed_tls_writes": 0},
            "Substituted provider send-return evidence differs")
    outcome_path = root / "cognition/outcome.json"
    if outcome_path.exists():
        outcome = load(outcome_path)
        require(outcome["operation_id"] == run["operations"]["cognition"]
                and outcome["reservation_sha256"] == digest(reservation), "Provider outcome binding differs")
        if expected_state == "completed":
            require(outcome["status"] == "known" and outcome["result"]["state"] == "candidate",
                    "Original provider candidate is unavailable")
        if outcome["status"] == "known":
            result = outcome["result"]
            raw = (root / "cognition/provider-response.json").read_bytes()
            require((root / "cognition/response-body.raw").read_bytes() == raw
                    and hashlib.sha256(raw).hexdigest() == result["provenance"]["response_sha256"],
                    "Provider raw response chain differs")
            provider_response = decoded(raw)
            choice, = provider_response["choices"]
            require(choice["message"]["content"] == result["candidate"]
                    and provider_response["id"] == result["provenance"]["provider_id"]
                    and provider_response["model"] == result["provenance"]["provider_model"]
                    and provider_response["usage"] == result["usage"], "Provider response and candidate differ")
    else:
        require(expected_state == "unknown", "A completed task lacks its provider outcome")
    return len(calls)


def candidate_adoption(root, run, single, requests, receipts):
    """Bind provider, guest, private result, delivery and acknowledgement evidence."""
    if "candidate" not in single:
        require(not ({"result", "acknowledgement"} & set(receipts)),
                "Delivered result lacks its private candidate")
        return
    outcome = load(root / "cognition/outcome.json")
    reference = {"capability": "cognition", "version": 1, "principal": "B",
                 "scope": run["scope"], "operation_id": run["operations"]["cognition"]}
    require(outcome["status"] == "known" and outcome["operation_id"] == reference["operation_id"]
            and outcome["result"]["state"] == "candidate", "Adopted provider candidate is unavailable")
    result = outcome["result"]
    candidate = decoded(result["candidate"])
    require(result["operation_id"] == reference["operation_id"]
            and candidate in ({"operation": "compare"}, {"operation": "sum"})
            and single["candidate"] == {"operation": candidate["operation"],
                "candidate_sha256": digest(candidate), "input_sha256": run["fixture_sha256"],
                "provenance": reference}, "Provider candidate differs from private adoption")
    observed = False
    adopted = False
    for row in requests:
        request = decoded(row["request"])
        command = request.get("command", {})
        lookup = request.get("method") == "lookup" and request.get("reference", {}).get("capability") == "cognition"
        submission = request.get("method") == "execute" and request.get("capability") == "cognition"
        if lookup or submission:
            response = decoded(row["response"])
            if response["status"] == "known":
                require((request["reference"] == reference if lookup else
                         command["action"] == "submit" and command["operation_id"] == reference["operation_id"])
                        and canonical(response["operation"]) == canonical(reference)
                        and canonical(response["result"]) == canonical(result),
                        "Guest candidate response differs from the original provider outcome")
                observed = True
        if (request.get("method") == "execute" and request.get("capability") == "memory"
                and command.get("action") == "transition"
                and command.get("arguments", {}).get("event") == "candidate"):
            require(observed and command["arguments"]["data"] == single["candidate"],
                    "Private candidate adoption lacks its original guest observation")
            adopted = True
    require(adopted, "Private candidate adoption dispatch is missing")
    if "result" not in single:
        require(not ({"result", "acknowledgement"} & set(receipts)),
                "Delivered result lacks its private result")
        return
    projection = {"operation": candidate["operation"],
                  "value": -1 if candidate["operation"] == "compare" else 46}
    result_sha = digest(projection)
    require(canonical(single["result"]) == canonical({**projection, "result_sha256": result_sha,
            "candidate_sha256": digest(candidate)}), "Private result differs from its provider candidate")
    result_reference = {"capability": "messaging", "version": 1, "principal": "B",
                        "scope": run["scope"], "operation_id": run["operations"]["result"]}
    if "result" in receipts:
        require(canonical(receipts["result"]["payload"]) == canonical({
            "task_id": run["task_id"], "fixture_sha256": run["fixture_sha256"],
            "result": projection, "result_digest": result_sha}),
            "Delivered result differs from the private result")
    if "delivery" in single:
        require("result" in receipts and canonical(single["delivery"]) == canonical({
            "message": result_reference, "result_sha256": result_sha,
            "receipt_sha256": digest(receipts["result"])}), "Private delivery differs from its result receipt")
    if "acknowledgement" in receipts:
        require(canonical(receipts["acknowledgement"]["payload"]) == canonical({
            "task_id": run["task_id"], "result_operation": run["operations"]["result"],
            "result_digest": result_sha, "acknowledged": True}),
            "Delivered acknowledgement differs from the private result")
    if "acknowledgement" in single:
        acknowledgement_reference = {"capability": "messaging", "version": 1, "principal": "A",
            "scope": run["scope"], "operation_id": run["operations"]["acknowledgement"]}
        require("acknowledgement" in receipts and canonical(single["acknowledgement"]) == canonical({
            "sender": "A", "task_id": run["task_id"], "result_operation": result_reference,
            "result_sha256": result_sha, "message_operation": acknowledgement_reference,
            "receipt_sha256": digest(receipts["acknowledgement"])}),
            "Private acknowledgement differs from its exact delivered receipt")


def processes(root, run, expected_state, scenario):
    supervisors = rows(root, "supervisor.sqlite", "SELECT * FROM supervisors ORDER BY sequence")
    harness = json_lines(root / "harness-processes.jsonl")
    kills = [row for row in harness if row.get("kind") == "supervisor" and row.get("externally_killed") is True]
    require(len(supervisors) >= len(kills) + 1 and len(harness) == len(supervisors)
            and len({row["pid"] for row in supervisors}) == len(supervisors),
            "Real distinct supervisor processes are missing")
    by_pid = {row["pid"]: row for row in supervisors}
    require(all(row.get("kind") == "supervisor" and row.get("pid") in by_pid for row in harness)
            and all(row.get("returncode") in (0, 2) for row in harness if not row.get("externally_killed"))
            and (expected_state != "completed" or all(row.get("returncode") == 0 for row in harness
                                                      if not row.get("externally_killed"))),
            "Harness process records do not match supervisor exits")
    for kill in kills:
        original = by_pid.get(kill["pid"])
        hold = kill.get("hold", {})
        require(original is not None and kill["returncode"] != 0 and hold.get("pid") == kill["pid"]
                and hold.get("process_start") == original["process_start"]
                and hold.get("supervisor_id") == original["supervisor_id"]
                and hold.get("point") == kill.get("point")
                and hold.get("created_ns", 0) <= kill.get("recorded_ns", 0), "External kill is not bound to the original PID")
    guests = rows(root, "connector.sqlite", "SELECT * FROM guests ORDER BY visit")
    visits = rows(root, "supervisor.sqlite", "SELECT * FROM visits ORDER BY visit")
    require(guests == [] or len(guests) <= run["limits"]["starts"], "B start ceiling exceeded")
    require(len(guests) <= len(visits) and (expected_state == "unknown" or len(guests) == len(visits))
            and len({row["guest_boot"] for row in guests}) == len(guests)
            and len({row["pid"] for row in guests if row["pid"] is not None})
            == len([row["pid"] for row in guests if row["pid"] is not None])
            and (expected_state == "unknown" or all(row["pid"] is not None for row in guests)),
            "Guest boots or process identities were reused")
    for guest, visit in zip(guests, visits):
        for key in ("visit", "launch_operation", "guest_boot", "unit", "invocation", "state"):
            if ((scenario == "ACTIVE_OUTCOME_UNKNOWN" and key in ("unit", "state"))
                    or (scenario == "OUTCOME_UNKNOWN" and key == "unit")
                    or (scenario == "LAUNCH_UNKNOWN" and key == "state")):
                continue
            require(guest[key] == visit[key], "Supervisor and connector visit records differ")
        require(guest["launch_operation"] == run["operations"][
            "bootstrap" if guest["visit"] == 1 else "visit-" + str(guest["visit"])], "Replacement launch operation found")
        if expected_state in ("completed", "deferred", "declined"):
            release = decoded(guest["release"])
            require(guest["state"] == "released" and release["normal"] is True
                    and release["process_absent"] is True and release["returncode"] == 0
                    and release["guest_boot"] == guest["guest_boot"] and release["unit"] == guest["unit"]
                    and release["invocation"] == guest["invocation"], "Normal original-guest release differs")
    if expected_state == "completed":
        require(len(guests) == 3 and [decoded(row["outcome"])["state"] for row in visits]
                == ["recoverable", "waiting", "completed"], "Three-visit recovered outcome differs")
    elif expected_state in ("deferred", "declined"):
        require(len(guests) == 1 and decoded(visits[0]["outcome"])["state"] == expected_state,
                "Terminal branch outcome differs")
    return supervisors, kills, guests, visits


def requests_and_dispatches(root, run, history, scenario):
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
        require(dispatch is not None and dispatch["request"] == request["request"]
                and request["state"] == "answered" and dispatch["response"] == request["response"],
                "Connector and supervisor response chains differ")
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


def windows(root, run, guests, expected_state, scenario):
    scope, = rows(root, "wakeup.sqlite", "SELECT * FROM scope")
    require((scope["run_id"], scope["reef_boot"]) == (run["run_id"], run["reef_boot"]),
            "Wake-up outer-boot scope differs")
    records = rows(root, "wakeup.sqlite", "SELECT * FROM windows ORDER BY issued_ns")
    require(len(records) <= 2, "Replacement wake-up windows found")
    by_visit = {row["visit"]: row for row in guests}
    for row in records:
        visit = int(row["purpose"].removeprefix("visit-"))
        require(visit in (2, 3) and row["operation"] == run["operations"]["visit-" + str(visit)],
                "Wake-up purpose or original operation differs")
        if (row["claim_ns"] is not None and visit in by_visit
                and scenario not in ("ACTIVE_OUTCOME_UNKNOWN", "OUTCOME_UNKNOWN")):
            require(row["unit"] == by_visit[visit]["unit"], "Claim and guest unit differ")
        if row["state"] == "completed":
            require(visit in by_visit and row["invocation"] == by_visit[visit]["invocation"]
                    and row["completed_guest"] == by_visit[visit]["guest_boot"],
                    "Window completion and original guest differ")
    if expected_state != "completed":
        return len([row for row in records if row["claim_ns"] is not None])
    require(len(records) == 2, "Replacement or missing wake-up windows found")
    by_visit = {row["visit"]: row for row in guests}
    for visit, row in zip((2, 3), records):
        guest, issuer = by_visit[visit], by_visit[visit - 1]
        require(row["operation"] == run["operations"]["visit-" + str(visit)]
                and row["purpose"] == "visit-" + str(visit) and row["state"] == "completed"
                and row["claim_ns"] is not None and row["due_ns"] <= row["claim_ns"] < row["expires_ns"]
                and row["unit"] == guest["unit"] and row["invocation"] == guest["invocation"]
                and row["issued_guest"] == issuer["guest_boot"] and row["completed_guest"] == guest["guest_boot"],
                "Original claim/completion identity differs")
    return 2


def guest_frames(root, run, guests, requests, scenario):
    by_visit = {}
    for request in requests:
        by_visit.setdefault(request["visit"], []).append(request)
    nonces = set()
    for guest in guests:
        visit, guest_boot = guest["visit"], guest["guest_boot"]
        records = rows(root, "connector.sqlite", "SELECT * FROM frames WHERE visit=? ORDER BY sequence", (visit,))
        frames = [dict(row, data=decoded(row["data"])) for row in records]
        index = 0
        correlations = set()
        mismatches = []
        position = 0

        def take(event=None):
            nonlocal index
            require(index < len(frames), "Guest frame evidence is incomplete")
            row = frames[index]
            index += 1
            if event is not None:
                require(row["data"].get("event") == event, "Guest frame summary order differs")
            return row

        def frame(sender, expected=None):
            row = take("frame")
            value = row["data"]
            require(value.get("from") == sender and type(value.get("line")) is str
                    and len(value["line"]) <= 1024 and (expected is None or value["line"] == expected),
                    "Raw guest/driver frame differs")
            return value["line"]

        require(frame("guest") == "G4 READY " + guest_boot + " fixture", "Guest READY evidence differs")
        challenge = frame("driver").split()
        require(len(challenge) == 2 and challenge[0] == "CHALLENGE" and ID.fullmatch(challenge[1])
                and challenge[1] not in nonces, "Guest challenge differs")
        nonces.add(challenge[1])
        require(frame("guest") == "G4 CHALLENGE " + challenge[1] + " " + guest_boot,
                "Guest challenge response differs")
        require(frame("driver") == "BIND B " + guest_boot + " " + run["scope"] + " " + run["source_sha256"],
                "Authenticated controller binding differs")

        def header(sender, label, correlation=None):
            parts = frame(sender).split()
            require(len(parts) == 5 and parts[0] == label and ID.fullmatch(parts[1])
                    and HASH.fullmatch(parts[3]) and (correlation is None or parts[1] == correlation),
                    "Invalid transport header")
            size, count = int(parts[2]), int(parts[4])
            require(str(size) == parts[2] and str(count) == parts[4]
                    and 0 < size <= 32768 and 0 < count <= 57, "Unbounded transport header")
            return parts[1], size, parts[3], count

        def response_frames(correlation, size, expected_sha, count):
            chunks = []
            for number in range(count):
                line = frame("driver")
                prefix = "DATA " + correlation + " " + str(number) + " "
                require(line.startswith(prefix) and 0 < len(line) - len(prefix) <= 768,
                        "Driver response chunk differs")
                chunks.append(line[len(prefix):])
            frame("driver", "END " + correlation)
            encoded = "".join(chunks)
            raw = base64.b64decode(encoded, validate=True)
            require(base64.b64encode(raw).decode("ascii") == encoded and len(raw) == size
                    and hashlib.sha256(raw).hexdigest() == expected_sha, "Driver response bytes differ")
            value = decoded(raw)
            require(canonical(value) == raw, "Driver response is not canonical")
            frame("guest", "G4 RECEIVED " + correlation + " " + str(size) + " " + expected_sha)
            return value, expected_sha

        while index < len(frames) and frames[index]["data"].get("line", "").startswith("G4 REQ "):
            parts = frame("guest").split()
            require(len(parts) == 6 and parts[:2] == ["G4", "REQ"] and ID.fullmatch(parts[2])
                    and parts[2] not in correlations and HASH.fullmatch(parts[4]), "Guest request header differs")
            correlation, size, request_sha, count = parts[2], int(parts[3]), parts[4], int(parts[5])
            require(str(size) == parts[3] and str(count) == parts[5] and 0 < size <= 32768 and 0 < count <= 57,
                    "Guest request exceeds its bound")
            correlations.add(correlation)
            chunks = []
            for number in range(count):
                line = frame("guest")
                prefix = "G4 DATA " + correlation + " " + str(number) + " "
                require(line.startswith(prefix) and 0 < len(line) - len(prefix) <= 768,
                        "Guest request chunk differs")
                chunks.append(line[len(prefix):])
            frame("guest", "G4 END " + correlation)
            encoded = "".join(chunks)
            raw = base64.b64decode(encoded, validate=True)
            require(base64.b64encode(raw).decode("ascii") == encoded and len(raw) == size
                    and hashlib.sha256(raw).hexdigest() == request_sha, "Guest request bytes differ")
            request = decoded(raw)
            require(canonical(request) == raw and type(request) is dict, "Guest request is not canonical")
            issued = take("guest-request")["data"]
            require(issued.get("guest_boot") == guest_boot and issued.get("correlation_id") == correlation
                    and issued.get("request_sha256") == request_sha and issued.get("request") == request,
                    "Guest request summary differs from raw bytes")
            backend = take("backend-response")["data"]
            require(backend.get("correlation_id") == correlation and "response" in backend,
                    "Backend response is missing")
            correlation2, response_size, response_sha, response_count = header("driver", "RES", correlation)
            response, response_sha2 = response_frames(correlation2, response_size, response_sha, response_count)
            require(response == backend["response"], "Guest and backend responses differ")
            received = take("guest-response")["data"]
            require(received.get("correlation_id") == correlation
                    and received.get("response_sha256") == response_sha2 and received.get("response") == response,
                    "Guest response summary differs")
            require(position < len(by_visit.get(visit, [])), "Raw guest request inventory differs")
            connector = by_visit[visit][position]
            position += 1
            require(connector["state"] == "answered" and decoded(connector["response"]) == response,
                    "Connector response and raw frames differ")
            if decoded(connector["request"]) != request:
                mismatches.append((correlation, request))
        outcome = decoded(guest["outcome"])
        opportunity = outcome.get("next_opportunity") or "-"
        reason = outcome.get("reason") or "-"
        frame("guest", "G4 DONE " + outcome["state"] + " " + guest_boot + " " + opportunity + " " + reason)
        finished = take("guest-finished")["data"]
        require(finished.get("guest_boot") == guest_boot and finished.get("state") == outcome["state"]
                and finished.get("next_opportunity") == outcome.get("next_opportunity")
                and finished.get("reason") == outcome.get("reason") and index == len(frames),
                "Guest outcome and raw frames differ")
        require(position == len(by_visit.get(visit, [])), "Connector request inventory and raw frames differ")
        if scenario == "CONFLICT" and visit == 1:
            require(len(mismatches) == 1 and mismatches[0][1].get("capability") == "cognition",
                    "Conflict evidence does not contain the changed pending request")
        else:
            require(not mismatches, "Pending request differs from raw guest bytes")


def fault_f1(root, run, kills, requests, dispatches):
    require(len(kills) == 1 and kills[0]["point"] == "before-dispatch:cognition", "F1 kill point differs")
    killed = kills[0]["hold"]["supervisor_id"]
    cognition = []
    for request in requests:
        value = decoded(request["request"])
        if value.get("capability") == "cognition" and value["command"]["action"] == "submit":
            cognition.append((request, value))
    require(len(cognition) == 1, "F1 contains a duplicate provider request")
    request, value = cognition[0]
    dispatch = next(row for row in dispatches if row["correlation"] == request["correlation"])
    require(value["command"]["operation_id"] == run["operations"]["cognition"]
            and dispatch["supervisor_id"] != killed and dispatch["prepared_ns"] >= kills[0]["recorded_ns"],
            "F1 dispatch did not recover under the replacement supervisor")
    events = rows(root, "memory/task.sqlite", "SELECT request FROM events")
    intents = [decoded(row["request"]) for row in events]
    intents = [row for row in intents if row["event"] == "intent" and row["data"]["slot"] == "cognition"]
    require(len(intents) == 1 and intents[0]["data"]["operation"]["operation_id"]
            == run["operations"]["cognition"], "F1 durable intent differs")


def fault_f2(root, run, kills, requests, dispatches):
    require(len(kills) == 1 and kills[0]["point"] == "after-dispatch:cognition", "F2 kill point differs")
    killed = kills[0]["hold"]["supervisor_id"]
    cognition = []
    for request in requests:
        value = decoded(request["request"])
        if value.get("capability") == "cognition" and value["command"]["action"] == "submit":
            cognition.append((request, value))
    require(len(cognition) == 1, "F2 contains a duplicate provider request")
    request, value = cognition[0]
    dispatch = next(row for row in dispatches if row["correlation"] == request["correlation"])
    require(value["command"]["operation_id"] == run["operations"]["cognition"]
            and dispatch["supervisor_id"] == killed
            and dispatch["prepared_ns"] <= kills[0]["hold"]["created_ns"] <= kills[0]["recorded_ns"]
            <= dispatch["responded_ns"] and request["answered_ns"] >= kills[0]["recorded_ns"],
            "F2 did not recover the original prepared dispatch after the kill")
    lookups = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='original-lookup'")
    require(any(row["operation_id"] == run["operations"]["cognition"]
                and row["supervisor_id"] != killed and row["created_ns"] >= kills[0]["recorded_ns"]
                for row in lookups), "F2 did not query the original cognition operation")
    calls = json_lines(root / "provider-calls.jsonl")
    require(len(calls) == 1 and calls[0]["created_ns"] <= kills[0]["hold"]["created_ns"],
            "F2 provider outcome was not durable before the kill")


def fault_f3(root, run, kills, guests):
    require([row["point"] for row in kills] == ["after-claim:2", "after-outcome:2", "after-release-record:2"],
            "F3 kill points differ")
    first, second, third = kills
    guest, = [row for row in guests if row["visit"] == 2]
    claims = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='claim-consumed'")
    require(any(row["operation_id"] == run["operations"]["visit-2"]
                and row["supervisor_id"] == first["hold"]["supervisor_id"]
                and row["created_ns"] <= first["hold"]["created_ns"] for row in claims)
            and guest["started_ns"] >= first["recorded_ns"],
            "F3 launch was not reconciled after the original claim")
    outcomes = rows(root, "connector.sqlite", "SELECT * FROM events WHERE kind='guest-outcome'")
    require(any(decoded(row["data"])["visit"] == 2 and row["created_ns"] <= second["hold"]["created_ns"]
                for row in outcomes) and guest["started_ns"] < second["recorded_ns"],
            "F3 guest outcome was not durable before the second kill")
    release = decoded(guest["release"])
    require(release["finished_ns"] >= second["recorded_ns"] <= third["hold"]["created_ns"]
            and release["guest_boot"] == guest["guest_boot"] and release["invocation"] == guest["invocation"],
            "F3 did not release the original active guest")
    completions = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='window-completed'")
    require(any(row["operation_id"] == run["operations"]["visit-2"]
                and row["created_ns"] >= third["recorded_ns"] for row in completions),
            "F3 did not complete the original window after the release-record kill")


def fault_f4(root, run, kills, supervisors, requests, dispatches, history):
    require([row["point"] for row in kills] == [
        "after-dispatch:result", "after-dispatch:ack", "after-dispatch:completion", "after-summary-record"],
        "F4 kill points differ")
    require(len(supervisors) == 6, "F4 summary recovery and terminal replay processes are missing")
    by_correlation = {row["correlation"]: row for row in dispatches}
    lookups = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='original-lookup'")

    def recovered(index, correlation, operation):
        kill = kills[index]
        dispatch = by_correlation[correlation]
        require(dispatch["supervisor_id"] == kill["hold"]["supervisor_id"]
                and dispatch["prepared_ns"] <= kill["hold"]["created_ns"] <= kill["recorded_ns"]
                <= dispatch["responded_ns"], "F4 response absence or recovery chronology differs")
        require(any(row["operation_id"] == operation and row["supervisor_id"] != kill["hold"]["supervisor_id"]
                    and row["created_ns"] >= kill["recorded_ns"] for row in lookups),
                "F4 original operation was not queried after the kill")
        return dispatch

    result_request = None
    completion_request = None
    for request in requests:
        value = decoded(request["request"])
        if value.get("method") != "execute":
            continue
        command = value["command"]
        if value.get("capability") == "messaging" and command["action"] == "send_result":
            result_request = request
        if (value.get("capability") == "memory" and command["action"] == "transition"
                and command["arguments"]["event"] == "completion"):
            completion_request = request
    require(result_request is not None and completion_request is not None, "F4 original result/completion request is missing")
    recovered(0, result_request["correlation"], run["operations"]["result"])
    require(result_request["answered_ns"] >= kills[0]["recorded_ns"], "F4 result response predates recovery")
    recovered(1, "A:acknowledge:send", run["operations"]["acknowledgement"])
    completion_operation = run["memory_binding"]["controller"]["operations"]["op:memory:completion"]
    recovered(2, completion_request["correlation"], completion_operation)
    require(completion_request["answered_ns"] >= kills[2]["recorded_ns"], "F4 completion response predates recovery")
    require(history[-1]["event"] == "completion"
            and len([row for row in history if row["event"] == "completion"]) == 1,
            "F4 has a duplicate or post-completion task effect")
    replay_ids = {row["supervisor_id"] for row in supervisors[-2:]}
    later = [decoded(row["request"]) for row in dispatches if row["supervisor_id"] in replay_ids]
    require(not any(row.get("method") == "execute" and "operation_id" in row["command"] for row in later),
            "Completion or terminal replay prepared a new effect")


def fault_f2u(root, run, kills, guests, dispatches):
    require([row["point"] for row in kills] == ["after-provider-send:cognition", "after-original-unresolved"],
            "F2U kill points differ")
    require(not (root / "cognition/outcome.json").exists()
            and (root / "cognition/send-return.json").exists(), "F2U outcome absence is not bound to the send boundary")
    require(len(guests) == 1 and guests[0]["state"] == "released", "F2U started a replacement visit")
    killed = kills[0]["hold"]["supervisor_id"]
    dispatch, = [row for row in dispatches if decoded(row["request"]).get("capability") == "cognition"]
    require(dispatch["supervisor_id"] == killed and dispatch["responded_ns"] >= kills[0]["recorded_ns"],
            "F2U original dispatch was not recovered")
    lookups = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='original-lookup'")
    require(any(row["operation_id"] == run["operations"]["cognition"]
                and row["supervisor_id"] != killed for row in lookups), "F2U did not query the original reservation")
    summary = load(root / "summary.json")
    require(summary["reason"] == "original_outcome_unresolved" and summary["original_claims"] == 0,
            "F2U uncertainty was rewritten or followed by another claim")
    require(rows(root, "wakeup.sqlite", "SELECT * FROM windows") == [], "F2U registered a later effect")
    history = rows(root, "memory/task.sqlite", "SELECT request FROM events ORDER BY version")
    require([decoded(row["request"])["event"] for row in history] == ["decision", "intent"],
            "F2U continued with new task effects after the unresolved lookup")


def fault_guest_unknown(root, kills, guests):
    require(len(kills) == 1 and kills[0]["point"] == "after-outcome:2", "Guest-unknown kill point differs")
    require(len(guests) == 2 and guests[1]["state"] == "outcome"
            and guests[1]["process_start"] == "identity-mismatch" and guests[1]["release"] is None,
            "Unresolved guest identity was hidden or replaced")
    summary = load(root / "summary.json")
    require(summary["task_state"] == "unknown" and "unresolved" in summary["reason"]
            and summary["guest_starts"] == 2 and summary["original_claims"] == 1,
            "Unresolved guest did not stop within the original start/claim budget")


def fault_revoked(root, run, kills, guests, dispatches):
    require(len(kills) == 1 and kills[0]["point"] == "before-dispatch:cognition", "Revocation kill point differs")
    authority = load(root / "authority.json")
    require(authority["revoked"] == [run["provider_grant"]["grant_id"]], "Current revocation evidence differs")
    require(not (root / "cognition/reservation.json").exists() and not (root / "provider-calls.jsonl").exists()
            and len(guests) == 1 and guests[0]["state"] == "released",
            "Revoked authority produced a provider or replacement effect")
    dispatch, = [row for row in dispatches if decoded(row["request"]).get("capability") == "cognition"]
    require(dispatch["supervisor_id"] != kills[0]["hold"]["supervisor_id"], "Revoked dispatch was not re-evaluated")
    outcome = decoded(dispatch["response"])
    require(outcome["status"] == "rejected" and outcome["reason"] == "not_authorized",
            "Revoked cognition dispatch was not explicitly denied")


def fault_active_outcome(root, kills, guests, visits):
    require(len(kills) == 1 and kills[0]["point"] == "after-outcome:2", "Active-outcome kill point differs")
    require(len(guests) == 2 and guests[1]["unit"] == "changed-unit" and guests[1]["state"] == "outcome"
            and guests[1]["release"] is None and visits[1]["state"] == "active" and visits[1]["outcome"] is None,
            "Changed active outcome was adopted or released")
    summary = load(root / "summary.json")
    require(summary["task_state"] == "unknown" and summary["guest_starts"] == 2
            and summary["original_claims"] == 1, "Changed active outcome did not stop in place")


def fault_outcome_unknown(root, kills, guests, visits):
    require(len(kills) == 1 and kills[0]["point"] == "after-outcome:2", "Outcome-identity kill point differs")
    require(len(guests) == 2 and guests[1]["unit"] == "changed-unit" and guests[1]["state"] == "outcome"
            and guests[1]["release"] is None and visits[1]["state"] == "outcome",
            "Changed outcome identity was released before reconciliation")
    require(load(root / "summary.json")["task_state"] == "unknown", "Outcome identity mismatch did not stop")


def fault_conflict(root, run, kills, guests, dispatches):
    require(len(kills) == 1 and kills[0]["point"] == "after-dispatch:cognition", "Conflict kill point differs")
    dispatch, = [row for row in dispatches if decoded(row["request"]).get("capability") == "cognition"]
    request, outcome = decoded(dispatch["request"]), decoded(dispatch["response"])
    require(request["command"]["arguments"]["source_sha256"] == "00" * 32
            and outcome["status"] == "unknown" and outcome["reason"] == "original_operation_conflict",
            "Changed request content adopted the original receipt")
    require(len(guests) == 1 and guests[0]["state"] == "released"
            and load(root / "summary.json")["reason"] == "original_operation_conflict",
            "Operation conflict did not stop without a replacement")
    events = rows(root, "supervisor.sqlite", "SELECT * FROM events WHERE kind='original-conflict'")
    require(any(row["operation_id"] == run["operations"]["cognition"]
                and row["supervisor_id"] != kills[0]["hold"]["supervisor_id"] for row in events),
            "Operation conflict was not independently retained")


def fault_terminal(root, kills, supervisors, guests):
    require(not kills and len(supervisors) == 2 and len(guests) == 1 and guests[0]["state"] == "released",
            "Terminal replay processes differ")
    require(rows(root, "wakeup.sqlite", "SELECT * FROM windows") == []
            and not (root / "cognition/reservation.json").exists()
            and load(root / "summary.json")["task_state"] in ("deferred", "declined"),
            "Terminal branch produced a later effect")


def fault_launch_unknown(root, guests, visits):
    require(len(guests) == 1 and len(visits) == 1 and visits[0]["state"] == "claimed",
            "Unresolved launch produced a later visit")
    guest = guests[0]
    require(type(guest["pid"]) is int and guest["pid"] > 0 and guest["process_start"]
            and guest["state"] == "unknown" and guest["release"] is None and guest["outcome"] is None,
            "Started but unresolved launch lacks identity or was treated as a normal guest")
    summary = load(root / "summary.json")
    require(summary["task_state"] == "unknown" and summary["guest_starts"] == 1
            and summary["provider_submissions"] == 0 and summary["original_claims"] == 0,
            "Unresolved launch was counted as zero or produced another effect")


def fault_revoked_claim(root, kills, guests, visits):
    require(len(kills) == 1 and kills[0]["point"] == "after-claim:2", "Revoked-claim kill point differs")
    require(len(guests) == 1 and len(visits) == 2 and visits[1]["state"] == "claimed",
            "Unstarted revoked visit was launched or misrecorded")
    summary = load(root / "summary.json")
    require(summary["task_state"] == "unknown" and summary["guest_starts"] == 1
            and summary["original_claims"] == 1, "Unstarted revoked visit was counted as a B start")


def audit(directory):
    gates = {name: False for name in ("sealed_source", "real_supervisor_restarts", "original_operations",
                                      "guest_reconciliation", "resource_ceilings", "functional",
                                      "native", "habitat", "provider")}
    try:
        root = Path(directory).resolve(strict=True)
        manifest = load(root / "manifest.json")
        if manifest.get("format") == "reef-live-supervisor-recovery-proof-v1":
            from verification.task_lifecycle.verify_live_recovery import audit_live
            return audit_live(root, manifest, gates)
        require(manifest.get("scenario") in ("F1", "F2", "F2U", "F3", "F4", "GUEST_UNKNOWN",
                                               "ACTIVE_OUTCOME_UNKNOWN", "OUTCOME_UNKNOWN", "CONFLICT", "REVOKED",
                                               "REVOKED_CLAIM", "LAUNCH_UNKNOWN", "DEFER", "DECLINE"),
                "Unsupported recovery fault scenario")
        sealed(root, manifest)
        gates["sealed_source"] = True
        run = validate_identity(root, manifest)
        expected = manifest["expected_state"]
        require(expected in ("completed", "deferred", "declined", "unknown"), "Invalid expected recovery outcome")
        binding, history, single, intents = memory(root, run, expected)
        actual_history = [(row["event"], row["data"].get("slot", row["data"].get("visit"))) for row in history]
        unknown_prefixes = {"LAUNCH_UNKNOWN": 0, "F2U": 2, "CONFLICT": 2, "REVOKED": 2, "REVOKED_CLAIM": 6,
                            "GUEST_UNKNOWN": 14, "ACTIVE_OUTCOME_UNKNOWN": 14, "OUTCOME_UNKNOWN": 14}
        if manifest["scenario"] in unknown_prefixes:
            require(actual_history == list(PERFORM_HISTORY[:unknown_prefixes[manifest["scenario"]]]),
                    "Bounded-unknown history contains later effects")
        receipts = messages(root, run, expected)
        provider_calls = provider(root, run, expected)
        supervisors, kills, guests, visits = processes(root, run, expected, manifest["scenario"])
        gates["real_supervisor_restarts"] = True
        requests, dispatches = requests_and_dispatches(root, run, history, manifest["scenario"])
        if expected == "completed":
            correlations = {row["correlation"] for row in dispatches}
            require({"A:request", "A:acknowledge:send"} <= correlations,
                    "Original request or acknowledgement dispatch is missing")
        if manifest["scenario"] != "LAUNCH_UNKNOWN":
            guest_frames(root, run, guests, requests, manifest["scenario"])
        candidate_adoption(root, run, single, requests, receipts)
        claims = windows(root, run, guests, expected, manifest["scenario"])
        gates["guest_reconciliation"] = True
        if manifest["scenario"] in ("DEFER", "DECLINE"):
            fault_terminal(root, kills, supervisors, guests)
        elif manifest["scenario"] == "F1":
            fault_f1(root, run, kills, requests, dispatches)
        elif manifest["scenario"] == "F2":
            fault_f2(root, run, kills, requests, dispatches)
        elif manifest["scenario"] == "F2U":
            fault_f2u(root, run, kills, guests, dispatches)
        elif manifest["scenario"] == "F3":
            fault_f3(root, run, kills, guests)
        elif manifest["scenario"] == "F4":
            fault_f4(root, run, kills, supervisors, requests, dispatches, history)
        elif manifest["scenario"] == "GUEST_UNKNOWN":
            fault_guest_unknown(root, kills, guests)
        elif manifest["scenario"] == "ACTIVE_OUTCOME_UNKNOWN":
            fault_active_outcome(root, kills, guests, visits)
        elif manifest["scenario"] == "OUTCOME_UNKNOWN":
            fault_outcome_unknown(root, kills, guests, visits)
        elif manifest["scenario"] == "CONFLICT":
            fault_conflict(root, run, kills, guests, dispatches)
        elif manifest["scenario"] == "REVOKED":
            fault_revoked(root, run, kills, guests, dispatches)
        elif manifest["scenario"] == "REVOKED_CLAIM":
            fault_revoked_claim(root, kills, guests, visits)
        elif manifest["scenario"] == "LAUNCH_UNKNOWN":
            fault_launch_unknown(root, guests, visits)
        gates["original_operations"] = True
        summary = load(root / "summary.json")
        stored_summary = rows(root, "supervisor.sqlite", "SELECT value FROM summary WHERE slot=1")
        require(len(stored_summary) == 1 and decoded(stored_summary[0]["value"]) == summary,
                "Terminal summary file and supervisor journal differ")
        require(summary["run_id"] == run["run_id"] and summary["task_id"] == run["task_id"]
                and summary["task_state"] == expected and summary["guest_starts"] == len(guests)
                and summary["provider_submissions"] == provider_calls and summary["original_claims"] == claims
                and len(guests) <= 3 and provider_calls <= 1 and claims <= 2, "Summary or resource accounting differs")
        gates["resource_ceilings"] = True
        gates["functional"] = True
        return {"status": "pass", "scope": "local-process", "task_state": expected,
                "gates": gates, "pending": ["native", "habitat", "provider"], "errors": [],
                "observations": {"supervisor_processes": len(supervisors), "external_kills": len(kills),
                                 "guest_starts": len(guests), "provider_submissions": provider_calls,
                                 "original_claims": claims, "messages": len(receipts),
                                 "task_records": len(history)}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, StopIteration,
            sqlite3.Error, InvalidProof) as error:
        return {"status": "fail", "scope": None, "task_state": None, "gates": gates,
                "pending": [name for name, passed in gates.items() if not passed],
                "errors": [str(error)], "observations": {}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    args = parser.parse_args()
    result = audit(args.directory)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
