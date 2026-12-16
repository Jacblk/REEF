#!/usr/bin/python3 -I
"""Preview or install the optional managed SSH entry point on a Linux Core host."""

import argparse
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

BASE = Path("/usr/local/lib/reef-access")
SOURCE = Path(__file__).resolve().parents[1]
SSHD = Path("/etc/ssh/sshd_config")
MARKER = "# REEF managed logins"
SSH_POLICY = """Match Group reef-users
    AuthenticationMethods password
    PasswordAuthentication yes
    PubkeyAuthentication no
    ForceCommand /usr/local/bin/reef-ssh
    DisableForwarding yes
    PermitTunnel no
    PermitTTY no
    PermitUserRC no
    X11Forwarding no
    MaxSessions 1
"""


def _owner(uid):
    if type(uid) is not int or uid <= 0:
        raise ValueError("Choose the existing, non-root Core owner")


def launcher(uid):
    _owner(uid)
    return f'''#!/usr/bin/python3 -I
"""Fixed OpenSSH entry. Ignore shell arguments, original commands and environment paths."""
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, "/usr/local/lib/reef-access")
from reef.core import AccountClient, CoreServiceClient
from tools.reef_desktop_bridge import DesktopBridge


def client(root, timeout, *, socket_path):
    return CoreServiceClient(socket_path=socket_path, expected_core_uid={uid}, timeout_seconds=timeout)


account = None if os.geteuid() == {uid} else AccountClient("/run/reef-access/accounts.sock")
bridge = DesktopBridge(socket_path="/run/reef-access/core/control.sock", client_factory=client,
                       account_client=account)
raise SystemExit(bridge.serve_forever())
'''


def unit(uid):
    _owner(uid)
    return f"""[Unit]
Description=REEF managed Linux accounts
After=local-fs.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 -I -B /usr/local/lib/reef-access/tools/reef_account_service.py --owner-uid {uid}
Restart=on-failure
StateDirectory=reef-access
StateDirectoryMode=0700
RuntimeDirectory=reef-access
RuntimeDirectoryMode=0755
RuntimeDirectoryPreserve=yes
UMask=0077
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=true
NoNewPrivileges=true
RestrictAddressFamilies=AF_UNIX
LimitCORE=0

[Install]
WantedBy=multi-user.target
"""


def _directory(path):
    if not path.exists():
        _directory(path.parent)
        path.mkdir(mode=0o755)
    for parent in (path, *path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise PermissionError(f"Unsafe installation directory {parent}")


def _install(path, data, mode=0o644):
    _directory(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        os.fchmod(tmp.fileno(), mode)
    os.replace(tmp.name, path)


def _run(*argv):
    subprocess.run(argv, check=True, env={"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"})


def _check_targets(owner, uid, targets, backup):
    if owner.is_symlink() or (owner.exists() and (not owner.is_file() or owner.stat().st_uid != 0
            or owner.stat().st_mode & 0o022 or owner.read_text().strip() != str(uid))):
        raise PermissionError("Cannot reassign this installation to another UID")
    if not owner.exists() and owner.parent.exists() and any(owner.parent.iterdir()):
        raise PermissionError(f"Review existing files in {owner.parent} before installing")
    for path, expected in targets.items():
        if path.is_symlink() or (path.exists() and (not owner.exists() or not path.is_file()
                or path.stat().st_uid != 0 or path.read_bytes() != expected)):
            raise PermissionError(f"Refusing to overwrite an unmanaged or modified file at {path}")
    if backup and (backup.exists() or backup.is_symlink()):
        raise PermissionError(f"Preserve the existing backup at {backup} before installing")


def install(uid):
    import grp
    import pwd
    _owner(uid)
    if os.geteuid() != 0:
        raise PermissionError("Run the installer as root once. Core stays under its original Linux UID.")
    os.umask(0o022)
    _run("/usr/bin/python3", "-I", "-c", "import sys; sys.exit(sys.version_info < (3, 11))")
    if SSHD.is_symlink() or not SSHD.is_file() or SSHD.stat().st_uid != 0:
        raise PermissionError("Expected a root-owned OpenSSH server configuration")
    original = SSHD.read_bytes()
    marker = ("\n" + MARKER + "\n" + SSH_POLICY).encode()
    if MARKER.encode() in original and not original.endswith(marker):
        raise ValueError("Review the existing REEF Match block at the end of sshd_config")
    current_owner = BASE / "owner"
    entry = Path("/usr/local/bin/reef-ssh")
    service = Path("/etc/systemd/system/reef-accounts.service")
    backup = SSHD.parent / "sshd_config.pre-reef"
    _check_targets(current_owner, uid, {entry: launcher(uid).encode(), service: unit(uid).encode()},
                   None if original.endswith(marker) else backup)
    _directory(SSHD.parent)
    if not original.endswith(marker):
        with tempfile.NamedTemporaryFile(dir=SSHD.parent) as candidate:
            candidate.write(original + marker)
            candidate.flush()
            _run("/usr/sbin/sshd", "-t", "-f", candidate.name)
    try:
        group = grp.getgrnam("reef-users")
    except KeyError:
        _run("/usr/sbin/groupadd", "--system", "reef-users")
    else:
        if group.gr_mem or any(user.pw_gid == group.gr_gid and (user.pw_uid == uid or
                user.pw_shell != "/usr/local/bin/reef-ssh" or not current_owner.exists()) for user in pwd.getpwall()):
            raise PermissionError("reef-users is reserved for REEF-managed logins")
    _directory(Path("/var/empty/reef"))
    _install(current_owner, str(uid).encode())
    for source in sorted((SOURCE / "reef").rglob("*.py")):
        if source.resolve() != source:
            raise ValueError("Refusing a redirected Python source")
        _install(BASE / source.relative_to(SOURCE), source.read_bytes())
    for name in ("reef_account_service.py", "reef_desktop_bridge.py"):
        _install(BASE / "tools" / name, (SOURCE / "tools" / name).read_bytes())
    _install(BASE / "tools/__init__.py", b"")
    _install(entry, launcher(uid).encode(), 0o755)
    _install(service, unit(uid).encode())
    _run("/usr/bin/systemctl", "daemon-reload")
    if not original.endswith(marker):
        if SSHD.read_bytes() != original:
            raise PermissionError("OpenSSH configuration changed during installation")
        _install(backup, original, 0o600)
        _install(SSHD, original + marker, stat.S_IMODE(SSHD.stat().st_mode))
    _run("/usr/sbin/sshd", "-t")
    _run("/usr/bin/systemctl", "reload", "ssh.service" if Path("/etc/debian_version").exists() else "sshd.service")
    _run("/usr/bin/systemctl", "enable", "reef-accounts.service")
    _run("/usr/bin/systemctl", "restart", "reef-accounts.service")


def main():
    import pwd
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, help="Existing non-root Linux account that runs Core")
    parser.add_argument("--apply", action="store_true", help="Install, validate and reload the SSH policy")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Linux required")
    try:
        uid = pwd.getpwnam(args.owner).pw_uid
    except KeyError:
        parser.error("Unknown Core owner")
    _owner(uid)
    if args.apply:
        install(uid)
    else:
        print("Preview only. Use --apply as root after reviewing the owner, systemd unit and SSH policy.")
        print(unit(uid), SSH_POLICY, sep="\n")
    print(f"Start Core as {args.owner} with these additional serve options")
    print("--socket /run/reef-access/core/control.sock --socket-mode 0660 "
          "--account-socket /run/reef-access/accounts.sock")


if __name__ == "__main__":
    main()
