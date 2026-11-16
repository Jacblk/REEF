"""Run the H18 proof and custody controls on reef with a Windows-hosted checkpoint."""

import argparse
import importlib.util
import json
import platform
import re
import secrets
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H17 = TOPICS / "D10_H17_Evidence"
spec = importlib.util.spec_from_file_location("h17_controller", H17 / "run_live.py")
h17 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h17)
h14, h15 = h17.h14, h17.h15
FILES = {**h17.FILES, HERE.name: ("proof_service.py", "run_probe.py")}
BRANCHES = ("verified", "missing", "committed")


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    cmd = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
           f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
           "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, cmd, data=token+"\n", timeout=130))


def wait_at(target, path, job):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if job.done():
            raise RuntimeError(f"Guest phase ended before barrier: {job.result()}")
        value = h14.shell(target, f"if test -f {path}; then cat {path}; fi")
        if value:
            return json.loads(value)
        time.sleep(0.06)
    raise TimeoutError("Guest barrier did not appear")


def host_claim(db, domain):
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT claim_hash FROM anchors WHERE branch=?", (domain,)).fetchone()[0]


def check_marker(marker, domain, branch, snapshot):
    assert marker["domain_id"] == domain == snapshot["anchor"]["branch"] and marker["branch"] == branch
    for field in ("digest", "visibility", "generation", "pending"):
        assert marker["external"][field] == snapshot["anchor"][field]


def run_branch(target, work, port, token, db, tunnel, ready, branch, domain):
    area = work + "/test/" + branch
    positive = branch == "committed"
    missing = branch == "missing"
    with ThreadPoolExecutor(max_workers=1) as pool:
        kill = pool.submit(phase, target, work, port, token, "kill", branch)
        at_kill = wait_at(target, area+"/at-kill.json", kill)
        before = h15.host_observe(db, domain)
        check_marker(at_kill, domain, branch, before)
        original_claim = host_claim(db, domain)
        assert original_claim and before["anchor"]["generation"] == 0
        assert before["requests"]["begin"] == 1 and before["requests"].get("finish", 0) == 0
        point, app = at_kill["point"], at_kill["domain_visible"]["domain"]
        assert point["observer_point"] == ("postcommit" if positive else "after-recheck")
        assert [(x["op"], x["ok"]) for x in point["rpc_trace"]] == [("read", True), ("begin", True), ("read", True)]
        assert point["rpc_trace"][-1]["pending"] and point["rpc_trace"][-1]["digest"] == before["anchor"]["digest"]
        if not positive:
            assert point["validated_reservation"]["validated"] and point["validated_reservation"]["transaction_open"]
        assert app["commitments"] == ({"I1": "C1"} if positive else {}) and len(app["receipts"]) == int(positive)
        assert app["offers"]["I1"] == ("accepted" if positive else "open")
        assert (app["domain_digest"] != before["anchor"]["digest"]) == positive
        assert at_kill["proof"]["authenticated"] and at_kill["proof"]["state"] == ("committed" if positive else "prepared")
        pid = point["writer_pid"]
        assert type(pid) is int and pid > 1
        process = h14.shell(target, f"ps -p {pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(process[0]) == pid and process[2][0] != "Z" and process[3].startswith("python")
        assert tunnel.poll() is None and h15.remote_port_available(target, port) and h14.reachable(ready["port"])
        sent = h14.utc()
        h14.shell(target, f"touch {area}/kill-now")
        kill_result = kill.result(timeout=70)
        after = h15.host_observe(db, domain)
        same_claim = host_claim(db, domain) == original_claim
        assert same_claim and after["anchor"] == before["anchor"] and after["requests"].get("finish", 0) == 0
        restart = pool.submit(phase, target, work, port, token, "restart", branch)
        marker = wait_at(target, area+"/at-resolution.json", restart)
        resolution = h15.host_observe(db, domain)
        check_marker(marker, domain, branch, resolution)
        anchor = resolution["anchor"]
        claim_now = host_claim(db, domain)
        assert resolution["requests"]["begin"] == 1 and resolution["requests"].get("finish", 0) == int(not missing)
        assert anchor["generation"] == int(positive) and bool(anchor["pending"]) == missing
        assert anchor["digest"] == (app["domain_digest"] if positive else before["anchor"]["digest"])
        assert (claim_now == original_claim if missing else claim_now is None)
        expected = {"missing": "Outcome unknown.", "verified": "Original acceptance did not commit.",
                    "committed": "Original acceptance committed."}
        assert marker["recovery_reply"]["status"] == expected[branch]
        h14.shell(target, f"touch {area}/resolution-observed")
        restart_result = restart.result(timeout=70)
    final = h15.host_observe(db, domain)
    assert tunnel.poll() is None and h15.remote_port_available(target, port) and h14.reachable(ready["port"])
    return {"branch": branch, "domain": domain, "guest_at_kill": at_kill, "host_before_kill": before,
            "writer_ps": process, "kill_requested_utc": sent, "kill_phase": kill_result, "host_after_kill": after,
            "original_claim_survived_kill": same_claim, "guest_at_resolution": marker,
            "host_at_resolution_before_new_writes": resolution,
            "original_claim_at_resolution": "retained" if claim_now is not None else "cleared",
            "restart_phase": restart_result, "final_host": final, "tunnel_pid": tunnel.pid, "witness_pid": ready["pid"]}


def archive(target, output):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output/"external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", h17.H15/"run_live.py",
                H17/"run_live.py", HERE/"run_live.py"]
    control = {"started_utc": h14.utc(), "host": platform.node(), "os": platform.platform(), "completed": False,
               "external_checkpoint": str(db), "branches": [],
               "source_sha256": {p.relative_to(TOPICS).as_posix(): h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h18.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h18\.[A-Za-z0-9]{8}", work):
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
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h18-"))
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
    opts = parser.parse_args()
    archive(opts.target, opts.new_output)
