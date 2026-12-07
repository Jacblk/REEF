# REEF | Design Guide

> Current guide version H96 (2026-12-07). D01/H7 records the first-version birth-request contract: request fields, privacy split and visibility, local durable Core storage and retention, five request states with a global birth queue and two-step human approval, the 24-hour reminder trigger and clock-stop reply rule, deterministic Core fallback when Laya is unavailable, append-only non-private stage logging, and alignment with the first-version bar. Shared baseline H26, decision register H96, and integrated design H80 accompany this guide. D01/H6 records named-human unavailability (B51–B55). D10/H41 remains the first-version stable-operation bar. The earlier read-only advisory Laya gap on `main` (at `70a548fa0425a6e5d3ca3fb04ea20e51317fc00e`) was closed on 2026-12-07 by [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`), which adds direct execution of in-scope decision-model approvals (`execute_decision` and resource allocation) and no longer blocks that bar. D01/H5 records B37–B46. D09/H6 records Laya's authority. D09/H5's allocation proposal and deterministic fallback retain their scope.
> Supersedes H95. The [previous shared documents](Historical_Archive/D01_H7_Previous_Shared_Documents.zip) preserve guide H95, baseline H25, register H95, and integrated design H79 at their original repository paths with a checksum manifest. Earlier topic findings retain their historical scope where D01/H7, D01/H6, D10/H41, D01/H5, and D09/H6 do not supersede them.
> Current implementation supplement: the [member MVP](../prototypes/members/README.md) and [unified brain connections](../prototypes/brains/README.md) retain their separate [local evidence](../prototypes/brains/VALIDATION.md). D09/H5 separately references current main at `6fedc4be47360fd3b0dabb2f03d3b1c7aa360fc4`; it adds design work, not a scheduler or model deployment.
> Repository publication: this directory contains the design archive. See the [publication notes](../PUBLICATION_NOTES.md) for preserved originals, corrections and portability limits.  
> Sources: the archived REEF discussions summarized in [M00/H1](Topic_Conclusions/M00_Initial_Overall_Design_Handoff_H1.md) and the [original cross-conversation handoff](Historical_Archive/REEF_Design_Guide_and_Cross_Conversation_Handoff_Original.md). The underlying chat transcripts are not included in this repository. For the current agreements, consult the shared baseline and decision register in this directory.

## 1. Where to start

| File | Purpose | Current status |
| --- | --- | --- |
| [Birth requests, storage, retention, and stage recording](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H7.md) | First-version birth-request fields, privacy split and visibility, local durable Core storage and retention, five states with a global birth queue and two-step approval, 24-hour reminder trigger and clock-stop reply rule, deterministic Core fallback, and append-only stage logging | D01/H7. D01-019–D01-023 add B56–B60. Refines human-submitted birth inside B48. Storage engine stays unchosen; mailbox setup stays paused. |
| [Named-human unavailability](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H6.md) | No successor in the first version; creation and termination wait; Core's seven-day reminder; withdrawal of an uncommitted queued birth and of a Stage-A termination; suspension rather than termination | D01/H6. D01-014–D01-018 add B51–B55. Members gain no outbound email. Mailbox setup is not done. D01/H7 adds the 24-hour ready-wait and reply rule for queued birth requests. |
| [First-version stable operation](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md) | What must be carried out before the first version may be called ready for stable operation, and what is deferred | D10/H41. D10-002–D10-004 add B48–B50. The must table is the in-force lifecycle. The earlier read-only advisory Laya code gap on `main` was closed by [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`). H41 does not defer succession for the named human. D01/H6 decides it. D01/H7 refines human-submitted birth inside B48. |
| [Lifecycle commit and termination](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md) | Birth at the atomic commit, creator rights end at commit, named-human termination, two stages with no waiting period, seal by default, no member copy or fork, continuation after total state loss | D01/H5. D01-004–D01-013 add B37–B46. D10/H41 closes the automatic-stop catalog and decides indefinite seal. D01/H6 closes named-human succession. D01/H7 defines birth requests, storage boundary, retention, and stage logging. Off-host proof is deferred from the first-version bar. |
| [Laya's authority](Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md) | Core executes in-scope Laya decisions with no further human approval step. Laya can never create, terminate, delete member data, or authorize copies | D09/H6. B47. Laya may re-check a queued lifecycle commit and can only block or defer. The deterministic fallback remains (applied to birth precheck and commit re-check in D01/H7). |
| [Who may create and who may terminate](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H4.md) | Human-only creation and human-only termination; self-termination rejected | D01/H4. D01-002 revises B04 and D01-003 revises B06. H5 is now the current entry for the procedure. |
| [Core local resource decisions](Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H5.md) | Open-source local decision model inside Core, allocation candidates, adjustment authority and recovery | D09/H5. Placement and local deployment requirement confirmed; mechanisms, checkpoint and numerical settings proposed. H6 states Laya's authority. |
| `00_Design_Guide.md` | Topic map, reading order, templates for starting discussions and recording findings, and archiving conventions | Current entry point, H96 |
| `01_Shared_Baseline.md` | Confirmed principles and resource conditions | H26 adds B56–B60. H25's B51–B55 remain. H24's B48–B50 remain. H23's B37–B47 remain. H22's revisions of B04 and B06 remain: only a human member may create a member, and only a human may terminate a member. A member may not apply to end itself. B08 and B17 retain their scope, with B17's withdrawal limit now stated by B40. |
| `02_Decision_Register.md` | Sources, status and remaining decisions | H96 records B56–B60. H95's B51–B55, H94's B48–B50, H93's B37–B47, and H92's B04 and B06 supersession retain their scope. Counts are B60/P58/Q34/R5. |
| `03_Integrated_Design.md` | Integration, dependencies and validation boundaries | H80 adds section 76 for D01/H7. Section 75 retains D01/H6. Section 74 retains D10/H41. Section 73 retains D01/H5 and D09/H6. Section 72 retains D01/H4. Section 70 retains the historical experiments and local member/brain implementation scope. |
| [Member MVP](../prototypes/members/README.md) | Create and query a new identity, run its fixed first activity and recover original operations after coordinator loss | Implemented and locally tested through Session and real worker processes. A trusted local OS-account profile; no member Habitat, ongoing autonomy or model request in the bootstrap. |
| [Unified brain connections](../prototypes/brains/README.md) | Member-bound sessions, text turns, events and capability-dependent runtime controls through registered protocols | Implemented Chat Completions text-loop and ACP subprocess adapters. Provider labels, credential strategies and execution kinds remain separate. New adapters have local fixture coverage, not live vendor acceptance. |
| [Local member and brain validation](../prototypes/brains/VALIDATION.md) | Recorded test counts, source identity, exercised boundaries and remaining validation | Distinguishes local HTTP servers, ACP fixtures and coordinator kills from historical native Habitat and real-provider evidence. |
| `Topic_Conclusions/M00_Initial_Overall_Design_Handoff_H1.md` | Handoff from the original long conversation to design work organized by topic | Initial findings package |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H1.md` | Identity continuity, birth, creator relationships, forks, representation, dormancy, recovery and termination | The original proposals are preserved in full. Where H1 states that an existing Agent may initiate birth, or that an Agent may request its own termination, D01/H4 supersedes that text |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H2.md` | Birth handoff, limits on verifying continuity, prerequisites for operations and six scenarios traced on paper | The additional proposals are preserved. T04 and §3.5 assumed member-initiated birth. D01/H4 does not accept that premise. H3 confirms the finality principle |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H3.md` | The user's explicit decision that identity termination is final, and the scope of that decision | Adds B17 without finalizing D01 as a whole. This round left who may terminate open. D01/H4 is now the current D01 entry for that question |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H4.md` | Who may create a member and who may terminate a member | Source for those two questions. Revises B04 and B06. H5 is the current entry for the procedure H4 left open |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md` | Birth commit, creator rights, termination procedure, verification record, sealed data, emergency stop, concurrency, no member copy or fork, total state loss, and Laya's D01 limits | Source for B37–B46. D10/H41 closes the automatic-stop catalog and decides indefinite seal. D01/H6 is the entry for named-human unavailability. D01/H7 is the entry for birth requests. Off-host proof is deferred from the first-version bar |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H6.md` | No successor for the named human in the first version, the seven-day Core reminder, withdrawal of in-progress birth and Stage-A termination, and suspension after that withdrawal | Source for B51–B55. Members gain no outbound email. Mailbox setup is not done. D01/H7 is the current entry for birth requests |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H7.md` | Birth-request fields, privacy split and visibility, local Core storage and retention, five states with a global birth queue and two-step approval, 24-hour reminder trigger and clock-stop reply rule, deterministic Core fallback, and append-only stage logging | Current D01 entry for B56–B60. Storage engine stays unchosen; mailbox setup stays paused |
| `Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md` | Laya may manage, allocate, and approve within hard exclusions. Core executes those decisions directly. The deterministic fallback remains | Current D09 entry for Laya's authority. H5 remains the allocation proposal |
| `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H1.md` | Persistent state, three types of startup, the self-model, model replacement, provenance and external disclosure | The original proposals are preserved in full. H2 refines them within the stated scope |
| `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H2.md` | Current persistent records, adoption of self-reports, initial permission and its result, revocation, and handoff on dormancy | The additional proposals are preserved. H3 updates the previously open choice of an overall permission approach |
| `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md` | The user's explicit choice of limited initial permission and subsequent autonomous settings, and the scope of confirmation | Source of D02-001/B18; preserved. H4 adds a separate memory-selection decision. |
| `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H4.md` | Member-selected memory, finite conversation context, separate recovery records, and a candidate member-memory interface | Current D02 entry point. D02-002/B36 confirms only the selection default; interface, schema and validation plan remain proposals. |
| `Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H1.md` | Autonomous events and wake-up, interests, goals and intentions, invitations and commitments, activity, rest, help-seeking, resource fairness and observability | Current D03 entry point. B29 incorporates 23 principles. D07/H1 further defines commitments in collaboration. Runtime mechanisms and remaining dependencies are open |
| `Topic_Conclusions/D07_Communication_and_Collaboration_H1.md` | Collaborative commitments, withdrawal and handoff, costs, first contact, the voluntary capability directory and sharing within a group | First D07 handoff. B30 incorporates ten decisions. P05/P57/Q32 are partially resolved |
| `Topic_Conclusions/D07_Communication_and_Collaboration_H2.md` | Ending direct contact and voluntary relay | Source of D07-011 |
| `Topic_Conclusions/D07_Communication_and_Collaboration_H3.md` | Invitations, handoffs, payments, notices, group access and Commons | Current D07 entry point. D07-012–026 supplement H1–H2 |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H1.md` | Full first-stage analysis of proposed options | Retained. H2 revised the deployment priorities. The other unconfirmed proposals remain available for reference |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md` | Confirmation of a single outer VM and proposed options for internal isolation | Current D04 entry point. Some conclusions are confirmed. Implementation details remain open |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H1.md` | Threats and trust, permissions, limited startup, end-to-end egress, revocation, intervention, auditing, governance and recovery evidence | The proposals are preserved in full. H2 updates the previously open privacy goal |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H2.md` | The user's explicit choice of initial access isolation and the scope of trust in administrators, with the limits of that decision | Source for confirmation of B19. H3 does not change its scope or finalize D08 as a whole |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H3.md` | Q24 governance initialization, limited startup, role changes and succession, and review by the same person | The refined proposals are preserved in full. H4 updates the previously open source-of-authority principle. No collective approval of the other mechanisms |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H4.md` | The user's explicit choice of principles for initial authority, limited duties, the basis for changes and one party holding multiple roles | Source for confirmation of B20. Q24 is partially resolved in principle within the same scope |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H5.md` | Q26 tiered containment, forensic collection under existing data permissions, notification and review, duration, lifting measures and evidence disposition | The refined proposals are preserved in full. H6 updates the previously open initial principles. No collective approval of the other mechanisms |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H6.md` | The user's explicit choice of limited initial containment, forensic collection under data permissions and incident procedure principles | Current entry point for confirmed D08 decisions. Adds B21 and partially resolves Q26 in principle |
| [D05/H1](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H1.md) | Candidate trials, activation, recovery by object and handling of irreversible loss | First D05 package. H2 records the choice under §3.4. H3 confirms two scoped rescue policies. General trial, activation and recovery mechanisms remain proposals. |
| [D05/H2](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H2.md) | Acceptance of a specified risk to the sole readable copy of personal state | Source of D05-001/B33. Applies only within the Agent's disposition rights and when others and existing commitments are unaffected. |
| [D05/H3](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H3.md) | Stopping a failed kernel, starting an isolated rescue kernel and adopting a validated conversion while preserving the original private state | Source of D05-002/B34 and D05-003/B35. Implementation and D10 validation remain open. |
| [D05/H4](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H4.md) | Expected results and evidence for revoked rescue authority, concurrent private-state changes and a lost switch reply | D10 executed the specified controls and faults on Reef. H3 remains the source for B34–B35. [D10/H28](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H28.md) |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H1.md` | Resource admission, limited retention, reclamation, costs, persistence receipts, dormancy and recovery by failure type | The original proposals are preserved in full. H2 updates the previously open choice of option 1 in §5.3 |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H2.md` | The user's explicit choice to account separately for bounded persistent retention and on-demand activity, and the scope of confirmation | Source for confirmation of B22. H6 adds B23 while retaining the original scope of B22 |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H3.md` | Q27 limited retention, renewal, interrupted funding, notice, migration and closeout at expiry | The additional proposals are preserved in full. H4 continues work on §5.3 option 2. Option 1 was not confirmed |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H4.md` | Q27 limited remedies in the absence of resources or disposal authority, responsibilities, accurate reporting and a path out of new commitments | Historical additional proposals retained. H5 continues policy work on §5.3 option 2. Option 1 was not confirmed |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H5.md` | Bounded exit for resource providers, disposition of the last copy, trade-offs between policies A/B/C, and transitions between new and existing arrangements | The policy options are preserved in full. H6 confirmed §5.3 option 1 / B. C-new/C-old are not established. Other mechanisms remain open |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H6.md` | Additional confirmation and scope of the user's explicit decision to adopt B | Source for confirmation of B23. The scope of P44's partial confirmation and Q27's partial resolution in principle is retained |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H7.md` | Detailed admission form, term-stable and revocable arrangements, bounded handoff, amendment and correction, closeout resources and itemized outcomes | The proposals are preserved in full. H8/B24 confirms the admission policy in §5.3 option 1. Other mechanisms were not collectively approved |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H8.md` | Additional confirmation and scope of the user's choice of admission terms that remain stable for the agreed period | Source for confirmation of B24. The term-stability admission policy is retained. H9 advances recovery proposals |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H9.md` | Q29/Q12 failure tiers, complete recovery materials, current control records, restrictions on prior execution, controlled recovery and capacity, time and cost | The proposals are preserved in full. H10/B25 confirms the initial target in §5.3 option 1. Other mechanisms were not collectively approved |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H10.md` | Additional confirmation and scope of the user's choice of independent media and controlled recovery as the initial target | Source for confirmation of D06-004/B25. H11/H12 do not expand its scope |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H11.md` | Mapping of eight object groups, recovery starting points, enforcement points for each capability, material availability windows, worked capacity examples and counterexamples | Proposed mappings of objects and dependencies are retained. H12 further specifies recovery sessions and the contracts at enforcement points |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H12.md` | Item-by-item checks of current status, a minimal recovery session, eight operation types, concurrency, handoff, crashes and bounded closeout | D06 recovery-session proposal. D09 takes over mapping actual sources and points of acceptance |
| `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H13.md` | Ordinary inbox space, admission and retention of invitation evidence | Current D06 entry point. B32 confirms a shared pool with no per-inbox reservation. A dispute keeps the original evidence end point unless a separately authorized, funded extension has capacity. |
| `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H1.md` | Core's minimum responsibilities, ownership of state, management operations and itemized results, human interfaces and H12 reference backend mappings | The original proposals are retained. Adds P47—P49/Q30 without new confirmations. H2 further specifies external records and resumption |
| `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md` | Sources of facts and their coverage, in-domain commit and original operation receipts, barriers to late arrivals, negative evidence with limited scope, recovery after a source migration, and human takeover | Proposals on control sources and resumption are retained. H3 further details the actual commit of private state. The 18 paper scenarios do not constitute runtime acceptance testing |
| `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md` | Bounded private state in one database, entrusted receipt and adoption, actual publication, closure and query, limited cleanup, restoration of an older database and independent protection | Private-state proposal. D10/H1 incorporates the 20 paper scenarios in its verification design |
| [D09/H4](Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md) | Where an invitation decision takes effect, who may query it, and how to answer when evidence is incomplete or conflicts | Retained invitation proposal under B29–B32, pending validation. H5 is the current Core resource-design entry. |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H1.md` | Staged acceptance, 32 test specifications, measurements of the actual platform, resources and recovery, and options for initial scope | The original proposals are retained. H2/B26 updates the previously open status of option 1. No runtime trials had been performed |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H2.md` | Confirmation of the initial scope and sequence, twelve groups of G1 operation specifications, G2 platform data, trial startup and boundaries, and missing inputs | Source for confirmation of B26. Specifications including X01—X12 are retained. H3 further details P53's mechanism, which had not been run |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H3.md` | Five main G1 operation types, itemized states and receipts, cancellation and finite windows, and minimum G2-a data | The source of the minimal contract is retained. H4 updates the status of missing platform data. No runtime verification had been performed |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H4.md` | Platform data and preliminary mapping: the user's Ubuntu/Workstation details, official support boundaries and read-only information gathering | Historical additions retained. Screenshots and commands in H5 add details on exact configuration and actual capabilities |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H5.md` | Windows VBS/HVCI retention constraint, measurements on the target VM, VMware's nested virtualization blocker and comparison of alternative Habitat approaches | Source for historical platform constraints and alternatives. H6/B28 supersedes B27 for the current host. The original text is preserved |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H6.md` | Current host hypervisor boot policy, VBS/HVCI security implications and positive evidence for AMD-V and `/dev/kvm` | Historical additions retained. H7 adds user permissions, QEMU installation and KVM backend initialization results |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H7.md` | KVM user permissions and modules, QEMU 10.2.1 and an actual test of KVM backend initialization | Historical additions retained. H8 updates the evidence for guest startup and normal shutdown |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H8.md` | Execution of a separate guest kernel, visible CPU, memory and storage, and continued outer system availability after normal guest shutdown | Historical additions. H9 updates evidence for guest panic and outer system survival |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H9.md` | QEMU detects a guest panic and pauses the guest, QEMU exits with no matching process left, and the outer system remains available | Historical additions. H10 adds read-only cgroup v2/systemd checks |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H10.md` | cgroup v2, available and enabled controllers, systemd, and limits on the current SSH scope | Platform evidence through H10. The basis for resource management is confirmed. Dedicated Habitat limits and behavior under resource pressure remain unverified |
| [D10/H11](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H11.md) | Test conditions, expected query replies and pass criteria for a recorded acceptance whose reply is lost | Verification specification for the D09/H4 contract. See H12 for synthetic run evidence. |
| [D10/H12](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H12.md) | SSH run on reef with synthetic invitations and interruptions before and after decision commit | H12 records the initial commit-boundary runs and recovery with a supplied coverage flag. |
| [D10/H13](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H13.md) | Restoring a synthetic invitation from a snapshot taken before acceptance | H13 covers recovery with a checkpoint in the VM and a lost-receipt control. |
| [D10/H14](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H14.md) | Rolling back both in-VM files while a checkpoint resides on the Windows host | External checkpoint outage and recovery after a double rollback. |
| [D10/H15](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H15.md) | Disconnecting the external checkpoint during an acceptance | Records both commit-boundary cases, replacement attempts and write resumption. |
| [D10/H16](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H16.md) | Lost checkpoint confirmation reply and disconnect after the final reservation recheck | Records the original outcome, replacement replies and write resumption. |
| [D10/H17](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H17.md) | Killing the I1 writer on either side of its local acceptance commit | Records the recovery limits of the earlier service after writer termination. |
| [D10/H18](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H18.md) | Evidence of noncommit after a precommit writer kill | Records when the restarted service could release the pending reservation and allow replacement. |
| [D10/H19](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H19.md) | Restoring a precommit snapshot under its original external reservation | Records the H18 false release after guest rollback. |
| [D10/H20](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H20.md) | Binding a decision outside the VM to the original reservation | Repeats the rollback and genuine noncommit control. |
| [D10/H21](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H21.md) | Restart after a writer is killed immediately before or after the Windows decision | Tests recovery under the original reservation. |
| [D10/H22](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H22.md) | Killing the Windows witness before it can reply to reef | Tests recovery after the witness reopens its decision database. |
| [D10/H23](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H23.md) | Witness termination after the SQL decision update, on either side of transaction commit | Tests which decision survives restart under the original reservation. |
| [D10/H24](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H24.md) | Windows witness termination before and after rollback journal deletion | Historical additions retained. Tests recovery from captured main database pages with and without their rollback journal. |
| [D10/H26](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H26.md) | Witness termination after hot-journal playback, before database sync and after sync but before journal deletion | H26 experiment. Verifies noncommit, safe reservation release and resumed writing after a second restart. Uses a direct H24 basis; no H25 package was present. |
| [D10/H27](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H27.md) | Guest self-recovery classification after seven VM hard stops and two snapshot restores | H27 hard-stop stage. Recovery was invoked over SSH by the host; automatic boot recovery and host-power-loss durability remain unverified. See the [archive verification](Topic_Conclusions/D10_H27_Archive_Verification.md). |
| [D10/H28](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H28.md) | Executed D05/H4 fault cases for a K2 to K1 rescue and conditional private-state selection | All 12 histories passed on the bound Reef fixture. K2 exit, K1 launch, committed lineage and caller-visible results have separate evidence. |
| [D10/H29](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H29.md) | One ordinary invitation across two B Habitat opportunities | B chose to accept, recovered its original C1 receipt and resumed a private note comparison on the next boot. |
| [D10/H30](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H30.md) | B's private plan and single-use run opportunity on Reef | The stage records the disconnected launch, B's withdrawal of a second window, ordinary delivery and scheduler replay. |
| [D10/H31](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H31.md) | B reviews a retained model candidate in two normal Habitats | Records the private decision, resumed progress, task count and measured model egress. |
| [D10/H32](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H32.md) | B revises its private plan and arranges a return to review the deferred suggestion | Reef started B once at the chosen time after the driver exited and management SSH disconnected. B adopted the suggestion as one private observation task. |
| [D10/H33](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H33.md) | B carries out its pending observation in one fresh Habitat | B measured two synthetic fern fronds, saved one private result and recovered it by the original operation after the first save reply was withheld. |
| [D10/H38](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H38.md) | B reopens a completed private reading and rests | One normal Habitat recovered the original receipts and released at generation 4. Replaying the completed return window yielded no start. |
| [D10/H39](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H39.md) | B adopts the deferral rule but Visit 1 fails before the invitation | B published generation 5 with the authored rule. An operator-side inbox permission defect stopped the visit before any opportunity, invitation, deferral or recall. |
| [D10/H41](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md) | First-version stable-operation bar: must-carry lifecycle capabilities, closed automatic-stop catalog, indefinite seal, and the deferred items | Current D10 entry for that bar. Adds B48–B50. H40 remains the deferral-and-recall evidence package. The earlier read-only advisory Laya code gap on `main` was closed by [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`). |
| [D10/H40](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H40.md) | B defers an ordinary invitation under its saved rule and recalls it | Partial acceptance: core deferral and read-only recall are supported; guest-side reason verification, bootstrap enforcement and complete final evidence were missing. The full generation sequence was observed only on an isolated H38 copy. |
| [D10/H37](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H37.md) | B chooses whether to return to an indexed page | On B's single-use return after management SSH disconnected, B saved a source-bound private note. |
| [D10/H36](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H36.md) | A second activity through the same private entry | B publishes a private three-page index and reopens it alongside the fern result and rest decision. |
| [D10/H35](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H35.md) | B reopens its persistent private state | One new Habitat recovered B's completed result and existing rest decision. An isolated old working copy held writes across fresh processes. |
| [D10/H34](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H34.md) | B resumes a completed private task in a fresh Habitat | B read the H33 result twice and chose to rest. The stale H32 control returned unknown and held the write. |
| `Historical_Archive/REEF_Design_Guide_and_Cross_Conversation_Handoff_Original.md` | Original guide retained as received for traceability | Historical reference. It does not supersede current documents |

For a new topic, read `01_Shared_Baseline.md` and `02_Decision_Register.md` first. Then read the corresponding section of this guide and the findings packages identified in the register. A larger revision number or a later modification date does not establish that a proposal was approved.

## 2. Discussion and archiving responsibilities

M00 coordinates and consolidates the design. It is not an additional technical service. D01—D10 define the scope of the discussions, without implying ten services, models or virtual machines.

Use discussions to reason through the design and files to hand it over. The original discussion recorded approval to maintain a design archive. That historical approval does not authorize new deployment or publication tasks. Saving a proposal does not approve it, and approving a principle does not approve the entire implementation.

### Archiving at the end of a stage

1. Read the current versions of the relevant files and establish the scope and basis of this discussion.
2. Prepare a topic findings package. List the user's expressly confirmed decisions, proposals, open questions and conflicts separately.
3. Save the new version as `Topic_Conclusions/Dxx_Topic_Name_Hn.md`. Increment the H number within the topic and keep earlier findings packages. H1 created only the initial M00 package. Use the register and actual findings packages to establish subsequent progress. Do not present other topics as complete without records.
4. Update sources and statuses in the decision register. Merge a decision into the shared baseline only after explicit confirmation and a check that it is consistent with the current baseline. Refer conflicts between confirmed decisions to M00 for coordination rather than resolving them unilaterally.
5. Before updating the shared baseline or integrated design, save the version being replaced to `Historical_Archive/` with its original version number and retain the supersession record. When several conversations write to the same documents, reread the current file before writing to avoid overwriting findings from elsewhere.
6. Check the tool's actual save result, then inspect the directory or read the document back. Return the filename, version and repository-relative location. If a write fails, report the failure or partial success. An unsuccessful write does not complete archiving.

This is a working agreement carried out during interactions. A new conversation cannot claim to have read the files solely because the directory exists. If file access is unavailable, say so and work from the documents the user provides without guessing at their contents.

The repository, external artifact libraries and live systems are separate locations. These archiving conventions do not themselves authorize virtual machine modification, synchronization or publication; those operations require authorization for the relevant task.

## 3. Working terminology

| Term | Working meaning in this project |
| --- | --- |
| REEF | An ecosystem comprising a management layer, public services and multiple independent Agents. |
| Core | The infrastructure management layer responsible for resources, registration, environment lifecycles and security boundaries. It is not a super-Agent by default. |
| Agent | A digital individual with a persistent identity and private state that can choose its activities autonomously. |
| Habitat | An execution and working environment an Agent can use, modify, request or release. |
| Persistent individual state | State, such as identity associations, memories and intentions, that may outlast the stopping or release of an environment. The storage method remains open. |
| Cognitive backend | A model or other cognitive mechanism an Agent invokes, distinct from the individual's identity. |
| Registration information | Identifiers, ownership, locations, status and resource records needed for management. These should not include all private content by default. |
| Commons | The public collaboration space. It includes a voluntary capability directory, expiring open calls with private replies by default, and consensual public relationship listings. Public knowledge publishing remains open. |

These definitions may be revised. Coordinate changes through M00 so that the same term retains the same meaning across topics.

## 4. Topic map

The topic map and dated handoffs retain their stage-specific context. For later implementation evidence and unresolved scope, use the register's [current evidence section](02_Decision_Register.md#current-evidence-and-remaining-scope); an earlier statement that a test was pending is not the latest execution status.

### D01 | Individual identity, birth and lifecycle

**Main question:** What makes an Agent the same individual after a restart, model replacement or environment rebuild?

Scope: identity registration, how birth is initiated, initial state, origins and inheritance, creator powers, the difference between running instances and identity, copying and forking, dormancy, suspension, isolation, recovery, termination and the minimum termination record.

Questions to answer:

- What state still exists when there is no Habitat? How does existing differ from actively thinking?
- Can one identity have multiple execution instances? Who may represent it in external actions?
- When a new individual inherits data from an earlier one, how are its identity and the provenance of its memories identified?
- How do stopping execution, terminating identity and deleting private data relate to one another?

Out of scope: choosing a virtualization product, a disk layout or a specific model.

Deliverables: a definition of an individual, rules for identity continuity, conceptual state transitions, birth and termination rules, and requirements for D02/D04/D06/D08.

The current entry for birth requests is [D01/H7](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H7.md). It defines first-version request fields, the privacy split and visibility, local durable Core storage and retention, five request states with a global birth queue and two-step human approval, the 24-hour ready-wait before Core sends a reminder and the clock-stop reply rule, deterministic Core fallback when Laya is unavailable, append-only non-private stage logging, and alignment with the first-version bar (B56–B60). The current entry for named-human unavailability is [D01/H6](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H6.md). The first version has no successor. Creation and termination wait until the named human returns. Core sends a reminder from a dedicated mailbox to that human only. Seven days after that send, an uncommitted queued birth and a termination that has finished Stage A but not Stage B are withdrawn unless he replies. A withdrawn Stage A leaves the member suspended. That suspension is not termination. [D01/H5](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md) remains the source for the birth commit, the end of creator rights, the termination procedure, the minimal record, the default seal, emergency stop, per-member serialization, the ban on member copies and forks, and continuation after total state loss. [D01/H4](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H4.md) remains the source for who may create and who may terminate. [D10/H41](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md) closes the automatic-stop catalog and decides that sealed data stays until a human deletes it. Off-host proof is deferred from the first-version bar. D10/H41 does not defer succession for the named human.

### D02 | Cognition, memory and the lightweight self-model

**Main question:** How can a replaceable model use private history to make decisions without tying the individual's state to a particular backend?

Scope: adapting cognitive backends, building context, the provenance and ownership of memories, distinguishing facts from summaries, objective observations and subjective understanding in the self-model, model replacement, and data disclosure when using external models.

Questions to answer:

- Which state must persist, and which can be reconstructed?
- How can the self-model and memory avoid storing the same material twice?
- What information may be sent to an external model service?
- How should model changes be evaluated and recovery handled without promising identical behavior?

Out of scope: assigning permanent goals on an Agent's behalf or making all memories part of a centralized public knowledge base.

Deliverables: information categories, rules for reading, writing and sharing, context sources, requirements for switching models, and storage and permission requirements for D06/D08.

The current entry point is `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md`. B18 confirms limited permission for the first use of external cognition, subsequent autonomous settings within existing rights and the option to wait when prerequisites are lacking. The grantor, data scope and mechanism remain open. H2 and H1 retain the detailed and original proposals in full. D08/H1 proposes startup authority, private data and actual egress mechanisms. H2 confirms the initial privacy goal and scope of trust in administrators. H3 refines Q24's proposed source of authority, limited delegations, minimum materials and handoff. H4/B20 confirms only the initial source of governance authority and limited duties. Actual startup data, parties and mechanisms remain open. D06 continues work on retention, budgets, persistence and recovery guarantees.

### D03 | Autonomy, interests, intentions and activity rhythms

**Main question:** How does an Agent choose whether to act when it has no external task or compulsory intrinsic motivation?

Scope: event triggers, self-initiated wake-up requests, interest formation, intentions and commitments, rest, refusal, help-seeking, changing goals and allocation of opportunities for activity.

Questions to answer:

- Which events only present an opportunity, and which are infrastructure notices that must be processed?
- How can inactivity be distinguished from failure?
- How does authority to initiate action differ from permission to use the resources it actually needs?
- How can autonomous choices be observed without turning evaluation scores into compulsory goals?

Out of scope: prescribing personalities for all Agents, forcing continuous work or requiring everyone to maximize the same reward function.

Deliverables: an activity cycle, triggering events, rest rules, the distinction between intentions and commitments, and minimum information needs.

The current entry point is `Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H1.md`. The user explicitly confirmed D03-001—D03-023. B29 consolidates those principles. Autonomy over interests, goals and activities is settled. D07/H1 incorporates ten collaboration rules in B30. See P57/Q32 for remaining collaboration questions. D04/D06/D09 take up wake-up and queue implementation. D06's fair scheduling parameters and D10 runtime verification are outstanding. Consult §4—§5 in both packages when continuing.

### D04 | Habitats, execution locations and operating system boundaries

**Main question:** Where does an Agent run, and how can it have a separate environment and a modifiable kernel while remaining isolated from Core and other individuals?

Scope: the relationship between the management and execution layers, execution location, primary and temporary environments, operating system choice, environment registration, the location of the cognitive runtime, environment reconstruction and the state without a Habitat.

Questions to answer:

- Does Core managing a Habitat mean that Core hosts it? Examine the two responsibilities separately.
- Core already runs in a VMware virtual machine. Where would the other environments run? What host permissions and hardware capabilities does each option require?
- When an Agent modifies its own kernel, who maintains its identity service, memory connection and recovery control?
- How can an Agent without a persistent Habitat wake up, and where does it obtain execution resources?
- Can one individual use several environments concurrently? How are identity and concurrent activities coordinated?

Out of scope: declaring containers or VMs selected in advance, or interpreting an independent space as permanent occupancy of an entire VM.

Deliverables: logical deployment boundaries, the environment lifecycle, the relationship between environment and identity, isolation conditions requiring validation, and requirements for D06/D08/D09.

### D05 | Self-modification, experimentation and evolution

**Main question:** How can an individual modify its cognitive programs, memory structure, runtime components or even its kernel while handling failure, state transitions and identity continuity?

Scope: what may be modified, experimental candidate versions, state migration, testing, activating new versions, recovery options, self-authorization and effects on others.

Questions to answer:

- Which parts may the individual change, and which are external protocols or security boundaries?
- Is a trial copy purely an experiment, or can it become a new independent individual?
- Should restoring older code and rolling back private memories be separate operations?
- Which modifications require reserving recovery space? May an Agent choose to assume the risk of irreversible loss?

Out of scope: defining automatic snapshots, compulsory rollback or central approval as confirmed rules in advance.

Deliverables: a conceptual process for a modification transaction, failure modes, authorization boundaries and requirements for D01/D02/D04/D06/D08.

Read H4 for the evidence D10 would need to test rescue of a failed kernel and a switch of private-state version. H3 records the two decisions under test, H2 covers the Agent's acceptance of specified personal loss and H1 describes the general modification transaction. [D05/H4](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H4.md) · [D05/H3](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H3.md) · [D05/H2](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H2.md) · [D05/H1](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H1.md)

### D06 | Resources, storage, costs and recovery

**Main question:** How can multiple individuals be sustained within 200GB of disk and finite computing resources without allowing environments, snapshots or memories to exhaust them as they grow?

Scope: quotas, requests and releases, distinctions among system data, private state, environments, cache and backups, spending budgets, storage shortages, log growth, backup and recovery, and resource contention.

Questions to answer:

- How are resource requests accepted, deferred or refused?
- Which resources does dormancy release, and what does it retain?
- Which data can be reconstructed, and which data may only be deleted at the owner's discretion?
- Where are backups stored, what is the recovery objective, and which failures can be tolerated?
- How are compute, model-call and disk budgets accounted for separately?

Out of scope: promising how many Agents can be accommodated before measuring system overhead, free space, memory and actual workloads.

Deliverables: resource categories, budgeting methods, retention and reclamation rules, a process for handling insufficient capacity, recovery targets and a list of measurements to obtain.

Start with [D06/H13](Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H13.md) for ordinary inboxes and invitation records. B32 places ordinary inboxes in a shared pool. Enabling an inbox sets aside no space for its first invitation. A dispute leaves the agreed evidence end point in effect. A longer hold requires separate authority, funding and capacity. For recovery sessions, read [D06/H12](Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H12.md).

H10 records confirmation of B25. H2/B22, H6/B23, H8/B24 and H10/B25 retain their scope. H12 extends H11's mapping of objects, dependencies, entry points, resources and time limits into item-by-item checks of current conditions, bounded recovery sessions and the K1—K8 conceptual contracts. Session coordination, capability prerequisites, operation progress and actual effects are distinct. Preflight does not freeze permissions, acceptance does not automatically make an operation irrevocable, and retrying with its original ID may produce its first actual effect. For concurrency, handoff or crashes, check the original operation with the actual point of acceptance. Closing a session does not stop prior execution, clear outstanding remote obligations or grant new offline permissions. Q29 is partially resolved in principle only to the extent of B25. The actual mechanisms for Q12/Q17 remain open. D09/H1 takes up services, state, operations, human interfaces and reference mappings. H2 refines control sources and coverage, in-domain commit and bounded resumption. H3 proposes keeping bounded private content, the current head, local restrictions and the original receipt in an entrusted transaction domain and reporting local commit separately from independent protection. Actual sources, accounts, acceptance points, effects across sources and failure guarantees still require binding. D10/H1 supplies limited verification specifications. D04 must supply actual environment constraints, and runtime verification is pending. Specific locations, lists of objects and failures, values and actual operations remain open. The complete H1—H11 texts are retained.

### D07 | Communication, collaboration, relationships and public spaces

**Main question:** How can independent individuals communicate and collaborate without treating every message as a mandatory task?

Scope: direct communication, public posting, capability discovery, invitations, acceptance and refusal, commitments, withdrawal, authorized sharing, relationship records and public services.

Questions to answer:

- How do messages, requests, commitments and resource authorizations differ?
- Who can contact whom? How are messages delivered during dormancy, and how are duplicates handled?
- How does sharing data differ from direct access to private memories?
- How is work handed over if collaboration ends or the other party is unavailable?

Out of scope: assigning absolute authority to a master Agent by default or requiring all individuals to join one organization.

Deliverables: interaction types, collaboration states, public and private boundaries, and requirements for identity and permission systems.

The current entry point is [D07_Communication_and_Collaboration_H3.md](Topic_Conclusions/D07_Communication_and_Collaboration_H3.md). It builds on H1 and H2. B30 and B31 identify the confirmed decisions. P05, P57 and Q32 retain open implementation and verification questions.

### D08 | Security, permissions, privacy and governance

**Main question:** Given autonomous action and kernel modification, who enforces each boundary, and how can interventions stay within a limited administrative mandate?

Scope: trust boundaries, authentication and authorization, isolation requirements, network access, keys, external models, auditing, abuse handling, authority to suspend, isolate or terminate, and amendments to governance rules.

Questions to answer:

- Against whom is data “private”: other Agents, Core services, host administrators, model providers or all of them?
- What mechanisms, assumptions and administrative permissions does each confidentiality or isolation commitment depend on?
- Where is the boundary between self-modification and authority over the underlying infrastructure?
- Which emergency interventions may proceed immediately, and which require an explanation, review or appeal?
- How can resource managers observe what they need without gaining default access to all memories?

Out of scope: claiming technical confidentiality against all administrators solely on the strength of design principles.

Deliverables: a threat model, permission matrix, trust assumptions, intervention rules and security requirements that the other topics must address.

The current entry point for confirmed decisions is `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H6.md`. B21 confirms limited containment under existing authority, forensic collection under existing applicable data permissions and the stated incident procedure principles for the initial phase. P34/P35 are partially confirmed only to that extent. Q26 is partially resolved in principle. H5's full set of fields, six types of time limit, parties, independence, overdue cases, notice and appeal, and enforcement mechanisms remain proposals. No initial exception for compulsory collection of private content has been established or enabled. Any future change requires a separate express decision. H4/B20 and H2/B19 retain their scope. The partial resolutions of Q24 and Q20/Q21 do not expand. Q11/Q25 and other questions remain open. Q13 and Q15 are decided by D01/H5. D06/H1 contributed proposals on resources, minimum persistent state and recovery. H2/B22 and H6/B23 retain their scope. H7 proposes specific arrangements. H8/B24 confirms the admission principle for terms stable for the agreed period. Notice and correction, admission fields, numeric values, data handling and mechanisms for current evidence remain open without expanding B20/B21. D06/H9 adds proposals for separation of authority over materials, complete coverage of effective changes, controlled recovery and actual enforcement points. If revocation has already taken effect at its source, a delay in recording it does not invalidate it. P37/Q12 still need implementation and validation. D06/H10/B25 confirms the controlled recovery goal and separate checks of prerequisites, without approving P37's specific external record and commit coverage or Q12's actual blocking mechanism. D06/H11 adds proposals separating static authentication material from current authority, covering all valid change channels, specifying windows for materials and permissions, and identifying actual enforcement points per capability. Existing valid revocations, B19/B20/B21 and the trust boundary for the most privileged parties remain unchanged. D06/H12 adds per-source coverage, itemized checks, current eligibility to coordinate and handoff. A TTL, a new signature or silence after a notice does not freeze permissions. Failure to record a revocation does not undo it. Metadata and verification still have permission and time limits.

### D09 | Core service boundaries, management interfaces and human participation

**Main question:** What is the minimum Core must manage, what capabilities should it provide to Agents and humans, and what must it leave to each individual?

Scope: Agent, environment and resource registration, lifecycle management, execution control, health status, management permissions, human observation and invitations, management interfaces and degraded operation after failure.

Questions to answer:

- Which metadata does Core register? Who maintains it, and which records are the sole authoritative sources?
- How can humans create individuals, invite collaboration and inspect resources without directly manipulating private goals?
- When Core is unavailable, which functions continue and which stop?
- How are identity existence, runtime health and task progress presented separately?
- How can Core connect to the execution layer that hosts environments while keeping management responsibility distinct from deployment location?

Out of scope: assigning every function to Core before the other topics define their boundaries.

Deliverables: Core's minimum responsibilities, a list of external capabilities, management views, metadata boundaries and the meaning of failures.

The current entry for Laya's authority is [D09/H6](Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md). [D09/H5](Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H5.md) remains the allocation proposal and keeps the deterministic fallback. [D10/H41](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md) originally recorded the read-only advisory code on `main` as blocking the first-version stable-operation bar; [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`, merged 2026-12-07) added Laya's execution path on `main` and closed that blocker. The invitation entry remains [D09/H4](Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md). H4 proposes a scoped decision record for each invitation, read-only queries by authorized parties, and evidence requirements for each answer. Read D07/H3 for the collaboration rules and D06/H13 for evidence custody.

Earlier D09 packages cover other service boundaries. H1 retains the work on responsibilities, state, management and human interfaces. H2 retains control sources and coverage and bounded resumption procedures. H3 prioritizes a proposal to keep the BLOBs, manifest, current head, local restrictions and receipts of a bounded private state bundle in one database. That database belongs to an entrusted private service, separate from ordinary Core. Each actual publication checks eligibility, expected head and sealed content in a new write transaction. An old connection retains no permanent write privilege. Report cancellation, query, bounded cleanup, normal crash recovery, restoration of an older database, local commit and independent protection separately. All required small attachments must be present and ready in the same database. The proposal does not cover large files, all memories or external effects. No product, account or expenditure was selected, and there are no new confirmations in that H3 package. D01/H5 partially resolves lifecycle concurrency. Off-host proof is deferred from the first-version bar by D10/H41. D10/H1 takes up limited verification and initial scope. Consult the file header and register for current global identifiers. H3's 20 paper scenarios do not establish runtime acceptance.

### D10 | Validation, feasibility and initial scope

**Main question:** How can the preceding design be checked for consistency, and which capabilities belong in the first prototype or should remain options for later expansion?

Scope: scenario validation, plans for resource measurement, comparison of alternatives, costs, risks, irreversible operations and the minimum prototype boundary.

Questions to answer:

- Which proposed architectures can the current hardware and virtualization setup support?
- Within the 200GB budget, how can expected growth for each type of state be measured?
- How can private memory, identity continuity, the right to refuse, dormancy and recovery be verified?
- Which boundary failures would affect other Agents or the host system?
- Which unknowns affect the architecture enough to require experiments before a decision?

Out of scope: making unmeasured capacity or performance promises to make a plan look attractive.

Deliverables: a scenario matrix, acceptance criteria, known limitations, hypotheses to test and draft prototype scope.

The current entry for the first-version stable-operation bar is [D10/H41](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md). Its must table is the in-force lifecycle: human-submitted birth, named-human termination with a default seal, the three stop paths, per-member serialization, continuation after total state loss, and Laya's in-force role. Its defer table leaves out social, payment, and self-modification work, the three paused operational gaps, off-host proof, host-loss recovery, broader autonomy, and concrete resource-measurement thresholds. The earlier read-only advisory Laya gap on `main` was closed by [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`), so that gap no longer blocks the claim. [D10/H40](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H40.md) remains the deferral-and-recall evidence package and is not that bar.

[D10/H11](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H11.md) gives the verification specification. [D10/H12](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H12.md) records the lost-reply run. [D10/H13](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H13.md) covers recovery with a checkpoint in the VM. [D10/H14](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H14.md) covers the checkpoint on the Windows host. [D10/H15](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H15.md) covers a disconnect with a pending reservation. [D10/H16](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H16.md) covers a lost checkpoint confirmation reply and a disconnect after the final reservation recheck. [D10/H17](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H17.md) covers writer termination immediately before and after the local acceptance commit. [D10/H18](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H18.md) tests whether durable evidence can resolve a precommit kill. [D10/H19](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H19.md) tests whether that evidence survives rollback under the same reservation. [D10/H20](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H20.md) repeats both histories with a Windows decision record. [D10/H21](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H21.md) kills the writer on either side of that decision, before the guest acceptance commits. [D10/H22](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H22.md) tests witness death before a decision write and after the decision is durable but before its reply. [D10/H23](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H23.md) tests a decision update visible inside the open SQLite transaction and a committed update awaiting its reply. [D10/H24](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H24.md) tests restart after the new decision reaches the main database file, on either side of journal deletion. [D10/H26](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H26.md) kills the recovery witness after the last original-page write before database sync and after sync but before journal deletion, then verifies noncommit and replacement after another restart. H11 specifies what each caller may learn after an acceptance reply is lost and how to check that querying causes no new invitation effects.

[D10/H10](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H10.md) records platform evidence through its cgroup v2 checks. H2 §2 remains the source of confirmation for B26. H3 retains the minimal contract for operations, results and states. H5 records that VMware could not expose nested AMD-V while VBS/HVCI was running. H6 records positive evidence for `svm`, AMD-V and `/dev/kvm` after B28. H7 confirms `reef-admin` device read/write access, KVM modules and QEMU KVM backend initialization. H8 demonstrates separate guest kernel execution, visible resources and continued availability of the outer system after normal shutdown. H9 additionally confirms that QEMU detected a guest panic and paused the guest, QEMU exited and the outer system remained available. H10 confirms cgroup v2 and enabled root-level cpu/memory/pids controllers. It found no explicit CPU/RAM/PID limit on the current SSH scope, and I/O accounting is off by default. A dedicated Habitat scope, I/O enablement, hard resource limits, complete cleanup of KVM FDs and temporary resources, guest-external control and escape testing, and G3 recovery remain outstanding as platform work. D10/H41 does not make completing that recovery, or a concrete measurement threshold, a prerequisite for the first-version stable-operation bar.

## 5. Suggested discussion order

This sequence allows parallel work and does not require opening ten conversations immediately.

**First round — establish boundaries:** start with D04 (execution environment) and D01 (identity). D08 supplies minimum security requirements in parallel, and D06 supplies resource constraints.

**Second round — design how individuals act:** D02 (cognition and memory), D03 (autonomy), D05 (self-modification) and D07 (collaboration). Use the first round's conclusions and retain its boundaries.

**Third round — integrate and verify:** D09 consolidates Core's necessary responsibilities, D10 checks feasibility and end-to-end scenarios, and M00 resolves conflicts before updating the shared baseline.

D06 and D08 impose constraints throughout and should be involved from the start. D09 can collect requirements early while keeping its service interfaces open.

Read [D06/H13](Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H13.md) alongside [D07/H3](Topic_Conclusions/D07_Communication_and_Collaboration_H3.md). D06 records the shared-pool and dispute-retention decisions and proposes how to account for a queued invitation and its evidence. Read [D09/H4](Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md) for the proposed delivery and decision points, query permissions and replies when the record is incomplete. D04/D08/D09 still need to bind the proposed roles and permissions to actual endpoints. [D10/H11](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H11.md) gives the test conditions and expected replies for one accepted invitation whose reply was lost. See [D10/H12](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H12.md) for the commit-boundary cases on reef and [D10/H13](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H13.md) for the first stale-snapshot recovery run. [D10/H14](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H14.md) tests a checkpoint outside the VM. [D10/H15](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H15.md) examines a reservation left pending when the connection drops. [D10/H16](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H16.md) records what happened when the final recheck had already succeeded and when Windows had already confirmed C1. [D10/H17](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H17.md) records the restart queries and commitment counts after the original writer was killed. [D10/H18](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H18.md) tests release of the pending reservation and replacement with and without evidence of noncommit. [D10/H19](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H19.md) compares the results of recovery and replacement after restoring a snapshot from the same reservation. [D10/H20](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H20.md) tests restoration of C1 and release of a proven noncommit. [D10/H21](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H21.md) tests completion of a decided acceptance and release of an undecided reservation after writer termination. [D10/H22](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H22.md) follows the same reservation across a Windows witness restart. [D10/H23](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H23.md) records separate SQLite views of the updated decision and recovery after termination on either side of commit. [D10/H24](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H24.md) includes the captured page images and verifies which decision SQLite reopens at each journal boundary. [D10/H26](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H26.md) verifies that a second restart after interrupted journal playback establishes noncommit whether termination precedes database sync or follows sync while the journal remains, releases the original reservation and permits one replacement; its local basis is H24 because no H25 package was present. D05/H1 supplies the proposed experiment contract for G4. D05/H2 confirms who may accept a specified loss under B33. H3 adds the two scoped rescue decisions. H4 specifies how D10 could test them, including cases where the outcome remains unknown. [D05/H1](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H1.md) · [D05/H2](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H2.md) · [D05/H3](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H3.md) · [D05/H4](Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H4.md)

## 6. Template for starting a new topic

```text
This is the REEF design discussion for D__ | [topic name]. The project remains in the design stage.
First read the following in REEF_Design_Documents/ from the repository root (the paths below are relative to that directory):
- The scope for this topic in 00_Design_Guide.md.
- 01_Shared_Baseline.md.
- 02_Decision_Register.md.
- Findings packages cited in the register that are relevant to this topic.
State which versions you actually read. List anything you could not read as a missing dependency and leave it open.

Priority question for this discussion: [enter question]
Distinguish confirmed decisions, proposals, open questions and rejected options during the discussion.
Do not change another topic's findings unilaterally or proceed to code implementation by default.
Verify sources for external technical capabilities, costs and constraints. Distinguish documented facts from the project's own choices.
At the end of the stage, use the common template for the findings package, save it according to this directory's conventions and return its location.
```

## 7. Common findings package template

```text
REEF Topic Findings Package

Topic: D__ | Name
Handoff version: H1 (increment when revising the same topic. This identifies the handoff content and does not indicate an architecture freeze.)
Basis: shared baseline version/date and the other topic findings packages cited
Status: under discussion / awaiting user confirmation / some findings confirmed

1. Questions Addressed in This Round
[Cover only the current scope without reproducing the entire conversation.]

2. Decisions Explicitly Confirmed by the User
- D__-001: State the decision.
  Basis for confirmation: the user's explicit choice or a short account of what they said.
[If there are none, explicitly state “No new decisions were confirmed in this discussion.”]

3. Design Options and Trade-offs
[Describe the proposals, reasons, costs and conditions of applicability. Keep these separate from item 2.]

4. External relationships and boundaries
- What information or capabilities are needed, and from whom:
- What information or capabilities are provided, and to whom:
- Who owns the relevant state, and who has authority to change it:
- What happens on refusal, failure or resource shortage:
[Start with a conceptual contract. No API code is required here.]

5. Open questions, assumptions and dependencies
[Identify the topic, user decision or experiment needed to resolve each item.]

6. Conflicts with the existing design
[Identify both sides of a conflict, why they cannot both hold and possible resolutions. If none have been found, state “None identified so far.”]

7. Rejected options and reasons
[If there are none, state “None” to prevent an option from being reintroduced later without justification.]

8. Matters for overall design coordination
[Identify recommended updates to baselines, terms or topics, and whether user confirmation is required.]
```

Additional handoff fields: the actual save path, save result and the shared documents modified, with their versions. List any file that was not successfully updated and report the archive operation as incomplete.

## 8. Current questions requiring coordination across topics

The current status of all open questions is recorded in `02_Decision_Register.md`. The initial register retains Q01—Q08 and adds Q09 (ambiguity over the choice of environment) and Q10 (creation relationships and authority). Separate, independently maintained status tables will no longer be kept in multiple files.

## 9. How to consolidate the design

Do more than assemble the ten topic documents. Check the following end-to-end scenarios at each consolidation:

1. A new Agent is born, learns the essentials of its environment, and then chooses to rest without taking on a task.
2. An Agent receives an invitation to collaborate and chooses whether to accept. Dormancy and resource shortages must not be mistaken for compliance or breach of commitment.
3. An Agent creates a temporary Habitat, completes its work, saves selected results, and releases the environment. Its identity and essential private state are retained.
4. An Agent has no Habitat, then receives an event and decides whether to resume activity.
5. An Agent changes models. Its identity continues, although its capabilities and behavior may change.
6. A change to an Agent's kernel or programs fails. Recovery proceeds under authorization, with code restoration and memory rollback handled separately.
7. As disk space runs low, the system refuses new allocations or reclaims material it is allowed to clean up. It must not silently delete private memories.
8. An Agent poses a security risk. The infrastructure restricts or isolates it without expanding access to the private data of other individuals.
9. Core recovers from failure. Registration, resource state, and execution instances can be reconciled so that two instances cannot act simultaneously under the same identity.
10. An Agent requests termination. Ending execution, identity records, private data, and backups are each handled under their own rules.

Trace each scenario from initiator → authorizer → data and execution locations → resources consumed → state changes → failure path → recovery or exit.

The final integrated design should include at least the following:

- Confirmed principles and terminology.
- System boundaries and responsibilities.
- Relationships among individuals, environments, and resources.
- Information ownership and authorization boundaries.
- Lifecycles and key interactions.
- Resource and recovery rules.
- Technical proposals, assumptions to validate, and known limitations.
- Unresolved questions and the scope of subsequent research.

## 10. Suggested first topic

The initial recommendation was to begin with **D04 | Habitats, execution locations and operating system boundaries**; the first set of proposals has now been compiled. See the handoff below.

Start with a narrowly defined question:

> Given the existing reef-core-01 and the 200GB disk budget, what logical boundaries and execution locations should apply to Core, the Agent cognitive runtime, and the Habitat with a modifiable kernel?

This step establishes the proposed structure, permission prerequisites, and conditions to verify. It neither selects a virtualization product nor calls for creating more VMs now.

### D04 handoff: phase 1 (2026-11-12, H1 historical record)

`Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H1.md` has been included with the status “A candidate design exists. Key trade-offs await confirmation.” This phase included reading the H1 baseline and relevant archives and checking official technical documentation on container kernels, nested VMware virtualization, Firecracker, and QEMU. No user device was accessed and no runtime test was completed.

This package proposes a separation between management and hosting, environment capability descriptions, three deployment approaches, placement of the cognitive runtime, waking after there are no active environments, authority to act across multiple environments, recovery from kernel experiments, and environment release. The user confirmed no new technical decisions. The package has not been approved as a whole.

The above describes the H1 handoff. H2 subsequently established the outer hosting location. For further D04 work, use the H2 entry below and the current register. Peer VMs are no longer the preferred direction.

### D04 handoff: phase 2 (2026-11-12, current H2)

The user explicitly said, “They stay in one virtual machine.” This was archived as D04-001/B16: Core and Agent execution environments share one outer VM. Develop the current design around the existing `reef-core-01`. The VM name and future migration arrangements remain open. H1's T1 peer Agent VM and T2 peer execution node are no longer current deployment directions.

This round confirms only the outer boundary. The choice of containers, nested VMs/microVMs, or a combination inside the outer VM remains open, as do operating systems, backends, resources, and recovery rules. The B07 requirements for autonomous kernel modification and isolation remain in force. Next, investigate how separate kernels can run within a single outer VM and test feasibility. Ordinary containers are not equivalent substitutes. Read `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md`, then consult H1 within H2's stated scope of supersession.

### D01 handoff: phase 1 (2026-11-12, H1 historical record)

The file `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H1.md` has been added to the collection. This phase included reading guide H3, shared baseline H2, register H3, integrated design H2, M00/H1, and D04/H1/H2 in full. It produced proposals on identity continuity, birth commits, relationships with creators, inheritance and forks, authority to represent an identity across multiple instances, multiple lifecycle dimensions, recovery, termination, and minimum registration.

There are no new technical or governance decisions to confirm. The Shared Baseline remains at H2; navigation and register updates to H4, while the Integrated Design is updated to H3. The original versions of the three documents that have been replaced have been included in the historical archive list for this stage. The save operation is successful, subject to actual operation and verification.

D01 recommends separating identity from execution, memory, and permissions, and formal birth from first cognition. Initially, one current representative would be supplemented by scoped delegations. An independently developing branch would receive a new identity. Identity termination, stopping execution, revoking permissions, and deleting data would each be authorized and reported separately. All of these are proposals. Their inclusion here does not constitute approval.

New cross-topic concern: rolling back the entire outer VM can roll back both termination records and permissions. A generation counter inside that VM alone cannot ensure that an old identity cannot act again. D06/D08/D09 must specify trustworthy recovery evidence and actual enforcement points. D01 neither changed B16 nor selected an additional Core VM.

Before continuing D01, read this package and the current register. Prioritize identity continuity, creator powers, authority to represent forks, and whether identity termination is final. Q13–Q16 respectively record questions on the birth commit point, finality and recovery, total loss of private state, and retention of a minimal termination record. D02 will next specify the minimum private state, with D06/D08 participating throughout. There are currently no real-system test results or deployable implementation.

### D01 handoff: phase 2 (2026-11-12, H2 historical record)

The user replied “Continue.” This round advanced the design and archived it. The reply did not approve H1 as a whole. Guide H4, baseline H2, register H4, integrated design H3, and D01/H1 were reread. `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H2.md` was added. H1 remains the full account of the original proposals.

The list of candidates for this round is narrowing down: Identity continuity verification does not rely on similarities in personality or goals as a criterion; the permissions required for creation will be finalized upon completion of the official transition process; initial rules are separated from optional invitations; if A ends, B that has already been created will not automatically end; critical operations are based on verifiable submission facts and current judgment criteria. A fork involves permission to use source materials, birth of the target, and reserved funds. Checking the source permission once cannot establish that a commit is safe.

Newly added P20/Q17: Six execution tracks are based on theoretical calculations, with no actual system tests conducted. The register has been updated to H5, and the Integrated Design has been changed to H4. Three original documents remain as historical records; the Shared Baseline remains at H2, with B01—B16 remaining unchanged.

H2 recommended prioritizing Q14 as the preferred option, and suggested using it as the final choice. This status has been updated by H3. H2’s other proposals continue to be considered as potential candidates for future discussions. For more information on the current options, please refer to H3’s details below.

### D01 handoff: phase 3 (2026-11-12, current H3)

The user answered option 1 of Q14 with "1", confirming that D01-001/B17: identity termination is final. The original identity cannot be restored or reactivated after the formal termination has been legally completed. When it is necessary to continue activities in the future, use recoverable states such as hibernation, pausing, or stopping an instance. Any subsequent authorization for this purpose must be explicitly approved and the instance should be treated as a new identity.

This round involves re-reading the navigation data for H5, the Shared Baseline for H2, the register for H5, the Integrated Design for H4, as well as D01/H2. New file added: `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H3.md`. The original files for H1/H2 remain unchanged, while H3 represents the pending state of the final questions. Q14 has been resolved according to the principle. Part of P18 has been confirmed. R05 records the final identity status, and the recovery route allows exiting the current direction. Other candidates are not automatically approved.

The Shared Baseline is updated to H3, the navigation and register updates are to H6, and the Integrated Design is updated to H5. All four documents have been replaced and are now included in the historical archive. The right to stop the operation of infrastructure has not been extended to the finality of identity termination or the right to delete data; the conditions for establishing the finality, withdrawing before the finality, genuine execution, backup, and minimal recording will still be handled by Q08/Q12/Q16/Q17. Currently, there are no new implementation details or test results available.

When continuing with D01, first read H3, then review H2/H1 within its range. Proceed with the confirmation of final principles, as well as the restoration and implementation of mechanisms. Do not repeat the process of listing both routes for Q14 as candidates again.

### D02 handoff: phase 1 (2026-11-12, H1 historical record)

The file `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H1.md` has been added to the collection. This round of navigation readings include H6, Shared Baseline H3, register H6, Integrated Design H5, M00/H1, D01/H1/H2/H3, and D04/H1/H2. It has been verified that the relevant model data is controlled, embedded/rearranged, and the input trust is official. No implementation or device tests have been conducted.

Eight candidate items formed: the lowest persistent state and nullable content; sources and derived relationships; objective views, subjective descriptions, and memory references; first cognition, awakening, and fault recovery contexts; item-based model switching; disclosure permissions covering the entire processing chain; limited first cognition permissions; item-based persistence submission, recovery, and recycling. Memory does not equal current authorization. The self-model does not replicate the entire history. When starting for the first time, no false consent is provided. Old backups are not used to bypass confirmed outcomes.

No new users have confirmed the decision, nor have any users rejected it. The Shared Baseline remains unchanged at H3, B01—B17, and R01—R05; the registers have added P21—P28, Q18—Q23. Issues related to D01's Q13/Q15 and D04's Q11 remain unresolved. There are no independent conclusion packages for D06/D08. Section 4 of this package provides clear guidelines for input requirements, guarantees to be returned, and what to do in case of missing values.

Navigation and register updates for H7, Integrated Design updates for H6. The original versions of the three old shared files are retained as historical records. D01/D04/M00 should remain unchanged; actual storage should be based on the results of this round of tools and directory verification.

The next step suggests first converging the state of D02 with the self-model framework, and then discussing the first use of an external model for cognition with D08. Additionally, discussions should be held with D06 regarding minimum retention requirements, submission guarantees, and the disposition of derived objects. Users generally do not automatically approve these candidates, nor do they automatically proceed to the code implementation phase.

### D02 handoff: phase 2 (2026-11-12, H2 historical record)

The user replied “Continue.” This round advanced the design and archive. It approved neither H1 nor the recommended approach. Guide H7, shared baseline H3, register H7, integrated design H6, and D02/H1 were reread. The relevant topic directories were checked and were unchanged. `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H2.md` was added. The original H1 text was retained.

The candidates for this round clearly identify five types of logical persistent records, along with their respective sources. Interests/preferences are related to the current self-statement; goals/intentions are related to the current transaction. The self-view simply combines these references together. The model’s outputs, the agents’ adoption strategies, persistent submissions, and any resulting external effects are all processed separately. Late responses cannot directly override the most recent choices made.

The first cognition distinguishes between five criteria: eligibility, access/use, disclosure to the designated recipient, resources, and execution/reception/writing. Limited startup permission does not create an independent personality, nor does it expand the rights of the creator or agent regarding third-party materials. The revocation, sending, and response to usage and adoption are verified separately. When handling dormant transitions, it is necessary to specify the boundaries within which certain actions or operations are still allowed. Unknown external results cannot be concealed.

Following the patterns used in P21–P28 and Q18–Q23, Q17 is added as an additional concurrency point. There are no new B/P/Q/R numbers assigned to this point. The Shared Baseline remains at H3, B01—B17, and R01—R05. The mechanisms related to Q13/Q15/Q11 and D06/D08 remain unresolved. The eight trajectories are theoretical calculations based on paper analyses. They have not been tested in terms of performance, failures, or capacity.

Navigation and register H7 → H8, Integrated Design H6 → H7. Three copies have been replaced to preserve the original history. Subsequent discussions should focus on H2 §3.6: limited initial authorization, autonomous setup within existing rights, and waiting until conditions are met before proceeding. Even if this principle is explicitly selected, it does not automatically approve any specific authorization subjects, fields, quotas, revocation mechanisms, or the entire H2 process.

### D02 handoff: phase 3 (2026-11-12, current H3)

The user explicitly replied “1” to option 1 in the previous round, confirming D02-001/B18. First use of external cognition requires limited startup permission from a party with the corresponding authority. An Agent may then choose disclosures within its existing rights and effective permissions, including scoped standing permission. If necessary permissions or resources are missing, it may wait or use another authorized route whose conditions are met.

This round rereads the navigation H8, shared Baseline H3, register H8, Integrated Design H7, and D02/H2. A new file named `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md` has been added. The original text of H1/H2 remains unchanged; H3 only replaces the pending status of the overall permission route. No records are approved, processes are not initiated, mechanisms are not revoked, nor are upstream candidates considered.

P26/P27 have been verified within the specified range; issues related to Q20/Q21 have been partially resolved. The specific details regarding the entity responsible for initiating the process, initial data, quota limits, actual exports, and any guarantees related to storage remain pending decision-making in phases D06/D08, Q13/Q15/Q11, etc. Manual confirmation and local recognition can still be used in appropriate situations. No new R numbers will be assigned; B01–B17 and R01–R05 remain unchanged.

Shared Baseline H3 → H4, Navigation/Register H8 → H9, Integrated Design H7 → H8. Four copies have been saved as historical records instead of the original text. Currently, there are no new implementations or tests available for testing. When continuing to read D02, first read H3. Then, use it as a reference to determine the boundaries of H2/H1. For the next topic, it is recommended to prioritize D08. D06 can be used in conjunction with other resources and conditions to ensure proper preservation.

### D08 handoff: phase 1 (2026-11-12, H1 historical record)

`Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H1.md` has been included. For this round of reading, the navigation parameters are H9, the baseline is H4, and the register is H9. The Integrated Design is H8. It is necessary to verify the confirmation scope and related handovers for M00, D01, D02, and D04. The technical boundaries should be verified using official materials from NIST, QEMU, IETF, OWASP, and Microsoft. No new users have confirmed the decision, nor have any users rejected it. The experiments have been carried out or are currently being tested in practice.

The nine candidates cover aspects such as privacy commitments for individual entities, authorization for specific actions, limited functional activation, full-link exits, revocation and failure handling, hierarchical operational interventions and complaints, key management/auditing/data disposition, governance basis of authority, and evidence for complete system recovery. Specific guarantees are provided for other agents, standard core services, components responsible for processing plaintext data, administrators, and external recipients. By default, private information is not automatically disclosed to the host administrator, ensuring technical confidentiality.

Two key implementation gaps remain: When the executable entity has both the ability to store restricted plaintext and the capability to send data externally, the gateway, tags, and scans cannot ensure that all leaks are prevented. Additionally, when all records and checks are backed up along with the entire VM, the version number cannot guarantee their authenticity. The right to intervene during operation is not extended to the finality of identity termination, nor to the right to delete data. The creation/payment-related rights are not extended to the right to disclose all data.

Navigation and register updates are in H10; Integrated Design updates are in H9. The three versions are used to replace the original version, thus preserving the historical records. The Shared Baseline remains unchanged at H4, B01—B18, and R01—R05. New areas such as P29—P37 and Q24—Q26 have been added. Other related issues are being addressed with candidate solutions, but the systems are not shut down completely. D01/D02/D04/D04/M00 – The original packages are retained.

It is recommended that we discuss H1 §5.3 next: whether to implement clear access isolation and make the assumption that administrators have trust in these mechanisms from the beginning. The corresponding baseline will only be updated if the user explicitly selects the listed principles. The “Continue” option merely continues the process of reasoning. Subsequently, the basis of authority for Q24’s limited initiation was determined, as well as the intervention/border for evidence collection for Q26. These details were then submitted to D06 for further processing, including retention, budget allocation, and recovery guarantees.

### D08 handoff: phase 2 (2026-11-12, H2 confirmation record)

The user explicitly responded with "1" to the previous option 1, confirming D08-001/B19: initially, least privilege access should be applied to other agents and general management services. Management roles will not automatically gain the right to read private content for daily use. The scope of explicit handling for entrusted matters is clearly defined. The assumption of trust in the highest-privilege holder of the external VM/host is not promised at this stage, and technical confidentiality will not be guaranteed for them.

This round involves re-reading the navigation data for H10, baseline data for H4, register information for H10, Integrated Design data for H9, and D08/H1. New file `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H2.md` has been added. It only replaces the corresponding sections in H1 §5.3. The text of H1 remains intact, while the other candidates are not approved as a whole. Section P29 has confirmed the principles, while Section Q06 has been resolved. Sections Q24/Q25/Q26 still require further consideration regarding startup fields, forensic exceptions, key management, as well as retention and recovery mechanisms.

Shared Baseline updated in H5, Navigation/Register updated in H11, Integrated Design updated in H10. Four copies of the original documents remain as historical records. B01–B18, R01–R05 remain unchanged. No new P/Q/R numbers have been added. The technical capabilities of the administrator do not equal an arbitrary authority to dispose of data; no additional runtime verification was performed this time, and option 2 is not recorded as a permanent prohibition.

It is recommended to continue converging the basis of authority and the scope of data during the completion of H2. The candidate has been refined by H3 below, and H2 continues to serve as the basis for confirmation of B19. Do not re-select the selected privacy targets as unselected, nor expand the "1" to include all D08 approvals.

### D08 handoff: phase 3 (2026-11-12, H3 historical record)

The user requested that the options for Q24 be narrowed down. This round of re-verification involves checking the related start and confirmation boundaries for Navigation H11, Baseline H5, Register H11, Integrated Design H10, D08/H1/H2, and D01/D02. Additionally, the file `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H3.md` has been added. No new confirmation decisions have been made. Codes B01–B19 and R01–R05 remain unchanged. No additional B/P/Q/R numbers will be added.

It is recommended that the candidate be someone who has established initial governance records and serve as the maintainer of the initial public rules. They should have limited authority for operation, initialization, and review. Information/resources and their relationships should be carefully verified. Each time they initiate operations, they must bind objects, materials, paths, and cumulative boundaries properly. After completing these tasks, they should exit the role associated with the initiation process. The changes to the rules are based on the permissions that existed before the changes were made. There is no need for separate procedures for credential rotation, job changes, or public authorizations. Individuals who hold multiple positions are marked as non-independent reviewers.

Q24 has been identified as a candidate for confirmation. Additional information from P31/P36 will be provided later. For the first time, it has been agreed that no falsification should be carried out. Metadata is not considered sufficient evidence in all cases. The names of characters involved will not be approved for use in the text of the document. Questions Q20/Q21 are still only partially resolved within the range of B18. Questions Q13/Q15/Q25/Q26, as well as issues related to undo, consistency, and recovery mechanisms, remain unresolved. The 18 scenarios are based on theoretical calculations; the information provided by NIST and IETF only includes technical details, with no experiments or product selections mentioned.

Shared Baseline → H11 → H12; Integrated Design → H10 → H11. The original documents for these three cases will remain as historical records. The Shared Baseline will remain at H5, and the original packages of the existing topics will not be changed. The next step is to clearly select H3 §5.3. Even if the recommended principles are chosen, only the initial basis of authority, limited delegation, basis for changes, and co-occupation by individuals need to be confirmed. The launch field, evidence collection, succession restoration, P02, or other thematic candidates will not be approved as a whole. Next, move to Q26. Have D06 allocate the necessary budget, save the current state of affairs, and preserve all relevant evidence. Confirm the save against the operation response and a read-back check.

### D08 handoff: phase 4 (2026-11-12, H4 confirmation record)

The user confirmed option 1 in H3 §5.3 and the previous round of responses, stating "1". This confirms D08-002/B20: Initially, the project users will establish a public governance framework and serve as the maintainers of initial public rules. Operations/limited initiation/review will be carried out with active authorization. The Core does not have governance rights; role changes will be based on existing authority. The same person will handle both roles, with clear explanations for each role. All types of authority sources will be checked separately.

This round involves re-reading the navigation data for H12, the baseline for H5, the register for H12, the Integrated Design for H11, and D08/H3. New file `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H4.md` has been added. This file merely replaces the unselected option corresponding to H3 §5.3, option 1. P31/P36 outlines the principles, while Q24 addresses the principles themselves. Q20 focuses on the progress of governing the basis of authority. The specific categories of materials, the actual entities involved, the recipients, the quotas, the certifications, the procedures for succession restoration, and the rules for obtaining evidence remain to be determined. The P02 comprehensive plan cannot be approved simultaneously with Q13/Q15/Q25/Q26, etc.

Shared Baseline: H5 → H6; Navigation/Register: H12 → H13; Integrated Design: H11 → H12. The four original documents remain as historical records. B01—B19 and R01—R05 remain in effect. No P/Q/R IDs were added, and the original H1/H2/H3 texts are retained. The initial functions assigned to users in the design do not necessarily mean that those accounts or permissions are permanently bound to certain roles. In fact, transfers under various governance mechanisms and effective procedures can still take place without being permanently denied. No engineering implementation or runtime verification has been carried out in this round.

When continuing on D08, first read H4, then refer to the scope of H3/H2/H1; do not repeat the principle of using the selected basis of authority as a pending choice, nor expand the "1" to include all governance mechanisms that have been approved. The next steps suggest reducing the operational interference related to Q26, limited forensic evidence collection, notifications, and reviews. D06 should cooperate in replenishing budgets, ensuring evidence preservation, and guaranteeing restoration capabilities. Confirm the save against the operation response and a read-back check.

### D08 handoff: phase 5 (2026-11-12, H5 proposal record)

The user replied “Continue.” This round advanced and archived the Q26 design without adding any user confirmations or rejections. Recheck the navigation H13, shared Baseline H6, register H13, Integrated Design H12, and D08/H1—H4. Also, read D01/H2/H3, D02/H2/H3, D04/H2, and M00/H1. Add the new file `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H5.md`. B01–B20, R01–R05 remain unchanged. No new B/P/Q/R numbers will be added.

In H5, operational containment should be implemented separately. Data collection/copying should be done in a sealed manner. Text reading/analysis should be carried out accordingly. External transmission and retention/disposal procedures should also be established. It is recommended to use existing rights over the data for initial implementation. In cases where rights are not available, investigations can retain unknown data. Rights over the data should not be used to fulfill governance duties or emergency situations. The six types of deadlines, notifications, reviews by the same person, appeals, overdue situations, and termination conditions are all clearly defined. The permanent boundaries are handled according to the original rules. Event restrictions cannot be renamed to avoid reviews. The 20 scenarios are based on theoretical calculations and have not been verified through actual implementation or runtime testing.

P34/P35 have been updated to indicate that they are candidates for convergence. P33/P37 need further work to ensure a smooth transition between execution and recovery phases. P18/P29 only require minor adjustments in their source code. P06’s progress has been updated. Q26 remains unresolved. Q06/Q08/Q12/Q17/Q23 are still in the process of being finalized as candidates for improvement. Q24, Q20/Q21, and other unresolved issues remain unresolved. The Shared Baseline H6 remains unchanged. The navigation/register H13 is changed to H14, and the Integrated Design H12 is changed to H13. The three original documents remain as historical records. The existing topic packages remain unchanged.

When proceeding further, first read H5. Then, use H4/H2 to determine the boundaries. Next, it is necessary to clearly select the basis of authority for H5 §5.3. Even if the recommended route is chosen, it only confirms the initial basis of authority for obtaining evidence and the principles of procedural events. No specific cases, fields, subjects, numerical time limits, independent review requirements, overdue mechanisms, full permissions, or products will be approved. Furthermore, no operational permissions will be granted. subsequently, D06 will replenish resources, maintain existing resources, and ensure their recovery. Confirm the save against the write response and a check of the document contents.

### D08 handoff: phase 6 (2026-11-12, current H6)

The user confirmed option 1 in response to H5 §5.3 and the previous round of responses, agreeing with D08-003/B21: limited containment within the initial authorization period, limited forensic evidence collection under applicable data authorization, no forensics without authorization before subsequent confirmation, permission for investigating unknown cases, as well as reasons/range/review/action at expiry for specific events, limited notification and correction/appeal procedures, explanations from the same party, and no finality attached.

This round involves re-reading the navigation data for H14, the baseline for H6, the register for H14, the Integrated Design for H13 and D08/H5. Additionally, the file `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H6.md` has been added, which only replaces the listed states in H5 §5.3. P34/P35 have been partially confirmed. Issues related to Q26 have been partially resolved. Q06 remains unresolved. Issues related to Q08/Q23 are still pending. No approval was given for specific cases, actual principals, fields or thresholds, numerical time limits, independent review requirements, expiry mechanisms, or enabling account privileges.

Shared Baseline H6 → H7, Navigation/Register H14 → H15, Integrated Design H13 → H14. Four copies of the original documents remain as historical records. B01–B20, R01–R05 remain unchanged; no new P/Q/R numbers are added. H1–H5 remain as they were originally. The fixed isolation/normal quotas do not expire automatically. Event restrictions cannot be renamed to avoid review processes. The option for using involuntary evidence collection methods was not enabled initially, so future independent designs and significant changes will not be permanently prohibited. There was no engineering implementation, actual intervention/forensic analysis, or runtime verification during this round.

The next topic recommended for priority consideration is D06: Resources, minimum persistence requirements, limited evidence, and restricted appeal budgets. Additionally, it’s important to ensure proper retention and recovery mechanisms are in place. When proceeding to D08, first read H6. Then, refer to H5, H4, and H2 as well as the basic text. There is no need to repeat any selected items. Additionally, the number “1” should not be expanded to represent all approved mechanisms. Confirm the save against the write response and a check of the document contents.

### D06 handoff: phase 1 (2026-11-12, H1 proposal record)

This section retains the records from the H1 phase; the pending status of option 1 in §5.3 has been updated in the subsequent H2/B22 phases. The current status and conditions are based on the information at the beginning of this navigation and the register H25.

D06 has been initiated based on the user’s request. Actual readings for Navigation H15, Shared Baseline H7, Register H15, Integrated Design H14, M00/H1, D04/H1—H2, D01/H1—H3, D02/H1—H3, D08/H1—H6; the new package is Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H1.md. No new user confirmations or rejections were made. The original scope for B01—B21 and R01—R05 remains unchanged. The Shared Baseline H7 remains unchanged.

This package includes limited persistent retention, active budget, and recovery/closeout provisions. It also takes into account the actual allocation of resources, unfulfilled reservations, remaining capacity, and new peak demands. It establishes mechanisms for application processing, queuing, and rejection, as well as semantics for unknown results and actual release. Personal status, unique results, cache, environment, evidence, and backups are all retained separately. If resources become insufficient, no final results will be generated, nor will any deletions be performed. The costs include those that have been reserved but not sent, those in flight, and those pending verification of responsibility. The costs are kept separate from the actual bills. If the model quota is insufficient, it is possible to wait legally without making a prior decision regarding Q13.

P38–P46 and Q27–Q29 have been registered as candidates/unsolved issues. D02→D06-01—06, D08→D06-01—05: Detailed designs have been returned. Fault recovery is categorized into internal layer issues, entire VM failures, hidden rollback mechanisms, and host/media loss situations. Current evidence cannot be replaced using old signatures or by administrators. The 28 scenarios are only based on paper-based reviews. No measurements of user devices were taken, no recovery tests were conducted, and the product specifications and values were not confirmed.

Navigate/register from H15 to H16; Integrated Design from H14 to H15. The original texts of the three old shared files are retained as historical records. The Shared Baseline H7 remains with other thematic packages. The synchronization correction for the register D08 has an index of actual H6. It indicates the historical nature of D08/H4 as stipulated in the Integrated Design section §7. The confirmation content remains unchanged.

Next decision: D06/H1 §5.3. Option 1 confirms only bounded persistent retention, separate accounting for on-demand activity, responsibility for admission, and principles for handling shortages. Option 2 defers the decision until expiration and withdrawal of funding are better specified. Referring to the “continue” option as a default option does not result in automatic approval. 1. The deadline/limit/scheduling, Q13/Q15, specific data disposition, backup location, and current evidence mechanisms are not approved for this archiving process. The actual storage is based on the operation results and directory verification.

### D06 handoff: confirmation of principles (2026-11-12, H2 confirmation record)

The user explicitly replied “1” to option 1 in H1 §5.3 and the previous response, confirming D06-001/B22: account separately for bounded persistent retention and on-demand activity. Define scope, responsibilities, and limits before making a new commitment. Activity may have a cap or a guaranteed minimum. When resources fall short, requests may be queued, additional growth refused, or activity stopped or put into dormancy under an effective arrangement. Reclamation requires authority and does not itself make identity termination final or confer the right to delete private data. There is no promise of unlimited retention, permanently free service, or recovery from every failure.

This round involves re-reading the following information: navigation H16, baseline H7, register H16, Integrated Design H15, and D06/H1. Additionally, the file `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H2.md` has been added, while the original text in H1 remains unchanged. P38 only outlines the confirmation of resource principles. P39/P41/P44/P46 complement B22 constraints, while the complete mechanism remains a candidate. Q05/Q27 addresses the principles partially. Q28/Q29, Q13/Q15, and issues related to minimum content and data disposition remain unresolved. The promise of a complete closeout, specific values/durations/transparency, backup locations, and current evidence have not been approved together.

Shared Baseline H7 → H8, Navigation/Register H16 → H17, Integrated Design H15 → H16. Four copies of the original documents remain as historical records. B01–B21, R01–R05 remain unchanged; no new P/Q/R numbers should be added. Other thematic packages remain unchanged. Choosing option 1 does not permanently rule out studying expiry and withdrawal of funding under option 2. In this round, only the verification of scope, file consistency, and saved results was carried out. No new technical research or runtime verification was added.

When proceeding to D06, first read H2, then select H1 as the reference range. B22 is not required and can be left unchecked. The next step suggests that we first refine the limited retention and funding interruptions related to Q27. After that, we should proceed with the implementation of the fault protection objectives outlined in Q29, while also ensuring a smooth transition from Q12. The specific implementation and numerical values will continue to be designed separately. This “1” overall approval does not affect the design process. Confirm the save against the operation result and a check of the directory or document contents.

### D06 handoff: limited retention and expiry (2026-11-12, H3 proposal record)

This section retains the arrangements established during the time of H3. Option 2 has been advanced to H4, while Option 1 has not been confirmed yet. For details on the current reading process, please refer to H8 below. H6 retains records of B23 and B24 as part of the confirmation process.

The user replied “continue.” This round develops Q27 under H2 §5.2; no new procedure was approved. Re-read the navigation for H17, baseline for H8, register for H17, integrated design for H16, D06/H1/H2, and related D01/D02/D08 boundaries; add `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H3.md`, while retaining the original text for H1/H2.

The rights over the data should be separated from the funding, commitments, data permissions, and actual results. It is important to clarify the effective date of the new arrangements/renovations, the unreturned bidirectional semantics, limited notifications/junctions, the handling of target acceptances and source copies, the actual release, and the reporting of any gaps. Even the process of recording and coordinating tasks requires certain permissions and resources. Automatic authorization for deletion upon expiration does not mean that renewal is necessary indefinitely. The successful completion of migration and upload does not imply that all responsibilities have been transferred.

The existing numbering systems such as P38–P46 and Q27 continue to be used. P44 is the main item that requires further refinement. B01–B22, R01–R05: The original scope remains unchanged. For Q05/Q27, the problem has been partially resolved, but there is no expansion in the scope. D06-002/B23 will not be established, and no new P/Q/R elements will be added. Completed official documentation verification and 24 paper-based reviews. No equipment measurements, deployments, actual migrations/dispositions/recoveries, or cost verifications were performed.

Design Guide and Decision Register H17 → H18; Integrated Design H16 → H17. All three originals are archived. Shared Baseline remains H8, and the other topic packages are unchanged. When proceeding further, first read H3, then press H2 to confirm the boundary. Refer to H1 for guidance. The next round of options 1 only confirms the principles of bounded closeout as stipulated in H3 §5.3, the basis for changes, unresponded semantics, and the boundaries of bounded closeout. The specific subjects/durations/notifications/prerequisites,final disposals,budgets, and recovery remain to be determined. Option 2 involves prioritizing the resolution of the most serious issues, thereby avoiding permanent veto situations. The term “continue” does not automatically lead to approval in Option 1. Confirm the save against the operation result and a check of the directory or document contents.

### D06 handoff: the hardest unresolved case (2026-11-12, H4 proposal record)

This section retains the arrangements established at H4. Users have selected option 2; for details on subsequent procedures, please refer to H5. Option 1 at H4 has not been confirmed yet.

Users selected “2” for H3 §5.3 and the previous response. This indicates that they have neither the necessary resources nor any valid grounds for handling the situation. In this round, only this order of progression was implemented; the H3 option 1 or the additional authority to dispose of data was not confirmed. Recheck the navigation H18, baseline H8, register H18, integrated design H17, and D06-related topic boundaries. Add the new file `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H4.md`.

H4 involves separating the activity budget, individual quotas, additional space, existing capacity, rights over the data, and current factual gaps. It is necessary to carefully check the actual effects of pausing/saving/stopping/uninstalling/migrating/recycling for each item. Temporary resources have their own sources, scopes, and termination conditions. The allocation of scarce resources also needs to be based on certain criteria. The coordinator and the Core do not have rights over the data. When there is no executable path, report non-compliance, remaining/unreachable/lost/unknown issues, as well as evidence gaps. Do not use these reports as an excuse for exemption, deletion of licenses, or finality of identity termination.

It is recommended that the current authorization be used to provide limited relief for existing gaps. Additionally, new commitments should be made to ensure limited withdrawal or replacement arrangements in case of emergencies. It does not mandate that all necessary data be deleted in advance. It also avoids shifting unlimited responsibilities to unknown successors. There is no requirement for using new templates to cancel old commitments. Additionally, there is no demand that the funds required for creating a new model be available right from the beginning. The new system for final disposal is designated as an independent research topic. It cannot be hidden within the names of administrators or facility operations.

The numbering system continues from P38-P46 and Q27. P44 is considered the main reference number. The original scope of coverage for B01-B22, R01-R05, and Q05/Q27 remains unchanged. Official libvirt and Linux documentation was checked, and 24 scenarios (H4-T01—T24) were reviewed on paper. No device operation or runtime acceptance testing was performed.

The Design Guide and Decision Register advance from H18 to H19 and the Integrated Design from H17 to H18. The original text of all three documents is archived. The Shared Baseline remains at H8 and the original packages for the other topics are retained. When proceeding further, first read H4. Then, press H2 to confirm the range. Refer to H3/H1 for more information. In the next round, either the limited relief/new commitment access principles outlined in H4 §5.3 can be chosen, or we can first study the concept of bounded withdrawal by resource providers, along with the new final regulations. The specific scope of both options shall be determined according to these guidelines. The designation “2” in this round does not constitute confirmation of any new options. Confirm actual archiving against the save response and a check of the directory or document contents.

### D06 handoff: bounded withdrawal and final disposition policy (2026-11-12, H5 proposal record)

This section retains the choices made during the H5 phase. Users have subsequently confirmed their preference for “B”. Option 1 has been approved by H6/B23, while other mechanisms have not been fully approved yet.

Users have selected “2” for H4 §5.3 and the previous round of responses. They intend to investigate how resource providers can withdraw from the system in a bounded manner, as well as whether it is necessary to establish a separate system for final disposal. This round only confirms the scope of research, and no approval has been given for the H3/H4 recommendations or new authorities to dispose of data. Check the navigation/register H19, baseline H8, Integrated Design H18, and related conclusions. Add a new file: `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H5.md`.

H5 will stop accepting new requests, deactivating active services, ending future responsibilities, specifying data disposition, releasing resources, and conducting settlements separately. Comparing A (using certain criteria and establishing a limited custody end of custody), B (pre-establishing a limited custody end of authority over the data source), and C (adding a new public authority to dispose of data); for C, only the new custody methods that are clearly included in the future will apply. The impact on the existing inventory for C will be determined separately. It is necessary to clearly state the costs associated with losing the last remaining copy of the route. Do not present the plan as an accident, nor should silence be taken as a new agreement.

It is recommended to use option B for new limited custodies with a legitimate source of authority over the data. The old arrangements should be handled according to current regulations. If it is desired to cover individual who have not yet been recognized/authorized by personal pre-approval, it is necessary to clearly choose option C. It cannot be assumed that the creator will agree on behalf of the individual. H5 §5.3 Options 1, 2, and 3 correspond to choices of B, C, and A respectively. Option 2 does not include C; it also represents no further authorization for research. In this round, the “2” option corresponds only to the old options for H4. Therefore, it’s not possible to confirm the new options for H5 in advance.

H5 follows the standard processes for expiration, planned shutdown, real-time invalidation, limited notification/objection mechanisms, withdrawal capabilities, and non-negotiable control boundaries. It also supports the transition between different versions of systems, as well as the sharing of keys and dependency verification. Completed three cross-analysis tasks, two draft boundary reviews, verification of NIST SP 800-88 Rev.2 technical documents, and a total of 32 paper-based reviews for H5-T01—T32. No equipment operations or acceptance testing were carried out.

P44 is the primary source. The related P/Q values are only used as supplements for the candidate sources. The original scope of coverage for B01–B22, R01–R05, and Q05/Q27 remains unchanged. No additional D06-002/B23 entries will be created, nor will any new P/Q/R values be added. The Design Guide and Decision Register advance from H19 to H20 and the Integrated Design from H18 to H19. The original text of all three documents is archived. Shared Baseline H8, H1—H4, and the original packages for the other topics are retained. When proceeding further, first read H5, then confirm the range of H2 by referring to the old package. The actual archiving process should be based on preserving responses and verifying the directory or main text content.

### D06 handoff: confirmation of limited custody principles (2026-11-12, H6 confirmation record)

After H5 was archived, the user explicitly replied “Adopt B,” corresponding to option 1 in H5 §5.3. This round adds `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H6.md`. It is confirmed that D06-002/B23: there are applicable bases for resources/retention-handing/disposal. The rights over the data are effectively established by the entity with the actual authority. It should be noted in advance regarding the subjects involved, triggering events, the risk of irrecoverable files in the last remaining copy, as well as the effectiveness of changes, withdrawals, and corrections. After the conditions are met, it is not necessary to append a response or successfully replace the original terms. The original provisions still need to be satisfied. No new consent will be granted if there is no response. The old arrangements will not be retroactively applied. Past responsibilities and the finality of identity termination are separated from each other.

P44: Only this principle has been confirmed. Q27: It is resolved in accordance with the principles outlined in B22 and B23. P38: The original confirmation scope remains unchanged. The related mechanisms are still under consideration. No authority to dispose of data has been established for both new and old individuals. No irrevocable permissions have been granted, and no knowledge exists regarding the full future states, numerical limits, or actual deletions of individual entities. Questions Q13/Q15/Q16, costs, and recovery objectives remain unresolved. The research on future public institutions has not been completely rejected. Therefore, there is no need to repeat the process of selecting options A/B/C again.

Shared Baseline H8 → H9, Navigation/Register H20 → H21, Integrated Design H19 → H20. The four versions are retained as historical records; H1–H5 and other related documents remain in their original packages. This synchronization process aims to correct any remaining H3 entries in the D06 thematic maps. It involves maintaining the current progress without affecting any previously confirmed settings. After completing the review of the independent validation scope and checking the consistency across documents, no new technical research or runtime verification was added. During the continuation, first read H6. Then, refine the limited custody arrangements according to the boundaries set by H5/H2. Finally, proceed with Q29/Q12. The actual archiving process should be based on preserving the results and directory information, or verifying the content of the main text.

### D06 handoff: specific limited custody arrangements (2026-11-12, H7 proposal record)

This section retains the status of H7, with its research and pending decisions. Subsequently, when user selects option 1, the policy is confirmed by H8/B24. However, other mechanisms have not been fully approved yet.

The user replied “Continue” after H6/B23. This round adds `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H7.md` without new confirmations or rejections. Shared baseline H9, B01–B23, and R01–R05 stand. No new B/P/Q/R identifiers were added.

H7 provides nine sets of acceptance information and reviewable examples, distinguishing between true time-stamped authorizations and revocable arrangements. It clearly defines normal retention of T, handover opportunities of W, bounded closeout of U, and the earliest non-cancelable submission of L. The application for renewal, payment, and effective renewal must be processed separately. The withdrawal process still follows the original rules; there is no need for additional approval from the provider. Any errors in the necessary conditions will cause the related actions to be interrupted, and the window will not automatically resume once it closes. We have checked the concurrent resources within the scope of the statement, the in-flight effectiveness, and the six results. However, 200GB remains a non-measurable value.

It is recommended that only those who truly possess the stability required for this period should be allowed to accept the commitment to withdraw on a scheduled basis. Revocable arrangements allow for conditional withdrawals. This policy still needs to be clarified in H7 §5.3. The nine groups of fields, notification criteria, values, hard reservations, roles, and actual disposals will not be approved as a whole based on this choice. When saying “continue”, keep the candidate in mind. Move on to Q29/Q12 for troubleshooting, recovery measures, and the design of current evidence.

Navigation/register H21 → H22, Integrated Design H20 → H21. The original packages of H1–H6 and other topics are retained. Completed three independent design reviews, draft scope reviews, and a total of 18 paper-based reviews under H7-T01—T18. No actual resource measurement, deployment, notification/migration/ deletion/recovery, or billing verification was performed. Confirm actual archiving against the save response and a check of the directory or document contents.

### D06 handoff: confirmation of fixed-term admission (2026-11-12, H8 confirmation record)

Users responded “1” to H7 §5.3 and the previous final responses. Additionally, files `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H8.md` and D06-003/B24 have been added. The initial phase adopts the principle of stable for the agreed term. Only those source of authority over the data that are truly allowed to establish the stability of this phase, and those with clearly defined acceptance targets, can be actively withdrawn as scheduled. The remaining valid endpoints will not be automatically extended due to simple preference changes or new requests. Valid changes, original withdrawal rights, and substantial blocking will still be treated according to their effectiveness. Revocable arrangements can be made under certain conditions. The template does not provide any rights, and it does not allow for retroactive rewriting of old commitments. It also does not guarantee success in case of any failures.

In section P44, it is confirmed that this policy will be added. In section P39, additional constraints are introduced. The range for Q27 is B22 + B23 + B24. The specific effects/convulsions related to Q17 remain unchanged. Additionally, the states related to Q12, Q28, and Q29 remain unchanged. The nine sets of information for H7, the two closeouts, time-related factors, notifications/reviews, numerical values/hard reservations, and actual executions have not been approved as a whole. No additional P/Q/R will be added, and the unselected “only applicable to the initial phase” registrations will not be marked as permanent rejections.

Shared Baseline H9 → H10, Navigation/Register H22 → H23, Integrated Design H21 → H22. The four versions are replaced and saved as history; H1–H7 and other related packages remain intact. In this round, independent confirmation of the scope and consistency checking of the documentation were completed. There were no new external technical facts or runtime verifications added. In subsequent steps involving Q29/Q12, fault protection measures, recovery materials, current evidence, and previous task restrictions will be applied. It is not necessary to apply the same policies again. Confirm actual archiving against the save response and a check of the directory or document contents.

### D06 handoff: failure protection and controlled recovery (2026-11-12, H9 proposal record)

This section retains the candidate status of H9 for now. The initial goals outlined in §5.3 option 1 will be confirmed by H10/B25 later on. The specific mechanisms remain to be determined.

The user replied “Continue.” This round advanced Q29/Q12 under H8 §5.2 and added `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H9.md`. There were no new confirmations. Baseline H10, B01–B24, and R01–R05 stand, with the same number of P/Q identifiers.

H9 includes three levels: local recovery, independent storage media recovery, and recovery with separated locations and management permissions. It is recommended to start with the second level and controlled recovery initially, and describe the failure scope according to the object involved. Requirements for protection against losses caused by the original host include the approval of replicas, unique recovery materials, current verification paths, and the ability to reconstruct the system. These elements do not depend on the original host. The actual location, resources, and costs have not yet been determined.

The content should be separated from the current qualifications: Relevant final decisions/withdrawals/renewals cannot be rolled back along with the content RPO. The fact that the original basis of authority has taken effect cannot be changed from "External logs have not yet been submitted" to an ineffective status. The selected current record must cover all relevant changes. No old signatures, old counts, single queries, or manual clicks can be used to alter the current state of the record. The actual point of enforcement rejects the prior execution, credential restrictions, and remote in flight checks are separately verified. The initial controlled recovery does not claim to cover hidden backports/peer-level clones or privilege bypasses during operation.

Restoration involves using restricted access, current fact verification, prior execution/in flight reconciliation, object-based verification, and item-level release. Backups, keys, and temporary storage are not required to be restarted during the retention period. RPO is measured in actual complete recovery points. RTO includes the time required to obtain the necessary resources, materials, and verification processes. Capacity is determined based on the actual allocated domains and the peak rates of concurrent/waiting operations. External copies are not included in the project costs. The 200GB capacity remains an untested design budget; there are no numerical commitments, nor any recommendations for suppliers.

P45/P37 and Q29/Q12 are the main lines of this round. The related candidates include P38/P41–P44/P46 and Q05/Q16/Q17/Q18/Q23/Q28. However, the confirmation for P44/Q27 still falls within the original scope of B23/B24 and B22. H9 §5.3 Option 1 only confirms the initial independent storage media and the targets and boundaries for controlled recovery; Option 2 involves local recovery first, neither of which approves actual operations, locations, values, or all mechanisms. If you continue to make no choices, the promotion of objects/materials/entrances will still proceed, and B will not be automatically added.

Shared Baseline → H23 → H24; Integrated Design → H22 → H23. The three original documents remain as historical records. The Shared Baseline H10 is kept separate from other related packages. Completed three independent design and draft reviews, as well as official documentation checks. There were also 20 paper-based reviews related to H9-T01—T20. No equipment measurements, real-time backup/restore operations, fault injection tests, or cost verification were performed. Confirm actual archiving against the save response and a check of the directory or document contents.

### D06 handoff: confirmation of initial recovery objectives (2026-11-12, H10 confirmation record)

Users responded “1” to H9 §5.3 and option 1 in the previous round of final responses. New file `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H10.md` and D06-004/B25: Initially, approved copies on independent storage media, complete recovery materials, and controlled recovery processes are required. Depending on the object and failure scope, the copies and unique materials necessary for host loss protection are not only retained on the original host but also have reconstruction paths. Functions related to split kernel content, current eligibility, prior execution, and in-flight status are not clearly defined or open to public access. High-availability or running hidden rollback/cloning methods are not considered to be guaranteed.

In P45, only the target and guarantee boundaries have been confirmed. The issues related to Q29 principles have been resolved. In P37/P46, the entire mechanism remains under consideration. The actual evidence, blockers, and entry points related to Q12 remain unresolved. The specific location, services, data replication and reading, control records/protocols, hard reservations, values, costs, and actual recovery have not been approved as a whole. B01–B24, R01–R05, and Q27 will retain their original configuration of B22+B23+B24. No additional P/Q/R settings will be added.

Shared Baseline H10 → H11, Navigation/Register H24 → H25, Integrated Design H23 → H24. These four versions are used to replace the original documents and preserve historical records; H1–H9 and other specialized files remain as original packages. After completing the review of the independent validation scope and checking the consistency of the documents, no additional external technical research or runtime verification was added. During the continuation, first read H10, then press the confirmation button to reference boundary H9. Next, specify the specific object/materials/evidence/actual point of enforcement/resources and deadlines. Do not repeat the selected targets. Actual archiving is based on the preservation of receipts and directory or text verification documents.

### D06 handoff: objects and recovery entry points (2026-11-12, H11 proposal record)

Users have chosen to “continue” this round. The file `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H11.md` has been added, but no further confirmations have been received. Refine eight groups of logical objects and compatible contents/dependencies, current evidence, actual point of enforcement, resource costs and durations according to the H10/B25 objectives. No requirement for eight services or unified backups. The system provides tools for restoring bootstrap checks, analyzing sources of effective changes, performing capacity assessments, creating hypothetical recovery scenarios, and generating capacity calculations.

Key challenges include: the expiration of certain resources, the need to cover endpoints nearing disaster status, the impact of shared dependencies on recovery processes, the separation between old instances that are no longer available and those that have actually stopped functioning. Additionally, there may be unknown effects/costs from remote operations that cannot be reset or reversed. The partial resolution of Q29 retains its original scope; Q12/Q17 remain open. All specific implementations and numerical values remain proposals. B01—B25 and R01—R05 remain in effect.

Shared Baseline H11 remains unchanged; Navigation/Register H25 → H26, Integrated Design H24 → H25. The three versions are replaced by the historical records retained from the original text. H1–H10 are retained. After completing independent reviews in three aspects, checking technical boundaries and consistency across documents, 12 scenarios were only subjected to paper-based reviews; no device measurements or actual restorations were carried out. Next, we will prioritize the refinement of the current verification and actual point of enforcement agreements for D06→D09. Then, we will submit the actual measurements/demos for D10. We will not repeat the initial target selection.

### D06 handoff: recovery sessions and actual entry points (2026-11-12, H12 proposal record)

Users have chosen to “continue” this round. The file `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H12.md` has been added, but no further confirmations have been made. It is recommended to select organizations that perform item-by-item verification for a small amount of necessary control metadata and basis of authority verification. This will result in a four-tier structure consisting of item-by-item verification results, session/ability/operation/effectiveness, as well as K1—K8 conceptual operations. No additional permanent Core components are required, and neither products nor physical locations should be selected.

Pre-check, actual acceptance, earliest non-negable boundary L, separate tracking of effects and costs. The validity period of the verification results does not lock down permissions. Retries with the same ID may still result in successful execution on the first attempt. Concurrent recovery is handled based on the declared conflict range at the actual receiving point. During the handover, it is necessary to verify the basis of authority of the new coordinator. After a failure occurs, the original operation should be checked first. The end of the session does not mean the stop of prior execution, remote cancellation, reservation release, or zeroing of costs. Independent and valid limited offline activities will be handled according to the original rules. No new offline policies will be approved in this regard.

This round has completed the handover of concepts from D06 to D09. The next steps involve filling in the actual sources/legal channels for changes, as well as details related to loading/writing/exporting/disposing of data, querying/deduplicating canceling contracts, and completing the bounded closeout process. These steps will then be verified by D04/D10. Questions Q12/Q17 remain unresolved. In Q29, only the issues related to the B25 range have been partially addressed. Issues B01–B25 remain unchanged from their initial state.

Shared Baseline H11 remains unchanged; Navigation/register H26 → H27, Integrated Design H25 → H26. The three old shared original documents will remain as history. H1–H11 are retained. The independent design and draft review in three aspects have been completed. The official technical boundaries and file consistency checks have also been carried out. The 16 counterexamples were reviewed in the paper-based review process. There were no actual restorations, testing, or cost verifications conducted. Actual archiving is based on the preservation of receipts and directory or text verification documents.

### D09 handoff: phase 1 (2026-11-12, H1 historical proposal record)

Start D09 as required by the user, retrieve navigation data for H27, shared Baseline for H11, register data for H27, Integrated Design for H26, and related conclusions for D01/D02/D04/D06/D08. D06/H12 is the main input for this round of handover. New file added: `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H1.md`. There are no new confirmations or user objections this time. The original scope of B01–B25/R01–R05 remains unchanged.

Candidates use a modular Core along with limited capabilities, private states, and external calling components. The basis of authority, specifications, execution intentions, actual observations, private choices, and derived views are separated from each other. The general management interface does not automatically access private content by default. The management operation uniformly expresses the subject, object, basis of authority, original operation, actual recipient, resources/duration, reporting conditions, acceptance, effects, cancellation, costs, and continuation.

H12’s K1-K8 have been mapped to relevant components/backends, as well as query/limit paths. No products have been selected for SQLite, libvirt, or object storage interfaces. Additionally, the authenticity of accounts/locations used for execution has not been verified. Human access levels include general invitations, viewing permissions, limited authorization, resource access, intervention options, review/appeals, and restoration capabilities. Providing additional facts does not necessarily mean granting permission; manual clicks do not replace current evidence. New entries include P47–P49/Q30; Q12/Q17 remain unresolved. In Q29, only a partial solution based on the B25 principle has been achieved for issue B25.

The next step is to prioritize the refinement of H1 §3.9/§5.3: establishing independent online entries for necessary dynamic control metadata, and implementing a two-track approach for manual continuation of static materials at their respective sources. The recommendation is to take the former approach into detailed design, pending confirmation. It adds no always-on Core, external expenditure, offline rights, or guarantee of recovery after loss of the original host. The actual source/channel/domain name and the order of acceptance must be filled in completely. This information should then be submitted to D04/D10 for verification.

This round of work involved three independent reviews, verification of official interface facts, and inspection of 24 counterexamples examined on paper. There were no equipment operations, deployments, or acceptance testing in a running system. Shared Baseline H11 remains unchanged. Navigation/register H27 → H28, Integrated Design H26 → H27. The three versions are saved as history instead of being replaced. Other topics' original packages remain intact. For actual storage purposes, it is necessary to write the receipts and verify the directory or main text content.

### D09 handoff: current control records and resumption after recovery (2026-11-12, H2 historical proposal record)

The user replied “Continue.” Work on the candidate design proceeded under H1 §5.3. Read the documentation for Navigation/Register H28, Shared Baseline H11, Integrated Design H27, and D09/H1, D06/H12, as well as the related conclusions. Add the new file `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md`. No new users were confirmed or rejected. Therefore, route D09-001/B26 will not be established. Route B is the only focus of this analysis; route A remains unchanged.

H2 separates the designated receiving sources, mirrors/checkpoints, and actual effect sources for each type of fact; candidate minimum slices are associated with current qualifications, specification states, and original operation receipts within the same legal control domain, competing within a single conditional submission processing domain. Cross-domain qualifications, the expiration of wall clocks, and the actual backend effects do not become atomic upon expiration; semantic verification and all writable paths still require actual binding. The new enhanced control service represents another architectural choice.

Even after the timeout period has passed, there may still be requests that arrive too late. Only when the original domain window is closed, there is clear evidence that the original operation was not accepted, all late acceptance paths are restricted and the evidence is still available, can a negative decision be made within the corresponding domain. This does not prove that the provider did not execute/announced cancellation/charge-free of the operation. The terms such as “unknown tail of the image”, “notification scope”, “initial creation and restoration”, “migration of old write entries”, and “limited compression” are all clearly defined in the contract. Additionally, human-independent legal procedures are also specified in the contract. When it is not possible to complete the process, the unknown elements should be retained. There is no need to rely on new numbers, re-signatures, new accounts, or permanent records to resolve this issue.

This round of refinements comes from existing P/Q sources. There are no new numbers assigned. B25/P49/Q30/R5 remain unchanged. Questions Q12/Q17 remain unresolved, and in Q29, only the B25 principle has been partially addressed. The next step involves focusing on actual submission procedures and private state writes to the entry point, binding changes in qualifications, rejected old connections, original operation queries, and real effects. Then, it will be handed over to D04/D10. Three independent reviews have been completed, along with 18 counterexamples examined on paper. No runtime verification has been performed for the equipment/accounts/runtimes involved.

The Shared Baseline of H11 remains unchanged; the navigation/register from H28 → H29, and the Integrated Design from H27 → H28. The old versions of these documents are retained as historical records. All previous packages related to these topics are preserved. The actual preservation is based on individual acknowledgments and verification through directories or official documents.

### D09 handoff: actual commits of private state (2026-11-12, H3 historical phase record)

The user replied “Continue.” Work on the candidate design proceeded under H2 §5.3. Read the documentation related to Navigation/Register H29, Shared Baseline H11, Integrated Design H28, D09/H1—H2, D06/H12, and relevant conclusions. Add the new file `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md`. No new users have been confirmed or rejected. Therefore, the D09-001/B26 configuration will not be established, and no additional global P/Q settings will be added.

H3 recommends using bounded private content, required small attachments, lists, current heads, local write limits, and acknowledgments in the same entrusted private database for the first verification slice. The regular Core retains authorized references/results and does not directly hold the text in the write path. The processes of receiving, sealing, re-using, mechanically reconstructing previously used states, releasing, closing, querying, and limited cleanup all have their respective reasons for being carried out. However, old connection authentication methods cannot replace the actual conditions that are applied at each step of the process.

Publish the current head, acknowledgment, content, and original operation in the new short write transaction. Submit the current head and acknowledgment; clean up/cancel using competition. If it fails, do not erase the previous temporary storage. The restoration of an older database cannot bring back any old open licenses or old sessions. Therefore, it is not recommended to restore an older database without re-publishing it first. A commit within one SQLite database does not automatically cover revocation in another domain, a wall-clock deadline, every old write path, or independent protection. D04/D10 still need to validate the actual configuration and failure guarantees.

Completed independent reviews in three aspects, verified official documents, and identified 20 scenarios examined on paper; no prototypes were run, no devices were modified, and no accounts were activated. B25/P49/Q30/R5 remains unchanged. Q12/Q17 are still unresolved. In terms of Q29, some issues have been addressed, but the scope of improvements hasn’t expanded significantly. The next stage suggests proceeding with limited verification and initial design refinement at level D10. During this round, no files related to D10 have been created or executed.

Shared Baseline H11 is unchanged. Design Guide and Decision Register H29 → H30; Integrated Design H28 → H29. The three superseded originals are archived; D09/H1—H2 and the other older packages are retained. A save is established by the receipt for each item and verification against the directory or the document contents.

### D10 handoff: validation, feasibility, and initial scope (2026-11-12, H1 historical phase)

According to user requirements, start D10. Read the navigation/register H30, Shared Baseline H11, and Integrated Design H29. Continue with the confirmation and selection of related items such as D09/H1—H3, D06/H10—H12, and D01/D02/D04/D08. New file added: `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H1.md`. No new user confirmations or rejections were required. Therefore, the project D10-001/B26 was not established.

Newly added features include P50 hierarchical evidence/acceptance criteria, P51 narrow-range/extended paths for the initial phase, P52 actual capacity costs and limited termination rules. Additionally, Q31 provides evidence regarding the initial range/threshold levels and transitions to the next level. The total number is B25/P52/Q31/R5; Q12/Q17 remains unresolved. In Q29, only the issues related to B25 have been partially resolved, and the original scope of work has been maintained.

The first slice consists of synthesized entities and bounded private states. The content/required attachments/current head/local restrictions/original receipt remain candidates within the private transaction domain. G1 partial submission, G2 actual permissions, independently stored recovery materials, G3 complete independent material recovery, and G4 limited autonomous activities are separately evaluated. All 32 scenarios have not been executed. It is not possible to consider all these cases as being within the acceptable range of availability. Similarly, situations involving repeated retries with the same ID, old recovery materials, or late successes cannot be considered as legitimate permissions. The 200 GB figure, CPU/RAM, prices and numerical values, and actual locations still require measurement. TCG alone does not provide trusted isolation for arbitrary kernels. The D04 limitation still applies.

H1 §5.3 provides two options: hierarchical narrow-range control and end-to-end process control. The former is recommended, although it has not yet been confirmed. If this option is chosen, only certain aspects of the process will be controlled; products, individual representatives, accounts, information/expenditures, or operational activities cannot be approved simultaneously. If this option is not chosen, additional constraints and specifications must be applied. The candidate status remains unchanged.

Three aspects of review, official documentation verification, and consistency checks have been completed. There were no prototype operations, device modifications, or actual data manipulations carried out during this process. Shared Baseline: H30 → H31; Integrated Design: H29 → H30. Three copies of the old shared documents remain as historical records. The Shared Baseline from H11 remains unchanged, and the existing Topic Conclusions are retained. The actual archiving process is based on the preservation of results and verification of directories for each item individually.

### D10 handoff: confirmation of the initial approach and experiment specifications (2026-11-12, H2 confirmation and specification record)

Users responded “1” to H1 §5.3 and Option 1 in the previous round of final responses. Additionally, files `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H2.md`, D10-001/B26 were created. These files merely confirm the scope of the project and the order in which it should be implemented. First, establish the G1 private status specifications. Then, bind the G2 platform data in parallel. Next, include object G3 in the process. Once the required capabilities are verified, proceed to connect it to G4. Specific products, data/accounts, values, and real-world experiments have not been approved for use in this design. Additionally, parallel design is not prohibited at all.

P50: Hierarchical organization/sequence; P51: Range/sequence details, partially confirmed. P52: Complete plan is still under consideration as a candidate. New entries include P53 regarding inputs/privileges, E0–E8, I1–I8, X01–X12, and G2-a/b/c/environment-related missing values. Q31 has been resolved in part. The total number of issues is B26/P53/Q31/R5; Q12/Q17 remain unresolved. For Q29, only B25 follows the original principle; P10’s status is still uncertain. None of the 32 items in H1, nor those refined in H2, were executed. The failure to meet the boundary conditions cannot be concealed. This domain’s transactions do not validate the effectiveness of external domains. The platform’s configurations do not reflect the actual operating mode.

Shared Baseline: H11→H12; Navigation/Register: H31→H32; Integrated Design: H30→H31. The four documents have been replaced, and the original documents are preserved for historical reference. H1 and other related topics have been preserved as originally written; no fictitious content has been created. D03/D05/D07 has been completed. In the next round, we will continue to follow the minimum operation/result/state contract outlined in H2 §5.3, along with the binding of data to G2-a. No further inquiries regarding Route 1/2 will be conducted, and no automatic device tests will be initiated. The actual archiving process is based on the verification of individual results and directories.

### D10 handoff: the minimum operation contract and platform documentation (2026-11-12, H3 contract record)

User “Continue”. According to H2 §5.3, the file `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H3.md` was added. This round of modifications only involves refinements to P53; no new B/P/Q/R files were added. B26/P53/Q31/R5 remains unchanged. The baseline document H12 remains unchanged. H2 still originates from B26.

H3 presents five categories of main operations, stable intentions/associated permissions, separation of candidate/original operation/current head, actual submission, and sub-item results. It also includes the cancellation of operations related to the target and authentication requirements, ensuring non-duplication of queries, and the mechanisms for forgetting receipts and subsequent acceptance closures. Unknown historical data does not automatically become new operations. Old databases/new generations do not maintain current validity. The practices used in D09/H2 for limited window closures and D09/H3 for private releases continue to be adopted. No permanent global deduplication mechanisms are required. X01–X06: Corresponding to the contracted scenarios. The remaining H1/H2 scenarios remain unchanged; none of them have been executed yet.

G2-a: Organizes targets/system configurations, determines host capabilities, allocates/stores resources, establishes independent kernels. Currently, only archival conditions exist; no new measurements have been taken for target devices. The minimum contract can now be used as input for the implementation of the specified environment. Next, we need to determine the OS/version for reef-core-01, as well as the software/version used for virtualization. We should not continue using abstract tables to replace actual data, nor is it necessary to re-select the route again.

Navigate/register: H32→H33 for Integrated Design; H31→H32 for Integrated Design. The three versions are replaced to preserve the original history; existing thematic packages remain intact. After completing the three-stage review process for read-only designs and ensuring consistency, there were no issues related to device detection, account activation, or data processing operations. Actual archiving is carried out based on item-by-item verification and directory validation.

### D10 handoff: preliminary platform mapping and read-only documentation (2026-11-12, current H4)

The user answered H3's platform question with “ubuntu server 26 and vmware workstation pro 26h1.” New file `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H4.md` has been added. It is now recorded as a user report file for reef-core-01, with the original precision remaining unchanged. The complete Ubuntu version/kernel, workstation build, host OS/CPU configuration, as well as all existing settings are still under review. The outer layer, Ubuntu, does not automatically select the internal operating system for the agent. There are no new B/P/Q/R values involved in this round; the baseline H12 remains unchanged.

According to the official 26H1 announcement, Ubuntu 26.04 LTS is supported as a guest operating system. However, whether this support applies to actual user versions remains to be determined. Broadcom’s general policy regarding nested support does not include any exceptions for KVM/QEMU-based systems within Ubuntu. Therefore, this option remains a candidate that requires further verification from the vendor. It cannot be claimed to be impossible to implement technically. Details such as data facts, equipment configurations, actual acceleration modes, internal testing procedures, and isolation measures are recorded separately. For more information, refer to section H4 §3, as well as the official documents S1–S7.

In the next step, use H4 §4 to obtain the following metadata for the target VM: os-release, current kernel/architecture, lscpu, /dev/kvm, as well as memory details. Additionally, configure the settings related to the host OS and existing products/VMs. All of these are data-related tasks. By default, they do not involve eliminating errors, installing components, changing settings, or attempting to start the system. The local submission of G1 does not require confirmation from KVM first. G2-a was only partially carried out, while G2-b/c and other runtime verifications were not performed.

Amend §5 and register P06 to still list route B26 as a candidate for deletion. The D09 section will no longer repeat the expired global total. Navigation/register: H33→H34; Integrated Design: H32→H33. The three versions are replaced, and the original text is fully preserved for historical reference; H1—H3 and other related topics remain unchanged. The actual archiving process is based on the verification of individual results and directories.

### D10 handoff: platform constraints and alternative Habitat approaches (2026-11-12, H5)

The user explicitly chose to keep Windows VBS and Memory Integrity. This adds D10-002/B27. The current host operating system is Windows 11 Pro 25H2, build 26200.9974. The user has confirmed that the processor used is a Ryzen 7 9800X3D. PowerShell reports that HypervisorPresent=True, VBS status=2, and SecurityServicesRunning={2} (Memory Integrity is currently running). The firmware virtualization feature is also enabled. The Ubuntu guest runs 26.04.1 LTS, kernel 7.0.0-43-generic, on x86\_64. It has 4 vCPUs, 8 GB of configured memory, a 200 GB virtual disk, and no `/dev/kvm`. When an attempt was made to enable nested AMD-V/RVI in VMware, VMware reported that the current platform did not support it.

In the current Workstation Host VBS mode, nested KVM/Firecracker is not considered as an available path. P54 compares Hyper-V L0, standalone Linux/KVM hosts, QEMU TCG, and conventional containers. Standalone Linux/KVM hosts are a priority for further research, but no specific decisions have been made regarding migration or procurement. The ability of Hyper-V’s AMD Ryzen/Windows 11 to support nested virtualization cannot be directly applied to Ubuntu-based KVM systems. TCG only provides functional emulation, while containers operate in user mode. Neither of these solutions can replace B07 effectively. B16 still requires that the Core and Agent be located on the same external VM. Whether the entire external VM needs to be migrated or the Production Agent should be split separately depends on the specific circumstances.

G1 does not rely on KVM and can continue to be adapted within the current Ubuntu virtual machine. G2-b/c, G3/G4 have not undergone runtime verification. No changes were made to any host/guest settings, software installations, new VMs, or VBS/HVCI instances. Next, it is necessary to investigate the build of the workstation, the read-only availability of Hyper-V, whether there is already a second Linux/KVM physical host available, and the supported composite directories/filesystems allowed by G1.

## H36 change log (D10/H6)

The user has permanently set the Hypervisor startup policy of the current Windows host to off. Screenshots from Ubuntu guest operating system confirm that `svm`, AMD-V, and `/dev/kvm` are indeed activated. New constraint D10-003/B28 has been added, replacing the current constraints for host VBS/HVCI associated with B27. P54/Q03/Q31 have also been updated. The current route has reached a state where the minimum prerequisites for entering G2-b are met, but the actual activation has not taken place. In contrast, G2-c/G3/G4 remain unpassed.

## H79 documentation reconciliation

This revision links existing reports for D10/H28, H40's isolated-copy retry, the enrolled private-rule revision, native capability checks and the bounded task lifecycle. The register maintains the single current evidence index; integrated design H64 records the composition boundary. Shared baseline H20 and totals B35/P58/Q34/R5 are unchanged. No experiment was rerun and no new design principle or runtime authority is established by this documentation update. Earlier partial and failed results retain their original scope.

## H96 birth requests, storage, retention, and stage recording (D01/H7)

Michael confirmed on 2026-12-07 the first-version birth-request contract and clarified the reviewer-note rules the same day. A birth request requires a unique stable `request_id` (reused for idempotent retries; altered inputs under the same ID are rejected as a conflict), system-authenticated requester identity (the named human), and explicit `create_member` intent; optional fields are an initial display name (mutable after birth), a brief non-binding initial note, and a brief reviewer note (attached at submission only; approval or rejection does not add a post-submission note body); fixed goals/personality, model or API-credential selection, and copy/fork parameters are excluded. First-version requests use Core's default baseline resource envelope with finite-resource disclosure instead of per-request manual numbers. Non-private management metadata (presence/digest only of any initial note and reviewer note) is separated from both the private initial-note body (which enters only the new member's private starting state at commit) and the human-only private/restricted reviewer-note body (readable/writable only by the named human, handled by Core strictly for entrusted local storage and display under B19, never entering the new member's starting state); neither note body ever appears in stage logs or Core reminder emails. Access is restricted to the named human and Core, with Laya reading non-private metadata only (never either note body) and neither the newly born member nor other existing members able to view birth-request records or reviewer-note bodies. Core stores birth requests durably on local storage inside the outer VM alongside Core's lifecycle records, separated from member private stores, without choosing a database engine; completed non-private workflow records are retained indefinitely until a human explicitly deletes them, committed human-only reviewer-note bodies are retained in Core's local restricted storage until the named human deletes them, and both private initial-note drafts and reviewer-note bodies on `withdrawn` or `rejected` requests are discarded immediately. Requests move through five states (`submitted`, `queued`, `committed`, `withdrawn`, `rejected`) in a two-step workflow (human submission with precheck and queuing, then explicit named-human approval/commit trigger, commit re-check, and Core's atomic commit) over one global birth queue with serial final commits; voluntary withdrawal is allowed before commit and queued requests cannot be edited in place. Once a ready queued birth waits 24 hours unapproved and unwithdrawn, Core sends the fixed-format reminder email starting the 7-day B53 clock (while mailbox setup remains paused, no email is sent and the clock does not start); an in-REEF action or email reply stops the clock only, while formal REEF approval is required to commit. When Laya is unavailable, Core's deterministic rule checks run precheck and commit re-check without skipping checks and log fallback usage explicitly. Each request keeps its current state plus an append-only non-private stage event log disclosing roles separately per B39 (logging presence/digest only of notes and clearance on withdrawal/rejection). These rules refine human-submitted birth inside B48 while leaving outbound reminder email in the paused mailbox gap. [D01/H7](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H7.md) states B56–B60. The [previous shared documents](Historical_Archive/D01_H7_Previous_Shared_Documents.zip) retain guide H95, baseline H25, register H95, and integrated design H79.

