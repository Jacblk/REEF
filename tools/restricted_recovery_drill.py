"""Exercise restricted reads after losing a temporary synthetic Core host."""

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from reef.core import Core, ExternalBackup, RecoveryControls, RecoveryView
from reef.habitats import QemuManager


HOUR_NS = 3600 * 10**9
BODY = "Selected synthetic memory"
PRINCIPAL = "drill-operator"


class _Failure(Exception):
    """Only fixed diagnostic codes from this tool may reach the report."""


def _require(condition, code):
    if not condition:
        raise _Failure(code)


def _known(reply):
    _require(reply["status"] == "known", "expected_known_result")
    return reply["result"]


def _denied(checks, name, reply, reason="current_recovery_authority_required"):
    _require(reply["status"] == "rejected" and reply["reason"] == reason
             and reply["result"] is None, name)
    checks[name] = reason


@contextmanager
def _phase(report, name):
    started = time.monotonic_ns()
    try:
        yield
    except Exception:
        report["failed_phase"] = name
        raise
    finally:
        report["phase_elapsed_ns"][name] = time.monotonic_ns() - started


def _write(path, payload):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(payload)


def _copy_fixture(source, destination):
    """Duplicate only our small synthetic trees, privately from creation."""
    destination.mkdir(mode=0o700)
    for path in source.iterdir():
        _require(not path.is_symlink(), "redirected_fixture")
        if path.is_dir():
            _copy_fixture(path, destination / path.name)
        else:
            _write(destination / path.name, path.read_bytes())
    return destination


def _inventory(view):
    return {path.name: hashlib.sha256(path.read_bytes()).digest() for path in view.iterdir()}


def _seal(payload):
    # A reversible fixture with no key or confidentiality.
    return b"fixture:" + payload[::-1]


def _unseal(payload):
    if not payload.startswith(b"fixture:"):
        raise ValueError("Invalid fixture")
    return payload[len(b"fixture:"):][::-1]


def _offline_core(path):
    def habitats(root, **options):
        options["qemu_binary"] = str(path.parent / "no-qemu")
        return QemuManager(root, driver=object(), **options)

    return Core(path, principal=PRINCIPAL, host_boot=str(uuid4()), habitat_factory=habitats,
                model_access_factory=lambda *args, **kwargs: object())


def _member(core, name):
    result = core.execute("members", "create", {
        "name": name, "initial_note": "Fixture private note",
        "storage_bytes": 1048576}, uuid4().hex)
    return _known(result)["member"]["member_id"]


def _save(core, member, operation, head):
    return _known(core.memory_maintenance(member).execute("memories", {
        "version": 1, "operation_id": operation, "action": "commit",
        # The later write must leave the original member's starting rules alone.
        "arguments": {"expected_head": head, "adopt": True, "initial": "none" if head else "required",
                      "record": {"record_id": uuid4().hex, "kind": "experience",
                                 "body": BODY, "source": None}}}))["record"]


@dataclass(frozen=True)
class _Evidence:
    profile: str
    member: str
    other: str
    reference: dict
    original: str
    later: str
    effect: str
    checkpoint: str
    digest: str
    captured_at_ns: int
    acknowledged: int


