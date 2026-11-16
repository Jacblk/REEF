"""Kill the Windows witness with its updated acceptance transaction open, then after commit."""

import argparse
import importlib.util
import json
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


def unchanged(left, right):
    return (left["checkpoint"]["anchor"] == right["checkpoint"]["anchor"]
            and left["checkpoint"]["requests"] == right["checkpoint"]["requests"]
            and left["decision"] == right["decision"] and left["claim_sha256"] == right["claim_sha256"])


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


def verify_cut(guest, hook, state, ready, branch, domain):
    decided = branch == "decided"
    decision, sample = state["decision"], state["checkpoint"]
    assert hook["instance"] == ready["instance"] and hook["pid"] == ready["pid"]
    assert hook["domain"] == guest["domain_id"] == domain and hook["cut"] == guest["branch"] == branch
    assert hook["point"] == ("after-commit-before-reply" if decided else "after-decision-update-before-transaction-commit")
    assert hook["response_bytes_written"] == 0
    assert hook["request_op"] == "decide_commit" and hook["operation"] == "accept-I1"
    assert hook["db_path"] == ready["db_path"]
    assert hook["source_sha256"] == h14.sha(H20/"decision_witness.py")
    assert decision == hook["decision"] and decision["status"] == ("committed" if decided else "undecided")
    assert decision["claim_sha256"] == hook["claim_sha256"] == guest["claim_sha256"] == state["claim_sha256"]
    assert decision["receipt_sha"] == hook["receipt_sha256"]
    assert decision["operation"] == "accept-I1" and decision["branch"] == domain
    assert all(decision[k] == guest["original_target"][k] for k in ("target","target_visibility","receipt_sha"))
    anchor = sample["anchor"]
    assert all(value == anchor[key] for key, value in hook["anchor"].items())
    assert len(hook["commit_events"]) == int(decided)
    if decided:
        event = hook["commit_events"][0]
        assert event["instance"] == ready["instance"] and event["status"] == 200
    assert anchor["generation"] == decision["generation"] == 0 and anchor["pending"] == 1
    assert anchor["digest"] == decision["base"] and anchor["visibility"] == decision["base_visibility"]
    assert sample["requests"]["begin_accept"] == 1 and sample["requests"].get("decide_commit", 0) == int(decided)
    assert sample["requests"].get("finish", 0) == sample["requests"].get("decide_abort", 0) == 0
    if decided:
        assert decision["stored_receipt_sha256"] == decision["receipt_sha"] and decision["receipt"]["commitment"] == "C1"
    else:
        assert decision["stored_receipt_sha256"] is None and decision["receipt"] is None
    app = guest["domain_visible"]["domain"]
    assert app["offers"]["I1"] == "open" and app["commitment_count"] == 0
    assert app["receipts"] == app["commitments"] == {} and app["domain_digest"] == anchor["digest"]
    assert guest["proof"]["state"] == "prepared" and guest["proof"]["authenticated"]
    assert guest["journal"]["reservation_retained"] and not guest["verified_receipt"]["present"]


