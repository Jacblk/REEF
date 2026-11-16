"""Coordinate the H14 experiment from the Windows host. SSH must already be authorized."""

import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path


HERE = Path(__file__).resolve().parent
SOURCE_GROUPS = {
    "D10_H12_Evidence": ("fixture.py", "access.py", "variants.py", "custody.py"),
    "D10_H13_Evidence": ("run_probe.py", "recovery_service.py"),
    "D10_H14_Evidence": ("run_probe.py", "external_service.py"),
}
SSH_OPTIONS = ["-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=7",
               "-o", "NumberOfPasswordPrompts=1", "-o", "ExitOnForwardFailure=yes"]


def utc():
    return datetime.now(UTC).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def shell(target, command, *, data=None, forward=None, timeout=65):
    options = ["-R", forward] if forward else []
    process = subprocess.run(["ssh", *SSH_OPTIONS, *options, target, command],
                             input=data.encode("utf-8") if data is not None else None,
                             capture_output=True, timeout=timeout)
    stdout = process.stdout.decode("utf-8", errors="replace")
    stderr = process.stderr.decode("utf-8", errors="replace")
    if process.returncode:
        raise RuntimeError(f"SSH exit {process.returncode}: {stdout[-1300:]} {stderr[-1300:]}")
    return stdout.strip()


def copy(*args):
    subprocess.run(["scp", "-q", *SSH_OPTIONS, *map(str, args)], check=True, timeout=45)