def _capture(host, root, report):
    with _phase(report, "prepare"):
        # Provisioning pins a sparse placeholder. No guest is allocated.
        image = host / "fixture.raw"
        _write(image, bytes(510) + b"\x55\xaa")
        with image.open("r+b") as stream:
            stream.truncate(32 * 1048576)
        Core.provision(host / "core", image=image, disk_mb=32, max_members=2, principal=PRINCIPAL)
        core = _offline_core(host / "core")
        profile = core.profile["profile_id"]
        member, other = _member(core, "Drill member"), _member(core, "Other")
        original, later, effect = uuid4().hex, uuid4().hex, uuid4().hex
        reference = _save(core, member, original, 0)
        controls = RecoveryControls(root / "controls", root / "witness")
        _known(controls.establish(profile, uuid4().hex))
        _known(controls.advance(profile, uuid4().hex))
        _known(controls.grant(profile, member, "identity", uuid4().hex))
        for operation in (original, later):
            _known(controls.grant(profile, member, "original_operation", uuid4().hex,
                                  reference={"operation_id": operation}))
        grant = _known(controls.grant(profile, member, "memory", uuid4().hex, reference=reference))

    with _phase(report, "export"):
        bundle, checkpoint = host / "bundle", uuid4().hex
        receipt = _known(core.export_recovery(bundle, checkpoint, members=[member],
                                             authorize=lambda candidate: candidate == member))
        _require(receipt["state"] == "complete", "incomplete_export")
        digest = receipt["bundle_digest"]
        for path in bundle.iterdir():
            data = path.read_bytes()
            _require(BODY.encode() not in data and b"Fixture private note" not in data, "unexpected_plaintext")
        RecoveryView.stage(bundle, host / "view", uuid4().hex, expected_digest=digest)
        live = RecoveryView(host / "view", controls=controls, acknowledged=grant["sequence"],
                            memory_keys=core.memory_keys)
        record = _known(live.memory(member, reference))
        _require(record["body"] == BODY, "wrong_revision")
        report["checks"]["protected_memory_before_loss"] = "known"

    with _phase(report, "publish"):
        repository = root / "repository"
        repository.mkdir(mode=0o700)
        backup = ExternalBackup(repository, core.root, seal=_seal, unseal=_unseal)
        published = backup.publish(bundle, checkpoint, expected_digest=digest)
        local = core.recovery_status()
        status = backup.status(local=local)
        _require(published["state"] == "complete" and published["backup_operational"] is False
                 and local["backup_operational"] is False and local["external_coverage"] == "not_attached"
                 and status["external_coverage"] == "verified"
                 and status["repository_durability"] == "local_directory_only"
                 and status["backup_operational"] is False, "local_publication_failed")
        report["repository_durability"] = status["repository_durability"]

    with _phase(report, "retain_evidence"):
        # The second write really happened, but its answer will not travel to recovery.
        _copy_fixture(controls.root, root / "old-controls")
        _copy_fixture(controls.witness, root / "old-witness")
        _save(core, member, later, 1)
        occupied = _known(controls.occupy(profile, member, effect, later))
        evidence = _Evidence(profile=profile, member=member, other=other, reference=reference,
                             original=original, later=later, effect=effect, checkpoint=checkpoint,
                             digest=digest, captured_at_ns=receipt["captured_at_ns"],
                             acknowledged=occupied["sequence"])
        _write(root / "independent.json", json.dumps(asdict(evidence)).encode("ascii"))


