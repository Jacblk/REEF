# REEF Topic Conclusion Package | D08: A Core decision does not require complete evidence

- Topic: D08 | Security, permissions, privacy, and governance.
- Handoff version: H9, dated 2026-12-10.
- Status: the owner cancelled, in all situations, every rule under which a Core decision requires complete evidence. Companion [D04/H6](D04_Habitat_and_the_Execution_Environment_H6.md) records that the member QEMU network has no bandwidth limit (B79).
- Confirmation: D08-006 adds B80. [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) remains the source for B69. B70 stays: model credentials remain in Core, outside the guest.
- Basis: Michael's decision on 2026-12-10 at 12:39 (Asia/Shanghai). In his words: 「直接取消所有情况下core决策需要完整证据的规则」. The same sentence began 「不限宽带」, recorded as B79, and then asked for schemes for bringing external traffic in. Those schemes are not recorded here.
- Design source: `fde74ac27f0f3946670cf195f3ddeda933d0bd61`, shared baseline H30, decision register H100, integrated design H84, D08/H8, D04/H5, and `main` at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the cancellation for Core decisions. Do not delete older sentences. Do not change runtime code, tests, a live VM, or a historical sealed package.

## 1. Confirmed decision and its limits

### D08-006 / B80: Core does not need complete evidence to decide

In all situations, every rule under which a Core decision requires complete evidence is cancelled. Core does not need complete evidence to decide, in any situation.

This answers question 5 in [D04/H5](D04_Habitat_and_the_Execution_Environment_H5.md) section 3, and the part of [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) section 4 that asked whether a Core decision still waits for a complete guest record. Member privacy (B69) stays. A gap inside the member's own habitat need not be investigated. B80 adds that the gap also does not stop Core from deciding.

B70 is unchanged. Model credentials stay in Core, outside the member's QEMU. Cancelling a complete-evidence requirement does not move those keys into the guest.

B21 stays. B80 does not create a power to collect private content. B41's minimal on-host termination record stays. That record is not a requirement for a complete in-guest account. The sentence "B16 does not imply that all private memory resides in Core" stays, word for word.

## 2. Design requirements this decision supersedes

Where a document says a Core decision waits for terminal or complete evidence from inside the guest, read this section instead of deleting the older sentence. The pages and the code stay. This package does not edit them.

| Earlier reading | Where it appears | How to read it now |
| --- | --- | --- |
| The harness requires affirmative evidence before continuing past a mutating tool. | [Contracts](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/contracts.md), on `main` at `27d64ac38805d2624e386a82788c848d46eb8385`: "Absent or nonterminal evidence is false. The Reef-owned harness requires affirmative evidence before continuing past a mutating tool." The same wait is in [the agent loop](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/reef-agent.md), section "Durability and limits": a possibly sent mutating tool cannot finish until `operation_complete` establishes terminal evidence. | Superseded as a design requirement. Core does not need that evidence before it decides or continues. The pages stay. The code is unchanged. |
| The harness requires terminal evidence before it continues past a guest tool. | [Core ownership and member habitats](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/core-habitats.md), same commit. The guest-channel paragraph says core looks up the original operation and requires terminal evidence before continuing the harness. Failure to establish completion remains `unknown`. [Contracts](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/contracts.md) also says uncertain child effects require terminal evidence. [The brain capability reference](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/brains/README.md) says only confirmed terminal evidence ends the original turn. | Superseded as a design requirement where it makes Core wait for terminal or complete evidence before continuing or deciding. The pages remain the description of that code. This package does not change the code. |
| The same wait, read from the habitat contract. | [Contracts](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/contracts.md), section "Core and habitats", same commit. Guest-tool outcomes and terminal-operation evidence are distinguished, and an uncertain start or lost tool reply is described with the harness. | Superseded as a design requirement in the same place: Core does not need that complete or terminal guest evidence before it decides or continues. The page stays. |
| Acceptance of an ordinary member habitat waits for a complete guest record. | [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) section 4 item 1, the part about an ordinary member habitat. | Superseded for a Core decision. Core does not need complete evidence to decide. |
| A Core termination decision waits for a complete record from inside the guest. | D08/H8 section 4 item 2, the part that asks whether termination still needs something from inside the guest. | Superseded. Core does not need that complete in-guest record to decide. |
| An unknown or unconfirmed guest-tool result blocks Core until the evidence is complete. | D08/H8 section 4 item 3, the part that asks which unknown results must still block Core. | Superseded. Lack of complete evidence does not block a Core decision. |

