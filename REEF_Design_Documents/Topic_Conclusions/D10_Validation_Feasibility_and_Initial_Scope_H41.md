# REEF Topic Conclusion Package | D10: First-Version Stable Operation

- Topic: D10 | Validation, feasibility, and initial scope.
- Handoff version: H41, dated 2026-12-06.
- Status: the owner confirmed what the first version must be able to carry out before it may be called ready for stable operation, and what that bar does not include.
- Later ruling, 2026-12-07: [D01/H6](D01_Individual_Identity_Birth_and_Lifecycle_H6.md) decides what happens when the named human is unavailable. This package's defer table does not list succession for that named human. D01/H6 does not add the question to the defer table, and it does not open D05 or D07.
- Later ruling, 2026-12-07: [D01/H7](D01_Individual_Identity_Birth_and_Lifecycle_H7.md) (B56–B60) defines first-version birth-request fields, local durable Core storage and retention, workflow, fallback, and append-only stage logging as refinements of "Human-submitted birth" inside B48, while keeping outbound reminder email in the paused mailbox-credentials gap (B54) with no new blocker.
- Later ruling, 2026-12-07: [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) (B61–B66) closes first-version inheritance and resource responsibility, first-version non-birth cross-member concurrency inside B48, and Stage-A termination reminder timing (1-hour wait, clock-stop reply rule, and 24-hour post-clock-stop re-trigger), and companion [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (B67) sets the matching first-version no-successor boundary for public governance rule maintenance. D05, D07, Q12 off-host proof, and the paused credentials/measurement gaps remain outside B48.
- Implementation update, 2026-12-07: [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`) added direct execution of in-scope decision-model approvals (`execute_decision` and resource allocation) on `main`, closing the read-only advisory Laya gap recorded in §2.
- Implementation update, 2026-12-07–2026-12-08. [PR #41](https://github.com/Jacblk/REEF/pull/41) (`9caeeb748c687af1d4da6ecc3916f8cc52895a47`, B56–B61 birth-request contract and zero implicit inheritance), [PR #42](https://github.com/Jacblk/REEF/pull/42) (`c604d1624f64f17de1653dc04f4288d04d91da2a`, B51–B55 and B62–B67 lifecycle concurrency, retention, timeout, and owner-only governance), and [PR #43](https://github.com/Jacblk/REEF/pull/43) (`b942d42bd56ea14cf310af9826defa3a299520c0`, B46 total private-state loss continuation and the consolidated six-item B48 automated local end-to-end acceptance suite) added local implementations and tests on `main` for all six B48 Must items, documented in [docs/validation.md](https://github.com/Jacblk/REEF/blob/b942d42bd56ea14cf310af9826defa3a299520c0/docs/validation.md). Deferred and paused items in §1 remain outside local fixture acceptance.
- Implementation update, 2026-12-08–2026-12-09: [PR #45](https://github.com/Jacblk/REEF/pull/45)–[PR #47](https://github.com/Jacblk/REEF/pull/47) exposed v1 lifecycle/state-loss APIs across `CoreService`, CLI, and desktop and added the optional Core reminder mailbox (paused by default); [PR #48](https://github.com/Jacblk/REEF/pull/48)–[PR #50](https://github.com/Jacblk/REEF/pull/50) hardened malformed conversations startup and desktop `@` mentions; [PR #52](https://github.com/Jacblk/REEF/pull/52) (`4c0148bd15b87649255b4b5d3a4a3140ab425c2e`) sealed existing opt-in call traces and workspace snapshots at Stage B; and [PR #51](https://github.com/Jacblk/REEF/pull/51) (`06e8951364b19527b556752f0a9a9346ce019ffd`) plus [PR #53](https://github.com/Jacblk/REEF/pull/53) (`27d64ac38805d2624e386a82788c848d46eb8385`) ported FreeHand-adapted stdlib brain adapters and multi-provider authentication while retiring Codex app-server and removing legacy `default_model`, top-level `core.json["model"]` / virtual `reef-core`, and all-zero `LEGACY_ACCOUNT` compatibility layers. Deferred and paused live items in §1 remain outside local fixture acceptance.
- Implementation update, 2026-12-12. [PR #56](https://github.com/Jacblk/REEF/pull/56) (`f576209ec763929caedce12284f0143433c23946`) merged four lifecycle fixes into `main`. Section 2 records the local regression coverage and the remaining B66 timing gap. The full member QEMU design in [D04/H20](D04_Habitat_and_the_Execution_Environment_H20.md) remains outside B48’s local test scope.
- Confirmation: D10-002 through D10-004 add B48 through B50. B37–B47 stay in force. D10-001/B26 stays the historical layered direction and is not a prerequisite for this bar.
- Basis: Michael's explicit rulings on 2026-12-06, after [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) and [D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md).
- Design source: `46581f00c1cae053bd878b19ce8087a3f8a097fb`, shared baseline H23, decision register H93, integrated design H77, and D10/H1–H40.
- Revision scope: state the first-version bar. Do not treat this as approval of D05, D07, a storage layout, an implementation, or a change to `main`.

## 1. Confirmed decisions and their limits

### D10-002 / B48: The first-version stable-operation bar

"Ready for stable operation" in the first version means the system can carry out the lifecycle capabilities that are already in force. It does not mean that every historical G-layer experiment has passed, and it does not mean that social, payment, or self-modification work is done.

The system must be able to carry out all of the following:

| Must | In-force rule |
| --- | --- |
| Human-submitted birth | A human member submits the birth. The commit saves the identity record and the minimum starting state together (B37, B04). First cognition is afterward and is not birth. Laya may precheck and queue. Laya never triggers the commit. |
| Named-human termination | The named human, currently Michael, terminates in two stages with no waiting period (B39, B40). Stage A closes new wake-ups, powers, and commitments. Stage B writes the final record. The default is to seal, not to delete immediately (B42, B50). |
| Three stop paths | A member may request an emergency stop, suspension, or isolation of itself or of another member. Laya may approve, and Core executes with no human review. The named human's stop is executed immediately. Core's automatic path uses the closed catalog in B49. Stopping is never termination (B43). |
| Per-member serialization | Lifecycle operations for one member are serialized. Laya may re-check at commit, including before Stage B, and can only block or defer (B44). |
| Total state loss | The same member continues. The loss is disclosed: what was lost, when, and what the member continues from. The loss is not termination and not a new birth (B46). |
| Laya's in-force role | Laya may manage, allocate, and approve in scope. Core executes those decisions directly. Laya still cannot create a member, terminate a member, delete member data, or authorize a copy (B47). |

The following are not part of this bar. They may be done later. Leaving them undone does not by itself keep the first version from meeting the bar. (The read-only advisory Laya gap originally recorded in §2 was closed on `main` on 2026-12-07 by [PR #34](https://github.com/Jacblk/REEF/pull/34).)

| Not part of this bar | What the ruling does |
| --- | --- |
| Social, payment, and self-modification (D05/D07) | Not required. B30–B35 stay in force for their own scope. They are not prerequisites for this bar. |
| Local model credentials | One of the three operational gaps Michael paused. Not part of this design bar. |
| Resource-ledger measurements | One of those three paused gaps. Not part of this design bar. |
| Habitat instances | One of those three paused gaps. Not part of this design bar. |
| Off-host proof (Q12) | Deferred. The first version requires only the minimal on-host record. Report "termination decided" separately from "execution confirmed stopped". No off-host independent proof is required for termination or for emergency stop. |
| Host-loss recovery (historical G3) | Not a prerequisite. The existing narrow G-layer direction remains historical and continuing direction. |
| Broader autonomy (historical G4) | Not a prerequisite. The same continuing direction applies. |
| Concrete resource-measurement thresholds | Not a prerequisite. B26's order of work remains historical and continuing direction. Completing those measurements is not required before this bar. |

Human-only creation, human-only termination, no self-termination, no first-version member copy or fork, and Laya's hard exclusions stay in force. This ruling does not reopen them.

### D10-003 / B49: Core's automatic-stop catalog is closed

Core's automatic emergency stop, suspension, and isolation get a complete policy catalog in this first version. The catalog is not a short starter list. Automatic stop is not disabled.

The catalog does not limit the other two paths in B43:

1. A member may still request a stop, suspension, or isolation of itself or of another member. Laya may approve, and Core executes with no human review. If Laya does not approve, Core does not execute that request.
2. When the named human, currently Michael, issues a stop, suspension, or isolation, Core executes it immediately.

Each catalog entry carries a reason, a scope, and an expiry. Stopping is never termination.

The confirmed situations are only these four:

| Situation | Owner's term |
| --- | --- |
| Serious violation | 严重违规 |
| Unrecoverable failure | 不可恢复的故障 |
| Resource exhaustion that would take down the host | 资源用到会拖垮主机 |
| Isolation breach that endangers the host | 突破隔离，危及主机 |

Persistent unresponsiveness is not on the catalog. Harm to other members' safety or data is not on the catalog. Michael was offered those situations and did not choose them.

Ordinary rest, a process exiting, and casual chat text are not an automatic stop.

B06's earlier examples are not a substitute for this catalog. B06 still separates an infrastructure stop from identity termination. This catalog is the closed list for Core's automatic stop.

### D10-004 / B50: Retention is an indefinite seal (Q16)

Q16 is decided. It is not deferred.

After termination, data is sealed indefinitely until a human decides to delete it. There is no automatic deletion and no default numbered retention period. Only a human may decide to delete. Laya may at most schedule a deletion a human has already authorized.

Sealing is not deletion. B17 still makes the terminated identity unrestorable. This ruling does not choose a storage layout.

## 2. The Laya requirement and resolved code gap

The in-force role is B47. Laya may manage, allocate, and approve in scope. Core executes those decisions directly. Laya still cannot create a member, terminate a member, delete member data, or authorize a copy.

At H41 (`70a548fa0425a6e5d3ca3fb04ea20e51317fc00e`), `main` still treated Laya as read-only advisory: [docs/local-decisions.md](https://github.com/Jacblk/REEF/blob/70a548fa0425a6e5d3ca3fb04ea20e51317fc00e/docs/local-decisions.md) said Core could request a bounded, read-only judgment and that a selected candidate was a suggestion. That gap blocked the first-version stable-operation bar.

On 2026-12-07, [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`) closed that gap on `main`. As documented in [docs/local-decisions.md](https://github.com/Jacblk/REEF/blob/d5447168ddaacfade7b18913e60043609178649c/docs/local-decisions.md), `execute_decision` and resource allocation now execute in-scope decision-model approvals directly through `DecisionModel.evaluate` / `LocalDecisionAdapter` with no further human approval step, while enforcing B47's hard exclusions and keeping `evaluate_decision` as a non-executing preview. The earlier read-only advisory Laya gap therefore no longer blocks this bar.

On 2026-12-07–2026-12-08, three pull requests added local lifecycle behavior and automated tests on `main`. These were [PR #41](https://github.com/Jacblk/REEF/pull/41) (`9caeeb748c687af1d4da6ecc3916f8cc52895a47`, B56–B61 birth-request contract and zero implicit inheritance), [PR #42](https://github.com/Jacblk/REEF/pull/42) (`c604d1624f64f17de1653dc04f4288d04d91da2a`, B51–B55 and B62–B67 lifecycle concurrency, retention, reminder/timeout, and owner-only governance), and [PR #43](https://github.com/Jacblk/REEF/pull/43) (`b942d42bd56ea14cf310af9826defa3a299520c0`, B46 total private-state loss continuation and the consolidated six-item B48 acceptance suite in [tests/core/test_v1_stable_operation_bar.py](https://github.com/Jacblk/REEF/blob/b942d42bd56ea14cf310af9826defa3a299520c0/tests/core/test_v1_stable_operation_bar.py) and [tests/core/test_total_state_loss.py](https://github.com/Jacblk/REEF/blob/b942d42bd56ea14cf310af9826defa3a299520c0/tests/core/test_total_state_loss.py), summarized in [docs/validation.md](https://github.com/Jacblk/REEF/blob/b942d42bd56ea14cf310af9826defa3a299520c0/docs/validation.md)). The suite exercises specific Core lifecycle, storage, and decision-execution cases. Live vendor/OAuth credentials, live reminder mailbox transport, live KVM Habitat instances, live resource-ledger measurements, D05/D07, Q12 off-host proof, G3 host-loss recovery, and post-v1 multi-party Q24 governance succession remain deferred or paused outside that fixture scope.

On 2026-12-08–2026-12-09, subsequent pull requests on `main` completed the operator surface, optional reminder transport, sealing completeness, and multi-provider authentication cleanup: [PR #45](https://github.com/Jacblk/REEF/pull/45) (`15a1d367639748073ad343ef35430be170383eea`) and [PR #46](https://github.com/Jacblk/REEF/pull/46) (`b320a6f66250311e10b63c81acb0b86cd76d1bc4`) exposed v1 lifecycle, birth-queue, governance, and B46 state-loss controls in `CoreService`, CLI, and desktop; [PR #47](https://github.com/Jacblk/REEF/pull/47) (`6f0e50def61b7a4adf6bb1a6619ad3719ddfe99b`) added the optional Core `ReminderMailbox` SMTP/IMAP transport ([docs/reminder-mailbox.md](https://github.com/Jacblk/REEF/blob/6f0e50def61b7a4adf6bb1a6619ad3719ddfe99b/docs/reminder-mailbox.md), paused by default); [PR #48](https://github.com/Jacblk/REEF/pull/48) (`955aef5fad1685a2a52b44a7093b68e687bd3a33`)–[PR #50](https://github.com/Jacblk/REEF/pull/50) (`98b398e90ce1d80724382a167734f6e942bca94c`) kept Core running when only the conversations SQLite store is malformed and tightened desktop `@` mention UX; [PR #52](https://github.com/Jacblk/REEF/pull/52) (`4c0148bd15b87649255b4b5d3a4a3140ab425c2e`) sealed existing opt-in call traces and workspace snapshots at Stage B; and [PR #51](https://github.com/Jacblk/REEF/pull/51) (`06e8951364b19527b556752f0a9a9346ce019ffd`) plus [PR #53](https://github.com/Jacblk/REEF/pull/53) (`27d64ac38805d2624e386a82788c848d46eb8385`) ported FreeHand-adapted stdlib brain adapters and multi-provider authentication ([docs/model-authentication.md](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/model-authentication.md), with Core-private `0o600` API keys by default, opt-in `--allow-env`, loopback-only `auth_method="none"` local routes, and OAuth `logout()` revocation) while retiring Codex app-server and removing legacy `default_model`, top-level `core.json["model"]` / virtual `reef-core`, and all-zero `LEGACY_ACCOUNT` compatibility layers. Live vendor/OAuth credentials, live reminder mailbox transport, live KVM Habitat instances, live resource-ledger measurements, D05/D07, Q12 off-host proof, G3 host-loss recovery, and post-v1 multi-party Q24 governance succession remain deferred or paused outside local fixture acceptance.

On 2026-12-12, [PR #56](https://github.com/Jacblk/REEF/pull/56) merged into `main` at [`f576209ec763929caedce12284f0143433c23946`](https://github.com/Jacblk/REEF/commit/f576209ec763929caedce12284f0143433c23946). Seven focused local regression tests passed at that revision across the four fixes described in [the validation record](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/docs/validation.md#L104-L119).

- **[Termination intent (B40)](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/tests/core/test_decision_execution.py#L318).** Stage B confirmation, withdrawal and clock stop require the original `stage_a_id`. A delayed action for a withdrawn request cannot act on a new Stage A for the same member.
- **[Stop priority (B63)](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/tests/core/test_decision_execution.py#L393).** A named-human or automatic catalog stop can take effect during a Stage B model re-check and invalidates the pending confirmation.
- **Seven-day timeout (B52–B55).** Core checks the [birth deadline](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/tests/core/test_birth_requests.py#L887-L972) at approval, after model review and at final resource admission, even before the next reminder sweep. An [expired Stage A](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/tests/core/test_lifecycle_governance.py#L156) leaves the member suspended under B55.
- **[Reviewer-note retention (B57)](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/tests/core/test_birth_requests.py#L472).** Workflow deletion returns `delete_reviewer_note_first` while a committed note remains. The named human must explicitly delete the note before removing the workflow record.

**B66 timing gap.** [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) sets a 1-hour initial wait and a 24-hour wait after the named human stops the clock. Core [resets `ready_since_ns` at clock stop](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/core/_impl/decision_execution.py#L672-L674) and [checks it](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/core/_impl/decision_execution.py#L598-L599) against the same [1-hour threshold](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/core/_impl/decision_execution.py#L46). With a simulated clock and an in-memory sender, evaluation after an email reply sent nothing at 1 hour minus 1 nanosecond and sent a second reminder at exactly 1 hour. That started the next seven-day cycle 23 hours early. The [B48 test](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/tests/core/test_v1_stable_operation_bar.py#L312-L318) advances directly to 24 hours, leaving earlier sends undetected. This behavior falls short of B66 at that revision.

[PR #55](https://github.com/Jacblk/REEF/pull/55) recorded the confirmed member QEMU design on `design`, summarized in [D04/H20](D04_Habitat_and_the_Execution_Environment_H20.md). B48 excludes live Habitat instances from its first-version bar. PR #56 left the new guest configuration unimplemented and untested.

## 3. What this package does not reopen

| Item | Status |
| --- | --- |
| Who may create a member | B04. Only a human member. |
| Who may terminate a member | B06 and B39. Only a human, and currently the named human. A member cannot request its own termination. [D01/H6](D01_Individual_Identity_Birth_and_Lifecycle_H6.md) adds that the first version has no successor when that human is unavailable. |
| Member copy or fork | B45. Not in the first version. |
| Laya's hard exclusions | B47. No create, terminate, delete member data, or authorize a copy. |
| Birth commit, two-stage termination, per-member queue, total state loss | B37, B40, B44, and B46. They are inside the must table. |
| B26 layered direction | Historical and continuing direction for later validation. Not a prerequisite for this bar. |
| Synthetic-identity test mechanics | Left as D10/H1 left them where they are only about how a fixture is built. They do not reopen Q13, Q15, or Q16. |

## 4. Relationship to earlier D10 packages

H40 remains the evidence package for the deferral-and-recall attempt. H2 remains the source for B26. H1 remains the source for the original scenario matrix. Where H1 or H2 says that Q13 or Q15 is unresolved, B37 and B46 supersede that status. Where H1 leaves Q16 as an open retention period, B50 supersedes that status. Where a package treats passing G3 host-loss recovery, G4 broader autonomy, or a concrete measurement threshold as required before the system can be ready, B48 supersedes that requirement. The packages themselves stay in place as historical records.

## 5. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md` | This confirmation. Current D10 entry for the first-version stable-operation bar. |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md` | Source for B37–B46. H41 closes the catalog and Q16, which H5 had left open, and defers the off-host proof H5 had left open. |
| `Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md` | Source for B47. H41 originally recorded the read-only advisory code gap as blocking this bar (closed on `main` by [PR #34](https://github.com/Jacblk/REEF/pull/34)). |
| `01_Shared_Baseline.md` | H23 → H24. Adds B48–B50 and aligns B41–B43 and B47 with those rulings. |
| `02_Decision_Register.md` | H93 → H94. Records B48–B50. Counts become B50/P58/Q34/R5. |
| `03_Integrated_Design.md` | H77 → H78. Section 74 states this bar. |
| `00_Design_Guide.md` | H93 → H94. The current D10 entry for this bar points here. |
| `Historical_Archive/D10_H41_Previous_Shared_Documents.zip` | Guide H93, baseline H23, register H93, and integrated design H77, byte for byte, with a digest manifest. |

H1–H40 remain in place. This package does not add an implementation or a runtime check.
