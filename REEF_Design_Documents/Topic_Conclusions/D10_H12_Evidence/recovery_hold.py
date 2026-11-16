"""Reproduce the replacement write on an older store under a recovery hold."""

import hashlib
import json
import platform
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import fixture
import variants


def check(directory):
    live = fixture.new_fixture(directory / "live")
    variants.init_replacement(live)
    restored = variants.copy_store(live, directory / "restore" / "old.sqlite")
    live_decision = fixture.decide(live, "B", tick=8)
    variants.set_flag(restored, "coverage_complete", 0)
    before = variants.pair_state(restored)
    acceptance = fixture.decide(restored, "B", tick=10)
    replacement = variants.replace(restored, "A", 10)
    after = variants.pair_state(restored)
    return {
        "host": platform.node(), "utc": datetime.now(UTC).isoformat(),
        "input": "Pre-acceptance backup, coverage_complete=0, authorized writers, valid tick 10",
        "live_store_receipt": live_decision, "before": before,
        "restored_acceptance_reply": acceptance, "restored_replacement_reply": replacement, "after": after,
        "pass": before == after and acceptance["status"] == replacement["status"] == "Outcome unknown.",
        "source_sha256": {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in
                          (Path(fixture.__file__), Path(variants.__file__), Path(__file__))},
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as work:
        print(json.dumps(check(Path(work)), indent=2))
