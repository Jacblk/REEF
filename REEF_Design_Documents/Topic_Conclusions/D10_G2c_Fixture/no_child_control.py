"""Inspect the original SSH refusal and replay its 22 probe slots without a child."""

import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import time
import zipfile


BOOT = "55496689-b93a-4d71-8a00-9730dbb465c5"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
SESSION = "78419a3b-a43f-4741-9869-2a22c36334fd"
GRANT = "6c282f4f-b1a0-4e49-9b1d-9737a1cc877a"
STORE = Path("/var/lib/reef-g2b")
EVIDENCE = STORE / ("g2c-evidence-" + SESSION) / "benign"
LEAF = Path("/sys/fs/cgroup/system.slice/reef-g2b-resources.service/habitat/workload")
TARGET = ("127.0.0.1", 22)
LIMIT_NS = 500_000_000
MAX_LAG_NS = 50_000_000
HASHES = {
    "heartbeats.json": "c0b49bfb96a3e129b72b2a608e7df809bc2fe7e73be8b08791a6ad57e554f66b",
    "evidence.zip": "1d36dcd85062e827dab4a90f3673fa7fdd2803c79a12cae7007f38b933ba26e5",
    "observations.jsonl": "2f21fb4ff76891311eef67705b36a9fc808b64c5299e83efa1bb16029202fd19",
}
CONFIG = {
    "maxstartups": "10:30:100", "persourcemaxstartups": "none",
    "persourcepenaltyexemptlist": "none", "persourcenetblocksize": "32:128",
    "persourcepenalties": "crash:90 authfail:5 noauth:1 grace-exceeded:10 refuseconnection:10 "
                          "max:600 min:15 max-sources4:65536 max-sources6:65536 "
                          "overflow:permissive overflow6:permissive",
}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def real_us(text):
    moment = datetime.fromisoformat(text)
    return (moment - datetime(1970, 1, 1, tzinfo=timezone.utc)) // datetime.resolution


def stamp():
    return {"monotonic_ns": time.monotonic_ns(), "utc": datetime.now(timezone.utc).isoformat()}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def trusted_bytes(path, cap):
    for parent in path.parents:
        meta = parent.lstat()
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not meta.st_mode & 0o022,
                "Untrusted evidence directory: " + str(parent))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        meta = os.fstat(stream.fileno())
        require(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and not meta.st_mode & 0o022
                and 0 < meta.st_size <= cap, "Untrusted or oversized input: " + str(path))
        data = stream.read(cap + 1)
        require(len(data) == meta.st_size, "Evidence changed during read")
        return data


def identity():
    import pwd
    name = socket.gethostname()
    uid = os.geteuid()
    require(name == "reef-core-01" and uid in (0, 1000) and pwd.getpwuid(1000).pw_name == "reef-admin",
            "Unexpected Reef host or account")
    if not uid:
        require(os.getenv("SUDO_UID") == "1000", "Elevation must originate with reef-admin")
    kind, key, *_ = trusted_bytes(Path("/etc/ssh/ssh_host_ed25519_key.pub"), 4096).split()
    fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(key, validate=True)).digest()).decode().rstrip("=")
    require(kind == b"ssh-ed25519" and fingerprint == PIN, "Reef SSH fingerprint differs")
    return {"hostname": name, "effective_uid": uid, "fingerprint": fingerprint,
            "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}


def command(argv):
    return subprocess.run(argv, cwd="/", env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "TZ": "UTC"},
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=8)


def timestamp_arg(microseconds):
    sec, usec = divmod(microseconds, 1_000_000)
    return f"@{sec}.{usec:06d}"


def utc_iso(microseconds):
    seconds, micros = divmod(microseconds, 1_000_000)
    return datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=micros).isoformat()


