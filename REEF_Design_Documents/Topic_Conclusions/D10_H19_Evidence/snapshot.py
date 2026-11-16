"""Guest-side H19 snapshot operations and independent observations of the H18 writer."""

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

H18 = Path(__file__).resolve().parent.parent / "D10_H18_Evidence"
sys.path.insert(0, str(H18))
from proof_service import Service, fingerprints, fixture


class WriterService(Service):
    def accept(self, actor="standing", tick=8):
        # H16's debugger calls this entry point and pauses the same H15 frame
        # before COMMIT. H15's scheduling callback pauses it again after COMMIT.
        return self.accept_interrupted("postcommit", self.postcommit_observer, actor, tick)


def accept_at_both_barriers(service, barrier):
    if not isinstance(service, WriterService):
        raise TypeError("Both scheduled observations require a WriterService")
    service.postcommit_observer = barrier
    return service.accept_after_recheck(barrier, actor="standing", tick=8)


def observe_history(root, branch):
    """Read the real decision and verify its signature outside the writer's transaction."""
    service = Service(root, branch)
    with closing(fixture.connect(service.db, readonly=True)) as conn:
        conn.execute("BEGIN")
        offer = conn.execute("SELECT state,terms FROM offers WHERE id='I1'").fetchone()
        commitment = conn.execute("SELECT ref FROM commitments WHERE id='I1'").fetchone()
        receipt_row = conn.execute("SELECT receipt FROM decisions WHERE id='I1'").fetchone()
        receipt = json.loads(receipt_row[0]) if receipt_row else None
        verified = False
        receipt_sha = None
        if receipt is not None:
            issuer = conn.execute("SELECT key_hex FROM issuer").fetchone()
            verified = fixture.offline_verify(bytes.fromhex(issuer[0]), receipt, "I1", offer["terms"])
            receipt_sha = hashlib.sha256(fixture.encode(receipt)).hexdigest()
        digest, visibility = fingerprints(conn)
        proof, _ = service._evidence(conn)
        counts = (conn.execute("SELECT count(*) FROM commitments").fetchone()[0],
                  conn.execute("SELECT count(*) FROM decisions").fetchone()[0])
    with closing(fixture.connect(service.journal, readonly=True)) as journal:
        attempt = journal.execute("SELECT branch,op,receipt_sha,target,target_visibility FROM attempt WHERE slot=1").fetchone()
    if attempt is None or (attempt["branch"], attempt["op"]) != (branch,"accept-I1"):
        raise RuntimeError("No matching original attempt")
    return {
        "domain_id": branch, "offer_state": offer["state"],
        "commitment_count": counts[0], "receipt_count": counts[1],
        "commitment": commitment[0] if commitment else None,
        "verified_receipt": {"present": receipt is not None, "verified": verified, "sha256": receipt_sha,
                             "binding": {k:v for k,v in receipt.items() if k != "signature"} if receipt else None},
        "domain_digest": digest, "proof": proof, "journal": service.journal_info(),
        "journal_target_digest_matches": (digest,visibility) == (attempt["target"],attempt["target_visibility"]),
        "journal_receipt_hash_matches": receipt_sha is not None and receipt_sha == attempt["receipt_sha"],
    }


def files(root, branch):
    s = Service(root, branch)
    return {"domain": s.db, "checkpoint": s.checkpoint, "attempt": s.journal, "manifest": s.proof_path}


def read_db(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)


def logical_hash(conn):
    """Include schema, row IDs and all field values; export only the resulting digest."""
    schema = conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name").fetchall()
    digest = hashlib.sha256(fixture.encode(schema))
    for kind, name, _, _ in schema:
        if kind == "table":
            table = '"' + name.replace('"', '""') + '"'
            rows = conn.execute("SELECT rowid,* FROM "+table+" ORDER BY rowid").fetchall()
            digest.update(fixture.encode([name, rows]))
    return digest.hexdigest()


