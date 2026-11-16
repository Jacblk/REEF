"""Kill a witness during H24 hot-journal replay, restart it, and recover the original I1 reservation."""

import argparse
import importlib.util
import json
import os
import platform
import re
import secrets
import shlex
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

import replay_boundary

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H24 = TOPICS / "D10_H24_Evidence"
sys.path.insert(0, str(H24))
try:
    spec = importlib.util.spec_from_file_location("h24_controller_for_h26", H24 / "run_live.py")
    h24 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h24)
finally:
    sys.path.pop(0)
h14, h15, h18, h19, h21 = h24.h14, h24.h15, h24.h18, h24.h19, h24.h21
witness, H20 = h24.witness, h24.H20
FILES = {**h24.FILES, HERE.name: ("run_probe.py",)}
BRANCHES = ("unsynced", "synced")


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    cmd = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
           f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
           "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, cmd, data=token+"\n", timeout=160))


def start_source(db, folder, token, port, stack):
    folder.mkdir(parents=True, exist_ok=False)
    process, ready = h24.start_witness(db, folder, token, port, "source", stack)
    return process, ready


def start_final(db, folder, token, port, stack):
    process, ready = witness.start_daemon(db, folder / "ready-final.json", token, port)
    stack.callback(h14.stop_daemon, process)
    assert ready["pid"] == process.pid and Path(ready["db_path"]).resolve() == db
    return process, ready


def verify_replay(hook, source, branch, domain):
    expected = [{
        "offset": (record["page"] - 1) * source["journal"]["page_size"],
        "amount": source["journal"]["page_size"],
        "buffer_sha256": record["original_sha256"],
    } for record in source["journal"]["records"]]
    actual = [{key: write[key] for key in ("offset", "amount", "buffer_sha256")}
              for write in hook["main_writes"]]
    assert actual == expected and actual, "Native replay writes differ from the H24 journal pages"
    assert hook["domain"] == domain and hook["cut"] == branch
    assert hook["point"] == ("after-last-journal-page-write-before-database-sync" if branch == "unsynced"
                             else "after-database-sync-before-journal-delete")
    assert hook["expected_rollback_sha256"] == source["playback"]["manual_rollback_sha256"]
    assert hook["files"]["main"]["sha256"] == source["playback"]["manual_rollback_sha256"]
    assert hook["files"]["journal"]["sha256"] == source["journal"]["sha256"]
    assert hook["native_main_sync_return"] == (None if branch == "unsynced" else 0)
    assert len(hook["main_syncs"]) == int(branch == "synced")
    if hook["main_syncs"]:
        assert hook["main_syncs"][0]["native_sync_return"] == 0
    assert not hook["native_journal_delete_called"] and hook["native_target_delete_count"] == 0
    assert hook["response_bytes_written"] == 0 and not hook["ready_published"]
    assert not hook["startup_initialization_completed"] and not hook["http_server_serving"]


def raw_files(db, journal=True):
    result = {"main.sqlite": h14.sha(db)}
    sidecar = db.with_name(db.name + "-journal")
    if journal:
        result["main.sqlite-journal"] = h14.sha(sidecar)
    return result


