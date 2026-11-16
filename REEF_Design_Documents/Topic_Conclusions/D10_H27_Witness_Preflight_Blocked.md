# REEF D10/H27 | Preflight block: no authorised disposable Windows witness VM

> **Superseded for bare-metal deployment (15 November 2026).** The witness design in this package is not executable on one bare-metal physical machine. See the [bare-metal impact review](D10_H27_Evidence/bare-metal-impact-review.md). This file remains the historical preflight record; the H27 experiment must be redefined.

**15 November 2026 · No power-cut run was performed · 0 of 3 branches executed · Not an H27 result**

The D10/H27 experiment cannot be performed on the available equipment without violating the stated authorisation boundary. There is no dedicated, disposable Windows witness VM in the available VMware inventory. The only Windows 11 VM there is a general-purpose, encrypted desktop containing a personal user profile, personal documents, coding-agent state and development tools. No H27 setup marker was found, no disposable-image policy is documented, and no revert point is configured. Powering it off would be destructive and is not authorised. Creating a new VM or virtual disk, modifying VMware cache or disk configuration, and hard-powering off a VM all require separate explicit authorisation that the present instruction does not grant.

I therefore did not start, stop, snapshot, modify or hard-power off any VM. I did not create a synthetic I1, write to reef, start a witness, or claim any branch result. The three requested branches remain unexecuted. This file is a preflight block record, not a D10/H27 result.

## Current versions and missing packages

| Document | Version read | Status |
| --- | --- | --- |
| `00_Design_Guide.md` | H61 | Current; §1 still describes H26 as the current D10 entry point |
| `01_Shared_Baseline.md` | H18 | Current; B32/P58/Q34/R5 totals unchanged |
| `02_Decision_Register.md` | H61 | Current |
| `03_Integrated_Design.md` | H59 | Current; §65 records H26 and its power-loss limit |
| D10 topic package | H26 | Current; H24 is the preceding deletion experiment |
| D10/H25 | absent | No package existed at handoff; no H25 content was invented |
| D10/H27 | absent before this record | No prior run, evidence directory or result |

The mandatory reading was completed before this block. I read D10/H10, H11, H20–H24 and H26 in full, the H24/H26 boundary and VFS sources in full, and Integrated Design §§64–65. Four read-only delegated readers independently read the remaining required material in full and returned line-cited reports: D10/H2–H19; Guide H61, Baseline H18, Register H61, Integrated Design H59 and M00/H1; D03/H1 §§2–5, D04/H2, D06/H9, H10, H13, D07/H3, D08/H6 and D09/H4; and the D10/H12–H26 source files. No report was treated as a substitute for a missing dependency. The missing dependency is physical: a qualifying witness VM and the authorisation to power it off.

## Preflight evidence

The machine-readable record is [preflight.json](D10_H27_Evidence/preflight.json). It was captured at 2026-11-15 00:49 America/New_York.

### Host and hypervisor

- Host: `PC-20260808MZPC`, Windows 11 Pro 10.0.26200, ASUS `System Product Name`.
- Hypervisor: VMware Workstation 26.0.1 build-25688693 (type-2 hosted). `HypervisorPresent=false`; Hyper-V `vmms` is not running.
- Running VMs: the Ubuntu `F:\VMs\Reef\Reef.vmx` and the Linux gateway `D:\VMs\dalongxia-gateway-v2.0.2\dalongxia-gateway-v2.0.2.vmx`.
- The Windows VM `D:\VMs\Windows 11 x64\Windows 11 x64.vmx` is powered off (last log power-off 2026-11-15T00:41:25Z; `cleanShutdown=TRUE`) and is not in the running list.

### Why the only Windows VM is disqualified

The VM is not a witness image. It is a user desktop:

- Offline read-only NTFS enumeration of its system disk found an interactive personal profile, personal documents, `.claude`/`.codex`/`.agents` state, Git, VS Code and a Python 3.15.2 installer.
- The VMX declares sound, 3D, 8 GB graphics memory and partial encryption, and there is no snapshot or revert point.
- No file, note, image policy or VM name identifies it as dedicated to D10/H27 or as disposable.
- Its data disk is an ordinary second NVMe disk, not an isolated experiment disk with a documented rollback.

