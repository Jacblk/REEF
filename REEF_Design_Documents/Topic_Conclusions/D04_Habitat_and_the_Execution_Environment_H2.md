# REEF Topic Conclusion Package | D04: Habitat and the Execution Environment

- Topic: D04 | Habitat, Execution Location, and Operating System Boundaries.
- Handoff version: H2. It's an incremental revision that does not cover the H1 files. It does not mean that the architecture is frozen.
- Date: 2026-11-12.
- Status: Some conclusions have been confirmed. The internal isolation methods, as well as the backend settings and actual operating conditions, still need to be designed and verified.
- Basis: The actual readings for Navigation H2, Shared Baseline H1, register H2, Integrated Design H1, and D04/H1 are used. The archiving conventions inherited from M00/H1 are also applied.
- New evidence: when discussing VMs at the same level, the user explicitly said, “They stay in one virtual machine.”
- Alternative scope: The deployment priorities outlined in H1 §3.3, as well as the corresponding pending matters described in §8, are updated within this package. The remaining candidates from H1 remain unconfirmed; therefore, they do not require approval from the entire package.
- In this instance, there was no access or modification to the user’s host machine, VMware settings, or reef-core-01. Additionally, no deployment or capacity testing activities were carried out.

## 1. Questions Addressed in This Round

This round establishes the outer hosting boundary for local execution: the Core and the Agent execution environments share one outer virtual machine. D04 will design internal isolation and independent kernel support within that constraint.

H1's T1 (separate peer VMs for the Core and the Agent) and T2 (an additional peer VM as an execution node) are no longer the deployment direction. H1's T3 is consistent with the new decision only insofar as everything resides in the same outer VM. Its internal backend, permissions, and recovery details were not approved.

## 2. Decisions Explicitly Confirmed by the User

### D04-001: Hosting in the same outer virtual machine

- Decision: the Core and the Agent execution environments are hosted in the same outer virtual machine.
- Basis for confirmation: the user said, “They stay in one virtual machine,” after discussion of deployment using peer VMs.
- Global register ID: B16.
- Relationship to the existing baseline: specifies the deployment location for B10 without changing B07's requirements for modifying an Agent's own kernel and maintaining isolation.
- Current working assumption: use the existing reef-core-01 as the outer VM. The user's statement does not fix its name, its VM identity, or future migration arrangements.

This round neither limits internal environments to containers nor requires nested VMs or microVMs. It does not select KVM, QEMU, Firecracker, or an operating system. It does not approve mandatory snapshots or rollbacks, centralized storage of private state, or permanent deletion rules.

The decision to use a single outer VM does not prohibit external model calls or backups; the relevant topics will set those rules. It also does not authorize changes to the host system or VMware configuration.

## 3. Design Options and Trade-offs

### 3.1 Maintain clear boundaries between responsibilities and permissions within the same outer VM.

It is recommended that the infrastructure systems, Core functions, and limited processing capabilities of the outer VM layers be kept outside the agent’s experimental kernel. The agent does not have control over these areas; this aligns with the limitations imposed by B07.

| Levels/Objects | Candidate functions | Current status |
| --- | --- | --- |
| The same outer VM. | Supports the entire local Core and Agent execution environment | Location constraints have been confirmed. |
| External infrastructure systems | Provide resources, isolate components, and run the necessary components. | The specific operating system and configuration details need to be verified. |
| Core Management and Hosting Executor | Registration, resource allocation, and initiation/stopping of internal environments. Deployments can be combined, but permissions must be clearly defined. | The logical responsibilities remain to be determined. |
| Internal independent kernel: Habitat | Launch the selected guest kernel as an agent. Modify the kernel to conduct experiments. | Candidates need to have a backend selected and nested conditions verified. |
| User mode environment/Container | Organization tools, dependencies, and regular workloads | Candidates do not offer commitments regarding independent kernels. |
| Private persistent state | Adopt rules for retaining data independently of the temporary environment. | Location, access, and recovery rules are still determined by D02/D06/D08. |

