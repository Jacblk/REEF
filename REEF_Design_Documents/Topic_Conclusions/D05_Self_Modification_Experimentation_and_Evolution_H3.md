# REEF | D05 Self-modification, experimentation and evolution

**Handoff H3 · November 16, 2026 (New York) · Two confirmed recovery principles**

## 1. Question addressed

Agent A adopted guest kernel K2, recorded its latest memory M8 and accepted an invitation. K2 has stopped responding. K1, the earlier kernel and its associated software, can boot but cannot read M8. What may the outside executor do while A is unavailable, and when may a compatible representation become current? K1 and K2 denote guest versions in this example. M7 is an earlier memory version that lacks the latest experience.

H3 starts from D05/H1 §§3–5 and the case left open in D05/H2 §5. The archive at entry was guide H63, shared baseline H19, decision register H63 and integrated design H61. H1 describes the overall modification transaction. H2 records B33, the Agent's right to undertake a specified risk to its own private state. [First-stage contract](D05_Self_Modification_Experimentation_and_Evolution_H1.md) · [D05/H2](D05_Self_Modification_Experimentation_and_Evolution_H2.md)

## 2. Decisions explicitly confirmed by the user

| Decision | Confirmed scope | Basis |
| --- | --- | --- |
| **D05-002 / B34. Separate grants to stop and start** | A may give an outside executor separate advance grants to stop K2 and boot the specified K1 in isolation. While A is unavailable, the executor may stop K2 after verifying the agreed fault trigger, target and current stop grant. It may boot K1 only after it verifies K2's exit and the applicable start grant. K1 starts with private memory detached and no authority to represent A externally. | The user selected “允许分别预授权停止 K2、启动隔离 K1” (allow separate advance grants to stop K2 and start isolated K1). |
| **D05-003 / B35. Convert separately and select conditionally** | When K1 cannot read M8, A may authorize conversion alongside the preserved M8 using a specified tool, processing scope and validation criteria. The compatible version may become current in the private store only after validation passes and an explicit switch grant applies. M8 is preserved through the switch. External action requires its own checks. | The user selected “允许并行转换，校验通过且有明确切换授权时启用兼容版本” (allow side-by-side conversion and selection after validation under explicit switch authority). |

These choices establish what A may delegate. Implementations, evidence formats, time limits, and the verification cases below remain proposals. B33 covers a risk A chose for the specified modification. It supplies no rescue-time authority to dispose of M8 or select M7. [Shared baseline](../01_Shared_Baseline.md) · [Decision register](../02_Decision_Register.md)

## 3. Design options and trade-offs

### 3.1 What the executor can establish outside K2

| Observation | Proposed action and stopping point |
| --- | --- |
| A does not answer. The cause or current target is unknown. | Record which channel failed and when. Respect rest, a slow boot, and a disconnected management session as possible explanations. Check only the observations allowed by the grant. Without evidence satisfying the agreed trigger, report the uncertainty and withhold the stop. |
| The agreed trigger matches this K2 launch. | The executor outside the modified guest checks the named target, its own current delegation, expiry and allowed stop method. A stop-only grant ends at stopping and reporting. Forced stop can lose in-memory work. A grant limited to graceful shutdown cannot be escalated on timeout. |
| A stop command was accepted, the VM paused, or the reply was lost. | Query that stop and observe the original instance at the hosting executor. Report “exit unverified” while evidence is incomplete. A late signal must never target a replacement that reused a name or process number. Hold the K1 launch until the exit required by B34 is established. |
| The original K2 is confirmed to have exited. | Check the separate start grant, the specified K1 image and isolation at the launcher. Use a rescue boot configuration with private storage detached, no inherited credentials, and no path for external representation. If those conditions or the start grant are missing, report “K2 exited, rescue not started.” |
| K1 boots. | Report which image actually booted. It may perform the diagnostics its grant covers. A private processor, if authorized, can work separately while K1 remains isolated. Before enabling any ordinary capability, its owner checks the relevant state, current eligibility, previous writers or delegates, and outstanding effects. |