Its content is not reproduced here. The offline reader used the VMDK sparse extents directly and never mounted, started or wrote the VM. The disqualifying facts are enough: hard-powering this VM off could destroy personal data and is outside the instruction.

### Reef

A read-only SSH preflight verified the known host key:

- `reef-core-01`, 192.168.184.45, `ssh-ed25519` `SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc`.
- `reef-admin` is in `kvm`, `sudo` and related groups; kernel `7.0.0-43-generic`, `systemd-detect-virt=vmware`, ext4 `/var/tmp`.
- Python 3.14.4 and SQLite 3.46.1 are the guest tools. They are not the Windows CPython 3.14.7/SQLite 3.50.4 pair required for the witness.
- No Windows VM or Windows image is hosted on reef: `virsh` is not installed, `libvirtd` and `virtqemud` are inactive, `/var/lib/libvirt/images` is absent, no QEMU process is running, and the only image found is the Ubuntu 26.04.1 live ISO under `/home/reef-admin/reef-lab/iso`.
- No `root` session was established or used; every reef check ran as `reef-admin` and was read-only. No H27 scratch directory or witness was created. No guest row was written.

### Post-preflight witness preparation and cleanup

After the block above was recorded, the user authorised the Windows 11 VM at `192.168.184.95` for the experiment. I began guest preparation through VMware guest operations as `Jacblk`; no `root` session was used on reef.

The first non-interactive probe did not resolve `python` from PATH and missed the per-user installation. Python 3.15.2 was in fact already installed at `C:\Users\Jacblk\AppData\Local\Programs\Python\Python315` since 2026-11-09, but its SQLite is **3.53.4**, not the controlled 3.50.4 build. I also began copying a 3.14.7 installer; the copy stopped at 15,114,240 bytes, and no 3.14.7 installation was created.

An aborted 3.15.2 installer invocation then removed the pre-existing `Lib\test` component and changed the launcher. I restored both by re-running the pre-existing installer with `Include_test=1` and `InstallLauncherAllUsers=1`: `Lib\test` is present with 522 entries and `C:\Windows\py.exe` exists. I did not uninstall Python 3.15.2, because it predated this attempt and uninstalling it would have removed the user's environment rather than reverting my change.

The user then instructed me to revoke all changes and plan a new lightweight VM. I deleted every `h27_*` file, the partial 3.14.7 installer, and the 2026-11-15 installer logs from the guest. No VM configuration, virtual-disk configuration, snapshot or power state was changed; the VM remains running as the user left it. No witness was started and no branch ran.

The cleanup record is [aborted-prep-cleanup.json](D10_H27_Evidence/aborted-prep-cleanup.json). The proposed replacement is [new-witness-vm-plan.md](D10_H27_Evidence/new-witness-vm-plan.md): a minimal Windows 11 Pro witness VM with CPython 3.14.7, SQLite 3.50.4, NTFS, 2 vCPU, 4 GB RAM, 64 GB disk and VMnet2 host-only networking.

### Prior evidence is intact, but does not cover power loss

I rechecked the H24 and H26 machine evidence rather than relying on the conclusions:

- H26 run `e5f8d020cb05aa5b`: 66/66 cases, 184/184 assertions, verification `PASS`.
- H24 run `ec514f0dae40f8e5`: 67/67 cases, 189/189 assertions.
- All six H24/H26 page and replay ZIPs pass `testzip()`; their members are exactly `main.sqlite` and, where expected, `main.sqlite-journal`; member SHA-256 values match the archived JSON.
- H26 §Scope states: “It does not establish power-loss durability. A native sync return of 0 is the observed operating-system boundary, not independent proof that media survived a power cut.”
- H24 §Scope: “Power-loss durability is outside the tested scope.”
- The source review found no VM, hypervisor, ACPI, IPMI or PDU control anywhere in the H12–H26 code. Every forced stop is a process kill or a tunnel cut.

## The three branches: no actual result

