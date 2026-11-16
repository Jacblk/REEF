# REEF | Decision Register

> Current version: H2 (2026-11-12). This update includes the conclusions from phase D04, stage H1. There are no new technical decisions that require user confirmation.
> Shared Baseline; the old version can be found in `Historical_Archive/02_Decision_Register_H1_Superseded_by_H2.md`. Both the Shared Baseline and the Integrated Design remain at H1.
> The basis for confirming B01—B15 was carried forward from M00/H1. In the table, “current conversation” refers to the source conversation when the H1 archive was created. The decisions were not reconfirmed in this revision.
> This register records sources and statuses. See `01_Shared_Baseline.md` for full qualifications. B numbers identify entries in the current archive. They are not technical version numbers.

## 1. Confirmed directions and conditions stated by the user

The “Basis for user confirmation” column quotes the user or summarizes the immediate context. A brief acceptance applies only to the proposal the user was explicitly responding to at the time. It does not give unconditional approval to the entire preceding design.

| ID | Status | Summary | Basis for user confirmation | Source | Related topics | Supersession |
| --- | --- | --- | --- | --- | --- | --- |
| B01 | Confirmed direction | Independent digital individual | On the nature of an Agent in Reef, I choose A. An independent individual. | Current conversation → M00/H1 | D01, D02 | Initial entry. Supersedes no prior decision in the archive |
| B02 | Confirmed direction | Memory defaults to private | Memory sharing: private | Current conversation → M00/H1 | D02, D08 | Initial entry. Supersedes no prior decision in the archive |
| B03 | Confirmed direction | Model is replaceable | Relationship between Agent and model: replaceable | Current conversation → M00/H1 | D01, D02 | Initial entry. Supersedes no prior decision in the archive |
| B04 | Confirmed direction | Both humans and Agents can initiate birth | Agent birth: both | Current conversation → M00/H1 | D01, D06, D08 | Initial entry. Supersedes no prior decision in the archive |
| B05 | Confirmed direction | Long-term goals: self | Who sets long-term goals: self | Current conversation → M00/H1 | D03, D07 | Initial entry. Supersedes no prior decision in the archive |
| B06 | Confirmed direction | Termination authority: hybrid | Agent termination authority: hybrid | Current conversation → M00/H1 | D01, D06, D08 | Initial entry. Supersedes no prior decision in the archive |
| B07 | Confirmed direction | Full self-modification, including its own kernel, with isolation required | Self-modification permissions: full. Of course it has the right to modify the kernel, so the necessary isolation is required 2 | Current conversation → M00/H1 | D04, D05, D08 | Initial entry. Supersedes no prior decision in the archive |
| B08 | Confirmed direction | Interests emergent, motivation optional, authority to initiate action hybrid | Initial interests: emergent. Intrinsic motivation: optional. Authority to initiate action: hybrid | Current conversation → M00/H1 | D02, D03, D06 | Initial entry. Supersedes no prior decision in the archive |
| B09 | Confirmed direction | Lightweight self-model distinguishing objective state from subjective understanding | The user questioned the cost of a separate self-model and replied “ok” to the lightweight option and the proposal for shared maintenance | Current conversation → M00/H1 | D02, D03, D06 | Initial entry. Supersedes no prior decision in the archive |
| B10 | Confirmed direction | One REEF, Core as the management layer, existing reef-core-01 | I originally envisioned just one reef. Core is the management layer, although right now we only have reef-core-01 | Current conversation → M00/H1 | D04, D09 | Initial entry. Supersedes no prior decision in the archive |
| B11 | Resource condition stated by the user | Current disk budget of 200GB | This reef actually has only 200g of disk | Current conversation → M00/H1 | D04, D06, D10 | Initial entry. Supersedes no prior decision in the archive |
| B12 | Confirmed direction | Agents have their own space and can choose an operating system | Each agent has its own space. They can even choose their own environment (windows/linux) | Current conversation → M00/H1 | D04, D06 | Initial entry. Supersedes no prior decision in the archive |
| B13 | Confirmed direction | Temporary Habitats are allowed. Core holds the corresponding registrations | The user replied “allowed” to on-demand temporary Habitats and added, “Then that can be registered at the core layer” | Current conversation → M00/H1 | D01, D04, D09 | Initial entry. Supersedes no prior decision in the archive |
| B14 | Confirmed direction | Design stage, consolidated after topic-specific conversations | We are still in the design stage. Work on the design in several conversations, then bring it together | Current conversation → M00/H1 | M00, D01—D10 | Initial entry. Supersedes no prior decision in the archive |
| B15 | Confirmed direction | Use /REEF/Design/ in the file library as the common archive | The user confirmed the proposed ChatGPT file library directory with “Let's do that” | Current conversation → M00/H1 | M00, all topics | Initial entry. Supersedes no prior decision in the archive |

## 2. Proposals: archiving does not constitute confirmation

