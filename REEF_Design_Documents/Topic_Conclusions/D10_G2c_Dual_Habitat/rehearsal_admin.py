"""Install and arm one detached no-child service and export its sealed evidence."""

import base64
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import socket
import stat
import subprocess
import sys
import time
import uuid
from zipfile import ZipFile
from zoneinfo import ZoneInfo


BASE = Path("/var/lib/reef-g2c-dual/rehearsals")
BOOT = "55496689-b93a-4d71-8a00-9730dbb465c5"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
BIOS = "564d50521a02c2dc72ddd2740216e95b"
CLIENT = "192.168.184.1"
SERVER = "192.168.184.45"
PROGRAMS = {"rehearsal_service.py", "rehearsal_notice.py", "rehearsal_witness.py"}
NY = ZoneInfo("America/New_York")
MIB = 1024 * 1024


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stamp():
    return {"new_york": datetime.now(NY).isoformat(), "monotonic_ns": time.monotonic_ns(),
            "wall_ns": time.time_ns()}


def run_path(run_id):
    check(isinstance(run_id, str) and re.fullmatch("[0-9a-f]{32}", run_id)
          and uuid.UUID(hex=run_id).version == 4, "Invalid rehearsal run ID")
    return BASE / run_id


def identity(ssh_connection):
    uids = list(os.getresuid())
    check(uids == [0,0,0] and os.environ.get("SUDO_USER") == "reef-admin" and
          os.environ.get("SUDO_UID") == "1000" and pwd.getpwnam("reef-admin").pw_uid == 1000,
          "Unexpected setup credentials")
    check(isinstance(ssh_connection,str), "Missing transport identity")
    client, port, server, ssh_port = ssh_connection.split()
    check((client, server, ssh_port) == (CLIENT, SERVER, "22") and port.isdigit() and
          0 < int(port) < 65536, "Unexpected SSH endpoint")
    host = socket.gethostname()
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    key = Path("/etc/ssh/ssh_host_ed25519_key.pub").read_bytes().split()
    with open("/sys/firmware/dmi/entries/1-0/raw","rb") as source:
        bios = source.read(24)
    pin = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(key[1],validate=True)).digest()).decode().rstrip("=")
    check(host=="reef-core-01" and boot==BOOT and len(bios)==24 and bios[0]==1 and bios[1]>=24
          and bios[8:24].hex()==BIOS and key[0]==b"ssh-ed25519" and pin==PIN, "Reef identity differs")
    return {"hostname":host, "reef_boot":boot, "bios_bytes":BIOS, "ssh_fingerprint":pin,
            "sudo_user":"reef-admin", "sudo_uid":1000, "root_resuid":uids, "ssh_connection":ssh_connection}


def trusted_directory(path, *, private=False):
    for p in (*reversed(path.parents),path):
        st = p.lstat()
        check(stat.S_ISDIR(st.st_mode) and st.st_uid == st.st_gid == 0 and not st.st_mode & 0o022,
              "Untrusted directory: "+str(p))
    if private:
        check(stat.S_IMODE(st.st_mode)==0o700,"Unexpected protected directory mode")


def sync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def create(path, raw):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o400)
    with os.fdopen(fd,"wb") as out:
        out.write(raw)
        out.flush()
        os.fsync(fd)
    sync_dir(path.parent)


def read(path, cap):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as src:
        st=os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode & 0o022
              and st.st_nlink==1 and 0 <= st.st_size <= cap,"Unexpected protected file: "+str(path))
        data=src.read(cap+1)
        st2=path.lstat()
        check(len(data)==st.st_size and os.path.samestat(st,st2) and st2.st_ctime_ns==st.st_ctime_ns,
              "Unstable file: "+str(path))
        return data


def command(argv, limit=12):
    proc=subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, cwd="/",
                        env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LANG":"C","TZ":"America/New_York"},
                        timeout=limit)
    return {"argv":argv,"exit":proc.returncode,"stdout":proc.stdout.decode("utf-8","replace")[:65536],
            "stderr":proc.stderr.decode("utf-8","replace")[:4096], **stamp()}


