# REEF Topic Conclusion Package | D10 Validation, Feasibility, and Initial Scope

> Handoff version: H6 (2026-11-13). Status: The current Windows host startup policy has been changed by the user to prevent the Hypervisor from starting along with Windows. VMware-based AMD-V/RVI settings are now enabled. `reef-core-01` has successfully utilized `svm`, AMD-V, and `/dev/kvm`. The current status of the route has progressed from “platform-level obstacles” to “minimum KVM prerequisites met; pending actual testing with G2-b and boundary verification with G2-c”.
> Input: Navigation H35, Shared Baseline H13, Register H35, Integrated Design H34; D10/H1—H5, D04/H2, D08/H6, as well as screenshots and descriptions of users involved in this round.
> Users in this round have clearly decided to disable VBS/Memory Integrity temporarily. They then made changes to the settings, and explicitly stated that they have permanently disabled these functions, thereby preventing the hypervisor from starting along with Windows. This package records it as a persistent startup policy for the current Windows host. It is not considered to be an irreversible setting in terms of physical operation. In the future, if users decide to change this policy, the new decision will take effect instead.
> Number: Newly added D10-003/B28, replacing B27 in terms of platform constraints for the current host. No new P/Q/R numbers have been added. P54 has been updated from “Retaining alternative routes under VBS” to “Current VMware-based nested KVM access to G2-b is considered a candidate solution. Independent Linux/KVM solutions will remain as alternative/backup options”. Updates also applied to Q03 and Q31. B26's original sequence is unchanged.
> Formal path: `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H6.md`.

## 1. Questions addressed and principal findings this round

A change to the actual environment removed the H5 blocker. Previously, while Windows Hypervisor/VBS was running, Workstation could not expose AMD-V/RVI to the Ubuntu guest. The user has now persistently disabled Windows Hypervisor startup and re-enabled VMware's `Virtualize Intel VT-x/EPT or AMD-V/RVI` option. Subsequent checks over SSH in the Ubuntu guest showed:

- `/proc/cpuinfo` contains information related to `svm`.
- `lscpu` showed `Virtualization: AMD-V` and `Virtualization type: full`;
- `/dev/kvm` now exists; its device entry shows `crw-rw---- root:kvm`.

Therefore, a conclusion can be drawn: it is stronger than H5, but still has its limitations.** The connection between Windows → VMware Workstation 26H1 → Ubuntu 26.04.1 LTS has successfully exposed AMD-V to `reef-core-01`, thereby creating a KVM device entry point. The minimum prerequisites for G2-b are now met.** This still does not mean that the current `reef-admin` user has access to open `/dev/kvm`, that the underlying VMs are properly accelerated via KVM, that fault isolation measures have been implemented, or that the B07/B25 capabilities have been activated.

The current route has once again become a candidate habitat that deserves to be prioritized for verification.

`Windows 11 (hypervisor startup disabled) → VMware Workstation → reef-core-01 Ubuntu → KVM/QEMU → Agent Habitat`

## 2. Decisions Explicitly Confirmed by the User

### 2.1 D10-003 / B28 — The current Windows host has been unable to start the Hypervisor, preventing REEF from evaluating VMware-based KVM instances.

** Currently, the Windows host uses a persistent startup policy that prevents the Hypervisor from starting along with Windows. In this case, REEF can continue to test the Habitat setup involving VMware → Ubuntu → KVM. The previous platform constraint related to B27 “ prioritizing the preservation of VBS/Memory Integrity in current hosts” is hereby replaced by this decision.**

Boundaries:

