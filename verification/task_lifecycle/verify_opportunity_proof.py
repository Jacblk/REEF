"""Independently audit a stopped-period receipt and one B-authorized wake-up.

Only standard-library code and independent verifier helpers are imported. Raw
proof files are never rewritten or projected into another proof format.
"""

import argparse
from datetime import datetime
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

from verification.task_lifecycle.verify_task_proof import InvalidProof, _path, _rows, _sealed, canonical, decoded, digest, load, reference, require
from verification.task_lifecycle.verify_controller_proof import _boot_time, _guest_frames, _identifier, _readback, _terminal_memory, _terminal_messages, _worker_response, CAPABILITIES
from verification.task_lifecycle.verify_native_terminal import LIMITS as TERMINAL_LIMITS, independent_rule, native_store_bindings, preservation, replay, worker_observation, zero_effects


HASH = re.compile("[0-9a-f]{64}")
LIMITS = {**TERMINAL_LIMITS, "starts": 2, "wall_seconds": 240}
SECOND = 1_000_000_000
POLICY_OPERATIONS = ("request_operation", "arm_operation", "revoke_operation",
                     "claim_operation", "launch_operation")
KINDS = ("adoption", "queue", "claim", "launch", "completion", "revocation")


def lines(root, name):
    return [decoded(line) for line in _path(root, name).read_bytes().splitlines()]


def approved_binding(root, manifest, expected_hash, *, handoff_case=None):
    raw = _path(root, "approved-binding.json").read_bytes()
    require(type(expected_hash) is str and HASH.fullmatch(expected_hash)
            and expected_hash == manifest["approved_binding_sha256"] == sha256(raw).hexdigest(),
            "Opportunity proof requires the externally pinned approved binding")
    value = decoded(raw)
    native = {"reef_boot", "hostname", "bios_uuid", "identities", "source_files",
              "source_sha256", "entry_files", "enrolled_inventory_sha256", "head_file_sha256", "images"}
    scope, expected_format, limits = "native-opportunity-loop", "reef-native-opportunity-run-v1", LIMITS
    if handoff_case is not None:
        require(handoff_case in ("valid", "revoked", "expired") and value.get("handoff_case") == handoff_case,
                "Approved handoff case differs")
        native.add("handoff_case")
        scope, expected_format = "native-opportunity-handoff", "reef-native-opportunity-handoff-run-v1"
        limits = {**LIMITS, "starts": 2 if handoff_case == "valid" else 1}
    require(set(value) == native | {"format", "run_id", "task_id", "authorization", "enrolled_rule_ref",
                "rule_document", "rule_ref", "fixture", "fixture_sha256", "bootstrap", "limits",
                "not_before_ns", "expires_ns", "retain_until_ns", "wake_policy"}
            and value["format"] == expected_format and canonical(value["limits"]) == canonical(limits),
            "Opportunity authorization fields or finite ceilings differ")
    auth = value["authorization"]
    require(set(auth) == {"authorized", "reference", "scope"} and auth["authorized"] is True
            and auth["scope"] == scope and type(auth["reference"]) is str
            and 1 <= len(auth["reference"]) <= 256 and auth["reference"] != "pending",
            "Fresh opportunity authorization is missing")
    require(all(value[key] == manifest[key] for key in (
                "run_id", "task_id", "source_sha256", "fixture", "fixture_sha256"))
            and manifest["scope"] == value["run_id"] + ":" + value["reef_boot"]
            and value["fixture"] == {"allowed_operations": ["compare", "sum"], "measurements": [17, 29]}
            and value["fixture_sha256"] == digest(value["fixture"]),
            "Opportunity authorization does not bind the original task")
    require(value["hostname"] == "reef-core-01"
            and all(str(UUID(value[key])) == value[key] for key in ("reef_boot", "bios_uuid"))
            and all(type(value[key]) is int for key in ("not_before_ns", "expires_ns", "retain_until_ns"))
            and 0 < value["not_before_ns"] < value["expires_ns"] < value["retain_until_ns"]
            <= value["not_before_ns"] + 86_400 * SECOND,
            "Opportunity host, boot, or finite validity differs")
    bootstrap = value["bootstrap"]
    require(set(bootstrap) == {"grant_id", "not_before_ns", "expires_ns", "approval_ref"}
            and bootstrap["grant_id"] == manifest["operations"]["bootstrap"]
            and bootstrap["approval_ref"] == auth["reference"]
            and value["not_before_ns"] <= bootstrap["not_before_ns"] < bootstrap["expires_ns"] <= value["expires_ns"],
            "Original bootstrap authorization differs")
    require(set(value["identities"]) == {"A", "B", "core", "kvm_gid"}
            and type(value["identities"]["kvm_gid"]) is int and value["identities"]["kvm_gid"] > 0
            and manifest["kvm_gid"] == value["identities"]["kvm_gid"], "KVM identity differs")
    for role, name in (("A", "A"), ("B", "B"), ("Core", "core")):
        identity = value["identities"][name]
        require(set(identity) == {"name", "uid", "gid"}
                and all(type(identity[key]) is int and identity[key] > 0 for key in ("uid", "gid"))
                and type(identity["name"]) is str and 1 <= len(identity["name"]) <= 64
                and canonical(manifest["identities"][role]) == canonical({**identity, "groups": []}),
                "Native account differs from approval")
    require(len({value["identities"][name]["uid"] for name in ("A", "B", "core")}) == 3,
            "Native identities overlap")
    require(set(value["images"]) == {"kernel_sha256", "stock_initramfs_sha256", "qemu_sha256",
                                     "image_sha256", "controller_sha256"}
            and all(type(item) is str and HASH.fullmatch(item) for item in value["images"].values())
            and value["images"]["controller_sha256"] == manifest["controller_sha256"],
            "Approved Habitat images differ")
    require(value["source_files"] == load(_path(root, "source-manifest.json"))
            and all("experiments/task_lifecycle/" + name in value["source_files"] for name in (
                "task_guest.sh", "task_rules.py", "task_live_terminal.py", "task_endpoint.py",
                "task_opportunity.py", "task_live_opportunity.py")),
            "Opportunity runtime source is not captured")
    return value


