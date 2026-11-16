# REEF Topic Conclusion Package | D10 Validation, Feasibility, and Initial Scope

> Handoff version: H10 (2026-11-13). Status: H9's evidence still stands for independent guest kernel execution, normal shutdown, panic detection and pause, QEMU exit, and continued availability of the outer VM. This round adds read-only cgroup v2 and systemd checks. At the root, the cpu, memory, and pids subtree controllers are enabled. The io controller is available but not enabled at the root. The current SSH scope has unlimited CPU, RAM, and PID settings, with IOAccounting=no. The foundations for resource management are confirmed. No dedicated Habitat scope has been created, no quota has been set, and no resource stress test has been run. Complete cleanup of KVM file descriptors and temporary resources, hard limits, and privilege violations or escapes remain unverified. G2-c has not passed as a whole, and G3/G4 are incomplete.
> Inputs: guide H39, shared baseline H14, register H39, integrated design H38, D10/H1–H9, D04/H2, D06/H12, D08/H6, D09/H3, and the user's screenshots of the read-only cgroup v2 / systemd / scope checks from this round.
> The user made no new architecture decisions or rejections this round. No B/P/Q/R entries were added. B26/B28 stand. P54, Q03, and Q31 were updated to reflect the evidence of guest panic detection and pause, QEMU exit, and continued outer VM availability. The shared baseline remains H14.
> Official path: `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H10.md`. The original H9 package is retained as the preceding snapshot.

## 1. Questions addressed and principal findings this round

H6 established that the current VMware → Ubuntu guest exposes AMD-V and has the prerequisite KVM device and kernel modules. This round obtained the results of the user's permission checks inside `reef-core-01`, the QEMU installation, and a backend initialization that explicitly selected KVM.

**Principal finding: There is positive evidence for KVM backend initialization, actual guest OS startup, execution of an independent guest kernel, resources visible to the guest, and normal guest shutdown. QEMU also detected one controlled guest panic and paused the guest while the outer VM remained available.** The guest booted a live installer environment from the Ubuntu Server 26.04.1 ISO. Its `uname -a` output showed kernel `7.0.0-30-generic`, distinct from `7.0.0-43-generic` on the outer `reef-core-01`. The user confirmed that the second screenshot of the outer VM was taken after running `sudo poweroff` inside the guest. SSH to the outer VM remained available, uptime increased from 29 to 30 minutes, and used memory stayed at about 2.6 GiB.

These results establish that an independent guest kernel actually ran in the current nested KVM environment, that normal guest shutdown did not immediately take down the outer VM, and that the outer VM remained available when QEMU detected this guest panic and paused the guest. They do not validate complete fault isolation, security boundaries, cleanup of all resources, hard resource limits, or a production Habitat.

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
| G2-b: QEMU exit after panic and check for a remaining process of the same name | Positive process-level evidence | After the guest panic, `quit` in the QEMU Monitor returned control to the outer shell. `pgrep -af reef-habitat-panic-probe-01` found no matches. KVM file descriptors and temporary files were not checked individually. |
| G2-c: Guest panic notification and pause, and outer VM survival | This controlled item passed. The overall gate remains incomplete. | QEMU reported `paused (guest-panicked)`. Outer SSH access, kernel, uptime, and memory remained normal. CPU/RAM/I/O hard limits, external guest control, bypasses via network or shared paths, privilege violations, and escapes remain unverified. |
| G3: Controlled recovery from independent materials | Not run | The B25 objective stands. No drill has tested independent media or loss of the original host. |
| G4: Limited autonomous integration | Not run | Dependencies including D03/D05/D07 are still outstanding. |

The precise conclusion is therefore: **G2-b has positive evidence for guest startup and normal shutdown, and for QEMU exiting after panic with no remaining process of the same name. Complete cleanup of KVM file descriptors and temporary resources has not been checked item by item. The G2-c item for guest panic detection and pause with outer VM survival passed. G2-c as a whole has not passed.** These limited results do not establish that the Habitat is ready for Agents to use.

## 4. Permissions and security boundaries

Giving `reef-admin` membership in the `kvm` group provides the operational privileges required for the current infrastructure experiment. The `/dev/kvm` device allows creation and control of virtual machines, a capability with significant effects. Future Agents should not receive it directly by default.

