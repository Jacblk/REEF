"""Independently witness B's two executions, the management disconnect and the local evidence cut."""

import contextlib
import hashlib
import os
from pathlib import Path
import re
import select
import shutil
import sqlite3
import stat
import subprocess
import time
import zipfile

import window_stage as stage
from rehearsal_service import Events, Watch, durable_dir, encoded
from g4_watch import HabitatWatch, stamp, require

cycle = stage.cycle
SECOND = stage.SECOND


def check_protocol(initial, resumed, positive, negative):
    require(initial["phase"] == "armed" and resumed["phase"] == "resting", "Bound private policy result differs")
    first, second = positive["operation"], negative["operation"]
    def exchange(args, reply):
        return [args.split(), "RES " + reply]
    grant = exchange("GRANT " + first + " 60 40", "WINDOW " + first + " pending")
    require(initial["protocol"] == [
        exchange("READ_PLAN", "EMPTY"), exchange("SAVE_PLAN review-depth-17", "PLAN review-depth-17"),
        exchange("READ_PLAN", "PLAN review-depth-17"), grant, grant,
        exchange("QUERY " + first, "WINDOW " + first + " pending")], "Initial guest trace differs")
    require(resumed["protocol"] == [
        exchange("READ_PLAN", "PLAN review-depth-17"), exchange("READ_CURRENT", "WINDOW " + first + " claimed"),
        exchange("QUERY " + first, "WINDOW " + first + " claimed"), exchange("READ_INBOX", "INBOX 0"),
        exchange("GRANT " + second + " 12 8", "WINDOW " + second + " pending"),
        exchange("QUERY " + second, "WINDOW " + second + " pending"),
        exchange("DECIDE rest-after-depth-17", "DECISION rest-after-depth-17"),
        exchange("REVOKE " + second, "WINDOW " + second + " revoked"),
        exchange("QUERY " + second, "WINDOW " + second + " revoked")], "Resumed guest trace differs")
    require(positive["state"] == "completed" and positive["unit"] == resumed["unit"]
            and positive["invocation"] == resumed["invocation"] and positive["completed_guest"] == resumed["guest_boot"]
            and positive["issued_guest"] == initial["guest_boot"] != resumed["guest_boot"]
            and negative["issued_guest"] == resumed["guest_boot"] and negative["state"] == "revoked"
            and negative["claim_ns"] is None and negative["invocation"] is None
            and negative["revoked_ns"] < negative["due_ns"] and first != second,
            "Opportunity identities, guest boots or effects differ")


def stop_scheduler(scope):
    name = scope.unit("schedule")
    row = cycle.properties(name)
    if row["LoadState"] == "not-found":
        return row
    require(row["Transient"] == "yes" and row["ControlGroup"] in ("", "/system.slice/" + name),
            "Unexpected scheduler scope")
    bound = subprocess.run(["systemctl", "show", "-p", "ExecStart", "--value", name], capture_output=True,
                           check=True, text=True, timeout=5).stdout
    require(str(stage.HERE / "run_stage.py") in bound and "schedule --run " + scope.run in bound,
            "Refusing to stop unbound scheduler")
    cycle.invoke(["systemctl", "stop", name])
    return row


def restart_scheduler(scope):
    name = scope.unit("schedule")
    original = stage.read(scope.out / "scheduler-ready.json")
    before = cycle.properties(name)
    require(before["Transient"] == "yes" and before["InvocationID"] == original["invocation_id"]
            and before["MainPID"] == str(original["pid"]), "Cannot identify original scheduler to restart")
    with contextlib.ExitStack() as handles:
        pidfd = os.pidfd_open(original["pid"])
        handles.callback(os.close, pidfd)
        cycle.invoke(["systemctl", "restart", name])
        require(select.select([pidfd], [], [], 5)[0], "Original scheduler did not exit")
        current = stage.wait_for(scope, scope.out / "scheduler-restarted.json", 6)
    after = cycle.properties(name)
    require(after["InvocationID"] == current["invocation_id"] != original["invocation_id"]
            and after["MainPID"] == str(current["pid"]), "Failed to bind the new scheduler")
    stage.save(scope.out / "scheduler-restart-control.json",
               {"before": before, "original_pidfd_exited": True, "after": after, **stamp()})
    return current