def service_properties(unit, timeout=4):
    keys=("LoadState","ActiveState","SubState","MainPID","InvocationID","ControlGroup","Transient","Result",
          "Type","User","NoNewPrivileges","CapabilityBoundingSet","AmbientCapabilities","StandardInput","StandardOutput",
          "StandardError","RuntimeMaxUSec","MemoryMax","TasksMax","PrivateNetwork","ReadWritePaths")
    raw=command(["/usr/bin/systemctl","show",unit,"--property="+",".join(keys)],limit=timeout)
    values=dict(line.split("=",1) for line in raw["stdout"].splitlines() if "=" in line)
    return {"raw":raw,"values":values}


def service_argv(unit, run, *, check_actors=False):
    destination=run/("pre-admission" if check_actors else "evidence")
    properties=["Type=exec","User=root","Group=root","UMask=0077","WorkingDirectory=/",
                "StandardInput=null","StandardOutput=null","StandardError=null",
                "NoNewPrivileges=yes","ProtectSystem=strict","ProtectHome=yes",
                "ReadWritePaths="+str(destination),"ProtectKernelTunables=yes",
                "ProtectKernelModules=yes","ProtectControlGroups=yes","InaccessiblePaths=-/dev/kvm",
                "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK",
                "CapabilityBoundingSet=CAP_DAC_READ_SEARCH CAP_SYS_PTRACE CAP_SETUID CAP_SETGID CAP_SETPCAP",
                "AmbientCapabilities=CAP_SETUID",
                "Restart=no","KillMode=control-group","RuntimeMaxSec=75s","TimeoutStopSec=3s",
                "MemoryMax=256M","TasksMax=48","LimitCORE=0"]
    return ["/usr/bin/systemd-run","--system","--collect","--unit="+unit,"--slice=system.slice",
            *["--property="+value for value in properties],"--","/usr/bin/python3","-I","-B",
            str(run/"program/rehearsal_service.py"),str(run),*(["--check-actors"] if check_actors else [])]


def load_witness(run):
    # Python -I omits the executable's directory. This path was created root-private.
    sys.path.insert(0,str(run/"program"))
    import rehearsal_witness
    return rehearsal_witness


class RehearsalError(RuntimeError):
    def __init__(self, receipt, message):
        self.receipt=receipt
        super().__init__(message)


def actor_preflight(run, unit, argv, receipt):
    """Exercise the same actor credential drop with two local control-only actors."""
    folder=run/"pre-admission"
    out=receipt["actor_preflight"]={"unit":unit,"requested_argv":argv,"started":stamp(),"passed":False}
    path=folder/"actor-check.json"
    try:
        result=out["start_service"]=command(argv,limit=8)
        check(result["exit"]==0,"Service manager refused pre-admission unit")
        deadline=time.monotonic()+10
        while not path.exists() and time.monotonic()<deadline:
            time.sleep(.05)
        check(path.exists(),"Pre-admission actor receipt unavailable within bound")
        data=read(path,128*1024)
        out["raw_actor_check_b64"]=base64.b64encode(data).decode("ascii")
        out["raw_actor_check_sha256"]=sha(data)
        record=out["raw_actor_check"]=json.loads(data)
        props=out["unit_readback"]=service_properties(unit)
        values=props["values"]
        expected_cgroup="/system.slice/"+unit
        check(record.get("passed") is True and record.get("run_id")==run.name and record.get("unit")==unit
              and record.get("application_requests")==0 and set(record.get("actors",{}))=={"controller","echo"}
              and record.get("reaped")=={r:{"status":0,"forced":False} for r in record["actors"]},
              "Local actor pre-admission check failed")
        nobody=pwd.getpwnam("nobody")
        for role,ident in record["actors"].items():
            status=ident["status"]
            check(list(map(int,status["Uid"].split()))==[nobody.pw_uid]*4 and
                  list(map(int,status["Gid"].split()))==[nobody.pw_gid]*4 and
                  nobody.pw_uid!=0 and not status["Groups"].strip() and status["NoNewPrivs"]=="1"
                  and all(int(status[k],16)==0 for k in ("CapEff","CapPrm","CapInh","CapAmb","CapBnd"))
                  and ident["cgroup"]==["0::"+expected_cgroup] and ident["tty_nr"]==0
                  and not ident["ssh_environment_present"] and record["ready_receipts"][role]["scm_pid_uid_gid"]
                  ==[ident["pid"],nobody.pw_uid,nobody.pw_gid], "Ordinary actor readback differs")
        expected_caps={"cap_dac_read_search","cap_sys_ptrace","cap_setuid","cap_setgid","cap_setpcap"}
        check(values["ControlGroup"]==expected_cgroup and values["Transient"]=="yes" and values["ActiveState"]=="active" and
              values["NoNewPrivileges"]=="yes" and values["AmbientCapabilities"].lower()=="cap_setuid"
              and set(values["CapabilityBoundingSet"].lower().split())==expected_caps
              and int(values["MainPID"])>1 and len({a["pid"] for a in record["actors"].values()})==2
              and all(a["ppid"]==int(values["MainPID"]) for a in record["actors"].values()),
              "Pre-admission service properties or parentage differ")
        out["passed"]=True
    except Exception as exc:
        out["error"]=repr(exc)
        if "unit_readback" not in out:
            try:
                out["unit_readback"]=service_properties(unit)
            except subprocess.SubprocessError as diagnostic:
                out["unit_readback_error"]=repr(diagnostic)
        try:
            out["unit_journal"]=command(["/usr/bin/journalctl","-b","-u",unit,"--no-pager","-n","25","-o","short-monotonic"],limit=3)
        except subprocess.SubprocessError as diagnostic:
            out["unit_journal_error"]=repr(diagnostic)
        raise
    finally:
        out["ended"]=stamp()
        create(folder/"observed.json",(json.dumps({"run_id":run.name,"observed":out["ended"]})+"\n").encode())