The subsequent REEF candidate architecture should still be managed by the restricted hosting executor for Core: verifying the calling entity, target habitat, resource quotas, image sources, network/storage device configurations, and stop permissions. The agent only requests its own Habitat lifecycle through the managed interface, and does not directly gain access to `/dev/kvm`, the host shell, any disk paths, or hardware passthrough permissions. This is a candidate design constraint; it does not indicate that the corresponding executor has been implemented yet.

The H7 pure backend initialization command does not involve any network connections, shared directories, disk images, or direct device interactions. The H8’s Guest mode only mounts the verified Ubuntu ISO image as the CD-ROM. It uses the `-nic none` parameter, and does not have any persistent disks, shared directories, or USB/PCI/GPU interfaces. It also doesn’t store any real-agent-related data. After the guest device is shut down normally, the outer layer remains functional. However, no residual processes or resources associated with QEMU have been checked yet. Additionally, there is no evidence to suggest that a verified secure isolation has been established between the guest device and `reef-core-01`.

The current situation regarding B28 in Windows hosts remains valid: the current startup policy prevents the Hypervisor from starting along with Windows. VBS/HVCI thus does not serve as a secure boundary during operation. The initialization of QEMU and KVM has been successful. However, this does not offset the losses caused by the reduction in host-side security measures. The D08 threat model remains consistent with those defined in H6 §3.

## 5. Next steps: verify resource cleanup and establish controlled resource limits

There is conclusive evidence indicating that the guest operating system is actually started, the independent kernel is executed, normal shutdown procedures are carried out, and both panic detection/pause mechanisms are functioning properly. Additionally, there is evidence of the existence of surviving components within the outer layer. In the next step, neither the system nor any persistent disks will be installed. First, we need to clean up and verify the read-only resources. After that, we will evaluate the boundaries of the controlled resources.

1. **Resources/Residual Read-Only Verification:** In this round, the QEMU executed the `quit` command after a guest panic occurred. The command `pgrep -af reef-habitat-panic-probe-01` yielded no results, which provides evidence of process-level termination. Next, we will perform a read-only check on the experimental directory, the list of current QEMU processes, and the system’s temporary directories. It has been determined that all temporary resources associated with KVM FD have been cleared.
2. **Resource boundaries:** The Guest currently sees 2 vCPUs and about 1.9 GiB of RAM. This establishes only the configuration visible to it. First check the outer cgroup v2, the systemd scope, and which resources are charged to the QEMU process. Then design low-intensity tests for CPU, memory, and I/O limits. It is not allowed to exhaust all resources during the process.
3. **External control and bypass for guests:** Without introducing any network/shared/host-based mechanisms, it’s necessary to clarify the boundaries between QEMU Monitor, the host file system, `/dev/kvm`, process signals, and management tools. Future testing will focus on designing limited positive/negative scenarios.
4. **G3/G4:** The restoration of independently stored recovery materials and limited autonomous integration will continue in accordance with the B25/B26 sequence. They will not be activated prematurely just because a single Panic sub-item has been approved.

Any subsequent boot must retain `-nic none`, mount no shared directories, use no USB/PCI/GPU passthrough, and add no persistent disk. Before changing these boundaries, state the purpose, risks, and scope of approval separately.
## 6. Decision status and dependencies

- **Confirmed:** B28: Current startup strategy for the Windows host hypervisor; B26: Hierarchical advancement order. Both remain unchanged in this round of updates.
- **Candidates:** P54: Currently, the configuration involving VMware→Ubuntu→KVM is still considered a primary candidate for verification in G2-b/G2-c scenarios. Independent Linux/KVM hosts are reserved as backup options. No production backend has been selected yet.
- **Partial solution:** Q03: Obtaining evidence regarding the initialization of AMD-V, KVM devices, user access, KVM modules, and QEMU backend components. Issues related to internal Habitat structures, external control over guests, resource/fault isolation, and recovery mechanisms remain unresolved. Q31 still requires B26 to handle the aspects related to ranges/orders. The criteria for evidence and the requirements for complete implementation have not been determined yet.
- **Pending decision:** The current eligibility and prior execution mechanisms for Q12/Q17, the specific recovery objects/locations/values/exercises for Q29, and the acceptance thresholds and ranges for Q31; D03/D05/D07 depend on maintaining these conditions.
- **Running sub-items that have been observed/approved:** The guest OS is actually started; the independent guest kernel operates independently. The system has 2 vCPU cores and approximately 1.9 GiB of memory available. There are no persistent virtual disks involved in the ISO Live mode operation. After a normal shutdown, the outer layer remains functional. If the guest experiences a panic, QEMU will detect it and pause the process. After the panic occurs, QEMU exits, and no processes with the same name are found. The outer layer’s SSH connectivity, kernel status, uptime, and memory parameters remain normal.
- **Not verified yet:** Complete cleanup of KVM FD/temporary resources, hard limits on CPU/RAM/IO resources, network/storage bypass mechanisms, external control over the Guest instance, unauthorized operations/escape attempts, full fault isolation, recovery mechanisms such as B25/G3, and autonomous closed-loop recovery capabilities at G4 level.

