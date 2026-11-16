"""Run two real guest writer kills on opposite sides of H20's Windows commit decision."""

import argparse
import importlib.util
import json
import platform
import re
import secrets
import shlex
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H20 = TOPICS / "D10_H20_Evidence"
sys.path.insert(0, str(H20))
spec = importlib.util.spec_from_file_location("h20_controller", H20 / "run_live.py")
h20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h20)
h14, h15, h18, h19, witness = h20.h14, h20.h15, h20.h18, h20.h19, h20.witness
FILES = {**h20.FILES, HERE.name: ("kill_boundary.py", "run_probe.py")}


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    cmd = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
           f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
           "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, cmd, data=token+"\n", timeout=160))


def check_cut(marker, anchor, decision, claim, committed):
    point = marker["point"]
    assert point["observer_point"] == ("before-guest-commit" if committed else "before-external-decision")
    assert point["source_sha256"] == h14.sha(H20/"decision_service.py")
    assert point["transaction_open"] and point["validated_reservation"]["validated"]
    trace = [(event["op"], event["ok"]) for event in point["rpc_trace"]]
    expected = ["read", "begin_accept", "read"] + (["decide_commit"] if committed else [])
    assert trace == [(op, True) for op in expected]
    app = marker["domain_visible"]["domain"]
    assert app["offers"]["I1"] == "open" and app["commitment_count"] == 0
    assert app["commitments"] == app["receipts"] == {} and not marker["verified_receipt"]["present"]
    assert marker["proof"]["state"] == "prepared" and marker["proof"]["authenticated"]
    assert marker["journal"]["reservation_retained"] and not marker["journal"]["rollback_completed"]
    assert anchor["anchor"]["pending"] == 1 and anchor["anchor"]["generation"] == decision["generation"] == 0
    assert decision["base"] == anchor["anchor"]["digest"] == app["domain_digest"]
    assert decision["base_visibility"] == anchor["anchor"]["visibility"]
    assert decision["operation"] == "accept-I1" and decision["branch"] == marker["domain_id"]
    assert decision["claim_sha256"] == marker["claim_sha256"] == claim
    assert all(decision[key] == marker["original_target"][key] for key in ("target", "target_visibility", "receipt_sha"))
    requests = anchor["requests"]
    assert requests["begin_accept"] == 1 and requests.get("finish", 0) == requests.get("decide_abort", 0) == 0
    assert requests.get("decide_commit", 0) == int(committed)
    assert decision["status"] == ("committed" if committed else "undecided")
    if committed:
        assert decision["stored_receipt_sha256"] == decision["receipt_sha"]
        assert decision["receipt"]["commitment"] == "C1" and decision["receipt"]["operation"] == "accept-I1"
    else:
        assert decision["receipt"] is None and decision["stored_receipt_sha256"] is None


def check_resolution(marker, sample, original, terminal, committed):
    bound = ("branch", "operation", "claim_sha256", "generation", "base", "base_visibility",
             "target", "target_visibility", "receipt_sha", "stored_receipt_sha256", "receipt")
    assert all(original[key] == terminal[key] for key in bound)
    assert terminal["status"] == ("committed" if committed else "aborted")
    anchor = sample["anchor"]
    assert anchor["generation"] == int(committed) and anchor["pending"] == 0
    expected = "target" if committed else "base"
    app = marker["domain_visible"]["domain"]
    assert anchor["digest"] == terminal[expected] == app["domain_digest"]
    assert anchor["visibility"] == terminal[expected + "_visibility"]
    assert marker["recovery_reply"]["status"] == ("Original acceptance committed." if committed
                                                  else "Original acceptance did not commit.")
    assert app["commitments"] == ({"I1": "C1"} if committed else {})
    assert app["commitment_count"] == len(app["receipts"]) == int(committed)
    receipt = marker["verified_receipt"]
    assert receipt["present"] == receipt["verified"] == committed
    assert receipt["sha256"] == original["stored_receipt_sha256"] and receipt["binding"] == original["receipt"]


