# G2-a target bindings and recorded results

> Publication note: Machine-local evidence links lead to availability notices for artifacts not included in this snapshot. Original Markdown bytes are preserved; see [publication notes](../../../PUBLICATION_NOTES.md).

**15 November 2026 · All five G2-a items recorded on Windows and the outer Reef VM.** The authenticated readback ran from 07:10:31 to 07:10:37 New York time (UTC−05). The evidence contains 26 Windows and 51 Reef observation rows, including unknowns. All seven fields selected for automatic comparison agreed with their archived counterparts. G2-b and G2-c were outside this collection. [G2 acceptance specification, §§2–4](../D10_G2_Platform_and_Isolation_Acceptance_Spec.md) · [D10/H3, §4.1](../D10_Validation_Feasibility_and_Initial_Scope_H3.md#41-missing-items-in-platform-information-table)

### Run bindings

| Binding | Value at collection |
| --- | --- |
| Selected scope | `host-and-reef`, covering the physical Windows host, the Reef VMX and the running outer Ubuntu guest. No child VM was started. |
| Identity and access | The Windows observer checked the host name, fixed VMX path, display name and VMX BIOS UUID before SSH. The client required the pinned Ed25519 host key. After login, Reef checked hostname, nonroot account and guest public-key fingerprint before inventory. The guest-side BIOS UUID read returned a permission error (§1). |
| Attempts | The 07:05 attempt recorded Windows only. The client key was rejected after the server fingerprint matched. The 07:10 run repeated the identity checks and authenticated `reef-admin` using the local password prompt. Both collector archives are indexed below. |
| Bounds and retention | The host and SSH observers had 45- and 60-second deadlines. Each attempt used a fresh local evidence directory protected for the operator and SYSTEM. The observer streamed through SSH without guest scratch or elevation. [Authenticated run metadata][run] · [Preparation-time collector usage](README.md) |

### Evidence paths and SHA-256

The raw files contain per-observation `group`, `field`, `value`, `source`, `status` and `note`. Each numbered item below names the group in both files. The SHA-256 values identify the complete files. The archived binding sheet records the original inputs to the run.

| File | SHA-256 |
| --- | --- |
| [Authenticated Windows observations, windows.json][windows] | `c72b0836a67b050fdc4274ce81ca29871ce2a9b6ebe03fbdb8dcca86a5634ea8` |
| [Authenticated Reef observations, reef.json][reef] | `32eeb2917e3bb53a9b382b430f960a3b744a50adc03218c1630135353ef877e2` |
| [Authenticated coverage, comparisons and observation times, inventory.json][inventory] | `08fa06fba0c84ce95098dc4e5da0b35898b45831ffc089a956e3381e0e04990d` |
| [Authenticated parameters, ACL and source hashes, run.json][run] | `ac9204b4f7ded88dd4005c8cffb085d36ba88800fe14eba2acbfd8726bb0faed` |
| [Original pre-run source/BINDINGS.md][frozen-bindings] | `025fa633cb6964e73ba12e6db5d9942ce4cb6b9e75f13a919298d7c77e3540b2` |
| [Authenticated collector archive, g2a-evidence.zip][success] | `de35b0aeec0dca3249a3dd15c0d29bb60b9ce9287194d48ae7c10cda70070750` |
| [First attempt, g2a-evidence.zip][initial] | `0f925d835177d1483c48783ec3ef48d3a2eb4334a9dacb41bbcace07939b6a3d` |
| [First-attempt SSH follow-up, ssh-identity-supplement.json][transport] | `24b4f0bf637eaf7ece62c205d4c8127a8a128e5d9ca46dd1ae8e4b646b8471a1` |
| [Both original archives, SSH follow-up and English report, G2a-readback-and-evidence.zip][bundle] | `2f676c85868671feebd5ea1f3c1ba52999026fd2e52733c2ce42664d56dc9fba` |

## 1. Reef target, topology and SSH identity

**Measured.** On `PC-20260808MZPC`, `F:\VMs\Reef\Reef.vmx` reported display name `Reef`, guest profile `ubuntu`, BIOS UUID `56 4d 50 52 1a 02 c2 dc-72 dd d2 74 02 16 e9 5b` and VMX SHA-256 `53bde12d41f0f70489d2f4d2143162639d207d4a19426dc64321876f0fc6b736`. The SSH server at `192.168.184.45:22` presented Ed25519 fingerprint `SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc`. Reef confirmed that fingerprint, hostname `reef-core-01`, `reef-admin` (UID/EUID 1000), Ubuntu 26.04.1 LTS and Linux `7.0.0-43-generic` x86_64. Evidence group `target`. [Windows fields][windows] · [Reef fields][reef] · [SSH handshake][transport]

**Archive comparison.** The bound host, VMX path, name and BIOS UUID, SSH identity and outer kernel agree with the H27 records below. The current VMX file hash differs from both H27 branch B hashes, `d5df8f8f982e77ff1f95a712c0f75db762159d19acbfe05c5a4371d2d03ce688` before and `c5447f328c92b2f2b19d32ef8186d306509ac9d4d8c30b423021adbc1ed1bfdc` after.

**Still unknown.** Reading `/sys/class/dmi/id/product_uuid` as `reef-admin` raised `PermissionError`. **The guest UUID could not be independently matched to the VMX BIOS UUID.** Which VMX settings account for the file hash change is also unknown.

| Archived binding | Evidence and remaining gap |
| --- | --- |
| Physical Windows host → VMware Workstation → outer Ubuntu Reef VM → optional QEMU/KVM Habitat. On 15 November, VMware inventory identified the running Reef VM as `F:\VMs\Reef\Reef.vmx`. An H27 branch captured its display name `Reef` and BIOS UUID `56 4d 50 52 1a 02 c2 dc-72 dd d2 74 02 16 e9 5b`. | H27's before/after VMX SHA-256 values differ in the same branch while the recorded BIOS UUID and VMX path agree. The current host-side match and guest-side UUID gap are recorded above. [Preflight, lines 66–71](../D10_H27_Evidence/preflight.json) · [Branch B, lines 27–36 and 98–107](../D10_H27_Evidence/run-selfrecovery/B/branch.json) |
| On 12 November the login prompt showed `reef-admin@reef-core-01`. On 15 November the preflight authenticated `reef-admin` on `192.168.184.45`, returned hostname `reef-core-01` and verified the ssh-ed25519 host key `SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc` against known hosts. The H27 controller targeted the IP directly. | The shell hostname, numeric endpoint and any client-configured SSH alias are separate fields. No alias mapping is established by those records. This collection bound the numeric endpoint, port, account, host key and returned hostname. [H5, lines 42–45](../D10_Validation_Feasibility_and_Initial_Scope_H5.md) · [Preflight, lines 80–107](../D10_H27_Evidence/preflight.json) · [H27 controller, lines 8–11](../D10_H27_Evidence/selfrecovery/controller.py) |

The deployment premise under discussion permits Reef directly on a physical host and Agent-created child VMs. If that topology is selected later, bind the physical Reef host afresh and record the outer VMware layer as inapplicable. B16/B28 still describe the existing development topology, and the B25 host-loss restatement is pending. The Windows desktop VM and gateway are outside these bindings. [Shared Baseline H18, B16/B25/B28](../../01_Shared_Baseline.md) · [Bare-metal review, lines 5–7 and 24–30](../D10_H27_Evidence/bare-metal-impact-review.md)

## 2. Physical host and virtualization product

**Measured.** Windows reported ASUS `System Product Name`, Windows 11 Pro `10.0.26200`, AMD Ryzen 7 9800X3D (8 cores, 16 logical processors), 33,453,215,744 bytes of visible physical RAM, and `HypervisorPresent=false`. Workstation reported `26.0.1 build-25688693`. Reef firmware reported `VMware, Inc.` and `VMware Virtual Platform`. Evidence group `hosting`. [Windows fields][windows] · [Reef fields][reef]

**Archive comparison.** The base OS build, Workstation build and hypervisor flag agree with H27. H5 recorded `HypervisorPresent=True` before the boot-policy change documented in H6. The H5 update revision `26200.9974` has no current reading at that precision.

**Still unknown.** The host update revision, complete VBS/Device Guard state and resources available exclusively to Reef remain open. Reef’s firmware view identifies the VMware platform only.

| Archived binding | Evidence and remaining gap |
| --- | --- |
| On 12 November H5 recorded a user screenshot of Windows 11 Pro 25H2 build `26200.9974`, a user-confirmed AMD Ryzen 7 9800X3D, and the product label Workstation Pro 26H1. On 15 November H27 recorded host `PC-20260808MZPC`, ASUS `System Product Name`, Windows 11 Pro `10.0.26200` and VMware Workstation `26.0.1 build-25688693`. | H5 supplies a Windows revision that H27 omits. H27 supplies a VMware numeric version/build that H5 omits. Preserve the source/date for each. The separate desktop VM configuration contains build `26300.9974` and cannot fill the host field. The host readback above supplies the base OS build, Workstation build and visible RAM. A hardware serial, Windows update revision and exclusive headroom remain unbound. [H5, lines 54–64](../D10_Validation_Feasibility_and_Initial_Scope_H5.md) · [Preflight, lines 17–27 and 40–52](../D10_H27_Evidence/preflight.json) |
| H5 observed `HypervisorPresent=True`, running VBS/Memory Integrity, and failed nested AMD-V exposure. On 13 November H6 documented a change in Windows hypervisor startup policy and the return of AMD-V exposure. H27 later recorded `HypervisorPresent=false` on the physical host. | These are dated configuration states. H5's WMI SLAT value and the absence of a newer full DeviceGuard readback leave limits on any host-security claim. The current hypervisor flag and VMX nesting switch are recorded in §§2 and 4. [H5, lines 59–66](../D10_Validation_Feasibility_and_Initial_Scope_H5.md) · [H6, §§2–4](../D10_Validation_Feasibility_and_Initial_Scope_H6.md) · [Preflight, lines 17–27](../D10_H27_Evidence/preflight.json) |

## 3. Allocation, filesystem and physical capacity

**Measured.** The VMX specified 4 vCPUs and 8,192 MiB. Reef reported 4 CPUs and 7.20 GiB usable RAM (6.58 GiB available at sampling). The guest root block chain was `dm-0 → sda3 → sda`. The guest disk `sda` held 214,748,364,800 bytes (200 GiB). Root, the account home, `/var/tmp` and `/var/log` shared one ext4 filesystem with 104,028,168,192 bytes total, 92,869,943,296 bytes free, 87,538,356,224 bytes available to the caller and 6,371,929 free inodes. The separate `/tmp` tmpfs held 3,867,492,352 bytes. Shared host volume `F:` (NTFS) had 522,590,425,088 bytes total and 338,202,005,504 bytes free. The active `Reef-000001.vmdk` entry was 1,625 bytes, the snapshot catalog 443 bytes and the default VMware log 232,953 bytes. The storage readings use group `storage`. In `reef.json`, CPU count appears in field `guest_cpu` under `kernel`. [Windows fields][windows] · [Reef fields][reef]

**Archive comparison.** The configured CPU/RAM and active VMDK name agree with H27 B. The `/var/tmp` filesystem agrees with H27 preflight. H5 recorded the VMware disk label as 200 GB. B11’s 200 GB is a design budget. The guest disk, guest filesystem and host volume each have their own measured capacity.

**Still unknown.** Physical VMDK allocation, the complete snapshot and extent chain, sparse and temporary/log growth, outstanding commitments, exclusive quota and closeout headroom remain unmeasured. A safe pressure threshold therefore remains open.

| Archived binding | Evidence and remaining gap |
| --- | --- |
| H5 recorded 4 online outer vCPUs, 8 GB configured RAM, 7.2 GiB guest-visible total RAM and 4.0 GiB swap. H27 branch B recorded `numvcpus=4`, `memsize=8192` and active SCSI backing `Reef-000001.vmdk`. H5's VMware settings showed a 200 GB SCSI virtual disk. B11 states a 200 GB design budget. H27 identified ext4 for Reef's `/var/tmp` and the self-recovery test records identify ext4 for the guest workload. | Keep configured size, guest-visible space, logical budget and physical allocation in distinct units and scopes. The active VMDK name supplies no chain size. The current mount, device, filesystem and host volume counts appear above. The untraced backing chain, growth and commitments leave safe pressure levels and host-loss protection open. [H5, lines 42–50](../D10_Validation_Feasibility_and_Initial_Scope_H5.md) · [B11](../../01_Shared_Baseline.md) · [Branch B, lines 27–36](../D10_H27_Evidence/run-selfrecovery/B/branch.json) · [Preflight, lines 98–103](../D10_H27_Evidence/preflight.json) · [H27 platform](../D10_Validation_Feasibility_and_Initial_Scope_H27.md#platform-and-scope) |
| The 13 November inner live guest saw 2 CPUs, about 1.9 GiB RAM, no swap, an ISO CD-ROM and loop devices. Its probe had no persistent writable guest disk. | These observations belong to the child. They cannot establish outer VM disk use, dedicated physical cores, host RAM headroom or enforced per-Habitat limits. Rebind each layer and the particular workload. [H10, lines 25–41](../D10_Validation_Feasibility_and_Initial_Scope_H10.md) |

## 4. Independent-kernel prerequisites and execution evidence

**Measured.** The VMX reported `vhv.enable=true`. All four Reef CPUs exposed `svm`. Modules `kvm` and `kvm_amd` were loaded. The `/dev/kvm` character device had owner UID 0, group `kvm` (GID 992), mode 0660 and read/write access for the SSH process. The installed `qemu-system-x86` package was `1:10.2.1+ds-1ubuntu3.3`. The archived ISO path `/home/reef-admin/reef-lab/iso/ubuntu-26.04.1-live-server-amd64.iso` held a regular file of 2,927,861,760 bytes. Evidence group `kernel`. [Windows fields][windows] · [Reef fields][reef]

**Archive comparison.** H5 lacked KVM exposure. Current flag, device, access, modules and QEMU observations agree with the later H6–H10 prerequisite records. H8’s boot of inner Linux `7.0.0-30-generic` belongs to that earlier run.

**Still unknown.** **This run verified KVM prerequisites only.** It checked device permissions and ISO metadata. Image provenance and content digest, actual backend initialization, effective acceleration and child-kernel execution remain unverified for this run.

| Archived binding | Evidence and remaining gap |
| --- | --- |
| H5 and H27 identify Reef as Ubuntu 26.04.1 LTS with outer kernel `7.0.0-43-generic` x86_64. H5 lacked `/dev/kvm`; on 13 November H6 recorded `svm`, AMD-V and `/dev/kvm` owned by `root:kvm` at mode 0660. The H7–H10 records show `kvm_amd` and `kvm` loaded, `reef-admin` read/write access, QEMU 10.2.1 and explicit `-accel kvm`. H7's paused-vCPU initialization was followed in H8 by actual execution of inner Linux `7.0.0-30-generic` from the Ubuntu 26.04.1 live ISO. | Distinguish VM nesting configured, CPU extensions exposed, device accessible, KVM backend initialized, and a guest kernel actually executed. Record each with source and layer. A future candidate image needs a bound origin/digest, permitted principal and effective mode. The historical stock guest supplies no proof that an Agent can change its own kernel or that a second Habitat is isolated. [H5, lines 42–48](../D10_Validation_Feasibility_and_Initial_Scope_H5.md) · [H6, lines 65–72](../D10_Validation_Feasibility_and_Initial_Scope_H6.md) · [H10, lines 47–52 and 85–95](../D10_Validation_Feasibility_and_Initial_Scope_H10.md) |
| The outer Reef workload used CPython 3.14.4 / SQLite 3.46.1. The Windows G1 fixture used CPython 3.14.7 / SQLite 3.50.4. H27's 15 November preflight saw no running QEMU child and recorded an Ubuntu ISO path. | Keep the stored software inventories attached to their own OS and time. A later empty process list can coexist with an earlier successful boot. No new inner guest state was observed. [Preflight, lines 98–116](../D10_H27_Evidence/preflight.json) · [Windows G1 bindings](../D10_G1_Fixture/BINDINGS.md) |

## 5. Effective identities, observation and controls

**Measured.** The Windows observer ran as `PC-20260808MZPC\Administrator`, SID `S-1-5-21-2615386181-3286069009-2783427957-500`, with local administrator membership enabled. Reef reported effective GID 1000 and groups `adm, cdrom, sudo, dip, plugdev, users, lxd, kvm, reef-admin`. Under cgroup v2, `/user.slice/user-1000.slice/session-10.scope` reported `cpu.max=max 100000`, `memory.max=max` and `pids.max=max`. Its parent user slice had a shared PID ceiling of 13,033. The root subtree enabled `cpu memory pids` and listed `io` as available. The leaf had no `io.max` file. The control readings use group `control`. Reef UID/EUID appear in field `probe_account` under `target`. [Windows fields][windows] · [Reef fields][reef]

**Archive comparison.** The Windows SID agrees with G1 X01 and the Reef groups match H27. The SSH leaf settings and root subtree controller set agree with H10. Descendants of `user-1000.slice`, including this SSH session, share the parent’s 13,033-PID limit.

**Still unknown.** The SSH scope does not identify the future Habitat’s launcher or resource limits. The independent child-stop principal and authority, Agent/Core grants, writable routes, residual cleanup, clock alignment across observers and peer isolation remain open. These gaps affect the G2-b stop/cleanup and G2-c enforcement rows.

| Archived binding | Evidence and remaining gap |
| --- | --- |
| The recorded Windows operator was `PC-20260808MZPC\Administrator`, SID `S-1-5-21-2615386181-3286069009-2783427957-500`. The G1 preflight documented an elevated local administrator token on this physical host. The outer Reef reader used the separate Linux login `reef-admin` over SSH at `192.168.184.45` (the archived controller used the default SSH port, 22). | The Windows observer reads the effective token on entry and uses its existing rights. Local administrator membership conveys no Linux credential or child-control grant. The evidence root is created fresh for the actual operator and SYSTEM. No password, private key, new account or copied G1 ACL is part of this binding sheet. [G1 Windows preflight (not included)](../../Evidence_Access.md#external-013) · [H27 SSH binding](../D10_H27_Evidence/preflight.json) |
| H27 preflight used `reef-admin`. Its group list included `sudo`, `lxd` and `kvm`. Root login was attempted, failed and no root session was used. H7 separately observed that this login could access the KVM device. | The effective SSH identity, groups and KVM access appear in §§1, 4 and 5. Allowlisted and delegated operations for the launcher, Agent, ordinary Core, denied caller and private verifier still need separate bindings. Group membership alone does not establish effective sudo rights, a root session, or a production launcher's least privilege. The local Windows G1 verifier and its ACLs belong to a separate fixture. [Preflight, lines 80–107](../D10_H27_Evidence/preflight.json) · [H10, lines 47–52](../D10_Validation_Feasibility_and_Initial_Scope_H10.md) · [G1 bindings](../D10_G1_Fixture/BINDINGS.md) |
| H9 used a QEMU stdio monitor outside the child. It observed a guest panic and pause, then exited QEMU with monitor `quit`. Outer SSH survived and a named-process search found no match. H27's historical VMware `vmrun` authority applied to the outer Reef VM. | The monitored child exit and the outer-VM power operation belong to different layers. A restricted Habitat launcher and an independently available, child-scoped stop controller still need concrete identities, target binding, stop authority and observable residual checks. Record all writable routes including FDs, queues, mounts, scripts, network/control channels, backup and restore; include old handles/in-flight writes, owner and observer. Without guest-external control and bounded exit, the active fault step stays blocked. FD cleanup, peer isolation, bypass resistance and failure-independent recovery remain open. [H10, §§9.1–9.4](../D10_Validation_Feasibility_and_Initial_Scope_H10.md) · [H27 controller, lines 62–105](../D10_H27_Evidence/selfrecovery/controller.py) · [H2, lines 169–174](../D10_Validation_Feasibility_and_Initial_Scope_H2.md) |
| H10's read-only SSH-scope evidence identified cgroup v2 and systemd 259.5, with `cpu memory pids` enabled at the root subtree and `io` available. The current-at-capture SSH scope had unlimited CPU bandwidth, memory and PID limits. The original output says `DefaultIOAccounting=no`, `DefaultMemoryAccounting=yes`; the CPU default was absent. | Bind the future Habitat PID/unit, ancestors, delegation, effective limits, counters, exposure, clock/sampling, protected comparisons and stop/cleanup bounds. The measured scope was an SSH session. H59 §44's ambiguous accounting sentence is resolved by the H10 command output. No dedicated Habitat limits or externally enforced isolation follow from these readings. [H10, §10, lines 238–284](../D10_Validation_Feasibility_and_Initial_Scope_H10.md) · [H59, §44](../../03_Integrated_Design.md) |

The authenticated archive contains the executed `collect.py`, `host-readback.ps1` and `reef_readback.py` alongside their source hashes. A later active step still requires a bound target, an external stop path and evidence for the specific claim. [H2, §§3.7–3.9](../D10_Validation_Feasibility_and_Initial_Scope_H2.md)

[windows]: ../../Evidence_Access.md#external-057
[reef]: ../../Evidence_Access.md#external-053
[inventory]: ../../Evidence_Access.md#external-052
[run]: ../../Evidence_Access.md#external-055
[frozen-bindings]: ../../Evidence_Access.md#external-056
[success]: ../../Evidence_Access.md#external-051
[initial]: ../../Evidence_Access.md#external-049
[transport]: ../../Evidence_Access.md#external-050
[bundle]: ../../Evidence_Access.md#external-054
