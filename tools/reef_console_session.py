"""Manually start Reef on the designated user's active local tty1 with --start.

Older login profiles that omit --start leave the shell untouched. For an
existing graphical desktop or SSH X11 forwarding, run reef_desktop.py directly.
"""

import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent
SESSION_PROPERTIES = ("User", "Name", "Remote", "Active", "State", "Type", "Class", "TTY", "VTNr", "Seat", "Service")


def local_login_eligible(*, platform, uid, effective_uid, username, expected_user,
                         environment, terminal, foreground, session):
    """Fail closed when any required local-login evidence is missing."""
    if (platform != "linux" or uid <= 0 or uid != effective_uid or username != expected_user
            or terminal != "/dev/tty1" or not foreground):
        return False
    if any(environment.get(key) for key in (
            "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "DISPLAY", "WAYLAND_DISPLAY")):
        return False
    return (session.get("User") == str(uid) and session.get("Name") == expected_user
            and session.get("Remote") == "no" and session.get("Active") == "yes"
            and session.get("State") == "active" and session.get("Type") == "tty"
            and session.get("Class") == "user" and session.get("TTY") == "tty1"
            and session.get("VTNr") == "1" and bool(session.get("Seat"))
            and session.get("Service") == "login")


def terminal_context():
    """Check stdin/stdout, the actual Linux virtual-terminal device and foreground job."""
    try:
        if not os.isatty(0) or not os.isatty(1):
            return None, False
        info = os.fstat(0)
        if (not stat.S_ISCHR(info.st_mode) or os.major(info.st_rdev) != 4
                or os.minor(info.st_rdev) != 1):
            return None, False
        return os.ttyname(0), os.tcgetpgrp(0) == os.getpgrp()
    except OSError:
        return None, False


def read_login_session(loginctl, *, run=subprocess.run):
    command = [loginctl, "show-session", "self", "--no-pager"]
    command.extend("--property=" + name for name in SESSION_PROPERTIES)
    try:
        result = run(command, check=False, capture_output=True, text=True, timeout=3,
                     env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode != 0 or len(result.stdout) > 8192:
        return {}
    session = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.partition("=")
        if separator and key in SESSION_PROPERTIES:
            if key in session:
                return {}
            session[key] = value
    return session


def startx_command(root, *, startx, xorg, window_manager, python=sys.executable,
                   desktop=ROOT / "tools" / "reef_graphical_session.py"):
    """Use explicit executables instead of a user's xinitrc or xserverrc."""
    paths = [str(Path(value).absolute()) for value in (startx, python, desktop, xorg)]
    return [paths[0], paths[1], "-B", paths[2], "--root", str(Path(root).absolute()),
            "--window-manager", str(Path(window_manager).absolute()),
            "--", paths[3], "vt1", "-keeptty", "-nolisten", "tcp"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", action="store_true", help="Start Xorg and Reef on tty1 now.")
    parser.add_argument("--root", type=Path, required=True, help="Core service state directory.")
    parser.add_argument("--user", default="reef-admin", help="Designated local desktop login account.")
    args = parser.parse_args(argv)
    if not args.start or sys.platform != "linux":
        return 0
    import pwd

    uid, effective_uid = os.getuid(), os.geteuid()
    if uid == 0 or uid != effective_uid or any(os.environ.get(key) for key in (
            "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "DISPLAY", "WAYLAND_DISPLAY")):
        return 0
    username = pwd.getpwuid(uid).pw_name
    if username != args.user:
        return 0
    terminal, foreground = terminal_context()
    if terminal != "/dev/tty1" or not foreground:
        return 0
    loginctl = shutil.which("loginctl")
    if loginctl is None:
        print("Reef desktop entry needs loginctl to verify the local session.", file=sys.stderr)
        return 1
    session = read_login_session(loginctl)
    if not local_login_eligible(platform=sys.platform, uid=uid, effective_uid=effective_uid,
                                username=username, expected_user=args.user, environment=os.environ,
                                terminal=terminal, foreground=foreground, session=session):
        return 0
    startx, xorg = shutil.which("startx"), shutil.which("Xorg")
    if startx is None or xorg is None or shutil.which("xauth") is None:
        print("Reef desktop entry requires Xorg, startx and xauth from the operating system.", file=sys.stderr)
        return 1
    window_manager = shutil.which("openbox")
    if window_manager is None:
        print("Reef desktop entry requires Openbox to manage Reef and browser windows.", file=sys.stderr)
        return 1
    try:
        import tkinter  # Check availability before opening an unusable X session.
    except ImportError:
        print("Reef desktop entry requires the operating system's Python Tk package.", file=sys.stderr)
        return 1
    sys.path.insert(0, str(ROOT))
    from tools.reef_desktop import acquire_session_lock

    try:
        lock = acquire_session_lock("console:tty1")
    except OSError:
        print("Reef could not secure its console session.", file=sys.stderr)
        return 1
    if lock is None:
        return 0
    try:
        result = subprocess.run(startx_command(args.root, startx=startx, xorg=xorg,
                                               window_manager=window_manager), check=False)
        return result.returncode
    except OSError:
        print("Reef could not start its graphical session.", file=sys.stderr)
        return 1
    finally:
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())