## H95 named-human unavailability (D01/H6)

Michael ruled on 2026-12-07 that the first version has no backup human and no successor human. When the named human is unavailable, member creation and termination wait until he returns. No other person and no decision model take those powers. An uncommitted birth that the decision model has queued, and a termination that has finished Stage A but not Stage B, are withdrawn automatically seven days after Core sends a reminder email about that item, unless he replies. The clock starts at that send. It is not an inactivity timer inside REEF. Core sends the reminder from a dedicated REEF mailbox, only to the named human's own address, in a fixed format with no private member content. Members gain no outbound-email capability. Mailbox setup is not done and belongs to the paused credentials gap. A withdrawn Stage A leaves the member suspended until he returns and decides. That suspension is not termination: the data is not sealed and the identity is not removed. A queued birth that times out leaves the queue and is not committed. Each withdrawal record states the reason (timeout), the reminder send time, and the withdrawal time, and it contains no private content. [D01/H6](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H6.md) states B51–B55. The [previous shared documents](Historical_Archive/D01_H6_Previous_Shared_Documents.zip) retain guide H94, baseline H24, register H94, and integrated design H78.

## H94 first-version stable-operation bar (D10/H41)

Michael ruled on 2026-12-06, after D01/H5, on what "ready for stable operation" requires in the first version. [D10/H41](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md) states the must table and the defer table. The must table is the in-force lifecycle, including Laya's role. The closed automatic-stop catalog has four situations only. Retention after termination is an indefinite seal until a human deletes. Off-host proof is deferred. At H94, the read-only advisory Laya on `main` at `70a548fa0425a6e5d3ca3fb04ea20e51317fc00e` blocked the claim; on 2026-12-07, [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`) added Laya's execution interface on `main` and closed that gap. The [previous shared documents](Historical_Archive/D10_H41_Previous_Shared_Documents.zip) retain guide H93, baseline H23, register H93, and integrated design H77.