| ID | Status | Proposal | What needs confirmation | Responsible topics | Sources and progress |
| --- | --- | --- | --- | --- | --- |
| P01 | Awaiting confirmation. The scope of the proposal has been clarified. | Use a lightweight environment by default and a separate kernel environment for independent kernel experiments | Whether to adopt this combination, the default environment, and actual backends and resources. A conventional container alone cannot provide independent kernel execution. | D04, D06, D08 | M00/H1 and D04/H1 §§3.2–3.3. B07/B12 remain as written. |
| P02 | Option awaiting confirmation | Creating relationships does not grant permanent ownership or control rights to the target entity. | Specific permissions, resource responsibilities, the scope of influence of exit operations, and those responsible for creation | D01, D08 | M00/H1. No new conclusions in this phase. |
| P03 | Option awaiting confirmation | Use tests, candidate versions, snapshots, and rollback to support self-modification | Which actions are mandatory or voluntary, who decides on rollback, and separate authorization to restore code, environment, and memory | D05, D06, D08 | M00/H1 and D04/H1 §3.7 specify the need for execution boundaries. They do not approve mandatory rollback. |
| P04 | Pending confirmation. One wake-up process candidate has been identified. | An agent can exist without a permanent habitat, but it must maintain its identity and necessary persistent state. | After all execution environments are released, active processing is stopped. Short-term environments are allocated according to existing permissions, and then events are handled independently. | D01, D02, D03, D04, D09 | M00/H1; D04/H1 §3.5 (D04-P05) |
| P05 | Option awaiting confirmation | Commons provides a public space for discussion, knowledge sharing, and collaboration | Minimum functionality, sharing authorization, delivery, and controls on unwanted contact | D07, D08 | M00/H1. No new conclusions in this phase. |
| P06 | The organizational recommendations have been implemented and are now in the activation phase. | First, let’s discuss D04. Please also refer to D01/D06/D08 for more information. | The candidate packages for the first stage have been formed. Since there are still no independent conclusions regarding other topics, it doesn’t mean that all aspects related to D04 have been finalized. | M00 | M00/H1 → D04/H1 |
| P07 | Proposal awaiting confirmation | Distinguish the logical responsibilities of Core management, hosting and execution, the Agent environment, and persistent private state | Actual permissions, how components may share a deployment, and ownership of state. Four separate services are not presumed. | D04, D02, D08, D09 | D04/H1 §3.1 (D04-P01); New addition, does not replace the baseline |
| P08 | Proposal awaiting confirmation | Based on capacity description, determine the appropriate Habitat. Compare it with other VMs of the same level, as well as those that are executed independently or nested within Core structures. | If conditions permit, it is recommended to first refine the details of VMs at the same level. The involvement of the host and the capacity of 200GB per instance need to be confirmed through verification. | D04, D06, D08, D10 | D04/H1 §3.2—3.3 (D04-P02/03); No products selected |
| P09 | Proposal awaiting confirmation | Cognitive runtime can be executed within the main environment, in independent environments, or as needed. | Initial placement, fault tolerance, modifiable nature, and clear resource accounting | D02, D04, D05, D06 | D04/H1 §3.4 (D04-P04); New additions |
| P10 | Proposal awaiting confirmation | Differentiate identities, run instances, environments, and action permissions; initially, a current representative plus a scoped delegation can be used | D01's concurrency and fork rules; trusted execution points, revocation of old credentials, and export boundaries | D01, D04, D05, D08, D09 | D04/H1 §3.6 (D04-P06); New additions |
| P11 | Proposal awaiting confirmation | The recovery control for kernel experiments is located outside the experimental guests. Different permissions are granted for recovering various states. | Whether to restore replicas, handle failed authorizations, ensure compatibility with other systems, or verify external actions is necessary. By default, no rollback of memories is performed. | D01, D02, D04, D05, D06, D08 | D04/H1 §3.7 (D04-P07); Detailed guidelines for implementing P03 |
| P12 | Proposal awaiting confirmation | Clearly defined rules for requesting/enabling the environment, as well as limited continuation and reconciliation procedures in case of disconnection with the Core system. | Offline permission, actual restrictions on the subject, unknown retry and results, incomplete release processing | D04, D06, D07, D08, D09 | D04/H1 §3.8 (D04-P08); New additions |

## 3. Open questions and conflicts

