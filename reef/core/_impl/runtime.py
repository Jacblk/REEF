"""Compose existing identities, model access, durable brains and assigned QEMU."""

import hashlib
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from uuid import uuid4

from reef._foundation import canonical, digest, safe_directory
from reef.brains import BrainConnection, BrainManager, BrainsAdapter, ProtocolRegistry, ReefAgentBackend
from reef.capabilities import Context, Session
from reef.habitats import HabitatsAdapter, QemuManager
from reef.members import MemberRegistry, MembersAdapter
from .guest import GuestChannel, GuestWorkspaceAdapter, build_guest_image
from .model_access import CoreModelAccess


FORMAT = "reef-core-v1"


def linux_identity():
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise PermissionError("Core requires a non-root Linux operator")
    return "uid:" + str(os.getuid()), Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def _profile(root):
    safe_directory(root)
    path = root / "core.json"
    if path.is_symlink() or path.resolve() != path or path.stat().st_size > 65536:
        raise ValueError("Invalid core profile")
    if os.name == "posix":
        for item in (root, path):
            if item.stat().st_uid != os.geteuid() or item.stat().st_mode & 0o077:
                raise PermissionError("Core state must be private to its operator")
    return json.loads(path.read_text(encoding="ascii"))


@contextmanager
def _configuration_lock(root):
    path = root / "configuration.lock"
    if path.is_symlink() or path.exists() and path.stat().st_nlink != 1:
        raise PermissionError("Invalid core configuration lock")
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