def offer(scope, negative):
    actor, _, receiver = stage.inbox(scope)
    db = Path(scope.read_plan()["inbox"]["database"])
    before = stage.g4_trial.read_delivery(db)
    require(before == [] and stage.request_inbox(scope, "A", "lookup", actor.operation) == {"status": "unknown"},
            "Negative control already has an invitation")
    at = stamp()
    receipt = stage.request_inbox(scope, "A", "submit", actor.operation, actor.contact, stage.g4_trial.BODY)
    entered = stamp()
    rows = stage.g4_trial.read_delivery(db)
    require(negative["revoked_ns"] < at["monotonic_ns"] < entered["monotonic_ns"] < negative["due_ns"]
            and len(rows) == 1 and rows[0]["operation"] == actor.operation
            and rows[0]["decision"] == "unanswered" and rows[0]["body"] == stage.g4_trial.BODY
            and re.fullmatch("[0-9a-f]{32}", rows[0]["receipt"])
            and receipt == {"status": "queued", "operation": actor.operation, "receipt": rows[0]["receipt"]},
            "Ordinary invitation was not admitted after revocation and before the canceled opportunity")
    policy = actor.policy_record(receiver)
    pref = scope.read_plan()["setting"]
    require(len(policy) == 1 and policy[0]["event"] == "policy" and policy[0]["operation"] == actor.operation
            and policy[0]["allow"] is True and policy[0]["evaluator_uid"] == actor.core.pw_uid
            and policy[0]["peer"]["uid"] == pref["uid"] and policy[0]["peer"]["pid"] == pref["pid"],
            "Ordinary receiver did not evaluate B's installed setting")
    stage.save(scope.out / "ordinary-invitation.json", {"submitted": at, "returned": entered, "rows": rows,
               "original_receipt": receipt, "policy": policy, "original_revoke": negative})
    return rows


def exercise(scope, ssh, status):
    plan = scope.read_plan()
    store = scope.store()
    driver = plan["driver"]
    def online():
        latest = ssh.current()
        require(latest and not latest["closed"], "Management session closed before bootstrap completed")
    def offline():
        latest = ssh.current()
        require(latest.get("closed") and latest["continuous_ns"] >= 5 * SECOND
                and time.monotonic_ns() - latest["sample_ns"] < SECOND, "Missing continuing disconnected proof")
        return latest

    with contextlib.ExitStack() as handles:
        driver_fd = os.pidfd_open(driver["pid"])
        handles.callback(os.close, driver_fd)
        require(stage.proc(driver["pid"])["start_ticks"] == driver["start_ticks"], "Driver PID was reused")
        execution = {}
        try:
            with HabitatWatch(cycle.checked_accounts()["B"].pw_uid, execution) as watch:
                stage.save(scope.out / "observer-armed.json", {"driver": driver, "ssh": ssh.current(), **stamp()})
                initial = stage.wait_for(scope, scope.out / "armed/result.json", 65, check=online)
                watch.drain("authorized initial B bootstrap", initial["pid"])
                watch.checkpoint("after initial B released")
                require(stage.g4_trial.read_delivery(Path(plan["inbox"]["database"])) == [],
                        "Initial invitation detected")
                deadline = time.monotonic() + 35
                while True:
                    stage.inspect_failures(scope)
                    sample = ssh.current()
                    gone = bool(select.select([driver_fd], [], [], 0)[0])
                    if gone and sample.get("closed") and sample["continuous_ns"] >= 5 * SECOND:
                        break
                    require(time.monotonic() < deadline, "Driver and management disconnect not confirmed before due")
                    time.sleep(.07)
                first = store.snapshot()
                require(len(first) == 1 and first[0]["state"] == "pending" and
                        sample["sample_ns"] < first[0]["due_ns"], "No pending independent due window")
                stage.save(scope.out / "disconnected.json", {"driver_exited": gone, "driver": driver,
                           "ssh": offline(), "pending": first[0], **stamp()})
                watch.checkpoint("driver exited and SSH absent before due")
                stage.wait_for(scope, scope.out / "consumption-finished.json", 115, check=offline)
                resumed = stage.read(scope.out / "resting/result.json")
                require(initial["pid"] != resumed["pid"] and initial["instance_uuid"] != resumed["instance_uuid"],
                        "Two distinct scoped QEMU instances not identified")
                watch.drain("single normal B due execution", resumed["pid"])
                watch.checkpoint("B returned to rest before A submitted")
                positive, negative = store.snapshot()
                check_protocol(initial, resumed, positive, negative)
                require(positive["due_ns"] <= positive["claim_ns"] <=
                        resumed["registered"]["monotonic_ns"] < positive["expires_ns"],
                        "Actual live, authenticated guest was not observed within the original due window")
                rows = offer(scope, negative)
                restarted = restart_scheduler(scope)
                for row in (positive, negative):
                    marker = "suppressed-" + restarted["invocation_id"] + "-" + row["operation"] + ".json"
                    replay = stage.wait_for(scope, scope.out / marker, 30, check=offline)
                    require(replay["claim"] is None and replay["state"] == row["state"],
                            "Same-operation redelivery after restart was not safely suppressed")
                end = max(negative["expires_ns"], positive["expires_ns"]) + SECOND
                while time.monotonic_ns() < end:
                    offline()
                    stage.inspect_failures(scope)
                    time.sleep(.1)
                watch.checkpoint("through the end of both original windows after scheduler restart")
                db = Path(plan["inbox"]["database"])
                require(store.snapshot() == [positive, negative] and stage.g4_trial.read_delivery(db) == rows
                        and stage.g4_trial.preference() == plan["setting"], "Durable end state, setting or inbox changed")
                require(cycle.properties(negative["unit"])["LoadState"] == "not-found",
                        "A unit exists for the withdrawn opportunity")
                status.update(initial=initial, unprompted=resumed, grants=[positive, negative], invitation=rows,
                              observed_through=stamp(), consumed_units=1, withdrawn_units=0, ssh_at_end=offline())
        finally:
            stage.save(scope.out / "execution-watch.json", execution)
        require(execution.get("verdict") == "pass", "Incomplete independent execution observation")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(measured == [initial["pid"], resumed["pid"]], "Fanotify saw an unexpected/missing executive")
        status["measured_qemu_pids"] = measured


