"""Scoped recovery material and an inert, independently authorized read view.

This is private local staging, not an encrypted backup repository. It cannot
create a Core profile, release occupancy, refresh credentials or dispatch work.
"""

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from uuid import uuid4

from reef._foundation import canonical, digest, safe_directory
from reef.brains import BrainManager
from reef.capabilities import Context
from reef.memories import RevisionKeys
from .accounts import identifier, reply
from . import recovery_parts


FORMAT = "reef-critical-recovery-v1"
MAX_BYTES = 64 * 1024 ** 2
CHAT_PART_BYTES = recovery_parts.MAX_PART_BYTES
MAX_RECEIPTS = 4096
# Up to 128 registered members with 32 exact selections plus one current record.
MAX_RECEIPT_BYTES = 512 * 1024
MAX_AGE_NS = 30 * 86400 * 10 ** 9
SECTIONS = {"configuration", "members", "brains", "habitats", "memories", "core"}
UNCOVERED = ["encrypted_external_repository", "current_independent_controls",
             "old_execution_owner_fence", "guest_disks", "guest_operation_journals",
             "provider_reauthorization", "runtime_resumption", "custody_disposal"]
EXCLUDED = ["ordinary_chat_bodies", "invitation_payloads", "transient_model_context",
            "browser_profiles", "oauth_tokens", "provider_secrets"]


def _private(path, *, directory=False):
    value = path.lstat()
    if (not (stat.S_ISDIR(value.st_mode) if directory else stat.S_ISREG(value.st_mode))
            or not directory and value.st_nlink != 1
            or os.name == "posix" and (value.st_uid != os.geteuid() or value.st_mode & 0o077)):
        raise PermissionError("Recovery material must be private and unredirected")
    if path.resolve() != path:
        raise PermissionError("Redirected recovery material")


def _read(path, limit=MAX_BYTES):
    safe_directory(path.parent)
    _private(path)
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise ValueError("Recovery material exceeds its finite budget")
    return value


def _json(value):
    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate recovery field")
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid number")))


