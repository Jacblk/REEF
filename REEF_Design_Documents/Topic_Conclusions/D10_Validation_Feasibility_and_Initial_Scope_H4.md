# REEF Topic Conclusion Package | D10 Validation, Feasibility, and Initial Scope

> Handoff version: H4 (2026-11-12). Status: Obtained platform conditions from two user reports, completed official documentation verification and preliminary adaptation analysis; actual device configurations and running results of G1–G4 have not yet been verified.
> Input: Navigation H33, Shared Baseline H12, Register H33, Integrated Design H32; D10/H1—H3, D04/H2, and the boundaries retained for the future. The user's original statement for this round: `ubuntu server 26 and vmware workstation pro 26h1`.
> Number: No new architectural principles, candidates confirmed or rejected. No additional B/P/Q/R entries are created; B26/P53/Q31/R5 remains unchanged. The confirmation source for B26 is still D10/H2 §2. H3 represents the minimum contract requirement, while H4 serves as the current entry point for platform-related data.
> Alternative scope: Updates the current state described in H3 §4.1/§5.3, where “the outer system and the underlying products have not yet been established”. All other contracts, 32 basic scenarios, X01–X12, and unresolved boundaries remain unchanged. This package does not modify the original texts from H1–H3.
> Official path: `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H4.md`. The saved results should be verified through item-by-item notifications and directory checks.

## 1. Questions Addressed in This Round

Please attach the established G1 contracts to the description of the source platform, and prepare a detailed report for G2-a. Currently, it is possible to analyze the specific candidates in relation to Ubuntu Server and VMware Workstation Pro 26H1. However, it cannot be determined whether nested acceleration, independent kernel isolation, or capacity requirements have been met.

This round of tasks has been completed: The original statements and corresponding targets have been recorded. It is necessary to verify the information provided in the product and operating system documentation. Also, it’s important to distinguish between guest-level support, nested support policies, and the actual capabilities of the devices. Finally, provide a summary of the read-only settings within the target VM, along with a list of relevant host-side resources. H3 is sufficient as the minimum contract format. No additional synonymous interfaces or status codes will be added in this round.

## 2. Users have clearly confirmed their decisions, along with additional environmental details.

** No new architectural principles or candidate solutions have been identified for this time. What has been added are two platform-specific conditions reported by users.** The user has answered the questions regarding the system and software used in `reef-core-01` according to H3 §5.3. Therefore, these two items are associated with this target. The source of this information comes from the user’s responses; any additional explanations provided by the assistant regarding the measurement of connected devices are not considered valid.

| Item | This round has been completed. | Evidence status and limitations |
| --- | --- | --- |
| Target correspondence | The recipient of this message is `reef-core-01`. | It is determined based on proximity of questions and answers; it cannot be inferred from the name alone to determine the address, account, or unique machine identifier. |
| External VM systems | The user's original wording was `ubuntu server 26`; the display name is standardized as Ubuntu Server 26. | The user provides information regarding the complete release version, whether it is an LTS version, the current kernel and architecture. These details should be read back into the system. It is not necessary to create versions like 26.04 or 26.10. |
| Software that carries out certain functions | The user's original wording was `vmware workstation pro 26h1`; the display name is standardized as VMware Workstation Pro 26H1. | Provided by the user; specific update levels, complete versions/builds, and effective configurations need to be determined before proceeding. No updates will be made until these details are known. 26H1u1 |
| Host where the Workstation runs | No translation provided yet. | Host’s OS/version, processor, and virtualization operating conditions are unknown. Therefore, no data from other VMs regarding Windows/AMD64 configurations will be used. |
| Allocation and storage of outer VMs | The B11 budget of 200GB is still valid. | VCPU/RAM, disk capacity, and remaining resources have not been measured yet. The budget specified by the user does not match the available capacity. |
| Inner capabilities | The independent kernel is still designed according to the B07/B16 specification. | There is no device-level evidence yet for exposure of the extensions, `/dev/kvm`, effective permissions, the actual acceleration mode, inner guest boot, or isolation. |

The description of the outer system does not influence the choice of the operating system for the internal habitat used by the Agent. The B12 configuration remains unchanged. Current settings are not frozen; the platform can be changed at any time, but any changes must be based on actual impacts, with appropriate adaptation and verification procedures being carried out accordingly.

## 3. Design Options and Trade-offs

