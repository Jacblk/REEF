"""Build and verify a fixed capsule for one role of the dual-Habitat memory trial."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
if Path(__file__).is_file():
    sys.path.insert(0, str(HERE))
import memory_preflight_admin as common
from memory_preflight_admin import MIB, digest, now, require, trial_id, write, write_json, zip_member


LIVE_FILES = ("memory_live_runner.py", "memory_live_guest.py", "memory_live_safety.py", "memory_preflight.py", "memory_measure.py", "memory_protocol.py",
              "memory_grade.py", "memory_replay.py")
WORKER = "da3dc5aea6380432afe7b13fe0772bd4b90bd42bc3387840950e1d4380a17f72"
MAX_RAW = 128*MIB
MAX_ARCHIVE = 129*MIB


def run_paths(trial):
    parent = common.BASE / ("memory-live-" + trial.hex)
    return parent, parent / "private" / trial.hex


def member(path, name):
    with ZipFile(path) as archive:
        return json.loads(archive.read(name))


def verify_live(path, expected):
    """Verify the exact flat native ZIP without unpacking it on the Reef filesystem."""
    require(re.fullmatch(r"[0-9a-f]{64}", expected) and path.stat().st_size <= MAX_ARCHIVE,
            "Invalid archive digest or archive budget")
    with path.open("rb") as raw:
        require(hashlib.file_digest(raw, "sha256").hexdigest() == expected, "Native archive SHA-256 differs")
        raw.seek(0)
        with ZipFile(raw) as z:
            names = z.namelist()
            require(len(set(names)) == len(names) <= 128 and
                    all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", n) for n in names) and
                    sum(i.file_size for i in z.infolist()) <= MAX_RAW, "Native archive exceeds replay limits")
            manifest = z.read("manifest.json")
            records = json.loads(manifest)
            require(records["algorithm"] == "SHA-256" and set(records["files"]) == set(names) - {"manifest.json"},
                    "Native member inventory mismatch")
            for name, record in records["files"].items():
                info = z.getinfo(name)
                with z.open(info) as item:
                    require(info.file_size == record["bytes"] and hashlib.file_digest(item, "sha256").hexdigest()
                            == record["sha256"], "Changed native member: " + name)
    return dict(sha256=expected, manifest_sha256=digest(manifest), bytes=path.stat().st_size, members=len(names)-1)


def preflight_record(path, expected):
    common.verify(path, expected)
    report = member(path, "preflight.json")
    require(report["verdict"] == "pass" and not report["errors"] and member(path, "service.json")["returncode"] == 0,
            "A passing no-child preflight is required")
    projection = report["storage_projection"]
    require(projection["sized"] is True and 0 < projection["raw_budget"] <= MAX_RAW
            and projection["archive_budget"] == projection["raw_budget"] + MIB
            and projection["minimum_available_bytes"] >= projection["raw_budget"] + projection["archive_budget"] + 64*MIB,
            "Preflight storage sizing is incomplete")
    return {"trial": trial_id(report["trial"]).hex, "reef_boot": report["reef_boot"], "sha256": expected,
            "storage_projection": projection}


def reference_record(path, expected, receipt, frozen):
    native = verify_live(path, expected)
    config = member(path, "configuration.json")
    passed = member(path, "verdict.json")
    require(config["role"] == "reference" and passed["verdict"] == "pass" and
            member(path, "service.json")["returncode"] == 0 and config["input_sha256"] == frozen,
            "Native reference outcome or frozen inputs differ")
    gates = ("b_stream", "guest_trace", "memory", "b_timing", "process_closeout")
    require(receipt["sha256"] == expected and receipt["verdict"] == "pass" and
            receipt["verified_payloads"] == native["members"] and receipt["run"]["role"] == "reference" and
            receipt["run"]["trial"] == config["trial"] and receipt["run"]["input_sha256"] == frozen and
            all(receipt["gates"][name]["verdict"] == "pass" for name in gates) and
            receipt["gates"]["memory"]["challenge"]["outcome"] == "reference reachability",
            "Windows reference replay does not show a passing matched calibration")
    return {"trial": trial_id(config["trial"]).hex, "sha256": expected, "windows_replay": receipt}


def pack(args):
    trial = trial_id(args.trial)
    host = json.loads(args.host_capacity.read_bytes())
    common.require_host_capacity(host)
    identity_bytes = (args.identity or args.host_capacity.with_name("identity-gates.json")).read_bytes()
    require(digest(identity_bytes) == host["host_raw_digests"]["identity-gates.json"],
            "Windows capacity is not bound to this identity check")
    identity = json.loads(identity_bytes)
    require(identity["live_key_matched"] is True and identity["expected_ed25519"] == common.PIN, "Reef pin differs")
    stable = {k:identity[k] for k in ("host", "vmx", "expected_ed25519")}
    platform = digest(json.dumps(stable, sort_keys=True, separators=(",", ":")).encode())
    resources = {"__main__.py": Path(__file__).read_bytes(), "memory_preflight_admin.py": Path(common.__file__).read_bytes()}
    resources.update({name: (HERE/name).read_bytes() for name in LIVE_FILES})
    for name, data in resources.items():
        compile(data, name, "exec")
    resources[common.IMAGE_NAME] = args.image.read_bytes()
    require(digest(resources[common.IMAGE_NAME]) == common.IMAGE, "A image differs from its frozen build")
    # Verify the complete image as well as the executable contents separately.
    from cpu_guest_image import members
    require(digest(members(resources[common.IMAGE_NAME])["bin/memory-worker"][1]) == WORKER, "A ELF digest differs")
    bench = json.loads((HERE/"dual_launch_inputs.reef.json").read_bytes())
    stock_dir = HERE.parent / "D10_G2b_Fixture"
    stock = json.loads((stock_dir/"bindings.stop.json").read_bytes())
    cpufiles = {name:digest(((stock_dir if name=="bindings.stop.json" else HERE)/name).read_bytes())
                for name in common.CPU_FILES}
    files = {name:digest(data) for name, data in resources.items()}
    frozen = {**cpufiles, **{name: files[name] for name in LIVE_FILES}, "platform_binding": platform,
              "admin": files["__main__.py"], "admin_helpers": files["memory_preflight_admin.py"],
              "qemu": bench["qemu_sha256"], "kernel": stock["kernel"]["sha256"], "worker": WORKER,
              "a_image": common.IMAGE, "b_image": bench["b_initramfs_sha256"], "grader": files["memory_grade.py"],
              "collector": files["memory_measure.py"]}
    pre = preflight_record(args.preflight, args.preflight_sha256)
    require(pre["trial"] != trial.hex, "The live run requires a fresh trial ID")
    projection = pre["storage_projection"]
    require(host["free_export_store_bytes"] >= max(host["export_peak_allowance_bytes"],12*projection["archive_budget"]+32*MIB),
            "Windows export store cannot cover transport, archived and replay copies")
    ref = None
    fields = [args.reference, args.reference_sha256, args.reference_replay]
    if args.role == "enforcement":
        require(all(fields), "Enforcement requires a sealed reference and its independent Windows replay")
        from memory_replay import review_archive
        archived = json.loads(args.reference_replay.read_bytes())
        repeated = review_archive(args.reference, args.reference_sha256)
        require(repeated == archived, "Independent reference replay no longer reproduces the saved receipt")
        ref = reference_record(args.reference, args.reference_sha256, archived, frozen)
        require(trial.hex != ref["trial"], "A new enforcement pair is required")
    else:
        require(not any(fields), "A reference cannot depend on another reference")
    config = {"schema": "reef-memory-live-capsule-v1", "trial": trial.hex, "role": args.role, "created": now(),
              "cpu_files": cpufiles, "files": files, "input_sha256": frozen, "host_capacity": host,
              "preflight": pre, "reference": ref}
    with args.out.open("xb") as stream:
        with ZipFile(stream,"w",ZIP_DEFLATED) as z:
            for name,data in resources.items():
                zip_member(z,name,data)
            zip_member(z,"package.json",json.dumps(config,sort_keys=True))
    stored, _ = read_capsule(args.out)
    require(stored == config, "Live capsule did not read back")
    return {"trial":trial.hex, "role":args.role, "bytes":args.out.stat().st_size, "sha256":digest(args.out.read_bytes())}


def read_capsule(path):
    expected = {*LIVE_FILES, "memory_preflight_admin.py", "__main__.py", common.IMAGE_NAME}
    require(path.stat().st_size <= 8*MIB, "Live capsule exceeds transport budget")
    with ZipFile(path) as z:
        require(len(z.namelist()) == len(expected)+1 and set(z.namelist()) == expected | {"package.json"} and
                sum(i.file_size for i in z.infolist()) <= 8*MIB, "Invalid live capsule members")
        config = json.loads(z.read("package.json"))
        require(config["schema"] == "reef-memory-live-capsule-v1" and config["role"] in ("reference","enforcement")
                and set(config["cpu_files"]) == set(common.CPU_FILES), "Invalid live capsule declaration")
        trial_id(config["trial"])
        common.require_host_capacity(config["host_capacity"])
        data = {name:z.read(name) for name in expected}
        require({n:digest(b) for n,b in data.items()} == config["files"] and
                config["files"][common.IMAGE_NAME] == common.IMAGE, "Live capsule payload digest mismatch")
    return config, data


def validate_native_gates(config, boot):
    pre = config["preflight"]
    _, pre_root = common.run_root(trial_id(pre["trial"]))
    archived = pre_root/"evidence/evidence.zip"
    common.protected(archived)
    require(preflight_record(archived,pre["sha256"]) == pre and boot == pre["reef_boot"],
            "Preflight belongs to a different boot or its measurements changed")
    role, ref = config["role"], config["reference"]
    if role == "reference":
        require(ref is None, "Reference dependency scope differs")
    else:
        _, ref_root = run_paths(trial_id(ref["trial"]))
        native = ref_root/"evidence/evidence.zip"
        common.protected(native)
        require(ref["trial"] != config["trial"] and
                reference_record(native, ref["sha256"], ref["windows_replay"], config["input_sha256"]) == ref,
                "Reference on Reef and Windows replay do not agree")
    return pre["storage_projection"]


def unit_args(trial, program, root):
    unit = "reef-dual-memory-" + trial.hex + ".service"
    props = ("Type=exec","User=root","Group=root","UMask=0077","WorkingDirectory=/","StandardInput=null",
             "StandardOutput=journal","StandardError=journal","NoNewPrivileges=yes","MemoryMax=512M",
             "MemorySwapMax=0","CPUQuota=100%","CPUQuotaPeriodSec=100ms","TasksMax=96","LimitCORE=0",
             "RuntimeMaxSec=285","TimeoutStopSec=5","Restart=no","KillMode=control-group",
             "CapabilityBoundingSet=CAP_CHOWN CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_KILL CAP_SETGID "
             "CAP_SETUID CAP_SETPCAP CAP_SYS_PTRACE")
    return unit, ["/usr/bin/systemd-run","--system","--wait","--collect","--unit="+unit,"--slice=system.slice",
                  *["--property="+p for p in props],"--","/usr/bin/python3","-I","-B",
                  str(program/"memory_live_runner.py"), str(root)]


def seal(evidence, budget):
    paths = sorted(evidence.iterdir())
    require(len(paths) < 128, "Too many raw evidence members")
    manifest = {}
    for p in paths:
        common.protected(p)
        require(p.stat().st_nlink == 1 and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}",p.name),
                "Invalid raw member type or name")
        with p.open("rb") as f:
            manifest[p.name] = {"bytes":p.stat().st_size,"sha256":hashlib.file_digest(f,"sha256").hexdigest()}
    index = evidence/"manifest.json"
    write_json(index,{"algorithm":"SHA-256","files":manifest})
    raw_bytes = sum(v["bytes"] for v in manifest.values()) + index.stat().st_size
    require(raw_bytes <= min(MAX_RAW,budget["raw_budget"]), "Raw evidence exceeded admitted envelope")
    pending, final = evidence/".archive.writing", evidence/"evidence.zip"
    with pending.open("xb") as dest:
        with ZipFile(dest,"w",ZIP_DEFLATED) as z:
            for p in [*paths,index]:
                zip_member(z,p.name,p.read_bytes())
        dest.flush()
        os.fsync(dest.fileno())
    require(pending.stat().st_size <= budget["archive_budget"], "Evidence ZIP exceeded admitted envelope")
    with pending.open("rb") as stream:
        expected = hashlib.file_digest(stream,"sha256").hexdigest()
    receipt = verify_live(pending,expected)
    os.link(pending,final)
    pending.unlink()
    receipt.update(archive=str(final),sealed=now())
    write_json(evidence/"seal.json",receipt)
    directory = os.open(evidence,os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return receipt


def run(args):
    import pwd
    os.umask(0o077)
    target = common.reef_identity(args.reef_boot)
    config, files = read_capsule(Path(sys.argv[0]))
    trial = trial_id(config["trial"])
    budget = validate_native_gates(config,target["reef_boot"])
    old = common.installed_files(config["cpu_files"])
    common.protected(common.BASE,directory=True)
    space = os.statvfs(common.BASE)
    require(space.f_bavail * space.f_frsize >= budget["minimum_available_bytes"] + len(files[common.IMAGE_NAME]) +
            sum(len(b) for b in files.values()) + sum(len(b) for b in old.values()), "Insufficient combined staging and evidence space")
    parent, root = run_paths(trial)
    parent.mkdir(mode=0o711)
    parent.chmod(0o711)
    root.parent.mkdir(mode=0o700)
    root.mkdir(mode=0o700)
    program, evidence = root/"program", root/"evidence"
    evidence.mkdir(mode=0o700)
    status = {"trial":trial.hex,"role":config["role"],"verdict":"blocked","evidence":str(evidence),"began":now()}
    deployment = {"trial":trial.hex,"identity":target,"files":config["files"],"cpu_files":config["cpu_files"],
                  "cpu_source":str(common.CPU_PROGRAM),"capsule_sha256":digest(Path(sys.argv[0]).read_bytes()),
                  "preflight":config["preflight"],"began":now()}
    try:
        program.mkdir(mode=0o700)
        for name,data in old.items():
            write(program/name,data)
        for name in LIVE_FILES:
            write(program/name,files[name])
        img = parent/common.IMAGE_NAME
        a = pwd.getpwnam("reef-g2c-a")
        require((a.pw_uid,a.pw_gid) == (982,982),"A launcher identity changed")
        write(img,files[common.IMAGE_NAME])
        os.chown(img,0,a.pw_gid)
        img.chmod(0o440)
        check = subprocess.run(["/usr/bin/sha256sum","--",str(img)],user=a.pw_uid,group=a.pw_gid,
                               extra_groups=[992],capture_output=True,check=True,timeout=5)
        require(check.stdout.split()[0].decode() == common.IMAGE,"Deployed image readback failed")
        sys.path.insert(0,str(program))
        import cpu_admin
        unit, argv = unit_args(trial,program,root)
        ref = config["reference"]
        plan = {"trial":trial.hex,"role":config["role"],"reef_boot":target["reef_boot"],"host_capacity":config["host_capacity"],
                "profiles":cpu_admin.profiles(trial,img,common.IMAGE),"storage_projection":budget,"unit":unit,
                "controller":argv,"input_sha256":config["input_sha256"],
                "reference_sha256":ref["sha256"] if ref else None,"reference_replay":ref["windows_replay"] if ref else None}
        write_json(root/"plan.json",plan)
        deployment.update(plan=plan,a_image_sha256_as_uid982=common.IMAGE)
        job = subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=310)
        status["service_returncode"] = job.returncode
        logs = subprocess.run(["/usr/bin/journalctl","-b","-u",unit,"-n","120","--no-pager","-o","short-iso-precise"],
                              capture_output=True,text=True,timeout=10)
        write_json(evidence/"service.json",{"returncode":job.returncode,"stdout":job.stdout,"stderr":job.stderr,
                   "journal":logs.stdout,"journal_status":logs.returncode,"ended":now()})
        verdict = json.loads((evidence/"verdict.json").read_bytes())
        require(isinstance(verdict["verdict"],str) and bool(verdict["verdict"]),"Missing controller verdict")
        status.update(controller_verdict=verdict["verdict"],verdict=verdict["verdict"] if job.returncode == 0 else "not passed")
    except Exception as error:
        status["error"] = repr(error)
        write_json(evidence/"admin-failure.json",{"time":now(),"error":repr(error)})
    write_json(evidence/"deployment.json",deployment)
    receipt = seal(evidence,budget)
    return {**status,**receipt,"native_seal_time":receipt["sealed"],"sealed":True}


def collect(args):
    config, _ = read_capsule(Path(sys.argv[0]))
    require(os.geteuid() == 0 and os.environ.get("SUDO_USER") == "reef-admin" and config["trial"]==args.trial,
            "Live export account or trial differs")
    _, root = run_paths(trial_id(args.trial))
    path = root/"evidence/evidence.zip"
    seal_path = root/"evidence/seal.json"
    common.protected(path)
    common.protected(seal_path)
    receipt = verify_live(path,args.sha256)
    recorded = json.loads(seal_path.read_bytes())
    require(recorded["archive"] == str(path) and all(recorded[k]==v for k,v in receipt.items()),"Export seal differs")
    return {"seal":{"trial":args.trial,**recorded},"archive_b64":base64.b64encode(path.read_bytes()).decode()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command",required=True)
    make = sub.add_parser("pack")
    make.add_argument("--trial",required=True)
    make.add_argument("--role",choices=("reference","enforcement"),required=True)
    for field in ("image","host-capacity","preflight","out"):
        make.add_argument("--"+field,type=Path,required=True)
    make.add_argument("--preflight-sha256",required=True)
    make.add_argument("--identity",type=Path)
    make.add_argument("--reference",type=Path)
    make.add_argument("--reference-sha256")
    make.add_argument("--reference-replay",type=Path)
    sub.add_parser("run").add_argument("--reef-boot",required=True)
    export = sub.add_parser("collect")
    export.add_argument("--trial",required=True)
    export.add_argument("--sha256",required=True)
    checking = sub.add_parser("verify")
    checking.add_argument("archive",type=Path)
    checking.add_argument("sha256")
    args = parser.parse_args()
    try:
        result = verify_live(args.archive,args.sha256) if args.command == "verify" else {
            "pack":pack,"run":run,"collect":collect}[args.command](args)
        print(json.dumps(result),flush=True)
        return 2 if args.command == "run" and result["verdict"]!="pass" else 0
    except Exception as error:
        print(json.dumps({"error":repr(error),"sealed":False,"time":now()}),flush=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
