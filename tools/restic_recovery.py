"""Opt-in restic custody for an independently authorized, verified REEF export.

Run outside the live host with a pre-existing local or mounted repository.
No initialization, credential provisioning, scheduling, pruning or activation.
"""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
from uuid import uuid4

from reef.core import ExternalBackup, RecoveryView


HOUR_NS = 3600 * 10**9
ID = re.compile("[0-9a-f]{64}")
AGE_LIMIT = 30 * 24 * HOUR_NS


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--repository", required=True, type=Path, help="Existing private directory")
    result.add_argument("--repository-id", required=True, help="Independently recorded full repository ID")
    result.add_argument("--digest", required=True, help="Independently trusted REEF manifest SHA-256")
    result.add_argument("--scratch", required=True, type=Path, help="Separate private scratch directory")
    actions = result.add_subparsers(dest="action", required=True)
    publish = actions.add_parser("publish", help="Store one authorized export and verify a full readback")
    publish.add_argument("--bundle", required=True, type=Path)
    restore = actions.add_parser("restore", help="Check all data, then stage one exact read-only checkpoint")
    restore.add_argument("--snapshot", required=True, help="Exact restic snapshot SHA-256 from independent inventory")
    restore.add_argument("--operation-id", required=True, help="Original 32-hex staging operation")
    restore.add_argument("--destination", required=True, type=Path)
    return result


def version(report):
    """The JSON check summary first shipped with restic 0.18.0."""
    value = report.get("version") if type(report) is dict and report.get("message_type") == "version" else None
    if (type(value) is not str or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", value)
            or tuple(map(int, value.split("."))) < (0, 18, 0)):
        raise ValueError("A release with JSON integrity reports is required")
    return value


def integrity(report):
    if (type(report) is not dict or report.get("message_type") != "summary"
            or type(report.get("num_errors")) is not int or report["num_errors"] != 0
            or report.get("broken_packs") or report.get("suggest_repair_index")):
        raise ValueError("Missing or failed repository integrity check")


def snapshot(rows, tag):
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or not isinstance(rows[0].get("tags"), list) or tag not in rows[0]["tags"]):
        raise ValueError("Missing or ambiguous snapshot")
    value = rows[0]["id"]
    if not ID.fullmatch(value):
        raise ValueError("An exact snapshot ID is required")
    return value


def _private(path, *, key=False):
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("Use a canonical path")
    mode = path.stat()
    allowed = stat.S_ISREG if key else stat.S_ISDIR
    if (not allowed(mode.st_mode) or mode.st_uid != os.geteuid() or mode.st_mode & 0o077
            or key and mode.st_nlink != 1):
        raise ValueError("Private custody required")


@contextmanager
def _exclusive(repository):
    import fcntl

    descriptor = os.open(repository, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def _verify(folder, digest, *, staged=False):
    facts = ExternalBackup.inspect_capture(folder, expected_digest=digest, staged=staged)
    if not 0 <= time.time_ns() - facts["captured_at_ns"] < AGE_LIMIT:
        raise ValueError("Outside the coverage window")
    return facts


def run(args):
    if os.name != "posix" or not ID.fullmatch(args.repository_id) or not ID.fullmatch(args.digest):
        raise ValueError("Unsupported host or inventory")
    key = Path(os.environ["RESTIC_PASSWORD_FILE"])
    _private(key, key=True)
    _private(args.repository)
    _private(args.scratch)
    source = args.bundle if args.action == "publish" else args.destination
    if args.action == "publish":
        _private(source)
    else:
        _private(source.parent)
        if (not ID.fullmatch(args.snapshot) or not re.fullmatch("[0-9a-f]{32}", args.operation_id)
                or source.resolve() != source):
            raise ValueError("Invalid retrieval request")
    locations = (key, args.repository, args.scratch, source)
    if len(set(locations)) != len(locations) or any(a in b.parents for a in locations for b in locations):
        raise ValueError("Separate repository, key, scratch and bundle paths")
    executable = shutil.which("restic")
    if not executable:
        raise ValueError("Missing restic")
    started = time.monotonic_ns()
    with _exclusive(args.repository), tempfile.TemporaryDirectory(dir=args.scratch) as raw:
        work = Path(raw)
        environment = {"PATH": os.defpath, "TMPDIR": raw, "RESTIC_PASSWORD_FILE": str(key), "GOMAXPROCS": "2"}

        def command(*argv, directory=work, files=b""):
            completed = subprocess.run(
                [executable, "--no-cache", "--json", "--quiet", "-r", "local:" + str(args.repository), *argv],
                cwd=directory, env=environment, input=files, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                check=True, timeout=4 * 3600)
            return json.loads(completed.stdout)

        release = version(command("version"))
        if command("cat", "config")["id"] != args.repository_id:
            raise ValueError("Wrong repository")
        reused = False
        if args.action == "publish":
            facts = _verify(source, args.digest)
            tag = "reef-" + facts["operation_id"]
            rows = command("snapshots", "--tag", tag)
            if rows == []:
                # Upload only a verified copy. Never recurse into a mutable
                # intake directory or include a local restoration receipt.
                sealed_input = work / "verified"
                RecoveryView.stage(source, sealed_input, uuid4().hex, expected_digest=args.digest)
                _verify(sealed_input, args.digest, staged=True)
                files = b"".join(p.name.encode("ascii") + b"\0" for p in sealed_input.iterdir()
                                 if p.name != "restore.json")
                sent = command("backup", "--host", "reef-custody", "--tag", tag, "--files-from-raw", "-",
                               directory=sealed_input, files=files)
                selected = snapshot(command("snapshots", "--tag", tag), tag)
                if sent["snapshot_id"] != selected:
                    raise ValueError("Unexpected snapshot")
            else:
                selected = snapshot(rows, tag)
                reused = True
        else:
            selected = args.snapshot
        # A repository integrity check does not replace a materialized readback.
        integrity(command("check", "--read-data"))
        recovered = work / "readback"
        recovered.mkdir(mode=0o700)
        restored = command("restore", selected, "--verify", "--target", str(recovered))
        if type(restored) is not dict or restored.get("message_type") != "summary":
            raise ValueError("Missing completed restore")
        facts = _verify(recovered, args.digest)
        if args.action == "restore":
            RecoveryView.stage(recovered, source, args.operation_id, expected_digest=args.digest)
        elapsed = time.monotonic_ns() - started
        verified = time.time_ns()
        age = verified - facts["captured_at_ns"]
        if not 0 <= age < AGE_LIMIT:
            raise ValueError("Outside the coverage window")
        return {**facts, "status": "known", "repository_id": args.repository_id, "snapshot_id": selected,
                "verified_at_ns": verified, "restic_version": release,
                "reused": reused, "integrity": "verified", "checkpoint_age_ns": age, "age_alert": age > HOUR_NS,
                "elapsed_ns": elapsed, "duration_alert": elapsed > 4 * HOUR_NS}


def report(args):
    try:
        status = run(args)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        status = {"status": "unknown", "reason": "repository_or_checkpoint_unverified"}
    return {**status, "dispatch_enabled": False, "backup_operational": False, "old_owner_fenced": False,
            "checkpoint_age_target": "not_claimed", "restore_target": "not_claimed"}


if __name__ == "__main__":
    os.umask(0o077)
    result = report(parser().parse_args())
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["status"] == "known" else 1)
