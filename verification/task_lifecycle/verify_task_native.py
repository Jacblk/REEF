"""Independently audit native backend controls; no lifecycle or provider verdict."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"


try:
    from .source_layout import validate_source_layout
except ImportError:
    from source_layout import validate_source_layout


def require(value, message):
    if not value:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def decoded(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            require(key not in value, "Duplicate evidence field")
            value[key] = item
        return value
    return json.loads(raw, object_pairs_hook=unique)


def _path(root, name):
    relative = PurePosixPath(name)
    require(not relative.is_absolute() and ".." not in relative.parts and "\\" not in name
            and relative.as_posix() == name and ":" not in name,
            "Unsafe evidence locator")
    path = root / name
    require(path.is_relative_to(root) and path.resolve() == path and path.is_file(), "Missing or redirected evidence")
    return path


def _load(root, name):
    return decoded(_path(root, name).read_bytes())


def _transports(rows, workers, receipts, manifest):
    """Reconstruct the seven bounded exchanges from wire bytes and worker records."""
    def operation(kind):
        receipt = receipts[kind]
        return {"principal": receipt["sender"], "scope": manifest["scope"], "capability": "messaging",
                "version": 1, "operation_id": receipt["operation_id"]}

    def command(action, arguments, operation_id=None):
        value = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            value["operation_id"] = operation_id
        return {"method": "execute", "command": value}

    def known(result, reference=None):
        return {"status": "known", "reason": None, "operation": reference, "result": result}

    def delivery(kind):
        receipt = receipts[kind]
        return (command("send_" + kind, receipt["payload"], receipt["operation_id"]),
                known({"receipt": receipt}, operation(kind)))

    denial = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
    foreign = {**denial, "reason": "invalid_operation_reference"}
    expected = [
        ("A", "request", *delivery("request")),
        ("B", "result", *delivery("result")),
        ("A", "acknowledge", command("inbox", {"kind": "result"}), known({"items": [receipts["result"]]})),
        ("A", "acknowledge", *delivery("acknowledgement")),
        ("B", "ack-read", command("inbox", {"kind": "acknowledgement"}), known({"items": [receipts["acknowledgement"]]})),
        ("Core", "negative", command("inbox", {"kind": "request"}), denial),
        ("B", "foreign-reference", {"method": "lookup", "operation": operation("request")}, foreign),
    ]
    by_pid = {record["observed_identity"]["pid"]: record for record in workers}
    require(len(by_pid) == len(workers), "Native worker process identity was reused")
    require(len(rows) == len(expected), "Authenticated exchange count differs")
    correlations, seen_workers = set(), {}
    reserved_ids = {manifest["run_id"], manifest["task_id"], *(item["operation_id"] for item in receipts.values())}
    for row, (role, purpose, request, response) in zip(rows, expected):
        peer, outgoing = row["peer"], row["response"]
        worker = by_pid[peer["pid"]]
        frame = decoded(row["request_raw"])
        require(set(frame) == {"transport_id", "request"}
                and set(outgoing) == {"transport_id", "context", "response"}, "Malformed raw transport envelope")
        correlation = frame["transport_id"]
        require(type(correlation) is str and re.fullmatch("[0-9a-f]{32}", correlation) is not None
                and correlation == outgoing["transport_id"] and correlation not in correlations | reserved_ids,
                "Transport correlation is reused or differs from its reply")
        correlations.add(correlation)
        require((worker["role"], worker["purpose"]) == (role, purpose)
                and peer == {key: worker["observed_identity"][key] for key in ("pid", "uid", "gid")}
                and not row.get("exception_type") and not row.get("send_exception_type"),
                "Kernel peer or bounded worker purpose differs")
        times = (worker["started_ns"], row["started_ns"], row["finished_ns"], worker["finished_ns"])
        require(all(type(value) is int for value in times) and list(times) == sorted(times),
                "Exchange is outside its observed worker lifetime")
        require(frame["request"] == request and outgoing["response"] == response,
                "Raw message request or response differs from the retained operation")
        require(outgoing["context"] == (None if role == "Core" else worker["request"]["context"]),
                "Authenticated transport context differs")
        mode = worker["request"]["mode"]
        if role == "A":
            value = worker["request"]
            require(mode == "a_worker" and value["phase"] == purpose
                    and value["task_id"] == manifest["task_id"]
                    and value["fixture_sha256"] == receipts["request"]["payload"]["fixture_sha256"]
                    and value["context"]["principal"] == "A" and value["context"]["scope"] == manifest["scope"],
                    "A worker input differs from its bounded task")
            if request.get("command", {}).get("action") != "inbox":
                require(worker["reply"] == response, "A worker final output differs from its wire receipt")
        else:
            require(mode == "messaging" and worker["request"]["request"] == request and worker["reply"] == response,
                    "Worker request or output differs from its raw exchange")
            require(worker["request"]["context"]["principal"] == "B"
                    and worker["request"]["context"]["scope"] == manifest["scope"],
                    "Native messaging control claimed an unrelated context")
        seen_workers.setdefault(peer["pid"], []).append(purpose)
    expected_workers = {pid for pid, worker in by_pid.items()
                        if worker["request"]["mode"] in ("a_worker", "messaging")}
    require(set(seen_workers) == expected_workers
            and all(len(purposes) == (2 if purposes[0] == "acknowledge" else 1)
                    for purposes in seen_workers.values()), "Missing or repeated worker message exchanges")


def audit(directory):
    try:
        root = Path(directory).resolve(strict=True)
        manifest = _load(root, "manifest.json")
        require(manifest["format"] == "reef-task-native-proof-v1" and manifest["mode"] == "native_process",
                "Wrong native proof format")
        members = manifest["members"]
        require(type(members) is dict and 1 <= len(members) <= 2000, "Unbounded native evidence package")
        require({path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
                == set(members) | {"manifest.json"}, "Unsealed or missing native evidence member")
        require(sum(row["bytes"] for row in members.values()) <= 64 << 20, "Native proof exceeds budget")
        for name, expected in members.items():
            path = _path(root, name)
            require(path.stat().st_size == expected["bytes"] and sha256(path.read_bytes()).hexdigest() == expected["sha256"],
                    "Native proof member differs: " + name)
        before, after = _load(root, "admission.json"), _load(root, "after.json")
        for key in ("enrolled_inventory", "entry_inventory", "source_files", "rule_ref"):
            require(before[key] == after[key], "Enrolled state, entry, rules, or frozen source changed")
        require(digest(before["source_files"]) == manifest["source_sha256"], "Source binding differs")
        validate_source_layout(root, manifest, _load(root, "source-manifest.json"))
        require(_load(root, "source-manifest.json") == before["source_files"], "Frozen source inventory differs")
        for name, expected in before["source_files"].items():
            raw = _path(root, "source/" + name).read_bytes()
            require(len(raw) == expected["bytes"] and sha256(raw).hexdigest() == expected["sha256"], "Frozen source differs")
        identities = manifest["identities"]
        for role, source_role in (("A", "A"), ("B", "B"), ("Core", "core")):
            require(identities[role] == {**before["identities"][source_role], "groups": []}, "Native account binding differs")
        workers = [decoded(line) for line in _path(root, "workers.jsonl").read_bytes().splitlines()]
        require(10 <= len(workers) <= 32, "Native worker controls missing or unbounded")
        by_purpose = {}
        for record in workers:
            require(type(record["returncode"]) is int and record["returncode"] == 0
                    and not record.get("stderr") and not record.get("timed_out") and not record.get("exception_type"),
                    "Failed or uncertain worker cannot pass a native control")
            output = decoded(record["stdout"])
            identity, response = output["identity"], output["response"]
            expected = identities[record["role"]]
            require(identity == record["observed_identity"] and response == record["reply"]
                    and identity["uid"] == expected["uid"] == record["requested_uid"]
                    and identity["gid"] == expected["gid"] == record["requested_gid"]
                    and identity["groups"] == [] and type(identity["pid"]) is int and identity["pid"] > 1,
                    "Native observed credentials or raw reply differ")
            key = (record["role"], record["purpose"])
            by_purpose.setdefault(key, []).append(response)
            if record["purpose"].endswith("negative"):
                require(response == record["expected_response"] and response["status"] == "rejected"
                        and response["result"] is None, "Negative worker lacks its exact raw denial")
        for role in ("A", "Core"):
            for purpose, reason in (("negative", "not_authorized"), ("file-read-negative", "private_file_read_denied"),
                                    ("file-write-negative", "private_file_write_denied")):
                require(any(row["reason"] == reason for row in by_purpose[(role, purpose)]), "Missing identity/file denial")
        require(any(row["reason"] == "identity_denied" for row in by_purpose[("Core", "negative")]), "Core messaging denial missing")
        require(by_purpose[("B", "foreign-reference")] == [{"status": "rejected", "reason": "invalid_operation_reference",
                                                           "operation": None, "result": None}], "Sender reference was reusable by recipient")
        binding = _load(root, "memory/binding.json")
        require(binding["task_id"] == manifest["task_id"] and binding["scope"] == manifest["scope"]
                and binding["source_sha256"] == manifest["source_sha256"] and binding["rule_ref"] == before["rule_ref"]
                and binding["fixture"] == {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}
                and binding["fixture_sha256"] == digest(binding["fixture"]),
                "Private task binding differs")
        with closing(sqlite3.connect(_path(root, "memory/task.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Memory SQLite integrity failed")
            metadata = db.execute("SELECT binding,version,head FROM meta").fetchall()
            events = db.execute("SELECT version,operation,request,receipt FROM events").fetchall()
        require(len(metadata) == len(events) == 1 and decoded(metadata[0][0]) == binding
                and metadata[0][1] == events[0][0] == 1, "Native decision ledger differs")
        _, operation, raw_request, raw_receipt = events[0]
        request, receipt = decoded(raw_request), decoded(raw_receipt)
        require(request["event"] == "decision" and request["data"]["choice"] == "defer"
                and receipt["event"] == "decision" and receipt["data"] == request["data"]
                and request["expected_version"] == 0 and request["task_id"] == binding["task_id"]
                and receipt["version"] == 1 and receipt["task_id"] == binding["task_id"]
                and receipt["operation_id"] == operation and receipt["request_sha256"] == digest(request)
                and receipt["previous_head_sha256"] == digest({"format": "reef-task-ledger-v1", "binding": binding})
                and receipt["head_sha256"] == metadata[0][2] == digest({key: value for key, value in receipt.items() if key != "head_sha256"}),
                "Original native memory decision/receipt cannot be reconstructed")
        require(by_purpose[("B", "decision")][0]["result"] == by_purpose[("B", "lookup")][0]["result"] == {"receipt": receipt},
                "Original memory receipt did not survive the worker restart")
        require(by_purpose[("B", "missing-evidence")][0]["status"] == "unknown"
                and by_purpose[("B", "missing-evidence")][0]["reason"] == "task_evidence_unavailable"
                and by_purpose[("B", "retained-pause")][0]["status"] == "unknown"
                and by_purpose[("B", "retained-pause")][0]["result"] == {"writes_paused": True}
                and _load(root, "memory/task.sqlite.paused") == {"status": "unknown", "writes_paused": True},
                "Missing evidence did not leave the retained native safety pause")
        with closing(sqlite3.connect(_path(root, "memory/missing-binding.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            require(db.execute("SELECT binding FROM meta").fetchall() == [], "Missing-binding control was not retained")
        with closing(sqlite3.connect(_path(root, "messaging/messages.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Message SQLite integrity failed")
            rows = db.execute("SELECT kind,sender,operation,payload,receipt FROM messages").fetchall()
        require(len(rows) == 3 and {row[0] for row in rows} == {"request", "result", "acknowledgement"}, "Logical message count differs")
        receipts = {}
        for kind, sender, operation, payload_raw, receipt_raw in rows:
            payload, item = decoded(payload_raw), decoded(receipt_raw)
            require(item["sender"] == sender == ("B" if kind == "result" else "A")
                    and item["recipient"] == ("A" if kind == "result" else "B") and item["kind"] == kind
                    and item["operation_id"] == operation and item["payload"] == payload
                    and item["payload_sha256"] == digest(payload) and item["scope"] == binding["scope"]
                    and item["task_id"] == payload["task_id"] == binding["task_id"], "Message evidence differs")
            receipts[kind] = item
        expected_result = {"operation": "sum", "value": 46}
        require(receipts["request"]["payload"] == {"task_id": binding["task_id"], "fixture_sha256": binding["fixture_sha256"], "non_binding": True}
                and receipts["result"]["payload"] == {"task_id": binding["task_id"], "fixture_sha256": binding["fixture_sha256"],
                    "result": expected_result, "result_digest": digest(expected_result)}
                and receipts["acknowledgement"]["payload"] == {"task_id": binding["task_id"], "result_operation": receipts["result"]["operation_id"],
                    "result_digest": digest(expected_result), "acknowledged": True}, "Bounded request/result/acknowledgement differs")
        for role, purpose, kind in (("A", "request", "request"), ("B", "result", "result"), ("A", "acknowledge", "acknowledgement")):
            require(by_purpose[(role, purpose)][0]["result"] == {"receipt": receipts[kind]}, "Actual worker message receipt differs")
        require(by_purpose[("B", "ack-read")][0]["result"] == {"items": [receipts["acknowledgement"]]}, "Recipient did not read the exact acknowledgement")
        transports = [decoded(line) for line in _path(root, "message-transport.jsonl").read_bytes().splitlines()]
        _transports(transports, workers, receipts, manifest)
        require(_load(root, "cleanup.json") == {"temporary_root_absent": True, "run_id": manifest["run_id"]}, "Scoped native cleanup not observed")
        return {"verdict": "pass", "native_process_controls": True, "habitat": False, "provider": False}
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as error:
        return {"verdict": "fail", "reason": str(error), "native_process_controls": False, "habitat": False, "provider": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    result = audit(args.directory)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["verdict"] == "pass" else 1)


if __name__ == "__main__":
    main()
