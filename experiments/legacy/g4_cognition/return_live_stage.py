"""Bind a fresh isolated return trial before granting any Habitat execution.

The coordinator supplies private B and entry bind mounts. This wrapper never
creates mounts, restores the enrolled B, or changes the global installed entry.
Use separate fresh evidence directories for preflight and run invocations.
"""

import argparse
import ast
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import socket
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import traceback
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo


sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SOURCE_ROOT = HERE.parents[2]
REGISTRY = Path("/var/lib/reef-g4-private-state")
TARGETS = {"B": REGISTRY / "B", "entry": REGISTRY / "entry"}
FORMAT = "reef-g4-return-live-v1"
HEX32 = re.compile(r"[0-9a-f]{32}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")


def require(value, message):
    if not value:
        raise RuntimeError(message)


def stamp():
    return {"new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, value):
    with path.open("xb") as stream:
        stream.write(canonical(value) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def identity(info):
    return {"device": info.st_dev, "inode": info.st_ino}


def validate_binding(row):
    fields = {"format", "run", "invitation", "reef_boot", "hostname", "terms_sha256",
              "source_archive_sha256", "source_files", "mounts", "enrolled_identity",
              "enrolled_head_sha256", "enrolled_edition_sha256", "images"}
    require(isinstance(row, dict) and set(row) == fields and row["format"] == FORMAT,
            "Unexpected live binding fields")
    require(all(isinstance(row[key], str) and HEX32.fullmatch(row[key])
                for key in ("run", "invitation")) and row["run"] != row["invitation"],
            "Run and invitation must be distinct new operation IDs")
    require(str(UUID(row["reef_boot"])) == row["reef_boot"] and row["hostname"] == "reef-core-01",
            "Unbound Reef identity")
    for key in ("terms_sha256", "source_archive_sha256", "enrolled_head_sha256", "enrolled_edition_sha256"):
        require(isinstance(row[key], str) and HEX64.fullmatch(row[key]), "Invalid digest: " + key)
    require(isinstance(row["source_files"], dict) and 1 <= len(row["source_files"]) <= 1000,
            "Unbounded source manifest")
    for name, record in row["source_files"].items():
        path = PurePosixPath(name)
        require(name == path.as_posix() and not path.is_absolute() and ".." not in path.parts
                and "\\" not in name and isinstance(record, dict) and set(record) == {"bytes", "sha256"}
                and type(record["bytes"]) is int and 0 <= record["bytes"] <= 32 << 20
                and isinstance(record["sha256"], str) and HEX64.fullmatch(record["sha256"]),
                "Unsafe or malformed source member: " + name)
    required_source = {"experiments/legacy/g4_cognition/" + name for name in (
        "return_live_stage.py", "return_full_stage8.py", "return_stage.py", "return_guest.sh",
        "return_protocol.py", "return_store.py", "persistent_store.py", "accepted-design.md")}
    require(required_source <= set(row["source_files"]), "The source manifest omits trial code or terms")
    for key in ("mounts", "enrolled_identity"):
        require(set(row[key]) == {"B", "entry"}, "Both isolated registry mounts must be bound")
    for name in TARGETS:
        mount, enrolled = row["mounts"][name], row["enrolled_identity"][name]
        require(set(mount) == {"source", "device", "inode", "mount_id"}
                and PurePosixPath(mount["source"]).is_absolute()
                and ".." not in PurePosixPath(mount["source"]).parts
                and set(enrolled) == {"device", "inode"}, "Invalid mount binding: " + name)
        require(all(type(record[key]) is int and record[key] >= 0
                    for record in (mount, enrolled) for key in ("device", "inode"))
                and type(mount["mount_id"]) is int and mount["mount_id"] > 0,
                "Invalid mount identity: " + name)
    require(set(row["images"]) == {"kernel_sha256", "stock_initramfs_sha256", "qemu_sha256"}
            and all(isinstance(value, str) and HEX64.fullmatch(value) for value in row["images"].values()),
            "Unbound boot artifacts")
    return row


def source_files(root):
    root_info = root.lstat()
    require(stat.S_ISDIR(root_info.st_mode) and root_info.st_uid == 0 and not root_info.st_mode & 0o022,
            "Unsealed source root")
    result = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        require(not stat.S_ISLNK(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "Unsealed source path: " + str(path))
        if stat.S_ISDIR(info.st_mode):
            continue
        require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o222, "Source file is writable")
        result[path.relative_to(root).as_posix()] = {"bytes": info.st_size, "sha256": sha(path)}
    return result


def historical_ids(root):
    result = set()
    for path in (root / "experiments" / "legacy" / "g4_cognition").glob("return*stage*.py"):
        if path.name == "return_live_stage.py":
            continue
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                if any(isinstance(target, ast.Name) and target.id in ("RUN", "INVITATION")
                       for target in node.targets) and isinstance(node.value.value, str):
                    result.add(node.value.value)
    return result


def mountinfo(text):
    def unescape(value):
        return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)

    rows = []
    for line in text.splitlines():
        fields = line.split()
        split = fields.index("-")
        require(split >= 6 and len(fields) >= split + 4, "Malformed mountinfo record")
        rows.append({"mount_id": int(fields[0]), "parent_id": int(fields[1]), "device": fields[2],
                     "root": unescape(fields[3]), "mount_point": unescape(fields[4]),
                     "options": fields[5].split(","), "optional_fields": fields[6:split],
                     "filesystem": fields[split + 1], "source": unescape(fields[split + 2]),
                     "super_options": fields[split + 3].split(",")})
    return rows


def tree_snapshot(root):
    entries = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), "Unexpected enrolled tree object")
        item = {"kind": "directory" if stat.S_ISDIR(info.st_mode) else "file", "uid": info.st_uid,
                "gid": info.st_gid, "mode": stat.S_IMODE(info.st_mode), **identity(info),
                "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}
        if item["kind"] == "file":
            item.update(bytes=info.st_size, sha256=sha(path))
        entries[path.relative_to(root).as_posix()] = item
    return {"root_identity": identity(root.stat()), "entries": entries,
            "tree_sha256": hashlib.sha256(canonical(entries)).hexdigest()}


def isolation(binding):
    own = os.readlink("/proc/self/ns/mnt")
    manager = os.readlink("/proc/1/ns/mnt")
    require(own != manager, "Refusing the service manager's mount namespace")
    raw_mounts = Path("/proc/self/mountinfo").read_text()
    rows = mountinfo(raw_mounts)
    require(not any(tag.startswith(("shared:", "master:", "propagate_from:"))
                    for row in rows for tag in row["optional_fields"]), "Mount propagation is not private")
    mounts, enrolled = {}, {}
    for name, target in TARGETS.items():
        bound = binding["mounts"][name]
        source = Path(bound["source"])
        global_path = Path("/proc/1/root") / target.relative_to("/")
        require(source.resolve(strict=True) == source and target.resolve(strict=True) == target,
                "Unexpected symlink in an isolated mount")
        matches = [row for row in rows if row["mount_point"] == str(target)]
        require(len(matches) == 1 and matches[0]["mount_id"] == bound["mount_id"],
                "The exact isolated mount is absent or changed: " + name)
        require(name != "B" or ("rw" in matches[0]["options"] and "ro" not in matches[0]["super_options"]),
                "The isolated B mount is read-only")
        src, dst, global_id = (identity(path.stat()) for path in (source, target, global_path))
        require(src == dst == {key: bound[key] for key in ("device", "inode")}
                and global_id == binding["enrolled_identity"][name] and global_id != dst,
                "The isolated mount aliases the real registry or the wrong copy: " + name)
        require(all(path.stat().st_uid == 0 and not path.stat().st_mode & 0o022
                    for path in (source, target, global_path)), "Unexpected registry directory permissions")
        mounts[name] = {"target": str(target), "source": str(source), "mount_id": bound["mount_id"],
                        "target_identity": dst, "source_identity": src, "pid1_identity": global_id,
                        "mountinfo": matches[0]}
        enrolled[name] = tree_snapshot(global_path)
    head_path = Path("/proc/1/root") / TARGETS["B"].relative_to("/") / "head.json"
    return {"format": "reef-g4-return-isolation-v1", "self_mount_namespace": own,
            "pid1_mount_namespace": manager, "mountinfo_raw": raw_mounts, "mounts": mounts, "enrolled": enrolled,
            "head": {"record": json.loads(head_path.read_bytes()), "sha256": sha(head_path)}, **stamp()}


def stop_scope(binding):
    return {"reef_boot": binding["reef_boot"], "uid": 981,
            "bootstrap_unit": "reef-g4f-" + binding["run"] + "-bootstrap-b.service",
            "scheduled_unit_prefix": "reef-g4r-" + binding["run"] + "-", "maximum_starts": 3,
            "require_transient": True, "require_matching_invocation": True}


def guarded_habitat(parent, properties):
    """Keep historical launch code while refusing its unbound cleanup fallback."""
    class BoundHabitat(parent):
        def close(self):
            if self.started:
                try:
                    state = properties(self.unit)
                    if state["LoadState"] != "not-found":
                        known = isinstance(self.unit_id, str) and HEX32.fullmatch(self.unit_id)
                        if not known or state.get("InvocationID") != self.unit_id:
                            self.log("refused_unbound_b_unit_cleanup", unit=self.unit,
                                     expected_invocation=self.unit_id, observed=state)
                            raise RuntimeError("Refusing to stop a unit without its original matching invocation")
                        self.log("authorized_bound_b_unit_cleanup", unit=self.unit,
                                 invocation=self.unit_id, instance=self.instance)
                except Exception:
                    self.files.close()
                    raise
            return super().close()

    return BoundHabitat


def configure(binding):
    spec = importlib.util.spec_from_file_location("fresh_return_full", HERE / "return_full_stage8.py")
    full = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(full)
    full.RUN, full.INVITATION, full.DESIGN_SHA = binding["run"], binding["invitation"], binding["terms_sha256"]
    full.one.PROVENANCE = ("authored local fixture for trial " + binding["run"]
                           + "; operator-authored, adopted by B through the isolated private entry")
    full.paths = lambda run: (Path("/run") / ("reef-g4-live-" + run),
                             Path("/var/lib") / ("reef-g4-live-" + run))
    require(full.B == TARGETS["B"] and full.ENTRY == TARGETS["entry"], "Unexpected entry locations")
    full.cycle.Habitat = guarded_habitat(full.cycle.Habitat, full.cycle.properties)
    return full


def role_command(account, argv):
    """Keep the complete bounded command result, including unsuccessful imports."""
    record = {"argv": list(map(str, argv)), "uid": account.pw_uid, "gid": account.pw_gid,
              "groups": [], "returncode": None, "stdout": "", "stderr": "", "started": stamp()}
    try:
        proc = subprocess.run(record["argv"], user=account.pw_uid, group=account.pw_gid,
                              extra_groups=[], cwd="/", stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=10, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}, umask=0o077)
        record.update(returncode=proc.returncode, stdout=proc.stdout.decode("utf-8", errors="replace"),
                      stderr=proc.stderr.decode("utf-8", errors="replace"))
    except subprocess.TimeoutExpired as exc:
        record.update(stdout=(exc.stdout or b"").decode("utf-8", errors="replace"),
                      stderr=(exc.stderr or b"").decode("utf-8", errors="replace"), error=repr(exc))
    except OSError as exc:
        record["error"] = repr(exc)
    record["finished"] = stamp()
    return record


