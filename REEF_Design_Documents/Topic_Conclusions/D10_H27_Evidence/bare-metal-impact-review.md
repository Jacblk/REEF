# Bare-metal deployment impact review

**Read-only analysis · not a decision · no B/P/Q/R entry is added, removed, or renumbered**

> **Correction (same day).** The user clarified that the first VM design was for development convenience and that Agents may create child VMs. This review therefore does **not** treat “no hypervisor” as forbidding inner KVM/microVMs. B07/B12 are not hard limitations; B16/B28 are stale wording/validation paths, not architecture rewrites. The remaining hard limits are machine-level failure domains.

Premise under review: REEF is deployed with reef running directly on **one bare-metal physical machine**, with no hypervisor below reef, no separate witness host, and **Agent-created child VMs allowed** for Habitats. This review records which designs must be rewritten, which confirmed text needs explicit user restatement, and which parts remain valid. It does not edit the baseline, register, or integrated design.

## 1. Key finding

The H14–H26 “external” witness was never on a second machine. It ran as a Windows process on the **host layer of the same physical machine**, outside the Ubuntu guest but inside the same chassis, power supply, disk controller and site:

- H14: “This run used the Windows host that houses the VM” ([D10/H14:52](../D10_Validation_Feasibility_and_Initial_Scope_H14.md)).
- H24/H26: the witness SQLite database lived on the Windows host's NTFS volume while reef was reached over SSH ([D10/H24:9](../D10_Validation_Feasibility_and_Initial_Scope_H24.md), [D10/H26:9](../D10_Validation_Feasibility_and_Initial_Scope_H26.md)).

That is **layer independence**, not **machine independence**. Bare metal removes the layer. Therefore the witness/checkpoint architecture cannot simply be moved onto the same machine and retain its meaning.

## 2. Verdict table

| Design | Verdict on one bare-metal machine | Direction |
| --- | --- | --- |
| External witness / independent decision record (H14–H26, H27) | **Cannot be retained as an independent failure domain** | Remove it, or use an off-machine service/medium; otherwise local-only recovery with `unknown` |
| H27 physical power-cut experiment | **Cannot run as written** | Needs an external PDU/IPMI/controller and an external observer; a same-machine process cannot observe its own power loss |
| B25 host-loss recovery class | **Partly unsatisfiable without off-machine media or a remote service** | Declare which objects are protected against machine loss; otherwise narrow the failure scope |
| D09/H2 negative proof after whole-machine restore | **Unprovable locally** | A definite negative requires complete coverage and closed write paths; after a whole-machine restore, return `unknown` |
| D06/H9 “local recovery” tier | **Premise fails** | It assumes the external environment remains functional; on one machine the external environment is the failed unit |
| VM snapshot/rollback mechanisms (H13/H14/H19) | **No hypervisor snapshot exists** | Use filesystem/LVM snapshots or external images; they do not restore firmware, NVRAM, disk health, or the machine |
| B16 “single outer virtual machine” | **Stale wording, not an architecture rewrite** | Restate as a single physical host and its host OS; B16 already leaves nested VMs/microVMs open |
| B28 VMware → Ubuntu → KVM path | **Stale validation path, not an architecture rewrite** | VMware was a development convenience; replace the G2 platform evidence and retire/restate the path |
| B26 G2 platform binding | **Sequence survives; binding is stale** | Re-take bare-metal CPU/KVM/cgroup/storage evidence |
| B19 trust disclosure | **Needs rewording** | The privileged party is console/firmware/disk-removal access, not a hypervisor administrator |
| B07/B12 independent kernel isolation | **Remains valid** | Agents may create child VMs; the host kernel plus KVM/microVMs can isolate Habitats. No architecture rewrite is required by the bare-metal premise. |
| B22–B24, B29–B32, B17/B18/B20/B21 | **Remain valid** | Host-topology-independent |
| H18–H26 protocol state machine | **Remains valid** | Claim, terminal decision, generation finish, signed receipt, write fencing; only its evidence placement changes |

## 3. Hard impossibilities on one machine

### 3.1 Independent witness for machine power loss

A witness in the same chassis shares the power supply, disk controller, page cache, kernel and site. A power cut removes both the decision store and the caller. D06/H9 already states that one facility does not create two independent failure domains ([D06/H9:71](../D06_Resources_Storage_Costs_and_Recovery_H9.md)).

Consequence: H20–H26 cannot be re-hosted locally and still prove the same property. The protocol can be kept; the claim of independence cannot.

### 3.2 Recovery of the running system after loss of the original host

