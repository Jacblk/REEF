# REEF Topic Conclusion Package | D10 Validation, Feasibility, and Initial Scope

> Handoff version: H7 (2026-11-13). Status: the QEMU 10.2.1 KVM backend initialization check is complete. In the QEMU monitor, `info kvm` returned `kvm support: enabled`. This command uses the `-S` option to pause the vCPU. The guest operating system is not started, and no guest commands are executed. Therefore, only the “QEMU KVM backend initialization” component for G2-b has been passed. The full criteria for G2-b have not been met yet. G2-c/G3/G4 still haven’t met the requirements.
> Input: Navigation H36, Shared Baseline H14, Register H36, Integrated Design H35; D10/H1—H6, D04/H2, D06/H12, D08/H6, D09/H3, as well as the SSH screenshots provided by this round of users.
> No new user architecture decisions or refusals in this round, no additional B/P/Q/R. B26/B28 remain unchanged; P54, Q03, and Q31 are updated based on actual KVM backend initialization evidence. The Shared Baseline H14 remains unchanged.
> Formal path: `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H7.md`.

## 1. Questions addressed and principal findings this round

H6 established that the current VMware → Ubuntu guest exposes AMD-V and has the prerequisite KVM device and kernel modules. This round obtained the results of the user's permission checks inside `reef-core-01`, the QEMU installation, and a backend initialization that explicitly selected KVM.

** Key conclusion: The KVM backend initialization component of QEMU has been enabled. No guest operating system was launched.** This goes beyond simply stating that the module exists, or that KVM backend is included during QEMU compilation. It still cannot serve as proof of an independent guest kernel, isolation using Habitat, or its readiness for production use.

Observations to date:

- The output of `id -nG` includes `kvm`. A persistent group membership change had already added `reef-admin` to the `kvm` group. The group appeared in the new login session. Whether membership persists across a reboot has not been specifically tested.
- `test -r /dev/kvm && test -w /dev/kvm` returned `kvm-device-access: yes`.
- The output of `lsmod` includes `kvm_amd` and `kvm`.
- Both `qemu-system-x86_64 --version` and `qemu-img --version` reported QEMU 10.2.1 (Debian/Ubuntu package version `1:10.2.1+ds-1ubuntu3.3`).
- `qemu-system-x86_64 -accel help` lists `tcg`, `mshv`, and `kvm`. This shows only which backends the binary lists. The test command explicitly selected `-accel kvm`.
- In the QEMU Monitor, `info kvm` returned `kvm support: enabled`. The subsequent `quit` exited normally.

## 2. Empirical evidence from this round

### 2.1 User privileges, kernel modules, and software

| Check | Screenshot observation | Supported conclusion | What this does not establish |
| --- | --- | --- | --- |
| User groups | `id -nG` includes `kvm` | The current login session has `kvm` group membership | Persistence across reboot has not been specifically tested. This does not imply that Agents should join the group. |
| Device access | Read/write tests on `/dev/kvm` returned `yes` | The current `reef-admin` process has read and write access to the device | This does not grant the same access to every process, Core, or any Agent. |
| Kernel modules | `lsmod` shows `kvm_amd` and `kvm` | The AMD KVM module and generic KVM module are loaded in the guest | This does not demonstrate support for arbitrary guests or device passthrough, or validate an isolation policy. |
| QEMU | `qemu-system-x86_64` and `qemu-img` both report 10.2.1 | The QEMU command-line and disk tools are installed and executable | This does not mean a disk has been created or a guest OS installed. |
| Compiled backends | `tcg`, `mshv`, `kvm` | The current QEMU binary lists these accelerators | They may not all work on this machine. This round explicitly selected KVM. |

### 2.2 QEMU KVM backend initialization command

The user ran the following command:

```bash
qemu-system-x86_64 \
  -machine q35 \
  -accel kvm \
  -cpu host \
  -smp 1 \
  -m 512M \
  -nodefaults \
  -display none \
  -S \
  -monitor stdio
```

The QEMU Monitor showed:

```text
QEMU 10.2.1 monitor - type 'help' for more information
(qemu) info kvm
kvm support: enabled
(qemu) quit
```