def independent_policy(root, manifest, approved, *, policy_expiry_ns=None):
    policy = load(_path(root, "opportunity-policy.json"))
    fields = {"format", "run_id", "reef_boot", "scope", "task_id", "fixture_sha256", "source_sha256",
              "identities", *POLICY_OPERATIONS, "not_before_ns", "expires_ns", "retention_until_ns",
              "wake_enabled", "delay_seconds", "width_seconds", "maximum_starts", "sender", "recipient", "event_kind"}
    require(type(policy) is dict and set(policy) == fields
            and policy["format"] == "reef-stopped-opportunity-policy-v1"
            and canonical(policy) == canonical(approved["wake_policy"])
            and digest(policy) == manifest["policy_sha256"], "Captured policy differs from its external binding")
    require(all(policy[key] == manifest[key] for key in (
                "run_id", "task_id", "scope", "fixture_sha256", "source_sha256"))
            and policy["reef_boot"] == approved["reef_boot"]
            and policy["identities"] == {name: approved["identities"][name]["uid"] for name in ("A", "B")}
            and policy["request_operation"] == manifest["operations"]["request"]
            and policy["sender"] == "A" and policy["recipient"] == "B" and policy["event_kind"] == "opportunity",
            "Policy does not match the exact original parties, request, or fixture")
    ids = [policy["run_id"], policy["task_id"], *(policy[key] for key in POLICY_OPERATIONS)]
    require(all(_identifier(value) for value in ids) and len(set(ids)) == len(ids)
            and policy["wake_enabled"] is True and type(policy["maximum_starts"]) is int
            and policy["maximum_starts"] == 1
            and type(policy["delay_seconds"]) is int and 5 <= policy["delay_seconds"] <= 600
            and type(policy["width_seconds"]) is int and 5 <= policy["width_seconds"] <= 180
            and type(policy["expires_ns"]) is int
            and policy["expires_ns"] == (approved["expires_ns"] if policy_expiry_ns is None else policy_expiry_ns)
            and policy["not_before_ns"] < policy["expires_ns"] <= approved["expires_ns"]
            and all(type(policy[key]) is int and policy[key] == approved[other] for key, other in (
                ("not_before_ns", "not_before_ns"), ("retention_until_ns", "retain_until_ns"))),
            "Positive policy is disabled, unbounded, or has overlapping operations")
    return policy


def opportunity_ledger(root, manifest, policy, boots, receipt):
    binding, = _rows(root, "opportunities.sqlite", "SELECT slot,policy FROM binding")
    require(binding["slot"] == 1 and binding["policy"] == canonical(policy).decode("ascii"),
            "Opportunity store has another policy")
    rows = _rows(root, "opportunities.sqlite", "SELECT kind,value FROM events ORDER BY rowid")
    require([row["kind"] for row in rows] == list(KINDS[:-1]),
            "Positive opportunity ledger lacks exactly adoption, queue, claim, launch, and completion")
    events = {row["kind"]: decoded(row["value"]) for row in rows}
    require(all(canonical(events[row["kind"]]).decode("ascii") == row["value"] for row in rows),
            "Opportunity event encoding differs")
    adoption, queue, claim, launch, completed = (events[key] for key in KINDS[:-1])
    route_row, = _rows(root, "messaging/messages.sqlite", "SELECT value FROM binding")
    request_expires = decoded(route_row["value"])["expires_at_ns"]
    policy_sha = manifest["policy_sha256"]
    unit = "reef-opportunity-" + policy["run_id"] + "-" + policy["claim_operation"] + "-b.service"
    expected = {
        "adoption": {"operation_id": policy["arm_operation"], "policy_sha256": policy_sha,
            "guest_boot": boots[0]["guest_boot"], "uid": policy["identities"]["B"], "adopted_ns": adoption["adopted_ns"]},
        "queue": {"policy_sha256": policy_sha, "operation_id": policy["request_operation"],
            "receipt_id": receipt["receipt_id"], "receipt_sha256": digest(receipt), "queued_ns": receipt["queued_ns"],
            "request_expires_ns": request_expires,
            "observed_ns": queue["observed_ns"], "observed_monotonic_ns": queue["observed_monotonic_ns"],
            "due_monotonic_ns": queue["observed_monotonic_ns"] + receipt["queued_ns"]
                + policy["delay_seconds"] * SECOND - queue["observed_ns"],
            "expires_monotonic_ns": queue["observed_monotonic_ns"] + receipt["queued_ns"]
                + (policy["delay_seconds"] + policy["width_seconds"]) * SECOND - queue["observed_ns"]},
        "claim": {"policy_sha256": policy_sha, "operation_id": policy["claim_operation"],
            "launch_id": policy["launch_operation"], "unit": unit, "receipt_id": receipt["receipt_id"],
            "receipt_sha256": digest(receipt), "claimed_ns": claim["claimed_ns"],
            "claimed_monotonic_ns": claim["claimed_monotonic_ns"]},
        "launch": {"policy_sha256": policy_sha, "operation_id": policy["launch_operation"],
            "claim_operation": policy["claim_operation"], "unit": unit, "reserved_ns": launch["reserved_ns"],
            "reserved_monotonic_ns": launch["reserved_monotonic_ns"]},
        "completion": {"policy_sha256": policy_sha, "operation_id": policy["launch_operation"], "unit": unit,
            "invocation": boots[1]["start"]["invocation"], "guest_boot": boots[1]["guest_boot"],
            "completed_ns": completed["completed_ns"], "completed_monotonic_ns": completed["completed_monotonic_ns"],
            "normal_release": True, "process_absent": True},
    }
    require(canonical(events) == canonical(expected), "Original opportunity identity or receipt association differs")
    times = [adoption["adopted_ns"], queue["queued_ns"], queue["observed_ns"],
             claim["claimed_ns"], launch["reserved_ns"], completed["completed_ns"]]
    require(all(type(value) is int and value > 0 for value in [*times, queue["observed_monotonic_ns"]])
            and times == sorted(times) and policy["not_before_ns"] <= times[0] <= times[-1] < policy["expires_ns"]
            and _boot_time(root, 1, "authenticated_guest") <= adoption["adopted_ns"]
            <= _boot_time(root, 1, "released_original_b") <= queue["queued_ns"]
            and queue["queued_ns"] + policy["delay_seconds"] * SECOND <= claim["claimed_ns"]
            <= launch["reserved_ns"] < min(request_expires,
                queue["queued_ns"] + (policy["delay_seconds"] + policy["width_seconds"]) * SECOND)
            and launch["reserved_ns"] <= _boot_time(root, 2, "authenticated_guest")
            <= _boot_time(root, 2, "released_original_b") <= completed["completed_ns"],
            "Policy adoption, stopped delivery, finite wake, or completion order differs")
    monotonic = [queue["observed_monotonic_ns"], claim["claimed_monotonic_ns"],
                 launch["reserved_monotonic_ns"], completed["completed_monotonic_ns"]]
    require(all(type(value) is int and value > 0 for value in monotonic)
            and monotonic == sorted(monotonic)
            and queue["due_monotonic_ns"] <= claim["claimed_monotonic_ns"] <= launch["reserved_monotonic_ns"]
            < min(queue["expires_monotonic_ns"],
                  queue["observed_monotonic_ns"] + request_expires - queue["observed_ns"]),
            "Opportunity monotonic deadline or original event order differs")
    require(_identifier(completed["invocation"]) and boots[1]["start"]["unit"] == unit,
            "Completion did not bind the original actual wake invocation")
    return events