def _restore(root, report):
    checks = report["checks"]
    started = time.monotonic_ns()
    with _phase(report, "verify_repository"):
        point = _Evidence(**json.loads((root / "independent.json").read_bytes()))
        recovery = root / "recovery"
        recovery.mkdir(mode=0o700)
        # The adapter needs a private profile directory for separation checks.
        empty = recovery / "empty"
        empty.mkdir(mode=0o700)
        backup = ExternalBackup(root / "repository", empty, seal=_seal, unseal=_unseal)
        verified = backup.verify(point.checkpoint, expected_digest=point.digest)
        _require(verified["bundle_digest"] == point.digest
                 and verified["captured_at_ns"] == point.captured_at_ns, "receipt_mismatch")
        checks["independent_digest"] = "verified"

    with _phase(report, "retrieve_bundle"):
        # verify() discards its scratch copy. Only materialize our own verified fixture.
        bundle = recovery / "bundle"
        bundle.mkdir(mode=0o700)
        stored = backup.repository / "checkpoints" / point.checkpoint
        for path in stored.glob("*.sealed"):
            _write(bundle / path.with_suffix(".json").name, _unseal(path.read_bytes()))

    with _phase(report, "verify_controls"):
        controls = RecoveryControls(root / "controls", root / "witness")
        current = controls.status()
        _require(controls.agrees(point.acknowledged) and current["profile_id"] == point.profile
                 and not current["revoked"] and not current["terminated"], "current_controls_unavailable")
        checks["current_controls_and_witness"] = "verified"
        report["acknowledged_sequence"] = point.acknowledged

    with _phase(report, "stage"):
        target = recovery / "view"
        RecoveryView.stage(bundle, target, uuid4().hex, expected_digest=point.digest)
        inventory = _inventory(target)
        view = RecoveryView(target, controls=controls, acknowledged=point.acknowledged)
        status = view.status()
        _require(status["state"] == "restricted" and status["profile_id"] == point.profile
                 and status["bundle_digest"] == point.digest and status["old_owner_fenced"] is False
                 and status["dispatch_enabled"] is False and status["backup_operational"] is False,
                 "unsafe_view")
        report["uncovered"] = status["uncovered"]
        report["excluded"] = [*status["excluded"], "member_files", "private_initial_notes", "host_revision_keys"]

    with _phase(report, "read"):
        identity = _known(view.member(point.member))
        _require(identity["member_id"] == point.member and identity["definition"]["name"] == "Drill member",
                 "wrong_identity")
        checks["authorized_identity"] = "known"
        result = _known(view.lookup(point.member, point.original))
        _require(result["dispatch_enabled"] is False and any(
            row["section"] == "memories" and row["evidence"]["operation_id"] == point.original
            for row in result["checkpoint_evidence"]), "wrong_original_receipt")
        checks["original_receipt"] = "known"
        _denied(checks, "protected_memory_after_loss", view.memory(point.member, point.reference),
                "live_memory_key_required")
        report["covered"] = {"member_identity": "read_only", "original_receipt": "read_only",
                             "selected_memory": "ciphertext_only"}
        read_at = time.time_ns()
        age = read_at - point.captured_at_ns
        _require(0 <= age < 30 * 24 * HOUR_NS, "invalid_checkpoint_age")
    elapsed = time.monotonic_ns() - started
    report.update(captured_at_ns=point.captured_at_ns, read_at_ns=read_at,
                  checkpoint_age_ns=age, checkpoint_older_than_one_hour=age > HOUR_NS,
                  restore_elapsed_ns=elapsed, drill_over_four_hours=elapsed > 4 * HOUR_NS)

    with _phase(report, "isolated_drill"):
        scratch = recovery / "scratch"
        scratch.mkdir(mode=0o700)
        isolated = RecoveryView.drill([(bundle, point.digest)], scratch=scratch, controls=controls,
                                      acknowledged=point.acknowledged, member_id=point.member)
        _require(isolated["state"] == "incomplete" and isolated["old_instance_isolation"] == "unverified"
                 and isolated["recovery_readiness"] == "not_established"
                 and isolated["backup_operational"] is False and isolated["dispatch_enabled"] is False
                 and isolated["checkpoint_age_target"] == isolated["restore_target"] == "not_claimed"
                 and not any(scratch.iterdir()), "unexpected_isolation_claim")
        report["isolated_drill_state"] = isolated["state"]
        report["disk_coverage"] = isolated["disk_coverage"]

    with _phase(report, "execution_checks"):
        _check_execution(point, view, controls, checks)
    with _phase(report, "authority_checks"):
        _check_authority(point, view, controls, checks)
        _require(_inventory(target) == inventory, "archive_changed_during_reads")
        checks["archive_unchanged"] = "verified"
    with _phase(report, "integrity_checks"):
        _check_integrity(point, backup, bundle, view, checks)


@contextmanager
def _refused(checks, name):
    try:
        yield
    except ValueError:
        checks[name] = "refused"
    else:
        raise _Failure(name)


