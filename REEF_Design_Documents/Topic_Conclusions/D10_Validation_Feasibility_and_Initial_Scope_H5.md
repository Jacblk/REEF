# REEF Topic Conclusion Package | D10 Validation, Feasibility, and Initial Scope

> Handoff Version: H5 (2026-11-12). Status: Screenshots and command tests have been conducted on the target Ubuntu guest machine and the Windows host. It has been confirmed that the current combination of Workstation and Windows Hypervisor/VBS cannot expose nested AMD-V/RVI to the guest machine. This phenomenon aligns with the official restrictions imposed by Host VBS Mode. However, the Monitor Mode section of the vmware.log file has not yet been analyzed. Users have explicitly chosen to retain Windows VBS and Memory Integrity settings. Alternative Habitat solutions have been evaluated. No new execution backend has been selected yet.
> Inputs: Design Guide H34, Shared Baseline H12, Decision Register H34, Integrated Design H33; D10/H1—H4, D04/H2, D06/H12, D08/H6, D09/H3, and B07/B16/B19/B25/B26.
> The user explicitly decided: `REEF will prioritize keeping Windows VBS and Memory Integrity enabled and continue evaluating other Habitat options.` Add D10-002/B27 and proposal P54; update P08, Q03, and Q31. Total number of states: B27/P54/Q31/R5. The confirmation scope for B26 remains unchanged. Only the original parts of P50/P51 have been confirmed so far. P52 is still under consideration. The G1 contract for P53 remains in effect.
> Official path: `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H5.md`. The H5 version only includes data from platform tests, host security constraints, and evaluations of candidate habitats. Versions H1–H3 are not covered in this update, while the content of version H4 remains unchanged.
> Runtime verification status: this round checked the evidence and compared proposed architectures. No Windows/BIOS/VMware/Ubuntu settings were changed; no software was installed, no new VM was started, and no nested KVM/Hyper-V experiment was run. No additional G1—G4 tests passed.

## 1. Questions addressed and conclusions reached this round

Screenshots and command output now fill the gaps H4 identified in the platform information, and this round records the user's explicit choice about host security features. The principal limitation goes beyond “the guest has no `/dev/kvm`.” On a host running Windows Hypervisor/VBS, Workstation can coexist with Hyper-V through Host VBS Mode. Broadcom's Workstation documentation states that this mode does not expose x86 VT/AMD-V extensions to the guest and does not support nested VMs. The `Monitor Mode` field in `vmware.log` was not read this round: Host VBS Mode is an explanation consistent with the documentation and the dialog, not a value observed in the log. When the user tried to enable `Virtualize Intel VT-x/EPT or AMD-V/RVI` in VMware's processor settings, the actual message was `Virtualized AMD-V/RVI is not supported on this platform`. This agrees with the absence of `svm` and `/dev/kvm` in Ubuntu.

** Current Platform Conclusion:**

1. The features of VBS and Memory Integrity (HVCI) that are required for running Windows 11 remain as constraints in this iteration. They will not be disabled as the default settings for the current REEF configuration.
2. In the current combination of Windows VBS and VMware Workstation 26H1, it is not possible to use Ubuntu as a guest operating system within a KVM/Firecracker environment as an available backend. This path is currently blocked. It does not mean that the capabilities of AMD CPUs can be ignored, nor does it constitute a permanent ban on all future platforms.
3. G1 bounded private states can be submitted locally without relying on nested KVMs, and can continue to be adapted independently within the existing Ubuntu outer VM. However, this has not yet been implemented or verified during runtime verification.
4. For the independent kernel solution proposed in B07, priority should be given to implementing the approach of placing the entire REEF VM layer on independent Linux/KVM hosts. The Hyper-V alternative should only be considered as a research option if there is clear support for it at the boundary cases. It cannot be claimed that this approach can fully support KVM within Ubuntu.
5. Both conventional containers and QEMU TCG can handle user-level tasks or functional simulations. However, they cannot replace independent kernels with clearly defined security boundaries.

