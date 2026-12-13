"""Core-authorized durable allocation, original launch, observation, and stop."""

from contextlib import closing, contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
from uuid import UUID

from reef._foundation import canonical, digest, safe_directory
from reef.capabilities.contracts import Outcome, json_copy
from reef.habitats.contracts import QemuAllocation
from reef.members import retention_allows_activity
from . import snapshots
from .capability import HabitatsAdapter
from .network import allocate_ports, validate_ports
from .qemu import LinuxQemuDriver


def _private(path):
    path = safe_directory(path)
    if os.name == "posix":
        info = path.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Habitat state must be private to the core account")
    return path


class QemuManager:
    def recovery_snapshot(self, context):
        """Hold a journal barrier and export metadata without observing a guest."""
        from reef.habitats._impl.recovery import snapshot

        return snapshot(self, context)

    @classmethod
    def provision(cls, root):
        root = Path(root).absolute()
        safe_directory(root.parent)
        root.mkdir(mode=0o700)
        path = root / "habitats.sqlite"
        with path.open("xb"):
            pass
        path.chmod(0o600)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                PRAGMA synchronous=FULL;
                CREATE TABLE allocations (
                    member_id TEXT PRIMARY KEY, scope TEXT NOT NULL, owner TEXT NOT NULL,
                    configuration TEXT NOT NULL, profile TEXT, state TEXT NOT NULL, active_start TEXT);
                CREATE TABLE instances (
                    start_id TEXT PRIMARY KEY, member_id TEXT NOT NULL,
                    pid INTEGER, process_start TEXT, host_boot TEXT);
                CREATE TABLE guest_dispatches (
                    member_id TEXT NOT NULL, operation_id TEXT NOT NULL, request_hash TEXT NOT NULL,
                    PRIMARY KEY (member_id, operation_id));
                CREATE TABLE operations (
                    operation_key TEXT PRIMARY KEY, caller TEXT NOT NULL, scope TEXT NOT NULL,
                    operation_id TEXT NOT NULL, action TEXT NOT NULL, member_id TEXT NOT NULL,
                    request_hash TEXT NOT NULL, start_id TEXT, phase TEXT NOT NULL, result TEXT);
                PRAGMA user_version=1;
            """)
        return root

    @staticmethod
    def pin_image(image, disk_mb):
        """Pin a trusted, already installed raw disk once at provisioning."""
        path = Path(image).absolute()
        if path.lstat().st_size != disk_mb * 1048576:
            raise ValueError("Debian image size must match the guest disk budget")
        return path, snapshots.pin_content(path, disk_mb * 1048576, template=True)[0]

    def __init__(self, root, *, members, authorize, image, image_sha256=None,
                 qemu_binary="qemu-system-x86_64",
                 memory_mb=1024, vcpus=1, disk_mb=20480, max_habitats=8,
                 driver=None, checkpoint=None, clock=time.time_ns, launch_check=None):
        if not callable(authorize):
            raise ValueError("An explicit habitat authorization policy is required")
        for value, low, high in ((memory_mb, 128, 16384), (vcpus, 1, 16),
                                 (disk_mb, 32, 1048576), (max_habitats, 1, 128)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Invalid habitat resource budget")
        self.root, self.members, self.authorize = _private(root), members, authorize
        self.path = self.root / "habitats.sqlite"
        # A saved Core pin lets existing disks run if the installer is gone.
        # Kernel-only legacy roots can still observe and stop old VMs.
        self.image = Path(image).absolute() if image is not None else None
        if self.image is not None and image_sha256 is None:
            self.image, image_sha256 = self.pin_image(self.image, disk_mb)
        if image_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", image_sha256):
            raise ValueError("Invalid Debian template digest")
        self.image_sha256 = image_sha256
        self.memory_mb, self.vcpus, self.disk_bytes = memory_mb, vcpus, disk_mb * 1048576
        self.max_habitats, self.clock = max_habitats, clock
        self.driver = driver or LinuxQemuDriver(qemu_binary=qemu_binary)
        self.launch_check = launch_check
        self.checkpoint = checkpoint or (lambda event: None)
        self.configuration = digest({"image_sha256": self.image_sha256,
            "memory_mb": memory_mb, "vcpus": vcpus, "disk_bytes": self.disk_bytes,
            "qemu_binary": qemu_binary})
        with self._db() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Unsupported habitat journal version")

    @contextmanager
    def _db(self, write=False):
        _private(self.root)
        for path in (self.path, self.path.with_name(self.path.name + "-journal"),
                     self.path.with_name(self.path.name + "-wal"), self.path.with_name(self.path.name + "-shm")):
            if not os.path.lexists(path) and path != self.path:
                continue
            info = path.lstat()
            if path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Invalid habitat journal")
            if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
                raise ValueError("Habitat journal permissions differ")
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def _allowed(self, context, action, arguments, operation_id=None):
        try:
            return self.authorize(context, "habitats", action, json_copy(arguments), operation_id) is True
        except Exception:
            return False

    def _member(self, context, member_id, *, active=False):
        observed = self.members.execute(context, "read", {"member_id": member_id}, None)
        if observed.status != "known":
            return None
        value = observed.result.get("member", {})
        if value.get("identity_state") != "registered":
            return None
        if active and not retention_allows_activity(value, self.clock()):
            return None
        return value

    def _admitted(self, context, action, member_id, operation_id, arguments=None):
        return (context.principal != member_id and
                self._allowed(context, action, arguments or {"member_id": member_id}, operation_id) and
                self._member(context, member_id, active=action != "stop") is not None)

    def _launch_admitted(self, context, member_id, operation_id, start_id):
        if not self._admitted(context, "start", member_id, operation_id):
            return False
        with self._db() as db:
            return db.execute("SELECT 1 FROM operations WHERE start_id=? AND action='stop'",
                              (start_id,)).fetchone() is None

    @staticmethod
    def _key(context, operation_id):
        return digest([context.principal, context.scope, operation_id])

    def _configuration(self, profile):
        # Preserve the original signature for unchanged installations. Bind
        # overrides to this deployment so old binaries cannot omit a drive.
        hardware = (profile["memory_mb"], profile["vcpus"], profile["disk_bytes"])
        if hardware == (self.memory_mb, self.vcpus, self.disk_bytes) and not profile.get("data_disks"):
            return self.configuration
        return digest([self.configuration, list(hardware), profile.get("data_disks", [])])

    def _mutation_refusal(self, context, row):
        if (row is None or row["scope"] != context.scope or row["state"] == "preparing"
                or row["profile"] is None):
            return Outcome("rejected", reason="habitat_unavailable")
        profile = json.loads(row["profile"])
        if "image_sha256" not in profile or row["configuration"] != self._configuration(profile):
            return Outcome("rejected", reason="habitat_configuration_changed")

    @staticmethod
    def _unchanged(db, row):
        """Fence a concurrent start, hardware change or snapshot publication."""
        fresh = db.execute("SELECT * FROM allocations WHERE member_id=?", (row["member_id"],)).fetchone()
        return fresh == row

    def _object(self, row, instance=None):
        if row["profile"] is None or row["state"] == "preparing":
            raise ValueError("Original allocation is not prepared")
        profile = json.loads(row["profile"])
        directory = self.root / row["member_id"]
        _private(directory)
        start_id = instance["start_id"] if instance else None
        socket_id = start_id[:20] if start_id and "image_sha256" in profile else start_id
        return QemuAllocation(row["member_id"], row["scope"], row["state"], profile["memory_mb"],
            profile["vcpus"], profile["disk_bytes"], directory, directory / "state.raw",
            profile.get("image_sha256"),
            start_id, str(UUID(start_id)) if start_id else None,
            directory / ("q" + socket_id + ".sock") if start_id else None,
            directory / ("c" + socket_id + ".sock") if start_id else None,
            instance["pid"] if instance else None, instance["process_start"] if instance else None,
            instance["host_boot"] if instance else None, profile.get("host_port_start"),
            tuple((directory / f"data-{identity}.raw", size)
                  for identity, size in snapshots.data_volumes(profile)))

    def _rows(self, member_id, start_id=None):
        with self._db() as db:
            row = db.execute("SELECT * FROM allocations WHERE member_id=?", (member_id,)).fetchone()
            selected = start_id or (row["active_start"] if row else None)
            instance = db.execute("SELECT * FROM instances WHERE start_id=?", (selected,)).fetchone() if selected else None
        return row, instance

    def _observe(self, value):
        if value.start_id is None:
            return value
        try:
            observation = json_copy(self.driver.observe(value))
            if observation.get("state") not in {"running", "stopped", "unknown"}:
                raise ValueError("Invalid runtime observation")
            changes = {key: observation[key] for key in ("pid", "process_start", "host_boot") if key in observation}
            return replace(value, state=observation["state"], **changes)
        except Exception:
            return replace(value, state="unknown")

    def allocation(self, context, member_id, *, allow_unallocated=False):
        """Read private routing metadata for the trusted core, without dispatch."""
        if not self._allowed(context, "read", {"member_id": member_id}) or self._member(context, member_id) is None:
            raise PermissionError("Habitat is not visible")
        row, instance = self._rows(member_id)
        if row is None and allow_unallocated:
            return None
        if row is None or row["scope"] != context.scope:
            raise ValueError("Member habitat is unavailable")
        return self._observe(self._object(row, instance))

    def _inventory_identity(self, context, member_id):
        if context.principal == member_id or not self._allowed(context, "read", {"member_id": member_id}):
            raise PermissionError("Habitat inventory is incomplete")
        observed = self.members.execute(context, "read", {"member_id": member_id}, None)
        member = observed.result.get("member") if type(observed.result) is dict else None
        if (observed.status != "known" or type(member) is not dict or member.get("member_id") != member_id
                or member.get("identity_state") not in {"registered", "removed"}):
            raise ValueError("Unknown member identity in habitat inventory")
        return member["identity_state"]

    def release_confirmed(self, context, member_id, start_id):
        """Observe release even after removal, without restoring member access."""
        self._inventory_identity(context, member_id)
        return self._release_confirmed(context, member_id, start_id)

    def _release_confirmed(self, context, member_id, start_id):
        row, instance = self._rows(member_id)
        if row is None:
            return start_id is None
        if row["scope"] != context.scope or start_id is not None and start_id != row["active_start"]:
            return False
        if row["active_start"] is None:
            if row["state"] != "ready" or row["profile"] is None:
                return False
        elif (instance is None or instance["member_id"] != member_id
              or self._observe(self._object(row, instance)).state != "stopped"):
            return False
        with self._db() as db:
            return self._unchanged(db, row)

    def configured_peaks(self, context):
        """Read configured RAM and vCPU peaks, retaining all restartable VMs."""
        if not self._allowed(context, "read", None):
            raise PermissionError("Habitat inventory is not visible")
        memory_mb = vcpus = 0
        # Do not hold a habitat journal lock during registry or process reads.
        with self._db() as db:
            rows = db.execute("SELECT member_id,profile,active_start FROM allocations WHERE scope=?",
                              (context.scope,)).fetchall()
        for row in rows:
            if self._inventory_identity(context, row["member_id"]) == "removed":
                if not self._release_confirmed(context, row["member_id"], row["active_start"]):
                    raise ValueError("Retired habitat stop unconfirmed")
                continue
            profile = json.loads(row["profile"])
            if type(profile) is not dict:
                raise ValueError("Invalid habitat hardware configuration")
            for field in ("memory_mb", "vcpus"):
                HabitatsAdapter.commands["allocate"].fields[field].validate(profile.get(field))
            memory_mb = max(memory_mb, profile["memory_mb"])
            vcpus = max(vcpus, profile["vcpus"])
        return memory_mb, vcpus

    def verify(self, allocation):
        """Confirm a current QMP/process binding before a core-to-guest channel."""
        if not isinstance(allocation, QemuAllocation) or allocation.state != "running" or allocation.pid is None:
            return False
        observed = self._observe(allocation)
        return (observed.state == "running" and observed.pid == allocation.pid
                and observed.process_start == allocation.process_start and observed.host_boot == allocation.host_boot)

    @contextmanager
    def guest_dispatch(self, context, allocation, command):
        """Fence concurrent disk replacement and survive rollback of the guest journal.

        Core retains only the member, operation ID and request digest. A repeat
        may ask the guest for its receipt, even if the original reply was lost.
        """
        member_id = allocation.member_id
        with snapshots.disk_lock(allocation.runtime_dir) as locked:
            if not locked:
                yield "concurrent_habitat_operation"
                return
            if (allocation.scope != context.scope
                    or not self._allowed(context, "read", {"member_id": member_id})
                    or self._member(context, member_id, active=True) is None
                    or not self.verify(allocation)):
                yield "guest_unavailable"
                return
            operation_id = command.get("operation_id")
            action = "execute"
            if operation_id is not None:
                fingerprint = digest(command)
                with self._db(write=True) as db:
                    previous = db.execute("SELECT request_hash FROM guest_dispatches "
                        "WHERE member_id=? AND operation_id=?", (member_id, operation_id)).fetchone()
                    if previous is None:
                        db.execute("INSERT INTO guest_dispatches VALUES (?,?,?)",
                                   (member_id, operation_id, fingerprint))
                    else:
                        action = "lookup" if previous["request_hash"] == fingerprint else "operation_conflict"
            yield action

    def execute(self, context, action, arguments, operation_id, *, stop_guard=None):
        member_id = arguments.get("member_id")
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            return Outcome("rejected", reason="invalid_member_id")
        if not self._allowed(context, action, arguments, operation_id) or self._member(context, member_id) is None:
            return Outcome("rejected", reason="not_authorized")
        if action == "read":
            try:
                allocation = self.allocation(context, member_id, allow_unallocated=True)
                habitat = allocation.public() if allocation else {"member_id": member_id, "state": "unavailable"}
            except (ValueError, KeyError, TypeError):
                habitat = {"member_id": member_id, "state": "unknown"}
            return Outcome("known", {"habitat": habitat})
        if (action not in {"allocate", "configure", "start", "stop", "snapshot", "restore"}
                or not self._admitted(context, action, member_id, operation_id, arguments)):
            return Outcome("rejected", reason="core_authority_required")
        try:
            HabitatsAdapter.commands[action].validate(arguments)
        except ValueError:
            return Outcome("rejected", reason="invalid_command")
        if type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None:
            return Outcome("rejected", reason="invalid_operation_id")
        key = self._key(context, operation_id)
        with self._db() as db:
            original = db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone()
        if original:
            if original["action"] != action or original["request_hash"] != digest(arguments):
                return Outcome("rejected", reason="operation_conflict")
            return self.lookup(context, operation_id)
        if action in {"snapshot", "restore"}:
            return self._disk_operation(context, action, member_id, operation_id, key)
        if action == "stop":
            return self._stop(context, member_id, operation_id, key, stop_guard=stop_guard)
        target = arguments if action in {"allocate", "configure"} else member_id
        return getattr(self, "_" + action)(context, target, operation_id, key)

    def _reserve(self, db, context, action, member_id, operation_id, key, start_id=None, *, arguments=None):
        db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,'intent',NULL)",
                   (key, context.principal, context.scope, operation_id, action, member_id,
                    digest(arguments or {"member_id": member_id}), start_id))

    def _settle(self, key, outcome):
        if outcome.status == "known" and outcome.result.get("operation_state") in {"completed", "failed"}:
            with self._db(write=True) as db:
                self._record_result(db, key, outcome.result)
        return outcome

    @staticmethod
    def _record_result(db, key, result):
        db.execute("UPDATE operations SET phase='settled',result=? WHERE operation_key=?",
                   (canonical(result), key))

    def _allocation_refusal(self, db, member_id):
        if db.execute("SELECT 1 FROM allocations WHERE member_id=?", (member_id,)).fetchone():
            return Outcome("rejected", reason="habitat_already_allocated")
        if db.execute("SELECT count(*) FROM allocations").fetchone()[0] >= self.max_habitats:
            return Outcome("rejected", reason="habitat_capacity_unavailable")
        if self.image is None:
            return Outcome("rejected", reason="debian_image_required")

    def _allocate(self, context, arguments, operation_id, key):
        member_id = arguments["member_id"]
        disk_bytes = arguments.get("disk_mb", self.disk_bytes // 1048576) * 1048576
        if disk_bytes < self.disk_bytes:
            return Outcome("rejected", reason="birth_disk_smaller_than_template")

        def admitted():
            return self._admitted(context, "allocate", member_id, operation_id, arguments)

        # Verify the template before reserving resources. Do not hold the
        # journal write lock while reading the full Debian disk.
        with self._db() as db:
            if refused := self._allocation_refusal(db, member_id):
                return refused
        try:
            content, pin = snapshots.pin_content(self.image, self.disk_bytes, template=True)
        except (OSError, ValueError):
            return Outcome("rejected", reason="debian_image_unavailable")
        if content != self.image_sha256:
            return Outcome("rejected", reason="debian_image_changed")
        with self._db(write=True) as db:
            if refused := self._allocation_refusal(db, member_id):
                return refused
            # Pending allocations retain their block across process failure.
            profiles = (json.loads(item[0]) for item in db.execute(
                "SELECT profile FROM allocations WHERE profile IS NOT NULL"))
            try:
                first = allocate_ports(p["host_port_start"] for p in profiles if "host_port_start" in p)
            except ValueError:
                return Outcome("rejected", reason="habitat_ports_unavailable")
            profile = {"image_sha256": self.image_sha256, "snapshot_sha256": self.image_sha256,
                       "memory_mb": arguments.get("memory_mb", self.memory_mb),
                       "vcpus": arguments.get("vcpus", self.vcpus), "disk_bytes": disk_bytes,
                       "host_port_start": first}
            self._reserve(db, context, "allocate", member_id, operation_id, key, arguments=arguments)
            db.execute("INSERT INTO allocations VALUES (?,?,?,?,?,'preparing',NULL)",
                       (member_id, context.scope, context.principal, self._configuration(profile), canonical(profile)))
        self.checkpoint("allocation_intent")
        try:
            if not admitted():
                return Outcome("unknown", reason="allocation_authority_revoked")
            directory = self.root / member_id
            directory.mkdir(mode=0o700)
            _private(directory)
            binding = canonical({"principal": member_id, "scope": context.scope})
            with (directory / "member.json").open("xb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(binding.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            disk = directory / "state.raw"
            snapshots.copy_disk(self.image, disk, self.disk_bytes, source_pin=pin,
                                authorize=admitted, birth_bytes=disk_bytes)
            if not admitted():
                return Outcome("unknown", reason="allocation_authority_revoked")
            if disk_bytes != self.disk_bytes:
                profile["snapshot_sha256"], pin = snapshots.pin_content(disk, disk_bytes)
            else:
                pin = None
            snapshots.copy_disk(disk, directory / "snapshot.raw", disk_bytes, authorize=admitted, source_pin=pin)
            with self._db(write=True) as db:
                db.execute("UPDATE allocations SET state='ready',profile=? WHERE member_id=?",
                           (canonical(profile), member_id))
                row = db.execute("SELECT * FROM allocations WHERE member_id=?", (member_id,)).fetchone()
                result = {"habitat": self._object(row).public(), "operation_state": "completed"}
                self._record_result(db, key, result)
            self.checkpoint("allocation_created")
            return Outcome("known", result)
        except Exception:
            return Outcome("unknown", reason="allocation_outcome_unconfirmed")

    def _configure(self, context, arguments, operation_id, key):
        """Publish an offline hardware change and its receipt together."""
        member_id = arguments["member_id"]
        if len(arguments) == 1:
            return Outcome("rejected", reason="hardware_change_required")
        row, instance = self._rows(member_id)
        if refused := self._mutation_refusal(context, row):
            return refused
        profile = json.loads(row["profile"])
        allocation = self._object(row, instance)
        with snapshots.disk_lock(allocation.runtime_dir) as locked:
            if not locked:
                return Outcome("rejected", reason="concurrent_habitat_operation")
            current = self._observe(allocation)
            if current.state not in {"ready", "stopped"}:
                return Outcome("rejected", reason="stopped_habitat_required")
            try:
                snapshots.check_disks(current)
            except (OSError, ValueError):
                return Outcome("rejected", reason="habitat_disk_unavailable")
            for field in ("memory_mb", "vcpus"):
                if field in arguments:
                    profile[field] = arguments[field]
            if "append_disk_mb" in arguments:
                profile.setdefault("data_disks", []).append([key[:32], arguments["append_disk_mb"] * 1048576])
            updated = self._object({**row, "profile": canonical(profile)}, instance)
            result = {"habitat": replace(updated, state=current.state).public(),
                      "operation_state": "completed", "action": "configure"}
            with self._db(write=True) as db:
                if not self._unchanged(db, row):
                    return Outcome("rejected", reason="concurrent_habitat_operation")
                self._reserve(db, context, "configure", member_id, operation_id, key, current.start_id,
                              arguments=arguments)
            try:
                self.checkpoint("configure_intent")
                if not self._admitted(context, "configure", member_id, operation_id, arguments):
                    return Outcome("unknown", reason="configuration_authority_revoked")
                if "append_disk_mb" in arguments:
                    snapshots.create_data_disk(*updated.data_disks[-1])
                    if not self._admitted(context, "configure", member_id, operation_id, arguments):
                        return Outcome("unknown", reason="configuration_authority_revoked")
                with self._db(write=True) as db:
                    db.execute("UPDATE allocations SET configuration=?,profile=? WHERE member_id=?",
                               (self._configuration(profile), canonical(profile), member_id))
                    self._record_result(db, key, result)
                self.checkpoint("configure_published")
                return Outcome("known", result)
            except Exception:
                # A newly created volume without a committed profile remains
                # unbound. Lookup must never recreate or truncate it.
                return Outcome("unknown", reason="configuration_unconfirmed")

    def _disk_operation(self, context, action, member_id, operation_id, key):
        """Honor an explicit request once, with the original QEMU confirmed offline."""
        row, instance = self._rows(member_id)
        if refused := self._mutation_refusal(context, row):
            return refused
        allocation = self._object(row, instance)
        with snapshots.disk_lock(allocation.runtime_dir) as locked:
            if not locked:
                return Outcome("rejected", reason="concurrent_habitat_operation")
            current = self._observe(allocation)
            if current.state not in {"ready", "stopped", "running"}:
                return Outcome("rejected", reason="original_habitat_unresolved")
            working, slot = current.disk_path, current.runtime_dir / "snapshot.raw"
            source, target = (working, slot) if action == "snapshot" else (slot, working)
            try:
                snapshots.checked_file(working, current.disk_bytes)
                # An explicit save may replace a damaged slot or recreate a missing
                # one. A restore always requires a complete, verified original.
                replace = action == "restore" or os.path.lexists(slot)
                if replace:
                    snapshots.checked_file(slot, current.disk_bytes if action == "restore" else None)
            except (OSError, ValueError):
                return Outcome("rejected", reason="habitat_disk_unavailable")

            profile = json.loads(row["profile"])
            if action == "restore":
                try:
                    content, pin = snapshots.pin_content(source, current.disk_bytes)
                except (OSError, ValueError):
                    return Outcome("rejected", reason="snapshot_content_unconfirmed")
                if content != profile.get("snapshot_sha256"):
                    return Outcome("rejected", reason="snapshot_content_unconfirmed")

            with self._db(write=True) as db:
                if not self._unchanged(db, row):
                    return Outcome("rejected", reason="concurrent_habitat_operation")
                self._reserve(db, context, action, member_id, operation_id, key, current.start_id)

            def admitted():
                return self._admitted(context, action, member_id, operation_id)

            try:
                self.checkpoint(action + "_intent")
                if not admitted():
                    return Outcome("unknown", reason="disk_operation_authority_revoked")
                if current.state == "running":
                    stop = self.execute(context, "stop", {"member_id": member_id}, digest([key, "stop"])[:32])
                    current = self._observe(current)
                    if (stop.status != "known" or stop.result["operation_state"] != "completed"
                            or current.state != "stopped"):
                        return Outcome("unknown", reason="original_stop_unconfirmed")
                if action == "snapshot":
                    content, pin = snapshots.pin_content(source, current.disk_bytes)
                snapshots.copy_disk(source, target, current.disk_bytes, replace=replace, authorize=admitted, source_pin=pin)
                if action == "snapshot":
                    # A crash between rename and commit leaves the old digest. A
                    # changed or unconfirmed slot then fails verification on restore.
                    profile["snapshot_sha256"] = content
                    with self._db(write=True) as db:
                        db.execute("UPDATE allocations SET profile=? WHERE member_id=?",
                                   (canonical(profile), member_id))
                self.checkpoint(action + "_published")
                return self._settle(key, Outcome("known", {
                    "habitat": current.public(), "operation_state": "completed", "action": action}))
            except Exception:
                # This operation may already have published. Never repeat it on lookup.
                return Outcome("unknown", reason="disk_operation_unconfirmed")

    def _start(self, context, member_id, operation_id, key):
        row, previous = self._rows(member_id)
        if refused := self._mutation_refusal(context, row):
            return refused
        current = self._observe(self._object(row, previous))
        if previous is not None and current.state != "stopped":
            return Outcome("rejected", reason="original_habitat_unresolved")
        start_id = key[:32]
        allocation = self._object(row, {"start_id": start_id, "pid": None, "process_start": None, "host_boot": None})
        try:
            snapshots.check_disks(allocation)
        except (OSError, ValueError):
            return Outcome("rejected", reason="habitat_disk_changed")
        try:
            validate_ports(allocation.host_port_start)
            if self.launch_check is not None:
                self.launch_check(allocation)
            if hasattr(self.driver, "check_launch"):
                self.driver.check_launch(allocation)
        except ValueError as exc:
            return Outcome("rejected", reason=str(exc))
        with snapshots.disk_lock(current.runtime_dir) as locked, self._db(write=True) as db:
            if not locked:
                return Outcome("rejected", reason="concurrent_habitat_operation")
            if not self._unchanged(db, row):
                return Outcome("rejected", reason="concurrent_habitat_operation")
            self._reserve(db, context, "start", member_id, operation_id, key, start_id)
            db.execute("INSERT INTO instances VALUES (?,?,NULL,NULL,NULL)", (start_id, member_id))
            db.execute("UPDATE allocations SET active_start=?,state='starting' WHERE member_id=?",
                       (start_id, member_id))
        self.checkpoint("start_intent")
        try:
            row, instance = self._rows(member_id)
            allocation = self._object(row, instance)
            receipt = self.driver.launch(allocation, authorize=lambda: self._launch_admitted(
                context, member_id, operation_id, start_id))
            self.checkpoint("qemu_dispatched")
            with self._db(write=True) as db:
                db.execute("UPDATE instances SET pid=?,process_start=?,host_boot=? WHERE start_id=?",
                           (receipt["pid"], receipt["process_start"], receipt["host_boot"], start_id))
            # QMP starts independently of guest boot and is the required identity witness.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                result = self.lookup(context, operation_id)
                if result.status == "known" and result.result["operation_state"] == "completed":
                    return self._settle(key, result)
                time.sleep(.02)
            return Outcome("unknown", reason="original_qemu_unconfirmed")
        except Exception:
            return Outcome("unknown", reason="start_outcome_unconfirmed")

    def _stop(self, context, member_id, operation_id, key, *, stop_guard):
        row, instance = self._rows(member_id)
        if row is None or row["scope"] != context.scope or instance is None:
            return Outcome("rejected", reason="habitat_not_started")
        allocation = self._observe(self._object(row, instance))
        if stop_guard is not None and stop_guard(allocation.start_id) is not True:
            return Outcome("rejected", reason="stop_authority_expired")
        with self._db(write=True) as db:
            if db.execute("SELECT 1 FROM operations WHERE start_id=? AND action='stop' AND phase='intent'",
                          (instance["start_id"],)).fetchone():
                return Outcome("rejected", reason="original_stop_unresolved")
            self._reserve(db, context, "stop", member_id, operation_id, key, instance["start_id"])
            if allocation.pid is not None:
                db.execute("UPDATE instances SET pid=?,process_start=?,host_boot=? WHERE start_id=?",
                           (allocation.pid, allocation.process_start, allocation.host_boot, allocation.start_id))
        self.checkpoint("stop_intent")
        if allocation.state == "stopped":
            return self._settle(key, self.lookup(context, operation_id))
        if allocation.state != "running":
            return Outcome("unknown", reason="original_qemu_unconfirmed")
        try:
            def authorized():
                return (self._admitted(context, "stop", member_id, operation_id)
                        and (stop_guard is None or stop_guard(allocation.start_id) is True))

            self.driver.stop(allocation, authorize=authorized)
            self.checkpoint("stop_dispatched")
            return self._settle(key, self.lookup(context, operation_id))
        except Exception:
            return Outcome("unknown", reason="stop_outcome_unconfirmed")

    def lookup(self, context, operation_id):
        if not self._allowed(context, "lookup", {}, operation_id):
            return Outcome("rejected", reason="not_authorized")
        with self._db() as db:
            operation = db.execute("SELECT * FROM operations WHERE operation_key=?",
                                   (self._key(context, operation_id),)).fetchone()
        if operation is None:
            return Outcome("unknown", reason="operation_not_found")
        if self._member(context, operation["member_id"]) is None:
            return Outcome("rejected", reason="member_unavailable")
        if operation["result"]:
            return Outcome("known", json.loads(operation["result"]))
        if operation["action"] == "configure":
            return Outcome("unknown", reason="configuration_unconfirmed")
        if operation["action"] in {"snapshot", "restore"}:
            return Outcome("unknown", reason="disk_operation_unconfirmed")
        row, instance = self._rows(operation["member_id"], operation["start_id"])
        if row is None or row["profile"] is None or row["state"] == "preparing":
            return Outcome("unknown", reason="original_allocation_unconfirmed")
        value = self._object(row, instance)
        if operation["action"] == "allocate":
            return Outcome("known", {"habitat": replace(value, state="ready").public(), "operation_state": "completed"})
        value = self._observe(value)
        finished = value.state == ("running" if operation["action"] == "start" else "stopped")
        return Outcome("known", {"habitat": value.public(), "operation_state": "completed" if finished else "unknown"})
