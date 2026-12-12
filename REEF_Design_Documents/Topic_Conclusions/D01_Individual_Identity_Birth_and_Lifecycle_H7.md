# REEF Topic Conclusion Package | D01: Birth Requests, Storage, Retention, and Stage Recording

- Topic: D01 | Individual identity, birth, and lifecycle.
- Handoff version: H7, dated 2026-12-07.
- Status: the owner confirmed the first-version birth-request contract: request fields, privacy split and visibility, local Core storage and retention, request states, the global birth queue with two-step approval, the 24-hour reminder trigger and clock-stop reply rule, deterministic Core fallback when Laya is unavailable, append-only stage recording, and alignment with the first-version stable-operation bar.
- Later ruling, 2026-12-07: [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) (B61–B66) closes first-version inheritance and resource responsibility, first-version non-birth cross-member concurrency inside B48, and Stage-A termination reminder timing (1-hour wait, clock-stop reply rule, and 24-hour post-clock-stop re-trigger), and companion [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (B67) sets the first-version no-successor governance boundary. Sentences below that leave those four items open reflect the status before D01/H8 and D08/H7. The storage engine stays unchosen and mailbox setup stays paused.
- Implementation update, 2026-12-07–2026-12-08: [PR #41](https://github.com/Jacblk/REEF/pull/41) (`9caeeb748c687af1d4da6ecc3916f8cc52895a47`) implemented the B56–B60 birth-request contract (fields, three-way privacy split, global serial birth queue, 24-hour reminder/clock-stop handling, deterministic Core fallback, and append-only stage log) on `main`; [PR #42](https://github.com/Jacblk/REEF/pull/42) (`c604d1624f64f17de1653dc04f4288d04d91da2a`) connected it to the serialized Core admission/retained-storage gate, and [PR #43](https://github.com/Jacblk/REEF/pull/43) (`b942d42bd56ea14cf310af9826defa3a299520c0`) included it in the B48 local acceptance suite. Outbound reminder mailbox credentials remain paused.
- Implementation update, 2026-12-08: [PR #45](https://github.com/Jacblk/REEF/pull/45) (`15a1d367639748073ad343ef35430be170383eea`) and [PR #46](https://github.com/Jacblk/REEF/pull/46) (`b320a6f66250311e10b63c81acb0b86cd76d1bc4`) wired the birth-request queue, two-step approval, and ephemeral reviewer-note handling into `CoreService`, CLI, and desktop, and [PR #47](https://github.com/Jacblk/REEF/pull/47) (`6f0e50def61b7a4adf6bb1a6619ad3719ddfe99b`) added the optional Core `ReminderMailbox` transport (paused by default; live mailbox credentials remain paused).
- Implementation update, 2026-12-12. [PR #56](https://github.com/Jacblk/REEF/pull/56) (`f576209ec763929caedce12284f0143433c23946`) separated the two deletion decisions on `main` (B57) by returning `delete_reviewer_note_first` with both records intact if a committed reviewer note still exists when the named human requests workflow cleanup.
- Confirmation: D01-019 through D01-023 add B56 through B60. B04, B06, and B37–B55 stay in force.
- Basis: Michael's explicit confirmation on 2026-12-07 (Asia/Shanghai) of all 13 birth-request design rulings, together with his same-day clarification that the optional reviewer-note body is attached at submission only, treated as a human-only private/restricted note (excluded from Laya, all members, stage logs, and reminder emails), retained until explicit human deletion on `committed`, and discarded immediately on `withdrawn` or `rejected`.
- Design source: `3991d5c2ae03d3ce1678da419b9dc8bff4f41f70`, shared baseline H25, decision register H95, integrated design H79, D01/H1–H6, D09/H6, and D10/H41.
- Revision scope: define the birth-request contract that refines human-submitted birth inside B37 and B48. Do not treat this as choosing a database engine, setting numeric disk/duration quotas, configuring a mailbox, opening D05 or D07, or changing `main`.

## 1. Confirmed decisions and their limits

### D01-019 / B56: Birth request fields, privacy split, and visibility

A birth request carries a minimal structured set of fields split into non-private management metadata, an optional private initial note for the new member, and an optional human-only private reviewer note:

| Category | Fields | Rules and boundaries |
| --- | --- | --- |
| Required (mandatory or system-bound) | `request_id` (unique stable intent ID), authenticated `requester` identity, explicit `create_member` intent declaration | Retries reuse the same `request_id` and stay idempotent. Reusing a `request_id` with different parameters is rejected as a conflict. `requester` is bound from authentication—the named human in the first version (B04, B51)—never free-typed and never an existing member. Casual chat text is never a birth request. |
| Optional | Initial display name, brief initial note / welcome context, brief reviewer note for the human approver | The initial display name may be omitted (leaving only the assigned ID) and may be changed by the member after birth. The initial note may be empty; it is strictly background or a non-binding suggestion/invitation, never a mandatory lifelong goal or preset personality (B05, B08). The reviewer note is optional and may be attached at submission time only (consistent with B58's ban on in-place edits; approval or rejection actions do not add a separate post-submission reviewer-note body); it is a human-only approval memo and is never delivered to the new member. |
| Explicitly excluded | Fixed personality or permanent lifelong goals, model/brain or API-credential selection, member copy/fork parameters | Excluded to preserve member autonomy (B05, B08), keep first cognition after birth and local model credentials paused (B37, B48), and uphold the first-version ban on copying or forking members (B45). |
| First-version resource terms | Core's default baseline allocation envelope plus finite-resource disclosure | Humans do not enter per-request byte or duration numbers in the first version. Every request notes that it runs under Core's baseline envelope with finite resources and no promise of unlimited growth or free permanent storage (B22), without reopening the paused resource-ledger measurements gap (B48). |

**Privacy split and visibility:**

- Non-private management metadata (`request_id`, requester, timestamps, status, optional display name, and presence/digest only of any initial note and of any reviewer note—never either note body) is separated from both the optional initial-note body and the optional reviewer-note body.
- The initial-note body is private content written only into the new member's private starting state upon atomic birth commit (B37). It never appears in Core's stage logs or in Core's reminder emails (B19, B54).
- The reviewer-note body is a human-only private/restricted note separated from management metadata and from member private state. Only the named human may write it (at submission) and read it. Core handles it strictly within its entrusted scope for local durable storage and display to the named human, subject to B19's least-privilege rules and disclosed trust assumptions for the outer VM and host's most privileged operators. It never enters the new member's private starting state, never appears in Core's stage logs or Core's reminder emails (B19, B54), and confers no post-commit access to the member (B38).
- Only the named human and Core may access birth requests. Laya inspects non-private management metadata only for capacity precheck and commit re-check, and never reads either the initial-note body or the reviewer-note body. Neither the newly born member (after commit) nor other existing members may view birth-request records or reviewer-note bodies.

### D01-020 / B57: Birth request storage and retention

Core stores birth requests durably on local storage inside the single outer VM (B16), alongside Core's lifecycle records and separated from post-birth member private data. This sets the durability requirement—requests and their logs survive Core restarts—without selecting a specific database engine.

**Retention rules:**

- Completed non-private workflow records (`committed`, `withdrawn`, `rejected`) are kept indefinitely with no automatic deletion until a human explicitly deletes or cleans them, consistent with B50's no-automatic-deletion rule.
- For a `committed` request, any attached human-only private reviewer-note body is kept in Core's local restricted birth-request storage—separated from the new member's private store and conferring no post-commit access to the member (B38)—until the named human explicitly deletes it.
- Any optional private initial-note draft and any optional human-only private reviewer-note body attached to a `withdrawn` or `rejected` request are discarded immediately when the request reaches `withdrawn` or `rejected`. No unused private draft or reviewer-note body is kept for an uncommitted request.

### D01-021 / B58: Birth request states, global queue, immutability, and two-step approval

A birth request moves through five states—two in-progress and three irreversible terminal states:

| State | Kind | Meaning |
| --- | --- | --- |
| `submitted` | In-progress | Core has authenticated the human requester, validated the request shape, and recorded the `request_id`. |
| `queued` | In-progress | Laya (or Core's deterministic fallback) has prechecked capacity and placed the request in the global birth queue awaiting resources or the named human's final approval. |
| `committed` | Terminal | The named human approved commit, the commit re-check passed, and Core atomically saved the identity record and minimum starting state (B37). Creator rights end at commit (B38). Cannot be withdrawn afterward; ending the member later requires formal termination (B40). |
| `withdrawn` | Terminal | Cancelled before commit—either voluntarily by the named human (`human_cancelled`) or automatically after the 7-day reminder timeout (`timeout`, B52–B55). Leaves the queue uncommitted. |
| `rejected` | Terminal | Refused due to invalid format, unauthorized requester (such as a non-human), `request_id` parameter conflict, hard precheck failure, or explicit rejection by the named human. |

**Workflow, queue ordering, and immutability:**

- **Two-step approval:** Step 1 is human submission followed by precheck and queuing. Step 2 requires an explicit final approval/commit trigger from the named human, followed by a commit re-check (B44, B47) and Core's atomic commit (B37). Laya never triggers the commit. If the commit re-check fails, it blocks or defers the commit without creating the member.
- **Global birth queue and serial commits:** All birth requests enter one global birth queue ordered FIFO by default. Laya may reorder non-terminal queued items within B47, and the named human may select which queued item to act on next. Final birth commits execute serially, one at a time, to prevent concurrent capacity races. No fixed numeric queue cap is set in the first version; obvious capacity exhaustion is refused or deferred at precheck.
- **Voluntary withdrawal and no in-place edits:** Before `committed`, the named human may withdraw a request at any time (`withdrawn`, reason `human_cancelled`). Queued requests cannot be edited in place; changing any field requires withdrawing the existing request and submitting a new request with a fresh `request_id`. Replaying the same `request_id` with identical inputs returns the existing state; replaying it with altered inputs is rejected as a conflict.

### D01-022 / B59: 24-hour reminder trigger, clock-stop reply rule, and deterministic fallback

**Reminder trigger and clock-stop reply:**

- Once a queued birth request is ready and awaiting the named human's decision, if it remains unapproved and unwithdrawn for **24 hours**, Core sends the fixed-format non-private reminder email from the dedicated REEF mailbox to the named human's address (B54). The 7-day timeout clock starts at that send time (B53).
- While mailbox setup remains inside the paused credentials gap (B54), Core sends no reminder email, the 7-day clock does not start, and the queued request waits (B51) rather than being silently withdrawn.
- The named human stops the 7-day clock either through an action inside REEF or (once the mailbox is configured) by replying to the reminder email. Consistent with B53, replying stops the clock only and never triggers a birth commit. Actual approval to commit must be issued through REEF's formal approval entry point. After stopping the clock, the request remains `queued` awaiting approval or withdrawal, and may enter a new 24-hour reminder cycle if left unattended again.

**Deterministic fallback when Laya is unavailable:**

- When Laya is offline or unavailable, Core's deterministic rule-based checks (verifying named-human identity, valid request shape, no `request_id` conflict, and baseline capacity) perform precheck and commit re-check so human-initiated birth can still proceed.
- Consistent with B47 and [D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md), a missing re-check is never treated as a pass, fallback never creates a member without the named human's explicit approval, and the stage log explicitly records that Core's deterministic fallback performed the check.

### D01-023 / B60: Append-only stage logging and first-version bar alignment

Each birth request maintains two non-private structures: its current state and an append-only, non-overwriting stage event log. Neither the private initial-note body nor the human-only private reviewer-note body is written into either structure.

- **Common fields on every log entry:** `request_id`, stage/event type, timestamp, and actor/role (`named_human`, `core`, or `laya`). Requester and approver roles are disclosed separately even when held by the same person, consistent with B39.
- **Stage-specific required fields:**
  - **Submission:** requester identity, submission timestamp, optional display name, and whether an initial note and/or reviewer note is attached (presence/digest only, never body text).
  - **Precheck / queue:** precheck outcome (queued, waiting reason, or rejected reason), queue timestamp, and whether Core's deterministic fallback was used.
  - **Reminder / clock-stop:** Core reminder send timestamp and fixed template identifier (no private content); if stopped, reply timestamp and channel (in-REEF action or email reply).
  - **Approval / commit:** approver identity, approval timestamp, commit re-check outcome (pass, or blocked/deferred reason, noting fallback if used), and atomic commit result (`member_id`, birth timestamp, and creator-rights-ended marker on success; honest failure or unknown status on interruption, with retries reusing the same `request_id`).
  - **Withdrawal / rejection:** category and reason (`human_cancelled`, `timeout`, or `rejected`) and effective timestamp; for `timeout` withdrawals, the reminder send timestamp (aligning with B52), plus confirmation that the request left the queue uncommitted and any attached private initial-note draft and private reviewer-note body were discarded.

**Alignment with the first-version stable-operation bar (B48):**

- These birth-request fields, local durable storage rules, workflow controls, and append-only stage logs refine the "Human-submitted birth" requirement inside [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) (B48).
- Outbound reminder email remains inside the paused mailbox-credentials gap (B54) and does not add a new blocker to B48.

## 2. What this package does not change

| Item | Status |
| --- | --- |
| Who may create a member | B04 and B51. Only the named human member in the first version. No backup or successor human. |
| Birth commit point | B37. Still the atomic save of the identity record and minimum starting state. First cognition is afterward. |
| Creator rights after commit | B38. End at commit, with no standing special access afterward. |
| Storage engine choice | Still unchosen. B57 requires durable local Core storage separate from member private state, without selecting a specific database engine. |
| Resource-ledger measurements and numeric quotas | Still paused (B48). B56 uses Core's default baseline envelope in the first version. |
| Mailbox setup and credentials | Still paused (B48, B54). No email address or credential is recorded. Until configured, no reminder is sent and the 7-day clock does not start. |
| Laya's hard exclusions and execution interface | B47 and B48. Laya still never creates, terminates, deletes member data, or authorizes copies. The earlier read-only advisory Laya gap on `main` was closed on 2026-12-07 by [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`), which adds direct execution of in-scope approvals and no longer blocks the first-version bar. |
| Termination, emergency stops, and sealed data | B06, B17, B39–B43, B49–B50, B52–B55. Unchanged. |
| Inheritance and resource responsibility | Still open, as B04 and B38 left them. |
| Cross-member concurrency outside the birth queue | Still open outside one member's lifecycle queue (B44) and serial birth commits (B58). |
| Social, payment, self-modification, and off-host proof | D05, D07, and Q12 off-host proof remain outside the first-version bar (B48). |

## 3. Earlier text that left these items open

| Earlier text | How to read it now |
| --- | --- |
| D01/H5 §1 and §3, B37, and D01/H6 §2: "Birth request fields and storage engine" not adopted | B56 decides the first-version birth request fields, privacy split, and visibility. B57 decides local durable Core storage and retention. The specific storage engine remains unchosen. |
| D01/H6 §1 and B53: "does not choose the reply's transport" and "does not add a second timer for how long a pending item waits before the reminder is sent" | For queued birth requests, B59 sets a 24-hour wait after the request is ready and awaiting the named human's decision before Core sends the reminder email, and accepts an in-REEF action or email reply to stop the clock (while requiring formal REEF approval to commit). Stage-A termination reminder timing remains as D01/H6 left it. |
| D01/H5 §3 and B44: concurrency outside one member's lifecycle queue not settled | B58 settles birth-request ordering: one global birth queue (FIFO default, Laya reorder allowed in scope, human selectable) with serial final birth commits. Concurrency for other cross-member operations remains open. |
| D09/H6 §4 and B47: deterministic fallback obeys exclusions and does not treat a missing re-check as a pass | B59 applies that rule to birth requests: Core's deterministic rule checks run precheck and commit re-check when Laya is unavailable, never skip the re-check, never commit without human approval, and log fallback usage explicitly. |

## 4. Relationship to earlier D01 packages

H6 remains the source for named-human unavailability, the 7-day timeout from Core's reminder email, and Stage-A termination withdrawal (B51–B55). H5 remains the source for B37–B46. H4 remains the source for human-only creation and termination (B04, B06). H3 remains the source for termination finality (B17). H7 refines human-submitted birth without reopening any of those decisions.

## 5. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H7.md` | This confirmation. Current D01 entry for birth requests, storage, retention, and stage recording. |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H6.md` | Source for B51–B55 (named-human unavailability and 7-day timeout). |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md` | Source for B37–B46. H7 closes birth-request fields, storage boundary, retention, and birth-queue serialization while leaving the storage engine unchosen. |
| `Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md` | Source for B47. H7 records deterministic Core fallback for birth precheck and commit re-check. |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md` | First-version bar (B48). H7 refines its human-submitted birth item while keeping mailbox setup paused. |
| `01_Shared_Baseline.md` | H25 → H26. Adds B56–B60. |
| `02_Decision_Register.md` | H95 → H96. Records B56–B60. Counts become B60/P58/Q34/R5. |
| `03_Integrated_Design.md` | H79 → H80. Section 76 states these rulings. |
| `00_Design_Guide.md` | H95 → H96. The current D01 entry for birth requests points here. |
| `Historical_Archive/D01_H7_Previous_Shared_Documents.zip` | Guide H95, baseline H25, register H95, and integrated design H79, byte for byte, with a digest manifest. |

H1–H6 remain in place. This package does not add an implementation, select a database engine, configure a mailbox, or change `main`.