The proposed prior grant binds the grantor and delegate to the original change, the permitted targets and actions, the evidence that satisfies the trigger, the allowed attempts, resources and expiry. The enforcing owner checks each grant at the point of effect. An available and still-valid scoped grant can work while A or the management connection is offline. If revocation or target identity cannot be resolved under its terms, leave that step pending. Revocation after a stop takes effect on remaining actions and leaves the actual exit on record. An independent incident-containment grant under B21 has its own scope, review and expiry. It supplies no private-data access. [D04/H1 §3.7](D04_Habitat_and_the_Execution_Environment_H1.md) · [D08/H6 §2](D08_Security_Permissions_Privacy_and_Governance_H6.md) · [D06/H12 §§3.6–3.9](D06_Resources_Storage_Costs_and_Recovery_H12.md)

### 3.2 How a compatible reader can recover M8

First establish what the private store knows. It may report a current version reference and compatibility status to an authorized caller. An unsupported storage format, a missing key, a damaged object and an unknown current version require different remedies. If the store cannot establish which applies, report the gap. Testing real content requires processing authority even for a read-only probe. The minimal rescue boot itself can complete without opening M8.

1. **Try a compatible reader when authorized.** If the problem is the reader, a separately authorized, compatible reader or repaired runtime can work with M8 under its data grant. Keeping M8 current avoids conversion and another persistent copy. If the problem is storage access or key availability, resolve that dependency before claiming the data is readable.
2. **Prepare a separate version when conversion is needed.** Match the authorized tool, processor, source version, scope and destination. Preserve a consistent M8 and its indispensable reading material. Budget for the source, work area, candidate and closeout. Put converted data at a private destination outside the live write path, with bounded logs and retention. If a copy, key, capacity or data grant is missing, leave M8 current and report which prerequisite failed.
3. **Validate what matters to the old reader.** In the worked case, check that K1's intended reader can recover the newest experience, its provenance, access restrictions and required references. Check retrieval behavior if the index changed. Record allowed transformations and any omissions. A successful parse or a matching record count alone cannot establish that the memory still means the same thing. Semantic changes requiring a new choice by A stay pending. Privileged management views need only the outcome and its scope. [D02/H1 §3.5](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H1.md) · [D09/H3 §§3.4, 3.7](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md)
4. **Select at the private store.** Under an explicit, current switch grant, the store conditionally selects the validated candidate only if its expected source is still current and competing writers are controlled for this object. If M9 arrived, keep M9 current. Rebuild or reconcile from M9 only if authority covers it, then validate again. With conversion-only authority, a valid candidate may wait under its custody terms. On a lost switch reply, query the original operation and current selection separately. Keep M8 under its applicable protection after selection.
5. **Resume individual capabilities.** Report which version is selected and readable, who may write it, which old capabilities are effectively restricted, and what external work is still outstanding. A separately authorized ordinary runtime may resume the capabilities whose conditions are met. The prior invitation is queried at the agreed recipient under the original operation. A missing local receipt cannot authorize a second acceptance or charge. [D09/H2 §§3.5–3.8](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md) · [D09/H4](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md)

If neither reader repair nor authorized conversion is available, a valid outcome is “K1 running in isolation, M8 retained, memory-dependent work suspended.” A whole-machine snapshot that silently selects M7 would also remove A's later experience from its current view. Any intentional memory rewind requires its own authority over the displaced state and its consequences. A reader incompatibility supplies no evidence of total private-state loss under Q15.

## 4. Who acts and who reports

| Holder | Proposed responsibility and minimum result |
| --- | --- |
| Agent and other relevant rights holders | Specify the allowed fault response, data uses, candidate selection and applicable limits. A can grant only authority it actually holds. |
| Habitat executor (D04), permission enforcers (D08) | Match the launch and trigger, carry out each permitted command, and distinguish requested stop, observed exit, rescue launch and actual boot. Keep the peer and outer VM outside the guest-specific grant. |
| Private store and authorized processor (D02/D06/D09) | Own the current reference, compatibility evidence, conversion costs, conditional switch and custody. Return itemized results. The executor may receive “retained, inaccessible to K1” without seeing the contents. |
| Representation and external action owners (D01/D07/D08/D09) | Check competing instances, stale credentials, queued work and original receipts at the relevant entry points. A confirmed K2 process exit covers that process. An action previously delivered to a partner can still complete. |

## 5. Open questions, evidence and acceptance cases

