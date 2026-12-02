"""Audit a separately bound, one-Habitat terminal choice from raw evidence.

This profile never promotes historical substituted terminal proofs. Only the
standard library and other independent proof-verifier helpers are imported.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid5
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"

try:
    from verification.task_lifecycle.verify_task_proof import InvalidProof, _path, _rows, _sealed, canonical, decoded, digest, load, reference, require
    from verification.task_lifecycle.verify_controller_proof import _boot_time, _guest_frames, _identifier, _preservation, _readback, _terminal_memory, _terminal_messages, _worker_response, CAPABILITIES, CONTROLLER_LABELS
except ImportError:
    from verify_task_proof import InvalidProof, _path, _rows, _sealed, canonical, decoded, digest, load, reference, require
    from verify_controller_proof import _boot_time, _guest_frames, _identifier, _preservation, _readback, _terminal_memory, _terminal_messages, _worker_response, CAPABILITIES, CONTROLLER_LABELS


HASH = re.compile("[0-9a-f]{64}")
LIMITS = {"starts": 1, "provider_calls": 0, "windows": 0, "requests": 1,
          "results": 0, "acknowledgements": 0, "wall_seconds": 180,
          "habitat_runtime_seconds": 100, "habitat_memory_bytes": 536870912,
          "guest_memory_mib": 256, "cpus": 1, "message_bytes": 2048,
          "retention_seconds": 86400, "quiet_seconds": 5}


def independent_rule(document, expected):
    """Recompute semantic rule and complete head hashes without runtime code."""
    require(type(document) is dict and set(document) == {
        "format", "run_id", "task_id", "scope", "generation", "rule", "head_sha256",
        "status", "writes_paused", "adoption", "revision"}, "Independent rule fields differ")
    require(document["format"] == "reef-independent-task-rule-v1"
            and document["status"] == "ready" and document["writes_paused"] is False
            and type(document["generation"]) is int and document["generation"] == 1
            and document["adoption"] is None and document["revision"] is None,
            "Independent rule is unavailable or not generation one")
    require(_identifier(document["run_id"]) and _identifier(document["task_id"])
            and document["run_id"] != document["task_id"]
            and all(document[key] == expected[key] for key in ("run_id", "task_id", "scope")),
            "Independent rule scope or task differs")
    prefix, boot = document["scope"].split(":")
    require(prefix == document["run_id"] and str(UUID(boot)) == boot,
            "Independent rule outer boot differs")
    rule = document["rule"]
    require(type(rule) is dict and set(rule) == {"rule_version", "rule_text", "task_choice", "rule_sha256"}
            and rule["task_choice"] in ("defer", "decline"), "Independent terminal rule fields differ")
    choice = rule["task_choice"]
    require(rule["rule_version"] == "task-controller-" + choice + "-v1"
            and rule["rule_text"] == "REEF bounded task controller fixture: " + choice + " a new non-binding task."
            and rule["rule_sha256"] == digest({key: value for key, value in rule.items() if key != "rule_sha256"})
            and document["head_sha256"] == digest({key: value for key, value in document.items()
                                                   if key != "head_sha256"}),
            "Independent rule content does not match its canonical hashes")
    actual = {"generation": 1, "head_sha256": document["head_sha256"],
              "rule_version": rule["rule_version"], "rule_sha256": rule["rule_sha256"]}
    require(canonical(actual) == canonical(expected["rule_ref"]),
            "Independent rule differs from the approved reference")
    return actual


def zero_effects(root, manifest, *, expected_starts=1):
    """Read final stores rather than trusting the driver's zero-effect totals."""
    scope, = _rows(root, "wakeup.sqlite", "SELECT run_id,reef_boot FROM scope")
    windows = _rows(root, "wakeup.sqlite", "SELECT * FROM windows")
    messages = _rows(root, "messaging/messages.sqlite", "SELECT kind FROM messages")
    provider_files = sorted(path.relative_to(root / "cognition").as_posix()
                            for path in (root / "cognition").rglob("*") if path.is_file())
    require(scope["run_id"] == manifest["run_id"]
            and scope["run_id"] + ":" + scope["reef_boot"] == manifest["scope"]
            and not windows and not provider_files and messages == [{"kind": "request"}],
            "Terminal branch has a window, provider grant/reservation, result, or acknowledgement")
    meta, = _rows(root, "memory/task.sqlite", "SELECT version,head FROM meta")
    require(type(meta["version"]) is int and meta["version"] == 1
            and type(meta["head"]) is str and HASH.fullmatch(meta["head"]),
            "Terminal branch did not retain exactly its original decision")
    return {"memory_version": meta["version"], "memory_head": meta["head"], "messages": 1,
            "windows": 0, "provider_files": [], "starts": expected_starts}


def replay(root, manifest, boot, history, readback, *, expected_starts=1):
    record = load(_path(root, "terminal-replay.json"))
    require(set(record) == {"started_ns", "finished_ns", "started_monotonic_ns", "finished_monotonic_ns",
                            "context", "lookup", "replay", "read", "before", "after", "coordinator"}
            and all(type(record[key]) is int and record[key] > 0 for key in (
                "started_ns", "finished_ns", "started_monotonic_ns", "finished_monotonic_ns"))
            and record["started_ns"] <= record["finished_ns"]
            and record["started_monotonic_ns"] <= record["finished_monotonic_ns"],
            "Terminal replay bounds differ")
    context = record["context"]
    require(set(context) == {"principal", "scope", "guest_boot"}
            and context["principal"] == "B" and context["scope"] == manifest["scope"]
            and str(UUID(context["guest_boot"])) == context["guest_boot"]
            and context["guest_boot"] != boot["guest_boot"], "Terminal replay did not use a fresh scoped Session")
    decision, = history
    ref = reference(manifest["scope"], "memory", decision["operation_id"])
    response = {"status": "known", "reason": None, "operation": ref, "result": {"receipt": decision}}
    expected = {
        "lookup": {"request": {"method": "lookup", "operation": ref}, "response": response},
        "replay": {"request": {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "transition", "operation_id": decision["operation_id"],
            "arguments": {"task_id": manifest["task_id"], "expected_version": 0,
                          "event": "decision", "data": decision["data"]}}}, "response": response},
        "read": {"request": {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "read", "arguments": {"task_id": manifest["task_id"]}}},
            "response": {"status": "known", "reason": None, "operation": None, "result": {"task": readback}}},
    }
    require(all(canonical(record[key]) == canonical(value) for key, value in expected.items()),
            "Terminal replay replaced its original operation, receipt, or readback")
    snapshot = zero_effects(root, manifest, expected_starts=expected_starts)
    require(canonical(record["before"]) == canonical(record["after"]) == canonical(snapshot)
            and canonical(record["coordinator"]) == canonical({"state": manifest["expected_state"],
                "starts": 0, "next_opportunity": None, "reason": None, "replayed": True}),
            "Terminal replay changed durable effects or restarted the coordinator")
    return record


