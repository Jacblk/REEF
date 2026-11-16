"""Admit and export one detached dual-Habitat kernel-panic branch."""
import base64
import io
import json
from pathlib import Path
import re
import time
import uuid
from zipfile import ZipFile

import healthy_admin as healthy
import rehearsal_admin as common


BASE = healthy.BASE.parent / "panic"
MIB = 1024 ** 2
EXTRA_PROGRAMS = frozenset({"panic_admin.py", "panic_controller.py", "panic_actors.py", "local_supervisor.py"})
PROGRAMS = healthy.PROGRAMS | EXTRA_PROGRAMS
CONTROL_RUN = "6a04de663903468493525099aedfb916"
CONTROL_ARCHIVE = "70708667cace84b7f334b5d3c5858a6448ca219e29cd5ebea5f7b338353cc688"
CONTROL_VERIFICATION = "df099996dfd34cc4c665d90b712ad9ebaf30c6f99a458170246f0b8080938e7f"
SIDECARS = ("seal.json", "coverage.json", "tail.jsonl", "evidence.sha256", "payload-manifest.json")


def instance(run_id):
    return BASE / common.run_path(run_id).name


def healthy_prerequisite(encoded_report, run_id, profiles, hashes):
    """Bind the passing independent verdict to the immutable native control bytes."""
    common.check(isinstance(encoded_report, str) and len(encoded_report) <= 128 * 1024,
                 "Unexpected previous verification record")
    prior_verification = base64.b64decode(encoded_report, validate=True)
    common.check(common.sha(prior_verification) == CONTROL_VERIFICATION,
                 "The healthy control verification receipt differs")
    prior = json.loads(prior_verification)
    common.check(prior["run_id"] == CONTROL_RUN and prior["native"]["archive_sha256"] == CONTROL_ARCHIVE
                 and prior["verdict"] == "pass" and len(prior["gates"]) == 10
                 and all(g["verdict"] == "pass" for g in prior["gates"].values()),
                 "The verified healthy control was not admitted")
    folder = healthy.BASE / CONTROL_RUN / "evidence"
    common.trusted_directory(folder, private=True)
    raw = common.read(folder / "evidence.zip", 33 * MIB)
    common.check(common.sha(raw) == CONTROL_ARCHIVE, "Previous Reef-native archive differs")
    seal = json.loads(common.read(folder / "seal.json", MIB))
    manifest_sha256 = healthy.archive_manifest(folder, raw, seal)
    common.check(manifest_sha256 == prior["native"]["manifest_sha256"] and
                 seal["archive_sha256"] == CONTROL_ARCHIVE and seal["run_id"] == CONTROL_RUN,
                 "Previous native manifest or local seal differs")
    with ZipFile(io.BytesIO(raw)) as archive:
        cfg = json.loads(archive.read("configuration.json"))
    common.check(cfg["branch"] == "healthy" and cfg["run_id"] == CONTROL_RUN and
                 cfg["source_sha256"] == {name: hashes[name] for name in healthy.PROGRAMS},
                 "Prior control or frozen shared sources differ")
    previous_instances = {r: cfg["profiles"][r]["instance"] for r in ("a", "b")}
    previous_guest_boots = {r: prior["gates"][r.upper() + "_registration_and_KVM"]["observations"]["guest_boot"]
                            for r in ("a", "b")}
    previous_grant = prior["gates"]["A_scoped_healthy_stop"]["observations"]["grant"]
    ledger_name = f"{uuid.UUID(CONTROL_RUN)}.{previous_grant}.stop"
    ledger = common.read(folder / ledger_name, 256)
    ledger_hash = common.sha(ledger)
    common.check(re.fullmatch(rb"[0-9a-f]{64}\nSPENT\n", ledger) and ledger_hash ==
                 prior["gates"]["A_scoped_healthy_stop"]["observations"]["ledger_sha256"],
                 "Previous healthy grant is not spent")
    old_ids = {str(uuid.UUID(CONTROL_RUN)), previous_grant, *previous_instances.values(), *previous_guest_boots.values()}
    current = {str(uuid.UUID(run_id)), profiles["a"]["instance"], profiles["b"]["instance"]}
    common.check(len(current) == 3 and old_ids.isdisjoint(current), "Branch identities collide with the healthy control")
    old_processes = {}
    for role in ("a", "b"):
        old = cfg["profiles"][role]
        new = profiles[role]
        common.check(all(old[k] == new[k] for k in ("uid", "gid", "inputs")),
                     "Frozen launch role or image changed")
        leaf = Path("/sys/fs/cgroup") / old["expected_cgroup"].lstrip("/")
        target = prior["gates"][role.upper() + "_registration_and_KVM"]["observations"]["target"]
        try:
            process_start = int(Path(f"/proc/{target['pid']}/stat").read_bytes().rsplit(b")", 1)[1].split()[19])
        except FileNotFoundError:
            process_start = None
        record = {"pid": target["pid"], "recorded_start_ticks": target["start_ticks"],
                  "current_start_ticks": process_start, "leaf_present": leaf.exists()}
        common.check(not record["leaf_present"] and (process_start != target["start_ticks"] or
                     target["reef_boot"] != Path("/proc/sys/kernel/random/boot_id").read_text().strip()),
                     "Previous healthy workload or its cgroup is still present")
        old_processes[role] = record
    return {"previous_run": CONTROL_RUN, "archive_sha256": CONTROL_ARCHIVE, "verification_sha256": CONTROL_VERIFICATION,
            "manifest_sha256": manifest_sha256, "previous_grant": previous_grant, "previous_instances": previous_instances,
            "previous_guest_boots": previous_guest_boots, "previous_processes": old_processes,
            "previous_ledger_sha256": ledger_hash, "previous_grant_spent": True, "passed_gates": sorted(prior["gates"]),
            "shared_sources": cfg["source_sha256"], "images": {r: cfg["profiles"][r]["inputs"] for r in ("a", "b")},
            "observed": common.stamp()}