### 3.1 What can official documents prove?

The review date is 2026-11-12. The following information and evidence are recorded separately from the user statements mentioned in the table above.

| Official documents | The facts confirmed in this round of verification | The limited significance of this project |
| --- | --- | --- |
| VMware releases announcement [S1] for 26H1 | 26H1 is the official release series. The announcement lists the new guest support features of Ubuntu 26.04 LTS, along with the host-related features. | The product name should be recorded in a standardized format. Only after the actual system version is determined can the corresponding entry be used. Support for guest operating systems does not replace the necessary verification carried out by the internal KVM system. |
| Ubuntu 26.04 Release Notes [S2] | The official version is denoted as full 26.04 LTS version name, with version details listed separately on a separate line. | The user’s “26” remains with its original precision; it seems that the installed version has been installed based on the release date. |
| Broadcom Host Support Table KB315653 [S3] | The host devices compatible with Workstation 26H1 are listed according to specific Windows/Linux versions, as well as certain kernel conditions. There are also updated versions available. | This table refers to the host operating the Workstation. The kernel version of the Ubuntu guest cannot be entered in the host column. |
| Broadcom Nested Policy KB313547 [S4] | Generally, nested hypervisors are not within their support scope. Exceptions include the use of Hyper-V for several Windows guest machines. | Conclusion: KVM/QEMU instances running under Ubuntu do not fall within the exceptions mentioned in this document. Therefore, they cannot be considered as officially supported by Broadcom. This does not mean that such instances are “technically impossible to run at all”. |
| Ubuntu QEMU documentation and QEMU reference materials [S5, S6] | Ubuntu provides the QEMU/KVM path. QEMU can distinguish between KVM and other accelerators, as well as perform software emulation using TCG technology. | It can be considered as a potential candidate for adaptation. However, the existence of such programs, as well as their configuration options or the ability to be launched by the kernel, cannot replace the actual acceleration mode and isolation measures that are necessary. |

KB313547 Also lists the related limitations that apply when Hyper-V is enabled on the host. This feature is not yet available in the current version of the host system; it has only been registered as a conditional issue that requires further verification. Do not use this information to determine whether users are affected. Additionally, disabling the host security features is not considered a default solution for fixing the problem. [S4]

The link to the 26H1 technical documentation provided in the official announcement returns a 403 error. Therefore, it is not possible to obtain the complete details of the release instructions. The information in the table is based solely on the actual announcements, documentation, and project documents that were available. It cannot be claimed that all patches or compatible configurations have been thoroughly reviewed.

### 3.2 Current candidate path

| Level of participation | Known or candidate responsibilities | Still needs to be bound. |
| --- | --- | --- |
| Physical Hosts and Workstations | The user instructions are carried out by the outer VM in Workstation Pro 26H1. | Host OS/CPU, product build, actual virtualization conditions, and target VM settings |
| `reef-core-01` outer layer VM | The user indicates that they are using Ubuntu Server 26; public infrastructure, core components, and restricted-capacity components are arranged within the B16 range. | Complete OS/kernel implementation, allocation of resources, assignment of actual accounts, and management of access points. The boundaries of private entrusted services continue to comply with D09 standards. |
| Independent kernel habitat within the VM | QEMU/KVM is considered a viable candidate for consideration. For more information, please refer to the restricted management options provided by libvirt. | Accelerate availability, manage running accounts, isolate devices and equipment, handle resource constraints, and manage target images as well as actual start/stop operations. The internal OS can still be selected. |

“Priority verification” is a feature implemented in this round of assistance tools. It does not involve any additional confirmation steps during the selection process. It utilizes the known external structure of Linux and the existing D04/D09 reference mappings, thereby facilitating the acquisition of evidence that can be used to distinguish different routes. The candidate must maintain the following costs simultaneously: there is a vendor-nested support boundary; resources are shared within the same outer VM and the outer failure scope; isolation, operational permissions, and recovery capabilities still need to be verified separately. [A2; S4—S6]

The instructions for setting up a KVM host as part of the Ubuntu/KVM documentation cannot be directly applied to the host where the Workstation runs. In this round, no specific `nested=Y`, `vmx/svm` flags, or VMware settings are used to ensure that the entire path is accessible. The official kernel documentation also advises that it’s important to distinguish between actual KVM and those systems that are mistakenly believed to be capable of acceleration through TCG technology. In the future, this project must keep track of which mode is actually in use. [S7]

