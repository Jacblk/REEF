"""Independently inspect sealed H39/H40 archives without extracting or executing them.

Run from the repository root with --archive and its independently retained
--expected-sha256. Exit 0 means complete evidence, 1 means invalid evidence,
and 2 means intact evidence with explicitly reported acceptance gaps. Historical
H39/H40 packages intentionally produce 2; later repairs cannot rewrite history.
Only identifiers, counts, digests and evidence-relative paths enter the report.
Supplementary verification JSON is hash-checked but never used to prove a claim.
"""

import argparse
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
import io
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
import tarfile
import zipfile


MAX_MEMBER = 64 * 1024 * 1024
MAX_EXPANDED = 256 * 1024 * 1024
FORMATS = {"reef-g4-return-attempt-1-v1", "reef-g4-return-continuation-v2"}


class InvalidEvidence(ValueError):
    """A public diagnostic; never include private evidence content in its text."""


def require(condition, message):
    if not condition:
        raise InvalidEvidence(message)


def digest(raw):
    return sha256(raw).hexdigest()


def safe_name(name):
    require(isinstance(name, str) and name and "\\" not in name and ":" not in name,
            "Invalid archive-relative member name")
    parts = PurePosixPath(name).parts
    require(not name.startswith("/") and ".." not in parts and
            str(PurePosixPath(name)) == name.rstrip("/"), "Noncanonical archive member name")
    return name.rstrip("/")


def unpack(raw, kind):
    """Read regular members only; reject duplicates, links and oversized input."""
    result, total, seen = {}, 0, set()
    stream = io.BytesIO(raw)
    archive = zipfile.ZipFile(stream) if kind == "zip" else tarfile.open(fileobj=stream, mode="r:gz")
    with archive:
        for member in archive.infolist() if kind == "zip" else archive.getmembers():
            name = safe_name(member.filename if kind == "zip" else member.name)
            require(name not in seen, "Duplicate archive member")
            seen.add(name)
            if kind == "zip":
                mode = (member.external_attr >> 16) & 0o170000
                require(mode in (0, 0o100000, 0o040000), "Nonregular ZIP member")
                directory, size = member.is_dir(), member.file_size
            else:
                require(member.isfile() or member.isdir(), "Nonregular TAR member")
                directory, size = member.isdir(), member.size
            if directory:
                continue
            total += size
            require(0 <= size <= MAX_MEMBER and total <= MAX_EXPANDED, "Archive size limit exceeded")
            if kind == "zip":
                result[name] = archive.read(member)
            else:
                with archive.extractfile(member) as handle:
                    result[name] = handle.read(MAX_MEMBER + 1)
            require(len(result[name]) == size, "Archive member size differs")
    return result


def read(members, name):
    require(name in members, "Required evidence member is missing: " + name)
    return json.loads(members[name])


def lines(members, name):
    return [json.loads(row) for row in members.get(name, b"").splitlines() if row.strip()]


def check_manifest(members, entries, exempt=()):
    require(isinstance(entries, dict), "Manifest entries must be an object")
    require(set(members) == set(entries) | set(exempt), "Manifest inventory differs")
    for name, row in entries.items():
        safe_name(name)
        require(isinstance(row, dict) and row.get("bytes") == len(members[name]) and
                row.get("sha256") == digest(members[name]), "Manifest digest or size differs: " + name)
    return len(entries)


def only(rows, event):
    matches = [row for row in rows if row.get("event") == event]
    require(len(matches) == 1, "Expected one event: " + event)
    return matches[0]


def captured_heads(members):
    heads = []
    for folder in ("before", "after-rule", "after"):
        name = folder + "/head.json"
        if name not in members:
            continue
        head = read(members, name)
        require(head.get("principal") == "B" and head.get("generation") in (4, 5, 6),
                "Unexpected captured private head")
        edition = folder + ("/followup-" if head["generation"] == 4 else "/return-") + head["sha256"] + ".json"
        require(edition in members and digest(members[edition]) == head["sha256"],
                "Head does not reference the captured edition")
        require(read(members, edition)["receipt"]["generation"] == head["generation"],
                "Head and edition generations differ")
        heads.append({"evidence": name, "generation": head["generation"],
                      "head_file_sha256": digest(members[name]), "edition_sha256": head["sha256"]})
    return heads