def arm(run_id, sources, ssh_connection, notice):
    """Arm only a fresh service. A retry of the same ID cannot dispatch again."""
    run=run_path(run_id)
    unit="reef-offline-rehearsal-"+run_id+".service"
    preflight_unit="reef-actor-preflight-"+run_id+".service"
    receipt={"run_id":run_id,"unit":unit,"run_path":str(run),"started":stamp(),"ready_to_disconnect":False}
    started=False
    try:
        receipt["root_identity"]=identity(ssh_connection)
        check(isinstance(notice,dict) and set(notice)=={"port","key_hex"} and type(notice["port"])==int
              and 1024 <= notice["port"] <= 65535 and re.fullmatch("[0-9a-f]{64}",notice["key_hex"]),
              "Unexpected notice binding")
        check(set(sources)==PROGRAMS,"Unexpected service source set")
        files={}
        for name, obj in sources.items():
            if isinstance(obj,str):
                data=obj.encode("utf-8")
            else:
                data=base64.b64decode(obj["data"],validate=True)
                check(sha(data)==obj["sha256"],"Source digest mismatch: "+name)
            check(0<len(data)<=256*1024,"Unexpected source size")
            compile(data,name,"exec")
            files[name]=data
        trusted_directory(BASE.parent)
        BASE.mkdir(mode=0o700,exist_ok=True)
        trusted_directory(BASE,private=True)
        run.mkdir(mode=0o700)
        trusted_directory(run,private=True)
        for sub in ("program","pre-admission","evidence"):
            (run/sub).mkdir(mode=0o700)
        sync_dir(BASE)
        for name,data in files.items():
            dest=run/"program"/name
            create(dest,data)
            check(read(dest,len(data))==data,"Deployed source differs: "+name)
        receipt["source_sha256"]={name:sha(data) for name,data in files.items()}
        binding=load_witness(run).bind_setup(ssh_connection)
        receipt["binding"]=binding
        argv=service_argv(unit,run)
        preflight_argv=service_argv(preflight_unit,run,check_actors=True)
        plan={"run_id":run_id,"unit":unit,"preflight_unit":preflight_unit,"binding":binding,"reef_boot":BOOT,
              "client_ip":CLIENT,"notice":notice,"armed":stamp(),"runtime_bound_s":75,
              "offline_dwell_s":5,"source_sha256":receipt["source_sha256"],"service_argv":argv,
              "preflight_service_argv":preflight_argv}
        create(run/"plan.json",(json.dumps(plan,sort_keys=True,indent=2)+"\n").encode())
        sync_dir(run)
        actor_preflight(run,preflight_unit,preflight_argv,receipt)
        result=receipt["start_service"]=command(argv,limit=8)
        check(result["exit"]==0,"Service manager refused start")
        started=True
        end=time.monotonic()+15
        ready_path=run/"evidence/ready.json"
        while not ready_path.exists() and time.monotonic()<end:
            if (run/"evidence/seal.json").exists():
                break
            time.sleep(.08)
        ready=json.loads(read(ready_path,128*1024))
        props=service_properties(unit)
        receipt.update(ready=ready,unit_readback=props)
        v=props["values"]
        shared=("Type","User","NoNewPrivileges","CapabilityBoundingSet","AmbientCapabilities","StandardInput",
                "StandardOutput","StandardError","RuntimeMaxUSec","MemoryMax","TasksMax","PrivateNetwork")
        preflight=receipt["actor_preflight"]["unit_readback"]["values"]
        check(all(v[k]==preflight[k] for k in shared),"Measured security or resource settings differ from pre-admission")
        check(ready["run_id"]==run_id and ready["unit"]==unit and ready["boot_id"]==BOOT
              and 1<int(ready["service_pid"])==int(v["MainPID"]) and v["ActiveState"]=="active"
              and v["ControlGroup"]=="/system.slice/"+unit and v["Transient"]=="yes",
              "Readiness or detached service readback disagreed")
        receipt.update(ready_to_disconnect=True, returned=stamp(),
                       reconnect_gate="A valid post-seal notice matching the run and archive digest.")
        return receipt
    except Exception as exc:
        receipt.update(error=repr(exc),ended=stamp())
        if started:
            receipt["end_unit"]=service_properties(unit)
            receipt["unit_journal"]=command(["/usr/bin/journalctl","-b","-u",unit,"--no-pager","-n","40","-o","short-monotonic"])
            for name in ("ready.json","seal.json","coverage.json"):
                try:
                    receipt["diagnostic_"+name]=json.loads(read(run/"evidence"/name,128*1024))
                except (FileNotFoundError,ValueError):
                    pass
        raise RehearsalError(receipt, str(exc)) from exc