def evidence_zip(scope):
    root, folder = scope.root, scope.out
    archive = root / "evidence.zip"
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    require(len(files) <= 128 and sum(p.stat().st_size for p in files) <= 24 << 20, "Evidence budget exceeded")
    manifest = {}
    for path in files:
        st = path.lstat()
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0
                and not st.st_mode & 0o022, "Unexpected evidence file identity")
        manifest[path.relative_to(folder).as_posix()] = {"bytes": st.st_size, "sha256": cycle.sha(path)}
    stage.save(folder / "payload-manifest.json", {"algorithm": "SHA-256", "files": manifest})
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ny = datetime.now(ZoneInfo("America/New_York")).timetuple()[:6]
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in [*files, folder / "payload-manifest.json"]:
            info = zipfile.ZipInfo(p.relative_to(folder).as_posix(), ny)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, p.read_bytes())
    with archive.open("rb") as f:
        os.fsync(f.fileno())
    with zipfile.ZipFile(archive) as zf:
        require(zf.testzip() is None and set(zf.namelist()) == {*manifest, "payload-manifest.json"}
                and all(cycle.sha(folder / n) == hashlib.sha256(zf.read(n)).hexdigest() == attrs["sha256"]
                        for n, attrs in manifest.items()), "Reef evidence archive verification failed")
    durable_dir(root)
    return archive


