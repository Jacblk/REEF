"""Run the local Reef desktop beside a window manager for system-browser login."""

import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading


ROOT = Path(__file__).resolve().parent.parent


def stop_child(child):
    """Stop only a process created by this session, never Core or other sessions."""
    if child is None or child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=3)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=3)


def run_session(root, window_manager, *, popen=subprocess.Popen, stopped=None):
    stopped = threading.Event() if stopped is None else stopped
    manager = desktop = None
    try:
        manager = popen([str(window_manager)], close_fds=True)
        if manager.poll() is not None:
            return 1
        desktop = popen([sys.executable, "-B", str(ROOT / "tools" / "reef_desktop.py"),
                         "--root", str(root), "--maximized"], close_fds=True)
        while not stopped.is_set():
            code = desktop.poll()
            if code is not None:
                return code
            if manager.poll() is not None:
                return 1
            stopped.wait(.1)
        return 0
    finally:
        stop_child(desktop)
        stop_child(manager)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    options = parser.parse_args(argv)
    if sys.platform != "linux" or os.getuid() == 0 or os.getuid() != os.geteuid():
        parser.error("A non-root Linux graphical session is required")
    sys.path.insert(0, str(ROOT))
    from tools.reef_desktop import local_display
    if local_display(os.environ) is None:
        parser.error("A local X display without SSH is required")
    manager = options.window_manager
    if not manager.is_absolute() or not manager.is_file() or not os.access(manager, os.X_OK):
        parser.error("An absolute executable window-manager path is required")
    stopped = threading.Event()
    handlers = {}
    try:
        for number in (signal.SIGINT, signal.SIGTERM):
            handlers[number] = signal.signal(number, lambda *_: stopped.set())
        return run_session(options.root, manager, stopped=stopped)
    except OSError:
        print("Reef could not start the graphical session.", file=sys.stderr)
        return 1
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)


if __name__ == "__main__":
    raise SystemExit(main())