The command explicitly specified `-accel kvm`, ruling out TCG emulation for this result. QEMU successfully created its VM object and initialized the KVM backend. The Monitor reported KVM support enabled, and the process then exited normally.

**Key limitation:** `-S` keeps the virtual CPUs paused at startup. The command provided no `-kernel`, `-initrd`, boot disk, or ISO and did not cause any vCPU to execute guest instructions. This run therefore did not boot a guest OS or demonstrate that a guest kernel ran. It did not test guest crashes, escapes, resource exhaustion, or control from outside the guest.

## 3. G2 evidence status by tier

| Gate or item | Current status | Evidence and its limits |
| --- | --- | --- |
| G2-a: Platform documentation and AMD-V exposure | Positive evidence for key items | The user set the Windows host's hypervisor launch policy so that the hypervisor does not start with Windows. The VMware nesting option can be enabled. The Ubuntu guest sees `svm`, `Virtualization: AMD-V`, and `/dev/kvm`. The full Windows DeviceGuard state has not been read back since the change. |
| G2-b: KVM device and account access | Passed | The current groups of `reef-admin` include `kvm`, read/write checks on `/dev/kvm` return yes, and the `kvm_amd` and `kvm` modules are loaded. |
| G2-b: QEMU installation and KVM backend initialization | Passed | QEMU 10.2.1 is installed. The Monitor started with explicit `-accel kvm`, and `info kvm` returned enabled. |
| G2-b: The guest OS has been successfully launched. | Not run | In this round, the command `-S` is used to pause the vCPUs. There are no guest OS images/ISOs available, and no guest commands have been executed. |
| G2-b: Normal shutdown, forced termination, and residual monitoring | Not run | No observable lifecycle events for actual guest processes/devices/storage yet. |
| G2-c: External guest control, isolation, resource boundaries, and effects of failure | Not run | No tests have been conducted regarding guest kernel crashes, CPU/RAM/IO limitations, network/sharepath issues, or the impact of external cores. |
| G3: Controlled recovery from independent materials | Not run | The B25 objective stands. No drill has tested independent media or loss of the original host. |
| G4: Limited autonomous integration | Not run | Dependencies including D03/D05/D07 are still outstanding. |

Therefore, the accurate description of this round would be:** The KVM backend initialization for G2-b has been completed. The overall process for G2-b is still in progress, while G2-c has not yet started.** The local area has been expanded to make it available for use by agents.

## 4. Permissions and security boundaries

Giving `reef-admin` membership in the `kvm` group provides the operational privileges required for the current infrastructure experiment. The `/dev/kvm` device allows creation and control of virtual machines, a capability with significant effects. Future Agents should not receive it directly by default.

The subsequent REEF candidate architecture should still be managed by the restricted hosting executor for Core: verifying the calling entity, target habitat, resource quotas, image sources, network/storage device configurations, and stop permissions. The agent only requests its own Habitat lifecycle through the managed interface, and does not directly gain access to `/dev/kvm`, the host shell, any disk paths, or hardware passthrough permissions. This is a candidate design constraint; it does not indicate that the corresponding executor has been implemented yet.

This instance does not have any network interfaces, shared directories, disk images, ISO files, or any data related to agents that could be transmitted to QEMU. The testing process completed successfully in the Monitor. There is also no evidence to suggest that a secure isolation has been established between the guest and `reef-core-01`.

The current situation regarding B28 in Windows hosts remains valid: the current startup policy prevents the Hypervisor from starting along with Windows. VBS/HVCI thus does not serve as a secure boundary during operation. The initialization of QEMU and KVM has been successful. However, this does not offset the losses caused by the reduction in host-side security measures. The D08 threat model remains consistent with those defined in H6 §3.

## 5. Next step: Preparation for booting the minimum required guest operating system.

The next step is not to install the Agent directly, nor to create large disks. Instead, we should use a disposable Linux Guest to verify whether the “standalone guest kernel” can actually be started and executed to perform a few instructions. It is recommended that the initial startup range be limited to:

