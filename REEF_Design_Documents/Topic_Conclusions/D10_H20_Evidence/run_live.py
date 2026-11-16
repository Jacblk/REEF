"""Run H19's two guest restores with the original decision held on Windows."""

import argparse
import importlib.util
import json
import platform
import re
import secrets
import shlex
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import decision_witness as witness

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H19 = TOPICS / "D10_H19_Evidence"
spec = importlib.util.spec_from_file_location("h19_controller", H19 / "run_live.py")
h19 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h19)
h14, h15, h18 = h19.h14, h19.h15, h19.h18
FILES = {**h19.FILES, HERE.name: ("decision_service.py", "run_probe.py")}


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    cmd = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
           f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
           "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, cmd, data=token+"\n", timeout=160))


def at_barrier(target, area, tag, job, db, domain, branch):
    guest = h18.wait_at(target, f"{area}/at-{tag}.json", job)
    anchor = h15.host_observe(db, domain)
    decision = witness.decision_snapshot(db, domain)
    h18.check_marker(guest, domain, branch, anchor)
    assert decision["branch"] == domain and decision["operation"] == "accept-I1"
    if tag in ("snapshot", "truth"):
        assert anchor["anchor"]["generation"] == 0 and anchor["anchor"]["pending"] == 1
        assert anchor["requests"]["begin_accept"] == 1 and anchor["requests"].get("finish", 0) == 0
        assert decision["base"] == anchor["anchor"]["digest"] and decision["generation"] == 0
        assert decision["claim_sha256"] == guest["claim_sha256"] == h18.host_claim(db, domain)
    return guest, anchor, decision


def run_branch(target, work, port, token, db, branch, domain):
    area = f"{work}/test/{branch}"
    committed = branch == "rollback"
    with ThreadPoolExecutor(max_workers=1) as pool:
        history = pool.submit(phase, target, work, port, token, "history", branch)
        snap, anchor, initial = at_barrier(target, area, "snapshot", history, db, domain, branch)
        point = snap["point"]
        pid = point["writer_pid"]
        assert type(pid) is int and pid > 1 and point["observer_point"] == "after-recheck"
        assert point["validated_reservation"]["validated"] and point["validated_reservation"]["transaction_open"]
        assert [(e["op"],e["ok"]) for e in point["rpc_trace"]] == [("read",True),("begin_accept",True),("read",True)]
        assert initial["status"] == "undecided" and initial["receipt"] is None
        assert snap["proof"]["authenticated"] and snap["proof"]["state"] == "prepared"
        assert not snap["domain_visible"]["domain"]["commitments"] and not snap["verified_receipt"]["present"]
        proc = h14.shell(target, f"ps -p {pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(proc[0]) == pid and proc[2][0] != "Z" and proc[3].startswith("python")
        h14.shell(target, f"touch {area}/snapshot-observed")
        truth, at_truth, historical = at_barrier(target, area, "truth", history, db, domain, branch)
        assert truth["point"]["writer_pid"] == pid and truth["point"]["observer_point"] == ("postcommit" if committed else "after-recheck")
        assert truth["backup_sha256"] == snap["backup_sha256"] and truth["logical_sha256"] == snap["logical_sha256"]
        assert truth["claim_sha256"] == snap["claim_sha256"] and at_truth["anchor"] == anchor["anchor"]
        assert historical["status"] == ("committed" if committed else "undecided")
        receipt = truth["verified_receipt"]
        app = truth["domain_visible"]["domain"]
        assert receipt["present"] == receipt["verified"] == committed
        assert app["commitments"] == ({"I1":"C1"} if committed else {}) and len(app["receipts"]) == int(committed)
        if committed:
            assert receipt["sha256"] == historical["receipt_sha"] == historical["stored_receipt_sha256"]
            assert receipt["binding"] == historical["receipt"] and historical["target"] == app["domain_digest"]
        else:
            assert historical == initial and receipt["sha256"] is None
        path = db.parent/f"history-{branch}.json"
        observer_sha = h19.preserve_observation(path, {"recorded_utc":h14.utc(), "branch":branch, "domain":domain,
            "snapshot":snap, "host_at_snapshot":anchor, "decision_at_snapshot":initial, "history":truth,
            "host_at_history":at_truth, "decision_at_history":historical})
        h14.shell(target, f"touch {area}/truth-observed")
        history_result = history.result(timeout=75)
        restored = h15.host_observe(db, domain)
        decision_restored = witness.decision_snapshot(db, domain)
        assert decision_restored == historical and restored["anchor"] == anchor["anchor"]
        assert h18.host_claim(db, domain) == initial["claim_sha256"] and restored["requests"].get("finish",0) == 0
        restart = pool.submit(phase, target, work, port, token, "restart", branch)
        observed, resolution, decided = at_barrier(target, area, "resolution", restart, db, domain, branch)
        assert decided["claim_sha256"] == initial["claim_sha256"] and h18.host_claim(db, domain) is None
        assert decided["status"] == ("committed" if committed else "aborted")
        assert resolution["anchor"]["generation"] == int(committed) and resolution["anchor"]["pending"] == 0
        assert resolution["anchor"]["digest"] == (decided["target"] if committed else decided["base"])
        assert observed["recovery_reply"]["status"] == ("Original acceptance committed." if committed
                                                         else "Original acceptance did not commit.")
        h14.shell(target, f"touch {area}/resolution-observed")
        restart_result = restart.result(timeout=75)
    final = h15.host_observe(db, domain)
    assert witness.decision_snapshot(db, domain) == decided
    return {"branch":branch, "domain":domain, "writer_ps":proc, "observation_file":path.name,
            "observation_sha256":observer_sha, "history_phase":history_result, "host_after_restore":restored,
            "decision_after_restore":decision_restored, "guest_at_resolution":observed,
            "host_at_resolution_before_new_writes":resolution, "decision_at_resolution":decided,
            "restart_phase":restart_result, "final_host":final}


def archive(target, output):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output/"external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", h18.h17.H15/"run_live.py",
                h18.H17/"run_live.py", h19.H18/"run_live.py", H19/"run_live.py", HERE/"run_live.py", HERE/"decision_witness.py"]
    control = {"started_utc":h14.utc(), "host":platform.node(), "os":platform.platform(), "completed":False,
               "external_checkpoint":str(db), "branches":[],
               "source_sha256":{p.relative_to(TOPICS).as_posix():h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h20.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h20\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected SSH scratch directory")
    try:
        control["guest"] = {k:h14.shell(target, cmd) for k,cmd in (("hostname","hostname"),("user","id -un"),
                            ("virtualization","systemd-detect-virt"),("filesystem","findmnt -n -o FSTYPE -T /var/tmp"))}
        for group,names in FILES.items():
            h14.shell(target, f"umask 077 && mkdir {work}/{group}")
            h14.copy(*(TOPICS/group/name for name in names), f"{target}:{work}/{group}/")
        code = "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
        port = int(h14.shell(target,"python3 -c "+shlex.quote(code)))
        with ExitStack() as stack:
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h20-"))
            process, ready = witness.start_daemon(db, Path(temp)/"ready.json", token, 0)
            stack.callback(h14.stop_daemon, process)
            tunnel = h15.start_tunnel(target, port, ready["port"])
            stack.callback(h15.stop_tunnel, tunnel)
            control.update(witness_start=ready, guest_port=port, tunnel_pid=tunnel.pid)
            prepared = phase(target, work, port, token, "prepare")
            control["prepare"] = prepared
            for branch in ("rollback", "uncommitted"):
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
