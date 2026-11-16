"""Measure what the separate checkpoint and an authenticated receipt can establish."""

import hashlib
import json
import os
import platform
import sys
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from recovery_service import Service, fixture, variants


def restore(backup, target):
    # All service operations have returned and every client connection is closed.
    # SQLite's backup API replaces the logical database, including committed WAL pages.
    return variants.copy_store(backup, target)


def run(root):
    service = Service.provision(root / "installation")
    original_db = variants.copy_store(service.db, root / "before.sqlite")
    earlier_anchor = variants.copy_store(service.checkpoint, root / "earlier-anchor.sqlite")
    good = service.accept(tick=8)["receipt"]
    before = service.inspect()

    # A second issuer history has the same key, parties, operation, terms and C1.
    # It differs only in the accepted tick, which is also within the offer's validity.
    alternate = variants.copy_store(original_db, root / "alternate.sqlite")
    other = fixture.decide(alternate, "standing", tick=9)["receipt"]
    verifies = fixture.verify_receipt(alternate, other)
    restore(original_db, service.db)
    service = Service(service.root)
    held = service.inspect()
    state_before = fixture.snapshot(service.db)
    other_reply = service.reconcile(other)
    state_after = fixture.snapshot(service.db)
    still_held = service.inspect()
    good_reply = service.reconcile(good)
    restored = service.inspect()
    wrong_history = {
        "independent_signature_valid": verifies, "other_tick": other["tick"], "original_tick": good["tick"],
        "other_receipt_hash": hashlib.sha256(fixture.encode(other)).hexdigest(),
        "original_receipt_hash": hashlib.sha256(fixture.encode(good)).hexdigest(),
        "candidate_reply": other_reply, "before": state_before, "after": state_after,
        "hold_after_other": still_held, "actual_original_reply": good_reply,
        "pass": (verifies and held["held"] and other_reply["status"] == "Outcome unknown."
                 and state_before == state_after and still_held["held"]
                 and good_reply["status"] == "Original decision recovered."
                 and before["actual_digest"] == restored["actual_digest"]),
    }

    # Deliberately break the experiment's independent-checkpoint assumption.
    restore(original_db, service.db)
    restore(earlier_anchor, service.checkpoint)
    reopened = Service(service.root)
    inspection = reopened.inspect()
    decision = reopened.status()
    replacement = reopened.replace()
    correlated = {
        "both_stores_restored": True, "generation_before_loss": before["generation"],
        "observed_generation": inspection["generation"], "observer_saw_original_C1": good["commitment"] == "C1",
        "current_check": inspection, "A_decision": decision, "A_replacement": replacement,
        "observer_after": variants.pair_state(reopened.db),
        "detected_rollback": inspection["held"],
        "limitation_reproduced": (not inspection["held"] and decision["status"] == "Open as of this check."
                                  and replacement["status"] == "Replaced."),
    }
    return {"authenticated_but_different_history": wrong_history, "correlated_rollback": correlated}


if __name__ == "__main__":
    os.umask(0o077)
    output = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="h13-boundary-") as work:
        result = run(Path(work))
    result.update(host=platform.node(), uid=os.getuid(), utc=datetime.now(UTC).isoformat())
    result["program_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(json.dumps({"foreign_receipt_control": result["authenticated_but_different_history"]["pass"],
                      "correlated_rollback_detected": result["correlated_rollback"]["detected_rollback"]}))