def inspection(root, branch):
    paths = files(root,branch)
    checks, hashes = {}, {}
    for name in ("domain","checkpoint","attempt"):
        with closing(read_db(paths[name])) as conn:
            conn.execute("BEGIN")
            result = conn.execute("PRAGMA integrity_check").fetchall()
            if result != [("ok",)]:
                raise RuntimeError("Integrity check failed for "+name)
            checks[name] = "ok"
            hashes[name] = logical_hash(conn)
            if name == "attempt":
                attempt = conn.execute("SELECT branch,op,claim,rollback_completed,resolved FROM attempt WHERE slot=1").fetchone()
                if not attempt or attempt[:2] != (branch,"accept-I1") or not attempt[2] or attempt[3:] != (0,None):
                    raise RuntimeError("Snapshot does not carry the unresolved original reservation")
                claim_sha = hashlib.sha256(attempt[2].encode("ascii")).hexdigest()
    hashes["manifest"] = hashlib.sha256(paths["manifest"].read_bytes()).hexdigest()
    return {"logical_sha256": hashes, "integrity": checks, "claim_sha256": claim_sha}


def file_hashes(root, branch):
    return {key: hashlib.sha256(path.read_bytes()).hexdigest() for key,path in files(root,branch).items()}


def capture(root, branch, directory):
    """The only writer stays paused at the precommit barrier throughout the backups."""
    root, directory = Path(root).resolve(strict=True), Path(directory).resolve()
    if root.parent != directory.parent or root == directory:
        raise ValueError("Snapshot and service root must be distinct siblings")
    directory.mkdir(mode=0o700)
    image = directory / "image"
    image.mkdir(mode=0o700)
    before = inspection(root,branch)
    destinations = files(image,branch)
    for name, source in files(root,branch).items():
        dest = destinations[name]
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if name == "manifest":
            shutil.copy2(source,dest)
        else:
            with closing(read_db(source)) as live, closing(sqlite3.connect(dest)) as frozen:
                live.backup(frozen)
    captured = inspection(image,branch)
    if before != captured or before != inspection(root,branch):
        raise RuntimeError("SQLite backup did not retain the complete paused guest state")
    info = {**captured, "image_sha256": file_hashes(image,branch), "source_matches_snapshot": True}
    (directory/"capture.json").write_text(json.dumps(info), encoding="utf-8")
    return info


def restore(root, branch, directory):
    """Offline restore. The calling supervisor must reap the writer before entry."""
    root, directory = Path(root).resolve(strict=True), Path(directory).resolve(strict=True)
    if root.parent != directory.parent or root == directory:
        raise ValueError("Snapshot and service root must be distinct siblings")
    original = json.loads((directory/"capture.json").read_bytes())
    image, staged, previous = directory/"image", directory/"staged", directory/"before-restore"
    image_hash = file_hashes(image,branch)
    if image_hash != original["image_sha256"] or previous.exists():
        raise RuntimeError("Restore requires exactly the captured image and a fresh history slot")
    staged.mkdir(mode=0o700)
    staged_files = files(staged,branch)
    for name, source in files(image,branch).items():
        target = staged_files[name]
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copy2(source,target)
    if file_hashes(staged,branch) != image_hash:
        raise RuntimeError("Staged images differ from the original snapshot")
    # Moving the closed live directory also removes all its WAL/SHM files
    # from the service's lookup paths. Only the four clean images are installed.
    root.rename(previous)
    try:
        staged.rename(root)
    except OSError:
        previous.rename(root)
        raise
    installed = file_hashes(root,branch)
    restored = inspection(root,branch)
    if (installed != image_hash or restored["logical_sha256"] != original["logical_sha256"]
            or restored["claim_sha256"] != original["claim_sha256"]):
        raise RuntimeError("Restored service state differs from the captured state")
    return {**restored, "image_sha256": installed, "restored_matches_snapshot": True}