class Core:
    """Trusted operator facade. No instance or operator Session enters a guest.

    Factories and identity overrides are trusted embedding/test dependencies,
    never member-controlled input. Each model step and tool dispatch checks the
    current profile and registered member; QEMU is allocated only by the core.
    """

    @classmethod
    def provision(cls, root, *, kernel, model, max_members=8, memory_mb=512,
                  vcpus=1, disk_mb=128, timeout_seconds=90, max_elapsed_seconds=600,
                  max_model_steps=16, max_tool_calls=32, max_total_tokens=32768,
                  principal=None, oauth_profile=None):
        if principal is None:
            principal, _ = linux_identity()
        Context(principal, "core-provision", str(uuid4()))
        if (type(model) is not str or re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", model) is None
                or type(max_members) is not int or not 1 <= max_members <= 128):
            raise ValueError("Invalid core model or member limit")
        for value, low, high in ((memory_mb, 128, 16384), (vcpus, 1, 16), (disk_mb, 32, 1048576),
                (max_model_steps, 1, 1000), (max_tool_calls, 1, 10000), (max_total_tokens, 1, 10000000)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Invalid core resource budget")
        for value, maximum in ((timeout_seconds, 120), (max_elapsed_seconds, 3600)):
            if type(value) not in (float, int) or not math.isfinite(value) or not .1 <= value <= maximum:
                raise ValueError("Invalid core time budget")
        kernel = Path(kernel).absolute()
        if not kernel.is_file() or kernel.resolve() != kernel:
            raise ValueError("A canonical trusted Linux kernel is required")
        root = Path(root).absolute()
        safe_directory(root.parent)
        oauth_root = safe_directory(oauth_profile) if oauth_profile is not None else root / "oauth"
        if oauth_profile is not None and os.name == "posix":
            if oauth_root.stat().st_uid != os.geteuid() or oauth_root.stat().st_mode & 0o077:
                raise PermissionError("Reused OAuth must belong to the private core account")
        root.mkdir(mode=0o700)
        profile = {"format": FORMAT, "principal": principal, "enabled": True,
            "profile_id": uuid4().hex, "kernel": str(kernel), "model": model,
            "oauth_profile": str(oauth_root),
            "max_members": max_members, "memory_mb": memory_mb, "vcpus": vcpus, "disk_mb": disk_mb,
            "budgets": {"timeout_seconds": timeout_seconds, "max_elapsed_seconds": max_elapsed_seconds,
                "max_model_steps": max_model_steps, "max_tool_calls": max_tool_calls,
                "max_total_tokens": max_total_tokens}}
        MemberRegistry.provision(root / "members", max_members=max_members, max_active=max_members,
                                 capacity_bytes=max_members * 1048576, max_retention_seconds=2678400)
        BrainManager.provision(root / "brains")
        ReefAgentBackend.provision(root / "harness")
        QemuManager.provision(root / "h")
        (root / "images").mkdir(mode=0o700)
        with (root / "core.json").open("x", encoding="ascii", newline="\n") as stream:
            os.chmod(stream.name, 0o600)
            stream.write(canonical(profile) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return root

    def __init__(self, root, *, principal=None, host_boot=None,
                 model_access_factory=CoreModelAccess, habitat_factory=QemuManager,
                 image_builder=build_guest_image, channel_factory=GuestChannel,
                 api_model_access_factory=None):
        if principal is None or host_boot is None:
            actual_principal, actual_boot = linux_identity()
            principal = principal or actual_principal
            host_boot = host_boot or actual_boot
        self.root = safe_directory(root)
        self.profile = _profile(self.root)
        if (self.profile.get("format") != FORMAT or self.profile.get("enabled") is not True
                or self.profile.get("principal") != principal):
            raise PermissionError("Core operator or profile unavailable")
        self._principal, self._image_builder, self._channel_factory = principal, image_builder, channel_factory
        if api_model_access_factory is None:
            from .api_keys import CoreApiKeyAccess
            api_model_access_factory = CoreApiKeyAccess
        self._api_model_access_factory = api_model_access_factory
        self.members = MemberRegistry(self.root / "members", authorize=self._operator_authority)
        self.context = Context(principal, "members:" + self.members.config["registry_id"], host_boot)
        self.models = model_access_factory(self.profile.get("oauth_profile", self.root / "oauth"),
            members=self.members, context=self.context,
            models=(self.profile["model"],), timeout_seconds=self.profile["budgets"]["timeout_seconds"])
        self.habitats = habitat_factory(self.root / "h", members=self.members, authorize=self._operator_authority,
            kernel=self.profile["kernel"], initrd=self._image, memory_mb=self.profile["memory_mb"],
            vcpus=self.profile["vcpus"], disk_mb=self.profile["disk_mb"], max_habitats=self.profile["max_members"])
        self._operator = Session(self.context, [MembersAdapter(self.context, self.members),
            HabitatsAdapter(self.context, self.habitats)], authorize=self._operator_authority)

    def _current(self):
        if _profile(self.root) != self.profile:
            raise PermissionError("Core delegation changed")

    def _operator_authority(self, context, capability, action, arguments, operation_id):
        self._current()
        return context == self.context and (
            capability == "members" and action in {"create", "read", "lookup", "expand_capacity", "capacity"}
            or capability == "habitats" and action in {"allocate", "start", "read", "stop", "lookup"})

    def _save_profile(self, updated):
        """Caller holds the configuration lock; never overwrite another edit."""
        self._current()
        encoded = (canonical(updated) + "\n").encode("ascii")
        if len(encoded) > 65536:
            raise ValueError("Core configuration exceeds its budget")
        temporary = self.root / (".configuration-" + uuid4().hex)
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.root / "core.json")
            if os.name == "posix":
                descriptor = os.open(self.root, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            self.profile = json.loads(encoded)
        finally:
            temporary.unlink(missing_ok=True)

    def expand_capacity(self, max_members, operation_id):
        """Increase the existing registry and QEMU quota without replacing state."""
        if type(max_members) is not int or not 1 <= max_members <= 128:
            raise ValueError("Invalid core capacity")
        with _configuration_lock(self.root):
            self._current()
            observed = self.members.inspect_capacity(self.context)
            if observed.status != "known":
                return {"status": observed.status, "reason": observed.reason, "result": observed.result}
            outcome = self.members.expand_capacity(self.context, max_members=max_members,
                capacity_bytes=max_members * 1048576, max_active=max_members, operation_id=operation_id)
            if outcome.status == "known":
                current = self.members.inspect_capacity(self.context)
                if current.status != "known":
                    return {"status": "unknown", "reason": "capacity_reconciliation_required", "result": None}
                updated = {**self.profile, "max_members": max(self.profile["max_members"],
                    current.result["capacity"]["max_members"])}
                self._save_profile(updated)
                self.habitats.max_habitats = updated["max_members"]
            return {"status": outcome.status, "reason": outcome.reason, "result": outcome.result}

    def register_deepseek(self, connection_id="deepseek-flash", *, reasoning_effort="max"):
        """Register the official API route without reading or requiring a key."""
        if (type(connection_id) is not str or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", connection_id) is None
                or connection_id == "reef-core" or reasoning_effort not in {"none", "low", "high", "max"}):
            raise ValueError("Invalid core provider configuration")
        configured = {"provider": "DeepSeek", "auth_method": "api_credentials", "model": "deepseek-flash",
            "endpoint": "https://api.deepseek.com/responses", "reasoning_effort": reasoning_effort}
        with _configuration_lock(self.root):
            self._current()
            connections = dict(self.profile.get("connections", {}))
            if connection_id in connections and connections[connection_id] != configured:
                raise PermissionError("An existing provider configuration cannot be replaced")
            connections[connection_id] = configured
            self._save_profile({**self.profile, "connections": connections})
        return {"connection_id": connection_id, **configured}

    def connection(self, connection_id="reef-core"):
        self._current()
        if connection_id == "reef-core":
            return {"connection_id": connection_id, "provider": "OpenAI", "auth_method": "oauth",
                    "model": self.profile["model"], "endpoint": ""}
        configured = self.profile.get("connections", {}).get(connection_id)
        if (not isinstance(configured, dict) or configured.get("provider") != "DeepSeek"
                or configured.get("auth_method") != "api_credentials" or configured.get("model") != "deepseek-flash"
                or configured.get("endpoint") != "https://api.deepseek.com/responses"
                or configured.get("reasoning_effort") not in {"none", "low", "high", "max"}
                or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", connection_id) is None):
            raise PermissionError("Registered model connection unavailable")
        return {"connection_id": connection_id, **configured}

    def model_access(self, connection_id="reef-core"):
        configured = self.connection(connection_id)
        if connection_id == "reef-core":
            return self.models
        return self._api_model_access_factory(self.root / "credentials" / connection_id,
            members=self.members, context=self.context, models=(configured["model"],),
            timeout_seconds=self.profile["budgets"]["timeout_seconds"],
            reasoning_effort=configured["reasoning_effort"])

    def _creation_connection(self, member_id):
        # Resolve through the original registry receipt, so a crash after
        # registration cannot temporarily route a new API-key member to OAuth.
        for operation_id, intent in self.profile.get("creation_intents", {}).items():
            observed = self.members.lookup(self.context, operation_id)
            if (observed.status == "known"
                    and observed.result.get("member", {}).get("member_id") == member_id):
                return intent["connection_id"]
        return None

    def _member_connection(self, member_id):
        intended = self._creation_connection(member_id)
        assigned = self.profile.get("member_connections", {}).get(member_id)
        if assigned is not None and intended is not None and assigned != intended:
            raise PermissionError("Member connection differs from its original creation")
        return assigned or intended or "reef-core"

    def bind_model(self, member_id, connection_id):
        """Assign a connection only before this member's first brain binding."""
        with _configuration_lock(self.root):
            configured = self.connection(connection_id)
            if not self._member_available(member_id):
                raise PermissionError("Registered member unavailable")
            intended = self._creation_connection(member_id)
            if intended is not None and intended != connection_id:
                raise PermissionError("Original member creation selected another connection")
            routes = dict(self.profile.get("member_connections", {}))
            if member_id in routes:
                if routes[member_id] != connection_id:
                    raise PermissionError("Member model assignment is immutable")
                return {"member_id": member_id, **configured}
            observed = self.brain(member_id, "read")
            if observed["status"] != "known" or observed["result"]["brain"]["state"] != "unbound":
                if (intended == connection_id and observed["status"] == "known"
                        and observed["result"]["brain"].get("connection", {}).get("connection_id") == connection_id):
                    return {"member_id": member_id, **configured}
                raise PermissionError("An existing brain cannot change model assignment")
            routes[member_id] = connection_id
            self._save_profile({**self.profile, "member_connections": routes})
        return {"member_id": member_id, **configured}

    def create_member(self, name, note, operation_id, *, connection_id="reef-core"):
        arguments = {"name": name, "initial_note": note, "storage_bytes": 1048576, "retention_seconds": 2678400}
        MembersAdapter.commands["create"].validate(arguments)
        if type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None:
            raise ValueError("An original creation operation ID is required")
        requested = {"connection_id": connection_id, "arguments_hash": digest(arguments)}
        with _configuration_lock(self.root):
            self.connection(connection_id)
            intents = dict(self.profile.get("creation_intents", {}))
            original = self.members.lookup(self.context, operation_id)
            known_member = (original.result or {}).get("member", {}) if original.status == "known" else {}
            prior_route = self._member_connection(known_member["member_id"]) if known_member else None
            if (operation_id in intents and intents[operation_id] != requested
                    or known_member and prior_route != connection_id):
                return {"status": "rejected", "reason": "operation_conflict", "operation": None, "result": None}
            if operation_id not in intents and not known_member:
                intents[operation_id] = requested
                # The provider selection belongs to the original registry
                # operation, including a crash before registration or binding.
                self._save_profile({**self.profile, "creation_intents": intents})
        created = self.execute("members", "create", arguments, operation_id)
        if created["status"] == "known":
            member_id = created["result"]["member"]["member_id"]
            if known_member and member_id not in self.profile.get("member_connections", {}):
                observed = self.brain(member_id, "read")
                if (observed["status"] == "known" and observed["result"]["brain"]["state"] != "unbound"
                        and observed["result"]["brain"].get("connection", {}).get("connection_id") == connection_id):
                    created["result"]["model_connection"] = {"member_id": member_id, **self.connection(connection_id)}
                    return created
            created["result"]["model_connection"] = self.bind_model(member_id, connection_id)
        return created

    def _member_available(self, member_id):
        self._current()
        observed = self.members.execute(self.context, "read", {"member_id": member_id}, None)
        if observed.status != "known":
            return False
        member = observed.result["member"]
        return member["identity_state"] == "registered" and time.time_ns() < member["retention_until_ns"]

    def _image(self, context, member_id):
        if context != self.context or not self._member_available(member_id):
            raise PermissionError("Member image binding unavailable")
        # A failed allocation must retain its original journal identity. The
        # habitat manager never invokes this factory twice for an uncertain op.
        return self._image_builder(self.root / "images" / (member_id + ".cpio"),
                                   principal=member_id, scope=context.scope)

    def execute(self, capability, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return self._operator.execute(capability, command)

    def lookup(self, reference):
        return self._operator.lookup(reference)

    def workspace(self, member_id, *, discover=True):
        """Bind all file/process tools to the verified, assigned guest only."""
        if not self._member_available(member_id):
            raise PermissionError("Member unavailable")
        allocation = self.habitats.allocation(self.context, member_id)
        if allocation.state != "running":
            raise PermissionError("Member habitat is not running")
        channel = self._channel_factory(allocation.control_path, principal=member_id, scope=self.context.scope,
            peer_pid=allocation.pid, verify=lambda: self.habitats.verify(allocation))
        bound = channel.hello()
        if bound.principal != member_id or bound.scope != self.context.scope:
            raise PermissionError("Assigned guest identity differs")

        def authorize(ctx, capability, action, arguments, operation_id):
            return (ctx == bound and self._member_available(member_id)
                and (capability == "tools" and action in {"discover", "connect", "lookup"}
                     or capability == "workspace" and action in {"list", "read", "write", "run", "lookup"}))

        def available():
            self._current()
            return [GuestWorkspaceAdapter(bound, channel)]

        return Session(bound, [] if discover else available(), authorize=authorize,
                       discover=available if discover else None)

    def brain(self, member_id, action, *, operation_id=None, objective=None, cursor=0, wait_seconds=660):
        """Run/read one member through the existing durable BrainManager.

        Reads do not boot a guest or call a model. Mutations retain caller-supplied
        operation IDs. A CLI wait timeout interrupts, then reports settled state.
        """
        if not self._member_available(member_id):
            raise PermissionError("Member unavailable")
        if (action not in {"run", "read", "events", "resume", "interrupt"}
                or type(wait_seconds) not in (float, int) or not math.isfinite(wait_seconds)
                or not .1 <= wait_seconds <= 3600):
            raise ValueError("Invalid core brain request")
        if action in {"run", "resume", "interrupt"} and (
                type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None):
            raise ValueError("An original operation ID is required")
        if action == "run":
            BrainsAdapter.commands["submit"].validate({"member_id": member_id, "generation": 1,
                                                       "prompt": objective})

        def authority(ctx, capability, action, arguments, op):
            self._current()
            return (ctx == self.context and capability == "brains"
                and (arguments is None or action == "lookup" or arguments.get("member_id") == member_id))

        def model_authority(ctx, capability, action, arguments, op):
            return (ctx.principal == member_id and ctx.scope == self.context.scope
                and capability == "brains" and action == "model_request" and self._member_available(member_id))

        def sessions(call):
            if call.member_id != member_id or call.context != self.context:
                raise PermissionError("Member execution binding differs")
            return self.workspace(member_id)

        connection_id = self._member_connection(member_id)
        configured = self.connection(connection_id)
        backend = ReefAgentBackend(self.root / "harness",
            model=self.model_access(connection_id).for_member(member_id, model_authority), sessions=sessions)
        protocols = ProtocolRegistry()
        protocols.register("reef_agent", "1", "reef_loop", backend)
        connection = BrainConnection(connection_id, 1, configured["provider"], configured["auth_method"], "core-owned",
            "reef_agent", "1", "reef_loop", "remote", model=configured["model"], endpoint=configured["endpoint"],
            options=self.profile["budgets"], capabilities=("interrupt", "resume", "usage"))
        manager = BrainManager(self.root / "brains", members=self.members, connections=[connection],
                               protocols=protocols, authorize=authority)
        session = Session(self.context, [BrainsAdapter(self.context, manager)], authorize=authority)
        timed_out = []

        def command(name, arguments, op=None):
            value = {"version": 1, "action": name, "arguments": {"member_id": member_id, **arguments}}
            if op is not None:
                value["operation_id"] = op
            return value

        def interrupt():
            return session.execute("brains", command("interrupt", {"generation": 1}, uuid4().hex))

        def wait(value):
            observed = session.execute("brains", value)
            deadline = time.monotonic() + wait_seconds
            while (observed.get("result") or {}).get("operation_state") in {"queued", "running"}:
                if time.monotonic() >= deadline:
                    interrupt()
                    timed_out.append(observed)
                    break
                time.sleep(.03)
                observed = session.lookup(observed["operation"])
            return observed

        try:
            if action == "read":
                return session.execute("brains", command("read", {}))
            if action == "events":
                return session.execute("brains", command("events", {"generation": 1, "cursor": cursor, "limit": 32}))
            if action in {"resume", "interrupt"}:
                return wait(command(action, {"generation": 1}, operation_id))
            observed = session.execute("brains", command("read", {}))
            if observed["status"] != "known":
                return observed
            brain = observed["result"]["brain"]
            stable = lambda name: hashlib.sha256((self.profile["profile_id"] + member_id + name).encode()).hexdigest()[:32]
            if brain["state"] == "unbound":
                # Binding is a local synchronous transaction. Serialize only
                # admission with route assignment, never provider or guest I/O.
                with _configuration_lock(self.root):
                    self._current()
                    if self._member_connection(member_id) != connection_id:
                        raise PermissionError("Member model assignment changed before binding")
                    observed = session.execute("brains", command("bind", {"connection_id": connection_id,
                        "revision": 1, "expected_generation": 0}, stable("bind")))
                if observed["status"] != "known":
                    return observed
                brain = observed["result"]["brain"]
            if brain["session_id"] is None:
                observed = wait(command("open", {"generation": 1}, stable("open")))
                if (observed.get("result") or {}).get("operation_state") != "ready":
                    return observed
            return wait(command("submit", {"generation": 1, "prompt": objective}, operation_id))
        except KeyboardInterrupt:
            interrupt()
            raise
        finally:
            manager.close()
            for observed in timed_out:
                latest = session.lookup(observed["operation"])
                observed.clear()
                observed.update(latest)
