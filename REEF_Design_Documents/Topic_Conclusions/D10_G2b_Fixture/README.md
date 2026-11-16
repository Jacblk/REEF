# G2-b fixture for one child boot and normal shutdown

> Publication note: Machine-local evidence links lead to availability notices for artifacts not included in this snapshot. Original Markdown bytes are preserved; see [publication notes](../../../PUBLICATION_NOTES.md).

This fixture implements the first two lifecycle rows of G2 §5 for the Windows → VMware → outer Reef development target. On 15 November 2026 two measured children passed KVM boot and guest-initiated normal shutdown. Both runs had insufficient evidence for full reclamation within 10 seconds. The repeat recorded 35,479,552 file bytes and zero tasks in all 40 in-window samples. [Repeat report (not included)](../../Evidence_Access.md#external-117) · [First run report (not included)](../../Evidence_Access.md#external-088) · [Binding table](BINDINGS.md) · [G2 acceptance specification](../D10_G2_Platform_and_Isolation_Acceptance_Spec.md)

A separate active-reclaim run on the same cgroup passed its 10-second criterion. The [pre-positioned outer observer](active_reclaim.py) issued one targeted write after verifying the registered child had exited and the group was empty. A complete sample at +100.655 ms measured 679,936 bytes against a warm pre-launch baseline of 35,622,912. [Active-reclaim evidence (not included)](../../Evidence_Access.md#external-063)

The cold-start active-reclaim run began with 110,592 total bytes and zero file bytes. After the one targeted write, file bytes returned to zero and every complete in-window post-write read remained above the starting total. [Cold-start report and raw evidence (not included)](../../Evidence_Access.md#external-070)

After the 15 November outer Reef restart, the resource service and stop socket were active. A single KVM child booted and shut down normally from a zero-byte workload baseline. A single targeted reclaim cleared 35,639,296 file bytes. The lowest total observed within 10 seconds was 491,520 bytes. [Post-reboot report (not included)](../../Evidence_Access.md#external-106)

### Prepare the boot inputs

Use an approved x86-64 Linux kernel that supports an external initramfs, procfs with boot ID, an 8250 serial console and poweroff on the emulated ACPI PC. Record its exact source, expected release and verified SHA-256. The fixture attaches no guest disk or network. Its entire userspace is a static BusyBox and a private PID 1 script in a reproducible uncompressed `newc` archive. Confirm BusyBox provides `sh` (ash), `stty`, `mount`, `umount`, `uname`, `sync` and `poweroff`. [Guest PID 1](guest-init) · [Linux initramfs format](https://docs.kernel.org/driver-api/early-userspace/early_userspace_support.html)

Once an approved BusyBox binary and its independent digest are available, this offline build writes one new image and prints its digest. It executes neither the binary nor the guest. Use a new output location outside original evidence directories.

```sh
python3 -I -B build_initramfs.py --busybox /path/to/verified/busybox \
  --busybox-sha256 "$BUSYBOX_SHA256" --out /new/build/g2b-initramfs.cpio
```

Keep the kernel and the resulting initramfs at the canonical paths listed in the reviewed manifest. Complete a separate copy of [bindings.example.json](bindings.example.json). Populate its identity, authority, provenance, resource and heartbeat fields using the [binding table](BINDINGS.md). The launcher consumes only these two image files. The ISO seen by G2-a is a possible provenance source for the kernel.

### Entry points

The first command validates a filled binding sheet offline. It does not contact Reef or open any bound path. The untouched example should exit with status 2 and name the missing fields. The second command is the future active entry point on outer Reef, under the bound dedicated account. Python 3.11+ and Linux pidfd support are required for the active path.

```sh
python3 -I -B lifecycle.py --bindings /path/to/filled-bindings.json
python3 -I -B lifecycle.py --bindings /path/to/filled-bindings.json --run
```

Each invocation with `--run` selects one fresh run. Before launching QEMU, the driver checks the Reef identity, launch-account credentials, reviewed source records and actual file hashes, delegated cgroup, free-space reserve, private scratch, protected-service heartbeat and empty baseline. Unexpected identity, inaccessible mandatory inputs or mismatched hard limits stop admission.

For the deployed one-run grant, the launcher claims the private run and registers its verified direct child while QEMU is paused. If this claim fails or the grant belongs to a different run, the driver halts before starting QEMU. A failed registration enters the driver's cleanup path before the guest resumes. A trusted administrator places the intended driver in the bound observer sibling under the dedicated account. The installed binding includes the 64 MiB reserve. Both November runs consumed their respective grants. For a fresh grant, the protected authority record and the stop service's effective `ReadWritePaths` must point to the same new private grant directory. The repeat verified this dependency before QEMU started. [Current bindings](bindings.stop.json)

From a separate ordinary `reef-admin` session **on Reef**, use the following command to request a stop after registration. The receiver uses the authenticated sender identity and the target already pinned for this grant. The operator supplies no PID, path, UUID or signal.

```sh
/etc/reef-g2b/stop/stop_client.py
```

An unregistered grant returns `unarmed`. For a registered child, an unprivileged worker opens a pidfd, rechecks the saved process and directory identities, publishes `external-stop.json` in its run, and sends TERM. If needed it revalidates the same handle and sends KILL after the TERM deadline. The gate retains its run and target records after exit. The launcher-side `stop.py` publishes the private target evidence used at registration. The production operator entry point is served by `reef-g2b-stop.socket`. [Authority and test scope](BINDINGS.md)

### What produces each verdict

| Row | Required evidence | When the row stays open or fails |
| --- | --- | --- |
| Boot on KVM | The outer driver launches a paused QEMU with KVM selected, captures its UID/PID/start and run UUID, and verifies its private QMP peer and instance name. It requires `query-kvm.enabled=true` and `present=true`, resumes, then challenges the running guest with an unpredictable nonce over serial. PID 1 returns the nonce, the expected kernel release and a valid boot ID distinct from Reef's. The identified QEMU must hold a live FD whose device number matches `/dev/kvm`. Boot/idle timings, CPU, memory, task and storage samples, and the outer SSH heartbeat accompany the verdict. | A mismatched identity or reply, exceeded bound or inactive accelerator prevents a pass. An inaccessible live FD or incomplete observation leaves the claim unverified. G2-a device permissions alone establish prerequisites. |
| Normal shutdown | The driver requests `POWEROFF <nonce>`. PID 1 unmounts procfs, syncs, acknowledges the same nonce, then invokes the guest kernel poweroff through BusyBox. This measures orderly shutdown of this RAM-only PID 1 workload. A full distribution’s service shutdown has separate behavior. The outer driver must also observe QMP `SHUTDOWN` with `guest=true` and `reason=guest-shutdown` and reap this QEMU with exit code 0 within the bound. | A lost acknowledgment, host-initiated termination, reset, timeout or emergency stop precludes a normal-shutdown pass. The trace keeps the cause and exit status. [QMP shutdown and accelerator fields](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html) |
| Reclamation | Compare the empty pre-launch leaf and private work directory with live and post-exit snapshots. Correlate each observed PID/start time, its FD table (KVM, VM/vCPU and socket handles), mappings, cgroup descendants, task count and memory charges. Recheck run-owned UNIX endpoints, mounts, interfaces and files with their allocated bytes. Observe the outer protected SSH listener after exit. | Report each remaining attributable object, a missed deadline or an unobservable field. Retain evidence outside the work directory. A vanished PID alone cannot close the row. Host-wide duplicate FDs, physical VMDK space release, peer isolation and behavior under pressure remain outside the observations. [Linux cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html) |

### Evidence retained by a future run

`run.json` records target readbacks, the bound limits, inputs and launcher arguments. `target.json` identifies the paused child. `observations.jsonl` correlates timestamps, raw serial/QMP traffic, heartbeats and workload samples. `before.json`, `live.json`, `idle-end.json` and `after.json` retain the scoped snapshots obtained. A failed attempt can also retain the first post-exit or pre-stop observation. See `result.json` for each row's verdict, timing, resource-specific findings and any intervention. The driver checks the membership and contents of `evidence.zip` against the original files and stores its SHA-256 in `evidence.sha256`. A nonzero exit requires inspection of the retained records. The active driver never removes residue to obtain a pass.

These entry points cover the stock-kernel lifecycle only. An Agent changing its own kernel and the G2-c fault, access and isolation cases require separate fixtures and evidence.
