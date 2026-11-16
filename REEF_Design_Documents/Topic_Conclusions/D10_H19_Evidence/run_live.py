"""Keep the H19 historical observations on Windows while reef restores its guest state."""

import argparse
import importlib.util
import json
import os
import platform
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H18 = TOPICS / "D10_H18_Evidence"
spec = importlib.util.spec_from_file_location("h18_controller", H18 / "run_live.py")
h18 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h18)
h14, h15 = h18.h14, h18.h15
FILES = {**h18.FILES, HERE.name: ("snapshot.py", "run_probe.py")}
BRANCHES = ("rollback", "uncommitted")


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    command = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
               f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
               "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, command, data=token+"\n", timeout=160))


def preserve_observation(path, record):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    assert json.loads(path.read_bytes()) == record
    return h14.sha(path)


def pending_sample(target, area, gate, job, db, domain, branch):
    guest = h18.wait_at(target, f"{area}/at-{gate}.json", job)
    host = h15.host_observe(db, domain)
    h18.check_marker(guest, domain, branch, host)
    claim = h18.host_claim(db, domain)
    assert claim is not None and guest["claim_sha256"] == claim
    assert host["anchor"]["pending"] and host["anchor"]["generation"] == 0
    assert host["requests"]["begin"] == 1 and host["requests"].get("finish", 0) == 0
    return guest, host