B25 requires copies and indispensable material “outside the original host” for objects protected against host loss ([01_Shared_Baseline:42](../../01_Shared_Baseline.md)). D06/H9 rejects another disk in the same host as independent ([D06/H9:53](../D06_Resources_Storage_Costs_and_Recovery_H9.md)).

External media can preserve data, but it does not provide a running machine. Without a second execution host, “recovery from loss of the original host” is data recovery followed by repair/replacement, not automatic service recovery. With only internal disks, the host-loss class is empty.

### 3.3 Physical power-cut experiment

A single machine cannot cut its own power and simultaneously observe the boundary, record the hypervisor/PDU receipt, and run recovery. The H27 plan's only accepted fault action was `vmrun ... stop <vmx> hard` ([new-witness-vm-plan.md:83](../D10_H27_Evidence/new-witness-vm-plan.md)); that action no longer exists. A physical H27 needs an external PDU/IPMI/controller, an external observer, and a restart path. Without them, only process-crash or software-fault tests are possible, and they must not be labeled power-loss tests.

### 3.4 Definite negative after a whole-machine restore

D09/H2 requires a closed acceptance window, complete coverage, all write paths rejecting late arrivals, and evidence that the original operation was not accepted before a definite negative can be stated ([D09/H2 §3.6](../D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md)). It also says the hash chain cannot detect unknown portions where all evidence was lost.

On one machine, a whole-machine restore can lose the very evidence needed to distinguish “never committed” from “committed then lost.” H19 already demonstrated the false-noncommit failure under a local restore ([D10/H19](../D10_Validation_Feasibility_and_Initial_Scope_H19.md)). The only honest reply after an uncovered whole-machine event is **outcome unknown**, with writes held.

### 3.5 VM snapshot and rollback

There is no hypervisor snapshot below the bare-metal OS. A filesystem or LVM snapshot remains on the same disk set and dies with the disk. An external image restores bytes, not firmware settings, NVRAM boot order, disk health, CPU or PSU. D06/H9 already excludes the original volume/media loss from local recovery ([D06/H9:49](../D06_Resources_Storage_Costs_and_Recovery_H9.md)).

Consequence: H13/H14/H19's restore mechanics cannot be reused as “machine recovery.” They can be adapted to filesystem snapshots or external images, but the evidence must state what is not restored.

### 3.6 The “local recovery” tier

D06/H9 defines local recovery as surviving single-process or internal-environment failure while “the external environment remains functional and can be restarted” ([D06/H9:49](../D06_Resources_Storage_Costs_and_Recovery_H9.md)). On one machine, the external environment is the failed unit. The tier collapses into machine recovery and needs a new definition.

### 3.7 Independent media and custody

D06/H9 defines independence by failure scope: another directory, partition, or disk in the same host is not independent ([D06/H9:53](../D06_Resources_Storage_Costs_and_Recovery_H9.md)). With only internal disks, evidence custody ends when the machine is powered off, seized, or broken. External media taken off the machine, or a remote service, is required for machine-loss survival.

### 3.8 Child VMs: what they solve and what they do not

B07 gives an Agent full self-modification including its own kernel, with isolation required ([01_Shared_Baseline:18](../../01_Shared_Baseline.md)); B12 lets an Agent choose an OS ([01_Shared_Baseline:34](../../01_Shared_Baseline.md)). D04/H2 says ordinary containers are not a substitute for an independent kernel ([D04/H2:51-53](../D04_Habitat_and_the_Execution_Environment_H2.md)).

The clarified premise allows Agents to create child VMs on the bare-metal host. That satisfies the independent-kernel requirement: KVM/microVMs can provide the guest boundary, and B16 already leaves “internal containers, nested VMs/microVMs, the backend” open ([01_Shared_Baseline:36](../../01_Shared_Baseline.md)).

A child VM does **not** solve the machine-level problem. It still shares the chassis, power supply, disk controller and site with reef. It can help with guest rollback, kernel isolation and per-Habitat snapshots; it cannot act as an independent witness for a power loss that kills the host. The remaining hard limits are failure-domain limits, not habitat-creation limits.

### 3.9 Protocol consequence: four failure modes and three recovery states

The H20–H26 state machine remains useful locally, but its evidence claim must be tied to a named failure mode:

