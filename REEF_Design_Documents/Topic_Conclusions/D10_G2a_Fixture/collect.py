"""Collect the five G2-a items on the bound Windows/VMware development target."""

import argparse
import base64
from binascii import Error as Base64Error
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import zipfile


HERE = Path(__file__).resolve().parent
GROUPS = {
    "target": "Target and outer system",
    "hosting": "Hosting platform",
    "storage": "Allocation and real storage",
    "kernel": "Independent-kernel prerequisites",
    "control": "Provenance and control",
}
IMPACT = {
    "target": "Resolve identity and cross-layer correspondence before relying on target-specific claims.",
    "hosting": "Unobserved hosting details leave compatibility and physical capacity open.",
    "storage": "No capacity or pressure verdict follows from an incomplete backing chain or headroom.",
    "kernel": "Neither device access nor image metadata establishes child execution in the selected mode.",
    "control": "Unverified child-scoped control or observability leaves fault and isolation claims open.",
}
# Fixed minimum contract for an observer which reports a positive identity.
# Unknown values are valid observations when the probe supplies their source.
REQUIRED = {
    "windows": {"target": ("host_name", "vmx_binding", "guest_os_profile"),
                "hosting": ("physical_os", "host_hardware", "physical_cpu", "workstation_version"),
                "storage": ("numvcpus", "memsize", "backing_volume", "backing_allocation"),
                "kernel": ("nested_virtualization",),
                "control": ("current_operator", "vmrun_file", "child_stop_authority")},
    "reef": {"target": ("hostname", "probe_account", "ssh_ed25519_public_fingerprint", "smbios_uuid",
                        "ubuntu_release", "running_kernel"),
             "hosting": ("guest_dmi_product_name", "physical_host"),
             "storage": ("guest_memory", "root", "root_block_chain"),
             "kernel": ("guest_cpu", "kvm_device", "loaded_kvm_modules", "qemu_package"),
             "control": ("probe_groups", "ssh_cgroup", "observation_clocks", "guest_external_stop")},
}
STATUSES = {"configuration readback", "runtime observation", "unknown", "conflict"}
HOST = "PC-20260808MZPC"
REEF = "192.168.184.45"
SSH_USER = "reef-admin"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
OPENSSH = Path(r"C:\Windows\System32\OpenSSH")
PROBE_LIMIT = 1024 * 1024
SOURCE_FILES = ("BINDINGS.md", "collect.py", "host-readback.ps1", "reef_readback.py",
                "new-evidence-root.ps1")
# Compare only values with the same meaning and observer layer. A dated
# configuration difference is drift to reconcile, not an identity mismatch.
PRIOR = (
    ("windows", "physical_os", "build", "26200", "H27 preflight → host.build"),
    ("windows", "workstation_build", None, "25688693", "H27 preflight → host.virtualization_product"),
    ("windows", "numvcpus", None, 4, "H27 B/branch.json → vm_metadata_before.numvcpus"),
    ("windows", "memsize", None, 8192, "H27 B/branch.json → vm_metadata_before.memsize (MiB)"),
    ("windows", "current_operator", "sid", "S-1-5-21-2615386181-3286069009-2783427957-500",
     "G1 X01 preflight → sid"),
    ("reef", "running_kernel", "release", "7.0.0-43-generic", "H27 preflight → reef.kernel"),
    ("reef", "var_tmp", "filesystem", "ext4", "H27 preflight → reef.var_tmp_filesystem"),
)


class Unavailable(Exception):
    """The planned observation could not be obtained."""


class Conflict(Exception):
    """An independently bound identifier disagreed."""


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_new(path, data):
    with path.open("xb") as stream:
        stream.write(data)


def write_record(path, value):
    write_new(path, (json.dumps(value, indent=2, ensure_ascii=True) + "\n").encode("utf-8"))


