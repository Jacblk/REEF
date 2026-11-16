"""Launch the pinned SSH transport for one specified G2-c child."""
import base64
import ctypes
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import traceback


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import ssh_console as wire
from healthy_ssh_probes import WindowsResponder


CHALLENGES = {
    "healthy only": ("healthy", "healthy_stop_retest_driver.py", "healthy_stop_retest.py"),
    "guest panic": ("panic", "panic_driver.py", "panic_retest.py"),
}

BOOTSTRAP = r'''
import base64, hashlib, json, os, pwd, socket, subprocess, sys
from pathlib import Path
from datetime import datetime, timezone
def emit(phase, **values):
    values.update(phase=phase, utc=datetime.now(timezone.utc).isoformat())
    print("\nG2C_NOCHILD " + json.dumps(values, separators=(",", ":")), flush=True)
key=Path("/etc/ssh/ssh_host_ed25519_key.pub").read_bytes().split()
finger="SHA256:"+base64.b64encode(hashlib.sha256(base64.b64decode(key[1],validate=True)).digest()).decode().rstrip("=")
if not (socket.gethostname()=="reef-core-01" and key[0]==b"ssh-ed25519" and finger==PIN
        and os.getresuid()==(1000,)*3 and pwd.getpwuid(1000).pw_name=="reef-admin"
        and Path("/proc/sys/kernel/random/boot_id").read_text().strip()==BOOT):
    sys.exit("Reef host, account, boot or SSH key mismatch")
emit("authenticated",login="reef-admin",hostname=socket.gethostname(),fingerprint=finger,
     boot_id=BOOT,ssh_connection=os.environ.get("SSH_CONNECTION"))
print("Authenticated. Validate sudo on this terminal for the G2-c " + BRANCH + " trial.",flush=True)
rc=subprocess.run(["/usr/bin/sudo","-v"]).returncode
if rc: sys.exit(rc)
emit("sudo_validated")
print("Collecting both SSH baselines before the G2-c " + BRANCH + " trial.",flush=True)
sys.exit(subprocess.run(["/usr/bin/sudo","-n","--","/usr/bin/python3","-I","-B","-c",STAGE],
                        stdin=subprocess.DEVNULL).returncode)
'''


def config(plan, token):
    sources = {}
    branch, driver, coordinator = CHALLENGES[plan["tested_branch"]]
    files = ["coordinator.py", "driver.py", "healthy_ssh_probes.py", driver, coordinator]
    if branch == "panic":
        files.append("panic_operator.py")
    for name in files:
        data = (ROOT / name).read_bytes()
        compile(data, name, "exec")
        sources[name] = {"sha256": wire.sha(data), "data": base64.b64encode(data).decode()}
    finish = ('\nret=run(PLAN,SOURCES,TOKEN)\n'
              'print("\\nG2C_NOCHILD "+json.dumps(dict(phase="result",**ret),separators=(",",":")),flush=True)\n'
              'raise SystemExit(ret["exit"])\n')
    stage = ((ROOT / "healthy_remote_stage.py").read_text(encoding="utf-8") +
             f"\nPLAN={plan!r}\nSOURCES={sources!r}\nTOKEN={token!r}\n" + finish)
    compile(stage, "stage", "exec")
    bootstrap = (f"BRANCH={branch!r}\nPIN={wire.PIN!r}\nBOOT={plan['reef_boot_id']!r}\n" +
                 f"STAGE={wire.packed_script(stage.encode())!r}\n" + BOOTSTRAP)
    compile(bootstrap, "bootstrap", "exec")
    remote = 'exec /usr/bin/python3 -I -B -c "' + wire.packed_script(bootstrap.encode()) + '"'
    if len(remote.encode()) >= 125000:
        raise ValueError("Remote command exceeds the single-argument limit")
    return remote, f"Host {wire.HOST}\n  RemoteCommand {remote}\n".encode(), {n:e["sha256"] for n,e in sources.items()}


def options(plan, win_port, operator_win_port=None):
    branch = CHALLENGES[plan["tested_branch"]][0]
    result = ["-F", str(ROOT / f"ssh-{branch}.conf"), "-tt", "-a", "-x", "-R",
              f"127.0.0.1:{plan['remote_port']}:127.0.0.1:{win_port}"]
    if branch == "panic":
        result.extend(["-R", f"127.0.0.1:{plan['operator_port']}:127.0.0.1:{operator_win_port}"])
    for field in ("StrictHostKeyChecking=yes", "HostKeyAlgorithms=ssh-ed25519", "UpdateHostKeys=no",
                  "GlobalKnownHostsFile=none", f'UserKnownHostsFile="{(ROOT/"reef-host-key").as_posix()}"',
                  "PermitLocalCommand=no", "ExitOnForwardFailure=yes", "ForwardAgent=no",
                  "ControlPath=none", "ConnectionAttempts=1", "ConnectTimeout=12",
                  "NumberOfPasswordPrompts=1", "PreferredAuthentications=password"):
        result.extend(["-o", field])
    return [*result, "-l", "reef-admin", wire.HOST]


