"""Install the local rest-preference service and read back its bindings on Reef."""

from datetime import datetime
import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import socket
import stat
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo


NAME = "reef-rest-preference"
CODE = Path("/usr/local/lib") / NAME
STATE = Path("/var/lib") / NAME
RUNTIME = Path("/run") / NAME
UNIT = Path("/etc/systemd/system") / (NAME + ".service")
RECORD = CODE / "installation.json"
SERVICE = "reef-pref-svc"
CORE = "reef-pref-core"
SCHEMA = "reef-rest-preference-install-v1"
PYTHON = Path("/usr/bin/python3")


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def command(*argv, allowed=(0,)):
    proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}, timeout=45)
    require(proc.returncode in allowed, f"{argv[0]} {argv[1]}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ensure_directory(path, uid=0, gid=0, mode=None):
    s = path.lstat()
    require(stat.S_ISDIR(s.st_mode) and (s.st_uid, s.st_gid) == (uid, gid) and
            not s.st_mode & 0o022 and (mode is None or stat.S_IMODE(s.st_mode) == mode),
            f"Unexpected directory owner, type or permissions: {path}")


def trusted_file(path):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022 and
            s.st_nlink == 1, f"Untrusted program or installation record: {path}")
    return path.read_bytes()


def put(path, data, mode):
    with tempfile.NamedTemporaryFile(prefix=".rest-install-", dir=path.parent, delete=False) as f:
        pending = Path(f.name)
        try:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            pending.unlink()
            raise
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_record(record):
    put(RECORD, (json.dumps(record, sort_keys=True) + "\n").encode(), 0o600)


def known(lookup, name):
    try:
        return lookup(name)
    except KeyError:
        return None


def account(name, comment, expected=None):
    p = pwd.getpwnam(name)
    g = grp.getgrgid(p.pw_gid)
    groups = set(os.getgrouplist(name, p.pw_gid))
    require(0 < p.pw_uid < 1000 and p.pw_gecos == comment and
            (p.pw_dir, p.pw_shell) == ("/nonexistent", "/usr/sbin/nologin") and
            g.gr_name == name and groups == {p.pw_gid} and not set(g.gr_mem) - {name}
            and (expected is None or [p.pw_uid, p.pw_gid] == expected),
            f"Unexpected identity or group membership: {name}")
    locked = command("passwd", "-S", name).split()[:2] == [name, "L"]
    sudo_listing = command("sudo", "-n", "-l", "-U", name, allowed=(0, 1))
    require(locked and sudo_listing == f"User {name} is not allowed to run sudo on {socket.gethostname()}.",
            f"Login or administrative authority differs: {name}")
    return {"name": name, "uid": p.pw_uid, "gid": p.pw_gid, "groups": sorted(groups),
            "home": p.pw_dir, "shell": p.pw_shell, "password_locked": locked,
            "sudo_policy": sudo_listing}


def systemd_properties():
    names = ("LoadState", "ActiveState", "FragmentPath", "DropInPaths", "MainPID", "User",
             "Group", "NoNewPrivileges", "CapabilityBoundingSet")
    return dict(line.split("=", 1) for line in command(
        "systemctl", "show", UNIT.name, "-p", ",".join(names), allowed=(0, 4)).splitlines())


def check_service_name(properties, managed):
    fragment = properties.get("FragmentPath", "")
    require(not properties.get("DropInPaths") and
            ((properties["LoadState"] == "not-found" and not fragment) or
             (managed and properties["LoadState"] == "loaded" and fragment == str(UNIT))),
            "A different systemd definition already occupies the service name")


def metadata(path):
    info = path.lstat()
    return {"path": str(path), "uid": info.st_uid, "gid": info.st_gid,
            "mode": format(stat.S_IMODE(info.st_mode), "04o"), "inode": info.st_ino}