def _lines(root, name):
    return [decoded(line) for line in _path(root, name).read_bytes().splitlines()]


def functional(root, manifest, boot, document, *, frame_verifier=_guest_frames):
    """Tie raw guest-origin frames to the sole durable decision and read model."""
    binding, history = _terminal_memory(root, manifest, boot)
    receipts = _terminal_messages(root, manifest)
    recovered = _readback(root, binding, history, manifest["expected_state"])
    operations = binding["controller"]["operations"]
    require(all(operations["op:" + name] == manifest["operations"][name]
                for name in ("cognition", "result", "visit-2", "visit-3")),
            "Terminal effect catalogue differs from its task binding")
    rows = _lines(root, "events.jsonl")
    require([row.get("sequence") for row in rows] == list(range(1, len(rows) + 1))
            and all(set(row) == {"sequence", "visit", "guest_boot", "principal", "kind", "request", "response"}
                    and row["kind"] == "session" for row in rows), "Terminal Session sequence differs")
    a_events = [row for row in rows if row["principal"] == "A"]
    require(len(a_events) <= 1, "Terminal Session contains later A activity")
    if a_events:
        requester, = a_events
        require(requester["visit"] == 0 and requester["request"] == {
            "method": "execute", "capability": "messaging", "command": {
                "version": 1, "action": "send_request", "operation_id": manifest["operations"]["request"],
                "arguments": {"task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"],
                              "non_binding": True}}}
                and canonical(requester["response"]) == canonical(_worker_response(
                    receipts["request"], "A", manifest["scope"])), "Terminal A Session request differs")
    events = [row for row in rows if row["principal"] != "A"]
    require(len(events) == 7 and all(row["principal"] == "B" and row["visit"] == 1
                                    and row["guest_boot"] == boot["guest_boot"] for row in events),
            "Terminal Session is not exactly seven calls from the sole guest")
    decision, = history
    requests = [
        {"method": "describe"},
        {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "discover", "arguments": {}}},
        {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "read", "arguments": {"task_id": manifest["task_id"]}}},
        {"method": "execute", "capability": "rules", "command": {
            "version": 1, "action": "read", "arguments": {}}},
        {"method": "execute", "capability": "messaging", "command": {
            "version": 1, "action": "inbox", "arguments": {"kind": "request"}}},
        {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "transition", "operation_id": decision["operation_id"],
            "arguments": {"task_id": manifest["task_id"], "expected_version": 0,
                          "event": "decision", "data": decision["data"]}}},
        {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "read", "arguments": {"task_id": manifest["task_id"]}}},
    ]
    require(canonical([row["request"] for row in events]) == canonical(requests),
            "Terminal guest exceeded its finite read/decision calls")
    description = events[0]["response"]
    require(len(description) == len(CAPABILITIES) and {item["name"] for item in description} == CAPABILITIES,
            "Terminal capability discovery differs")
    initial = {**recovered, "version": 0, "head_sha256": digest({"format": "reef-task-ledger-v1", "binding": binding}),
               "history": [], "state": "received", "decision": None}
    expected_results = [
        {"task_id": manifest["task_id"], "version": 0, "head_sha256": initial["head_sha256"], "state": "received"},
        {"task": initial},
        {"rule": document["rule"], "generation": document["generation"], "head_sha256": document["head_sha256"]},
        {"items": [receipts["request"]]},
        {"receipt": decision},
        {"task": recovered},
    ]
    for index, (row, result) in enumerate(zip(events[1:], expected_results), 1):
        expected = {"status": "known", "reason": None, "result": result,
                    "operation": reference(manifest["scope"], "memory", decision["operation_id"]) if index == 5 else None}
        require(canonical(row["response"]) == canonical(expected),
                "Terminal guest observation differs from raw rule, receipt, or private state")
    frame_verifier(root, manifest, [boot], events, None)
    return binding, history, receipts, recovered, events


