"""Trusted allocation metadata; never construct authority from guest input."""

from dataclasses import dataclass
import os
from pathlib import Path


PORTS_PER_MEMBER = 128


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
    image_sha256: str | None
    start_id: str | None = None
    vm_uuid: str | None = None
    qmp_path: Path | None = None
    control_path: Path | None = None
    pid: int | None = None
    process_start: str | None = None
    host_boot: str | None = None
    host_port_start: int | None = None
    data_disks: tuple[tuple[Path, int], ...] = ()
    deployment_version: str | None = None
    qemu_binary: str | None = None
    qemu_sha256: str | None = None
    host_port_width: int | None = PORTS_PER_MEMBER
    nested_virtualization: bool = False
    io_error: bool = False

    @property
    def socket_path_bytes(self):
        """Full encoded addresses, excluding the terminating NUL. Never expose host paths."""
        return {name: len(os.fsencode(path)) for name, path in
                (("control", self.control_path), ("qmp", self.qmp_path)) if path is not None}

    @property
    def data_disk_bytes(self):
        return tuple(size for _, size in self.data_disks)

    @property
    def host_port_end(self):
        if self.host_port_start is None or self.host_port_width is None:
            return None
        return self.host_port_start + self.host_port_width - 1

    def public(self):
        return {"member_id": self.member_id, "scope": self.scope, "state": self.state,
                "memory_mb": self.memory_mb, "vcpus": self.vcpus, "disk_bytes": self.disk_bytes,
                "data_disk_bytes": list(self.data_disk_bytes), "deployment_version": self.deployment_version,
                "start_id": self.start_id, "vm_uuid": self.vm_uuid, "pid": self.pid,
                "host_port_start": self.host_port_start, "host_port_end": self.host_port_end,
                "external_network": self.host_port_start is not None, "host_filesystem_shared": False,
                "nested_virtualization": self.nested_virtualization, "io_error": self.io_error}