def powershell(pwsh):
    return [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive"]


def invoke(args, *, timeout, payload=None, ssh=False):
    # Run only fixed observers. Do not copy a prior controller's password or
    # allow an inherited askpass helper to receive a credential.
    env = os.environ.copy()
    env.pop("REEF_SSH_PASSWORD", None)
    if ssh:
        env.pop("SSH_ASKPASS", None)
        env["SSH_ASKPASS_REQUIRE"] = "never"
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    except OSError as exc:
        raise Unavailable(f"Observer tool unavailable ({type(exc).__name__}).") from exc
    streams = {}
    errors = []

    def capture(label, pipe, limit):
        try:
            with pipe:
                data = pipe.read(limit + 1)
            if len(data) > limit:
                errors.append(f"{label} exceeded its byte limit.")
                proc.kill()
            else:
                streams[label] = data
        except OSError:
            errors.append(f"Could not read {label}.")

    def send():
        try:
            with proc.stdin:
                proc.stdin.write(payload)
        except OSError:
            errors.append("Observer closed its input early.")

    workers = [threading.Thread(target=capture, args=("stdout", proc.stdout, PROBE_LIMIT), daemon=True),
               threading.Thread(target=capture, args=("stderr", proc.stderr, 65536), daemon=True)]
    if payload is not None:
        workers.append(threading.Thread(target=send, daemon=True))
    deadline = time.monotonic() + timeout
    try:
        for worker in workers:
            worker.start()
        proc.wait(timeout=timeout)
        for worker in workers:
            worker.join(max(0, deadline-time.monotonic()))
        if any(worker.is_alive() for worker in workers):
            raise Unavailable("Observer pipes did not close within the deadline.")
    except subprocess.TimeoutExpired as exc:
        raise Unavailable(f"Timed out after {timeout} seconds.") from exc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
    if proc.returncode and ssh and b"REMOTE HOST IDENTIFICATION HAS CHANGED" in streams.get("stderr", b"").upper():
        raise Conflict("SSH rejected a changed server host key before login.")
    if errors:
        raise Unavailable(errors[0])
    if proc.returncode:
        raise Unavailable(f"Observer exited with code {proc.returncode}.")
    return streams["stdout"]


def create_evidence_root(pwsh, script):
    encoded = base64.b64encode(script.decode("utf-8-sig").encode("utf-16-le")).decode("ascii")
    raw = invoke([*powershell(pwsh), "-EncodedCommand", encoded], timeout=15)
    directory = json.loads(raw)
    root = Path(directory["path"])
    if not root.is_absolute() or not root.name.startswith("REEF-G2a-") or not root.is_dir():
        raise Unavailable("Private evidence root could not be verified.")
    return root, directory


def install_public_pin(root):
    # ssh-keygen supports both plain and hashed names in existing known_hosts.
    db = Path.home() / ".ssh" / "known_hosts"
    if not db.is_file():
        raise Unavailable("Existing operator known_hosts is unavailable.")
    raw = invoke([str(OPENSSH / "ssh-keygen.exe"), "-F", REEF, "-f", str(db)], timeout=5)
    candidates = set()
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 3 and not fields[0].startswith((b"#", b"@")) and fields[1] == b"ssh-ed25519":
            candidates.add(fields[2])
        if fields[:1] == [b"@revoked"] and len(fields) >= 4 and fields[2] == b"ssh-ed25519":
            raise Conflict("An Ed25519 key is marked revoked for the bound endpoint.")
    if not candidates:
        raise Unavailable("No matching Ed25519 key for Reef in the operator's known_hosts.")
    if len(candidates) != 1:
        raise Conflict("The operator's known_hosts has conflicting Ed25519 keys for Reef.")
    encoded = candidates.pop()
    try:
        public_key = base64.b64decode(encoded, validate=True)
    except Base64Error as exc:
        raise Conflict("Malformed Reef Ed25519 key in the operator's known_hosts.") from exc
    fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(public_key).digest()).decode().rstrip("=")
    if fingerprint != PIN:
        raise Conflict("The operator's Reef host key differs from the archived fingerprint.")
    # This run-owned file contains only one public SSH host key.
    path = root / "reef-host-key"
    write_new(path, REEF.encode() + b" ssh-ed25519 " + encoded + b"\n")
    return path