def source_import_smoke(accounts, out):
    """Exercise Python's real module finder as both restricted source consumers."""
    argv = ["/usr/bin/python3", "-I", "-B", str(HERE.parent / "rest_preference" / "g4_inbox.py"), "--help"]
    record = {"roles": {role: role_command(accounts[role], argv) for role in ("A", "core")}, **stamp()}
    record["verdict"] = "pass" if all(row["returncode"] == 0 and "usage:" in row["stdout"]
                                           for row in record["roles"].values()) else "incomplete"
    write(out / "source-import-smoke.json", record)
    require(record["verdict"] == "pass", "Restricted source import smoke failed; inspect source-import-smoke.json")
    return record


def copy_bounded_regular(source, target, limit=1 << 20):
    """Copy stopped-process output without following links or altering its bytes."""
    info = source.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit
            and source.resolve(strict=True) == source.absolute(), "Expected a bounded regular log file")
    fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        require(os.path.samestat(info, before), "Log identity changed before collection")
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    require(len(raw) == before.st_size == after.st_size <= limit and before.st_mtime_ns == after.st_mtime_ns
            and before.st_ctime_ns == after.st_ctime_ns, "Log changed during collection")
    with target.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return {"source": str(source), "member": target.name, "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()}


def inbox_lifecycle_smoke(full, accounts, out):
    """Start only a fresh empty Inbox, connect without sending a request, and stop it."""
    record = {"verdict": "incomplete", "application_requests": 0, "started": stamp(),
              "temporary_directory_removed": False, "log_streams": "combined stdout and stderr",
              "peer_credentials_mechanism": "SO_PEERCRED"}
    try:
        with TemporaryDirectory(prefix="reef-g4-inbox-smoke-", dir="/var/tmp") as temp:
            root = Path(temp).resolve()
            root.chmod(0o711)
            record["scratch"] = str(root)
            inbox = full.Inbox(root / "inbox", accounts)
            try:
                record["start"] = inbox.start(uuid4().hex, HERE)
                until = time.monotonic() + 2
                while stat.S_IMODE(inbox.socket.lstat().st_mode) != 0o666:
                    require(inbox.proc.poll() is None and time.monotonic() < until,
                            "Smoke Inbox socket did not become ready")
                    time.sleep(.01)
                objects = {}
                record["objects"] = objects
                for name, path, kind, mode in (("database", inbox.path, stat.S_IFREG, 0o600),
                                              ("socket", inbox.socket, stat.S_IFSOCK, 0o666),
                                              ("database_directory", inbox.folder, stat.S_IFDIR, 0o700),
                                              ("socket_directory", inbox.socket_folder, stat.S_IFDIR, 0o711)):
                    info = path.lstat()
                    objects[name] = {"path": str(path), "uid": info.st_uid, "gid": info.st_gid,
                                     "mode": stat.S_IMODE(info.st_mode), "kind": stat.S_IFMT(info.st_mode)}
                    require(info.st_uid == accounts["core"].pw_uid and info.st_gid == accounts["core"].pw_gid
                            and stat.S_IFMT(info.st_mode) == kind and stat.S_IMODE(info.st_mode) == mode,
                            "Smoke Inbox object permissions differ: " + name)
                probe = """import json,os,socket,struct,sys
with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as conn:
 conn.settimeout(3);conn.connect(sys.argv[1])
 pid,uid,gid=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
 print(json.dumps({'uid':os.geteuid(),'gid':os.getegid(),'groups':os.getgroups(),
  'peer':{'pid':pid,'uid':uid,'gid':gid},'application_requests':0}))"""
                peer_raw = role_command(accounts["A"], ["/usr/bin/python3", "-I", "-B", "-c", probe, str(inbox.socket)])
                record["peer_probe"] = peer_raw
                require(peer_raw["returncode"] == 0, "Smoke Inbox peer inspection failed")
                peer = json.loads(peer_raw["stdout"])
                record["peer_credentials"] = peer
                require(peer == {"uid": accounts["A"].pw_uid, "gid": accounts["A"].pw_gid, "groups": [],
                                  "peer": {"pid": inbox.proc.pid, "uid": accounts["core"].pw_uid,
                                           "gid": accounts["core"].pw_gid}, "application_requests": 0},
                        "Smoke Inbox SO_PEERCRED identity differs")
                db = sqlite3.connect(inbox.path.as_uri() + "?mode=ro&immutable=1", uri=True)
                try:
                    contents = {"routes": db.execute("SELECT published FROM route").fetchall(),
                                "delivery_count": db.execute("SELECT count(*) FROM delivery").fetchone()[0]}
                finally:
                    db.close()
                record["empty_database"] = contents
                require(contents == {"routes": [(0,)], "delivery_count": 0}, "Smoke Inbox was not empty and unpublished")
            except Exception:
                record["error"] = traceback.format_exc()
            finally:
                try:
                    record["stop"] = inbox.stop()
                    record["process_exited"] = inbox.proc is None or inbox.proc.poll() is not None
                    require(record["process_exited"], "Smoke Inbox process did not exit")
                    record["log"] = copy_bounded_regular(root / "inbox-service.log", out / "preflight-inbox-service.log")
                except Exception:
                    record["cleanup_error"] = traceback.format_exc()
        record["temporary_directory_removed"] = not root.exists()
    except Exception:
        record["temporary_error"] = traceback.format_exc()
    if (not any(key in record for key in ("error", "cleanup_error", "temporary_error"))
            and record.get("process_exited") and record["temporary_directory_removed"]
            and record["stop"]["returncode"] in (0, -15) and record["log"]["bytes"] == 0):
        record["verdict"] = "pass"
    record["finished"] = stamp()
    write(out / "inbox-lifecycle-smoke.json", record)
    require(record["verdict"] == "pass", "Inbox lifecycle smoke failed; inspect inbox-lifecycle-smoke.json")
    return record


def archive_retained_log(retained, live, out):
    """Collect output only after the existing driver has waited for its exact process."""
    stop = json.loads((live / "inbox-stop.json").read_bytes())
    require(type(stop.get("returncode")) is int, "Missing recorded Inbox process exit")
    return {"status": "captured", "stop": stop,
            **copy_bounded_regular(retained / "inbox-service.log", out / "retained-inbox-service.log"), **stamp()}


def preflight(binding, full, live):
    accounts = full.cycle.checked_accounts()
    runtime, retained = full.paths(binding["run"])
    admission = full.base.preflight(live, runtime, retained, binding["run"])
    expected = {"kernel_sha256": full.cycle.KERNEL,
                "stock_initramfs_sha256": full.base.image_builder.STOCK_SHA256,
                "qemu_sha256": full.base.QEMU_SHA256}
    actual = {"kernel_sha256": sha(full.cycle.STOCK / "vmlinuz"),
              "stock_initramfs_sha256": sha(full.cycle.STOCK / "initramfs.cpio"),
              "qemu_sha256": sha(full.base.QEMU)}
    require(actual == expected == binding["images"], "Boot artifact hashes differ")
    origin = full.check_start(accounts["B"])
    require(origin["entry"] == {name: sha(HERE / name) for name in full.one.ENTRY_MODULES},
            "Stage the exact frozen entry modules in the isolated copy before running")
    probe = """import hashlib,json,os,sys
from pathlib import Path
print(json.dumps({'uid':os.geteuid(),'groups':os.getgroups(),
 'files':{p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in sys.argv[1:]}}))"""
    readable = (HERE / "inbox_submit.py", HERE.parent / "rest_preference" / "g4_inbox.py")
    source_access = {role: full.cycle.as_role(accounts[role], probe, *readable) for role in ("A", "core")}
    for role, record in source_access.items():
        require(record == {"uid": accounts[role].pw_uid, "groups": [],
                           "files": {str(path): sha(path) for path in readable}},
                "The restricted account cannot read frozen source: " + role)
    imports = source_import_smoke(accounts, live.parent)
    inbox_smoke = inbox_lifecycle_smoke(full, accounts, live.parent)
    pref_probe = """import json,os,socket,struct,sys
s=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET);s.settimeout(3);s.connect(sys.argv[1])
pid,uid,gid=struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
s.send(b'{"op":"evaluate"}');raw,_,flags,_=s.recvmsg(4096)
assert not flags
print(json.dumps({'uid':os.geteuid(),'groups':os.getgroups(),'peer':{'pid':pid,'uid':uid,'gid':gid},
                  'response':json.loads(raw)}))"""
    preference = full.cycle.as_role(accounts["core"], pref_probe, "/run/reef-rest-preference/settings.sock")
    require(preference["uid"] == accounts["core"].pw_uid and preference["groups"] == []
            and preference["peer"]["uid"] == accounts["service"].pw_uid
            and preference["peer"]["gid"] == accounts["service"].pw_gid
            and preference["response"] == {"allow": True}, "The bound preference service does not allow admission")
    watch = sys.modules["g4_watch"]
    stopped = watch.stopped_processes(accounts["B"].pw_uid, watch.inode(full.base.QEMU.stat()))
    require(not stopped["qemu_matches"] and not stopped["b_processes"] and not stopped["b_kvm_descriptors"],
            "A Habitat or B process is already running")
    scope = stop_scope(binding)
    units = full.cycle.invoke(["systemctl", "list-units", "--all", "--plain", "--no-legend",
                              scope["bootstrap_unit"], scope["scheduled_unit_prefix"] + "*"]).decode()
    require(not units.strip(), "The fresh run already has a systemd unit")
    return {"verdict": "ready", "run": binding["run"], "reef_boot": binding["reef_boot"],
            "accounts": {key: {"name": p.pw_name, "uid": p.pw_uid, "gid": p.pw_gid}
                         for key, p in accounts.items()}, "images": actual,
            "source_file_count": len(binding["source_files"]), "source_read_access": source_access,
            "source_import_smoke": imports,
            "inbox_lifecycle_smoke": inbox_smoke,
            "preference": preference, "stopped_processes": stopped, "unit_scope": units,
            "stage_preflight": admission, "origin": origin, "stop_scope": scope, **stamp()}


def finalize(out):
    records = {}
    for path in sorted(out.rglob("*")):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        require(stat.S_ISREG(info.st_mode), "Unexpected outer evidence object")
        records[path.relative_to(out).as_posix()] = {"bytes": info.st_size, "sha256": sha(path)}
    require(len(records) <= 160 and sum(record["bytes"] for record in records.values()) <= 32 << 20,
            "Outer evidence budget exceeded")
    write(out / "evidence-manifest.json", {"algorithm": "SHA-256", "files": records})
    require(all((out / name).stat().st_size == record["bytes"] and sha(out / name) == record["sha256"]
                for name, record in records.items()), "Outer evidence readback differs")


def execute(mode, binding, out):
    validate_binding(binding)
    require(sys.platform.startswith("linux") and os.getresuid() == (0, 0, 0)
            and socket.gethostname() == binding["hostname"]
            and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == binding["reef_boot"],
            "Wrong Reef host, boot or operator")
    info = out.lstat()
    require(out.is_absolute() and out.resolve(strict=True) == out and stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700 and not any(out.iterdir()),
            "Expected a fresh root-owned private evidence directory")
    result = {"format": "reef-g4-return-live-summary-v1", "mode": mode, "run": binding["run"],
              "verdict": "incomplete", "stage_returncode": None, "original_state_unchanged": False,
              "source_unchanged": False, "started": stamp(), "stop_scope": stop_scope(binding)}
    write(out / "live-bindings.json", binding)
    before = retained = None
    stage_attempted = False
    try:
        require(source_files(SOURCE_ROOT) == binding["source_files"], "Frozen source bytes or membership differ")
        old = historical_ids(SOURCE_ROOT)
        require(binding["run"] not in old and binding["invitation"] not in old, "Historical operation ID reused")
        terms = HERE / "accepted-design.md"
        require(sha(terms) == binding["terms_sha256"], "Frozen terms differ")
        before = isolation(binding)
        write(out / "isolation-before.json", before)
        head = before["head"]
        require(head["sha256"] == binding["enrolled_head_sha256"] and head["record"]["generation"] == 6
                and head["record"]["sha256"] == binding["enrolled_edition_sha256"]
                and head["record"]["principal"] == "B" and head["record"]["uid"] == 981,
                "The real enrolled generation-6 state differs")
        full = configure(binding)
        runtime, retained = full.paths(binding["run"])
        result.update(runtime=str(runtime), retained=str(retained))
        live = out / "live"
        live.mkdir(mode=0o700)
        admitted = preflight(binding, full, live)
        write(out / "preflight.json", admitted)
        if mode == "run":
            stage_attempted = True
            result["stage_returncode"] = full.run(binding["run"], live)
            require(result["stage_returncode"] == 0, "The scored trial did not pass")
            summary = json.loads((live / "summary.json").read_bytes())
            require(summary["verdict"] == "pass" and summary["units_absent"]
                    and summary["generation_sequence"] == [4, 5, 6, 6] and summary["starts"] == 3,
                    "Incomplete live summary or remaining units")
        else:
            live.rmdir()
        result["verdict"] = "pass" if mode == "run" else "ready"
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        capture = {"status": "not_started", "stage_attempted": stage_attempted, **stamp()}
        if stage_attempted:
            try:
                capture = archive_retained_log(retained, out / "live", out)
            except Exception:
                capture = {"status": "incomplete", "error": traceback.format_exc(), **stamp()}
                result["verdict"] = "incomplete"
        write(out / "retained-inbox-log-capture.json", capture)
        result["retained_inbox_log"] = capture
        try:
            after = isolation(binding)
            write(out / "isolation-after.json", after)
            result["original_state_unchanged"] = (before is not None
                and before["enrolled"] == after["enrolled"] and before["head"] == after["head"])
            result["source_unchanged"] = source_files(SOURCE_ROOT) == binding["source_files"]
            require(result["original_state_unchanged"] and result["source_unchanged"],
                    "Enrolled files or frozen source changed")
        except Exception:
            result["postflight_error"] = traceback.format_exc()
            result["verdict"] = "incomplete"
        result["finished"] = stamp()
        write(out / "wrapper-summary.json", result)
        finalize(out)
    return 0 if result["verdict"] in ("pass", "ready") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preflight", "run"))
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    bound_info = args.binding.lstat()
    require(args.binding.is_absolute() and args.binding.resolve(strict=True) == args.binding
            and stat.S_ISREG(bound_info.st_mode) and bound_info.st_uid == 0
            and not bound_info.st_mode & 0o022, "Expected a sealed absolute binding file")
    raw = args.binding.read_bytes()
    require(0 < len(raw) <= 1 << 20, "Unbounded binding file")
    raise SystemExit(execute(args.mode, json.loads(raw), args.out))