def known(result, operation=None):
    return {"status": "known", "reason": None, "operation": operation, "result": result}


def execute(capability, action, arguments, operation=None):
    command = {"version": 1, "action": action, "arguments": arguments}
    if operation is not None:
        command["operation_id"] = operation
    return {"method": "execute", "capability": capability, "command": command}


def functional(root, manifest, boots, document, policy, ledger):
    binding, history = _terminal_memory(root, manifest, boots[1])
    receipts = _terminal_messages(root, manifest)
    recovered = _readback(root, binding, history, manifest["expected_state"])
    operations = binding["controller"]["operations"]
    require(all(operations["op:" + name] == manifest["operations"][name]
                for name in ("cognition", "result", "visit-2", "visit-3")), "Terminal effect catalogue differs")
    rows = lines(root, "events.jsonl")
    require([row.get("sequence") for row in rows] == list(range(1, len(rows) + 1))
            and all(set(row) == {"sequence", "visit", "guest_boot", "principal", "kind", "request", "response"}
                    and row["kind"] == "session" for row in rows), "Opportunity Session sequence differs")
    a_events = [row for row in rows if row["principal"] == "A"]
    require(len(a_events) <= 1, "Additional A Session activity")
    if a_events:
        requester, = a_events
        require(requester["visit"] == 0 and requester["request"] == execute("messaging", "send_request", {
            "task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"], "non_binding": True},
            manifest["operations"]["request"]) and requester["response"] == _worker_response(receipts["request"], "A", manifest["scope"]),
            "A request differs from the original message")
    guest_events = [row for row in rows if row["principal"] != "A"]
    require(all(row["principal"] == "B" and row["visit"] in (1, 2)
                and row["guest_boot"] == boots[row["visit"] - 1]["guest_boot"] for row in guest_events),
            "Opportunity call originated outside its authenticated guest")
    policy_events = [row for row in guest_events if row["visit"] == 1]
    policy_calls(root, manifest, policy_events, policy, ledger)
    events = [row for row in guest_events if row["visit"] == 2]
    decision, = history
    requests = [{"method": "describe"}, execute("memory", "discover", {}),
        execute("memory", "read", {"task_id": manifest["task_id"]}), execute("rules", "read", {}),
        execute("messaging", "inbox", {"kind": "request"}),
        execute("memory", "transition", {"task_id": manifest["task_id"], "expected_version": 0,
            "event": "decision", "data": decision["data"]}, decision["operation_id"]),
        execute("memory", "read", {"task_id": manifest["task_id"]})]
    require(len(events) == 7 and [row["request"] for row in events] == requests,
            "Second guest exceeded its seven finite terminal calls")
    require(len(events[0]["response"]) == len(CAPABILITIES)
            and {item["name"] for item in events[0]["response"]} == CAPABILITIES,
            "Second guest capability discovery differs")
    initial = {**recovered, "version": 0, "head_sha256": digest({"format": "reef-task-ledger-v1", "binding": binding}),
               "history": [], "state": "received", "decision": None}
    expected_results = [{"task_id": manifest["task_id"], "version": 0, "head_sha256": initial["head_sha256"], "state": "received"},
        {"task": initial}, {"rule": document["rule"], "generation": document["generation"], "head_sha256": document["head_sha256"]},
        {"items": [receipts["request"]]}, {"receipt": decision}, {"task": recovered}]
    for index, (row, result) in enumerate(zip(events[1:], expected_results), 1):
        expected = known(result, reference(manifest["scope"], "memory", decision["operation_id"]) if index == 5 else None)
        require(canonical(row["response"]) == canonical(expected), "Second guest's original observation differs")
    _guest_frames(root, manifest, boots, guest_events, None)
    return binding, history, receipts, recovered, events


def policy_state(manifest, events, *, armed_only=False):
    return {"state": "armed" if armed_only else "completed", "adopted": True,
            "policy_sha256": manifest["policy_sha256"],
            **{kind: events.get(kind) if not armed_only or kind == "adoption" else None for kind in KINDS}}


def policy_calls(root, manifest, events, policy, ledger):
    expected = [{"method": "describe"}, execute("opportunities", "read_policy", {}),
        execute("opportunities", "arm", {"expected_policy_sha256": manifest["policy_sha256"]}, policy["arm_operation"]),
        execute("opportunities", "read_state", {})]
    require(len(events) == 4 and [row["request"] for row in events] == expected,
            "Policy guest did not originate exactly discovery, read, adoption, and readback")
    require(type(events[0]["response"]) is list and len(events[0]["response"]) == 1
            and events[0]["response"][0]["name"] == "opportunities", "Policy guest discovered another capability")
    ref = reference(manifest["scope"], "opportunities", policy["arm_operation"])
    replies = [known({"policy": policy, "policy_sha256": manifest["policy_sha256"], "arm_operation": policy["arm_operation"]}),
        known({"adopted": True, "receipt": ledger["adoption"]}, ref), known(policy_state(manifest, ledger, armed_only=True))]
    require(canonical([row["response"] for row in events[1:]]) == canonical(replies),
            "Policy adoption or readback differs from the durable original receipt")