| Failure mode | What survives | Honest recovery result |
| --- | --- | --- |
| **F1** process/OS crash or power loss with intact local storage | SQLite database and journal, no external receipt | If the decision row and signed receipt are intact: `committed`, install/return exactly one C1. If the record is open and coverage is complete: `open`. If the record is missing or incomplete: `unknown`, hold writes. |
| **F2** torn or lost local writes | Damaged or incomplete database/journal | `unknown`; hold writes. Never infer abort from a missing row or a failed read. |
| **F3** restore/rollback of the local store | A state that may predate a committed C1 | `unknown`. A local marker, counter or generation can be restored away with the store; H19 demonstrated the false-noncommit failure. |
| **F4** whole-machine loss | Runtime and local evidence gone | Only evidence that left the machine can prove the outcome. Otherwise the result is lost/`unknown`; there is no local observer to run recovery. |

Local-only rules:

- **Absence is not abort.** An abort requires a prepared proof that was durable before the commit attempt; otherwise the answer is `unknown`.
- **A signed receipt is independent evidence only if it left the machine or is held by A/B.** The witness's own copy dies with the machine; H22/H23/H24/H26 recorded zero response bytes, so those histories had no external receipt.
- **The delayed-commit 409 is witness-dependent.** Without the witness, a local-only recovery cannot rely on the witness's final `aborted` state; it must fence and report `unknown`.
- **Local DB rows can be at-most-once; external effects cannot.** Notifications, payments, work starts and data grants need an idempotent receiver or external deduplication if their at-most-once property matters.
- **Local-only recovery preserves safety, not independent proof.** It can freeze writes and enforce one effective transition, but it cannot prove commit, abort, replacement or receipt uniqueness after F3/F4 without external evidence.

## 4. Confirmed text that only the user can restate

| Item | Current text | Why it cannot stay literal |
| --- | --- | --- |
| B16 | Core and Agents are hosted in “a single outer virtual machine” ([01_Shared_Baseline:36](../../01_Shared_Baseline.md)) | “Outer VM” was a development-convenience wording; the intent survives as “single physical host and its host OS.” B16 already allows nested VMs/microVMs, so the habitat model is not invalidated. |
| B28 | Continue the “VMware → Ubuntu → KVM” path ([01_Shared_Baseline:52](../../01_Shared_Baseline.md)) | VMware was the development/validation vehicle, not a core architecture dependency. The path is stale; the platform evidence must be re-taken. |
| B25 | Copies “outside the original host” for host-loss protection ([01_Shared_Baseline:42](../../01_Shared_Baseline.md)) | The target survives, but the host-loss class now needs off-machine media or a remote service; the scope must be declared |
| B19 | Disclose trust assumptions for the outer VM and its most privileged operators ([01_Shared_Baseline:23](../../01_Shared_Baseline.md)) | The privileged party becomes console, firmware and disk-removal access |
| B26 | Retain the single outer VM constraint ([01_Shared_Baseline:51](../../01_Shared_Baseline.md)) | The sequence survives; the platform binding must be restated |

No baseline edit is made by this review. These require explicit user decisions and, if adopted, normal register/baseline supersession.

## 5. What must be rewritten

1. **External-decision architecture (H13–H26).** Replace “a second machine decides” with an explicit failure-scope declaration per decision:
   - process crash with intact local storage;
   - whole-machine power loss with intact local storage;
   - whole-machine restore/rollback;
   - machine/media loss.
   Keep the state machine; delete any claim of independence across machine loss unless an off-machine anchor exists.

2. **H27.** The original witness VM experiment and the proposed local power-cut variant both need a new fault-injection design. Without an external PDU/controller, H27 cannot test bare-metal power loss. The protocol can be tested locally for SQLite recovery, but the result is not a physical power-loss result.

3. **D09/H2 negative proof.** Make “whole-machine restore ⇒ unknown” explicit. A definite negative is allowed only for a named object, place, window and write-path closure with complete evidence.

4. **D06/H9 placement table and local-recovery tier.** Replace “outer VM / virtual disk” with “machine, local volumes and site.” State which objects have off-machine protection and which are local-scope only.

5. **D04/H2 failure split.** Inner-guest failure, host-OS failure, and machine-and-media failure become three levels; the “host side” recovery actor must be named as off-machine or declared unavailable.

6. **D10 G2/G3.** VMware-specific platform evidence is historical. Re-take CPU/KVM/cgroup/storage evidence on bare metal. G3 requires an off-machine medium and a physical recovery drill; none exists yet.

7. **B19/B21 physical-access disclosure.** Name console, firmware and disk-removal access. Physical seizure or access can void the evidence boundary.

## 6. What remains valid

