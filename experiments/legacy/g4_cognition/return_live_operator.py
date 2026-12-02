"""Coordinate one authorized isolated return trial and preserve its root evidence.

Run on Reef as root with a sealed source tree and independently pinned inputs.
The real registry is read only. Only fresh per-run clones are reset and mounted.
"""

import argparse
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
import zipfile
from zoneinfo import ZoneInfo


sys.dont_write_bytecode = True
REGISTRY = Path("/var/lib/reef-g4-private-state")
TARGETS = {"B": REGISTRY / "B", "entry": REGISTRY / "entry"}
HEAD4 = "5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39"
BASE4 = "01b742f21d6a67b919e9a5fc40c3238559d57938e8bfe44cfccd2a59cf3d238a"
SUITES = (
    ("g4_cognition", "test_return_admission"), ("g4_cognition", "test_return_guest"),
    ("g4_cognition", "test_verify_return_archive"), ("g4_cognition", "test_persistent_store"),
    ("g4_cognition", "test_followup_store"), ("g4_cognition", "test_index_store"),
    ("g4_cognition", "test_idle_guest"), ("g4_cognition", "test_followup_guest"),
    ("g4_cognition", "test_service"), ("rest_preference", "test_g4_inbox"),
    ("rest_preference", "test_service"), ("g4_cognition", "test_return_live_stage"),
    ("g4_cognition", "test_verify_return_run"), ("g4_cognition", "test_return_live_operator"),
)


def require(value, message):
    if not value:
        raise RuntimeError(message)


def stamp():
    return {"new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def emit(event, **details):
    print(json.dumps({"event": event, **stamp(), **details}, sort_keys=True), flush=True)


def invoke(argv, timeout=20):
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                          env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
    require(done.returncode == 0, "Command failed: " + str(argv[0]))
    return done.stdout


def tree(root):
    result = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "Unexpected registry object")
        record = {"uid": info.st_uid, "gid": info.st_gid, "mode": stat.S_IMODE(info.st_mode),
                  "device": info.st_dev, "inode": info.st_ino, "bytes": info.st_size}
        if stat.S_ISREG(info.st_mode):
            record["sha256"] = sha(path)
        result[path.relative_to(root).as_posix()] = record
    return result


def copy_tree(source, destination):
    """Copy regular objects to new inodes, preserving owners and permissions."""
    require(not destination.exists() and source.resolve(strict=True) == source, "Unsafe clone location")
    original = tree(source)
    shutil.copytree(source, destination, copy_function=shutil.copy2)
    for name, record in original.items():
        path = destination / name
        os.chown(path, record["uid"], record["gid"], follow_symlinks=False)
        path.chmod(record["mode"])
        info = path.lstat()
        require((info.st_dev, info.st_ino) != (record["device"], record["inode"]), "Clone aliases an original inode")
        require(info.st_uid == record["uid"] and info.st_gid == record["gid"] and
                stat.S_IMODE(info.st_mode) == record["mode"], "Clone metadata differs")
        if "sha256" in record:
            require(info.st_nlink == 1 and sha(path) == record["sha256"], "Clone bytes or link count differ")
    return {"original": original, "clone": tree(destination)}