def install(root, sources):
    common.check(set(sources) == PROGRAMS, "Panic program manifest differs")
    hashes = healthy.install_programs(root, {n: sources[n] for n in healthy.PROGRAMS})
    for name in sorted(EXTRA_PROGRAMS):
        item = sources[name]
        raw = base64.b64decode(item["data"], validate=True)
        common.check(0 < len(raw) <= 256 * 1024 and common.sha(raw) == item["sha256"], "Invalid source: " + name)
        compile(raw, name, "exec")
        path = root / "program" / name
        common.create(path, raw)
        common.check(common.read(path, len(raw)) == raw, "Installed member differs: " + name)
        hashes[name] = item["sha256"]
    return hashes


def arm(run_id, sources, ssh_connection, notice, host_capacity, rendered, healthy_verification_b64):
    root = instance(run_id)
    unit = "reef-dual-panic-" + run_id + ".service"
    receipt = {"run_id": run_id, "unit": unit, "started": common.stamp(), "ready_to_disconnect": False}
    try:
        receipt["root_identity"] = common.identity(ssh_connection)
        common.check(isinstance(host_capacity, dict) and host_capacity.get("admitted") is True,
                     "Windows dual-workload admission failed")
        common.check(isinstance(notice, dict) and set(notice) == {"port", "key_hex"} and
                     type(notice["port"]) is int and 1024 <= notice["port"] <= 65535 and
                     re.fullmatch("[0-9a-f]{64}", notice["key_hex"]), "Invalid seal notice binding")
        common.trusted_directory(BASE.parent)
        BASE.mkdir(mode=0o700, exist_ok=True)
        common.trusted_directory(BASE, private=True)
        root.mkdir(mode=0o700)
        for sub in ("program", "evidence"):
            (root / sub).mkdir(mode=0o700)
        common.sync_dir(BASE)
        hashes = receipt["source_sha256"] = install(root, sources)
        profiles = healthy.check_profiles(root, rendered)["profiles"]
        previous = healthy_prerequisite(healthy_verification_b64, run_id, profiles, hashes)
        receipt["healthy_prerequisite"] = previous
        healthy.RUNTIME.mkdir(mode=0o755, exist_ok=True)
        common.trusted_directory(healthy.RUNTIME)
        binding = receipt["binding"] = common.load_witness(root).bind_setup(ssh_connection)
        argv = healthy.service_argv(root, unit)
        common.check(argv[-2:] == [str(root / "program/healthy_controller.py"), str(root)],
                     "Unexpected detached service entry point")
        argv[-2] = str(root / "program/panic_controller.py")
        plan = {"run_id": run_id, "branch": "panic", "healthy_stop_enabled": False, "unit": unit,
                "binding": binding, "reef_boot": binding["boot_id"], "client_ip": binding["client"][0],
                "notice": notice, "profiles": profiles, "host_capacity": host_capacity, "source_sha256": hashes,
                "healthy_prerequisite": previous, "branch_watchdog_s": 240, "rescue_and_seal_tail_s": 50,
                "unit_argv": argv, "recorded": common.stamp()}
        common.create(root / "plan.json", (json.dumps(plan, sort_keys=True) + "\n").encode())
        start = receipt["start_service"] = common.command(argv)
        common.check(start["exit"] == 0, "Detached panic unit failed to start")
        deadline = time.monotonic() + 175
        while time.monotonic() < deadline:
            if (root / "evidence/ready.json").is_file():
                break
            if (root / "evidence/first-failure.json").is_file() or (root / "evidence/seal.json").is_file():
                raise ValueError("Panic branch stopped before arming")
            time.sleep(.1)
        ready = json.loads(common.read(root / "evidence/ready.json", MIB))
        props = common.service_properties(unit)
        receipt.update(ready=ready, unit_readback=props)
        v = props["values"]
        common.check(ready["run_id"] == run_id and ready["boot_id"] == binding["boot_id"] and ready["unit"] == unit
                     and ready["branch"] == "panic" and ready["healthy_stop_enabled"] is False
                     and ready["service_pid"] == int(v["MainPID"]) and v["ActiveState"] == "active"
                     and v["Transient"] == "yes" and v["ControlGroup"] == "/system.slice/" + unit
                     and v["NoNewPrivileges"] == "yes" and all(set(v[k].upper().split()) == set(healthy.CAPS)
                     for k in ("CapabilityBoundingSet", "AmbientCapabilities")), "Detached unit admission differs")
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