def verified_archive(evidence, raw, seal):
    manifest_name="payload-manifest.json"
    with ZipFile(io.BytesIO(raw)) as archive:
        entries=archive.infolist()
        names={entry.filename for entry in entries}
        check(len(names)==len(entries) and 2<=len(entries)<=64 and
              sum(entry.file_size for entry in entries)<=12*MIB,"Unexpected archive bounds")
        check(all(PurePosixPath(n).name==n and re.fullmatch(r"[a-zA-Z0-9_.-]+",n) and
                  n not in (".","..") for n in names),"Unexpected payload member path")
        body=archive.read(manifest_name)
        check(read(evidence/manifest_name,MIB)==body,"External and embedded manifest differ")
        manifest=json.loads(body)
        files=manifest["files"]
        check(manifest["algorithm"]=="SHA-256" and names==set(files)|{manifest_name} and
              seal["payload_count"]==len(files),"Payload manifest differs")
        for entry in entries:
            name=entry.filename
            if name==manifest_name:
                continue
            data=archive.read(entry)
            check({"bytes":len(data),"sha256":sha(data)}==files[name] and
                  read(evidence/name,12*MIB)==data,"Sealed payload differs: "+name)
    return sha(body)


def collect(run_id, ssh_connection, expected_sha256=None):
    """Read the locally sealed artifacts and separately attribute the collection login."""
    started=stamp()
    bound=identity(ssh_connection)
    run=run_path(run_id)
    evidence=run/"evidence"
    for path in (run,run/"program",evidence):
        trusted_directory(path,private=True)
    plan=json.loads(read(run/"plan.json",512*1024))
    check(plan["run_id"]==run_id and plan["reef_boot"]==BOOT and set(plan["source_sha256"])==PROGRAMS,
          "Unexpected protected run plan")
    for name,digest in plan["source_sha256"].items():
        check(sha(read(run/"program"/name,256*1024))==digest,"Installed program differs: "+name)
    sidecars={name:read(evidence/name,8*MIB) for name in
              ("seal.json","coverage.json","tail.jsonl","evidence.sha256","payload-manifest.json")}
    seal=json.loads(sidecars["seal.json"])
    coverage=json.loads(sidecars["coverage.json"])
    check(seal["run_id"]==coverage["run_id"]==run_id and seal["boot_id"]==coverage["boot_id"]==BOOT,
          "Seal or final observation belongs to a different run")
    raw=read(evidence/"evidence.zip",12*MIB)
    digest=sha(raw)
    check(expected_sha256 is None or expected_sha256==digest,"Archive differs from the post-seal notice")
    check(seal["archive_bytes"]==len(raw) and seal["archive_sha256"]==coverage["archive_sha256"]==digest
          and sha(sidecars["seal.json"])==coverage["seal_sha256"]
          and sha(sidecars["tail.jsonl"])==coverage["tail_sha256"]
          and sidecars["evidence.sha256"]==(digest+"  evidence.zip\n").encode("ascii"),
          "External seal, tail, sidecar or archive differs")
    manifest_hash=verified_archive(evidence,raw,seal)
    # A valid original seal can still contain a failed trial. Transfer that evidence
    # even when the new login's journal or full process attribution is unavailable.
    transport={"ssh_connection":ssh_connection,"observed":stamp(),"status":"insufficient evidence"}
    try:
        witness=load_witness(run)
        new_binding=witness.bind_setup(ssh_connection)
        accepted=new_binding["authenticated_journal_entry"]
        auth_ns=int(accepted["__MONOTONIC_TIMESTAMP"])*1000
        end_ns=coverage["coverage_ended"]["monotonic_ns"]
        transport.update(binding=new_binding,auth_journal_monotonic_ns=auth_ns,
                         signed_notice_digest_supplied=expected_sha256 is not None,
                         original_and_collection_auth_distinct=(
                             plan["binding"]["authenticated_journal_entry"]["__CURSOR"]!=accepted["__CURSOR"]),
                         auth_after_local_seal=auth_ns>coverage["local_seal_complete"]["monotonic_ns"],
                         auth_after_final_coverage=auth_ns>end_ns)
        # Anchor at the previously authenticated setup login so that a second login
        # between acceptance and initial witness arming also remains visible.
        old=plan["binding"]
        old_accept=old["authenticated_journal_entry"]["__CURSOR"]
        all_rows=witness.read_journal(BOOT,old_accept)
        transport["journal_after_original_auth"]=all_rows
        cursors=[row["__CURSOR"] for row in all_rows]
        check(len(cursors)==len(set(cursors)) and accepted["__CURSOR"] in cursors,
              "Authenticated collection missing from the retained setup journal range")
        anchor=old["journal_anchor"]["__CURSOR"]
        pos=-1 if anchor==old_accept else cursors.index(anchor)
        after_anchor=all_rows[pos+1:]
        transport["journal_after_setup_anchor"]=after_anchor
        through_auth=all_rows[:cursors.index(accepted["__CURSOR"])+1]
        auth=[row for row in through_auth if str(row.get("MESSAGE","")).startswith("Accepted ")]
        transport["subsequent_auth_cursors_through_collection"]=[r["__CURSOR"] for r in auth]
        transport["first_subsequent_auth_is_collection"]=len(auth)==1 and auth[0]["__CURSOR"]==accepted["__CURSOR"]
        transport["potential_journal_loss"]=[row for row in through_auth if
            row.get("_COMM","").startswith("systemd-journal") and
            re.search(r"suppress|dropped|missed|corrupt|truncat|failed to (?:write|rotate)",
                      str(row.get("MESSAGE","")),re.I)]
        last=coverage["last_witness"]["journal_cursor"]
        tail=witness.read_journal(BOOT,last)
        transport["journal_after_final_witness_cursor"]=tail
        transport["journal_ranges_observed"]=stamp()
        visible=[row["__CURSOR"] for row in tail]
        check(accepted["__CURSOR"] in visible,"Collection authentication absent from post-seal journal tail")
        seal_ns=coverage["local_seal_complete"]["monotonic_ns"]
        transport["post_witness_entries_at_or_before_seal"]=[
            row for row in tail if int(row["__MONOTONIC_TIMESTAMP"])*1000<=seal_ns]
        if (transport["original_and_collection_auth_distinct"] and transport["auth_after_final_coverage"]
                and transport["first_subsequent_auth_is_collection"] and not transport["potential_journal_loss"]
                and not transport["post_witness_entries_at_or_before_seal"]):
            transport["status"]="observed"
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        transport["uncertainty"]=repr(exc)
    return {"run_id":run_id,"unit":plan["unit"],"root_identity":bound,
            "started":started,"ended":stamp(),"collection_transport":transport,
            "archive_b64":base64.b64encode(raw).decode("ascii"),"archive_bytes":len(raw),
            "archive_sha256":digest,"payload_manifest_sha256":manifest_hash,
            "sidecars":{name:{"bytes":len(data),"sha256":sha(data),
                              "data":base64.b64encode(data).decode("ascii")} for name,data in sidecars.items()}}