If there are any obstacles in the hardware acceleration process, it is necessary to identify the root cause: whether it lies in host conditions, VM configuration, guest capabilities, drivers/ devices, or operating permissions. You can continue to consider candidates that meet the requirements of B07/B16. Alternatively, TCG can be defined as a synthetic, limited-functionality mechanism. Following the definition established in D04, TCG cannot serve as a standalone proof of trustworthy isolation. Regular containers also do not offer the independent guest kernel capabilities that are required for B07. If a single path is blocked, it doesn’t mean that the entire REEF system is affected. [A2]

### 3.3 Actual dependencies of G1 and G2

G1 is a locally submitted slice in a bounded private state. The transfer of control does not depend on the verification that KVM is available. Now, the “Ubuntu” layer can be designated as the target for adaptation. In the subsequent steps, we will need to assign it to the actual backend/version, restricted accounts, trusted data directories, input parameters, capacity requirements, and methods of monitoring. The database and specific installation/operation parameters have not yet been selected. This round of operations only involves setting up the environment accordingly.

A local G1 result from one experimental domain establishes only the commit contract for that domain. It does not demonstrate isolation between Habitats, protection against failure of the outer VM, or independent backup. Following H2, G2 still distinguishes checking platform information (G2-a), an actual boot attempt (G2-b), and verification of boundaries (G2-c). Controlled recovery from independent materials under G3 and the dependencies required by G4 retain their original sequence and scope of guarantees. [A1]

## 4. Foreign Relations and Minimum Information Tasks

### 4.1 Data 1: Obtaining a read-only summary within the target Ubuntu virtual machine

The following commands are used by users. **The Ubuntu terminal for `reef-core-01`** It operates within the system and returns results. This round of operations did not occur on the target device. It merely reads existing information, does not install any components, does not launch internal VMs, does not modify configurations, and does not require the use of `sudo`. When a certain command or file is not available, the original error message is retained as feedback.

```bash
cat /etc/os-release
uname -rm
LC_ALL=C lscpu
ls -l /dev/kvm
free -h
```

| Output | Purpose of this round | It cannot be inferred directly from this information. |
| --- | --- | --- |
| `os-release`, `uname` | Complete release information, current operating kernel and architecture | The release flag does not indicate the complete installation status; the current kernel is not the host kernel. |
| `lscpu` | Visible to guests: information on CPU/ topology, hypervisor, and virtualization extensions. | The models/topologies presented by the guests do not correspond to the complete physical hardware or exclusive resources; the flags indicate conditions that are not yet ready for operation under KVM. |
| `/dev/kvm` metadata issues or errors. | Are the current device nodes and common permission bits visible? | The existence of certain nodes does not necessarily mean that the actual operating accounts can successfully access and use KVM. Similarly, the absence of certain nodes doesn’t indicate that the hardware is permanently incompatible with KVM. |
| `free -h` | Summary of memory available to guests | Does not equal the values assigned by VMware, remaining resources of the host, or the number of agents that can be committed. |

The Ubuntu official documentation uses `kvm-ok` to verify relevant prerequisites and indicates that it belongs to the `cpu-checker` package. [S5] This step doesn’t require the installation of this package. Installing, loading modules, adjusting permissions, or attempting to start the system are subsequent actions that can be performed to resolve errors. These actions should not be carried out automatically just to eliminate an error message.

Only this summary is required; no SSH private key, password, complete environment variables, private content, or full system logs are necessary. If the user provides additional information or screenshots, the status will be recorded as “Command Output/Settings Provided by User”. This distinction remains valid even when the assistant reads back the information through the designated channel. Any subsequent information should indicate the corresponding targets and the time at which they were achieved. After any changes occur in the actual environment, it is necessary to re-evaluate the affected conclusions.

### 4.2 Data 2: Settings for the host and existing VMs

The next fact that is of great significance for differentiation is:** What operating system and version are used on the computer that runs the Workstation?** It is possible to provide a textual description first. Additionally, certain parameters can be filled in using the available information. It is not necessary to fill in all the production parameters at once.

- The full version of the workstation, along with information about it, can be found in the “About” or version information page.
- The processor and memory settings for `reef-core-01`, as well as the current status of the options related to virtualization extensions in the processor page.
- Host’s CPU model. If the host is Windows, it is necessary to check the actual operating status of Hyper-V/VBS/WHP on that platform. If the host is Linux, then it is important to verify the system version, running kernel, and other relevant conditions.