- **Protocol invariants:** at-most-once effect, original claim binding, terminal decision, generation finish, signed receipt verification, write fencing, conservative `unknown`.
- **B22–B24:** resource accounting, custody end point, term-stable admission. Placement wording changes, authority logic does not.
- **B29–B32:** autonomy, invitation acceptance, shared inbox pool, evidence end point. No host-topology dependency.
- **B17, B18, B20, B21:** finality, startup permission, governance authority, limited intervention. Physical-access disclosure needs expansion, not replacement.
- **B07/B12 and Agent-created child VMs:** independent-kernel isolation remains satisfiable through KVM/microVMs. The bare-metal premise does not invalidate the habitat model.
- **D09/H4 query contract:** per-fact replies and access checks remain valid. The evidence source may be local; after a whole-machine event it may only support `unknown`.
- **H18–H26 state machine:** claim, undecided reservation, terminal decision, finish-at-generation. What fails is the evidence placement, not the state machine.

## 7. Out of scope but must be declared unproven

- Power quality, UPS, PDU, ATS, generator.
- Disk failure, SMART/RAID/ECC, media durability, controller cache.
- Backups: medium, location, schedule, verification, restore drill.
- Physical access, theft, seizure, firmware tampering.
- Boot/clock continuity after power loss.
- Infrastructure monitoring and maintenance windows.
- Site loss, fire, flood.
- Evidence custody across power-off, seizure or machine replacement.

None of these has a confirmed design. They must not be implied by “single machine” or by the existing VM experiments.

## 8. Ambiguities requiring a user decision

1. **Child-VM placement** — may Agents create child VMs only on the same physical host, or also on other physical hosts? Same-host child VMs preserve kernel isolation but do not provide machine-level witness or recovery independence.
2. **Off-machine media/service** — is external USB/network storage or a remote service permitted? The answer decides whether B25's host-loss class is empty or merely unimplemented.
3. **Single machine as final deployment or first prototype** — the answer decides whether B16 is permanently superseded or only scoped for the first deployment.

### Impact of the earlier over-reading

The first version of this review treated “no hypervisor” as possibly forbidding inner KVM/microVMs. That was too broad. The correction has three effects:

- **B07/B12 are restored to “remains valid.”** Agents may create child VMs; the habitat isolation model is not invalidated.
- **B16/B28 are downgraded from architecture rewrites to wording/validation restatements.** B16's “outer VM” was development convenience; B28's VMware path was a development/validation vehicle. Neither is a core architecture dependency.
- **The remaining hard limits are unchanged.** A child VM on the same chassis still shares power, disk controller and site; it does not make the witness independent for machine power loss, does not satisfy B25's host-loss class without off-machine media, and does not let a single machine observe its own physical power cut.

No irreversible change was made: the baseline, register and integrated design were not edited; no H27 experiment ran; no witness was started; no VM was created; the aborted Windows desktop preparation was reverted. The only correction needed is this review and the superseded notes on the witness plan.

## 9. Recommended sequence

1. Record the corrected premise: single bare-metal host, child VMs allowed; do not edit B16/B25/B28 yet.
2. Decide the remaining placement/media ambiguities above.
3. Rewrite the external-decision/failure-scope design and H27 fault injection.
4. Restate B16/B28/B25/B19/B26 with explicit user confirmation.
5. Re-run G2 platform evidence and define G3's off-machine recovery drill.
6. Only then update the guide, register, baseline and integrated design, preserving H61/H59 historical copies.

## 10. Sources

Primary documents: [00_Design_Guide](../../00_Design_Guide.md) H61; [01_Shared_Baseline](../../01_Shared_Baseline.md) H18; [02_Decision_Register](../../02_Decision_Register.md) H61; [03_Integrated_Design](../../03_Integrated_Design.md) H59; [D04/H2](../D04_Habitat_and_the_Execution_Environment_H2.md); [D06/H9](../D06_Resources_Storage_Costs_and_Recovery_H9.md), [H10](../D06_Resources_Storage_Costs_and_Recovery_H10.md), [H13](../D06_Resources_Storage_Costs_and_Recovery_H13.md); [D08/H6](../D08_Security_Permissions_Privacy_and_Governance_H6.md); [D09/H2](../D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md), [H4](../D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md); [D10/H14](../D10_Validation_Feasibility_and_Initial_Scope_H14.md), [H19](../D10_Validation_Feasibility_and_Initial_Scope_H19.md), [H20](../D10_Validation_Feasibility_and_Initial_Scope_H20.md), [H24](../D10_Validation_Feasibility_and_Initial_Scope_H24.md), [H26](../D10_Validation_Feasibility_and_Initial_Scope_H26.md), [H27](../D10_Validation_Feasibility_and_Initial_Scope_H27.md), and the [H27 witness plan](../D10_H27_Evidence/new-witness-vm-plan.md).
