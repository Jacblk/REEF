"""Run local REEF tests without starting live or remote acceptance runs.

The default suite is ``product``: tests for the reef packages and the repository
checker. ``--suite archive`` runs legacy experiments, task-lifecycle captures,
and independent auditors. ``--suite all`` runs every test. The names ``core``,
``experiments``, ``verification``, and ``repository`` still select those trees.
"""

import argparse
import json
from pathlib import Path
import sys
import time
import unittest


ROOT = Path(__file__).resolve().parent.parent
GROUPS = {
    "product": (
        "tests/capabilities", "tests/members", "tests/memories", "tests/brains",
        "tests/habitats", "tests/core", "tests/tools",
    ),
    "core": ("tests/capabilities", "tests/members", "tests/memories", "tests/brains", "tests/habitats", "tests/core"),
    "experiments": ("tests/experiments",),
    "verification": ("tests/verification",),
    "repository": ("tests/tools",),
    "archive": ("tests/experiments/legacy", "tests/experiments/task_lifecycle", "tests/verification"),
    "all": ("tests",),
}


def test_ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_ids(item)
        else:
            yield item.id()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=GROUPS, default="product")
    parser.add_argument("--report", type=Path, help="Write a JSON result to this path.")
    parser.add_argument("--list", action="store_true", help="List test IDs without running them.")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    suite = unittest.TestSuite()
    for relative in GROUPS[args.suite]:
        suite.addTests(unittest.TestLoader().discover(str(ROOT / relative), top_level_dir=str(ROOT)))
    names = list(test_ids(suite))
    if args.list:
        print("\n".join(names))
        return int(any("_FailedTest" in name for name in names))
    started = time.monotonic()
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    report = {
        "format": "reef-local-test-result-v1",
        "suite": args.suite,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "tests": names,
        "run": result.testsRun,
        "failures": [{"test": t.id(), "traceback": detail} for t, detail in result.failures],
        "errors": [{"test": t.id(), "traceback": detail} for t, detail in result.errors],
        "skipped": [{"test": t.id(), "reason": reason} for t, reason in result.skipped],
        "expected_failures": [t.id() for t, _ in result.expectedFailures],
        "unexpected_successes": [t.id() for t in result.unexpectedSuccesses],
        "seconds": round(time.monotonic() - started, 3),
        "status": "PASS" if result.wasSuccessful() else "FAIL",
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