def _sync(folder):
    if os.name == "posix":
        descriptor = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _write(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _replace(path, value):
    temporary = path.parent / (".receipt-" + uuid4().hex)
    try:
        _write(temporary, (canonical(value) + "\n").encode("ascii"))
        os.replace(temporary, path)
        _sync(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def _destination(value, source=None):
    path = Path(value).absolute()
    safe_directory(path.parent)
    _private(path.parent, directory=True)
    if source is not None and (path == source or source in path.parents):
        raise ValueError("Recovery staging must be outside the live Core profile")
    if path.exists() or path.is_symlink():
        raise FileExistsError("Recovery destination already exists")
    return path


def _verify_chat(root, manifest, payload, visit=None, read=None):
    projection = payload["core"].get("conversations")
    if type(projection) is not dict:
        raise ValueError("Missing conversation recovery projection")
    recovery_parts.verify(manifest, projection,
        read or (lambda index: _read(root / recovery_parts.name(index), recovery_parts.MAX_PART_BYTES)),
        _json, visit=visit)


def verify_bundle(root, *, expected_digest=None, staged=False, visit_chat=None, read_chat=None):
    root = safe_directory(root)
    _private(root, directory=True)
    manifest_bytes = _read(root / "manifest.json", 65536)
    manifest = _json(manifest_bytes)
    fields = {"format", "operation_id", "request_hash", "profile_id", "scope", "captured_at_ns",
              "authorized_members", "payload_bytes", "payload_sha256", "sections", "excluded", "uncovered"}
    split = type(manifest) is dict and manifest.get("format") == recovery_parts.FORMAT
    if split:
        fields.add("chat_parts")
    if (type(manifest) is not dict or set(manifest) != fields or not split and manifest["format"] != FORMAT
            or type(manifest["captured_at_ns"]) is not int or manifest["captured_at_ns"] <= 0
            or manifest["excluded"] != EXCLUDED or manifest["uncovered"] != UNCOVERED
            or type(manifest["sections"]) is not dict or set(manifest["sections"]) != SECTIONS
            or type(manifest["payload_bytes"]) is not int or not 0 < manifest["payload_bytes"] <= MAX_BYTES):
        raise ValueError("Invalid recovery manifest")
    for field in ("operation_id", "profile_id"):
        identifier(manifest[field])
    members = manifest["authorized_members"]
    if type(members) is not list or len(members) > 128 or members != sorted(set(members)):
        raise ValueError("Invalid recovery member scope")
    for member in members:
        identifier(member)
    observed = digest(manifest)
    if expected_digest is not None and observed != expected_digest:
        raise ValueError("Recovery manifest differs from trusted digest")
    if split:
        recovery_parts.validate(manifest["chat_parts"])
    fixed = {"manifest.json", "critical.json"}
    if staged:
        fixed.add("restore.json")
    recovery_parts.check_members(root, fixed, 0 if read_chat else manifest.get("chat_parts", {}).get("count", 0),
                                 staged=staged)
    payload_bytes = _read(root / "critical.json")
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
        _verify_chat(root, manifest, payload, visit_chat, read_chat)
    elif isinstance(chat, dict) and chat.get("state") == "partitioned":
        raise ValueError("Missing chat recovery manifest")
    return manifest, payload, observed


def _receipt(core, operation_id):
    identifier(operation_id)
    path = core.root / "recovery" / (operation_id + ".json")
    if not path.exists():
        return None
    return _json(_read(path, MAX_RECEIPT_BYTES))


def memory_exports(core, member, reference):
    """Observe exact local captures, including incomplete publication attempts."""
    token = digest([member, reference])
    folder = core.root / "recovery"
    copies = []
    if folder.exists():
        safe_directory(folder)
        _private(folder, directory=True)
        for path in sorted(folder.glob("*.json")):
            if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
                continue
            row = _json(_read(path, MAX_RECEIPT_BYTES))
            if token in row.get("memory_references", ()):
                copies.append((row["operation_id"], row["state"], row["bundle_digest"]))
    return {"local_exports": len(copies), "exports_pending": sum(entry[1] != "complete" for entry in copies),
            "export_revision": digest(copies)}


def lookup_export(core, operation_id):
    core._current()
    original = _receipt(core, operation_id)
    if original is None:
        return reply("unknown", reason="operation_not_found")
    # A receipt records observations only. Do not reconstruct, retry or infer
    # completion from an absent destination after a crash.
    return reply("known", {key: original[key] for key in (
        "operation_id", "state", "captured_at_ns", "bundle_digest", "reason")})


def _connection_manifest(core):
    """Public route rows only. Tokens and API keys stay in their excluded stores."""
    rows = []
    for connection_id in core.registered_connection_ids():
        configured = core.connection(connection_id)
        rows.append({key: configured[key] for key in (
            "connection_id", "provider", "model", "endpoint", "auth_method")})
    return rows


def _staging_margin(core, parent):
    """The chat spool can grow beyond the base payload on a shared device."""
    from .chat import host_floor

    margin = 8 * 1024**2
    folder = core.root / "conversations"
    if folder.is_dir() and parent.stat().st_dev in (core.root.stat().st_dev, folder.stat().st_dev):
        margin += host_floor(core)
    return margin


def export_recovery(core, destination, operation_id, *, members, authorize):
    from .runtime import _configuration_lock
    from .recovery_sources import capture_sources

    identifier(operation_id)
    if (type(members) not in (list, tuple) or len(members) > 128
            or len(set(members)) != len(members) or not callable(authorize)):
        raise ValueError("An explicit member scope and current export authority are required")
    members = sorted(identifier(member) for member in members)
    destination = Path(destination).absolute()
    request_hash = digest({"profile_id": core.profile["profile_id"], "destination": str(destination),
                           "members": members})
    with core._execution.hold(), _configuration_lock(core.root):
        core._current(exact=True)
        prior = _receipt(core, operation_id)
        if prior is not None:
            if prior["request_hash"] != request_hash:
                return reply("rejected", reason="operation_conflict")
            return lookup_export(core, operation_id)
        for member in members:
            if not core._member_available(member) or authorize(member) is not True:
                return reply("rejected", reason="recovery_export_not_authorized")
        destination = _destination(destination, core.root)
        try:
            margin = _staging_margin(core, destination.parent)
            free = shutil.disk_usage(destination.parent).free
        except OSError:
            free = None
        if type(free) is not int or free < MAX_BYTES + margin:
            core._recovery_export_blocked = "recovery_staging_capacity"
            return reply("rejected", reason="recovery_staging_capacity")
        folder = core.root / "recovery"
        folder.mkdir(mode=0o700, exist_ok=True)
        safe_directory(folder)
        _private(folder, directory=True)
        if len(list(folder.iterdir())) >= MAX_RECEIPTS:
            core._recovery_export_blocked = "recovery_receipt_capacity"
            return reply("rejected", reason="recovery_receipt_capacity")
        path = folder / (operation_id + ".json")
        receipt = {"operation_id": operation_id, "request_hash": request_hash,
                   "state": "unknown", "captured_at_ns": None, "bundle_digest": None,
                   "reason": "capture_unconfirmed"}
        _write(path, (canonical(receipt) + "\n").encode("ascii"))
        _sync(folder)
        core._recovery_export_blocked = None
        try:
            # Spool metadata only. Publication and verification run after the
            # capture barriers release. The private scratch file never becomes a checkpoint.
            with tempfile.TemporaryFile(dir=destination.parent) as spool:
                chat = recovery_parts.Capture(spool, destination.parent, operation_id, CHAT_PART_BYTES,
                                              MAX_BYTES + margin)
                with ExitStack() as capture:
                    # These public domain barriers never wait for worker completion.
                    identities = capture.enter_context(core.members.recovery_snapshot(core.context))
                    brains = capture.enter_context(BrainManager.recovery_snapshot(
                        core.root / "brains", core.context, members=core.members,
                        authorize=core._operator_authority))
                    habitats = capture.enter_context(core.habitats.recovery_snapshot(core.context))
                    memory = {"state": "not_enabled", "members": []}
                    if core.memories is not None and members:
                        # Export rights are explicit and separate from ordinary
                        # administrator access to member memory.
                        contexts = [Context(member, core.context.scope, core.context.guest_boot) for member in members]
                        memory = capture.enter_context(core.memories.recovery_snapshot(contexts,
                            export_authorize=lambda context: context.principal in members
                            and authorize(context.principal) is True))
                    elif core.memories is not None:
                        memory = {"state": "not_selected", "members": []}
                    elif members:
                        raise ValueError("Selected memory custody is not enabled")
                    sources = capture.enter_context(capture_sources(core, chat=chat))
                    for member in members:
                        if authorize(member) is not True:
                            raise PermissionError("Recovery export authority changed")
                    configuration = {key: core.profile[key] for key in (
                        "profile_id", "max_members", "memory_mb", "vcpus", "disk_mb", "budgets")}
                    configuration["scope"] = core.context.scope
                    configuration["connection_manifest"] = _connection_manifest(core)
                    configuration["default_connection"] = core._default_connection_id()
                    payload = {"configuration": configuration, "members": identities, "brains": brains,
                               "habitats": habitats, "memories": memory, "core": sources}
                    encoded = (canonical(payload) + "\n").encode("ascii")
                    if len(encoded) > MAX_BYTES:
                        raise ValueError("Recovery projection exceeds its finite budget")
                    captured_at = time.time_ns()
                    # Record the exact affected revisions while the memory writer
                    # barrier is held. Do not store bodies, topics or key material.
                    if members:
                        receipt["memory_references"] = [digest([entry["member_id"], item["reference"]])
                            for entry in memory["members"] for item in entry["records"] if "record" in item]
                        if len(canonical(receipt)) + 256 > MAX_RECEIPT_BYTES:
                            raise ValueError("Recovery receipt exceeds its verification budget")
                        _replace(path, receipt)
                # No writer barrier is held during filesystem staging or transfer.
                manifest = {"format": FORMAT, "operation_id": operation_id, "request_hash": request_hash,
                    "profile_id": core.profile["profile_id"], "scope": core.context.scope,
                    "captured_at_ns": captured_at, "authorized_members": members,
                    "payload_bytes": len(encoded), "payload_sha256": hashlib.sha256(encoded).hexdigest(),
                    "sections": {key: digest(value) for key, value in payload.items()},
                    "excluded": EXCLUDED, "uncovered": UNCOVERED}
                if chat.inventory.count:
                    manifest.update(format=recovery_parts.FORMAT, chat_parts=chat.inventory.summary())
                    if shutil.disk_usage(destination.parent).free < len(encoded) + chat.inventory.size + margin:
                        raise ValueError("Insufficient chat publication space")
                destination.mkdir(mode=0o700)
                _write(destination / "critical.json", encoded)
                if _read(destination / "critical.json") != encoded:
                    raise ValueError("Incomplete critical recovery payload")
                if chat.inventory.count:
                    chat.publish(destination, _write)
                    recovery_parts.check_members(destination, {"critical.json"}, chat.inventory.count)
                    _verify_chat(destination, manifest, payload)
                _write(destination / "manifest.json", (canonical(manifest) + "\n").encode("ascii"))
                _sync(destination)
                _sync(destination.parent)
                _, _, bundle_digest = verify_bundle(destination, expected_digest=digest(manifest))

            receipt.update(state="complete", captured_at_ns=captured_at,
                           bundle_digest=bundle_digest, reason=None)
            _replace(path, receipt)
        except (OSError, ValueError, sqlite3.Error):
            # An interrupted/failed publication stays unknown under the original
            # ID. Keeping partial material never establishes a recovery point.
            return lookup_export(core, operation_id)
        return lookup_export(core, operation_id)


def recovery_status(core):
    core._current()
    folder = core.root / "recovery"
    latest = None
    unconfirmed = 0
    blocked = getattr(core, "_recovery_export_blocked", None)
    if folder.exists():
        safe_directory(folder)
        _private(folder, directory=True)
        paths = list(folder.iterdir())
        if len(paths) > MAX_RECEIPTS:
            raise ValueError("Recovery receipt budget exceeded")
        if len(paths) == MAX_RECEIPTS:
            blocked = "recovery_receipt_capacity"
        for path in paths:
            if re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
                row = _json(_read(path, MAX_RECEIPT_BYTES))
                if row["state"] != "complete":
                    unconfirmed += 1
                if row["state"] == "complete" and (latest is None or row["captured_at_ns"] > latest):
                    latest = row["captured_at_ns"]
    state = "local_staging_only" if latest else "not_configured"
    return {"state": state, "local_export": state, "external_coverage": "not_attached",
            "unconfirmed_exports": unconfirmed, "export_blocked": blocked,
            "recovery_readiness": "not_established", "last_local_capture_ns": latest,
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
        chat = manifest.get("chat_parts", {})
        if shutil.disk_usage(destination.parent).free < manifest["payload_bytes"] + chat.get("bytes", 0) + 8 * 1024 ** 2:
            raise ValueError("Insufficient restricted restore staging capacity")
        destination.mkdir(mode=0o700)
        for index in range(chat.get("count", 0)):
            name = recovery_parts.name(index)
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
        if (set(self.receipt) != {"format", "operation_id", "bundle_digest", "dispatch_enabled"}
                or self.receipt["format"] != "reef-restricted-view-v1"
                or self.receipt["dispatch_enabled"] is not False):
            raise ValueError("Invalid restricted restore marker")
        identifier(self.receipt["operation_id"])
        self._manifest, self._payload, _ = verify_bundle(self.root,
            expected_digest=self.receipt["bundle_digest"], staged=True)

    def status(self):
        age = max(0, self.clock() - self._manifest["captured_at_ns"])
        return {"state": "restricted", "dispatch_enabled": False, "backup_operational": False,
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
        if self.clock() < self._manifest["captured_at_ns"] or self.status()["read_window_expired"]:
            return False
        try:
            if self.controls is not None and (
                    self.controls.agrees(self.acknowledged) is not True
                    or self.controls.allows(self._manifest["profile_id"], member, action, reference) is not True):
                return False
            if self.authorize is None:
                return self.controls is not None
            return self.authorize(self._manifest["profile_id"], member, action, reference) is True
        except Exception:
            return False

    def _contains(self, path):
        return path == self.root or self.root in path.parents

    def member(self, member_id):
        if not self._allowed(member_id, "identity"):
            return reply("rejected", reason="current_recovery_authority_required")
        found = next((item for item in self._payload["members"]["members"]
                      if item["member_id"] == member_id), None)
        return (reply("known", _json(canonical(found))) if found is not None
                else reply("unknown", reason="member_not_captured"))

    def memory(self, member_id, reference):
        if (type(reference) is not dict or set(reference) != {"record_id", "revision"}
                or any(type(value) is not str for value in reference.values())):
            raise ValueError("An exact memory reference is required")
        if not self._allowed(member_id, "memory", _json(canonical(reference))):
            return reply("rejected", reason="current_recovery_authority_required")
        member = next((item for item in self._payload["memories"]["members"]
                       if item["member_id"] == member_id), None)
        for item in member["records"] if member else []:
            if item["reference"] == reference:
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
                        or not self._allowed(member_id, "memory", _json(canonical(reference)))):
                    return reply("rejected", reason="memory_unavailable")
                return reply("known", _json(canonical(record)))
        return reply("unknown", reason="memory_not_captured")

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
        for section in ("members", "brains", "habitats", "memories"):
            collect(self._payload[section], section)
        for name, domain in self._payload["core"].items():
            if name != "conversations":
                collect(domain, "core")

        # A recipient nested inside another actor's response never owns that
        # operation. Apply the same top-level identity checks to v1 and v2.
        owners = {"operations": "actor", "wakes": "target_id", "offer_receipts": "actor_id"}

        def chat_operation(section, row):
            if (section in owners and row.get("operation_id") == operation_id
                    and row.get(owners[section]) == member_id):
                matches.append({"section": "core", "evidence": _json(canonical(row))})

        if "chat_parts" in self._manifest:
            recovery_parts.check_members(self.root, {"critical.json", "manifest.json", "restore.json"},
                                         self._manifest["chat_parts"]["count"], staged=True)
            _verify_chat(self.root, self._manifest, self._payload, chat_operation)
        else:
            chat = self._payload["core"].get("conversations", {})
            for section in owners:
                for row in chat.get(section, ()):
                    chat_operation(section, row)
        if not self._allowed(member_id, "original_operation", {"operation_id": operation_id}):
            return reply("rejected", reason="current_recovery_authority_required")
        return (reply("known", {"checkpoint_evidence": matches, "dispatch_enabled": False}) if matches
                else reply("unknown", reason="not_in_checkpoint_not_proof_of_nonexecution"))