Here, “outside the experimental environment” refers to isolating boundaries, not moving away from this external VM. The cognitive runtime is also designed within this common external scope. Whether it should be integrated with the working environment, separated from it, or created on demand remains undecided.

### 3.2 The independent kernel remains a crucial condition for successful implementation.

Ordinary containers share a common kernel; VMs, on the other hand, have their own guest kernels. [S1] Therefore, in order to meet the requirements for independent kernel modifications both for the individual outer VM and B07, the current recommended solution is to provide an independent guest kernel environment within the outer VM. Subsequently, containers can be utilized within each environment as needed.

This is a nested selection process that requires user approval through a formal process, rather than an automatic approval based on a single sentence from the user. Regular containers can be used to compile kernels. However, the process of compiling files does not mean that the kernel can be run independently. If the choice is made to use local KVM/Firecracker in the future, it is necessary to have actual nested virtualization capabilities available. The official Firecracker documentation explicitly requires a bare machine with hardware virtualization capabilities, or a VM that supports nested virtualization. [S2]

If the existing platform does not meet the required nested conditions, it should be reported as “No verified implementation paths have been found under the current constraints”. In such cases, further comparisons should be conducted with solutions that still satisfy the boundary conditions. It cannot be considered a valid alternative to standalone kernels. Similarly, the failure of this approach does not mean that the entire design concept is impossible to implement. H1: The requirement that TCG cannot independently provide security isolation remains valid. Additionally, the scope of support for Firecracker system is still applicable.

### 3.3 Separate handling of internal and external faults

- When the inner-layer agent or guest kernel fails, the restricted executors within the outer-layer VM can serve as candidates for stopping, restarting, or providing rescue operations based on authorized permissions.
- When the outer VM becomes ineffective, both the Core and the corresponding executor may cease to function. The entire system cannot be restored solely relying on its internal procedures; other recovery methods, such as those provided by the host side, must also be considered in the design of D06/D09.
- Working together on the same external VM will result in shared resources and a common failure scope. The internal limits, isolation, and recovery tests cannot guarantee high availability in case of external failures.

This time, only the boundaries of failures are specified. There is no choice regarding who can be restored to their private memory, who can be restored from terminated individuals, or whether it is necessary to retain copies of the recovered data.

## 4. External relationships and boundaries

| Objects/Themes | The constraints or requirements provided in this document |
| --- | --- |
| D01/D02/D03 | Identity, memories, and activities remain within their original scope of operation. The actual execution locations are arranged within the common outer VM, while additional execution resources are kept hidden. |
| D05 | Modifications to the core code must still be carried out within approved boundaries. The specific procedures for restoring control over internal components and separating experimental cores are yet to be determined. |
| D06 | Account for the costs of Core, the inner environments, private state, experiments, and recovery together, subject to the actual capacity of the single outer VM and its host. What the 200 GB figure covers still needs verification. |
| D08 | It is necessary to distinguish between the external public kernel and the agent’s own kernel. The permissions for managing the external layer cannot be modified by the guest themselves. Additionally, matters related to privacy and permission revocation must be handled properly. |
| D09 | The Core and the components responsible for execution can coexist, but it’s important to define clearly the actual permissions and the boundaries of management in case the outer VM fails. |
| D10 | Verified CPU/memory resources, external VM systems, VMware version, virtualization extensions, and minimum internal guest requirements for startup. |

When requests for the internal environment are rejected or there is a lack of resources, it is still necessary to follow the H1-based semantics for waiting/rejection scenarios. This approach avoids disguising successful allocations as if they were actually allocated without reducing the isolation capabilities of the system.

## 5. Open questions, assumptions, and dependencies

The current status of the issue is still based on the register. This package is a snapshot of the stage handover.

- Q03: The problem has been partially resolved. The location of the outer layer has been confirmed. However, issues regarding the internal structure, backend operations, permissions, nested capabilities, and the recovery of the outer layer still remain unresolved.
- Q09 Unresolved issue: The meaning of “2” in previous contexts has not been clarified in this description. Whether a single external VM uses containers/VMs or not is a different issue.
- Q11 is unresolved. Where to place the cognitive runtime inside the outer VM, and whether it stays resident or runs on demand, remain to be designed.
- Q12 Unresolved Issues: The revocation of old instances, snapshots, and long-term external credentials still requires direct execution at the actual point of use.
- Other identities, wake-up processes, private status, recovery mechanisms, termination procedures, and resource-related issues remain unchanged. No new automated approvals have been generated as a result of this deployment.

