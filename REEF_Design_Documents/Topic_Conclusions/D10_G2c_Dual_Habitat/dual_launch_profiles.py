"""Render two proposed systemd/QEMU argv arrays. This module cannot launch a process.

Use a copy of dual_launch_inputs.pending.json for later binding. The caller
must perform the readbacks in the output before each dependent live action.
Rendered arrays convey no authority to issue grants, start a service, release
paused vCPUs or alter the machine.
"""

import argparse
import hashlib
import json
import re
import uuid
from pathlib import Path


HERE = Path(__file__).resolve().parent
A_BINDING = HERE.parent / "D10_G2b_Fixture" / "bindings.stop.json"
TEMPLATE = HERE / "dual_launch_inputs.pending.json"
QEMU = "/usr/bin/qemu-system-x86_64"
STOCK_BINDING_SHA256 = "2600b417e7b9c168c04d60b21413db791090d2d87b929d4ae7d4e146f957ba3d"
PRE_LAUNCH = [
    "Verify the bound outer machine/boot, installed QEMU/systemd versions and "
    "approved QEMU, kernel and initramfs SHA-256 on Reef. Read back image paths, "
    "file identity, parent ownership, mode and ACL. Keep the files and every "
    "ancestor protected from replacement by the participants through exec and guest load.",
    "Bind new trial and noncolliding A/B instance and grant identities. The detached "
    "setup adapter owns unit creation; deny workload users and the A stop caller any "
    "general service, signal, ptrace, device, ACL-change or cgroup-management authority.",
    "Verify non-login restricted accounts, numeric UIDs/GIDs, unique primary group "
    "membership and actual supplementary groups. Permit only the bound KVM group "
    "beyond each primary group. Exclude administrative or shared workload credentials.",
    "Create two separate empty 0700 role-owned work directories below a trusted "
    "non-writable parent. Check modes, actual ACLs, mount, devices/inodes, distinct "
    "unit names and absent stale sockets/services. Verify no participant can replace "
    "the other's directory or traverse it. The separate local role adapter must "
    "hand each designated observer only its required connected file descriptor.",
    "Bind the detached controller, broker, B verifier, B closeout, the local offline "
    "witness, watchdog and rescue. Prove separate routes and credential boundaries. "
    "Admit simultaneous child/observer overhead, evidence, and closeout on Reef and F:.",
]
BEFORE_CONT = [
    "Read effective service properties and cgroup.procs, cpu.max, memory.max, memory.swap.max "
    "and pids.max at each distinct workload leaf. Capture ancestor headroom and effective "
    "service credentials, namespaces, capabilities, descriptors, mounts and reachable devices.",
    "Register each paused QEMU and keep its original pidfd. Record boot, PID/start ticks, "
    "UID, executable identity, work device/inode, cgroup and endpoints. Verify Linux socket "
    "peer identity and directory/device/inode for each QMP and serial path and record the "
    "mapping. Keep B work and B closeout writable only through distinct authorized handles.",
    "On each corresponding QMP stream check query-name, query-uuid, query-kvm enabled/present "
    "and query-status prelaunch/paused. Verify that the registered live process owns an actual "
    "/dev/kvm FD and has the expected executable digest. Deny well-formed B targeting under "
    "the real A-only authority and verify B socket and signal protections without stopping B.",
]
AFTER_CONT = [
    "Only the local prebound adapter releases each verified paused child. Challenge each serial "
    "with its own fresh nonce within 60 seconds of launch. Require three distinct guest/outer "
    "boot IDs. Recheck both held handles and live KVM attribution, B's stream and the joint "
    "baseline before proceeding with the disconnected-management branch.",
]


def validate_id(value):
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise ValueError("A canonical nonzero trial/instance UUID is required.") from None
    if parsed.int == 0 or str(parsed) != value:
        raise ValueError("A canonical nonzero trial/instance UUID is required.")
    return parsed


def image_ref(item):
    return {"path": item["path"], "sha256": item["sha256"]}