def verify_transaction(hook, observed):
    # Inspect the real row and both audits from the writing connection while it is still alive.
    staged = hook["writer_transaction"]
    durable = hook["cut"] == "decided"
    if durable:
        assert staged is None
        view = hook
    else:
        assert staged["in_transaction"] is True and staged["anchor"] == hook["anchor"]
        assert hook["decision_audit"] == [] and hook["commit_events"] == []
        view = staged
    decision = view["decision"]
    assert decision["status"] == "committed" and decision["receipt"] == witness.RECEIPT
    assert decision["stored_receipt_sha256"] == decision["receipt_sha"] == hook["receipt_sha256"]
    immutable = ("branch", "operation", "generation", "base", "base_visibility", "target",
                 "target_visibility", "receipt_sha", "claim_sha256")
    assert all(decision[key] == observed["decision"][key] for key in immutable)
    assert len(view["commit_events"]) == len(view["decision_audit"]) == 1
    event, audit = view["commit_events"][0], view["decision_audit"][0]
    assert event["op"] == "decide_commit" and event["instance"] == hook["instance"] and event["status"] == 200
    assert audit["seq"] == event["seq"] and audit["status"] == "committed"
    assert audit["receipt_sha"] == decision["receipt_sha"] and audit["claim_sha256"] == decision["claim_sha256"]
    return event["seq"]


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
        before = observe(db, domain)
        guest = h18.wait_at(target, area+"/at-request.json", original)
        verify_cut(guest, hook, before, ready, branch, domain)
        original_seq = verify_transaction(hook, before)
        audit_before = read_original_audit(db, domain, ready["instance"])
        assert len(audit_before) == int(branch == "decided")
        if audit_before:
            assert audit_before[0]["seq"] == original_seq and audit_before[0]["decision_status"] == "committed"
        writer_pid = guest["writer_pid"]
        assert type(writer_pid) is int and writer_pid > 1
        writer_ps = h14.shell(target, f"ps -p {writer_pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(writer_ps[0]) == writer_pid and writer_ps[2][0] != "Z" and writer_ps[3].startswith("python")
        path = db.parent / f"before-witness-kill-{branch}.json"
        saved_sha = h19.preserve_observation(path, {"recorded_utc":h14.utc(), "branch":branch, "domain":domain,
                "windows_hook":hook, "direct_windows_read":before, "guest_at_request":guest, "writer_ps":writer_ps,
                "witness_start":ready, "direct_durable_original_audit":audit_before})
        assert process.poll() is None and not original.done()
        kill_time = h14.utc()
        process.kill()
        exit_code = process.wait(timeout=8)
        elapsed = time.monotonic() - observed_at
        assert exit_code != 0 and tunnel.poll() is None
        caller_phase = original.result(timeout=45)
        caller = json.loads(h14.shell(target, f"cat {area}/after-witness-death.json"))
        assert caller["writer_pid"] == writer_pid and caller["exit_status"] == 0
        assert caller["claim_sha256"] == guest["claim_sha256"] and caller["original_target"] == guest["original_target"]
        assert caller["domain_visible"] == guest["domain_visible"]
        failure = caller["transport_failure"]
        duration = (datetime.fromisoformat(failure["ended_utc"]) - datetime.fromisoformat(failure["started_utc"])).total_seconds()
        assert 0 < duration < 4 and failure["cause_type"] in {"RemoteDisconnected","ConnectionResetError","ConnectionAbortedError","BrokenPipeError"}
        assert not h14.reachable(ready["port"])
        try:
            dead = observe(db, domain)
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorname", "") != "SQLITE_READONLY_ROLLBACK":
                raise
            # Leave any required recovery to the restarting witness.
            dead = {"read_error":exc.sqlite_errorname}
        else:
            assert unchanged(before, dead)
        following = "decided" if branch == "undecided" else "recovered"
        new_process, new_ready = start_witness(db, temp, token, ready["port"], following, stack)
        assert new_ready["db_path"] == ready["db_path"] and new_ready["witness_id"] == ready["witness_id"]
        assert new_ready["port"] == ready["port"] and new_ready["instance"] != ready["instance"]
        assert new_process.pid != process.pid and tunnel.poll() is None
        reopened = observe(db, domain)
        assert unchanged(before, reopened)
        audit_reopened = read_original_audit(db, domain, ready["instance"])
        assert audit_reopened == audit_before
        restart = pool.submit(phase, target, work, port, token, "restart", branch)
        resolved = h18.wait_at(target, area+"/at-resolution.json", restart)
        observed = observe(db, domain)
        h18.check_marker(resolved, domain, branch, observed["checkpoint"])
        h21.check_resolution(resolved, observed["checkpoint"], before["decision"], observed["decision"], branch=="decided")
        assert observed["claim_sha256"] is None
        h14.shell(target, f"touch {area}/resolution-observed")
        restarted = restart.result(timeout=75)
    final = observe(db, domain)
    assert final["decision"] == observed["decision"] and final["claim_sha256"] is None
    assert final["checkpoint"]["anchor"]["generation"] == (2 if branch=="decided" else 1)
    assert final["checkpoint"]["anchor"]["pending"] == 0
    final_audit = read_original_audit(db, domain, ready["instance"])
    assert final_audit == audit_before
    return (new_process, new_ready), {"branch":branch, "domain":domain, "observation_file":path.name,
        "observation_sha256":saved_sha, "killed_witness":ready, "kill_requested_utc":kill_time,
        "termination_method":"Windows Popen.kill / TerminateProcess", "exit_code":exit_code,
        "seconds_from_hook_observation_to_process_exit":elapsed, "original_phase":caller_phase,
        "guest_after_witness_death":caller, "guest_failed_rpc_seconds":duration,
        "audit_on_reopen":audit_reopened, "final_original_audit":final_audit, "windows_while_down":dead, "port_closed_while_down":True,
        "restarted_witness":new_ready, "windows_after_restart":reopened, "guest_at_resolution":resolved,
        "windows_at_resolution_before_new_writes":observed, "restart_phase":restarted, "final_windows":final}


def archive(target, output):
    if os.name != "nt":
        raise RuntimeError("H23 requires the Windows witness host")
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output/"external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", h18.h17.H15/"run_live.py",
                h18.H17/"run_live.py", h19.H18/"run_live.py", h20.H19/"run_live.py", H20/"run_live.py", H21/"run_live.py", H20/"decision_witness.py", H22/"witness_boundary.py", HERE/"run_live.py", HERE/"witness_boundary.py"]
    control = {"started_utc":h14.utc(), "host":platform.node(), "os":platform.platform(), "completed":False,
               "external_checkpoint":str(db), "branches":[],
               "source_sha256":{p.relative_to(TOPICS).as_posix():h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h23.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h23\.[A-Za-z0-9]{8}", work):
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
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h23-")))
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
