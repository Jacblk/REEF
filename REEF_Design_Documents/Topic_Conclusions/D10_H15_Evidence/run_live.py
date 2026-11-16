"""Cut the checkpoint SSH tunnel at two measured barriers, leaving management SSH up."""

import argparse
import json
import os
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
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
H14 = HERE.parent / "D10_H14_Evidence"
import importlib.util

spec = importlib.util.spec_from_file_location("h14_controller", H14 / "run_live.py")
h14 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h14)
FILES = {
    **h14.SOURCE_GROUPS,
    "D10_H15_Evidence": ("pending_service.py", "run_probe.py"),
}


def remote_port_available(target, port):
    code = ("import socket; s=socket.socket(); s.settimeout(1); "
            f"print(s.connect_ex(('127.0.0.1',{port}))); s.close()")
    return h14.shell(target, "python3 -c " + shlex.quote(code)) == "0"


def wait_port(target, port, listening):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if remote_port_available(target, port) == listening:
            return
        time.sleep(0.1)
    raise RuntimeError(f"Forwarding port did not reach listening={listening}")


def stop_tunnel(tunnel):
    if tunnel.poll() is None:
        tunnel.terminate()
    tunnel.wait(timeout=6)
    tunnel.stderr.close()


def start_tunnel(target, guest_port, host_port):
    forward = f"127.0.0.1:{guest_port}:127.0.0.1:{host_port}"
    tunnel = subprocess.Popen(["ssh", *h14.SSH_OPTIONS, "-N", "-T", "-R", forward, target],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        wait_port(target, guest_port, True)
        if tunnel.poll() is not None:
            raise RuntimeError("Forwarding process exited: " + tunnel.stderr.read().decode(errors="replace"))
        return tunnel
    except BaseException:
        stop_tunnel(tunnel)
        raise


def host_observe(db, domain=None):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        selector = "branch=?" if domain is not None else "claim_hash IS NOT NULL"
        args = (domain,) if domain is not None else ()
        rows = conn.execute("SELECT branch,generation,digest,visibility,claim_hash IS NOT NULL AS pending "
                            "FROM anchors WHERE " + selector, args).fetchall()
        if len(rows) != 1:
            raise RuntimeError("Expected exactly one branch at the reservation barrier")
        row = dict(rows[0])
        result = dict(conn.execute("SELECT op,count(*) FROM events WHERE branch=? GROUP BY op", (row["branch"],)))
        return {"utc": h14.utc(), "anchor": row, "requests": result}


def phase(target, work, port, token, action, branch=""):
    args = [action, work + "/test"] + ([branch] if branch else [])
    command = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
               f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/D10_H15_Evidence; "
               "python3 -B run_probe.py " + shlex.join(args))
    return h14.shell(target, command, data=token+"\n", timeout=145)


def cut_link(target, work, db, branch, port, host_port, token, tunnel):
    directory = work + "/test/" + branch
    marker = directory + "/at-cut.json"
    release = directory + "/link-down"
    with ThreadPoolExecutor(max_workers=1) as jobs:
        result = jobs.submit(phase, target, work, port, token, "interrupt", branch)
        try:
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                if result.done():
                    raise RuntimeError("Writer exited before reaching the barrier: " + result.result())
                observed = h14.shell(target, f"if test -f {marker}; then cat {marker}; fi")
                if observed:
                    break
                time.sleep(0.12)
            else:
                raise TimeoutError("The guest did not reach its transaction barrier")
            before = host_observe(db)
            anchor = before["anchor"]
            assert anchor["pending"] == 1 and anchor["generation"] == 0
            assert before["requests"].get("begin") == 1 and before["requests"].get("finish", 0) == 0
            assert remote_port_available(target, port) and h14.reachable(host_port)
            ended_pid = tunnel.pid
            stop_tunnel(tunnel)
            wait_port(target, port, False)
            assert h14.reachable(host_port)
            disconnected = h14.utc()
            h14.shell(target, f"touch {release}")
            guest_summary = result.result(timeout=55)
            after = host_observe(db, anchor["branch"])
            assert before["anchor"] == after["anchor"] and before["requests"] == after["requests"]
            assert h14.reachable(host_port) and not remote_port_available(target, port)
            return {"branch": branch, "at_cut": json.loads(observed), "domain": anchor["branch"],
                    "host_before_cut": before, "guest_link_confirmed_down_utc": disconnected,
                    "terminated_tunnel_pid": ended_pid, "guest_forwarding_port_down": True,
                    "host_listener_still_up": True, "host_after_writer_settlement": after,
                    "guest_interrupt_phase": guest_summary}
        finally:
            if not result.done():
                h14.shell(target, f"if test -d {directory}; then touch {release}; fi")


