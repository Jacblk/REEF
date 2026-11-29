"""Fixed local first-activity entry point; no arbitrary command or model call."""

from pathlib import Path
import sys


if __name__ == "__main__":
    # Isolated Python omits the script directory from its import path.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from runtime import run_worker

    if len(sys.argv) != 4:
        raise SystemExit("Expected private root, member ID, and activation ID")
    run_worker(*sys.argv[1:])