| Branch | Required cut | Actual status | Actual reply / counts |
| --- | --- | --- | --- |
| A. Last journal page replayed, before first native main-database `xSync` | Hypervisor power-off | **Not executed** | None. No synthetic I1, no witness, no capture. |
| B. Native main `xSync` returned 0, before native journal `xDelete` | Hypervisor power-off | **Not executed** | None. |
| C. Native journal `xDelete` returned 0, before HTTP headers/body | Hypervisor power-off | **Not executed** | None. |

Because no branch ran, there is no original-caller reply, no power-off interval reply, no second-restart decision, no claim fingerprint, no base/target digest, no signed receipt, no audit row, no recovery reply, no retry result and no later write to report. Commitment count, receipt count, charges, permission rows, replacement links, notifications, wakes, work, payments, data grants and retry effects were not measured. B's sleep state was not touched. No SQLite integrity check of a post-power-cut database exists.

The expected A/B and C outcomes in the request remain hypotheses. They were not promoted to findings.

## What is required to continue

To execute D10/H27 without substituting a different fault, the user must provide one of:

1. **A different, already-existing dedicated Windows 11 witness VM** that is documented as disposable, has no personal or production data, and may be hard-powered off; or
2. **Explicit authorisation to create a new disposable Windows 11 witness VM and its virtual disk**, with a stated storage location and no dependency on existing personal VMs.

Either route also needs:

- explicit authorisation to hard-power off that VM through the hypervisor at the three boundaries, including a documented non-graceful stop and the expected hypervisor return;
- a Windows CPython 3.14.7 installation with SQLite 3.50.4, an NTFS data volume, `journal_mode=delete` and `synchronous=FULL`;
- agreement on the offline capture/restart procedure and on whether the virtual disk cache mode is writethrough, writeback or otherwise;
- confirmation that reef, the original I1 reservation, guest state and recovery evidence stay outside the powered-off VM.

The existing `D:\VMs\Windows 11 x64` desktop VM is not reused. Its pre-existing Python 3.15.2 has SQLite 3.53.4, not the controlled 3.50.4 build, and the aborted preparation attempt has been reverted. The proposed replacement is the [lightweight witness VM plan](D10_H27_Evidence/new-witness-vm-plan.md); creating it still needs the authorisation listed above.

## Boundary of any future result

Even a successful H27 on a VMware VM would establish only **VM-level abrupt power loss with the host, VMware process, host page cache and physical storage alive**. It would not establish physical media durability, host power loss, PSU failure, storage-controller cache loss or site loss. A VM `stop hard` is not a physical power cut. Any later claim about media durability would need a separate physical-storage or out-of-band power experiment, which this host and instruction do not authorise.

The C branch, if run, would be the committed control at the VM level: the decision and signed receipt should survive because native journal deletion returned 0. A/B would test the surviving-journal rollback path. None of these results may be inferred from H24/H26 process kills.

## Cleanup and filing

- VM started/stopped/snapshotted by this run: **no**. The user had already started the desktop VM; it remains running as the user left it.
- Guest preparation: **aborted and reverted**. Files copied into the guest were deleted; the pre-existing Python 3.15.2 `Lib\test` and all-users launcher were restored. The virtual disk was written by that preparation, but no VM or virtual-disk configuration changed.
- Reef written or scratch created: **no**.
- Synthetic I1 or witness started: **no**; no branch ran.
- Temporary local Python inspection packages and scripts: removed.
- This record adds `preflight.json`, `README.md`, `READING.md`, `archive-manifest.json`, `aborted-prep-cleanup.json`, `new-witness-vm-plan.md` and this preflight note. It does not add a controller, hook, guest probe, verifier, page image or run archive, because no run occurred.

Design Guide H61, Shared Baseline H18, Decision Register H61 and Integrated Design H59 remain current. I did not bump them to H62/H60: doing so would index an H27 result that does not exist. No B/P/Q/R entry was added or expanded. When the new lightweight witness is approved, built and run, the completed H27 package should replace this preflight note, preserve it as the blocked-attempt record, add the H27 evidence, then bump the guide/register/integrated design and save the H61/H59 historical copies as required.

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H27.md`