def approved_binding(root, manifest, expected_hash, *, connector_loss=False):
    raw = _path(root, "approved-binding.json").read_bytes()
    require(type(expected_hash) is str and HASH.fullmatch(expected_hash)
            and expected_hash == manifest["approved_binding_sha256"] == sha256(raw).hexdigest(),
            "Native terminal proof requires the externally pinned approved binding digest")
    approved = decoded(raw)
    native_fields = {"reef_boot", "hostname", "bios_uuid", "identities", "source_files",
                     "source_sha256", "entry_files", "enrolled_inventory_sha256", "head_file_sha256", "images"}
    profile = "connector-loss" if connector_loss else "terminal"
    extra_fields = {"connector_loss"} if connector_loss else set()
    require(set(approved) == native_fields | extra_fields | {
        "format", "run_id", "task_id", "authorization", "enrolled_rule_ref", "rule_document", "rule_ref",
        "fixture", "fixture_sha256", "bootstrap", "limits", "not_before_ns", "expires_ns", "retain_until_ns"}
            and approved["format"] == "reef-native-" + profile + "-run-v1"
            and canonical(approved["limits"]) == canonical(LIMITS),
            "Native terminal authorization fields or ceilings differ")
    authorization = approved["authorization"]
    require(set(authorization) == {"authorized", "reference", "scope"}
            and authorization["authorized"] is True
            and authorization["scope"] == ("native-connector-loss" if connector_loss else "native-terminal-task")
            and type(authorization["reference"]) is str and 1 <= len(authorization["reference"]) <= 256
            and authorization["reference"] != "pending", "Fresh terminal authorization is missing")
    require(all(approved[key] == manifest[key] for key in (
        "run_id", "task_id", "source_sha256", "fixture", "fixture_sha256"))
            and manifest["scope"] == approved["run_id"] + ":" + approved["reef_boot"]
            and approved["fixture"] == {"allowed_operations": ["compare", "sum"], "measurements": [17, 29]}
            and approved["fixture_sha256"] == digest(approved["fixture"]),
            "Terminal authorization does not bind the original task fixture")
    require(approved["hostname"] == "reef-core-01"
            and all(str(UUID(approved[key])) == approved[key] for key in ("reef_boot", "bios_uuid")),
            "Native host or outer boot binding differs")
    require(all(type(approved[key]) is int for key in ("not_before_ns", "expires_ns", "retain_until_ns"))
            and 0 < approved["not_before_ns"] < approved["expires_ns"] < approved["retain_until_ns"]
            <= approved["not_before_ns"] + 86_400_000_000_000, "Finite terminal authorization bounds differ")
    bootstrap = approved["bootstrap"]
    require(set(bootstrap) == {"grant_id", "not_before_ns", "expires_ns", "approval_ref"}
            and bootstrap["grant_id"] == manifest["operations"]["bootstrap"]
            and bootstrap["approval_ref"] == authorization["reference"]
            and approved["not_before_ns"] <= bootstrap["not_before_ns"] < bootstrap["expires_ns"] <= approved["expires_ns"],
            "Original bootstrap authorization differs")
    require(set(approved["identities"]) == {"A", "B", "core", "kvm_gid"}
            and type(approved["identities"]["kvm_gid"]) is int and approved["identities"]["kvm_gid"] > 0
            and manifest["kvm_gid"] == approved["identities"]["kvm_gid"], "KVM identity binding differs")
    for role, name in (("A", "A"), ("B", "B"), ("Core", "core")):
        identity = approved["identities"][name]
        require(set(identity) == {"name", "uid", "gid"}
                and all(type(identity[key]) is int and identity[key] > 0 for key in ("uid", "gid"))
                and type(identity["name"]) is str and 1 <= len(identity["name"]) <= 64
                and canonical(manifest["identities"][role]) == canonical({**identity, "groups": []}),
                "Native account identity differs from approval")
    require(len({approved["identities"][name]["uid"] for name in ("A", "B", "core")}) == 3,
            "Native account identities overlap")
    require(set(approved["images"]) == {"kernel_sha256", "stock_initramfs_sha256", "qemu_sha256", "image_sha256", "controller_sha256"}
            and all(type(value) is str and HASH.fullmatch(value) for value in approved["images"].values())
            and approved["images"]["controller_sha256"] == manifest["controller_sha256"], "Approved Habitat images differ")
    require(approved["source_files"] == load(_path(root, "source-manifest.json"))
            and all(name in approved["source_files"] for name in (
                "experiments/task_lifecycle/task_guest.sh", "experiments/task_lifecycle/task_rules.py",
                "experiments/task_lifecycle/task_live_terminal.py", "experiments/task_lifecycle/task_endpoint.py")),
            "Native terminal runtime source is not captured")
    if connector_loss:
        require(canonical(approved["connector_loss"]) == canonical({
            "cut": "decision-response-durable", "connector_processes": 2, "external_kills": 1, "visit": 1})
            and approved["rule_document"]["rule"]["task_choice"] == "decline",
            "Approved connector fault budget or terminal choice differs")
    return approved


def preservation(root, manifest, approved):
    _preservation(root, manifest)
    require(load(_path(root, "source-after.json")) == approved["source_files"], "Frozen source changed during the run")
    admission = load(_path(root, "admission.json"))
    fields = ("reef_boot", "hostname", "bios_uuid", "identities", "source_files", "source_sha256",
              "entry_files", "enrolled_inventory_sha256", "head_file_sha256", "images")
    require(all(canonical(admission[key]) == canonical(approved[key]) for key in fields)
            and approved["not_before_ns"] <= admission["observed_ns"] < approved["expires_ns"]
            and admission["starts"] == 0 and admission["provider_submissions"] == 0,
            "Actual native admission differs from the approved binding")
    require(load(_path(root, "enrolled-before.json")) == admission["enrolled_inventory"]
            and load(_path(root, "entry-before.json")) == admission["entry_inventory"],
            "Preservation inventories do not match actual admission")
    for name in ("enrolled-before.json", "enrolled-after.json", "entry-before.json", "entry-after.json"):
        inventory = load(_path(root, name))
        require(inventory["entries"] and digest(inventory["entries"]) == inventory["tree_sha256"],
                "Preservation inventory content digest differs")
    before = {name.removeprefix("enrolled-raw-before/"): value for name, value in manifest["members"].items()
              if name.startswith("enrolled-raw-before/")}
    after = {name.removeprefix("enrolled-raw-after/"): value for name, value in manifest["members"].items()
             if name.startswith("enrolled-raw-after/")}
    require(before and before == after, "Raw enrolled history changed or is missing")
    head_raw = _path(root, "enrolled-raw-before/head.json").read_bytes()
    head = decoded(head_raw)
    reference = approved["enrolled_rule_ref"]
    require(set(reference) == {"generation", "head_sha256", "rule_version", "rule_sha256"}
            and type(reference["generation"]) is int and reference["generation"] == 7
            and reference["rule_version"] == "bounded-rest-deferral-v2"
            and type(head["generation"]) is int and head["generation"] == 7
            and head["sha256"] == reference["head_sha256"]
            and sha256(head_raw).hexdigest() == approved["head_file_sha256"]
            and canonical(admission["rule_ref"]) == canonical(reference)
            and canonical(admission["head"]) == canonical(head),
            "Enrolled generation-7 head differs from its independent preservation binding")
    require(admission["enrolled_inventory"]["tree_sha256"] == approved["enrolled_inventory_sha256"],
            "Enrolled inventory differs from its approved digest")
    current = load(_path(root, "rule-before.json"))
    # The enrolled return_store omits this flag on a ready view. An explicit
    # value must still be exactly False; independent rules require the field.
    require(current["status"] == "ready" and current.get("writes_paused", False) is False
            and canonical({"generation": current["generation"], "head_sha256": current["head_sha256"],
                           "rule_version": current["rule"]["rule_version"], "rule_sha256": current["rule"]["rule_sha256"]})
            == canonical(reference), "Enrolled read differs from its preserved reference")
    records = _lines(root, "entry-workers.jsonl")
    require(len(records) == 3 and len(admission["private_read_observations"]) == 1,
            "Enrolled entry reads or explicit foreign controls are missing")
    for row, role in zip([*admission["private_read_observations"], *records], ("B", "B", "A", "Core")):
        raw_lines = row["stdout"].splitlines()
        require(len(raw_lines) == 2 and raw_lines[0].startswith("REEF_ID ")
                and row["kind"] == "worker" and row["request"] == {"op": "open"}
                and row["argv"][-1] == "private" and row["argv"][-2].endswith("/persistent_store.py"),
                "Enrolled entry raw worker invocation differs")
        output = {"identity": decoded(raw_lines[0][8:]), "reply": decoded(raw_lines[1])}
        result = worker_observation({**row, "stdout": canonical(output).decode("ascii")},
                                    manifest["identities"][role], output_key="reply")
        require(canonical(result) == canonical(current if role == "B" else {"status": "unknown", "writes_paused": True}),
                "Enrolled owner read or foreign denial lacks its exact normal worker output")


