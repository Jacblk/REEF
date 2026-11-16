"""Kill the Windows witness at journal deletion, verify the page images and run recovery on reef."""

import argparse
import importlib.util
import json
import hashlib
import zipfile
import os
import platform
import re
import secrets
import shlex
import sqlite3
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import datetime
from pathlib import Path

import witness_boundary as boundary
from page_evidence import inspect_capture

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H21 = TOPICS / "D10_H21_Evidence"
H22 = TOPICS / "D10_H22_Evidence"
spec = importlib.util.spec_from_file_location("h21_controller", H21 / "run_live.py")
h21 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h21)
h14, h15, h18, h19, h20 = h21.h14, h21.h15, h21.h18, h21.h19, h21.h20
witness, H20 = h21.witness, h21.H20
FILES = {**h21.FILES, H22.name: ("run_probe.py",), HERE.name: ("run_probe.py",)}


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    cmd = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
           f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
           "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, cmd, data=token+"\n", timeout=160))


def start_witness(db, temp, token, port, stage, stack):
    ready_file = temp / f"ready-{stage}.json"
    if stage == "recovered":
        process, ready = witness.start_daemon(db, ready_file, token, port)
    else:
        process, ready = boundary.start_daemon(db, ready_file, token, port,
            arm=temp/f"arm-{stage}.json", marker=temp/f"cut-{stage}.json")
    stack.callback(h14.stop_daemon, process)
    assert ready["pid"] == process.pid and Path(ready["db_path"]).resolve() == db
    return process, ready


def observe(db, domain):
    return {"checkpoint":h15.host_observe(db, domain), "decision":witness.decision_snapshot(db, domain),
            "claim_sha256":h18.host_claim(db, domain)}


def wait_for_hook(path, process, original):
    deadline = time.monotonic() + 25
    while not path.exists():
        if original.done():
            raise RuntimeError(f"Original phase ended before Windows barrier: {original.result()}")
        if process.poll() is not None:
            raise RuntimeError("Witness exited before reaching its request barrier")
        if time.monotonic() >= deadline:
            raise TimeoutError("Windows request barrier missing")
        time.sleep(0.005)
    return json.loads(path.read_bytes())


def capture_bytes(folder, branch, archive):
    names = ["main.sqlite"] + (["main.sqlite-journal"] if branch == "undecided" else [])
    assert set(names) == {entry.name for entry in folder.iterdir()}
    expected = {name:h14.sha(folder/name) for name in names}
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_STORED) as bundle:
        for name in names:
            bundle.write(folder/name, name)
    with archive.open("r+b") as file:
        os.fsync(file.fileno())
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.namelist() == names and bundle.testzip() is None
        assert expected == {name:hashlib.sha256(bundle.read(name)).hexdigest() for name in names}
    return expected


def verify_marker(guest, hook, db, ready, branch, domain):
    assert ready["pid"] == hook["pid"] and ready["instance"] == hook["instance"]
    assert ready["db_path"] == hook["db_path"] == str(db)
    assert hook["domain"] == guest["domain_id"] == domain and hook["cut"] == guest["branch"] == branch
    assert hook["point"] == ("before-journal-delete" if branch == "undecided" else "after-journal-delete-before-reply")
    assert hook["original_request_on_callback_stack"] is True
    assert hook["vfs"]["native_delete_return"] == (None if branch == "undecided" else 0)
    assert hook["writer_transaction"]["journal_mode"] == "delete" and hook["writer_transaction"]["synchronous"] == 2
    assert hook["response_bytes_written"] == 0 and hook["source_sha256"] == h14.sha(H20/"decision_witness.py")
    assert hook["request_op"] == "decide_commit" and hook["operation"] == "accept-I1"
    assert hook["claim_sha256"] == guest["claim_sha256"] and hook["receipt_sha256"] == guest["original_target"]["receipt_sha"]
    app = guest["domain_visible"]["domain"]
    assert app["offers"]["I1"] == "open" and app["commitment_count"] == 0 and app["receipts"] == app["commitments"] == {}
    assert guest["proof"]["state"] == "prepared" and guest["proof"]["authenticated"]
    assert guest["journal"]["reservation_retained"] and not guest["verified_receipt"]["present"]