**Evidence already in the archive.** In the dual-Habitat panic trial, the Windows management session had disconnected. Reef matched A's serial panic and used one A-specific grant. The original process reported exit 99.801783 ms after stop dispatch. B completed all 105 work requests on its original boot. A post-panic QMP reply still reported `running`. The trial exercised no K1 boot, private-memory conversion or restoration of representation. The timing describes that run only. [Dual-Habitat panic results](D10_G2c_Dual_Habitat/BINDINGS.md#a-kernel-panic-while-b-continued-working)

**Why the two checks matter.** QEMU documents VM run state and shutdown events separately from process exit. Linux documents that mounting an ext4 filesystem read-only can still replay its journal and write to the partition. These examples support observing exit independently and keeping the original private volume detached from initial rescue. How a chosen platform will protect an authorized working copy needs verification. [QEMU QMP reference](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html) · [Linux ext4 mount options](https://www.kernel.org/doc/html/latest/admin-guide/ext4.html#options)

| Proposed D10 case | Pass condition |
| --- | --- |
| Silence during rest or management disconnection; separately inject a matching fault | Silence alone leaves the guest alone under a panic-only grant. A matching fault can consume only the scoped stop. Stop-only leaves K1 unstarted. |
| Lose the stop reply, reuse the target name, or revoke the start grant after exit | The replacement receives no old signal. Exit unknown leaves the start pending. Verified exit plus revoked start leaves K2 stopped. A retry queries the original action without doubling the stop or launch. |
| Boot isolated K1 with an unreadable synthetic M8 containing a later experience | Observe K1 boot with no private volume, credentials or representation. An authorized private processor reports incompatibility. M8 remains intact and current. Insufficient space or failed validation produces no switch. |
| Convert with and without a switch grant; introduce a concurrent M9 or lose the switch reply | Conversion alone creates a candidate. With a valid grant and unchanged source, exactly one compatible version becomes current and M8 remains protected. M9 wins a stale-source race. On a missing reply, query the original result without reapplying the change. |
| After a valid conversion, deliver an old delegated write or a delayed invitation receipt | The actual entry point checks the old writer's current eligibility. A recovered private view cannot create a second external commitment. If evidence is incomplete, report the affected capability as withheld and the original external result as unknown. |

These are paper acceptance cases. D04/D08 still need to bind fault evidence, current grants and effective old-instance restrictions to actual entry points (Q12/Q17). D02/D06 must supply an object-specific compatibility test and capacity measurements (Q22/Q29). D10/G4 still needs an end-to-end run with synthetic memory, including a failed conversion and recovery from a lost reply.

## 6. Conflicts with the existing design

None identified so far. B34 and B35 refine P03/P11/Q04 within B19–B25 and B33. They preserve the distinctions between an execution instance and an identity, a candidate and a committed private version, and a local result and its external effects. Formal identity termination remains final under B17.

## 7. Disposition of alternatives

The user allowed advance grants for both rescue boot and conditional selection. An Agent can still choose stop-only, conversion-only, or waiting for a new instruction. An executor with a narrower grant must use that narrower scope. Selection of an older memory, permanent deletion and changes to identity or representation remain distinct operations.

## 8. Overall design coordination and archive

H3 supplements H1/H2 with D05-002/B34 and D05-003/B35. The next design or verification work can use one synthetic M8 with a unique later experience and vary grant scope, old-instance exit evidence and a concurrent M9 independently.

| Archive item | Repository record |
| --- | --- |
| Current findings package, relative to repository root | `REEF_Design_Documents/Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H3.md` |
| Shared documents | [Guide H64](../00_Design_Guide.md), [baseline H20](../01_Shared_Baseline.md), [decision register H64](../02_Decision_Register.md), [integrated design H62](../03_Integrated_Design.md) |
| Superseded shared revisions | [Guide H63](../Historical_Archive/00_Design_Guide_H63_Superseded_by_H64.md), [baseline H19](../Historical_Archive/01_Shared_Baseline_H19_Superseded_by_H20.md), [register H63](../Historical_Archive/02_Decision_Register_H63_Superseded_by_H64.md), [integrated design H61](../Historical_Archive/03_Integrated_Design_H61_Superseded_by_H62.md) |
| Save result | H3 and the four updated shared documents were saved and read back. The previous shared revisions were archived. The offline publication check passed for repository links and preserved evidence. |