def _check_integrity(point, backup, bundle, view, checks):
    def unavailable(payload):
        raise PermissionError("Fixture key unavailable")

    locked = ExternalBackup(backup.repository, backup.profile, seal=_seal, unseal=unavailable)
    with _refused(checks, "unseal_unavailable"):
        locked.verify(point.checkpoint, expected_digest=point.digest)
    with _refused(checks, "wrong_digest"):
        backup.verify(point.checkpoint, expected_digest="0" * 64)
    recovery = bundle.parent
    with _refused(checks, "missing_digest"):
        RecoveryView.stage(bundle, recovery / "no-digest", uuid4().hex, expected_digest=None)

    repository = _copy_fixture(backup.repository, recovery / "damaged")
    damaged = ExternalBackup(repository, backup.profile, seal=_seal, unseal=_unseal)
    with (repository / "checkpoints" / point.checkpoint / "critical.sealed").open("ab") as stream:
        stream.write(b"!")
    with _refused(checks, "corrupt_sealed"):
        damaged.verify(point.checkpoint, expected_digest=point.digest)

    for case, name in (("corrupt_manifest", "manifest.json"), ("corrupt_payload", "critical.json"),
                       ("corrupt_part", "part-00000000.json")):
        copy = _copy_fixture(bundle, recovery / case)
        file = copy / name
        if name == "manifest.json":
            # Keep a well-formed manifest with internally consistent payload hashes.
            manifest = json.loads(file.read_bytes())
            manifest["request_hash"] = "0" * 64
            file.write_text(json.dumps(manifest), encoding="ascii")
        else:
            with file.open("ab") as stream:
                stream.write(b" ")
        destination = recovery / (case + "-view")
        with _refused(checks, case):
            RecoveryView.stage(copy, destination, uuid4().hex, expected_digest=point.digest)
        _require(not (destination / "restore.json").exists(), "published_corrupt_view")

    with (view.root / "part-00000000.json").open("ab") as stream:
        stream.write(b" ")
    with _refused(checks, "changed_after_open"):
        view.member(point.member)


def _check_execution(point, view, controls, checks):
    # An absent answer is still unknown after reopening. Keep the original effect occupied.
    for archive in (view, RecoveryView(view.root, controls=controls, acknowledged=point.acknowledged)):
        result = archive.lookup(point.member, point.later)
        _require(result["status"] == "unknown" and result["result"] is None
                 and result["reason"] == "not_in_checkpoint_not_proof_of_nonexecution",
                 "unknown_operation")
        checks["unknown_operation"] = result["reason"]
    conflict = controls.occupy(point.profile, point.member, point.effect, uuid4().hex)
    _denied(checks, "replacement_occupation", conflict, "effect_attribution_conflict")
    original = _known(controls.occupation(point.effect))
    _require(original == {"state": "occupied", "profile_id": point.profile,
                          "member_id": point.member, "operation_id": point.later}
             and controls.agrees(point.acknowledged), "lost_occupation")
    checks["original_occupation"] = original["state"]
    generation = controls.status()["generation"]
    for name, candidate in (("previous_generation", generation - 1), ("current_generation", generation)):
        decision = controls.execution(point.profile, candidate)
        _require(decision["status"] == "rejected" and decision["reason"] == "old_owner_not_fenced"
                 and decision["result"]["dispatch_enabled"] is False, name)
        checks[name] = decision["reason"]
    _require(not any(hasattr(view, name) for name in ("activate", "execute", "dispatch", "resume", "start"))
             and not (view.root / "core.json").exists(), "executable_archive")
    probe = _copy_fixture(view.root, view.root.parent / "core-probe")
    try:
        _offline_core(probe)
    except (FileNotFoundError, ValueError, PermissionError):
        checks["open_as_core"] = "refused"
    else:
        raise _Failure("open_as_core")