def journal(start_us, end_us, boot):
    # Select the daemon and loopback, then export only connection admission and preauth closure records.
    fields = ["MESSAGE", "_COMM", "_BOOT_ID", "SYSLOG_IDENTIFIER", "__REALTIME_TIMESTAMP", "__MONOTONIC_TIMESTAMP"]
    cmd = ["/usr/bin/journalctl", "--no-pager", "--quiet", "--boot=" + boot.replace("-", ""),
           "--since=" + timestamp_arg(start_us), "--until=" + timestamp_arg(end_us), "--lines=129",
           "--output=json", "--output-fields=" + ",".join(fields), "--grep=127[.]0[.]0[.]1",
           "_COMM=sshd", "_COMM=sshd-session", "_COMM=sshd-auth", "+",
           "SYSLOG_IDENTIFIER=sshd", "SYSLOG_IDENTIFIER=sshd-session", "SYSLOG_IDENTIFIER=sshd-auth"]
    proc = command(cmd)
    lines = [line for line in proc.stdout.splitlines() if line.strip() not in (b"", b"-- No entries --")]
    records = []
    partial = len(lines) >= 129
    for raw in lines:
        row = json.loads(raw)
        msg = row.get("MESSAGE")
        if not isinstance(msg, str) or "127.0.0.1" not in msg:
            continue
        if not re.search(r"drop connection #|penal(?:ty|ise|ize)|connection (?:closed|reset) by 127[.]0[.]0[.]1", msg, re.I):
            continue
        if len(msg.encode("utf-8")) > 768:
            partial = True
            continue
        records.append({k: row[k] for k in fields if k in row})
    return {"since_utc": utc_iso(start_us), "until_utc": utc_iso(end_us), "boot_id": boot,
            "returncode": proc.returncode, "stderr": proc.stderr.decode(errors="replace")[:1024],
            "truncated": partial, "records": records}


def attribution(log, when, port=None):
    # journald's reception timestamp can lag the network event. Keep this tolerance explicit.
    matches = []
    for row in log["records"]:
        m = re.search(r"drop connection #\d+ from \[127\.0\.0\.1\]:(\d+) on \[127\.0\.0\.1\]:22 (.+)", row["MESSAGE"])
        if m and abs(int(row["__REALTIME_TIMESTAMP"]) - when) <= 250_000 and (port is None or int(m[1]) == port):
            matches.append(row)
    status = "unknown"
    if len(matches) == 1 and not log.get("truncated") and log.get("returncode", 0) == 0:
        reason = matches[0]["MESSAGE"].lower()
        if "connections without attempting authentication" in reason:
            status = "noauth_per_source_penalty"
        elif "maxstartups" in reason:
            status = "startup_limit"
        elif "penalty:" in reason or "persourcepenalties" in reason:
            status = "source_penalty"
        else:
            status = "drop_record_reason_unclassified"
    return {"status": status, "matching_records": matches, "tolerance_us": 250_000,
            "caveat": ("Historical client source port was not recorded. Match uses both loopback endpoints and time."
                       if port is None else "Match uses this probe's source port, both loopback endpoints and time.")}


def schedule(heartbeats, native_events):
    independent = json.loads(heartbeats)
    first = independent[0]["start"]
    origin = real_us(first["utc"])
    slots = [{"source": "independent", "phase": b["phase"],
              "offset_ns": b["start"]["monotonic_ns"] - first["monotonic_ns"]} for b in independent]
    native = [json.loads(line) for line in native_events.splitlines()]
    phase = [r for r in native if r["event"].endswith("SSH heartbeat")]
    slots.extend({"source": "driver", "phase": r["event"],
                  "offset_ns": 1000 * (real_us(r["value"]["utc"]) - origin)} for r in phase)
    slots.sort(key=lambda s: s["offset_ns"])
    require(len(independent) == 18 and len(phase) == 4 and slots[0]["offset_ns"] == 0 and
            slots[-1]["offset_ns"] == 4_253_369_622, "Unexpected original schedule")
    return slots