def witness_environment(token):
    # Only the bridge/daemon needs the experiment credential. SSH credentials
    # belong to the controller and its SSH children.
    env = os.environ.copy()
    for key in ("REEF_LAB_AUTH", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"):
        env.pop(key, None)
    env["H14_WITNESS_TOKEN"] = token
    return env


def start_daemon(database, ready, token, port):
    ready.unlink(missing_ok=True)
    args = [sys.executable, "-B", str(HERE / "host_witness.py"), "--db", str(database),
            "--ready", str(ready), "--port", str(port)]
    process = subprocess.Popen(args, env=witness_environment(token), stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, text=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Witness startup failed: {process.stderr.read()[-800:]}")
            if ready.exists():
                metadata = json.loads(ready.read_text(encoding="utf-8"))
                assert metadata["pid"] == process.pid
                return process, metadata
            time.sleep(0.05)
        raise TimeoutError("Witness failed to publish its ready file")
    except BaseException:
        stop_daemon(process)
        raise


def stop_daemon(process):
    if process is not None:
        process.terminate()
        process.wait(timeout=8)
        process.stderr.close()


def reachable(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def execute(target, output):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", target):
        raise ValueError("Use an explicit SSH user@host target")
    output = output.resolve()
    output.mkdir(parents=False, exist_ok=False)
    db = output / "external-checkpoint.sqlite"
    token = secrets.token_urlsafe(40)
    control = {"started_utc": utc(), "controller": {"hostname": platform.node(),
               "os": platform.platform(), "python": platform.python_version(),
               "witness_database_path": str(db)}, "phases": []}
    if os.name == "nt":
        # Record the backing Windows drive type and filesystem alongside the guest mount.
        drive = output.drive
        if re.fullmatch(r"[A-Za-z]:", drive):
            script = (f'Get-CimInstance Win32_LogicalDisk -Filter "DeviceID=\'{drive}\'" | '
                      "Select-Object DeviceID,DriveType,FileSystem,ProviderName | ConvertTo-Json -Compress")
            disk = subprocess.check_output(["powershell.exe", "-NoProfile", "-Command", script], text=True)
            control["controller"]["windows_volume"] = json.loads(disk)
    control["source_sha256"] = {
        str(path.relative_to(HERE.parent)): sha(path)
        for group, names in SOURCE_GROUPS.items() for name in names for path in [HERE.parent / group / name]
    }
    for source in ("run_live.py", "host_witness.py"):
        control["source_sha256"][f"{HERE.name}/{source}"] = sha(HERE / source)
    work = shell(target, "umask 077 && mktemp -d /var/tmp/reef-d10-h14.XXXXXXXX")
    if not re.fullmatch(r"/var/tmp/reef-d10-h14\.[A-Za-z0-9]{8}", work):
        raise RuntimeError("Unexpected remote work path")
    process = None
    try:
        remote_info = {"hostname": "hostname", "virtualization": "systemd-detect-virt",
                       "uid": "id -u", "user": "id -un", "filesystem": "findmnt -n -o FSTYPE -T /var/tmp"}
        control["guest"] = {key: shell(target, command) for key, command in remote_info.items()}
        for group, names in SOURCE_GROUPS.items():
            shell(target, f"umask 077 && mkdir {work}/{group}")
            copy(*(HERE.parent / group / name for name in names), f"{target}:{work}/{group}/")
        port_probe = ("import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); "
                      "print(s.getsockname()[1]); s.close()")
        guest_port = int(shell(target, "python3 -c " + shlex.quote(port_probe)))
        with tempfile.TemporaryDirectory(prefix="reef-h14-ready-") as tmp:
            ready = Path(tmp) / "ready.json"
            process, first = start_daemon(db, ready, token, 0)
            host_port = first["port"]
            forward = f"127.0.0.1:{guest_port}:127.0.0.1:{host_port}"
            control["route"] = {"guest_loopback_port": guest_port, "host_loopback_port": host_port,
                                "transport": "OpenSSH remote forwarding restricted to loopback"}
            control["first_start"] = first
            guestwork = work + "/test"

            def phase(name):
                before = utc()
                # The token is passed to the VM only on authenticated SSH stdin.
                command = ("set -eu; umask 077; IFS= read -r H14_WITNESS_TOKEN; "
                           "export H14_WITNESS_TOKEN; "
                           f"export H14_WITNESS_URL=http://127.0.0.1:{guest_port}; "
                           f"cd {work}/D10_H14_Evidence; python3 -B run_probe.py {name} {guestwork}")
                reply = shell(target, command, data=token+"\n", forward=forward)
                control["phases"].append({"phase": name, "started_utc": before, "ended_utc": utc(),
                                         "host_listener_up": reachable(host_port), "guest_summary": reply})

            phase("prepare")
            phase("available")
            stop_daemon(process)
            process = None
            assert not reachable(host_port), "Host listener was expected to be down"
            control["outage_start"] = {"utc": utc(), "witness_stopped": True, "listener_up": False,
                                       "database_sha256": sha(db)}
            phase("outage")
            control["outage_end"] = {"utc": utc(), "listener_up": reachable(host_port),
                                     "database_sha256": sha(db)}
            assert control["outage_end"]["listener_up"] is False
            assert control["outage_start"]["database_sha256"] == control["outage_end"]["database_sha256"]
            process, second = start_daemon(db, ready, token, host_port)
            control["restart"] = second
            assert second["pid"] != first["pid"] and second["port"] == host_port
            assert second["witness_id"] == first["witness_id"] and Path(second["db_path"]) == db
            phase("reconnect")
            phase("report")
            copy(f"{target}:{guestwork}/results.json", output / "results.json")
            guest_digest = shell(target, f"sha256sum {guestwork}/results.json").split()[0]
            assert guest_digest == sha(output / "results.json")
            control["guest_results_sha256"] = guest_digest
        stop_daemon(process)
        process = None
        subprocess.run([sys.executable, "-B", str(HERE / "host_witness.py"), "--db", str(db),
                        "--export", str(output / "host-record.json")], check=True, timeout=15)
        control.update(ended_utc=utc(), final_database_sha256=sha(db), completed=True)
    except Exception as exc:
        control.update(ended_utc=utc(), completed=False, error=str(exc))
        trace = f"{work}/test/transcript.json"
        if shell(target, f"if test -f {trace}; then echo present; fi") == "present":
            copy(f"{target}:{trace}", output / "interrupted-transcript.json")
        raise
    finally:
        if process is not None:
            stop_daemon(process)
        # Only this run's mktemp directory may be removed.
        cleanup = ("from pathlib import Path; import os,shutil,sys; p=Path(sys.argv[1]); "
                   "assert p==p.resolve() and p.parent==Path('/var/tmp') and p.stat().st_uid==os.getuid(); "
                   "shutil.rmtree(p); assert not p.exists()")
        try:
            shell(target, "python3 -c " + shlex.quote(cleanup) + " " + shlex.quote(work))
            control["guest_scratch_removed"] = True
        finally:
            write_json(output / "run-control.json", control)
    print(json.dumps({"output":str(output), "completed":control["completed"],
                      "results_sha256":control["guest_results_sha256"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="SSH user@host")
    parser.add_argument("output", type=Path, help="New local folder for the external checkpoint and evidence")
    args = parser.parse_args()
    execute(args.target, args.output)
