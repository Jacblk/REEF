"""Rights-aware end of custody for one retained recovery copy.

The ledger lives outside the repository and the live profile. Manual handoff
requires the end of the copy's 30-day read window. Only preauthorized new
redundant copies can rotate earlier. Handoff alone never releases capacity.
Disposal checks current rights for that exact digest and preserves required
dependencies and original receipts. Guest disks, member files and physical
media stay uncovered.
"""

from itertools import chain
from pathlib import Path
import re

from reef._foundation import digest, safe_directory
from .accounts import identifier, reply
from . import recovery_parts
from .recovery_io import _private, _sync
from .conversation_storage import HOST_FLOOR
from .recovery_journal import Journal
from .recovery_obligations import compare
from .recovery_rotation import Rotation
from .external_backup import CHAT_CHECKPOINT, MAX_AGE_NS, ExternalBackup, _contains


HANDOFF_FORMAT = "reef-custody-handoff-v1"
DISPOSAL_FORMAT = "reef-custody-disposal-v1"
HANDOFF_FIELDS = {"format", "operation_id", "checkpoint_id", "profile_id", "bundle_digest",
                  "captured_at_ns", "effect"}
DISPOSAL_FIELDS = {"format", "operation_id", "checkpoint_id", "profile_id", "bundle_digest",
                   "captured_at_ns", "state", "reason", "bytes_reclaimed", "capacity_freed"}
CHECKPOINT_FILES = ("manifest.sealed", "critical.sealed", "checkpoint.json")


def _order(record):
    return record["captured_at_ns"], record["operation_id"]


