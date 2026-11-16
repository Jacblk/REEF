# REEF Topic Conclusion Package | D10 Validation, Feasibility, and Initial Scope

> Handoff version: H8 (2026-11-13). Status: after QEMU/KVM backend initialization passed in H7, an Ubuntu Server 26.04.1 Live guest actually booted, and execution of its independent kernel `7.0.0-30-generic` was observed. Checks showed 2 vCPUs, about 2 GiB RAM, an ISO CD-ROM and live loop devices, and no persistent virtual disk. The user confirmed that after the guest ran `sudo poweroff`, SSH, uptime, and memory on the outer `reef-core-01` remained normal. The G2-b guest startup and normal shutdown items passed. Forced stopping and residual processes have not been tested, so the full G2-b gate is still in progress. G2-c has only a preliminary observation that the outer VM responded while the guest was running. Kernel crashes, resource limits, privilege violations or escapes, and actual isolation remain unverified. G3/G4 are incomplete.
> Inputs: guide H37, shared baseline H14, register H37, integrated design H36, D10/H1–H7, D04/H2, D06/H12, D08/H6, D09/H3, and the guest/host screenshots and explicit confirmation supplied by the user this round.
> The user made no new architecture decisions or rejections this round. No B/P/Q/R entries were added. B26/B28 stand. P54, Q03, and Q31 were updated to reflect actual guest startup, visible resources, and normal shutdown. The shared baseline remains H14.
> Official path: `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H8.md`. The original H7 package is retained as the preceding snapshot.

## 1. Questions addressed and principal findings this round

H6 established that the current VMware → Ubuntu guest exposes AMD-V and has the prerequisite KVM device and kernel modules. This round obtained the results of the user's permission checks inside `reef-core-01`, the QEMU installation, and a backend initialization that explicitly selected KVM.

**Principal finding: There is positive evidence for KVM backend initialization, actual guest OS startup, execution of an independent guest kernel, resources visible to the guest, and normal guest shutdown.** The guest booted a live installer environment from the Ubuntu Server 26.04.1 ISO. Its `uname -a` output showed kernel `7.0.0-30-generic`, distinct from `7.0.0-43-generic` on the outer `reef-core-01`. The user confirmed that the second screenshot of the outer VM was taken after running `sudo poweroff` in the guest. SSH to the outer VM remained available, uptime increased from 29 to 30 minutes, and used memory stayed at about 2.6 GiB.

These results demonstrate execution of an independent guest kernel in the current nested KVM environment and show that normal guest shutdown did not immediately take down the outer VM. They do not validate fault isolation, security boundaries, cleanup after forced termination, hard resource limits, or a production Habitat.

Observations to date:

- The output of `id -nG` includes `kvm`. A persistent group membership change had already added `reef-admin` to the `kvm` group. The group appeared in the new login session. Whether membership persists across a reboot has not been specifically tested.
- `test -r /dev/kvm && test -w /dev/kvm` returned `kvm-device-access: yes`.
- The output of `lsmod` includes `kvm_amd` and `kvm`.
- Both `qemu-system-x86_64 --version` and `qemu-img --version` reported QEMU 10.2.1 (Debian/Ubuntu package version `1:10.2.1+ds-1ubuntu3.3`).
- `qemu-system-x86_64 -accel help` lists `tcg`, `mshv`, and `kvm`. This shows only which backends the binary lists. The test command explicitly selected `-accel kvm`.
- In the QEMU Monitor, `info kvm` returned `kvm support: enabled`. The subsequent `quit` exited normally.

### 2.3 Guest OS, kernel, resources, and normal shutdown (added in H8)

The user then booted `reef-habitat-probe-01` from an Ubuntu Server 26.04.1 Live ISO. QEMU used `-accel kvm`, `-cpu host,-svm`, `-smp 2`, `-m 2G`, and `-nic none`, with `-cdrom` pointing to the ISO and VNC bound only to `127.0.0.1:1`. No persistent disk, shared directory, or hardware passthrough was configured.

The user connected to tty2 in the guest via TigerVNC and ran `uname -a`, observing:

```text
Linux ubuntu-server 7.0.0-30-generic #30-Ubuntu SMP PREEMPT_DYNAMIC ... x86_64 GNU/Linux
```