There are no new B/P/Q/R numbers in this round. The total number of numbers for B01–B28, P50–P54, Q01–Q31, and R01–R05 remains unchanged. Only the evidence and progress related to P54, Q03, and Q31 have been updated; no new architectural options have been added.

## 7. Archive handoff

- The H7/H8 original files remain intact. New file added: `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H9.md`. This file records information related to guest panic notifications, suspension procedures, QEMU exit scenarios, and maintaining the system’s overall availability.
- Navigation: H38 → H39. Update the status of D10’s current entries and G2-b/G2-c-related evidence.
- Decision Register: H38 → H39, update P54, Q03, Q31; no new B/P/Q/R additions.
- Integrated Design: H37 → H38. Added features such as a pause during the guest panic process, QEMU exit, no residual processes after termination, and no external evidence or traces of the process.
- Shared Baseline remains at H14; no new user architecture decisions have been made in this round.
- Historical copies: Navigation H38, register H38, Integrated Design H37 saved in `Historical_Archive/`; Shared Baseline H14 remains unchanged; D10/H1—H8 original packages are retained.

This instance has no Guest OS installed, no persistent disks created, no network connections established, no shared directories mounted, and no direct devices connected. After the Guest Panic was detected/paused, the outer layer remains available. QEMU has exited, and there are no processes with the same name. Complete cleanup of KVM file descriptors and temporary resources, hard resource limits, unauthorized access or escape, and G3/G4 remain unverified. The results should be saved by writing them back into the receipts, directory lists, and main text sections respectively.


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

H9 has completed the detection/pause of guest panics and the exit from QEMU. Next, proceed as described in §5 to perform read-only resource/remaining verification. First, check the ownership of resources under cgroup v2 and systemd. Then, conduct experiments to determine the limits of limited resources. Do not proceed directly to whole-machine resource exhaustion, malicious escape attempts, or attacks on the host kernel.

No new architectural decisions or numbers were made in this round. B26/B28 remain unchanged. P54/Q03/Q31 are updated only based on actual operational evidence.

## 9. H9 evidence of guest panic isolation and QEMU exit

### 9.1 Configuration for this round

The QEMU startup screenshot provided by the user shows the usage for this round:

```bash
qemu-system-x86_64 \
  -name reef-habitat-panic-probe-01 \
  -machine pc \
  -accel kvm \
  -cpu host,-svm \
  -smp 2 \
  -m 2G \
  -cdrom "$HOME/reef-lab/iso/ubuntu-26.04.1-live-server-amd64.iso" \
  -boot order=d \
  -nic none \
  -device pvpanic-pci \
  -vnc 127.0.0.1:1 \
  -monitor stdio \
  -no-reboot \
  -action panic=pause
```

The screenshot of the guest prechecks shows kernel `7.0.0-30-generic`, `kernel.sysrq=176`, and `kernel.panic=0`. The file `/proc/sysrq-trigger` exists, and the `pvpanic` and `pvpanic_pci` modules are loaded.

### 9.2 Panic event and QEMU state

The user subsequently supplied a screenshot of the QEMU Monitor in which `info status` returned:

```text
VM status: paused (guest-panicked)
```

This is QEMU's explicit status report for a guest panic, consistent with the `pvpanic-pci` device and the `-action panic=pause` setting. QEMU did not automatically restart the guest. The user then entered `quit` in the Monitor and returned to the outer shell. The screenshot does not show a complete guest panic stack trace, so no cause or specific kernel call path is recorded.

### 9.3 Continued outer VM availability and QEMU exit

The outer SSH baseline before the panic showed hostname `reef-core-01`, kernel `7.0.0-43-generic`, uptime of 21 minutes, about 2.6 GiB of used memory, and about 4.6 GiB available. After the panic and QEMU `quit`, commands still ran over outer SSH. Uptime rose to 24 minutes, the kernel was unchanged, and used/available memory was about 2.6/4.6 GiB. `pgrep -af reef-habitat-panic-probe-01` produced no matches. The user previously confirmed that any reboots between separate screenshots explaining other differences in uptime were deliberate. The 21→24 minute comparison immediately before and after this panic shows no outer VM reboot.