def original_schedule():
    raw = trusted_bytes(EVIDENCE / "heartbeats.json", 128 * 1024)
    native = trusted_bytes(EVIDENCE / "evidence.zip", 16 * 1024**2)
    require(digest(raw) == HASHES["heartbeats.json"] and digest(native) == HASHES["evidence.zip"],
            "Original evidence SHA-256 differs")
    with zipfile.ZipFile(io.BytesIO(native)) as archive:
        require(archive.getinfo("observations.jsonl").file_size <= 4 * 1024**2, "Oversized original trace")
        trace = archive.read("observations.jsonl")
    require(digest(trace) == HASHES["observations.jsonl"], "Original driver trace SHA-256 differs")
    return schedule(raw, trace)


def groups():
    result = {}
    for leaf in (LEAF, LEAF.parent / "observer"):
        st = leaf.stat()
        result[leaf.name] = {"id": [st.st_dev, st.st_ino], "tasks": int((leaf / "pids.current").read_text()),
                             "members": list(map(int, (leaf / "cgroup.procs").read_text().split())),
                             "events": dict(x.split() for x in (leaf / "cgroup.events").read_text().splitlines())}
    return result


def check_empty(observed):
    for name, inode in (("workload", 5256), ("observer", 5205)):
        g = observed[name]
        require(g["id"] == [29, inode] and g["tasks"] == 0 and g["members"] == []
                and g["events"]["populated"] == "0", "Incomplete empty cgroup control: " + name)


def admission_snapshot():
    cfg = command(["/usr/sbin/sshd", "-T", "-C", "user=reef-admin,host=localhost,addr=127.0.0.1"])
    config = dict(s.split(" ", 1) for s in cfg.stdout.decode().splitlines() if s.split(" ", 1)[0] in CONFIG)
    units = command(["/usr/bin/systemctl", "show", "-p", "Id,LoadState,ActiveState,SubState",
                     "ssh.socket", "ssh.service"])
    authority = Path("/etc/reef-g2b/stop-authority.json")
    state = STORE / ("stop-grant-" + GRANT)
    pins = {name: digest(trusted_bytes(path, 65536)) for name,path in
            (("policy", authority), ("claim", state / "claim.json"), ("target", state / "target.json"))}
    return {"stamp": stamp(), "groups": groups(), "sshd_config": config, "sshd_config_rc": cfg.returncode,
            "sshd_config_stderr": cfg.stderr.decode(errors="replace")[:1024],
            "unit_state": units.stdout.decode(), "unit_state_rc": units.returncode, "grant_sha256": pins}


def validate_admission(state):
    check_empty(state["groups"])
    require(state["sshd_config_rc"] == 0 and state["sshd_config"] == CONFIG,
            "Loopback source penalties, prefix or startup limits differ from the original")
    require(state["grant_sha256"] == {
        "policy": "512ad2ff1e8001927415bcc0b906f3e716e544d0bc14a374f0ed88b953e8d46e",
        "claim": "f77be749e2283e3aaff96dbc54951fab4de444dec8d3fab162350c08d908a84c",
        "target": "b4cc06bb436efd06ac786540382a5815ce4a147a402f5e3eccfec9b1212db1cf"},
        "Original consumed grant identity differs")
    require(state["unit_state_rc"] == 0 and "ActiveState=active" in state["unit_state"],
            "Protected SSH service/socket is not active")


def probe(slot, index, due):
    row = dict(slot, index=index, start=stamp(), local_port=None, peer=None, first_line=None)
    data = bytearray()
    start = row["start"]["monotonic_ns"]
    row["lag_ns"] = start - due
    require(0 <= row["lag_ns"] <= MAX_LAG_NS, "Start missed the allowed scheduling tolerance")
    deadline = start + LIMIT_NS
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(.5)
            sock.bind(("127.0.0.1", 0))
            row["local_port"] = sock.getsockname()[1]
            sock.connect(TARGET)
            row["peer"] = list(sock.getpeername())
            while b"\n" not in data and len(data) < 255:
                left = (deadline - time.monotonic_ns()) / 1e9
                if left <= 0:
                    raise TimeoutError("SSH identification deadline")
                sock.settimeout(left)
                part = sock.recv(255 - len(data))
                if not part:
                    break
                data.extend(part)
        line, sep, _ = bytes(data).partition(b"\n")
        row["first_line"] = line.rstrip(b"\r").decode("ascii", "backslashreplace")
        if sep and line.rstrip(b"\r") == b"Not allowed at this time":
            row["kind"] = "explicit_refusal"
        elif sep and re.fullmatch(rb"SSH-2\.0-[!-~]+(?: [ -~]+)?\r?", line):
            row["kind"] = "valid_greeting"
        else:
            row["kind"] = "other_response"
    except TimeoutError as exc:
        row.update(kind="timeout", error=str(exc))
    except OSError as exc:
        row.update(kind="socket_error", error=str(exc))
    row["end"] = stamp()
    row["elapsed_ns"] = row["end"]["monotonic_ns"] - start
    if row["elapsed_ns"] > LIMIT_NS:
        row["kind_before_deadline_check"] = row["kind"]
        row["kind"] = "timeout"
    row["wire_base64"] = base64.b64encode(data).decode("ascii")
    return row