def validate_images(images, guest, hook, branch):
    decided = branch == "decided"
    main = images["main_view"]["decision"]
    restart = images["recovered_view"]["decision"]
    assert main["status"] == "committed" and main["receipt"] == witness.RECEIPT
    assert main["receipt_sha"] == main["stored_receipt_sha256"] == hook["receipt_sha256"]
    assert all(main[k] == guest["original_target"][k] for k in ("target","target_visibility","receipt_sha"))
    assert main["branch"] == guest["domain_id"] and main["operation"] == "accept-I1"
    assert main["claim_sha256"] == guest["claim_sha256"] and main["base"] == guest["domain_visible"]["domain"]["domain_digest"]
    assert len(images["main_view"]["commit_events"]) == len(images["main_view"]["decision_audit"]) == 1
    assert (images["journal"] is None) == decided
    assert restart["status"] == ("committed" if decided else "undecided")
    assert restart["stored_receipt_sha256"] == (main["receipt_sha"] if decided else None)
    assert len(images["recovered_view"]["commit_events"]) == len(images["recovered_view"]["decision_audit"]) == int(decided)


def read_original_audit(db, domain, instance):
    # A rolled-back sequence number can later be reused by an unrelated request.
    with closing(witness.checkpoint.connect(db, readonly=True)) as conn:
        return [dict(row) for row in conn.execute("""
            SELECT e.seq, e.instance, e.branch, e.op, e.status AS http_status,
                   d.status AS decision_status, d.claim_sha256, d.receipt_sha
            FROM events AS e LEFT JOIN decision_events AS d ON e.seq=d.seq
            WHERE e.branch=? AND e.instance=? AND e.op='decide_commit' AND e.status=200
            ORDER BY e.seq
        """, (domain, instance))]