In this round, the deployment environment for B16:Core and Agent remains unchanged. Still, a single external VM is used as the deployment boundary. If in the future, the entire `reef-core-01` outer VM is moved to another Linux/KVM host, it is still possible to maintain the logic of having “the same outer VM”. However, if the production Agent Habitat is moved to a different machine, while the Core remains on the original VM, then configuration file B16 needs to be updated accordingly. This requires further decision-making.

## 2. Decisions made by users, confirmed through empirical evidence

### 2.1 D10-002 / B27: Maintain the VBS and Memory Integrity settings of the current Windows host.

** Decision: REEF currently prioritizes retaining Windows VBS and Memory Integrity in its platform evaluations. It is not recommended to disable these two host-level security features in order to enable nested AMD-V/RVI for the current VMware guests. The Habitat solution should be evaluated under these constraints.**

The basis for confirmation is as stated by the user: “REEF prioritizes retaining Windows VBS and Memory Integrity, while continuing to evaluate other Habitat options.”

Scope of application and limitations:

- This constitutes a clear limitation regarding the Windows hosts on which VMware operates currently, as well as the evaluation of the platform at this stage. However, it is not a permanent rule that applies to all future hosts, all operating systems, or all possible deployment scenarios.
- This does not indicate that the user has approved any additional costs related to Hyper-V, KVM, QEMU, Firecracker, migration, additional hardware, cloud servers, or any other related services.
- This does not indicate that the security audit has been completed. It simply means that closing existing VBS/HVCI devices will not be considered as the default solution for this round of processing.
- Windows itself uses VBS/HVCI to protect the host security boundary. B07 preserves an Agent's right to modify its own kernel. A container that shares the host kernel cannot be used to sidestep that requirement.

### 2.2 Target Ubuntu guest: Screenshot/SSH testing conducted

| Item | Observation results | Evidence status and limitations |
| --- | --- | --- |
| Target correspondence | The SSH prompt is `reef-admin@reef-core-01`. | View screenshots directly; do not use them to determine IP addresses, host locations, or credentials permissions. |
| Ubuntu | `Ubuntu 26.04.1 LTS`, codename `resolute` | /Screenshot taken from `/etc/os-release` |
| Kernel/Architecture | `7.0.0-43-generic x86_64` | Testing the `uname -rm` command using screenshots. |
| CPU Presentation | AMD Ryzen 7 9800X3D 8-Core Processor; 4 online vCPUs; VMware is the hypervisor vendor | The results from the `lscpu` command are as follows: The CPU model is displayed to be visible to guests. However, this does not mean that the guest has exclusive access to the physical CPU. |
| CPU Virtualization Flag | In the screenshot, the `svm` flag is not visible. | Information available to the current guest; it does not prove that physical CPUs do not support SVM. |
| KVM devices | `ls: cannot access '/dev/kvm': No such file or directory` | SSH commands allow direct observation; it only indicates that the current guest does not have this device node. |
| Memory | The VMware settings page indicates that the allocated memory is 8 GB. When using Ubuntu, running `free -h` shows that the total memory capacity is 7.2 GiB, with 6.6 GiB available for use. | The allocated configuration and the statistics visible to the guest are recorded separately. It does not involve measuring the remaining memory of the host. |
| Swap | 4.0 GiB | Screenshot test using `free -h` |
| Virtual disks | The VMware settings page indicates that the Hard Disk (SCSI) capacity is 200 GB. | Virtual disk configuration value; not equal to physical capacity, host idle space, or available quota for B11 budget. |

### 2.3 Current Situation of Windows Hosts and VMware

