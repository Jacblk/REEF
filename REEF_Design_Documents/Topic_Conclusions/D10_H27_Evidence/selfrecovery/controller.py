#!/usr/bin/env python3
"""Host-side controller for H27 reef self-recovery after hard VM power-off."""
import argparse, hashlib, json, os, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
import paramiko

HOST = "192.168.184.45"
USER = "reef-admin"
VMX = r"F:\VMs\Reef\Reef.vmx"
VMRUN = r"C:\Program Files\VMware\VMware Workstation\vmrun.exe"
REMOTE = "/home/reef-admin/h27/selfrecovery"
HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "run-selfrecovery"


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def connect():
    c = paramiko.SSHClient()
    c.load_host_keys(os.path.expanduser("~/.ssh/known_hosts"))
    c.set_missing_host_key_policy(paramiko.RejectPolicy())
    c.connect(HOST, username=USER, password=os.environ["REEF_SSH_PASSWORD"],
              look_for_keys=False, allow_agent=False, timeout=10,
              banner_timeout=10, auth_timeout=10)
    return c


def run(c, cmd, timeout=60):
    stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    rc = stdout.channel.recv_exit_status()
    return {"cmd": cmd, "rc": rc, "out": out, "err": err, "utc": utc()}


def get(c, remote, local):
    local = Path(local); local.parent.mkdir(parents=True, exist_ok=True)
    sftp = c.open_sftp()
    try:
        sftp.get(remote, str(local))
    finally:
        sftp.close()
    return {"remote": remote, "local": str(local), "size": local.stat().st_size, "sha256": sha(local)}


def put(c, local, remote):
    sftp = c.open_sftp()
    try:
        sftp.put(str(local), remote)
    finally:
        sftp.close()


def vm_list():
    p = subprocess.run([VMRUN, "-T", "ws", "list"], capture_output=True, text=True, timeout=30)
    return [line.strip() for line in p.stdout.splitlines() if line.strip().endswith(".vmx")]


def vm_running():
    return Path(VMX) in [Path(x) for x in vm_list()]


def vm_metadata():
    lines = Path(VMX).read_text(errors='replace').splitlines()
    keys = ('displayName','guestOS','numvcpus','memsize','vm.genid','vm.genidX','vmci0.id','uuid.bios','scsi0:0.fileName')
    out = {}
    for line in lines:
        for key in keys:
            if line.startswith(key + ' = '):
                out[key] = line.split(' = ', 1)[1].strip(chr(34))
    out['vmx_sha256'] = hashlib.sha256(Path(VMX).read_bytes()).hexdigest()
    return out


def power_off():
    started = utc()
    p = subprocess.run([VMRUN, "-T", "ws", "stop", VMX, "hard"],
                       capture_output=True, text=True, timeout=120)
    record = {"utc": started, "command": "vmrun stop hard", "returncode": p.returncode,
              "stdout": p.stdout, "stderr": p.stderr}
    deadline = time.time() + 90
    while time.time() < deadline:
        if not vm_running():
            record["powered_off_utc"] = utc()
            record["running_after"] = False
            return record
        time.sleep(0.5)
    record["powered_off_utc"] = None
    record["running_after"] = True
    return record


def power_on(log):
    started = utc()
    t0 = time.time()
    p = subprocess.run([VMRUN, "-T", "ws", "start", VMX, "nogui"],
                       capture_output=True, text=True, timeout=120)
    log.append({"utc": started, "command": "vmrun start nogui", "returncode": p.returncode,
                "stdout": p.stdout, "stderr": p.stderr})
    deadline = time.time() + 240
    last = None
    while time.time() < deadline:
        try:
            c = connect()
            return c, {"started_utc": started, "ssh_ready_utc": utc(), "wait_seconds": round(time.time() - t0, 3)}
        except Exception as exc:
            last = f"{type(exc).__name__}: {exc}"
            time.sleep(2)
    raise RuntimeError("SSH did not return after power-on: " + str(last))