This differs from kernel `7.0.0-43-generic` on the outer `reef-core-01`, supporting the conclusion that the guest ran its own Linux kernel rather than sharing the outer kernel.

Inside the guest, `lscpu` showed two online CPUs (0,1), with KVM as the hypervisor vendor and full as the virtualization type. The reported CPU model was AMD Ryzen 7 9800X3D. This is the model exposed by the virtual CPU and does not indicate exclusive use of a physical CPU. `free -h` showed 1.9 GiB total memory, 488 MiB used, 1.4 GiB available, and 0 swap. These values describe the resources visible to the guest and do not demonstrate enforcement of hard isolation limits.

`lsblk` showed only an `sr0` CD-ROM of about 2.7G, the live environment's loop devices, and a 4K `fd0` device. No persistent writable virtual disk such as `/dev/vda` or `/dev/sda` was observed. This finding is limited to the devices enumerated by this guest in this run.

The user confirmed that the second screenshot of the outer VM was taken after `sudo poweroff` ran in the guest. Following normal guest shutdown, SSH to the outer `reef-core-01` remained available. Between the two observations, outer VM uptime increased from 29 to 30 minutes. Both observations showed about 2.6 GiB of used memory, 4.6 GiB available, and 0 swap. This supports continued availability of the outer VM during normal shutdown. It did not directly check whether the QEMU process had exited or whether all `/dev/kvm` file descriptors and temporary resources had been released.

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
| G2-b: Actual guest OS startup and independent kernel execution | Passed | An Ubuntu Server 26.04.1 Live guest booted. In tty2, `uname -a` showed `7.0.0-30-generic`, distinct from the outer kernel. |
| G2-b: Normal shutdown | Passed | The user confirmed that SSH to the outer VM remained available after the guest ran `sudo poweroff`. Uptime increased from 29 to 30 minutes. QEMU process and FD cleanup were not checked directly. |
| G2-b: Forced stopping and observation of residual resources | Not run | A running guest has not been terminated through the QEMU Monitor or the outer VM. No check has yet been made for residual processes, KVM file descriptors, or temporary resources. |
| G2-c: External guest control, isolation, resource boundaries, and effects of failure | Not passed / incomplete | Preliminary observations show the outer VM responding while the guest runs. Kernel crashes, forced termination, CPU/RAM/I/O hard limits, bypasses via network or shared paths, privilege violations or escapes, and the effects of outer VM failure have not been tested. |
| G3: Controlled recovery from independent materials | Not run | The B25 objective stands. No drill has tested independent media or loss of the original host. |
| G4: Limited autonomous integration | Not run | Dependencies including D03/D05/D07 are still outstanding. |

The precise conclusion is therefore: **G2-b has positive evidence for guest startup and normal shutdown. Forced stopping and residual resources have not been tested, so G2-b as a whole is still in progress. G2-c has only passive availability observations. Active fault and isolation validation has not begun.** These limited results do not establish that the Habitat is ready for Agents to use.

## 4. Permissions and security boundaries

Giving `reef-admin` membership in the `kvm` group provides the operational privileges required for the current infrastructure experiment. The `/dev/kvm` device allows creation and control of virtual machines, a capability with significant effects. Future Agents should not receive it directly by default.

The subsequent REEF candidate architecture should still be managed by the restricted hosting executor for Core: verifying the calling entity, target habitat, resource quotas, image sources, network/storage device configurations, and stop permissions. The agent only requests its own Habitat lifecycle through the managed interface, and does not directly gain access to `/dev/kvm`, the host shell, any disk paths, or hardware passthrough permissions. This is a candidate design constraint; it does not indicate that the corresponding executor has been implemented yet.

The H7 pure backend initialization command does not involve any network connections, shared directories, disk images, or direct device interactions. The H8’s Guest mode only mounts the verified Ubuntu ISO image as the CD-ROM. It uses the `-nic none` parameter, and does not have any persistent disks, shared directories, or USB/PCI/GPU interfaces. It also doesn’t store any real-agent-related data. After the guest device is shut down normally, the outer layer remains functional. However, no residual processes or resources associated with QEMU have been checked yet. Additionally, there is no evidence to suggest that a verified secure isolation has been established between the guest device and `reef-core-01`.

