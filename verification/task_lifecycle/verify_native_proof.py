"""Independently audit frozen native evidence using only the Python standard library.

No project module is imported. This program reads an already transferred archive;
it never connects to Reef or executes archived source. It is a post-capture
auditor and is not part of the source executed on Reef for the recorded run.
"""

import argparse
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import tarfile
import tempfile
import zipfile
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "verification.task_lifecycle"


try:
    from .source_layout import validate_source_members
except ImportError:
    from source_layout import validate_source_members


SUITES = {
    "capability-kernel": ["discover", "-s", "tests/capabilities", "-t", ".", "-v"],
    "task-auditors": ["discover", "-s", "tests/verification/task_lifecycle", "-t", ".", "-v"],
    "capabilities": ["discover", "-s", "tests/experiments/task_lifecycle", "-t", ".", "-v"],
    "revision-store": ["discover", "-s", "tests/experiments/legacy/g4_cognition", "-p", "test_revision_store.py", "-v"],
    "revision-coordinator": ["discover", "-s", "tests/experiments/legacy/g4_cognition", "-p", "test_rule_revision_stage.py", "-v"],
    "revision-guest": ["discover", "-s", "tests/experiments/legacy/g4_cognition", "-p", "test_rule_revision_guest.py", "-v"],
    "persistent-entry": ["discover", "-s", "tests/experiments/legacy/g4_cognition", "-p", "test_persistent_store.py", "-v"],
    "legacy-windows": ["discover", "-s", "tests/experiments/legacy/g4_private_window", "-p", "test_service.py", "-v"],
}
NATIVE_TESTS = {
    "revision-store": [
        "test_native_identity_entry_recovers_revision_and_original_receipts",
        "test_native_foreign_account_cannot_read_write_or_pause",
        "test_native_uncertainty_marker_survives_fresh_worker_and_evidence_restore",
    ],
    "persistent-entry": ["test_install_once_and_hold_across_actual_unprivileged_processes"],
}
CHECKS = {
    "scratch_initial_generation_6", "current_policy_denies_revision", "scratch_revision_published",
    "exact_retry_preserves_head", "fresh_session_finds_receipt", "historical_read_preserves_current_head",
    "conflicting_retry_rejected", "one_new_edition_preserves_history", "committed_reply_loss_is_unknown",
    "lost_reply_lookup_recovers_generation_7", "missing_evidence_pauses", "restored_evidence_remains_paused",
    "paused_write_keeps_generation_6", "wakeup_registered_without_launch", "wakeup_original_query",
    "wakeup_conflict_rejected", "expiry_query_does_not_claim_or_write", "enrolled_identity_only_generation_7",
    "enrolled_original_receipt", "enrolled_historical_rule", "enrolled_tree_unchanged",
    "installed_entry_unchanged", "outer_boot_unchanged",
} | {role + suffix for role in ("a", "core") for suffix in (
    "_identity_cannot_read", "_identity_cannot_publish", "_cannot_open_private_files", "_denial_preserves_scratch")}
WINDOW_FIELDS = ("operation", "state", "stored_state", "unit", "issued_ns", "due_ns", "expires_ns",
                 "issued_guest", "delay_seconds", "width_seconds", "purpose")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def decode(raw):
    return json.loads(raw)


def safe_name(name):
    path = PurePosixPath(name)
    require(isinstance(name, str) and name and not path.is_absolute() and ".." not in path.parts
            and "\\" not in name and str(path) == name and not name.endswith("/"), "Unsafe archive path")


