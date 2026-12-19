"""Scoped recovery material and an inert, independently authorized read view.

This is private local staging, not an encrypted backup repository. It cannot
create a Core profile, release occupancy, refresh credentials or dispatch work.
"""

from contextlib import ExitStack
import hashlib
from pathlib import Path
import random
import re
import shutil
import sqlite3
import tempfile
import time
from uuid import uuid4

from reef._foundation import RecoveryBusy, canonical, digest, recovery_rows, safe_directory
from reef.brains import BrainManager
from reef.capabilities import Context
from reef.memories import RevisionKeys
from .accounts import identifier, reply
from .control_storage import headroom
from . import recovery_lifecycle, recovery_parts, recovery_receipts
from .recovery_io import MAX_BYTES, _json, _private, _read, _sync, _write, staging_margin


FORMAT = "reef-critical-recovery-v1"
HEADER_BYTES = recovery_parts.MAX_PART_BYTES
PART_BYTES = recovery_parts.MAX_PART_BYTES
MAX_AGE_NS = 30 * 86400 * 10 ** 9
SECTIONS = {"configuration", "members", "brains", "habitats", "memories", "core"}
UNCOVERED = ["encrypted_external_repository", "current_independent_controls",
             "old_execution_owner_fence", "guest_disks", "guest_operation_journals",
             "provider_reauthorization", "runtime_resumption", "custody_disposal"]
EXCLUDED = ["ordinary_chat_bodies", "invitation_payloads", "transient_model_context",
            "browser_profiles", "oauth_tokens", "provider_secrets"]


def _destination(value, source=None):
    path = Path(value).absolute()
    safe_directory(path.parent)
    _private(path.parent, directory=True)
    if source is not None and (path == source or source in path.parents):
        raise ValueError("Recovery staging must be outside the live Core profile")
    if path.exists() or path.is_symlink():
        raise FileExistsError("Recovery destination already exists")
    return path


def _verify_parts(root, manifest, payload, visit=None, read=None):
    def local(index):
        name = recovery_parts.name(index, chat="chat_parts" in manifest)
        return _read(root / name, recovery_parts.MAX_PART_BYTES)

    recovery_parts.verify(manifest, payload, read or local, _json, visit=visit)


def verify_bundle(root, *, expected_digest=None, staged=False, visit=None, read_part=None):
    root = safe_directory(root)
    _private(root, directory=True)
    manifest_bytes = _read(root / "manifest.json", 65536)
    manifest = _json(manifest_bytes)
    fields = {"format", "operation_id", "request_hash", "profile_id", "scope", "captured_at_ns",
              "authorized_members", "payload_bytes", "payload_sha256", "sections", "excluded", "uncovered"}
    version = manifest.get("format") if type(manifest) is dict else None
    partitioned = version in (recovery_parts.V3_FORMAT, recovery_parts.FORMAT)
    split = partitioned or version == recovery_parts.CHAT_FORMAT
    if version == recovery_parts.FORMAT:
        fields.add("coverage")
        if manifest.get("coverage") != recovery_lifecycle.COVERAGE:
            raise ValueError("Incomplete lifecycle coverage declaration")
    legacy_chat = version == recovery_parts.CHAT_FORMAT
    if split:
        fields.add("chat_parts" if legacy_chat else "parts")
    header_limit = HEADER_BYTES if partitioned else MAX_BYTES
    if (type(manifest) is not dict or set(manifest) != fields or not split and manifest["format"] != FORMAT
            or type(manifest["captured_at_ns"]) is not int or manifest["captured_at_ns"] <= 0
            or manifest["excluded"] != EXCLUDED or manifest["uncovered"] != UNCOVERED
            or type(manifest["sections"]) is not dict or set(manifest["sections"]) != SECTIONS
            or type(manifest["payload_bytes"]) is not int or not 0 < manifest["payload_bytes"] <= header_limit):
        raise ValueError("Invalid recovery manifest")
    for field in ("operation_id", "profile_id"):
        identifier(manifest[field])
    if not partitioned:
        members = manifest["authorized_members"]
        if type(members) is not list or members != sorted(set(members)):
            raise ValueError("Invalid recovery member scope")
        for member in members:
            identifier(member)
    observed = digest(manifest)
    if expected_digest is not None and observed != expected_digest:
        raise ValueError("Recovery manifest differs from trusted digest")
    if split:
        recovery_parts.validate(recovery_parts.summary(manifest), allow_empty=not legacy_chat)
    fixed = {"manifest.json", "critical.json"}
    if staged:
        fixed.add("restore.json")
    recovery_parts.check_members(root, fixed, 0 if read_part else recovery_parts.summary(manifest).get("count", 0),
                                 staged=staged, chat=legacy_chat)
    payload_bytes = _read(root / "critical.json", header_limit)
    if (len(payload_bytes) != manifest["payload_bytes"]
            or hashlib.sha256(payload_bytes).hexdigest() != manifest["payload_sha256"]):
        raise ValueError("Incomplete or changed recovery payload")
    payload = _json(payload_bytes)
    if type(payload) is not dict or set(payload) != SECTIONS:
        raise ValueError("Invalid recovery sections")
    if any(digest(payload[key]) != manifest["sections"][key] for key in SECTIONS):
        raise ValueError("Recovery dependency digest differs")
    if (type(payload["core"]) is not dict or type(payload["configuration"]) is not dict
            or payload["configuration"].get("profile_id") != manifest["profile_id"]
            or payload["configuration"].get("scope") != manifest["scope"]):
        raise ValueError("Recovery identity differs")
    chat = payload["core"].get("conversations")
    if split:
        _verify_parts(root, manifest, payload, visit, read_part)
    elif isinstance(chat, dict) and chat.get("state") == "partitioned":
        raise ValueError("Missing chat recovery manifest")
    return manifest, payload, observed