## 3. Left in force, because they are not a Core decision that requires complete evidence

These are not cancelled. If a later reading treats one of them as a Core decision that waits for complete evidence, that reading is the part section 2 already supersedes. The items themselves stay.

| Item | Why it stays |
| --- | --- |
| Proof auditors for historical task-proof packages. | [Architecture](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/architecture.md), section "Experiment and evidence layout", says results in `verification/task_lifecycle/` must be derived from raw, sealed evidence rather than a controller's asserted verdict. Grading an old package is not a Core decision. D08/H8 section 2 already left this rule in place. |
| The design register's evidence index, and the historical experiment reports, verdicts, and source digests it points at. | Those rows record what a past run showed. B80 does not turn a failed or partial historical run into a pass and does not delete a retained capture. |
| D08/H8 section 4 item 1, the half about older task-proof auditors. | Those auditors grade packages that already froze their evidence. They are not Core deciding about a live member. |
| Linux VM acceptance and other D10 acceptance checks, where they grade a validation package rather than a Core decision about a member. | Left because this package does not treat a validation grade as a Core decision. |
| "A lost response does not authorize a replacement tool operation." | [docs/core-habitats.md](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/core-habitats.md), same guest-channel paragraph, and the contracts sentence that an uncertain start or lost tool reply does not authorize another launch or a repeated side effect. This stops a second side effect. It is not a demand for a complete account of what the member did. |
| `unknown` as the status when completion was not established, and the rule that `unknown` does not authorize a replacement operation. | [docs/contracts.md](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/contracts.md). Left. B80 removes the requirement to wait for complete evidence before a Core decision. It does not redefine `unknown`, and it does not authorize a second operation. |
| B41's minimal on-host termination record, and reporting "termination decided" separately from "execution confirmed stopped". | The record is minimal and contains no private content. It is not a complete in-guest account. |
| Removal on `main` waiting until the habitat is confirmed stopped, as host observation of the QEMU process. | D08/H8 section 4 item 2 names that wait. It is observation of the process from the host, not a requirement for a complete record from inside the guest. Left. |
| Absence of local model-completion evidence is not permission to replay inference. | [docs/core-habitats.md](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/core-habitats.md). This is about not replaying a model call. Left. |
| B21: if there is no applicable authorization, investigators may leave the result unknown, and may not collect first. | Unchanged. B80 does not grant a collection power. |
| Core requires complete catalog pages at one head and epoch before preparing memory context. | [Member memory](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/member-memory.md). This is pagination of a catalog Core keeps, not a complete record from inside the guest. Left, because this package does not treat that page rule as the guest-evidence gate B80 cancels. |
| A lookup may establish completion without granting record-body access. | Same memory page. The split that withholds the record body stays. |
| Before acknowledging a process result, the guest confirms that member processes have exited. | [docs/core-habitats.md](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/core-habitats.md). This is a check inside the guest, not a Core decision that waits for a complete outside record. Left. |
| Unconfirmed containment stops the dispatcher. | Same page. Guest dispatcher behavior. Left. |

## 4. What this package does not change

| Item | Status |
| --- | --- |
| Model credentials stay in Core | B70. Outside the guest. |
| No firewall; inbound if it can be done; the member may touch anything inside the QEMU | B76, B77, B78. |
| "B16 does not imply that all private memory resides in Core" | Remains in force, word for word. |
| The cancelled 10 GB allocation | R06. There is no confirmed B73. |
| A port-forwarding mechanism | Still open. No scheme is recorded. |
| Runtime code, tests, and VM state | Unchanged. |

H8 remains the source for B69. H9 is the current D08 entry for B80. This package does not change `main`.
