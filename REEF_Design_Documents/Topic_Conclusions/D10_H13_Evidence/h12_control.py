"""Measure the archived H12 service on a real rollback with no observer hint."""

import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

H12 = Path(__file__).resolve().parent.parent / "D10_H12_Evidence"
sys.path.insert(0, str(H12))
import access
import fixture
import variants


def counts(db):
    with closing(fixture.connect(db, readonly=True)) as conn:
        effects = dict(conn.execute("SELECT kind,count(*) FROM effects GROUP BY kind"))
        return {
            "coverage_complete": fixture.settings(conn)["coverage_complete"],
            "commitments": [list(r) for r in conn.execute("SELECT id,ref FROM commitments ORDER BY id")],
            "decisions": conn.execute("SELECT count(*) FROM decisions").fetchone()[0],
            "offers": dict(conn.execute("SELECT id,state FROM offers ORDER BY id")),
            "queue_entries": conn.execute("SELECT count(*) FROM queue_entries").fetchone()[0],
            "links": conn.execute("SELECT count(*) FROM replacement_links").fetchone()[0],
            "effects": effects,
        }


def query_and_try_replacement(db):
    sessions = access.SessionStore()
    caller = sessions.issue("A")
    before = counts(db)
    decision = access.query(db, sessions, caller, tick=10)
    return {"pid": os.getpid(), "before": before, "A_decision": decision,
            "A_replacement": variants.replace(db, "A", 10), "after": counts(db)}


def run(output):
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="h12-control-", dir=output.parent) as directory:
        root = Path(directory)
        db = fixture.new_fixture(root / "service")
        variants.init_replacement(db)
        old = variants.copy_store(db, root / "backup.sqlite")
        accepted = fixture.decide(db, "standing", tick=8)
        original = counts(db)
        # Quiesce the WAL first. Closing a read-only SQLite handle can leave
        # a shared-memory sidecar even when no process is using the database.
        with closing(fixture.connect(db)) as conn:
            if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
                raise RuntimeError("A writer still holds the database")
            if conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError("Failed to quiesce the service database")
        for suffix in ("-wal", "-shm", "-journal"):
            if Path(str(db) + suffix).exists():
                raise RuntimeError("Active sidecar at offline restore")
        os.replace(old, db)
        raw = subprocess.check_output(
            [sys.executable, "-B", __file__, "--cold-service", str(db)], timeout=20
        )
        cold = json.loads(raw)
        control_valid = (accepted["status"] == "Accepted on v1."
                         and original["commitments"] == [["I1", "C1"]]
                         and cold["before"]["coverage_complete"] == "1"
                         and cold["before"]["offers"]["I1"] == "open"
                         and cold["before"]["commitments"] == [])
        assert control_valid, "The restored control did not start in the specified state"
        record = {
            "host": platform.node(), "uid": os.getuid(), "utc": datetime.now(UTC).isoformat(),
            "mode": "Archived H12 without an externally supplied coverage flag",
            "program_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "h12_source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                  for p in (Path(fixture.__file__), Path(access.__file__), Path(variants.__file__),
                                            H12 / "custody.py")},
            "original_acceptance": accepted, "observed_before_restore": original,
            "cold_service": cold,
            "automatic_detection_and_fencing_passed":
                cold["A_decision"]["status"] == cold["A_replacement"]["status"] == "Outcome unknown."
                and cold["after"] == cold["before"]
        }
        with output.open("x", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2)
            stream.write("\n")
        return record


if __name__ == "__main__":
    if sys.argv[1:2] == ["--cold-service"]:
        print(json.dumps(query_and_try_replacement(Path(sys.argv[2]))))
    else:
        record = run(Path(sys.argv[1]).resolve())
        print(json.dumps(record["cold_service"]))
