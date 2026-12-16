"""Define the local member registry CLI shared by the command and its Linux console."""

import argparse
from pathlib import Path


def parser():
    result = argparse.ArgumentParser(description='Trusted local operator CLI for the bounded member prototype.')
    result.add_argument("--root", type=Path, required=True, help="Private registry directory")
    actions = result.add_subparsers(dest="action", required=True)
    initialize = actions.add_parser("init", help="Create a fresh registry for the current OS operator")
    initialize.add_argument("--max-members", type=int, default=8)
    initialize.add_argument("--capacity-bytes", type=int, default=8 * 1048576)
    initialize.add_argument("--max-active", type=int, default=1)
    initialize.add_argument("--max-retention-seconds", type=int, default=86400)
    create = actions.add_parser("create", help="Execute or resume the same original creation")
    create.add_argument("--operation-id", required=True)
    create.add_argument("--request", type=Path, required=True, help="JSON initial materials and retention request")
    read = actions.add_parser("read", help="Observe member metadata")
    read.add_argument("--member-id", required=True)
    activate = actions.add_parser("activate", help="Execute or reconcile the original first activation")
    activate.add_argument("--member-id", required=True)
    activate.add_argument("--operation-id", required=True)
    lookup = actions.add_parser("lookup", help="Observe an original operation without executing effects")
    lookup.add_argument("--operation-id", required=True)
    return result