1. “Persistent” means that the current startup configuration will remain in effect indefinitely. However, this does not mean that it cannot be restored technically in the future. If users decide to restore Hypervisor-based startup in the future, they must re-evaluate the capabilities of VBS/HVCI and VMware nesting mechanisms.
2. This decision only affects the platform policies of the current host. It does not approve any attempts to disable Windows security features, bypass dependencies, or have agents run directly in production without proper authorization. Additionally, it does not allow bypassing other security restrictions implemented by REEF.
3. The requirements for kernel modifications and isolation related to B07, the single-layer VM in B16, the trust boundaries in B19, the independent recovery objectives in B25, and the hierarchical verification sequence in B26 remain unchanged.
4. H5/B27 is retained in the old version archives and register revision history as a historical decision, and will not be silently deleted.

## 3. Host Security Implications and Dependencies

### 3.1 Direct safety impacts

According to Microsoft documentation, VBS relies on the Windows Hypervisor. Memory Integrity/HVCI is a feature of VBS. It ensures the integrity of kernel code by placing it in an environment isolated from the Hypervisor. At the same time, it restricts the write/read access to kernel memory. With hypervisor startup blocked, this HVCI/VBS protection cannot be treated as an active security boundary on the current host.

This doesn’t mean that Windows lacks any code integrity measures, antivirus protection, Secure Boot, or other forms of security features. The correct interpretation is:** The previously running hypervisor-based kernel protection system is no longer reliable.** Therefore, the security assumptions for the current host must be more conservative than those for H5. Windows VBS/HVCI should not be used as a protective layer for REEF. Additionally, high-risk kernel operations conducted by the agent should also not be performed on the Windows host itself.

### 3.2 Functions/dependencies that may be affected by the change

| Functions/Dependencies | Relationship with the current policy | Current evidence boundaries |
| --- | --- | --- |
| Memory Integrity / HVCI | It relies on VBS/Windows Hypervisor. If the Hypervisor is not running, this protection cannot be provided properly. | H5 has actually tested its operation; after the modifications were made, the data of `Win32_DeviceGuard` has not been read back yet. |
| Credential Guard | Microsoft has explicitly requested that VBS be utilized in all cases. | Currently, Windows is in Pro mode, and there is no evidence indicating that Credential Guard is running on H5. It is only marked as a potential dependency; it cannot be claimed that Credential Guard has been disabled on this system. |
| WSL2 | Depends on the Virtual Machine Platform, which is a subset of the Hyper-V architecture. | If users utilize WSL2, it is necessary to perform actual verification steps. This step does not assume that the tool has been installed or that there are any affected cases. |
| Hyper-V VMs / Windows Sandbox / Other features based on hypervisors | Windows Hypervisor is required. | Whether to install/use remains to be determined through read-only verification; no assumptions can be made for each item individually. |
| VMware Workstation supports direct AMD-V functionality. | The nested extension’s exposure capabilities have been restored. | It only proves that the entry point for Ubuntu/KVM exists; whether the internal VMs and isolation mechanisms work properly still needs to be tested. |

### 3.3 Principle of Current Compensation

When the Hypervisor is used to launch a disabled Windows host, REEF’s security assessments must comply with certain guidelines:

- The Windows host only handles hosting and workstation management tasks. It does not install the agent’s experimental kernels, third-party kernel modules, or untrusted drivers directly onto the host.
- The kernel testing conducted on agents must continue to be carried out within independent KVM guests in Ubuntu. It is also necessary to verify the ability of these guests to stop and resume operations independently.
- The fact that host protection levels have been reduced must be taken into consideration when assessing threats. Instead of using the criterion “VM can be launched,” security acceptance criteria should be used instead.
- If in the future it is determined that disabling the Hypervisor results in unacceptable losses regarding host security or business functionality, then it is appropriate to re-evaluate B28 explicitly, rather than continuing with the current choice at the cost of hidden risks.

## 4. G2: Evidence status updated.

### 4.1 Positive evidence has been obtained.

