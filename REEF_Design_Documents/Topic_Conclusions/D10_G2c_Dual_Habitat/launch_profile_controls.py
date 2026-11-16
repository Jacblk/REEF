"""Check proposed argv, pins and negative controls without executing any profile."""

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dual_launch_profiles import A_BINDING, HERE, TEMPLATE, profiles


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def positive(rows):
    for role, row in rows.items():
        qemu, service = row["qemu_argv"], row["service_argv"]
        require(service[service.index("--")+1:] == qemu, "service argv differs")
        require(qemu.count("-S") == 1 and qemu[qemu.index("-machine")+1] == "pc,accel=kvm",
                "paused/KVM gate differs")
        for flag, value in (("-smp", "1"), ("-m", "256"), ("-nic", "none"), ("-display", "none"),
                            ("-monitor", "none"), ("-uuid", row["instance"])):
            require(qemu[qemu.index(flag)+1] == value, "QEMU value differs for "+flag)
        require(not set(qemu).intersection({"-drive", "-blockdev", "-virtfs", "-fsdev", "-netdev",
                                            "-enable-kvm", "-snapshot", "-daemonize"}),
                "unexpected device or daemon")
        for option in ("CPUQuota=100%", "CPUQuotaPeriodSec=100ms", "MemoryMax=536870912",
                       "MemorySwapMax=0", "TasksMax=32", "DeviceAllow=/dev/kvm rw",
                       "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectControlGroups=yes",
                       "CapabilityBoundingSet=", "Delegate=no", "UMask=0077",
                       "User="+str(row["uid"]), "Group="+str(row["gid"]), "ReadWritePaths="+row["work"]):
            require("--property="+option in service, "service property missing: "+option)
        require(qemu.count("-serial") == (1 if role == "a" else 2) and
                ("unix:closeout.sock,server=on,wait=off" in qemu) == (role == "b") and
                ("pvpanic-pci" in qemu) == (role == "a"), "role-specific serial/device mismatch")
    a, b = rows["a"], rows["b"]
    for field in ("work", "expected_cgroup", "uid", "gid", "instance", "unit"):
        require(a[field] != b[field], "collision in "+field)
    require(set(a["sockets"].values()).isdisjoint(b["sockets"].values()), "overlapping sockets")
    require(a["inputs"]["initramfs"] != b["inputs"]["initramfs"] and
            a["inputs"]["kernel"] == b["inputs"]["kernel"], "boot image binding differs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("local_b_image", type=Path)
    args = parser.parse_args()
    template = json.loads(TEMPLATE.read_bytes())
    digest = hashlib.sha256(args.local_b_image.read_bytes()).hexdigest()
    require(digest == template["b_initramfs_sha256"], "local B image differs")
    synthetic = {**template, "trial_uuid": "10000000-0000-4000-8000-000000000001",
                 "a_instance_uuid": "10000000-0000-4000-8000-000000000002",
                 "b_instance_uuid": "10000000-0000-4000-8000-000000000003",
                 "a_uid": 61001, "a_gid": 61001, "b_uid": 61002, "b_gid": 61002,
                 "kvm_gid": 61003, "qemu_sha256": "e"*64,
                 "b_initramfs_path": "/var/lib/synthetic-only/boot/b-test.cpio"}
    rendered = profiles(synthetic)
    positive(rendered["profiles"])
    controls = {"real template still unbound": template, "same account": {"b_uid": 61001},
                "same primary group": {"b_gid": 61001}, "empty KVM group": {"kvm_gid": None},
                "shared KVM primary group": {"kvm_gid": 61001}, "root": {"a_uid": 0},
                "nobody": {"b_uid": 65534}, "boolean UID": {"a_uid": True},
                "same instances": {"b_instance_uuid": synthetic["a_instance_uuid"]},
                "trial as guest": {"b_instance_uuid": synthetic["trial_uuid"]},
                "malformed run UUID": {"trial_uuid": "demo"}, "unbound QEMU digest": {"qemu_sha256": ""},
                "wrong B image hash": {"b_initramfs_sha256": "a"*64},
                "B path traversal": {"b_initramfs_path": "/var/lib/test/../boot/test.cpio"},
                "B path option injection": {"b_initramfs_path": "/var/lib/x/$P.cpio"},
                "A image substituted for B": {"b_initramfs_path": rendered["profiles"]["a"]["inputs"]["initramfs"]["path"]},
                "extra QEMU argument": {"extra_qemu_arg": "-drive"}}
    negatives = {}
    for name, changes in controls.items():
        try:
            profiles({**synthetic, **changes})
        except ValueError as exc:
            negatives[name] = {"input_override": changes, "refusal": str(exc)}
        else:
            raise RuntimeError("Negative control admitted: "+name)
    sources = [Path(__file__), HERE/"dual_launch_profiles.py", TEMPLATE, A_BINDING]
    print(json.dumps({"passed": True, "verified_at_ny": datetime.now(ZoneInfo("America/New_York")).isoformat(),
                      "scope": "Nonlaunch profile controls. UUIDs, Unix IDs, QEMU hash and B deployment "
                      "path in this transcript are synthetic and unissued. No service manager, Reef, "
                      "socket, child, cgroup, device policy, account or grant was exercised.",
                      "local_b_image_sha256": digest, "source_sha256": {
                          str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
                      "synthetic_inputs": synthetic, "rendered": rendered, "negative_controls": negatives,
                      "upstream_references": ["https://www.freedesktop.org/software/systemd/man/latest/systemd-run.html",
                                              "https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html",
                                              "https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html",
                                              "https://www.qemu.org/docs/master/system/invocation.html"]}, indent=2))


if __name__ == "__main__":
    main()
