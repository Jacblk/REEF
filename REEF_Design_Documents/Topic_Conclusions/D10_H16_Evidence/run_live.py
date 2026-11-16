"""Coordinate the two H16 checkpoint-link cuts from the Windows host."""

import argparse
import importlib.util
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

from reply_relay import ReplyRelay

HERE = Path(__file__).resolve().parent
H15 = HERE.parent / "D10_H15_Evidence"
spec = importlib.util.spec_from_file_location("h15_controller", H15 / "run_live.py")
h15 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h15)
h14 = h15.h14
FILES = {**h15.FILES, HERE.name: ("boundary_service.py", "run_probe.py")}
BRANCHES = ("lost-ack", "after-recheck")


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"]
    if branch is not None:
        args.append(branch)
    command = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
               f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
               "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, command, data=token+"\n", timeout=145))


def last_write_event(db, domain, operation):
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT * FROM events WHERE branch=? AND op=? ORDER BY seq DESC LIMIT 1",
                                 (domain, operation)).fetchone())


def wait_marker(target, marker, job):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if job.done():
            raise RuntimeError(f"Guest stopped before the cut: {job.result()}")
        output = h14.shell(target, f"if test -f {marker}; then cat {marker}; fi")
        if output:
            return json.loads(output)
        time.sleep(0.04)
    raise TimeoutError("Guest cut marker did not arrive")


def verify_boundary(db, domain, branch, marker, relay):
    before = h15.host_observe(db, domain)
    anchor = before["anchor"]
    guest = marker["domain_visible"]
    confirmed = branch == "lost-ack"
    assert marker["branch"] == branch and marker["domain_id"] == domain == anchor["branch"]
    assert anchor["generation"] == int(confirmed) and bool(anchor["pending"]) == (not confirmed)
    assert before["requests"]["begin"] == 1 and before["requests"].get("finish", 0) == int(confirmed)
    assert guest["domain"]["commitment_count"] == len(guest["domain"]["receipts"]) == int(confirmed)
    assert guest["domain"]["offers"]["I1"] == ("accepted" if confirmed else "open")
    assert guest["local_checkpoint"]["generation"] == 0
    for key in ("generation", "pending", "digest", "visibility"):
        assert marker["external"][key] == anchor[key]
    assert anchor["digest"] == guest["domain"]["domain_digest"]
    if confirmed:
        assert relay.held.is_set() and not relay.discarded.is_set()
        held = relay.record
        assert held["domain"] == domain and held["external_reply"] == marker["external"]
        assert held["http_status_from_witness"] == 200 and held["upstream_reply_bytes"] > 0
        assert held["downstream_reply_bytes"] == 0
    return before


def interrupt(target, work, port, token, db, witness_port, relay, tunnel, branch, domain):
    area = work + "/test/" + branch
    with ThreadPoolExecutor(max_workers=1) as jobs:
        job = jobs.submit(phase, target, work, port, token, "interrupt", branch)
        try:
            marker = wait_marker(target, area+"/at-cut.json", job)
            before = verify_boundary(db, domain, branch, marker, relay)
            assert tunnel.poll() is None and h14.reachable(witness_port)
            evidence = {"branch": branch, "domain": domain, "guest_at_cut": marker, "host_before_cut": before,
                        "host_write_event_at_cut": last_write_event(db, domain, "finish" if branch=="lost-ack" else "begin"),
                        "tunnel_pid": tunnel.pid, "cut_requested_utc": h14.utc()}
            h15.stop_tunnel(tunnel)
            h15.wait_port(target, port, False)
            evidence["guest_port_down_utc"] = h14.utc()
            assert h14.reachable(witness_port)
            if branch == "lost-ack":
                relay.discard.set()
                assert relay.discarded.wait(timeout=4) and relay.record["controller_requested_discard"]
                evidence["lost_reply"] = dict(relay.record)
            h14.shell(target, f"touch {area}/link-down")
            evidence["guest_interrupt"] = job.result(timeout=65)
            after = h15.host_observe(db, domain)
            assert after["anchor"] == before["anchor"] and after["requests"] == before["requests"]
            assert h14.reachable(witness_port) and not h15.remote_port_available(target, port)
            evidence.update(host_after_settlement=after, witness_listener_up=True, guest_forward_down=True)
            return evidence
        finally:
            if not job.done():
                h14.shell(target, f"if test -d {area}; then touch {area}/link-down; fi")


def archive(target, output):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db = output / "external-checkpoint.sqlite"
    token = secrets.token_urlsafe(40)
    control = {"started_utc": h14.utc(), "host": platform.node(), "os": platform.platform(),
               "external_checkpoint": str(db), "cuts": [], "completed": False}
    sources = [HERE.parent / group / name for group,names in FILES.items() for name in names]
    sources += [h15.H14/"host_witness.py", h15.H14/"run_live.py", H15/"run_live.py",
                HERE/"reply_relay.py", HERE/"run_live.py"]
    control["source_sha256"] = {p.relative_to(HERE.parent).as_posix(): h14.sha(p) for p in sources}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h16.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h16\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected SSH scratch path")
    witness = tunnel = None
    try:
        control["guest"] = {key: h14.shell(target, cmd) for key,cmd in
                            (("host","hostname"), ("virtualization","systemd-detect-virt"),
                             ("filesystem","findmnt -n -o FSTYPE -T /var/tmp"), ("user","id -un"))}
        for group, names in FILES.items():
            h14.shell(target, f"umask 077 && mkdir {work}/{group}")
            h14.copy(*(HERE.parent/group/name for name in names), f"{target}:{work}/{group}/")
        port_code = "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
        port = int(h14.shell(target, "python3 -c "+shlex.quote(port_code)))
        with tempfile.TemporaryDirectory(prefix="reef-h16-") as temp:
            witness, ready = h14.start_daemon(db, Path(temp)/"ready.json", token, 0)
            control["witness_start"] = ready
            control["guest_port"] = port
            with ReplyRelay(ready["port"]) as relay:
                control["relay_port"] = relay.port
                tunnel = h15.start_tunnel(target, port, relay.port)
                prepare = phase(target, work, port, token, "prepare")
                control["prepare"] = prepare
                relay.arm(prepare["domains"]["lost-ack"])
                for branch in BRANCHES:
                    domain = prepare["domains"][branch]
                    cut = interrupt(target, work, port, token, db, ready["port"], relay, tunnel, branch, domain)
                    control["cuts"].append(cut)
                    tunnel = h15.start_tunnel(target, port, relay.port)
                    cut.update(new_tunnel_pid=tunnel.pid, reconnected_utc=h14.utc())
                    cut["reconnect"] = phase(target, work, port, token, "reconnect", branch)
                    cut["host_final"] = h15.host_observe(db, domain)
                control["report"] = phase(target, work, port, token, "report")
                assert witness.poll() is None
            h14.copy(f"{target}:{work}/test/results.json", output/"results.json")
            digest = h14.shell(target, f"sha256sum {work}/test/results.json").split()[0]
            assert h14.sha(output/"results.json") == digest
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
            h14.shell(target,"python3 -c "+shlex.quote(cleanup)+" "+shlex.quote(work))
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
