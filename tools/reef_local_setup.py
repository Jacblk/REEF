#!/usr/bin/env python3
"""Private one-shot entry point for Reef Desktop on Linux x64."""

import os
from pathlib import Path
import shutil
import signal
import sys


def report(stage):
    print(stage, flush=True)


def interrupted(*_):
    # Unwind the private installation stage on a desktop helper timeout.
    raise SystemExit(1)


def main():
    if sys.argv[1:] not in (["--create"], ["--open"]):
        return 2
    if sys.version_info < (3, 11):
        report("python_required")
        return 1
    if sys.platform != "linux":
        report("unsupported_host")
        return 1

    import resource
    signal.signal(signal.SIGTERM, interrupted)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from reef.core import LocalReef, LocalReefError

    # Direct QEMU children need two descriptors per forwarded port. Change
    # only this helper and its descendants, always within the account limit.
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < 4096:
        resource.setrlimit(resource.RLIMIT_NOFILE, (4096 if hard == resource.RLIM_INFINITY else min(4096, hard), hard))
    reef = LocalReef()
    try:
        reef.connect(create=sys.argv[1] == "--create", progress=report)
    except LocalReefError as error:
        report(error.reason)
        return 1
    if not reef.catalog_available:
        report("ready_without_ports")
    elif not shutil.which("qemu-system-x86_64"):
        report("ready_without_qemu")
    elif not os.access("/dev/kvm", os.R_OK | os.W_OK):
        report("ready_without_kvm")
    else:
        report("ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
