"""Interrupt a real Windows hot-journal replay, restart again, and resolve the original I1 on reef."""

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import secrets
import shlex
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parent
H24 = TOPICS / "D10_H24_Evidence"
sys.path.insert(0, str(H24))
spec = importlib.util.spec_from_file_location("h24_controller", H24 / "run_live.py")
h24 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h24)
import replay_boundary
from replay_evidence import inspect_replay

h14, h15, h18, h19, h21, witness = h24.h14, h24.h15, h24.h18, h24.h19, h24.h21, h24.witness
FILES = {**h24.FILES, HERE.name: ("run_probe.py",)}
H24_ARCHIVE_SHA = "c0b344d9e61269f62a0f2803956bee5577bbe2e01c1cf66565ae21374f3236ea"


def phase(target, work, port, token, action, branch=None):
    args = [action, work + "/test"] + ([branch] if branch else [])
    cmd = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; export H14_WITNESS_TOKEN; "
           f"export H14_WITNESS_URL=http://127.0.0.1:{port}; cd {work}/{HERE.name}; "
           "python3 -B run_probe.py " + shlex.join(args))
    return json.loads(h14.shell(target, cmd, data=token+"\n", timeout=160))


def raw_hashes(db):
    return {"main.sqlite":h14.sha(db), "main.sqlite-journal":h14.sha(db.with_name(db.name+"-journal"))}


def terminate(process):
    assert process.poll() is None
    utc = h14.utc()
    process.kill()
    code = process.wait(timeout=8)
    assert code != 0
    return {"pid":process.pid, "termination_requested_utc":utc, "exit_code":code,
            "method":"Windows TerminateProcess"}


def interrupt_replay(db, token, port, stage, initial, hook, out, temp, stack, parked=None):
    marker = temp / "replay-cut.json"
    process, cut = replay_boundary.start_recovery(db, token, port, cut=stage, marker=marker, domain=hook["domain"])
    stack.callback(h14.stop_daemon, process)
    assert cut["pid"] == process.pid and cut["domain"] == hook["domain"] and cut["cut"] == stage
    assert cut["db_path"] == str(db) and cut["initialize_on_callback_stack"] and not cut["http_dispatch_started"]
    assert cut["initial_main_sha256"] == h14.sha(initial/"main.sqlite")
    assert cut["initial_journal_sha256"] == h14.sha(initial/"main.sqlite-journal")
    assert not cut["journal_delete_forwarded"] and cut["journal_delete_called"] == (stage=="full")
    assert cut["point"] == ("after-first-replayed-page" if stage=="partial" else "after-all-replayed-pages-before-journal-delete")
    captured = temp / f"replay-images-{stage}"
    archive = out / f"during-replay-{stage}.zip"
    hashes = h24.capture_bytes(captured, "undecided", archive)
    assert cut["files"]["main"]["sha256"] == hashes["main.sqlite"]
    assert cut["files"]["journal"]["sha256"] == hashes["main.sqlite-journal"] == cut["initial_journal_sha256"]
    marker_file = out / f"before-second-kill-{stage}.json"
    marker_sha = h19.preserve_observation(marker_file, cut)
    queries = parked() if parked else None
    death = terminate(process)
    assert raw_hashes(db) == hashes
    view = inspect_replay(initial, captured, stage, hook["domain"], hook["instance"], hook["claim_sha256"], hook["receipt_sha256"])
    native_pages = [entry["page"] for entry in cut["writes"] if entry["native_rc"] == 0 and entry["page"] in view["original_changed_pages"]]
    assert set(native_pages) == set(view["restored_pages"])
    report = out / f"replay-analysis-{stage}.json"
    analysis_sha = h19.preserve_observation(report, view)
    return {"barrier":marker_file.name, "barrier_sha256":marker_sha, "instance":cut["instance"],
            "port":cut["port"], "second_kill":death, "parked_queries":queries, "archive":archive.name,
            "archive_sha256":h14.sha(archive), "raw_hashes_after_second_kill":hashes,
            "analysis":report.name, "analysis_sha256":analysis_sha}, view


def check_reopened(db, domain, original_hook, interrupted_instance, view):
    assert not db.with_name(db.name+"-journal").exists()
    state = h24.observe(db, domain)
    assert state["decision"] == view["recovered_view"]["decision"]
    assert state["decision"]["status"] == "undecided" and state["decision"]["receipt"] is None
    assert state["claim_sha256"] == original_hook["claim_sha256"] == state["decision"]["claim_sha256"]
    anchor = state["checkpoint"]["anchor"]
    assert anchor["generation"] == 0 and anchor["pending"] == 1
    assert all(anchor[k] == view["recovered_view"]["anchor"][k] for k in ("digest","generation","pending","visibility"))
    assert not h24.read_original_audit(db, domain, original_hook["instance"])
    with witness.checkpoint.connect(db, readonly=True) as conn:
        count, = conn.execute("SELECT COUNT(*) FROM starts WHERE instance=?", (interrupted_instance,)).fetchone()
        assert count == 0
    return state


