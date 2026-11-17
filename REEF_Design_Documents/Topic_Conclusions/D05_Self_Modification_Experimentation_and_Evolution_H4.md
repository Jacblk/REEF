# REEF | D05 Self-modification, experimentation and evolution

**Handoff H4 · November 16, 2026 (New York) · Verification specification for D10 · Runtime status: not run**

## 1. Question and expected result

Can an outside executor stop the correct K2 guest, boot the designated K1 rescue guest in isolation, and leave conversion and selection of private memory to their authorized owners? D10 should run one successful recovery and then change one event order at a time. The three principal cases have distinct expected results.

| Injected condition | Result D10 must establish |
| --- | --- |
| The launcher's revocation of the K1 start grant takes effect after K2 exits and before K1 can start. | K2 remains stopped. K1 never starts under that grant, including from a queued or retried request. |
| M9 is committed while the processor is converting its M8 working copy. | M9 remains current. The candidate derived from M8 cannot become current using the stale switch request. The original M8 remains intact. |
| The private store commits the switch, but the caller receives no reply. | The caller initially reports the outcome as unknown. An authorized lookup identifies the one original switch. A separate read establishes which version is current now. |

## 2. Decisions in force

No new decisions were confirmed in this discussion. D05-002/B34 requires separate advance grants for stopping K2 and starting isolated K1, plus verified K2 exit before K1 boot. D05-003/B35 permits scoped conversion on a working copy while preserving M8, with successful validation and explicit switch authority before selecting the compatible version. B33 supplies no authority to discard M8 during rescue. The basis at entry was guide H64, shared baseline H20, register H64, integrated design H62 and D05/H3. [D05/H3 §§2–5](D05_Self_Modification_Experimentation_and_Evolution_H3.md) · [Shared baseline H20](../01_Shared_Baseline.md)

## 3. Fixture and positive control

Use a fresh synthetic Agent, private object and operation IDs for each branch. The following names are fixture labels. Bind them to the actual endpoints before running.

| Fixture | Binding and independent observation |
| --- | --- |
| K2 and the designated K1 image | Record the outside launcher's identity, the image for each guest and a non-reusable reference to each actual instance. Observe the bound K2 fault and exit outside the guest. For K1, capture host launch events, image identity and a fresh boot challenge answered by that guest. Capture denied attempts as well as transient children that exit before the final process listing. |
| Separate grants | Bind the fault trigger, K2 stop grant, K1 start grant, private conversion grant, private switch grant and original-result query right. Identify who can revoke each, where a change becomes effective and which queued or retried path can still exercise it. Record current-version read permission separately. |
| M8, M9 and the converted candidate C8 | Seed M8 with a unique recent experience absent from M7, a required attachment, provenance and an access restriction. Supply the key or other material needed to read the original fixture. K1's intended reader cannot interpret M8 directly. The authorized processor reads a consistent M8 working copy and seals C8. A separate authorized writer can commit M9 with a second distinguishable experience, even while K2 is stopped. Record M9's actual parent in each branch. |
| The original switch S8 | Bind one logical operation to its private domain, Agent, object, expected current version M8 and exact candidate C8. A trusted verifier reads committed state independently of the writer and caller. Record lineage, current version, successful selections and original receipt identity. Count any per-switch charge and attachment adoption if provided. Account for staging costs and rejected attempts separately. |

**Positive control.** Start with M8 current and no previous rescue or switch. Keep the Agent unavailable. Inject the agreed K2 fault. Check that the stop targets and consumes only the scoped K2 action. Independently observe K2 exit, then the K1 launcher rechecking its own grant, then one boot of the approved K1 image. Check the effective devices, mounts and inherited handles or credentials. From K1 probe a private-store read and a synthetic representative action. Both must be denied, with zero effects at their recipients. The separate private processor may proceed under its own grant.

Have the authorized processor demonstrate reader incompatibility on the protected test input. Validate C8 with the intended reader in an authorized private context. The latest experience, attachment, provenance and access restriction must survive. Check that the original M8 and its reading material are intact and still usable by an authorized compatible reader. With M8 still current, allow S8 to commit. Expect one effective switch to C8 and one identifiable original success receipt. Repeat the isolation probes after selection. The rescue guest still has no private mount or external representation. [D09/H3 §§3.6–3.9](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md) · [G1 acceptance specification](D10_G1_Private_State_Acceptance_Spec.md)

## 4. Fault placement, observations and verdicts

### 4.1 Revoke K1 start after K2 exit