def _matches(checkpoint, event):
    return all(checkpoint[key] == event[key] for key in ("profile_id", "bundle_digest", "captured_at_ns"))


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
    Automatic rotation requires separate standing and current authority.
    """

    def __init__(self, repository, profile, ledger, *, seal, unseal, clock=None,
                 rotation_authorize=None, host_reserve_bytes=HOST_FLOOR):
        ledger_path = Path(ledger).absolute()
        repository_path = Path(repository).absolute()
        profile_path = Path(profile).absolute()
        if _contains(profile_path, ledger_path) or _contains(ledger_path, profile_path):
            raise ValueError("Custody ledger must stay outside the live Core profile")
        if _contains(repository_path, ledger_path) or _contains(ledger_path, repository_path):
            raise ValueError("Custody ledger must stay outside the external repository")
        self.backup = ExternalBackup(repository, profile, seal=seal, unseal=unseal, clock=clock,
                                     host_reserve_bytes=host_reserve_bytes)
        self.repository = self.backup.repository
        self.profile = self.backup.profile
        ledger_path.mkdir(mode=0o700, exist_ok=True)
        self.ledger = safe_directory(ledger_path)
        _private(self.ledger, directory=True)
        self.rotation = Rotation(self.ledger, self.repository, self.profile, rotation_authorize)

    def preauthorize_rotation(self, operation_id, *, profile_id):
        """Record prospective terms. No existing capture acquires disposal rights."""
        identifier(operation_id)
        identifier(profile_id)
        with self.backup._writer.hold(owner=True):
            terms, reason = self.rotation.establish(operation_id, profile_id, self.backup._now())
            return _refused(reason) if reason else reply("known", terms)

    def publish(self, bundle, operation_id, *, expected_digest, rotation_id):
        """Publish first. Only new, independently verified copies may trigger rotation."""
        identifier(rotation_id)
        with self.backup._writer.hold(owner=True):
            def verified(record):
                try:
                    if self.rotation.enroll(rotation_id, record):
                        self._rotate(record, rotation_id)
                except (OSError, ValueError):
                    # Publication is already verified. An unavailable custody
                    # ledger cannot turn it into a failed or repeatable export.
                    return

            return self.backup._publish(bundle, operation_id, expected_digest=expected_digest,
                                        on_verified=verified)

    def handoff(self, operation_id, *, checkpoint_id, authorize):
        with self.backup._writer.hold(owner=True):
            return self._handoff(operation_id, checkpoint_id=checkpoint_id, authorize=authorize)

    def _handoff(self, operation_id, *, checkpoint_id, authorize):
        identifier(operation_id)
        identifier(checkpoint_id)
        journal = self._journal("handoffs")
        prior = journal.records.get(operation_id)
        if prior is not None:
            if prior["checkpoint_id"] != checkpoint_id:
                return _refused("operation_conflict")
            return _handoff_reply(prior)
        record = self.backup._verified_checkpoint(checkpoint_id)
        if record is None:
            return _refused("checkpoint_unavailable")
        window = self._window(record)
        if window is not None:
            return window
        if any(item["checkpoint_id"] == checkpoint_id for item in journal.records.values()):
            return _refused("custody_already_handed_off")
        identity = self._identity(record)
        if not self._authorized(authorize, record["profile_id"], "handoff", identity):
            return _refused("custody_not_authorized")
        return self._record_handoff(journal, record, operation_id)

    def _record_handoff(self, journal, record, operation_id):
        checkpoint_id = record["operation_id"]
        stored = {"format": HANDOFF_FORMAT, "operation_id": operation_id,
                  "checkpoint_id": checkpoint_id, "profile_id": record["profile_id"],
                  "bundle_digest": record["bundle_digest"], "captured_at_ns": record["captured_at_ns"],
                  "effect": "read_only_handoff"}
        journal.append(stored)
        return _handoff_reply(stored)

    def dispose(self, operation_id, *, checkpoint_id, authorize):
        with self.backup._writer.hold(owner=True):
            return self._dispose(operation_id, checkpoint_id=checkpoint_id, authorize=authorize)

    def _dispose(self, operation_id, *, checkpoint_id, authorize):
        identifier(operation_id)
        identifier(checkpoint_id)
        journal = self._journal("disposals")
        prior = journal.records.get(operation_id)
        if prior is not None:
            if prior["checkpoint_id"] != checkpoint_id:
                return _refused("operation_conflict")
            return _disposal_reply(prior)
        if any(item["checkpoint_id"] == checkpoint_id and item["state"] == "unknown"
               for item in journal.records.values()):
            return _refused("reclamation_unconfirmed")
        record = self.backup._verified_checkpoint(checkpoint_id)
        if record is None:
            try:
                ended = self.backup._disposal_marker(checkpoint_id)
            except (OSError, ValueError):
                return _refused("checkpoint_unavailable")
            if ended is not None:
                return _refused("custody_already_ended")
            return _refused("checkpoint_unavailable")
        window = self._window(record)
        if window is not None:
            return window
        try:
            coverage = self.backup._coverage()
        except (OSError, ValueError):
            return _refused("custody_obligation_unreadable")
        records = coverage.records
        if any(item["published_at_ns"] > coverage.now for item in records):
            return _refused("custody_clock_rollback")
        if coverage.incomplete or coverage.damaged:
            return _refused("custody_obligation_unreadable")
        if checkpoint_id in coverage.covered:
            return _refused("retention_obligation")
        if not any(item["checkpoint_id"] == checkpoint_id and _matches(record, item)
                   for item in self._records("handoffs")):
            return _refused("custody_not_ended")
        try:
            keepers = {r["operation_id"] for r in records if r["operation_id"] != checkpoint_id}
            scopes, missing, unreadable = compare(self.ledger, self.backup, records, keepers, automatic=False)
        except (OSError, ValueError):
            return _refused("custody_obligation_unreadable")
        if unreadable or checkpoint_id not in scopes:
            return _refused("custody_obligation_unreadable")
        if checkpoint_id in missing:
            return _refused("custody_obligation_retained")
        if not self._authorized(authorize, record["profile_id"], "dispose", self._identity(record)):
            return _refused("custody_not_authorized")
        return self._remove(journal, record, operation_id)

    def _remove(self, journal, record, operation_id):
        checkpoint_id = record["operation_id"]
        unknown = {"format": DISPOSAL_FORMAT, "operation_id": operation_id,
                   "checkpoint_id": checkpoint_id, "profile_id": record["profile_id"],
                   "bundle_digest": record["bundle_digest"], "captured_at_ns": record["captured_at_ns"],
                   "state": "unknown", "reason": "reclamation_unconfirmed",
                   "bytes_reclaimed": 0, "capacity_freed": False}
        try:
            journal.append(unknown)
        except (OSError, ValueError):
            return _disposal_reply(unknown)
        try:
            reclaimed = self._reclaim(record)
        except (OSError, ValueError):
            return _disposal_reply(unknown)
        completed = dict(unknown)
        completed.update(state="complete", reason=None, bytes_reclaimed=reclaimed,
                        capacity_freed=reclaimed > 0)
        try:
            journal.append(completed)
        except (OSError, ValueError):
            return _disposal_reply(unknown)
        return _disposal_reply(completed)

    def _rotate(self, newest, rotation_id):
        disposals = self._journal("disposals")
        handoffs = self._journal("handoffs")
        report = {}
        candidates = self._review(report, handoffs.records.values(), disposals.records.values())
        trigger = newest["operation_id"]
        if trigger not in report["in_policy"] or not candidates:
            return
        scope = newest["scope_digest"]
        for item, consent in candidates:
            operation = item["operation_id"]
            if (consent["rotation_id"] != rotation_id or scope != item["scope_digest"]
                    or _order(item) >= _order(newest)):
                continue
            if not self._permitted(consent):
                continue
            if not any(row["checkpoint_id"] == operation for row in handoffs.records.values()):
                self._record_handoff(handoffs, item, digest(["handoff", consent])[:32])
            if not self.rotation.permits("dispose", consent):
                continue
            result = self._remove(disposals, item, digest(["dispose", consent])[:32])
            if result["status"] != "known":
                break

    def _permitted(self, consent):
        return all(self.rotation.permits(action, consent) for action in ("rotate", "handoff", "dispose"))

    def _review(self, report, handoffs, disposals):
        coverage = self.backup._coverage()
        records, covered = coverage.records, coverage.covered.keys()
        report["incomplete"] = sorted(coverage.incomplete)
        markers = self.backup._disposal_entries()
        enrolled, unaccounted = self.rotation.enrolled(records, markers)
        report["unaccounted"] = unaccounted
        completed = {item["checkpoint_id"]: item for item in disposals if item["state"] == "complete"}
        prior = {item["checkpoint_id"]: item for item in handoffs}
        uncertain = completed.keys() != markers.keys() or len(completed) != len(disposals)
        for op, marker in markers.items():
            if op not in completed or any(completed[op][key] != marker[key] for key in (
                    "profile_id", "bundle_digest", "captured_at_ns", "bytes_reclaimed")):
                uncertain = True
        for item in records:
            op = item["operation_id"]
            if (item["published_at_ns"] > coverage.now or op in markers
                    or op in prior and not _matches(item, prior[op])):
                uncertain = True
        # Any unreadable neighbor could hide an obligation.
        scopes, missing, unreadable = compare(self.ledger, self.backup, records, covered, automatic=True)
        damaged = set(coverage.damaged).union(unreadable)
        latest = {}
        for item in records:
            operation = item["operation_id"]
            if operation in covered and operation in scopes:
                scope = scopes[operation]
                latest[scope] = max(latest.get(scope, ()), _order(item))
        unsafe = bool(damaged or coverage.incomplete or uncertain or unaccounted)
        report.update(damaged=sorted(damaged), rotation="unavailable" if unsafe else "classified",
                      in_policy=sorted(covered - damaged), retained_outside_policy=sorted(scopes.keys() - covered))
        candidates, blocked = [], {}
        for item in records:
            operation = item["operation_id"]
            if operation in covered or operation in damaged:
                continue
            consent = enrolled.get(operation)
            scope = scopes[operation]
            if unsafe:
                blocked[operation] = "custody_obligation_unreadable"
            elif not consent:
                blocked[operation] = "no_prior_rotation_authority"
            elif latest.get(scope, ()) <= _order(item):
                blocked[operation] = "no_newer_verified_checkpoint"
            elif operation in missing:
                blocked[operation] = "custody_obligation_retained"
            elif not self._permitted(consent):
                blocked[operation] = "custody_not_authorized"
            else:
                candidates.append((item, consent))
        report.update(rotation_blocked=blocked, deletes_on_rotation=bool(candidates),
                      eligible_for_rotation=sorted(r["operation_id"] for r, _ in candidates))
        return candidates

    def status(self):
        report = {
            "dispatch_enabled": False, "backup_operational": False, "durable": False,
            "physical_disposal": "uncovered", "guest_disks": "uncovered",
            "guest_operation_journals": "uncovered", "member_files": "uncovered",
            "deletes_on_rotation": False, "read_rights_renewed": False,
            "rotation_blocked": {}, "eligible_for_rotation": [], "incomplete": [], "damaged": [], "unaccounted": [],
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
            self._review(report, handoffs, disposals)
        except (OSError, ValueError):
            report["rotation"] = "unavailable"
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

    def _files(self, record):
        folder = self.repository / "checkpoints" / record["operation_id"]
        count = record.get("sealed_parts", {}).get("count", 0)
        chat = record["format"] == CHAT_CHECKPOINT
        recovery_parts.check_members(folder, CHECKPOINT_FILES, count, sealed=True, chat=chat)

        def paths():
            names = (recovery_parts.name(index, sealed=True, chat=chat) for index in range(count))
            return (folder / name for name in chain(CHECKPOINT_FILES, names))
        return folder, paths

    def _reclaim(self, record):
        folder, paths = self._files(record)
        total = 0
        for path in paths():
            _private(path)
            total += path.stat().st_size
        if total < 1:
            raise OSError("Checkpoint payload has no reclaimable bytes")
        self.backup._record_reclamation(
            record["operation_id"], profile_id=record["profile_id"],
            bundle_digest=record["bundle_digest"], captured_at_ns=record["captured_at_ns"],
            bytes_reclaimed=total)
        for path in paths():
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

    def _journal(self, kind):
        return Journal(self.ledger, kind, lambda entry: self._valid(kind, entry))

    def _records(self, kind):
        return self._journal(kind).records.values()

    @staticmethod
    def _valid(kind, record):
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
                or type(record["captured_at_ns"]) is not int or record["captured_at_ns"] <= 0):
            raise ValueError("Invalid custody record")
        return record