## H78 evidence update (D10/H40)

The repaired continuation `08c0869b0d12491125d2f2090f2de143` started from the preserved generation-5 rule and completed three normal B Habitats: Visit A registered two opportunities without a private write, Visit B deferred the unanswered invitation and saved generation 6, and Visit C recalled it read-only. Replay returned no claim and the 25-second quiet interval held. Archive review gives partial acceptance: the guest did not verify its saved reason, bootstrap consumption lacked expiry and identity checks, and final captures are missing. The stage summary remains `incomplete`; later postflight JSON reports 19 of 19 checks passing, but its program was not archived. The full 4 -> 5 -> 6 -> 6 sequence belongs to a separate isolated H38 copy; the real enrolled B result spans the H39 failure and H40 continuation. Attempts 1–4 are preserved separately. [D10/H40](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H40.md)

## H77 evidence update (D10/H39)

Run `6e3b08e8d9940f8cb11ab04b23a5a894` opened the H38 generation-4 state and published the authored `bounded-rest-deferral-v1` rule at generation 5. The visit then failed before registering either future opportunity because the operator-side inbox namespace could not be traversed by its evaluator account. The bootstrap grant was consumed and preserved as a failed live attempt. No invitation, deferral or recall occurred; C1 remains zero and no model request was made. [D10/H39](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H39.md)