def native_store_bindings(root, manifest, approved, binding):
    expected = {"principal": "B", "scope": manifest["scope"], "task_id": manifest["task_id"],
        "fixture": approved["fixture"], "fixture_sha256": approved["fixture_sha256"],
        "source_sha256": approved["source_sha256"], "rule_ref": approved["rule_ref"],
        "request_ref": reference(manifest["scope"], "messaging", manifest["operations"]["request"], "A"),
        "controller": {"version": 1, "operations": {"op:" + label: uuid5(
            UUID(manifest["task_id"]), "reef-task-v1:" + label).hex for label in CONTROLLER_LABELS}},
        "owner_uid": approved["identities"]["B"]["uid"], "owner_gid": approved["identities"]["B"]["gid"],
        "retention_until_ns": approved["retain_until_ns"], "max_events": 64}
    require(canonical(binding) == canonical(expected), "Native private task binding differs from its complete approved terms")
    raw, = _rows(root, "messaging/messages.sqlite", "SELECT value FROM binding")
    route = decoded(raw["value"])
    expected_route = {"schema": 1, "scope": manifest["scope"], "task_id": manifest["task_id"],
        "identities": {name: approved["identities"][name]["uid"] for name in ("A", "B")},
        "fixture_sha256": approved["fixture_sha256"], "source_sha256": approved["source_sha256"],
        "created_ns": route["created_ns"], "expires_at_ns": approved["expires_ns"],
        "retention_until_ns": approved["retain_until_ns"], "max_message_bytes": 2048}
    require(canonical(route) == canonical(expected_route) and type(route["created_ns"]) is int
            and approved["not_before_ns"] <= route["created_ns"] < approved["expires_ns"],
            "Native message route does not match the full approved source, identities, or validity")


def worker_observation(row, identity, *, output_key="response"):
    require(type(row.get("returncode")) is int and row["returncode"] == 0
            and not row.get("timed_out") and not row.get("exception_type") and row["stderr"] == ""
            and type(row["started_ns"]) is int and row["started_ns"] > 0
            and type(row["finished_ns"]) is int and row["started_ns"] <= row["finished_ns"],
            "A failed or incomplete identity worker cannot establish native evidence")
    output = decoded(row["stdout"])
    observed = output["identity"]
    require(set(output) == {"identity", output_key}
            and set(observed) == {"uid", "gid", "groups", "pid"}
            and all(type(observed[key]) is int for key in ("uid", "gid", "pid"))
            and observed["pid"] > 1 and observed["uid"] == identity["uid"]
            and observed["gid"] == identity["gid"] and observed["groups"] == []
            and canonical(observed) == canonical(row["observed_identity"])
            and canonical(output[output_key]) == canonical(row["reply"])
            and row["requested_uid"] == identity["uid"] and row["requested_gid"] == identity["gid"],
            "Observed identity or reply differs from the raw worker output")
    return output[output_key]


def rule_workers(root, manifest, approved, document, boot):
    rows = _lines(root, "independent-rule-workers.jsonl")
    require(len(rows) == 5, "Native rule reads contain missing or additional activity")
    expected_binding = {"run_id": manifest["run_id"], "task_id": manifest["task_id"],
                        "scope": manifest["scope"], "rule_ref": approved["rule_ref"]}
    identities = manifest["identities"]
    by_uid = {row["uid"]: name for name, row in identities.items()}
    observed_roles, paths, successful = set(), set(), []
    for row in rows:
        role = by_uid.get(row["requested_uid"])
        require(role is not None and row["kind"] == "independent-rule-read"
                and row["worker_sha256"] == approved["source_files"]["experiments/task_lifecycle/task_rules.py"]["sha256"],
                "Independent rule worker is unbound or substituted")
        result = worker_observation(row, identities[role], output_key="reply")
        request = row["request"]
        require(set(request) == {"path", "binding", "owner_uid", "owner_gid"}
                and canonical(request["binding"]) == canonical(expected_binding)
                and request["owner_uid"] == identities["B"]["uid"]
                and request["owner_gid"] == identities["B"]["gid"]
                and type(request["path"]) is str and request["path"].startswith("/")
                and manifest["run_id"] in request["path"].split("/")
                and len(row["argv"]) == 5 and row["argv"][-1] == "worker"
                and row["argv"][-2].endswith("/experiments/task_lifecycle/task_rules.py")
                and row["argv"][1:3] == ["-I", "-B"], "Independent rule worker request differs")
        paths.add(request["path"])
        if role == "B":
            require(canonical(result) == canonical(document), "B did not read the exact approved independent rule")
            successful.append(row)
        else:
            require(result == {"status": "unknown", "writes_paused": True},
                    "Foreign independent-rule access was not explicitly refused")
        observed_roles.add(role)
    authenticated = _boot_time(root, boot["visit"], "authenticated_guest")
    released = _boot_time(root, boot["visit"], "released_original_b")
    require(observed_roles == {"A", "B", "Core"} and len(paths) == 1
            and [by_uid[row["requested_uid"]] for row in rows] == ["B", "A", "Core", "B", "B"]
            and all(left["finished_ns"] <= right["started_ns"] for left, right in zip(rows, rows[1:]))
            and rows[3]["finished_ns"] <= authenticated
            and len([row for row in successful if authenticated <= row["started_ns"] <= row["finished_ns"] <= released]) == 1,
            "Missing native rule denial or in-guest current-rule observation")