| Check | H5 | H6 Current Evidence | Current meaning |
| --- | --- | --- | --- |
| VMware Nested AMD-V/RVI Settings | When enabled, the message “This platform is not supported” is displayed. | Now, it is possible to select and launch the VM. | Disabling blocking at the configuration layer |
| Ubuntu `svm` | No occurrences were reported. | It has occurred | AMD SVM has been exposed to the L1 guest environment. |
| `lscpu` virtualization | No AMD-V lines present | `Virtualization: AMD-V` | Guest Identification Virtualization Extension |
| `/dev/kvm` | It doesn’t exist at all. | Available, `root:kvm`, 0660 permissions. | The KVM device node has been established. |
| The internal VM has been successfully initialized as a KVM instance. | Not run | Not run | It still cannot be claimed that G2-b has passed the test. |
| The current user is accessing `/dev/kvm`. | Unverified | Unverified | Please verify the group/reading and writing permissions for `reef-admin`. |
| Internal failures do not affect the Core component. | Not run | Not run | Belongs to G2-c category; cannot be determined based on device nodes alone. |

### 4.2 The next set of minimum read-only checks for G2-b

Without installing any software or changing permissions, perform the following steps first:

```bash
id -nG
lsmod | grep -E '^kvm|^kvm_amd'
test -r /dev/kvm && test -w /dev/kvm && echo 'kvm-device-access: yes' || echo 'kvm-device-access: no'
command -v qemu-system-x86_64 || true
```

These checks determine the following aspects: whether the current SSH user has permissions related to the `kvm` domain; whether the KVM/KVM-AMD module is loaded; whether the current user can read and write devices; and whether QEMU is already installed on this system.** If QEMU is not installed, this package will not be automatically installed.**

If both the device permissions and the existing QEMU meet the requirements, then a test launch of a KVM instance that is discardable, requires minimal resources, and does not contain private data can be performed. Until then, do not consider G2-b to be approved.

### 4.3 Read-only review of Windows status

H6 still requires one more attempt to read back the modified host state. It is recommended to run this operation in read-only mode:

```powershell
Get-CimInstance Win32_ComputerSystem | Select-Object HypervisorPresent
Get-CimInstance -ClassName Win32_DeviceGuard -Namespace root\Microsoft\Windows\DeviceGuard |
  Format-List VirtualizationBasedSecurityStatus, SecurityServicesConfigured, SecurityServicesRunning
bcdedit /enum {current}
```

Among these commands, the `bcdedit` command is used for read-only operations, aimed at verifying the current value of `hypervisorlaunchtype`. No new changes to `bcdedit /set` should be performed during this stage.

## 5. The Habitat route has been reorganized.

| Route | Current status | Instructions/Instructions |
| --- | --- | --- |
| Current configuration: VMware → Ubuntu → KVM/QEMU | **Restored to priority level G2-b candidates** | There is evidence of AMD-V and `/dev/kvm`. However, user permissions, actual KVM initialization, fault isolation, and resource testing are still required. |
| Independent physical Linux/KVM hosts | **Backup/long-term candidates** | Not affected by current Windows security features or the trade-offs involved in using Workstation mode. If the current configuration (G2-c) still fails to meet both security and performance requirements, then… |
| Hyper-V L0 | **Downgraded to alternative research option** | Currently, B28 explicitly prevents the Hypervisor from being started. This contradicts the current local configuration. Additionally, official support for third-party KVM instances within Ubuntu guests is still not available. |
| QEMU TCG | **Functional experiments** | Does not rely on KVM, but acts as a trusted isolation boundary. |
| Ordinary containers | **User-level tools** | Does not have an independent kernel, cannot meet B07 requirements. |

The recommended approach is no longer “migrating to another Linux host first”. Instead, it should be:** First, use the existing hardware to perform the minimum required tests for KVM initialization and key isolation tests using G2-c. Only if this approach fails in terms of security, performance, or recovery capabilities will we consider upgrading to a standalone Linux/KVM host system.**

## 6. Impact on D08/D06