**Confirmed results:** QEMU detected the guest panic and paused the guest. The QEMU process subsequently exited. No remaining QEMU process of the same name was observed. The outer Ubuntu VM did not reboot and SSH remained available.

**Unverified:** cleanup of all KVM file descriptors, temporary files, memory mappings, and other resources; protection through hard limits or under resource pressure; host survival under every possible guest crash; guest escape resistance; bypasses through devices, networks, or shared directories; production-grade isolation; or B25 independent recovery.

### 9.4 G2 status update

| Sub-items | Current status | Limits of the evidence |
| --- | --- | --- |
| G2-b: Guest-based/standalone kernels | Passed | H8’s `uname -a` and QEMU/KVM-related evidence |
| G2-b: CPU/memory visibility, no persistent storage required | Through (visibility/this device enumeration) | This does not mean that hard limits or all temporary writes are absent. |
| G2-b: Normal shutdown | Passed | After the user executes `sudo poweroff`, the outer layer remains available. |
| G2-b: QEMU exits after a panic occurs; processes with the same name leave no traces behind. | Through (process-level observation) | Not yet checked whether all KVM FD/temporary files have been cleaned up. |
| G2-c: Panic notifications/pausing and external survival mechanisms | Through (this controlled sub-item) | Does not represent all possible failure modes or complete isolation |
| G2-c: Hard limits for CPU/RAM/IO resources | Unverified | No pressure/limit tests have been conducted. |
| G2-c: Guest external control, bypass, unauthorized access/evasion | Unverified | No attack surface testing has been conducted. |
| G3/B25: Independently stored recovery materials under controlled recovery | Unverified | No recovery drills have been conducted. |
| G4: Limited autonomous integration | Unverified | Not implemented/tested |

G2-c is not marked as passed overall. G2-b has positive evidence for the process-exit item, but full cleanup of file descriptors and temporary resources still needs verification.

### 9.5 Next steps

The next step is a read-only check of residual resources after QEMU exits: verify there is no match for the named process, check for unexpected persistent disks, shared directories, or network devices, and inspect the experiment's temporary directory. Then assess the limits in the QEMU launch configuration and the boundaries of the outer hosting environment. For now, do not test host kernel attacks, malicious escapes, or whole-machine resource exhaustion. Continue with no network, shared directories, persistent disks, or device passthrough.


## 10. H10 read-only verification of cgroup v2, systemd, and the current scope

### 10.1 Actual output supplied by the user

The user ran read-only checks on the outer `reef-core-01` (Ubuntu Server 26.04.1 LTS, systemd 259.5-0ubuntu3.4) and observed:

```text
stat -fc '%T' /sys/fs/cgroup
cgroup2fs

cat /sys/fs/cgroup/cgroup.controllers
cpuset cpu io memory hugetlb pids rdma misc dmem

cat /sys/fs/cgroup/cgroup.subtree_control
cpu memory pids

cat /proc/self/cgroup
0::/user.slice/user-1000.slice/session-1.scope

systemctl --version
systemd 259 (259.5-0ubuntu3.4)

systemctl show -p DefaultCPUAccounting -p DefaultMemoryAccounting -p DefaultIOAccounting
DefaultIOAccounting=no
DefaultMemoryAccounting=yes
```

`DefaultCPUAccounting` was absent from the screenshot's output. No yes or no value can be inferred from its absence. A separate query is needed.

For the current SSH scope, the user read the following:

```text
ControlGroup=/user.slice/user-1000.slice/session-1.scope
CPUQuotaPerSecUSec=infinity
IOAccounting=no
MemoryAccounting=yes
MemoryHigh=infinity
MemoryMax=infinity
TasksMax=infinity
```

The corresponding cgroup file values were:

```text
cpu.max: max 100000
memory.max: max
memory.high: max
pids.max: max
```

The query loop did not list `io.max`. At the root, `/sys/fs/cgroup/cgroup.subtree_control` currently contains only `cpu memory pids`. Although `io` is among the available controllers, it was not shown as enabled for child cgroups at the root.

### 10.2 Conclusions supported by the evidence

