"""Rehearse restricted recovery on an isolated host using already restored critical bundles."""

import argparse
import json
from pathlib import Path

from reef.core import RecoveryControls, RecoveryView


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", action="append", nargs=2, required=True, metavar=("PATH", "DIGEST"),
                        help="Private bundle and independently retained manifest digest. Repeat for each point.")
    parser.add_argument("--scratch", type=Path, required=True, help="Empty private directory for staging.")
    parser.add_argument("--controls", type=Path, required=True)
    parser.add_argument("--witness", type=Path, required=True)
    parser.add_argument("--acknowledged", type=int, required=True, help="Independent current control sequence.")
    parser.add_argument("--member", required=True, help="Member with current identity read authority.")
    parser.add_argument("--memory", nargs=2, metavar=("RECORD_ID", "REVISION"),
                        help="Also verify current rights to read this exact selected memory.")
    parser.add_argument("--isolation", nargs=2, metavar=("PATH", "SHA256"),
                        help="External isolation attestation and its independently trusted file checksum.")
    args = parser.parse_args(argv)
    if not args.controls.is_dir() or not args.witness.is_dir():
        parser.error("Supply existing current controls and witness directories")
    memory = dict(zip(("record_id", "revision"), args.memory)) if args.memory else None
    try:
        report = RecoveryView.drill(args.bundle, scratch=args.scratch,
                                    controls=RecoveryControls(args.controls, args.witness),
                                    acknowledged=args.acknowledged, member_id=args.member,
                                    memory=memory, isolation=args.isolation)
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        # Untrusted payloads and OS errors may include private values or paths.
        print(json.dumps({"state": "failed", "error": type(error).__name__,
                          "dispatch_enabled": False, "backup_operational": False}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if report["state"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