| Item | Observation results | Evidence status and limitations |
| --- | --- | --- |
| Host system | Windows 11 Pro 25H2, OS build 26200.9974 | The screenshot provided by the user regarding Windows. |
| Physical CPU | AMD Ryzen 7 9800X3D | User has confirmed this; the results are consistent with the model presented by the guest `lscpu`. |
| VMware | VMware Workstation Pro 26H1 | Users reported that the complete build or update still hasn’t been obtained. |
| BIOS/UEFI virtualization | `VirtualizationFirmwareEnabled = True` | PowerShell WMI output; it seems that the switch for enabling firmware virtualization is indeed enabled. |
| SLAT WMI Attributes | `SecondLevelAddressTranslationExtensions = False` | PowerShell WMI output shows discrepancies between expectations for AMD Ryzen platforms and actual conditions. Therefore, it cannot be used alone to determine whether the physical CPU supports SLAT. |
| Windows Hypervisor | `HypervisorPresent = True` | PowerShell WMI output indicates that the host has detected that the Hypervisor is running. |
| VBS | `VirtualizationBasedSecurityStatus = 2` | The value 2 defined by Microsoft indicates that VBS is enabled and is currently running. |
| Memory Integrity | `SecurityServicesConfigured = {2}`, `SecurityServicesRunning = {2}` | The value 2 defined by Microsoft’s `Win32_DeviceGuard` indicates that Memory Integrity is configured/enabled. |
| VMware Nested Options | The initial screenshot showed `Virtualize Intel VT-x/EPT or AMD-V/RVI` unchecked. Trying to enable it produced a “not supported on this platform” message. | VMware UI screenshot and the actual pop-up. There is no evidence that the setting was enabled successfully. |

The setting `VirtualizationFirmwareEnabled=True` does not conflict with VMware’s inability to expose AMD-V to guests. Firmware allows for physical virtualization, but this doesn’t mean that the current hypervisor/workshop mode will continue to expose extensions to L1 guests. `SecondLevelAddressTranslationExtensions=False` is a reserved WMI observation. It cannot be used to determine whether a particular CPU model is supported, nor can it be used to override actual measurements.

## 3. Official technical boundaries and platform explanations

### 3.1 VMware Host VBS Mode

Documentation for Broadcom Workstation Pro: When Windows Hyper-V/VBS is enabled, the Workstation can coexist with the host Hypervisor through the Windows Hypervisor Platform (WHP). However, there are limitations in Host VBS Mode: The guest machine cannot access x86 VT/AMD-V extensions, thereby making it impossible to run nested VMs within that guest machine. The `Monitor Mode` field in `vmware.log` was not read in this round. No specific mode is therefore reported as observed in the device log. Broadcom KB313547 also categorizes environments where nested Hypervisors are run in VMware Workstation as scenarios where this feature is not supported. Only a few specific exceptions, involving combinations of Windows Client/Server clients, are listed. It is clearly stated that when the host Hyper-V is enabled, the Workstation VM cannot utilize such nested features.

Therefore, the current issue isn’t a simple configuration error that can be resolved by simply checking a checkbox. After users choose to keep VBS/HVCI enabled, the nested KVM setup under the VMware Host VBS Mode should be considered as such.** No candidate available for selection.** It is not possible to bypass this limitation by disabling VBS, setting memory integrity to off, or changing the hypervisor startup policy.

### 3.2 Hyper-V is a new candidate for L0 role; it’s not yet the final solution.

According to Microsoft's documentation, Hyper-V nested virtualization is supported on AMD EPYC/Ryzen processors when running Windows 11 or later operating systems. It requires the corresponding version of the VM configuration software (minimum version 9.3 for AMD scenarios). The virtual machine must be in a powered-off state for the virtualization extensions to be enabled through the host configuration.

However, according to Microsoft’s documentation on nested virtualization, non-Microsoft virtualization applications running within Hyper-V virtual machines are not supported and may not function properly. REEF’s current proposal is to run Linux KVM/QEMU within Ubuntu L1 guests. The concepts of “Hyper-V supporting nested Hyper-V” or “Windows 11 + Ryzen supporting certain types of nested capabilities” cannot be directly extended to the situation where KVM is supported within Ubuntu L1. Therefore:

- Moving `reef-core-01` from VMware to Hyper-V L1 can be considered as a potential research topic in the future.
- Support and practical feasibility for Hyper-V L0 → Ubuntu L1 → KVM/QEMU L2 have not been established;
- Do not mark Hyper-V migration as the recommended solution. Do not perform any conversions, VM creation, or scaling operations.
- If verification is to be conducted in the future, it is necessary to use disposable synthetic environments. It is also important to record whether the environment can be successfully launched technically, the scope of Microsoft’s support, as well as aspects such as isolation and performance. Successful launch from one instance should not be considered as a guarantee of production-level security.