def reset_clone(clone, expected_parent):
    require(clone.parent == expected_parent and clone.name == "clone-B" and
            clone.resolve(strict=True) == clone and expected_parent.resolve(strict=True) == expected_parent,
            "Refusing a reset outside the fresh clone")
    base = clone / "return" / "base-head.json"
    require(sha(base) == BASE4, "The retained H38 head bytes differ")
    raw = base.read_bytes()
    head = json.loads(raw)
    require(head["generation"] == 4 and head["sha256"] == HEAD4 and head["principal"] == "B"
            and head["uid"] == 981, "The retained H38 anchor differs")
    before = tree(clone)
    with (clone / "head.json").open("wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    target = clone / "return"
    require(target.resolve(strict=True) == target and target.parent == clone, "Unsafe clone return directory")
    shutil.rmtree(target)
    after = tree(clone)
    require(sha(clone / "head.json") == BASE4 and not target.exists(), "Clone reset failed")
    for name, record in before.items():
        if name == "." or name == "head.json" or name == "return" or name.startswith("return/"):
            continue
        require(after[name] == record, "Clone reset changed unrelated history")
    return {"head": head, "head_file_sha256": sha(clone / "head.json"), "tree": after}


def load_wrapper(source):
    path = source / "experiments" / "legacy" / "g4_cognition" / "return_live_stage.py"
    spec = importlib.util.spec_from_file_location("return_operator_wrapper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def frozen_files(source):
    require(source.resolve(strict=True) == source, "Unexpected source symlink")
    files = {}
    for path in [source, *sorted(source.rglob("*"))]:
        info = path.lstat()
        require(info.st_uid == 0 and not info.st_mode & 0o022 and
                (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)), "Unsealed source object")
        if stat.S_ISREG(info.st_mode):
            require(not info.st_mode & 0o222, "Writable frozen source file")
            files[path.relative_to(source).as_posix()] = {"bytes": info.st_size, "sha256": sha(path)}
    return files


def source_check(source, archive, expected_sha):
    require(sha(archive) == expected_sha, "Uploaded source archive digest differs")
    actual = frozen_files(source)
    archived = {}
    with tarfile.open(archive, "r:gz") as package:
        for member in package.getmembers():
            name = member.name
            path = Path(name)
            require(not path.is_absolute() and ".." not in path.parts and "\\" not in name,
                    "Unsafe source archive member")
            if member.isdir():
                continue
            require(member.isfile() and name not in archived and 0 <= member.size <= 32 << 20,
                    "Nonregular or duplicate source member")
            raw = package.extractfile(member).read()
            archived[name] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    require(actual == archived, "Extracted source membership or bytes differ from the archive")
    return actual


def host_check(preflight, full, wrapper):
    import pwd
    require(os.getresuid() == (0, 0, 0) and socket.gethostname() == preflight["host"] == "reef-core-01",
            "Unexpected Reef operator or host")
    require(full.base.BOOT.read_text().strip() == preflight["reef_boot"], "Reef boot changed")
    bios = Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()
    require(bios == preflight["guest_bios_uuid"].lower(), "Reef BIOS UUID differs")
    key = invoke(["ssh-keygen", "-lf", "/etc/ssh/ssh_host_ed25519_key.pub", "-E", "sha256"]).decode().split()[1]
    require(key == preflight["host_key"], "Reef SSH host key differs")
    for role, bound in preflight["accounts"].items():
        account = pwd.getpwnam(bound["name"])
        require((account.pw_uid, account.pw_gid, account.pw_shell) ==
                (bound["uid"], bound["gid"], bound["shell"]) and
                sorted(os.getgrouplist(account.pw_name, account.pw_gid)) == sorted(bound["groups"]),
                "Account identity or group boundary differs: " + role)
    images = {"kernel_sha256": sha(full.cycle.STOCK / "vmlinuz"),
              "stock_initramfs_sha256": sha(full.cycle.STOCK / "initramfs.cpio"),
              "qemu_sha256": sha(full.base.QEMU)}
    require(images == preflight["images"], "Boot image identity differs")
    require(tree(TARGETS["B"]) == preflight["B_tree"] and
            tree(TARGETS["entry"]) == preflight["entry_tree"], "Enrolled registry changed after the read-only preflight")
    require(sha(full.one.H37_LEDGER) == preflight["h37_ledger"]["sha256"] and
            full.one.provider.ledger_hashes() == {name: {key: row[key] for key in ("bytes", "sha256")}
                                                 for name, row in preflight["provider_ledger"].items()},
            "Historical ledger identity differs")
    memory = int(re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    free = {str(p): shutil.disk_usage(p).free for p in (Path("/run"), Path("/var/lib"), Path("/var/tmp"))}
    require(memory >= 1536 << 20 and min(free.values()) >= 100 << 20, "Insufficient resource headroom")
    watch = sys.modules["g4_watch"]
    processes = watch.stopped_processes(981, watch.inode(full.base.QEMU.stat()))
    require(not processes["qemu_matches"] and not processes["b_processes"] and not processes["b_kvm_descriptors"],
            "A QEMU or B process is already running")
    return {"reef_boot": preflight["reef_boot"], "images": images, "memory_available_bytes": memory,
            "free_bytes": free, "processes": processes,
            "registry": {name: wrapper.tree_snapshot(path) for name, path in TARGETS.items()}, **stamp()}


def group_members(pgid):
    result = []
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            fields = (path / "stat").read_text().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if int(fields[2]) == pgid:
            require(int(fields[3]) == pgid, "The owned process group has another session identity")
            result.append({"pid": int(path.name), "state": fields[0], "start_ticks": fields[19]})
    return sorted(result, key=lambda row: row["pid"])


def drain_owned_group(child, evidence):
    """Drain only the session group created for this exact subprocess."""
    result = {"pgid": child.pid, "started": stamp(), "signals": []}
    try:
        child.poll()
        result["before"] = group_members(child.pid)
        remaining = result["before"]
        for number, grace in ((signal.SIGTERM, 5), (signal.SIGKILL, 3)):
            if not remaining:
                break
            try:
                os.killpg(child.pid, number)
                result["signals"].append(int(number))
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline:
                child.poll()
                remaining = group_members(child.pid)
                if not remaining:
                    break
                time.sleep(.1)
        result["after"] = remaining
        result["verdict"] = "pass" if not remaining else "fail"
        require(not remaining, "An owned subprocess group did not drain")
    except Exception:
        result["verdict"] = "fail"
        result["error"] = traceback.format_exc()
        raise
    finally:
        result["finished"] = stamp()
        write(evidence, result)
    return result


def regressions(source, out, run):
    result = {"verdict": "incomplete", "uid": os.geteuid(), "suites": [], "started": stamp()}
    with tempfile.TemporaryDirectory(prefix="reef-return-live-tests-" + run + "-", dir="/var/tmp") as value:
        scratch = Path(value)
        scratch.chmod(0o711)
        copied, temporary = scratch / "source", scratch / "tmp"
        shutil.copytree(source, copied)
        for path in [copied, *copied.rglob("*")]:
            path.chmod(0o755 if path.is_dir() else 0o644)
        temporary.mkdir(mode=0o1777)
        temporary.chmod(0o1777)
        busybox = shutil.which("busybox")
        require(busybox, "The existing BusyBox executable is unavailable")
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "TMPDIR": str(temporary),
               "REEF_INDEX_BUSYBOX": busybox, "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            for group, name in SUITES:
                emit("offline_suite_started", suite=group + "/" + name)
                began = stamp()
                suite_record = {"suite": group + "/" + name, "started": began, "verdict": "incomplete"}
                result["suites"].append(suite_record)
                log = group + "-" + name
                timed_out = False
                with (out / (log + ".stdout")).open("xb") as stdout, (out / (log + ".stderr")).open("xb") as stderr:
                    child = subprocess.Popen(["/usr/bin/python3", "-B", "-m", "unittest", "tests.experiments.legacy." + group + "." + name.removesuffix(".py"), "-v"],
                                             cwd=copied, env=env,
                                             stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                             start_new_session=True)
                    try:
                        child.wait(timeout=180)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                    finally:
                        suite_record["timed_out"] = timed_out
                        group_cleanup = drain_owned_group(child, out / (log + ".group-cleanup.json"))
                raw = (out / (log + ".stderr")).read_text()
                count = re.search(r"\nRan (\d+) tests? in ", raw)
                passed = (not timed_out and child.returncode == 0 and count and int(count[1]) > 0 and
                          re.search(r"\nOK\s*$", raw) and "skipped" not in raw.lower())
                suite_record.update(returncode=child.returncode, timed_out=timed_out,
                                    tests=int(count[1]) if count else None,
                                    process_group_cleanup=group_cleanup["verdict"],
                                    verdict="pass" if passed else "fail", finished=stamp())
                require(passed, "Offline regression failed: " + group + "/" + name)
                emit("offline_suite_passed", suite=group + "/" + name)
            result["verdict"] = "pass"
        finally:
            result["finished"] = stamp()
            write(out / "summary.json", result)
    return result


def scoped_unit(name, run):
    return name == "reef-g4f-" + run + "-bootstrap-b.service" or re.fullmatch(
        "reef-g4r-" + re.escape(run) + r"-[0-9a-f]{32}-b\.service", name) is not None


def unit_properties(unit):
    fields = "Id,LoadState,ActiveState,SubState,MainPID,InvocationID,Transient,User,ControlGroup"
    done = subprocess.run(["systemctl", "show", "--property=" + fields, unit], capture_output=True, timeout=10)
    row = dict(line.split("=", 1) for line in done.stdout.decode().splitlines() if "=" in line)
    require(done.returncode in (0, 4) and row.get("LoadState"), "Cannot inspect scoped unit")
    return row


def original_invocations(out, run):
    """Use historical launch observations, never a current unit read, as authority."""
    records = {}
    for folder in (out / "wrapper-run" / "live").glob("boot-*"):
        candidates, requests = [], set()
        events = folder / "events.jsonl"
        if events.exists():
            for raw in events.read_bytes().splitlines():
                row = json.loads(raw)
                if row.get("event") == "requested_normal_b_unit":
                    requests.add(row["unit"])
                if row.get("event") == "registered_b":
                    candidates.append((row["unit"], row["status"]["InvocationID"]))
                if row.get("event") == "authorized_bound_b_unit_cleanup":
                    candidates.append((row["unit"], row["invocation"]))
        post = folder / "post-release.json"
        if post.exists():
            row = json.loads(post.read_bytes())
            candidates.append((row["unit"], row["invocation"]))
        for name, invocation in candidates:
            require(name in requests and scoped_unit(name, run) and re.fullmatch(r"[0-9a-f]{32}", invocation),
                    "Malformed original launch authority")
            require(name not in records or records[name] == invocation, "Conflicting original invocation records")
            records[name] = invocation
    return records


def cleanup_units(run, full, out):
    names = set()
    for line in invoke(["systemctl", "list-units", "--all", "--plain", "--no-legend", "--no-pager"]).decode().splitlines():
        name = line.split()[0]
        if scoped_unit(name, run):
            names.add(name)
    # Only exact run-bound names read from the manager may reach a stop command.
    records, unresolved = [], []
    originals = original_invocations(out, run)
    observed_units = {name: unit_properties(name) for name in sorted(names)}
    write(out / "cleanup-before.json", {"original_invocations": originals,
                                          "observed_units": observed_units, **stamp()})
    for name in sorted(names):
        before = observed_units[name]
        if before.get("InvocationID") != originals.get(name) or name not in originals:
            # The fixed RuntimeMaxSec may finish a launch that failed before its
            # identity was recorded. Waiting does not grant authority to stop it.
            record = {"unit": name, "before": before, "stop_issued": False,
                      "invocation_matched": False, "started": stamp()}
            emit("unbound_cleanup_wait", unit=name)
            deadline, heartbeat = time.monotonic() + 110, time.monotonic() + 25
            observed = before
            while int(observed.get("MainPID", "0")) and time.monotonic() < deadline:
                time.sleep(1)
                observed = unit_properties(name)
                if time.monotonic() >= heartbeat:
                    emit("unbound_cleanup_observation", unit=name, main_pid=int(observed.get("MainPID", "0")))
                    heartbeat = time.monotonic() + 25
            record.update(after=observed, finished=stamp())
            records.append(record)
            unresolved.append(name)
            continue
        require(before.get("Id") == name and before["Transient"] == "yes" and
                before["User"] in ("981", "reef-g2c-b") and re.fullmatch(r"[0-9a-f]{32}", before["InvocationID"]),
                "Refusing to stop an unbound unit")
        pid = int(before["MainPID"])
        if pid:
            proc = Path("/proc") / str(pid)
            argv = (proc / "cmdline").read_bytes().split(b"\0")
            uid = re.search(r"^Uid:\s+(.+)$", (proc / "status").read_text(), re.M)[1].split()
            require(uid == ["981"] * 4 and os.path.samestat((proc / "exe").stat(), full.base.QEMU.stat())
                    and b"-name" in argv and argv[argv.index(b"-name") + 1] == name[:-8].encode()
                    and before["ControlGroup"] == "/system.slice/" + name,
                    "Refusing to stop a different process")
        require(unit_properties(name) == before, "Scoped unit changed before its stop")
        done = subprocess.run(["systemctl", "stop", name], capture_output=True, timeout=30)
        after = unit_properties(name)
        deadline = time.monotonic() + 5
        while (done.returncode == 0 and time.monotonic() < deadline and
               (after["LoadState"] != "not-found" or (full.cycle.CGROUP / name).exists())):
            require(after["LoadState"] == "not-found" or after["InvocationID"] == originals[name],
                    "A different invocation appeared after the scoped stop")
            time.sleep(.1)
            after = unit_properties(name)
        records.append({"unit": name, "before": before, "returncode": done.returncode, "after": after,
                        "stop_issued": True, "invocation_matched": True,
                        "recorded_invocation": originals[name], **stamp()})
        require(done.returncode == 0 and after["LoadState"] == "not-found" and
                not (full.cycle.CGROUP / name).exists(), "Scoped unit did not disappear")
    remaining = [path.name for path in full.cycle.CGROUP.iterdir() if scoped_unit(path.name, run)]
    write(out / "scoped-cleanup.json", {"units": records, "remaining_cgroups": remaining,
                                         "unresolved_units": unresolved, **stamp()})
    require(not remaining and not unresolved, "A run-specific unit or cgroup could not be safely cleared")


def namespace(config_path):
    info = config_path.lstat()
    require(config_path.is_absolute() and config_path.resolve(strict=True) == config_path and
            stat.S_ISREG(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o400
            and info.st_size <= 1 << 20, "Unsealed namespace configuration")
    config = json.loads(config_path.read_bytes())
    source, out = Path(config["source"]), Path(config["out"])
    require(config_path == out / "namespace-config.json", "Unexpected namespace configuration location")
    require(source_check(source, Path(config["source_archive"]), config["binding"]["source_archive_sha256"])
            == config["binding"]["source_files"], "Namespace source differs from the pinned archive")
    wrapper = load_wrapper(source)
    require(os.getresuid() == (0, 0, 0) and os.readlink("/proc/self/ns/mnt") != os.readlink("/proc/1/ns/mnt"),
            "Expected a fresh private mount namespace")
    invoke(["mount", "--make-rprivate", "/"])
    mounted = []
    try:
        for name, target in TARGETS.items():
            invoke(["mount", "--bind", str(out / ("clone-" + name)), str(target)])
            mounted.append(target)
        rows = wrapper.mountinfo(Path("/proc/self/mountinfo").read_text())
        binding = config["binding"]
        binding["mounts"] = {}
        for name, target in TARGETS.items():
            matches = [row for row in rows if row["mount_point"] == str(target)]
            require(len(matches) == 1, "Isolated registry mount is ambiguous")
            clone = out / ("clone-" + name)
            binding["mounts"][name] = {"source": str(clone), **wrapper.identity(clone.stat()),
                                        "mount_id": matches[0]["mount_id"]}
        wrapper.validate_binding(binding)
        write(out / "binding.json", binding)
        (out / "binding.json").chmod(0o400)
        for mode in ("preflight", "run"):
            destination = out / ("wrapper-" + mode)
            destination.mkdir(mode=0o700)
            code = wrapper.execute(mode, binding, destination)
            require(code == 0, "Wrapper " + mode + " did not pass")
        return 0
    finally:
        unmounted = []
        for target in reversed(mounted):
            done = subprocess.run(["umount", str(target)], capture_output=True, timeout=10)
            unmounted.append({"target": str(target), "returncode": done.returncode,
                              "stderr": done.stderr.decode(errors="replace")})
        write(out / "namespace-unmount.json", {"results": unmounted, **stamp()})
        require(all(row["returncode"] == 0 for row in unmounted), "Private namespace unmount failed")


def monitor(config_path, source, out):
    argv = ["unshare", "--mount", "--propagation", "private", "/usr/bin/python3", "-I", "-B",
            str(source / "experiments/legacy/g4_cognition/return_live_operator.py"), "--namespace-config", str(config_path)]
    with (out / "namespace.stdout").open("xb") as stdout, (out / "namespace.stderr").open("xb") as stderr:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True)
        seen, deadline, heartbeat = set(), time.monotonic() + 600, time.monotonic()
        try:
            while child.poll() is None:
                require(time.monotonic() < deadline, "The isolated trial exceeded its time budget")
                for index in (1, 2, 3):
                    path = out / "wrapper-run/live" / ("boot-" + str(index)) / "post-release.json"
                    if path.exists() and index not in seen:
                        try:
                            post = json.loads(path.read_bytes())
                        except json.JSONDecodeError:
                            continue
                        seen.add(index)
                        emit("visit_released", visit=index, outcome=post["outcome"], qemu_pid=post["qemu_pid"])
                if time.monotonic() >= heartbeat:
                    emit("trial_observation", completed_visits=sorted(seen))
                    heartbeat = time.monotonic() + 30
                time.sleep(.5)
            require(child.returncode == 0, "The isolated namespace process failed")
            return child.returncode
        finally:
            drain_owned_group(child, out / "namespace-group-cleanup.json")


def package(directory, destination, excluded=()):
    records = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if relative.parts[0] in excluded or path.is_dir():
            continue
        require(path.is_file() and not path.is_symlink(), "Unexpected proof artifact")
        records[relative.as_posix()] = {"bytes": path.stat().st_size, "sha256": sha(path)}
    require(len(records) <= 1000 and sum(row["bytes"] for row in records.values()) <= 64 << 20,
            "Proof package budget exceeded")
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in records:
            archive.write(directory / name, name)
    with zipfile.ZipFile(destination) as archive:
        require(set(archive.namelist()) == set(records), "Package membership differs")
        for name, record in records.items():
            raw = archive.read(name)
            require(len(raw) == record["bytes"] and hashlib.sha256(raw).hexdigest() == record["sha256"],
                    "Package readback differs")
    return {"name": destination.name, "bytes": destination.stat().st_size, "sha256": sha(destination), "members": records}


def run(args):
    require(sys.platform.startswith("linux") and os.getresuid() == (0, 0, 0), "Use root on Reef")
    require(re.fullmatch(r"[0-9a-f]{32}", args.run) and re.fullmatch(r"[0-9a-f]{32}", args.invitation)
            and args.run != args.invitation, "Invalid fresh trial identifiers")
    expected_out = Path("/var/lib") / ("reef-g4-live-operator-" + args.run)
    require(args.out == expected_out and not args.out.exists(), "Expected a fresh run-specific operator directory")
    require(args.source.is_absolute() and args.source.resolve(strict=True) == args.source and
            not args.source.is_relative_to(args.out), "Source must be outside the private operator directory")
    require(sha(args.preflight) == args.preflight_sha256, "Read-only preflight digest differs")
    preflight = json.loads(args.preflight.read_bytes())
    sources = source_check(args.source, args.source_archive, args.source_sha256)
    wrapper = load_wrapper(args.source)
    require(sha(args.source / "experiments/legacy/g4_cognition/accepted-design.md") == args.terms_sha256,
            "Accepted terms digest differs")
    full = wrapper.configure({"run": args.run, "invitation": args.invitation, "terms_sha256": args.terms_sha256})
    args.out.mkdir(mode=0o700)
    out = args.out
    result = {"format": "reef-return-live-operator-v1", "run": args.run, "verdict": "incomplete", "started": stamp()}
    before = None
    try:
        shutil.copyfile(args.preflight, out / "preflight-input.json")
        require(sha(out / "preflight-input.json") == args.preflight_sha256, "Preflight copy differs")
        shutil.copyfile(args.source_archive, out / "source.tar.gz")
        write(out / "source-integrity.json", {"archive_sha256": args.source_sha256, "files": sources,
                                              "preflight_input_sha256": args.preflight_sha256})
        before = host_check(preflight, full, wrapper)
        write(out / "global-before.json", before)
        runtime, retained = full.paths(args.run)
        require(not runtime.exists() and not retained.exists(), "Fresh runtime or retained path is occupied")
        tests = out / "tests"
        tests.mkdir(mode=0o700)
        regressions(args.source, tests, args.run)
        require(source_check(args.source, args.source_archive, args.source_sha256) == sources,
                "Frozen source changed during tests")
        clone_records = {name: copy_tree(target, out / ("clone-" + name)) for name, target in TARGETS.items()}
        write(out / "clone-before.json", clone_records)
        write(out / "clone-reset.json", reset_clone(out / "clone-B", out))
        for name in full.one.ENTRY_MODULES:
            target = out / "clone-entry" / name
            shutil.copyfile(args.source / "experiments/legacy/g4_cognition" / name, target)
            os.chown(target, 0, 0)
            target.chmod(0o444)
        require(tree(TARGETS["B"]) == preflight["B_tree"] and tree(TARGETS["entry"]) == preflight["entry_tree"],
                "Enrolled state changed while preparing isolated clones")
        binding = {"format": wrapper.FORMAT, "run": args.run, "invitation": args.invitation,
                   "reef_boot": preflight["reef_boot"], "hostname": preflight["host"],
                   "terms_sha256": args.terms_sha256, "source_archive_sha256": args.source_sha256,
                   "source_files": sources, "mounts": {},
                   "enrolled_identity": {name: wrapper.identity(target.stat()) for name, target in TARGETS.items()},
                   "enrolled_head_sha256": preflight["B_tree"]["head.json"]["sha256"],
                   "enrolled_edition_sha256": preflight["enrolled_head"]["sha256"], "images": preflight["images"]}
        config = out / "namespace-config.json"
        write(config, {"source": str(args.source), "source_archive": str(args.source_archive),
                       "out": str(out), "binding": binding})
        config.chmod(0o400)
        emit("starting_isolated_namespace", run=args.run)
        result["namespace_returncode"] = monitor(config, args.source, out)
        result["verdict"] = "pass"
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        try:
            cleanup_units(args.run, full, out)
        except Exception:
            result["cleanup_error"] = traceback.format_exc()
            result["verdict"] = "incomplete"
        try:
            write(out / "global-after-registry.json", {
                "registry": {name: wrapper.tree_snapshot(path) for name, path in TARGETS.items()}, **stamp()})
            after = host_check(preflight, full, wrapper)
            write(out / "global-after.json", after)
            require(before is not None and after["registry"] == before["registry"], "Real registry metadata or content changed")
            require(source_check(args.source, args.source_archive, args.source_sha256) == sources,
                    "Frozen source changed")
            runtime, _ = full.paths(args.run)
            if runtime.exists() and "cleanup_error" not in result:
                require(runtime == Path("/run") / ("reef-g4-live-" + args.run) and
                        runtime.resolve(strict=True) == runtime, "Unsafe runtime cleanup path")
                shutil.rmtree(runtime)
            write(out / "runtime-cleanup.json", {"path": str(runtime), "absent": not runtime.exists(), **stamp()})
            result["original_state_unchanged"] = True
            result["source_unchanged"] = True
        except Exception:
            result["cleanup_or_postflight_error"] = traceback.format_exc()
            result["verdict"] = "incomplete"
        result["finished"] = stamp()
        write(out / "operator-summary.json", result)
        if (out / "wrapper-run").exists():
            wrapper_archive = package(out / "wrapper-run", out / "wrapper-run.zip")
            write(out / "wrapper-run-archive.json", wrapper_archive)
        excluded = ("clone-B", "clone-entry", "wrapper-run", "wrapper-run.zip")
        inventory = {path.relative_to(out).as_posix(): {"bytes": path.stat().st_size, "sha256": sha(path)}
                     for path in sorted(out.rglob("*")) if path.is_file() and
                     path.relative_to(out).parts[0] not in excluded}
        write(out / "operator-manifest.json", {"format": "reef-return-live-operator-manifest-v1", "files": inventory})
        proof = package(out, out.parent / (out.name + "-proof.zip"), excluded=excluded)
        write(out / "proof-archive.json", proof)
        emit("operator_finished", verdict=result["verdict"], proof_sha256=proof["sha256"], proof=proof["name"])
    return 0 if result["verdict"] == "pass" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace-config", type=Path)
    for field in ("preflight", "source", "source-archive", "out"):
        parser.add_argument("--" + field, type=Path)
    for field in ("run", "invitation", "terms-sha256", "source-sha256", "preflight-sha256"):
        parser.add_argument("--" + field)
    args = parser.parse_args()
    os.umask(0o077)
    if args.namespace_config:
        return namespace(args.namespace_config)
    require(all(getattr(args, name.replace("-", "_")) is not None for name in (
        "preflight", "source", "source-archive", "out", "run", "invitation", "terms-sha256",
        "source-sha256", "preflight-sha256")), "Missing coordinator binding argument")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
