"""Issue one Windows STOP command after checking the Reef target and its panic."""
import hashlib
import hmac
import json
import re
import secrets
import socket
import time
import uuid

from healthy_ssh_probes import WindowsResponder, key_from_hex, recv_line, stamp


PANIC = "Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200"
LEAF = "/sys/fs/cgroup/system.slice/reef-g2b-resources.service/habitat/workload"


def wire(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def envelope(key, message):
    mac = hmac.new(key, b"G2-c panic operator\0" + wire(message), hashlib.sha256).hexdigest()
    return {"message": message, "mac": mac}


def read_message(raw, key):
    if not raw.endswith(b"\n") or len(raw) > 32768:
        raise ValueError("Incomplete operator message")
    signed = json.loads(raw)
    expected = envelope(key, signed["message"])["mac"]
    if not hmac.compare_digest(expected, signed["mac"]):
        raise ValueError("Operator channel MAC mismatch")
    return signed["message"]


class WindowsStopOperator(WindowsResponder):
    def __init__(self, output, token, plan):
        super().__init__(output, token)
        self.plan = plan

    def _exchange(self, sock):
        raw = recv_line(sock, time.monotonic() + 2, limit=32769)
        received = stamp()
        self.write("panic_proof_received", request_hex=raw.hex(), received=received)
        proof = read_message(raw, self.key)
        obs, fault = proof["registered"], proof["serial_observation"]
        target = obs["target"]["process"]
        claim = obs["claim"]
        grant = self.plan["grant"]
        run = proof["run"]
        before = obs["pre_fault_ready"]
        if not (proof["type"] == "panic_observed" and proof["grant"] == grant
                and re.fullmatch(r"[0-9a-f]{32}", proof["challenge"])
                and re.fullmatch(r"g2b-[a-z0-9_]{8}", run)
                and claim["run"] == run and claim["grant_uuid"] == target["uuid"] == grant
                and claim["boot_id"] == target["boot_id"] == self.plan["reef_boot_id"]
                and target["uid"] == 999 and target["cgroup"] == LEAF
                and target["work"] == "/var/lib/reef-g2b/runs/"+run+"/work"
                and obs["leaf"]["members"] == [target["pid"]]
                and obs["observer"]["members"] == [claim["driver_pid"]]
                and before["ready_for_fault"] is True and before["kvm"] == {"present":True,"enabled":True}
                and before["status"].get("running") is True and before["kernel"] == "7.0.0-30-generic"
                and obs["kvm_fd_checks"] and all(x["link"] == "/dev/kvm" for x in obs["kvm_fd_checks"])
                and all(before[k] == fault[k] for k in
                        ("pid","start_ticks","nonce","guest_boot_id","grant_uuid","run","branch"))
                and fault["ready_for_stop"] is True and fault["grant_uuid"] == grant
                and fault["branch"] == "panic" and fault["run"] == run
                and fault["pid"] == target["pid"] and fault["start_ticks"] == target["start_ticks"]
                and re.fullmatch(r"[0-9a-f]{32}", fault["nonce"])
                and uuid.UUID(fault["guest_boot_id"]) not in (uuid.UUID(int=0),uuid.UUID(target["boot_id"]))
                and 0 < fault["panic_observed_ns"]-fault["fault_injected_ns"] <= 8_000_000_000
                and fault["guest_serial"].rstrip().endswith(PANIC)):
            raise ValueError("Windows withheld STOP: panic proof or scoped identity mismatch")
        command = {"action": "STOP", "grant": grant, "run": run, "pid": target["pid"],
                   "start_ticks": target["start_ticks"], "challenge": proof["challenge"],
                   "proof_sha256": hashlib.sha256(raw).hexdigest(), "issued": stamp()}
        response = wire(envelope(self.key, command))
        self.write("issued_stop", response_hex=response.hex(), command=command)
        sock.sendall(response)


def request_external_stop(port, token, grant, run, target_observation, panic_row):
    key = key_from_hex(token)
    proof = {"type":"panic_observed","challenge":secrets.token_hex(16),"grant":grant,"run":run,
             "registered":target_observation,"serial_observation":panic_row}
    request = wire(envelope(key, proof))
    started = stamp()
    with socket.create_connection(("127.0.0.1",port),timeout=2) as sock:
        sock.sendall(request)
        response = recv_line(sock,time.monotonic()+2,limit=4096)
    received = stamp()
    command = read_message(response,key)
    target = target_observation["target"]["process"]
    if not (command["action"] == "STOP" and command["grant"] == grant and command["run"] == run
            and command["pid"] == target["pid"] and command["start_ticks"] == target["start_ticks"]
            and command["challenge"] == proof["challenge"]
            and command["proof_sha256"] == hashlib.sha256(request).hexdigest()):
        raise ValueError("No matching one-use Windows STOP command")
    return {"started":started,"received":received,"request":proof,"command":command,
            "request_hex":request.hex(),"response_hex":response.hex()}
