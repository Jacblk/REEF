"""Trusted parent registration before either paused QEMU receives QMP cont."""

import hashlib
import os
from pathlib import Path
import socket
import struct

from a_stop_receiver import read_target, require


def verify_paused(profile, target, peer, qmp, kvm_fds, exe_sha256):
    expected_argv = b"".join(os.fsencode(arg) + b"\0" for arg in profile["qemu_argv"])
    require(peer == (target.pid, profile["uid"], profile["gid"])
            and target.uid == profile["uid"] and target.gid == profile["gid"],
            "QMP peer or workload credentials differ")
    require((target.guest_uuid, target.work, target.cgroup) ==
            (profile["instance"], profile["work"], profile["expected_cgroup"]),
            "paused process differs from launch profile")
    require(target.argv_sha256 == hashlib.sha256(expected_argv).hexdigest() and
            exe_sha256 == profile["inputs"]["qemu"]["sha256"], "executable or argv differs")
    require(qmp["query-uuid"].get("UUID") == target.guest_uuid and qmp["query-name"].get("name")
            == profile["unit"].removesuffix(".service"), "QMP identity differs")
    require(qmp["query-kvm"].get("enabled") is True and qmp["query-kvm"].get("present") is True
            and kvm_fds, "missing live KVM proof")
    status = qmp["query-status"]
    require(status.get("running") is False and status.get("status") in ("prelaunch", "paused"),
            "workload is not paused for registration")


def pin_paused(pid, profile, monitor, deadline):
    """Keep the returned original pidfd open through branch completion.

    The parent exclusively owns this run's connected QMP monitor and the
    right to resume it. The monitor records its dated requests and replies.
    """
    pidfd = os.pidfd_open(pid)
    try:
        target = read_target(pidfd, pid)
        peer = struct.unpack("3i", monitor.qmp.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        proc = Path(f"/proc/{pid}")
        with (proc / "exe").open("rb") as stream:
            exe_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        device = os.stat("/dev/kvm")
        kvm_fds = []
        for fd in (proc / "fd").iterdir():
            try:
                if os.path.samestat(fd.stat(), device):
                    kvm_fds.append(int(fd.name))
            except FileNotFoundError:
                continue
        results = {op: monitor.command(op, deadline)
                   for op in ("query-name", "query-uuid", "query-kvm", "query-status")}
        verify_paused(profile, target, peer, results, kvm_fds, exe_digest)
        require(read_target(pidfd, pid) == target, "target changed during paused registration")
        return pidfd, target, {"qmp_peer": peer, "qmp": results,
                               "dev_kvm_fds": sorted(kvm_fds), "qemu_sha256": exe_digest}
    except BaseException:
        os.close(pidfd)
        raise
