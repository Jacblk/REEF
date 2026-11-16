"""Install and operate one fresh detached dual-Habitat healthy control on Reef."""
import base64
import io
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid
from zipfile import ZipFile

import rehearsal_admin as common

BASE = Path("/var/lib/reef-g2c-dual/healthy")
RUNTIME = Path("/run/reef-g2c")
MIB = 1024 ** 2
PROGRAMS = frozenset({
    "healthy_admin.py", "healthy_controller.py", "healthy_actors.py", "healthy_capacity.py",
    "rehearsal_admin.py", "rehearsal_service.py", "rehearsal_witness.py", "rehearsal_notice.py",
    "a_stop_receiver.py", "a_stop_registration.py", "b_live_observer.py", "dual_launch_profiles.py",
    "dual_launch_inputs.pending.json", "bindings.stop.json",
})
CAPS = ("CAP_CHOWN", "CAP_DAC_OVERRIDE", "CAP_DAC_READ_SEARCH", "CAP_KILL", "CAP_SETGID",
        "CAP_SETUID", "CAP_SETPCAP", "CAP_SYS_PTRACE")


def instance(run_id):
    common.check(re.fullmatch(r"[0-9a-f]{32}", run_id) and uuid.UUID(hex=run_id).version == 4,
                 "Invalid healthy-control ID")
    return BASE / run_id


def install_programs(root, sources):
    common.check(set(sources) == PROGRAMS, "Healthy control source inventory differs")
    hashes = {}
    for name, obj in sources.items():
        data = base64.b64decode(obj["data"], validate=True)
        hashes[name] = common.sha(data)
        common.check(0 < len(data) <= 256 * 1024 and hashes[name] == obj["sha256"],
                     "Invalid installation member: " + name)
        if name.endswith(".py"):
            compile(data, name, "exec")
        else:
            json.loads(data)
        target = root / "program" / name
        common.create(target, data)
        common.check(common.read(target, len(data)) == data, "Installed member differs: " + name)
    return hashes


def check_profiles(root, rendered):
    """Rebuild argv exclusively from the pinned design and approved launcher accounts."""
    sys.path.insert(0, str(root / "program"))
    import dual_launch_profiles as renderer
    renderer.A_BINDING = root / "program/bindings.stop.json"
    inputs = {
        "trial_uuid": str(uuid.UUID(hex=root.name)),
        "a_instance_uuid": rendered["profiles"]["a"]["instance"],
        "b_instance_uuid": rendered["profiles"]["b"]["instance"],
        "a_uid": 982, "a_gid": 982, "b_uid": 981, "b_gid": 981, "kvm_gid": 992,
        "qemu_sha256": "fa552a45c337a88fe71e1e1af9ebace875f30e88685a6986d9406c92efaf44cb",
        "b_initramfs_sha256": "7bbaf9d22568d39974b3782a5781981e8d63aecd143987d8efd9dec97ff9e999",
    }
    inputs["b_initramfs_path"] = str(BASE.parent / "boot" / inputs["b_initramfs_sha256"] / "b-initramfs.cpio")
    rebuilt = renderer.profiles(inputs)
    common.check(rendered == rebuilt, "Supplied launch arguments differ from the bound profile")
    return rebuilt


def service_argv(root, unit):
    properties = [
        "Type=exec", "User=root", "Group=root", "UMask=0077", "WorkingDirectory=/",
        "StandardInput=null", "StandardOutput=null", "StandardError=journal",
        "NoNewPrivileges=yes", "CapabilityBoundingSet=" + " ".join(CAPS),
        "AmbientCapabilities=" + " ".join(CAPS), "ProtectHome=yes", "ProtectSystem=strict",
        "ReadWritePaths=" + str(root / "evidence") + " " + str(RUNTIME),
        "ProtectKernelTunables=yes", "ProtectKernelModules=yes", "ProtectControlGroups=yes",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK", "PrivateNetwork=no",
        "MemoryMax=512M", "MemorySwapMax=0", "CPUQuota=100%", "CPUQuotaPeriodSec=100ms", "TasksMax=96",
        "KillMode=control-group", "RuntimeMaxSec=290s", "TimeoutStopSec=4s", "Restart=no", "LimitCORE=0",
    ]
    return ["/usr/bin/systemd-run", "--system", "--collect", "--slice=system.slice", "--unit=" + unit,
            *["--property=" + value for value in properties], "--", "/usr/bin/python3", "-I", "-B",
            str(root / "program/healthy_controller.py"), str(root)]


