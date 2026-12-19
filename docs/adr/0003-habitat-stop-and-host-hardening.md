# ADR 0003. Habitat stop control and host hardening

**18 December 2026 · Implemented (PR-B1 and PR-B2).**

This record covers member-initiated VM stop semantics, quiesced shutdown,
sparse-disk `ENOSPC` protection and explicit QMP `cont` resume, per-VM cgroup v2
telemetry, own-blocks storage gating, and nested virtualization defaults for
`reef/habitats/` and `reef/core/`. It draws on the primary-source analysis of
[DAM](../peer-projects-research.md#dam-host-immutable-microvm-kernels-quiesced-stop-and-cgroup-enforcement)
while preserving REEF's raw Debian QEMU/KVM substrate ([core-habitats.md](../core-habitats.md)).

## Problem

1. [`MemberHabitatAdapter`](../../reef/core/_impl/member_habitat.py#L33-L63)
   exposes `read`, `snapshot`, `restore`, and `start`, but no standalone `stop`.
   A resting member cannot voluntarily release host RAM and CPU without running
   a disk-copying `snapshot` or `restore`.
2. [`LinuxQemuDriver.stop`](../../reef/habitats/_impl/qemu.py#L421-L443) sends
   raw QMP `quit` directly, cutting guest power without a graceful shutdown
   phase.
3. QEMU `-drive` entries ([qemu.py](../../reef/habitats/_impl/qemu.py#L218-L246))
   do not set `werror=enospc`, leaving sparse disks exposed to guest filesystem
   corruption or read-only remounts if host storage fills unexpectedly.
4. [`HostPressure`](../../reef/core/_impl/host_pressure.py) observes only
   host-wide available memory and storage; it does not read per-VM cgroup v2
   metrics (`working_set`, `oom_kill`, `cpu.pressure` PSI) or count REEF's own
   allocated blocks separately from unrelated host files.
5. [`qemu.py`](../../reef/habitats/_impl/qemu.py#L232-L234) passes `-cpu host`,
   which can expose nested KVM (`vmx`/`svm`) to guests whenever enabled on the
   host, widening the host kernel attack surface by default.

## Accepted decisions

### 1. Standalone member `habitat.stop` without silent host hibernation

- Add `stop` (mutating, 32-hex `operation_id`, optional `force: bool = False`)
  to `MemberHabitatAdapter` so a member can voluntarily power down its own VM
  to release host CPU and RAM during rest without modifying its saved snapshot
  slot.
- Core continues **never** to silently hibernate or stop a member's VM during
  non-emergency idle periods. Because REEF members may run persistent `systemd`
  services and unbounded background jobs inside their guest
  ([core-habitats.md](../core-habitats.md#member-command-lifetime-and-output-b129)),
  only the member, an authorized operator, or emergency `HostPressure`
  containment may stop a running Habitat.

### 2. Two-stage quiesced shutdown with explicit force boundary

Modify `LinuxQemuDriver.stop` to run a two-stage shutdown:

1. **Graceful phase:** Send QMP `system_powerdown` and poll `observe()` up to
   a bounded graceful timeout so the guest OS can flush ext4/SQLite state and
   exit cleanly.
2. **Timeout handling by caller authority:**
   - **Member `habitat.stop` (default `force=False`):** If the guest has not
     exited before the graceful timeout expires (for example, a long-running
     guest service or a member-modified kernel ignoring ACPI), Core **refuses**
     to cut power and reports that the guest is still running. The member may
     issue a new request with explicit `force: true` to execute QMP `quit`.
   - **Emergency `HostPressure` stops and confirmed `snapshot`/`restore`:**
     After the graceful timeout expires, Core automatically falls back to QMP
     `quit` so emergency host protection and explicitly confirmed offline disk
     operations cannot be stalled by an unresponsive guest.

### 3. Sparse-disk `werror=enospc`, QMP `io-error` observation, and explicit QMP `cont` resume

- Add `werror=enospc` to both the boot `-drive` and attached virtio-scsi data
  `-drive` arguments in `LinuxQemuDriver.command`.
- Extend `LinuxQemuDriver.observe` to inspect QMP `query-status` and surface
  `io-error` pause states cleanly so operators and members can reclaim host
  space and resume without corrupting guest filesystems.
- Expose an explicit mutating `resume` action (`habitats.resume`, member
  `habitat.resume`, CoreService `habitat_resume`, CLI `resume-habitat`) that
  verifies the guest is paused in `io-error`, verifies host storage is below
  the 95% threshold and above the configured `disk_floor` headroom, sends QMP
  `cont`, and confirms the VM transitions back to `running` (or settles
  `failed` cleanly if it immediately re-trips `io-error`).

### 4. Per-VM cgroup v2 telemetry and own-blocks storage accounting

- Read per-VM cgroup v2 metrics directly from `/sys/fs/cgroup` using the Python
  standard library for each `systemd-run --user` guest unit
  ([`observe_guest_cgroup`](../../reef/core/_impl/measurements.py)):
  - working-set memory (`memory.current - inactive_file`),
  - OOM event count (`memory.events` `oom_kill`), distinguishing kernel OOM
    kills from clean stops (falling back to the deterministic systemd user-unit
    cgroup path when the guest PID has already exited), and
  - CPU pressure (`cpu.pressure` PSI `some avg10` and `some avg60`).
  Missing files or non-Linux environments report `available: false` and `None`
  (`source: "unavailable"`) rather than fabricating zero pressure.
- Track REEF's own allocated disk blocks (`st_blocks * 512`) inside the Habitat
  root alongside filesystem headroom checks. At a 95% host/root storage
  threshold, block new allocations, data disk appends, and ordinary launches
  while preserving a single emergency start slot when zero VMs are live so
  cleanup remains possible without deadlock.

### 5. Nested virtualization off by default, administrator-only offline opt-in

- Change the default QEMU CPU flag to `-cpu host,-vmx,-svm`
  (`nested_virtualization: bool = False` on `QemuAllocation` and stored Habitat
  profiles, defaulting to `False` for legacy allocations).
- Only a human administrator may set `nested_virtualization=true` for a
  specific Habitat while that Habitat is **confirmed stopped** (offline
  hardware/deployment configuration). Non-human members cannot request or
  enable nested virtualization.

### 6. Guest outbound network scope

QEMU user-mode NAT remains unchanged in this iteration (documented as sharing
the host network with no REEF firewall, [core-habitats.md](../core-habitats.md#network-and-ports)).
Host-side egress proxies and cloud-metadata/RFC1918 IP blocking are deferred
until multi-tenant or public-network hosting requirements are scoped
separately.

## Implementation slices

1. **PR-B1 (`feat/habitat-stop-and-enospc`):** `habitat.stop`, two-stage
   quiesced shutdown (`force` vs automatic fallback), `werror=enospc` + QMP
   `io-error` observation, and `nested_virtualization` default-off admin opt-in.
2. **PR-B2 (`feat/habitat-cgroup-telemetry`):** Standard-library
   `/sys/fs/cgroup` telemetry, own-blocks disk accounting, the 95%
   single-member cleanup slot, and explicit QMP `cont` resume for `io-error`
   paused habitats.
