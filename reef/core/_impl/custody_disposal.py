"""Rights-aware end of custody for one retained recovery copy.

The ledger lives outside the repository and the live profile. A 30-day
read-only handoff records that the copy's own read window has ended. It does
not renew reads, delete files, or free capacity. Disposal removes that one
checkpoint only after the handoff, current authority for that exact digest,
and preservation of its selected-memory dependencies and original receipts.
A missing or false authority is a refusal: the copy stays, and no capacity is
freed. Guest disks, member files, and physical media stay uncovered.
"""

import os
from pathlib import Path
import re
from uuid import uuid4

from reef._foundation import canonical, safe_directory
from .accounts import identifier, reply
from . import recovery_parts
from .external_backup import MAX_AGE_NS, ExternalBackup, _contains, _json, _private, _read, _sync, _write


HANDOFF_FORMAT = "reef-custody-handoff-v1"
DISPOSAL_FORMAT = "reef-custody-disposal-v1"
MAX_RECORDS = 4096
HANDOFF_FIELDS = {"format", "operation_id", "checkpoint_id", "profile_id", "bundle_digest",
                  "captured_at_ns", "effect"}
DISPOSAL_FIELDS = {"format", "operation_id", "checkpoint_id", "profile_id", "bundle_digest",
                   "captured_at_ns", "state", "reason", "bytes_reclaimed", "capacity_freed"}
CHECKPOINT_FILES = ("manifest.sealed", "critical.sealed", "checkpoint.json")


def _obligations(payload):
    try:
        return _collect_obligations(payload)
    except (TypeError, ValueError) as error:
        raise ValueError("Selected memory obligations are unreadable") from error


def _memory_ref(value):
    if type(value) is not dict:
        raise ValueError("unreadable")
    record_id, revision = value.get("record_id"), value.get("revision")
    identifier(record_id)
    if type(revision) is not str or re.fullmatch(r"[0-9a-f]{64}", revision) is None:
        raise ValueError("unreadable")
    return record_id, revision