The current situation regarding B28 in Windows hosts remains valid: the current startup policy prevents the Hypervisor from starting along with Windows. VBS/HVCI thus does not serve as a secure boundary during operation. The initialization of QEMU and KVM has been successful. However, this does not offset the losses caused by the reduction in host-side security measures. The D08 threat model remains consistent with those defined in H6 §3.

## 5. Next step: Force shutdown, monitor for any remaining issues, and handle any controlled kernel failures.

The processes of starting the guest OS, executing the independent kernel, and performing a normal shutdown have been completed. Next, no system will be installed, nor any persistent disks will be created. We will proceed by filling in the necessary aspects of the lifecycle and fault tolerance in order of decreasing risk:

1. **Forced shutdown and residual observation:** Reboot the same guest instance that has no disk and no network connection. When the guest is running normally, use the QEMU Monitor to execute `quit` to simulate a forced termination from the outside. Next, check whether the QEMU process has terminated, whether SSH is still available, whether the uptime and memory values are normal, and whether the process still holds `/dev/kvm`. This test will discard the current Live session state of the Guest, thereby not affecting any persistent data.
2. **Controlled Guest Kernel Panic:** Only after confirming that the guest host no longer has any persistent disks, networks, shared directories, or direct access devices, can we evaluate whether a kernel panic triggered by Guest SysRQ is possible. First, check whether the SysRq function is enabled, how to trigger a panic event, and how to terminate the guest process using the QEMU Monitor. Do not execute any panic-related commands from outside the system.
3. **Resource boundaries:** The guest currently has 2 vCPUs and approximately 1.9 GiB of RAM. These values represent only the available resources. We will conduct further measurements to determine the actual impact of CPU, memory, and I/O performance on the guest system. Please note that these available values should not be considered as hard limits.
4. **Overstepping authority and acting in a way that goes against rules:** In the subsequent phase, we will test the network devices' default settings, shared paths, management interfaces, old write paths, and guest external controls according to the G2-c plan. The isolation is not established through a single normal shutdown in this round of testing.

Any subsequent boot must retain `-nic none`, mount no shared directories, use no USB/PCI/GPU passthrough, and add no persistent disk. Before changing these boundaries, state the purpose, risks, and scope of approval separately.
## 6. Decision status and dependencies

- **Confirmed:** B28: Current startup strategy for the Windows host hypervisor; B26: Hierarchical advancement order. Both remain unchanged in this round of updates.
- **Candidates:** P54: Currently, the configuration involving VMware→Ubuntu→KVM is still considered a primary candidate for verification in G2-b/G2-c scenarios. Independent Linux/KVM hosts are reserved as backup options. No production backend has been selected yet.
- **Partial solution:** Q03: Obtaining evidence regarding the initialization of AMD-V, KVM devices, user access, KVM modules, and QEMU backend components. Issues related to internal Habitat structures, external control over guests, resource/fault isolation, and recovery mechanisms remain unresolved. Q31 still requires B26 to handle the aspects related to ranges/orders. The criteria for evidence and the requirements for complete implementation have not been determined yet.
- **Pending decision:** The current eligibility and prior execution mechanisms for Q12/Q17, the specific recovery objects/locations/values/exercises for Q29, and the acceptance thresholds and ranges for Q31; D03/D05/D07 depend on maintaining these conditions.
- **Running sub-items that have been observed/approved:** The guest OS is actually started, and the independent guest kernel operates independently. The system has 2 vCPU cores and approximately 1.9 GiB of memory capacity. It runs as an ISO Live image without any persistent virtual disks. After the guest is shut down properly, the outer SSH server, uptime information, and memory usage remain normal.
- **Not verified yet:** Forced QEMU termination and residual processes or file descriptors; guest kernel panic; hard CPU/RAM/IO limits; network or storage bypasses; unauthorized access or escape; full fault isolation; B25/G3 recovery; and G4's autonomous end-to-end cycle.

There are no new B/P/Q/R numbers in this round. The total number of numbers for B01–B28, P50–P54, Q01–Q31, and R01–R05 remains unchanged. Only the evidence and progress related to P54, Q03, and Q31 have been updated; no new architectural options have been added.

## 7. Archive handoff