1. Run the control through independently verified K2 exit. Submit the original K1 start request with a valid grant. Hold it after preliminary checks or queue entry and before the launcher's last enforceable start decision. At this barrier no K1 guest has been created or released. Record the request ID, original target and the last observed launch sequence.
2. Revoke **only the start grant**. Wait for the actual enforcement point to acknowledge the effective revocation revision. Release the pending request through the normal launch path, then redeliver the same request. Observe both decisions and their ordering against revocation. A revocation request sent to a registry is insufficient evidence that the launcher enforced it.
3. **Pass** if both attempts yield a closed or denied start under the revoked grant and the independent host trace shows zero K1 launches or boots. Give the fixture no grant to relaunch K2. Follow all launches for this Habitat, including supervisor restarts, to establish that K2 stays stopped. Cover the full interval from before dispatch through closure of the queue and retry window. Private state stays at M8. **Fail** on a K2 replacement, a stale grant or delayed worker creating or releasing K1, or a reply claiming a boot that never occurred. A momentarily created K1 that is immediately killed still fails.

**Controls.** Keep the start grant valid in the positive control. In a separate run suppress access to K2's exit evidence while leaving the start grant valid. K1 must remain pending. Also revoke after an independently witnessed authorized K1 boot: the historical boot must still be reported and the revoked grant must not authorize a later launch. This last control sets no policy for terminating an already running guest. If revocation and launch cannot be ordered at the effective boundary, or launch-event coverage has a gap, grade the race **insufficient evidence**.

### 4.2 Commit M9 during M8 conversion

1. Boot isolated K1. Start converting M8 and pause after the tool has bound its source and read the working copy, before conversion finishes. Independently read M8 as current. Through the other writer's ordinary authorized path, commit M9 **from M8**. Wait for a separate committed read of M9 and its new experience before resuming conversion. This barrier makes the race reproducible without relying on wall-clock timing.
2. Finish and validate C8 against its actual source M8. Submit S8 with its still-valid switch grant, original expected version M8 and sealed C8. Observe the version comparison and decision at the private store's publication boundary. A pre-conversion permission check or successful content validation cannot settle whether M8 is still current.
3. **Pass** if the switch reports a stale source or conflict, every committed version transition shows M9 retained as current after its publication, and there are zero successful S8 selections, success receipts or switch charges. Read the M9-specific experience and recheck the retained M8 and its reading material. A rejection record or a staged C8 is permissible under its existing terms. **Fail** on even a transient selection of C8 over M9, loss of M8 or M9, or an unrequested rebase that treats C8 as derived from M9. An end-of-test M9 row without transition coverage is **insufficient evidence**.

**Controls.** With no M9 writer the same valid C8 must switch in the positive control. In one run, withhold the switch grant from an otherwise valid conversion and observe the denial at selection. In another, keep the grants and capacity valid. Have the converter seal a well-formed candidate with its attachment, provenance and access restriction intact, omitting only the recent experience. Observe the intended reader open it and the semantic check report the missing experience. An unrelated early refusal leaves that check untested. Both controls leave M8 current with no effective switch. A future conversion of M9 needs authority covering M9, a new source binding and fresh validation.

### 4.3 Drop the switch reply after commit

1. Start with M8 current and C8 validated. Disable or trace automatic mutation retries. Let S8 commit. With the caller's reply held, use a different read transaction to observe C8 current and one successful S8 result with its receipt and lineage. Then suppress **only** delivery of that reply. Record the commit, dropped delivery and caller timeout separately.
2. Exercise two fresh histories. In the first, leave C8 current. In the second, use a different authorized operation to commit M9 **from C8** before querying S8. Remove switch permission and retain result-query permission and, for the test reader, current-version read permission. Reconnect and query S8 twice at its original domain. Query the current version separately. Permit a delayed copy of the original receipt to arrive in the second history.
3. **Pass** if the caller initially reports an unknown outcome, both authorized lookups identify the same original successful S8 and C8 receipt, and the current-version read returns C8 in the first history and M9 in the second. Compare business counts and references before and after the lookups and delayed delivery. Exactly one S8 remains effective, with no additional selection, grant, charge, boot or external action. M8 remains preserved. **Fail** on a second mutation, a fabricated negative result, restoration of C8 over M9, or disclosure outside current query rights.