def run_branch(target, work, port, token, db, temp, stack, tunnel, current, branch, domain):
    source_process, source_ready = current
    folder = temp / branch
    area = f"{work}/test/{branch}"
    arm_tmp = folder / "arm-source.partial"
    h14.write_json(arm_tmp, {"domain": domain, "cut": "undecided"})
    os.replace(arm_tmp, folder / "arm-source.json")
    replay_process = final_process = None
    succeeded = False
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        original = pool.submit(phase, target, work, port, token, "original", branch)
        source_hook = h24.wait_for_hook(folder / "cut-source.json", source_process, original)
        source_observed_at = time.monotonic()
        guest = h18.wait_at(target, area + "/at-request.json", original)
        h24.verify_marker(dict(guest, branch="undecided"), source_hook, db, source_ready, "undecided", domain)
        source_archive = db.parent / f"h24-images-{branch}.zip"
        source_files = h24.capture_bytes(folder / "images-undecided", "undecided", source_archive)
        assert source_hook["files"]["main"]["sha256"] == source_files["main.sqlite"]
        assert source_hook["files"]["journal"]["sha256"] == source_files["main.sqlite-journal"]
        writer_pid = guest["writer_pid"]
        writer_ps = h14.shell(target, f"ps -p {writer_pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(writer_ps[0]) == writer_pid and writer_ps[2][0] != "Z" and writer_ps[3].startswith("python")
        source_path = db.parent / f"h24-before-witness-kill-{branch}.json"
        source_sha = h19.preserve_observation(source_path, {
            "recorded_utc": h14.utc(), "branch": branch, "domain": domain,
            "windows_hook": source_hook, "guest_at_request": guest, "writer_ps": writer_ps,
            "witness_start": source_ready, "capture_zip": source_archive.name,
            "capture_sha256": h14.sha(source_archive), "files_sha256": source_files,
        })
        assert source_process.poll() is None and not original.done()
        source_kill_time = h14.utc()
        source_process.kill()
        source_exit = source_process.wait(timeout=8)
        source_elapsed = time.monotonic() - source_observed_at
        assert source_exit != 0 and tunnel.poll() is None
        source_raw = raw_files(db)
        assert source_raw == source_files
        source_analysis = h24.inspect_capture(folder / "images-undecided", "undecided", domain,
            source_ready["instance"], guest["claim_sha256"], source_hook["receipt_sha256"])
        assert source_analysis["recovered_view"]["decision"]["status"] == "undecided"
        assert source_analysis["playback"]["matches_manual_rollback"] is True
        analysis_path = db.parent / f"h24-source-analysis-{branch}.json"
        analysis_sha = h19.preserve_observation(analysis_path, source_analysis)
        caller_phase = original.result(timeout=55)
        caller = json.loads(h14.shell(target, f"cat {area}/after-witness-death.json"))
        assert caller["writer_pid"] == writer_pid and caller["exit_status"] == 0
        assert caller["claim_sha256"] == guest["claim_sha256"] and caller["original_target"] == guest["original_target"]
        assert caller["domain_visible"] == guest["domain_visible"]
        failure = caller["transport_failure"]
        duration = (datetime.fromisoformat(failure["ended_utc"]) -
                    datetime.fromisoformat(failure["started_utc"])).total_seconds()
        assert 0 < duration < 4 and not h14.reachable(source_ready["port"])

        replay_process, replay_hook = replay_boundary.start_daemon(db, token, source_ready["port"],
            cut=branch, domain=domain, expected_sha=source_analysis["playback"]["manual_rollback_sha256"],
            marker=folder / "replay-cut.json")
        stack.callback(h14.stop_daemon, replay_process)
        replay_observed_at = time.monotonic()
        assert replay_hook["instance"] != source_ready["instance"]
        verify_replay(replay_hook, source_analysis, branch, domain)
        replay_archive = db.parent / f"replay-images-{branch}.zip"
        replay_files = h24.capture_bytes(folder / ("replay-images-" + branch), "undecided", replay_archive)
        assert replay_hook["files"]["main"]["sha256"] == replay_files["main.sqlite"]
        assert replay_hook["files"]["journal"]["sha256"] == replay_files["main.sqlite-journal"]
        replay_path = db.parent / f"before-replay-kill-{branch}.json"
        replay_sha = h19.preserve_observation(replay_path, {
            "recorded_utc": h14.utc(), "branch": branch, "domain": domain,
            "source_observation_file": source_path.name, "source_observation_sha256": source_sha,
            "source_analysis_file": analysis_path.name, "source_analysis_sha256": analysis_sha,
            "replay_hook": replay_hook, "guest_after_source_witness_death": caller,
            "capture_zip": replay_archive.name, "capture_sha256": h14.sha(replay_archive),
            "files_sha256": replay_files,
        })
        assert replay_process.poll() is None
        replay_kill_time = h14.utc()
        replay_process.kill()
        replay_exit = replay_process.wait(timeout=8)
        replay_elapsed = time.monotonic() - replay_observed_at
        assert replay_exit != 0 and tunnel.poll() is None
        replay_raw = raw_files(db)
        assert replay_raw == replay_files and not h14.reachable(source_ready["port"])

        final_process, final_ready = start_final(db, folder, token, source_ready["port"], stack)
        assert final_ready["db_path"] == source_ready["db_path"]
        assert final_ready["witness_id"] == source_ready["witness_id"]
        assert final_ready["port"] == source_ready["port"]
        assert final_ready["instance"] not in {source_ready["instance"], replay_hook["instance"]}
        assert final_process.pid != replay_process.pid and tunnel.poll() is None
        reopened = h24.observe(db, domain)
        assert reopened["decision"] == source_analysis["recovered_view"]["decision"]
        assert reopened["claim_sha256"] == guest["claim_sha256"]
        assert all(reopened["checkpoint"]["anchor"][key] == source_analysis["recovered_view"]["anchor"][key]
                   for key in ("digest", "generation", "pending", "visibility"))
        assert reopened["checkpoint"]["requests"]["begin_accept"] == 1
        assert not db.with_name(db.name + "-journal").exists()
        audit_reopened = h24.read_original_audit(db, domain, source_ready["instance"])
        assert audit_reopened == []
        restart = pool.submit(phase, target, work, port, token, "restart", branch)
        resolved = h18.wait_at(target, area + "/at-resolution.json", restart)
        observed = h24.observe(db, domain)
        h18.check_marker(resolved, domain, branch, observed["checkpoint"])
        h21.check_resolution(resolved, observed["checkpoint"], reopened["decision"], observed["decision"], False)
        assert observed["decision"]["status"] == "aborted" and observed["claim_sha256"] is None
        h14.shell(target, f"touch {area}/resolution-observed")
        restarted = restart.result(timeout=75)
        final = h24.observe(db, domain)
        assert final["decision"] == observed["decision"] and final["claim_sha256"] is None
        assert final["checkpoint"]["anchor"]["generation"] == 1
        assert final["checkpoint"]["anchor"]["pending"] == 0
        assert h24.read_original_audit(db, domain, source_ready["instance"]) == []
        result = {
            "branch": branch, "domain": domain,
            "source_observation_file": source_path.name, "source_observation_sha256": source_sha,
            "source_analysis_file": analysis_path.name, "source_analysis_sha256": analysis_sha,
            "source_killed_witness": source_ready, "source_kill_requested_utc": source_kill_time,
            "source_termination_method": "Windows Popen.kill / TerminateProcess",
            "source_exit_code": source_exit,
            "source_seconds_from_hook_to_exit": source_elapsed,
            "original_phase": caller_phase, "guest_after_source_witness_death": caller,
            "guest_failed_rpc_seconds": duration, "source_raw_files_while_down": source_raw,
            "replay_observation_file": replay_path.name, "replay_observation_sha256": replay_sha,
            "replay_killed_witness": {key: replay_hook[key] for key in
                ("pid", "instance", "port", "db_path", "point", "expected_rollback_sha256")},
            "replay_kill_requested_utc": replay_kill_time,
            "replay_termination_method": "Windows Popen.kill / TerminateProcess",
            "replay_exit_code": replay_exit, "replay_seconds_from_hook_to_exit": replay_elapsed,
            "replay_raw_files_while_down": replay_raw,
            "restarted_witness": final_ready, "windows_after_second_restart": reopened,
            "audit_on_second_restart": audit_reopened, "journal_absent_after_second_restart": True,
            "port_closed_while_replay_witness_down": True,
            "guest_at_resolution": resolved, "windows_at_resolution_before_new_writes": observed,
            "restart_phase": restarted, "final_windows": final,
        }
        succeeded = True
        return (final_process, final_ready), result
    finally:
        if not succeeded:
            for process in (source_process, replay_process, final_process):
                if process is not None and process.poll() is None:
                    process.kill()
                    process.wait(timeout=8)
        pool.shutdown(wait=True)


def archive(target, output):
    if os.name != "nt":
        raise RuntimeError("H26 requires the Windows witness host")
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output / "external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS / group / name for group, names in FILES.items() for name in names]
    sources += [h24.h15.H14 / "host_witness.py", h24.h15.H14 / "run_live.py",
                h24.h18.h17.H15 / "run_live.py", h24.h18.H17 / "run_live.py",
                h24.h19.H18 / "run_live.py", h24.h20.H19 / "run_live.py", H20 / "run_live.py",
                h24.H21 / "run_live.py", H20 / "decision_witness.py",
                TOPICS / "D10_H22_Evidence" / "witness_boundary.py",
                TOPICS / "D10_H23_Evidence" / "witness_boundary.py",
                H24 / "run_live.py", H24 / "witness_boundary.py", H24 / "journal_vfs.py",
                H24 / "page_evidence.py", HERE / "run_live.py", HERE / "replay_boundary.py",
                HERE / "replay_vfs.py"]
    sources = list(dict.fromkeys(sources))
    control = {"started_utc": h14.utc(), "host": platform.node(), "os": platform.platform(),
               "completed": False, "external_checkpoint": str(db), "branches": [],
               "source_sha256": {p.relative_to(TOPICS).as_posix(): h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h26.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h26\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected SSH scratch directory")
    try:
        control["guest"] = {key: h14.shell(target, cmd) for key, cmd in
            (("hostname", "hostname"), ("user", "id -un"),
             ("virtualization", "systemd-detect-virt"), ("filesystem", "findmnt -n -o FSTYPE -T /var/tmp"))}
        guest_sources = [f"{group}/{name}" for group, names in FILES.items() for name in names]
        for group, names in FILES.items():
            h14.shell(target, f"umask 077 && mkdir {work}/{group}")
            h14.copy(*(TOPICS / group / name for name in names), f"{target}:{work}/{group}/")
        uploaded = h14.shell(target, f"cd {work} && sha256sum " + shlex.join(guest_sources))
        guest_hashes = dict(reversed(line.split(None, 1)) for line in uploaded.splitlines())
        assert guest_hashes == {name: control["source_sha256"][name] for name in guest_sources}
        control["uploaded_source_sha256"] = guest_hashes
        code = "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
        port = int(h14.shell(target, "python3 -c " + shlex.quote(code)))
        with ExitStack() as stack:
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h26-")))
            current = start_source(db, temp / BRANCHES[0], token, 0, stack)
            process, ready = current
            tunnel = h15.start_tunnel(target, port, ready["port"])
            stack.callback(h15.stop_tunnel, tunnel)
            control.update(witness_start=ready, guest_port=port, tunnel_pid=tunnel.pid)
            prepared = phase(target, work, port, token, "prepare")
            control["prepare"] = prepared
            for index, branch in enumerate(BRANCHES):
                if index:
                    h14.stop_daemon(current[0])
                    assert not h14.reachable(ready["port"])
                    current = start_source(db, temp / branch, token, ready["port"], stack)
                domain = prepared["domains"][branch]
                current, result = run_branch(target, work, port, token, db, temp, stack, tunnel, current, branch, domain)
                control["branches"].append(result)
                print(json.dumps({"branch": branch, "recovery": result["guest_at_resolution"]["recovery_reply"],
                                  "generation": result["final_windows"]["checkpoint"]["anchor"]["generation"]}), flush=True)
            control["report"] = phase(target, work, port, token, "report")
            assert current[0].poll() is None and tunnel.poll() is None
            h14.copy(f"{target}:{work}/test/results.json", output / "results.json")
            digest = h14.shell(target, f"sha256sum {work}/test/results.json").split()[0]
            assert digest == h14.sha(output / "results.json")
            control.update(guest_results_sha256=digest, completed=True)
    except Exception as exc:
        control["error"] = str(exc).replace(token, "[redacted]")
        trace = work + "/test/transcript.json"
        if h14.shell(target, f"if test -f {trace}; then echo yes; fi") == "yes":
            h14.copy(f"{target}:{trace}", output / "interrupted-results.json")
        raise
    finally:
        try:
            if db.exists():
                witness.export(db, output / "host-record.json")
                control["final_database_sha256"] = h14.sha(db)
            cleanup = ("from pathlib import Path; import sys,os,shutil; p=Path(sys.argv[1]); "
                       "assert p==p.resolve() and p.parent==Path('/var/tmp') and p.stat().st_uid==os.getuid(); "
                       "shutil.rmtree(p); assert not p.exists()")
            h14.shell(target, "python3 -c " + shlex.quote(cleanup) + " " + shlex.quote(work))
            control["guest_scratch_removed"] = True
        finally:
            control["ended_utc"] = h14.utc()
            h14.write_json(output / "run-control.json", control)
    print(json.dumps({"output": str(output), "completed": True, "guest_sha256": digest}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("new_output", type=Path)
    opts = parser.parse_args()
    archive(opts.target, opts.new_output)
