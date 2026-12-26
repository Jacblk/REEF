"""Compose existing identities, model access, durable brains and assigned QEMU."""

import hashlib
from contextlib import contextmanager, ExitStack, nullcontext
from dataclasses import asdict
import errno
import inspect
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
import warnings
from uuid import uuid4

from reef._foundation import allocated_storage, canonical, digest, safe_directory, status_lock
from reef._state_storage import LOSS, failure_state
from reef.brains import (BrainConnection, BrainManager, BrainsAdapter,
                        InputBudgetPolicy, ModelRequestPolicy, ProtocolRegistry, ReefAgentBackend,
                        opt_in_member_stores)
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES, ModelStepError, valid_model_name
from reef.capabilities import Context, Session
from reef.capabilities.contracts import Outcome, json_copy
from reef.habitats import HabitatsAdapter, QemuManager
from reef.members import MemberRegistry, MembersAdapter
from reef.memories import MemoryStore, RevisionKeys, MemoriesAdapter, SyntheticMemoryProfile, OrdinaryMemoryProfile
from .api_providers import (API_KEY_PROVIDERS, ApiKeyRegistrationError, ConnectionConflict,
                           build_adapter_factory, catalog_supported, validate_api_route,
                           configure_effort, default_output_tokens, effective_effort, effort_choices,
                           find_provider, find_service, loopback_endpoint,
                           preset_catalog, protocol_for, validate_catalog)
from . import context_policies, domain_receipts, state_loss
from .humans import HumanRegistry
from .access import ManagedAccounts
from .profile_store import (FORMAT, LEGACY, POLICIES, ProfileStore, validate_routes, validate_connections,
                            _private_file, _private_root, _publish)
from .guest import GuestChannel, GuestWorkspaceAdapter
from .member_habitat import MemberHabitatAdapter, disk_request_allowed
from .member_birth import (
    MemberBirthAdapter,
    excluded_member_birth_reason,
    member_birth_operation,
    member_birth_settings,
    note_fields_valid,
    public_model_options,
    resolve_hardware,
    snapshot_requester_binding,
)
from .model_bindings import UNSET as _MEMBER_BIRTH_EFFORT_UNSET
from .model_access import CoreModelAccess
from .memory_context import SyntheticMemoryContext
from .ownership import ExecutionOwnership, OwnedSession, owned_command, owned_mutation
from .accounts import AccountStore, account_directory, identifier, reply as account_reply
from .copilot import CopilotAccess, configured_python
from .client_profiles import ClientProfile
from .coding_cli import CodingAccess, accepts_model, configured_clients
from .codex_subscriptions import CodexSubscriptions
from .routes import (CODING_PROVIDERS, COPILOT, SUBSCRIPTION_PROVIDERS, api_key_route, direct_route,
                     matches_subscription, subscription_route)
from .model_bindings import (ModelBindingError, UNSET as _EFFORT_UNSET, ensure_derived_connection,
                             member_model_options as _member_model_options,
                             prepare_derived_connection,
                             snapshot_member_model_binding as _snapshot_member_model_binding)


WAKE_WAIT_REASONS = frozenset({
    "local_capacity_busy", "account_busy", "worker_supply", "host_cpu_capacity", "host_memory_capacity",
})
WAKE_STANCE = (
    "This is your own wake. You are not an assistant, and no command has been assigned. "
    "Resting remains valid. Prior context you wrote is labeled Self. "
    "Incoming triggers from others are labeled Other."
)
_HABITAT_OFFLINE = {"configure", "snapshot", "restore", "migrate_ports", "migrate_deployment", "rollback_deployment"}
_HABITAT_ADMISSIONS = _HABITAT_OFFLINE | {"allocate", "start", "resume"}
_HABITAT_MUTATIONS = _HABITAT_ADMISSIONS | {"stop", "release_ports"}
_BIRTH_BYTES = 1048576
_CONNECTION_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
_VALID_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max"})


class ModelNotConfigured(Exception):
    """No saved model connection can serve this request.

    The reason is stable for operators and clients. Nothing in this failure
    selects or invents a model name.
    """

    reason = "model_not_configured"

    def __init__(self):
        super().__init__(self.reason)


def _supported_keywords(callback, options):
    """Adapt optional arguments without ever calling a provider twice."""
    try:
        params = inspect.signature(callback).parameters
    except (TypeError, ValueError):
        return {}
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return options
    return {key: value for key, value in options.items()
            if key in params and params[key].kind != inspect.Parameter.POSITIONAL_ONLY}


def _ordinary_intent(profile, scope):
    return {**profile, "ordinary_memory_pending": True,
            "ordinary_memory_binding": digest([profile["profile_id"], profile["principal"], scope,
                                               profile["ordinary_memory"]])}


def _linux_principal():
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise PermissionError("Core requires a non-root Linux operator")
    return "uid:" + str(os.getuid())


def linux_identity():
    return _linux_principal(), Path("/proc/sys/kernel/random/boot_id").read_text().strip()