def run_branch(target, work, port, token, db, temp, stack, tunnel, current, stage, domain):
    area = f"{work}/test/{stage}"
    local = temp/stage
    original_process, ready = current
    arm = local/"arm-undecided.json"
    tmp = arm.with_suffix(".partial")
    h14.write_json(tmp, {"domain":domain,"cut":"undecided"})
    os.replace(tmp, arm)
    out = db.parent
    with ThreadPoolExecutor(max_workers=1) as pool:
        original = pool.submit(phase, target, work, port, token, "original", stage)
        hook = h24.wait_for_hook(local/"cut-undecided.json", original_process, original)
        guest = h18.wait_at(target, area+"/at-request.json", original)
        assert hook["instance"] == ready["instance"] and hook["pid"] == ready["pid"] == original_process.pid
        assert hook["domain"] == domain == guest["domain_id"] and guest["branch"] == stage
        assert hook["point"] == "before-journal-delete" and hook["vfs"]["native_delete_return"] is None
        assert hook["original_request_on_callback_stack"] and hook["response_bytes_written"] == 0
        assert hook["claim_sha256"] == guest["claim_sha256"] and hook["receipt_sha256"] == guest["original_target"]["receipt_sha"]
        assert guest["domain_visible"]["domain"]["commitment_count"] == 0 and not guest["verified_receipt"]["present"]
        pid = guest["writer_pid"]
        assert type(pid) is int and pid > 1
        ps = h14.shell(target, f"ps -p {pid} -o pid=,ppid=,stat=,comm=").split()
        assert int(ps[0]) == pid and ps[2][0] != "Z" and ps[3].startswith("python")
        initial = local/"images-undecided"
        archive = out/f"initial-hot-{stage}.zip"
        hashes = h24.capture_bytes(initial, "undecided", archive)
        assert hashes == {"main.sqlite":hook["files"]["main"]["sha256"],"main.sqlite-journal":hook["files"]["journal"]["sha256"]}
        first = out/f"before-first-kill-{stage}.json"
        first_sha = h19.preserve_observation(first, {"branch":stage,"recorded_utc":h14.utc(),"witness":ready,
            "windows_hook":hook, "guest":guest, "writer_ps":ps,"archive":archive.name,"archive_sha256":h14.sha(archive)})
        assert not original.done()
        first_death = terminate(original_process)
        assert raw_hashes(db) == hashes
        original_phase = original.result(timeout=75)
        caller = json.loads(h14.shell(target, f"cat {area}/after-witness-death.json"))
        assert caller["writer_pid"] == pid and caller["exit_status"] == 0 and caller["domain_visible"] == guest["domain_visible"]
        failure = caller["transport_failure"]
        duration = (datetime.fromisoformat(failure["ended_utc"]) - datetime.fromisoformat(failure["started_utc"])).total_seconds()
        assert 0 < duration < 4 and failure["cause_type"] in {"RemoteDisconnected","ConnectionResetError","ConnectionAbortedError","BrokenPipeError"}
        assert not h14.reachable(ready["port"]) and tunnel.poll() is None
        def query_parked():
            return phase(target, work, port, token, "replay-parked", stage)
        interrupted, view = interrupt_replay(db, token, ready["port"], stage, initial, hook, out, local, stack,
                                               parked=query_parked)
        assert interrupted["port"] == ready["port"] and not h14.reachable(ready["port"])
        outage = phase(target, work, port, token, "replay-outage", stage)
        assert raw_hashes(db) == interrupted["raw_hashes_after_second_kill"] and tunnel.poll() is None
        if stage == "partial":
            following = h24.start_witness(db, temp/"full", token, ready["port"], "undecided", stack)
        else:
            following = h24.start_witness(db, local, token, ready["port"], "recovered", stack)
        new_process, new_ready = following
        assert new_ready["witness_id"] == ready["witness_id"] and new_ready["port"] == ready["port"]
        assert new_ready["db_path"] == ready["db_path"] == str(db)
        assert len({new_process.pid, original_process.pid, interrupted["second_kill"]["pid"]}) == 3
        reopened = check_reopened(db, domain, hook, interrupted["instance"], view)
        restart = pool.submit(phase, target, work, port, token, "restart", stage)
        resolved = h18.wait_at(target, area+"/at-resolution.json", restart)
        terminal = h24.observe(db, domain)
        h18.check_marker(resolved, domain, stage, terminal["checkpoint"])
        h21.check_resolution(resolved, terminal["checkpoint"], reopened["decision"], terminal["decision"], False)
        assert terminal["claim_sha256"] is None and terminal["decision"]["status"] == "aborted"
        h14.shell(target, f"touch {area}/resolution-observed")
        restarted = restart.result(timeout=75)
    final = h24.observe(db, domain)
    assert final["decision"] == terminal["decision"] and final["claim_sha256"] is None
    assert final["checkpoint"]["anchor"]["generation"] == 1 and final["checkpoint"]["anchor"]["pending"] == 0
    assert not h24.read_original_audit(db, domain, hook["instance"])
    return following, {"stage":stage,"domain":domain,"initial_observation":first.name,"initial_observation_sha256":first_sha,
        "first_kill":first_death,"original_phase":original_phase,"caller":caller,"failed_rpc_seconds":duration,
        "interrupted_replay":interrupted,"second_outage":outage,"final_restart":new_ready,"on_reopen":reopened,
        "resolution":resolved,"windows_at_resolution":terminal,"restart_phase":restarted,"final_windows":final}