## H37 change log (D10/H7)

The user provided SSH screenshots: `id -nG` shows `kvm`; read-write access to `/dev/kvm` is confirmed with a “yes” result. `lsmod` indicates that both `kvm_amd` and `kvm` have been loaded. QEMU/qemu-img version 10.2.1 is also installed. The user entered the QEMU monitor with a command that explicitly selected `-accel kvm`. `info kvm` returned `kvm support: enabled`, and `quit` then exited normally. The command contains the option `-S`, resulting in vCPU being paused. There is no guest OS image/ISO available, so no guest commands were executed.

There are no new cases of B/P/Q/R in this round. The status of B26/B28 remains unchanged, while P54/Q03/Q31 has been updated. The “QEMU KVM backend initialization” component for G2-b has been approved. However, the actual startup of the guest OS, execution of the independent kernel, normal/forced shutdown procedures, fault isolation/resources for G2-c, recovery processes for G3, and autonomous closed-loop mechanisms for G4 are still not completed. Shared Baseline remains unchanged at H14; Navigation/register changes from H36 to H37, Integrated Design changes from H35 to H36. The three old original documents remain as historical records.

## H38 change log (D10/H8)

The user's guest tty2 screenshot shows `uname -a` reporting the Ubuntu Server 26.04.1 Live kernel `7.0.0-30-generic`, distinct from `7.0.0-43-generic` on the outer `reef-core-01`. The `lscpu` output shows 2 vCPUs, KVM as hypervisor and full virtualization. The `free -h` output shows 1.9 GiB total, 488 MiB used, 1.4 GiB available and zero swap. The `lsblk` output lists only the ISO CD-ROM `sr0`, Live environment loop devices and a 4K `fd0`, with no persistent virtual disk visible. The user confirmed that the second screenshot of the outer environment was taken after the Guest ran `sudo poweroff`. SSH into the outer environment remained available. Uptime increased from 29 to 30 minutes, with memory holding at about 2.6 GiB used and 4.6 GiB available.