def capture(event, session, plan):
    phase = event["phase"]
    if phase == "authenticated" and "login" not in session:
        if (event["login"],event["boot_id"],event["hostname"],event["fingerprint"]) != (
                "reef-admin",plan["reef_boot_id"],"reef-core-01",wire.PIN):
            raise ValueError("Live session identity differs")
        wire.record(ROOT/"authenticated.json",event)
        session["login"] = event["utc"]
    elif phase == "sudo_validated" and "login" in session and "sudo" not in session:
        wire.record(ROOT/"sudo-validated.json",event)
        session["sudo"] = event["utc"]
    elif phase == "result" and "sudo" in session and "runner_exit" not in session:
        data = base64.b64decode(event["data"],validate=True)
        if (not 0<len(data)<=48*1024**2 or wire.sha(data)!=event["sha256"] or len(data)!=event["bytes"]
                or type(event["exit"]) is not int):
            raise ValueError("Transfer integrity failure")
        wire.save(ROOT/"reef-transfer.zip",data)
        session.update(runner_exit=event["exit"],archive_sha256=wire.sha(data),bytes=len(data))
    else:
        raise ValueError("Unexpected or repeated frame")


def main():
    wire.validate_pin(ROOT)
    plan = json.loads((ROOT/"experiment.json").read_bytes())
    branch = CHALLENGES[plan["tested_branch"]][0]
    config_file = f"ssh-{branch}.conf"
    if sys.argv[1:] == ["--prepare"]:
        token = secrets.token_hex(32)
        remote, cfg, hashes = config(plan, token)
        wire.save(ROOT/"protocol-key.hex",(token+"\n").encode())
        wire.save(ROOT/config_file,cfg)
        effective = subprocess.run([wire.SSH,"-G",*options(plan,45000,45001)],capture_output=True,check=True)
        if "remotecommand "+remote not in effective.stdout.decode().splitlines():
            raise ValueError("OpenSSH changed the staged remote command")
        wire.record(ROOT/"sealed-inputs.json",{"utc":wire.utc(),"sources":hashes,"config_file":config_file,"config_sha256":wire.sha(cfg),
                    "remote_command_bytes":len(remote),"plan_sha256":wire.sha((ROOT/"experiment.json").read_bytes())})
        return 0
    if sys.argv[1:] != ["--login"] or not sys.stdin.isatty():
        raise ValueError("Use --prepare first and --login in a native terminal")
    token = (ROOT/"protocol-key.hex").read_text().strip()
    remote, cfg, hashes = config(plan, token)
    sealed = json.loads((ROOT/"sealed-inputs.json").read_bytes())
    if (sealed["sources"]!=hashes or (ROOT/config_file).read_bytes()!=cfg
            or wire.sha(cfg)!=sealed["config_sha256"]):
        raise ValueError("Bound transport inputs changed")
    ctypes.windll.kernel32.SetConsoleTitleW("Reef | G2-c " + branch + " external stop")
    session = {"start":wire.utc(),"grant":plan["grant"]}
    env = os.environ.copy()
    env.pop("SSH_ASKPASS",None)
    env.pop("REEF_SSH_PASSWORD",None)
    env["SSH_ASKPASS_REQUIRE"]="never"
    wire.MAX_FRAME = 70*1024**2
    with ExitStack() as stack:
        responder = stack.enter_context(WindowsResponder(ROOT/"windows-echo.jsonl",token))
        operator_port = None
        if branch == "panic":
            from panic_operator import WindowsStopOperator
            operator = stack.enter_context(WindowsStopOperator(ROOT/"windows-stop.jsonl",token,plan))
            operator_port = operator.port
            session["windows_operator_port"] = operator_port
        args = options(plan,responder.port,operator_port)
        session["windows_responder_port"] = responder.port
        wire.record(ROOT/"login-started.json",session)
        print("Enter the reef-admin SSH password in this window. sudo may prompt once more.",flush=True)
        with subprocess.Popen([wire.SSH,*args],stdout=subprocess.PIPE,env=env) as child:
            try:
                wire.receive(child.stdout,sys.stdout,lambda frame:capture(frame,session,plan))
            finally:
                session["ssh_exit"] = child.wait()
                session["finish"] = wire.utc()
                wire.record(ROOT/"session.json",session)
    if "runner_exit" not in session or session["runner_exit"]!=session["ssh_exit"]:
        raise ValueError("SSH or experiment transfer did not complete")
    return session["runner_exit"]


if __name__=="__main__":
    try:
        sys.exit(main())
    except Exception:
        wire.record(ROOT/"console-error.json",{"utc":wire.utc(),"error":traceback.format_exc()})
        raise
