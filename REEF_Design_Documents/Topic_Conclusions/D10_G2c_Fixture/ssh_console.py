"""Transfer one read-only, no-child SSH control result from the bound Reef host."""
import argparse
import base64
import codecs
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zlib


ROOT = Path(__file__).resolve().parent
HOST = "192.168.184.45"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
MARKER = b"G2C_NOCHILD "
MAX_RAW = 4 * 1024 * 1024
MAX_FRAME = 6 * 1024 * 1024
SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, data):
    with path.open("xb") as stream:
        stream.write(data)


def record(path, value):
    save(path, (json.dumps(value, ensure_ascii=True, indent=2) + "\n").encode("ascii"))


def utc():
    return datetime.now(timezone.utc).isoformat()


def packed_script(raw):
    payload = base64.b64encode(zlib.compress(raw, 9)).decode("ascii")
    return f"import base64,zlib;exec(zlib.decompress(base64.b64decode('{payload}')))"


# This runs under the SSH login UID. sudo reads its password directly from the
# connection's tty. Only the non-interactive, already validated sudo runs the probe.
BOOTSTRAP = r'''
import base64, hashlib, json, os, pwd, socket, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

def frame(phase, **data):
    print("\nG2C_NOCHILD " + json.dumps(dict(phase=phase, utc=datetime.now(timezone.utc).isoformat(),
          **data), ensure_ascii=True, separators=(",", ":")), flush=True)

pub = Path("/etc/ssh/ssh_host_ed25519_key.pub").read_bytes().split()
pin = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(pub[1], validate=True)).digest()).decode().rstrip("=")
if not (os.getresuid()==(1000,)*3 and pwd.getpwuid(1000).pw_name=="reef-admin"
        and socket.gethostname()=="reef-core-01" and pub[0]==b"ssh-ed25519" and pin==PIN):
    sys.exit("Pinned guest identity check failed before sudo")
frame("authenticated", account="reef-admin", hostname=socket.gethostname(), fingerprint=pin)
print("Authenticated as reef-admin. Validating sudo on this terminal.", flush=True)
rc = subprocess.run(["/usr/bin/sudo", "-v"]).returncode
if rc:
    sys.exit(rc)
frame("sudo_validated")
print("Reading the bound SSH journal and running the no-child control.", flush=True)
p = subprocess.run(["/usr/bin/sudo","-n","--","/usr/bin/python3","-I","-B","-c",PROBE,"--run"],
                   stdin=subprocess.DEVNULL,stdout=subprocess.PIPE)
if not p.stdout or len(p.stdout) > MAX_RAW:
    sys.exit("Probe returned no JSON or exceeded the bound")
frame("result", rc=p.returncode, source=SOURCE_HASH, sha256=hashlib.sha256(p.stdout).hexdigest(),
      bytes=len(p.stdout), data=base64.b64encode(p.stdout).decode("ascii"))
sys.exit(p.returncode)
'''


def validate_pin(root):
    gates = json.loads((root / "identity-gates.json").read_bytes())
    keyhost, algorithm, key = (root / "reef-host-key").read_bytes().split()
    digest = hashlib.sha256(base64.b64decode(key, validate=True)).digest()
    fingerprint = "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")
    vm = gates["vmx"]
    if not (gates["live_key_matched"] is True and gates["host"] == "PC-20260808MZPC"
            and vm["path"] == r"F:\VMs\Reef\Reef.vmx" and vm["display_name"] == "Reef"
            and vm["bios_uuid"] == "56 4d 50 52 1a 02 c2 dc-72 dd d2 74 02 16 e9 5b"
            and gates["endpoint"] == HOST + ":22" and gates["expected_ed25519"] == PIN
            and fingerprint == PIN and keyhost.decode() == HOST and algorithm == b"ssh-ed25519"):
        raise ValueError("Host, VM or SSH pin did not match the run gates")


def configuration(probe):
    compile(probe, "no_child_control.py", "exec")
    header = f"PIN={PIN!r}\nMAX_RAW={MAX_RAW}\nSOURCE_HASH={sha(probe)!r}\nPROBE={packed_script(probe)!r}\n"
    bootstrap = (header + BOOTSTRAP).encode("ascii")
    compile(bootstrap, "ssh-bootstrap", "exec")
    remote = 'exec /usr/bin/python3 -I -B -c "' + packed_script(bootstrap) + '"'
    return remote, f"Host {HOST}\n  RemoteCommand {remote}\n".encode("ascii")


def prepare(root):
    validate_pin(root)
    probe = (root / "no_child_control.py").read_bytes()
    _, config = configuration(probe)
    save(root / "ssh-control.conf", config)
    record(root / "sealed-inputs.json", {"utc":utc(), "probe_source_sha256":sha(probe),
           "ssh_config_sha256":sha(config), "receiver_sha256":sha(Path(__file__).read_bytes())})