| ID | Current question | Status | Related topics |
| --- | --- | --- | --- |
| Q01 | Without a Habitat, is the Agent's state merely retained, or can the Agent still execute? Where do wake-up and cognition occur? | Pending; D04/H1 §3.5: The process is stopped when no activities are ongoing. It will resume after obtaining the necessary resources. | D01, D03, D04, D09 |
| Q02 | How does Core distinguish registering identity–environment relationships from storing private memories? Which objects does “register with Core” cover? | Pending; D04/H1 §3.1, §4: Defining the logical boundaries for metadata, status references, and private content. | D01, D02, D08, D09 |
| Q03 | How should the Core management system be separated from the actual hosting locations? What are the existing virtual machine permissions and resource constraints that dictate possible architectures? | Pending; D04/H1 §3.3 Comparison of T1/T2/T3. The scope of host participation and device conditions need to be determined/measured. | D04, D06, D08, D09, D10 |
| Q04 | After a failed self-modification, should recovery restore code, the environment, memory, or all three? Who authorizes it, and how are state versions handled? | Pending; D04/H1 §3.7 Distinguishing recovery objects, proposing external control and compatibility requirements | D01, D02, D05, D06, D08 |
| Q05 | How can 200GB accommodate individual state, environments, experiments, and recovery copies? What happens when resources run short? | Pending; D04/H1 §3.9 lists the accounting categories. It is necessary to clarify the total budget per virtual disk and to measure the relevant parameters. | D02, D04, D05, D06, D10 |
| Q06 | Private with respect to whom? How do we distinguish and verify policy-level privacy and technical confidentiality? | Pending; D04/H1 §4 retains the boundaries for host administrators, backend services, and key trust areas. | D02, D08, D09 |
| Q07 | How do we distinguish an identity fork, an experimental copy, and concurrent running instances? | Pending; D04/H1 §3.6 proposes separate registration and controlled authority to represent the Agent, with no definition of the identity nature | D01, D04, D05, D07, D08 |
| Q08 | How is authorization granted separately for stopping execution, retaining identity records, deleting private data, and handling backups? | Pending; D04/H1 §3.5, §3.8 specifies that released environments do not automatically terminate identities, and that old events do not automatically respawn. | D01, D06, D08 |
| Q09 | Does the trailing “2” in the user's request for kernel modification and isolation still indicate a preference for containers? Permission to use temporary environments did not settle the final environment type. | The original intentions of the users remain unclear. The technology boundary shared by ordinary containers and the kernel has been confirmed according to official documents. See D04/H1 §3.2 and §6 for more details. | D04, D08 |
| Q10 | What rights and responsibilities follow when a human or an Agent initiates a birth? How is the new individual's autonomy preserved? | Pending; D04 No new conclusions have been reached at this stage. | D01, D06, D08 |
| Q11 | Should cognitive runtime be located in a daily habitat, an independent environment, or an on-demand environment? How can we maintain the ability to make modifications and restore the system to its original state? | Newly added unresolved issues; see D04/H1 §3.4 for details on the three candidates. The brain is not permanently fixed and cannot be modified. | D02, D04, D05, D06 |
| Q12 | Who actually stops an old instance from acting when it has an old snapshot or credentials, or when Core is unreachable or its state has rolled back? | Newly added pending issues: D04/H1 §3.6 and §3.8 require solutions for the gaps in authentication points, as well as those related to the revocation of long-term credentials. | D01, D04, D08, D09 |

H1 has not undergone any external technical verification. For this issue related to D04/H1, we have reviewed official documentation from companies such as Docker, Broadcom, Firecracker, QEMU, and libvirt. Information regarding the sources and applicable scenarios can be found in section 10 of this package. The data and facts are recorded separately from the choices made regarding projects. In this case, no interviews were conducted with user devices, and all actual operation and capacity tests have not yet been carried out. Historical estimates of capacity that have not been verified should not be considered as evidence.

## 4. Assumptions no longer in use

| ID | Status | Previous assumption | Basis for the correction |
| --- | --- | --- | --- |
| R01 | Corrected | Treat a multi-Core cluster as a current objective because the node is named reef-core-01 | The user explained that the original intention was to have just one Reef. See B10. |
| R02 | Corrected | The appearance of an architecture version number or directory is sufficient to freeze the design and begin development | The user emphasized that work is still in the design phase. See B14. |
| R03 | Not adopted as the current direction | Every Agent must deploy an additional, separate model for self-awareness | The user raised cost concerns and accepted the lightweight approach. See B09. A future revision may be proposed with supporting reasons. |

## 5. Index of topic conclusions

| Topic | Latest archived version | Status | File |
| --- | --- | --- | --- |
| M00 | H1 | Initial overall design handoff | `Topic_Conclusions/M00_Initial_Overall_Design_Handoff_H1.md` |
| D04 | H1 | The preliminary design has been filed for the first stage. The final decisions are still pending confirmation from users. The design has not been finalized yet. | `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H1.md` |
| D01—D03, D05—D10 | None | Topic map established. No standalone topic conclusion package yet. | Do not create empty conclusion packages that falsely imply the work is complete |

## 6. Update rules

For each new decision, record its content, status, evidence of user confirmation, source conclusion package, affected topics, and what it supersedes. Unconfirmed proposals cannot override the baseline. If confirmed decisions conflict, keep the conflict visible and refer it to M00 rather than silently choosing one.

Architecture v0.1/v0.2/v0.3/v0.4 were discussion labels in earlier conversations. They did not designate approved software releases or a frozen design. H numbers identify document handoff revisions only.


## 7. This update has a revision history

H2 retains all B01–B15 and R01–R03 from H1, updates proposal sources for P01/P03/P04 and progress on P06, adds P07–P12 and Q11/Q12, records progress on existing open questions, and registers D04/H1. No new proposal was promoted to the baseline.

This round also updates the Design Guide to H2 and retains the original H1 text of the two shared documents as historical copies. `01_Shared_Baseline.md`, `03_Integrated_Design.md`, and M00/H1 retain their previous versions. From now on, new versions of this register govern issue status. Each topic conclusion package preserves its handoff snapshot for that phase.
