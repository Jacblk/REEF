"""Core-authorized durable allocation, original launch, observation, and stop."""

from contextlib import closing, contextmanager, ExitStack, nullcontext
from dataclasses import dataclass, replace
import inspect
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
from uuid import UUID

from reef._foundation import canonical, digest, safe_directory, sqlite_busy_timeout
from reef.capabilities.contracts import Outcome, json_copy
from reef.habitats.contracts import PORTS_PER_MEMBER, QemuAllocation
from reef.members import retention_allows_activity
from . import copy_space, deployments, installation, network, port_ledger, snapshots
from .capability import HabitatsAdapter
from .qemu import LinuxQemuDriver, SocketPathTooLong, check_launch_files


def _complete_process(pid, process_start, host_boot):
    return (type(pid) is int and pid > 0
            and all(type(field) is str and field.strip() for field in (process_start, host_boot)))


def _private(path):
    path = safe_directory(path)
    if os.name == "posix":
        info = path.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Habitat state must be private to the core account")
    return path


class _ReservationExists(Exception):
    """A concurrent writer claimed this ID between lookup and reservation."""

    def __init__(self, original):
        super().__init__("Habitat operation already reserved")
        self.original = original


@dataclass
class _GuestDispatch:
    action: str
    refused: str | None = None
    unsent: bool = False