- The original H7 package remains unchanged. Newly added file: `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H8.md`. This file records information regarding the successful startup of the guest system, the availability of resources, and the overall usability after a normal shutdown process.
- Navigation: H37 → H38. Update the status of D10’s current entries and G2-b/G2-c-related evidence.
- Decision Register: H37 → H38, updated P54, Q03, Q31; no new B/P/Q/R additions.
- Integrated Design: H36 → H37. Added evidence and boundaries related to the guest kernel/resources involved in this round of operations, as well as normal shutdown procedures.
- Shared Baseline remains at H14; no new user architecture decisions have been made in this round.
- Historical copies: Navigation H37, register H37, Integrated Design H36 saved in `Historical_Archive/`; the original packages of D10/H1—H7 are retained.

No guest operating system was installed in this instance, nor were any persistent disks created, networks connected, shared directories mounted, or direct devices utilized. After the guest machine is shut down properly, the outer layer remains available for use. Forced termination, process/fd cleanup, Guest kernel panic, G2-c isolation, and G3/G4 not yet executed. The results should be saved by writing them back into the receipts, directory lists, and main text sections respectively.


## 8. New evidence in H8, findings, and criteria for the next phase

### 8.1 Empirical evidence from this round

| Evidence items | Observations provided by users | Conclusions can be supported. | It cannot be inferred |
| --- | --- | --- | --- |
| Guest Kernel | On tty2, `uname -a` showed Ubuntu Server 26.04.1 Live, kernel `7.0.0-30-generic`, and x86_64. | The guest has actually started and executed the independent Linux kernel. | This does not indicate that the Agent is capable of independently replacing or modifying the kernel. It also does not prove the level of isolation. |
| CPU | `lscpu` shows 2 available CPUs, with Hypervisor vendor set to KVM. The virtualization mode is set to full. | The guest machine has 2 vCPUs and runs under KVM infrastructure. | This does not establish that CPU shares, caps, or fairness are enforced. A displayed processor model does not imply exclusive use of a physical CPU. |
| Memory | `free -h`: 1.9 GiB total, 488 MiB used, 1.4 GiB available, Swap 0 | The visible memory for the guest device matches the 2 GiB configuration. | It cannot be proven whether the hard limits in the outer cgroup/host layer, the impact of OOM, or the protection mechanisms under pressure are effective. |
| Storage | `lsblk` shows that `sr0` contains approximately 2.7G for the CD-ROM, a Live loop device, and 4K storage for `fd0`. No persistent virtual disk is detected. | This is an observation conducted using ISO Live; no ordinary persistent writable virtual disks are used. | It is not proven that all temporarily written data does not exist; it is based solely on the current device enumeration. |
| Normal shutdown | The user successfully executed `sudo poweroff` on the guest machine, and obtained a second screenshot of the external interface. | SSH into the outer environment remained available after the Guest shut down normally. Uptime increased from 29 to 30 minutes, and memory held at about 2.6 GiB used and 4.6 GiB available. | The QEMU PID and KVM FD were not directly checked. All temporary files and resources were released. This does not indicate a guest panic or forced termination; it remains safe. |

### 8.2 G2 status update

- **G2-a:** There is conclusive evidence for AMD-V/KVM platforms. The host’s security status remains consistent with the records from H6/B28.
- **G2-b:** All items related to KVM devices, account access, modules, QEMU installation, KVM backend initialization, actual startup of the Guest OS/execution of its independent kernel, and proper shutdown of the Guest are confirmed to be valid. Forced stopping and residual-resource checks have not yet been performed, so the full G2-b gate remains in progress.
- **G2-c:** It seems that the outer SSH layer is still available during the shutdown process for guests only. However, this cannot be considered a reliable non-destructive test. Factors such as kernel crashes, resource constraints, external control by guests, bypassing network/sharing paths, unauthorized access/escape, and external failures have not been taken into consideration. Therefore, this result cannot be considered conclusive.
- **G3/G4:** There is no new evidence of controlled recovery or limited autonomous integration of independently stored recovery materials.

### 8.3 Recommended order for the next steps

First, perform forced termination and residual checks on the QEMU instance under conditions where there is no disk, network, sharing, or direct communication involved. After that, assess the situation regarding the guest kernel panic separately. Do not send kernel fault commands related to the outer layer `reef-core-01` to the guest. Panic operations must only be performed through the guest’s tty2 interface, and it is necessary to ensure that the recovery/termination methods are properly implemented before proceeding.

No new architectural decisions or numbers were made in this round. B26/B28 remain unchanged. P54/Q03/Q31 are updated only based on actual operational evidence.