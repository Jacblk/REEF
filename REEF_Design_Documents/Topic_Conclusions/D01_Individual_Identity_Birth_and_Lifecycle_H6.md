# REEF Topic Conclusion Package | D01: Named-Human Unavailability

- Topic: D01 | Individual identity, birth, and lifecycle.
- Handoff version: H6, dated 2026-12-07.
- Status: the owner confirmed what the first version does when the named human who decides member creation and termination is unavailable. D01 owns this question. [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) does not list it in its defer table.
- Later ruling, 2026-12-07: [D01/H7](D01_Individual_Identity_Birth_and_Lifecycle_H7.md) (B56–B60) defines first-version birth-request fields, local durable Core storage and retention, the global birth queue with two-step human approval, deterministic Core fallback, append-only stage logging, and—for queued birth requests—the 24-hour ready-wait before Core sends the reminder and the clock-stop reply rule (in-REEF action or email reply stops the clock; formal REEF approval commits). Sentences below that leave birth-request fields, queued-birth reminder timing, or reply transport open are the status before D01/H7.
- Later ruling, 2026-12-07: [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) (B61–B66) closes first-version inheritance and resource responsibility, first-version non-birth cross-member concurrency inside B48, and Stage-A termination reminder timing (1-hour initial wait before Core sends the reminder, in-REEF action or email reply stops the clock only while formal REEF confirmation is required for Stage B, and 24-hour unattended wait after clock-stop before re-triggering). Companion [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (B67) sets the matching first-version no-successor boundary for public governance rule maintenance under B20. The storage engine stays unchosen and mailbox setup stays paused.
- Implementation update, 2026-12-07–2026-12-08: [PR #42](https://github.com/Jacblk/REEF/pull/42) (`c604d1624f64f17de1653dc04f4288d04d91da2a`) implemented B51–B55 (named-human unavailability, reminder/timeout withdrawal, paused-mailbox waiting, and indefinite B55 suspension) on `main`, and [PR #43](https://github.com/Jacblk/REEF/pull/43) (`b942d42bd56ea14cf310af9826defa3a299520c0`) verified them inside the B48 local acceptance suite. Live outbound reminder mailbox credentials remain paused under B54.
- Implementation update, 2026-12-08: [PR #45](https://github.com/Jacblk/REEF/pull/45) (`15a1d367639748073ad343ef35430be170383eea`) and [PR #46](https://github.com/Jacblk/REEF/pull/46) (`b320a6f66250311e10b63c81acb0b86cd76d1bc4`) surfaced B51–B55 controls in `CoreService`, CLI, and desktop, and [PR #47](https://github.com/Jacblk/REEF/pull/47) (`6f0e50def61b7a4adf6bb1a6619ad3719ddfe99b`) added the optional Core `ReminderMailbox` SMTP/IMAP transport ([docs/reminder-mailbox.md](https://github.com/Jacblk/REEF/blob/6f0e50def61b7a4adf6bb1a6619ad3719ddfe99b/docs/reminder-mailbox.md)), which stays paused by default when unconfigured; live mailbox credential provisioning remains paused outside the repository.
- Implementation update, 2026-12-12. [PR #56](https://github.com/Jacblk/REEF/pull/56) (`f576209ec763929caedce12284f0143433c23946`) enforced the seven-day deadline on `main` for queued births and pending Stage A terminations even before the next reminder sweep, preserving B55 suspension on termination timeout.
- Confirmation: D01-014 through D01-018 add B51 through B55. B04, B06, and B37–B50 stay in force.
- Basis: Michael's explicit rulings on 2026-12-07 (Asia/Shanghai). The same day, at 09:19, he named Core as the sender of the reminder email.
- Design source: `aec7bc04418bf25513dda47a03705bf77ba00af0`, shared baseline H24, decision register H94, integrated design H78, D01/H1–H5, and D10/H41.
- Revision scope: close the named-human succession question for the first version and record the reminder, the timeout, and the two withdrawals. Do not treat this as approval of D05, D07, a mailbox setup, a storage layout, an implementation, or a change to `main`.

## 1. Confirmed decisions and their limits

### D01-014 / B51: No successor in the first version

The first version has no backup human and no successor human for the named person who decides member creation and termination. That person is still the owner, Michael (B39).

When he is unavailable, member creation and termination wait until he returns. No other person takes these powers. No decision model takes them, whether that model is Laya or another backend.

This decides the succession question [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) left open. H5 named the decider and did not adopt a procedure for replacing him. The first version's answer is that there is no replacement. Creation and termination wait.

Emergency stop, suspension, and isolation under B43 and B49 still do not need the named human. A member may still request one, Laya may still approve it, and Core may still auto-execute the closed catalog. Those paths are not creation and they are not termination. This ruling does not hand them to a successor, and it does not take them away.

### D01-015 / B52: In-progress operations withdraw after the timeout

An operation already in progress when the named human is unavailable is withdrawn automatically after the timeout in B53.

The operations this covers are only:

- a birth that the decision model has queued and that has not been committed
- a termination that has finished Stage A and has not reached Stage B

The withdrawal is not a birth and not a termination. It is not a decision by another human, and it is not a decision by the decision model. Stage B has not been written, so the withdrawal is still before the point B40 allows. A termination that has not reached Stage A is not this in-progress case. Creation and termination that have not started wait under B51.

Each such withdrawal is recorded with the reason (timeout), the reminder send time, and the withdrawal time. The record contains no private content. That is the same limit as the minimal verification record in B41: the record identifies the event and does not carry private member content.

### D01-016 / B53: The timeout is seven days from the reminder

The timeout is 7 days.

Unavailability for this clock is not measured by inactivity inside REEF. The clock for a pending item starts when an email reminder about that item is sent to the named human. His reply stops the clock. The clock does not start before that reminder is sent.

Michael noted that members can email him when they are online. That note is why the clock is a reminder email rather than silence inside REEF. It is not a grant of outbound email to members. B54 names the sender.

This ruling does not choose the transport of his reply. The reply is his reply about that pending item. Stopping the clock is not a birth commit and not a Stage B record. This ruling also does not add a second timer for how long a pending item waits before the reminder is sent. The seven days begin at the send.

### D01-017 / B54: Core sends the reminder

Core sends the reminder email. Members do not.

Core sends it from a dedicated REEF mailbox, only to the named human's own address, in a fixed format about the pending item. The reminder contains no private member content, consistent with the minimal record.

Members gain no outbound-email capability from this decision. The current design had not named a sender for outbound email. D05 in this archive is self-modification. [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) postpones social, payment, and self-modification work (D05/D07) from the first-version bar. D07 covers collaboration among members, not this reminder. D09/H1 §3.11 proposes limited notifications and does not confirm a mailbox or an external email sender. Giving this one reminder to Core fits Core's existing place as the component that carries out lifecycle effects. It does not open D05 or D07, and it does not adopt the D09/H1 notification proposal as a whole.

Connecting that mailbox needs a mailbox credential, such as an app-specific password. That setup is not done. It belongs to the credentials gap Michael has paused, the same pause B48 already keeps outside the first-version bar. This package does not set the mailbox up, and it records no address and no credential.

### D01-018 / B55: A withdrawn Stage A stays suspended

When a Stage-A termination is withdrawn by the B52 timeout, the member does not return to normal. The member stays suspended until the named human returns and decides.

That suspension is not termination. The data is not sealed. The identity is not removed. B17's finality applies only after a valid formal termination, and this withdrawal is not one. B50's indefinite seal applies after termination, and this withdrawal does not start it.

This suspension is not a B43 emergency stop, suspension, or isolation, and it is not a B49 catalog entry. A B43 stop carries a reason, a scope, and an expiry. This suspension has no such expiry. It lasts until the named human decides. It does not change the three stop paths, which still do not need him.

A queued birth that times out leaves the queue and is not committed. Laya may still have prechecked and queued it (B37, B47). Laya still never triggers the commit. Leaving the queue is not a birth.

## 2. What this package does not change

| Item | Status |
| --- | --- |
| Who may create a member | B04. Only a human member. No decision model creates one while the named human is away. |
| Who may terminate a member | B06 and B39. Only a human, and currently the named human. A member cannot request its own termination. |
| Birth commit | B37. Still the atomic commit. A timed-out queued birth is not committed. Request fields and the storage engine stay unchosen. |
| Two-stage termination | B40. Stage B is still the final record. Withdrawal is still only before Stage B. The timeout is one such withdrawal. |
| Emergency stop | B43 and B49. Unchanged. They do not need the named human. |
| Minimal record and off-host proof | B41. The withdrawal record adds reason, reminder send time, and withdrawal time, with no private content. Off-host proof stays deferred from the first-version bar (B48). |
| Seal and deletion | B42 and B50. Unchanged. The B55 suspension does not seal data. |
| Laya's hard exclusions | B47. Laya still cannot create, terminate, delete member data, or authorize a copy. Absence of the named human does not lift those exclusions. |
| First-version bar | B48. Social, payment, and self-modification (D05/D07) stay outside it. The paused credentials gap stays paused. Mailbox setup is not a new prerequisite and is not done. |
| Inheritance and resource responsibility | Still open, as B04 and B38 left them. |
| Cross-member concurrency | Still open outside one member's lifecycle queue (B44). |
| Synthetic-identity fixtures | Still the fixture question D10/H1 left open. |
| Q24 governance succession | Still open. B51 is only the named human who creates and terminates members. It does not decide governance appointments, credential recovery, or a handoff of other roles. |

## 3. Earlier text that left this open

| Earlier text | How to read it now |
| --- | --- |
| D01/H5 §1 and §3, and B39: a succession procedure for the named human is not adopted | That was the open status before this package. B51 decides it for the first version: there is no successor, and creation and termination wait. |
| Register H93 §86, termination-actor row: "A succession procedure for that named role" stayed open | That cell is the H93 status. This package closes it. Q24 governance succession is a different question and stays open. |
| D10/H41 defer table | It does not list succession for the named terminator. This package does not add the question to that table, and it does not move D05 or D07 onto the first-version bar. |
| B43's use of "suspension" | B55 uses the same word for a different state. B55 is the hold after a withdrawn Stage A. It is not a B43 stop and it has no B43 expiry. |
| B40's withdrawal | The timeout withdrawal fits the existing limit: it happens before Stage B. B40 did not describe this automatic cause. B52 adds it. |
| No prior rule named an outbound-email sender | This package names Core for this reminder only. It does not give members email, and it does not confirm a general notification system. |

## 4. Relationship to the earlier D01 packages

H5 remains the source for B37–B46. H4 remains the source for who may create and who may terminate. H3 remains the source for finality (B17). H5 originally left a succession procedure for the named human undesigned. This package supersedes that open status. Where H5 says Laya may queue a birth and never triggers the commit, that limit stays, and a timed-out queue entry is not a commit.

## 5. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H6.md` | This confirmation. Current D01 entry for named-human unavailability. |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md` | Source for B37–B46. H6 closes the succession question H5 left open. |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md` | First-version bar. Its defer table does not contain this question. |
| `01_Shared_Baseline.md` | H24 → H25. Adds B51–B55. |
| `02_Decision_Register.md` | H94 → H95. Records B51–B55. Counts become B55/P58/Q34/R5. |
| `03_Integrated_Design.md` | H78 → H79. Section 75 states these rulings. |
| `00_Design_Guide.md` | H94 → H95. The current D01 entry for this question points here. |
| `Historical_Archive/D01_H6_Previous_Shared_Documents.zip` | Guide H94, baseline H24, register H94, and integrated design H78, byte for byte, with a digest manifest. |

H1–H5 remain in place. This package does not add an implementation, a mailbox, or a runtime check.