def _check_authority(point, view, controls, checks):
    member = point.member
    denied = RecoveryView(view.root)
    _denied(checks, "no_authority", denied.member(member))
    _denied(checks, "no_authority", denied.memory(member, point.reference))
    _denied(checks, "no_authority", denied.lookup(member, point.original))
    _denied(checks, "outside_member", view.member(point.other))
    _denied(checks, "outside_operation", view.lookup(member, point.checkpoint))
    embedded = _copy_fixture(view.root, view.root.parent / "embedded")
    inside = RecoveryControls(_copy_fixture(controls.root, embedded / "controls"),
                              _copy_fixture(controls.witness, embedded / "witness"))
    _require(inside.agrees(point.acknowledged), "invalid_embedded_fixture")
    with _refused(checks, "embedded_authority"):
        RecoveryView(embedded, controls=inside, acknowledged=point.acknowledged)

    def opened(ledger, sequence=point.acknowledged, **options):
        return RecoveryView(view.root, controls=ledger, acknowledged=sequence, **options)

    _denied(checks, "stale_acknowledgement", opened(controls, point.acknowledged - 1).member(member))
    deadline = point.captured_at_ns + HOUR_NS // 2
    now = deadline - 1
    limited = opened(controls, clock=lambda: now, authorize=lambda *_: now < deadline)
    _known(limited.member(member))
    now = deadline
    _denied(checks, "earlier_deadline", limited.member(member))
    _known(opened(controls, clock=lambda: point.captured_at_ns + HOUR_NS + 1).member(member))
    checks["past_one_hour"] = "known"
    for case, offset in (("expired", 30 * 24 * HOUR_NS), ("clock_rollback", -1)):
        expired = opened(controls, clock=lambda: point.captured_at_ns + offset)
        _denied(checks, case, expired.member(member))

    root = controls.root.parent
    old = RecoveryControls(root / "old-controls", root / "old-witness")
    _require(old.agrees(point.acknowledged - 1) and not old.agrees(point.acknowledged),
             "invalid_rollback_fixture")
    _denied(checks, "rolled_back_pair", opened(old).member(member))
    mismatch = RecoveryControls(controls.root, old.witness)
    _denied(checks, "rolled_back_witness", opened(mismatch).member(member))
    for case in ("missing_record", "missing_witness", "revoked", "terminated", "withdrawn"):
        records = _copy_fixture(controls.root, root / (case + "-controls"))
        witness = _copy_fixture(controls.witness, root / (case + "-witness"))
        ledger = RecoveryControls(records, witness)
        before = opened(ledger)
        _known(before.member(member))
        sequence = point.acknowledged
        if case == "missing_record":
            next((records / "records").iterdir()).unlink()
        elif case == "missing_witness":
            (witness / "acknowledgement.json").unlink()
        elif case == "withdrawn":
            sequence = _known(ledger.withdraw(point.profile, member, "original_operation", uuid4().hex,
                                              reference={"operation_id": point.original}))["sequence"]
        else:
            close = ledger.revoke if case == "revoked" else ledger.terminate
            sequence = _known(close(point.profile, uuid4().hex))["sequence"]
        after = opened(RecoveryControls(records, witness), sequence)
        for archive in (before, after):
            _denied(checks, case, archive.lookup(member, point.original))
        if case == "withdrawn":
            _known(after.member(member))
        else:
            _denied(checks, case, after.member(member))


def run_drill():
    """Use fresh disposable directories and return only non-private observations."""
    started = time.monotonic_ns()
    report = {"format": "reef-synthetic-restricted-recovery-v1", "offline_result": "fail",
              "backup_operational": False, "dispatch_enabled": False, "recovery_readiness": "not_established",
              "old_instance_isolation": "unverified", "checkpoint_age_target": "not_claimed",
              "restore_target": "not_claimed", "phase_elapsed_ns": {}, "checks": {}}
    try:
        with tempfile.TemporaryDirectory(prefix="reef-synthetic-") as folder:
            root = Path(folder).resolve()
            with tempfile.TemporaryDirectory(dir=root, prefix="source-") as source:
                _capture(Path(source), root, report)
            _require(not Path(source).exists(), "source_still_present")
            report["checks"]["source_directory"] = "removed"
            _restore(root, report)
    except _Failure as error:
        report["failure_reason"] = str(error)
    except Exception as error:
        # Product and OS exception messages may contain private data or paths.
        report["failure_reason"] = type(error).__name__
    else:
        report["offline_result"] = "pass"
    report["total_elapsed_ns"] = time.monotonic_ns() - started
    return report


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    report = run_drill()
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0 if report["offline_result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