def zip_members(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as package:
        infos = package.infolist()
        require(len(infos) == len({item.filename for item in infos}), "Duplicate ZIP member")
        require(len(infos) <= 2000 and sum(item.file_size for item in infos) <= 128 << 20, "ZIP exceeds audit limits")
        result = {}
        for item in infos:
            safe_name(item.filename)
            require(not item.is_dir() and not item.flag_bits & 1
                    and not stat.S_ISLNK(item.external_attr >> 16), "Unsupported ZIP member")
            result[item.filename] = package.read(item)
        return result


def assert_records(members, records, extra=()):
    require(type(records) is list, "Manifest records must be a list")
    names = [row["path"] for row in records]
    require(len(names) == len(set(names)) and set(members) == set(names) | set(extra), "ZIP manifest membership differs")
    for row in records:
        safe_name(row["path"])
        raw = members[row["path"]]
        require(type(row["bytes"]) is int and len(raw) == row["bytes"] and digest(raw) == row["sha256"],
                "ZIP manifest bytes differ: " + row["path"])


def source_members(raw, manifest, *, layout_manifest):
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as package:
        infos = package.getmembers()
        require(len(infos) == len(manifest) and {item.name for item in infos} == set(manifest), "Source membership differs")
        result = {}
        for item in infos:
            safe_name(item.name)
            require(item.isfile() and item.size == manifest[item.name]["bytes"], "Invalid source member")
            data = package.extractfile(item).read()
            require(digest(data) == manifest[item.name]["sha256"], "Source hash differs: " + item.name)
            result[item.name] = data
        validate_source_members(layout_manifest, manifest, result)
        return result


def qemu_identities(rows):
    return sorted((row["pid"], row["exe"], row["stat"].rsplit(")", 1)[1].split()[19]) for row in rows)


def audit(archive, operator_directory):
    archive, operator_directory = Path(archive), Path(operator_directory)
    raw = archive.read_bytes()
    transfer = decode((operator_directory / "transfer-result.json").read_bytes())
    frozen = decode((operator_directory / "freeze-summary.json").read_bytes())
    require(transfer["status"] == "pass" and len(raw) == transfer["bytes"]
            and digest(raw) == transfer["sha256"], "Transferred ZIP length/hash differs")
    files = zip_members(raw)
    manifest = decode(files["archive-manifest.json"])
    require(manifest.get("source_layout") == "reef-source-layout-v2",
            "Unsupported source layout; reproduce historical evidence with design at 3f675ba3b66ee49dee3c00269505ad67c2400ca8")
    require(manifest["format"] == "reef-capability-proof-v1", "Wrong evidence format")
    assert_records(files, manifest["files"], ("archive-manifest.json",))
    require(digest(files["source.tar.gz"]) == frozen["source_sha256"], "Frozen source archive differs")
    require(digest(files["operator.py"]) == frozen["operator_sha256"], "Frozen operator differs")
    require(files["source-manifest.json"] == (operator_directory / "source-manifest.json").read_bytes(), "Local/frozen manifests differ")
    source_manifest = decode(files["source-manifest.json"])
    source = source_members(files["source.tar.gz"], source_manifest, layout_manifest=manifest)
    require(len(source) == frozen["source_files"], "Frozen source count differs")
    require(decode(files["source-verification-before.json"]) == source_manifest, "Runtime source verification differs")
    config = decode(files["operator-config.json"])
    require(files["operator-config.json"] == (operator_directory / "operator-config.json").read_bytes(), "Operator authorization binding differs")
    operator = decode(files["operator-summary.json"])
    native = decode(files["native/summary.json"])
    binding = decode(files["native-binding.json"])
    require(binding == decode(files["native/binding.json"]), "Native binding changed")
    require(operator["run"] == native["run"] == binding["run"] == config["run"] == frozen["run"], "Run identity differs")
    require(operator["status"] == native["status"] == "pass" and operator["native"] == native,
            "Operator/native result is not a matching pass")
    require(operator["source_unchanged"] is True and operator["enrolled_and_entry_unchanged"] is True,
            "Operator did not establish unchanged state/source")
    require(not any(name.endswith(("exception.txt", "failure.json", "finalization-failure.json")) for name in files),
            "Successful archive contains failure records")
    before, after = decode(files["before.json"]), decode(files["after.json"])
    require(before == after, "Enrolled or installed-entry inventory changed")
    require(decode(files["native/enrolled-before.json"]) == decode(files["native/enrolled-after.json"]), "Native enrolled inventory changed")
    require(decode(files["native/entry-before.json"]) == decode(files["native/entry-after.json"]), "Native entry inventory changed")
    require(before["B"]["head.json"]["sha256"] == binding["expected_enrolled_head_sha256"] == config["expected_enrolled_head_sha256"],
            "Enrolled head anchor differs")
    require(binding["expected_enrolled_generation"] == 7 and binding["expected_revision_operation"] == config["expected_revision_operation"],
            "Enrolled revision anchor differs")
    require({name: row["sha256"] for name, row in before["entry"].items() if name != "."} == binding["entry_hashes"],
            "Installed entry binding differs")
    preflight = decode(files["preflight.json"])
    require(preflight["operator"] == [0, 0, 0] and preflight["reef_boot"] == binding["reef_boot"]
            and all(preflight[key] == config[key] for key in ("hostname", "bios_uuid", "host_key")), "Preflight machine identity differs")
    for label, (uid, gid) in config["ids"].items():
        user = preflight["users"][label]
        require((user["uid"], user["gid"]) == (uid, gid) and user["name"] == config["accounts"][label], "Preflight role differs")
        prefix = label.lower()
        require((binding[prefix + "_uid"], binding[prefix + "_gid"]) == (uid, gid), "Native role binding differs")

    rows = operator["suites"]
    require(len(rows) == len(SUITES) and {row["name"] for row in rows} == set(SUITES), "Missing or duplicate test suite")
    totals = {}
    for row in rows:
        name = row["name"]
        command = decode(files[name + ".command.json"])
        require(command["argv"] == ["/usr/bin/python3", "-B", "-m", "unittest", *SUITES[name]], "Unexpected suite command")
        require(command.get("exit") == row["exit"] == 0 and not command.get("timed_out") and row["skipped"] == 0, "Suite failed or skipped")
        log = (files[name + ".stdout"] + files[name + ".stderr"]).decode("utf-8")
        footers = re.findall(r"^Ran (\d+) tests? in .+$", log, re.MULTILINE)
        require(len(footers) == 1 and int(footers[0]) == row["tests"] > 0 and re.search(r"\nOK\s*$", log), "Raw unittest footer differs")
        require(not re.search(r"\.\.\. skipped|^FAILED|expected failures=|unexpected successes=", log, re.MULTILINE), "Raw tests include nonpassing results")
        for test in NATIVE_TESTS.get(name, ()):
            require(re.search(r"^" + re.escape(test) + r" \([^\n]+\) \.\.\. ok$", log, re.MULTILINE), "Missing actual native test pass: " + test)
        totals[name] = row["tests"]
    require(sum(totals.values()) == operator["tests"], "Reported test total differs")
    native_command = decode(files["native-acceptance.command.json"])
    require(native_command.get("exit") == 0 and not native_command.get("timed_out"), "Native acceptance process failed")
    console = decode(files["native-acceptance.stdout"])
    require(console["status"] == "pass" and console["check_count"] == console["passed_checks"] == native["check_count"], "Native stdout differs")
    checks = native["checks"]
    require(len(checks) == len(CHECKS) and {row["name"] for row in checks} == CHECKS
            and all(row["pass"] is True for row in checks) and native["passed_checks"] == len(checks), "Native check list is incomplete")

    event_files = sorted(name for name in files if name.startswith("native/events/") and name.endswith(".json"))
    require(len(event_files) == native["event_count"], "Event count differs")
    events = []
    by_kind = {}
    for ordinal, name in enumerate(event_files, 1):
        match = re.fullmatch(r"native/events/(\d{4})-([a-z-]+)\.json", name)
        require(match is not None and int(match[1]) == ordinal, "Event numbering differs")
        event = decode(files[name])
        events.append((match[2], event))
        by_kind.setdefault(match[2], []).append(event)
    def one(kind):
        values = by_kind.get(kind, [])
        require(len(values) == 1, "Expected one event: " + kind)
        return values[0]

    workers = by_kind["worker"]
    identities = {(binding[p + "_uid"], binding[p + "_gid"]) for p in ("b", "a", "core")}
    enrolled_workers, foreign_workers, authorizations = [], [], {}
    for worker in workers:
        require(worker.get("returncode") == 0 and not worker.get("timed_out"), "Worker did not exit normally")
        lines = worker["stdout"].splitlines()
        require(len(lines) == 2 and lines[0].startswith("REEF_ID "), "Worker raw identity/reply missing")
        identity, reply = decode(lines[0][8:]), decode(lines[1])
        require(identity == worker["observed_identity"] and reply == worker["reply"], "Worker parsed data differs from raw output")
        pair = (identity["uid"], identity["gid"])
        require(pair in identities and pair == (worker["requested_uid"], worker["requested_gid"])
                and identity["groups"] == [] and type(identity["pid"]) is int and identity["pid"] > 0,
                "Worker ran under wrong identity/groups")
        argv, request = worker["argv"], worker["request"]
        require(argv[:4] == ["/usr/bin/python3", "-I", "-B", "-c"] and len(argv) in (7, 8) and argv[6] == "private", "Unexpected worker invocation")
        if argv[5] == binding["registry"] + "/entry/persistent_store.py":
            require(len(argv) == 7 and pair == (binding["b_uid"], binding["b_gid"])
                    and request["op"] in ("open", "query"), "An enrolled worker requested a mutation or wrong role")
            enrolled_workers.append(worker)
        else:
            program = PurePosixPath(argv[5])
            require(len(argv) == 8 and program.parent.name == "entry" and program.name == "persistent_store.py"
                    and program.parent.parent.parent == PurePosixPath("/var/tmp")
                    and program.parent.parent.name.startswith("reef-cap-native-")
                    and PurePosixPath(argv[7]) == program.parent.parent / "B", "Worker escaped its scratch role")
        if pair != (binding["b_uid"], binding["b_gid"]):
            require(reply == {"status": "unknown", "writes_paused": True}
                    and reply["writes_paused"] is True, "Foreign role received private content")
            foreign_workers.append(worker)
        if request.get("op") == "submit-revision":
            require(reply == {"status": "authorized", "request": request} and len(argv) == 8, "Publication lacks exact scratch authorization")
            authorizations[request["operation"]] = request
    require(len(enrolled_workers) >= 4 and len(foreign_workers) == 4, "Missing actual-role/enrolled worker observations")
    for label in ("a", "core"):
        require(sum(w["requested_uid"] == binding[label + "_uid"] for w in foreign_workers) == 2, "Missing foreign role queries")
    permissions = by_kind["permissions"]
    require(len(permissions) == 2 and {row["role"] for row in permissions} == {"a", "core"}, "Missing permission observations")
    for row in permissions:
        observed = decode(row["stdout"])
        label = row["role"]
        require(row["returncode"] == 0 and observed["uid"] == binding[label + "_uid"]
                and observed["gid"] == binding[label + "_gid"] and observed["groups"] == []
                and len(observed["results"]) == 6 and all(item["allowed"] is False and item["errno"] in (1, 13)
                                                        for item in observed["results"]), "Foreign filesystem access was not denied")

    scratch, heads = {}, {}
    for name in ("normal", "loss", "pause"):
        contents = zip_members(files["native/scratch-" + name + ".zip"])
        inventory = decode(files["native/scratch-" + name + "-inventory.json"])
        recorded = {key: value for key, value in inventory.items() if value["kind"] == "file"}
        require(set(contents) == set(recorded), "Scratch ZIP membership differs")
        for path, row in recorded.items():
            require(len(contents[path]) == row["size"] and digest(contents[path]) == row["sha256"], "Scratch artifact differs")
            if path.startswith("entry/"):
                require(digest(contents[path]) == binding["entry_hashes"][path.split("/", 1)[1]], "Scratch entry source differs")
        scratch[name] = contents
        head = heads[name] = decode(contents["B/head.json"])
        require(head["uid"] == binding["b_uid"] and head["principal"] == "B", "Scratch principal differs")
        for path, data in contents.items():
            if "/editions/" in path:
                require(PurePosixPath(path).stem == digest(data), "Scratch immutable edition digest differs")
    require(heads["normal"]["generation"] == heads["loss"]["generation"] == 7
            and heads["pause"]["generation"] == 6
            and "B/private/return-paused.json" in scratch["pause"], "Scratch final generations/pause differ")
    final_receipts = {name: decode(scratch[name]["B/return/editions/" + heads[name]["sha256"] + ".json"])["receipt"]
                      for name in ("normal", "loss")}
    publishers = by_kind["publisher"]
    require(len(publishers) == 3 and len({row["request"]["operation"] for row in publishers}) == 2, "Unexpected publisher attempts")
    for row in publishers:
        request = row["request"]
        require(row["euid"] == 0 and request == authorizations[request["operation"]], "Publisher authorization differs")
        matches = [name for name, receipt in final_receipts.items() if row["receipt"] == receipt]
        require(len(matches) == 1 and row["head_file_sha256"] == digest(scratch[matches[0]]["B/head.json"]), "Publisher lacks matching isolated artifact")
        require(row["receipt"]["operation"] != binding["expected_revision_operation"], "Publisher reused the enrolled operation")
    require(one("revision")["status"] == "known" and one("revision") == one("revision-retry")
            and one("revision")["result"] == {"receipt": final_receipts["normal"]}, "Original revision/retry evidence differs")
    require(one("lost-reply")["status"] == "unknown" and one("lost-reply-lookup")["status"] == "known"
            and one("lost-reply-lookup")["result"] == {"receipt": final_receipts["loss"]}, "Lost reply was not recovered by original query")
    require(one("conflict")["status"] == one("policy-rejection")["status"] == "rejected"
            and one("paused-write")["status"] == "unknown", "Negative controls differ")
    enrolled_receipt = one("enrolled-lookup")
    require(enrolled_receipt["status"] == "known" and enrolled_receipt["result"]["receipt"]["operation"] == binding["expected_revision_operation"]
            and enrolled_receipt["result"]["receipt"]["generation"] == 7, "Enrolled original receipt differs")

    saved, queried, expired = one("window-register"), one("window-query"), one("window-expired")
    require(saved["status"] == queried["status"] == expired["status"] == "known" and saved["result"] == queried["result"], "Original window query differs")
    require(one("window-conflict")["status"] == "rejected", "Conflicting window terms were admitted")
    require({name for name in files if name.startswith("native/wakeup/")} == {"native/wakeup/windows.sqlite"}, "Unexpected wake-up sidecar")
    with tempfile.TemporaryDirectory(prefix="reef-native-audit-") as directory:
        path = Path(directory) / "windows.sqlite"
        path.write_bytes(files["native/wakeup/windows.sqlite"])
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.row_factory = sqlite3.Row
            require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Wake-up SQLite integrity failed")
            require([tuple(row) for row in db.execute("SELECT run_id,reef_boot FROM scope")] == [(binding["run"], binding["reef_boot"])], "Wake-up durable scope differs")
            windows = [dict(row) for row in db.execute("SELECT * FROM windows")]
    require(len(windows) == 1, "Wake-up ledger does not contain exactly one opportunity")
    window = windows[0]
    require(window["state"] == "pending" and all(window[key] is None for key in (
        "claim_ns", "completed_ns", "invocation", "completed_guest", "revoked_ns")), "Opportunity was claimed, completed, or revoked")
    pending = {key: (window["state"] if key == "stored_state" else window[key]) for key in WINDOW_FIELDS}
    require(saved["result"] == pending and expired["result"] == {**pending, "state": "expired"}, "Window result does not match durable fields")
    require(window["delay_seconds"] == window["width_seconds"] == 5 and window["purpose"] == "visit-3"
            and window["due_ns"] - window["issued_ns"] == 5_000_000_000
            and window["expires_ns"] - window["due_ns"] == 5_000_000_000, "Window lifetime differs")
    window_events = by_kind["window-event"]
    require(len(window_events) == 1 and window_events[0]["event"] == "registered_opportunity", "Unexpected wake-up event")
    qemu_unchanged = qemu_identities(preflight["processes"]) == qemu_identities(decode(files["processes-after.json"])["processes"])
    require(qemu_unchanged, "Observed QEMU identities changed")
    return {"status": "pass", "archive_sha256": digest(raw), "archive_bytes": len(raw),
            "manifest_records": len(manifest["files"]), "source_members": len(source),
            "suite_tests": totals, "tests_passed": sum(totals.values()), "tests_skipped": 0,
            "native_checks": len(checks), "worker_observations": len(workers),
            "foreign_unknown_workers": len(foreign_workers), "enrolled_query_workers": len(enrolled_workers),
            "publisher_attempts": len(publishers), "isolated_revision_operations": 2,
            "enrolled_and_entry_unchanged": True, "durable_windows": 1,
            "window_stored_state": "pending", "window_claims": 0, "expired_view_verified": True,
            "qemu_snapshot_identities_unchanged": qemu_unchanged,
            "limitations": ["Process snapshots do not exclude transient activity between observations.",
                            "Publisher events are matched to isolated artifacts; their original records omit a role path.",
                            "No archived source or project verifier was executed by this audit."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--operator-directory", type=Path, required=True,
                        help="Directory containing the frozen manifests and transfer result")
    parser.add_argument("--archive", type=Path,
                        help="Evidence ZIP; defaults to OPERATOR_DIRECTORY/native-operator-proof.zip")
    parser.add_argument("--out", type=Path,
                        help="Optional new JSON report path; stdout is always emitted")
    args = parser.parse_args()
    archive = args.archive or args.operator_directory / "native-operator-proof.zip"
    try:
        result = audit(archive, args.operator_directory)
    except Exception as error:
        result = {"status": "fail", "error_type": type(error).__name__, "reason": str(error)}
    if args.out is not None:
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2, sort_keys=True)
            stream.write("\n")
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