def lookup_export(core, operation_id):
    core._current()
    identifier(operation_id)
    try:
        original = recovery_receipts.lookup(core.root / "recovery", operation_id)
    except (OSError, ValueError, sqlite3.Error):
        return reply("unknown", reason="recovery_receipt_unavailable")
    if original is None:
        return reply("unknown", reason="operation_not_found")
    # A receipt records observations only. Do not reconstruct, retry or infer
    # completion from an absent destination after a crash.
    return reply("known", {key: original[key] for key in (
        "operation_id", "state", "captured_at_ns", "bundle_digest", "reason")})


def _connection_manifest(core):
    """Public route rows only. Tokens and API keys stay in their excluded stores."""
    for connection_id in core.registered_connection_ids():
        configured = core.connection(connection_id)
        route = {key: configured[key] for key in (
            "connection_id", "provider", "model", "endpoint", "auth_method")}
        route["owner_human_id"] = core._connection_owner(core.profile["connections"][connection_id])
        if "credential_ref" in configured:
            route["credential_ref"] = configured["credential_ref"]
        yield route


def export_recovery(core, destination, operation_id, *, members, authorize):
    from .runtime import _configuration_lock

    identifier(operation_id)
    if (type(members) not in (list, tuple)
            or len(set(members)) != len(members) or not callable(authorize)):
        raise ValueError("An explicit member scope and current export authority are required")
    members = sorted(identifier(member) for member in members)
    destination = Path(destination).absolute()
    request_hash = digest({"profile_id": core.profile["profile_id"], "destination": str(destination),
                           "members": members})
    folder = core.root / "recovery"
    deadline = None
    admitted = False
    for retry in range(5):
        try:
            with core._execution.hold(), _configuration_lock(core.root):
                core._current(exact=True)
                try:
                    prior = recovery_receipts.lookup(folder, operation_id)
                except (OSError, ValueError, sqlite3.Error):
                    return reply("unknown", reason="recovery_receipt_unavailable")
                if not admitted and prior is not None:
                    if prior["request_hash"] != request_hash:
                        return reply("rejected", reason="operation_conflict")
                    return lookup_export(core, operation_id)
                if admitted and (not prior or prior["request_hash"] != request_hash
                                 or prior["state"] != "unknown" or prior["reason"] != "capture_unconfirmed"):
                    return lookup_export(core, operation_id)
                margin, reason = _preflight(core, destination, members, authorize)
                if reason:
                    if reason.endswith("_capacity"):
                        core._recovery_export_blocked = reason
                    if not admitted:
                        return reply("rejected", reason=reason)
                    recovery_receipts.interrupted(folder, operation_id, reason)
                    break
                if not admitted:
                    try:
                        recovery_receipts.start(folder, operation_id, request_hash, time.time_ns())
                    except (OSError, ValueError, sqlite3.Error):
                        core._recovery_export_blocked = "recovery_receipt_unavailable"
                        return reply("unknown", reason="recovery_receipt_unavailable")
                    admitted = True
                    core._recovery_export_blocked = None
                _capture(core, destination, operation_id, request_hash, members, authorize, margin)
                break
        except _SourceBusy:
            if not admitted:
                raise
            # Only a failed attempt to take a source barrier can reach here.
            # No destination exists and all claims and scratch files are closed.
            now = time.monotonic()
            if deadline is None:
                deadline = now + 0.5
            delay = random.uniform(0.01, 0.02) * 2 ** retry
            if retry == 4 or now + delay >= deadline:
                recovery_receipts.interrupted(folder, operation_id, "capture_busy_timeout")
                break
            time.sleep(delay)
            if time.monotonic() >= deadline:
                recovery_receipts.interrupted(folder, operation_id, "capture_busy_timeout")
                break
        except (OSError, ValueError, sqlite3.Error):
            if not admitted:
                raise
            # Never resume an interrupted publication or infer completion from files.
            break
    return lookup_export(core, operation_id)