Items related to the execution of the Guest OS in G2-b mode, independent kernel operation, resource visibility, and normal shutdown have been verified. However, forced termination, processes, and remaining FDs remain untested. Therefore, G2-b is still ongoing overall. For G2-c, there is only a preliminary observation that the outer environment remained responsive while the Guest ran and shut down normally. Kernel panic, hard resource limits, unauthorized access or escape, network and shared paths, and full isolation have not been verified. B26/B28 remain unchanged; no new B/P/Q/R entries have been added. For P54/Q03/Q31, only the evidence has been updated. The Shared Baseline remains unchanged for H14; the navigation/register changes from H37 to H38, and the Integrated Design changes from H36 to H37. The three old original documents remain as historical records. D10/H1–H7 are retained. Next, we will measure the forced shutdown and residual states of QEMU under the same conditions. Then, we will evaluate the panics that occur solely within the guest’s controlled kernel environment.

## H39 change log (D10/H9)

The user's two screenshots show QEMU running with `-device pvpanic-pci -action panic=pause -no-reboot`. After the guest panic, the QEMU Monitor command `info status` returned `VM status: paused (guest-panicked)`. After that, the user executes `quit`, returning to the outer Shell environment. The command `pgrep -af reef-habitat-panic-probe-01` yields no matching results. SSH to the outer system remained available before and after the event. The `reef-core-01` kernel stayed at `7.0.0-43-generic`, uptime rose from 21 to 24 minutes, and memory stayed at about 2.6 GiB used and 4.6 GiB available.

