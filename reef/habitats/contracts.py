"""Trusted allocation metadata; never construct authority from guest input."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class QemuAllocation:
    member_id: str
    scope: str
    state: str
    memory_mb: int
    vcpus: int
    disk_bytes: int
    runtime_dir: Path
    disk_path: Path
    kernel: Path
    kernel_sha256: str
    initrd: Path
    initrd_sha256: str
    start_id: str | None = None
    vm_uuid: str | None = None
    qmp_path: Path | None = None
    control_path: Path | None = None
    pid: int | None = None
    process_start: str | None = None
    host_boot: str | None = None

    def public(self):
        return {"member_id": self.member_id, "scope": self.scope, "state": self.state,
                "memory_mb": self.memory_mb, "vcpus": self.vcpus, "disk_bytes": self.disk_bytes,
                "start_id": self.start_id, "vm_uuid": self.vm_uuid, "pid": self.pid,
                "external_network": False, "host_filesystem_shared": False}
