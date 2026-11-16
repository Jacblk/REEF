"""Run H17 on reef with one continuously connected external checkpoint."""

import argparse
import importlib.util
import json
import platform
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H15 = TOPICS / "D10_H15_Evidence"
spec = importlib.util.spec_from_file_location("h15_controller", H15 / "run_live.py")
h15 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h15)
h14 = h15.h14
FILES = {**h15.FILES, "D10_H16_Evidence": ("boundary_service.py", "run_probe.py"),
         HERE.name: ("run_probe.py",)}
BRANCHES = ("precommit", "postcommit")


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    cmd = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
           f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
           "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, cmd, data=token+"\n", timeout=135))


def wait_for_writer(target, area, job):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        if job.done():
            raise RuntimeError(f"Guest terminated before the requested barrier: {job.result()}")
        reply = h14.shell(target, f"if test -f {area}/at-kill.json; then cat {area}/at-kill.json; fi")
        if reply:
            return json.loads(reply)
        time.sleep(0.06)
    raise TimeoutError("Guest writer did not reach its barrier")


def verify_boundary(marker, sampled, branch, domain):
    anchor = sampled["anchor"]
    point = marker["point"]
    external = marker["external"]
    state = marker["domain_visible"]
    committed = branch == "postcommit"
    assert marker["branch"] == branch and marker["domain_id"] == domain == anchor["branch"]
    assert anchor["generation"] == 0 and anchor["pending"] == 1
    assert sampled["requests"]["begin"] == 1 and sampled["requests"].get("finish", 0) == 0
    assert all(external[k] == anchor[k] for k in ("generation", "pending", "digest", "visibility"))
    assert [(e["op"], e["ok"]) for e in point["rpc_trace"]] == [("read", True), ("begin", True), ("read", True)]
    assert point["rpc_trace"][-1]["digest"] == anchor["digest"] and point["rpc_trace"][-1]["pending"]
    assert state["local_checkpoint"]["generation"] == 0 and state["local_checkpoint"]["digest"] == anchor["digest"]
    app = state["domain"]
    assert app["commitment_count"] == len(app["receipts"]) == int(committed)
    assert app["commitments"] == ({"I1": "C1"} if committed else {})
    assert app["offers"]["I1"] == ("accepted" if committed else "open")
    assert (app["domain_digest"] != anchor["digest"]) == committed
    journal = marker["journal"]
    assert journal["reservation_retained"] and not journal["rollback_completed"] and journal["resolved"] is None
    assert point["observer_point"] == ("postcommit" if committed else "after-recheck")
    if not committed:
        assert point["validated_reservation"]["validated"] and point["validated_reservation"]["transaction_open"]


def kill_writer(target, work, port, token, db, tunnel, ready, branch, domain):
    area = work + "/test/" + branch
    with ThreadPoolExecutor(max_workers=1) as jobs:
        job = jobs.submit(phase, target, work, port, token, "kill", branch)
        marker = wait_for_writer(target, area, job)
        before = h15.host_observe(db, domain)
        verify_boundary(marker, before, branch, domain)
        pid = marker["point"]["writer_pid"]
        assert type(pid) is int and pid > 1
        proc_fields = h14.shell(target, f"ps -p {pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(proc_fields[0]) == pid and proc_fields[2][0] != "Z" and proc_fields[3].startswith("python")
        assert tunnel.poll() is None and h15.remote_port_available(target, port) and h14.reachable(ready["port"])
        when = h14.utc()
        # The guest supervisor signals only its own still-blocked child. This does
        # not release that child to execute the next line of the transaction.
        h14.shell(target, f"touch {area}/kill-now")
        result = job.result(timeout=75)
        after = h15.host_observe(db, domain)
        assert before["anchor"] == after["anchor"]
        assert after["requests"]["begin"] == 1 and after["requests"].get("finish", 0) == 0
        assert tunnel.poll() is None and h15.remote_port_available(target, port) and h14.reachable(ready["port"])
        return {"branch": branch, "domain": domain, "guest_at_kill": marker, "guest_ps_before_signal": proc_fields,
                "host_before_kill": before, "kill_requested_utc": when, "kill_phase": result,
                "host_after_wait": after, "same_tunnel_pid": tunnel.pid, "same_witness_pid": ready["pid"]}


def archive(target, output):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db = output / "external-checkpoint.sqlite"
    token = secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", H15/"run_live.py", HERE/"run_live.py"]
    control = {"started_utc": h14.utc(), "host": platform.node(), "os": platform.platform(),
               "external_checkpoint": str(db), "terminations": [], "completed": False,
               "source_sha256": {p.relative_to(TOPICS).as_posix(): h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h17.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h17\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected SSH scratch path")
    witness = tunnel = None
    try:
        control["guest"] = {key: h14.shell(target, command) for key,command in
                            (("hostname","hostname"), ("user","id -un"), ("virtualization","systemd-detect-virt"),
                             ("filesystem","findmnt -n -o FSTYPE -T /var/tmp"))}
        for group, names in FILES.items():
            h14.shell(target, f"umask 077 && mkdir {work}/{group}")
            h14.copy(*(TOPICS/group/name for name in names), f"{target}:{work}/{group}/")
        port_code = "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
        port = int(h14.shell(target, "python3 -c "+shlex.quote(port_code)))
        with tempfile.TemporaryDirectory(prefix="reef-h17-") as temp:
            witness, ready = h14.start_daemon(db, Path(temp)/"ready.json", token, 0)
            tunnel = h15.start_tunnel(target, port, ready["port"])
            control.update(witness_start=ready, guest_port=port, tunnel_pid=tunnel.pid)
            prepared = phase(target, work, port, token, "prepare")
            control["prepare"] = prepared
            for branch in BRANCHES:
                domain = prepared["domains"][branch]
                record = kill_writer(target, work, port, token, db, tunnel, ready, branch, domain)
                control["terminations"].append(record)
                record["restart"] = phase(target, work, port, token, "restart", branch)
                record["host_after_restart_tests"] = h15.host_observe(db, domain)
            control["report"] = phase(target, work, port, token, "report")
            assert witness.poll() is None and tunnel.poll() is None
            h14.copy(f"{target}:{work}/test/results.json", output/"results.json")
            digest = h14.shell(target, f"sha256sum {work}/test/results.json").split()[0]
            assert digest == h14.sha(output/"results.json")
            control["guest_results_sha256"] = digest
            control["completed"] = True
    except Exception as exc:
        control["error"] = str(exc).replace(token, "[redacted]")
        trace = work + "/test/transcript.json"
        if h14.shell(target, f"if test -f {trace}; then echo yes; fi") == "yes":
            h14.copy(f"{target}:{trace}", output/"interrupted-results.json")
        raise
    finally:
        if tunnel and tunnel.poll() is None:
            h15.stop_tunnel(tunnel)
        if witness:
            h14.stop_daemon(witness)
        try:
            if db.exists():
                subprocess.run([sys.executable, "-B", str(h15.H14/"host_witness.py"), "--db", str(db),
                                "--export", str(output/"host-record.json")], check=True)
                control["final_database_sha256"] = h14.sha(db)
            cleanup = ("from pathlib import Path; import os,sys,shutil; p=Path(sys.argv[1]); "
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
    opts = parser.parse_args()
    archive(opts.target, opts.new_output)