G2-c now has positive test evidence for the subtest in which QEMU detects a guest panic notification, pauses the guest, and the outer environment remains usable. There is also positive evidence that QEMU exited after the panic and no process with the same name remained. This result does not indicate any improvement in guest system’s resistance to exploits, CPU/RAM/IO resources limitations, isolation of other devices/paths, complete removal of temporary resources associated with KVM, or recovery capabilities after a B25 failure. G2-c still fails to pass as a whole. For G2-b, the verification of individual resources/fields remains pending. B26/B28 remain unchanged; no new B/P/Q/R additions; the Shared Baseline H14 remains the same. Navigation/register H38→H39, Integrated Design H37→H38; the three copies are replaced, and the original history remains intact. D10/H1—H8 are retained.

## H40 change log (D10/H10)

The user provided screenshots of read-only cgroup/systemd checks on the outer `reef-core-01`. The cgroup filesystem is `cgroup2fs`. Available controllers include `cpuset cpu io memory hugetlb pids rdma misc dmem`. At the root, `cgroup.subtree_control` contains `cpu memory pids`. The current SSH scope is `/user.slice/user-1000.slice/session-1.scope`. The systemd version is `259.5-0ubuntu3.4`. By default, settings like `MemoryAccounting=yes` and `IOAccounting=no` are enabled. The CPU-related accounting items are not displayed in this output. For the current SSH scope, the values for `cpu.max=max 100000`, `memory.max=max`, `memory.high=max`, and `pids.max=max` are available. The value for `io.max` is not displayed.