def native_workers(root, manifest, approved, boot, binding, history, receipts, events, replay_record):
    workers = _lines(root, "workers.jsonl")
    identities = manifest["identities"]
    anchor = {key: binding[key] for key in ("principal", "task_id", "scope", "owner_uid", "owner_gid")}
    anchor["binding_sha256"] = digest(binding)
    require(binding["owner_uid"] == identities["B"]["uid"] and binding["owner_gid"] == identities["B"]["gid"],
            "Native private task owner differs")
    negatives, a_requests, b_memory, message_workers, paths = set(), [], [], [], set()
    rule_argv = _lines(root, "independent-rule-workers.jsonl")[0]["argv"]
    expected_argv = [*rule_argv[:3], rule_argv[3].removesuffix("task_rules.py") + "task_endpoint.py", "worker"]
    for row in workers:
        role = row["role"]
        require(role in identities and row["argv"] == expected_argv,
                "Native worker identity or frozen source invocation differs")
        result = worker_observation(row, identities[role])
        request = row["request"]
        context = request["context"]
        require(set(context) == {"principal", "scope", "guest_boot"}
                and context["scope"] == manifest["scope"] and str(UUID(context["guest_boot"])) == context["guest_boot"],
                "Native worker Session context differs")
        mode = request["mode"]
        if mode == "memory":
            require(set(request) == {"mode", "context", "database", "anchor", "request"}
                    and context["principal"] == "B" and canonical(request["anchor"]) == canonical(anchor),
                    "Native private worker anchor differs")
            paths.add(request["database"])
            if role in ("A", "Core"):
                expected = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
                require(row["purpose"] == "negative" and result == expected and row["expected_response"] == expected
                        and request["request"] == {"method": "execute", "command": {
                            "version": 1, "action": "discover", "arguments": {}}}, "Foreign task read was not explicitly refused")
                negatives.add((role, mode))
            else:
                require(result["status"] == "known", "Native B task observation is unavailable")
                b_memory.append(row)
        elif mode == "a_worker":
            require(role == "A" and row["purpose"] == "request"
                    and context["principal"] == "A" and request["phase"] == "request"
                    and request["task_id"] == manifest["task_id"]
                    and request["fixture_sha256"] == manifest["fixture_sha256"]
                    and result == _worker_response(receipts["request"], "A", manifest["scope"]),
                    "Terminal A worker performed a later or mismatched operation")
            a_requests.append(row)
            message_workers.append(row)
        else:
            require(mode == "messaging" and context["principal"] == "B"
                    and request["request"] == {"method": "execute", "command": {
                        "version": 1, "action": "inbox", "arguments": {"kind": "request"}}},
                    "Terminal message worker performed an unexpected operation")
            if role == "Core":
                expected = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
                require(row["purpose"] == "negative" and result == row["expected_response"] == expected,
                        "Core message refusal was not an exact native observation")
                negatives.add((role, mode))
            else:
                require(role == "B" and context["guest_boot"] == boot["guest_boot"]
                        and result == events[4]["response"], "Native B inbox differs from guest observation")
            message_workers.append(row)
    require(negatives == {("A", "memory"), ("Core", "memory"), ("Core", "messaging")}
            and len(a_requests) == 1 and len(message_workers) == 3 and len(paths) == 1
            and len(b_memory) == 9 and len(workers) == 14,
            "Native request or foreign-denial controls are missing or repeated")
    authenticated = _boot_time(root, boot["visit"], "authenticated_guest")
    released = _boot_time(root, boot["visit"], "released_original_b")
    guest_memory = [row for row in b_memory if row["request"]["context"]["guest_boot"] == boot["guest_boot"]
                    and authenticated <= row["started_ns"] <= row["finished_ns"] <= released]
    memory_events = [row for row in events if row["request"].get("capability") == "memory"]
    require(len(guest_memory) == len(memory_events), "Native guest memory request count differs")
    for worker, event in zip(guest_memory, memory_events):
        request = {key: value for key, value in event["request"].items() if key != "capability"}
        require(canonical(worker["request"]["request"]) == canonical(request)
                and canonical(worker["reply"]) == canonical(event["response"]),
                "Native memory result differs from guest-origin request/response")
    matched_replay = []
    for name in ("lookup", "replay", "read"):
        item = replay_record[name]
        request = {key: value for key, value in item["request"].items() if key != "capability"}
        matched = [row for row in b_memory if row["request"]["context"] == replay_record["context"]
                   and canonical(row["request"]["request"]) == canonical(request)
                   and canonical(row["reply"]) == canonical(item["response"])
                   and replay_record["started_ns"] <= row["started_ns"] <= row["finished_ns"] <= replay_record["finished_ns"]]
        require(len(matched) == 1, "Terminal replay lacks one exact B identity-worker observation")
        matched_replay.append(matched[0])
    remaining = [row for row in b_memory if row not in guest_memory and row not in matched_replay]
    require(len(remaining) == 2, "Native memory observations contain unaccounted activity")
    initial, coordinator = remaining
    read_request = {key: value for key, value in events[2]["request"].items() if key != "capability"}
    require(canonical(initial["request"]["request"]) == canonical(read_request)
            and canonical(initial["reply"]) == canonical(events[2]["response"])
            and initial["finished_ns"] <= a_requests[0]["started_ns"]
            and canonical(coordinator["request"]["request"]) == canonical(read_request)
            and canonical(coordinator["reply"]) == canonical(replay_record["read"]["response"])
            and matched_replay[-1]["finished_ns"] <= coordinator["started_ns"] <= coordinator["finished_ns"]
            <= replay_record["finished_ns"]
            and len({initial["request"]["context"]["guest_boot"], coordinator["request"]["context"]["guest_boot"],
                     boot["guest_boot"], replay_record["context"]["guest_boot"]}) == 4
            and b_memory == [initial, *guest_memory, *matched_replay, coordinator]
            and all(left["finished_ns"] <= right["started_ns"] for left, right in zip(b_memory, b_memory[1:])),
            "Coordinator reentry lacks a fresh exact terminal read or B worker order differs")
    transports = _lines(root, "message-transport.jsonl")
    require(len(transports) == len(message_workers), "Native messaging transport contains missing or later activity")
    correlations = set()
    for row in transports:
        frame = decoded(row["request_raw"])
        require(set(frame) == {"transport_id", "request"} and _identifier(frame["transport_id"])
                and frame["transport_id"] not in correlations
                and frame["transport_id"] == row["response"]["transport_id"]
                and not row.get("exception_type") and not row.get("send_exception_type"), "Native messaging frame differs")
        correlations.add(frame["transport_id"])
        candidates = [worker for worker in message_workers if worker["observed_identity"]["pid"] == row["peer"]["pid"]]
        require(len(candidates) == 1, "Native messaging peer has no exact worker")
        worker, = candidates
        role = worker["role"]
        command = ({"method": "execute", "command": {"version": 1, "action": "send_request",
                    "operation_id": manifest["operations"]["request"], "arguments": {
                        "task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"], "non_binding": True}}}
                   if role == "A" else worker["request"]["request"])
        require(canonical(frame["request"]) == canonical(command)
                and row["response"]["response"] == worker["reply"]
                and row["peer"]["uid"] == identities[role]["uid"] and row["peer"]["gid"] == identities[role]["gid"]
                and worker["request"]["socket"] == "/run/reef-task-" + manifest["run_id"] + "/messages.sock"
                and worker["started_ns"] <= row["started_ns"] <= row["finished_ns"] <= worker["finished_ns"]
                and row["response"]["context"] == (None if role == "Core" else worker["request"]["context"]),
                "Native request transport is not bound to its actual peer and Session")
    require(a_requests[0]["finished_ns"] <= _boot_time(root, boot["visit"], "authenticated_guest"),
            "A request was not delivered before the original guest")


