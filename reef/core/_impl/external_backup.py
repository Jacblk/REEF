"""Publish a verified bundle into a separate repository directory.

The caller supplies seal and unseal. Nothing in this module generates, stores
or transmits a key, and it never invokes restic or another network repository.
Sealed files on this host are not an encrypted repository outside the VM, key
custody, an old-owner fence, or independently verified recovery readiness.
Old checkpoints are retained. Deleting one belongs to explicit copy disposal,
which also leaves a marker so this publisher cannot recreate that operation.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
import shutil
import tempfile

from reef._foundation import allocated_storage, canonical, digest, safe_directory
from .accounts import identifier
from . import recovery_parts
from .conversation_storage import HOST_FLOOR
from .ownership import ExecutionOwnership
from .recovery_journal import Journal
from .recovery_io import _json, _private, _read, _sync, _write, staging_margin
from .recovery import EXCLUDED, MAX_BYTES, SECTIONS, UNCOVERED, verify_bundle


FORMAT = "reef-external-checkpoint-v1"
CHAT_CHECKPOINT = "reef-external-checkpoint-v2"
PARTITIONED = "reef-external-checkpoint-v3"
REPOSITORY_FORMAT = "reef-external-backup-v1"
DISPOSAL_FORMAT = "reef-copy-disposal-v1"
MAX_AGE_NS = 30 * 86400 * 10 ** 9
HOURLY, DAILY, WEEKLY = 24, 7, 4
SEAL_OVERHEAD = 65536
FIELDS = {"format", "operation_id", "profile_id", "bundle_digest", "captured_at_ns",
          "published_at_ns", "manifest_sha256", "critical_sha256", "payload_sha256",
          "sections", "excluded", "uncovered"}
FORBIDDEN = frozenset({
    "access_token", "api_key", "authorization", "browser_profile", "browser_profiles",
    "client_secret", "id_token", "oauth_token", "oauth_tokens", "password",
    "provider_secret", "provider_secrets", "refresh_token",
})


def _contains(parent, child):
    return child == parent or parent in child.parents


def _scope(manifest):
    return digest([manifest["profile_id"], manifest["scope"]])


def _space(repository, profile, host_reserve, manifest):
    """Estimate another publication of this size including sealed and scratch files."""
    parts = recovery_parts.summary(manifest or {})
    count = parts.get("count", 0)
    base = (manifest["payload_bytes"] if manifest else 0) + 65536
    sealed = base + parts.get("bytes", 0) + (count + 2) * SEAL_OVERHEAD
    # Allow for checkpoint metadata, filesystem rounding and in-flight reads.
    parent = repository.parent
    peak = sealed + 65536 + staging_margin(profile, repository, host_reserve)
    scratch = base + staging_margin(profile, parent, host_reserve)
    shared = parent.stat().st_dev == repository.stat().st_dev
    if shared:
        peak += base
    free = shutil.disk_usage(repository).free
    available = free if shared else shutil.disk_usage(parent).free
    short = type(free) is not int or type(available) is not int or free < peak or available < scratch
    return {"publication_estimate_basis": "latest_manifest" if manifest else "minimum_only",
            "repository_free_bytes": free, "next_publication_peak_bytes": peak,
            "verification_scratch_bytes": scratch, "storage_alert": short}


def _digest(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("An independently trusted bundle digest is required")
    return value


def _forbidden(value):
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is str and key.lower() in FORBIDDEN or _forbidden(item):
                return True
    elif type(value) is list:
        return any(_forbidden(item) for item in value)
    return False


def _check_projection(_section, row):
    if _forbidden(row):
        raise ValueError("Recovery publication refuses excluded secret material")


def _buckets(captured_at_ns):
    seconds, nanos = divmod(captured_at_ns, 1_000_000_000)
    if seconds < 0 or nanos < 0:
        raise ValueError("Invalid external checkpoint time")
    moment = datetime.fromtimestamp(seconds, timezone.utc) + timedelta(microseconds=nanos // 1000)
    iso = moment.isocalendar()
    return {"hour": moment.strftime("%Y-%m-%dT%H"), "day": moment.date().isoformat(),
            "week": f"{iso.year}-W{iso.week:02d}"}


@dataclass(frozen=True)
class _Coverage:
    now: int
    records: list
    incomplete: list
    damaged: list
    covered: dict


class ExternalBackup:
    """A caller-sealed repository directory outside the live Core profile.

    `seal` and `unseal` must round-trip bytes without embedding the plaintext.
    They are an offline stand-in, not Reef's operational cipher. Publication
    writes the checkpoint file last. A missing checkpoint is not success, and a
    later call does not finish it. Coverage keeps at most 24 snapshot-hours,
    7 snapshot-days and 4 snapshot-weeks inside 30 days. Copies outside that
    set remain on disk until an explicit disposal records a marker and removes
    that one checkpoint. This publisher never chooses which copy to forget.
    """

    def __init__(self, repository, profile, *, seal, unseal, clock=None, host_reserve_bytes=HOST_FLOOR):
        if clock is None:
            from time import time_ns
            clock = time_ns
        if not callable(seal) or not callable(unseal) or not callable(clock):
            raise ValueError("An external seal and clock are required")
        if type(host_reserve_bytes) is not int or host_reserve_bytes < 0:
            raise ValueError("Invalid live host reserve")
        self.host_reserve = host_reserve_bytes
        self.repository = safe_directory(repository)
        self.profile = safe_directory(profile)
        _private(self.repository, directory=True)
        _private(self.profile, directory=True)
        self._separate()
        self.seal, self.unseal, self.clock = seal, unseal, clock
        self._expect_repository_shape()
        self._writer = ExecutionOwnership(self.repository)

    @staticmethod
    def inspect_capture(bundle, *, expected_digest, staged=False):
        """Verify a complete export before independent custody or after retrieval."""
        _digest(expected_digest)
        manifest, payload, actual = verify_bundle(bundle, expected_digest=expected_digest, staged=staged,
                                                  visit=_check_projection)
        if _forbidden(payload):
            raise ValueError("Recovery publication refuses excluded secret material")
        return {"format": manifest["format"], "operation_id": manifest["operation_id"],
                "bundle_digest": actual, "profile_id": manifest["profile_id"], "scope_digest": _scope(manifest),
                "captured_at_ns": manifest["captured_at_ns"],
                "bytes": manifest["payload_bytes"] + recovery_parts.summary(manifest).get("bytes", 0)}

    def publish(self, bundle, operation_id, *, expected_digest):
        with self._writer.hold(owner=True):
            return self._publish(bundle, operation_id, expected_digest=expected_digest)

    def _publish(self, bundle, operation_id, *, expected_digest, on_verified=None):
        identifier(operation_id)
        if self._disposal_marker(operation_id) is not None:
            raise ValueError("Custody of this checkpoint has ended")
        expected_digest = _digest(expected_digest)
        bundle = safe_directory(bundle)
        _private(bundle, directory=True)
        self._separate(bundle)
        manifest, payload, actual = verify_bundle(bundle, expected_digest=expected_digest, visit=_check_projection)
        if manifest["operation_id"] != operation_id:
            raise ValueError("External operation conflicts with the staged bundle")
        if _forbidden(payload):
            raise ValueError("Recovery publication refuses excluded secret material")
        now = self._now()
        if now < manifest["captured_at_ns"]:
            raise ValueError("Recovery clock is behind the captured snapshot")
        folder = self.repository / "checkpoints" / operation_id
        if folder.exists() or folder.is_symlink():
            return self._republish(folder, operation_id, expected_digest)
        if now - manifest["captured_at_ns"] >= MAX_AGE_NS:
            raise ValueError("Snapshot is outside the 30-day coverage window")
        if self._space(manifest)["storage_alert"]:
            raise ValueError("Insufficient external publication capacity")
        manifest_sealed = self._protect(_read(bundle / "manifest.json", 65536))
        critical_sealed = self._protect(_read(bundle / "critical.json", MAX_BYTES))
        self._ensure_marker()
        record = {"format": FORMAT, "operation_id": operation_id,
                  "profile_id": manifest["profile_id"], "bundle_digest": actual,
                  "captured_at_ns": manifest["captured_at_ns"], "published_at_ns": now,
                  "manifest_sha256": hashlib.sha256(manifest_sealed).hexdigest(),
                  "critical_sha256": hashlib.sha256(critical_sealed).hexdigest(),
                  "payload_sha256": manifest["payload_sha256"], "sections": manifest["sections"],
                  "excluded": list(EXCLUDED), "uncovered": list(UNCOVERED)}
        try:
            checkpoints = self.repository / "checkpoints"
            checkpoints.mkdir(mode=0o700, exist_ok=True)
            safe_directory(checkpoints)
            _private(checkpoints, directory=True)
            parts = recovery_parts.summary(manifest)
            chat = "chat_parts" in manifest
            folder.mkdir(mode=0o700)
            _write(folder / "manifest.sealed", manifest_sealed)
            _write(folder / "critical.sealed", critical_sealed)
            if parts:
                inventory = recovery_parts.Inventory()
                for index in range(parts["count"]):
                    source = bundle / recovery_parts.name(index, chat=chat)
                    part = self._protect(_read(source, recovery_parts.MAX_PART_BYTES))
                    _write(folder / recovery_parts.name(index, sealed=True, chat=chat), part)
                    inventory.add(part)
                record.update(format=CHAT_CHECKPOINT if chat else PARTITIONED, sealed_parts=inventory.summary())
            _sync(folder)
            # Read back sealed dependencies before publishing the completion marker.
            self._dependencies(folder, record, expected_digest)
            _write(folder / "checkpoint.json", (canonical(record) + "\n").encode("ascii"))
            _sync(folder)
            _sync(checkpoints)
            _sync(self.repository)
        except ValueError:
            raise
        except OSError:
            return self._unknown(operation_id)
        self.verify(operation_id, expected_digest=expected_digest)
        result = self._result(record)
        if on_verified is not None:
            on_verified(dict(record, scope_digest=_scope(manifest)))
        return result

    def verify(self, operation_id, *, expected_digest):
        manifest, _payload, observed, record = self._open(operation_id, expected_digest)
        return {"operation_id": manifest["operation_id"], "bundle_digest": observed,
                "captured_at_ns": record["captured_at_ns"], "excluded": list(record["excluded"]),
                "sections": dict(record["sections"])}

    def _open(self, operation_id, expected_digest, *, visit=None):
        identifier(operation_id)
        expected_digest = _digest(expected_digest)
        folder = self.repository / "checkpoints" / operation_id
        marker = folder / "checkpoint.json"
        if folder.is_symlink() or not folder.is_dir() or marker.is_symlink() or not marker.is_file():
            raise ValueError("External publication is incomplete")
        record = self._record(marker, operation_id)
        if record["bundle_digest"] != expected_digest:
            raise ValueError("External checkpoint differs from the trusted digest")
        return self._dependencies(folder, record, expected_digest, published=True, visit=visit)

    def _unseal_file(self, folder, record, key, limit):
        path = folder / (key + ".sealed")
        if path.is_symlink() or not path.is_file():
            raise ValueError("External checkpoint is missing a sealed dependency")
        sealed = _read(path, limit + SEAL_OVERHEAD)
        if hashlib.sha256(sealed).hexdigest() != record[key + "_sha256"]:
            raise ValueError("External checkpoint is corrupt")
        try:
            plain = self.unseal(sealed)
        except Exception as error:
            raise ValueError("External checkpoint is corrupt") from error
        if type(plain) is not bytes or len(plain) > limit:
            raise ValueError("External checkpoint is corrupt")
        return plain

    def _dependencies(self, folder, record, expected_digest, *, published=False, visit=None):
        operation_id = record["operation_id"]
        manifest_bytes = self._unseal_file(folder, record, "manifest", 65536)
        critical = self._unseal_file(folder, record, "critical", MAX_BYTES)
        fixed = {"manifest.sealed", "critical.sealed"}
        if published:
            fixed.add("checkpoint.json")
        count = record.get("sealed_parts", {}).get("count", 0)
        chat = record["format"] == CHAT_CHECKPOINT
        recovery_parts.check_members(folder, fixed, count, sealed=True, chat=chat)
        inventory = recovery_parts.Inventory()

        def inspect(section, row):
            _check_projection(section, row)
            if visit is not None:
                visit(section, row)

        def read_part(index):
            if index >= count:
                raise ValueError("Missing sealed recovery part")
            sealed = _read(folder / recovery_parts.name(index, sealed=True, chat=chat),
                           recovery_parts.MAX_PART_BYTES + SEAL_OVERHEAD)
            inventory.add(sealed)
            try:
                return self.unseal(sealed)
            except Exception as error:
                raise ValueError("Unreadable sealed recovery part") from error

        with tempfile.TemporaryDirectory(prefix=".reef-external-", dir=self.repository.parent) as temporary:
            root = Path(temporary)
            _write(root / "manifest.json", manifest_bytes)
            _write(root / "critical.json", critical)
            manifest, payload, observed = verify_bundle(root, expected_digest=expected_digest,
                                                       visit=inspect, read_part=read_part)
        if ("sealed_parts" in record and inventory.summary() != record["sealed_parts"]
                or chat != ("chat_parts" in manifest) or (record["format"] == PARTITIONED) != ("parts" in manifest)):
            raise ValueError("External recovery dependency digest differs")
        if (observed != record["bundle_digest"] or manifest["sections"] != record["sections"]
                or manifest["profile_id"] != record["profile_id"]
                or manifest["captured_at_ns"] != record["captured_at_ns"]
                or manifest["payload_sha256"] != record["payload_sha256"]
                or manifest["operation_id"] != operation_id or _forbidden(payload)):
            raise ValueError("Recovery dependency digest differs")
        return manifest, payload, observed, record

    def _space(self, manifest=None):
        return _space(self.repository, self.profile, self.host_reserve, manifest)

    def _coverage(self):
        """One observation and bucket selection for reporting and both disposal paths."""
        now = self._now()
        records, incomplete, damaged = self._scan()
        covered = {r["operation_id"]: r for r in self._covered(records, now)}
        return _Coverage(now, records, incomplete, damaged, covered)

    def _verified_checkpoint(self, operation):
        marker = self.repository / "checkpoints" / operation / "checkpoint.json"
        try:
            record = self._record(marker, operation)
            self.verify(operation, expected_digest=record["bundle_digest"])
            return record
        except (OSError, ValueError):
            return None

    def status(self, local=None):
        report = {"local_export": self._local_export(local), "external_backup_required": False,
                  "external_coverage": "damaged",
                  "last_external_capture_ns": None, "checkpoint_age_alert": None,
                  "repository_storage_bytes": allocated_storage(self.repository),
                  "repository_free_bytes": None, "next_publication_peak_bytes": None,
                  "verification_scratch_bytes": None, "storage_alert": True,
                  "publication_estimate_basis": None, "damaged_checkpoints": 0,
                  "recovery_readiness": "not_established", "backup_operational": False,
                  "dispatch_enabled": False, "external_checkpoint_age_ns": None,
                  "checkpoint_age_target": "not_claimed", "restore_target": "not_claimed",
                  "repository_durability": "local_directory_only", "covered_operation_id": None,
                  "covered_operation_ids": [], "covered_checkpoints": 0,
                  "retained_outside_coverage": 0, "incomplete_checkpoints": 0,
                  "deletes_retained_copies": False, "disposed_checkpoints": 0,
                  "uncovered": list(UNCOVERED)}
        for field in ("last_attempt_ns", "last_local_capture_ns", "receipt_storage_bytes"):
            value = (local or {}).get(field)
            report[field] = value if type(value) is int and value >= 0 else None
        if local is not None:
            report["receipt_storage_alert"] = local.get("receipt_storage_alert") is True
            pending = local.get("unconfirmed_exports")
            report["unconfirmed_exports"] = pending if type(pending) is int and pending >= 0 else None
            if local.get("last_attempt_reason") == "capture_busy_timeout":
                report["last_attempt_reason"] = "capture_busy_timeout"
        try:
            markers = self._disposal_entries()
            report["disposed_checkpoints"] = sum(not (self.repository / "checkpoints" / op).exists()
                                                 for op in markers)
            coverage = self._coverage()
            now, records = coverage.now, coverage.records
            report["incomplete_checkpoints"] = len(coverage.incomplete)
            report["damaged_checkpoints"] = len(coverage.damaged)
            estimate = max(records, key=lambda row: (row["captured_at_ns"], row["operation_id"]), default=None)
            report.update(self._space(estimate["estimate"] if estimate else None))
            if report["repository_storage_bytes"] is None:
                report["storage_alert"] = True
            if any(item["published_at_ns"] > now or item["operation_id"] in markers for item in records):
                report["external_coverage"] = "unavailable"
                return report
            covered = coverage.covered.values()
            if covered:
                newest = max(covered, key=lambda item: (item["captured_at_ns"], item["operation_id"]))
                try:
                    for item in covered:
                        self.verify(item["operation_id"], expected_digest=item["bundle_digest"])
                except (OSError, ValueError):
                    report["damaged_checkpoints"] += 1
                    report["external_coverage"] = "damaged"
                    return report
                report.update(external_coverage="verified",
                              last_external_capture_ns=newest["captured_at_ns"],
                              checkpoint_age_alert=now - newest["captured_at_ns"] > 3600 * 10**9,
                              external_checkpoint_age_ns=now - newest["captured_at_ns"],
                              covered_operation_id=newest["operation_id"],
                              covered_operation_ids=sorted(item["operation_id"] for item in covered),
                              covered_checkpoints=len(covered),
                              retained_outside_coverage=len(records) - len(covered))
                if len({item["scope_digest"] for item in records}) > 1:
                    # Without a selected scope, another profile's new point
                    # must never stand in for this profile's age or readiness.
                    report.update(external_coverage="multiple_scopes", last_external_capture_ns=None,
                                  covered_operation_id=None, checkpoint_age_alert=None,
                                  external_checkpoint_age_ns=None)
                return report
            report["retained_outside_coverage"] = len(records)
            if coverage.incomplete:
                report["external_coverage"] = "incomplete"
            elif coverage.damaged:
                report["external_coverage"] = "damaged"
            elif records:
                report["external_coverage"] = "expired"
            else:
                report["external_coverage"] = "none"
        except (OSError, ValueError):
            report["external_coverage"] = "damaged"
        return report

    def _separate(self, bundle=None):
        if _contains(self.profile, self.repository) or _contains(self.repository, self.profile):
            raise ValueError("External repository must stay outside the live Core profile")
        if bundle is not None and (_contains(bundle, self.repository) or _contains(self.repository, bundle)):
            raise ValueError("External repository must stay outside the staged bundle")

    def _expect_repository_shape(self):
        names = set()
        for path in self.repository.iterdir():
            if path.is_symlink():
                raise ValueError("External repository contains unexpected material")
            names.add(path.name)
        if not names <= {"repository.json", "checkpoints", "disposals", "disposals.head", "execution.lock"}:
            raise ValueError("External repository contains unexpected material")
        if "repository.json" in names:
            self._ensure_marker()
        if "checkpoints" in names:
            self._list_checkpoints()
        if "execution.lock" in names:
            _private(self.repository / "execution.lock")
        if "disposals" in names or "disposals.head" in names:
            self._disposal_entries()

    def _marker(self):
        return {"format": REPOSITORY_FORMAT, "deletes_snapshots": False, "hourly": HOURLY,
                "daily": DAILY, "weekly": WEEKLY, "max_age_ns": MAX_AGE_NS}

    def _ensure_marker(self):
        path = self.repository / "repository.json"
        payload = (canonical(self._marker()) + "\n").encode("ascii")
        if path.exists() or path.is_symlink():
            if path.is_symlink() or _read(path, 4096) != payload:
                raise ValueError("External repository marker conflicts")
            return
        _write(path, payload)
        _sync(self.repository)

    def _list_checkpoints(self):
        root = self.repository / "checkpoints"
        if not root.exists():
            return []
        safe_directory(root)
        _private(root, directory=True)
        entries = list(root.iterdir())
        for path in entries:
            if path.is_symlink() or not path.is_dir() or re.fullmatch(r"[0-9a-f]{32}", path.name) is None:
                raise ValueError("Unexpected external checkpoint entry")
            _private(path, directory=True)
        return entries

    def _record_reclamation(self, operation_id, *, profile_id, bundle_digest, captured_at_ns,
                            bytes_reclaimed):
        """Block republication before the first file of an authorized disposal is removed.

        The marker blocks a later publish of the same operation. It does not
        decide that the disposal was authorized, and it does not delete files.
        """
        identifier(operation_id)
        identifier(profile_id)
        bundle_digest = _digest(bundle_digest)
        if (type(captured_at_ns) is not int or captured_at_ns <= 0
                or type(bytes_reclaimed) is not int or bytes_reclaimed < 1):
            raise ValueError("Invalid copy disposal marker")
        record = {"format": DISPOSAL_FORMAT, "operation_id": operation_id,
                  "profile_id": profile_id, "bundle_digest": bundle_digest,
                  "captured_at_ns": captured_at_ns, "bytes_reclaimed": bytes_reclaimed}
        journal = Journal(self.repository, "disposals", self._disposal_record)
        if operation_id in journal.records:
            raise ValueError("Copy disposal already attempted")
        journal.append(record)
        return record

    def _disposal_marker(self, operation_id):
        return self._disposal_entries().get(operation_id)

    def _disposal_entries(self):
        return Journal(self.repository, "disposals", self._disposal_record).records

    @staticmethod
    def _disposal_record(record):
        fields = {"format", "operation_id", "profile_id", "bundle_digest",
                  "captured_at_ns", "bytes_reclaimed"}
        if (type(record) is not dict or set(record) != fields or record["format"] != DISPOSAL_FORMAT
                or type(record["captured_at_ns"]) is not int or record["captured_at_ns"] <= 0
                or type(record["bytes_reclaimed"]) is not int or record["bytes_reclaimed"] < 1):
            raise ValueError("Invalid copy disposal marker")
        identifier(record["operation_id"])
        identifier(record["profile_id"])
        _digest(record["bundle_digest"])
        return record

    def _protect(self, payload):
        try:
            sealed = self.seal(payload)
            opened = self.unseal(sealed)
        except Exception as error:
            raise ValueError("Supplied seal does not protect the payload") from error
        if (type(sealed) is not bytes or type(opened) is not bytes or not sealed
                or sealed == payload or payload in sealed or opened != payload
                or len(sealed) > len(payload) + SEAL_OVERHEAD):
            raise ValueError("Supplied seal does not protect the payload")
        return sealed

    def _republish(self, folder, operation_id, expected_digest):
        marker = folder / "checkpoint.json"
        if folder.is_symlink() or not folder.is_dir() or marker.is_symlink() or not marker.is_file():
            return self._unknown(operation_id)
        try:
            record = self._record(marker, operation_id)
        except (OSError, ValueError):
            return self._unknown(operation_id)
        if record["bundle_digest"] != expected_digest:
            raise ValueError("External operation conflicts with the stored checkpoint")
        try:
            self.verify(operation_id, expected_digest=expected_digest)
        except (OSError, ValueError):
            return self._unknown(operation_id)
        return self._result(record)

    def _record(self, path, operation_id):
        record = _json(_read(path, 65536))
        if type(record) is dict and record.get("format") in (PARTITIONED, CHAT_CHECKPOINT):
            if set(record) != FIELDS | {"sealed_parts"}:
                raise ValueError("Missing sealed recovery inventory")
            recovery_parts.validate(record["sealed_parts"], overhead=SEAL_OVERHEAD,
                                    allow_empty=record["format"] == PARTITIONED)
        elif type(record) is not dict or set(record) != FIELDS or record["format"] != FORMAT:
            raise ValueError("Invalid external checkpoint")
        identifier(record["operation_id"])
        identifier(record["profile_id"])
        if record["operation_id"] != operation_id:
            raise ValueError("Invalid external checkpoint")
        for field in ("bundle_digest", "manifest_sha256", "critical_sha256", "payload_sha256"):
            _digest(record[field])
        captured, published = record["captured_at_ns"], record["published_at_ns"]
        if (type(captured) is not int or type(published) is not int or captured <= 0
                or published < captured or record["excluded"] != EXCLUDED
                or record["uncovered"] != UNCOVERED):
            raise ValueError("Invalid external checkpoint")
        sections = record["sections"]
        if (type(sections) is not dict or set(sections) != SECTIONS or any(
                type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None
                for value in sections.values())):
            raise ValueError("Invalid external checkpoint")
        return record

    def _scan(self):
        records, incomplete, damaged = [], [], []
        for folder in self._list_checkpoints():
            marker = folder / "checkpoint.json"
            if marker.is_symlink() or not marker.is_file():
                incomplete.append(folder.name)
                continue
            try:
                record = self._record(marker, folder.name)
                # Scope stays inside the sealed manifest. Each scope gets its
                # own retention buckets, including legacy v1/v2 checkpoints.
                manifest = _json(self._unseal_file(folder, record, "manifest", 65536))
                if (type(manifest) is not dict or digest(manifest) != record["bundle_digest"]
                        or manifest.get("operation_id") != folder.name
                        or manifest.get("profile_id") != record["profile_id"]
                        or manifest.get("captured_at_ns") != record["captured_at_ns"]
                        or type(manifest.get("scope")) is not str):
                    raise ValueError("Invalid external scope")
                size = manifest.get("payload_bytes")
                if type(size) is not int or not 0 < size <= MAX_BYTES:
                    raise ValueError("Invalid external payload size")
                parts = recovery_parts.summary(manifest)
                if parts:
                    recovery_parts.validate(parts, allow_empty=True)
                record["estimate"] = {"payload_bytes": size, "parts": parts}
                record["scope_digest"] = _scope(manifest)
                record["buckets"] = _buckets(record["captured_at_ns"])
            except (OSError, OverflowError, ValueError):
                damaged.append(folder.name)
            else:
                records.append(record)
        return records, incomplete, damaged

    def _covered(self, records, now):
        eligible = [item for item in records if item["captured_at_ns"] <= now
                    and now - item["captured_at_ns"] < MAX_AGE_NS]

        def newest(bucket, limit):
            groups = {}
            for item in eligible:
                group = groups.setdefault(item["scope_digest"], {})
                key = item["buckets"][bucket]
                current = group.get(key)
                if current is None or (item["captured_at_ns"], item["operation_id"]) > (
                        current["captured_at_ns"], current["operation_id"]):
                    group[key] = item
            return {item["operation_id"] for group in groups.values()
                    for item in sorted(group.values(), key=lambda r: r["captured_at_ns"], reverse=True)[:limit]}

        chosen = newest("hour", HOURLY) | newest("day", DAILY) | newest("week", WEEKLY)
        return [item for item in eligible if item["operation_id"] in chosen]

    def _now(self):
        now = self.clock()
        if type(now) is not int or now < 0:
            raise ValueError("Recovery clock is unusable")
        return now

    def _local_export(self, local):
        if local is None:
            return "not_supplied"
        if type(local) is not dict:
            raise ValueError("Local recovery status must be a mapping")
        value = local.get("local_export", local.get("state"))
        return value if value in {"not_configured", "local_staging_only"} else "unknown"

    @staticmethod
    def _unknown(operation_id):
        return {"state": "unknown", "operation_id": operation_id, "reason": "publication_unconfirmed",
                "dispatch_enabled": False, "backup_operational": False}

    @staticmethod
    def _result(record):
        return {"state": "complete", "operation_id": record["operation_id"],
                "bundle_digest": record["bundle_digest"], "captured_at_ns": record["captured_at_ns"],
                "published_at_ns": record["published_at_ns"], "dispatch_enabled": False,
                "backup_operational": False}