## 6. Conflicts with the existing design

- This approach contradicts the conditional T1 priority recommendations specified in H1: Users’ explicit deployment constraints now take precedence over assistant recommendations. As a result, it’s recommended to use a single external VM for more detailed management.
- No conflicts were found between decisions related to B01–B15. For B16, deployment restrictions are added compared to B10.
- Only in the future, when there are further requirements for “absolutely no independent kernel environments within the system”, will it be necessary to re-evaluate how this requirement can be fulfilled in conjunction with B07. This user did not express any such additional restrictions, so we cannot make any choices or create conflicts on behalf of the user in advance.
- The description "Location not selected" for H1 in the Shared Baseline has been updated to "Outer boundary confirmed, internal details still unresolved".

## 7. Schemes that have been rejected or no longer in use

T1's agent VM and T2's separate execution nodes have exited the current deployment direction. The basis for this is D04-001/B16, and the record is kept in the register R04. This record describes the current constraints, and does not constitute a permanent prohibition that requires clear justification for future revisions.

H1: The remaining technical criteria remain in place; products under R01–R03 are still allowed. No specific virtualization products have been permanently disqualified this time.

## 8. Matters for overall design coordination

1. Register as D04-001/B16, and mark P08 as “Outer layer position confirmed, internal implementation pending”.
2. Updated the definitions for Q03/Q09/Q11, while retaining the remaining unresolved issues. New item R04 has been added.
3. The navigation and register have been updated from H2 to H3; the shared baseline and Integrated Design have been updated from H1 to H2.
4. Before the update, four copies of the shared file originals were saved to the historical archive; the original package for D04/H1 was retained.
5. Further research focuses on this independent kernel environment within the outer VM, as well as the necessary permissions required for actual inspection or modification of user devices. In essence, any such actions require appropriate authorization from the system.

## 9. Based on the verification conducted at this stage

- [S1] Docker – What is a container? <https://docs.docker.com/get-started/docker-concepts/the-basics/what-is-a-container/>. The difference between ordinary containers and virtual machines with independent kernels.
- [S2] Firecracker – Setup instructions for development machines. <https://github.com/firecracker-microvm/firecracker/blob/main/docs/dev-machine-setup.md>. This document describes the hardware and nested setup requirements for local KVM-based development environments. The approach described in the document is not considered a viable solution for use in local VMware environments.

Review date: 2026-11-12. This check involved reviewing the documentation, confirming the scope of users involved, and determining the candidate boundaries. However, the nested capabilities or capacity of actual devices were not verified. The scenarios listed in H1 have yet to be implemented.

## 10. Archive inventory and superseded versions

The package is saved in the following location: `/REEF/Design/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md`. The actual storage result shall be based on the response received during the writing process, as well as verification in the corresponding directory and content. Any failures should be reported separately.

| File | Version/Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md` | New H2 incremental packages added; prioritize deployment based on H1’s deployment order. The original H1 files remain intact. |
| `00_Design_Guide.md` | H3, replacing H2 |
| `01_Shared_Baseline.md` | H2 has been replaced by H1. New entries include B16. |
| `02_Decision_Register.md` | H3, replacing H2 |
| `03_Integrated_Design.md` | H2 replaces H1. It only integrates those boundaries that have been confirmed, along with their corresponding dependencies. |
| `Historical_Archive/00_Design_Guide_H2_Superseded_by_H3.md` | Navigation text |
| `Historical_Archive/01_Shared_Baseline_H1_Superseded_by_H2.md` | Shared Baseline |
| `Historical_Archive/02_Decision_Register_H2_Superseded_by_H3.md` | Original text of the register |
| `Historical_Archive/03_Integrated_Design_H1_Superseded_by_H2.md` | Integrated Design |