def run_branch(target, work, port, token, db, temp, stack, tunnel, current, branch, domain):
    process, ready = current
    marker_file = temp / f"cut-{branch}.json"
    arm_file = temp / f"arm-{branch}.json"
    area = f"{work}/test/{branch}"
    arm_tmp = arm_file.with_suffix(".partial")
    h14.write_json(arm_tmp, {"domain":domain, "cut":branch})
    os.replace(arm_tmp, arm_file)
    with ThreadPoolExecutor(max_workers=1) as pool:
        original = pool.submit(phase, target, work, port, token, "original", branch)
        hook = wait_for_hook(marker_file, process, original)
        observed_at = time.monotonic()
        guest = h18.wait_at(target, area+"/at-request.json", original)
        verify_marker(guest, hook, db, ready, branch, domain)
        folder = temp / f"images-{branch}"
        archive = db.parent / f"page-images-{branch}.zip"
        file_sha = capture_bytes(folder, branch, archive)
        assert hook["files"]["main"]["sha256"] == file_sha["main.sqlite"]
        if branch == "undecided":
            assert hook["files"]["journal"]["sha256"] == file_sha["main.sqlite-journal"]
        else:
            assert hook["files"]["journal"] is None
        writer_pid = guest["writer_pid"]
        assert type(writer_pid) is int and writer_pid > 1
        writer_ps = h14.shell(target, f"ps -p {writer_pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(writer_ps[0]) == writer_pid and writer_ps[2][0] != "Z" and writer_ps[3].startswith("python")
        path = db.parent / f"before-witness-kill-{branch}.json"
        saved_sha = h19.preserve_observation(path, {"recorded_utc":h14.utc(), "branch":branch, "domain":domain,
                "windows_hook":hook, "guest_at_request":guest, "writer_ps":writer_ps,
                "witness_start":ready, "capture_zip":archive.name, "capture_sha256":h14.sha(archive), "files_sha256":file_sha})
        assert process.poll() is None and not original.done()
        kill_time = h14.utc()
        process.kill()
        exit_code = process.wait(timeout=8)
        elapsed = time.monotonic() - observed_at
        assert exit_code != 0 and tunnel.poll() is None
        # Read only the standalone bytes. The replacement witness gets the first SQL open of the actual database.
        journal = db.with_name(db.name + "-journal")
        after_death = {"main.sqlite":h14.sha(db)}
        if journal.exists():
            after_death["main.sqlite-journal"] = h14.sha(journal)
        assert after_death == file_sha
        images = inspect_capture(folder, branch, domain, ready["instance"], guest["claim_sha256"], hook["receipt_sha256"])
        assert images["main_sha256"] == after_death["main.sqlite"]
        if images["journal"] is not None:
            assert images["journal"]["sha256"] == after_death["main.sqlite-journal"]
        validate_images(images, guest, hook, branch)
        forensic_path = db.parent/f"page-analysis-{branch}.json"
        forensic_sha = h19.preserve_observation(forensic_path, images)
        caller_phase = original.result(timeout=55)
        caller = json.loads(h14.shell(target, f"cat {area}/after-witness-death.json"))
        assert caller["writer_pid"] == writer_pid and caller["exit_status"] == 0
        assert caller["claim_sha256"] == guest["claim_sha256"] and caller["original_target"] == guest["original_target"]
        assert caller["domain_visible"] == guest["domain_visible"]
        failure = caller["transport_failure"]
        duration = (datetime.fromisoformat(failure["ended_utc"]) - datetime.fromisoformat(failure["started_utc"])).total_seconds()
        assert 0 < duration < 4 and failure["cause_type"] in {"RemoteDisconnected","ConnectionResetError","ConnectionAbortedError","BrokenPipeError"}
        assert not h14.reachable(ready["port"])
        following = "decided" if branch == "undecided" else "recovered"
        new_process, new_ready = start_witness(db, temp, token, ready["port"], following, stack)
        assert new_ready["db_path"] == ready["db_path"] and new_ready["witness_id"] == ready["witness_id"]
        assert new_ready["port"] == ready["port"] and new_ready["instance"] != ready["instance"]
        assert new_process.pid != process.pid and tunnel.poll() is None
        reopened = observe(db, domain)
        recovered_copy = images["recovered_view"]
        assert reopened["decision"] == recovered_copy["decision"] and reopened["claim_sha256"] == guest["claim_sha256"]
        assert all(reopened["checkpoint"]["anchor"][key] == recovered_copy["anchor"][key] for key in ("digest","generation","pending","visibility"))
        assert reopened["checkpoint"]["requests"]["begin_accept"] == 1 and not journal.exists()
        audit_reopened = read_original_audit(db, domain, ready["instance"])
        assert len(audit_reopened) == int(branch == "decided")
        if audit_reopened:
            assert audit_reopened[0]["seq"] == images["main_view"]["commit_events"][0]["seq"]
        restart = pool.submit(phase, target, work, port, token, "restart", branch)
        resolved = h18.wait_at(target, area+"/at-resolution.json", restart)
        observed = observe(db, domain)
        h18.check_marker(resolved, domain, branch, observed["checkpoint"])
        h21.check_resolution(resolved, observed["checkpoint"], reopened["decision"], observed["decision"], branch=="decided")
        assert observed["claim_sha256"] is None
        h14.shell(target, f"touch {area}/resolution-observed")
        restarted = restart.result(timeout=75)
    final = observe(db, domain)
    assert final["decision"] == observed["decision"] and final["claim_sha256"] is None
    assert final["checkpoint"]["anchor"]["generation"] == (2 if branch=="decided" else 1)
    assert final["checkpoint"]["anchor"]["pending"] == 0
    final_audit = read_original_audit(db, domain, ready["instance"])
    assert final_audit == audit_reopened
    return (new_process, new_ready), {"branch":branch, "domain":domain, "observation_file":path.name,
        "observation_sha256":saved_sha, "killed_witness":ready, "kill_requested_utc":kill_time,
        "termination_method":"Windows Popen.kill / TerminateProcess", "exit_code":exit_code,
        "seconds_from_hook_observation_to_process_exit":elapsed, "original_phase":caller_phase,
        "guest_after_witness_death":caller, "guest_failed_rpc_seconds":duration,
        "audit_on_reopen":audit_reopened, "final_original_audit":final_audit, "raw_files_while_down":after_death,
        "page_analysis":forensic_path.name, "page_analysis_sha256":forensic_sha, "journal_absent_after_restart":True, "port_closed_while_down":True,
        "restarted_witness":new_ready, "windows_after_restart":reopened, "guest_at_resolution":resolved,
        "windows_at_resolution_before_new_writes":observed, "restart_phase":restarted, "final_windows":final}


def archive(target, output):
    if os.name != "nt":
        raise RuntimeError("H24 requires the Windows witness host")
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output/"external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", h18.h17.H15/"run_live.py",
                h18.H17/"run_live.py", h19.H18/"run_live.py", h20.H19/"run_live.py", H20/"run_live.py", H21/"run_live.py", H20/"decision_witness.py", H22/"witness_boundary.py", TOPICS/"D10_H23_Evidence"/"witness_boundary.py", HERE/"run_live.py", HERE/"witness_boundary.py", HERE/"journal_vfs.py", HERE/"page_evidence.py"]
    control = {"started_utc":h14.utc(), "host":platform.node(), "os":platform.platform(), "completed":False,
               "external_checkpoint":str(db), "branches":[],
               "source_sha256":{p.relative_to(TOPICS).as_posix():h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h24.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h24\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected SSH scratch directory")
    try:
        control["guest"] = {k:h14.shell(target, cmd) for k,cmd in (("hostname","hostname"),("user","id -un"),
                            ("virtualization","systemd-detect-virt"),("filesystem","findmnt -n -o FSTYPE -T /var/tmp"))}
        guest_sources = [f"{group}/{name}" for group,names in FILES.items() for name in names]
        for group,names in FILES.items():
            h14.shell(target, f"umask 077 && mkdir {work}/{group}")
            h14.copy(*(TOPICS/group/name for name in names), f"{target}:{work}/{group}/")
        uploaded = h14.shell(target, f"cd {work} && sha256sum " + shlex.join(guest_sources))
        guest_hashes = dict(reversed(line.split(None, 1)) for line in uploaded.splitlines())
        assert guest_hashes == {name:control["source_sha256"][name] for name in guest_sources}
        control["uploaded_source_sha256"] = guest_hashes
        code = "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
        port = int(h14.shell(target,"python3 -c "+shlex.quote(code)))
        with ExitStack() as stack:
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h24-")))
            current = start_witness(db, temp, token, 0, "undecided", stack)
            process, ready = current
            tunnel = h15.start_tunnel(target, port, ready["port"])
            stack.callback(h15.stop_tunnel, tunnel)
            control.update(witness_start=ready, guest_port=port, tunnel_pid=tunnel.pid)
            prepared = phase(target, work, port, token, "prepare")
            control["prepare"] = prepared
            for branch in ("undecided", "decided"):
                domain = prepared["domains"][branch]
                current, result = run_branch(target, work, port, token, db, temp, stack, tunnel, current, branch, domain)
                control["branches"].append(result)
            control["report"] = phase(target, work, port, token, "report")
            assert current[0].poll() is None and tunnel.poll() is None
            h14.copy(f"{target}:{work}/test/results.json", output/"results.json")
            digest = h14.shell(target,f"sha256sum {work}/test/results.json").split()[0]
            assert digest == h14.sha(output/"results.json")
            control.update(guest_results_sha256=digest, completed=True)
    except Exception as exc:
        control["error"] = str(exc).replace(token,"[redacted]")
        trace = work+"/test/transcript.json"
        if h14.shell(target,f"if test -f {trace}; then echo yes; fi") == "yes":
            h14.copy(f"{target}:{trace}", output/"interrupted-results.json")
        raise
    finally:
        try:
            if db.exists():
                witness.export(db, output/"host-record.json")
                control["final_database_sha256"] = h14.sha(db)
            cleanup = ("from pathlib import Path; import sys,os,shutil; p=Path(sys.argv[1]); "
                       "assert p==p.resolve() and p.parent==Path('/var/tmp') and p.stat().st_uid==os.getuid(); "
                       "shutil.rmtree(p); assert not p.exists()")
            h14.shell(target,"python3 -c "+shlex.quote(cleanup)+" "+shlex.quote(work))
            control["guest_scratch_removed"] = True
        finally:
            control["ended_utc"] = h14.utc()
            h14.write_json(output/"run-control.json",control)
    print(json.dumps({"output":str(output), "completed":True, "guest_sha256":digest}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("new_output",type=Path)
    opts = parser.parse_args()
    archive(opts.target,opts.new_output)