def wait_barrier(c, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = run(c, f"test -f {REMOTE}/barrier.json && cat {REMOTE}/barrier.json")
        if r["rc"] == 0 and r["out"].strip():
            return json.loads(r["out"]), r
        time.sleep(0.2)
    raise TimeoutError("barrier.json did not appear")


def capture_pair(c, folder, label):
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for name in ("state.sqlite", "state.sqlite-journal"):
        remote = f"{REMOTE}/{name}"
        r = run(c, f"test -f {remote} && echo yes || echo no")
        if r["out"].strip() == "yes":
            out[name] = get(c, remote, folder / name)
        else:
            out[name] = {"remote": remote, "present": False}
    (folder / f"{label}.json").write_text(json.dumps(out, indent=2) + "\n")
    return out


def run_branch(branch):
    run_dir = OUT / branch
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    c = connect()
    evidence = {"branch": branch, "started_utc": utc(), "vmx": VMX, "remote": REMOTE}
    try:
        evidence["reset"] = run(c, f"cd {REMOTE} && python3 -B service.py reset")
        before = run(c, f"cd {REMOTE} && python3 -B service.py status")
        evidence["before"] = before
        boot_before = run(c, "cat /proc/sys/kernel/random/boot_id; uptime -p; date -u +%FT%TZ")
        evidence["boot_before"] = boot_before
        evidence["vm_metadata_before"] = vm_metadata()
        start_cmd = f"cd {REMOTE} && rm -f accept.log pid.txt && python3 -B launch.py {branch} && cat pid.txt"
        evidence["accept_launch"] = run(c, start_cmd)
        barrier, barrier_raw = wait_barrier(c)
        evidence["barrier"] = barrier
        (run_dir / "barrier.json").write_text(json.dumps(barrier, indent=2) + "\n")
        evidence["pre_poweroff_files"] = capture_pair(c, run_dir / "pre-poweroff", "files")
        c.close()
        c = None
        evidence["power_off"] = power_off()
        time.sleep(2)
        log = []
        c, ready = power_on(log)
        evidence["power_on"] = log
        evidence["ssh_ready"] = ready
        evidence["boot_after"] = run(c, "cat /proc/sys/kernel/random/boot_id; uptime -s; date -u +%FT%TZ")
        evidence["vm_metadata_after"] = vm_metadata()
        evidence["post_boot_files"] = capture_pair(c, run_dir / "post-boot-before-sqlite", "files")
        evidence["recover"] = run(c, f"cd {REMOTE} && python3 -B service.py recover")
        evidence["status_after_recover"] = run(c, f"cd {REMOTE} && python3 -B service.py status")
        evidence["post_recover_files"] = capture_pair(c, run_dir / "post-recover", "files")
        for name in ("recovery.json", "response.json", "receipt-C1.json", "intent.json", "committed.json", "accept.log"):
            r = run(c, f"test -f {REMOTE}/{name} && echo yes || echo no")
            if r["out"].strip() == "yes":
                evidence[name] = get(c, f"{REMOTE}/{name}", run_dir / name)
        barrier_exists = run(c, f"test -f {REMOTE}/barrier.json && echo yes || echo no")
        if barrier_exists["out"].strip() == "yes":
            evidence["barrier_file"] = get(c, f"{REMOTE}/barrier.json", run_dir / "barrier-after.json")
        else:
            evidence["barrier_file"] = {"present": False, "reason": "barrier file did not survive power loss"}
        evidence["completed_utc"] = utc()
    except Exception as exc:
        evidence["error"] = f"{type(exc).__name__}: {exc}"
        evidence["failed_utc"] = utc()
        if c:
            try:
                c.close()
            except Exception:
                pass
        (run_dir / "branch.json").write_text(json.dumps(evidence, indent=2) + "\n")
        raise
    else:
        (run_dir / "branch.json").write_text(json.dumps(evidence, indent=2) + "\n")
    finally:
        if c:
            c.close()
    return evidence


def run_snapshot_fallback():
    run_dir = OUT / "D-snapshot"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    c = connect()
    ev = {"branch": "D", "started_utc": utc()}
    try:
        ev["reset"] = run(c, f"cd {REMOTE} && python3 -B service.py reset")
        ev["snapshot"] = run(c, f"cd {REMOTE} && python3 -B service.py snapshot --gen 1")
        ev["snapshot_copy"] = get(c, f"{REMOTE}/snapshots/snapshot-1.sqlite", run_dir / "external-copy" / "snapshot-1.sqlite")
        ev["accept"] = run(c, f"cd {REMOTE} && python3 -B service.py accept --cut N")
        # D1: no external receipt, no live DB.
        run(c, f"cd {REMOTE} && rm -f state.sqlite state.sqlite-journal response.json receipt-C1.json intent.json committed.json")
        ev["d1_fallback"] = run(c, f"cd {REMOTE} && python3 -B service.py fallback --snapshot snapshots/snapshot-1.sqlite")
        ev["d1_recovery"] = get(c, f"{REMOTE}/recovery.json", run_dir / "d1-recovery.json")
        # D2: restore the external copy, keep the signed receipt.
        ev["reset2"] = run(c, f"cd {REMOTE} && python3 -B service.py reset")
        ev["snapshot2"] = run(c, f"cd {REMOTE} && python3 -B service.py snapshot --gen 2")
        ev["snapshot2_copy"] = get(c, f"{REMOTE}/snapshots/snapshot-2.sqlite", run_dir / "external-copy" / "snapshot-2.sqlite")
        ev["accept2"] = run(c, f"cd {REMOTE} && python3 -B service.py accept --cut N")
        run(c, f"cd {REMOTE} && rm -f state.sqlite state.sqlite-journal response.json")
        run(c, f"mkdir -p {REMOTE}/external")
        put(c, run_dir / "external-copy" / "snapshot-2.sqlite", f"{REMOTE}/external/snapshot-2.sqlite")
        ev["d2_fallback"] = run(c, f"cd {REMOTE} && python3 -B service.py fallback --snapshot external/snapshot-2.sqlite --with-receipt")
        ev["d2_recovery"] = get(c, f"{REMOTE}/recovery.json", run_dir / "d2-recovery.json")
        ev["d2_status"] = run(c, f"cd {REMOTE} && python3 -B service.py status")
        ev["completed_utc"] = utc()
    finally:
        c.close()
    (run_dir / "branch.json").write_text(json.dumps(ev, indent=2) + "\n")
    return ev


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--branches", default="A,B,C")
    ap.add_argument("--include-d", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    for b in [x.strip() for x in args.branches.split(",") if x.strip()]:
        print("START", b, flush=True)
        ev = run_branch(b)
        print("DONE", b, ev.get("status_after_recover", {}).get("out", "")[:200], flush=True)
    if args.include_d:
        print("START D", flush=True)
        ev = run_snapshot_fallback()
        print("DONE D", flush=True)


if __name__ == "__main__":
    main()