@contextmanager
def _configuration_lock(root, *, shared=False):
    """Habitat operations pin defaults as readers. Profile changes remain exclusive."""
    path = _private_root(root) / "configuration.lock"
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        _private_file(path.lstat())
        descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        _private_file(info)
        if not os.path.samestat(info, path.lstat()):
            raise PermissionError("Core configuration lock changed")
        if os.name == "nt":
            import msvcrt
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                msvcrt.locking(descriptor, msvcrt.LK_NBRLCK if shared else msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if shared and exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise BlockingIOError("Configuration busy") from exc
                raise
        else:
            import fcntl
            mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(descriptor, mode | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


@contextmanager
def _habitat_guard(root):
    # Only acquisition failure proves that no effect was dispatched. A busy
    # resource reported by the command itself may follow a committed change.
    with ExitStack() as locks:
        try:
            locks.enter_context(_configuration_lock(root, shared=True))
        except BlockingIOError:
            yield False
        else:
            yield True


def _opt_in_store_bytes(path):
    """Size of one existing opt-in store. Absence and a redirected root count as zero."""
    if path.is_symlink() or not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    if not path.is_dir():
        return 0
    return sum(child.stat().st_size for child in path.rglob("*")
               if not child.is_symlink() and child.is_file())


def _checked_connection(connection_id, configured, providers, *, admin):
    allow_env = configured.get("allow_env", False)
    if type(allow_env) is not bool:
        raise PermissionError("Registered model connection unavailable")
    if "credential_ref" in configured:
        ref = configured["credential_ref"]
        if (type(ref) is not str or _CONNECTION_ID.fullmatch(ref) is None or ref == connection_id
                or "legacy_builtin" in configured):
            raise PermissionError("Registered model connection unavailable")
    if direct_route(configured):
        try:
            validate_api_route(configured, providers)
        except ApiKeyRegistrationError:
            raise PermissionError("Registered model connection unavailable") from None
        if not admin and (allow_env or configured["auth_method"] == "none" or loopback_endpoint(configured["endpoint"])):
            raise PermissionError("Registered model connection unavailable")
        return {"connection_id": connection_id, **configured}
    openai = (configured.get("provider") == "OpenAI" and subscription_route(configured)
        and configured.get("endpoint") == "" and type(configured.get("model")) is str
        and valid_model_name(configured["model"])
        and (configured.get("reasoning_effort") in _VALID_EFFORTS or (
            connection_id == "reef-core" and configured.get("legacy_builtin") is True
            and "reasoning_effort" not in configured))
        and not allow_env)
    copilot = (configured.get("provider") == COPILOT and subscription_route(configured)
        and configured.get("endpoint") == "" and valid_model_name(configured.get("model"))
        and not allow_env and not {"reasoning_effort", "protocol"}.intersection(configured))
    coding = (configured.get("provider") in CODING_PROVIDERS and subscription_route(configured)
        and set(configured) - {"owner_human_id", "credential_ref"} == {"provider", "auth_method", "model", "endpoint"}
        and configured["endpoint"] == "" and accepts_model(configured["provider"], configured["model"]))
    if not (openai or copilot or coding) or "protocol" in configured:
        raise PermissionError("Registered model connection unavailable")
    return {"connection_id": connection_id, **configured}


class Core:
    """Trusted operator facade. No instance or operator Session enters a guest.

    Factories and identity overrides are trusted embedding/test dependencies,
    never member-controlled input. Each model step and tool dispatch checks the
    current profile and registered member; QEMU is allocated only by the core.
    """

    @classmethod
    def provision(cls, root, *, image, max_members=None, memory_mb=1024,
                  vcpus=1, disk_mb=20480, timeout_seconds=90, max_elapsed_seconds=None,
                  max_model_steps=None, max_tool_calls=None,
                  principal=None, memory_profile=None):
        if memory_profile is not None and type(memory_profile) is not SyntheticMemoryProfile:
            raise ValueError("An explicit finite synthetic memory profile is required")
        if principal is None:
            principal, _ = linux_identity()
        Context(principal, "core-provision", str(uuid4()))
        if max_members is not None and (type(max_members) is not int or max_members < 1):
            raise ValueError("Invalid core member limit")
        for value, low, high in ((memory_mb, 128, 16384), (vcpus, 1, 16), (disk_mb, 32, 1048576)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Invalid core resource budget")
        if max_tool_calls is not None:
            if type(max_tool_calls) is not int or max_tool_calls < 1:
                raise ValueError("Invalid legacy tool count")
            warnings.warn("Core no longer limits tool calls. Omit max_tool_calls.", FutureWarning, stacklevel=2)
        if max_model_steps is not None and (type(max_model_steps) is not int or not 1 <= max_model_steps <= 1000):
            raise ValueError("Invalid model-step budget")
        for value, maximum in ((timeout_seconds, 120), *(() if max_elapsed_seconds is None else ((max_elapsed_seconds, 3600),))):
            if type(value) not in (float, int) or not math.isfinite(value) or not .1 <= value <= maximum:
                raise ValueError("Invalid core time budget")
        image, image_sha256 = QemuManager.pin_image(image, disk_mb)
        root = Path(root).absolute()
        safe_directory(root.parent)
        root.mkdir(mode=0o700)
        profile = {"format": LEGACY, "principal": principal, "enabled": True,
            "profile_id": uuid4().hex, "image": str(image), "image_sha256": image_sha256,
            "max_members": max_members, "memory_slots": min(8, max_members or 8),
            "memory_mb": memory_mb, "vcpus": vcpus, "disk_mb": disk_mb,
            "budgets": {"timeout_seconds": timeout_seconds, "max_elapsed_seconds": max_elapsed_seconds,
                "max_model_steps": max_model_steps, "max_tool_calls": None}}
        MemberRegistry.provision(root / "members", max_members=max_members, max_active=max_members,
                                 capacity_bytes=None, max_retention_seconds=None, managed=True)
        member_profile = MemberRegistry(root / "members", authorize=lambda *args: False).config
        if memory_profile is None:
            from .ordinary_memory import derive_ordinary_memory_profile
            memory_profile = derive_ordinary_memory_profile(root, profile["memory_slots"])
            profile["ordinary_memory"] = {"version": 1, **asdict(memory_profile)}
        else:
            profile["synthetic_memory"] = {"version": 1, **asdict(memory_profile)}
        scope = "members:" + member_profile["registry_id"]
        if type(memory_profile) is SyntheticMemoryProfile:
            MemoryStore.provision(root / "memories", profile=memory_profile, scope=scope)
        BrainManager.provision(root / "brains")
        ReefAgentBackend.provision(root / "harness")
        QemuManager.provision(root / "h")
        with _configuration_lock(root):
            initial = _ordinary_intent(profile, scope) if "ordinary_memory" in profile else profile
            _publish(root, initial, None)
            if "ordinary_memory" in profile:
                MemoryStore.provision(root / "memories", profile=memory_profile, scope=scope)
                ProfileStore(root).save(initial, profile, validate_routes)
        return root

    def __init__(self, root, *, principal=None, host_boot=None,
                 model_access_factory=CoreModelAccess, habitat_factory=QemuManager,
                 channel_factory=GuestChannel,
                 api_model_access_factory=None, memory_disclosure=None, decision_model=None,
                 decision_clock=None, api_key_providers=None, birth_reminder_sender=None, dispatch_control=None):
        self._dispatch_control = dispatch_control
        if decision_model is not None and not callable(getattr(decision_model, "evaluate", None)):
            raise ValueError("A trusted decision model adapter is required")
        if decision_clock is not None and not callable(decision_clock):
            raise ValueError("A decision clock is required")
        if birth_reminder_sender is not None and not callable(birth_reminder_sender):
            raise ValueError("A birth reminder sender must be callable")
        self._decision_clock = time.time_ns if decision_clock is None else decision_clock
        self._api_key_providers = validate_catalog(
            API_KEY_PROVIDERS if api_key_providers is None else api_key_providers)
        self._decision_model = decision_model
        if principal is None or host_boot is None:
            actual_principal, actual_boot = linux_identity()
            principal = principal or actual_principal
            host_boot = host_boot or actual_boot
        self.root = safe_directory(root)
        self._copilot_python = configured_python(self.root)
        self._coding_clients = configured_clients(self.root)
        self._codex = CodexSubscriptions(self, _configuration_lock, enabled=model_access_factory is CoreModelAccess)
        self._execution = ExecutionOwnership(self.root)
        self._brain_sessions = {}
        self._activity_instance = uuid4().hex
        self._brain_sessions_lock = threading.RLock()
        self._model_admission_lock = threading.RLock()
        self._conversation_lock = threading.RLock()
        self._chat_service = None
        self._accounts = AccountStore(self.root)
        self._profiles = ProfileStore(self.root)
        self.profile = self._profiles.open()
        if (self.profile.get("format") not in (FORMAT, LEGACY) or self.profile.get("enabled") is not True
                or self.profile.get("principal") != principal):
            raise PermissionError("Core operator or profile unavailable")
        if "model" in self.profile:
            raise ValueError("Legacy top-level model requires profile-migrate")
        validate_connections(self.profile)
        self._principal, self._channel_factory = principal, channel_factory
        self._builtin_api_access = api_model_access_factory is None
        if api_model_access_factory is None:
            from .api_keys import CoreApiKeyAccess
            api_model_access_factory = CoreApiKeyAccess
        self._api_model_access_factory = api_model_access_factory
        self._model_access_factory = model_access_factory
        self.members = MemberRegistry(self.root / "members", authorize=self._operator_authority,
            legacy_managed=True, closed_enrollments=lambda: self._decisions.sealed_identities())
        self.context = Context(principal, "members:" + self.members.config["registry_id"], host_boot)
        self.humans = HumanRegistry(
            self.root,
            profile_id=self.profile["profile_id"],
            principal=principal,
            clock=self._decision_clock,
        )
        self.access = ManagedAccounts(self.humans)
        self._memory_disclosure = memory_disclosure
        self._memory_store_loss = None
        self.memory_keys = RevisionKeys(self.root.parent / (".reef-keys-" + identifier(self.profile["profile_id"])),
                                        recovery_authority=self._memory_recovery_allowed)
        memory_profile = self.profile.get("synthetic_memory")
        self.memories = None
        self._memory_context = None
        if memory_profile is not None:
            if (type(memory_profile) is not dict or memory_profile.get("version") != 1
                    or not callable(memory_disclosure)):
                raise ValueError("Synthetic memory requires its explicit disclosure policy")
            self._open_configured_memory()
        elif self.profile.get("ordinary_memory") is not None:
            with _configuration_lock(self.root):
                self._open_configured_memory()
        else:
            # Legacy ordinary profiles may have never opened a conversation.
            from .ordinary_memory import derive_ordinary_memory_profile
            with _configuration_lock(self.root):
                try:
                    self.memory_root.lstat()
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("A memory store cannot lose its custody profile")
                profile = derive_ordinary_memory_profile(self.root, self._memory_slots())
                configured = {**self.profile, "ordinary_memory": {"version": 1, **asdict(profile)}}
                self._save_profile(_ordinary_intent(configured, self.context.scope))
                self._open_configured_memory()
        self.models = model_access_factory(self.root,
            members=self.members, context=self.context, models=(),
            timeout_seconds=self.profile["budgets"]["timeout_seconds"])
        self._habitat_factory = habitat_factory
        self._install_habitat_manager(self._new_habitat_manager(self.profile))

        from .resources import CoreResources
        self._resources = CoreResources(self.root, decision_model=decision_model, clock=self._decision_clock,
                                        capacity=self._capacity, retained_members=self._retained_members,
                                        birth_status=lambda key: self._decisions.births.admission_info(key))
        from .autonomy import AutonomyStore
        self._autonomy = AutonomyStore(self.root, fresh_id=self._resources.fresh_id)
        self._startup_wakes = {}
        from .mailbox_settings import HumanMailboxManager
        self._mailboxes = HumanMailboxManager(self.root, admin_id=self.humans.admin_id)
        from .decision_execution import DecisionExecutor
        self._decisions = DecisionExecutor(
            self.root, decision_model, clock=self._decision_clock,
            principal=self.context.principal, commit_birth=self._commit_birth_member,
            read_member=self._registered_member, halt_member=self._halt_member_execution,
            requester_available=lambda member: (self._member_available(member)
                and self.humans.is_active(self.humans.member_creator(member))),
            check_birth_capacity=self._check_birth_capacity,
            birth_reminder_sender=birth_reminder_sender,
            lookup_birth=self._lookup_birth_member,
            host_exhaustion=self._freeze_host_admissions,
            resource_revision=self._resources.revision,
            join_resources=self._resources.join_lifecycle,
            sealed_member=self._retain_sealed_member,
            release_sealed=self._release_sealed_member,
            birth_admission=self._request_birth_admission,
            admin_id=self.humans.admin_id,
            member_creator=self.humans.member_creator,
            reminder_sender_for=self._mailboxes.sender_for,
            require_mailbox_for=self._mailboxes.has_configured_mailbox,
            on_birth_committed=self._record_birth_creator,
            member_birth_guardrails=self._member_birth_guardrail_facts,
            complete_member_birth=self._complete_member_birth,
        )
        try:
            if self._decisions.pending_state_loss() is not None:
                with self._execution.hold(), _configuration_lock(self.root):
                    pending = self._decisions.pending_state_loss()
                    if pending is not None:
                        state_loss.resume(self, pending)
        except (OSError, sqlite3.Error, ValueError):
            # Inspection and unrelated controls remain available. Admission
            # checks the durable intent again before using affected stores.
            logging.getLogger(__name__).warning("Private-state recovery deferred")
        try:
            if self._decisions.births.path.exists():
                self._decisions.recover_member_births()
        except (OSError, sqlite3.Error, ValueError, PermissionError):
            logging.getLogger(__name__).warning("Member birth recovery deferred")

    @owned_mutation
    def open_private(self, member_id, operation_id, *, actor_human_id=None):
        """Resolve an authenticated human's continuing chat with a member or another human."""
        from .chat import store

        self._current()
        identifier(member_id)
        identifier(operation_id)
        human_id = self._resolve_human(actor_human_id)
        if member_id == human_id or not (self._member_available(member_id) or self.humans.is_active_human(member_id)):
            return account_reply("rejected", reason="member_unavailable")
        self.enable_conversations()
        conversations = store(self)
        return conversations.open_private(human_id, member_id, operation_id)

    def _memory_slots(self):
        """Keep the original memory plan independent from future enrollment changes."""
        return self.profile.get("memory_slots", self.profile["max_members"]) or 8

    def _ordinary_source_authority(self, context, reference):
        if not self.conversations_enabled:
            return False
        observed = self.conversation_source(context.principal, reference["source_id"], include_body=False)
        return isinstance(observed, dict) and all(observed.get(key) == value
                                                 for key, value in reference.items())

    @owned_mutation
    def create_group(self, title, operation_id, *, actor_human_id=None):
        """Create an authenticated human's group with ordinary custody."""
        from .chat import store

        self._current()
        identifier(operation_id)
        human_id = self._resolve_human(actor_human_id)
        if (type(title) is not str or not title.strip() or not title.isprintable()
                or len(title.encode("utf-8")) > 128):
            raise ValueError("Invalid group title")
        self.enable_conversations()
        conversations = store(self)
        return conversations.create_group(human_id, title, operation_id)

    @property
    def memory_root(self):
        return Path(self.profile.get("memory_root", self.root / "memories"))

    def _memory_uses(self, member, reference):
        from .recovery_receipts import memory_exports
        return {**ReefAgentBackend.memory_uses(self.root / "harness", member, reference),
                **memory_exports(self, member, reference)}

    def _memory_growth_guard(self, amount):
        return self._resources.retained_admission_reason(new_storage=amount)

    def _memory_recovery_allowed(self, record):
        """An old bundle must also satisfy the current revision and source restrictions."""
        try:
            self._current()
            context = Context(record["member_id"], self.context.scope, self.context.guest_boot)
            reference = {name: record[name] for name in ("record_id", "revision")}
            result = self.memories.execute(context, "read", reference)
            return result.status == "known" and result.result["record"] == record
        except Exception:
            return False

    def migrate_memory(self, destination, *, max_member_bytes, max_bytes):
        """Grow ordinary custody by switching to a verified offline copy."""
        with self.execution_owner(), _configuration_lock(self.root):
            if self.memories is None or not self.memories.ordinary:
                raise ValueError("Ordinary memory required")
            if self._decisions.pending_state_loss() is not None:
                raise PermissionError("Complete pending state-loss recovery before migration")
            if self._brain_sessions or any(item["state"] != "ended"
                    for item in self._resources.snapshot()["activities"]):
                raise PermissionError("Settle active work before migration")
            prior = self.memories.profile
            profile = OrdinaryMemoryProfile(max_member_bytes, max_bytes,
                max(prior.max_physical_bytes, 4 * max_bytes + 4 * 1024 ** 2), prior.reserve_bytes)
            retained = self.memories.path.stat().st_size
            copy_id = digest([self.profile["profile_id"], str(self.memory_root)])[:32]
            reason = self._resources.retained_admission_reason(new_storage=max_bytes + retained)
            if reason:
                raise PermissionError(reason)
            with self.memories.migration(destination, profile=profile) as folder:
                check = MemoryStore.inspect_store(folder, profile=profile, scope=self.context.scope)
                if not check["healthy"]:
                    raise ValueError("Migrated memory could not be opened")
                self._resources.track_retained("memory_copy", copy_id, retained)
                self._save_profile({**self.profile, "memory_root": str(folder),
                                    "ordinary_memory": {"version": 1, **asdict(profile)}})
                self._open_configured_memory()
            return {"state": "verified", "prior_copy": "retained", **asdict(profile)}

    def _configured_memory_profile(self):
        memory_profile = self.profile.get("synthetic_memory")
        if memory_profile is not None:
            if type(memory_profile) is not dict or memory_profile.get("version") != 1:
                raise ValueError("Invalid synthetic memory custody")
            return "synthetic", SyntheticMemoryProfile(
                **{key: value for key, value in memory_profile.items() if key != "version"}
            )
        ordinary_profile = self.profile.get("ordinary_memory")
        if ordinary_profile is not None:
            if type(ordinary_profile) is not dict or ordinary_profile.get("version") != 1:
                raise ValueError("Invalid ordinary memory custody")
            return "ordinary", OrdinaryMemoryProfile.from_config(
                {key: value for key, value in ordinary_profile.items() if key != "version"}
            )
        return None, None

    def _reopen_memory_store(self):
        from .ordinary_memory import OrdinaryMemoryContext

        kind, profile = self._configured_memory_profile()
        if kind == "synthetic":
            if not callable(self._memory_disclosure):
                raise ValueError("Synthetic memory requires its explicit disclosure policy")
            store = MemoryStore(self.memory_root, authorize=self._memory_authority)
        else:
            store = MemoryStore(self.memory_root, authorize=self._memory_authority,
                                keys=self.memory_keys, growth_guard=self._memory_growth_guard,
                                member_slots=self._memory_slots,
                                source_authority=self._ordinary_source_authority,
                                source_admission=lambda ctx: self.conversation_admission(ctx.principal))
        if store.profile != profile or store.config["scope"] != self.context.scope:
            raise ValueError("Memory differs from its original custody")
        self.memories = store
        self._memory_context = (SyntheticMemoryContext(self, self._memory_disclosure) if kind == "synthetic"
                                else OrdinaryMemoryContext(self))
        self._memory_store_loss = None

    def _open_configured_memory(self):
        _, profile = self._configured_memory_profile()
        pending = self.profile.get("ordinary_memory_pending") is True
        if pending:
            self._current(exact=True)
            expected = _ordinary_intent(self.profile, self.context.scope)["ordinary_memory_binding"]
            if (type(profile) is not OrdinaryMemoryProfile or self.memory_root != self.root / "memories"
                    or self.profile.get("ordinary_memory_binding", expected) != expected):
                raise ValueError("Invalid ordinary memory intent")
        self.memories = self._memory_context = None
        try:
            status = MemoryStore.inspect_store(self.memory_root, profile=profile, scope=self.context.scope)
            if pending and status["state"] in ("missing", "empty"):
                MemoryStore.provision(self.memory_root, profile=profile, scope=self.context.scope, pending=True)
                status = MemoryStore.inspect_store(self.memory_root, profile=profile, scope=self.context.scope)
            if not status["healthy"]:
                self._memory_store_loss = status
                return
            self._reopen_memory_store()
        except (OSError, sqlite3.Error) as error:
            self.memories = self._memory_context = None
            self._memory_store_loss = {"state": failure_state(error), "healthy": False}
            return
        if pending:
            self._save_profile({key: value for key, value in self.profile.items()
                                if key not in ("ordinary_memory_pending", "ordinary_memory_binding")})

    def _memory_health(self, profile):
        if self.profile.get("ordinary_memory_pending") is True:
            return {"state": "pending", "healthy": False, "reason": "memory_initialization_pending"}
        if profile is None:
            return {"state": "not_configured", "healthy": True, "reason": None}
        return MemoryStore.inspect_store(self.memory_root, profile=profile, scope=self.context.scope)

    @property
    def conversations_enabled(self):
        # The old chat_enabled bit recorded first use. It was never a consent
        # or membership grant. Read old profiles without mutating a delegation
        # that another member may currently be using.
        return (self.profile.get("ordinary_memory") is not None
                and self.profile.get("synthetic_memory") is None)

    @owned_mutation
    def enable_conversations(self):
        """Compatibility check for callers that previously enabled chat."""
        self._current()
        if not self.conversations_enabled:
            raise ValueError("An isolated synthetic profile cannot accept ordinary chat")

    def conversation_source(self, member_id, source_id, *, include_body=True):
        """Read an exact authorized chat source, never another retained copy."""
        from .chat import store

        self._current()
        if (not self._member_available(member_id) or type(source_id) is not str
                or re.fullmatch(r"conversation:[0-9a-f]{32}:[0-9a-f]{32}", source_id) is None):
            return None
        _, conversation, message = source_id.split(":")
        result = store(self).source(member_id, message, include_body=include_body)
        if (result.get("result") or {}).get("conversation_id") != conversation:
            return None
        value = result["result"]
        return {**value, **value.get("source_ref", value.get("source", {}))}

    def conversation_context(self, member_id, turn_id):
        from .chat import store

        if not self.conversations_enabled or not turn_id:
            return []
        result = store(self).context(member_id, turn_id)
        context = result.get("result") or {}
        return [dict(message, directed_trigger=message["message_id"] == context["trigger_message_id"])
                for message in context.get("messages", [])]

    def conversation_invitation_valid(self, member_id, invitation_id, expires_ns):
        """Verify the original recipient and lifetime of observed invitation data."""
        from .chat import store

        self._current()
        if not self._member_available(member_id):
            return False
        return store(self).invitation_valid(member_id, invitation_id, expires_ns)

    def conversation_admission(self, member_id):
        from .chat import store

        self._current()
        return store(self).admission(member_id) if self.conversations_enabled else nullcontext()

    @owned_mutation
    def _maintain_chat_records(self, *, background=False):
        if not self.conversations_enabled:
            return {"state": "not_enabled"}
        if not (self.root / "conversations").exists() and not getattr(self, "_conversations_fault", None):
            return {"state": "unused"}
        from .chat import store

        reclaimed = store(self).maintenance(background=background)
        return {"state": "available", "observed_at_ns": time.time_ns(), "history": reclaimed}

    @owned_mutation
    def maintain_conversations(self, *, background=False):
        """Expire transient text without dispatching or resolving original effects."""
        from .ordinary_memory import OrdinaryMemoryContext

        result = self._maintain_chat_records(background=background)
        if result["state"] != "available":
            return result

        def source_valid(member_id, token):
            invitation = OrdinaryMemoryContext.invitation_reference(token)
            if invitation is not None:
                return (invitation["member_id"] == member_id and self.conversation_invitation_valid(
                    member_id, invitation["invitation_id"], invitation["expires_ns"]))
            reference = OrdinaryMemoryContext.chat_reference(token)
            if reference is None:
                return True
            source = self.conversation_source(member_id, reference["source_id"], include_body=False)
            return source is not None and all(source.get(key) == value for key, value in reference.items())

        expired = ReefAgentBackend.expire_transcripts(self.root / "harness", source_valid=source_valid)
        brain = BrainManager.expire_transcripts(self.root / "brains", expired)
        return {**result, "expired_turns": len(brain)}

    @owned_mutation
    def configure_resources(self, supply, operation_id):
        """Record a measured, finite local execution envelope as its operator."""
        self._current()
        return self._resources.configure(supply, operation_id)

    def _freeze_host_admissions(self, operation_id):
        return self._resources.freeze_admissions("host_collapse_resource_use", operation_id)

    def _stop_pressure_habitat(self, member_id, start_id, operation_id, expires_at_ns):
        """Bind an authorized pressure stop to the observed original VM."""
        with _habitat_guard(self.root) as locked:
            if not locked:
                return None
            current = self.habitats.allocation(self.context, member_id)
            if current.start_id == start_id and ((current.state == "running" and self.habitats.verify(current))
                                                 or current.io_error):
                return self.habitats.execute(self.context, "stop", {"member_id": member_id, "force": True},
                    operation_id,
                    stop_guard=lambda original: original == start_id and self._decision_clock() < expires_at_ns)

    @owned_mutation
    def restore_resource_admissions(self, measurement, operation_id):
        """Reopen admissions only after trusted safe-headroom observation."""
        self._current()
        return self._resources.restore_admissions(measurement, operation_id)

    @owned_mutation
    def configure_retained_storage(self, capacity_bytes, alert_remaining_bytes, operation_id):
        """Configure the authorized retained-storage envelope and alert margin."""
        self._current()
        return self._resources.configure_retained(capacity_bytes, alert_remaining_bytes, operation_id)

    @owned_mutation
    def observe_retained_release(self, kind, reference, released_bytes, operation_id):
        """Reduce retained occupancy only for an independently observed release."""
        self._current()
        return self._resources.observe_retained_release(kind, reference, released_bytes, operation_id)

    @owned_mutation
    def observe_resources(self, account_id, observation, operation_id, *, expected_account_ref=None):
        """Import trusted route evidence; the desktop cannot manufacture it.

        A feed sample stays bound to the verified account that supplied it.
        Identity alone cannot establish current provider access.
        """
        self._current()
        account = self._accounts.account(self._accounts.read(), account_id)
        if (not account.get("account_ref") or expected_account_ref is not None
                and (account.get("state") != "verified" or account["account_ref"] != expected_account_ref)):
            return account_reply("rejected", reason="account_identity_unverified")
        if self._codex.applies(account):
            return account_reply("rejected", reason="codex_cli_check_required")
        return self._resources.observe(account["account_ref"], observation, operation_id, route_id=account_id)

    def resource_operation_id(self):
        """Issue an ID for a new activity, allocation or control command."""
        self._current()
        return self._resources.fresh_id()

    def resource_history(self, after=None):
        """Read terminal IDs and outcomes for operator maintenance."""
        self._current()
        return self._resources.history(after)

    @owned_mutation
    def compact_resource_history(self):
        """Reduce settled detail without losing original request checks."""
        self._current(exact=True)
        return self._resources.compact()

    def recover_ledger_capacity(self, store, *, actor):
        """Explicit local administrator action. Never start a service to recover capacity."""
        from .service import CoreService
        if self._decisions._actor(actor) != {"kind": "human"}:
            return account_reply("rejected", reason="ledger_recovery_owner_required")
        if store not in {"resources", "service"}:
            raise ValueError("Select the resource or service ledger")
        with self.execution_owner():
            try:
                if store == "resources":
                    return self._resources.recover_capacity()
                return CoreService._recover_receipt_capacity(self.root)
            except (OSError, sqlite3.Error):
                return account_reply("unknown", reason="ledger_recovery_unconfirmed")

    def delete_resource_history(self, activity_ids, *, actor, confirmation=None):
        """Preview an exact deletion, or confirm that preview as the private operator."""
        from .resource_recovery import recovery_pending
        if self._decisions._actor(actor) != {"kind": "human"}:
            return account_reply("rejected", reason="resource_history_owner_required")
        if type(activity_ids) is not list or not activity_ids:
            raise ValueError("Select original activity IDs")
        selected = [identifier(operation) for operation in activity_ids]
        with self.execution_owner():
            if recovery_pending(self, selected):
                return account_reply("rejected", reason="resource_history_recovery_pending")
            return self._resources.purge(selected, profile=self.profile["profile_id"],
                confirmation=confirmation)

    def resource_snapshot(self, member_id=None, *, actor_human_id=None, status_stopped=None):
        """Read authoritative scoped facts without inference or credential I/O."""
        self._current()
        if member_id is not None and not self._member_available(member_id):
            raise PermissionError("Registered member unavailable")
        owner = self._resolve_human(actor_human_id)
        personal = not self.humans.is_admin(owner)
        owned = set(self.humans.members_for_creator(owner)) if personal else None
        if owned is not None and member_id is not None and member_id not in owned:
            raise PermissionError("Member creator required")
        result = self._resources.snapshot(member_id=member_id, visible_members=owned)
        if owned is not None:
            routes = {a["account_id"] for a in self._accounts.read()["accounts"].values()
                      if self._account_owner(a) == owner}
            result["observations"] = [row for row in result["observations"] if row.get("route_id") in routes]
            retained = result["retained_storage"]
            births = self.birth_request_status(actor={"kind": "human", "human_id": owner})
            request_ids = {r["request_id"] for r in (births.get("result") or {}).get("requests", ())}
            retained["obligations"] = [
                item for item in retained["obligations"]
                if item["kind"] in {"sealed_member", "removed_member"} and item["reference"] in owned
                or item["kind"] == "birth_record" and item["reference"] in request_ids
            ]
            result["decision"] = {"state": result.get("decision", {}).get("state")}
        if member_id is not None:
            binding = self.member_account(member_id)
            own_reference = binding.get("account_ref")
            item = self._resources.observation(own_reference, binding["account_id"])
            result["observations"] = [item] if item else []
            result["account_binding"] = binding
            if result["supply"]:
                result["supply"].pop("peaks", None)
        else:
            blocked = ("host_exhaustion_admission_frozen" if result["admission_frozen"] else
                       "resource_ledger_capacity" if result["ledger_storage"]["admission_closed"] else None)
            result["capacity"], result["host_observation"] = self._capacity(
                result["supply"], result["occupancy"]["workers"], blocked=blocked, status_stopped=status_stopped)
        result["history"] = {"per_member_bytes": 1073741824, "maximum_age_seconds": 604800,
                             "used_bytes": None, "state": "not_implemented"}
        result["lasting_memory"] = {"used_bytes": None, "member_ceiling_bytes": None,
                                    "global_ceiling_bytes": None, "state": "not_implemented"}
        if (self.conversations_enabled and not (self.root / "conversations").exists()
                and not getattr(self, "_conversations_fault", None)):
            result["history"].update(used_bytes=0, state="available")
        elif self.conversations_enabled:
            from .chat import store
            from .conversations import ConversationStoreMalformed
            try:
                conversations = store(self)
            except ConversationStoreMalformed:
                result["history"]["state"] = "unavailable"
            else:
                usage = conversations.snapshot_usage(member_id or owner)
                if usage["status"] == "known":
                    result["history"].update(usage["result"], state="available")
        if self.profile.get("ordinary_memory") is not None:
            if self.memories is None:
                state = ("pending" if self.profile.get("ordinary_memory_pending")
                         else (self._memory_store_loss or {}).get("state"))
                result["lasting_memory"].update(state="private_state_lost" if state in LOSS else "unavailable")
            elif member_id is not None:
                try:
                    memory = self.memories.capacity(Context(member_id, self.context.scope, self.context.guest_boot))
                except (OSError, ValueError, sqlite3.Error):
                    memory = None
                if memory is None or memory.status != "known":
                    result["lasting_memory"]["state"] = "unavailable"
                else:
                    result["lasting_memory"].update(memory.result,
                        used_bytes=memory.result["member_used_bytes"], state="available")
            else:
                result["lasting_memory"].update(state="member_scoped",
                    member_ceiling_bytes=self.memories.profile.max_member_bytes,
                    global_ceiling_bytes=self.memories.profile.max_bytes)
        result["journal_storage"] = ReefAgentBackend.journal_storage(self.root / "harness", self.root / "brains")
        result["turn_policy"] = {"max_elapsed_seconds": None, "max_model_steps": None,
                                  "max_tool_calls": None,
                                  "request_timeout_seconds": self.profile["budgets"]["timeout_seconds"]}
        if member_id is not None:
            # A configured default can differ from a member's current binding.
            # Report new-turn settings without claiming to change a live turn.
            observed = self._read_brain(member_id)
            if observed["status"] == "known":
                brain = observed["result"]["brain"]
                key = (brain.get("connection") or {}).get("connection_id") or self._member_connection(member_id)
                if key is not None:
                    policy = self._request_policy(self._current(), key)
                    result["turn_policy"].update(request_timeout_seconds=policy.first_response_seconds,
                                                 next_turn_request=asdict(policy))
            count = len(result["activities"])
            while len(canonical(result).encode("ascii")) > 30000 and len(result["activities"]) > 1:
                result["activities"].pop()
                result["member_window"] = {"available_in_window": count,
                    "returned": len(result["activities"]), "truncated": True}
        return result

    def resource_events(self, cursor, member_id=None):
        self._current()
        if member_id is not None and not self._member_available(member_id):
            raise PermissionError("Registered member unavailable")
        routes = ()
        if member_id is not None:
            binding = self.member_account(member_id)
            if binding.get("account_ref"):
                routes = ((binding["account_ref"], binding["account_id"]),)
        return self._resources.events(cursor, member_id=member_id, authorized_routes=routes)

    def _capacity(self, supply, occupied, *, blocked=None, peaks=None, deployment=False, launching=None,
                  status_stopped=None):
        from .measurements import observe_host
        from .worker_capacity import assess
        vm, commitments = launching, ()
        try:
            if deployment:
                memory, cpus = self.habitats.configured_peaks(self.context)
                vm = (max(memory, self.profile["memory_mb"]), max(cpus, self.profile["vcpus"]))
            else:
                observe = self.habitats.runtime_commitments
                commitments = observe(self.context, status_stopped=status_stopped,
                                      **_supported_keywords(observe, {"with_residency": True}))
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            commitments = None
        measured = observe_host(self.root)
        return assess(measured, self.profile, vm, supply=supply, occupied=occupied,
                      blocked=blocked, peaks=peaks, commitments=commitments,
                      launching=launching is not None), measured

    @contextmanager
    def _check_launch_capacity(self, allocation):
        """Keep the grant barrier until this VM has a durable start identity."""
        with self._resources.launch_budget() as (peaks, workers):
            report, _ = self._capacity(None, workers, peaks=peaks,
                                       launching=(allocation.memory_mb, allocation.vcpus))
            if not report["available_slots"]:
                raise ValueError(report["limiting_reasons"][0])
            yield

    def check_resources(self, *, peaks=None):
        """Preview a proposed deployment envelope without changing the supply."""
        self._current()
        return self._resources.measure({} if peaks is None else peaks)

    @owned_mutation
    def measure_resources(self, operation_id, *, peaks=None):
        """Authorize a dated CPU and memory envelope while preserving control capacity."""
        self._current()
        identifier(operation_id)
        return self._resources.measure({} if peaks is None else peaks, operation_id)

    @staticmethod
    def _activity_requests(requests, operation_id):
        from .activity import validate_submit
        identifier(operation_id)
        if type(requests) is not list or not 1 <= len(requests) <= 128:
            raise ValueError("A bounded list of authorized opportunities is required")
        by_id = {}
        for request in requests:
            if type(request) is not dict or set(request) != {"member_id", "operation_id", "objective"}:
                raise ValueError("Invalid activity opportunity")
            member, original = identifier(request["member_id"]), identifier(request["operation_id"])
            validate_submit(member, original, request["objective"])
            if original in by_id:
                raise ValueError("Duplicate activity opportunity")
            by_id[original] = request
        return by_id

    def allocate_activities(self, requests, operation_id):
        """Choose and execute one independently authorized existing-Habitat task.

        An unselected opportunity is not a queued promise. A retry reads the
        original allocation and turn; it does not start a replacement worker.
        """
        by_id = self._activity_requests(requests, operation_id)
        if self._resources.allocation_lookup(operation_id, digest(requests))["status"] == "unknown":
            from .model_recovery import recover_foreground_worker
            for original, request in by_id.items():
                recover_foreground_worker(self, request["member_id"], original, request["objective"])
        with self._execution.hold():
            return self._allocate_activities(requests, operation_id)

    def _allocate_activities(self, requests, operation_id):
        allocated, selected = self._select_activities(requests, operation_id)
        if allocated["status"] != "known" or not (allocated.get("result") or {}).get("grant"):
            return allocated
        grant = allocated["result"]["grant"]
        activity = self.brain(grant["member_id"], "lookup", operation_id=grant["operation_id"]) if selected is None else self.brain(
            selected["member_id"], "run", operation_id=selected["operation_id"],
            objective=selected["objective"], wait_seconds=None)
        return account_reply("known", {"allocation": allocated["result"], "activity": activity})

    def _select_activities(self, requests, operation_id, *, commit_guard=None, source_guard=None,
                           commit_claim=None, policy_versions=None):
        """Commit one grant without running it; an original retry has no handoff."""
        from .activity import validate_submit
        by_id = self._activity_requests(requests, operation_id)
        request_hash = digest(requests)
        prior = self._resources.allocation_lookup(operation_id, request_hash)
        if prior["status"] != "unknown":
            return prior, None
        candidates, authorities = [], {}
        for original, request in by_id.items():
            member = request["member_id"]
            if self._decisions.blocks_admission(member):
                return account_reply("rejected", reason="member_execution_held"), None
            observed = self._read_brain(member)
            if observed["status"] != "known":
                return account_reply("rejected", reason="member_observation_unavailable"), None
            brain = observed["result"]["brain"]
            validate_submit(member, original, request["objective"], brain["generation"])
            bound = brain.get("connection")
            connection = self._route(member, brain)
            if connection is None:
                return account_reply("rejected", reason="model_not_configured"), None
            habitat = self.habitats.allocation(self.context, member)
            if habitat.state != "running":
                return account_reply("rejected", reason="running_habitat_required"), None
            from .activity import api_key_ready
            if direct_route(connection):
                if not api_key_ready(self, connection):
                    return account_reply("rejected", reason="auth_required"), None
                candidates.append({"member_id": member, "operation_id": original,
                    "admission": "api_key", "connection_id": connection["connection_id"],
                    "demand_hash": digest(request["objective"])})
            elif subscription_route(connection):
                account, issue = self._subscription_binding(member, connection)
                if issue:
                    return account_reply("rejected", reason=issue), None
                candidates.append({"member_id": member, "operation_id": original,
                    "account_ref": account["account_ref"], "binding_version": account["version"],
                    "route_id": account["account_id"],
                    "demand_hash": digest(request["objective"])})
            else:
                return account_reply("rejected", reason="subscription_route_required"), None
            authorities[original] = {"generation": observed["result"]["brain"]["generation"],
                                     "connection": bound, "habitat_start": habitat.start_id,
                                     "admission": "api_key" if direct_route(connection) else "subscription"}

        @contextmanager
        def authority_guard(chosen):
            with ExitStack() as locks:
                try:
                    external = True if commit_guard is None else locks.enter_context(commit_guard(dict(chosen)))
                    locks.enter_context(_configuration_lock(self.root))
                    self._current()
                    source_allowed = external is True and (True if source_guard is None else
                        locks.enter_context(source_guard(dict(chosen))))
                    expected = authorities[chosen["operation_id"]]
                    brain = self._read_brain(chosen["member_id"])
                    habitat = self.habitats.allocation(self.context, chosen["member_id"])
                    current = (brain.get("result") or {}).get("brain") or {}
                    same_place = (external is True and source_allowed is True
                        and current.get("generation") == expected["generation"]
                        and current.get("connection") == expected["connection"]
                        and habitat.state == "running" and habitat.start_id == expected["habitat_start"]
                        and self.habitats.verify(habitat))
                    if expected.get("admission") == "api_key":
                        from .activity import api_key_ready
                        route = self._route(chosen["member_id"], current)
                        allowed = same_place and api_key_ready(self, route or {}) and (
                            route is not None and route["connection_id"] == chosen["connection_id"])
                    else:
                        account = self.member_account(chosen["member_id"])
                        allowed = (same_place and account["state"] == "bound"
                            and account["version"] == chosen["binding_version"]
                            and account["account_ref"] == chosen["account_ref"]
                            and account["account_id"] == chosen["route_id"])
                except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                    allowed = False
                yield allowed

        allocated = self._resources.allocate(candidates, operation_id,
            commit_guard=authority_guard, request_hash=request_hash, commit_claim=commit_claim,
            policy_versions=policy_versions)
        if allocated["status"] != "known" or not (allocated.get("result") or {}).get("grant"):
            return allocated, None
        grant = allocated["result"]["grant"]
        return allocated, by_id[grant["operation_id"]]

    def autonomous_snapshot(self, member_id, *, habitat_state=None):
        """Expose the member's durable rules and original autonomous activity."""
        if not self._member_available(member_id):
            return {"state": "blocked", "next_at_ns": None, "reason": "member_unavailable",
                    "operation_id": None, "updated_at_ns": None}
        value = self.autonomy_status(member_id)["result"]
        state = {"claimed": "eligible", "admitted": "running", "held": "recovery_needed",
                 "unknown": "recovery_needed", "pending": "eligible", "ready": "eligible"}.get(
                     value["state"], value["state"])
        if value["state"] == "admitted":
            grant = self._resources.lookup(value["operation_id"]).get("result") or {}
            if not (grant.get("execution_id") or grant.get("turn_id")):
                state = "eligible"
        if habitat_state is None:
            observed = self.execute("habitats", "read", {"member_id": member_id})
            habitat_state = ((observed.get("result") or {}).get("habitat") or {}).get("state")
        rest = None
        if state == "resting":
            if not value["version"]:
                rest = "default_rest"
            elif value["next_at_ns"] or value["policy"]["wake_on"]:
                rest = "waiting_for_member_rule"
            else:
                rest = "member_rest"
        return {"state": state, "rest_reason": rest,
            "habitat_reason": self._habitat_block(habitat_state),
            "startup_wake": self.startup_wake(member_id), **{key: value[key]
            for key in ("next_at_ns", "next_check_ns", "reason", "operation_id", "updated_at_ns")}}

    def autonomy_status(self, member_id):
        response = self._autonomy.read(member_id)
        value = response["result"]
        value["next_check_ns"] = None
        if value["state"] == "ready":
            retry = self._resources.next_review(member_id, value["version"])
            if retry:
                value.update(next_check_ns=retry[0], reason=retry[1], state="blocked")
        elif value["state"] == "blocked" and value["operation_id"]:
            scheduled = getattr(self, "_next_autonomy_poll_ns", None)
            if scheduled and scheduled > time.time_ns():
                value["next_check_ns"] = scheduled
        return response

    @staticmethod
    def _habitat_block(state):
        if state == "running":
            return None
        return {"ready": "habitat_not_started", "stopped": "habitat_stopped",
                "unknown": "habitat_runtime_unverified"}.get(state, "habitat_unavailable")

    def startup_wake(self, member_id):
        """Read the current service's single invitation without requesting work."""
        wake = self._startup_wakes.get(member_id)
        return dict(wake) if wake is not None else None

    @owned_mutation
    def recover_autonomy(self):
        """Fence interrupted original handoffs without dispatch or replacement."""
        self._current()
        for member in self._autonomy.configured_members():
            current = self._autonomy.read(member)["result"]
            original = current["operation_id"]
            if original is None:
                continue
            grant = self._resources.lookup(original)
            if grant["status"] == "known" and isinstance(grant.get("result"), dict):
                self._autonomy.reconcile(member, original,
                    "ended" if grant["result"]["state"] == "ended" else "unknown",
                    reason=None if grant["result"]["state"] == "ended" else "autonomous_handoff_interrupted")
        return self._autonomy.recover()

    def _resource_opportunity(self, member):
        observed = self._read_brain(member)
        if observed["status"] != "known":
            raise ValueError("Member observation unavailable")
        connection = self._route(member, observed["result"]["brain"])
        if direct_route(connection):
            return self._resources.supply_opportunity(connection["connection_id"])
        if not subscription_route(connection):
            return None
        account = self.member_account(member)
        return self._resources.opportunity(account.get("account_ref"), account["account_id"])

    def _autonomous_source_valid(self, member_id, source, *, admitted=False):
        if not self._member_available(member_id):
            return False
        if source["kind"] == "timer":
            return source["source_id"] == member_id
        if source["kind"] == "resource":
            current = self._resource_opportunity(member_id)
            return (current is not None and current["source_id"] == source["source_id"]
                    and (admitted or current["version"] == source["version"])
                    and self._autonomy.clock() < source["expires_ns"])
        if not self.conversations_enabled:
            return False
        from .chat import store
        return store(self).autonomous_source_valid(member_id, source, admitted=admitted)

    def _resume_autonomous(self, member_id, operation_id):
        """Permit approved original-turn recovery after resource reacquisition.

        Expired sources still permit original receipt lookup and stopping, but
        this method cannot restore permission for new dispatch from that source.
        """
        with ExitStack() as locks:
            if self.conversations_enabled:
                locks.enter_context(self.conversation_admission(member_id))
            locks.enter_context(self._autonomy.admission(member_id))
            original = self._autonomy.lookup(member_id, operation_id)
            value = original.get("result") or {}
            grant = self._resources.lookup(operation_id)
            resource = grant.get("result") or {}
            if (original["status"] == "known" and value.get("source") is not None
                    and resource.get("state") == "active" and resource.get("member_id") == member_id
                    and resource.get("operation_id") == operation_id
                    and self._autonomous_source_valid(member_id, value["source"], admitted=True)):
                self._autonomy.resume(member_id, operation_id)

    def _observe_autonomy(self, member):
        if not self._member_available(member):
            return
        settings = self._autonomy.read(member)["result"]
        adopted = settings["adopted_at_ns"] or 0
        selected = set(settings["policy"]["wake_on"])
        events = []
        if self.conversations_enabled and selected.intersection({"message", "invitation"}):
            from .chat import store
            feed = store(self).autonomous_sources(member)
            events.extend(item for item in feed["messages"]
                          if item["expires_ns"] - 604800 * 1_000_000_000 > adopted)
            events.extend(item for item in feed["invitations"] if int(item["version"]) > adopted)
        if "resource" in selected:
            resource = self._resource_opportunity(member)
            if resource is not None:
                events.append(resource)
        if events:
            self._autonomy.observe(member, events, expected_version=settings["version"])
        if settings["reason"] == "member_observation_unavailable" and not settings["operation_id"]:
            self._autonomy.block(member, None)

    def _candidate_block(self, candidate):
        member, operation = candidate["member_id"], candidate["operation_id"]
        if self._decisions.blocks_admission(member):
            return "member_execution_held"
        if not self._autonomous_source_valid(member, candidate["source"]):
            self._autonomy.reconcile(member, operation, "refused", reason="autonomous_source_unavailable")
            return "autonomous_source_unavailable"
        return self._wake_block(member, operation, require_guest=True)

    @owned_mutation
    def autonomous_candidates(self):
        """Coalesce selected signals without consuming a blocked or unconfirmed opportunity."""
        self._current()
        unavailable = set()
        for member in self._autonomy.configured_members():
            try:
                self._observe_autonomy(member)
            except (KeyError, ValueError, TypeError, OSError, sqlite3.Error):
                unavailable.add(member)
                self._autonomy.block(member, "member_observation_unavailable")
        current = self._autonomy.candidates()
        if current["status"] != "known":
            return current
        result, waiting = [], []
        for candidate in current["result"]["candidates"]:
            member = candidate["member_id"]
            if member in unavailable:
                continue
            try:
                reason = self._candidate_block(candidate)
            except (KeyError, ValueError, TypeError, OSError, sqlite3.Error):
                reason = "member_observation_unavailable"
            if reason == "autonomous_source_unavailable":
                continue
            self._autonomy.block(member, reason)
            if reason is None:
                result.append(candidate)
            elif reason in WAKE_WAIT_REASONS:
                waiting.append(candidate)
        return account_reply("known", {"candidates": self._resources.autonomy_batch(result, waiting=waiting)})

    def _subscription_binding(self, member, connection):
        account = self.member_account(member)
        issue = self._codex.binding_issue(connection, account)
        if account["state"] != "bound" or not matches_subscription(connection, account):
            issue = issue or "account_identity_unverified"
        return account, issue

    def _wake_block(self, member, operation_id, *, require_guest):
        """Check member access and current supply without making a reservation."""
        if self.humans.activity_paused(member):
            return "human_suspended"
        from .activity import api_key_ready
        brain = self._read_brain(member)
        if brain["status"] != "known":
            return "member_observation_unavailable"
        connection = self._route(member, brain["result"]["brain"])
        if connection is None:
            return "model_not_configured"
        request = {"member_id": member, "operation_id": operation_id}
        if direct_route(connection):
            if not api_key_ready(self, connection):
                return "auth_required"
            request.update(connection_id=connection["connection_id"], admission="api_key")
        elif subscription_route(connection):
            account, issue = self._subscription_binding(member, connection)
            if issue:
                return issue
            request.update(account_ref=account["account_ref"], binding_version=account["version"],
                           route_id=account["account_id"])
        else:
            return "subscription_route_required"
        if require_guest:
            try:
                habitat = self.habitats.allocation(self.context, member, allow_unallocated=True)
            except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
                return "habitat_runtime_unverified"
            reason = self._habitat_block(habitat.state if habitat else None)
            if reason:
                return reason
        preview = self._resources.preview([request], pending=require_guest)
        return None if preview["eligible"] else preview["excluded"][0]["reason"]

    @staticmethod
    def _autonomous_objective(candidate):
        source = candidate["source"]
        notice = ("Core has started. This is also your one-time wake notice. "
                  "You decide whether to keep resting or change your QEMU power state. "
                  if candidate.get("startup") else "")
        return (notice + "Consider your own autonomous opportunity within current permissions and resources. "
            + WAKE_STANCE + " "
            "You may remain silent, rest, read permitted conversations, continue a discussion, "
            "or manage your groups. No reply or task acceptance is required. "
            "Use autonomy.configure for your future wake rules or a one-time wake time. "
            "A final summary is private activity evidence, not a sent chat message. "
            "Other trigger metadata (not message content): " + canonical(source))

    @owned_mutation
    def select_autonomous(self, candidates, operation_id, *, commit_guard=None):
        """Select and claim one original opportunity; execution belongs to service."""
        if type(candidates) is not list or not 1 <= len(candidates) <= 128:
            raise ValueError("A bounded autonomous candidate list is required")
        for candidate in candidates:
            if (type(candidate) is not dict or candidate.get("candidate_id") != candidate.get("operation_id")
                    or type(candidate.get("source")) is not dict):
                raise ValueError("An original autonomous candidate is required")
            identifier(candidate["operation_id"])
            identifier(candidate["member_id"])
        by_id = {item["operation_id"]: item for item in candidates}
        if len(by_id) != len(candidates):
            raise ValueError("Duplicate autonomous candidate")
        requests = [{"member_id": item["member_id"], "operation_id": item["operation_id"],
                     "objective": self._autonomous_objective(item)} for item in candidates]
        claimed = []

        @contextmanager
        def guard(chosen):
            with ExitStack() as locks:
                candidate = by_id[chosen["operation_id"]]
                member = chosen["member_id"]
                if self.conversations_enabled:
                    locks.enter_context(self.conversation_admission(member))
                locks.enter_context(self._autonomy.admission(member))
                original = self._autonomy.lookup(member, chosen["operation_id"])
                value = original.get("result") or {}
                allowed = (value.get("source") == candidate["source"]
                    and value.get("policy_version") == candidate["policy_version"]
                    and value.get("state") == "pending"
                    and self._autonomy.valid(member, chosen["operation_id"])
                    and self._autonomous_source_valid(member, candidate["source"]))
                yield allowed

        def commit_claim(chosen):
            # Source admission already holds the autonomy transaction. Claim
            # only after the resource writer accepted this exact original ID.
            member, original = chosen["member_id"], chosen["operation_id"]
            claim = self._autonomy.claim(member, by_id[original]["candidate_id"])
            if claim["status"] != "known" or claim["result"].get("claimed") is not True:
                raise PermissionError("Autonomous opportunity was not claimed")
            claimed.append((member, original))
            return True

        try:
            allocation, selected = self._select_activities(requests, operation_id,
                commit_guard=commit_guard, source_guard=guard, commit_claim=commit_claim,
                policy_versions={c["member_id"]: c["policy_version"] for c in candidates})
        except BaseException:
            for member, original in claimed:
                self._autonomy.reconcile(member, original, "unknown", reason="autonomous_allocation_unknown")
            raise
        if not claimed:
            selected = None
        for member, original in claimed:
            self._autonomy.reconcile(member, original, "admitted" if selected is not None else "refused",
                reason=None if selected is not None else allocation.get("reason") or "autonomous_not_admitted")
        return account_reply(allocation["status"], {"allocation": allocation.get("result"),
                                                  "selected": selected}, allocation.get("reason"))

    @contextmanager
    def execution_owner(self):
        """Own member execution and profile changes until all owned work settles.

        One trusted facade may serve concurrent threads. Other facades can
        observe state, but cannot execute or change this profile while it is
        owned. OAuth maintenance retains its separate credential-profile lock.
        """
        with self._execution.hold(owner=True):
            self._current(exact=True)
            yield self

    def _disk_floor(self, directory):
        from .chat import storage_reserve

        floor, pending, frozen = storage_reserve(self, directory)
        return None if frozen or pending is None else (floor, pending)

    def _new_habitat_manager(self, profile):
        return self._habitat_factory(self.root / "h", members=self.members, authorize=self._operator_authority,
            image=profile.get("image"), image_sha256=profile.get("image_sha256"),
            qemu_binary=profile.get("qemu_binary", "qemu-system-x86_64"),
            memory_mb=profile["memory_mb"], launch_check=self._check_launch_capacity, disk_floor=self._disk_floor,
            vcpus=profile["vcpus"], disk_mb=profile["disk_mb"])

    def _install_habitat_manager(self, manager):
        self.habitats = manager
        self._operator = Session(self.context, [MembersAdapter(self.context, self.members),
            HabitatsAdapter(self.context, self.habitats)], authorize=self._operator_authority)

    def _deployment_plan(self, *, image=None, memory_mb=None, vcpus=None, disk_mb=None, qemu_binary=None):
        self._current(exact=True)
        settings = {key: value for key, value in {"memory_mb": memory_mb, "vcpus": vcpus,
                    "disk_mb": disk_mb, "qemu_binary": qemu_binary}.items() if value is not None}
        if image is not None or disk_mb is not None:
            path, pin = QemuManager.pin_image(image or self.profile["image"], settings.get("disk_mb", self.profile["disk_mb"]))
            settings.update(image_sha256=pin)
        plan = self.habitats.preview_deployment(self.context, **settings)
        if qemu_binary is not None and (not Path(qemu_binary).is_absolute()
                or not Path(qemu_binary).name.startswith("qemu-system-x86_64")
                or plan["target_runtime_sha256"] is None):
            raise ValueError("Expected a verifiable absolute QEMU program path")
        if image is not None:
            settings["image"] = str(path)
        return plan, {**self.profile, **settings}

    def preview_deployment(self, **changes):
        """List the guests pinned to different settings before changing defaults."""
        return self._deployment_plan(**changes)[0]

    def set_habitat_defaults(self, expected_version, target_version, **changes):
        """Publish only the reviewed defaults. Each guest migration has its own command."""
        with self.execution_owner(), _configuration_lock(self.root):
            plan, updated = self._deployment_plan(**changes)
            if (plan["current_version"] != expected_version or plan["target_version"] != target_version):
                raise ValueError("Deployment version changed since preview")
            manager = self._new_habitat_manager(updated)
            if manager.configuration != target_version:
                raise ValueError("Deployment runtime changed since preview")
            self._save_profile(updated)
            self._install_habitat_manager(manager)
            return {"version": manager.configuration, "affected": len(plan["affected"]), "migrated": 0}

    @owned_mutation
    def resume_allocation(self, member_id, operation_id, *, service_hash=None):
        """Finish a proven original allocation under current operator authority."""
        identifier(member_id)
        identifier(operation_id)
        self._current(exact=True)
        outcome = self.habitats.resume_allocation(self.context, member_id, operation_id,
            service_hash=service_hash, guard=lambda: _configuration_lock(self.root, shared=True))
        return account_reply(outcome.status, outcome.result, outcome.reason)

    def habitat_capacity(self, member_id=None, *, exhaustive=False):
        """Operator totals with an optional assignment for one local identity."""
        self._current()
        observed = self.members.inspect_admission(self.context)
        if observed.status != "known":
            raise PermissionError("Registration inventory unavailable")
        enrollment = {key: observed.result[key] for key in (
            "max_members", "occupied_members", "preparing_members", "historical_members")}
        if type(exhaustive) is not bool:
            raise ValueError("Invalid port capacity mode")
        habitats = self.habitats.capacity(self.context, member_id, exhaustive=exhaustive)
        habitat_storage = habitats.get("storage") or {}
        storage = {
            "registry_allocated_bytes": observed.result["occupied_bytes"],
            "habitats_allocated_bytes": (habitat_storage["own_allocated_bytes"]
                                         if "own_allocated_bytes" in habitat_storage
                                         else allocated_storage(self.habitats.root)),
        }
        for key in ("filesystem_total_bytes", "filesystem_free_bytes", "filesystem_used_ratio",
                    "storage_threshold_ratio", "storage_threshold_exceeded"):
            if key in habitat_storage:
                storage[key] = habitat_storage[key]
        try:
            floor, pending = self._disk_floor(self.habitats.root)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            floor = pending = None
        storage["default_birth_copy"] = {
            "staging_bytes": 2 * self.profile["disk_mb"] * 1048576,
            "control_floor_bytes": floor, "pending_control_bytes": pending,
            "requires_live_reservation": True}
        return {**habitats, "enrollment": enrollment, "storage": storage}

    def habitat_telemetry(self, member_id):
        """Read per-VM cgroup v2 telemetry directly from /sys/fs/cgroup without fabricating zeros."""
        from .measurements import observe_guest_cgroup

        self._current()
        identifier(member_id)
        try:
            allocation = self.habitats.allocation(self.context, member_id, allow_unallocated=True)
        except PermissionError:
            raise
        except (ValueError, KeyError, TypeError, OSError):
            allocation = None
        if allocation is None or (allocation.pid is None and allocation.start_id is None):
            return observe_guest_cgroup(None, start_id=None)
        live_pid = allocation.pid if (allocation.state == "running" or allocation.io_error) else None
        return observe_guest_cgroup(live_pid, start_id=allocation.start_id)

    def habitat_suggestion(self, member_id):
        """Ask the decision model for a hardware proposal without changing a VM."""
        from .habitat_console import suggest

        self._current(exact=True)
        if self._resources.host_frozen():
            return account_reply("rejected", reason="host_exhaustion_admission_frozen")
        proposed = suggest(self, member_id)
        self._current(exact=True)
        if self._resources.host_frozen():
            return account_reply("rejected", reason="host_exhaustion_admission_frozen")
        return proposed

    @owned_mutation
    def _apply_habitat_suggestion(self, member_id, operation_id, *, record_choice=None):
        """The service owns the receipt, including decisions to leave hardware alone."""
        from .habitat_console import hardware

        identifier(member_id)
        identifier(operation_id)
        if self._decision_model is None:
            return account_reply("rejected", reason="decision_model_not_configured")
        if self._decisions.blocks_admission(member_id):
            return account_reply("rejected", reason="member_execution_held")
        previous = self.lookup({"principal": self.context.principal, "scope": self.context.scope,
            "capability": "habitats", "version": 1, "operation_id": operation_id})
        if previous.get("reason") != "operation_not_found":
            if previous["status"] == "known":
                return account_reply("rejected", reason="operation_conflict")
            return previous
        proposal = self.habitat_suggestion(member_id)
        if proposal["status"] != "known":
            return proposal
        selected = proposal["result"]
        if not selected["settings"]:
            if record_choice:
                record_choice("unchanged", {})
            return account_reply("known", {"operation_state": "unchanged"})
        with _habitat_guard(self.root) as locked:
            if not locked:
                return account_reply("rejected", reason="configuration_busy")
            self._current(exact=True)
            current = hardware(self, member_id)
            if current is None or digest([member_id, current]) != selected["snapshot_revision"]:
                return account_reply("rejected", reason="habitat_configuration_changed")
            if record_choice:
                record_choice(selected["action"], selected["settings"])
            return self._operator.execute("habitats", {
                "version": 1, "action": selected["action"], "operation_id": operation_id,
                "arguments": {"member_id": member_id, **selected["settings"]}})

    def evaluate_decision(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        """Preview an operator-supplied projection without executing it.

        The trusted operator owns disclosure of the supplied data. Neither
        this method nor the backend discovers member content or changes the
        profile. In-scope execution is ``execute_decision``.
        """
        self._current(exact=True)
        if self._decision_model is None:
            raise RuntimeError("Core decision model is not configured")
        result = self._decision_model.evaluate(projection, candidates, purpose=purpose,
            snapshot_revision=snapshot_revision, policy_revision=policy_revision)
        self._current(exact=True)
        return result

    @owned_mutation
    def execute_decision(self, action, operation_id, *, actor, member_id=None, name=None, note=None,
                         reason=None, scope=None, expires_at_ns=None, intent=None,
                         request_id=None, reviewer_note=None, request=None, channel=None, stage_a_id=None):
        """Execute one in-scope approval, or refuse an excluded act.

        The decision backend is consulted only through its judgment port.
        Human birth commit runs serially after explicit human approval and
        commit re-check (with deterministic fallback when the backend is
        unavailable). Termination Stage B uses a model pass or a fully checked
        deterministic fallback, with stale snapshots rejected before commit.
        Confirmation and withdrawal must identify the original Stage A by its operation ID.
        No further human approval is added after an in-scope approval.
        """
        self._current(exact=True)
        result = self._decisions.execute(
            action, operation_id, actor=actor, member_id=member_id,
            name=name, note=note, reason=reason, scope=scope, expires_at_ns=expires_at_ns,
            intent=intent, request_id=request_id, reviewer_note=reviewer_note,
            request=request, channel=channel, stage_a_id=stage_a_id,
        )
        if action in {"submit_birth", "queue_birth", "precheck_birth", "commit_birth",
                      "withdraw_birth", "reject_birth", "stop_birth_clock"}:
            retained_id = request_id
            if retained_id is None and type(request) is dict:
                retained_id = request.get("request_id")
            if retained_id is None and action in {"submit_birth", "queue_birth"}:
                retained_id = operation_id
            self._sync_birth_retained(retained_id)
        if action == "reorder_birth_queue":
            self._sync_birth_records()
        self._current(exact=True)
        return result

    @owned_mutation
    def change_governance(self, action, operation_id, *, actor, value):
        """Allow only the named human to maintain first-version public governance."""
        self._current(exact=True)
        result = self._decisions.change_governance(action, operation_id, actor=actor, value=value)
        self._current(exact=True)
        return result

    def decision_status(self, member_id=None):
        """Read lifecycle controls without asking a decision backend."""
        self._current()
        return self._decisions.status(member_id)

    def _record_birth_creator(self, member_id, creator_human_id):
        resolved = self.humans.admin_id if creator_human_id in (None, self._principal) else creator_human_id
        self.humans.record_member_creator(member_id, resolved)

    def _check_disclosure_actor(self, member_id, actor):
        identifier(member_id)
        if actor is None:
            return True
        normalized = self._decisions._actor(actor)
        if normalized["kind"] == "human":
            return self._decisions._can_act_on_member(normalized, member_id)
        if normalized["kind"] == "member":
            return normalized["member_id"] == member_id
        return False

    def _active_member_ids(self):
        members, cursor = [], ""
        while True:
            page = self.members.execute(self.context, "list", {"cursor": cursor, "limit": 32}, None)
            if page.status != "known":
                break
            for item in page.result["members"]:
                if (item["identity_state"] == "registered"
                        and not self._decisions.is_terminated_sealed(item["member_id"])):
                    members.append(item["member_id"])
            cursor = page.result["next_cursor"]
            if not cursor:
                break
        return members

    def state_loss_disclosures(self, member_id, *, actor=None):
        """Read persisted non-private B46 state-loss disclosures for one member."""
        self._current()
        identifier(member_id)
        if not self._check_disclosure_actor(member_id, actor):
            return {"status": "rejected", "result": None, "reason": "member_unavailable"}
        observed = self.members.execute(self.context, "read", {"member_id": member_id}, None)
        if observed.status != "known":
            return {"status": "rejected", "result": None, "reason": "member_unavailable"}
        disclosures = self._decisions.state_loss_disclosures(member_id)
        intent = self._decisions.pending_state_loss()
        pending = intent is not None and member_id in intent["bindings"]
        return {
            "status": "known",
            "result": {
                "member_id": member_id,
                "disclosures": disclosures,
                "continued_after_total_state_loss": bool(disclosures),
                "continuation_state": "post_total_state_loss" if disclosures else "birth_initial",
                "is_fresh_birth": not disclosures and not pending,
                "recovery_pending": pending,
                "private_content": False,
            },
            "reason": None,
        }

    def inspect_private_state(self, member_id, *, actor=None):
        """Inspect one member's private runtime and memory stores without mutating disk."""
        self._current()
        identifier(member_id)
        if not self._check_disclosure_actor(member_id, actor):
            return {"status": "rejected", "result": None, "reason": "member_unavailable"}
        observed = self.members.inspect_private_state(self.context, member_id)
        if observed.status != "known":
            return {"status": "rejected", "result": None, "reason": observed.reason}
        identity_state = observed.result["identity_state"]
        runtime_status = observed.result["private_runtime"]
        termination_stage = self._decisions.termination_stage(member_id)
        b17_sealed = termination_stage == "sealed" or identity_state == "removed"
        continuation_permitted = identity_state == "registered" and termination_stage != "sealed"
        memory_kind, memory_profile = self._configured_memory_profile()
        memory_status = self._memory_health(memory_profile)
        stores = {state_loss.RUNTIME: runtime_status, state_loss.MEMORY: {**memory_status, "kind": memory_kind}}
        continuation_permitted = continuation_permitted and all(
            item["healthy"] or item["state"] in LOSS for item in stores.values())
        what_lost = state_loss.losses(stores)
        pending = self._decisions.pending_state_loss()
        recovering = pending is not None and member_id in pending["bindings"]
        disclosures = self._decisions.state_loss_disclosures(member_id)
        post_loss = bool(disclosures) or runtime_status.get("baseline") == "post_total_state_loss"
        return {
            "status": "known",
            "result": {
                "member_id": member_id,
                "identity_state": identity_state,
                "termination_stage": termination_stage,
                "b17_sealed": b17_sealed,
                "continuation_permitted": continuation_permitted,
                "stores": {name: {k: v for k, v in item.items() if k != "original"}
                           for name, item in stores.items()},
                "recovery_pending": recovering,
                "loss_detected": bool(what_lost),
                "what_lost": what_lost,
                "state_loss_disclosures": disclosures,
                "continued_after_total_state_loss": post_loss,
                "continuation_state": "post_total_state_loss" if post_loss else "birth_initial",
                "is_fresh_birth": not post_loss and not what_lost and not recovering,
                "private_content": False,
            },
            "reason": None,
        }

    @owned_mutation
    def continue_after_private_state_loss(self, member_id, operation_id=None):
        """Continue the same member after total private-state loss with explicit disclosure.

        Enforces B46 (same member_id continues, no termination, no new birth, explicit
        persisted disclosure of what_lost/detected_at_ns/continued_from, never forges
        birth-initial state) and B17 (Stage-B sealed or removed identities can never be
        revived or modified via this path).
        """
        self._current(exact=True)
        identifier(member_id)
        if operation_id is not None:
            identifier(operation_id)
        with _configuration_lock(self.root):
            self._current(exact=True)
            pending = self._decisions.pending_state_loss()
            if pending is not None:
                result = state_loss.resume(self, pending)
                if member_id == pending["member_id"] and operation_id == pending["operation_id"]:
                    return result
            with self._decisions.member_lock(member_id):
                result = state_loss.start(self, member_id, operation_id)
            self._current(exact=True)
            return result

    def _ensure_private_state_for_continuation(self, member_id):
        """Return an admission reason while state or its disclosure remains uncertain."""
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            return "invalid_arguments"
        if self._decisions.is_terminated_sealed(member_id):
            return "termination_committed"
        if self._decisions.blocks_admission(member_id):
            return "member_execution_held"
        inspected = self.inspect_private_state(member_id)
        if inspected["status"] != "known":
            return inspected["reason"]
        status = inspected["result"]
        if not status["continuation_permitted"]:
            return next((s["reason"] for s in status["stores"].values() if not s["healthy"]),
                        "private_state_unavailable")
        if status["loss_detected"] or status["recovery_pending"] or self.memories is None:
            result = self.continue_after_private_state_loss(member_id)
            if result["status"] != "known":
                return result["reason"]

    def _request_birth_admission(self, request_id):
        # Publish the approval and its storage charge at the same ledger revision.
        occupied, _ = self._decisions.births.retained_records([request_id])[request_id]
        self._resources.request_birth_admission(request_id, retained_bytes=occupied)

    def _sync_birth_retained(self, request_id):
        if type(request_id) is str and re.fullmatch(r"[0-9a-f]{32}", request_id):
            self._sync_birth_records([request_id])

    def _sync_birth_records(self, request_ids=None):
        # Release the lifecycle read lock before taking the resource writer.
        records = self._decisions.births.retained_records(request_ids)
        self._resources.reconcile_birth_records(records)

    @owned_mutation
    def submit_birth_request(self, request, *, actor):
        """Submit, precheck, and queue a structured human birth request."""
        self._current(exact=True)
        result = self._decisions.births.submit(request, actor=actor)
        if type(request) is dict:
            self._sync_birth_retained(request.get("request_id"))
        self._current(exact=True)
        return result

    @owned_mutation
    def precheck_birth_request(self, request_id, operation_id=None, *, actor):
        """Re-run precheck and queuing for a submitted birth request."""
        self._current(exact=True)
        result = self._decisions.births.precheck(request_id, actor=actor, operation_id=operation_id)
        self._sync_birth_retained(request_id)
        self._current(exact=True)
        return result

    @owned_mutation
    def approve_birth_request(self, request_id, operation_id=None, *, actor,
                              intent="approve_birth", **extra):
        """Explicitly approve and serially commit one queued birth request."""
        self._current(exact=True)
        result = self._decisions.births.commit(
            request_id, actor=actor, operation_id=operation_id, intent=intent, extra_fields=extra,
        )
        self._sync_birth_retained(request_id)
        self._current(exact=True)
        return result

    @owned_mutation
    def withdraw_birth_request(self, request_id, operation_id=None, *, actor):
        """Voluntarily withdraw an uncommitted birth request (human_cancelled)."""
        self._current(exact=True)
        result = self._decisions.births.withdraw(request_id, actor=actor, operation_id=operation_id)
        self._sync_birth_retained(request_id)
        self._current(exact=True)
        return result

    @owned_mutation
    def reject_birth_request(self, request_id, operation_id=None, *, actor, reason=None, **extra):
        """Explicitly reject a non-terminal birth request."""
        self._current(exact=True)
        result = self._decisions.births.reject(
            request_id, actor=actor, operation_id=operation_id, reason=reason, extra_fields=extra,
        )
        self._sync_birth_retained(request_id)
        self._current(exact=True)
        return result

    def _termination_reminder_status(self, member_id):
        # Do not mistake an in-flight delivery for a lost lifecycle write.
        with self._decisions._member_lock("termination:reminders"):
            return self.decision_status(member_id)

    @owned_mutation
    def _stop_reminder_clock(self, kind, target, operation_id, actor, sent_at, stage_a_id):
        """Apply a mailbox-verified reply only to the clock that was scanned."""
        self._current(exact=True)
        # Authorization may have changed while the worker fetched the page.
        self._resolve_human(actor.get("human_id"))
        if kind == "birth":
            result = self._decisions.births.stop_clock(
                target, actor=actor, operation_id=operation_id, channel="email_reply",
                scanned_sent_at=sent_at)
            self._sync_birth_retained(target)
        elif kind == "termination":
            result = self._decisions.stop_termination_clock(
                target, operation_id, actor=actor, channel="email_reply",
                stage_a_id=stage_a_id, scanned_sent_at=sent_at)
        else:
            raise ValueError("Unknown reminder kind")
        self._current(exact=True)
        return result

    @owned_mutation
    def stop_birth_clock(self, request_id, operation_id=None, *, actor, channel="in_reef"):
        """Stop the 7-day timeout clock without committing the birth request."""
        self._current(exact=True)
        result = self._decisions.births.stop_clock(
            request_id, actor=actor, channel=channel, operation_id=operation_id,
        )
        self._sync_birth_retained(request_id)
        self._current(exact=True)
        return result

    @owned_mutation
    def evaluate_birth_reminders(self):
        """Evaluate 24h reminder readiness, paused-mailbox waiting, and 7-day timeouts."""
        self._current(exact=True)
        pending = self._decisions.births.queued_ids()
        result = self._decisions.births.evaluate_reminders()
        self._sync_birth_records(pending)
        self._current(exact=True)
        return result

    @owned_mutation
    def evaluate_termination_reminders(self):
        """Evaluate Stage-A reminders after 1h initially or 24h after a clock stop, and 7-day withdrawals."""
        self._current(exact=True)
        result = self._decisions.evaluate_termination_reminders()
        self._current(exact=True)
        return result

    @owned_mutation
    def stop_termination_clock(self, member_id, operation_id=None, *, actor, channel="in_reef", stage_a_id=None):
        """Stop only the Stage-A timeout clock without committing Stage B."""
        self._current(exact=True)
        result = self._decisions.stop_termination_clock(
            member_id, operation_id, actor=actor, channel=channel, stage_a_id=stage_a_id,
        )
        self._current(exact=True)
        return result

    @owned_mutation
    def reorder_birth_queue(self, operation_id, *, actor, request_id=None):
        """Reorder non-terminal queued birth requests without creating members."""
        self._current(exact=True)
        result = self._decisions.births.reorder_queue(operation_id, actor=actor, request_id=request_id)
        self._sync_birth_records()
        self._current(exact=True)
        return result

    def birth_request_status(self, request_id=None, *, actor=None):
        """Read non-private birth-request state and stage events."""
        self._current()
        return self._decisions.births.status(request_id, actor=actor)

    def member_birth_options(self, member_id):
        """Return non-secret birth options for one active member."""
        self._current()
        identifier(member_id)
        refusal = self._member_birth_access_refusal(member_id)
        if refusal:
            return account_reply("rejected", reason=refusal)
        settings = member_birth_settings(self.profile)
        hardware, hardware_reason = resolve_hardware(self.profile, {})
        options = public_model_options(self.member_model_options(member_id))
        facts = self._member_birth_guardrail_facts(member_id, {
            "request_id": None,
            "vcpus": hardware["vcpus"] if hardware else self.profile["vcpus"],
            "memory_mb": hardware["memory_mb"] if hardware else self.profile["memory_mb"],
            "disk_mb": hardware["disk_mb"] if hardware else self.profile["disk_mb"],
            "model": options.get("current_model"),
            "reasoning_effort": options.get("current_reasoning_effort"),
        })
        cooldown_until = facts.get("cooldown_until_ns")
        now = facts.get("now_ns")
        return account_reply("known", {
            "models": options,
            "hardware": {
                "vcpus": {"minimum": 1, "maximum": settings["max_vcpus"], "default": self.profile["vcpus"]},
                "memory_mb": {"minimum": 128, "maximum": settings["max_memory_mb"], "default": self.profile["memory_mb"]},
                "disk_mb": {"minimum": self.profile["disk_mb"], "maximum": settings["max_disk_mb"],
                            "default": self.profile["disk_mb"]},
            },
            "pending": {
                "count": facts.get("pending_count", 0),
                "limit": settings["pending_limit"],
            },
            "cooldown": {
                "active": type(cooldown_until) is int and type(now) is int and now < cooldown_until,
                "until_ns": cooldown_until,
                "cooldown_ns": settings["cooldown_ns"],
            },
            "capacity": {
                "ready": facts.get("enrollment_admissible") is True
                         and facts.get("hardware_headroom") is True
                         and facts.get("port_block_available") is True
                         and facts.get("disk_copy_margin") is True
                         and not facts.get("storage_threshold_exceeded")
                         and not facts.get("host_frozen"),
                "enrollment_admissible": bool(facts.get("enrollment_admissible")),
                "reason": hardware_reason or facts.get("enrollment_reason") or facts.get("hardware_reason"),
            },
        })

    def member_birth_status(self, member_id, request_id=None):
        """Read one member's own birth requests without exposing other members."""
        self._current()
        identifier(member_id)
        refusal = self._member_birth_access_refusal(member_id)
        if refusal:
            return account_reply("rejected", reason=refusal)
        return self._decisions.births.member_status_view(member_id, request_id)

    def lookup_member_birth(self, member_id, operation_id):
        """Return the original member birth submission receipt."""
        self._current()
        identifier(member_id)
        identifier(operation_id)
        refusal = self._member_birth_access_refusal(member_id)
        if refusal:
            return account_reply("rejected", reason=refusal)
        return self._decisions.lookup_member_birth(member_id, operation_id)

    @owned_mutation
    def submit_member_birth(self, member_id, request, operation_id):
        """Submit a member-initiated birth after snapshotting the caller's model binding."""
        self._current(exact=True)
        identifier(member_id)
        identifier(operation_id)
        refusal = self._member_birth_access_refusal(member_id)
        if refusal:
            return account_reply("rejected", reason=refusal)
        if type(request) is not dict:
            return account_reply("rejected", reason="invalid_command")
        try:
            copied = json_copy(request, 32768)
        except (TypeError, ValueError, RecursionError):
            return account_reply("rejected", reason="invalid_command")
        excluded = excluded_member_birth_reason(copied)
        if excluded:
            return account_reply("rejected", reason=excluded)
        if copied.get("intent") != "create_member":
            return account_reply("rejected", reason="birth_intent_required")
        invalid = note_fields_valid(copied.get("display_name"), copied.get("initial_note"))
        if invalid:
            return account_reply("rejected", reason=invalid)
        hardware, hardware_reason = resolve_hardware(self.profile, copied)
        if hardware_reason:
            return account_reply("rejected", reason=hardware_reason)
        effort = copied["reasoning_effort"] if "reasoning_effort" in copied else _MEMBER_BIRTH_EFFORT_UNSET
        snapshot, model_reason = snapshot_requester_binding(
            self, member_id, model=copied.get("model"), reasoning_effort=effort,
        )
        if model_reason:
            return account_reply("rejected", reason=model_reason)
        creator = self.humans.member_creator(member_id)
        result = self._decisions.submit_member_birth(
            copied, member_id=member_id, creator_human_id=creator,
            hardware=hardware, snapshot=snapshot, operation_id=operation_id,
        )
        self._sync_birth_retained(copied.get("request_id"))
        self._current(exact=True)
        return result

    def _member_birth_access_refusal(self, member_id):
        if not self._member_available(member_id):
            return "member_unavailable"
        if self._decisions.is_terminated_sealed(member_id) or self._decisions.blocks_admission(member_id):
            return "member_sealed" if self._decisions.is_terminated_sealed(member_id) else "member_execution_held"
        creator = self.humans.member_creator(member_id)
        if not creator or not self.humans.is_active(creator):
            return "human_suspended"
        return None

    def _member_birth_guardrail_facts(self, member_id, row):
        settings = member_birth_settings(self.profile)
        request_id = row.get("request_id") if isinstance(row, dict) else None
        hardware = {
            "vcpus": row.get("vcpus") if isinstance(row, dict) else self.profile["vcpus"],
            "memory_mb": row.get("memory_mb") if isinstance(row, dict) else self.profile["memory_mb"],
            "disk_mb": row.get("disk_mb") if isinstance(row, dict) else self.profile["disk_mb"],
        }
        _, hardware_reason = resolve_hardware(self.profile, hardware)
        creator = self.humans.member_creator(member_id)
        capacity = self._check_birth_capacity()
        habitat = self.habitats.capacity(self.context)
        storage = habitat.get("storage") or {}
        ports = habitat.get("ports") or {}
        disk_bytes = int(hardware["disk_mb"] or self.profile["disk_mb"]) * 1048576
        free_bytes = storage.get("filesystem_free_bytes")
        disk_copy_margin = type(free_bytes) is int and free_bytes >= 2 * disk_bytes
        hardware_headroom = False
        hardware_capacity_reason = None
        try:
            with self._resources.launch_budget() as (peaks, workers):
                report, _ = self._capacity(
                    None, workers, peaks=peaks, launching=(hardware["memory_mb"], hardware["vcpus"]),
                )
                hardware_headroom = bool(report.get("available_slots"))
                if not hardware_headroom:
                    reasons = report.get("limiting_reasons") or []
                    hardware_capacity_reason = reasons[0] if reasons else "host_capacity_unavailable"
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            hardware_capacity_reason = "host_capacity_unavailable"
        now = self._decision_clock()
        cooldown_until = self._decisions.births.member_cooldown_until(member_id, settings["cooldown_ns"])
        model_reason = None
        if isinstance(row, dict) and row.get("credential_ref"):
            model_reason = self._revalidate_member_birth_snapshot(row)
        return {
            "requester_active": self._member_available(member_id),
            "requester_sealed": self._decisions.is_terminated_sealed(member_id),
            "root_human_active": bool(creator) and self.humans.is_active(creator),
            "host_frozen": self._resources.host_frozen(),
            "pending_count": self._decisions.births.member_pending_count(
                member_id, exclude_request_id=request_id,
            ),
            "pending_limit": settings["pending_limit"],
            "cooldown_until_ns": cooldown_until,
            "now_ns": now,
            "enrollment_admissible": bool(capacity.get("admissible")),
            "enrollment_reason": capacity.get("reason"),
            "max_members_per_human": settings["max_members_per_human"],
            "root_human_members": len(self.humans.members_for_creator(creator)) if creator else 0,
            "storage_threshold_exceeded": storage.get("storage_threshold_exceeded") is True,
            "disk_copy_margin": disk_copy_margin,
            "port_block_available": type(ports.get("available_blocks")) is int and ports["available_blocks"] >= 1,
            "hardware_headroom": hardware_headroom,
            "hardware_reason": hardware_reason or hardware_capacity_reason,
            "model_reason": model_reason,
        }

    def _revalidate_member_birth_snapshot(self, row):
        creator = row.get("creator_human_id")
        if not creator or not self.humans.is_active(creator):
            return "human_suspended"
        try:
            configured = self.connection(row["credential_ref"], actor_human_id=creator)
        except (PermissionError, ModelNotConfigured, ValueError, KeyError):
            return "credential_revalidation_failed"
        if configured.get("credential_ref"):
            return "credential_revalidation_failed"
        if self._connection_owner(configured) != creator:
            return "credential_revalidation_failed"
        account_id = row.get("account_id")
        if account_id:
            account = self._accounts.read().get("accounts", {}).get(account_id)
            if not isinstance(account, dict) or self._account_owner(account) != creator:
                return "account_binding_required"
            if row.get("account_ref") and account.get("account_ref") not in {None, row.get("account_ref")}:
                # Account records may omit account_ref; binding re-check uses expected_account_ref.
                binding_ref = row.get("account_ref")
                if binding_ref and account.get("account_ref") and account.get("account_ref") != binding_ref:
                    return "credential_revalidation_failed"
        return None

    def _member_birth_allocation(self, member_id):
        try:
            return self.habitats.allocation(self.context, member_id, allow_unallocated=True)
        except ValueError:
            return "preparing"

    def _startup_members(self):
        """Exclude partial births even between registry commit and creator recording."""
        births = self._decisions.births
        incomplete = births.incomplete_member_births()
        blocked = {row["member_id"] for row in incomplete}
        missing = {row["request_id"] for row in incomplete if row["member_id"] is None
                   and self._creation_intent(row["request_id"]) is None}
        pending = births.pending_initial_wakes()
        return {member: pending.get(member) for member in self._active_member_ids()
                if member not in blocked and not (
                    missing and self.members.creation_operation(self.context, member) in missing)}

    def _emit_member_birth_wake(self, member_id, operation_id):
        wake = {
            "state": "pending", "reason": None, "at_ns": self._decision_clock(),
            "operation_id": operation_id,
        }
        service = self._chat_service
        if service is None:
            self._startup_wakes[member_id] = wake
            return
        try:
            service.offer_birth_wake(member_id, wake)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            logging.getLogger(__name__).warning("Member birth wake deferred")

    def _start_member_birth(self, member_id, request_id, *, recorded):
        """Confirm this birth's own launch before publishing an initial invitation."""
        operation_id = member_birth_operation(request_id, "start")
        # A reservation can survive without a published runtime ID.
        original = self.habitats.reconcile_start(self.context, member_id, operation_id)
        allocation = self._member_birth_allocation(member_id)
        status, result, reason = original.status, original.result or {}, original.reason
        if (not recorded and status == "unknown" and reason == "operation_not_found"
                and allocation not in {None, "preparing"}
                and allocation.state == "ready" and allocation.start_id is None):
            started = self.execute("habitats", "start", {"member_id": member_id}, operation_id)
            status, result, reason = started["status"], started.get("result") or {}, started.get("reason")
            allocation = self._member_birth_allocation(member_id)
        runtime = result.get("habitat") or {}
        # Habitat can commit the running receipt before the birth store
        # records "started". A later shutdown of that same VM preserves it.
        if (status == "known" and result.get("operation_state") == "completed"
                and runtime.get("member_id") == member_id and runtime.get("state") == "running"
                and allocation not in {None, "preparing"}
                and allocation.state in {"running", "stopped"}
                and allocation.start_id and allocation.start_id == runtime.get("start_id")):
            return None
        return account_reply("rejected" if status == "rejected" else "unknown",
                             {"member_id": member_id, "pipeline_step": "allocated"},
                             reason or result.get("reason") or "member_birth_start_unconfirmed")

    @owned_mutation
    def _complete_member_birth(self, row):
        request_id = row["request_id"]
        creator = row["creator_human_id"]
        requester = row["requested_by_member_id"]
        revalidation = self._revalidate_member_birth_snapshot(row)
        if revalidation:
            return account_reply("rejected", reason=revalidation)
        arguments, reason = self._decisions.births._checked_draft(row)
        if reason:
            return account_reply("rejected", reason=reason)
        observed_member = self._lookup_birth_member(request_id, arguments)
        if observed_member.status == "known" and (observed_member.result or {}).get("member", {}).get("identity_state") == "registered":
            member_id = observed_member.result["member"]["member_id"]
        else:
            created = self._commit_birth_member(arguments["name"], arguments["initial_note"], request_id)
            member = (created.get("result") or {}).get("member") or {} if type(created) is dict else {}
            member_id = member.get("member_id")
            if (type(created) is not dict or created.get("status") != "known"
                    or type(member_id) is not str or member.get("identity_state") != "registered"):
                status = created.get("status") if type(created) is dict else "unknown"
                return account_reply(status if status in {"known", "rejected", "unknown"} else "unknown",
                                     reason=(created.get("reason") if type(created) is dict else None)
                                     or "birth_commit_incomplete")
        self._record_birth_creator(member_id, creator)
        self._decisions.births.mark_member_pipeline(request_id, "registered", member_id=member_id)

        revalidation = self._revalidate_member_birth_snapshot(row)
        if revalidation:
            return account_reply("rejected", {"member_id": member_id, "pipeline_step": "registered"}, revalidation)
        observed_brain = self._read_brain(member_id)
        brain = (observed_brain.get("result") or {}).get("brain") if observed_brain.get("status") == "known" else None
        if not isinstance(brain, dict) or brain.get("state") == "unbound":
            bound = self.bind_member_model_tier(
                member_id,
                credential_ref=row["credential_ref"],
                model=row["model"],
                reasoning_effort=row["reasoning_effort"] if row.get("reasoning_effort") is not None
                else _MEMBER_BIRTH_EFFORT_UNSET,
                operation_id=member_birth_operation(request_id, "bind"),
                account_id=row.get("account_id"),
                expected_account_ref=row.get("account_ref"),
                actor_human_id=creator,
            )
            if bound.get("status") != "known":
                return account_reply(bound.get("status") or "unknown",
                                     {"member_id": member_id, "pipeline_step": "registered"},
                                     bound.get("reason") or "member_birth_bind_failed")
        self._decisions.births.mark_member_pipeline(request_id, "bound", member_id=member_id)

        allocate_id = member_birth_operation(request_id, "allocate")
        observed_habitat = self._member_birth_allocation(member_id)
        if observed_habitat == "preparing":
            resumed = self.resume_allocation(member_id, allocate_id)
            if resumed.get("status") != "known":
                return account_reply(resumed.get("status") or "unknown",
                                     {"member_id": member_id, "pipeline_step": "bound"},
                                     resumed.get("reason") or "member_birth_allocate_failed")
            observed_habitat = self._member_birth_allocation(member_id)
        if observed_habitat is None:
            allocated = self.execute("habitats", "allocate", {
                "member_id": member_id,
                "vcpus": row["vcpus"],
                "memory_mb": row["memory_mb"],
                "disk_mb": row["disk_mb"],
            }, allocate_id)
            if allocated.get("status") != "known":
                observed_habitat = self._member_birth_allocation(member_id)
                if observed_habitat in {None, "preparing"}:
                    return account_reply(allocated.get("status") or "unknown",
                                         {"member_id": member_id, "pipeline_step": "bound"},
                                         allocated.get("reason") or "member_birth_allocate_failed")
        self._decisions.births.mark_member_pipeline(request_id, "allocated", member_id=member_id)

        failure = self._start_member_birth(member_id, request_id, recorded=row.get("pipeline_step") == "started")
        if failure is not None:
            return failure
        # Record the offer before handing it to the scheduler. A lost reply
        # or a later foreground lookup cannot authorize another handoff.
        wake_id = member_birth_operation(request_id, "wake")
        if self._decisions.births.mark_member_pipeline(
                request_id, "started", member_id=member_id, initial_wake_operation_id=wake_id):
            self._emit_member_birth_wake(member_id, wake_id)
        return account_reply("known", {
            "member_id": member_id,
            "pipeline_step": "started",
            "requested_by_member_id": requester,
            "creator_human_id": creator,
            "nested_virtualization": False,
            "startup_wake": self.startup_wake(member_id),
        })

    def read_birth_reviewer_note(self, request_id, *, actor):
        """Read the human-only restricted reviewer note for one birth request."""
        self._current()
        return self._decisions.births.read_reviewer_note(request_id, actor=actor)

    @owned_mutation
    def delete_birth_reviewer_note(self, request_id, operation_id, *, actor):
        """Explicitly delete a retained human-only reviewer note after commit."""
        self._current(exact=True)
        result = self._decisions.births.delete_reviewer_note(request_id, operation_id, actor=actor)
        self._sync_birth_retained(request_id)
        self._current(exact=True)
        return result

    @owned_mutation
    def delete_birth_record(self, request_id, operation_id, *, actor):
        """Explicitly delete a completed non-private birth workflow record."""
        self._current(exact=True)
        result = self._decisions.births.delete_record(request_id, operation_id, actor=actor)
        if result["status"] == "known" and (result.get("result") or {}).get("deleted") is True:
            self._resources.release_retained("birth_record", request_id)
            self._resources.cancel_birth_intent(request_id)
        self._current(exact=True)
        return result

    def _exit_storage(self, member_id):
        """Measure existing private records and actual sparse guest blocks."""
        identifier(member_id)
        private = self.root / "members" / "private" / member_id
        occupied = _opt_in_store_bytes(private)
        stores = opt_in_member_stores(self.root, member_id)
        occupied += _opt_in_store_bytes(stores["call_trace"])
        occupied += sum(_opt_in_store_bytes(path) for path in stores["workspace_snapshots"])
        guest = self.habitats.root / member_id
        usage = allocated_storage(guest) if os.path.lexists(guest) else 0
        return None if usage is None else occupied + usage

    def _retained_members(self):
        sealed = self._decisions.sealed_identities()
        for member in sealed:
            yield "sealed_member", member, self._exit_storage(member)
        for member in self.members.removed_identities(self.context) - sealed:
            yield "removed_member", member, self._exit_storage(member)

    def _retain_sealed_member(self, member_id, *, transaction=None):
        # A failure to measure a disk cannot grant continued access. The live
        # inventory refuses new retained growth against an unknown balance.
        self._resources.track_retained("sealed_member", member_id, self._exit_storage(member_id) or 0,
                                        transaction=transaction)

    def _release_sealed_member(self, member_id, *, transaction=None):
        self._resources.release_retained("sealed_member", member_id, transaction=transaction)

    def _check_birth_capacity(self):
        retained_reason = self._resources.retained_admission_reason(new_storage=_BIRTH_BYTES)
        if retained_reason is not None:
            return {"admissible": False, "reason": retained_reason,
                    "occupied_members": 0, "max_members": 0, "occupied_bytes": 0, "capacity_bytes": 0}
        observed = self.members.inspect_admission(self.context, storage_bytes=_BIRTH_BYTES)
        if observed.status != "known" or type(observed.result) is not dict:
            return {"admissible": False, "reason": observed.reason or "capacity_unavailable",
                    "occupied_members": 0, "max_members": 0, "occupied_bytes": 0, "capacity_bytes": 0}
        return observed.result

    def _registration_state(self, operation_id):
        observed = self._lookup_birth_member(operation_id)
        if observed.status == "known":
            return observed.result["member"]["identity_state"]
        if observed.reason != "operation_not_found":
            raise PermissionError("Cannot verify original member registration")
        return None

    def _check_final_birth_capacity(self, request_id):
        if self._registration_state(request_id) in {"preparing", "registered"}:
            return {"admissible": True, "reserved": True, "reason": None}
        capacity = self._check_birth_capacity()
        refusal = self._decisions.births.admission_refusal(request_id)
        if refusal is not None:
            return {"admissible": False, "reason": refusal}
        return capacity

    def _lookup_birth_member(self, request_id, arguments=None):
        if arguments is not None:
            if self._creation_intent(request_id) is not None:
                return Outcome("rejected", reason="operation_conflict")
            return self.members.inspect_creation(self.context, request_id, arguments)
        return self.members.lookup(self.context, request_id)

    def _commit_birth_member(self, name, note, operation_id):
        arguments = {"name": name, "initial_note": note, "storage_bytes": _BIRTH_BYTES}
        refusal = self.members.creation_refusal(arguments, operation_id)
        if refusal:
            return account_reply("rejected", reason=refusal)
        return self._resources.commit_birth(
            operation_id,
            inspect_capacity=lambda: self._check_final_birth_capacity(operation_id),
            commit=lambda: self._register_member(arguments, operation_id, birth=True),
        )

    def _registration_contention(self, pending, storage_bytes):
        # Previously reserved places already appear in registry occupancy.
        waiting = sum(self._registration_state(request_id) is None for request_id in pending)
        if not waiting:
            return None
        available = self.members.inspect_admission(self.context, storage_bytes=storage_bytes)
        if available.status != "known":
            return available.reason or "capacity_unavailable"
        view = available.result
        if self._resources.retained_admission_reason(new_storage=storage_bytes + waiting * _BIRTH_BYTES):
            return "birth_admission_priority"
        if (view["max_members"] is not None and view["max_members"] - view["occupied_members"] <= waiting
                or view["capacity_bytes"] is not None and
                view["capacity_bytes"] - view["occupied_bytes"] < storage_bytes + waiting * _BIRTH_BYTES):
            return "birth_admission_priority"
        return None

    def _direct_registration(self, arguments, operation_id):
        return self._resources.direct_registration(
            operation_id, arguments["storage_bytes"], identity_state=self._registration_state,
            competing=self._registration_contention)

    def _register_member(self, arguments, operation_id, *, birth=False):
        """Run only inside the final birth or direct registration gate."""
        intent = self._creation_intent(operation_id)
        if intent and (birth or intent["arguments_hash"] not in self.members.creation_hashes(arguments)):
            return account_reply("rejected", reason="operation_conflict")
        return self._operator.execute("members", {"version": 1, "action": "create",
            "arguments": arguments, "operation_id": operation_id})

    def _halt_member_execution(self, member_id):
        """Interrupt the current turn after a stop, suspension, or isolation.

        No active turn is an idle stop. A failure does not undo the control.
        """
        try:
            outcome = self.brain(member_id, "interrupt", operation_id=self._resources.fresh_id())
        except Exception:
            return "not_confirmed"
        if type(outcome) is not dict:
            return "not_confirmed"
        if outcome.get("reason") == "target_activity_not_active":
            return "idle"
        if outcome.get("status") == "known":
            return "interrupted"
        return "not_confirmed"

    def _registered_member(self, member_id):
        observed = self.members.execute(self.context, "read", {"member_id": member_id}, None)
        if observed.status != "known":
            return None
        member = observed.result["member"]
        if member["identity_state"] != "registered":
            return None
        return member

    def _lifecycle_closed(self, capability, action, arguments):
        if type(arguments) is not dict:
            return False
        member_id = arguments.get("member_id")
        if type(member_id) is not str or re.fullmatch(r"[0-9a-f]{32}", member_id) is None:
            return False
        watched = (capability == "members" and action == "activate"
                   or capability == "habitats" and action in _HABITAT_ADMISSIONS)
        return watched and self._decisions.blocks_admission(member_id)

    def _current(self, *, exact=False):
        current = self._profiles.read()
        if exact and current != self.profile:
            raise PermissionError("Core configuration changed")
        # Context policy is pinned by each new turn; changing it does not revoke
        # already delegated model or tool work. Every other profile field still
        # participates in the original execution authority check.
        if ({key: value for key, value in current.items() if key not in POLICIES}
                != {key: value for key, value in self.profile.items() if key not in POLICIES}):
            raise PermissionError("Core delegation changed")
        return current

    def _habitat_frozen(self, capability, action):
        return (capability == "habitats" and action in _HABITAT_ADMISSIONS
                and self._resources.host_frozen())

    def _operator_authority(self, context, capability, action, arguments, operation_id):
        self._current()
        if self._habitat_frozen(capability, action):
            return False
        if self._lifecycle_closed(capability, action, arguments):
            return False
        if (capability == "habitats" and action in _HABITAT_OFFLINE | {"release_ports"} and arguments
                and not disk_request_allowed(self, arguments["member_id"], operation_id)):
            return False
        return context == self.context and (
            capability in {"members", "brains", "habitats"} and action == "recovery_snapshot"
            or capability == "members" and action in {"create", "read", "list", "rename", "remove", "lookup", "expand_capacity", "capacity"}
            or capability == "habitats" and action in _HABITAT_MUTATIONS | {"read", "lookup", "preview_deployment"})

    def export_recovery(self, destination, operation_id, *, members, authorize):
        """Stage scoped critical data under explicit current memory-export rights."""
        from .recovery import export_recovery
        return export_recovery(self, destination, operation_id, members=members, authorize=authorize)

    def lookup_recovery(self, operation_id):
        """Observe the original capture; never replay an uncertain publication."""
        from .recovery import lookup_export
        return lookup_export(self, operation_id)

    def recovery_status(self):
        """Report local staging separately from verified external backup coverage."""
        from .recovery import recovery_status
        return recovery_status(self)

    def _save_profile(self, updated, *, migrate=False):
        """Caller holds the configuration lock. Validate before publication."""
        current = self._current(exact=True)
        self.profile = self._profiles.save(current, updated, validate_connections, migrate=migrate)

    def _stage_desktop_paths(self, destination):
        """Bind a freshly provisioned desktop profile to its final location."""
        with self.execution_owner(), _configuration_lock(self.root):
            image = self.root.parent / "debian.raw"
            if (self.profile["image"] != str(image)
                    or "local_desktop" in self.profile or os.path.lexists(destination.parent)):
                raise ValueError("Unexpected desktop installation state")
            self._save_profile({**self.profile, "local_desktop": 1,
                                "image": str(destination.parent / image.name)})

    def migrate_connections(self):
        """Verify and import legacy connection state with exclusive offline ownership."""
        with self.execution_owner(), _configuration_lock(self.root):
            self._save_profile(self.profile, migrate=True)
            return {"connections": len(self._connection_ids()),
                    "bindings": len(self.profile.get("member_connections", {})),
                    "unresolved_legacy_models": context_policies.unresolved(self.profile)}

    @staticmethod
    def _request_source(profile, connection_id):
        policies = profile.get("request_policies", {})
        if connection_id in policies:
            return connection_id
        parent = profile.get("connections", {}).get(connection_id, {}).get("credential_ref")
        return parent if parent in policies else None

    @classmethod
    def _request_policy(cls, profile, connection_id):
        source = cls._request_source(profile, connection_id)
        entry = profile.get("request_policies", {}).get(source)
        if entry is None:
            initial = profile["budgets"]["timeout_seconds"]
            return ModelRequestPolicy(first_response_seconds=initial, idle_seconds=initial)
        if type(entry) is not dict:
            raise ValueError("Invalid stored request policy")
        try:
            return ModelRequestPolicy(**entry)
        except TypeError:
            raise ValueError("Invalid model request settings") from None

    def _turn_execution(self, profile, connection_id, selected):
        # Keep legacy connection fingerprints intact. Resolve policy only for
        # new turns, independently of the member's model or access method.
        execution = {"execution_limits": {"max_context_bytes": MODEL_REQUEST_MAX_BYTES,
            "max_total_tokens": None, "max_model_steps": None, "max_elapsed_seconds": None,
            "max_tool_calls": None}}
        catalog_output = context_policies.catalog_output_tokens(selected)
        protocol = protocol_for(profile["connections"][connection_id], self._api_key_providers)
        output = default_output_tokens(protocol)
        if profile.get("synthetic_memory") is not None:
            # This isolated profile has an explicit finite local input ceiling even
            # without provider metadata. It does not certify a provider window.
            budget = InputBudgetPolicy(32768, 4096)
            if selected:
                policy = selected[0]
                # A provider maximum can span the whole window. An actual
                # reservation must still leave room for the request.
                fallback = min(4096, policy.context_window_tokens // 4)
                reserve = catalog_output or fallback
                if "catalog" in selected[1] or policy.context_window_tokens - reserve < 512:
                    reserve = min(reserve, fallback)
                budget = InputBudgetPolicy(policy.context_window_tokens, reserve,
                    max_input_tokens=policy.max_input_tokens)
            execution["input_budget"] = budget
            output = budget.response_allowance_tokens
        # A catalog maximum is a sizing hint only when the adapter sends
        # no output allowance. Never introduce a token limit for that route.
        request = self._request_policy(profile, connection_id)
        execution["request_policy"] = request.resolved(output or catalog_output)
        return execution

    def effective_policy(self, connection_id, *, actor_human_id=None):
        """Expose the limits for a new turn without probing an endpoint or opening credentials."""
        route = self.connection(connection_id, actor_human_id=actor_human_id)
        current = self._current()
        request = self._request_policy(current, connection_id)
        selected = context_policies.selected(current, connection_id)
        execution = self._turn_execution(current, connection_id, selected)
        resolved = execution["request_policy"]
        budget = execution.get("input_budget")
        context = None
        if selected:
            policy = selected[0]
            context = {**asdict(policy), "usable_tokens": policy.usable_tokens,
                       "trigger_tokens": policy.trigger_tokens}
        protocol = protocol_for(route, self._api_key_providers)
        output = budget.response_allowance_tokens if budget else default_output_tokens(protocol)
        limits = {**execution["execution_limits"], "max_context_bytes": request.max_request_bytes,
                  "max_response_bytes": resolved.max_response_bytes, "max_event_bytes": resolved.max_event_bytes,
                  "max_result_bytes": resolved.max_result_bytes, "max_output_tokens": output}
        return {"connection_id": connection_id, "model": route["model"], "request": asdict(request),
                "reasoning_effort": effective_effort(route, protocol),
                "context": context, "window_override": current.get("context_windows", {}).get(connection_id),
                "effective": limits,
                "sources": {"request": self._request_source(current, connection_id),
                            "context": context_policies.origin(current, connection_id),
                            "output": "input_budget" if budget else ("adapter" if output else "provider")},
                "legacy_turn_limits": {k: v for k, v in current["budgets"].items() if k != "timeout_seconds"}}

    def request_policy(self, connection_id):
        """Read configured fields. Automatic response budgets stay unset until turn creation."""
        self.connection(connection_id)
        return asdict(self._request_policy(self._current(), connection_id))

    @owned_mutation
    def configure_request(self, connection_id, **changes):
        """Patch a single route for new inferences without changing its binding."""
        with _configuration_lock(self.root):
            original = self._current(exact=True)
            self.connection(connection_id)
            current = asdict(self._request_policy(original, connection_id))
            if not changes or changes.keys() - current.keys():
                raise ValueError("Select request policy fields to update")
            policy = ModelRequestPolicy(**{**current, **changes})
            policies = dict(original.get("request_policies", {}))
            policies[connection_id] = asdict(policy)
            self._save_profile({**original, "request_policies": policies})
        return asdict(policy)

    def _request_limits(self, connection_id, factory=None):
        current = self._current()
        selected = context_policies.selected(current, connection_id)
        policy = self._turn_execution(current, connection_id, selected)["request_policy"]
        limits = {"timeout_seconds": policy.first_response_seconds}
        if policy.max_request_bytes != MODEL_REQUEST_MAX_BYTES:
            limits["max_context_bytes"] = policy.max_request_bytes
        response = {"max_response_bytes": policy.max_response_bytes, "max_event_bytes": policy.max_event_bytes,
                    "max_result_bytes": policy.max_result_bytes}
        if factory is not None:
            response = _supported_keywords(factory, response)
        limits.update(response)
        return limits

    def compaction_status(self):
        """Read trusted context policy without opening credentials or a guest."""
        return context_policies.status(self._current())

    def _discover_context(self, key):
        return self.model_access(key).context_limits(self.profile["connections"][key]["model"])

    @owned_mutation
    def refresh_compaction(self):
        """Discover each connection separately, retaining previously verified choices."""
        original = self._current(exact=True)
        if not self._connection_ids(original):
            raise ModelNotConfigured()

        updated, report = context_policies.refresh(original, self._discover_context)
        self._publish_context(original, updated)
        return report

    def _publish_context(self, original, updated):
        with _configuration_lock(self.root):
            if self._current(exact=True) != original:
                raise PermissionError("Core configuration changed during context discovery")
            self._save_profile(updated)

    @owned_mutation
    def configure_compaction(self, *, policy=context_policies.AUTO, context_window_overrides=None,
                             connection_id=None, connection_window_overrides=None):
        """Update only selected connections. The legacy all-route update stays atomic."""
        original = self._current(exact=True)
        keys = self._connection_ids(original)
        if connection_id is not None:
            self.connection(connection_id)
            keys = [connection_id]
        if policy is not None and not keys:
            raise ModelNotConfigured()

        updated = context_policies.update(original, policy, context_window_overrides, keys,
                                          self._discover_context, connection_window_overrides)
        self._publish_context(original, updated)
        return self.compaction_status()

    @owned_mutation
    def expand_capacity(self, max_members, operation_id):
        """Grow an explicit enrollment policy without changing resource supply."""
        if type(max_members) is not int or max_members < 1:
            raise ValueError("Invalid core capacity")
        return self._set_enrollment(max_members, operation_id, replace=False)

    @owned_mutation
    def set_enrollment_limit(self, max_members, operation_id):
        """Set or clear an operator ceiling. Never evict an existing member."""
        return self._set_enrollment(max_members, operation_id, replace=True)

    def _set_enrollment(self, max_members, operation_id, *, replace):
        with self._resources.enrollment_change(), _configuration_lock(self.root):
            self._current(exact=True)
            outcome = self.members.set_enrollment(self.context, max_members, operation_id, replace=replace)
            if outcome.status == "known":
                current = self.members.inspect_capacity(self.context)
                if current.status != "known":
                    return account_reply("unknown", reason="capacity_reconciliation_required")
                self._save_profile({**self.profile, "memory_slots": self._memory_slots(),
                                    "max_members": current.result["capacity"]["max_members"]})
            return {"status": outcome.status, "reason": outcome.reason, "result": outcome.result}

    def register_deepseek(self, connection_id="deepseek-flash", *, model=None, reasoning_effort="max"):
        """Register the built-in DeepSeek row. The default model remains deepseek-flash."""
        return self.register_api_key(connection_id, "DeepSeek", model=model, reasoning_effort=reasoning_effort)

    def register_local(self, connection_id, *, model, provider="Ollama", endpoint=None,
                       reasoning_effort=None):
        """Register a loopback unauthenticated local model connection (``auth_method='none'``)."""
        if endpoint is not None and provider in {"Custom", "custom"}:
            return self.register_api_key(
                connection_id, "Custom", model=model, reasoning_effort=reasoning_effort,
                endpoint=endpoint, protocol="openai-chat", auth_method="none",
            )
        return self.register_api_key(
            connection_id, provider, model=model, reasoning_effort=reasoning_effort,
            endpoint=endpoint, auth_method="none",
        )

    def _resolve_human(self, actor_human_id=None):
        if actor_human_id is None:
            return self.humans.admin_id
        if not self.humans.is_active(actor_human_id):
            raise PermissionError("human_not_authorized")
        return actor_human_id

    def _connection_owner(self, configured):
        return configured.get("owner_human_id") or self.humans.admin_id

    def _account_owner(self, account):
        return account.get("owner_human_id") or self.humans.admin_id

    def _account_dir(self, account):
        owner = self._account_owner(account)
        if self.humans.is_admin(owner):
            return account_directory(self.root, account["account_id"])
        return account_directory(self.root, account["account_id"], owner_human_id=owner)

    def _credentials_root(self, connection_id, configured):
        credential_id = configured.get("credential_ref") or connection_id
        owner = self._connection_owner(configured)
        if self.humans.is_admin(owner):
            return self.root / "credentials" / credential_id
        return self.root / "humans" / owner / "credentials" / credential_id

    @owned_mutation
    def register_api_key(self, connection_id, provider, *, model=None, reasoning_effort=None,
                         endpoint=None, protocol=None, auth_method=None, allow_env=False,
                         actor_human_id=None):
        """Register one preset or Custom connection without reading a key or calling the provider.

        Built-in presets accept either their provider name or lowercase ``service_id``.
        Presets without a ``default_model`` require an explicit ``model``.
        ``Custom`` connections require a validated HTTPS or loopback endpoint (loopback
        only when ``auth_method="none"``) and an explicit protocol.
        """
        owner_id = self._resolve_human(actor_human_id)
        is_admin = self.humans.is_admin(owner_id)
        if type(connection_id) is not str or _CONNECTION_ID.fullmatch(connection_id) is None:
            raise ValueError("Invalid core provider configuration")
        if type(allow_env) is not bool:
            raise ApiKeyRegistrationError("invalid_api_auth", "Invalid environment credential flag")
        if not is_admin and allow_env:
            raise ApiKeyRegistrationError("env_credential_not_permitted",
                                          "Only the permanent administrator may enable environment credentials")
        if type(provider) is str and provider.strip().lower() == "custom":
            configured = {"provider": "Custom", "protocol": "openai-chat" if protocol is None else protocol,
                          "auth_method": "api_credentials" if auth_method is None else auth_method,
                          "model": model, "endpoint": endpoint}
        else:
            row = find_service(provider, self._api_key_providers)
            if row is None:
                raise ApiKeyRegistrationError("unknown_api_provider", "Unknown API provider")
            if protocol is not None and protocol != row.protocol:
                raise ApiKeyRegistrationError("invalid_api_protocol", "Preset protocol cannot be overridden")
            configured = {"provider": row.provider, "auth_method": row.auth_method if auth_method is None else auth_method,
                          "model": row.default_model if model is None else model,
                          "endpoint": row.endpoint if endpoint is None else endpoint}
        configure_effort(configured, self._api_key_providers, reasoning_effort)
        if allow_env:
            configured["allow_env"] = True
        if not is_admin and (configured["auth_method"] == "none" or loopback_endpoint(configured["endpoint"])):
            raise ApiKeyRegistrationError("loopback_endpoint_not_permitted",
                                          "Only the permanent administrator may register local loopback endpoints")
        validate_api_route(configured, self._api_key_providers)
        if not is_admin:
            configured["owner_human_id"] = owner_id
        with _configuration_lock(self.root):
            self._current()
            connections = dict(self.profile.get("connections", {}))
            if connection_id in connections:
                if connections[connection_id] != configured:
                    saved = self.connection(connection_id, actor_human_id=owner_id)
                    raise ConnectionConflict(saved, self._api_key_providers)
                return {"connection_id": connection_id, **configured}
            connections[connection_id] = configured
            self._save_profile({**self.profile, "connections": connections})
        return {"connection_id": connection_id, **configured}

    def _connection_ids(self, profile=None, *, owner_human_id=None):
        profile = self.profile if profile is None else profile
        configured = profile.get("connections", {})
        if type(configured) is not dict:
            raise ValueError("Invalid core provider configuration")
        if owner_human_id is None:
            return list(configured.keys())
        return [cid for cid, route in configured.items() if self._connection_owner(route) == owner_human_id]

    def _default_connection_id(self, profile=None, *, owner_human_id=None):
        """Optional fallback connection used when a new member omits ``connection_id``."""
        profile = self.profile if profile is None else profile
        if owner_human_id is not None and not self.humans.is_admin(owner_human_id):
            defaults = profile.get("human_defaults", {})
            explicit = defaults.get(owner_human_id)
            if explicit is None:
                return None
            if (type(explicit) is not str or _CONNECTION_ID.fullmatch(explicit) is None
                    or explicit not in profile.get("connections", {})):
                raise ValueError("Invalid default model connection")
            return explicit
        if "default_connection" not in profile:
            return None
        explicit = profile["default_connection"]
        if (type(explicit) is not str or _CONNECTION_ID.fullmatch(explicit) is None
                or explicit not in profile.get("connections", {})):
            raise ValueError("Invalid default model connection")
        return explicit

    def default_connection(self, *, actor_human_id=None):
        """Id of the optional fallback connection, or None when none is configured."""
        self._current()
        owner_id = self._resolve_human(actor_human_id)
        return self._default_connection_id(owner_human_id=owner_id)

    def registered_connection_ids(self, *, actor_human_id=None):
        """Registered connection ids in insertion order."""
        self._current()
        if actor_human_id is None:
            return self._connection_ids()
        owner_id = self._resolve_human(actor_human_id)
        return self._connection_ids(owner_human_id=owner_id)

    @owned_mutation
    def set_default_connection(self, connection_id=None, *, clear=False, actor_human_id=None):
        """Point new members at a registered fallback connection, or clear that choice."""
        owner_id = self._resolve_human(actor_human_id)
        is_admin = self.humans.is_admin(owner_id)
        if clear is not (connection_id is None):
            raise ValueError("Choose one default connection or clear it")
        with _configuration_lock(self.root):
            self._current(exact=True)
            if clear:
                if is_admin:
                    updated = {key: value for key, value in self.profile.items() if key != "default_connection"}
                else:
                    defaults = dict(self.profile.get("human_defaults", {}))
                    defaults.pop(owner_id, None)
                    updated = {**self.profile, "human_defaults": defaults}
                self._save_profile(updated)
                return {"state": "not_configured", "connection_id": None}
            configured = self.connection(connection_id, actor_human_id=owner_id)
            if is_admin:
                updated = {**self.profile, "default_connection": connection_id}
            else:
                defaults = dict(self.profile.get("human_defaults", {}))
                defaults[owner_id] = connection_id
                updated = {**self.profile, "human_defaults": defaults}
            self._save_profile(updated)
        return {
            "state": "configured", "connection_id": connection_id,
            "provider": configured["provider"], "auth_method": configured["auth_method"],
            "model": configured["model"],
        }

    def _route(self, member_id, brain):
        """Resolve a member route. None means no model is configured."""
        bound = brain.get("connection") if type(brain) is dict else None
        connection_id = bound["connection_id"] if bound else self._member_connection(member_id)
        if connection_id is None:
            return None
        try:
            return self.connection(connection_id)
        except ModelNotConfigured:
            return None

    def connection(self, connection_id, *, actor_human_id=None):
        self._current()
        if type(connection_id) is not str or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", connection_id) is None:
            raise PermissionError("Registered model connection unavailable")
        connections = self.profile.get("connections", {})
        configured = connections.get(connection_id)
        if not isinstance(configured, dict):
            raise PermissionError("Registered model connection unavailable")
        if actor_human_id is not None:
            owner_id = self._resolve_human(actor_human_id)
            if self._connection_owner(configured) != owner_id:
                raise PermissionError("Registered model connection unavailable")
        if "credential_ref" in configured:
            ref = configured["credential_ref"]
            parent = connections.get(ref) if type(ref) is str else None
            if (ref == connection_id or not isinstance(parent, dict) or "credential_ref" in parent
                    or parent.get("owner_human_id") != configured.get("owner_human_id")
                    or parent.get("provider") != configured.get("provider")
                    or parent.get("auth_method") != configured.get("auth_method")
                    or parent.get("endpoint") != configured.get("endpoint")
                    or parent.get("protocol") != configured.get("protocol")
                    or bool(parent.get("allow_env", False)) != bool(configured.get("allow_env", False))):
                raise PermissionError("Registered model connection unavailable")
        return _checked_connection(connection_id, configured, self._api_key_providers,
                                   admin=self.humans.is_admin(self._connection_owner(configured)))

    def connections_snapshot(self, *, actor_human_id=None):
        """Non-secret overview of registered connections, readiness, and available presets."""
        self._current()
        owner_id = self._resolve_human(actor_human_id)
        is_admin = self.humans.is_admin(owner_id)
        default_id = self._default_connection_id(owner_human_id=owner_id)
        # Connection readiness does not depend on listing every member binding.
        oauth_accounts = [item for item in self._accounts.read()["accounts"].values()
                          if self._account_owner(item) == owner_id]
        codex_checks = []
        verified_providers = set()
        for item in oauth_accounts:
            provider = item.get("provider", "OpenAI")
            if self._codex.applies(item):
                if is_admin and item.get("codex_linked"):
                    codex_checks.append(self._codex.summary(item))
                continue
            if item.get("state") != "verified" or provider in verified_providers:
                continue
            # Signing out preserves the verified identity and member binding.
            if provider in CODING_PROVIDERS:
                base = (self.root / "accounts" / item["account_id"] if is_admin
                        else self.root / "humans" / owner_id / "accounts" / item["account_id"])
                if not ClientProfile.saved(base / CODING_PROVIDERS[provider].slug):
                    continue
            verified_providers.add(provider)
        items, unavailable = [], []
        for connection_id in self._connection_ids(owner_human_id=owner_id):
            try:
                configured = self.connection(connection_id, actor_human_id=owner_id)
            except (PermissionError, ModelNotConfigured):
                unavailable.append({"connection_id": connection_id, "reason": "connection_unavailable"})
                continue
            auth_method = configured["auth_method"]
            proto = "codex-cli" if auth_method == "oauth" else (
                protocol_for(configured, self._api_key_providers) or "")
            if auth_method == "oauth":
                oauth_verified = configured["provider"] in verified_providers
                available = self._codex.available if configured["provider"] == "OpenAI" else bool(self._copilot_python)
                if configured["provider"] == COPILOT:
                    proto = "copilot-sdk"
                elif configured["provider"] in CODING_PROVIDERS:
                    proto = CODING_PROVIDERS[configured["provider"]].protocol
                    available = configured["provider"] in self._coding_clients
                state = "ready" if oauth_verified else "auth_required"
                source = "oauth" if oauth_verified else ""
                if configured["provider"] == "OpenAI" and self._codex.enabled and codex_checks:
                    issues = [self._codex.issue(check, configured) for check in codex_checks]
                    state = "ready" if None in issues else issues[0]
                    source = "codex_cli"
                credential = {"state": state if available else "adapter_unavailable",
                              "source": source, "ready": available and state == "ready",
                              "saved": oauth_verified, "variable": ""}
            elif auth_method == "none":
                credential = {"state": "ready", "source": "none", "ready": True, "saved": False, "variable": ""}
            else:
                try:
                    access = self.model_access(connection_id)
                    if hasattr(access, "credential_status"):
                        credential = access.credential_status()
                    else:
                        ready = access.status().get("state") == "ready"
                        credential = {"state": "ready" if ready else "auth_required",
                                      "source": "saved" if ready else "", "ready": ready,
                                      "saved": ready, "variable": ""}
                except Exception:
                    credential = {"state": "auth_required", "source": "", "ready": False,
                                  "saved": False, "variable": ""}
            entry = {
                "connection_id": connection_id,
                "provider": configured["provider"],
                "protocol": proto,
                "catalog_supported": catalog_supported(proto, configured["endpoint"]),
                "auth_method": auth_method,
                "model": configured["model"],
                "reasoning_effort": effective_effort(configured, proto),
                "legacy_effort_ignored": ("reasoning_effort" in configured
                                          and effective_effort(configured, proto) is None),
                "allow_env": bool(configured.get("allow_env", False)),
                "is_default_fallback": connection_id == default_id,
                "credential": credential,
            }
            if "credential_ref" in configured:
                entry["credential_ref"] = configured["credential_ref"]
            items.append(entry)
        presets = preset_catalog(self._api_key_providers, copilot=bool(self._copilot_python),
                                 coding_clients=self._coding_clients,
                                 codex=self._codex.available if is_admin else False)
        if not is_admin:
            presets = [p for p in presets if p.get("auth_method") != "none"]
        return {
            "connections": items,
            "unavailable_connections": unavailable,
            "default_connection": default_id,
            "presets": presets,
        }

    def set_api_key(self, connection_id, value, *, create_only=False, actor_human_id=None):
        """Install an operator-supplied API key for a registered API-key connection."""
        owner_id = self._resolve_human(actor_human_id)
        configured = self.connection(connection_id, actor_human_id=owner_id)
        if "credential_ref" in configured:
            raise ValueError("Derived connections share their parent credential")
        if configured["auth_method"] != "api_credentials":
            raise ValueError("An API-key connection is required")
        access = self.model_access(connection_id)
        status = access.set_key(value, create_only=True) if create_only else access.set_key(value)
        return {**configured, **status}

    def remove_api_key(self, connection_id, *, actor_human_id=None):
        """Remove the saved API key for a registered API-key connection."""
        owner_id = self._resolve_human(actor_human_id)
        configured = self.connection(connection_id, actor_human_id=owner_id)
        if "credential_ref" in configured:
            raise ValueError("Derived connections share their parent credential")
        if configured["auth_method"] != "api_credentials":
            raise ValueError("An API-key connection is required")
        access = self.model_access(connection_id)
        status = access.remove_key()
        return {**configured, **status}

    def check_codex(self, account_id, *, link=False, actor_human_id=None):
        """Verify or explicitly link the Core operator's Codex CLI account."""
        owner_id = self._resolve_human(actor_human_id)
        if not self.humans.is_admin(owner_id):
            raise PermissionError("codex_admin_only")
        return self._codex.check(account_id, link=link)

    def logout_account(self, account_id, *, actor_human_id=None):
        """Disconnect a registration. The host CLI keeps its own login."""
        self._current()
        owner_id = self._resolve_human(actor_human_id)
        account = self._accounts.account(self._accounts.read(), account_id)
        if self._account_owner(account) != owner_id:
            raise PermissionError("Registered account unavailable")
        if self._codex.applies(account):
            return self._codex.disconnect(account_id)
        return self.account_access(account_id).logout()

    @owned_mutation
    def register_openai(self, connection_id, *, model, reasoning_effort="max", actor_human_id=None):
        """Register an immutable Codex CLI model selection. account availability is separate."""
        owner_id = self._resolve_human(actor_human_id)
        if not self.humans.is_admin(owner_id):
            raise PermissionError("codex_admin_only")
        if (type(connection_id) is not str or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", connection_id) is None
                or type(model) is not str
                or not valid_model_name(model)
                or type(reasoning_effort) is not str
                or reasoning_effort not in {"none", "minimal", "low", "medium", "high", "xhigh", "max"}):
            raise ValueError("Invalid OAuth model configuration")
        return self._save_subscription(connection_id, {"provider": "OpenAI", "auth_method": "oauth",
            "model": model, "endpoint": "", "reasoning_effort": reasoning_effort})

    @owned_mutation
    def register_copilot(self, connection_id, *, model, actor_human_id=None):
        """Register a model served only by the optional host-side Copilot adapter."""
        owner_id = self._resolve_human(actor_human_id)
        if not self._copilot_python:
            raise PermissionError("Copilot adapter unavailable")
        if (type(connection_id) is not str or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", connection_id) is None
                or not valid_model_name(model)):
            raise ValueError("Invalid Copilot model configuration")
        configured = {"provider": COPILOT, "auth_method": "oauth", "model": model, "endpoint": ""}
        if not self.humans.is_admin(owner_id):
            configured["owner_human_id"] = owner_id
        return self._save_subscription(connection_id, configured)

    @owned_mutation
    def register_coding_cli(self, connection_id, *, provider, model, actor_human_id=None):
        """A coding subscription selects one host client and an explicit model."""
        owner_id = self._resolve_human(actor_human_id)
        if (type(connection_id) is not str or not _CONNECTION_ID.fullmatch(connection_id)
                or not accepts_model(provider, model) or provider not in self._coding_clients):
            raise ValueError("Invalid coding subscription configuration")
        configured = {"provider": provider, "auth_method": "oauth", "model": model, "endpoint": ""}
        if not self.humans.is_admin(owner_id):
            configured["owner_human_id"] = owner_id
        return self._save_subscription(connection_id, configured)

    def _save_subscription(self, connection_id, configured):
        with _configuration_lock(self.root):
            self._current()
            connections = dict(self.profile.get("connections", {}))
            if connection_id in connections and connections[connection_id] != configured:
                raise PermissionError("An existing provider configuration cannot be replaced")
            connections[connection_id] = configured
            self._save_profile({**self.profile, "connections": connections})
        return {"connection_id": connection_id, **configured}

    @owned_mutation
    def register_account(self, alias, operation_id, *, provider=None, actor_human_id=None):
        """Create a credential-free registration; signing in is a separate action."""
        owner_id = self._resolve_human(actor_human_id)
        is_admin = self.humans.is_admin(owner_id)
        identifier(operation_id)
        if (type(alias) is not str or not 1 <= len(alias.strip()) <= 80
                or alias != alias.strip() or not all(char.isprintable() for char in alias)):
            raise ValueError("An account alias must contain 1 to 80 printable characters")
        arguments = {"action": "register_account", "alias": alias}
        if not is_admin:
            arguments["owner_human_id"] = owner_id
        if provider is not None:
            if type(provider) is not str or provider not in SUBSCRIPTION_PROVIDERS:
                raise ValueError("Unsupported subscription provider")
            arguments["provider"] = provider
        if not is_admin and (provider is None or provider == "OpenAI"):
            return account_reply("rejected", reason="codex_admin_only")
        with _configuration_lock(self.root):
            self._current()
            value = self._accounts.read()
            prior = self._accounts.receipt(value, operation_id, arguments)
            if prior is not None:
                return prior
            if not self._accounts.can_admit(value):
                return account_reply("rejected", reason="account_storage_headroom")
            if provider == COPILOT and not self._copilot_python:
                return account_reply("rejected", reason="copilot_adapter_unavailable")
            if provider in CODING_PROVIDERS and provider not in self._coding_clients:
                return account_reply("rejected", reason="coding_cli_unavailable")
            account_id = uuid4().hex
            account = {"account_id": account_id, "alias": alias, "state": "unverified",
                       "account_ref": None, "canonical_account_id": account_id}
            if provider is not None:
                account["provider"] = provider
            if not is_admin:
                account["owner_human_id"] = owner_id
            value["accounts"][account_id] = account
            response = account_reply("known", {"account": account})
            self._accounts.record(value, operation_id, arguments, response)
            self._accounts.write(value)
            return response

    def account_access(self, account_id, *, actor_human_id=None):
        """Trusted access to a provider-managed device login."""
        self._current()
        account = self._accounts.account(self._accounts.read(), account_id)
        if actor_human_id is not None:
            owner_id = self._resolve_human(actor_human_id)
            if self._account_owner(account) != owner_id:
                raise PermissionError("Registered account unavailable")
        if account.get("provider") in CODING_PROVIDERS:
            return self._coding_access(account["provider"], account_id, account["account_ref"], (),
                                       account_root=self._account_dir(account))
        if account.get("provider") == COPILOT:
            if not self._copilot_python:
                raise PermissionError("Copilot adapter unavailable")
            return CopilotAccess(self._account_dir(account), python=self._copilot_python,
                expected_ref=account["account_ref"], members=self.members, context=self.context, models=())
        if self._codex.applies(account):
            raise PermissionError("Use the registered Codex subscription check")
        return self._model_access_factory(self._account_dir(account),
            members=self.members, context=self.context, models=(),
            timeout_seconds=self.profile["budgets"]["timeout_seconds"])

    @owned_mutation
    def verify_account(self, account_id, *, actor_human_id=None):
        """Associate a verified provider identity without copying any credentials."""
        account_snapshot = self._accounts.account(self._accounts.read(), account_id)
        if actor_human_id is not None:
            owner_id = self._resolve_human(actor_human_id)
            if self._account_owner(account_snapshot) != owner_id:
                raise PermissionError("Registered account unavailable")
        if self._codex.applies(account_snapshot):
            if not self.humans.is_admin(self._account_owner(account_snapshot)):
                raise PermissionError("codex_admin_only")
            linked = self._codex.check(account_id, link=True)
            if linked["status"] != "known":
                raise PermissionError(linked["reason"])
            return linked["result"]["account"]
        identity = self.account_access(account_id).identity()
        if (type(identity) is not dict or identity.get("provider") not in SUBSCRIPTION_PROVIDERS.values()
                or type(identity.get("account_identity")) is not str
                or re.fullmatch(r"[0-9a-f]{64}", identity["account_identity"]) is None):
            raise PermissionError("Verified account identity unavailable")
        with _configuration_lock(self.root):
            self._current()
            value = self._accounts.read()
            account = self._accounts.account(value, account_id)
            account_owner = self._account_owner(account)
            if identity["provider"] != SUBSCRIPTION_PROVIDERS[account.get("provider", "OpenAI")]:
                raise PermissionError("Verified account provider differs")
            reference = identity["provider"] + ":" + identity["account_identity"]
            if account["account_ref"] not in (None, reference):
                raise PermissionError("Verified account identity changed")
            # Scope canonicalization strictly within the owning human to avoid cross-human inference.
            canonical_id = next((entry["canonical_account_id"] for entry in value["accounts"].values()
                                 if self._account_owner(entry) == account_owner
                                 and entry["account_ref"] == reference), account_id)
            account.update(state="verified", account_ref=reference, canonical_account_id=canonical_id)
            value["accounts"][account_id] = account
            self._accounts.write(value)
            return account

    def member_account(self, member_id):
        """Return a non-secret OAuth account binding; unbound members report state='unbound'."""
        if not self._member_available(member_id):
            raise PermissionError("Registered member unavailable")
        return self._accounts.binding(self._accounts.read(), member_id)

    def account_lookup(self, operation_id):
        self._current()
        return self._accounts.receipt(self._accounts.read(), operation_id) or account_reply(
            "unknown", reason="operation_not_found")

    def _visible_members(self, *, actor_human_id=None):
        """Require a complete authorized directory before projecting any member counts."""
        directory, cursor = [], ""
        while True:
            page = self.execute("members", "list", {"cursor": cursor, "limit": 32})
            if page["status"] != "known":
                raise PermissionError("Member directory unavailable")
            for item in page["result"]["members"]:
                enriched = {**item, **self.humans.member_creator_info(item["member_id"])}
                if actor_human_id is None or self.humans.is_admin(actor_human_id) or enriched["creator_human_id"] == actor_human_id:
                    directory.append(enriched)
            following = page["result"]["next_cursor"]
            if not following:
                return directory
            if following <= cursor:
                raise ValueError("Member directory changed")
            cursor = following

    def _registrations(self, members, *, owner_human_id=None):
        self._current()
        value = self._accounts.read()
        accounts = []
        for item in value["accounts"].values():
            if owner_human_id is not None and self._account_owner(item) != owner_human_id:
                continue
            account = {key: field for key, field in item.items() if key != "subscription"}
            if self._codex.applies(item):
                account["subscription"] = self._codex.summary(item)
            accounts.append(account)
        if owner_human_id is not None:
            members = [m for m in members if self.humans.member_creator(m["member_id"]) == owner_human_id]
        return {"accounts": accounts,
                "bindings": [self._accounts.binding(value, member["member_id"]) for member in members]}

    def accounts_snapshot(self, *, actor_human_id=None):
        """Read local registration metadata without opening credentials or the network."""
        owner_id = self._resolve_human(actor_human_id)
        return self._registrations(self._visible_members(actor_human_id=owner_id), owner_human_id=owner_id)

    @owned_mutation
    def bind_account(self, member_id, account_id, expected_version, operation_id, *, actor_human_id=None):
        """Bind or rebind an OAuth member and fence its old model generation.

        A pending intent blocks model dispatch until this same operation finishes.
        No uncertain task is resumed or replaced by this configuration action.
        """
        owner_id = self._resolve_human(actor_human_id)
        identifier(operation_id)
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("A nonnegative binding version is required")
        arguments = {"action": "bind_account", "member_id": member_id,
                     "account_id": identifier(account_id), "expected_version": expected_version}
        return self._apply_assignment(arguments, operation_id, actor_human_id=owner_id)

    @owned_mutation
    def assign_connection(self, member_id, connection_id, expected_generation, expected_version, operation_id,
                          *, account_id=None, actor_human_id=None):
        """Select a settled member's route and credential together, without starting a turn."""
        owner_id = self._resolve_human(actor_human_id)
        identifier(operation_id)
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("A nonnegative binding version is required")
        BrainsAdapter.commands["bind"].validate({"member_id": member_id, "connection_id": connection_id,
            "revision": 1, "expected_generation": expected_generation})
        arguments = {"action": "assign_connection", "member_id": member_id, "connection_id": connection_id,
                     "expected_generation": expected_generation, "expected_version": expected_version}
        if account_id is not None:
            arguments["account_id"] = identifier(account_id)
        return self._apply_assignment(arguments, operation_id, actor_human_id=owner_id)

    def _apply_assignment(self, arguments, operation_id, *, actor_human_id=None,
                          expected_account_ref=None, pending_derived=None, require_active_human=False):
        member_id = arguments["member_id"]
        if require_active_human and actor_human_id is not None:
            identifier(actor_human_id)
            record = self.humans.get(actor_human_id)
            if record is not None and record["state"] == "suspended":
                owner_id = actor_human_id
            else:
                owner_id = self._resolve_human(actor_human_id)
        else:
            owner_id = self._resolve_human(actor_human_id)
        account_id = arguments.get("account_id")
        expected_version = arguments["expected_version"]
        selecting = arguments["action"] == "assign_connection"
        if not self._member_available(member_id):
            raise PermissionError("Registered member unavailable")
        if self.humans.member_creator(member_id) != owner_id:
            raise PermissionError("member_creator_required")
        with self._brain_sessions_lock:
            if member_id in self._brain_sessions:
                return account_reply("rejected", reason="member_busy")
            with _configuration_lock(self.root):
                self._current()
                if not self._member_available(member_id):
                    raise PermissionError("Registered member unavailable")
                value = self._accounts.read()
                prior = self._accounts.receipt(value, operation_id, arguments)
                if prior is not None and prior["status"] != "unknown":
                    return prior
                if prior is None and require_active_human and self.humans.activity_paused(member_id):
                    return account_reply("rejected", reason="human_suspended")
                if account_id is not None:
                    target_account = self._accounts.account(value, account_id)
                    if self._account_owner(target_account) != owner_id:
                        raise PermissionError("Registered account unavailable")
                    if target_account["state"] != "verified":
                        return account_reply("rejected", reason="account_not_verified")
                    if (prior is None and expected_account_ref is not None
                            and target_account.get("account_ref") != expected_account_ref):
                        return account_reply("rejected", reason="account_reference_mismatch")
                binding = self._accounts.binding(value, member_id)
                observed = self._read_brain(member_id)
                if observed["status"] != "known":
                    return account_reply("unknown", reason="member_state_unavailable")
                brain = observed["result"]["brain"]
                if prior is None:
                    if self._resources.owner(member_id) is not None:
                        return account_reply("rejected", reason="active_brain_unresolved")
                    if binding["state"] not in {"bound", "unbound"}:
                        return account_reply("rejected", reason="account_binding_unresolved")
                    if binding["version"] != expected_version:
                        return account_reply("rejected", reason="stale_account_binding")
                    if brain["state"] not in {"unbound", "bound", "ready", "completed", "failed", "cancelled"}:
                        return account_reply("rejected", reason="active_brain_unresolved")
                    if selecting:
                        if self._decisions.blocks_admission(member_id):
                            return account_reply("rejected", reason="member_execution_held")
                        if arguments["expected_generation"] != brain["generation"]:
                            return account_reply("rejected", reason="stale_generation")
                        connection_id = arguments["connection_id"]
                    else:
                        connection_id = (brain["connection"]["connection_id"] if brain["state"] != "unbound"
                                         else self._member_connection(member_id))
                    if connection_id is None:
                        return account_reply("rejected", reason="model_not_configured")
                    if pending_derived is not None and connection_id == pending_derived[0]:
                        configured = _checked_connection(
                            connection_id, pending_derived[1], self._api_key_providers,
                            admin=self.humans.is_admin(owner_id),
                        )
                    else:
                        try:
                            configured = self.connection(connection_id, actor_human_id=owner_id)
                        except ModelNotConfigured:
                            return account_reply("rejected", reason="model_not_configured")
                    if subscription_route(configured):
                        provider = configured["provider"]
                        if account_id is None:
                            return account_reply("rejected", reason="account_not_verified")
                        if provider == COPILOT and not self._copilot_python:
                            return account_reply("rejected", reason="copilot_adapter_unavailable")
                        if provider in CODING_PROVIDERS and provider not in self._coding_clients:
                            return account_reply("rejected", reason="coding_cli_unavailable")
                        account = self._accounts.account(value, account_id)
                        if self._account_owner(account) != owner_id:
                            raise PermissionError("Registered account unavailable")
                        if self._codex.applies(account) and provider == "OpenAI":
                            issue = self._codex.issue(self._codex.summary(account), configured)
                            if issue:
                                return account_reply("rejected", reason=issue)
                        if not matches_subscription(configured, account):
                            return account_reply("rejected", reason="account_provider_mismatch")
                    elif account_id is not None or expected_account_ref is not None:
                        return account_reply("rejected", reason="account_requires_oauth_model")
                    if not self._accounts.can_admit(value):
                        return account_reply("rejected", reason="account_storage_headroom")
                    if pending_derived is not None and connection_id == pending_derived[0]:
                        derived_id, derived_route = pending_derived
                        connections = dict(self.profile.get("connections", {}))
                        if derived_id in connections:
                            if connections[derived_id] != derived_route:
                                raise PermissionError("Derived model connection conflict")
                        else:
                            connections[derived_id] = derived_route
                            self._save_profile({**self.profile, "connections": connections})
                    intent = {"previous": binding, "generation": brain["generation"],
                              "connection_id": connection_id, "brain_operation_id": uuid4().hex}
                    value["bindings"][member_id] = {
                        "member_id": member_id, "account_id": binding["account_id"],
                        "version": binding["version"], "state": "pending",
                        "pending_operation_id": operation_id,
                    }
                    if selecting:
                        # Preserve only the public selection needed to retry the original request.
                        value["bindings"][member_id]["pending_assignment"] = {
                            key: arguments[key] for key in ("connection_id", "account_id",
                                "expected_generation", "expected_version") if key in arguments}
                    self._accounts.record(value, operation_id, arguments,
                        account_reply("unknown", {"intent": intent}, "account_binding_unresolved"))
                    self._accounts.write(value)
                else:
                    intent = prior["result"]["intent"]
                    if binding.get("pending_operation_id") != operation_id:
                        return account_reply("unknown", reason="account_binding_unresolved")
            outcome = None
            if selecting or intent["generation"]:
                # The old route can be absent or missing its account. A bind only
                # needs a registered profile and must never acquire a credential.
                manager, session, _ = self._make_brain_session(
                    member_id, observed, bind_only=intent["connection_id"] if selecting else None)
                try:
                    with self._memory_binding_admission(member_id):
                        outcome = session.execute("brains", {"version": 1, "action": "bind",
                            "arguments": {"member_id": member_id, "connection_id": intent["connection_id"],
                                          "revision": 1, "expected_generation": intent["generation"]},
                            "operation_id": intent["brain_operation_id"]})
                finally:
                    manager.close()
                if outcome["status"] == "unknown":
                    return account_reply("unknown", reason="account_binding_unresolved")
            with _configuration_lock(self.root):
                value = self._accounts.read()
                if outcome is not None and outcome["status"] == "rejected":
                    if intent["previous"]["state"] == "unbound" and not intent["previous"]["version"]:
                        value["bindings"].pop(member_id, None)
                    else:
                        value["bindings"][member_id] = {
                            key: intent["previous"][key]
                            for key in ("member_id", "account_id", "version", "state")
                        }
                    response = account_reply("rejected", reason=outcome.get("reason"))
                else:
                    binding = {"member_id": member_id, "account_id": account_id,
                               "version": expected_version + 1, "state": "bound" if account_id else "unbound"}
                    value["bindings"][member_id] = binding
                    response = account_reply("known", {"binding": self._accounts.binding(value, member_id),
                        "previous_binding": intent["previous"], "previous_generation": intent["generation"],
                        "generation": outcome["result"]["brain"]["generation"] if outcome else 0})
                self._accounts.record(value, operation_id, arguments, response)
                self._accounts.write(value)
                return response

    def _coding_access(self, provider, account_id, expected_ref, models, *, account_root=None, **limits):
        if account_root is not None:
            root = account_root
        elif account_id is not None:
            account = self._accounts.account(self._accounts.read(), account_id)
            root = self._account_dir(account)
        else:
            root = None
        return CodingAccess(root, provider=provider, executable=self._coding_clients.get(provider),
            expected_ref=expected_ref, members=self.members, context=self.context, models=models, **limits)

    def _member_model_access(self, member_id, connection_id):
        configured = self.connection(connection_id)
        if self._connection_owner(configured) != self.humans.member_creator(member_id):
            raise PermissionError("Member model connection owner mismatch")
        if configured["auth_method"] != "oauth":
            return self.model_access(connection_id), None
        binding = self.member_account(member_id)
        account_id = binding["account_id"]
        if not account_id or not matches_subscription(configured, binding):
            raise PermissionError("Member OAuth account binding required")
        account = self._accounts.account(self._accounts.read(), account_id)
        if self._account_owner(account) != self.humans.member_creator(member_id):
            raise PermissionError("Member OAuth account owner mismatch")
        if configured["provider"] in CODING_PROVIDERS:
            access = self._coding_access(configured["provider"], account_id, binding["account_ref"],
                (configured["model"],), account_root=self._account_dir(account),
                **self._request_limits(connection_id))
            return access, {key: binding[key] for key in ("account_id", "account_ref", "version")}
        if configured["provider"] == COPILOT:
            access = CopilotAccess(self._account_dir(account), python=self._copilot_python,
                members=self.members, context=self.context, models=(configured["model"],),
                expected_ref=binding["account_ref"], **self._request_limits(connection_id))
            return access, {key: binding[key] for key in ("account_id", "account_ref", "version")}
        options = {"reasoning_effort": configured["reasoning_effort"]} if "reasoning_effort" in configured else {}
        root = self.root
        if self._codex.enabled:
            def linked():
                current_account = self._accounts.account(self._accounts.read(), account_id)
                return (current_account.get("codex_linked") is True
                        and current_account["account_ref"] == binding["account_ref"]
                        and self.member_account(member_id) == binding)
            options.update(client=self._codex.home_client(account), expected_ref=binding["account_ref"], linked=linked)
        else:
            root = self._account_dir(account)
        access = self._model_access_factory(root,
            members=self.members, context=self.context, models=(configured["model"],),
            **self._request_limits(connection_id, self._model_access_factory), **options)
        return access, {key: binding[key] for key in ("account_id", "account_ref", "version")}

    def model_catalog(self, connection_id, *, actor_human_id=None):
        """Operator-only discovery never borrows a subscription or a fallback route."""
        owner_id = self._resolve_human(actor_human_id)
        route = self.connection(connection_id, actor_human_id=owner_id)
        if subscription_route(route):
            raise ModelStepError("subscription_account_required")
        if not catalog_supported(protocol_for(route, self._api_key_providers), route["endpoint"]):
            raise ModelStepError("model_catalog_unsupported")
        catalog = getattr(self.model_access(connection_id), "catalog", None)
        if not callable(catalog):
            raise ModelStepError("model_catalog_unsupported")
        return catalog()

    def model_access(self, connection_id):
        configured = self.connection(connection_id)
        if subscription_route(configured) and configured["provider"] in CODING_PROVIDERS:
            return self._coding_access(configured["provider"], None, None, (configured["model"],),
                                       **self._request_limits(connection_id))
        if subscription_route(configured) and configured["provider"] == COPILOT:
            # A connection profile grants no authority to use an account.
            return CopilotAccess(None, python=None, expected_ref=None, members=self.members,
                context=self.context, models=(configured["model"],), **self._request_limits(connection_id))
        if configured["auth_method"] == "oauth":
            return self._model_access_factory(self.root,
                members=self.members, context=self.context, models=(configured["model"],),
                reasoning_effort=configured.get("reasoning_effort"),
                **self._request_limits(connection_id, self._model_access_factory))
        protocol = protocol_for(configured, self._api_key_providers)
        adapter = build_adapter_factory(protocol, configured["endpoint"],
                                        auth_method=configured["auth_method"]) if protocol else None
        if adapter is None:
            raise PermissionError("API provider request adapter is not registered")
        arguments = {"members": self.members, "context": self.context,
            "models": (configured["model"],),
            **self._request_limits(connection_id, self._api_model_access_factory),
            "reasoning_effort": effective_effort(configured, protocol)}
        # Injected test factories choose their own client. The built-in factory
        # uses the protocol adapter and explicit auth/env settings.
        if self._builtin_api_access:
            row = find_provider(configured["provider"], self._api_key_providers)
            arguments["model_factory"] = adapter
            arguments["auth_method"] = configured["auth_method"]
            arguments["api_key_env"] = row.api_key_env if row is not None else ""
            arguments["allow_env"] = bool(configured.get("allow_env", False))
            arguments["allowed_efforts"] = effort_choices(protocol, row)
            if protocol in {"openai-chat", "anthropic"}:
                arguments["allowed_efforts"] += (None,)
        access = self._api_model_access_factory(self._credentials_root(connection_id, configured), **arguments)
        if self._builtin_api_access:
            access.endpoint = configured["endpoint"]
        return access

    @owned_mutation
    def rename_member(self, member_id, name, operation_id):
        """Change display metadata without changing identity or initial material."""
        return self.execute("members", "rename", {"member_id": member_id, "name": name}, operation_id)

    @owned_mutation
    def remove_member(self, member_id, operation_id):
        """Retire an identity only when no earlier VM can still be active."""
        with (self._decisions.retirement_guard(member_id), self._resources.enrollment_change() as record_exit,
              _configuration_lock(self.root)):
            self._current()
            observed = self.execute("members", "read", {"member_id": member_id})
            if observed["status"] != "known":
                return observed
            if observed["result"]["member"]["identity_state"] != "removed":
                stage = self._decisions.termination_stage(member_id)
                if stage in {"stage_a", "sealed"}:
                    reason = "termination_pending" if stage == "stage_a" else "termination_committed"
                    return account_reply("rejected", reason=reason)
                if (self._resources.owner(member_id) is not None
                        or observed["result"]["member"]["activity_state"] not in {"not_started", "completed"}):
                    return {"status": "rejected", "reason": "member_activity_unresolved", "operation": None, "result": None}
                try:
                    offline = self.habitats.release_confirmed(self.context, member_id, None, allow_pending=True)
                except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, PermissionError):
                    offline = False
                if not offline:
                    return {"status": "rejected", "reason": "member_habitat_not_stopped", "operation": None, "result": None}
            outcome = self._operator.execute("members", {"version": 1, "action": "remove",
                "arguments": {"member_id": member_id}, "operation_id": operation_id})
            if outcome["status"] == "known" and not self._decisions.is_terminated_sealed(member_id):
                record_exit(member_id, self._exit_storage(member_id) or 0)
            return outcome

    def _creation_intent(self, operation_id):
        profile = self._current()
        return (profile.get("creation_intents", {}).get(operation_id)
                or self._profiles.refused_creation(profile, operation_id))

    def _creation_route(self, member_id):
        """Join the immutable creation receipt to its original provider intent."""
        original = self.members.creation_operation(self.context, member_id)
        intent = self._creation_intent(original) if original else None
        return original, intent["connection_id"] if intent is not None else None

    def _member_connection(self, member_id):
        _, intended = self._creation_route(member_id)
        assigned = self.profile.get("member_connections", {}).get(member_id)
        if assigned is not None and intended is not None and assigned != intended:
            raise PermissionError("Member connection differs from its original creation")
        creator_id = self.humans.member_creator(member_id)
        return assigned or intended or self._default_connection_id(owner_human_id=creator_id)

    @owned_mutation
    def bind_model(self, member_id, connection_id, *, actor_human_id=None):
        """Assign a connection only before this member's first brain binding."""
        owner_id = self._resolve_human(actor_human_id)
        with _configuration_lock(self.root):
            configured = self.connection(connection_id, actor_human_id=owner_id)
            if not self._member_available(member_id):
                raise PermissionError("Registered member unavailable")
            if self.humans.member_creator(member_id) != owner_id:
                raise PermissionError("member_creator_required")
            original, intended = self._creation_route(member_id)
            if intended is None and self._decisions.births.registration_pending(original):
                raise PermissionError("Birth registration must finish under its original approval")
            if intended is not None and intended != connection_id:
                raise PermissionError("Original member creation selected another connection")
            routes = dict(self.profile.get("member_connections", {}))
            if member_id in routes:
                if routes[member_id] != connection_id:
                    raise PermissionError("Member model assignment is immutable")
                return {"member_id": member_id, **configured}
            observed = self.brain(member_id, "read")
            bound = (observed.get("result") or {}).get("brain", {})
            if (observed["status"] != "known" or bound.get("state") != "unbound"
                    and not (intended == connection_id
                             and (bound.get("connection") or {}).get("connection_id") == connection_id)):
                raise PermissionError("An existing brain cannot change model assignment")
            routes[member_id] = connection_id
            reservations = dict(self.profile.get("binding_reservations", {}))
            reservations.pop(original, None)
            self._save_profile({**self.profile, "member_connections": routes,
                                "binding_reservations": reservations})
        return {"member_id": member_id, **configured}

    def member_model_options(self, member_id):
        """Return strictly non-secret model and tier options for one member's bound connection."""
        return _member_model_options(self, member_id)

    def snapshot_member_model_binding(self, member_id, *, model=None, reasoning_effort=_EFFORT_UNSET):
        """Validate and snapshot a member's (credential_ref, model, reasoning_effort) selection."""
        return _snapshot_member_model_binding(self, member_id, model=model, reasoning_effort=reasoning_effort)

    @owned_mutation
    def ensure_member_model_connection(self, *, credential_ref, model, reasoning_effort=_EFFORT_UNSET,
                                       actor_human_id=None):
        """Resolve or register an immutable derived connection sharing credential_ref without copying secrets."""
        owner_id = self._resolve_human(actor_human_id)
        return ensure_derived_connection(
            self,
            credential_ref=credential_ref,
            model=model,
            reasoning_effort=reasoning_effort,
            owner_human_id=owner_id,
            lock_ctx=lambda: _configuration_lock(self.root),
        )

    @owned_mutation
    def bind_member_model_tier(self, member_id, *, credential_ref, model, reasoning_effort=_EFFORT_UNSET,
                               operation_id, expected_generation=0, expected_version=0,
                               account_id=None, expected_account_ref=None, actor_human_id=None):
        """Bind a member to an independent (credential_ref, model, reasoning_effort) route atomically."""
        identifier(member_id)
        identifier(operation_id)
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("A nonnegative binding version is required")
        if expected_account_ref is not None and (type(expected_account_ref) is not str or not expected_account_ref):
            raise ValueError("Invalid expected account reference")
        if actor_human_id is not None:
            identifier(actor_human_id)
            record = self.humans.get(actor_human_id)
            owner_id = actor_human_id if (record is not None and record["state"] == "suspended") else self._resolve_human(actor_human_id)
        else:
            owner_id = self._resolve_human(None)
        if not self._member_available(member_id):
            raise PermissionError("Registered member unavailable")
        if self.humans.member_creator(member_id) != owner_id:
            raise PermissionError("member_creator_required")
        try:
            connection_id, pending_route = prepare_derived_connection(
                self,
                credential_ref=credential_ref,
                model=model,
                reasoning_effort=reasoning_effort,
                owner_human_id=owner_id,
            )
        except ModelBindingError as exc:
            return account_reply("rejected", reason=exc.reason)
        route = (
            _checked_connection(connection_id, pending_route, self._api_key_providers,
                                admin=self.humans.is_admin(owner_id))
            if pending_route is not None
            else self.connection(connection_id)
        )
        BrainsAdapter.commands["bind"].validate({
            "member_id": member_id, "connection_id": connection_id,
            "revision": 1, "expected_generation": expected_generation,
        })
        arguments = {
            "action": "assign_connection", "member_id": member_id, "connection_id": connection_id,
            "expected_generation": expected_generation, "expected_version": expected_version,
        }
        if subscription_route(route):
            if account_id is None:
                return account_reply("rejected", reason="account_binding_required")
            arguments["account_id"] = identifier(account_id)
            if expected_account_ref is not None:
                arguments["expected_account_ref"] = expected_account_ref
        elif account_id is not None or expected_account_ref is not None:
            return account_reply("rejected", reason="direct_connection_forbids_account")
        outcome = self._apply_assignment(
            arguments,
            operation_id,
            actor_human_id=owner_id,
            expected_account_ref=expected_account_ref,
            pending_derived=(connection_id, pending_route) if pending_route is not None else None,
            require_active_human=True,
        )
        if outcome["status"] == "known" and isinstance(outcome.get("result"), dict):
            proto = protocol_for(route, self._api_key_providers) if direct_route(route) else None
            effective = effective_effort(route, proto) if direct_route(route) else route.get("reasoning_effort")
            outcome = {
                **outcome,
                "result": {
                    **outcome["result"],
                    "connection_id": connection_id,
                    "credential_ref": route.get("credential_ref") or connection_id,
                    "model": route["model"],
                    "reasoning_effort": effective,
                },
            }
        return outcome

    @owned_mutation
    def create_member(self, name, note, operation_id, *, connection_id=None, actor_human_id=None):
        owner_id = self._resolve_human(actor_human_id)
        arguments = {"name": name, "initial_note": note, "storage_bytes": _BIRTH_BYTES}
        refusal = self.members.creation_refusal(arguments, operation_id)
        if refusal:
            return account_reply("rejected", reason=refusal)
        with self._direct_registration(arguments, operation_id) as reason, _configuration_lock(self.root):
            prior = self._creation_intent(operation_id)
            hashes = self.members.creation_hashes(arguments)
            if prior is not None:
                if (prior["arguments_hash"] not in hashes
                        or connection_id is not None and connection_id != prior["connection_id"]):
                    return account_reply("rejected", reason="operation_conflict")
                connection_id = prior["connection_id"]
            if reason is not None:
                return account_reply("rejected", reason=reason)
            if connection_id is None:
                connection_id = self._default_connection_id(owner_human_id=owner_id)
            if connection_id is None:
                return {"status": "rejected", "reason": "model_not_configured", "operation": None, "result": None}
            try:
                self.connection(connection_id, actor_human_id=owner_id)
            except ModelNotConfigured:
                return {"status": "rejected", "reason": "model_not_configured", "operation": None, "result": None}
            original = self.members.inspect_creation(self.context, operation_id, arguments)
            if original.status != "known" and original.reason != "operation_not_found":
                return account_reply(original.status, reason=original.reason)
            known_member = (original.result or {}).get("member", {})
            if known_member and prior is None and self._decisions.births.registration_pending(operation_id):
                return account_reply("rejected", reason="birth_registration_pending")
            if known_member and self._member_connection(known_member["member_id"]) != connection_id:
                return account_reply("rejected", reason="operation_conflict")
            reservations = dict(self.profile.get("binding_reservations", {}))
            if not known_member and operation_id not in reservations:
                from .control_storage import headroom
                if headroom(self.root)["admission_closed"]:
                    return account_reply("rejected", reason="connection_storage_unavailable")
                intent = prior or {"connection_id": connection_id, "arguments_hash": hashes[0]}
                # Capacity changes use this same ledger gate. A definite refusal
                # needs replay evidence, but no future member binding slot.
                admission = self.members.inspect_admission(self.context, storage_bytes=_BIRTH_BYTES)
                if admission.status != "known":
                    return account_reply(admission.status, reason=admission.reason)
                if not admission.result["admissible"]:
                    if prior is None:
                        if self.profile["format"] == LEGACY:
                            self._save_profile(self.profile, migrate=True)
                        self._profiles.refused_creation(self.profile, operation_id, record=intent)
                    return account_reply("rejected", reason=admission.result["reason"])
                # Publish an operation-keyed slot before the registry can issue
                # the equal-length member ID. Binding consumes it in one commit.
                intents = {**self.profile.get("creation_intents", {}), operation_id: intent}
                reservations[operation_id] = connection_id
                self._save_profile({**self.profile, "creation_intents": intents,
                                    "binding_reservations": reservations})
            created = self._register_member(arguments, operation_id)
        if created["status"] == "known":
            if created["result"]["member"]["identity_state"] == "removed":
                return created
            member_id = created["result"]["member"]["member_id"]
            if not self.humans.is_admin(owner_id) or self.humans.path.exists():
                self.humans.record_member_creator(member_id, owner_id)
            if known_member and prior is None and member_id not in self.profile.get("member_connections", {}):
                observed = self.brain(member_id, "read")
                if (observed["status"] == "known" and observed["result"]["brain"]["state"] != "unbound"
                        and (observed["result"]["brain"].get("connection") or {}).get("connection_id") == connection_id):
                    created["result"]["model_connection"] = {"member_id": member_id, **self.connection(connection_id, actor_human_id=owner_id)}
                    return created
            created["result"]["model_connection"] = self.bind_model(member_id, connection_id, actor_human_id=owner_id)
        return created

    def _member_available(self, member_id):
        # The registry's read grant calls _operator_authority, including
        # _current(). Never reuse this observation across two grants.
        return self.members.activity_eligible(self.context, member_id, clock=time.time_ns)

    @owned_command
    def execute(self, capability, action, arguments, operation_id=None):
        if capability == "members" and action == "create":
            try:
                arguments = json_copy(arguments, 16384)
            except (ValueError, TypeError, RecursionError, UnicodeError):
                return {"status": "rejected", "reason": "invalid_command", "operation": None, "result": None}
            refusal = self.members.creation_refusal(arguments, operation_id)
            if refusal:
                return account_reply("rejected", reason=refusal)
            with self._direct_registration(arguments, operation_id) as reason:
                if reason is not None:
                    return {"status": "rejected", "reason": reason, "operation": None, "result": None}
                return self._register_member(arguments, operation_id)
        if capability == "members" and action == "remove":
            try:
                MembersAdapter.commands["remove"].validate(arguments)
            except (ValueError, TypeError):
                return {"status": "rejected", "reason": "invalid_arguments", "operation": None, "result": None}
            return self.remove_member(arguments["member_id"], operation_id)
        if self._habitat_frozen(capability, action):
            return {"status": "rejected", "reason": "host_exhaustion_admission_frozen",
                    "operation": None, "result": None}
        if self._lifecycle_closed(capability, action, arguments):
            return {"status": "rejected", "reason": "member_execution_held", "operation": None, "result": None}
        if (type(arguments) is dict and (
                capability == "members" and action == "activate"
                or capability == "habitats" and action == "start")):
            reason = self._ensure_private_state_for_continuation(arguments.get("member_id"))
            if reason:
                return account_reply("rejected", reason=reason)
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        if capability == "habitats" and action in _HABITAT_MUTATIONS:
            with _habitat_guard(self.root) as locked:
                if not locked:
                    return account_reply("rejected", reason="configuration_busy")
                self._current()
                return self._operator.execute(capability, command)
        return self._operator.execute(capability, command)

    def lookup(self, reference):
        return self._operator.lookup(reference)

    def workspace(self, member_id, *, discover=True, memory_generation=None, observe_only=False):
        """Bind the assigned guest. A controller observer has only reads and original lookups."""
        if type(observe_only) is not bool:
            raise ValueError("observe_only must be a boolean")
        if observe_only and not callable(getattr(self._dispatch_control, "observe_read", None)):
            raise PermissionError("Workspace observation requires a controller")
        if not self._member_available(member_id):
            raise PermissionError("Member unavailable")
        memory_ready = not observe_only and not self._ensure_private_state_for_continuation(member_id)
        allocation = self.habitats.allocation(self.context, member_id, allow_unallocated=True)
        # Core's tools, including a request to restore a broken guest, do not
        # depend on a healthy dispatcher. Never substitute host file execution.
        channel = None
        bound = Context(member_id, self.context.scope, self.context.guest_boot)
        if allocation is not None and allocation.state == "running":
            try:
                channel = self._channel_factory(allocation.control_path, principal=member_id, scope=self.context.scope,
                    peer_pid=allocation.pid, verify=lambda: self.habitats.verify(allocation))
                bound = channel.hello()
            except (OSError, ValueError):
                channel = None
        if bound.principal != member_id or bound.scope != self.context.scope:
            raise PermissionError("Assigned guest identity differs")
        if memory_ready and self.memories is not None and memory_generation is None:
            observed = self._read_brain(member_id)
            if observed["status"] != "known":
                raise PermissionError("Member memory generation is unavailable")
            memory_generation = observed["result"]["brain"]["generation"]

        memory_root = self.memory_root

        def memory_authority(ctx, capability, action, arguments, operation_id):
            self._current()
            return memory_root == self.memory_root and self._memory_authority(ctx, capability, action, arguments, operation_id,
                                          generation=memory_generation)

        def authorize(ctx, capability, action, arguments, operation_id):
            if ctx != bound:
                return False
            if observe_only and (capability != "workspace" or action not in {"read", "lookup"}):
                return False
            if capability == "memories":
                # Memory authority includes the same live member check.
                return action != "purge_member" and memory_authority(ctx, capability, action, arguments, operation_id)
            return (self._member_available(member_id)
                and (capability == "tools" and action in {"discover", "connect", "lookup"}
                     or capability == "habitat" and action in {"read", "start", "stop", "resume", "snapshot", "restore", "lookup"}
                     or capability == "workspace" and channel is not None and not self._decisions.blocks_admission(member_id)
                        and action in {"list", "read", "write", "run", "status", "lookup"}
                     or capability == "resources" and action in {"read", "events"}
                     or capability == "containment" and action in {"read", "request", "receipt", "lookup"}
                     or capability == "birth" and action in {"options", "submit", "status", "lookup"}
                     or capability == "autonomy" and action in {"read", "configure", "lookup"}
                     or capability == "collaboration" and self.conversations_enabled
                        and action in {"invite", "inbox", "status", "decide", "lookup", "contact", "publish"}
                     or capability == "conversations" and self.conversations_enabled
                        and action in {"list", "directory", "history", "read", "send", "lookup", "group_create",
                                       "stage", "publish", "receipt",
                                       "open_private", "human_visibility",
                                       "group_read", "group_manage", "invitations", "invitation_respond"}))

        def available():
            self._current()
            from .activity import ResourceViewAdapter
            from .autonomy import AutonomyAdapter
            from .member_containment import MemberContainmentAdapter
            adapters = [] if observe_only else [
                MemberHabitatAdapter(bound, self), ResourceViewAdapter(bound, self),
                AutonomyAdapter(bound, self), MemberContainmentAdapter(bound, self), MemberBirthAdapter(bound, self)]
            if channel is not None:
                adapters.append(GuestWorkspaceAdapter(bound, channel, dispatch_control=self._dispatch_control,
                    observe_only=observe_only,
                    # The native channel verifies QMP inside the disk lock,
                    # immediately before connecting to the pinned process.
                    dispatch=lambda command: self.habitats.guest_dispatch(
                        self.context, allocation, command, channel_verifies=type(channel) is GuestChannel),
                    refusal=lambda op: self.habitats.guest_refusal(self.context, allocation, op)))
            if self.conversations_enabled and not observe_only:
                from .chat import ConversationAdapter
                from .collaboration import CollaborationAdapter
                adapters.append(ConversationAdapter(bound, self))
                adapters.append(CollaborationAdapter(bound, self))
            if memory_ready and self.memories is not None:
                store = MemoryStore(self.memory_root, authorize=memory_authority,
                                    checkpoint=self.memories.checkpoint, memory_uses=self._memory_uses,
                                    keys=self.memory_keys, growth_guard=self._memory_growth_guard,
                                    member_slots=self._memory_slots,
                                    source_authority=self._ordinary_source_authority,
                                    source_admission=lambda ctx: self.conversation_admission(ctx.principal))
                adapters.append(MemoriesAdapter(bound, store))
            return adapters

        discover = discover and not observe_only
        return OwnedSession(bound, [] if discover else available(), authorize=authorize,
                            discover=available if discover else None, ownership=self._execution)

    @staticmethod
    def _requires_member_decision(arguments):
        if not arguments:
            return False
        if {"use_emergency", "emergency_bytes", "additional_bytes", "storage_lease", "seal", "unseal",
                "views", "selection"} & set(arguments):
            return True
        # A legacy initial adoption cannot replace a member's chosen rules.
        if arguments.get("expected_head") and arguments.get("initial", "none") != "none":
            return True
        records = [arguments["record"]] if "record" in arguments else arguments.get("records", [])
        return any("influence" in item or item.get("kind") not in {"experience", "self_description"}
                   for item in records)

    def _memory_authority(self, context, capability, action, arguments, operation_id, *, generation=None):
        if (action == "purge_member" and capability == "memories"
                and self.memories is not None
                and context.scope == self.context.scope
                and context.principal == self.context.principal):
            return True
        allowed = (self.memories is not None and context.scope == self.context.scope
                and capability == "memories" and (action in {
                    "catalog", "read", "commit", "lookup", "source_snapshot", "admission", "capacity", "recall"}
                    or generation is not None and action in {"review_forgetting", "forget"})
                and self._member_available(context.principal)
                and self._decisions.memory_accessible(context.principal))
        if allowed and action == "commit" and self.memories.ordinary and generation is None:
            return not self._requires_member_decision(arguments)
        if allowed and action in {"commit", "forget", "review_forgetting"} and generation is not None:
            current = self._read_brain(context.principal)
            return (current["status"] == "known"
                    and current["result"]["brain"]["generation"] == generation)
        return allowed

    @owned_mutation
    def update_memory_source(self, member_id, source_id, observation, *, expected_epoch):
        """Record a trusted synthetic source observation, never a member tool.

        This operator-only route orders source readability and recipient grants
        with memory changes and final disclosure admission in the same store.
        It does not fetch or establish authority over any real external source.
        """
        self._current()
        if self.memories is None or not self._member_available(member_id):
            raise PermissionError("Member synthetic memory is unavailable")
        context = Context(member_id, self.context.scope, self.context.guest_boot)
        memory_root = self.memory_root

        def authority(ctx, capability, action, arguments, operation_id):
            self._current()
            if memory_root != self.memory_root:
                return False
            return (ctx == context and capability == "memories" and action == "update_source"
                    and self._member_available(member_id) and self._decisions.memory_accessible(member_id))

        store = MemoryStore(self.memory_root, authorize=authority)
        return store.update_source(context, source_id, observation, expected_epoch=expected_epoch)

    def memory_maintenance(self, member_id):
        """Operator-authorized memory repair without constructing a guest or model.

        The ordinary memory contract supplies atomic changes and original receipts.
        A captured generation fences delayed writes after a route generation changes.
        """
        self._current()
        if not self._member_available(member_id):
            raise PermissionError("Member synthetic memory is unavailable")
        if self._ensure_private_state_for_continuation(member_id) or self.memories is None:
            raise PermissionError("Member synthetic memory is unavailable")
        observed = self._read_brain(member_id)
        if observed["status"] != "known":
            raise PermissionError("Member brain state is unavailable")
        generation = observed["result"]["brain"]["generation"]
        context = Context(member_id, self.context.scope, self.context.guest_boot)
        memory_root = self.memory_root

        def authority(ctx, capability, action, arguments, operation_id):
            self._current()
            if memory_root != self.memory_root:
                return False
            if action == "commit" and self.memories.ordinary and self._requires_member_decision(arguments):
                # A repair session cannot supply a member's own decisions or choices.
                return False
            return (ctx == context and capability == "memories"
                and action in {"catalog", "read", "commit", "lookup"}
                and self._memory_authority(ctx, capability, action, arguments, operation_id,
                                          generation=generation))

        store = MemoryStore(self.memory_root, authorize=authority, checkpoint=self.memories.checkpoint,
                            keys=self.memory_keys, growth_guard=self._memory_growth_guard,
                            member_slots=self._memory_slots,
                            source_authority=self._ordinary_source_authority,
                            source_admission=lambda ctx: self.conversation_admission(ctx.principal))
        return OwnedSession(context, [MemoriesAdapter(context, store)], authorize=authority,
                            ownership=self._execution)

    def memory_recipient(self, connection_id):
        """Describe the concrete destination required by a source grant."""
        self._current()
        connection = self._brain_connection(connection_id)
        return {"connection_id": connection.connection_id, "revision": connection.revision,
                "provider": connection.provider, "model": connection.model,
                "endpoint": self.model_access(connection_id).endpoint}

    def _brain_authority(self, member_id):
        def authority(ctx, capability, action, arguments, op):
            self._current()
            return (ctx == self.context and capability == "brains"
                and (arguments is None or action == "lookup" or arguments.get("member_id") == member_id))
        return authority

    @contextmanager
    def _brain_reader(self, member_id):
        """Audit current and removed members without a model or guest binding."""
        with self._brain_sessions_lock:
            active = self._brain_sessions.get(member_id)
        if active is not None:
            # A second manager would label the live worker as a foreign owner.
            # Reads remain valid after close: only its execution pools close.
            yield active["session"]
            return
        authority = self._brain_authority(member_id)
        manager = BrainManager(self.root / "brains", members=self.members, connections=[],
            protocols=ProtocolRegistry(), authorize=authority)
        try:
            session = Session(self.context, [BrainsAdapter(self.context, manager)], authorize=authority)
            yield session
        finally:
            manager.close()

    def _read_brain(self, member_id):
        with self._brain_reader(member_id) as session:
            return session.execute("brains", {"version": 1, "action": "read", "arguments": {"member_id": member_id}})

    def _brain_lookup(self, session, member_id, operation_id):
        result = session.lookup({"principal": self.context.principal, "scope": self.context.scope,
            "capability": "brains", "version": 1, "operation_id": operation_id})
        if (result["status"] == "known"
                and (result.get("result") or {}).get("brain", {}).get("member_id") != member_id):
            return {"status": "rejected", "reason": "member_operation_mismatch", "operation": None, "result": None}
        return result

    def _brain_connection(self, connection_id):
        configured = self.connection(connection_id)
        options = dict(self.profile["budgets"])
        # Existing OAuth and DeepSeek bindings retain their exact old fingerprint.
        if configured["provider"] == "OpenAI" and "reasoning_effort" in configured:
            options["reasoning_effort"] = configured["reasoning_effort"]
        elif "credential_ref" in configured:
            proto = protocol_for(configured, self._api_key_providers) if direct_route(configured) else None
            effort = effective_effort(configured, proto) if direct_route(configured) else configured.get("reasoning_effort")
            if effort is not None:
                options["reasoning_effort"] = effort
        is_local_none = configured["auth_method"] == "none"
        return BrainConnection(
            connection_id, 1, configured["provider"], configured["auth_method"],
            None if is_local_none else "core-owned",
            "reef_agent", "1", "reef_loop",
            "local" if is_local_none else "remote",
            model=configured["model"], endpoint=configured["endpoint"],
            options=options, capabilities=("interrupt", "resume", "usage"),
        )

    @contextmanager
    def _brain_session(self, member_id, observed, pending=None, *, reuse_live=False, target=None):
        brain = observed["result"]["brain"]
        connection_id = (brain["connection"]["connection_id"] if brain["state"] != "unbound"
                         else self._member_connection(member_id))
        if connection_id is None:
            raise ModelNotConfigured()
        current = self._current()
        account_binding = self.member_account(member_id)
        key = digest([connection_id, account_binding["account_id"], account_binding["version"],
                      account_binding["state"], current.get("context_policies", {}).get(context_policies.origin(current, connection_id)),
                      asdict(self._request_policy(current, connection_id))])
        with self._brain_sessions_lock:
            active = self._brain_sessions.get(member_id)
            if active is None:
                manager, session, connection_id = self._make_brain_session(member_id, observed, target=target)
                active = {"manager": manager, "session": session, "connection_id": connection_id,
                          "key": key, "users": 0, "closing": False}
                self._brain_sessions[member_id] = active
            if active["closing"] or not reuse_live and active["key"] != key:
                raise PermissionError("Member execution session is busy")
            active["users"] += 1
        try:
            yield active["session"], active["connection_id"]
        finally:
            with self._brain_sessions_lock:
                active["users"] -= 1
                close = active["users"] == 0
                if close:
                    active["closing"] = True
            if close:
                try:
                    active["manager"].close()
                finally:
                    with self._brain_sessions_lock:
                        del self._brain_sessions[member_id]
            for outcome in pending or ():
                latest = active["session"].lookup(outcome["operation"])
                outcome.clear()
                outcome.update(latest)

    def _make_brain_session(self, member_id, observed, *, bind_only=None, target=None):
        authority = self._brain_authority(member_id)
        brain = observed["result"]["brain"]
        if bind_only is not None:
            connection_id = bind_only
            access, account_binding = self.model_access(connection_id), None
        else:
            connection_id = (brain["connection"]["connection_id"] if brain["state"] != "unbound"
                             else self._member_connection(member_id))
            if connection_id is None:
                raise ModelNotConfigured()
            access, account_binding = self._member_model_access(member_id, connection_id)

        def model_authority(ctx, capability, action, arguments, op):
            if bind_only is not None:
                return False
            if account_binding is not None:
                current = self.member_account(member_id)
                if (current["state"] != "bound"
                        or any(current[key] != value for key, value in account_binding.items())):
                    return False
            return (ctx.principal == member_id and ctx.scope == self.context.scope
                and capability == "brains" and action == "model_request" and self._member_available(member_id))

        def sessions(call):
            if call.member_id != member_id or call.context != self.context:
                raise PermissionError("Member execution binding differs")
            return self.workspace(member_id, memory_generation=call.generation)

        current = self._current()
        selected = context_policies.selected(current, connection_id)
        policy = selected[0] if selected else None
        execution = self._turn_execution(current, connection_id, selected)
        from .activity import ObservedModel
        member_model = ObservedModel(access.for_member(member_id, model_authority), self,
            account_binding.get("account_ref") if account_binding else None,
            account_binding["account_id"] if account_binding else None)
        backend = ReefAgentBackend(self.root / "harness", manager_root=self.root / "brains",
            model=member_model, sessions=sessions, guest_workspace=True,
            compaction_policy=policy, memory_context=self._memory_context,
            dispatch_admission=self._activity_dispatch, dispatch_control=self._dispatch_control,
            dispatch_result=self._activity_dispatch_result, **execution)
        # open() checks the assigned guest identity only. No model or guest
        # command can run until a separate submit has been admitted.
        backend.local_open_check = True
        protocols = ProtocolRegistry()
        protocols.register("reef_agent", "1", "reef_loop", backend)
        # Execution needs only its pinned route. Switching additionally
        # requires the selected destination, never every registered preset.
        connections = [self._brain_connection(connection_id)]
        if target is not None and target != connection_id:
            connections.append(self._brain_connection(target))
        transcript_seconds = None
        if self.conversations_enabled:
            from .chat import store
            owner = self._resources.owner(member_id)
            if owner and store(self).wake_source_valid(member_id, owner["operation_id"]) is not None:
                transcript_seconds = 604800
        manager = BrainManager(self.root / "brains", members=self.members, connections=connections,
                               protocols=protocols, authorize=authority,
                               transcript_retention_seconds=transcript_seconds,
                               clear_terminal_content=getattr(self._memory_context, "clear_terminal_content", False))
        session = Session(self.context, [BrainsAdapter(self.context, manager)], authorize=authority)
        return manager, session, connection_id

    def rebind_model(self, member_id, connection_id, expected_generation, operation_id):
        """Bind a fresh generation after ordinary work has settled."""
        return self._change_brain_binding("bind", member_id, connection_id, expected_generation, operation_id)

    def rotate_model(self, member_id, connection_id, expected_generation, operation_id):
        """Fence an uncertain old turn and bind a fresh, separately auditable generation."""
        return self._change_brain_binding("rotate", member_id, connection_id, expected_generation, operation_id)

    def repair_memory_model(self, member_id, connection_id, expected_generation, operation_id):
        """Select a configured recipient for a held task; explicit resume is separate."""
        self._current()
        if self.memories is None or not self._member_available(member_id):
            raise PermissionError("Member synthetic memory is unavailable")
        return self._change_brain_binding("repair", member_id, connection_id, expected_generation, operation_id)

    @contextmanager
    def _memory_binding_admission(self, member_id):
        """Order local generation changes with writes under their captured generation."""
        if self.memories is None:
            yield
        else:
            context = Context(member_id, self.context.scope, self.context.guest_boot)
            # Memory writers validate the generation while holding this same
            # writer lock. Keep memory-before-brains ordering through commit.
            with self.memories.admission(context):
                yield

    @contextmanager
    def _model_admission(self):
        # Two local workers can otherwise race for the nonblocking profile
        # lock between reservation and dispatch. Never hold this over inference.
        with status_lock(self._model_admission_lock), _configuration_lock(self.root):
            yield

    @owned_mutation
    def _change_brain_binding(self, action, member_id, connection_id, expected_generation, operation_id):
        if not self._member_available(member_id):
            raise PermissionError("Member unavailable")
        arguments = {"member_id": member_id, "connection_id": connection_id,
                     "revision": 1, "expected_generation": expected_generation}
        BrainsAdapter.commands[action].validate(arguments)
        with self._model_admission():
            target = self.connection(connection_id, actor_human_id=self.humans.member_creator(member_id))
            binding = self.member_account(member_id)
            if binding["state"] == "pending" or (subscription_route(target) and (
                    binding["state"] != "bound" or not matches_subscription(target, binding))):
                return account_reply("rejected", reason="account_binding_unresolved")
            observed = self._read_brain(member_id)
            if observed["status"] != "known":
                return observed
            with self._brain_session(member_id, observed, target=connection_id) as (session, _):
                # The brain journal is the sole current-route authority. No
                # profile rewrite follows its atomic binding transition.
                command = {"version": 1, "action": action,
                    "arguments": arguments, "operation_id": operation_id}
                if action == "bind":
                    with self._memory_binding_admission(member_id):
                        return session.execute("brains", command)
                return session.execute("brains", command)

    def brain(self, member_id, action, *, operation_id=None, objective=None, cursor=0,
              generation=None, wait_seconds=None, target_operation_id=None, require_habitat=False):
        """Use the shared admission ledger for member brain activity."""
        if (action not in {"run", "read", "events", "resume", "interrupt", "lookup"}
                or type(require_habitat) is not bool or require_habitat and action != "run"
                or wait_seconds is not None and (type(wait_seconds) not in (float, int)
                    or not math.isfinite(wait_seconds) or not .1 <= wait_seconds <= 3600)
                or generation is not None and (action != "events" or type(generation) is not int or generation < 1)):
            raise ValueError("Invalid core brain request")
        if action in {"run", "resume", "interrupt", "lookup"} and (
                type(operation_id) is not str or re.fullmatch(r"[0-9a-f]{32}", operation_id) is None):
            raise ValueError("An original operation ID is required")
        if target_operation_id is not None:
            identifier(target_operation_id)
        if action == "run":
            from .activity import habitat_ready, validate_submit
            validate_submit(member_id, operation_id, objective)
            # Check before foreground recovery can change an unrelated turn.
            # Existing receipts still go through the original request check.
            if (require_habitat and self._resources.lookup(operation_id).get("reason") == "operation_unknown"
                    and not habitat_ready(self, member_id)):
                prior = self.brain(member_id, "lookup", operation_id=operation_id)
                if prior.get("reason") == "operation_not_found":
                    return account_reply("rejected", reason="running_habitat_required")
                if prior["status"] != "known":
                    return prior
        if action in {"run", "resume"} and self.humans.activity_paused(member_id):
            return account_reply("rejected", reason="human_suspended")
        if action == "run" and not self._execution.owned:
            # A foreground caller must prove exclusive startup ownership before
            # retiring a dead worker. Keep ordinary execution on the shared lock.
            from .model_recovery import recover_foreground_worker
            recover_foreground_worker(self, member_id, operation_id, objective)
        return self._brain_command(member_id, action, operation_id=operation_id, objective=objective, cursor=cursor,
            generation=generation, wait_seconds=wait_seconds, target_operation_id=target_operation_id)

    @owned_command
    def _brain_command(self, member_id, action, **options):
        if action == "events" and self.conversations_enabled:
            self.maintain_conversations()
        from .activity import operate
        outcome = operate(self, member_id, action, **options)
        result = outcome.get("result") or {}
        if (action in {"run", "resume"} and outcome["status"] == "known"
                and result.get("operation_state") == "completed" and self.profile.get("synthetic_memory") is None):
            successor = (result.get("brain") or {}).get("turn_id")
            if successor:
                try:
                    BrainManager.reclaim_outputs(self.root / "brains", self.root / "harness", self.context,
                        member_id, successor, settled=lambda op: self._resources.output_settled(member_id, op))
                except (OSError, sqlite3.Error, ValueError, LookupError, TypeError, AttributeError) as error:
                    # Maintenance is retryable. Never change a completed result.
                    logging.getLogger(__name__).warning("Output cleanup deferred (%s)", type(error).__name__)
        return outcome

    def _activity_dispatch(self, call, kind, operation_id):
        from .activity import dispatch
        if self._decisions.blocks_admission(call.member_id) or self._resources.host_frozen():
            return False
        original = call.original_operation_id or call.turn_id or call.operation_id
        with ExitStack() as locks:
            if self.conversations_enabled:
                from .chat import store
                conversations = store(self)
                locks.enter_context(conversations.admission(call.member_id))
                if conversations.wake_source_valid(call.member_id, original) is False:
                    return False
            locks.enter_context(self._autonomy.admission(call.member_id))
            autonomous = self._autonomy.lookup(call.member_id, original)
            if autonomous["status"] == "known":
                value = autonomous.get("result") or {}
                if (value.get("source") is None or not self._autonomy.valid(call.member_id, original)
                        or not self._autonomous_source_valid(call.member_id, value["source"],
                                                            admitted=value["state"] == "admitted")):
                    return False
            elif autonomous["status"] != "unknown":
                return False
            return dispatch(self, call, kind, operation_id)

    def _activity_dispatch_result(self, call, kind, operation_id, state):
        from .activity import settle_dispatch
        return settle_dispatch(self, call, kind, operation_id, state)

    def _operate_brain(self, member_id, action, *, operation_id=None, objective=None, cursor=0,
                       generation=None, wait_seconds=None, target_operation_id=None):
        """Operate the current generation, preserving original-operation lookup.

        Reads never boot a guest or call a model. Historical events accept their
        explicit generation; original turn IDs retain their original arguments.
        Foreground calls wait for the original operation. The legacy
        wait_seconds argument remains accepted but never cancels activity.
        Use the service for detached commands and bounded client waiting.
        Interrupt returns its admission receipt when wait_seconds is None;
        observe the original turn separately to establish final termination.
        """
        if not self._member_available(member_id):
            member = self.execute("members", "read", {"member_id": member_id})
            if (action not in {"read", "events", "lookup"} or member["status"] != "known"
                    or member["result"]["member"]["identity_state"] != "removed"):
                raise PermissionError("Member unavailable")
        observed = self._read_brain(member_id)
        if observed["status"] != "known" or action == "read":
            return observed
        if action in {"run", "resume"}:
            binding = self.member_account(member_id)
            route = self._route(member_id, observed["result"]["brain"])
            if binding["state"] == "pending" or (route is not None and subscription_route(route)
                                                and (binding["state"] != "bound" or not matches_subscription(route, binding))):
                return account_reply("rejected", reason="account_binding_unresolved")
            reason = self._ensure_private_state_for_continuation(member_id)
            if reason:
                return account_reply("rejected", reason=reason)
        if action in {"lookup", "events"}:
            with self._brain_reader(member_id) as session:
                if action == "lookup":
                    return self._brain_lookup(session, member_id, operation_id)
                selected_generation = generation or max(1, observed["result"]["brain"]["generation"])
                return session.execute("brains", {"version": 1, "action": "events", "arguments": {
                    "member_id": member_id, "generation": selected_generation, "cursor": cursor, "limit": 32}})
        pending_observations = []
        with self._brain_session(member_id, observed, pending_observations,
                                 reuse_live=action == "interrupt") as (session, connection_id):
            brain = observed["result"]["brain"]
            active_generation = max(1, brain["generation"])

            def command(name, arguments, op=None):
                value = {"version": 1, "action": name, "arguments": {"member_id": member_id, **arguments}}
                if op is not None:
                    value["operation_id"] = op
                return value

            def lookup(op):
                return self._brain_lookup(session, member_id, op)

            def interrupt():
                arguments = {"generation": active_generation}
                if target_operation_id is not None:
                    arguments["expected_turn_id"] = target_operation_id
                return session.execute("brains", command("interrupt", arguments, uuid4().hex))

            def wait(value):
                observed = session.execute("brains", value)
                while (observed.get("result") or {}).get("operation_state") in {"queued", "running"}:
                    time.sleep(.03)
                    observed = session.lookup(observed["operation"])
                return observed

            try:
                if action == "interrupt" and wait_seconds is None:
                    observed = session.execute("brains", command(action,
                        {"generation": active_generation, **({"expected_turn_id": target_operation_id}
                            if target_operation_id else {})}, operation_id))
                    pending_observations.append(observed)
                    return observed
                if action in {"resume", "interrupt"}:
                    return wait(command(action, {"generation": active_generation,
                        **({"expected_turn_id": target_operation_id} if target_operation_id else {})}, operation_id))
                original = lookup(operation_id)
                if original["status"] == "known":
                    original_generation = original["result"]["brain"]["generation"]
                    return wait(command("submit", {"generation": original_generation, "prompt": objective}, operation_id))
                if original.get("reason") != "operation_not_found":
                    return original
                stable = lambda name: hashlib.sha256((self.profile["profile_id"] + member_id + name).encode()).hexdigest()[:32]
                if brain["state"] == "unbound":
                    with self._model_admission():
                        self._current()
                        if self._member_connection(member_id) != connection_id:
                            raise PermissionError("Member model assignment changed before binding")
                        with self._memory_binding_admission(member_id):
                            observed = session.execute("brains", command("bind", {"connection_id": connection_id,
                                "revision": 1, "expected_generation": 0}, stable("bind")))
                    if observed["status"] != "known":
                        return observed
                    brain = observed["result"]["brain"]
                    active_generation = brain["generation"]
                if brain["session_id"] is None:
                    from .activity import open_operation_id
                    open_id = open_operation_id(self, member_id, active_generation)
                    observed = wait(command("open", {"generation": active_generation}, open_id))
                    if (observed.get("result") or {}).get("operation_state") != "ready":
                        return observed
                return wait(command("submit", {"generation": active_generation, "prompt": objective}, operation_id))
            except KeyboardInterrupt:
                interrupt()
                raise

    # ── Multi-human management & Core departure deletion state machine ──

    def list_humans(self, *, actor_human_id=None):
        """Return registered humans visible to the caller (all for admin, self for regular human)."""
        self._current()
        caller = self._resolve_human(actor_human_id)
        return self.humans.list_humans(caller_human_id=caller)

    @owned_mutation
    def add_human(self, display_name, linux_uid, operation_id, *, actor_human_id=None):
        """Register a new regular human member bound to a dedicated Linux UID (admin only)."""
        self._current(exact=True)
        caller = self._resolve_human(actor_human_id)
        return self.humans.add_human(
            caller,
            display_name=display_name,
            linux_uid=linux_uid,
            operation_id=operation_id,
        )

    def _departure_targets(self, human_id):
        for request_id in self._decisions.births.reconcile_creator(human_id):
            self._sync_birth_retained(request_id)
        return self.humans.members_for_creator(human_id)

    @owned_mutation
    def request_human_leave(self, *, actor_human_id):
        """Step 1 of voluntary departure for a regular human: return members to be deleted and confirmation token."""
        self._current()
        caller = self._resolve_human(actor_human_id)
        created = self._departure_targets(caller)
        if self.humans.is_admin(caller):
            return account_reply("rejected", reason="admin_cannot_leave")
        impact = self._departure_preview(caller, created)
        result = self.humans.request_leave(caller, member_ids=created, impact=impact)
        if result["status"] == "known":
            result["result"].update(impact)
        return result

    def _departure_preview(self, human_id, members):
        store = self._conversations_for_purge()
        groups = store.groups_owned_by([human_id, *members]) if store else []
        human = self.humans.get(human_id)
        return {"login_name": human.get("login_name"), "group_ids": groups,
                "connection_count": sum(entry.get("owner_human_id") == human_id
                                        for entry in self.profile.get("connections", {}).values()),
                "account_count": sum(entry.get("owner_human_id") == human_id
                                     for entry in self._accounts.read().get("accounts", {}).values())}

    @owned_mutation
    def preview_human_removal(self, human_id, *, actor_human_id):
        if not self.humans.is_admin(actor_human_id):
            return account_reply("rejected", reason="admin_required")
        human = self.humans.get(human_id)
        if not human or human["role"] == "admin" or human["state"] not in ("active", "suspended"):
            return account_reply("rejected", reason="human_not_removable")
        members = self._departure_targets(human_id)
        preview = dict(human_id=human_id, member_ids=members, member_count=len(members),
                       **self._departure_preview(human_id, members))
        return account_reply("known", {**preview, "confirmation": digest(["remove", preview])})

    @owned_mutation
    def confirm_human_leave(self, confirmation, operation_id, *, actor_human_id):
        """Step 2 of voluntary departure: start durable Core deletion of the human's created members and assets."""
        self._current(exact=True)
        caller = self.humans.admin_id if actor_human_id is None else actor_human_id
        if self.humans.get(caller) is None:
            return account_reply("rejected", reason="human_not_authorized")
        with self._decisions.births.registration_guard(caller), self.humans.identity_guard():
            created = self._departure_targets(caller)
            started = self.humans.confirm_leave(
                caller,
                confirmation=confirmation,
                impact=self._departure_preview(caller, created) if self.humans.is_active(caller) else None,
                member_ids=created,
                operation_id=operation_id,
            )
        if started["status"] != "known":
            return started
        domain_receipts.admitted(operation_id)
        job = self.execute_departure(caller)
        state = "departed" if job["phase"] == "completed" else "departing"
        return account_reply("known", {"human_id": caller, "state": state, "departure": job})

    @owned_mutation
    def remove_human(self, human_id, operation_id, *, actor_human_id=None, confirmation=None):
        """Admin-only removal of a regular human, triggering durable Core deletion of their members and assets."""
        self._current(exact=True)
        caller = self._resolve_human(actor_human_id)
        if type(human_id) is not str:
            return account_reply("rejected", reason="invalid_human_id")
        with self._decisions.births.registration_guard(human_id), self.humans.identity_guard():
            human = self.humans.get(human_id)
            if human and human["role"] == "member" and human["state"] in ("active", "suspended"):
                preview = self.preview_human_removal(human_id, actor_human_id=caller)
                if preview["status"] != "known":
                    return preview
                if confirmation != preview["result"]["confirmation"]:
                    return account_reply("rejected", reason="removal_confirmation_mismatch")
            created = self._departure_targets(human_id) if human else []
            started = self.humans.remove_human(
                caller,
                human_id=human_id,
                member_ids=created,
                operation_id=operation_id,
            )
        if started["status"] != "known":
            return started
        domain_receipts.admitted(operation_id)
        job = self.execute_departure(human_id)
        state = "departed" if job["phase"] == "completed" else "departing"
        return account_reply("known", {"human_id": human_id, "state": state, "departure": job})

    def departure_status(self, human_id=None, *, actor_human_id=None):
        """Inspect departure cleanup progress (admin sees all; regular human sees own only)."""
        self._current()
        caller = self._resolve_human(actor_human_id)
        if not self.humans.is_admin(caller):
            if human_id is not None and human_id != caller:
                return account_reply("rejected", reason="admin_required")
            human_id = caller
        if human_id is not None:
            identifier(human_id)
            job = self.humans.departure_status(human_id)
            if job is None:
                return account_reply("rejected", reason="departure_not_found")
            return account_reply("known", {"departure": job})
        return account_reply("known", {"departures": self.humans.departure_status()})

    def _conversations_for_purge(self):
        """Return the ConversationStore if conversations storage exists on disk."""
        if not (self.root / "conversations" / "messages.sqlite3").exists():
            return None
        from .chat import store
        return store(self)

    @staticmethod
    def _purge_chat(conversations, actor, purged_groups):
        groups = conversations.purge_groups_owned_by(actor)
        if groups["status"] != "known" or (groups["result"] or {}).get("owner_id") != actor:
            raise ValueError("Group removal unconfirmed")
        for group in groups["result"]["purged_groups"]:
            if group not in purged_groups:
                purged_groups.append(group)
        result = conversations.purge_actor_data(actor)
        if result["status"] != "known" or (result["result"] or {}).get("actor_id") != actor:
            raise ValueError("Chat removal unconfirmed")

    def _purge_personal_state(self, member_id):
        if self.memories is None:
            with _configuration_lock(self.root):
                self._current(exact=True)
                self._open_configured_memory()
        if self.memories is None:
            return "memory_store_unavailable"
        outcome = self.memories.purge_member(self.context, member_id)
        if (outcome.status != "known" or (outcome.result or {}).get("member_id") != member_id
                or outcome.result.get("purged") is not True):
            return outcome.reason or "memory_purge_unconfirmed"
        self._autonomy.purge_member(member_id)
        self._startup_wakes.pop(member_id, None)
        BrainManager.purge_member(self.root / "brains", self.root / "harness", member_id)
        private = self.members.purge_member_private_state(self.context, member_id)
        if (private.status != "known" or (private.result or {}).get("member_id") != member_id
                or private.result.get("identity_state") not in {"removed", "absent"}):
            return private.reason or "private_purge_unconfirmed"
        return None

    @owned_mutation
    def execute_departure(self, human_id):
        """Idempotently drive one pending human-departure job to completion (crash-recoverable)."""
        import shutil
        identifier(human_id)
        if self.humans.is_admin(human_id):
            raise PermissionError("Permanent administrator cannot depart")
        job = self.humans.departure_status(human_id)
        if job is None:
            raise ValueError("Unknown departure job")
        if job["phase"] == "completed":
            return job
        if job["phase"] == "removing_linux_account":
            return self._finish_departure(job, job["details"])
        details = dict(job.get("details") or {})
        purged_groups = list(details.get("groups_purged") or [])

        # Phase 1: Withdraw and wipe all pending birth requests for this human.
        if not details.get("births_purged"):
            job = self.humans.update_departure_phase(human_id, "purging_births")
            withdrawn = self._decisions.births.withdraw_all_for_requester(human_id) or {}
            withdrawn_ids = list(
                withdrawn.get("withdrawn_request_ids")
                or (withdrawn.get("result") or {}).get("withdrawn_request_ids")
                or ()
            )
            self._sync_birth_records(withdrawn_ids)
            details["births_purged"] = True
            details["withdrawn_births"] = withdrawn_ids
            job = self.humans.update_departure_phase(human_id, "purging_births", details=details)

        # Phase 2: Seal and thoroughly purge every member created by this human.
        job = self.humans.update_departure_phase(human_id, "purging_members")
        conversations = self._conversations_for_purge()
        departed_members = [task["member_id"] for task in job["member_tasks"]]
        for task in job["member_tasks"]:
            member_id = task["member_id"]
            if task["state"] == "purged" and task["verified"]:
                continue
            seal_op = digest(["departure-seal", job["operation_id"], member_id])[:32]
            sealed = self._decisions.seal_for_human_departure(
                member_id, departing_human_id=human_id, operation_id=seal_op,
            )
            if sealed["status"] != "known":
                self.humans.update_member_task(
                    human_id, member_id, "failed", error=sealed.get("reason") or "seal_failed",
                )
                continue
            self.humans.update_member_task(human_id, member_id, "sealed")

            # Close any live in-memory brain manager for this member.
            with self._brain_sessions_lock:
                live = self._brain_sessions.pop(member_id, None)
            if live is not None:
                try:
                    live[0].close(wait=False)
                except Exception:
                    pass

            # Stop VM, release ports, retire allocation, and wipe habitat disk directory.
            habitat_out = self.habitats.purge_member(self.context, member_id)
            stop_status = (habitat_out.result or {}).get("stop_status")
            if (habitat_out.status != "known" or (habitat_out.result or {}).get("member_id") != member_id
                    or habitat_out.result.get("purged") is not True):
                self.humans.update_member_task(
                    human_id, member_id, "failed",
                    stop_status=stop_status or "stop_unconfirmed",
                    error=habitat_out.reason or "habitat_purge_unconfirmed",
                )
                continue

            # Purge brain, harness, memory, and member private state (keeping minimal B17 tombstone).
            try:
                error = self._purge_personal_state(member_id)
            except (OSError, ValueError, sqlite3.Error):
                error = "personal_state_purge_pending"
            if error:
                self.humans.update_member_task(human_id, member_id, "failed", stop_status=stop_status, error=error)
                continue
            self._resources.release_retained("sealed_member", member_id)
            self._resources.release_retained("removed_member", member_id)

            # Close and thoroughly purge any groups owned by this deleted member, plus its chat copies.
            if conversations is not None:
                self._purge_chat(conversations, member_id, purged_groups)

            self.humans.update_member_task(
                human_id, member_id, "purged", stop_status=stop_status, error=None,
            )

        job = self.humans.departure_status(human_id)
        if not self.humans.purges_verified(job):
            return job

        # Phase 3: Close and thoroughly purge all groups owned by the departing human + their chat data.
        job = self.humans.update_departure_phase(human_id, "purging_groups")
        if conversations is not None:
            self._purge_chat(conversations, human_id, purged_groups)
        details["groups_purged"] = purged_groups
        job = self.humans.update_departure_phase(human_id, "purging_groups", details=details)

        # Phase 4: Purge human's accounts, connections, defaults, API keys, mailbox, and private folder.
        job = self.humans.update_departure_phase(human_id, "purging_human_assets")
        departed_set = set(departed_members)
        with _configuration_lock(self.root):
            self._current()
            updated = json_copy(self.profile)
            existing_conns = dict(updated.get("connections", {}))
            removed_conns = {cid for cid, entry in existing_conns.items()
                             if entry.get("owner_human_id") == human_id}
            if removed_conns:
                updated["connections"] = {cid: entry for cid, entry in existing_conns.items()
                                          if cid not in removed_conns}
                # Publish the complete removal atomically. Orphan policies and
                # creation intents would make the profile impossible to reopen.
                for section in ("request_policies", "context_policies", "context_windows", "context_disabled"):
                    for cid in removed_conns:
                        updated.get(section, {}).pop(cid, None)
                for op, intent in list(updated.get("creation_intents", {}).items()):
                    if intent["connection_id"] in removed_conns:
                        del updated["creation_intents"][op]
                        updated.get("binding_reservations", {}).pop(op, None)
                for model in list(updated.get("unresolved_context", {})):
                    if sum(c["model"] == model for c in updated["connections"].values()) < 2:
                        del updated["unresolved_context"][model]
            if "member_connections" in updated:
                updated["member_connections"] = {
                    mid: cid for mid, cid in updated["member_connections"].items()
                    if mid not in departed_set and cid not in removed_conns
                }
            if "human_defaults" in updated:
                updated["human_defaults"] = {
                    hid: cid for hid, cid in updated["human_defaults"].items()
                    if hid != human_id and cid not in removed_conns
                }
            self._save_profile(updated)

            account_state = self._accounts.read()
            removed_accounts = {aid for aid, entry in account_state.get("accounts", {}).items()
                                if entry.get("owner_human_id") == human_id}
            if removed_accounts or departed_set:
                account_state["accounts"] = {
                    aid: entry for aid, entry in account_state.get("accounts", {}).items()
                    if aid not in removed_accounts
                }
                account_state["bindings"] = {
                    mid: entry for mid, entry in account_state.get("bindings", {}).items()
                    if mid not in departed_set and entry.get("account_id") not in removed_accounts
                }
                self._accounts.write(account_state)

        self._mailboxes.purge(human_id)
        human_dir = self.root / "humans" / human_id
        if os.path.lexists(human_dir):
            if human_dir.is_symlink():
                raise PermissionError("Human state directory cannot be a symlink")
            if human_dir.resolve().parent == (self.root / "humans").resolve():
                shutil.rmtree(human_dir)

        details["human_assets_purged"] = True
        return self._finish_departure(job, details)

    def _finish_departure(self, job, details):
        human_id = job["human_id"]
        human = self.humans.get(human_id)
        if human.get("login_name"):
            self.humans.update_departure_phase(human_id, "removing_linux_account", details=details)
            reply = self.access.remove(human, job["operation_id"])
            if reply["status"] != "known":
                return self.humans.update_departure_phase(
                    human_id, "removing_linux_account", details={"linux_error": reply["reason"]})
            details.update(linux_account_removed=True, linux_error=None)
        return self.humans.complete_departure(human_id, details=details)

    @owned_mutation
    def process_pending_departures(self):
        """Resume any incomplete human-departure deletion jobs after startup or crash recovery."""
        self._current(exact=True)
        return [self.execute_departure(job["human_id"]) for job in self.humans.pending_departures()]