### 3.3 QEMU, TCG, Firecracker, and Containers

- **QEMU TCG:** CPU software simulation can be performed without the use of KVM, making it suitable for limited startup processes, installer operations, kernel behavior analysis, and functional testing purposes. However, the QEMU security documentation clearly states that in non-virtualization scenarios, QEMU cannot be relied upon to provide sufficient isolation or security guarantees for guests. Therefore, it serves solely as a functional testing tool, and should not be considered a secure boundary for the Agent Habitat.
- **Firecracker:** The official guidelines require that `/dev/kvm` be accessible. Currently, the guest machine does not have `/dev/kvm`, so Firecracker cannot be used as a viable alternative. This situation will only change in the future, once the underlying platform is modified and corresponding KVM capabilities are available.
- **Regular containers:** The shared kernel allows handling of user-mode tools, dependencies, builds, and general workloads. However, it cannot fulfill the requirements of B07, which require agents to have the ability to modify and run their own OS kernels independently. It is not possible to create a “separate kernel” for containers that includes its own file system/namespace.

### 3.4 Conclusions regarding the current platform’s capabilities

| Statement | Current conclusions | Limits of the evidence |
| --- | --- | --- |
| Windows VBS is currently running. | Supported by PowerShell WMI output. | Does not equal complete security audit. |
| Memory Integrity is currently running. | `SecurityServicesRunning={2}` – According to Microsoft’s definitions, this refers to Memory Integrity issues. | Do not infer the status of other services such as Credential Guard. |
| The firmware virtualization feature is enabled. | `VirtualizationFirmwareEnabled=True` | It cannot be proven that the current mode of VMware exposes the SVM to the guest machine. |
| The current VMware guest can run ordinary Ubuntu VMs. | Currently, there is an SSH session active, along with screenshots of the system. | Not equal to G2 isolation acceptance level |
| The current Ubuntu guest machine has a KVM entry available. | Not established/No evidence available for now | `/dev/kvm` does not exist. The `svm` device is not visible on the guest machine. Additionally, the pop-up window for VMware nested virtualization options does not display any errors. |
| The physical CPU does not support AMD-V functionality. | No. It cannot be concluded based on the current guest information alone. | User has confirmed to choose Ryzen 7 9800X3D; firmware virtualization reports as “True”. |
| Hyper-V can directly address the issue related to KVM in Ubuntu. | Not established yet | Microsoft does not provide any support for third-party virtualization software that operates within Hyper-V VMs. |
| Independent Linux/KVM hosts can meet the requirements of independent kernels. | The technical approach seems feasible. However, no specific host has been assigned yet. | It is still necessary to verify the hardware, kernel, nesting levels, isolation mechanisms, resources, and B25 recovery conditions. |

## 4. Comparison of Alternative Habitat Routes

We adhere to B07 (agents have autonomy in modifying and isolating their own cores), B16 (the core and agent execution environments are located on the same external VM), B19 (confidentiality and trustworthiness), B25 (bounded recovery), and this round’s B27 (retaining the current Windows VBS/HVCI configuration).