def publication_chain(members):
    """Recompute the protected head bytes instead of trusting publication labels."""
    current = read(members, "before/head.json")
    current_bytes = members["before/head.json"]
    seen = set()
    for row in lines(members, "publications.jsonl"):
        request, receipt = row["request"], row["receipt"]
        require(row["before_head_sha256"] == digest(current_bytes), "Publication did not start at the prior head file")
        if request["operation"] not in seen:
            require(request["expected_generation"] == current["generation"] and
                    request["expected_head_sha256"] == current["sha256"], "Publication predecessor differs")
            edition = {"format": "reef-private-return-v1", "previous_generation": current["generation"],
                       "previous_head_sha256": current["sha256"], "receipt": receipt}
            encoded = (json.dumps(edition, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
            current = {**current, "generation": receipt["generation"], "sha256": digest(encoded)}
            current_bytes = (json.dumps(current, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
            seen.add(request["operation"])
        require(row["after_head_sha256"] == digest(current_bytes), "Publication head file digest is misattributed")
    if "after/head.json" in members:
        require(members["after/head.json"] == current_bytes, "Final captured head differs from publication chain")


def publications(members):
    grouped = defaultdict(list)
    for row in lines(members, "publications.jsonl"):
        grouped[row["request"]["operation"]].append(row)
    result = []
    for operation, rows in grouped.items():
        first = rows[0]
        request, receipt = first["request"], first["receipt"]
        require(request["op"] in ("submit-rule", "submit-defer") and receipt["operation"] == operation and
                receipt["generation"] == request["expected_generation"] + 1,
                "Publication operation or generation differs")
        require(all(row["request"] == request and row["receipt"] == receipt for row in rows),
                "An identical operation has conflicting requests or receipts")
        require(all(row["before_head_sha256"] == row["after_head_sha256"] == first["after_head_sha256"]
                    for row in rows[1:]), "A replay published a second head")
        edition = {"format": "reef-private-return-v1", "previous_generation": request["expected_generation"],
                   "previous_head_sha256": request["expected_head_sha256"], "receipt": receipt}
        encoded = (json.dumps(edition, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
        edition_sha = digest(encoded)
        captures = [name for name in members if name.endswith("/return-" + edition_sha + ".json")]
        require(all(members[name] == encoded for name in captures), "Captured publication encoding differs")
        states = [row for name in members if name.endswith("/exchange.jsonl")
                  for row in lines(members, name) if row.get("event") == "state" and
                  row.get("generation") == receipt["generation"]]
        require(all(row["head_sha256"] == edition_sha for row in states), "Guest-visible edition digest differs")
        queries = [row for row in lines(members, "private-workers.jsonl") if
                   row["request"] == {"op": "query", "operation": operation}]
        require(all(row["reply"] == {"status": "ready", "receipt": receipt} and row["returncode"] == 0
                    for row in queries), "Original-operation query returned a different receipt")
        result.append({"operation": operation, "scope": first["scope"],
                       "generation": receipt["generation"], "calls": len(rows),
                       "identical_retry_verified": len(rows) > 1, "head_file_sha256_from_publication": first["after_head_sha256"],
                       "edition_sha256_derived_from_receipt": edition_sha,
                       "edition_captured": bool(captures), "edition_observed_in_exchange": bool(states),
                       "original_operation_queries_verified": len(queries)})
    return result


def visit(members, folder):
    events = lines(members, folder + "/events.jsonl")
    exchange = lines(members, folder + "/exchange.jsonl")
    registered = only(events, "registered_b")
    launch = only(events, "requested_normal_b_unit")
    require(registered["kvm"] == {"enabled": True, "present": True} and
            "/dev/kvm" in registered["descriptors"].values() and
            any("kvm-vm" in value for value in registered["descriptors"].values()), "KVM evidence differs")
    uid = registered["credentials"]["Uid"].split()
    require(len(set(uid)) == 1 and int(uid[0]) > 0, "Guest launcher identity differs")
    serial = members[folder + "/guest-serial.raw"].decode("ascii").splitlines()
    serial = [row for row in serial if row.startswith("G4 ")]
    require(serial == [row["line"] for row in events if row["event"] == "from_guest"],
            "Serial bytes and recorded guest frames differ")
    exchange_guest = [row["line"] for row in exchange if row.get("from") == "guest"]
    require(all(frame in serial for frame in exchange_guest), "Exchange contains an unobserved guest request")
    requests = [row for row in serial if row.startswith("G4 REQ ")]
    require(requests and requests[0] == "G4 REQ OPEN", "Guest did not open by identity only")
    network = read(members, folder + "/network-scope.json")
    argv = network["qemu_argv"]
    require(argv.count("-nic") == 1 and argv[argv.index("-nic") + 1] == "none" and
            network["qemu_pid"] == registered["pid"], "Guest NIC or process binding differs")
    states = [row for row in exchange if row.get("event") == "state"]
    require(states, "Missing guest private-state readings")
    finish = folder + "/post-release.json"
    complete = finish in members
    if complete:
        post = read(members, finish)
        release = only(events, "released_original_b")
        require(release["pidfd_exit"] is True and release["state"]["MainPID"] == "0" and
                release["state"]["ExecMainStatus"] == "0" and
                release["state"]["InvocationID"] == post["invocation"] and
                post["qemu_pid"] == registered["pid"], "Original guest did not release normally")
        require("G4 DONE " + post["outcome"] + " " + post["boot"] in serial and
                "G4 POWEROFF " + post["boot"] in serial, "Missing normal guest release frames")
        management = read(members, "management-release-" + folder.split("-")[1] + ".json")
        require(management["properties"]["InvocationID"] == post["invocation"] and
                management["properties"]["Result"] == "success" and management["cgroup_present"] is False,
                "Management did not confirm the original guest release")
    recall = [row["line"].split() for row in exchange if row.get("from") == "driver" and
              row.get("line", "").startswith("RES DEFERRED ")]
    writes = sum(row.startswith(("G4 REQ SAVE", "G4 REQ REGISTER")) for row in requests)
    return {"evidence": folder, "pid": registered["pid"], "uid": int(uid[0]), "kvm_verified": True,
            "image_sha256": launch["image_sha256"], "serial_verified": True, "guest_nic": False,
            "generation_at_open": states[0]["generation"], "generation_last_observed": states[-1]["generation"],
            "normal_release_verified": complete, "save_or_register_requests": writes,
            "recall_receipt_has_reason": bool(recall) and all(len(row) > 5 for row in recall)}


def queue_and_windows(members):
    if "invitation.json" not in members:
        return {"status": "not_reached"}
    invitation = read(members, "invitation.json")
    require(invitation["first"] == invitation["retry"] and invitation["first"]["status"] == "queued" and
            invitation["c1"] == 0, "Invitation retry or commitment count differs")
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(members["inbox-after-invitation.sqlite"])
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Inbox integrity failed")
        rows = db.execute("SELECT operation,body,receipt,decision FROM delivery").fetchall()
    require(rows == [(invitation["operation"], invitation["body"], invitation["first"]["receipt"], "unanswered")],
            "Inbox does not contain the unique unanswered invitation")
    registrations = lines(members, "registrations.jsonl")
    require(len(registrations) == 2 and {row["row"]["purpose"] for row in registrations} == {"visit-2", "visit-3"} and
            all(row["monotonic_ns"] < invitation["monotonic_ns"] for row in registrations),
            "Windows were not both registered before the invitation")
    for index in (2, 3):
        registered = next(row["row"] for row in registrations if row["row"]["purpose"] == "visit-" + str(index))
        consumed = read(members, f"boot-{index}/consumed.json")["claim"]
        require(consumed["operation"] == registered["operation"] and
                registered["due_ns"] <= consumed["claim_ns"] < registered["expires_ns"],
                "Consumed opportunity is outside its registered window")
    replay = read(members, "opportunity-replay.json")
    require(replay["claims"] == {"visit-2": None, "visit-3": None}, "A consumed opportunity replayed")
    quiet = read(members, "quiet-observation.json")
    elapsed = quiet["finished"]["monotonic_ns"] - quiet["started"]["monotonic_ns"]
    require(elapsed >= 25_000_000_000 and quiet["started"]["monotonic_ns"] >= replay["monotonic_ns"],
            "Quiet interval was too short or preceded replay")
    watcher = read(members, "execution-watch.json")
    require(not any(quiet["started"]["monotonic_ns"] <= row["read"]["monotonic_ns"] <=
                    quiet["finished"]["monotonic_ns"] for row in watcher["events"]),
            "An execution was observed during the quiet interval")
    return {"status": "observed", "unanswered_rows": len(rows), "commitments": 0,
            "identical_delivery_retry": True, "registered_before_invitation": 2,
            "empty_replay_claims": 2, "quiet_elapsed_ns": elapsed,
            "retained_window_database_present": "windows.sqlite" in members}


def inspect_run(members):
    summary = read(members, "summary.json")
    publication_chain(members)
    result = {"run": summary["run"], "original_verdict": summary["verdict"],
              "started": summary["started"], "captured_heads": captured_heads(members),
              "publications": publications(members), "gaps": []}
    if summary["verdict"] != "pass":
        result["gaps"].append("Original stage ended incomplete; its verdict is not replaced by this inspection.")
    folders = sorted({name.split("/")[0] for name in members if re.fullmatch(r"boot-\d+/events.jsonl", name)})
    result["visits"] = [visit(members, folder) for folder in folders]
    result["generation_sequence"] = [result["captured_heads"][0]["generation"]] + [
        max([row["generation_last_observed"]] + [p["generation"] for p in result["publications"]
                                                if p["scope"] == row["evidence"]])
        for row in result["visits"]]
    images = {row["image_sha256"] for row in result["visits"]}
    require(len(images) == 1, "The normal guest image changed between visits")
    watcher = read(members, "execution-watch.json")
    controls = [row for row in watcher["events"] if row["phase"] in ("before-control", "after-control")]
    require({row["pid"] for row in controls} == {row["pid"] for row in watcher["controls"]},
            "Execution observer control PIDs differ")
    observed = [row for row in watcher["events"] if row["phase"] not in ("before-control", "after-control")]
    require([row["pid"] for row in observed] == [row["pid"] for row in result["visits"]],
            "Independent observer saw a different set of executions")
    result["observed_execution_count"] = len(observed)
    result["queue_and_windows"] = queue_and_windows(members)
    required = ("after/head.json", "after/storage.json", "windows.sqlite", "privacy.json", "sources-after.json")
    result["missing_final_evidence"] = [name for name in required if name not in members]
    if result["missing_final_evidence"]:
        result["gaps"].append("Final collection is incomplete; later summary JSON cannot supply absent original files.")
    third = next((row for row in result["visits"] if row["evidence"] == "boot-3"), None)
    result["guest_reason_verification"] = "not_established"
    if third:
        require(third["generation_at_open"] == third["generation_last_observed"] == 6 and
                third["save_or_register_requests"] == 0, "Third visit changed private state or registered a window")
        result["gaps"].append("Historical guest recall did not verify the saved reason; host-side receipt equality is insufficient.")
    else:
        result["gaps"].append("The third visit was not reached.")
    result["status"] = "partial" if result["gaps"] else "pass"
    return result


def verify_archive(raw, expected_sha256):
    """Return a sanitized deterministic report; raise on mismatched evidence."""
    require(re.fullmatch(r"[0-9a-f]{64}", expected_sha256 or "") is not None,
            "An independently retained SHA-256 is required")
    require(digest(raw) == expected_sha256, "Outer archive SHA-256 differs from the expected value")
    members = unpack(raw, "zip")
    manifest = read(members, "archive-manifest.json")
    require(manifest.get("format") in FORMATS, "Unsupported historical archive format")
    count = check_manifest(members, manifest["members"], ("archive-manifest.json",))
    nested_names = {name for name in members if name.endswith((".zip", ".tar.gz"))}
    require(nested_names == set(manifest["nested_members"]), "Nested archive inventory differs")
    runs, nested = [], []
    for name in sorted(nested_names):
        contents = unpack(members[name], "zip" if name.endswith(".zip") else "tar")
        n = check_manifest(contents, manifest["nested_members"][name])
        item = {"evidence": name, "members_verified": n}
        if name.endswith(".zip"):
            live = read(contents, "evidence-manifest.json")
            require(live.get("algorithm") == "SHA-256", "Unexpected live manifest algorithm")
            item["live_manifest_records_verified"] = check_manifest(contents, live["files"], ("evidence-manifest.json",))
            runs.append({"evidence": name, **inspect_run(contents)})
        nested.append(item)
    return {"format": "reef-return-offline-verification-v1", "archive_sha256": digest(raw),
            "archive_bytes": len(raw), "manifest_sha256": digest(members["archive-manifest.json"]),
            "integrity": "pass", "outer_records_verified": count, "nested": nested,
            "nested_records_verified": sum(row["members_verified"] for row in nested),
            "runs": runs, "status": "partial" if not runs or any(run["status"] == "partial" for run in runs) else "pass",
            "limits": ["No VM was started, no archive code was executed, and no evidence was extracted or modified.",
                       "Supplementary verification JSON is checked for integrity only, not treated as independent proof.",
                       "This inspection does not establish full historical privacy, zero model requests, or missing final ledger contents."]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--expected-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        result = verify_archive(args.archive.read_bytes(), args.expected_sha256)
    except (InvalidEvidence, OSError, ValueError, KeyError, TypeError, IndexError, zipfile.BadZipFile,
            tarfile.TarError, sqlite3.DatabaseError) as error:
        # Low-level exception strings can contain private paths or data.
        message = str(error) if isinstance(error, InvalidEvidence) else "Malformed or unreadable evidence: " + type(error).__name__
        print(json.dumps({"status": "fail", "error": message}, indent=2))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