- 1–2 virtual CPUs, approximately 1–2 GiB of RAM. The exact capacity will be determined after checking the available resources on the guest machine.
- No network devices available (`-nic none`);
- No shared directories are mounted, no USB/PCI/GPU devices are used, and the host device is not exposed.
- It is recommended to start the process using existing Ubuntu Server ISO images with clear sources. If only the kernel is being verified, then it is possible to stay in the installer/rescue environment without installing the system onto a persistent disk.
- Discard any disk images that originate from unknown sources or contain actual data. Do not automatically create disks with large capacities.
- Records the initiation of processes, normal shutdowns, forced stops, and the availability of external Core components. Only after these records are completed will we proceed to G2-c fault isolation.

### 5.1 First, perform a read-only check on the existing startup materials.

Please execute the following read-only commands in `reef-core-01` to check whether there are already ISOs, kernels, initrd files, or QEMU disks available in the current user’s directory, as well as in the directories where common virtual machine images are stored:

```bash
find "$HOME" /var/lib/libvirt/images /var/lib/vm /opt /mnt \
  -maxdepth 4 -type f \
  \( -iname '*.iso' -o -iname 'vmlinuz*' -o -iname 'initrd*' -o -iname '*.qcow2' \) \
  -print 2>/dev/null
```

This command only lists the file path. It does not read the file content, mount the file, modify it, download it, or create any images. If there is no result, it doesn’t mean that there are no images anywhere in the system. It simply means that these common directories/levels haven’t been found.

If no suitable ISO image is available, then the user must choose or provide the Ubuntu Server 26.04.1 LTS ISO image for the next step. It will not automatically download ISO files, install the guest operating system, create persistent disks, or initiate new guests. After obtaining the image path and source, the startup and shutdown commands for devices without network connectivity, shared directories, or direct connections can be provided separately.

## 6. Decision status and dependencies

- **Confirmed:** B28: Current startup strategy for the Windows host hypervisor; B26: Hierarchical advancement order. Both remain unchanged in this round of updates.
- **Candidates:** P54: Currently, the configuration involving VMware→Ubuntu→KVM is still considered a primary candidate for verification in G2-b/G2-c scenarios. Independent Linux/KVM hosts are reserved as backup options. No production backend has been selected yet.
- **Partial solution:** Q03: Obtaining evidence regarding the initialization of AMD-V, KVM devices, user access, KVM modules, and QEMU backend components. Issues related to internal Habitat structures, external control over guests, resource/fault isolation, and recovery mechanisms remain unresolved. Q31 still requires B26 to handle the aspects related to ranges/orders. The criteria for evidence and the requirements for complete implementation have not been determined yet.
- **Pending decision:** The current eligibility and prior execution mechanisms for Q12/Q17, the specific recovery objects/locations/values/exercises for Q29, and the acceptance thresholds and ranges for Q31; D03/D05/D07 depend on maintaining these conditions.
- **Not verified yet:** The guest operating system is launched independently, with separate guest kernels in operation. There are also boundaries regarding network and storage resources. Failures are isolated from other systems. Resource limits are established. Features like B25/G3 recovery mechanisms and G4 autonomous closed-loop systems are also available.

There are no new B/P/Q/R numbers in this round. The total number of numbers for B01–B28, P50–P54, Q01–Q31, and R01–R05 remains unchanged. Only the evidence and progress related to P54, Q03, and Q31 have been updated; no new architectural options have been added.

## 7. Archive handoff

- Newly added file: `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H7.md`.
- Navigation: H36 → H37. Update the evidence for the current entry at D10, as well as the G2-b sub-item.
- Decision Register: H36 → H37, updated P54, Q03, Q31; no new B/P/Q/R additions.
- Integrated Design: H35 → H36. Added the results and boundaries for this round of KVM backend initialization.
- Shared Baseline remains at H14; no new user architecture decisions have been made in this round.
- Historical copies: Navigation H36, register H36, Integrated Design H35 saved in `Historical_Archive/`; original packages for D10/H1—H6 remain intact.

No changes were made to the configurations of Windows, VMware, or Ubuntu in this round. No guest operating systems were created or launched. No disks were created, and no network/sharing directories or devices were used for direct access. The results should be saved by writing them down in the confirmation form, along with the list of directories and the main text.