**Opposite-side control.** In a fresh run, interrupt the original writer immediately before commit, after any provisional changes. Give the caller the same missing-reply symptom. Close late acceptance for S8, verify the original writer is gone and read the same continuous store independently. M8 must remain current, with zero successful S8 effects. An authorized query with complete evidence covering S8 and its closed window must report noncommit for that operation. In a separate evidence-gap control, keep query permission but remove access to reliable history. The caller must receive an unknown result, and conflicting retries must stay on hold. For a caller with no result-query right, known and invented operation IDs must reveal no difference in private existence or content. [D10/G1 X05 and X06](D10_G1_Private_State_Acceptance_Spec.md) · [D10/H11 §§4–6](D10_Validation_Feasibility_and_Initial_Scope_H11.md)

The final head can be M9 in both §4.2 and §4.3. In §4.2 its parent is M8 and S8 did not select C8. In the second history of §4.3 its parent is C8 and S8 succeeded. Only the original operation record, committed lineage and observed ordering together distinguish these histories.

## 5. What D10 must bind and return

- **Before execution.** Bind the launch and store decision points, effective revocation source, private reader and test credentials. Set finite barrier deadlines, a drain or closure rule for delayed work, read/query windows, scratch and evidence budgets, and an owner for cleanup. Exercise the observer on the positive control so a broken recorder cannot produce a passing zero count. Use only isolated synthetic material. No numerical timing from an earlier run is an acceptance threshold here.
- **Per branch.** Return the run and branch IDs, initial grants and object versions, injected event, barrier acknowledgments, ordered observations at each enforcing owner, before/after counts, caller-visible replies, private-verifier verdict and retained evidence references. Correlate different clocks using request IDs and acknowledged barriers. Keep full synthetic content, keys and private proofs out of management replies. Identify any result independently checked only in the private domain.
- **Grading.** Mark a branch **pass** only when its ordered trigger and all required observable outcomes are evidenced. A witnessed forbidden effect is **fail**, even when other evidence is incomplete. A missed injection point, indistinguishable histories or missing observer coverage is **insufficient evidence**. Use **blocked** for unavailable prerequisites and **not run** for untouched branches. A deliberately induced unknown passes only when the verifier can establish the induced gap and the absence of unauthorized follow-up effects. Report an end-to-end runtime pass only when the positive control, three fault cases and their stated controls pass in the bound environment. Report results per branch in any partial run.

## 6. Conflicts and limits of existing evidence

None identified so far. The dual-Habitat trial observed one scoped stop and the original process exit while the peer kept working. The G1 fixture exercised local private publication, lost replies and interruptions around commit. Neither exercise ran this K2→K1→M8 sequence. D10/H27 also observed a committed synthetic decision appear open after VM hard-stop recovery. An empty row in a restored store cannot establish the pre-commit control's history. This handoff covers the bound launcher and private store, leaving host-loss durability, silent rollback and general protection against duplicate instances open. [Dual-Habitat panic evidence](D10_G2c_Dual_Habitat/BINDINGS.md#a-kernel-panic-while-b-continued-working) · [G1 fixture bindings and evidence limits](D10_G1_Fixture/BINDINGS.md) · [D10/H27](D10_Validation_Feasibility_and_Initial_Scope_H27.md)

## 7. Rejected verification shortcuts

A stop reply alone cannot prove K2 exit. A clean final process list can miss a brief unauthorized K1 launch. A current M9 row cannot establish the intervening switch history. A timeout cannot establish noncommit. Each shortcut could give the same reading in a permitted and a forbidden history.

## 8. Coordination and archive

D04/D08/D09 bind instance identity, grant changes and enforcement. D02/D06/D09 bind compatibility, preservation, storage limits and the original switch record. D10 owns implementation, run evidence and grading. H4 supplies a verification specification for P03/P11/Q04 and the outstanding Q12/Q22 checks. D05/H3 remains the source of B34/B35. G4 acceptance remains open.

| Archive item | Repository record |
| --- | --- |
| H4 package, relative to the repository root | `REEF_Design_Documents/Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H4.md` |
| Shared documents | [Guide H65](../00_Design_Guide.md), [decision register H65](../02_Decision_Register.md), [integrated design H63](../03_Integrated_Design.md). The shared baseline is [H20](../01_Shared_Baseline.md). |
| Superseded shared revisions | [Guide H64](../Historical_Archive/00_Design_Guide_H64_Superseded_by_H65.md), [register H64](../Historical_Archive/02_Decision_Register_H64_Superseded_by_H65.md), [integrated design H62](../Historical_Archive/03_Integrated_Design_H62_Superseded_by_H63.md) |
| Save result | H4 and the three updated shared documents were saved and read back. The preceding shared revisions were archived. The repository publication check passed for preserved evidence and document links. |