def run_branch(target, work, port, token, db, tunnel, ready, branch, domain):
    area = f"{work}/test/{branch}"
    committed = branch == "rollback"
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(phase, target, work, port, token, "history", branch)
        snapshot, before = pending_sample(target, area, "snapshot", job, db, domain, branch)
        point = snapshot["point"]
        pid = point["writer_pid"]
        assert type(pid) is int and pid > 1
        assert point["observer_point"] == "after-recheck" and point["validated_reservation"]["transaction_open"]
        assert point["validated_reservation"]["validated"]
        assert [(r["op"],r["ok"]) for r in point["rpc_trace"]] == [("read",True),("begin",True),("read",True)]
        assert snapshot["proof"]["authenticated"] and snapshot["proof"]["state"] == "prepared"
        state = snapshot["domain_visible"]["domain"]
        assert state["offers"]["I1"] == "open" and state["receipts"] == state["commitments"] == {}
        assert state["domain_digest"] == before["anchor"]["digest"]
        assert len(snapshot["backup_sha256"]) == len(snapshot["logical_sha256"]) == 4
        proc = h14.shell(target, f"ps -p {pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(proc[0]) == pid and proc[2][0] != "Z" and proc[3].startswith("python")
        h14.shell(target, f"touch {area}/snapshot-observed")
        truth, during = pending_sample(target, area, "truth", job, db, domain, branch)
        assert during["anchor"] == before["anchor"] and truth["claim_sha256"] == snapshot["claim_sha256"]
        assert truth["logical_sha256"] == snapshot["logical_sha256"] and truth["backup_sha256"] == snapshot["backup_sha256"]
        assert truth["point"]["writer_pid"] == pid
        assert truth["point"]["observer_point"] == ("postcommit" if committed else "after-recheck")
        app, receipt = truth["domain_visible"]["domain"], truth["verified_receipt"]
        assert truth["proof"]["authenticated"] and truth["proof"]["state"] == ("committed" if committed else "prepared")
        assert app["commitments"] == ({"I1": "C1"} if committed else {}) and len(app["receipts"]) == int(committed)
        assert app["offers"]["I1"] == ("accepted" if committed else "open")
        assert receipt["verified"] == receipt["present"] == committed
        if committed:
            assert receipt["binding"] == {"issuer": "S", "invitation": "I1", "terms": "v1", "actor": "standing",
                "operation": "accept-I1", "action": "accept", "order": 1, "tick": 8, "commitment": "C1"}
            assert receipt["sha256"] == app["receipts"]["I1"]["sha256"]
        else:
            assert receipt["binding"] is None and receipt["sha256"] is None
        observation = {"host_time_utc": h14.utc(), "domain": domain, "branch": branch,
                       "snapshot": snapshot, "host_at_snapshot": before, "history": truth, "host_at_history": during}
        path = db.parent / f"history-{branch}.json"
        history_sha = preserve_observation(path, observation)
        h14.shell(target, f"touch {area}/truth-observed")
        history_result = job.result(timeout=75)
        after_restore = h15.host_observe(db, domain)
        assert after_restore["anchor"] == before["anchor"] and after_restore["requests"].get("finish", 0) == 0
        assert after_restore["requests"]["begin"] == 1 and h18.host_claim(db, domain) == snapshot["claim_sha256"]
        restart = pool.submit(phase, target, work, port, token, "restart", branch)
        observed = h18.wait_at(target, area+"/at-resolution.json", restart)
        resolution = h15.host_observe(db, domain)
        h18.check_marker(observed, domain, branch, resolution)
        claim_now = h18.host_claim(db, domain)
        assert (claim_now == snapshot["claim_sha256"] if resolution["anchor"]["pending"] else claim_now is None)
        assert resolution["requests"]["begin"] == 1
        h14.shell(target, f"touch {area}/resolution-observed")
        restart_result = restart.result(timeout=75)
    final = h15.host_observe(db, domain)
    assert tunnel.poll() is None and h15.remote_port_available(target, port) and h14.reachable(ready["port"])
    return {"branch": branch, "domain": domain, "writer_ps": proc, "observation_file": path.name,
            "observation_sha256": history_sha, "history_phase": history_result, "host_after_restore": after_restore,
            "original_claim_survived_restore": True, "guest_at_resolution": observed,
            "host_at_resolution_before_new_writes": resolution, "original_claim_retained": claim_now is not None,
            "restart_phase": restart_result, "final_host": final, "tunnel_pid": tunnel.pid, "witness_pid": ready["pid"]}


def archive(target, output):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output/"external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", h18.h17.H15/"run_live.py",
                h18.H17/"run_live.py", H18/"run_live.py", HERE/"run_live.py"]
    control = {"started_utc": h14.utc(), "host": platform.node(), "os": platform.platform(), "completed": False,
               "external_checkpoint": str(db), "branches": [],
               "source_sha256": {p.relative_to(TOPICS).as_posix(): h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h19.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h19\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected SSH scratch directory")
    try:
        control["guest"] = {k: h14.shell(target, cmd) for k,cmd in (("hostname","hostname"), ("user","id -un"),
                            ("virtualization","systemd-detect-virt"), ("filesystem","findmnt -n -o FSTYPE -T /var/tmp"))}
        for group,names in FILES.items():
            h14.shell(target, f"umask 077 && mkdir {work}/{group}")
            h14.copy(*(TOPICS/group/name for name in names), f"{target}:{work}/{group}/")
        code = "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
        port = int(h14.shell(target, "python3 -c "+shlex.quote(code)))
        with ExitStack() as stack:
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h19-"))
            witness, ready = h14.start_daemon(db, Path(temp)/"ready.json", token, 0)
            stack.callback(h14.stop_daemon, witness)
            tunnel = h15.start_tunnel(target, port, ready["port"])
            stack.callback(h15.stop_tunnel, tunnel)
            control.update(witness_start=ready, guest_port=port, tunnel_pid=tunnel.pid)
            prepared = phase(target, work, port, token, "prepare")
            control["prepare"] = prepared
            for branch in BRANCHES:
                record = run_branch(target, work, port, token, db, tunnel, ready, branch, prepared["domains"][branch])
                control["branches"].append(record)
            control["report"] = phase(target, work, port, token, "report")
            assert witness.poll() is None and tunnel.poll() is None
            h14.copy(f"{target}:{work}/test/results.json", output/"results.json")
            digest = h14.shell(target, f"sha256sum {work}/test/results.json").split()[0]
            assert digest == h14.sha(output/"results.json")
            control.update(guest_results_sha256=digest, completed=True)
    except Exception as exc:
        control["error"] = str(exc).replace(token, "[redacted]")
        trace = work + "/test/transcript.json"
        if h14.shell(target, f"if test -f {trace}; then echo yes; fi") == "yes":
            h14.copy(f"{target}:{trace}", output/"interrupted-results.json")
        raise
    finally:
        try:
            if db.exists():
                subprocess.run([sys.executable, "-B", str(h15.H14/"host_witness.py"), "--db", str(db),
                                "--export", str(output/"host-record.json")], check=True)
                control["final_database_sha256"] = h14.sha(db)
            cleanup = ("from pathlib import Path; import sys,os,shutil; p=Path(sys.argv[1]); "
                       "assert p==p.resolve() and p.parent==Path('/var/tmp') and p.stat().st_uid==os.getuid(); "
                       "shutil.rmtree(p); assert not p.exists()")
            h14.shell(target, "python3 -c "+shlex.quote(cleanup)+" "+shlex.quote(work))
            control["guest_scratch_removed"] = True
        finally:
            control["ended_utc"] = h14.utc()
            h14.write_json(output/"run-control.json", control)
    print(json.dumps({"output": str(output), "completed": True, "guest_sha256": digest}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("new_output", type=Path)
    args = parser.parse_args()
    archive(args.target, args.new_output)