| Route | Independent kernel capabilities | Impact on Windows VBS/HVCI systems | B16 Compatibility | Support/Evidence | Cost and complexity | Current Location |
| --- | --- | --- | --- | --- | --- | --- |
| A. Currently, the system uses VMware, VBS, and Ubuntu. | Currently, no hardware-based KVM is available; containers only share the kernel layer. | Retention | The Core/Agent is still located within the same outer VM; however, it still cannot meet the requirements of the B07 inner kernel habitat. | Host VBS Mode's nested restrictions correspond to the user pop-ups. | At minimum, the current environment is still capable of running G1. | **Currently in use by G1; nested KVM operations are being blocked.** |
| B. As the L0 layer, Windows Hyper-V is used to host the external VMs in REEF framework. | Hyper-V nesting requires specific conditions; Ubuntu L1-based KVM belongs to third-party virtualization technologies, and thus does not receive official support. | VBS/HVCI can be retained | If the entire Core/Agent is migrated to the same Hyper-V outer VM, logically, B16 can be maintained. | Microsoft supports certain Hyper-V nested scenarios with AMD Ryzen and Windows 11. However, it does not support third-party virtualization applications within Hyper-V VMs. | Medium to high levels; all aspects such as migration, networking, disk formats, and operational maintenance require reimplementation. | **Research candidate; not currently a recommended KVM solution** |
| C. Independent physical Linux/KVM hosts are used to host the entire REEF system; all external VMs are migrated onto these hosts. | Can be used directly as the host KVM, reducing the need for one layer of Workstation nesting; however, it still requires verification based on actual hardware/permissions/failure scope. | Current Windows PCs can still use VBS/HVCI; new Linux hosts have their own security configurations. | If the entire REEF remains concentrated on one outer VM, then B16 can be retained. However, if the Agent is separated onto a different production node, then B16 will need to be changed. | It closely resembles the native hosting model of Linux KVM. However, the compatibility with specific devices and isolation measures have not been fully verified yet. | It requires a second physical host or dedicated hosting resources, as well as network, backup, and cost considerations. This is more expensive than the current solution. | **Priority should be given to research on independent kernels.** |
| D. QEMU TCG is currently used in Ubuntu systems. | Independent guest kernels can be run for functional/startup testing purposes. However, they are not considered trusted isolated environments. | Retention | Can run within the same outer VM | QEMU clearly does not provide any guarantees regarding guest isolation or security for TCG use cases. | Medium performance; possibly inferior in terms of functionality | **It’s just a functional experiment, not intended for production use.** |
| E. Ordinary Containers | No independent kernel available | Retention | Completely compatible with single-layer VM instances | Sharing of host/guest kernels cannot satisfy B07 requirements. | low | **User-mode workloads; cannot be replaced by kernel habitats** |
| F. Independent physical Linux test machines, used solely for development experiments. | Has an independent kernel | Keep the current Windows PC’s VBS/HVCI settings. | If the tests are only conducted temporarily and do not involve actual production environments, then they can be used as development tools. However, if these tools are used in production environments, then it is necessary to re-examine the B16 guidelines accordingly. | Depends on the actual machine and its configuration. | Additional equipment/maintenance required | **Can be used as a testing platform; does not automatically become part of the production deployment process.** |

### 4.1 Recommended sequence by tier

1. **Short term:** Maintain the VBS/HVCI settings for Windows 11 Pro 25H2. Keep the existing VM configurations for Workstation and Ubuntu. Continue to prepare for the adaptation of G1 private status services, as well as conducting paper-based and synthetic testing. G1 does not wait for KVM nested verification.
2. **Priority of mid-term research:** First, we need to evaluate route C. That is, we need to determine whether there are any available independent Linux/KVM hosts available for hosting the entire REEF infrastructure. We also need to consider the costs involved in deploying the VMs on those hosts, as well as any network constraints that may exist. This route directly avoids the nested limitations associated with the current Workstation Host VBS Mode.
3. **Secondary research:** Route B only verifies the actual support boundaries for Hyper-V external migration. Do not consider the documentation related to Hyper-V nested Hyper-V as an indication of support for KVM on Ubuntu guests.
4. **Auxiliary:** Routes D/E are only used for testing user-level tools and functions. The results of these tests must not be considered as valid for B07 kernel isolation purposes.
5. **Before choosing any backend for production use:** Separately verify the independence of the kernel, guest external control, old write path, resource boundaries, stop/recovery, B25 independently stored recovery materials, and costs. A prototype that can be started alone is not sufficient to meet these requirements.

In this round, routes B, C, D, and E are not selected as the official backend routes. There is no need to change B16; no additional hardware purchases are required. Additionally, no new suppliers or cloud services will be involved.

## 5. Impact on G1/G2/G3

### G1: Bounded private states are submitted locally.

