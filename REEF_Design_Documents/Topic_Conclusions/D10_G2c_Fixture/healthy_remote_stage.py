"""Stage one G2-c experiment and return its attributable Reef files."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import uuid
import zipfile


def trusted(path):
    for part in (path, *path.parents):
        st = part.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise ValueError(f"Unsafe infrastructure directory {part}")


def run(plan, sources, token):
    if not (os.getresuid() == (0,) * 3 and socket.gethostname() == plan["reef_hostname"]
            and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == plan["reef_boot_id"]):
        raise ValueError("Elevated Reef identity or boot mismatch")
    os.umask(0o077)
    root = Path("/var/lib/reef-g2b")
    trusted(root)
    tag = str(uuid.UUID(plan["session_uuid"]))
    branch, runner = {"healthy only": ("healthy", "healthy_stop_retest.py"),
                      "guest panic": ("panic", "panic_retest.py")}[plan["tested_branch"]]
    stage = root / (f"g2c-{branch}-program-" + tag)
    output = root / (f"g2c-{branch}-" + tag)
    if os.path.lexists(output):
        raise FileExistsError(output)
    stage.mkdir(mode=0o700)
    for name, entry in sources.items():
        if Path(name).name != name or not name.endswith(".py"):
            raise ValueError("Unsafe staged filename")
        path = stage / name
        data = base64.b64decode(entry["data"], validate=True)
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("Input changed: " + name)
        with path.open("xb") as handle:
            handle.write(data)
        path.chmod(0o644)
    stage.chmod(0o755)
    cmd = ["/usr/bin/python3", "-I", "-B", str(stage / runner),
           "--output-dir", str(output), "--grant", plan["grant"], "--remote-port",
           str(plan["remote_port"]), "--token", token]
    if branch == "panic":
        cmd.extend(["--operator-port", str(plan["operator_port"])])
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dest:
        dest.writestr("process.json", json.dumps({"exit": proc.returncode, "stage": str(stage),
                      "output": str(output), "stdout": proc.stdout[:65536].decode(errors="replace"),
                      "stderr": proc.stderr[:65536].decode(errors="replace")}, indent=2))
        total = 0
        if output.exists():
            trusted(output)
            for path in sorted(output.rglob("*")):
                trusted(path.parent)
                st = path.lstat()
                if stat.S_ISDIR(st.st_mode):
                    trusted(path)
                    continue
                if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                        or st.st_mode & 0o022 or st.st_size > 17 * 1024**2):
                    raise ValueError(f"Unsafe evidence file {path}")
                total += st.st_size
                if total > 48 * 1024**2:
                    raise ValueError("Evidence exceeds bound")
                dest.write(path, "reef/" + path.relative_to(output).as_posix())
    data = buf.getvalue()
    return {"exit": proc.returncode, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "data": base64.b64encode(data).decode("ascii")}