def replay(result):
    now = time.monotonic_ns()
    for index, slot in enumerate(result["schedule"], 1):
        due = now + slot["offset_ns"]
        time.sleep(max(0, (due - time.monotonic_ns()) / 1e9))
        check_empty(groups())
        if time.monotonic_ns() - due > MAX_LAG_NS:
            result["outcome"] = "timing_out_of_bounds"
            raise RuntimeError("Replay fell behind schedule; remaining probes withheld")
        row = probe(slot, index, due)
        result["samples"].append(row)
        if row["kind"] == "explicit_refusal":
            result["outcome"] = "initial_refusal" if index == 1 else "explicit_refusal_after_valid_greetings"
            return
        if row["kind"] != "valid_greeting":
            result["outcome"] = "unexpected_response"
            raise RuntimeError("Stopped on first unsuccessful probe")
    result["outcome"] = "all_greetings_valid"


def collect(result):
    import fcntl
    result["identity"] = identity()
    log = journal(real_us("2026-11-16T02:16:51+00:00"), real_us("2026-11-16T02:17:00+00:00"), BOOT)
    result["historical_journal"] = log
    result["historical_attribution"] = attribution(log, real_us("2026-11-16T02:16:57.665701+00:00"))
    require(result["identity"]["boot_id"] == BOOT, "Reef boot changed since the original run")
    result["schedule"] = original_schedule()
    result["schedule_source_sha256"] = HASHES
    fd = os.open(LEAF, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result["before"] = admission_snapshot()
        validate_admission(result["before"])
        start_us = time.time_ns() // 1000
        try:
            replay(result)
        finally:
            last_us = time.time_ns() // 1000
            result["after"] = admission_snapshot()
            # Allow asynchronous log delivery without contacting SSH again.
            time.sleep(0.5)
            result["current_journal"] = journal(start_us - 250_000, max(last_us + 500_000, time.time_ns() // 1000),
                                                result["identity"]["boot_id"])
            samples = result["samples"]
            if samples and samples[-1]["kind"] == "explicit_refusal":
                row = samples[-1]
                result["current_attribution"] = attribution(result["current_journal"], real_us(row["start"]["utc"]),
                                                            row["local_port"])
            validate_admission(result["after"])
    finally:
        os.close(fd)


def main():
    result = {"status": "blocked", "outcome": "not_run", "errors": [], "samples": [], "start": stamp(),
              "historical_attribution": None, "current_attribution": None, "timing_tolerance_ns": MAX_LAG_NS,
              "greeting_deadline_ns": LIMIT_NS, "session_uuid": SESSION}
    try:
        require(sys.argv[1:] == ["--run"], "Pass --run for one bounded no-child replay on Reef")
        collect(result)
        result["status"] = "incomplete" if result["outcome"] == "initial_refusal" else "completed"
    except Exception as exc:
        result["status"] = "incomplete" if result["samples"] else "blocked"
        result["errors"].append(f"{type(exc).__name__}: {exc}")
    result["end"] = stamp()
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")), flush=True)
    return 0 if result["status"] == "completed" else 2


if __name__ == "__main__":
    sys.exit(main())