The above information is based on existing data. There is no need to shut down the device, change the BIOS settings, or adjust security parameters through screenshots. Elements that cannot be displayed on this interface are marked as pending completion. Screenshots of product version information and processor settings cannot replace the actual operation and observation of G2-b.

### 4.3 Making judgments after obtaining the information and continuing the process

| The evidence obtained | What can be done next? |
| --- | --- |
| Complete information about the Ubuntu version and its host/product details. | According to the official documentation, it is necessary to determine the appropriate adaptations for the target. If there are any discrepancies compared to the current specifications, please keep the original information and update the relevant descriptions accordingly. |
| Virtualization is enabled, but device access is unavailable or permissions need to be verified. | Determine the conditions for driving/entry/account settings. Keep “not yet approved” as a option. Do not directly proceed or claim that the process has been successfully initiated. |
| The equipment’s interface and configuration seem to meet the required criteria. | The version, image, account, limited resources, and endable paths for the small-scale synthesis experiments are bound together. Only after that can actual running evidence be obtained. |
| Actual test results show that TCG or mode cannot be cleared properly. | In real-mode mode, these transactions are recorded without considering them as instances of KVM acceleration. Only those local functions that are actually supported are retained. |
| There are indeed evidence of internal processes being initiated, as well as evidence of current modes and stops. | Only the corresponding G2-b items are promoted; kernel failures, permissions/resources constraints, and other G2-c items still require verification. |

There are no previously identified target devices available for access in this round. Therefore, the existing information provided by users will be used for continuation. Once sufficient task authorization is obtained and the corresponding channels are available later on, the process can proceed accordingly. There is no need to reconfirm the same read-only tasks. In this round, the platform instructions themselves will not be extended to involve changes in device configurations or the conduct of experiments.

### 4.4 Special topic handover

| Topic | The content provided or still needed to be provided in this round |
| --- | --- |
| D04 | The platform has received two sets of requirements for user reports, as well as official support boundaries and detailed specifications for potential candidates. B07/B12/B16 remain valid; the decision regarding the internal backend is still pending. |
| D06 | The host/outer layer/inner layer separately counts resources and failures. The 200GB account domain, current storage status, and independent recovery materials still need to be integrated. Do not consider the same host replicas as a means of protecting losses caused by the original host. |
| D08/D09 | Subsequent binding to actual accounts, restricted access, and external control; the platform name does not generate private content or authority to dispose of data. The Core and entrusted private domains remain separate. |
| D01/D02 | The platform adaptation does not alter the identity, semantics, or recovery mechanisms of P10, Q13/Q15. It does not replace the existing designs of these devices. |
| D03/D05/D07 | Integrated dependencies still need to be addressed; no independent conclusions were reached regarding these topics in this round. |

## 5. Open questions and stage completion

G2-a has progressed from “platform names unavailable” to “the user has identified the target OS and hosting software; exact configuration and capabilities still need to be verified.” No G1—G4 runtime test passed in this round, and no actual device measurement was taken.

In Q03, there are still unresolved issues regarding the platform’s facts and adaptation sources. Issues related to internal implementation, connection permissions, resources, and external recovery remain unsettled. The internal structure and cognitive position of Q09/Q11 are not determined by the external Ubuntu system. Q31 still only partially resolved in terms of the initial range/order of B26. Q12 and Q17 remain unresolved. Q29 still only partially resolved in terms of the original range of B25. It has been confirmed that P50/P51 will not be expanded. P52/P53 remain candidates for further consideration.

In the next round, we will directly verify the objectives outlined in §4 and the host system. We will not repeat the same platform names, nor will we re-select route 1/2. Even if we cannot obtain all the necessary settings for now, we will still process the available information and identify any gaps that remain.

## 6. Conflicts with existing designs and necessary adjustments for consistency

No conflicts have been identified between the confirmed principles. The vendor’s supported boundaries serve as criteria for selecting alternatives in this round of evaluation. These boundaries are not considered as reasons for rejecting users’ choices when it comes to KVM/QEMU, VMware, or independent kernels.