def _export_allowed(authorize, member):
    try:
        return authorize(member) is True
    except Exception:
        return False


def _preflight(core, destination, members, authorize):
    from .chat import host_floor

    if any(not _export_allowed(authorize, member) for member in members):
        return None, "recovery_export_not_authorized"
    if members:
        # Normal member reads have a writer timeout. Pin the registry first
        # so preflight cannot wait out a busy source or repair a hot journal.
        try:
            with core.members.recovery_snapshot(core.context, defer=True):
                if not all(core._member_available(member) for member in members):
                    return None, "recovery_export_not_authorized"
        except RecoveryBusy:
            # Admission only records an attempt. The cut checks membership
            # again under its own non-waiting barrier before streaming.
            pass
    destination = _destination(destination, core.root)
    try:
        margin = staging_margin(core.root, destination.parent, host_floor(core))
        free = shutil.disk_usage(destination.parent).free
    except OSError:
        free = None
    if type(free) is not int or free < HEADER_BYTES + margin:
        return None, "recovery_staging_capacity"
    if headroom(core.root)["admission_closed"]:
        return None, "recovery_receipt_capacity"
    return margin, None


class _SourceBusy(Exception):
    """Only failure to acquire a source barrier can be retried."""


def _capture(core, destination, operation_id, request_hash, members, authorize, margin):
    from .recovery_sources import capture_sources

    folder = core.root / "recovery"
    # Spool metadata only. Publication and verification run after the
    # capture barriers release. The private scratch file never becomes a checkpoint.
    with tempfile.TemporaryFile(dir=destination.parent) as spool:
        parts = recovery_parts.Capture(spool, destination.parent, operation_id, PART_BYTES, HEADER_BYTES + margin)
        with ExitStack() as capture:
            def reserve(context):
                try:
                    return capture.enter_context(context)
                except RecoveryBusy as error:
                    raise _SourceBusy from error

            # Take the entire cut before projecting even the first row. A
            # busy last store must not trigger a rescan of the earlier ones.
            identities = reserve(core.members.recovery_snapshot(
                core.context, emit=parts.sink("members"), defer=True))
            if not all(core._member_available(member) for member in members):
                recovery_receipts.interrupted(folder, operation_id, "recovery_export_not_authorized")
                return
            brains = reserve(BrainManager.recovery_snapshot(
                core.root / "brains", core.context, members=core.members,
                authorize=core._operator_authority, emit=parts.sink("brains"), defer=True))
            habitats = reserve(core.habitats.recovery_snapshot(
                core.context, emit=parts.sink("habitats"), defer=True))
            sources = reserve(capture_sources(core, emit=parts.sink("core"), defer=True))
            memory = {"state": "not_enabled", "members": []}
            if core.memories is not None and members:
                contexts = [Context(member, core.context.scope, core.context.guest_boot) for member in members]
                allowed = set(members)

                def remember(key, row):
                    if key == "records" and "record" in row:
                        trace(digest([row["member_id"], row["reference"]]))
                    parts.emit("memories." + key, row)

                read_memory = reserve(core.memories.recovery_snapshot(
                    contexts, export_authorize=lambda context: context.principal in allowed
                    and _export_allowed(authorize, context.principal), emit=remember, defer=True))
                with recovery_receipts.trace(folder, operation_id) as trace:
                    memory = read_memory()
            elif core.memories is not None:
                memory = {"state": "not_selected", "members": []}
            elif members:
                raise ValueError("Selected memory custody is not enabled")
            payload = {"members": identities(), "brains": brains(), "habitats": habitats(),
                       "memories": memory, "core": sources()}
            for member in members:
                if not _export_allowed(authorize, member):
                    raise PermissionError("Recovery export authority changed")
            configuration = {key: core.profile[key] for key in (
                "profile_id", "max_members", "memory_mb", "vcpus", "disk_mb", "budgets")}
            configuration["scope"] = core.context.scope
            configuration["connection_manifest"] = recovery_rows(
                "connection_manifest", _connection_manifest(core), parts.sink("configuration"))
            configuration["default_connection"] = core._default_connection_id()
            configuration["administrator_id"] = core.humans.admin_id
            for table, field in (("human_defaults", "owner_human_id"), ("member_connections", "member_id")):
                routes = ({field: owner, "connection_id": route}
                          for owner, route in sorted(core.profile.get(table, {}).items()))
                configuration[table] = recovery_rows(table, routes, parts.sink("configuration"))
            payload["configuration"] = configuration
            encoded = (canonical(payload) + "\n").encode("ascii")
            if len(encoded) > HEADER_BYTES:
                raise ValueError("Recovery projection exceeds its finite budget")
            parts.flush()
            captured_at = time.time_ns()
        # No writer barrier is held during filesystem staging or transfer.
        manifest = {"format": recovery_parts.FORMAT, "operation_id": operation_id, "request_hash": request_hash,
            "profile_id": core.profile["profile_id"], "scope": core.context.scope,
            "captured_at_ns": captured_at, "authorized_members": {"count": len(members), "sha256": digest(members)},
            "payload_bytes": len(encoded), "payload_sha256": hashlib.sha256(encoded).hexdigest(),
            "sections": {key: digest(value) for key, value in payload.items()},
            "parts": parts.inventory.summary(), "coverage": recovery_lifecycle.COVERAGE,
            "excluded": EXCLUDED, "uncovered": UNCOVERED}
        if shutil.disk_usage(destination.parent).free < len(encoded) + parts.inventory.size + margin:
            raise ValueError("Insufficient recovery publication space")
        destination.mkdir(mode=0o700)
        _write(destination / "critical.json", encoded)
        if _read(destination / "critical.json") != encoded:
            raise ValueError("Incomplete critical recovery payload")
        parts.publish(destination, _write)
        recovery_parts.check_members(destination, {"critical.json"}, parts.inventory.count)
        _verify_parts(destination, manifest, payload)
        _write(destination / "manifest.json", (canonical(manifest) + "\n").encode("ascii"))
        _sync(destination)
        _sync(destination.parent)
        _, _, bundle_digest = verify_bundle(destination, expected_digest=digest(manifest))

    recovery_receipts.complete(folder, operation_id, captured_at, bundle_digest)