def archive(target, output):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db = output / "external-checkpoint.sqlite"
    token = secrets.token_urlsafe(40)
    control = {"started_utc": h14.utc(), "host": platform.node(), "os": platform.platform(),
               "external_checkpoint": str(db), "cuts": [], "source_sha256": {}}
    for group, names in FILES.items():
        for name in names:
            control["source_sha256"][f"{group}/{name}"] = h14.sha(HERE.parent / group / name)
    for path in [H14/"host_witness.py", H14/"run_live.py", HERE/"run_live.py"]:
        control["source_sha256"][str(path.relative_to(HERE.parent)).replace(os.sep,"/")] = h14.sha(path)
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h15.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h15\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected remote work path")
    witness = tunnel = None
    try:
        control["guest"] = {key: h14.shell(target, command) for key,command in
                            (("host", "hostname"), ("virtualization", "systemd-detect-virt"),
                             ("filesystem", "findmnt -n -o FSTYPE -T /var/tmp"), ("user", "id -un"))}
        for group, names in FILES.items():
            h14.shell(target, f"umask 077 && mkdir {work}/{group}")
            h14.copy(*(HERE.parent/group/name for name in names), f"{target}:{work}/{group}/")
        port_code = "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
        port = int(h14.shell(target, "python3 -c "+shlex.quote(port_code)))
        with tempfile.TemporaryDirectory(prefix="reef-h15-") as temp:
            witness, ready = h14.start_daemon(db, Path(temp)/"ready.json", token, 0)
            control["witness_start"] = ready
            control["guest_loopback_port"] = port
            tunnel = start_tunnel(target, port, ready["port"])
            control["prepare"] = phase(target, work, port, token, "prepare")
            for branch in ("postcommit", "precommit"):
                cut = cut_link(target, work, db, branch, port, ready["port"], token, tunnel)
                control["cuts"].append(cut)
                tunnel = start_tunnel(target, port, ready["port"])
                cut["reconnected_utc"] = h14.utc()
                cut["new_tunnel_pid"] = tunnel.pid
                cut["reconnect_phase"] = phase(target, work, port, token, "reconnect", branch)
                cut["host_after_recovery_tests"] = host_observe(db, cut["domain"])
            control["report"] = phase(target, work, port, token, "report")
            h14.copy(f"{target}:{work}/test/results.json", output/"results.json")
            digest = h14.shell(target, f"sha256sum {work}/test/results.json").split()[0]
            assert digest == h14.sha(output/"results.json")
            control["guest_results_sha256"] = digest
            assert witness.poll() is None
        control["completed"] = True
    except Exception as exc:
        control.update(completed=False, error=str(exc).replace(token, "[redacted]"))
        trace = f"{work}/test/transcript.json"
        if h14.shell(target, f"if test -f {trace}; then echo yes; fi") == "yes":
            h14.copy(f"{target}:{trace}", output/"interrupted-results.json")
        raise
    finally:
        if tunnel and tunnel.poll() is None:
            stop_tunnel(tunnel)
        if witness:
            h14.stop_daemon(witness)
        try:
            if db.exists():
                subprocess.run([sys.executable, "-B", str(H14/"host_witness.py"), "--db", str(db),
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
    print(json.dumps({"output":str(output), "completed":control["completed"], "sha256":digest}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("new_output", type=Path)
    args = parser.parse_args()
    archive(args.target, args.new_output)