In the shared navigation section §5 and the register P06, there still remains the description “order of advancement to be finalized/unconfirmed” for H1. This description does not match the confirmed scope for H2/B26. This round of adjustments involves binding the H4 platform along the confirmed route. The state in which these adjustments were not carried out will remain unchanged. The navigation D09 section has removed the expired global total. The current total is based on the file header and the register. The original text of the historical topic does not indicate any need for revision.

## 7. Rejected proposals and reasons

No new user objections have been reported. R01–R05 remain active; configurations with missing items, those that are temporarily blocked, and those not supported by manufacturers will not be automatically marked as permanent objections.

## 8. M00 consolidation and items to archive

Newly added H4 sections, while retaining the original content of H1–H3 and other topics. Shared Baseline remains as H12; Navigation and register are moved from H33 to H34, while Integrated Design is moved from H32 to H33. P53, Q03, and related summaries require further clarification and verification of their boundaries. B26 still refers to H2.

| Component | Official positions |
| --- | --- |
| Conclusions Summary | `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H4.md` |
| Navigation H34 | `/REEF/Design/00_Design_Guide.md` |
| Register H34 | `/REEF/Design/02_Decision_Register.md` |
| Integrated Design H33 | `/REEF/Design/03_Integrated_Design.md` |
| Navigation text | `/REEF/Design/Historical_Archive/00_Design_Guide_H33_Superseded_by_H34.md` |
| Original text of the register | `/REEF/Design/Historical_Archive/02_Decision_Register_H33_Superseded_by_H34.md` |
| Comprehensive translation | `/REEF/Design/Historical_Archive/03_Integrated_Design_H32_Superseded_by_H33.md` |

Before saving, ensure that the current version is correct and all relevant data is preserved. After saving, verify each item’s results and the directory structure. Any failed items should be described separately. The actual outcomes of this round include analysis of archives and official documents, as well as the minimum amount of read-only data that will be returned from the target environment.

## 9. Source and Scope of Verification

### Source of archives and users

- [A1] `D10_Validation_Feasibility_and_Initial_Scope_H2.md` §§2—3, 5.3; H3 §§3—5; Existing scenarios in H1. B26, G1/G2 hierarchical structure and the current minimum requirements.
- [A2] `D04_Habitat_and_the_Execution_Environment_H2.md` §§2—6, as well as the reserved restrictions related to H1. It involves a single external VM, a separate kernel, and TCG boundaries.
- [A3] This round's actual downloads include navigation H33, Shared Baseline H12, register H33, and Integrated Design H32. There are existing numbers, permissions, and archiving rules.
- [U1] The user replied: `ubuntu server 26 and vmware workstation pro 26h1`. Source date: 2026-11-12. This answers the request for platform information in H3 §5.3.

### The official information has been read.

- [S1] VMware, 2026-05-14, *VMware Workstation and Fusion 26H1: Performance, Visibility, and Modern Architecture*: <https://blogs.vmware.com/cloud-foundation/2026/05/14/announcing-vmware-workstation-and-fusion-26h1/>.
- [S2] Canonical, *Ubuntu 26.04 LTS release notes*: <https://documentation.ubuntu.com/release-notes/26.04/>.
- [S3] Broadcom KB315653, *Supported host operating systems … 26H1*: <https://knowledge.broadcom.com/external/article/315653/>.
- [S4] Broadcom KB313547, *Support for running ESXi as a nested virtualization solution*: <https://knowledge.broadcom.com/external/article/313547/>. The general nesting policy for this document clearly includes “Workstation” as a valid option. It cannot be ignored based solely on the title.
- [S5] Canonical, *QEMU — Ubuntu Server documentation*: <https://ubuntu.com/server/docs/how-to/virtualisation/qemu/>.
- [S6] QEMU, *Introduction / Virtualization Accelerators*: <https://www.qemu.org/docs/master/system/introduction.html>. This is the current online documentation. It does not reflect the version of QEMU installed on the target VM.
- [S7] Linux Kernel, *Running nested guests with KVM*: <https://docs.kernel.org/virt/kvm/x86/running-nested-guests.html>. Its KVM host configuration example cannot be applied directly to a Workstation host.

No content was obtained. The official announcement can be found at: <https://techdocs.broadcom.com/us/en/vmware-cis/desktop-hypervisors/workstation-pro/26H1.html>. A 403 error was encountered during the access attempt. Only access restrictions were recorded; no actual configuration or operating results of the user can be determined from this information. No other conversations, ChatGPT logs, or public documents provide any evidence regarding the user’s actual setup and performance.