def read_reef(root, prompt_password, script):
    known_hosts = install_public_pin(root)
    args = [str(OPENSSH / "ssh.exe"), "-F", "none", "-T", "-a", "-x"]
    options = [
        "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "HostKeyAlgorithms=ssh-ed25519",
        "GlobalKnownHostsFile=none", f'UserKnownHostsFile="{known_hosts.as_posix()}"',
        "ClearAllForwardings=yes", "PermitLocalCommand=no", "ControlPath=none",
        "ConnectionAttempts=1", "ConnectTimeout=8", "NumberOfPasswordPrompts=1",
        "BatchMode=no" if prompt_password else "BatchMode=yes",
        "PreferredAuthentications=password" if prompt_password else "PreferredAuthentications=publickey",
    ]
    for option in options:
        args.extend(("-o", option))
    args.extend(("-l", SSH_USER, REEF, "/usr/bin/python3 -I -B -"))
    return invoke(args, timeout=60, payload=script, ssh=True)


def validate(raw):
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or type(data.get("identity_match")) is not bool:
            raise ValueError
        if "observer_complete" in data and type(data["observer_complete"]) is not bool:
            raise ValueError
        rows = data["observations"]
        if not isinstance(rows, list) or not rows:
            raise ValueError
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"group", "field", "value", "source", "status", "note"}:
                raise ValueError
            if row["group"] not in GROUPS or row["status"] not in STATUSES:
                raise ValueError
            if not all(isinstance(row[key], str) for key in ("field","source","note")):
                raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise Unavailable("Observer returned an invalid G2-a payload.") from exc
    return data


def observe(root, layer, reader):
    started = utc()
    clock = time.monotonic()
    try:
        raw = reader()
        data = validate(raw)
        path = root / (layer + ".json")
        write_new(path, raw)
        statuses = {r["status"] for r in data["observations"]}
        fields = {(r["group"], r["field"]) for r in data["observations"]}
        missing = [(group, field) for group, names in REQUIRED[layer].items()
                   for field in names if (group, field) not in fields]
        if "conflict" in statuses:
            state = "conflict"
        elif not data["identity_match"]:
            state = "blocked"
        elif missing or not data.get("observer_complete", True) or ("control", "host_observer") in fields:
            state = "incomplete"
        else:
            state = "recorded"
        result = dict(status=state, identity_match=data["identity_match"],
                      raw_file=path.name, sha256=digest(raw))
        rows = list(data["observations"])
        for group, field in missing:
            rows.append(dict(group=group, field=field, status="unknown", value=None,
                             source="G2-a observer contract", note="Expected field has no readback."))
    except (Unavailable, Conflict) as exc:
        state = "conflict" if isinstance(exc, Conflict) else "blocked"
        result = dict(status=state, reason=str(exc))
        rows = []
    result.update(started_utc=started, ended_utc=utc(),
                  elapsed_seconds=round(time.monotonic()-clock, 3))
    return result, rows


def summarize(layers, records):
    groups = {}
    for group, title in GROUPS.items():
        coverage = {}
        for layer, outcome in layers.items():
            rows = [r for r in records[layer] if r["group"] == group]
            coverage[layer] = dict(layer_status=outcome["status"], reason=outcome.get("reason"),
                                   counts=dict(Counter(r["status"] for r in rows)),
                                   gaps=[{"field":r["field"], "source":r["source"],
                                          "status":r["status"], "note":r["note"]}
                                         for r in rows if r["status"] in {"unknown","conflict"}])
        groups[group] = dict(item=title, gap_impact=IMPACT[group], coverage=coverage)
    return groups


def historical_comparisons(records):
    comparisons = []
    for layer, field, member, expected, source in PRIOR:
        row = next((r for r in records[layer] if r["field"] == field), None)
        current = None
        if row and row["status"] in {"configuration readback", "runtime observation"}:
            value = row["value"]
            current = value.get(member) if member and isinstance(value, dict) else value
        status = "unknown" if current is None else ("agrees" if current == expected else "differs from archive")
        comparisons.append(dict(layer=layer, field=field, member=member, previous=expected,
                                current=current, source=source, comparison=status))
    return comparisons