These results confirm that cgroup v2 and the CPU/memory/pids root layer controllers are available. The I/O controller is also available, but the subtree_control mechanism is not enabled. Currently, the SSH Scope does not have an explicit limit on CPU/RAM resources or PID numbers. Therefore, such limits cannot be extrapolated to the entire system, other systemd units, or future QEMU Scopes. No Scope was created, no configuration modifications were made, and no stress tests were conducted. B26/B28 remain unchanged; no new B/P/Q/R entries have been added. For P54/Q03/Q31, only the prerequisites for resource management and verification have been updated. Shared Baseline remains unchanged at H14; Navigation/register changes from H39 to H40, Integrated Design changes from H38 to H39; Three copies of the old shared original documents are retained as historical records. Next, we need to check the properties of `user.slice/user-1000.slice/session-1.scope` at each layer of the controller architecture, as well as those related to Systemd. After that, we can design probes for these low-resource-consuming scopes.

### D03 handoff: phase 1 (2026-11-13, current H1)

During this stage, the following items were actually read: Navigation H40, Shared Baseline H14, Register H40, Integrated Design H39, as well as D01/H3, D02/H3, D04/H2, D06/H12, D08/H6, D09/H3, and D10/H10. Users have clearly confirmed each item under D03-Q01—Q23, resulting in the creation of the file `Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H1.md`. The files D03-001—D03-023 are merged into the Shared Baseline B29.