- **D08:** The Windows host threat model indicates that “VBS/HVCI cannot serve as a protective layer at present”. The assumptions regarding protection against host administrators, malicious kernel drivers, and host compromises are reduced accordingly. Since B19 never promised to maintain confidentiality regarding techniques used by those with highest privileges, there is no direct conflict in principles. However, the risk level has increased.
- **D06/B25:** The `/dev/kvm` does not change the recovery target. External Windows/VMware failures may still cause both the Core and all Agent Habitats to stop functioning. The independently stored recovery materials and reconstruction paths must still be available in case the original host is lost.
- **D04/B16:** The current setup still places the Core and Agent Habitat on the same outer VM, named `reef-core-01`. This arrangement continues to adhere to the logical boundaries defined by B16. The KVM guests serve as isolated layers within this outer VM.

## 7. Open questions and stage status

- **Confirmed:** B28 has been used instead of B27. Currently, the Windows host fails to start the hypervisor. We need to verify whether VMware-nested KVM works properly.
- **Observed:** In Ubuntu 26.04.1 LTS, both `svm`, AMD-V, and `/dev/kvm` are available.
- **Candidates:** After the update to P54, the current configuration of VMware→Ubuntu→KVM is designated as the primary candidate for G2-b. The standalone Linux/KVM configuration remains as a backup option.
- **Pending decision:** Whether the current user can access `/dev/kvm`, whether QEMU is already available, and whether the inner guest can be launched in KVM mode. Additionally, factors such as performance, resources, external control over the guest, fault isolation, G3 recovery capabilities, as well as the overall impact of disabling VBS are also considered.
- **Not verified yet:** G2-b/c has not yet been approved. There are also no new approvals for G1/G3/G4.

## 8. Official information and applicable scope

- Microsoft Learn, `BCDEdit /set`: `hypervisorlaunchtype [Off|Auto]` controls whether the hypervisor starts. <https://learn.microsoft.com/en-us/windows-hardware/drivers/devtest/bcdedit--set>
- Microsoft Learn, `Enable memory integrity`: Memory Integrity/HVCI is a VBS feature. VBS uses the Windows hypervisor to isolate the secure environment. <https://learn.microsoft.com/en-us/windows/security/hardware-security/enable-virtualization-based-protection-of-code-integrity>
- Microsoft Learn, `Virtualization-based Security (VBS)`: VBS depends on the Windows hypervisor; HVCI provides hypervisor-isolated code integrity protection. <https://learn.microsoft.com/en-us/windows-hardware/design/device-experiences/oem-vbs>
- Microsoft Learn, `Virtualization applications don't work together with Hyper-V...`: explains how Hyper-V, Memory Integrity, Credential Guard, and third-party virtualization applications compete for the hardware virtualization features. <https://learn.microsoft.com/en-us/troubleshoot/windows-client/application-management/virtualization-apps-not-work-with-hyper-v>
- Microsoft Learn, WSL FAQ: WSL2 requires the Virtual Machine Platform (a subset of the Hyper-V architecture). <https://learn.microsoft.com/en-us/windows/wsl/faq>
- Microsoft Learn, Credential Guard overview: Credential Guard requires VBS. <https://learn.microsoft.com/en-us/windows/security/identity-protection/credential-guard/>
- Broadcom KB313547: The general support boundaries for workstation-based nested hypervisors still apply. Technically, these solutions can be used, but this does not mean that they are officially supported by the manufacturer. <https://knowledge.broadcom.com/external/article?legacyId=2009916>

## 9. Archiving actions

- New file added: `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H6.md`.
- Shared Baseline H13 → H14: B28 replaces B27; the original scope of B01–B26 remains unchanged.
- Navigation: H35 → H36; Register: H35 → H36; Integrated Design: H34 → H35.
- P54/Q03/Q31 have been updated to reflect the current actual circumstances; P50–P53 remain unchanged.
- Four copies of the replaced shared documents have been saved in the `Historical_Archive/` directory. The original topic packages H1–H5 remain intact.