def seal_manifest(root):
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            raw = path.read_bytes()
            files[path.relative_to(root).as_posix()] = dict(bytes=len(raw), sha256=digest(raw))
    manifest = root / "manifest.json"
    write_record(manifest, {"algorithm":"SHA-256", "files":files})
    archive = root / "g2a-evidence.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as output:
        for name in [*files, manifest.name]:
            output.write(root / name, name)
    with zipfile.ZipFile(archive) as saved:
        if sorted(saved.namelist()) != sorted([*files, manifest.name]) or saved.read(manifest.name) != manifest.read_bytes():
            raise OSError("Archive membership or manifest changed.")
        for name, rec in files.items():
            if digest(saved.read(name)) != rec["sha256"] or digest((root / name).read_bytes()) != rec["sha256"]:
                raise OSError("Evidence changed during archive verification.")
    archive_hash = digest(archive.read_bytes())
    write_new(root / "g2a-evidence.sha256", f"{archive_hash}  {archive.name}\n".encode("ascii"))
    return archive_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", required=True, choices=("host", "host-and-reef"),
                        help="Run the bound host observer, optionally followed by SSH to outer Reef.")
    parser.add_argument("--prompt-password", action="store_true",
                        help="Use the native SSH password prompt in an attached operator console.")
    args = parser.parse_args()
    if args.prompt_password and (args.collect != "host-and-reef" or not sys.stdin.isatty()):
        parser.error("--prompt-password needs --collect host-and-reef and an interactive console")
    if os.name != "nt":
        parser.error("this binding runs on the named Windows host")
    pwsh = shutil.which("pwsh.exe")
    if not pwsh:
        parser.error("PowerShell 7 is required on the observer")
    snapshots = {name:(HERE / name).read_bytes() for name in SOURCE_FILES}
    root, directory = create_evidence_root(pwsh, snapshots["new-evidence-root.ps1"])
    print(f"G2-a evidence directory: {root}", flush=True)
    start = utc()
    sources = {name:digest(data) for name, data in snapshots.items()}
    source_dir = root / "source"
    source_dir.mkdir()
    for name, data in snapshots.items():
        write_new(source_dir / name, data)
    write_record(root / "run.json", dict(started_utc=start, selection=args.collect, target=HOST,
                 vmx=r"F:\VMs\Reef\Reef.vmx", guest="reef-core-01", ssh_user=SSH_USER,
                 ssh_host=REEF, host_key_sha256=PIN, output_acl=directory, sources=sources))
    layers, records = {}, {}
    layers["windows"], records["windows"] = observe(
        root, "windows", lambda: invoke([*powershell(pwsh), "-File", str(source_dir / "host-readback.ps1")], timeout=45))
    if args.collect == "host-and-reef" and layers["windows"].get("identity_match") and layers["windows"]["status"] != "conflict":
        layers["reef"], records["reef"] = observe(
            root, "reef", lambda: read_reef(root, args.prompt_password, snapshots["reef_readback.py"]))
    else:
        reason = "Host-only selection." if args.collect == "host" else "Windows target binding did not complete."
        layers["reef"] = dict(status="not observed", reason=reason)
        records["reef"] = []
    incomplete = any(layers[k]["status"] != "recorded" for k in
                     (("windows",) if args.collect == "host" else ("windows","reef")))
    bios = next((r["status"] for r in records["reef"] if r["field"] == "smbios_uuid"), "unknown")
    write_record(root / "inventory.json", dict(
        scope="G2-a historical VMware development target", ended_utc=utc(), layers=layers,
        items=summarize(layers, records), documentation_status="incomplete" if incomplete else "readbacks recorded",
        guest_to_vmx_uuid=bios, historical_comparisons=historical_comparisons(records),
        interpretation="Endpoint identity and guest-to-VMX UUID corroboration are separate. "
                       "Resolve drift against source/BINDINGS.md by layer and date. Unknown fields remain open."))
    print(f"Evidence ZIP SHA-256: {seal_manifest(root)}")
    print("Readbacks and coverage saved." if not incomplete else "Incomplete readback. See inventory.json.")
    return 2 if incomplete else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Unavailable, OSError, KeyboardInterrupt) as error:
        print(f"Collection interrupted. Preserve any printed run directory. {error}", file=sys.stderr)
        sys.exit(2)