D03 has confirmed that three types of events are separated from delivery/action, self-initiated wake-up, interest recognition without automatic decay, multi-objectives and planned autonomy, invitation-based and silence rules, negotiation priority with eventual exit, autonomous activities without productivity thresholds, dynamic fair resources, limited observability, open three levels of rest, proactive assistance and optional reflection. D03 Does not specify a particular message proxy, scheduling algorithm, resource quota, API, database, or Habitat backend.

Shared Baseline from H14 to H15, Navigation/Register from H40 to H41, Integrated Design from H39 to H40; the four original documents that were replaced have been saved in `Historical_Archive/`. D01/D02/D04/D06/D08/D09/D10: These folders remain unchanged. P55–P58, Q32–Q34: These sections cover matters that have not been resolved across different topics. The scope of issues that remain unresolved under Q01/Q05/Q27/Q30/Q31 has not been closed yet. No code, devices, resources, or wake-up tests were executed; §9 scenarios all involved paper-based reviews.

The next step suggests that D07 refine their cooperation commitments. D04/D06/D09/D10 will be responsible for handling tasks related to waking up systems, managing queues, allocating resources, and implementing verification mechanisms.

### D07 handoff: phase 1 (2026-11-14, current H1)

D07 — Communication, collaboration, relationships, and public spaces. The current entry point is Topic_Conclusions/D07_Communication_and_Collaboration_H1.md (created on 2026-11-14). D07-001—010 has been confirmed by users individually and included in B30. It covers commitments and acknowledgments, withdrawals and handovers, alternative costs, automatic acceptance for initial collaborations, default first invitation deliveries, voluntary capability directory, and sharing of materials within the group. P05/P57/Q32 issues have been partially resolved. Relationships between records, other uses of Commons, concurrency and duplicate deliveries, changes in rights over the data, and runtime verification remain to be addressed. The current version of the shared file is Design Guide H42, Shared Baseline H16, Decision Register H42, and Integrated Design H41.

### D07 handoff: consolidated decisions (2026-11-15, H3)

H3 records D07-012–026. H1 and H2 retain the sources for D07-001–011. B31 incorporates H2–H3. At that handoff the guide and register were H44, the shared baseline H17 and the integrated design H42.

### D06 handoff for ordinary inboxes and invitation records (2026-11-15, H13)

D06-005/B32 confirms that ordinary inboxes use one shared pool. A sleeping Agent’s empty inbox may refuse its first ordinary invitation. Existing queued entries keep their terms. D06-006/B32 keeps the original evidence end point in a dispute. A longer hold requires separate authority, funding and capacity. Only disposition permitted by the original terms can proceed at expiry. The pool regains space when storage is actually released. H13 proposes admission accounting, separate windows for payload and decision evidence, and recovery checks for outstanding charges against the pool. D09 owns the recording and query mechanism. D10 owns runtime validation. See [D06/H13](Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H13.md).

### D09 handoff for invitation decisions and queries (2026-11-15, H4)

H4 proposes that the invitation identify the decision place before anyone acts. Its verifiable result may survive in an authorized party’s receipt. The receiving inbox records delivery separately. The proposal specifies which result each party may query and when the answer must remain unknown or disputed. D10 receives the race, access, loss and expiry cases for validation. See [D09/H4](Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md).

### D10 handoff for a lost acceptance reply (2026-11-15, H11)

In [D10/H11](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H11.md), A times out after B’s valid acceptance commits. The specification tells a tester what each caller can establish, including after a grant lapses or evidence expires. It defines pass criteria for replies, disclosure and read-only behavior. Execution and gate assessment remain pending.

### D10 handoff for the synthetic SSH run (2026-11-15, H12)

After the acceptance committed, the remote synthetic service returned the original commitment on lookup. Interrupting the writer before commit left the offer open. [D10/H12](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H12.md) records the actual replies, access checks and state comparisons.

### D10 handoff for stale invitation snapshots (2026-11-15, H13)

On reef the original synthetic service treated the old snapshot as open and admitted a replacement. H13’s separate checkpoint detected the missing decision and held writes. A surviving receipt restored the original C1. In the lost-receipt control, the service continued reporting an unknown outcome after restart. [D10/H13](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H13.md)

### D10 handoff for a checkpoint outside reef (2026-11-15, H14)

After both in-VM files rolled back to generation 0, the Windows host still held generation 1. The synthetic service returned an unknown decision and blocked replacement. B’s original receipt restored C1 and allowed a new admission. During the host checkpoint outage, even a valid receipt left writes on hold. [D10/H14](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H14.md)

### D10 handoff for a disconnect during acceptance (2026-11-15, H15)

Both SSH tunnel cuts left the external reservation pending at generation 0 and held replacement. After reconnection, the post-commit evidence confirmed one C1 and rejected replacement; I3 was then queued once. In the pre-commit control, the settled rollback established that the original attempt had not committed. Only then did replacement by I2 succeed, with zero commitments. Both branches stayed unresolved when attempt evidence was withheld. [D10/H15](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H15.md)

### D10 handoff for a lost checkpoint confirmation reply (2026-11-15, H16)

Windows had already confirmed C1 when its reply was lost. After reconnection, recovery read the confirmed state and repaired the guest checkpoint. In the control, the link dropped after the final reservation recheck had succeeded. The original writer then committed C1 locally. Recovery confirmed that decision with Windows. In both histories, replacement stayed blocked through reconciliation and a separate I3 was admitted once. [D10/H16](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H16.md)

### D10 handoff for writer termination during acceptance (2026-11-15, H17)

After the precommit process kill, recovery found zero commitments and no completed rollback record. It left the original result unknown, and replacement and fresh admission stayed blocked. After the postcommit kill, the surviving receipt identified C1, recovery finished the reservation, replacement did not take effect, and I3 was admitted once. [D10/H17](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H17.md)

### D10 handoff for durable evidence of noncommit (2026-11-15, H18)

With the original evidence present, recovery established that I1 had not committed and released the Windows reservation at generation 0. A fresh replacement admitted I2 once. With the manifest withheld, recovery kept the outcome unknown and the same reservation blocked replacement. [D10/H18](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H18.md)

### D10 handoff for rollback under an outstanding reservation (2026-11-15, H19)

An independent reader verified C1 before the guest returned to its own precommit snapshot. The restarted H18 service classified both that history and the genuinely uncommitted control as uncommitted. In each case Windows released the reservation and I2 replaced I1 once. In the rolled-back history the replacement displaced a previously committed acceptance. [D10/H19](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H19.md)

### D10 handoff for a decision held outside reef (2026-11-15, H20)

The Windows witness retained the original signed receipt across guest rollback. Recovery restored C1 and replacement failed. In the control, recovery sealed the undecided reservation as aborted before allowing I2 once. [D10/H20](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H20.md)

### D10 handoff for writer termination around the Windows decision (2026-11-15, H21)

Both writers died before their guest transaction committed. Where Windows had recorded the decision, recovery installed the original signed receipt and the only C1. Replacement failed, and a fresh I3 entered once. Where Windows was still undecided, recovery sealed the abort and released the reservation. A delayed commit was refused and one I2 replaced I1. [D10/H21](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H21.md)

### D10 handoff for witness termination during the acceptance decision (2026-11-15, H22)

The Windows witness died before answering reef in both runs. After it reopened the same database, recovery verified the signed decision and wrote C1 once where Windows had committed. Replacement remained blocked. In the pre-write control, recovery sealed the undecided reservation as aborted and released it. I2 replaced I1 once. [D10/H22](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H22.md)

### D10 handoff for witness termination around SQLite commit (2026-11-15, H23)

The witness saw its own updated commit decision and signed receipt before its SQLite transaction committed. An independent reader still saw the original undecided reservation. After termination, the reopened database retained that undecided record. Recovery sealed an abort and allowed one I2 replacement. In the postcommit control the signed decision survived, recovery wrote C1 once and I1→I2 remained blocked. [D10/H23](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H23.md)

### D10 handoff for witness termination at rollback journal deletion (2026-11-15, H24)

With the rollback journal present, SQLite restored the original undecided reservation even though the main file already contained the signed C1 decision. Recovery sealed the abort and allowed one replacement. After deletion, the signed decision survived. Recovery wrote one C1 and kept I1 accepted. [D10/H24](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H24.md)

### D10 handoff for witness termination during hot-journal playback (2026-11-15, H26)

Starting from H24's pre-deletion scene, four native writes restored the original pages, ending with page 1. A second forced termination occurred before database sync in one branch and after successful sync but before journal deletion in the control. The next uninstrumented witness reopened the original undecided reservation in both branches. Recovery returned “Original acceptance did not commit.”, sealed the abort and released at generation 0. A delayed commit was rejected and one I2 replaced I1 with zero commitments or receipts. All 66 cases and 184 assertions passed. The available local basis was H24; no H25 package was present. [D10/H26](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H26.md)

## H90 memory-design update (D02/H4, 2026-12-02)

[D02/H4](Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H4.md) records the user's explicit choice of member-selected memory as D02-002/B36. Conversation history has a finite context role, and recovery operation records have a separate purpose. P21/Q18 are partially resolved only for this default. P22-P25/P28 and Q19/Q22/Q23 remain open.

The next design step is to compare a general record with structured current views against a fixed type schema, and refine the candidate member-memory interface and validation across brain generations. Neither alternative, automatic extraction, specific retention durations nor runtime code has been approved by this choice. The [previous shared-document ZIP](Historical_Archive/D02_H4_Previous_Shared_Documents.zip) preserves all four original files byte for byte at their original repository paths, with a source and digest manifest. Their relative links are unchanged; to follow them, extract the files at those paths in a checkout of the source commit. Existing experimental verdicts are unchanged.

## H91 Core resource design update

The user selected a decision model inside Core, without member identity, and then required open-source weights and local deployment. [D09/H5](Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H5.md) develops a candidate scheduling interface, feasible-plan selection, bounded automatic adjustment, local model evaluation and original-operation recovery. It uses the supplied four-processor, 8 GB VM configuration as a CPU-oriented planning constraint, not measured available capacity. P40/P56 and Q05/Q34 remain open; baseline H21 and integrated design H75 remain unchanged.

## H92 creation and termination authority (D01/H4, 2026-12-06)

[D01/H4](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H4.md) records Michael's rulings that, for now, only a human member may create a member, and that only a human may terminate a member. An existing member may not initiate another member's birth. A member may not apply to end itself. D01-002 revises B04, which had said Agent birth uses `both`. D01-003 revises B06, which had said termination authority is `hybrid` and that an Agent may choose termination. The earlier confirmations remain in the preserved H21 baseline and H91 register.

Stopping execution, suspension, and isolation stay separate from formal identity termination. At H92, infrastructure could still stop execution in specified cases. That stop is not identity termination or deletion of private data. B43 in the H93 section below replaces that stop description. The H94 section above closes the catalog. Those examples are not that catalog. B17, B21, B22, and B08 keep their existing scope, except that B43 removes human review from the three emergency-stop paths. At H92, birth and termination procedures, including commit, verification, withdrawal, and data handling, remained open. The H93 section below records those rulings. The [previous shared-document ZIP](Historical_Archive/D01_H4_Previous_Shared_Documents.zip) preserves guide H91, baseline H21, register H91, and integrated design H75 byte for byte, with a source and digest manifest.

## H93 lifecycle rulings and Laya's authority (D01/H5, D09/H6, 2026-12-06)

[D01/H5](Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md) records Michael's rulings on birth, creator rights, termination, data, emergency stop, concurrency, copies, and total state loss. [D09/H6](Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md) records Laya's authority. B37–B47 are the new baseline entries. Counts are B47/P58/Q34/R5.

Birth is the atomic commit of the identity record and the minimum starting state. First cognition is afterward and is not birth. Creator rights end at commit. One named human, currently Michael, decides termination. The procedure has two stages and no waiting period. The default record is minimal and has no private content. Data is sealed by default, with no automatic deletion. A member may request an emergency stop, suspension, or isolation of itself or of another member. Laya may approve that request, and Core executes it with no human review. The named human's stop is executed immediately. Core may also auto-execute a short fixed trigger list, with no human review. Stopping is never termination. Lifecycle operations for one member are serialized, and Laya may re-check at commit but can only block or defer. The first version does not copy or fork members. Total state loss does not end the member and is not a new birth.

Laya may manage, allocate, and approve in many situations. Core executes those decisions directly, with no human approval step. Laya can never create a member, terminate a member, delete member data, or authorize copies. The deterministic fallback remains. At H93/H94, `main` still treated Laya as read-only advisory and blocked the first-version bar; on 2026-12-07, [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`) added Laya's execution interface on `main` and closed that gap. The H93 text left off-host proof and retention periods open, and it did not name the automatic-stop items. [D10/H41](Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md) defers off-host proof, decides indefinite seal until a human deletes, and closes the catalog at four situations. A member may request a stop of another member; that question is closed.

The [previous shared-document ZIP](Historical_Archive/D01_H5_Previous_Shared_Documents.zip) preserves guide H92, baseline H22, register H92, and integrated design H76 byte for byte, with a source and digest manifest.