def run_branch(target, work, port, token, db, branch, domain):
    area = f"{work}/test/{branch}"
    committed = branch == "decided"
    with ThreadPoolExecutor(max_workers=1) as pool:
        kill = pool.submit(phase, target, work, port, token, "kill", branch)
        marker = h18.wait_at(target, area+"/at-kill.json", kill)
        before = h15.host_observe(db, domain)
        original = witness.decision_snapshot(db, domain)
        claim = h18.host_claim(db, domain)
        h18.check_marker(marker, domain, branch, before)
        check_cut(marker, before, original, claim, committed)
        pid = marker["point"]["writer_pid"]
        assert type(pid) is int and pid > 1
        proc = h14.shell(target, f"ps -p {pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(proc[0]) == pid and proc[2][0] != "Z" and proc[3].startswith("python")
        path = db.parent / f"before-kill-{branch}.json"
        saved_sha = h19.preserve_observation(path, {
            "recorded_utc":h14.utc(), "branch":branch, "domain":domain, "writer_ps":proc,
            "guest_at_kill":marker, "host_before_kill":before, "decision_before_kill":original})
        h14.shell(target, f"touch {area}/kill-now")
        killed = kill.result(timeout=75)
        after = h15.host_observe(db, domain)
        after_decision = witness.decision_snapshot(db, domain)
        assert after["anchor"] == before["anchor"] and after_decision == original
        assert h18.host_claim(db, domain) == claim and after["requests"].get("finish", 0) == 0

        restart = pool.submit(phase, target, work, port, token, "restart", branch)
        resolved = h18.wait_at(target, area+"/at-resolution.json", restart)
        sample = h15.host_observe(db, domain)
        terminal = witness.decision_snapshot(db, domain)
        h18.check_marker(resolved, domain, branch, sample)
        assert h18.host_claim(db, domain) is None
        check_resolution(resolved, sample, original, terminal, committed)
        h14.shell(target, f"touch {area}/resolution-observed")
        restarted = restart.result(timeout=75)
    final = h15.host_observe(db, domain)
    assert final["anchor"]["generation"] == (2 if committed else 1) and final["anchor"]["pending"] == 0
    assert witness.decision_snapshot(db, domain) == terminal
    return {"branch":branch, "domain":domain, "observation_file":path.name, "observation_sha256":saved_sha,
            "kill_phase":killed, "host_after_death":after, "decision_after_death":after_decision,
            "guest_at_resolution":resolved, "host_at_resolution_before_new_writes":sample,
            "decision_at_resolution":terminal, "restart_phase":restarted, "final_host":final}


def archive(target, output):
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output/"external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", h18.h17.H15/"run_live.py",
                h18.H17/"run_live.py", h19.H18/"run_live.py", h20.H19/"run_live.py", H20/"run_live.py", HERE/"run_live.py", H20/"decision_witness.py"]
    control = {"started_utc":h14.utc(), "host":platform.node(), "os":platform.platform(), "completed":False,
               "external_checkpoint":str(db), "branches":[],
               "source_sha256":{p.relative_to(TOPICS).as_posix():h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h21.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h21\.[A-Za-z0-9]{8}", work):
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
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h21-"))
            process, ready = witness.start_daemon(db, Path(temp)/"ready.json", token, 0)
            stack.callback(h14.stop_daemon, process)
            tunnel = h15.start_tunnel(target, port, ready["port"])
            stack.callback(h15.stop_tunnel, tunnel)
            control.update(witness_start=ready, guest_port=port, tunnel_pid=tunnel.pid)
            prepared = phase(target, work, port, token, "prepare")
            control["prepare"] = prepared
            for branch in ("decided", "undecided"):
                domain = prepared["domains"][branch]
                control["branches"].append(run_branch(target, work, port, token, db, branch, domain))
            control["report"] = phase(target, work, port, token, "report")
            assert process.poll() is None and tunnel.poll() is None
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