def provision(record, sources, owner):
    principals = {"owner": owner, "excluded": account("reef-g2c-a", "Reef Habitat A test launcher", [982,982])}
    prior = record.get("accounts", {})
    for role, name, comment in (("service", SERVICE, "REEF private rest preference service"),
                                ("core", CORE, "REEF ordinary rest preference evaluator")):
        if known(pwd.getpwnam, name) is None:
            require(role not in prior and known(grp.getgrnam, name) is None,
                    f"Account went missing or group name is occupied: {name}")
            command("useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
                    "--shell", "/usr/sbin/nologin", "--comment", comment, name)
        principals[role] = account(name, comment, prior.get(role))
    require(len({v["uid"] for v in principals.values()}) == 4 and
            len({v["gid"] for v in principals.values()}) == 4, "Principal IDs overlap")
    uid, gid = principals["service"]["uid"], principals["service"]["gid"]
    for directory, mode in ((STATE, 0o700), (RUNTIME, 0o755)):
        if os.path.lexists(directory):
            ensure_directory(directory, uid, gid, mode)
    database = STATE / "settings.sqlite3"
    if record.get("ready"):
        require(database.is_file(), "Previously installed private state is missing")
    if os.path.lexists(database):
        s = database.lstat()
        require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == uid and
                stat.S_IMODE(s.st_mode) == 0o600, "Unexpected private state file")

    template = sources[UNIT.name]
    require(template.count(b"@OWNER_UID@") == template.count(b"@CORE_UID@") == 1,
            "Unit template is missing its UID bindings")
    unit_bytes = template.replace(b"@OWNER_UID@", str(owner["uid"]).encode()).replace(
        b"@CORE_UID@", str(principals["core"]["uid"]).encode())
    files = {CODE/"service.py": sources["service.py"], CODE/"client.py": sources["client.py"], UNIT: unit_bytes}
    hashes = {path.name: sha(data) for path, data in files.items()}
    changes = []
    for path, data in files.items():
        if os.path.lexists(path):
            old = trusted_file(path)
            require(sha(old) in record["files"].get(path.name, []), f"Unmanaged installed bytes: {path}")
            if old == data:
                require(path.stat().st_mode & 0o777 == 0o644, f"Installed mode changed: {path}")
                continue
        changes.append(path)
    # Authorize both versions before replacing any single asset. A retry can
    # finish an interrupted deployment without touching the database.
    record["files"] = {n: sorted(set(record["files"].get(n, []) + [v])) for n, v in hashes.items()}
    record["accounts"] = {r: [principals[r]["uid"], principals[r]["gid"]] for r in ("service", "core")}
    save_record(record)
    if changes and systemd_properties().get("ActiveState") == "active":
        command("systemctl", "stop", UNIT.name)
    for path in changes:
        put(path, files[path], 0o644)
    for path, data in files.items():
        require(trusted_file(path) == data, f"Installed readback differs: {path}")
    command("systemctl", "daemon-reload")
    check_service_name(systemd_properties(), True)
    command("systemctl", "enable", "--now", UNIT.name)
    sock = RUNTIME / "settings.sock"
    deadline = time.monotonic() + 10
    while not (sock.is_socket() and database.is_file()) and time.monotonic() < deadline:
        time.sleep(0.1)
    props = systemd_properties()
    require(props["ActiveState"] == "active" and props["User"] == props["Group"] == SERVICE and
            props["NoNewPrivileges"] == "yes" and props["CapabilityBoundingSet"] == "" and
            command("systemctl", "is-enabled", UNIT.name) == "enabled", "Installed service is not ready")
    ensure_directory(STATE, uid, gid, 0o700)
    ensure_directory(RUNTIME, uid, gid, 0o755)
    for path, kind, mode in ((sock, stat.S_ISSOCK, 0o666), (database, stat.S_ISREG, 0o600)):
        info = path.lstat()
        require(kind(info.st_mode) and (info.st_uid, info.st_gid) == (uid,gid)
                and stat.S_IMODE(info.st_mode) == mode, f"Unexpected installed resource: {path}")
    process = Path("/proc") / str(int(props["MainPID"]))
    credentials = dict(line.split(":", 1) for line in (process/"status").read_text().splitlines() if ":" in line)
    require(credentials["Uid"].split() == [str(uid)] * 4 and credentials["Gid"].split() == [str(gid)] * 4
            and credentials["NoNewPrivs"].strip() == "1" and int(credentials["CapEff"].strip(), 16) == 0
            and os.path.samefile(process/"exe", PYTHON), "Service process credentials or executable differ")
    record.update(ready=True, files={n: [h] for n,h in hashes.items()})
    save_record(record)
    return {"status": "ready", "principals": principals, "changed_files": [p.name for p in changes],
            "source_sha256": {n: sha(raw) for n, raw in sources.items()}, "installed_sha256": hashes,
            "service": props, "executable": str(PYTHON.resolve()), "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "resources": [metadata(p) for p in (CODE, STATE, database, RUNTIME, sock)]}


def install():
    require(os.getresuid() == (0,0,0) and socket.gethostname() == "reef-core-01", "Expected root on the bound Reef host")
    os.umask(0o077)
    source = Path(__file__).absolute().parent
    ensure_directory(source)
    names = ("service.py", "client.py", UNIT.name)
    sources = {n: trusted_file(source/n) for n in names}
    for n in ("service.py", "client.py"):
        compile(sources[n], n, "exec")
    for parent in (CODE.parent, STATE.parent, RUNTIME.parent, UNIT.parent):
        for directory in (*reversed(parent.parents), parent):
            ensure_directory(directory)
    owner = account("reef-g2c-b", "Reef Habitat B test launcher", [981,981])
    account("reef-g2c-a", "Reef Habitat A test launcher", [982,982])
    new = not os.path.lexists(CODE)
    if new:
        require(not any(os.path.lexists(p) for p in (STATE, RUNTIME, UNIT)) and all(
            known(pwd.getpwnam, name) is None and known(grp.getgrnam, name) is None for name in (SERVICE,CORE)),
            "An existing account, group or path conflicts with the proposed installation")
        check_service_name(systemd_properties(), False)
        CODE.mkdir(mode=0o755)
        CODE.chmod(0o755)
    ensure_directory(CODE, mode=0o755)
    fd = os.open(CODE, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if new:
            save_record({"schema": SCHEMA, "ready": False, "files": {}})
        record = json.loads(trusted_file(RECORD))
        require(record["schema"] == SCHEMA, "Code directory is not managed by this installer")
        check_service_name(systemd_properties(), True)
        return provision(record, sources, owner)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        result = install()
    except Exception as exc:
        result = {"status": "failed", "error": str(exc)}
    result["new_york"] = datetime.now(ZoneInfo("America/New_York")).isoformat()
    print(json.dumps(result, sort_keys=True))
    sys.exit(0 if result["status"] == "ready" else 1)