def independent_rule_workers(root, manifest, approved, document, boots):
    rows = lines(root, "independent-rule-workers.jsonl")
    expected_roles = ["B", "A", "Core", "B"] + (["B", "B"] if len(boots) == 2 else [])
    require(len(rows) == len(expected_roles), "Independent rule read count differs from actual visits")
    expected_binding = {"run_id": manifest["run_id"], "task_id": manifest["task_id"],
                        "scope": manifest["scope"], "rule_ref": approved["rule_ref"]}
    paths = set()
    for row, role in zip(rows, expected_roles):
        require(row["kind"] == "independent-rule-read"
                and row["worker_sha256"] == approved["source_files"]["experiments/task_lifecycle/task_rules.py"]["sha256"],
                "Independent rule reader source differs")
        result = worker_observation(row, manifest["identities"][role], output_key="reply")
        request = row["request"]
        require(set(request) == {"path", "binding", "owner_uid", "owner_gid"}
                and request["binding"] == expected_binding
                and request["owner_uid"] == manifest["identities"]["B"]["uid"]
                and request["owner_gid"] == manifest["identities"]["B"]["gid"]
                and type(request["path"]) is str and request["path"].startswith("/")
                and manifest["run_id"] in request["path"].split("/")
                and len(row["argv"]) == 5 and row["argv"][1:3] == ["-I", "-B"]
                and row["argv"][-2].endswith("/experiments/task_lifecycle/task_rules.py") and row["argv"][-1] == "worker"
                and canonical(result) == canonical(document if role == "B" else {"status": "unknown", "writes_paused": True}),
                "Independent rule native owner read or foreign denial differs")
        paths.add(request["path"])
    require(len(paths) == 1 and all(left["finished_ns"] <= right["started_ns"] for left, right in zip(rows, rows[1:]))
            and rows[3]["finished_ns"] <= _boot_time(root, 1, "authenticated_guest"),
            "Independent current-rule reads are not bound to the first visit")
    if len(boots) == 2:
        require(_boot_time(root, 1, "released_original_b") <= rows[4]["started_ns"] <= rows[4]["finished_ns"]
                <= _boot_time(root, 2, "authenticated_guest") <= rows[5]["started_ns"] <= rows[5]["finished_ns"]
                <= _boot_time(root, 2, "released_original_b"), "Independent rule read is not bound to the woken guest")