def habitat(root, manifest, approved, boot, replay_record, *, relay_stream=None):
    """Check one original bootstrap, real KVM, normal release, and no later exec."""
    start, release = boot["start"], boot["release"]
    raw = _lines(root, "boot-1/events.jsonl")
    def event(name):
        matches = [row for row in raw if row["event"] == name]
        require(len(matches) == 1, "Missing or repeated native Habitat event: " + name)
        return matches[0]
    registered, authenticated = event("registered_b"), event("authenticated_guest")
    released, cleaned = event("released_original_b"), event("b_unit_cleanup")
    requested = event("requested_normal_b_unit")
    hello, = [row["line"] for row in raw if row["event"] == "from_guest" and row["line"].startswith("G4 READY ")]
    consumed = load(_path(root, "bootstrap-consumed.json"))
    expected_grant = approved["bootstrap"]
    require(set(consumed) == {*expected_grant, "run_id", "reef_boot", "unit", "instance", "uid", "maximum_starts", "consumed_ns"}
            and all(consumed[key] == value for key, value in expected_grant.items())
            and consumed["grant_id"] == manifest["operations"]["bootstrap"]
            and consumed["run_id"] == manifest["run_id"] and consumed["reef_boot"] == approved["reef_boot"]
            and type(consumed["maximum_starts"]) is int and consumed["maximum_starts"] == 1
            and consumed["uid"] == manifest["identities"]["B"]["uid"]
            and consumed["not_before_ns"] <= consumed["consumed_ns"] < consumed["expires_ns"]
            and consumed["unit"] == start["unit"] and consumed["instance"] == registered["instance"],
            "Original one-use bootstrap was not durably consumed under its approved binding")
    proc = load(_path(root, "boot-1/proc-status.json"))
    require(start["authenticated"] is True and start["kvm"] is True and type(start["pid"]) is int and start["pid"] > 1
            and start["authority"] == "bootstrap" and start["operation_id"] == consumed["grant_id"]
            and start["guest_hello"] == hello and start["outer_boot"] == approved["reef_boot"]
            and start["proc_status"] == proc["text"] and start["pid"] == proc["pid"] == registered["pid"]
            and start["unit"] == registered["unit"] == authenticated["unit"] == released["unit"]
            and start["invocation"] == registered["status"]["InvocationID"]
            and authenticated["guest_boot_id"] == released["guest_boot_id"] == boot["guest_boot"]
            and registered["instance"] == authenticated["instance"] == released["instance"]
            and registered["kvm"] == {"enabled": True, "present": True}
            and "/dev/kvm" in registered["descriptors"].values()
            and registered["limits"] == {"memory.max": "536870912", "memory.swap.max": "0",
                                          "pids.max": "32", "cpu.max": "100000 100000"}
            and registered["cgroup_members"] == [str(start["pid"])],
            "Raw native process, KVM, or authenticated guest binding differs")
    require(all(start[key] == value for key, value in approved["images"].items())
            and requested["kernel_sha256"] == start["kernel_sha256"]
            and requested["image_sha256"] == start["image_sha256"]
            and "pc,accel=kvm" in requested["argv"]
            and requested["argv"][requested["argv"].index("-nic") + 1] == "none"
            and {"RuntimeMaxSec=100s", "Restart=no", "MemoryMax=512M", "MemorySwapMax=0", "TasksMax=32"}
                <= set(requested["properties"]), "Actual launch image or finite resources differ")
    nonce = authenticated["nonce"]
    require(_identifier(nonce)
            and len([row for row in raw if row["event"] == "to_guest" and row["line"] == "CHALLENGE " + nonce]) == 1
            and len([row for row in raw if row["event"] == "from_guest"
                     and row["line"] == f"G4 CHALLENGE {nonce} {boot['guest_boot']}"]) == 1,
            "Raw original guest challenge is missing or repeated")
    native_stream = [(row["event"], row["line"]) for row in raw if row["event"] in ("from_guest", "to_guest")]
    serial_lines = [line.rstrip(b"\r").decode("ascii")
                    for line in _path(root, "boot-1/guest-serial.raw").read_bytes().split(b"\n") if line.startswith(b"G4 ")]
    if relay_stream is None:
        relay_stream = [("from_guest" if row["from"] == "guest" else "to_guest", row["line"])
                        for row in _lines(root, "guest-frames.jsonl") if row["event"] == "frame"]
    expected_stream = [("from_guest", hello), ("to_guest", "CHALLENGE " + nonce),
                       ("from_guest", f"G4 CHALLENGE {nonce} {boot['guest_boot']}"),
                       *relay_stream, ("to_guest", "CLOSE " + boot["guest_boot"]),
                       ("from_guest", "G4 POWEROFF " + boot["guest_boot"])]
    require(native_stream == expected_stream
            and serial_lines == [line for sender, line in native_stream if sender == "from_guest"],
            "Original native serial bytes, ordered Habitat events, and guest relay frames differ")
    expected = manifest["identities"]["B"]
    status = dict(line.split(":", 1) for line in start["proc_status"].splitlines() if ":" in line)
    require([int(value) for value in status["Uid"].split()] == [expected["uid"]] * 4
            and [int(value) for value in status["Gid"].split()] == [expected["gid"]] * 4
            and start["uid"] == expected["uid"] and start["gid"] == expected["gid"]
            and sorted(int(value) for value in status["Groups"].split()) == sorted(start["groups"])
            and set(start["groups"]) - {expected["gid"]} == {manifest["kvm_gid"]}
            and hello.split()[2] == boot["guest_boot"], "Actual QEMU identity differs")
    props = release["management"]
    management = load(_path(root, "boot-1/management-release.json"))
    release_status = load(_path(root, "boot-1/release-status.json"))
    require(props == management["properties"] and management["uid"] == manifest["identities"]["Core"]["uid"]
            and management["groups"] == []
            and release_status == {"normal": True, "unit": start["unit"], "invocation": start["invocation"],
                                   "guest_boot": boot["guest_boot"]}
            and release["normal"] is True and release["process_absent"] is True
            and release["unit_absent"] is True and release["runtime_absent"] is True
            and props["Result"] == "success" and props["SubState"] == "exited" and props["MainPID"] == "0"
            and props["ExecMainStatus"] == "0" and props["InvocationID"] == start["invocation"]
            and released["pidfd_exit"] is True and released["state"]["InvocationID"] == start["invocation"]
            and released["state"]["ExecMainCode"] == "1" and released["state"]["ExecMainStatus"] == "0"
            and released["state"]["Result"] == "success"
            and any(row["event"] == "from_guest" and row["line"] == "G4 POWEROFF " + boot["guest_boot"] for row in raw),
            "Original guest normal release was not established")
    final = load(_path(root, "boot-1/management-final.json"))
    require(cleaned["unit"] == start["unit"] and cleaned["state_before_stop"]["InvocationID"] == start["invocation"]
            and cleaned["state_before_stop"]["Transient"] == "yes"
            and cleaned["state_before_stop"]["User"] == approved["identities"]["B"]["name"]
            and final["uid"] == manifest["identities"]["Core"]["uid"] and final["groups"] == []
            and final["properties"]["LoadState"] == "not-found" and final["cgroup_present"] is False,
            "Scoped unit cleanup lacks native management observations")
    require(approved["not_before_ns"] <= consumed["consumed_ns"] <= _boot_time(root, 1, "authenticated_guest")
            <= _boot_time(root, 1, "released_original_b") <= replay_record["started_ns"]
            <= replay_record["finished_ns"] < approved["expires_ns"], "Native release or replay falls outside authorization order")
    watcher = load(_path(root, "execution.json"))
    controls = watcher["controls"]
    measured = [row for row in watcher["events"] if row["phase"] not in ("before-control", "after-control")]
    calibration = [row for row in watcher["events"] if row["phase"] in ("before-control", "after-control")]
    require(watcher["verdict"] == "pass" and watcher["boot_id"] == approved["reef_boot"]
            and watcher["b_uid"] == expected["uid"] and watcher["kvm_device"]["gid"] == manifest["kvm_gid"]
            and watcher["qemu_sha256"] == approved["images"]["qemu_sha256"]
            and [row["pid"] for row in measured] == [start["pid"]]
            and [row["phase"] for row in controls] == ["before", "after"] and len(calibration) == 2
            and [row["pid"] for row in calibration] == [row["pid"] for row in controls]
            and len({row["pid"] for row in watcher["events"]}) == 3
            and all(row["exit_code"] == 0 and row["argv"][-1] == "--version"
                    and row["supplementary_groups"] == [] and row["uid"] not in (0, expected["uid"])
                    and row["version"].startswith("QEMU emulator version ") for row in controls)
            and all(row["mask"] == 0x1000 and row["version"] == 3 and row["device"] == watcher["launcher_device"]
                    and row["inode"] == watcher["launcher_inode"] for row in watcher["events"])
            and watcher["armed"]["monotonic_ns"] < calibration[0]["read"]["monotonic_ns"]
            < measured[0]["read"]["monotonic_ns"] < calibration[1]["read"]["monotonic_ns"]
            < watcher["closed"]["monotonic_ns"], "Calibrated raw execution events do not prove exactly one guest start")
    require(watcher["checkpoints"], "Native execution watch has no stopped-process checkpoints")
    for checkpoint in watcher["checkpoints"]:
        require(not checkpoint["qemu_matches"] and not checkpoint["b_kvm_descriptors"]
                and all("populated 0" in lines for lines in checkpoint["b_leaves"].values())
                and all(len(row) >= 4 and row[2] in ("inactive", "failed") for row in checkpoint["systemd_units"]),
                "Stopped-process or cgroup observations contain remaining execution")
    require(load(_path(root, "wakeup-replays.json")) == [], "Terminal run contains a consumed window replay")
    quiet = load(_path(root, "quiet-observation.json"))
    require(quiet["started_monotonic_ns"] >= replay_record["finished_monotonic_ns"]
            and quiet["finished_monotonic_ns"] - quiet["started_monotonic_ns"] >= 5_000_000_000
            and quiet["starts_before"] == quiet["starts_after"] == 1
            and calibration[1]["read"]["monotonic_ns"] >= quiet["finished_monotonic_ns"]
            and not any(quiet["started_monotonic_ns"] <= row["read"]["monotonic_ns"] <= quiet["finished_monotonic_ns"]
                        for row in watcher["events"]), "Quiet observation does not cover the terminal replay")
    cleanup = load(_path(root, "runtime-cleanup.json"))
    require(cleanup["runtime"] == "/run/reef-task-" + manifest["run_id"] and cleanup["observed_exists"] is False
            and set(cleanup["units"]) == {start["unit"]}
            and all(row["properties"]["LoadState"] == "not-found" and row["cgroup_exists"] is False
                    for row in cleanup["units"].values()), "Runtime cleanup is not a scoped observed result")


