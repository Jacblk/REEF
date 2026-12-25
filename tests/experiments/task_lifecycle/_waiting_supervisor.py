"""Hold the local supervisor's claim clock inside a pending window for revocation."""

from pathlib import Path
import sys
import time
from unittest.mock import patch


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from experiments.task_lifecycle import task_recovery as recovery

    root = Path(sys.argv[1])
    manifest = recovery.read_json(root / "run.json")
    if manifest["format"] != recovery.RUN_FORMAT:
        raise ValueError("The wait fixture requires a substituted local run")
    windows = recovery.WindowStore(root / "windows", manifest["run_id"], manifest["reef_boot"])
    pending = windows.lookup(manifest["operations"]["visit-2"])
    if pending["state"] != "pending":
        raise ValueError("No pending second visit")
    # Scope the test clock to the supervisor. The store, authority checks,
    # process restart and parent watchdog still use their original clocks.
    with patch.object(recovery, "time", wraps=time) as clock:
        clock.monotonic_ns.return_value = pending["due_ns"] - 100_000_000
        raise SystemExit(recovery.main(["supervise", "--run-dir", str(root)]))
