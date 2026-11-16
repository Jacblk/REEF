"""Read existing Reef bindings for the disconnected dual-Habitat proposal."""
import base64
from datetime import datetime
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import subprocess
import sys
import time
import uuid
from zoneinfo import ZoneInfo


NY = ZoneInfo("America/New_York")
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
CFG = Path("/etc/reef-g2b")
STORE = Path("/var/lib/reef-g2b")
ROOT_CG = Path("/sys/fs/cgroup")
SERVICE_CG = ROOT_CG / "system.slice/reef-g2b-resources.service"
HAB = SERVICE_CG / "habitat"
PROVENANCE = "76a71e7588e3c02d456bc7b1d71bab8793fedbc1e346979696fa4ab135529b61"
BOOT = STORE / "boot" / PROVENANCE
SYSTEMD = Path("/etc/systemd/system")
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "HOME": "/",
       "SYSTEMD_PAGER": "cat", "SYSTEMD_COLORS": "0"}


def stamp():
    return {"new_york": datetime.now(NY).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def checked(fn, *args):
    try:
        return fn(*args)
    except (LookupError, OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"unavailable": type(exc).__name__, "detail": str(exc)[:300]}


def read_text(path, cap=65536):
    with Path(path).open("rb") as stream:
        data = stream.read(cap + 1)
    if len(data) > cap:
        raise ValueError("Read exceeded byte bound: " + str(path))
    return data.decode().strip()


def metadata(path):
    info = path.lstat()
    return {"path": str(path), "type": stat.filemode(info.st_mode)[0], "mode": oct(stat.S_IMODE(info.st_mode)),
            "uid": info.st_uid, "gid": info.st_gid, "device": info.st_dev, "inode": info.st_ino,
            "bytes": info.st_size}


def trusted_file(path, capture_json=False, cap=64*1024**2):
    for parent in path.parents:
        st = parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
            raise ValueError("Unexpected owner, type or permissions: " + str(parent))
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as handle:
        st = os.fstat(handle.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid or st.st_mode & 0o022 or
                st.st_nlink != 1 or st.st_size > cap):
            raise ValueError("Unexpected file properties: " + str(path))
        digest = hashlib.sha256()
        size = 0
        content = bytearray()
        while chunk := handle.read(131072):
            size += len(chunk)
            if size > cap:
                raise ValueError("Hash exceeded bound")
            digest.update(chunk)
            if capture_json:
                content.extend(chunk)
        end = os.fstat(handle.fileno())
        if (size, st.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
            raise ValueError("File changed while reading")
    result = {**metadata(path), "sha256": digest.hexdigest()}
    if capture_json:
        result["json"] = json.loads(content)
    return result


def command(argv, **credentials):
    cp = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=10, cwd="/",
                        env=ENV, **credentials)
    if len(cp.stdout) + len(cp.stderr) > 131072:
        raise ValueError("Command output exceeded bound")
    return {"argv": argv, "exit": cp.returncode, "stdout": cp.stdout.decode(errors="replace").strip(),
            "stderr": cp.stderr.decode(errors="replace").strip()}


def entries(path, prefix=None):
    with os.scandir(path) as it:
        names = []
        for count, entry in enumerate(it):
            if count >= 4096:
                raise ValueError("Directory exceeded scoped enumeration limit")
            if prefix is None or entry.name.lower().startswith(prefix):
                names.append(entry.name)
    if len(names) > 512:
        raise ValueError("Too many scoped entries")
    return sorted(names)


def account(name):
    p = pwd.getpwnam(name)
    gids = os.getgrouplist(name, p.pw_gid)
    return {"name": name, "uid": p.pw_uid, "gid": p.pw_gid, "shell": p.pw_shell,
            "groups": [{"gid": gid, "name": grp.getgrgid(gid).gr_name} for gid in sorted(gids)]}


def cgroup(path):
    row = metadata(path)
    fields = ("cgroup.controllers", "cgroup.subtree_control", "cgroup.type",
              "cpu.max", "cpuset.cpus.effective", "memory.max", "memory.high", "memory.current",
              "memory.swap.max", "memory.swap.current", "pids.max", "pids.current", "io.max", "cgroup.events")
    for key in fields:
        row[key] = checked(read_text, path / key)
    if path == HAB or path.is_relative_to(HAB):
        row["members"] = checked(read_text, path/"cgroup.procs")
        row["children"] = sorted(x.name for x in path.iterdir() if x.is_dir())
    return row


def statfs(path):
    fs = os.statvfs(path)
    return {"path": str(path), "device": path.stat().st_dev, "block_bytes": fs.f_frsize,
            "total_bytes": fs.f_blocks*fs.f_frsize, "free_bytes": fs.f_bfree*fs.f_frsize,
            "available_bytes": fs.f_bavail*fs.f_frsize, "available_inodes": fs.f_favail}


def uid_access(name):
    p = pwd.getpwnam(name)
    program = """import json,os,sys
out={"effective_uid":os.geteuid(),"effective_gid":os.getegid(),"groups":os.getgroups(),"paths":{}}
for path in sys.argv[1:]:
    row={name:os.access(path,flag,effective_ids=True) for name,flag in (("read",os.R_OK),("write",os.W_OK),("execute_or_search",os.X_OK))}
    try:
        fs=os.statvfs(path)
        row["available_bytes"]=fs.f_bavail*fs.f_frsize
    except OSError as exc:row["statvfs_errno"]=exc.errno
    out["paths"][path]=row
print(json.dumps(out))"""
    paths = ["/dev/kvm", "/run/reef-g2b-stop.sock", str(STORE), str(STORE/"runs"), str(CFG/"stop"),
             str(BOOT/"vmlinuz"), str(BOOT/"initramfs.cpio"), str(HAB/"workload/cgroup.procs"),
             str(HAB/"observer/cgroup.procs")]
    result = command(["/usr/bin/python3", "-I", "-B", "-c", program, *paths], user=p.pw_uid, group=p.pw_gid,
                     extra_groups=os.getgrouplist(name,p.pw_gid))
    if result["exit"] != 0:
        raise ValueError("Credential readback failed: " + result["stderr"])
    return json.loads(result["stdout"])


def process(pid):
    here = Path("/proc",str(pid))
    raw = (here/"stat").read_bytes()
    tail = raw.rsplit(b")",1)[1].split()
    status = read_text(here/"status")
    uids = next(x.split()[1:] for x in status.splitlines() if x.startswith("Uid:"))
    return {"pid":pid,"name":read_text(here/"comm"),"ppid":int(tail[1]),"start_ticks":int(tail[19]),
            "session":int(tail[3]),"tty_nr":int(tail[4]),"uids":list(map(int,uids)),
            "cgroup":read_text(here/"cgroup")}


def dmi_identity():
    raw_vmx = bytes.fromhex("56 4d 50 52 1a 02 c2 dc 72 dd d2 74 02 16 e9 5b")
    info = {"vmx_uuid_bytes_hex":raw_vmx.hex(),"smbios_2_6_or_later_text":str(uuid.UUID(bytes_le=raw_vmx)),
            "raw_byte_order_text":str(uuid.UUID(bytes=raw_vmx))}
    product = checked(read_text,"/sys/class/dmi/id/product_uuid")
    info["kernel_product_uuid"] = product
    if isinstance(product,str):
        info["product_matches_mixed_endian_text"] = product.lower() == info["smbios_2_6_or_later_text"]
        info["product_matches_raw_order_text"] = product.lower() == info["raw_byte_order_text"]
    def type_one():
        with open("/sys/firmware/dmi/entries/1-0/raw","rb") as source:
            hdr = source.read(24)
        if len(hdr)!=24 or hdr[0]!=1 or hdr[1]<24:
            raise ValueError("SMBIOS type 1 lacks a 16-byte UUID field")
        return {"uuid_bytes_hex":hdr[8:24].hex(),"matches_vmx":hdr[8:24] == raw_vmx}
    info["type1"] = checked(type_one)
    return info


def ssh_connections(tuples):
    def endpoint(value):
        addr,port = value.split(":")
        data = bytes.fromhex(addr)
        if sys.byteorder == "little":
            data = b"".join(data[i:i+4][::-1] for i in range(0,len(data),4))
        ip = ipaddress.ip_address(data)
        return str(getattr(ip,"ipv4_mapped",None) or ip),int(port,16)
    rows = []
    for name in ("tcp","tcp6"):
        table = read_text("/proc/net/"+name,512*1024)
        for row in table.splitlines()[1:]:
            col=row.split()
            local,peer=endpoint(col[1]),endpoint(col[2])
            actual=f"{peer[0]} {peer[1]} {local[0]} {local[1]}"
            if actual in tuples:
                rows.append({"table":name,"local":local,"peer":peer,"state_hex":col[3],
                             "socket_inode":col[9],"socket_uid":col[7]})
    return rows


def transport():
    ancestry, tuples = [], []
    pid = os.getpid()
    while pid > 1 and len(ancestry) < 24:
        here = Path("/proc",str(pid))
        row = process(pid)
        ancestry.append(row)
        # Select the target SSH variable only. Never log unfiltered process environments.
        try:
            with (here/"environ").open("rb") as stream:
                env = stream.read(256*1024)
        except OSError as exc:
            row["ssh_variable_read_errno"] = exc.errno
            env = b""
        for part in env.split(b"\0"):
            if part.startswith(b"SSH_CONNECTION="):
                val = part.partition(b"=")[2].decode("ascii")
                if re.fullmatch(r"[0-9a-fA-F:.]+ [0-9]+ [0-9a-fA-F:.]+ 22", val) and val not in tuples:
                    tuples.append(val)
        pid = row["ppid"]
    journal = command(["/usr/bin/journalctl","-b","-u","ssh.service","-n","1","--no-pager",
                       "-o","json","--output-fields=SYSLOG_IDENTIFIER,_PID"])
    if journal["exit"] == 0 and journal["stdout"].startswith("{"):
        j = json.loads(journal["stdout"])
        journal["stdout"] = {k:j.get(k) for k in ("__CURSOR","__REALTIME_TIMESTAMP","__MONOTONIC_TIMESTAMP",
                                                   "_BOOT_ID","_PID","SYSLOG_IDENTIFIER")}
    return {"ancestry":ancestry,"ssh_connection":tuples,"matched_tcp_rows":checked(ssh_connections,tuples),
            "ssh_journal_tail":journal,
            "observed_condition":"Active preflight session; disconnection and future journal continuity are unmeasured."}


def gate_readback():
    auth = trusted_file(CFG/"stop-authority.json",True,65536)
    tag = auth["json"]["grant_uuid"]
    if str(uuid.UUID(tag)) != tag or auth["json"]["state_dir"] != str(STORE/("stop-grant-"+tag)):
        raise ValueError("Authority names a noncanonical state directory")
    state = STORE/("stop-grant-"+tag)
    files = {n:checked(trusted_file,state/n,True,65536) for n in ("claim.json","target.json")}
    p = files["target.json"].get("json",{}).get("process",{})
    cl = files["claim.json"].get("json",{})
    matches = {}
    for item,pid,ticks in (("registered_child",p.get("pid"),p.get("start_ticks")),
                           ("claim_driver",cl.get("driver_pid"),cl.get("driver_start_ticks"))):
        if type(pid) is int and pid > 0 and type(ticks) is int:
            try:
                # Only report whether the recorded process persists; omit reused-PID identity.
                tick = int(Path("/proc",str(pid),"stat").read_bytes().rsplit(b")",1)[1].split()[19])
                matches[item] = {"pid_exists":True,"start_ticks_match":tick==ticks}
            except FileNotFoundError:
                matches[item] = {"pid_exists":False,"start_ticks_match":False}
    return {"authority":auth,"state":metadata(state),"entries":entries(state),"records":files,
            "process_identity_readbacks":matches,"socket":checked(metadata,Path("/run/reef-g2b-stop.sock"))}


def system_units():
    units = {}
    fields = "Id,LoadState,ActiveState,SubState,MainPID,ControlGroup,FragmentPath,DropInPaths,Delegate,User,Group,CapabilityBoundingSet,ReadWritePaths,NoNewPrivileges,ProtectSystem,ProtectHome,RestrictAddressFamilies,Accept,Listen"
    for name in ("reef-g2b-resources.service","reef-g2b-stop.socket","reef-g2b-stop@dual-preflight-readback.service",
                 "ssh.service","systemd-journald.service"):
        v = command(["/usr/bin/systemctl","show","-p",fields,name])
        units[name] = {**v,"stdout":dict(x.split("=",1) for x in v["stdout"].splitlines() if "=" in x)}
    for op in ("list-units","list-unit-files"):
        units[op] = command(["/usr/bin/systemctl",op,"--no-legend","--no-pager","--all","reef*"])
    return units


def main():
    key = read_text("/etc/ssh/ssh_host_ed25519_key.pub").split()
    pin = "SHA256:"+base64.b64encode(hashlib.sha256(base64.b64decode(key[1],validate=True)).digest()).decode().rstrip("=")
    ident = {"hostname":socket.gethostname(),"host_key_type":key[0],"ssh_fingerprint":pin,
             "boot_id":read_text("/proc/sys/kernel/random/boot_id"),"collector_uids":os.getresuid(),
             "elevating_login":os.environ.get("SUDO_USER")}
    result["identity"] = ident
    if not (ident["hostname"]=="reef-core-01" and key[0]=="ssh-ed25519" and pin==PIN and
            os.getresuid()==(0,0,0) and ident["elevating_login"]=="reef-admin" and
            str(uuid.UUID(ident["boot_id"]))==ident["boot_id"]):
        raise ValueError("Live Reef identity/collector credential mismatch before collection")
    ident["dmi"] = checked(dmi_identity)
    ident["guest_dmi_product_uuid"] = ident["dmi"].get("kernel_product_uuid")
    dmi = ident["dmi"]
    if (dmi.get("type1", {}).get("matches_vmx") is False or
            (isinstance(ident["guest_dmi_product_uuid"], str) and
             not (dmi.get("product_matches_mixed_endian_text") or dmi.get("product_matches_raw_order_text")))):
        raise ValueError("Guest DMI UUID differs from the pinned VMX bytes")
    ident["kernel_release"] = os.uname().release
    ident["os_release"] = checked(read_text,"/etc/os-release")
    names = [p.split(":",1)[0] for p in read_text("/etc/passwd").splitlines() if p.startswith("reef")]
    result["principals"] = {n:checked(account,n) for n in sorted(names)}
    result["availability"] = {n:checked(uid_access,n) for n in ("reef-admin","reef-g2b")}
    result["gate"] = checked(gate_readback)
    result["units"] = checked(system_units)
    fields = ("MemTotal:","MemAvailable:","MemFree:","SwapTotal:","SwapFree:","CommitLimit:","Committed_AS:")
    result["host_resources"] = {"cpu_online":checked(read_text,"/sys/devices/system/cpu/online"),
        "cpu_affinity":sorted(os.sched_getaffinity(0)),"meminfo_kib":dict((s.split(":")[0],int(s.split()[1]))
         for s in read_text("/proc/meminfo").splitlines() if s.startswith(fields)),
        "kvm_device":checked(metadata,Path("/dev/kvm")),"kvm_module":checked(metadata,Path("/sys/module/kvm")),
        "qemu_version":checked(command,["/usr/bin/qemu-system-x86_64","--version"])}
    result["storage"] = {"store":checked(statfs,STORE),"runs":checked(statfs,STORE/"runs"),
        "mounted_store":checked(command,["/usr/bin/findmnt","-T",str(STORE),"-n","-o","TARGET,SOURCE,FSTYPE,MAJ:MIN"]),
        "projected_dual_commitments":"unknown"}
    dirlist = [CFG,CFG/"stop",STORE,STORE/"runs",BOOT]
    result["storage"]["directories"] = {str(p):checked(metadata,p) for p in dirlist}
    paths = [ROOT_CG, ROOT_CG/"system.slice", SERVICE_CG, HAB, HAB/"workload", HAB/"observer"]
    if HAB.is_dir():
        discovered = [p for p in HAB.iterdir() if p.is_dir() and p not in paths]
        paths.extend(sorted(discovered)[:32])
    result["groups"] = {str(p):checked(cgroup,p) for p in paths}
    files = [BOOT/"vmlinuz",BOOT/"initramfs.cpio",BOOT/"provenance.json",CFG/"setup-cgroup.py",
             *[CFG/"stop"/name for name in ("stop_gate.py","stop_target.py","stop_client.py","bindings.py",
                                            "lifecycle.py","observe.py","stop.py","bindings.stop.json")],
             *[SYSTEMD/name for name in ("reef-g2b-resources.service","reef-g2b-stop.socket","reef-g2b-stop@.service")]]
    result["files"] = {str(p):checked(trusted_file,p,p.name in ("bindings.stop.json","provenance.json")) for p in files}
    result["discovery"] = {str(path):checked(entries,path,prefix) for path,prefix in (
        (CFG,None),(CFG/"stop",None),(STORE,"g2c-dual"),(STORE/"boot",None),(Path("/etc"),"reef"),
        (Path("/opt"),"reef"),(Path("/usr/local/lib"),"reef"),(Path("/var/lib"),"reef"),(Path("/run"),"reef"),
        (SYSTEMD,"reef"),(Path("/run/systemd/system"),"reef"),(Path("/usr/lib/systemd/system"),"reef"))}
    result["transport"] = checked(transport)
    result["scope"] = "Read-only preflight snapshot. Directory and unit discovery are bounded to the listed namespaces."


if __name__ == "__main__":
    result = {"observed_start_ny":stamp(),"schema":"reef-dual-preflight-1"}
    try:
        main()
        rc = 0
    except Exception as error:
        result["collector_error"] = {"type":type(error).__name__,"detail":str(error)[:400]}
        rc = 2
    result["observed_end_ny"] = stamp()
    print(json.dumps(result,ensure_ascii=True,sort_keys=True,indent=2),flush=True)
    sys.exit(rc)