1. **cgroup v2 is mounted.** The observed filesystem type was `cgroup2fs`.
2. **The CPU, memory, and pids controllers are enabled for child cgroups at the root.** The root `cgroup.subtree_control` shows `cpu memory pids`.
3. **The I/O controller is available but is not currently enabled for the root's subtree.** `cgroup.controllers` includes `io`, while `cgroup.subtree_control` does not include `io`. This does not show that systemd cannot enable it on demand. Do not bypass systemd management by writing directly to cgroup files.
4. **The current SSH scope shows no explicit CPU bandwidth limit, memory high watermark or hard limit, or PID count limit.** The settings are `cpu.max=max 100000`, `memory.high=max`, `memory.max=max`, and `pids.max=max`. These findings describe this SSH scope only. They do not establish the limits of the entire system, a QEMU scope, or a future Habitat.
5. **Some default accounting settings are visible.** The results show `DefaultMemoryAccounting=yes` and `DefaultIOAccounting=no`. The default CPU accounting property was not shown, so it remains unknown.
6. The systemd version is `259.5-0ubuntu3.4`. Its transient scope and resource-control capabilities can be investigated further, but no test scope has been created and no resource properties have been applied.

### 10.3 What the evidence does not establish

- Unlimited values in the SSH scope do not establish that every systemd unit or slice, or the entire Ubuntu system, lacks limits.
- The current absence of `io` from the root's enabled subtree controllers does not establish that systemd can never enable I/O control for a target scope.
- The presence of cgroup v2 and its controllers does not establish that the QEMU guest is subject to independent hard limits on CPU, RAM, I/O, or process count.
- Resource pressure, OOM, CPU throttling, I/O throttling, cgroup delegation, and scope reclamation have not been tested.
- There is no evidence that Core and Habitat occupy separate resource hierarchies with protected headroom.

### 10.4 Next read-only checks

Before creating any transient scope or changing systemd/cgroup settings, check the controllers exposed and enabled at each parent and child level, then inspect the systemd slice properties:

```bash
for rel in \
  '' \
  '/user.slice' \
  '/user.slice/user-1000.slice' \
  '/user.slice/user-1000.slice/session-1.scope'; do
  d="/sys/fs/cgroup${rel}"
  echo "===== $d ====="
  for f in cgroup.controllers cgroup.subtree_control cgroup.type cpu.max memory.max memory.high io.max pids.max; do
    if [ -r "$d/$f" ]; then
      printf '%s: ' "$f"
      cat "$d/$f"
    fi
  done
done

systemctl show user.slice user-1000.slice \
  -p ControlGroup -p Delegate -p CPUAccounting -p MemoryAccounting \
  -p IOAccounting -p CPUQuotaPerSecUSec -p MemoryMax -p IOWeight -p TasksMax

systemctl show -p DefaultCPUAccounting
```

These are still read-only queries. Once the hierarchy results are available, design a short-lived, low-resource, reclaimable probe of systemd scope functionality. First check whether the properties are accepted and actually written to the corresponding cgroup files. Do not start QEMU, apply pressure, or change persistent system settings. Before moving on to a real QEMU scope, separately verify that QEMU will run as `reef-admin`, the values of the limits, and the headroom reserved for Core. Obtain user confirmation before execution.

### 10.5 G2 status update

| Item | Status | Limits of the evidence |
| --- | --- | --- |
| cgroup v2 | Confirmed | `stat` returned `cgroup2fs` |
| CPU/memory/pids controllers | Enabled at the root | Root `cgroup.subtree_control` contains all three. Inheritance and delegation to child scopes have not been checked. |
| I/O controller | Available, not enabled for the root's subtree | `cgroup.controllers` contains `io`; `cgroup.subtree_control` does not contain `io`. The ability of systemd to enable it on demand is unverified. |
| CPU/RAM/PID limits for the current SSH scope | No explicit upper limits | The current scope's `cpu.max`, `memory.max`, `memory.high`, and `pids.max` are unlimited. These values cannot be extrapolated to QEMU or other scopes. |
| I/O limits for the current SSH scope | Unverified; no evidence of enablement | `IOAccounting=no`; `io.max` was not observed. This does not establish that the system cannot set a limit. |
| Independent Habitat resource limits | Unverified | No dedicated scope has been created, QEMU has not been assigned quotas, and no stress or reclamation tests have been run. |

H10 adds no B/P/Q/R entries and does not change B26/B28. P54/Q03/Q31 add only the measured prerequisites and remaining gaps for resource management with cgroup v2 and systemd. The previously passed G2-b and G2-c items retain their status. Full resource isolation has not passed.