def replay_filed_h24(output):
    # Replay byte-identical copies of the actual filed H24 pair. Its former guest capability is absent.
    reference = H24/"run"/"page-images-undecided.zip"
    assert h14.sha(reference) == H24_ARCHIVE_SHA
    source = json.loads((H24/"run"/"before-witness-kill-undecided.json").read_bytes())
    hook = source["windows_hook"]
    out = output/"filed-H24"
    out.mkdir()
    control = {"source_zip":str(reference),"source_sha256":H24_ARCHIVE_SHA,"domain":hook["domain"],"stages":[]}
    with tempfile.TemporaryDirectory(prefix="reef-h25-historical-") as temp:
        root = Path(temp)
        initial = root/"original"
        initial.mkdir()
        with zipfile.ZipFile(reference) as bundle:
            for name in ("main.sqlite", "main.sqlite-journal"):
                (initial/name).write_bytes(bundle.read(name))
        for stage in ("partial","full"):
            with ExitStack() as stack:
                local = root/stage
                local.mkdir()
                db = local/"external-checkpoint.sqlite"
                for src, dst in ((initial/"main.sqlite",db),(initial/"main.sqlite-journal",db.with_name(db.name+"-journal"))):
                    dst.write_bytes(src.read_bytes())
                assert raw_hashes(db) == source["files_sha256"]
                token = secrets.token_urlsafe(40)
                interrupted, view = interrupt_replay(db, token, 0, stage, initial, hook, out, local, stack)
                proc, ready = witness.start_daemon(db, local/"reopened.json", token, interrupted["port"])
                stack.callback(h14.stop_daemon, proc)
                assert ready["witness_id"] == source["witness_start"]["witness_id"]
                reopened = check_reopened(db, hook["domain"], hook, interrupted["instance"], view)
                control["stages"].append({"stage":stage,"interruption":interrupted,"reopened":reopened,"witness":ready})
    h19.preserve_observation(out/"run-control.json",control)


def archive(target, output):
    if os.name != "nt":
        raise RuntimeError("H25 requires the Windows witness host")
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an SSH user@host target")
    output = output.resolve()
    output.mkdir(exist_ok=False)
    db, token = output/"external-checkpoint.sqlite", secrets.token_urlsafe(40)
    sources = [TOPICS/group/name for group,names in FILES.items() for name in names]
    inherited = json.loads((H24/"run"/"run-control.json").read_bytes())["source_sha256"]
    sources += [TOPICS/name for name in inherited]
    sources += [HERE/"run_live.py", HERE/"replay_boundary.py", HERE/"replay_evidence.py"]
    if (HERE/"replay_vfs.py").exists():
        sources.append(HERE/"replay_vfs.py")
    control = {"started_utc":h14.utc(), "host":platform.node(), "os":platform.platform(), "completed":False,
               "external_checkpoint":str(db), "branches":[],
               "source_sha256":{p.relative_to(TOPICS).as_posix():h14.sha(p) for p in sources}}
    work = h14.shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h25.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h25\.[A-Za-z0-9]{8}", work):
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
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-h25-")))
            for stage in ("partial","full"):
                (temp/stage).mkdir()
            current = h24.start_witness(db, temp/"partial", token, 0, "undecided", stack)
            process, ready = current
            tunnel = h15.start_tunnel(target, port, ready["port"])
            stack.callback(h15.stop_tunnel, tunnel)
            control.update(witness_start=ready, guest_port=port, tunnel_pid=tunnel.pid)
            prepared = phase(target, work, port, token, "prepare")
            control["prepare"] = prepared
            for branch in ("partial", "full"):
                domain = prepared["domains"][branch]
                current, result = run_branch(target, work, port, token, db, temp, stack, tunnel, current, branch, domain)
                control["branches"].append(result)
            control["report"] = phase(target, work, port, token, "report")
            assert current[0].poll() is None and tunnel.poll() is None
            h14.copy(f"{target}:{work}/test/results.json", output/"results.json")
            digest = h14.shell(target,f"sha256sum {work}/test/results.json").split()[0]
            assert digest == h14.sha(output/"results.json")
            control["guest_results_sha256"] = digest
        replay_filed_h24(output)
        control["completed"] = True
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