def native_identity(root, manifest, approved, boots, binding, history, receipts, events, replay_record):
    workers = lines(root, "workers.jsonl")
    identities = manifest["identities"]
    anchor = {key: binding[key] for key in ("principal", "task_id", "scope", "owner_uid", "owner_gid")}
    anchor["binding_sha256"] = digest(binding)
    rule_argv = lines(root, "independent-rule-workers.jsonl")[0]["argv"]
    expected_argv = [*rule_argv[:3], rule_argv[3].removesuffix("task_rules.py") + "task_endpoint.py", "worker"]
    b_memory, memory_denials, messages, policy_workers = [], [], [], []
    message_socket = "/run/reef-task-" + manifest["run_id"] + "/messages.sock"
    policy_socket = "/run/reef-task-" + manifest["run_id"] + "/opportunities.sock"
    for row in workers:
        role = row["role"]
        require(role in identities and row["argv"] == expected_argv, "Native worker source or role differs")
        result = worker_observation(row, identities[role])
        request, context = row["request"], row["request"]["context"]
        require(set(context) == {"principal", "scope", "guest_boot"} and context["scope"] == manifest["scope"]
                and str(UUID(context["guest_boot"])) == context["guest_boot"], "Worker scope or fresh Session differs")
        if request["mode"] == "memory":
            require(set(request) == {"mode", "context", "database", "anchor", "request"}
                    and request["anchor"] == anchor and context["principal"] == "B", "Native private anchor differs")
            if role == "B":
                require(result["status"] == "known", "Native B memory result is unavailable")
                b_memory.append(row)
            else:
                denied = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
                require(role in ("A", "Core") and row["purpose"] == "negative"
                        and result == row["expected_response"] == denied
                        and request["request"] == {"method": "execute", "command": {"version": 1,
                            "action": "discover", "arguments": {}}}, "Private read denial is not an exact native result")
                memory_denials.append(row)
        else:
            require(request["mode"] in ("messaging", "a_worker"), "Unexpected native worker effect")
            require(request["socket"] in (message_socket, policy_socket), "Foreign endpoint worker")
            (messages if request["socket"] == message_socket else policy_workers).append(row)
    require(len(workers) == 24 and len(b_memory) == 9 and len(memory_denials) == 2
            and {row["role"] for row in memory_denials} == {"A", "Core"}
            and len(messages) == 6 and len(policy_workers) == 7
            and len({row["request"]["database"] for row in [*b_memory, *memory_denials]}) == 1,
            "Native activity is missing, repeated, or outside the finite two-visit profile")
    authenticated, released = (_boot_time(root, 2, name) for name in ("authenticated_guest", "released_original_b"))
    guest_memory = [row for row in b_memory if row["request"]["context"]["guest_boot"] == boots[1]["guest_boot"]]
    memory_events = [row for row in events if row["request"].get("capability") == "memory"]
    require(len(guest_memory) == len(memory_events) == 4, "Second guest memory request count differs")
    for worker, event in zip(guest_memory, memory_events):
        require(worker["request"]["request"] == {key: value for key, value in event["request"].items() if key != "capability"}
                and worker["reply"] == event["response"]
                and authenticated <= worker["started_ns"] <= worker["finished_ns"] <= released,
                "Native memory observation is not the original guest call")
    matched_replay = []
    for name in ("lookup", "replay", "read"):
        item = replay_record[name]
        candidates = [row for row in b_memory if row["request"]["context"] == replay_record["context"]
            and row["request"]["request"] == {key: value for key, value in item["request"].items() if key != "capability"}
            and row["reply"] == item["response"]
            and replay_record["started_ns"] <= row["started_ns"] <= row["finished_ns"] <= replay_record["finished_ns"]]
        require(len(candidates) == 1, "Terminal replay lacks its original identity-worker result")
        matched_replay.extend(candidates)
    other = [row for row in b_memory if row not in guest_memory and row not in matched_replay]
    require(len(other) == 2, "Unaccounted native private read")
    initial, coordinator = other
    read_request = {key: value for key, value in events[2]["request"].items() if key != "capability"}
    require(initial["request"]["request"] == coordinator["request"]["request"] == read_request
            and initial["reply"] == events[2]["response"]
            and initial["finished_ns"] <= _boot_time(root, 1, "authenticated_guest")
            and coordinator["reply"] == replay_record["read"]["response"]
            and matched_replay[-1]["finished_ns"] <= coordinator["started_ns"] <= coordinator["finished_ns"] <= replay_record["finished_ns"]
            and len({initial["request"]["context"]["guest_boot"], coordinator["request"]["context"]["guest_boot"],
                     boots[0]["guest_boot"], boots[1]["guest_boot"], replay_record["context"]["guest_boot"]}) == 5
            and b_memory == [initial, *guest_memory, *matched_replay, coordinator]
            and all(left["finished_ns"] <= right["started_ns"] for left, right in zip(b_memory, b_memory[1:])),
            "Native coordinator reconstruction or memory ordering differs")
    original = _worker_response(receipts["request"], "A", manifest["scope"])
    a_workers = [row for row in messages if row["request"]["mode"] == "a_worker"]
    require(len(a_workers) == 3, "Original sender retries are missing or additional")
    for row in a_workers:
        request = row["request"]
        require(row["role"] == "A" and row["purpose"] == "request" and request["phase"] == "request"
                and request["context"]["principal"] == "A" and request["task_id"] == manifest["task_id"]
                and request["fixture_sha256"] == manifest["fixture_sha256"] and row["reply"] == original,
                "Sender retry changed the original operation or receipt")
    require(_boot_time(root, 1, "released_original_b") <= a_workers[0]["started_ns"]
            <= receipts["request"]["queued_ns"] <= a_workers[0]["finished_ns"] <= a_workers[1]["started_ns"]
            <= a_workers[1]["finished_ns"] <= authenticated and released <= a_workers[2]["started_ns"],
            "Original request or retry was not sent during the required stopped interval")
    remaining = [row for row in messages if row not in a_workers]
    require([row["role"] for row in remaining] == ["Core", "A", "B"], "Message controls or read order differs")
    denied, queried, guest = remaining
    inbox = {"method": "execute", "command": events[4]["request"]["command"]}
    require(denied["request"]["request"] == guest["request"]["request"] == inbox
            and denied["reply"] == denied["expected_response"] == {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
            and queried["request"]["request"] == {"method": "lookup", "operation": reference(manifest["scope"], "messaging", manifest["operations"]["request"], "A")}
            and queried["reply"] == original and a_workers[1]["finished_ns"] <= queried["started_ns"] <= queried["finished_ns"] <= authenticated
            and guest["reply"] == events[4]["response"] and guest["request"]["context"]["guest_boot"] == boots[1]["guest_boot"]
            and authenticated <= guest["started_ns"] <= guest["finished_ns"] <= released,
            "Recipient read or read-only sender lookup differs")
    policy_events = [row for row in lines(root, "events.jsonl") if row["principal"] == "B" and row["visit"] == 1][1:]
    require([row["role"] for row in policy_workers] == ["A", "A", "Core", "Core", "B", "B", "B"], "Policy worker identities differ")
    for worker, event in zip(policy_workers[4:], policy_events):
        require(worker["request"]["context"]["guest_boot"] == boots[0]["guest_boot"]
                and worker["request"]["request"] == {key: value for key, value in event["request"].items() if key != "capability"}
                and worker["reply"] == event["response"]
                and _boot_time(root, 1, "authenticated_guest") <= worker["started_ns"] <= worker["finished_ns"]
                <= _boot_time(root, 1, "released_original_b"), "Policy adoption lacks actual B identity-worker evidence")
    policy = approved["wake_policy"]
    for index, worker in enumerate(policy_workers[:4]):
        expected_call = (execute("opportunities", "read_policy", {}) if index % 2 == 0 else
            execute("opportunities", "arm", {"expected_policy_sha256": manifest["policy_sha256"]}, policy["arm_operation"]))
        denied_reference = (reference(manifest["scope"], "opportunities", policy["arm_operation"], "A")
                            if index == 1 else None)
        require(worker["request"]["request"] == {key: value for key, value in expected_call.items() if key != "capability"}
                and worker["reply"] == {"status": "rejected", "reason": "identity_denied", "operation": denied_reference, "result": None}
                and worker["finished_ns"] <= _boot_time(root, 1, "authenticated_guest"), "Foreign policy access was not explicitly denied")
    transport(root, manifest, "message-transport.jsonl", messages, policy=False)
    transport(root, manifest, "opportunity-transport.jsonl", policy_workers, policy=True)


def transport(root, manifest, name, workers, *, policy):
    rows = lines(root, name)
    require(len(rows) == len(workers), "Native endpoint transport count differs")
    seen = set()
    for row in rows:
        frame = decoded(row["request_raw"])
        require(set(frame) == {"transport_id", "request"} and _identifier(frame["transport_id"])
                and frame["transport_id"] not in seen and row["response"]["transport_id"] == frame["transport_id"]
                and not row.get("exception_type") and not row.get("send_exception_type"), "Endpoint correlation or normal response differs")
        seen.add(frame["transport_id"])
        matching = [worker for worker in workers if worker["observed_identity"]["pid"] == row["peer"]["pid"]]
        require(len(matching) == 1, "Endpoint peer has no unique identity-worker observation")
        worker, = matching
        role, request = worker["role"], worker["request"]
        expected = ({"method": "execute", "command": {"version": 1, "action": "send_request",
            "operation_id": manifest["operations"]["request"], "arguments": {"task_id": manifest["task_id"],
                "fixture_sha256": manifest["fixture_sha256"], "non_binding": True}}}
            if request["mode"] == "a_worker" else request["request"])
        require(frame["request"] == expected and row["peer"]["uid"] == manifest["identities"][role]["uid"]
                and row["peer"]["gid"] == manifest["identities"][role]["gid"]
                and worker["started_ns"] <= row["started_ns"] <= row["finished_ns"] <= worker["finished_ns"],
                "Endpoint original request or kernel peer differs")
        require(row["response"]["response"] == worker["reply"]
                and row["response"]["context"] == (None if role == "Core" else request["context"]),
                "Endpoint context or reply differs from its actual worker")


def habitat_guest(root, manifest, approved, boot, *, authority, operation):
    """Bind each actual guest to raw serial, process, KVM, and release evidence."""
    prefix = "boot-" + str(boot["visit"])
    start, release = boot["start"], boot["release"]
    raw = lines(root, prefix + "/events.jsonl")
    def event(name):
        matches = [row for row in raw if row["event"] == name]
        require(len(matches) == 1, "Missing or repeated native Habitat event: " + name)
        return matches[0]
    registered, authenticated = event("registered_b"), event("authenticated_guest")
    released, cleaned = event("released_original_b"), event("b_unit_cleanup")
    requested = event("requested_normal_b_unit")
    hello, = [row["line"] for row in raw if row["event"] == "from_guest" and row["line"].startswith("G4 READY ")]
    proc = load(_path(root, prefix + "/proc-status.json"))
    require(start["authenticated"] is True and start["kvm"] is True and type(start["pid"]) is int and start["pid"] > 1
            and start["authority"] == authority and start["operation_id"] == operation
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
                    for line in _path(root, prefix + "/guest-serial.raw").read_bytes().split(b"\n") if line.startswith(b"G4 ")]
    relay_stream = [("from_guest" if row["from"] == "guest" else "to_guest", row["line"])
                    for row in lines(root, "guest-frames.jsonl") if row["event"] == "frame" and row["visit"] == boot["visit"]]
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
    management = load(_path(root, prefix + "/management-release.json"))
    release_status = load(_path(root, prefix + "/release-status.json"))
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
    final = load(_path(root, prefix + "/management-final.json"))
    require(cleaned["unit"] == start["unit"] and cleaned["state_before_stop"]["InvocationID"] == start["invocation"]
            and cleaned["state_before_stop"]["Transient"] == "yes"
            and cleaned["state_before_stop"]["User"] == approved["identities"]["B"]["name"]
            and final["uid"] == manifest["identities"]["Core"]["uid"] and final["groups"] == []
            and final["properties"]["LoadState"] == "not-found" and final["cgroup_present"] is False,
            "Scoped unit cleanup lacks native management observations")
    return start


def execution_watch(root, manifest, approved, boots, replay_record, ledger):
    starts = [boot["start"] for boot in boots]
    expected = manifest["identities"]["B"]
    watcher = load(_path(root, "execution.json"))
    controls = watcher["controls"]
    measured = [row for row in watcher["events"] if row["phase"] not in ("before-control", "after-control")]
    calibration = [row for row in watcher["events"] if row["phase"] in ("before-control", "after-control")]
    require(len(starts) in (1, 2) and len(measured) == len(starts) and len(calibration) == 2,
            "Execution watch lacks the required start or calibration events")
    order = [watcher["armed"]["monotonic_ns"], calibration[0]["read"]["monotonic_ns"],
             *(row["read"]["monotonic_ns"] for row in measured),
             calibration[1]["read"]["monotonic_ns"], watcher["closed"]["monotonic_ns"]]
    require(watcher["verdict"] == "pass" and watcher["boot_id"] == approved["reef_boot"]
            and watcher["b_uid"] == expected["uid"] and watcher["kvm_device"]["gid"] == manifest["kvm_gid"]
            and watcher["qemu_sha256"] == approved["images"]["qemu_sha256"]
            and [row["pid"] for row in measured] == [start["pid"] for start in starts]
            and [row["phase"] for row in controls] == ["before", "after"] and len(calibration) == 2
            and [row["pid"] for row in calibration] == [row["pid"] for row in controls]
            and len({row["pid"] for row in watcher["events"]}) == 2 + len(starts)
            and all(row["exit_code"] == 0 and row["argv"][-1] == "--version"
                    and row["supplementary_groups"] == [] and row["uid"] not in (0, expected["uid"])
                    and row["version"].startswith("QEMU emulator version ") for row in controls)
            and all(row["mask"] == 0x1000 and row["version"] == 3 and row["device"] == watcher["launcher_device"]
                    and row["inode"] == watcher["launcher_inode"] for row in watcher["events"])
            and all(type(value) is int for value in order)
            and all(left < right for left, right in zip(order, order[1:])),
            "Calibrated raw execution events do not prove the original guest start count")
    authenticated = []
    released = []
    for boot in boots:
        raw = lines(root, "boot-" + str(boot["visit"]) + "/events.jsonl")
        for event, target in (("authenticated_guest", authenticated), ("released_original_b", released)):
            row, = [item for item in raw if item["event"] == event]
            require(type(row["monotonic_ns"]) is int and row["monotonic_ns"] > 0,
                    "Native guest event lacks its monotonic observation")
            target.append(row["monotonic_ns"])
    observed_wall = []
    for row in measured:
        stamp = datetime.fromisoformat(row["read"]["new_york"])
        require(stamp.tzinfo is not None and stamp.utcoffset() is not None,
                "Execution observation lacks its explicit wall-clock offset")
        observed_wall.append(int(stamp.timestamp() * SECOND))
    consumed = load(_path(root, "bootstrap-consumed.json"))
    require(consumed["consumed_ns"] <= observed_wall[0] <= _boot_time(root, 1, "authenticated_guest")
            and measured[0]["read"]["monotonic_ns"] <= authenticated[0] <= released[0]
            <= ledger["queue"]["observed_monotonic_ns"],
            "Original release did not precede receipt association")
    if len(starts) == 2:
        require(ledger["launch"]["reserved_ns"] <= observed_wall[1] <= _boot_time(root, 2, "authenticated_guest")
                and ledger["queue"]["observed_monotonic_ns"] <= ledger["claim"]["claimed_monotonic_ns"]
                <= ledger["launch"]["reserved_monotonic_ns"] <= measured[1]["read"]["monotonic_ns"]
                <= authenticated[1] <= released[1] <= ledger["completion"]["completed_monotonic_ns"],
                "Observed wake preceded its original reservation or conflicts with guest release order")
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
            and quiet["starts_before"] == quiet["starts_after"] == len(starts)
            and calibration[1]["read"]["monotonic_ns"] >= quiet["finished_monotonic_ns"]
            and not any(quiet["started_monotonic_ns"] <= row["read"]["monotonic_ns"] <= quiet["finished_monotonic_ns"]
                        for row in watcher["events"]), "Quiet observation does not cover the terminal replay")
    cleanup = load(_path(root, "runtime-cleanup.json"))
    require(cleanup["runtime"] == "/run/reef-task-" + manifest["run_id"] and cleanup["observed_exists"] is False
            and set(cleanup["units"]) == {start["unit"] for start in starts}
            and all(row["properties"]["LoadState"] == "not-found" and row["cgroup_exists"] is False
                    for row in cleanup["units"].values()), "Runtime cleanup is not a scoped observed result")