def recovery_status(core):
    core._current()
    try:
        history = recovery_receipts.status(core.root / "recovery")
        blocked = getattr(core, "_recovery_export_blocked", None)
        state = "local_staging_only" if history["last_local_capture_ns"] else "not_configured"
    except (OSError, ValueError, sqlite3.Error):
        history = {"last_local_capture_ns": None, "unconfirmed_exports": None, "archived_exports": None,
                   "last_attempt_ns": None, "last_attempt_reason": None,
                   "receipt_storage_bytes": None, "receipt_storage_alert": True}
        blocked, state = "recovery_receipt_unavailable", "unknown"
    return {"state": state, "local_export": state, "external_backup_required": False,
            "external_coverage": "not_attached",
            **history, "export_blocked": blocked, "recovery_readiness": "not_established",
            "last_external_capture_ns": None, "checkpoint_age_alert": None,
            "backup_operational": False, "external_checkpoint_age_ns": None,
            "checkpoint_age_target": "not_claimed", "restore_target": "not_claimed",
            "uncovered": list(UNCOVERED)}


def _latest_drill_point(bundles, profile_id, protected, now):
    latest = None
    for source, trusted in bundles:
        root = safe_directory(source)
        if any(root == other or root in other.parents or other in root.parents for other in protected):
            raise ValueError("Recovery drill inputs must be separate")
        if type(trusted) is not str or not re.fullmatch(r"[0-9a-f]{64}", trusted):
            raise ValueError("Each drill point requires an independent digest")
        manifest = verify_bundle(root, expected_digest=trusted)[0]
        if manifest["profile_id"] != profile_id or manifest["captured_at_ns"] > now:
            raise ValueError("Recovery point belongs to another profile or is in the future")
        order = manifest["captured_at_ns"], manifest["operation_id"]
        if latest is None or order > latest[0]:
            latest = order, root, trusted
    if latest is None or now - latest[0][0] >= MAX_AGE_NS:
        raise ValueError("No current recovery point supplied")
    return latest[1:]