def _source_key(record):
    body = record.get("record")
    source = body.get("source") if type(body) is dict else None
    if source is None and record.get("body_omitted") is True:
        source = record.get("source")
    digest = source.get("content_sha256") if type(source) is dict else None
    if (type(source) is not dict or type(source.get("source_id")) is not str or not source["source_id"]
            or type(source.get("revision")) is not str or not source["revision"].strip()
            or type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
        raise ValueError("unreadable")
    return source["source_id"], source["revision"], digest


def _collect_obligations(payload):
    memories = payload["memories"]
    if type(memories) is not dict:
        raise ValueError("unreadable")
    if set(memories) == {"state", "members"}:
        if memories["members"] != [] or memories["state"] not in {"not_enabled", "not_selected"}:
            raise ValueError("unreadable")
        return frozenset()
    if memories.get("format") != "reef-ordinary-memory-recovery-v1" or type(memories.get("members")) is not list:
        raise ValueError("unreadable")
    found = set()
    for member in memories["members"]:
        if type(member) is not dict:
            raise ValueError("unreadable")
        member_id = member.get("member_id")
        identifier(member_id)
        collection = member.get("collection")
        if type(collection) is not dict or type(collection.get("selection")) is not list:
            raise ValueError("unreadable")
        current = collection.get("current")
        refs = []
        if current is not None:
            refs.append(_memory_ref(current))
        for item in collection["selection"]:
            if type(item) is not dict or item.get("requirement") not in {"required", "optional"}:
                raise ValueError("unreadable")
            if item["requirement"] != "required":
                continue
            if item.get("mode") == "exact":
                refs.append(_memory_ref(item))
            elif item.get("mode") == "current":
                if current is None:
                    raise ValueError("unreadable")
                refs.append(_memory_ref(current))
            else:
                raise ValueError("unreadable")
        records = member.get("records")
        if type(records) is not list:
            raise ValueError("unreadable")
        indexed = {}
        for item in records:
            if type(item) is not dict:
                raise ValueError("unreadable")
            indexed[_memory_ref(item.get("reference"))] = item
        for key in refs:
            if key not in indexed:
                raise ValueError("unreadable")
            found.add(("memory", member_id, key[0], key[1]))
            item = indexed[key]
            covered = item.get("record", item)
            if not (item.get("personal") is True and type(covered) is dict
                    and "source" in covered and covered["source"] is None):
                found.add(("source", member_id, *_source_key(item)))
        operations = member.get("operations")
        if type(operations) is not list:
            raise ValueError("unreadable")
        for operation in operations:
            if type(operation) is not dict:
                raise ValueError("unreadable")
            operation_id = operation.get("operation_id")
            arguments = operation.get("arguments_hash")
            head = operation.get("committed_head")
            identifier(operation_id)
            if type(arguments) is not str or re.fullmatch(r"[0-9a-f]{64}", arguments) is None:
                raise ValueError("unreadable")
            if type(head) is not int or isinstance(head, bool) or head < 1:
                raise ValueError("unreadable")
            found.add(("receipt", member_id, operation_id, arguments, head))
    return frozenset(found)


def _refused(reason):
    return reply("rejected", {
        "deletes_copy": False, "read_rights_renewed": False, "bytes_reclaimed": 0,
        "capacity_freed": False, "dispatch_enabled": False, "backup_operational": False,
        "physical_disposal": "uncovered", "guest_disks": "uncovered",
        "guest_operation_journals": "uncovered", "member_files": "uncovered",
    }, reason)


def _handoff_reply(record):
    return reply("known", {
        "operation_id": record["operation_id"], "checkpoint_id": record["checkpoint_id"],
        "bundle_digest": record["bundle_digest"], "effect": "read_only_handoff",
        "deletes_copy": False, "read_rights_renewed": False, "bytes_reclaimed": 0,
        "capacity_freed": False, "dispatch_enabled": False, "backup_operational": False,
        "physical_disposal": "uncovered", "guest_disks": "uncovered",
        "guest_operation_journals": "uncovered", "member_files": "uncovered",
    })


def _disposal_reply(record):
    complete = record["state"] == "complete"
    return reply("known" if complete else "unknown", {
        "operation_id": record["operation_id"], "checkpoint_id": record["checkpoint_id"],
        "bundle_digest": record["bundle_digest"], "state": record["state"],
        "deletes_copy": complete, "bytes_reclaimed": record["bytes_reclaimed"],
        "capacity_freed": record["capacity_freed"], "read_rights_renewed": False,
        "dispatch_enabled": False, "backup_operational": False,
        "physical_disposal": "uncovered", "guest_disks": "uncovered",
        "guest_operation_journals": "uncovered", "member_files": "uncovered",
    }, None if complete else record["reason"])


class CustodyDisposal:
    """Record a 30-day read-only handoff and reclaim one exact checkpoint.

    `authorize(profile_id, action, identity)` must return literal True.
    `identity` names the checkpoint operation, digest, and capture time.
    Rotation only classifies copies. It does not delete them.
    """

    def __init__(self, repository, profile, ledger, *, seal, unseal, clock=None):
        ledger_path = Path(ledger).absolute()
        repository_path = Path(repository).absolute()
        profile_path = Path(profile).absolute()
        if _contains(profile_path, ledger_path) or _contains(ledger_path, profile_path):
            raise ValueError("Custody ledger must stay outside the live Core profile")
        if _contains(repository_path, ledger_path) or _contains(ledger_path, repository_path):
            raise ValueError("Custody ledger must stay outside the external repository")
        self.backup = ExternalBackup(repository, profile, seal=seal, unseal=unseal, clock=clock)
        self.repository = self.backup.repository
        self.profile = self.backup.profile
        ledger_path.mkdir(mode=0o700, exist_ok=True)
        self.ledger = safe_directory(ledger_path)
        _private(self.ledger, directory=True)

    def handoff(self, operation_id, *, checkpoint_id, authorize):
        identifier(operation_id)
        identifier(checkpoint_id)
        prior = self._one("handoffs", operation_id)
        if prior is not None:
            if prior["checkpoint_id"] != checkpoint_id:
                return _refused("operation_conflict")
            return _handoff_reply(prior)
        loaded = self._load(checkpoint_id)
        if loaded is None:
            return _refused("checkpoint_unavailable")
        record, _payload = loaded
        window = self._window(record)
        if window is not None:
            return window
        if self._matching("handoffs", checkpoint_id, record["bundle_digest"]) is not None:
            return _refused("custody_already_handed_off")
        identity = self._identity(record)
        if not self._authorized(authorize, record["profile_id"], "handoff", identity):
            return _refused("custody_not_authorized")
        if len(self._records("handoffs")) >= MAX_RECORDS:
            return _refused("custody_ledger_capacity")
        stored = {"format": HANDOFF_FORMAT, "operation_id": operation_id,
                  "checkpoint_id": checkpoint_id, "profile_id": record["profile_id"],
                  "bundle_digest": record["bundle_digest"], "captured_at_ns": record["captured_at_ns"],
                  "effect": "read_only_handoff"}
        self._store("handoffs", stored)
        return _handoff_reply(stored)

    def dispose(self, operation_id, *, checkpoint_id, authorize):
        identifier(operation_id)
        identifier(checkpoint_id)
        prior = self._one("disposals", operation_id)
        if prior is not None:
            if prior["checkpoint_id"] != checkpoint_id:
                return _refused("operation_conflict")
            return _disposal_reply(prior)
        loaded = self._load(checkpoint_id)
        if loaded is None:
            try:
                ended = self.backup._disposal_marker(checkpoint_id)
            except (OSError, ValueError):
                return _refused("checkpoint_unavailable")
            if ended is not None:
                return _refused("custody_already_ended")
            return _refused("checkpoint_unavailable")
        record, payload = loaded
        window = self._window(record)
        if window is not None:
            return window
        try:
            records, incomplete, damaged = self.backup._scan()
            now = self.backup._now()
        except (OSError, ValueError):
            return _refused("custody_obligation_unreadable")
        if any(item["captured_at_ns"] > now for item in records):
            return _refused("custody_clock_rollback")
        if incomplete or damaged:
            return _refused("custody_obligation_unreadable")
        covered = {item["operation_id"] for item in self.backup._covered(records, now)}
        if checkpoint_id in covered:
            return _refused("retention_obligation")
        handoff = self._matching("handoffs", checkpoint_id, record["bundle_digest"])
        if handoff is None:
            return _refused("custody_not_ended")
        try:
            required = _obligations(payload)
            preserved = set()
            for item in records:
                if item["operation_id"] == checkpoint_id:
                    continue
                preserved |= _obligations(self._payload(item))
        except (OSError, ValueError):
            return _refused("custody_obligation_unreadable")
        if not required <= preserved:
            return _refused("custody_obligation_retained")
        if not self._authorized(authorize, record["profile_id"], "dispose", self._identity(record)):
            return _refused("custody_not_authorized")
        if len(self._records("disposals")) >= MAX_RECORDS:
            return _refused("custody_ledger_capacity")
        unknown = {"format": DISPOSAL_FORMAT, "operation_id": operation_id,
                   "checkpoint_id": checkpoint_id, "profile_id": record["profile_id"],
                   "bundle_digest": record["bundle_digest"], "captured_at_ns": record["captured_at_ns"],
                   "state": "unknown", "reason": "reclamation_unconfirmed",
                   "bytes_reclaimed": 0, "capacity_freed": False}
        try:
            self._store("disposals", unknown)
        except OSError:
            return _disposal_reply(unknown)
        try:
            reclaimed = self._reclaim(record)
        except OSError:
            return _disposal_reply(unknown)
        completed = dict(unknown)
        completed.update(state="complete", reason=None, bytes_reclaimed=reclaimed,
                        capacity_freed=reclaimed > 0)
        try:
            self._store("disposals", completed, replace=True)
        except OSError:
            return _disposal_reply(unknown)
        return _disposal_reply(completed)

    def status(self):
        report = {
            "dispatch_enabled": False, "backup_operational": False, "durable": False,
            "physical_disposal": "uncovered", "guest_disks": "uncovered",
            "guest_operation_journals": "uncovered", "member_files": "uncovered",
            "deletes_on_rotation": False, "read_rights_renewed": False,
            "rotation": "unavailable", "in_policy": [], "retained_outside_policy": [],
            "handed_off": [], "reclaimed": [], "reclamation_unconfirmed": [],
            "reclaimed_bytes": 0,
        }
        try:
            handoffs = self._records("handoffs")
            disposals = self._records("disposals")
        except (OSError, ValueError):
            return report
        report["handed_off"] = sorted({item["checkpoint_id"] for item in handoffs})
        report["reclaimed"] = sorted(item["checkpoint_id"] for item in disposals
                                     if item["state"] == "complete")
        report["reclamation_unconfirmed"] = sorted({
            item["checkpoint_id"] for item in disposals if item["state"] == "unknown"})
        report["reclaimed_bytes"] = sum(item["bytes_reclaimed"] for item in disposals
                                        if item["state"] == "complete" and item["capacity_freed"] is True)
        try:
            records, incomplete, damaged = self.backup._scan()
            now = self.backup._now()
        except (OSError, ValueError):
            return report
        if incomplete or damaged or any(item["captured_at_ns"] > now for item in records):
            return report
        covered = {item["operation_id"] for item in self.backup._covered(records, now)}
        report["rotation"] = "classified"
        report["in_policy"] = sorted(covered)
        report["retained_outside_policy"] = sorted(item["operation_id"] for item in records
                                                   if item["operation_id"] not in covered)
        return report

    def _window(self, record):
        try:
            now = self.backup._now()
        except (OSError, ValueError):
            return _refused("custody_clock_rollback")
        captured = record["captured_at_ns"]
        if now < captured:
            return _refused("custody_clock_rollback")
        if now - captured < MAX_AGE_NS:
            return _refused("read_window_open")
        return None

    def _load(self, checkpoint_id):
        folder = self.repository / "checkpoints" / checkpoint_id
        marker = folder / "checkpoint.json"
        if folder.is_symlink() or not folder.is_dir() or marker.is_symlink() or not marker.is_file():
            return None
        try:
            record = self.backup._record(marker, checkpoint_id)
            payload = self._payload(record)
            self._files(record)
        except (OSError, ValueError):
            return None
        return record, payload

    def _payload(self, record):
        _manifest, payload, _observed, _stored = self.backup._open(
            record["operation_id"], record["bundle_digest"])
        return payload

    def _files(self, record):
        folder = self.repository / "checkpoints" / record["operation_id"]
        count = record.get("sealed_parts", {}).get("count", 0)
        recovery_parts.check_members(folder, CHECKPOINT_FILES, count, sealed=True)
        paths = [folder / name for name in CHECKPOINT_FILES]
        paths.extend(folder / recovery_parts.name(index, sealed=True) for index in range(count))
        return folder, paths

    def _reclaim(self, record):
        folder, paths = self._files(record)
        total = 0
        for path in paths:
            _private(path)
            total += path.stat().st_size
        if total < 1:
            raise OSError("Checkpoint payload has no reclaimable bytes")
        self.backup._record_reclamation(
            record["operation_id"], profile_id=record["profile_id"],
            bundle_digest=record["bundle_digest"], captured_at_ns=record["captured_at_ns"],
            bytes_reclaimed=total)
        for path in paths:
            path.unlink()
        folder.rmdir()
        _sync(folder.parent)
        return total

    def _identity(self, record):
        return {"operation_id": record["operation_id"], "bundle_digest": record["bundle_digest"],
                "captured_at_ns": record["captured_at_ns"]}

    def _authorized(self, authorize, profile_id, action, identity):
        if not callable(authorize):
            raise ValueError("Current custody authority is required")
        try:
            return authorize(profile_id, action, dict(identity)) is True
        except Exception:
            return False

    def _matching(self, kind, checkpoint_id, bundle_digest):
        return next((item for item in self._records(kind)
                     if item["checkpoint_id"] == checkpoint_id and item["bundle_digest"] == bundle_digest),
                    None)

    def _one(self, kind, operation_id):
        path = self.ledger / kind / (operation_id + ".json")
        if not path.exists():
            return None
        return self._valid(kind, path)

    def _records(self, kind):
        folder = self.ledger / kind
        if not folder.exists():
            return []
        safe_directory(folder)
        _private(folder, directory=True)
        entries = list(folder.iterdir())
        if len(entries) > MAX_RECORDS:
            raise ValueError("Custody ledger budget exceeded")
        records = []
        for path in entries:
            if path.is_symlink() or not path.is_file() or re.fullmatch(r"[0-9a-f]{32}\.json", path.name) is None:
                raise ValueError("Unexpected custody ledger entry")
            records.append(self._valid(kind, path))
        return records

    def _valid(self, kind, path):
        record = _json(_read(path, 8192))
        if kind == "handoffs":
            if (type(record) is not dict or set(record) != HANDOFF_FIELDS or record["format"] != HANDOFF_FORMAT
                    or record["effect"] != "read_only_handoff"):
                raise ValueError("Invalid custody handoff")
        elif (type(record) is not dict or set(record) != DISPOSAL_FIELDS or record["format"] != DISPOSAL_FORMAT
              or record["state"] not in {"unknown", "complete"}
              or type(record["bytes_reclaimed"]) is not int or record["bytes_reclaimed"] < 0
              or type(record["capacity_freed"]) is not bool
              or (record["state"] == "complete" and (record["reason"] is not None or not record["capacity_freed"]
                                                     or record["bytes_reclaimed"] < 1))
              or (record["state"] == "unknown" and (record["reason"] != "reclamation_unconfirmed"
                                                    or record["bytes_reclaimed"] != 0
                                                    or record["capacity_freed"] is not False))):
            raise ValueError("Invalid custody disposal")
        identifier(record["operation_id"])
        identifier(record["checkpoint_id"])
        identifier(record["profile_id"])
        if (type(record["bundle_digest"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", record["bundle_digest"]) is None
                or type(record["captured_at_ns"]) is not int or record["captured_at_ns"] <= 0
                or path.name != record["operation_id"] + ".json"):
            raise ValueError("Invalid custody record")
        return record

    def _store(self, kind, record, *, replace=False):
        folder = self.ledger / kind
        folder.mkdir(mode=0o700, exist_ok=True)
        safe_directory(folder)
        _private(folder, directory=True)
        path = folder / (record["operation_id"] + ".json")
        payload = (canonical(record) + "\n").encode("ascii")
        if not replace:
            _write(path, payload)
            _sync(folder)
            return
        temporary = folder / (".custody-" + uuid4().hex)
        try:
            _write(temporary, payload)
            os.replace(temporary, path)
            _sync(folder)
        finally:
            if temporary.exists():
                temporary.unlink()