def receive(stream, output, on_frame):
    """Decode complete UTF-8 code points, including prompts before their newline."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    prefix = bytearray()
    while chunk := stream.read1(4096):
        prefix.extend(chunk)
        while prefix:
            index = prefix.find(MARKER)
            if index < 0:
                keep = min(len(MARKER) - 1, len(prefix))
                while keep and not prefix.endswith(MARKER[:keep]):
                    keep -= 1
                count = len(prefix) - keep
                if count:
                    text = decoder.decode(bytes(prefix[:count]))
                    if text:
                        output.write(text)
                        output.flush()
                    del prefix[:count]
                break
            if index:
                text = decoder.decode(bytes(prefix[:index]))
                if text:
                    output.write(text)
                    output.flush()
                del prefix[:index]
            end = prefix.find(b"\n", len(MARKER))
            if end < 0:
                if len(prefix) > MAX_FRAME:
                    raise ValueError("Evidence frame exceeded the limit")
                break
            if end > MAX_FRAME:
                raise ValueError("Evidence frame exceeded the limit")
            frame = json.loads(bytes(prefix[len(MARKER):end]))
            del prefix[:end+1]
            on_frame(frame)
    if prefix.startswith(MARKER):
        raise ValueError("Truncated evidence frame")
    text = decoder.decode(bytes(prefix), final=True)
    if text:
        output.write(text)
        output.flush()


def capture(root, session, frame):
    phase = frame["phase"]
    if phase == "authenticated" and "authenticated_utc" not in session:
        if (frame["account"], frame["hostname"], frame["fingerprint"]) != ("reef-admin","reef-core-01",PIN):
            raise ValueError("Remote account or host identity mismatch")
        session["authenticated_utc"] = frame["utc"]
        record(root / "authenticated.json",frame)
    elif phase == "sudo_validated" and "authenticated_utc" in session and "sudo_validated_utc" not in session:
        session["sudo_validated_utc"] = frame["utc"]
        record(root / "sudo-validated.json",frame)
    elif phase == "result" and "sudo_validated_utc" in session and "probe_exit" not in session:
        raw = base64.b64decode(frame["data"],validate=True)
        if (type(frame["rc"]) is not int or frame["rc"] not in (0,2) or not 0 < len(raw) <= MAX_RAW
                or len(raw) != frame["bytes"] or sha(raw) != frame["sha256"]
                or frame["source"] != session["probe_source_sha256"] or not isinstance(json.loads(raw),dict)):
            raise ValueError("Returned JSON or digest disagrees with the bound probe")
        save(root / "reef-raw.json",raw)
        session.update(probe_exit=frame["rc"],sha256=sha(raw),bytes=len(raw),result_utc=frame["utc"])
    else:
        raise ValueError("Unexpected or repeated SSH frame")


def login(root):
    import ctypes
    if os.name != "nt" or not sys.stdin.isatty():
        raise RuntimeError("Launch in a native Windows console")
    validate_pin(root)
    probe = (root / "no_child_control.py").read_bytes()
    remote, config = configuration(probe)
    pinned = json.loads((root / "sealed-inputs.json").read_bytes())
    if ((root / "ssh-control.conf").read_bytes() != config or sha(config) != pinned["ssh_config_sha256"]
            or sha(probe) != pinned["probe_source_sha256"] or sha(Path(__file__).read_bytes()) != pinned["receiver_sha256"]):
        raise ValueError("Sealed sources changed")
    options = ["-F",str(root / "ssh-control.conf"),"-tt","-a","-x"]
    for option in ("StrictHostKeyChecking=yes","UpdateHostKeys=no","HostKeyAlgorithms=ssh-ed25519",
                   "GlobalKnownHostsFile=none",f'UserKnownHostsFile="{(root / "reef-host-key").as_posix()}"',
                   "PermitLocalCommand=no","ClearAllForwardings=yes","ControlPath=none",
                   "ConnectionAttempts=1","ConnectTimeout=12","NumberOfPasswordPrompts=1",
                   "PreferredAuthentications=password"):
        options.extend(["-o",option])
    destination = ["-l","reef-admin",HOST]
    env = os.environ.copy()
    for name in ("REEF_SSH_PASSWORD","SSH_ASKPASS"):
        env.pop(name,None)
    env["SSH_ASKPASS_REQUIRE"]="never"
    effective = subprocess.run([SSH,"-G",*options,*destination],capture_output=True,env=env,check=True)
    if [s.removeprefix("remotecommand ") for s in effective.stdout.decode().splitlines()
        if s.startswith("remotecommand ")] != [remote]:
        raise ValueError("OpenSSH changed the sealed command")
    ctypes.windll.kernel32.SetConsoleTitleW("REEF G2-c | No-child SSH control")
    input("Press Enter when ready to log in to Reef. No guest VM will be started.\n")
    # An interrupted attempt cannot silently dispatch a second set of probes.
    record(root / "login-started.json", {"utc":utc(), "source":sha(probe)})
    print("Enter the reef-admin SSH password in this window. sudo may prompt again.",flush=True)
    session = {"started_utc":utc(),"probe_source_sha256":sha(probe)}
    with subprocess.Popen([SSH,*options,*destination],stdout=subprocess.PIPE,env=env) as proc:
        try:
            receive(proc.stdout,sys.stdout,lambda f:capture(root,session,f))
        except BaseException:
            proc.kill()
            raise
        finally:
            session["ssh_exit"]=proc.wait()
            session["finished_utc"]=utc()
            record(root / "session.json", session)
    if "probe_exit" not in session:
        raise RuntimeError("SSH returned without a verified diagnostic frame")
    hook = root / "postprocess.py"
    if hook.is_file():
        subprocess.run([sys.executable,"-IB",str(hook)],check=True)
    if session["ssh_exit"] != session["probe_exit"]:
        raise RuntimeError("SSH exit differs from the signed-off probe status")
    print("Diagnostic evidence received. See session.json for the probe status.",flush=True)
    return session["probe_exit"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare",action="store_true")
    mode.add_argument("--login",action="store_true")
    args=parser.parse_args()
    if args.prepare:
        prepare(ROOT)
        return 0
    try:
        return login(ROOT)
    except Exception as exc:
        record(ROOT/"console-error.json", {"utc":utc(),"error":str(exc)})
        print("Stopped: "+str(exc),file=sys.stderr,flush=True)
        return 1


if __name__=="__main__":
    sys.exit(main())