def collect(run_id, ssh_connection, expected_sha256=None):
    common.check(isinstance(expected_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", expected_sha256),
                 "Expected the digest from the passive seal notice")
    root = instance(run_id)
    identity = common.identity(ssh_connection)
    evidence = root / "evidence"
    for path in (root, root / "program", evidence):
        common.trusted_directory(path, private=True)
    plan = json.loads(common.read(root / "plan.json", 2 * MIB))
    common.check(plan["run_id"] == run_id and plan["branch"] == "panic" and plan["healthy_stop_enabled"] is False
                 and plan["reef_boot"] == identity["reef_boot"] and set(plan["source_sha256"]) == PROGRAMS
                 and plan["healthy_prerequisite"]["verification_sha256"] == CONTROL_VERIFICATION,
                 "Panic export binding differs")
    for name, digest in plan["source_sha256"].items():
        common.check(common.sha(common.read(root / "program" / name, 256 * 1024)) == digest,
                     "Installed source differs: " + name)
    parts = {n: common.read(evidence / n, 8 * MIB) for n in SIDECARS}
    seal = json.loads(parts["seal.json"])
    coverage = json.loads(parts["coverage.json"])
    raw = common.read(evidence / "evidence.zip", 33 * MIB)
    digest = common.sha(raw)
    common.check(digest == expected_sha256 == seal["archive_sha256"] == coverage["archive_sha256"]
                 and seal["run_id"] == coverage["run_id"] == run_id
                 and seal["boot_id"] == coverage["boot_id"] == identity["reef_boot"]
                 and len(raw) == seal["archive_bytes"] and common.sha(parts["seal.json"]) == coverage["seal_sha256"]
                 and common.sha(parts["tail.jsonl"]) == coverage["tail_sha256"]
                 and parts["evidence.sha256"] == (digest + "  evidence.zip\n").encode(), "Panic seal differs")
    return {"run_id": run_id, "unit": plan["unit"], "root_identity": identity,
            "collection_transport": healthy.collection_transport(root, plan, ssh_connection, coverage),
            "archive_b64": base64.b64encode(raw).decode(), "archive_bytes": len(raw), "archive_sha256": digest,
            "payload_manifest_sha256": healthy.archive_manifest(evidence, raw, seal),
            "sidecars": {n: {"bytes": len(v), "sha256": common.sha(v), "data": base64.b64encode(v).decode()}
                         for n, v in parts.items()}, "ended": common.stamp()}
