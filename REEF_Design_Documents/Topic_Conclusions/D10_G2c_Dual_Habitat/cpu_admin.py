"""Create a fresh CPU branch root, invoke its bounded Reef unit and verify its evidence."""

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dual_launch_profiles as renderer
from healthy_capacity import stamp
from cpu_runner import save

BASE = Path("/var/lib/reef-g2c-dual/cpu")
MIB = 1024**2
IMAGE = "64144c92fc436575206241e6fb0945056d515be139c982252a21285d77c39c01"


def require(value, reason):
    if not value:
        raise ValueError(reason)


def secure(path, directory=False):
    for ancestor in [path, *path.parents]:
        meta = ancestor.lstat()
        require(meta.st_uid == 0 and not meta.st_mode & 0o022 and not ancestor.is_symlink(),
                "Root-owned protected path required: "+str(ancestor))
    mode = path.stat().st_mode
    require((stat.S_ISDIR if directory else stat.S_ISREG)(mode), "Unexpected path kind: "+str(path))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def profiles(run, image, expected):
    inputs = json.loads((HERE/"dual_launch_inputs.reef.json").read_bytes())
    inputs.update(trial_uuid=str(run), a_instance_uuid=str(uuid.uuid4()), b_instance_uuid=str(uuid.uuid4()))
    renderer.A_BINDING = HERE/"bindings.stop.json"
    rows = renderer.profiles(inputs)["profiles"]
    old_path = rows["a"]["inputs"]["initramfs"]["path"]
    rows["a"]["inputs"]["initramfs"] = {"path": str(image), "sha256": expected}
    for name in ("qemu_argv", "service_argv"):
        argv = rows["a"][name]
        require(argv.count(old_path) == 1 and argv[argv.index("-initrd")+1] == old_path, "Ambiguous A boot image")
        argv[argv.index("-initrd")+1] = str(image)
    return rows


def seal(folder):
    archive = folder/"evidence.zip"
    paths = sorted(folder.iterdir())
    require(len(paths) < 128 and all(stat.S_ISREG(p.lstat().st_mode) and p.lstat().st_uid == 0
            and p.lstat().st_nlink == 1 and not p.lstat().st_mode & 0o022 for p in paths), "Unsafe evidence members")
    require(sum(p.stat().st_size for p in paths) <= 32*MIB, "Raw evidence budget exceeded")
    manifest = {p.name: {"bytes": p.stat().st_size, "sha256": sha(p.read_bytes())} for p in paths}
    index = folder/"manifest.json"
    save(index, {"algorithm":"SHA-256", "files":manifest})
    with (folder/".archive.writing").open("xb") as output:
        clock = datetime.now(ZoneInfo("America/New_York")).timetuple()[:6]
        with ZipFile(output, "w") as z:
            for p in [*paths, index]:
                info = ZipInfo(p.name, clock)
                info.compress_type = ZIP_DEFLATED
                z.writestr(info,p.read_bytes())
        output.flush()
        os.fsync(output.fileno())
    with ZipFile(folder/".archive.writing") as z:
        check = json.loads(z.read("manifest.json"))["files"]
        require(check == manifest and len(z.namelist()) == len(manifest)+1, "Invalid exported manifest")
        for p in paths:
            data = z.read(p.name)
            require(data == p.read_bytes() and len(data) == check[p.name]["bytes"]
                    and sha(data) == check[p.name]["sha256"], "Archive replay mismatch: "+p.name)
    os.link(folder/".archive.writing",archive)
    (folder/".archive.writing").unlink()
    result = {"archive": str(archive), "bytes": archive.stat().st_size, "sha256": sha(archive.read_bytes()),
              "manifest_sha256": sha(index.read_bytes()), "members":len(paths), "sealed":stamp()}
    save(folder/"seal.json",result)
    directory = os.open(folder,os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return result


def run(raw_id, host_file, image, expected):
    require(os.geteuid() == 0, "Run as the approved sudo operator")
    run_id = uuid.UUID(hex=raw_id)
    require(raw_id == run_id.hex and run_id.version == 4 and expected == IMAGE, "Invalid trial or unbound image")
    secure(HERE, True)
    secure(image)
    require(sha(image.read_bytes()) == expected, "Deployed CPU initramfs digest differs")
    stock = HERE/"bindings.stop.json"
    require(stock.is_file(), "Package needs original bindings.stop.json at its root")
    source_hashes = {}
    for path in sorted(HERE.iterdir()):
        if path.is_file():
            secure(path)
            source_hashes[path.name] = sha(path.read_bytes())
    host = json.loads(host_file.read_bytes())
    require(host.get("admitted") is True, "Fresh Windows capacity admission is required")
    secure(BASE.parent,True)
    BASE.mkdir(mode=0o700, exist_ok=True)
    secure(BASE,True)
    root = BASE/raw_id
    root.mkdir(mode=0o700)
    folder = root/"evidence"
    folder.mkdir(mode=0o700)
    unit = "reef-dual-cpu-"+raw_id+".service"
    properties = ["Type=exec","User=root","Group=root","UMask=0077","WorkingDirectory=/","StandardInput=null",
                  "StandardOutput=journal","StandardError=journal","NoNewPrivileges=yes","MemoryMax=512M",
                  "MemorySwapMax=0","CPUQuota=100%","CPUQuotaPeriodSec=100ms","TasksMax=96","LimitCORE=0",
                  "RuntimeMaxSec=285","TimeoutStopSec=5","Restart=no","KillMode=control-group",
                  "CapabilityBoundingSet=CAP_CHOWN CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_KILL CAP_SETGID CAP_SETUID CAP_SETPCAP CAP_SYS_PTRACE"]
    command = ["/usr/bin/systemd-run","--system","--wait","--collect","--unit="+unit,
               "--slice=system.slice", *["--property="+p for p in properties],"--",
               "/usr/bin/python3","-I","-B",str(HERE/"cpu_runner.py"),str(root)]
    save(root/"plan.json", {"run_id":raw_id, "unit":unit, "command":command, "source_sha256":source_hashes,
                            "reef_boot":Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                            "host_capacity":host, "profiles":profiles(run_id,image,expected), "prepared":stamp()})
    result = subprocess.run(command, stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=310)
    save(folder/"service.json", {"returncode":result.returncode, "stdout":result.stdout, "stderr":result.stderr,
                               "journal":subprocess.run(["journalctl","--no-pager","-n","200","-o","short-iso-precise",
                                                        "-u",unit],capture_output=True,text=True,timeout=8).stdout,
                               "ended":stamp()})
    evidence = seal(folder)
    verdict = json.loads((folder/"verdict.json").read_bytes()) if (folder/"verdict.json").is_file() else {}
    return {"run_id":raw_id,"unit":unit,**evidence, "verdict":verdict.get("verdict","blocked"),
            "errors":[{"step":r["step"],"reason":r["reason"]} for r in verdict.get("errors",[])],
            "service_returncode":result.returncode}


if __name__ == "__main__":
    os.umask(0o077)
    require(len(sys.argv) == 5, "Expected RUN_HEX HOST_CAPACITY_JSON IMAGE IMAGE_SHA256")
    output = run(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    print(json.dumps(output),flush=True)
    sys.exit(0 if output["verdict"] == "pass" else 2)