def copy_closed(source, dest, uid):
    # Never follow a file or parent-directory symlink under a role-writable private directory.
    dirfd = os.open(source.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fd = os.open(source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirfd)
        with os.fdopen(fd, "rb") as stream:
            original = os.fstat(fd)
            require(stat.S_ISREG(original.st_mode) and original.st_uid == uid and original.st_nlink == 1
                    and not original.st_mode & 0o077 and original.st_size <= 2 << 20, "Unsafe source")
            data = stream.read((2 << 20) + 1)
            require(len(data) == original.st_size <= 2 << 20 and
                    os.fstat(fd).st_ctime_ns == original.st_ctime_ns, "Unstable source")
            with dest.open("xb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            require(cycle.sha(dest) == hashlib.sha256(data).hexdigest(), "Copy digest mismatch")
    finally:
        os.close(dirfd)


def backup_live_inbox(source, dest, account):
    # The active SQLite receiver keeps its own original. Take a consistent evidence
    # snapshot as the actual receiver UID, which cannot open foreign private data.
    script = """
import base64, json, os, sqlite3, stat, sys
from pathlib import Path
path = Path(sys.argv[1])
st = path.lstat()
if not (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1
        and stat.S_IMODE(st.st_mode) == 0o600 and st.st_size <= 512 * 1024):
    raise ValueError("Invalid live inbox source")
with sqlite3.connect(path.as_uri()+"?mode=ro", uri=True) as src, sqlite3.connect(":memory:") as db:
    src.backup(db)
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Invalid inbox backup")
    data = db.serialize()
    if len(data) > 1024 * 1024:
        raise ValueError("Inbox backup exceeds budget")
    print(json.dumps(base64.b64encode(data).decode("ascii")))
"""
    import base64
    data = base64.b64decode(cycle.as_role(account, script, source), validate=True)
    with dest.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def finish_sources(scope, status):
    row = stop_scheduler(scope)
    stage.save(scope.out / "scheduler-closeout.json", {"unit_state": row, **stamp()})
    binding = scope.read_plan()["inbox"]
    actor = stage.g4_trial.Run(scope.run, {})
    live = stage.g4_trial.unit_properties(actor.unit)
    inbox_db = Path(binding["database"])
    retained = False
    if live["LoadState"] != "not-found":
        require(live["InvocationID"] == binding["receiver"]["InvocationID"],
                "Ordinary receiver identity changed before closeout")
        if stage.g4_trial.read_delivery(inbox_db):
            retained = True
            backup_live_inbox(inbox_db, scope.out / "final-inbox.sqlite", actor.core)
            live_rows = stage.g4_trial.read_delivery(inbox_db)
            require(live_rows == stage.g4_trial.read_delivery(scope.out / "final-inbox.sqlite"),
                    "Original inbox and backup disagree")
            if status["verdict"] == "pass":
                require(live_rows == status["invitation"] and
                        stage.request_inbox(scope, "A", "lookup", binding["operation"])["receipt"] == live_rows[0]["receipt"],
                        "Original unanswered invitation or receipt did not remain available")
        else:
            actor.started_units.append(actor.unit)
            actor.stop(actor.unit)
    stage.save(scope.out / "receiver-closeout.json", {"retained": retained, "receiver": live,
               "original_database": str(inbox_db), "original_socket": binding["socket"], **stamp()})
    stage.save(scope.out / "privacy-closeout.json", stage.privacy(scope))
    sources = {"final-windows.sqlite": scope.ledger / "windows.sqlite",
               "final-private-plan.sqlite": scope.private / "plan.sqlite"}
    if not retained:
        sources["final-inbox.sqlite"] = inbox_db
    for name, path in sources.items():
        if path.is_file():
            dest = scope.out / name
            uid = {"final-windows.sqlite": 0, "final-private-plan.sqlite": actor.accounts["B"].pw_uid,
                   "final-inbox.sqlite": actor.core.pw_uid}[name]
            copy_closed(path, dest, uid)
            for suffix in ("-wal", "-shm", "-journal"):
                side = path.with_name(path.name + suffix)
                if side.exists():
                    copy_closed(side, dest.with_name(name + suffix), uid)
            if status["verdict"] == "pass":
                with contextlib.closing(sqlite3.connect(dest.as_uri()+"?immutable=1&mode=ro", uri=True)) as db:
                    require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Unclean final SQLite copy")
                    if name == "final-private-plan.sqlite":
                        require(dict(db.execute("SELECT slot,value FROM private")) ==
                                {"plan": "review-depth-17", "decision": "rest-after-depth-17"},
                                "Private decision or plan mismatch on independent readback")
    if status["verdict"] == "pass":
        shutil.rmtree(scope.runtime)
        if not retained:
            shutil.rmtree(actor.root)


def observe(scope):
    identity = stage.detached(scope, "observe")
    plan = scope.read_plan()
    events = Events(scope.out)
    ssh = None
    status = {"run_id": scope.run, "started": stamp(), "observer": identity, "verdict": "incomplete",
              "errors": []}
    def failure(role):
        import traceback
        dump = traceback.format_exc()
        status["verdict"] = "incomplete"
        status["errors"].append({"phase": role, "trace": dump, **stamp()})
        scope.log("observer_error", phase=role, detail=dump)
    try:
        ssh = Watch(plan["binding"], events)
        require(ssh.ready.wait(6) and ssh.current() and not ssh.current()["closed"], "Original active SSH not observed")
        exercise(scope, ssh, status)
        status["verdict"] = "pass"
    except BaseException:
        failure("exercise")
        scope.error("observe")
    try:
        finish_sources(scope, status)
    except BaseException:
        failure("closeout")
    # Freeze the scored measurements while the independent transport sampler continues.
    # Its tail must cover this durable cut. The final outer zip includes the sampler's tail.
    events.rotate()
    record = {"run_id": scope.run, "measurement_log_sha256": cycle.sha(scope.out / "events.jsonl"),
              "scored_through": status.get("observed_through"), "before_cut": stamp()}
    stage.save(scope.out / "measurement-cut.json", record)
    cut = stamp()
    try:
        final = ssh.finish() if ssh else {}
        require(final.get("closed") and final["sample_ns"] >= cut["monotonic_ns"],
                "SSH witness ended before the local measurement cut")
        status["ssh_coverage"] = {"through_cut": cut, "final_sample": final}
    except BaseException:
        failure("coverage")
    events.close()
    status["finished"] = stamp()
    stage.save(scope.out / "summary.json", status)
    archive = evidence_zip(scope)
    stage.save(scope.root / "seal.json", {"run_id": scope.run, "archive_sha256": cycle.sha(archive),
               "bytes": archive.stat().st_size, "verdict": status["verdict"], "sealed_at": stamp()})