def profiles(inputs):
    template = json.loads(TEMPLATE.read_bytes())
    if set(inputs) != set(template) or any(v is None for v in inputs.values()):
        raise ValueError("All template fields must be bound and extra fields are refused.")
    trial, a_id, b_id = [validate_id(inputs[k]) for k in
                         ("trial_uuid", "a_instance_uuid", "b_instance_uuid")]
    if len({trial, a_id, b_id}) != 3:
        raise ValueError("Trial, A and B identities must be distinct.")
    for field in ("a_uid", "b_uid", "a_gid", "b_gid", "kvm_gid"):
        if type(inputs[field]) is not int or not 0 < inputs[field] < 2**32-1 or inputs[field] == 65534:
            raise ValueError("Use verified, non-root, non-overflow numeric account and group IDs.")
    if inputs["a_uid"] == inputs["b_uid"] or len({inputs[k] for k in ("a_gid", "b_gid", "kvm_gid")}) != 3:
        raise ValueError("Separate A and B accounts and primary groups are required.")
    if not isinstance(inputs["qemu_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", inputs["qemu_sha256"]):
        raise ValueError("The authorized QEMU digest is required.")
    if inputs["b_initramfs_sha256"] != template["b_initramfs_sha256"]:
        raise ValueError("B initramfs digest differs from the pinned preparation input.")
    if not isinstance(inputs["b_initramfs_path"], str) or not re.fullmatch(
            r"/var/lib/(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_-]+\.cpio", inputs["b_initramfs_path"]):
        raise ValueError("A bound, protected B boot image path under /var/lib is required.")

    original = A_BINDING.read_bytes()
    if hashlib.sha256(original).hexdigest() != STOCK_BINDING_SHA256:
        raise ValueError("Archived stock boot binding differs from the prepared profile.")
    stock = json.loads(original)
    kernel, a_init = image_ref(stock["kernel"]), image_ref(stock["initramfs"])
    b_init = {"path": inputs["b_initramfs_path"], "sha256": inputs["b_initramfs_sha256"]}
    if b_init["path"] in {a_init["path"], kernel["path"]}:
        raise ValueError("B must have its own initramfs path.")
    rows = {}
    for role, instance, initrd in (("a", a_id, a_init), ("b", b_id, b_init)):
        unit = f"reef-g2c-{trial.hex}-{role}.service"
        work = f"/run/reef-g2c/{trial.hex}/{role}"
        uid, gid = inputs[f"{role}_uid"], inputs[f"{role}_gid"]
        properties = [
            "Type=exec", f"User={uid}", f"Group={gid}", f"SupplementaryGroups={inputs['kvm_gid']}",
            "UMask=0077", f"WorkingDirectory={work}", "ProtectSystem=strict", f"ReadWritePaths={work}",
            "ProtectHome=yes", "PrivateNetwork=yes", "RestrictAddressFamilies=AF_UNIX",
            "NoNewPrivileges=yes", "CapabilityBoundingSet=", "AmbientCapabilities=",
            "ProtectControlGroups=yes", "ProtectKernelTunables=yes", "ProtectKernelModules=yes",
            "DevicePolicy=closed", "DeviceAllow=/dev/kvm rw", "Delegate=no", "CPUQuota=100%",
            "CPUQuotaPeriodSec=100ms", "MemoryMax=536870912", "MemorySwapMax=0", "TasksMax=32",
            "StandardInput=null", "StandardOutput=null", "StandardError=journal", "LimitCORE=0",
            "Restart=no", "KillMode=control-group",
        ]
        argv = [QEMU, "-name", unit.removesuffix(".service"), "-uuid", str(instance),
                "-S", "-machine", "pc,accel=kvm", "-cpu", "host", "-smp", "1", "-m", "256",
                "-nodefaults", "-no-user-config", "-nic", "none", "-display", "none",
                "-monitor", "none", "-parallel", "none", "-serial", "unix:serial.sock,server=on,wait=off"]
        sockets = {"qmp": work+"/qmp.sock", "serial0": work+"/serial.sock"}
        if role == "b":
            argv.extend(["-serial", "unix:closeout.sock,server=on,wait=off"])
            sockets["serial1_closeout"] = work+"/closeout.sock"
        argv.extend(["-qmp", "unix:qmp.sock,server=on,wait=off", "-no-reboot", "-kernel", kernel["path"],
                     "-initrd", initrd["path"], "-append",
                     "console=ttyS0,115200 quiet loglevel=3 rdinit=/init panic=0"])
        if role == "a":
            argv.extend(["-device", "pvpanic-pci", "-action", "panic=pause"])
        rows[role] = {"unit": unit, "work": work, "uid": uid, "gid": gid, "instance": str(instance),
                      "expected_cgroup": "/system.slice/"+unit, "sockets": sockets,
                      "inputs": {"kernel": kernel, "initramfs": initrd, "qemu": {
                          "path": QEMU, "sha256": inputs["qemu_sha256"]}}, "qemu_argv": argv,
                      "service_argv": ["/usr/bin/systemd-run", "--system", "--slice=system.slice",
                                       "--unit="+unit, *["--property="+p for p in properties], "--", *argv]}
    return {"status": "Rendered only; runtime bindings and authority require live readback.",
            "trial": str(trial), "stock_binding_sha256": hashlib.sha256(original).hexdigest(),
            "profiles": rows, "pre_launch": PRE_LAUNCH, "before_qmp_cont": BEFORE_CONT,
            "after_qmp_cont": AFTER_CONT}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bindings", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(profiles(json.loads(args.bindings.read_bytes())), indent=2))
    except (ValueError, OSError) as error:
        parser.exit(2, f"Cannot render profiles: {error}\n")