For G1 objects, five types of operations, commit points, original operation receipts, unknown and limited window agreements continue to use D10/H3. G1 can utilize the candidate local backend within the current Ubuntu guest operating system for controlled implementation and synthetic data validation, without the need for `/dev/kvm`. However, the actual database, trusted accounts, directories, backups, and resource parameters still need to be bound together. The current configuration of 8GB/4 vCPUs/200GB is for VM-related data purposes only; it does not represent the actual capacity or remaining resources available to the host.

### G2: Execution Environment and Independent Kernels

G2-a has obtained evidence regarding the current platform and its status; G2-b underwent minimal testing, while G2-c did not undergo any actual boundary testing. Currently, the approach of using VMware to integrate with KVM is facing obstacles. To overcome these challenges, it is necessary to reconfigure the underlying backend elements, including their relationships between L0/L1/L2 levels, CPU capabilities, permissions, management interfaces, and fault tolerance mechanisms.

### G3: Controlled recovery from independent materials

The B25 target will not be reduced due to obstacles on the current platform. If it is necessary to migrate the entire outer VM or use a second physical host in the future, it is necessary to re-evaluate the independently stored recovery materials, recovery starting point, losses of the outer host, restrictions on old instances, network partitions, and costs. Successful migration does not mean that the independently stored recovery materials have been successfully restored.

## 6. Questions that remain unresolved and dependencies to be addressed

- **Q03:** The internal Habitat backend and execution location remain undecided. Nested KVM in the current Workstation setup is blocked. Compare alternatives against B07/B16/B25/B27 together.
- **Q09:** The meaning of the “2” container used by users in the past remains unclear. This round of confirmation confirms that containers cannot replace independent kernels. Therefore, the original option can be interpreted as representing the final container architecture.
- **Q12/Q17:** The current nature, prior execution, actual point of enforcement, and cross-source effectiveness remain unresolved; the platform’s approach does not address these issues effectively.
- **Q29:** Only the initial recovery objectives for B25 have been partially achieved. The specific targets, media, locations, values, costs, and related procedures remain undecided.
- **Q31:** The initial scope and sequence of implementation are still only partially completed. The actual capabilities, acceptance criteria, completion standards, and the replacement platform for G2 have not yet been determined.
- **D03/D05/D07:** Self-directed activities, kernel experiments, and collaborative agreements still need to be completed before the relevant G4 capabilities can be activated.

## 7. Next step: Minimum investigation (read-only/configuration unchanged).

In this round, there is no need to conduct any tests involving VMware nested checkboxes, nor is it necessary to disable VBS/HVCI. The next step is to obtain the following information first:

1. **The complete version/build of the current workstation, along with its operating mode.**: read-only output from the About page or `vmware -v`; a read-only check of the `Monitor Mode` field in `vmware.log` in the VM directory to establish the current Workstation execution mode.
2. **Hyper-V Roadmap Information (Read-Only)** Check whether the Hyper-V functionality/management tools are installed or available in Windows 11 Pro. Also, determine the necessary VM configuration and disk format requirements for the migration of the target VM. Do not enable any features, convert disks, or create new VMs.
3. **Independent Linux Host Availability** Check whether there is already a second physical Linux device/server that can operate continuously. If so, only a read-only summary containing information about CPU, memory, disk resources, system settings, and virtualization capabilities will be provided. No credentials will be submitted.
4. **G1 Bound Information**: Confirm the actual file system/disk mounting on the current Ubuntu guest machine, as well as the composite experiment directories allowed by G1. The read-only list does not require the installation of databases or the writing of test files.

If there is no second Linux host available, it cannot be considered a failure of the project. The progress of G1 will continue to be maintained, while the issue related to B07 Habitat backend remains unresolved. We will wait for other platform solutions that meet the requirements of B27 before taking any further action.

## 8. Stage status and archiving procedures

### 8.1 Current state of this round

- **Confirmed:** B27 (currently includes support for VBS and Memory Integrity settings in Windows hosting environments); The original scope/order of B26 remains valid.
- **Candidates:** Alternative Habitat approaches under P54. The P08 internal backend remains undecided, P50/P51 retain the original scope of partial confirmation, P52 remains a proposal, and P53 retains its G1/G2 specifications.
- **Pending decision:** Questions such as Q03/Q09/Q12/Q17/Q29/Q31 remain within their respective scopes. No Hyper-V, standalone Linux hosts, TCG, or containers have been selected as the complete Habitat backend.
- **Not verified yet:** The current platform has no KVM device. No inner guest was booted, and no isolation, escape, resource, or recovery experiments were performed. No additional G1—G4 tests passed.

