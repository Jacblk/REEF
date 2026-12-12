# REEF Topic Conclusion Package | D01: First-Version Inheritance, Resource Responsibility, Non-Birth Cross-Member Concurrency, and Stage-A Reminder Timing

- Topic: D01 | Individual identity, birth, and lifecycle.
- Handoff version: H8, dated 2026-12-07.
- Status: the owner confirmed the first-version rules for inheritance and resource responsibility (Q10 / P02), cross-member concurrency outside birth (Q17 within B48), and Stage-A termination reminder timing and clock-stop handling (B52–B55 / B59 symmetry). In the same confirmation round, [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) records the companion first-version governance succession boundary (D08-004 / B67).
- Implementation update, 2026-12-07–2026-12-08. [PR #41](https://github.com/Jacblk/REEF/pull/41) (`9caeeb748c687af1d4da6ecc3916f8cc52895a47`, B61 zero implicit inheritance) and [PR #42](https://github.com/Jacblk/REEF/pull/42) (`c604d1624f64f17de1653dc04f4288d04d91da2a`, B62–B66 host-pool/retained-storage accounting, per-target precedence, serialized Core admission gate, independent per-member commits, and Stage A reminders) added local support for these rules on `main`, and [PR #43](https://github.com/Jacblk/REEF/pull/43) (`b942d42bd56ea14cf310af9826defa3a299520c0`) exercised selected cases in the B48 local acceptance suite. Numeric quotas, mailbox credentials, D05/D07, and Q12 off-host proof remain paused or deferred.
- Implementation update, 2026-12-08–2026-12-09: [PR #45](https://github.com/Jacblk/REEF/pull/45) (`15a1d367639748073ad343ef35430be170383eea`)–[PR #47](https://github.com/Jacblk/REEF/pull/47) (`6f0e50def61b7a4adf6bb1a6619ad3719ddfe99b`) exposed B61–B66 controls across `CoreService`, CLI, desktop, and optional `ReminderMailbox` transport (paused by default), and [PR #52](https://github.com/Jacblk/REEF/pull/52) (`4c0148bd15b87649255b4b5d3a4a3140ab425c2e`) included existing opt-in call traces and workspace snapshots in Stage-B sealing. Numeric quotas, live mailbox credentials, D05/D07, and Q12 off-host proof remain paused or deferred.
- Implementation update, 2026-12-12. [PR #56](https://github.com/Jacblk/REEF/pull/56) (`f576209ec763929caedce12284f0143433c23946`) let B49 and named-human stops preempt a pending Stage B model re-check on `main` (B63), while the [B66 timing check](D10_Validation_Feasibility_and_Initial_Scope_H41.md#2-the-laya-requirement-and-resolved-code-gap) still shows a second reminder 1 hour after the clock stops, 23 hours early.
- Confirmation: D01-024 through D01-029 add B61 through B66. Companion [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (D08-004) adds B67. B04, B06, B17, B20–B24, and B37–B60 stay in force.
- Basis: Michael's explicit confirmation on 2026-12-07 of the 11-item decision checklist (A1–A4, B1–B5, C1, and C2-b), with his follow-up confirmation setting Stage-A termination reminder timing to a 1-hour initial wait and a 24-hour post-clock-stop re-trigger interval.
- Design source: `c5110e8f66c11f1d2c8f29be784781f6bc0395ee`, shared baseline H26, decision register H96, integrated design H80, D01/H1–H7, D08/H3–H4, D09/H5–H6, and D10/H41.
- Revision scope: close first-version inheritance and resource responsibility, first-version non-birth cross-member concurrency inside B48, and Stage-A termination reminder timing. Do not treat this as choosing a database engine, setting numeric resource quotas, configuring a mailbox or recording credentials, reopening D05 or D07, closing Q12 off-host proof, or changing `main`.

## 1. Confirmed decisions and their limits

### D01-024 / B61: First-version zero implicit inheritance (Q10 / P02, checklist A1)

In the first version, a newly born member has **zero implicit inheritance**:

- Because only a human member may create a member (B04) and member copies or forks are forbidden in the first version (B45), a newly born member inherits no identity, governance role, external credential, private memory, collaboration commitment, or relationship from the creator, the host, or any other member.
- Another member's private state cannot be packaged as a birth seed or imported into a birth request.
- The sole creator-supplied background delivered to the new member at atomic birth commit is the optional non-binding `initial_note` defined by [D01/H7](D01_Individual_Identity_Birth_and_Lifecycle_H7.md) (B56). That note carries explicit provenance marking it as a creator initial note / non-personal experience; the new member may ignore, rewrite, or discard it, and it never poses as personal experience or a permanent lifelong goal (B05, B08). Consistent with B56, the optional human-only `reviewer_note` never enters the new member's state.
- Any future cross-member data transfer, seed import, or fork inheritance in later versions requires separate design covering provenance labeling, third-party data rights, and credential stripping.

### D01-025 / B62: Host-pool resource responsibility, shortage limits, and sealed-storage accounting (Q10 / P02, checklist A2–A4)

First-version resource responsibility is decoupled from creator status and bound to the single-outer-VM host resource pool:

- **Host-pool responsibility, not creator-bound obligation (A2):** Creator rights cover only the creation request and end at commit (B38). Creating a member imposes no perpetual personal funding obligation on the creator role, and supplying host resources never grants post-commit access to private state or a power to intervene beyond standing rules. All first-version members draw equally from the shared baseline resource pool of the single outer VM (200 GB budget, B11, B16) provided by the project owner / host resource provider, allocated dynamically by Core and Laya under B22, B47, and B56. Even when the same human acts as both creator and host resource provider, those roles remain logically distinct and non-substitutable (B20).
- **Layered degradation without overreach (A3):**
  1. Under routine resource shortage that does not threaten host survival, Core and Laya follow B22: queue requests, refuse new allocation or further growth, or pause/enter dormancy under valid rules; Laya may reorder non-terminal work within B47, but may never delete private data, rewrite private memory, or terminate identity.
  2. Resource exhaustion that would take down the host invokes Core's automatic emergency stop, suspension, or isolation under B49 (host-protection containment only; never termination or deletion).
  3. Any tightening or withdrawal of host supply stays bound by B22–B24 and never authorizes reading private content or bypassing formal two-stage termination (B39, B40).
- **Indefinite-seal storage pressure (A4):** Sealed data retained indefinitely after termination (B50) and retained non-private birth workflow records (B57) remain charged against retained storage occupancy until explicitly deleted by the named human and verified released (consistent with [D09/H5 §5](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md)). When retained storage tightens on the 200 GB outer VM, Core emits non-private capacity alerts and Core/Laya defer or reject new birth commits and new storage growth while awaiting explicit named-human deletion authorization (B50) or capacity expansion. Sealed data is never deleted automatically, and Laya may at most schedule deletions already authorized by a human (B47, B50).

### D01-026 / B63: Per-target concurrency precedence, mutual/multi-requester stops, and requester invalidation (Q17, checklist B1–B2)

Within the first-version stable-operation bar (B48), concurrent lifecycle and control actions targeting the same member remain serialized through that member's per-member queue with commit-time re-check (B44), governed by explicit precedence and cross-member stop rules:

- **Priority order on a single target member (B1):**
  1. **Highest priority (host protection and named-human stop):** Core's four-situation automatic catalog stop (B49) and a named-human direct stop/suspension/isolation (B43 path 2) preempt to the front of the target member's queue and execute immediately without waiting for Laya. If both arrive concurrently, the stricter containment scope takes effect while both audit records and reasons are preserved separately without overwriting each other.
  2. **Second priority (formal termination):** Named-human termination Stage A and Stage B (B40). Once Stage A takes effect, new wake-ups, authorizations, and routine new resource admissions for the target are frozen immediately; later routine member stop requests that merely ask to stop the member are recorded as already covered/superseded, while stricter host-safety isolation under B49 or the named human still applies. Once Stage B commits (B17), all unexecuted non-terminal queued operations for that member are voided and logged.
  3. **Third priority (member-requested stop and routine allocation):** Member-requested emergency stop, suspension, or isolation (B43 path 1, requiring Laya approval) precedes routine resource allocation and wake-up, but cannot override or shorten an active B49/named-human stop or a B55 post-withdrawal suspension.
  4. **No implicit escalation:** Stacking concurrent stops, suspensions, or isolations never escalates into identity termination or deletion of member data.
- **Mutual stops, concurrent multi-requester stops, and mid-flight requester invalidation (B2):**
  - **Mutual stops (A↔B) without cross-lock:** Every stop request enqueues only on its **target** member's queue (A's request against B enters B's queue; B's request against A enters A's queue). There is no cross-member lock ordering deadlock and no first-mover immunity: Laya evaluates each request independently on its facts, and both targets may be stopped if each approval is warranted.
  - **Multiple requesters targeting the same member:** Each request keeps its own `request_id` and audit trail. If the target is already under equal or stricter containment, subsequent approved requests resolve as already satisfied or record the stricter scope without silently extending the original expiry indefinitely (consistent with B21).
  - **Requester invalidated mid-flight:** If a requesting member is itself stopped, suspended, isolated, enters Stage A, or terminates while its stop request against another member is in flight:
    - Any request **not yet approved by Laya** is blocked/rejected and logged.
    - Any request **already explicitly approved by Laya** and in execution continues through commit re-check and execution, preventing an offending target from racing a counter-stop to erase an already-established safety approval while preventing invalidated members from initiating new approvals.

### D01-027 / B64: Serialized Core resource admission gate, birth-vs-allocation arbitration, non-birth fallback, and stale-plan rejection (Q17, checklist B3–B4)

Cross-member resource contention and Laya-unavailable fallback on the single outer VM obey one shared admission boundary:

- **Single serialized Core resource admission/ledger commit point (B3):** Every final reservation or commit that changes cross-member shared capacity—including serial final birth commits (B58), Laya resource allocations, and reclaimed capacity after human-authorized deletion—commits through one serialized Core admission/ledger gate (consistent with [D09/H5 §3](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md)) so birth commits and routine allocations cannot race on the same remaining headroom and oversubscribe the host.
- **Birth-commit priority without preempting active reservations (B3):** When a queued birth request that has received the named human's final approval competes with routine new activity allocations for remaining capacity, Core prioritizes the birth commit's re-check and admission. This priority never preempts or revokes an already-committed allocation of an existing member; routine requests that cannot fit queue or defer (B22).
- **Host-exhaustion preemption and observed-release accounting (B3):** A B49 host-exhaustion auto-stop bypasses routine allocation queues and freezes new birth commits and new admissions until observed headroom returns within safe margins. Terminations, stops, and authorized deletions remain charged in Core's ledger until underlying release is actually observed (consistent with [D09/H5 §5](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md)).
- **Non-birth fallback when Laya is unavailable and stale-plan rejection (B4):**
  1. **Member stop requests (B43 path 1):** Deterministic fallback **never** approves a member's stop/suspension/isolation request on Laya's behalf (preserving B47 and [D09/H6 §4](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md)). Such requests wait or are explicitly rejected with logging, while B49 independently handles host-threatening catalog conditions.
  2. **Named-human direct stop and Stage-B termination commit re-check:** Named-human direct stops execute immediately as usual. When Laya is unavailable at termination Stage B, Core runs deterministic rule-based commit re-checks (verifying named-human identity, completed Stage A, target match, non-withdrawal, non-timeout, and state consistency) and logs fallback usage explicitly—symmetric with B59 for birth commits—without ever treating a missing re-check as a pass.
  3. **Cross-member resource allocation:** Falls back to Core's deterministic baseline scheduler ([D09/H5 §7](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md)) through the same serialized admission gate, preserving non-oversubscription and non-preemption of active reservations.
  4. **Stale-snapshot rejection:** If relevant member state or Core's resource ledger revision changes while Laya is evaluating a stop approval or joint allocation plan, the commit re-check rejects the stale decision and discards or defers it for fresh evaluation rather than applying it against changed state.

### D01-028 / B65: Independent per-member commits and no cross-member global atomicity (Q17, checklist B5)

First-version Core provides no cross-member global atomic transaction across multiple members:

- When concurrent operations touch multiple members—such as simultaneous terminations or stops of M1 and M2, multi-target host-protection stops, or joint resource dispatches—each target member commits independently in its own serialized lifecycle queue.
- If M1 succeeds and M2 blocks, fails, or ends in `unknown`, M1 is **never** rolled back (preserving B17 finality and containment safety). M2 retains its honest observed status for idempotent retry under its original `operation_id` or independent reconciliation.
- If a joint resource plan reserves atomically in Core's ledger but downstream dispatch leaves one member's outcome `unknown`, the unresolved portion remains charged in Core's ledger until reconciliation confirms release (consistent with [D09/H5 §7](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md)).

### D01-029 / B66: Stage-A termination reminder trigger timing and clock-stop reply rule (B52–B55 / B59 symmetry, checklist C2-b)

Stage-A termination reminders follow a tighter initial wait than queued births while keeping the same clock-stop safeguards and paused-mailbox fallback:

- **1-hour initial wait:** Once a termination finishes Stage A and remains awaiting Stage B confirmation without withdrawal for **1 hour**, Core sends the fixed-format non-private reminder email from the dedicated REEF mailbox to the named human's address (B54), starting the 7-day timeout clock (B53). Waiting 1 hour avoids noisy reminder emails during normal back-to-back Stage A → Stage B terminations (B40) while detecting interrupted Stage-A terminations sooner than queued birth's 24-hour wait (B59).
- **Paused-mailbox behavior:** While mailbox setup stays inside the paused credentials gap (B54), Core sends no reminder email, the 7-day clock does not start, and the pending Stage-A termination waits rather than being silently withdrawn.
- **Clock-stop reply rule:** The named human stops the 7-day clock either through an in-REEF action or (once the mailbox is configured) by replying to the reminder email. Replying stops the clock only and **never** commits Stage B; advancing to Stage B requires REEF's formal Stage-B confirmation entry point.
- **24-hour post-clock-stop re-trigger:** After stopping the clock, if the Stage-A termination remains unattended (neither advanced to Stage B nor withdrawn) for **24 hours**, Core sends a fresh fixed-format non-private reminder email and starts a new 7-day timeout cycle.
- Consistent with B52 and B55, if a 7-day clock expires without a clock-stop reply, the pending Stage-A termination withdraws automatically with a non-private timeout record (reason `timeout`, reminder send time, withdrawal time), leaving the member suspended without sealing data or terminating identity until the named human returns and decides.

## 2. Companion governance boundary recorded in D08/H7

In the same confirmation round (checklist C1), Michael confirmed the first-version governance succession boundary under Q24 / B20: the first version has no backup human and no governance successor for public governance rule maintenance, matching B51. That ruling is recorded as D08-004 / B67 in [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md).

## 3. What this package does not change

| Item | Status |
| --- | --- |
| Human-only creation and termination, no self-termination | B04, B06, B39, B51. Unchanged. |
| Birth commit, creator rights end at commit, birth-request contract | B37, B38, B56–B60. Unchanged; B61–B62 close the first-version inheritance and resource-responsibility questions left open by B04, B38, and B56. |
| No member copy or fork in v1 | B45. Unchanged; future cross-member transfer/fork inheritance rules remain post-v1. |
| Storage engine choice and numeric quotas | Still unchosen / paused (B48, B57). B62 and B64 define responsibility and admission boundaries without selecting a database engine or numeric quota numbers. |
| Mailbox setup and credentials | Still paused (B48, B54). B66 defines Stage-A reminder timing without provisioning a mailbox or recording any address or credential. |
| Social, payment, self-modification, and off-host proof | D05, D07 (including cross-member collaboration/inbox concurrency), and Q12 off-host proof remain outside the first-version bar (B48). |
| Full Q24 multi-party governance succession and credential recovery | Remains open post-v1 alongside Q12; [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (B67) sets only the first-version no-successor boundary. |
| Laya's hard exclusions | B47. Unchanged; Laya still never creates, terminates, deletes member data, or authorizes copies. |

## 4. Earlier text that left these items open

| Earlier text | How to read it now |
| --- | --- |
| D01/H4, D01/H5 §1 & §3, D01/H6 §2, D01/H7 §2, B04, B38, and Q10: "Inheritance and resource responsibility remain open" | Resolved for the first version by B61 (zero implicit inheritance; only B56's provenance-marked non-binding `initial_note`) and B62 (host-pool resource responsibility decoupled from creator status, layered shortage degradation without overreach, and indefinite-seal storage pressure blocking new admissions without automatic deletion). |
| D01/H5 §3, D01/H7 §2–§3, B44, B58, and Q17: "Cross-member concurrency outside the birth queue remains open" | Resolved for first-version B48 scope by B63 (per-target priority, mutual/multi-requester stop handling, and mid-flight requester invalidation), B64 (single serialized Core resource admission gate, birth-commit priority without preempting active reservations, non-birth fallback, and stale-plan rejection), and B65 (independent per-member commits with no cross-member global atomicity). Collaboration/inbox concurrency (D07) and off-host/cross-domain enforcement (Q12) remain outside B48. |
| D01/H6 §1, D01/H7 §3, and B53/B59: "Stage-A termination reminder timing and reply transport remain open" | Resolved by B66: 1-hour wait after Stage A before Core sends the reminder email (starting the 7-day B53 clock; paused mailbox means no email and waiting), in-REEF action or email reply stops the clock only (formal REEF confirmation required for Stage B), and 24-hour unattended wait after clock-stop before re-triggering a new reminder cycle. |

## 5. Relationship to earlier D01 packages

H7 remains the source for the birth-request contract (B56–B60). H6 remains the source for named-human unavailability, the 7-day timeout, Core's reminder sender role, and Stage-A withdrawal suspension (B51–B55). H5 remains the source for B37–B46. H4 remains the source for human-only creation and termination (B04, B06). H3 remains the source for termination finality (B17). H8 closes the remaining first-version D01 lifecycle boundaries without reopening any of those decisions.

## 6. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H8.md` | This confirmation. Current D01 entry for first-version inheritance, resource responsibility, non-birth cross-member concurrency, and Stage-A reminder timing (B61–B66). |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H7.md` | Companion confirmation in the same round for the first-version governance succession boundary (D08-004 / B67). |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H7.md` | Source for B56–B60 (birth-request contract). |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H6.md` | Source for B51–B55 (named-human unavailability and 7-day timeout). |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md` | Source for B37–B46. |
| `Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md` | Source for B47. H8 specifies non-birth fallback and stale-plan rejection within that scope. |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md` | First-version stable-operation bar (B48). |
| `01_Shared_Baseline.md` | H26 → H27. Adds B61–B67. |
| `02_Decision_Register.md` | H96 → H97. Records B61–B67 and updates Q10, Q17, and Q24. Counts become B67/P58/Q34/R5. |
| `03_Integrated_Design.md` | H80 → H81. Section 77 states these rulings. |
| `00_Design_Guide.md` | H96 → H97. Points D01 to H8 and D08 to H7. |
| `Historical_Archive/D01_H8_Previous_Shared_Documents.zip` | Guide H96, baseline H26, register H96, and integrated design H80, byte for byte, with a digest manifest. |

H1–H7 remain in place. This package does not add an implementation, select a database engine, configure a mailbox, or change `main`.
