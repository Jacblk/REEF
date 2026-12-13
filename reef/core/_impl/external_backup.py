"""Publish a verified bundle into a separate repository directory.

The caller supplies seal and unseal. Nothing in this module generates, stores
or transmits a key, and it never invokes restic or another network repository.
Sealed files on this host are not an encrypted repository outside the VM, key
custody, an old-owner fence, or independently verified recovery readiness.
Old checkpoints are retained. Deleting one belongs to explicit copy disposal,
which also leaves a marker so this publisher cannot recreate that operation.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

from reef._foundation import canonical, safe_directory
from .accounts import identifier
from . import recovery_parts
from .recovery import EXCLUDED, MAX_BYTES, SECTIONS, UNCOVERED, verify_bundle


FORMAT = "reef-external-checkpoint-v1"
PARTITIONED = "reef-external-checkpoint-v2"
REPOSITORY_FORMAT = "reef-external-backup-v1"
DISPOSAL_FORMAT = "reef-copy-disposal-v1"
MAX_CHECKPOINTS = 1024
MAX_DISPOSALS = 4096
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


def _private(path, *, directory=False):
    value = path.lstat()
    if (not (stat.S_ISDIR(value.st_mode) if directory else stat.S_ISREG(value.st_mode))
            or not directory and value.st_nlink != 1
            or os.name == "posix" and (value.st_uid != os.geteuid() or value.st_mode & 0o077)):
        raise PermissionError("External recovery material must be private and unredirected")
    if path.resolve() != path:
        raise PermissionError("Redirected external recovery material")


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


def _read(path, limit):
    safe_directory(path.parent)
    _private(path)
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise ValueError("External recovery material exceeds its finite budget")
    return value


def _json(value):
    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate external recovery field")
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid number")))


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

    MAX_CHECKPOINTS = MAX_CHECKPOINTS

    def __init__(self, repository, profile, *, seal, unseal, clock=None):
        if clock is None:
            from time import time_ns
            clock = time_ns
        if not callable(seal) or not callable(unseal) or not callable(clock):
            raise ValueError("An external seal and clock are required")
        self.repository = safe_directory(repository)
        self.profile = safe_directory(profile)
        _private(self.repository, directory=True)
        _private(self.profile, directory=True)
        self._separate()
        self.seal, self.unseal, self.clock = seal, unseal, clock
        self._expect_repository_shape()

    def publish(self, bundle, operation_id, *, expected_digest):
        identifier(operation_id)
        if self._disposal_marker(operation_id) is not None:
            raise ValueError("Custody of this checkpoint has ended")
        expected_digest = _digest(expected_digest)
        bundle = safe_directory(bundle)
        _private(bundle, directory=True)
        self._separate(bundle)
        manifest, payload, actual = verify_bundle(bundle, expected_digest=expected_digest, visit_chat=_check_projection)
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
            existing = self._list_checkpoints()
            if len(existing) >= self.MAX_CHECKPOINTS:
                raise ValueError("External checkpoint budget exceeded")
            chat = manifest.get("chat_parts", {})
            extra = chat.get("bytes", 0) + chat.get("count", 0) * SEAL_OVERHEAD
            if shutil.disk_usage(checkpoints).free < len(manifest_sealed) + len(critical_sealed) + extra + 8 * 1024 ** 2:
                raise ValueError("Insufficient external publication capacity")
            folder.mkdir(mode=0o700)
            _write(folder / "manifest.sealed", manifest_sealed)
            _write(folder / "critical.sealed", critical_sealed)
            if chat:
                inventory = recovery_parts.Inventory()
                for index in range(chat["count"]):
                    source = bundle / recovery_parts.name(index)
                    part = self._protect(_read(source, recovery_parts.MAX_PART_BYTES))
                    _write(folder / recovery_parts.name(index, sealed=True), part)
                    inventory.add(part)
                record.update(format=PARTITIONED, sealed_parts=inventory.summary())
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
        return self._result(record)

    def verify(self, operation_id, *, expected_digest):
        manifest, _payload, observed, record = self._open(operation_id, expected_digest)
        return {"operation_id": manifest["operation_id"], "bundle_digest": observed,
                "captured_at_ns": record["captured_at_ns"], "excluded": list(record["excluded"]),
                "sections": dict(record["sections"])}

    def _open(self, operation_id, expected_digest):
        identifier(operation_id)
        expected_digest = _digest(expected_digest)
        folder = self.repository / "checkpoints" / operation_id
        marker = folder / "checkpoint.json"
        if folder.is_symlink() or not folder.is_dir() or marker.is_symlink() or not marker.is_file():
            raise ValueError("External publication is incomplete")
        record = self._record(marker, operation_id)
        if record["bundle_digest"] != expected_digest:
            raise ValueError("External checkpoint differs from the trusted digest")
        return self._dependencies(folder, record, expected_digest, published=True)

    def _dependencies(self, folder, record, expected_digest, *, published=False):
        operation_id = record["operation_id"]
        opened = {}
        for name, field, limit in (("manifest.sealed", "manifest_sha256", 65536 + SEAL_OVERHEAD),
                                   ("critical.sealed", "critical_sha256", MAX_BYTES + SEAL_OVERHEAD)):
            path = folder / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("External checkpoint is missing a sealed dependency")
            sealed = _read(path, limit)
            if hashlib.sha256(sealed).hexdigest() != record[field]:
                raise ValueError("External checkpoint is corrupt")
            try:
                plain = self.unseal(sealed)
            except Exception as error:
                raise ValueError("External checkpoint is corrupt") from error
            if type(plain) is not bytes or len(plain) > (65536 if name.startswith("manifest") else MAX_BYTES):
                raise ValueError("External checkpoint is corrupt")
            opened[name] = plain
        fixed = {"manifest.sealed", "critical.sealed"}
        if published:
            fixed.add("checkpoint.json")
        count = record.get("sealed_parts", {}).get("count", 0)
        recovery_parts.check_members(folder, fixed, count, sealed=True)
        inventory = recovery_parts.Inventory()

        def read_chat(index):
            if index >= count:
                raise ValueError("Missing sealed conversation part")
            sealed = _read(folder / recovery_parts.name(index, sealed=True),
                           recovery_parts.MAX_PART_BYTES + SEAL_OVERHEAD)
            inventory.add(sealed)
            try:
                return self.unseal(sealed)
            except Exception as error:
                raise ValueError("Unreadable sealed conversation part") from error

        with tempfile.TemporaryDirectory(prefix=".reef-external-", dir=self.repository.parent) as temporary:
            root = Path(temporary)
            _write(root / "manifest.json", opened["manifest.sealed"])
            _write(root / "critical.json", opened["critical.sealed"])
            manifest, payload, observed = verify_bundle(root, expected_digest=expected_digest,
                                                       visit_chat=_check_projection, read_chat=read_chat)
        if count and inventory.summary() != record["sealed_parts"]:
            raise ValueError("External conversation dependency digest differs")
        if (observed != record["bundle_digest"] or manifest["sections"] != record["sections"]
                or manifest["profile_id"] != record["profile_id"]
                or manifest["captured_at_ns"] != record["captured_at_ns"]
                or manifest["payload_sha256"] != record["payload_sha256"]
                or manifest["operation_id"] != operation_id or _forbidden(payload)):
            raise ValueError("Recovery dependency digest differs")
        return manifest, payload, observed, record

    def status(self, local=None):
        report = {"local_export": self._local_export(local), "external_coverage": "damaged",
                  "recovery_readiness": "not_established", "backup_operational": False,
                  "dispatch_enabled": False, "external_checkpoint_age_ns": None,
                  "checkpoint_age_target": "not_claimed", "restore_target": "not_claimed",
                  "repository_durability": "local_directory_only", "covered_operation_id": None,
                  "covered_operation_ids": [], "covered_checkpoints": 0,
                  "retained_outside_coverage": 0, "incomplete_checkpoints": 0,
                  "deletes_retained_copies": False, "disposed_checkpoints": 0,
                  "uncovered": list(UNCOVERED)}
        try:
            report["disposed_checkpoints"] = len(self._disposal_entries())
            now = self._now()
            records, incomplete, damaged = self._scan()
            report["incomplete_checkpoints"] = incomplete
            if any(item["captured_at_ns"] > now for item in records):
                report["external_coverage"] = "unavailable"
                return report
            covered = self._covered(records, now)
            if covered:
                newest = max(covered, key=lambda item: (item["captured_at_ns"], item["operation_id"]))
                try:
                    for item in covered:
                        self.verify(item["operation_id"], expected_digest=item["bundle_digest"])
                except (OSError, ValueError):
                    report["external_coverage"] = "damaged"
                    return report
                report.update(external_coverage="verified",
                              external_checkpoint_age_ns=now - newest["captured_at_ns"],
                              covered_operation_id=newest["operation_id"],
                              covered_operation_ids=sorted(item["operation_id"] for item in covered),
                              covered_checkpoints=len(covered),
                              retained_outside_coverage=len(records) - len(covered))
                return report
            report["retained_outside_coverage"] = len(records)
            if incomplete:
                report["external_coverage"] = "incomplete"
            elif damaged:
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
        if not names <= {"repository.json", "checkpoints", "disposals"}:
            raise ValueError("External repository contains unexpected material")
        if "repository.json" in names:
            self._ensure_marker()
        if "checkpoints" in names:
            self._list_checkpoints()
        if "disposals" in names:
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
        if len(entries) > self.MAX_CHECKPOINTS:
            raise ValueError("External checkpoint budget exceeded")
        for path in entries:
            if path.is_symlink() or not path.is_dir() or re.fullmatch(r"[0-9a-f]{32}", path.name) is None:
                raise ValueError("Unexpected external checkpoint entry")
            _private(path, directory=True)
        return entries

    def _record_reclamation(self, operation_id, *, profile_id, bundle_digest, captured_at_ns,
                            bytes_reclaimed):
        """Remember one checkpoint whose payload an authorized disposal removed.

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
        root = self.repository / "disposals"
        root.mkdir(mode=0o700, exist_ok=True)
        safe_directory(root)
        _private(root, directory=True)
        path = root / (operation_id + ".json")
        if path.exists() or path.is_symlink():
            existing = self._disposal_record(path)
            if existing != record:
                raise ValueError("Copy disposal marker conflicts")
            return existing
        _write(path, (canonical(record) + "\n").encode("ascii"))
        _sync(root)
        return record

    def _disposal_marker(self, operation_id):
        root = self.repository / "disposals"
        if not root.exists():
            return None
        if root.is_symlink() or not root.is_dir():
            raise ValueError("External repository contains unexpected material")
        path = root / (operation_id + ".json")
        if not path.exists():
            return None
        return self._disposal_record(path)

    def _disposal_entries(self):
        root = self.repository / "disposals"
        if not root.exists():
            return []
        if root.is_symlink() or not root.is_dir():
            raise ValueError("External repository contains unexpected material")
        safe_directory(root)
        _private(root, directory=True)
        entries = list(root.iterdir())
        if len(entries) > MAX_DISPOSALS:
            raise ValueError("Copy disposal budget exceeded")
        records = []
        for path in entries:
            if (path.is_symlink() or not path.is_file()
                    or re.fullmatch(r"[0-9a-f]{32}\.json", path.name) is None):
                raise ValueError("Unexpected copy disposal entry")
            records.append(self._disposal_record(path))
        return records

    def _disposal_record(self, path):
        record = _json(_read(path, 4096))
        fields = {"format", "operation_id", "profile_id", "bundle_digest",
                  "captured_at_ns", "bytes_reclaimed"}
        if (type(record) is not dict or set(record) != fields or record["format"] != DISPOSAL_FORMAT
                or type(record["captured_at_ns"]) is not int or record["captured_at_ns"] <= 0
                or type(record["bytes_reclaimed"]) is not int or record["bytes_reclaimed"] < 1
                or path.name != record["operation_id"] + ".json"):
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
        if type(record) is dict and record.get("format") == PARTITIONED:
            if set(record) != FIELDS | {"sealed_parts"}:
                raise ValueError("Missing sealed conversation inventory")
            recovery_parts.validate(record["sealed_parts"], overhead=SEAL_OVERHEAD)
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
        records, incomplete, damaged = [], 0, 0
        for folder in self._list_checkpoints():
            marker = folder / "checkpoint.json"
            if marker.is_symlink() or not marker.is_file():
                incomplete += 1
                continue
            try:
                record = self._record(marker, folder.name)
                record["buckets"] = _buckets(record["captured_at_ns"])
            except (OSError, OverflowError, ValueError):
                damaged += 1
            else:
                records.append(record)
        return records, incomplete, damaged

    def _covered(self, records, now):
        eligible = [item for item in records if item["captured_at_ns"] <= now
                    and now - item["captured_at_ns"] < MAX_AGE_NS]

        def newest(bucket, limit):
            groups = {}
            for item in eligible:
                key = item["buckets"][bucket]
                current = groups.get(key)
                if current is None or (item["captured_at_ns"], item["operation_id"]) > (
                        current["captured_at_ns"], current["operation_id"]):
                    groups[key] = item
            ranked = sorted(groups, key=lambda key: groups[key]["captured_at_ns"], reverse=True)
            return {groups[key]["operation_id"] for key in ranked[:limit]}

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