### 8.2 Official technical documentation

| ID | Source | Scope of use for this package |
| --- | --- | --- |
| S1 | [Broadcom Workstation Pro 17 User Guide](https://techdocs2-prod.adobecqms.net/content/dam/broadcom/techdocs/us/en/pdf/vmware/desktop-hypervisors/workstation/vmware-workstation-pro-17-0.pdf). Host VBS Mode and Its Limitations | The WHP is used when a workstation coexists with Windows Hyper-V/VBS. The Host VBS Mode does not expose x86 VT/AMD-V to guests. Nested VMs are not supported. This is an official mechanism description. The current error message serves as direct evidence regarding the issue at hand. |
| S2 | [Broadcom KB313547](https://knowledge.broadcom.com/external/article?articleNumber=313547), Support for running ESXi as a nested virtualization solution | The general policy for supporting Workstation/Fusion/ESXi nested hypervisors includes specified exceptions. KVM/QEMU within Ubuntu is not considered an supported exception. |
| S3 | [Microsoft Learn: Run Hyper-V in a Virtual Machine with Nested Virtualization](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/enable-nested-virtualization) | AMD EPYC/Ryzen processors are compatible with Windows 11 and Hyper-V virtualization technology, as long as the configuration version is 9.3 or higher. This compatibility is limited to Hyper-V itself only. |
| S4 | [Microsoft Learn: What is Nested Virtualization for Hyper-V?](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/nested-virtualization) | Hyper-V’s nested virtualization concept, supported scenarios, and limitations regarding compatibility with non-Microsoft virtualization software within Hyper-V VMs |
| S5 | [Microsoft Learn: Enable virtualization-based protection of code integrity](https://learn.microsoft.com/en-us/windows/security/hardware-security/enable-virtualization-based-protection-of-code-integrity) | The meanings of `VirtualizationBasedSecurityStatus=2` and `SecurityServicesRunning=2` in `Win32_DeviceGuard`; confirm the status of VBS and Memory Integrity operations. |
| S6 | [QEMU Security](https://www.qemu.org/docs/master/system/security.html) and [QEMU Emulation](https://www.qemu.org/docs/master/about/emulation.html) | TCG has a wide range of functional capabilities, with clear restrictions on guest isolation/safety guarantees. |
| S7 | [Ubuntu Server: Enable nested virtualization](https://ubuntu.com/server/docs/how-to/virtualisation/enable-nested-virtualisation/) | Check methods for Ubuntu’s KVM/AMD `kvm_amd` and `/dev/kvm`; does not replace the support provided by the current VMware platform. |
| S8 | [Firecracker Getting Started](https://github.com/firecracker-microvm/firecracker/blob/main/docs/getting-started.md) | Firecracker requires Linux KVM and `/dev/kvm`, illustrating a prerequisite that the current guest lacks. |

The information provided only covers the scope that is explicitly stated. The actual behavior, performance, and isolation levels of Hyper-V L0 → Ubuntu L1 → KVM L2 have not been confirmed through any official documentation; no test instances are currently running.

### 8.3 Archiving plan

- Newly added file: `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H5.md`.
- Shared Baseline: H12 → H13, new B27 added; B01–B26 remain unchanged.
- Navigation: H34 → H35. Update the status of the current D10 entrance and platform.
- Decision Register: H34 → H35, new entry for B27/P54, updates P08, Q03, and Q31.
- Integrated Design: H33 → H34. Added new section §39, integrating B27 with Habitat for comparison.
- Historical copies: Four copies of the replaced shared documents are stored in the `Historical_Archive/` directory. The original packages for D10/H1–H4 and other topics remain intact.

This section describes the archiving actions that need to be performed. In practice, these actions are carried out by writing down the acknowledgments, directory lists, and the actual content of the documents.