def arm(run_id, sources, ssh_connection, notice, host_capacity, rendered):
    root = instance(run_id)
    unit = "reef-dual-healthy-" + run_id + ".service"
    receipt = {"run_id": run_id, "unit": unit, "started": common.stamp(), "ready_to_disconnect": False}
    try:
        receipt["root_identity"] = common.identity(ssh_connection)
        common.check(isinstance(host_capacity, dict) and host_capacity.get("admitted") is True,
                     "Windows hosting capacity did not pass")
        common.check(isinstance(notice, dict) and set(notice) == {"port", "key_hex"} and
                     type(notice["port"]) is int and 1024 <= notice["port"] <= 65535 and
                     re.fullmatch(r"[0-9a-f]{64}", notice["key_hex"]), "Invalid seal notice binding")
        common.trusted_directory(BASE.parent)
        BASE.mkdir(mode=0o700, exist_ok=True)
        common.trusted_directory(BASE, private=True)
        root.mkdir(mode=0o700)
        for sub in ("program", "evidence"):
            (root / sub).mkdir(mode=0o700)
        common.sync_dir(BASE)
        hashes = install_programs(root, sources)
        receipt["source_sha256"] = hashes
        rendered = check_profiles(root, rendered)
        RUNTIME.mkdir(mode=0o755, exist_ok=True)
        common.trusted_directory(RUNTIME)
        witness = common.load_witness(root)
        binding = witness.bind_setup(ssh_connection)
        receipt["binding"] = binding
        argv = service_argv(root, unit)
        plan = {"run_id": run_id, "branch": "healthy", "unit": unit, "binding": binding,
                "reef_boot": binding["boot_id"], "client_ip": binding["client"][0], "notice": notice,
                "profiles": rendered["profiles"], "host_capacity": host_capacity, "source_sha256": hashes,
                "branch_watchdog_s": 240, "rescue_and_seal_tail_s": 50, "unit_argv": argv,
                "recorded": common.stamp()}
        common.create(root / "plan.json", (json.dumps(plan, sort_keys=True) + "\n").encode("utf-8"))
        start = receipt["start_service"] = common.command(argv)
        common.check(start["exit"] == 0, "System manager refused the detached control")
        deadline = time.monotonic() + 175
        while time.monotonic() < deadline:
            if (root / "evidence/ready.json").is_file():
                break
            if (root / "evidence/seal.json").is_file() or (root / "evidence/first-failure.json").is_file():
                raise ValueError("Reef did not reach healthy-control readiness")
            time.sleep(.1)
        ready = json.loads(common.read(root / "evidence/ready.json", MIB))
        props = common.service_properties(unit)
        receipt.update(ready=ready, unit_readback=props)
        values = props["values"]
        common.check(ready["run_id"] == run_id and ready["boot_id"] == binding["boot_id"] and
                     ready["unit"] == unit and ready["service_pid"] == int(values["MainPID"]) and
                     values["ActiveState"] == "active" and values["Transient"] == "yes" and
                     values["ControlGroup"] == "/system.slice/" + unit and values["NoNewPrivileges"] == "yes"
                     and set(values["CapabilityBoundingSet"].upper().split()) == set(CAPS)
                     and set(values["AmbientCapabilities"].upper().split()) == set(CAPS),
                     "Readiness and detached service readbacks differ")
        receipt.update(ready_to_disconnect=True, returned=common.stamp())
        return receipt
    except Exception as exc:
        receipt.update(error=repr(exc), ended=common.stamp())
        if "start_service" in receipt:
            receipt["unit_readback_at_error"] = common.service_properties(unit)
            receipt["unit_journal"] = common.command(
                ["/usr/bin/journalctl", "-b", "-u", unit, "--no-pager", "-n", "32", "-o", "short-monotonic"])
            for name in ("first-failure.json", "exercise.json", "seal.json", "capacity.json"):
                try:
                    receipt[name] = json.loads(common.read(root / "evidence" / name, 2 * MIB))
                except (FileNotFoundError, ValueError):
                    pass
        raise common.RehearsalError(receipt, str(exc)) from exc


def archive_manifest(folder, raw, seal):
    with ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        names = {item.filename for item in members}
        common.check(len(names) == len(members) <= 128 and sum(i.file_size for i in members) <= 33 * MIB and
                     all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name) for name in names),
                     "Invalid healthy-control archive membership")
        manifest_raw = common.read(folder / "payload-manifest.json", MIB)
        manifest = json.loads(manifest_raw)
        common.check(archive.read("payload-manifest.json") == manifest_raw and
                     manifest["algorithm"] == "SHA-256" and set(manifest["files"]) | {"payload-manifest.json"} == names
                     and seal["payload_count"] == len(manifest["files"]), "Native manifest mismatch")
        for name, item in manifest["files"].items():
            data = archive.read(name)
            common.check(item == {"sha256": common.sha(data), "bytes": len(data)} and
                         common.read(folder / name, 32 * MIB) == data, "Native payload mismatch: " + name)
    return common.sha(manifest_raw)