class QemuManager:
    _private_directory = staticmethod(_private)
    desktop_catalog_available = staticmethod(network.desktop_catalog_available)

    def recovery_snapshot(self, context, *, emit=None, defer=False):
        """Hold a journal barrier and export metadata without observing a guest.

        With emit(section, row), return counts in place of the streamed lists.
        With defer=True, call the yielded reader within the context after
        acquiring all other source barriers.
        """
        from reef.habitats._impl.recovery import snapshot

        return snapshot(self, context, emit=emit, defer=defer)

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
            db.execute("PRAGMA trusted_schema=OFF")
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
                 memory_mb=1024, vcpus=1, disk_mb=20480, max_habitats=None,
                 driver=None, checkpoint=None, clock=time.time_ns, launch_check=None, disk_floor=None,
                 managed_guests=False, restrict_network=False):
        if not callable(authorize):
            raise ValueError("An explicit habitat authorization policy is required")
        if type(disk_mb) is not int or not 32 <= disk_mb <= 1048576:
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
        if max_habitats is not None and (type(max_habitats) is not int or max_habitats < 1):
            raise ValueError("Invalid habitat resource budget")
        self.max_habitats, self.clock = max_habitats, clock
        if driver is not None and restrict_network:
            raise ValueError("Network restriction requires the native driver")
        self.driver = driver or LinuxQemuDriver(qemu_binary=qemu_binary, managed_guests=managed_guests,
                                                restrict_network=restrict_network)
        self.launch_check = launch_check
        self.disk_floor = disk_floor
        self.checkpoint = checkpoint or (lambda event: None)
        self.deployment = deployments.describe(image_sha256, memory_mb, vcpus, disk_mb, qemu_binary)
        self.configuration = digest(self.deployment)

        with self._db() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Unsupported habitat journal version")

            existing = db.execute("SELECT 1 FROM allocations WHERE state!='retired' "
                                  "AND profile LIKE '%host_port_start%' LIMIT 1").fetchone()
            unbound = existing and not db.execute(
                "SELECT 1 FROM main.sqlite_master WHERE name='port_catalog'").fetchone()
            unpinned = existing and db.execute(
                """SELECT 1 FROM allocations WHERE profile LIKE '%host_port_start%'
                   AND profile NOT LIKE '%"deployment":%' LIMIT 1""").fetchone()
            unsized = existing and db.execute(
                """SELECT 1 FROM allocations WHERE state!='retired' AND profile LIKE '%host_port_start%'
                   AND profile NOT LIKE '%"host_port_width":%' LIMIT 1""").fetchone()
        # A catalog may already be bound when the original defaults are
        # restored. Only the old configuration fingerprint can witness them.
        if unpinned:
            with self._db(write=True) as db:
                deployments.pin_legacy(db, self.deployment, self.image)
        if unbound or unsized:
            try:
                with self._db(write=True, ports=True):
                    pass
            except (port_ledger.PortError, OSError, sqlite3.Error):
                # Keep observation and safe stop available. A failed import
                # must be retried before any new assignment or launch.
                pass

    @contextmanager
    def _db(self, write=False, *, ports=False):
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
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, isolation_level=None,
                             timeout=sqlite_busy_timeout(5))
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if ports:
                try:
                    port_ledger.attach(db, create=True)
                    db.execute("BEGIN IMMEDIATE")
                    port_ledger.enlist(db, self.root)
                except (OSError, ValueError, sqlite3.Error, TypeError, AttributeError) as exc:
                    raise port_ledger.PortError(port_ledger.error(exc)) from exc
            elif write:
                db.execute("BEGIN IMMEDIATE")
            if write:
                # Install lookup indexes on the first mutation of an older
                # journal. Read-only observation needs no schema change.
                db.execute("CREATE INDEX IF NOT EXISTS instance_history ON instances(member_id)")
                db.execute("CREATE INDEX IF NOT EXISTS operation_history ON operations(member_id,action)")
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
            return db.execute(
                "SELECT 1 FROM allocations a JOIN operations op ON op.start_id=a.active_start "
                "WHERE a.member_id=? AND a.state='starting' AND a.active_start=? AND op.operation_key=? "
                "AND op.action='start' AND op.phase='intent' AND NOT EXISTS "
                "(SELECT 1 FROM operations WHERE start_id=? AND action='stop')",
                (member_id, start_id, self._key(context, operation_id), start_id)).fetchone() is not None

    @staticmethod
    def _key(context, operation_id):
        return digest([context.principal, context.scope, operation_id])

    def _mutation_refusal(self, context, row, *, pending=False):
        states = {"ready", "starting", "preparing"} if pending else {"ready", "starting"}
        if (row is None or row["scope"] != context.scope or row["state"] not in states
                or row["profile"] is None):
            return Outcome("rejected", reason="habitat_unavailable")
        profile = json.loads(row["profile"])
        if ("image_sha256" not in profile or "deployment" not in profile
                or row["configuration"] != deployments.signature(profile)):
            return Outcome("rejected", reason="habitat_configuration_changed")
        with self._db() as db:
            if self._reserved_start(db, row["member_id"]):
                return Outcome("rejected", reason="original_habitat_unresolved")
            if not self._unchanged(db, row):
                return Outcome("rejected", reason="concurrent_habitat_operation")
            if row["active_start"] is None:
                if row["state"] == "starting" or not self._never_started(db, row["member_id"]):
                    return Outcome("rejected", reason="original_habitat_unresolved")
            elif row["state"] != "starting" or self._instance(db, row, row["active_start"]) is None:
                return Outcome("rejected", reason="original_habitat_unresolved")

    @staticmethod
    def _unchanged(db, row):
        """Fence a concurrent start, hardware change or snapshot publication."""
        fresh = db.execute("SELECT * FROM allocations WHERE member_id=?", (row["member_id"],)).fetchone()
        return fresh == row

    @contextmanager
    def _publication(self, row):
        """Freeze the reviewed version and its original network claim for one publication."""
        with self._db(write=True, ports=True) as db:
            if not self._unchanged(db, row):
                yield None
                return
            port_ledger.verify(db, self.root, row)
            profile = json.loads(row["profile"])
            try:
                network.preflight(profile["host_port_start"], len(profile.get("data_disks", [])),
                                  profile.get("host_port_width"))
            except (OSError, ValueError) as exc:
                raise port_ledger.PortError(port_ledger.error(exc)) from exc
            yield db

    @staticmethod
    def _save_binding(db, row, profile, *, state=None):
        db.execute("UPDATE allocations SET profile=?,configuration=?,state=? WHERE member_id=?",
                   (canonical(profile), deployments.signature(profile), state or row["state"], row["member_id"]))
        return db.execute("SELECT * FROM allocations WHERE member_id=?", (row["member_id"],)).fetchone()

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
                  for identity, size in snapshots.data_volumes(profile)),
            digest(profile["deployment"]) if "deployment" in profile else None,
            profile.get("deployment", {}).get("qemu_binary"), profile.get("deployment", {}).get("qemu_sha256"),
            profile.get("host_port_width"),
            bool(profile.get("nested_virtualization", False)))

    @staticmethod
    def _instance(db, row, start_id):
        """A start is bound to one original command, never just a matching PID."""
        operations = db.execute("SELECT * FROM operations WHERE member_id=? AND action='start' AND start_id=?",
                                (row["member_id"], start_id)).fetchall()
        if len(operations) != 1:
            return None
        op = operations[0]
        if (op["scope"] != row["scope"] or op["phase"] not in {"intent", "settled"}
                or op["request_hash"] != digest({"member_id": row["member_id"]})
                or op["operation_key"] != digest([op["caller"], op["scope"], op["operation_id"]])
                or start_id != op["operation_key"][:32]):
            return None
        return db.execute("SELECT * FROM instances WHERE start_id=? AND member_id=?",
                          (start_id, row["member_id"])).fetchone()

    def _rows(self, member_id, start_id=None):
        with self._db() as db:
            row = db.execute("SELECT * FROM allocations WHERE member_id=?", (member_id,)).fetchone()
            selected = start_id or (row["active_start"] if row else None)
            instance = self._instance(db, row, selected) if row and selected else None
        return row, instance

    def _observe(self, value, timeout=None):
        if value.start_id is None:
            return value
        try:
            observe = self.driver.observe
            try:
                parameters = inspect.signature(observe).parameters
            except (TypeError, ValueError):
                parameters = {}
            if timeout is not None and (
                    "timeout" in parameters
                    or any(parameter.kind is inspect.Parameter.VAR_KEYWORD
                           for parameter in parameters.values())):
                observation = json_copy(observe(value, timeout=timeout))
            else:
                observation = json_copy(observe(value))
            if observation.get("state") not in {"running", "stopped", "unknown"}:
                raise ValueError("Invalid runtime observation")
            fields = ("pid", "process_start", "host_boot")
            io_error = observation["state"] == "unknown" and observation.get("io_error") is True
            if observation["state"] == "running" and not _complete_process(*(observation.get(k) for k in fields)):
                raise ValueError("Incomplete running observation")
            if value.pid is not None:
                if not _complete_process(value.pid, value.process_start, value.host_boot):
                    raise ValueError("Incomplete original process identity")
                if any(k in observation and observation[k] != getattr(value, k) for k in fields):
                    raise ValueError("Original process identity changed")
            elif observation["state"] == "stopped":
                raise ValueError("No recorded process to confirm stopped")
            elif observation["state"] == "running" or (io_error and _complete_process(*(observation.get(k) for k in fields))):
                if value.process_start is not None or value.host_boot is not None:
                    raise ValueError("Incomplete original process identity")
                value = replace(value, **{k: observation[k] for k in fields})
            return replace(value, state=observation["state"], io_error=io_error)
        except Exception:
            return replace(value, state="unknown", io_error=False)

    def allocation(self, context, member_id, *, allow_unallocated=False):
        """Read private routing metadata for the trusted core, without dispatch."""
        if not self._allowed(context, "read", {"member_id": member_id}) or self._member(context, member_id) is None:
            raise PermissionError("Habitat is not visible")
        row, instance = self._rows(member_id)
        if row is None and allow_unallocated:
            return None
        if row is None or row["scope"] != context.scope or row["state"] == "retired":
            raise ValueError("Member habitat is unavailable")
        if row["active_start"] is not None and instance is None:
            raise ValueError("Original habitat identity unavailable")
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

    def release_confirmed(self, context, member_id, start_id, *, allow_pending=False):
        """Observe release even after removal, without restoring member access."""
        self._inventory_identity(context, member_id)
        return self._release_confirmed(context, member_id, start_id, allow_pending=allow_pending)

    @staticmethod
    def _never_started(db, member_id):
        return (db.execute("SELECT 1 FROM instances WHERE member_id=?", (member_id,)).fetchone() is None
                and db.execute("SELECT 1 FROM operations WHERE member_id=? AND action IN ('start','stop','resume') "
                               "AND (start_id IS NOT NULL OR phase!='not_dispatched')",
                               (member_id,)).fetchone() is None
                and db.execute("SELECT 1 FROM guest_dispatches WHERE member_id=?", (member_id,)).fetchone() is None)

    @staticmethod
    def _retired(db, row):
        """The offline release and its receipt committed together, after the final stop."""
        if row["state"] != "retired":
            return False
        result = db.execute("SELECT result FROM operations WHERE member_id=? AND scope=? AND start_id IS ? "
                            "AND action='release_ports' AND phase='settled'",
                            (row["member_id"], row["scope"], row["active_start"])).fetchone()
        receipt = json.loads(result[0]) if result else {}
        if (type(receipt) is not dict or receipt.get("operation_state") != "completed"
                or receipt.get("action") != "release_ports"
                or receipt.get("member_id") != row["member_id"]
                or receipt.get("previous_first") != json.loads(row["profile"])["host_port_start"]):
            raise ValueError("Unconfirmed habitat retirement")
        return True

    def _release_confirmed(self, context, member_id, start_id, *, allow_pending=False):
        row, instance = self._rows(member_id)
        if row is None:
            with self._db() as db:
                return (start_id is None and not os.path.lexists(self.root / member_id)
                        and self._never_started(db, member_id)
                        and not db.execute("SELECT 1 FROM allocations WHERE member_id=?", (member_id,)).fetchone()
                        and not db.execute("SELECT 1 FROM operations WHERE member_id=? AND action='allocate'",
                                           (member_id,)).fetchone())
        if row["scope"] != context.scope or start_id is not None and start_id != row["active_start"]:
            return False
        if row["state"] == "retired":
            with self._db() as db:
                return self._unchanged(db, row) and self._retired(db, row)
        if row["active_start"] is None:
            if row["state"] == "preparing":
                return allow_pending and installation.confirm_pending(self, context, row)
            if row["state"] != "ready" or row["profile"] is None:
                return False
        elif (instance is None or instance["member_id"] != member_id
              or self._observe(self._object(row, instance)).state != "stopped"):
            return False
        with self._db() as db:
            return (self._unchanged(db, row) and not self._reserved_start(db, member_id)
                    and (row["active_start"] is not None or self._never_started(db, member_id)))

    def preview_deployment(self, context, *, image_sha256=None, disk_mb=None, memory_mb=None, vcpus=None,
                           qemu_binary=None):
        target = deployments.describe(
            self.image_sha256 if image_sha256 is None else image_sha256,
            self.memory_mb if memory_mb is None else memory_mb, self.vcpus if vcpus is None else vcpus,
            self.disk_bytes // 1048576 if disk_mb is None else disk_mb,
            self.deployment["qemu_binary"] if qemu_binary is None else qemu_binary)
        return deployments.preview(self, context, target)

    def port_capacity(self, context, member_id=None, *, exhaustive=True):
        """Report host totals without disclosing other profiles or their owners."""
        if not self._allowed(context, "read", None):
            raise PermissionError("Habitat inventory is not visible")
        selected = None
        if member_id is not None:
            self._inventory_identity(context, member_id)
            selected = (context.scope, member_id)
        try:
            with self._db() as db:
                return port_ledger.capacity(db, self.root, selected, exhaustive=exhaustive)
        except (OSError, ValueError, sqlite3.Error, TypeError, AttributeError) as exc:
            return {"available_blocks": None, "reason": port_ledger.error(exc)}

    def capacity(self, context, member_id=None, *, exhaustive=False):
        """Count pending and retained assets independently of enrollment and power."""
        result = {"ports": self.port_capacity(context, member_id, exhaustive=exhaustive)}
        try:
            with self._db() as db:
                db.execute("BEGIN")
                rows = db.execute("SELECT * FROM allocations WHERE scope=?", (context.scope,)).fetchall()
                erased = {}
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='disk_purges'").fetchone():
                    erased = dict(db.execute("SELECT member_id,configuration FROM disk_purges"))
                totals = {"active": 0, "retained": 0, "purged": 0, "unverified": 0}
                for row in rows:
                    profile = json.loads(row["profile"])
                    size = profile["disk_bytes"] * (2 if "image_sha256" in profile else 1)
                    size += sum(length for _, length in snapshots.data_volumes(profile))
                    category = self._volume_state(db, row, erased)
                    totals[category] += size
            historical = sum(totals.values())
            result["habitats"] = {
                "total": len(rows), "preparing": sum(row["state"] == "preparing" for row in rows),
                "retired": sum(row["state"] == "retired" for row in rows),
                "reserved_disk_bytes": historical - totals["purged"], "historical_disk_bytes": historical,
                **{f"{category}_disk_bytes": size for category, size in totals.items()}}
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError):
            result["habitats"] = {"total": None, "reason": "habitat_inventory_unavailable"}
        result["storage"] = copy_space.storage_pressure(self.root)
        return result

    def _volume_state(self, db, row, erased):
        """A missing directory alone is never an erasure receipt."""
        member = row["member_id"]
        if row["state"] != "retired":
            return "active"
        directory = self.root / member
        try:
            if not self._retired(db, row):
                return "unverified"
            if not os.path.lexists(directory):
                return "purged" if erased.get(member) == row["configuration"] else "unverified"
            if member in erased:
                return "unverified"
            allocation = self._object(row)
            snapshots.check_disks(allocation)
            if allocation.image_sha256 is not None:
                snapshots.checked_file(directory / "snapshot.raw", allocation.disk_bytes)
            return "retained"
        except (OSError, ValueError, KeyError, TypeError):
            return "unverified"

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
            if (self._inventory_identity(context, row["member_id"]) == "removed"
                    or self.members.enrollment_closed(context, row["member_id"])):
                if not self._release_confirmed(context, row["member_id"], row["active_start"], allow_pending=True):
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

    @staticmethod
    def _check_runtime_history(db):
        """Seek past each owner's entire history, including prior tool dispatches."""
        bound = {row[0] for row in db.execute("SELECT member_id FROM allocations WHERE active_start IS NOT NULL")}
        for query in ("SELECT member_id FROM instances WHERE 1",
                      "SELECT member_id FROM guest_dispatches WHERE 1",
                      "SELECT member_id FROM operations WHERE action IN ('start','stop','resume') "
                      "AND (start_id IS NOT NULL OR phase NOT IN ('reserved','not_dispatched'))"):
            first = db.execute(query + " ORDER BY member_id LIMIT 1").fetchone()
            while first is not None:
                if first[0] not in bound:
                    raise ValueError("Unbound habitat runtime")
                first = db.execute(query + " AND member_id>? ORDER BY member_id LIMIT 1", (first[0],)).fetchone()

    def runtime_commitments(self, context, *, status_stopped=None, with_residency=False):
        """Charge every running or unresolved start once until its own stop is observed."""
        if not self._allowed(context, "read", None):
            raise PermissionError("Habitat inventory is not visible")
        query = "SELECT * FROM allocations WHERE scope=? ORDER BY member_id"
        with self._db() as db:
            rows = db.execute(query, (context.scope,)).fetchall()
            self._check_runtime_history(db)
            current_rows = [row for row in rows if not self._retired(db, row)]
        commitments = []
        for row in current_rows:
            if row["active_start"] is None:
                if row["state"] not in {"preparing", "ready"}:
                    raise ValueError("Unknown habitat state")
                continue
            self._inventory_identity(context, row["member_id"])
            fresh, instance = self._rows(row["member_id"])
            if row != fresh or instance is None or instance["member_id"] != row["member_id"]:
                raise ValueError("Habitat start identity changed")
            profile = json.loads(row["profile"])
            if "deployment" in profile and deployments.signature(profile) != row["configuration"]:
                raise ValueError("Habitat runtime configuration changed")
            current = self._object(row, instance)
            if status_stopped:
                stopped = status_stopped(current)
                state = "stopped" if stopped is True else "running" if stopped is False else "unknown"
            else:
                current = self._observe(current)
                state = current.state
            if state == "stopped":
                continue
            for field in ("memory_mb", "vcpus"):
                HabitatsAdapter.commands["allocate"].fields[field].validate(getattr(current, field))
            peak = (current.memory_mb, current.vcpus)
            if with_residency:
                probe = getattr(self.driver, "resident_memory_mb", None)
                credit = probe(current) if state == "running" and callable(probe) else 0
                peak += (credit,)
            commitments.append(peak)
        with self._db() as db:
            if rows != db.execute(query, (context.scope,)).fetchall():
                raise ValueError("Habitat inventory changed")
        return commitments

    def verify(self, allocation):
        """Confirm a current QMP/process binding before a core-to-guest channel."""
        if not isinstance(allocation, QemuAllocation) or allocation.state != "running" or allocation.pid is None:
            return False
        try:
            row, instance = self._rows(allocation.member_id)
            return (instance is not None and row["state"] == "starting"
                    and self._observe(self._object(row, instance)) == allocation)
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError):
            return False

    @staticmethod
    def _guest_refusal(db, key):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='guest_refusals'").fetchone():
            return None
        return db.execute("SELECT reason,unsent FROM guest_refusals WHERE member_id=? AND operation_id=?",
                          key).fetchone()

    def guest_refusal(self, context, allocation, operation_id):
        """Read only a proven no-send or a terminal refusal, never a command payload."""
        member = allocation.member_id
        if (allocation.scope != context.scope or not self._allowed(context, "read", {"member_id": member})
                or self._member(context, member, active=True) is None):
            raise PermissionError("Guest lookup unavailable")
        with self._db() as db:
            row = self._guest_refusal(db, (member, operation_id))
            return row["reason"] if row else None

    @contextmanager
    def guest_dispatch(self, context, allocation, command, *, channel_verifies=False):
        """Fence concurrent disk replacement and survive rollback of the guest journal.

        Core retains the member, operation ID, digest and any bounded refusal.
        A lost reply remains lookup-only across guest restores. Only a proven
        pre-send refusal allows a new admission of the identical command.
        """
        member_id = allocation.member_id
        with snapshots.disk_lock(allocation.runtime_dir) as locked:
            if not locked:
                yield _GuestDispatch("concurrent_habitat_operation")
                return
            if (allocation.scope != context.scope
                    or not self._allowed(context, "read", {"member_id": member_id})
                    or self._member(context, member_id, active=True) is None
                    or not channel_verifies and not self.verify(allocation)):
                yield _GuestDispatch("guest_unavailable")
                return
            operation_id = command.get("operation_id")
            action = "execute"
            if operation_id is not None:
                key = (member_id, operation_id)
                fingerprint = digest(command)
                with self._db(write=True) as db:
                    previous = db.execute("SELECT request_hash FROM guest_dispatches "
                        "WHERE member_id=? AND operation_id=?", (member_id, operation_id)).fetchone()
                    if previous is None:
                        db.execute("INSERT INTO guest_dispatches VALUES (?,?,?)",
                                   (member_id, operation_id, fingerprint))
                    elif previous["request_hash"] != fingerprint:
                        action = "operation_conflict"
                    else:
                        prior = self._guest_refusal(db, key)
                        if prior is None:
                            action = "lookup"
                        elif prior["unsent"] == 1:
                            db.execute("DELETE FROM guest_refusals WHERE member_id=? AND operation_id=?", key)
                        else:
                            action = prior["reason"]
            dispatch = _GuestDispatch(action)
            yield dispatch
            if operation_id is not None and action == "execute" and dispatch.refused is not None:
                # Never persist free-form guest text. A refusal from a guest
                # cannot manufacture the separate host-only no-send bit.
                reason = dispatch.refused
                if reason not in ("dispatch_admission_denied", "guest_unavailable",
                                  "invalid_workspace_path", "invalid_process_command",
                                  "workspace_metadata_unavailable", "workspace_metadata_unsupported",
                                  "operation_conflict", "invalid_command", "not_authorized", "command_too_large"):
                    reason = "guest_operation_rejected"
                with self._db(write=True) as db:
                    db.execute("CREATE TABLE IF NOT EXISTS guest_refusals ("
                               "member_id TEXT, operation_id TEXT, reason TEXT NOT NULL, unsent INTEGER NOT NULL, "
                               "PRIMARY KEY(member_id,operation_id))")
                    db.execute("INSERT INTO guest_refusals VALUES (?,?,?,?)", (*key, reason, int(dispatch.unsent)))

    @staticmethod
    def _preparing_ports(member_id, profile):
        first, width = profile["host_port_start"], profile.get("host_port_width")
        return {"member_id": member_id, "state": "preparing",
                "host_port_start": first, "host_port_end": first + width - 1 if width else None}

    def execute(self, context, action, arguments, operation_id, *, stop_guard=None):
        member_id = arguments.get("member_id")
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            return Outcome("rejected", reason="invalid_member_id")
        releasing = action == "release_ports"
        if (not self._allowed(context, action, arguments, operation_id)
                or not releasing and self._member(context, member_id) is None):
            return Outcome("rejected", reason="not_authorized")
        if action == "read":
            try:
                if "review" in arguments:
                    HabitatsAdapter.commands[action].validate(arguments)
                    if operation_id is not None:
                        return Outcome("rejected", reason="invalid_operation_id")
                    return self._disk_operation(context, arguments["review"], arguments, None, None)
                row, _ = self._rows(member_id)
                if row and row["state"] == "preparing" and installation.confirm_pending(self, context, row):
                    habitat = self._preparing_ports(member_id, json.loads(row["profile"]))
                else:
                    allocation = self.allocation(context, member_id, allow_unallocated=True)
                    habitat = allocation.public() if allocation else {"member_id": member_id, "state": "unavailable"}
            except (ValueError, KeyError, TypeError):
                habitat = {"member_id": member_id, "state": "unknown"}
            return Outcome("known", {"habitat": habitat})
        if (action not in HabitatsAdapter.commands or context.principal == member_id
                or not releasing and not self._admitted(context, action, member_id, operation_id, arguments)):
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
            return self._replay(context, action, arguments, operation_id, original)
        try:
            if action in {"snapshot", "restore"}:
                if ({"confirmation", "accept_disk_loss"} & arguments.keys()
                        and ("confirmation" not in arguments or arguments.get("accept_disk_loss") is not True)):
                    return Outcome("rejected", reason="disk_loss_confirmation_required")
                return self._disk_operation(context, action, arguments, operation_id, key)
            if action == "stop":
                return self._stop(context, arguments, operation_id, key, stop_guard=stop_guard)
            target = arguments if action in {"allocate", "configure"} else member_id
            if action in {"migrate_deployment", "rollback_deployment"}:
                return deployments.migrate(self, context, action, arguments, operation_id, key)
            if action in {"migrate_ports", "release_ports"}:
                return self._change_ports(context, action, arguments, operation_id, key)
            return getattr(self, "_" + action)(context, target, operation_id, key)
        except _ReservationExists as conflict:
            # Roll back any pending port or cancellation changes before lookup.
            return self._replay(context, action, arguments, operation_id, conflict.original)
        except port_ledger.PortError as exc:
            return Outcome("rejected", reason=str(exc))

    def _replay(self, context, action, arguments, operation_id, original):
        if original["action"] != action or original["request_hash"] != digest(arguments):
            return Outcome("rejected", reason="operation_conflict")
        return self.lookup(context, operation_id)

    def _reserve(self, db, context, action, member_id, operation_id, key, start_id=None, *, arguments=None, phase="intent"):
        # BEGIN IMMEDIATE serializes the final claim across all members.
        original = db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone()
        if original is not None:
            raise _ReservationExists(original)
        db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,NULL)",
                   (key, context.principal, context.scope, operation_id, action, member_id,
                    digest(arguments or {"member_id": member_id}), start_id, phase))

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
        if (self.max_habitats is not None
                and db.execute("SELECT count(*) FROM allocations WHERE state!='retired'").fetchone()[0]
                >= self.max_habitats):
            return Outcome("rejected", reason="habitat_capacity_unavailable")
        if (os.path.lexists(self.root / member_id) or not self._never_started(db, member_id)
                or db.execute("SELECT 1 FROM operations WHERE member_id=? AND action='allocate'",
                              (member_id,)).fetchone() is not None):
            return Outcome("rejected", reason="habitat_evidence_unconfirmed")
        if self.image is None:
            return Outcome("rejected", reason="debian_image_required")

    def _allocate(self, context, arguments, operation_id, key):
        member_id = arguments["member_id"]
        disk_bytes = arguments.get("disk_mb", self.disk_bytes // 1048576) * 1048576
        if disk_bytes < self.disk_bytes:
            return Outcome("rejected", reason="birth_disk_smaller_than_template")

        # Verify the template before reserving resources. Do not hold the
        # journal write lock while reading the full Debian disk.
        with self._db() as db:
            if refused := self._allocation_refusal(db, member_id):
                return refused
        pressure = copy_space.storage_pressure(self.root)
        if pressure["storage_threshold_exceeded"] is True:
            return Outcome("rejected", pressure, reason="habitat_storage_threshold_exceeded")
        try:
            content, pin = snapshots.pin_content(self.image, self.disk_bytes, template=True)
        except (OSError, ValueError):
            return Outcome("rejected", reason="debian_image_unavailable")
        if content != self.image_sha256:
            return Outcome("rejected", reason="debian_image_changed")
        with ExitStack() as staging:
            try:
                recheck = staging.enter_context(copy_space.reserve(self.root, 2 * disk_bytes, self.root, self.disk_floor))
            except copy_space.SpaceUnavailable as exc:
                return Outcome("rejected", exc.details or None, reason=exc.reason)
            return self._begin_allocation(context, arguments, operation_id, key, disk_bytes, pin, recheck)

    def _begin_allocation(self, context, arguments, operation_id, key, disk_bytes, pin, recheck):
        member_id = arguments["member_id"]
        with self._db(write=True, ports=True) as db:
            if refused := self._allocation_refusal(db, member_id):
                return refused
            pressure = copy_space.storage_pressure(self.root, include_own=False)
            if pressure["storage_threshold_exceeded"] is True:
                return Outcome("rejected", pressure, reason="habitat_storage_threshold_exceeded")
            if not self._admitted(context, "allocate", member_id, operation_id, arguments):
                return Outcome("rejected", reason="allocation_authority_revoked")
            try:
                first = port_ledger.reserve(db, self.root, context.scope, member_id)
            except (OSError, ValueError, sqlite3.Error) as exc:
                raise port_ledger.PortError(port_ledger.error(exc)) from exc

            profile = {"image_sha256": self.image_sha256, "snapshot_sha256": self.image_sha256,
                       "memory_mb": arguments.get("memory_mb", self.memory_mb),
                       "vcpus": arguments.get("vcpus", self.vcpus), "disk_bytes": disk_bytes,
                       "nested_virtualization": False,
                       "host_port_start": first, "host_port_width": PORTS_PER_MEMBER, "installation_step": "reserved",
                       "installation_template": str(self.image), "deployment": self.deployment}
            self._reserve(db, context, "allocate", member_id, operation_id, key, arguments=arguments)
            db.execute("INSERT INTO allocations VALUES (?,?,?,?,?,'preparing',NULL)",
                       (member_id, context.scope, context.principal, deployments.signature(profile), canonical(profile)))
        self.checkpoint("allocation_intent")
        return self._finish_allocation(context, member_id, operation_id, pin=pin, recheck=recheck)

    def pending_allocations(self, context):
        """Enumerate only this operator's unresolved allocation IDs, without disk effects."""
        if not self._allowed(context, "read", None):
            raise PermissionError("Habitat inventory is not visible")
        with self._db() as db:
            return [(item["member_id"], item["operation_id"]) for item in db.execute(
                "SELECT op.member_id,op.operation_id FROM operations op JOIN allocations a USING(member_id) "
                "WHERE op.scope=? AND op.caller=? AND op.action='allocate' AND op.phase='intent' "
                "AND a.state='preparing'", (context.scope, context.principal))]

    def resume_allocation(self, context, member_id, operation_id, *, service_hash=None, guard=nullcontext):
        """Resume missing installation steps. Ordinary lookup never enters this path."""
        if (any(type(v) is not str or not re.fullmatch("[0-9a-f]{32}", v) for v in (member_id, operation_id))
                or context.principal == member_id or not self._allowed(context, "lookup", {}, operation_id)):
            return Outcome("rejected", reason="not_authorized")
        return self._finish_allocation(context, member_id, operation_id, service_hash=service_hash, guard=guard)

    def _finish_allocation(self, context, member_id, operation_id, *, pin=None, recheck=None,
                           service_hash=None, guard=nullcontext):
        key = self._key(context, operation_id)
        with self._db() as db:
            original = db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone()
            row = db.execute("SELECT * FROM allocations WHERE member_id=?", (member_id,)).fetchone()
        if original is None:
            return Outcome("unknown", reason="operation_not_found")
        if (original["action"] != "allocate" or original["member_id"] != member_id
                or original["scope"] != context.scope or original["caller"] != context.principal
                or original["operation_id"] != operation_id):
            return Outcome("rejected", reason="operation_conflict")
        try:
            settled = original["phase"] == "settled" and original["result"]
            # Legacy builder intents have no pinned image or installation step.
            # An empty directory cannot establish what the builder published.
            if not settled and (row is None or row["profile"] is None or original["start_id"] is not None):
                return Outcome("unknown", reason="original_allocation_unconfirmed")
            profile = json.loads(original["result"])["habitat"] if settled else json.loads(row["profile"])
            request = installation.arguments(original, profile)
            if service_hash is not None and service_hash != digest(["allocate", {**request, "operation_id": operation_id}]):
                return Outcome("rejected", reason="operation_conflict")
            if settled:
                saved = json.loads(original["result"])
                if (saved.get("reason") == "installation_cancelled" and saved.get("operation_state") == "failed"
                        and saved.get("action") == "allocate" and profile.get("member_id") == member_id
                        and profile.get("scope") == context.scope and row is not None
                        and self.members.enrollment_closed(context, member_id)):
                    with self._db() as db:
                        if self._unchanged(db, row) and self._retired(db, row):
                            return Outcome("known", saved, saved["reason"])
                return self.lookup(context, operation_id)
            if (row["owner"] != context.principal or row["scope"] != context.scope
                    or row["state"] != "preparing" or row["active_start"] is not None
                    or original["phase"] != "intent" or original["result"] is not None):
                return Outcome("unknown", reason="original_allocation_unconfirmed")
            return installation.finish(self, context, original, row, request, pin=pin, guard=guard, recheck=recheck)
        except copy_space.SpaceUnavailable as exc:
            # The published prefix is still owned by this operation. Retain
            # the port claim and resume only the missing copies under this ID.
            return Outcome("unknown", {"operation_state": "waiting_for_space", **exc.details}, reason=exc.reason)
        except PermissionError:
            return Outcome("unknown", reason="allocation_authority_revoked")
        except port_ledger.PortError as exc:
            return Outcome("unknown", reason=str(exc))
        except Exception:
            return Outcome("unknown", reason="allocation_outcome_unconfirmed")

    def _change_ports(self, context, action, arguments, operation_id, key):
        member_id = arguments["member_id"]
        release = action == "release_ports"
        if release and not self.members.enrollment_closed(context, member_id):
            return Outcome("rejected", reason="permanent_exit_required")
        row, instance = self._rows(member_id)
        if refused := self._mutation_refusal(context, row, pending=True):
            return refused
        pending = row["state"] == "preparing"
        vm = None if pending else self._object(row, instance)
        directory = self.root / member_id
        lock = (nullcontext(True) if pending and not os.path.lexists(directory)
                else snapshots.disk_lock(_private(directory)))
        with lock as locked:
            if not locked:
                return Outcome("rejected", reason="concurrent_habitat_operation")
            if not self._release_confirmed(context, member_id, row["active_start"], allow_pending=True):
                return Outcome("rejected", reason="stopped_habitat_required")
            if release and pending:
                installation.verify_cancellation(directory, row)
            with self._db(write=True, ports=True) as db:
                if not self._unchanged(db, row):
                    return Outcome("rejected", reason="concurrent_habitat_operation")
                if release:
                    allowed = (self._allowed(context, action, arguments, operation_id)
                               and self.members.enrollment_closed(context, member_id))
                else:
                    allowed = self._admitted(context, action, member_id, operation_id, arguments)
                if not allowed:
                    return Outcome("rejected", reason="not_authorized")
                width = port_ledger.change(db, self.root, row, arguments)
                self._reserve(db, context, action, member_id, operation_id, key, row["active_start"],
                              arguments=arguments)
                result = {"action": action, "operation_state": "completed", "member_id": member_id,
                          "request_digest": digest([action, {**arguments, "operation_id": operation_id}]),
                          "previous_first": arguments["expected_first"]}
                if release:
                    db.execute("UPDATE allocations SET state='retired' WHERE member_id=?", (member_id,))
                    if pending:
                        installation.cancel(db, self, context, row)
                else:
                    profile = json.loads(row["profile"])
                    profile.update(host_port_start=arguments["target_first"], host_port_width=width)
                    self._save_binding(db, row, profile)
                    if pending:
                        result["habitat"] = self._preparing_ports(member_id, profile)
                    else:
                        state = "ready" if vm.start_id is None else "stopped"
                        result["habitat"] = replace(vm, state=state,
                                                    host_port_start=arguments["target_first"],
                                                    host_port_width=width).public()
                self._record_result(db, key, result)
                self.checkpoint(action + "_publishing")
            return Outcome("known", result)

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
            for field in ("memory_mb", "vcpus", "nested_virtualization"):
                if field in arguments:
                    profile[field] = arguments[field]
            if "append_disk_mb" in arguments:
                pressure = copy_space.storage_pressure(self.root)
                if pressure["storage_threshold_exceeded"] is None:
                    return Outcome("rejected", reason="habitat_disk_space_unavailable")
                if pressure["storage_threshold_exceeded"] is True:
                    return Outcome("rejected", pressure, reason="habitat_storage_threshold_exceeded")
                profile.setdefault("data_disks", []).append([key[:32], arguments["append_disk_mb"] * 1048576])
            updated = self._object({**row, "profile": canonical(profile)}, instance)
            result = {"habitat": replace(updated, state=current.state).public(),
                      "operation_state": "completed", "action": "configure"}
            with self._db(write=True) as db:
                if not self._unchanged(db, row):
                    return Outcome("rejected", reason="concurrent_habitat_operation")
                if "append_disk_mb" in arguments:
                    pressure = copy_space.storage_pressure(self.root, include_own=False)
                    if pressure["storage_threshold_exceeded"] is None:
                        return Outcome("rejected", reason="habitat_disk_space_unavailable")
                    if pressure["storage_threshold_exceeded"] is True:
                        return Outcome("rejected", pressure, reason="habitat_storage_threshold_exceeded")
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
                    self._save_binding(db, row, profile)
                    self._record_result(db, key, result)
                self.checkpoint("configure_published")
                return Outcome("known", result)
            except Exception:
                # A newly created volume without a committed profile remains
                # unbound. Lookup must never recreate or truncate it.
                return Outcome("unknown", reason="configuration_unconfirmed")

    def _disk_operation(self, context, action, arguments, operation_id, key):
        """Review without dispatch or honor an explicit request once."""
        member_id = arguments["member_id"]
        reviewing = operation_id is None
        row, instance = self._rows(member_id)
        if refused := self._mutation_refusal(context, row):
            return refused
        allocation = self._object(row, instance)
        with snapshots.disk_lock(allocation.runtime_dir) as locked, ExitStack() as staging:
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
            target_pin, decision = None, {}
            if reviewing or "confirmation" in arguments:
                if current.state == "running":
                    return Outcome("rejected", reason="disk_review_requires_offline_guest")
                try:
                    review, content, (pin, target_pin) = snapshots.review(current, profile, action)
                except (OSError, ValueError):
                    return Outcome("rejected", reason="snapshot_content_unconfirmed")
                if reviewing:
                    if (not self._allowed(context, "read", arguments) or self._member(context, member_id) is None
                            or self._mutation_refusal(context, row)):
                        return Outcome("rejected", reason="disk_review_unavailable")
                    return Outcome("known", {"habitat": current.public(), "disk_review": review})
                if arguments["confirmation"] != review["confirmation"]:
                    return Outcome("rejected", reason="disk_review_changed")
                decision = {"confirmation": review["confirmation"], "accept_disk_loss": True}
            elif action == "restore":
                try:
                    content, pin = snapshots.pin_content(source, current.disk_bytes)
                except (OSError, ValueError):
                    return Outcome("rejected", reason="snapshot_content_unconfirmed")
                if content != profile.get("snapshot_sha256"):
                    return Outcome("rejected", reason="snapshot_content_unconfirmed")

            try:
                recheck = staging.enter_context(copy_space.reserve(
                    target.parent, current.disk_bytes, self.root, self.disk_floor))
            except copy_space.SpaceUnavailable as exc:
                return Outcome("rejected", exc.details or None, reason=exc.reason)

            with self._db(write=True) as db:
                if not self._unchanged(db, row):
                    return Outcome("rejected", reason="concurrent_habitat_operation")
                self._reserve(db, context, action, member_id, operation_id, key, current.start_id, arguments=arguments)

            def admitted():
                return self._admitted(context, action, member_id, operation_id, arguments)

            try:
                self.checkpoint(action + "_intent")
                if not admitted():
                    return Outcome("unknown", reason="disk_operation_authority_revoked")
                if current.state == "running":
                    recheck()
                    stop = self.execute(context, "stop", {"member_id": member_id, "force": True},
                                        digest([key, "stop"])[:32])
                    current = self._observe(current)
                    if (stop.status != "known" or stop.result["operation_state"] != "completed"
                            or current.state != "stopped"):
                        return Outcome("unknown", reason="original_stop_unconfirmed")
                if action == "snapshot" and not decision:
                    content, pin = snapshots.pin_content(source, current.disk_bytes)
                recheck()
                snapshots.copy_disk(source, target, current.disk_bytes, replace=replace, authorize=admitted,
                                    source_pin=pin, target_pin=target_pin)
                if action == "snapshot":
                    # A crash between rename and commit leaves the old digest. A
                    # changed or unconfirmed slot then fails verification on restore.
                    profile["snapshot_sha256"] = content
                    with self._db(write=True) as db:
                        self._save_binding(db, row, profile)
                self.checkpoint(action + "_published")
                return self._settle(key, Outcome("known", {
                    "habitat": current.public(), "operation_state": "completed", "action": action, **decision}))
            except copy_space.SpaceUnavailable as exc:
                # No publication was attempted. Preserve a stopped guest's state
                # and make the original request terminal even after recovery.
                return self._settle(key, Outcome("known", {"habitat": current.public(),
                    "operation_state": "failed", "action": action, "reason": exc.reason, **exc.details, **decision}))
            except Exception:
                # This operation may already have published. Never repeat it on lookup.
                return Outcome("unknown", reason="disk_operation_unconfirmed")

    def pending_starts(self, context):
        """Return this operator's reservations and active starts without a receipt."""
        if not self._allowed(context, "read", None):
            raise PermissionError("Habitat inventory is not visible")
        with self._db() as db:
            return [tuple(item) for item in db.execute(
                "SELECT op.member_id,op.operation_id FROM operations op JOIN allocations a USING(member_id) "
                "WHERE op.scope=? AND op.scope=a.scope AND op.caller=? AND op.action='start' "
                "AND (op.phase='reserved' OR (op.phase='intent' AND op.start_id=a.active_start))",
                (context.scope, context.principal))]

    @staticmethod
    def _reserved_start(db, member_id):
        return db.execute("SELECT * FROM operations WHERE member_id=? AND action='start' "
                          "AND phase='reserved'", (member_id,)).fetchone()

    @staticmethod
    def _not_dispatched(db, operation, reason):
        """Only a reservation can fail without publishing an instance."""
        result = {"operation_state": "failed", "action": operation["action"], "dispatched": False,
                  "reason": reason, "habitat": {"member_id": operation["member_id"]}}
        changed = db.execute("UPDATE operations SET phase='not_dispatched',result=? "
                             "WHERE operation_key=? AND phase='reserved' AND start_id IS NULL AND result IS NULL",
                             (canonical(result), operation["operation_key"]))
        if changed.rowcount != 1:
            raise ValueError("Start dispatch cannot be excluded")
        return Outcome("known", result)

    def _live_habitat_snapshot(self, scope, *, excluding=None):
        """Count active or reserved habitats in scope outside the write lock."""
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM allocations WHERE scope=? AND state!='retired' ORDER BY member_id",
                (scope,),
            ).fetchall()
            reserved = [
                r["member_id"] for r in db.execute(
                    "SELECT member_id FROM operations WHERE scope=? AND action='start' AND phase='reserved'",
                    (scope,),
                ) if r["member_id"] != excluding
            ]
            instances = {}
            for r in rows:
                if r["active_start"] is not None and r["member_id"] != excluding:
                    instances[r["member_id"]] = db.execute(
                        "SELECT * FROM instances WHERE start_id=?", (r["active_start"],)
                    ).fetchone()
        live = len(reserved)
        for r in rows:
            if r["member_id"] == excluding or r["active_start"] is None:
                continue
            inst = instances.get(r["member_id"])
            if inst is None:
                live += 1
                continue
            try:
                observed = self._observe(self._object(r, inst))
            except (OSError, ValueError):
                live += 1
                continue
            if observed.state != "stopped":
                live += 1
        signature = [(r["member_id"], r["state"], r["active_start"]) for r in rows]
        return live, signature

    def _start(self, context, member_id, operation_id, key):
        row, previous = self._rows(member_id)
        if refused := self._mutation_refusal(context, row):
            return refused
        try:
            current = self._observe(self._object(row, previous))
            if row["active_start"] is not None and (previous is None or current.state != "stopped"):
                return Outcome("rejected", reason="original_habitat_unresolved")
            allocation = self._object(row, {"start_id": key[:32], "pid": None,
                                            "process_start": None, "host_boot": None})
            allocation = replace(allocation, state="starting")
        except (OSError, ValueError):
            return Outcome("rejected", reason="habitat_directory_unavailable")

        reserved = False
        try:
            check_launch_files(allocation, self.driver)
            network.preflight(allocation.host_port_start, len(allocation.data_disks), allocation.host_port_width)
            if hasattr(self.driver, "check_launch"):
                self.driver.check_launch(allocation)
            gate = self.launch_check(allocation) if self.launch_check is not None else None
            # Keep the capacity barrier and member lock until the dispatch
            # decision. A reservation alone never replaces the prior runtime.
            with gate or nullcontext(), snapshots.disk_lock(current.runtime_dir) as locked:
                if not locked:
                    return Outcome("rejected", reason="concurrent_habitat_operation")
                pressure = copy_space.storage_pressure(self.root)
                live_signature = None
                if pressure["storage_threshold_exceeded"] is True:
                    live_count, live_signature = self._live_habitat_snapshot(context.scope, excluding=member_id)
                    if live_count > 0:
                        return Outcome("rejected", {**pressure, "emergency_cleanup_slot_occupied": True,
                                                    "live_habitats": live_count},
                                       reason="habitat_storage_threshold_exceeded")
                with self._db(write=True, ports=True) as db:
                    if not self._unchanged(db, row) or self._reserved_start(db, member_id):
                        return Outcome("rejected", reason="concurrent_habitat_operation")
                    if pressure["storage_threshold_exceeded"] is True:
                        other_reserved = db.execute(
                            "SELECT count(*) FROM operations WHERE scope=? AND action='start' "
                            "AND phase='reserved' AND member_id!=?",
                            (context.scope, member_id),
                        ).fetchone()[0]
                        if other_reserved > 0:
                            return Outcome("rejected", {**pressure, "emergency_cleanup_slot_occupied": True,
                                                        "live_habitats": other_reserved},
                                           reason="habitat_storage_threshold_exceeded")
                        current_signature = [
                            (r["member_id"], r["state"], r["active_start"])
                            for r in db.execute(
                                "SELECT member_id,state,active_start FROM allocations "
                                "WHERE scope=? AND state!='retired' ORDER BY member_id",
                                (context.scope,),
                            )
                        ]
                        if current_signature != live_signature:
                            return Outcome("rejected", reason="concurrent_habitat_operation")
                    port_ledger.verify(db, self.root, row)
                    if not self._admitted(context, "start", member_id, operation_id):
                        return Outcome("rejected", reason="start_authority_revoked")
                    self._reserve(db, context, "start", member_id, operation_id, key, phase="reserved")
                    original = self._reserved_start(db, member_id)
                reserved = True
                self.checkpoint("start_intent")
                receipt = self._dispatch(context, row, original, allocation)
            self.checkpoint("qemu_dispatched")
            with self._db(write=True) as db:
                self._pin_process(db, allocation, receipt)
            # QMP starts independently of guest boot and is the required identity witness.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                result = self.reconcile_start(context, member_id, operation_id,
                                              timeout=max(0.001, deadline - time.monotonic()))
                if result.status == "known" and result.result["operation_state"] in {"completed", "failed"}:
                    return result
                time.sleep(.02)
            return Outcome("unknown", reason="original_qemu_unconfirmed")
        except _ReservationExists:
            raise
        except Exception as exc:
            if reserved:
                return Outcome("unknown", reason="start_outcome_unconfirmed")
            if isinstance(exc, SocketPathTooLong):
                return Outcome("rejected", exc.details, reason="runtime_socket_path_too_long")
            if isinstance(exc, ValueError):
                return Outcome("rejected", reason=str(exc))
            return Outcome("rejected", reason="launch_preflight_unavailable")

    def _dispatch(self, context, row, original, allocation):
        member, start = allocation.member_id, allocation.start_id
        operation_id = original["operation_id"]

        def publish():
            # After this commit even a timeout or exception with no PID can
            # mean that QEMU started. Never roll this boundary back.
            with self._publication(row) as db:
                if (db is None or self._reserved_start(db, member) != original
                        or not self._admitted(context, "start", member, operation_id)):
                    return False
                db.execute("UPDATE operations SET phase='intent',start_id=? WHERE operation_key=?",
                           (start, original["operation_key"]))
                db.execute("INSERT INTO instances VALUES (?,?,NULL,NULL,NULL)", (start, member))
                db.execute("UPDATE allocations SET active_start=?,state='starting' WHERE member_id=?",
                           (start, member))
            return True

        try:
            check_launch_files(allocation, self.driver)
            # Only a driver explicitly guaranteeing no effects before its
            # authorization callback may defer publication to that callback.
            if getattr(self.driver, "dispatch_on_authorize", False) is True:
                return self.driver.launch(allocation, authorize=publish)
            if not publish():
                raise PermissionError("Start cancelled")
            return self.driver.launch(allocation, authorize=lambda: self._launch_admitted(
                context, member, operation_id, start))
        except Exception as exc:
            with self._db(write=True) as db:
                if self._reserved_start(db, member) == original:
                    reason = "start_authority_revoked" if isinstance(exc, PermissionError) else "launch_preflight_failed"
                    self._not_dispatched(db, original, reason)
            raise

    @staticmethod
    def _pin_process(db, allocation, identity):
        values = identity["pid"], identity["process_start"], identity["host_boot"]
        if not _complete_process(*values):
            raise ValueError("Invalid process identity")
        instance = db.execute("SELECT pid,process_start,host_boot FROM instances WHERE start_id=? AND member_id=?",
                              (allocation.start_id, allocation.member_id)).fetchone()
        if not instance or tuple(instance) not in ((None, None, None), values):
            raise ValueError("Conflicting process identity")
        if instance["pid"] is None:
            db.execute("UPDATE instances SET pid=?,process_start=?,host_boot=? WHERE start_id=?",
                       (*values, allocation.start_id))

    def reconcile_start(self, context, member_id, operation_id, timeout=None):
        """Close an abandoned reservation or pin an observed original. Never dispatch."""
        if (any(type(v) is not str or not re.fullmatch("[0-9a-f]{32}", v) for v in (member_id, operation_id))
                or context.principal == member_id or not self._allowed(context, "lookup", {}, operation_id)):
            return Outcome("rejected", reason="not_authorized")
        key = self._key(context, operation_id)
        with self._db() as db:
            original = db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone()
        if original is None:
            return Outcome("unknown", reason="operation_not_found")
        if (original["member_id"] != member_id or original["operation_id"] != operation_id
                or original["caller"] != context.principal or original["scope"] != context.scope
                or original["action"] != "start" or original["request_hash"] != digest({"member_id": member_id})):
            return Outcome("rejected", reason="operation_conflict")
        if original["result"] is not None:
            return self.lookup(context, operation_id)
        if not self._admitted(context, "start", member_id, operation_id):
            return Outcome("rejected", reason="not_authorized")
        try:
            row, instance = self._rows(member_id)
            if row is None or row["scope"] != context.scope or row["state"] not in {"ready", "starting"}:
                return Outcome("unknown", reason="original_habitat_unresolved")
            profile = json.loads(row["profile"])
            if "deployment" in profile and deployments.signature(profile) != row["configuration"]:
                return Outcome("unknown", reason="habitat_configuration_changed")
            with snapshots.disk_lock(_private(self.root / member_id)) as locked:
                if not locked:
                    return Outcome("unknown", reason="concurrent_habitat_operation")
                if original["phase"] == "reserved":
                    with self._db(write=True) as db:
                        if (not self._unchanged(db, row) or self._reserved_start(db, member_id) != original
                                or db.execute("SELECT 1 FROM instances WHERE start_id=?", (key[:32],)).fetchone()
                                or not self._admitted(context, "start", member_id, operation_id)):
                            return Outcome("unknown", reason="original_habitat_unresolved")
                        return self._not_dispatched(db, original, "start_interrupted_before_dispatch")
                if (original["phase"] != "intent" or row["state"] != "starting" or original["start_id"] != key[:32]
                        or row["active_start"] != original["start_id"] or instance is None
                        or instance["member_id"] != member_id):
                    return Outcome("unknown", reason="original_habitat_unresolved")
                current = self._observe(self._object(row, instance), timeout=timeout)
                # _observe requires the original PID, boot and process start
                # before accepting a stopped observation. Silence is unknown.
                if current.state not in {"running", "stopped"}:
                    return Outcome("known", {"habitat": current.public(), "operation_state": "unknown"})
                with self._db(write=True) as db:
                    if (not self._unchanged(db, row) or not self._admitted(context, "start", member_id, operation_id)
                            or db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone() != original):
                        return Outcome("unknown", reason="original_habitat_unresolved")
                    self._pin_process(db, current, vars(current))
                    result = {"habitat": current.public(), "operation_state": "completed"}
                    if current.state == "stopped":
                        result.update(operation_state="failed", dispatched=True, reason="original_runtime_stopped")
                    self._record_result(db, key, result)
                    return Outcome("known", result)
        except (OSError, ValueError, sqlite3.Error, TypeError, KeyError):
            return Outcome("unknown", reason="original_habitat_unresolved")

    def _force_target(self, allocation):
        return (allocation.pid is not None and
                (allocation.io_error or isinstance(self.driver, LinuxQemuDriver)
                 and self.driver.matches_process(allocation)))

    def _call_stop(self, allocation, *, authorize, force):
        params = inspect.signature(self.driver.stop).parameters
        if "force" in params or any(param.kind is inspect.Parameter.VAR_KEYWORD for param in params.values()):
            return self.driver.stop(allocation, authorize=authorize, force=force)
        return self.driver.stop(allocation, authorize=authorize)

    @staticmethod
    def _stop_request(original):
        member = original["member_id"]
        for candidate in ({"member_id": member}, {"member_id": member, "force": True},
                          {"member_id": member, "force": False}):
            if digest(candidate) == original["request_hash"]:
                return candidate
        raise ValueError("Mismatched original stop request")

    def _stop(self, context, arguments, operation_id, key, *, stop_guard):
        member_id = arguments["member_id"]
        # A graceful timeout is not quit authority. Snapshot, restore and
        # HostPressure pass force=True explicitly when they hold that grant.
        force = arguments.get("force", False)
        row, instance = self._rows(member_id)
        if row is None or row["scope"] != context.scope:
            return Outcome("rejected", reason="habitat_not_started")
        with self._db(write=True) as db:
            if not self._unchanged(db, row):
                return Outcome("rejected", reason="concurrent_habitat_operation")
            pending = self._reserved_start(db, member_id)
            if pending:
                if stop_guard is not None and stop_guard(pending["operation_key"][:32]) is not True:
                    return Outcome("rejected", reason="stop_authority_expired")
                self._not_dispatched(db, pending, "start_cancelled")
                self._reserve(db, context, "stop", member_id, operation_id, key, arguments=arguments, phase="reserved")
                self._not_dispatched(db, {"operation_key": key, "member_id": member_id, "action": "stop"},
                                     "start_cancelled")
                return Outcome("unknown", reason="start_cancelled")
        if instance is None:
            return Outcome("rejected", reason="habitat_not_started")
        allocation = self._observe(self._object(row, instance))
        if stop_guard is not None and stop_guard(allocation.start_id) is not True:
            return Outcome("rejected", reason="stop_authority_expired")
        if allocation.io_error and not force:
            return Outcome("rejected", reason="io_error_requires_force_stop")
        with self._db(write=True) as db:
            if not self._unchanged(db, row):
                return Outcome("rejected", reason="concurrent_habitat_operation")
            if db.execute("SELECT 1 FROM operations WHERE start_id=? AND action='stop' AND phase='intent'",
                          (instance["start_id"],)).fetchone():
                return Outcome("rejected", reason="original_stop_unresolved")
            self._reserve(db, context, "stop", member_id, operation_id, key, instance["start_id"],
                          arguments=arguments)
            if allocation.state == "running" or (allocation.io_error and allocation.pid is not None):
                self._pin_process(db, allocation, vars(allocation))
        self.checkpoint("stop_intent")
        if allocation.state == "stopped":
            return self._settle(key, self.lookup(context, operation_id))
        if allocation.state != "running" and not (force and self._force_target(allocation)):
            return Outcome("unknown", reason="original_qemu_unconfirmed")
        try:
            def authorized():
                return (self._admitted(context, "stop", member_id, operation_id, arguments)
                        and (stop_guard is None or stop_guard(allocation.start_id) is True))

            stop_result = self._call_stop(allocation, authorize=authorized, force=force)
            self.checkpoint("stop_dispatched")
            if not force and isinstance(stop_result, dict) and stop_result.get("reason") == "graceful_stop_timed_out":
                current = self._observe(allocation)
                if current.state != "stopped":
                    if current.state == "running" or current.io_error:
                        return self._settle(key, Outcome("known", {
                            "action": "stop", "operation_state": "failed",
                            "reason": "graceful_stop_timed_out", "habitat": current.public(),
                        }))
                    return Outcome("unknown", reason="stop_outcome_unconfirmed")
            return self._settle(key, self.lookup(context, operation_id))
        except Exception:
            return Outcome("unknown", reason="stop_outcome_unconfirmed")

    def _resume(self, context, member_id, operation_id, key):
        """Resume an io-error paused habitat via QMP cont once host disk space is reclaimed."""
        row, instance = self._rows(member_id)
        if row is None or row["scope"] != context.scope or row["state"] != "starting" or instance is None:
            return Outcome("rejected", reason="habitat_not_started")
        if not callable(getattr(self.driver, "resume", None)):
            return Outcome("rejected", reason="resume_unsupported")
        try:
            allocation = self._observe(self._object(row, instance))
        except (OSError, ValueError):
            return Outcome("rejected", reason="habitat_directory_unavailable")
        if not allocation.io_error:
            return Outcome("rejected", reason="habitat_not_io_error")
        try:
            copy_space.check_resume_space(self.root, self.disk_floor)
        except copy_space.SpaceUnavailable as exc:
            return Outcome("rejected", exc.details or None, reason=exc.reason)
        with snapshots.disk_lock(allocation.runtime_dir) as locked:
            if not locked:
                return Outcome("rejected", reason="concurrent_habitat_operation")
            try:
                allocation = self._observe(self._object(row, instance))
            except (OSError, ValueError):
                return Outcome("rejected", reason="habitat_directory_unavailable")
            if not allocation.io_error:
                return Outcome("rejected", reason="habitat_not_io_error")
            try:
                copy_space.check_resume_space(self.root, self.disk_floor)
            except copy_space.SpaceUnavailable as exc:
                return Outcome("rejected", exc.details or None, reason=exc.reason)
            with self._db(write=True) as db:
                if not self._unchanged(db, row):
                    return Outcome("rejected", reason="concurrent_habitat_operation")
                if db.execute(
                    "SELECT 1 FROM operations WHERE start_id=? AND action IN ('stop','resume') AND phase='intent'",
                    (instance["start_id"],),
                ).fetchone():
                    return Outcome("rejected", reason="original_habitat_unresolved")
                if not self._admitted(context, "resume", member_id, operation_id):
                    return Outcome("rejected", reason="resume_authority_revoked")
                self._reserve(db, context, "resume", member_id, operation_id, key, instance["start_id"])
                if allocation.pid is not None:
                    self._pin_process(db, allocation, vars(allocation))
            self.checkpoint("resume_intent")
            try:
                def authorized():
                    return self._admitted(context, "resume", member_id, operation_id)

                resume_result = self.driver.resume(allocation, authorize=authorized)
                self.checkpoint("resume_dispatched")
                current = self._observe(allocation)
                if current.state == "running":
                    return self._settle(key, Outcome("known", {
                        "action": "resume", "operation_state": "completed", "habitat": current.public(),
                    }))
                if current.io_error or (isinstance(resume_result, dict) and resume_result.get("io_error")):
                    return self._settle(key, Outcome("known", {
                        "action": "resume", "operation_state": "failed",
                        "reason": "qemu_io_error", "habitat": current.public(),
                    }))
                return Outcome("unknown", reason="resume_outcome_unconfirmed")
            except ValueError as exc:
                if str(exc) == "habitat_not_io_error":
                    current = self._observe(allocation)
                    if current.state == "running":
                        return self._settle(key, Outcome("known", {
                            "action": "resume", "operation_state": "completed", "habitat": current.public(),
                        }))
                    return self._settle(key, Outcome("known", {
                        "action": "resume", "operation_state": "failed",
                        "reason": "habitat_not_io_error", "habitat": current.public(),
                    }))
                return Outcome("unknown", reason="resume_outcome_unconfirmed")
            except Exception:
                return Outcome("unknown", reason="resume_outcome_unconfirmed")

    @classmethod
    def _change_request(cls, original, result):
        """Validate an original runtime and request before projecting its receipt."""
        action, member = original["action"], original["member_id"]
        habitat = result["habitat"]
        if action == "configure":
            request = installation.arguments(original, habitat)
        elif action == "stop":
            request = cls._stop_request(original)
        else:
            request = {"member_id": member}
        if action in {"snapshot", "restore"} and ("confirmation" in result or "accept_disk_loss" in result):
            if result["accept_disk_loss"] is not True:
                raise ValueError("Missing disk loss decision")
            request.update(confirmation=result["confirmation"], accept_disk_loss=True)
            HabitatsAdapter.commands[action].validate(request)
        if (digest(request) != original["request_hash"] or habitat["member_id"] != member
                or original["phase"] != "not_dispatched" and habitat["scope"] != original["scope"]
                or action != "stop" and (result["action"] != action or habitat["start_id"] != original["start_id"])):
            raise ValueError("Mismatched original request")
        return request

    def reconcile_change(self, context, member_id, operation_id, action):
        """Return the verified original request with terminal evidence. Never dispatch."""
        if (action not in {"stop", "resume", "configure", "snapshot", "restore"} or context.principal == member_id
                or not self._allowed(context, "lookup", {}, operation_id)):
            return Outcome("rejected", reason="not_authorized")
        key = self._key(context, operation_id)
        with self._db() as db:
            original = db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone()
        if original is None:
            return Outcome("unknown", reason="operation_not_found")
        if (original["member_id"] != member_id or original["operation_id"] != operation_id
                or original["caller"] != context.principal or original["scope"] != context.scope
                or original["action"] != action):
            return Outcome("rejected", reason="operation_conflict")
        observed = self.lookup(context, operation_id)
        if observed.status != "known" or observed.result.get("operation_state") not in {"completed", "failed"}:
            return Outcome("unknown", reason="habitat_receipt_unconfirmed")
        try:
            request = self._change_request(original, observed.result)
        except (KeyError, ValueError, TypeError, IndexError):
            return Outcome("unknown", reason="habitat_receipt_unconfirmed")
        if action in {"stop", "resume"} and original["phase"] == "intent":
            with self._db(write=True) as db:
                if db.execute("SELECT * FROM operations WHERE operation_key=?", (key,)).fetchone() != original:
                    return Outcome("unknown", reason="habitat_receipt_unconfirmed")
                self._record_result(db, key, observed.result)
        return Outcome("known", {"request": request, "outcome": observed.result})

    def lookup(self, context, operation_id):
        if not self._allowed(context, "lookup", {}, operation_id):
            return Outcome("rejected", reason="not_authorized")
        with self._db() as db:
            operation = db.execute("SELECT * FROM operations WHERE operation_key=?",
                                   (self._key(context, operation_id),)).fetchone()
        if operation is None:
            return Outcome("unknown", reason="operation_not_found")
        if (operation["caller"] != context.principal or operation["scope"] != context.scope
                or operation["operation_id"] != operation_id):
            return Outcome("unknown", reason="habitat_receipt_unconfirmed")
        if operation["action"] in {"start", "stop", "resume"}:
            if operation["action"] in {"start", "resume"}:
                if operation["request_hash"] != digest({"member_id": operation["member_id"]}):
                    return Outcome("unknown", reason="habitat_receipt_unconfirmed")
            else:
                try:
                    self._stop_request(operation)
                except ValueError:
                    return Outcome("unknown", reason="habitat_receipt_unconfirmed")
            if operation["phase"] in {"reserved", "not_dispatched"}:
                if operation["start_id"] is not None:
                    return Outcome("unknown", reason="habitat_receipt_unconfirmed")
            elif operation["action"] == "start" and operation["start_id"] != operation["operation_key"][:32]:
                return Outcome("unknown", reason="habitat_receipt_unconfirmed")
        if operation["action"] == "release_ports":
            if not self.members.enrollment_closed(context, operation["member_id"]):
                return Outcome("rejected", reason="member_unavailable")
        elif self._member(context, operation["member_id"]) is None:
            return Outcome("rejected", reason="member_unavailable")
        if operation["phase"] == "reserved" and operation["action"] == "start" and operation["result"] is None:
            return Outcome("known", {"habitat": {"member_id": operation["member_id"], "state": "unknown"},
                                     "operation_state": "unknown"})
        if operation["result"] is not None:
            try:
                saved = json.loads(operation["result"])
                if (not isinstance(saved, dict) or operation["phase"] not in {"settled", "not_dispatched"}
                        or saved.get("operation_state") not in ("completed", "failed")
                        or saved.get("action", operation["action"]) != operation["action"]):
                    raise ValueError("Invalid result")
                subject = saved if operation["action"] == "release_ports" else saved.get("habitat")
                if not isinstance(subject, dict) or subject.get("member_id") != operation["member_id"]:
                    raise ValueError("Result belongs to a different allocation")
                if operation["phase"] == "not_dispatched":
                    if (operation["action"] not in {"start", "stop"} or saved.get("dispatched") is not False
                            or saved["operation_state"] != "failed"):
                        raise ValueError("Invalid non-dispatch receipt")
                elif operation["action"] in {"start", "stop", "resume"} and (
                        subject.get("start_id") != operation["start_id"] or subject.get("scope") != context.scope
                        or subject.get("vm_uuid") != str(UUID(operation["start_id"]))):
                    raise ValueError("Result belongs to a different runtime")
                elif operation["action"] in {"snapshot", "restore"}:
                    self._change_request(operation, saved)
            except (KeyError, ValueError, TypeError, RecursionError):
                return Outcome("unknown", reason="habitat_receipt_unconfirmed")
            return Outcome("known", saved)
        if operation["phase"] != "intent" or operation["action"] in {
                "migrate_ports", "release_ports", "migrate_deployment", "rollback_deployment"}:
            return Outcome("unknown", reason="habitat_receipt_unconfirmed")
        if operation["action"] == "configure":
            return Outcome("unknown", reason="configuration_unconfirmed")
        if operation["action"] in {"snapshot", "restore"}:
            return Outcome("unknown", reason="disk_operation_unconfirmed")
        row, instance = self._rows(operation["member_id"], operation["start_id"])
        if (row is None or row["scope"] != context.scope or row["profile"] is None
                or row["state"] in {"preparing", "retired"}):
            return Outcome("unknown", reason="original_allocation_unconfirmed")
        if operation["action"] != "allocate" and (
                instance is None or instance["start_id"] != operation["start_id"]):
            return Outcome("unknown", reason="original_habitat_unresolved")
        value = self._object(row, instance)
        if operation["action"] == "allocate":
            return Outcome("known", {"habitat": replace(value, state="ready").public(), "operation_state": "completed"})
        value = self._observe(value)
        finished = value.state == ("running" if operation["action"] in {"start", "resume"} else "stopped")
        payload = {"habitat": value.public(), "operation_state": "completed" if finished else "unknown"}
        if operation["action"] == "resume":
            payload["action"] = "resume"
        return Outcome("known", payload)

    def purge_member(self, context, member_id):
        """Stop, release ports, retire allocation, and delete disks for a departed human's member."""
        import shutil
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            raise ValueError("A stable member identifier is required")
        if context.principal == member_id or not self._allowed(context, "stop", {"member_id": member_id}, None):
            return Outcome("rejected", reason="not_authorized")
        uncertain = Outcome("unknown", {"member_id": member_id, "stop_status": "stop_unconfirmed"},
                            reason="original_habitat_unresolved")
        directory = self.root / member_id
        row, instance = self._rows(member_id)
        if row is not None and row["scope"] != context.scope:
            return Outcome("rejected", reason="not_authorized")
        if row is None:
            if not self._release_confirmed(context, member_id, None):
                return uncertain
            return Outcome("known", {"member_id": member_id, "purged": True,
                                     "stop_status": "not_allocated", "disk_purged": False})
        if row["state"] not in {"preparing", "retired"} and not os.path.lexists(directory):
            return uncertain

        def authorized():
            return (self._allowed(context, "stop", {"member_id": member_id}, None)
                    and self.members.enrollment_closed(context, member_id))

        try:
            stop_status = "retired" if row["state"] == "retired" else "never_started"
            if row["state"] != "retired":
                if instance is not None:
                    with snapshots.disk_lock(_private(directory)) as locked:
                        if not locked or not authorized():
                            return uncertain
                        current = self._observe(self._object(row, instance))
                        if current.state == "running" or current.state == "unknown" and self._force_target(current):
                            # A lost launch reply may leave QMP as the last
                            # live witness. Pin it before sending quit.
                            with self._db(write=True) as db:
                                if not self._unchanged(db, row) or self._reserved_start(db, member_id):
                                    return uncertain
                                self._pin_process(db, current, vars(current))
                            self._call_stop(current, authorize=authorized, force=True)
                        elif current.state != "stopped":
                            return uncertain
                        stop_status = "stopped"
                if not authorized():
                    return uncertain
                # Use the ordinary offline release transaction and its
                # durable receipt even if deletion is interrupted.
                arguments = {"member_id": member_id,
                             "expected_first": json.loads(row["profile"])["host_port_start"]}
                operation_id = digest(["purge_member", member_id, row["active_start"]])[:32]
                release = self.execute(context, "release_ports", arguments, operation_id)
                if release.status != "known":
                    return uncertain
            existed = os.path.lexists(directory)
            lock = snapshots.disk_lock(_private(directory)) if existed else nullcontext(True)
            with lock as locked:
                with self._db() as db:
                    retired = db.execute("SELECT * FROM allocations WHERE member_id=?", (member_id,)).fetchone()
                    if (not locked or not retired or retired["scope"] != context.scope
                            or retired["active_start"] != row["active_start"]
                            or not self._retired(db, retired) or not authorized()):
                        return uncertain
                if existed:
                    shutil.rmtree(_private(directory))
                snapshots._sync_directory(self.root)
                with self._db(write=True) as db:
                    if not self._unchanged(db, retired) or os.path.lexists(directory):
                        return uncertain
                    db.execute("CREATE TABLE IF NOT EXISTS disk_purges (member_id TEXT PRIMARY KEY, "
                               "configuration TEXT NOT NULL)")
                    db.execute("INSERT OR IGNORE INTO disk_purges VALUES (?,?)",
                               (member_id, retired["configuration"]))
        except Exception:
            return uncertain
        return Outcome("known", {"member_id": member_id, "purged": True,
                                 "stop_status": stop_status, "disk_purged": existed})