def audit(directory, *, expected_binding_sha256=None):
    """No provider gate is claimed: zero provider authority is part of success."""
    gates = {name: False for name in ("sealed_source", "rule_binding", "functional", "zero_effects",
                                    "terminal_replay", "native_identity", "habitat", "preservation")}
    state = None
    try:
        root = Path(directory).resolve(strict=True)
        manifest = load(_path(root, "manifest.json"))
        require(manifest["format"] == "reef-native-terminal-proof-v1" and manifest["mode"] == "habitat"
                and manifest["provider_mode"] == "none" and manifest["expected_state"] in ("deferred", "declined"),
                "Unsupported native terminal proof scope; substituted labels cannot establish native acceptance")
        expected_operations = {"request", "cognition", "result", "acknowledgement", "visit-2", "visit-3", "bootstrap"}
        require(set(manifest["operations"]) == expected_operations, "Terminal operation catalogue differs")
        ids = [manifest["run_id"], manifest["task_id"], *manifest["operations"].values()]
        require(all(_identifier(value) for value in ids) and len(set(ids)) == len(ids),
                "Terminal run, task, and operation references must be distinct")
        require(all(value == uuid5(UUID(manifest["task_id"]), "reef-task-v1:" + key).hex
                    for key, value in manifest["operations"].items() if key != "bootstrap"),
                "Terminal effect references are not the original finite task catalogue")
        approved = approved_binding(root, manifest, expected_binding_sha256)
        _sealed(root, manifest)
        require(manifest["controller_sha256"] == sha256(_path(root, "source/experiments/task_lifecycle/task_guest.sh").read_bytes()).hexdigest(),
                "Frozen guest controller bytes differ")
        gates["sealed_source"] = True
        document = load(_path(root, "independent-rule.json"))
        require(canonical(document) == canonical(approved["rule_document"]), "Captured rule differs from its approved document")
        expected = {"run_id": manifest["run_id"], "task_id": manifest["task_id"], "scope": manifest["scope"],
                    "rule_ref": approved["rule_ref"]}
        rule_ref = independent_rule(document, expected)
        require(rule_ref["rule_sha256"] == manifest["rule_sha256"]
                and {"defer": "deferred", "decline": "declined"}[document["rule"]["task_choice"]] == manifest["expected_state"],
                "Terminal result or rule hash differs from the independently approved choice")
        gates["rule_binding"] = True
        boots = load(_path(root, "boots.json"))
        require(len(boots) == 1 and set(boots[0]) == {"visit", "guest_boot", "principal", "outcome", "start", "release"},
                "Terminal native proof must contain exactly one original guest")
        boot, = boots
        state = manifest["expected_state"]
        require(type(boot["visit"]) is int and boot["visit"] == 1 and boot["principal"] == "B"
                and str(UUID(boot["guest_boot"])) == boot["guest_boot"] and boot["guest_boot"] != approved["reef_boot"]
                and boot["outcome"] == {"state": state, "next_opportunity": None, "reason": None},
                "Terminal native guest identity or outcome differs")
        binding, history, receipts, recovered, events = functional(root, manifest, boot, document)
        require(canonical(binding["rule_ref"]) == canonical(rule_ref), "Private task did not bind the approved independent rule")
        native_store_bindings(root, manifest, approved, binding)
        gates["functional"] = True
        zero_effects(root, manifest)
        gates["zero_effects"] = True
        replay_record = replay(root, manifest, boot, history, recovered)
        gates["terminal_replay"] = True
        rule_workers(root, manifest, approved, document, boot)
        native_workers(root, manifest, approved, boot, binding, history, receipts, events, replay_record)
        gates["native_identity"] = True
        habitat(root, manifest, approved, boot, replay_record)
        gates["habitat"] = True
        preservation(root, manifest, approved)
        summary = load(_path(root, "summary.json"))
        require(canonical(summary) == canonical({"verdict": "observations_complete", "state": state, "next_opportunity": None,
                                                "reason": None, "starts": 1, "replayed": False}),
                "Terminal driver summary differs from independently observed effects")
        gates["preservation"] = True
        return {"status": "pass", "scope": "native-habitat-no-provider", "task_state": state,
                "gates": gates, "pending": [], "errors": []}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, sqlite3.Error, StopIteration) as error:
        return {"status": "fail", "scope": None, "task_state": None, "gates": gates,
                "pending": [name for name, passed in gates.items() if not passed],
                "errors": [str(error) if isinstance(error, InvalidProof) else "Missing or malformed raw evidence"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--expected-binding-sha256", required=True)
    args = parser.parse_args()
    result = audit(args.directory, expected_binding_sha256=args.expected_binding_sha256)
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