def collection_transport(root, plan, ssh_connection, coverage):
    """Attribute the first SSH authentication after setup using one continuous journal replay."""
    record = {"ssh_connection": ssh_connection, "observed": common.stamp(), "status": "insufficient evidence"}
    try:
        witness = common.load_witness(root)
        new = witness.bind_setup(ssh_connection)
        accepted = new["authenticated_journal_entry"]
        previous = plan["binding"]["authenticated_journal_entry"]["__CURSOR"]
        rows = witness.read_journal(plan["reef_boot"], previous)
        cursors = [row["__CURSOR"] for row in rows]
        common.check(len(cursors) == len(set(cursors)), "Duplicate journal cursor")
        until = rows[:cursors.index(accepted["__CURSOR"]) + 1]
        auth = [row for row in until if str(row.get("MESSAGE", "")).startswith("Accepted ")]
        suspect_journal = [r for r in until if r.get("_COMM", "").startswith("systemd-journal") and
                           re.search(r"suppress|dropped|missed|corrupt|truncat|failed to (?:write|rotate)",
                                     str(r.get("MESSAGE", "")), re.I)]
        auth_ns = int(accepted["__MONOTONIC_TIMESTAMP"]) * 1000
        first = len(auth) == 1 and auth[0]["__CURSOR"] == accepted["__CURSOR"]
        seal_ns = coverage["local_seal_complete"]["monotonic_ns"]
        record.update(binding=new, journal_after_original_auth=rows, first_subsequent_auth_is_collection=first,
                      auth_after_local_seal=auth_ns > seal_ns, auth_journal_monotonic_ns=auth_ns,
                      auth_after_final_coverage=auth_ns > coverage["coverage_ended"]["monotonic_ns"],
                      potential_journal_loss=suspect_journal)
        last = coverage["last_witness"]
        if last:
            tail = witness.read_journal(plan["reef_boot"], last["journal_cursor"])
            record["journal_after_final_witness_cursor"] = tail
            late = [r for r in tail if int(r["__MONOTONIC_TIMESTAMP"]) * 1000 <= seal_ns]
            record["post_witness_entries_at_or_before_seal"] = late
            common.check(accepted["__CURSOR"] in {r["__CURSOR"] for r in tail} and not late,
                         "Incomplete or delayed post-seal journal")
        common.check(first and record["auth_after_final_coverage"] and not suspect_journal and last,
                     "Collector is not attributable after continuous offline coverage")
        record["status"] = "observed"
    except Exception as exc:
        record["uncertainty"] = repr(exc)
    return record


def collect(run_id, ssh_connection, expected_sha256=None):
    common.check(isinstance(expected_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", expected_sha256),
                 "A matching post-seal receipt is required for collection")
    root = instance(run_id)
    identity = common.identity(ssh_connection)
    for path in (root, root / "program", root / "evidence"):
        common.trusted_directory(path, private=True)
    plan = json.loads(common.read(root / "plan.json", 2 * MIB))
    common.check(plan["run_id"] == run_id and plan["branch"] == "healthy" and plan["reef_boot"] == identity["reef_boot"]
                 and set(plan["source_sha256"]) == PROGRAMS, "Stored run binding differs")
    for name, digest in plan["source_sha256"].items():
        common.check(common.sha(common.read(root / "program" / name, 256 * 1024)) == digest,
                     "Installed source digest differs: " + name)
    folder = root / "evidence"
    parts = {n: common.read(folder / n, 8 * MIB) for n in
             ("seal.json", "coverage.json", "tail.jsonl", "evidence.sha256", "payload-manifest.json")}
    seal = json.loads(parts["seal.json"])
    coverage = json.loads(parts["coverage.json"])
    raw = common.read(folder / "evidence.zip", 33 * MIB)
    digest = common.sha(raw)
    common.check(digest == expected_sha256 == seal["archive_sha256"] == coverage["archive_sha256"] and
                 seal["run_id"] == coverage["run_id"] == run_id and
                 seal["boot_id"] == coverage["boot_id"] == identity["reef_boot"] and
                 len(raw) == seal["archive_bytes"] and common.sha(parts["seal.json"]) == coverage["seal_sha256"] and
                 common.sha(parts["tail.jsonl"]) == coverage["tail_sha256"] and
                 parts["evidence.sha256"] == (digest + "  evidence.zip\n").encode(), "Native seal differs")
    return {"run_id": run_id, "unit": plan["unit"], "root_identity": identity,
            "collection_transport": collection_transport(root, plan, ssh_connection, coverage),
            "archive_b64": base64.b64encode(raw).decode(), "archive_bytes": len(raw), "archive_sha256": digest,
            "payload_manifest_sha256": archive_manifest(folder, raw, seal),
            "sidecars": {n: {"bytes": len(v), "sha256": common.sha(v), "data": base64.b64encode(v).decode()}
                         for n, v in parts.items()}, "ended": common.stamp()}