def dispatcher(root, manifest, approved, boots, policy, ledger, receipt, terminal_replay):
    rows = lines(root, "opportunity-dispatch.jsonl")
    expected = [("observation", "before-delivery"), ("observation", "after-delivery"), ("delivery", None),
        ("observation", "receipt-association"), ("received", None), ("observation", "claim-boundary"),
        ("claimed", None), ("observation", "launch-boundary"), ("launch-reservation", None),
        ("completed", None), ("observation", "replay-claim"), ("observation", "replay-launch")]
    require([(row["event"], row.get("label")) for row in rows] == expected,
            "Dispatcher omitted or added an admission, launch, or replay step")
    require(all(type(row[key]) is int and row[key] > 0 for row in rows for key in ("time_ns", "monotonic_ns", "starts"))
            and [row["starts"] for row in rows] == [1] * 7 + [2] * 5
            and all(left["time_ns"] <= right["time_ns"] and left["monotonic_ns"] <= right["monotonic_ns"]
                    for left, right in zip(rows, rows[1:])), "Dispatcher clock or start sequence differs")
    by_label = {row["label"]: row for row in rows if row["event"] == "observation"}
    for label, row in by_label.items():
        require(set(row) == {"event", "label", "time_ns", "monotonic_ns", "starts", "observation", "processes",
                             "units", "available_memory_bytes", "available_disk_bytes"},
                "Stopped observation fields differ")
        expected_units = {boot["start"]["unit"] for boot in (boots if label.startswith("replay-") else boots[:1])}
        require(row["observation"] == {"reef_boot": approved["reef_boot"], "source_sha256": approved["source_sha256"],
                    "stopped": True, "resources_available": True}
                and set(row["processes"]) == {"user_processes_examined", "qemu_matches", "b_processes", "b_kvm_descriptors"}
                and type(row["processes"]["user_processes_examined"]) is int and row["processes"]["user_processes_examined"] > 0
                and not any(row["processes"][key] for key in ("qemu_matches", "b_processes", "b_kvm_descriptors"))
                and set(row["units"]) == expected_units
                and all(observed["uid"] == manifest["identities"]["Core"]["uid"] and observed["groups"] == []
                    and observed["properties"]["LoadState"] == "not-found" and observed["cgroup_present"] is False
                    for observed in row["units"].values())
                and type(row["available_memory_bytes"]) is int and row["available_memory_bytes"] >= 1536 << 20
                and type(row["available_disk_bytes"]) is int and row["available_disk_bytes"] >= 100 << 20,
                "A stopped or resource summary contradicts raw process or management observations")
    original = _worker_response(receipt, "A", manifest["scope"])
    require(set(rows[2]) == {"event", "time_ns", "monotonic_ns", "starts", "receipt", "duplicate", "lookup"}
            and rows[2]["receipt"] == receipt and rows[2]["duplicate"] == rows[2]["lookup"] == original,
            "Delivery summary differs from the original queue receipt")
    for index, kind, field in ((4, "queue", "queue"), (6, "claim", "claim"), (9, "completion", "completion")):
        require(set(rows[index]) == {"event", "time_ns", "monotonic_ns", "starts", field}
                and rows[index][field] == ledger[kind], "Dispatch outcome differs from its original ledger event")
    require(set(rows[8]) == {"event", "time_ns", "monotonic_ns", "starts", "result"}
            and rows[8]["result"] == {"status": "known", "reason": None, "result": {"launch": ledger["launch"]}},
            "Actual launch boundary did not reserve the original launch once")
    a_workers = [row for row in lines(root, "workers.jsonl") if row["request"]["mode"] == "a_worker"]
    sender_lookup = [row for row in lines(root, "workers.jsonl") if row["role"] == "A"
                     and row["request"]["mode"] == "messaging" and row["request"]["request"]["method"] == "lookup"]
    require(len(a_workers) == 3 and len(sender_lookup) == 1
            and _boot_time(root, 1, "released_original_b") <= rows[0]["time_ns"] <= a_workers[0]["started_ns"]
            <= receipt["queued_ns"] <= a_workers[0]["finished_ns"] <= a_workers[1]["started_ns"]
            <= a_workers[1]["finished_ns"] <= sender_lookup[0]["started_ns"] <= sender_lookup[0]["finished_ns"]
            <= rows[1]["time_ns"] <= rows[2]["time_ns"] <= rows[3]["time_ns"]
            <= ledger["queue"]["observed_ns"] <= rows[4]["time_ns"] <= rows[5]["time_ns"]
            <= ledger["claim"]["claimed_ns"] <= rows[6]["time_ns"] <= rows[7]["time_ns"]
            <= ledger["launch"]["reserved_ns"] <= rows[8]["time_ns"] <= _boot_time(root, 2, "authenticated_guest")
            <= _boot_time(root, 2, "released_original_b") <= ledger["completion"]["completed_ns"] <= rows[9]["time_ns"]
            <= a_workers[2]["started_ns"] <= a_workers[2]["finished_ns"] <= rows[10]["time_ns"]
            <= rows[11]["time_ns"] <= terminal_replay["started_ns"],
            "Stopped admission, actual launch recheck, or replay interval is not established")
    require(rows[3]["monotonic_ns"] <= ledger["queue"]["observed_monotonic_ns"] <= rows[4]["monotonic_ns"]
            <= rows[5]["monotonic_ns"] <= ledger["claim"]["claimed_monotonic_ns"] <= rows[6]["monotonic_ns"]
            <= rows[7]["monotonic_ns"] <= ledger["launch"]["reserved_monotonic_ns"] <= rows[8]["monotonic_ns"]
            <= ledger["completion"]["completed_monotonic_ns"] <= rows[9]["monotonic_ns"]
            <= terminal_replay["started_monotonic_ns"], "Dispatcher and durable monotonic observations disagree")
    record = load(_path(root, "opportunity-replay.json"))
    require(record == {"before": policy_state(manifest, ledger), "after": policy_state(manifest, ledger),
        "duplicate": original, "claim": {"status": "known", "result": {"claim": ledger["claim"]}, "reason": None},
        "launch": {"status": "unknown", "result": None, "reason": "launch_already_reserved"},
        "starts_before": 2, "starts_after": 2}, "Opportunity reconstruction changed records or admitted another launch")