def _check_isolation(evidence, current, status, now):
    """Check an external authority's receipt. Never infer a fence from local denial."""
    path, expected = evidence
    encoded = _read(Path(path).absolute(), 4096)
    if hashlib.sha256(encoded).hexdigest() != expected:
        raise ValueError("Isolation attestation differs from its independent checksum")
    row = _json(encoded)
    fields = {"format", "profile_id", "generation", "sequence", "bundle_digest",
              "old_instance_isolated", "observed_at_ns", "valid_until_ns"}
    if (type(row) is not dict or set(row) != fields or row["format"] != "reef-owner-isolation-v1"
            or any(type(row[key]) is not int for key in (
                "generation", "sequence", "observed_at_ns", "valid_until_ns"))
            or any(row[key] != current[key] for key in ("profile_id", "generation", "sequence"))
            or row["bundle_digest"] != status["bundle_digest"]
            or row["old_instance_isolated"] is not True
            or not status["captured_at_ns"] <= row["observed_at_ns"] <= now < row["valid_until_ns"]):
        raise ValueError("Current external isolation evidence does not match the recovery point")


class RecoveryView:
    """An inert archive. Current authority is external and checked on every read.

    When a RecoveryControls ledger is supplied, it lives outside this directory
    and must allow the read at the exact acknowledged sequence. A supplied
    callback must also return literal True. Snapshot grants and files inside
    this archive are not current authority. Missing authority denies access.
    There is deliberately no activation method.
    """

    @classmethod
    def drill(cls, bundles, *, scratch, controls, acknowledged, member_id, memory=None, isolation=None, memory_keys=None):
        """Exercise a restricted restore without opening Core or granting any rights."""
        from .recovery_controls import RecoveryControls

        started, now = time.monotonic_ns(), time.time_ns()
        identifier(member_id)
        scratch = safe_directory(scratch)
        _private(scratch, directory=True)
        if any(scratch.iterdir()) or any((path / "core.json").exists() for path in scratch.parents):
            raise ValueError("Use an empty drill directory outside live profiles")
        if not isinstance(controls, RecoveryControls) or not controls.agrees(acknowledged):
            raise PermissionError("Current recovery controls and witness required")
        for root in (controls.root, controls.witness):
            if root == scratch or root in scratch.parents:
                raise ValueError("Recovery drill directory overlaps current authority")
        current = controls.status()
        profile = current["profile_id"]
        if not profile or current["sequence"] != acknowledged or current["revoked"] or current["terminated"]:
            raise PermissionError("Current recovery authority unavailable")
        source, trusted = _latest_drill_point(
            bundles, profile, (scratch, controls.root, controls.witness), now)
        with tempfile.TemporaryDirectory(dir=scratch, prefix=".reef-drill-") as temporary:
            destination = Path(temporary) / "view"
            cls.stage(source, destination, uuid4().hex, expected_digest=trusted)
            denied = cls(destination)
            if (denied.member(member_id)["status"] != "rejected"
                    or memory is not None and denied.memory(member_id, memory)["status"] != "rejected"):
                raise PermissionError("Restricted view permitted an unauthorized read")
            del denied
            view = cls(destination, controls=controls, acknowledged=acknowledged, memory_keys=memory_keys)
            status = view.status()
            if (status["state"] != "restricted" or status["dispatch_enabled"] is not False
                    or status["bundle_digest"] != trusted or status["profile_id"] != profile
                    or status["read_window_expired"] or status["old_owner_fenced"] is not False):
                raise ValueError("Restricted restore verification failed")
            if view.member(member_id)["status"] != "known":
                raise PermissionError("Recovery identity access check failed")
            if memory is not None and view.memory(member_id, memory)["status"] != "known":
                raise PermissionError("Recovery memory access check failed")
            habitat = view._payload["habitats"]
            excluded_disks = {"guest_disks", "guest_snapshots", "debian_template"}
            if (habitat["coverage"] != "metadata_only"
                    or not excluded_disks.issubset(habitat["uncovered"])):
                raise ValueError("Unknown recovery disk coverage")
            generation = current["generation"]
            for candidate in {max(1, generation - 1), generation}:
                decision = controls.execution(profile, candidate)
                if (decision["status"] != "rejected" or decision["reason"] != "old_owner_not_fenced"
                        or decision["result"]["dispatch_enabled"] is not False):
                    raise PermissionError("Execution isolation check failed")
            if not controls.agrees(acknowledged) or controls.status() != current:
                raise PermissionError("Recovery controls changed during rehearsal")
            finished = time.time_ns()
            age = finished - status["captured_at_ns"]
            if finished < now or age >= MAX_AGE_NS:
                raise ValueError("Recovery clock rolled back or the read window expired")
            if isolation is not None:
                _check_isolation(isolation, current, status, finished)
            elapsed = time.monotonic_ns() - started
        hour = 3600 * 10 ** 9
        return {"format": "reef-recovery-drill-v1",
                "state": "complete" if isolation is not None else "incomplete",
                "bundle_digest": trusted, "captured_at_ns": status["captured_at_ns"],
                "checkpoint_age_ns": age, "restore_elapsed_ns": elapsed,
                "checkpoint_older_than_one_hour": age > hour, "drill_over_four_hours": elapsed > 4 * hour,
                "checkpoint_age_target": "not_claimed", "restore_target": "not_claimed",
                "integrity": "verified", "authorized_identity_read": True, "unauthorized_read_denied": True,
                "memory_read": "verified" if memory is not None else "not_tested",
                "old_instance_isolation": "external_attestation_checked" if isolation is not None else "unverified",
                "dispatch_enabled": False,
                "backup_operational": False, "recovery_readiness": "not_established",
                "disk_coverage": {"habitats": habitat["coverage"], **dict.fromkeys(excluded_disks, "uncovered")}}

    @classmethod
    def stage(cls, bundle, destination, operation_id, *, expected_digest):
        identifier(operation_id)
        if type(expected_digest) is not str or re.fullmatch(r"[0-9a-f]{64}", expected_digest) is None:
            raise ValueError("An independently trusted bundle digest is required")
        destination = Path(destination).absolute()
        receipt = {"format": "reef-restricted-view-v1", "operation_id": operation_id,
                   "bundle_digest": expected_digest, "dispatch_enabled": False}
        if destination.exists():
            old = _json(_read(destination / "restore.json", 4096))
            if old != receipt:
                raise ValueError("Restore operation conflicts with original staging")
            verify_bundle(destination, expected_digest=expected_digest, staged=True)
            return receipt
        manifest, _, actual = verify_bundle(bundle, expected_digest=expected_digest)
        destination = _destination(destination)
        parts = recovery_parts.summary(manifest)
        if shutil.disk_usage(destination.parent).free < manifest["payload_bytes"] + parts.get("bytes", 0) + 8 * 1024 ** 2:
            raise ValueError("Insufficient restricted restore staging capacity")
        destination.mkdir(mode=0o700)
        for index in range(parts.get("count", 0)):
            name = recovery_parts.name(index, chat="chat_parts" in manifest)
            _write(destination / name, _read(Path(bundle).absolute() / name, recovery_parts.MAX_PART_BYTES))
        for name in ("critical.json", "manifest.json"):
            _write(destination / name, _read(Path(bundle).absolute() / name))
        verify_bundle(destination, expected_digest=actual)
        _write(destination / "restore.json", (canonical(receipt) + "\n").encode("ascii"))
        _sync(destination)
        _sync(destination.parent)
        return receipt

    def __init__(self, root, *, authorize=None, controls=None, acknowledged=None, clock=time.time_ns, memory_keys=None):
        from .recovery_controls import RecoveryControls
        if (authorize is not None and not callable(authorize) or not callable(clock)
                or controls is None and acknowledged is not None
                or controls is not None and (not isinstance(controls, RecoveryControls)
                                              or type(acknowledged) is not int or acknowledged < 1)):
            raise ValueError("Invalid current recovery authority")
        self.root = safe_directory(root)
        if controls is not None and (self._contains(controls.root) or self._contains(controls.witness)):
            raise ValueError("Current recovery controls must stay outside the archive")
        if memory_keys is not None and (type(memory_keys) is not RevisionKeys or self._contains(memory_keys.directory)):
            raise ValueError("Revision keys must remain outside the archive")
        self.memory_keys = memory_keys
        self.authorize, self.controls, self.acknowledged, self.clock = authorize, controls, acknowledged, clock
        self.receipt = _json(_read(self.root / "restore.json", 4096))
        if (type(self.receipt) is not dict
                or set(self.receipt) != {"format", "operation_id", "bundle_digest", "dispatch_enabled"}
                or self.receipt["format"] != "reef-restricted-view-v1"
                or type(self.receipt["bundle_digest"]) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", self.receipt["bundle_digest"])
                or self.receipt["dispatch_enabled"] is not False):
            raise ValueError("Invalid restricted restore marker")
        identifier(self.receipt["operation_id"])
        self._manifest, self._payload, _ = verify_bundle(self.root,
            expected_digest=self.receipt["bundle_digest"], staged=True)

    def status(self):
        age = max(0, self.clock() - self._manifest["captured_at_ns"])
        return {"state": "restricted", "dispatch_enabled": False, "backup_operational": False,
                "format": self._manifest["format"],
                "coverage": _json(canonical(self._manifest.get("coverage", {"execution": "forbidden",
                    "lifecycle": "legacy_incomplete"}))),
                "profile_id": self._manifest["profile_id"], "bundle_digest": self.receipt["bundle_digest"],
                "captured_at_ns": self._manifest["captured_at_ns"],
                "checkpoint_age_ns": age, "read_window_expired": age >= MAX_AGE_NS,
                "current_controls": "required_on_every_read", "old_owner_fenced": False,
                "controls_bound": self.controls is not None,
                "controls_consistent": bool(self.controls and self.controls.status()["consistent"]),
                "account_authorization": "required", "excluded": list(EXCLUDED),
                "uncovered": list(UNCOVERED)}

    def _allowed(self, member, action, reference=None):
        identifier(member)
        profile = self._manifest["profile_id"]
        captured = self._manifest["captured_at_ns"]
        try:
            if not 0 <= self.clock() - captured < MAX_AGE_NS:
                return False
            if self.authorize is not None:
                request = dict(reference) if reference is not None else None
                if self.authorize(profile, member, action, request) is not True:
                    return False
            elif self.controls is None:
                return False
            # A policy reply can arrive after a revocation or expiry.
            if self.controls is not None and self.controls.allows(
                    profile, member, action, reference, acknowledged=self.acknowledged) is not True:
                return False
            return 0 <= self.clock() - captured < MAX_AGE_NS
        except Exception:
            return False

    def _contains(self, path):
        return path == self.root or self.root in path.parents

    def _visit(self, visit):
        verify_bundle(self.root, expected_digest=self.receipt["bundle_digest"], staged=True, visit=visit)

    def _find(self, section, member, reference=None):
        found = None

        def select(key, row):
            nonlocal found
            if key == section and row.get("member_id") == member and (
                    reference is None or row.get("reference") == reference):
                if found is not None:
                    raise ValueError("Ambiguous recovery identity")
                found = row

        self._visit(select)
        return found

    def member(self, member_id):
        if not self._allowed(member_id, "identity"):
            return reply("rejected", reason="current_recovery_authority_required")
        current = self._manifest["format"] == recovery_parts.FORMAT
        checkpoint = recovery_lifecycle.MemberCheckpoint(member_id, current)
        if "parts" in self._manifest:
            self._visit(checkpoint.visit)
            found = checkpoint.identity
            if current and any(self._payload["core"][key]["state"] != "captured" for key in ("lifecycle", "humans")):
                checkpoint.facts["coverage"] = "partial"
        else:
            self._visit(None)
            found = next((item for item in self._payload["members"]["members"]
                          if item["member_id"] == member_id), None)
        if not self._allowed(member_id, "identity"):
            return reply("rejected", reason="current_recovery_authority_required")
        return (reply("known", _json(canonical({**found, "checkpoint": checkpoint.facts}))) if found is not None
                else reply("unknown", reason="member_not_captured"))

    def memory(self, member_id, reference):
        if (type(reference) is not dict or set(reference) != {"record_id", "revision"}
                or any(type(value) is not str for value in reference.values())):
            raise ValueError("An exact memory reference is required")
        if not self._allowed(member_id, "memory", reference):
            return reply("rejected", reason="current_recovery_authority_required")
        if "parts" in self._manifest:
            item = self._find("memories.records", member_id, reference)
        else:
            self._visit(None)
            item = next((record for member in self._payload["memories"]["members"]
                         if member["member_id"] == member_id for record in member["records"]
                         if record["reference"] == reference), None)
        if not self._allowed(member_id, "memory", reference):
            return reply("rejected", reason="current_recovery_authority_required")
        if item is None:
            return reply("unknown", reason="memory_not_captured")
        if item.get("withdrawn") or not item.get("record"):
            return reply("rejected", reason="memory_unavailable")
        envelope = item["record"]
        if self.memory_keys is None or "key_id" not in envelope:
            return reply("rejected", reason="live_memory_key_required")
        try:
            record = self.memory_keys.read_for_recovery(envelope)
        except (OSError, ValueError, KeyError, TypeError):
            return reply("rejected", reason="memory_key_unavailable")
        if (record.get("member_id") != member_id or any(record.get(k) != v for k, v in reference.items())
                or not self._allowed(member_id, "memory", reference)):
            return reply("rejected", reason="memory_unavailable")
        return reply("known", _json(canonical(record)))

    def lookup(self, member_id, operation_id):
        identifier(operation_id)
        if not self._allowed(member_id, "original_operation", {"operation_id": operation_id}):
            return reply("rejected", reason="current_recovery_authority_required")
        matches = []
        def collect(value, section, owner=None):
            if isinstance(value, dict):
                owner = value.get("member_id", owner)
                if value.get("operation_id") == operation_id and owner == member_id:
                    matches.append({"section": section, "evidence": _json(canonical(value))})
                    return
                for item in value.values():
                    collect(item, section, owner)
            elif isinstance(value, list):
                for item in value:
                    collect(item, section, owner)

        # A participant nested in another actor's response never owns the
        # operation. Use the same explicit chat attribution for all formats.
        owners = {"operations": "actor", "wakes": "target_id", "offer_receipts": "actor_id"}

        def visit(section, row):
            if section.startswith("core.conversations."):
                owner_key = owners.get(section.rsplit(".", 1)[1])
                if owner_key and row.get("operation_id") == operation_id and row.get(owner_key) == member_id:
                    matches.append({"section": "core", "evidence": _json(canonical(row))})
            elif section == "memories.operations" or not section.startswith("memories."):
                collect(row, section.split(".", 1)[0])

        if "parts" not in self._manifest:
            for section in ("members", "brains", "habitats", "memories"):
                collect(self._payload[section], section)
            for name, domain in self._payload["core"].items():
                if name != "conversations":
                    collect(domain, "core")
        self._visit(visit)
        if not recovery_parts.summary(self._manifest):
            chat = self._payload["core"].get("conversations") or {}
            for section in owners:
                for row in chat.get(section, ()):
                    visit("core.conversations." + section, row)
        if not self._allowed(member_id, "original_operation", {"operation_id": operation_id}):
            return reply("rejected", reason="current_recovery_authority_required")
        return (reply("known", {"checkpoint_evidence": matches, "dispatch_enabled": False}) if matches
                else reply("unknown", reason="not_in_checkpoint_not_proof_of_nonexecution"))