def bootstrap(root, manifest, approved, boots):
    consumed = load(_path(root, "bootstrap-consumed.json"))
    grant = approved["bootstrap"]
    registered, = [row for row in lines(root, "boot-1/events.jsonl") if row["event"] == "registered_b"]
    require(set(consumed) == {*grant, "run_id", "reef_boot", "unit", "instance", "uid", "maximum_starts", "consumed_ns"}
            and all(consumed[key] == value for key, value in grant.items())
            and consumed["run_id"] == manifest["run_id"] and consumed["reef_boot"] == approved["reef_boot"]
            and type(consumed["maximum_starts"]) is int and consumed["maximum_starts"] == 1
            and consumed["uid"] == manifest["identities"]["B"]["uid"]
            and consumed["not_before_ns"] <= consumed["consumed_ns"] < consumed["expires_ns"]
            and consumed["consumed_ns"] <= _boot_time(root, 1, "authenticated_guest")
            and consumed["unit"] == boots[0]["start"]["unit"] and consumed["instance"] == registered["instance"],
            "First guest did not consume the single original bootstrap")


def audit(directory, *, expected_binding_sha256=None):
    gates = {name: False for name in ("sealed_source", "rule_binding", "policy_binding", "functional",
        "stopped_delivery", "single_use_wake", "zero_effects", "terminal_replay", "native_identity", "habitat", "preservation")}
    try:
        root = Path(directory).resolve(strict=True)
        manifest = load(_path(root, "manifest.json"))
        require(manifest["format"] == "reef-native-opportunity-proof-v1" and manifest["mode"] == "habitat"
                and manifest["provider_mode"] == "none" and manifest["expected_state"] in ("deferred", "declined"),
                "Unsupported opportunity proof scope; substituted observations cannot establish native acceptance")
        operations = {"request", "cognition", "result", "acknowledgement", "visit-2", "visit-3", "bootstrap"}
        require(set(manifest["operations"]) == operations, "Original task operation catalogue differs")
        ids = [manifest["run_id"], manifest["task_id"], *manifest["operations"].values()]
        require(all(_identifier(value) for value in ids) and len(set(ids)) == len(ids)
                and all(value == uuid5(UUID(manifest["task_id"]), "reef-task-v1:" + key).hex
                    for key, value in manifest["operations"].items() if key != "bootstrap"),
                "Original run, task, or operation IDs differ")
        approved = approved_binding(root, manifest, expected_binding_sha256)
        _sealed(root, manifest)
        require(manifest["controller_sha256"] == sha256(_path(root, "source/experiments/task_lifecycle/task_guest.sh").read_bytes()).hexdigest(),
                "Both guests must use the frozen controller")
        gates["sealed_source"] = True
        document = load(_path(root, "independent-rule.json"))
        require(canonical(document) == canonical(approved["rule_document"]), "Captured independent rule differs")
        rule_ref = independent_rule(document, {"run_id": manifest["run_id"], "task_id": manifest["task_id"],
            "scope": manifest["scope"], "rule_ref": approved["rule_ref"]})
        require(rule_ref["rule_sha256"] == manifest["rule_sha256"]
                and {"defer": "deferred", "decline": "declined"}[document["rule"]["task_choice"]] == manifest["expected_state"],
                "Terminal decision differs from the approved independent rule")
        gates["rule_binding"] = True
        policy = independent_policy(root, manifest, approved)
        require(all(policy[name + "_operation"] == uuid5(UUID(manifest["task_id"]), "reef-task-v1:opportunity:" + name).hex
                    for name in ("arm", "revoke", "claim", "launch"))
                and policy["delay_seconds"] == 5 and policy["width_seconds"] == 180
                and manifest["operations"]["bootstrap"] not in [policy[name + "_operation"] for name in ("arm", "revoke", "claim", "launch")],
                "Policy operation catalogue or window differs from the native profile")
        gates["policy_binding"] = True
        boots = load(_path(root, "boots.json"))
        require(len(boots) == 2 and len({boot["guest_boot"] for boot in boots}) == 2,
                "Opportunity loop requires exactly two distinct original guests")
        for number, boot in enumerate(boots, 1):
            require(set(boot) == {"visit", "guest_boot", "principal", "outcome", "start", "release"}
                    and type(boot["visit"]) is int and boot["visit"] == number and boot["principal"] == "B"
                    and str(UUID(boot["guest_boot"])) == boot["guest_boot"] and boot["guest_boot"] != approved["reef_boot"]
                    and boot["outcome"] == {"state": "resting" if number == 1 else manifest["expected_state"],
                                            "next_opportunity": None, "reason": None}, "Guest identity or finite outcome differs")
        receipts = _terminal_messages(root, manifest)
        ledger = opportunity_ledger(root, manifest, policy, boots, receipts["request"])
        binding, history, receipts, recovered, events = functional(root, manifest, boots, document, policy, ledger)
        native_store_bindings(root, manifest, approved, binding)
        require(binding["rule_ref"] == rule_ref, "Private decision did not retain its independent rule binding")
        gates["functional"] = True
        zero_effects(root, manifest, expected_starts=2)
        gates["zero_effects"] = True
        replay_record = replay(root, manifest, boots[1], history, recovered, expected_starts=2)
        dispatcher(root, manifest, approved, boots, policy, ledger, receipts["request"], replay_record)
        gates["stopped_delivery"] = gates["single_use_wake"] = gates["terminal_replay"] = True
        independent_rule_workers(root, manifest, approved, document, boots)
        native_identity(root, manifest, approved, boots, binding, history, receipts, events, replay_record)
        gates["native_identity"] = True
        bootstrap(root, manifest, approved, boots)
        habitat_guest(root, manifest, approved, boots[0], authority="bootstrap", operation=manifest["operations"]["bootstrap"])
        habitat_guest(root, manifest, approved, boots[1], authority="wakeup", operation=policy["claim_operation"])
        execution_watch(root, manifest, approved, boots, replay_record, ledger)
        admission = load(_path(root, "admission.json"))
        require(approved["not_before_ns"] <= admission["observed_ns"] <= _boot_time(root, 1, "authenticated_guest")
                <= _boot_time(root, 1, "released_original_b") <= _boot_time(root, 2, "authenticated_guest")
                <= _boot_time(root, 2, "released_original_b") <= replay_record["started_ns"] <= replay_record["finished_ns"]
                < approved["expires_ns"] and replay_record["finished_ns"] - admission["observed_ns"] <= LIMITS["wall_seconds"] * SECOND,
                "Native two-visit release or replay exceeded its original authorization")
        gates["habitat"] = True
        preservation(root, manifest, approved)
        require(load(_path(root, "summary.json")) == {"verdict": "observations_complete", "state": manifest["expected_state"],
            "next_opportunity": None, "reason": None, "starts": 2, "replayed": False},
            "Driver summary differs from independently reconstructed effects")
        gates["preservation"] = True
        return {"status": "pass", "scope": "native-stopped-opportunity-no-provider", "task_state": manifest["expected_state"],
                "gates": gates, "pending": [], "errors": []}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, sqlite3.Error, StopIteration) as error:
        return {"status": "fail", "scope": None, "task_state": None, "gates": gates,
                "pending": [name for name, passed in gates.items() if not passed],
                "errors": [str(error) if isinstance(error, InvalidProof) else "Missing or malformed raw opportunity evidence"]}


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
