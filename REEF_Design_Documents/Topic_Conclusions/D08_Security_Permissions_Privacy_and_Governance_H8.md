# REEF Topic Conclusion Package | D08: Privacy inside the member's own habitat

- Topic: D08 | Security, permissions, privacy, and governance.
- Handoff version: H8, dated 2026-12-10.
- Status: the owner decided that some evidence may be impossible to find and need not be explicitly investigated. Members may have privacy. The design does not require every action inside a member's own habitat to be fully observable or auditable from outside. Gaps in that evidence are acceptable.
- Confirmation: D08-005 adds B69. Companion [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) (D04-001) adds B68 in the same round. B19 and B21 stay in force and are read with B69.
- Basis: Michael's explicit decision on 2026-12-10 (Asia/Shanghai). In his words and intent, some evidence may be impossible to find, and it need not be explicitly investigated. Members may have privacy.
- Design source: `5b22b3f71b8681ecebfc9da85719ed97b8d065ff`, shared baseline H27, decision register H97, integrated design H81, D08/H1–H7, D04/H3, and the current `main` evidence wording at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the privacy limit on observation of a member's own habitat. Do not treat this as erasing historical experiment evidence, as authorizing collection of private content, or as changing runtime code.

## 1. Confirmed decision and its limits

### D08-005 / B69: Gaps inside the member's own habitat are acceptable

Some evidence may be impossible to find. The design does not require that it be explicitly investigated. Members may have privacy.

Applied to a habitat, this means:

- The design does not require that every action inside a member's own habitat be fully observable from outside.
- The design does not require that every such action be fully auditable from outside.
- A gap in that evidence is acceptable. It is not, by itself, a defect that someone must go and close.
- Nobody is required to investigate solely to fill that gap.

B69 is about actions inside the member's own habitat. It is the privacy reason for leaving those gaps alone.

B19 stays in force. Other Agents and ordinary management services still do not get routine access to private content. A management role is still not a right to read that content. B69 does not promise technical confidentiality against the outer VM or the host's most privileged operators. B19 already withheld that promise.

B21 stays in force. An emergency, an operational duty, or a review duty still does not by itself authorize collecting, sealing, reading, analyzing, transmitting, or keeping private data. If there is no applicable authorization, investigators may still leave a result unknown. They still may not collect first and ask for permission afterward. B69 does not create a new power to collect. It says the opposite direction: a missing observation of the member's own habitat need not be pursued.

B02 stays in force. Memory sharing still defaults to private.

## 2. Statements this decision supersedes

The design requirement that every action inside a member's own habitat must be obtainable, or must be investigated until it is found, is superseded by B69 on 2026-12-10. Where a document states that requirement, read this section instead of deleting the older sentence.

| Earlier reading | Where it appears | How to read it now |
| --- | --- | --- |
| Limited observability is something the design still has to turn into a full outside record of habitat behavior. | B29, which allows "limited observability" and leaves actual Habitat behavior to later topics. [D03/H1](D03_Autonomy_Interests_and_Activity_Rhythms_H1.md) is the source of that phrase. | B69 is the later decision. Limited observability of the member's own habitat includes gaps that need not be investigated. B29's other autonomy rules are unchanged. |
| Guest-tool completion and the guest operation journal are available as a full outside account of what the member did in the guest. | [Core ownership and member habitats](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/core-habitats.md) and [Contracts](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/contracts.md), section "Core and habitats", on `main` at `27d64ac38805d2624e386a82788c848d46eb8385`. Those pages require terminal evidence before the harness continues, and they describe a guest operation journal kept apart from the member. | Superseded where they are read as a requirement that every in-habitat action be fully observable. The pages remain the description of the code at that commit. This package does not edit them. |
| A proof auditor's result must be derived from raw, sealed evidence rather than a controller's asserted verdict. | [Architecture](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/architecture.md), section "Experiment and evidence layout", same commit. The same rule is restated for historical task-proof packages in the design register's evidence index. | Not superseded for those historical packages. An old package is still graded from the raw evidence it sealed. B69 says a future design must not demand that every ordinary action inside a member's own habitat be captured that way. Missing habitat evidence is not repaired by relabeling an old package. |

Historical experiment reports, verdicts, and source digests stay as they are. A past run that required a complete `after/` capture, a privacy file, or a sealed guest journal remains a record of what that run required. B69 does not turn a failed or partial historical run into a pass, and it does not delete a retained capture.

## 3. What this package does not change

| Item | Status |
| --- | --- |
| Private memory by default | B02. Unchanged. |
| Least privilege for other Agents and ordinary management services | B19. Unchanged. |
| No collection of private content without applicable authorization | B21. Unchanged. B69 adds no collection exception. |
| Minimal on-host termination record | B41. Still the record of termination decided, separately from execution confirmed stopped, and still without private content. Whether a missing in-guest journal blocks that record is open in section 4. |
| Indefinite seal until a human deletes | B50. Unchanged. Sealing is not the same as a complete audit of the guest. |
| Historical proof packages | Unchanged. Their auditors still require the raw evidence those packages claimed to seal. |
| Runtime code | Unchanged. |

## 4. Open questions for Michael

B68, recorded in [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md), makes the member root inside its own QEMU. Together with B69, that raises questions this package does not answer.

1. Acceptance. Linux VM acceptance and the older task-proof auditors collect evidence and, for those packages, refuse a verdict that is not backed by raw sealed evidence. B69 says a gap inside the member's own habitat need not be investigated. Which of those collection rules still apply to an ordinary member habitat, and which apply only to the historical experiments that already froze their evidence?
2. Termination sealing. Stage B writes a minimal on-host record and seals the member's data (B40, B41, B50). Removal on `main` waits until the habitat is confirmed stopped. If the member can withhold or destroy evidence inside the guest, Core can still see the QEMU process from the host. Is that host observation enough, or does termination still need something from inside the guest?
3. The guest journal. The dispatcher keeps an operation journal and the harness treats an unconfirmed guest tool as unknown. Unknown does not authorize a replacement. If the member is root, that journal is not independent of the member. Which unknown results must still block Core, and which gaps are simply private under B69?
4. The dispatcher and the control channel. Because the member would be root, it could alter the journal, stop the dispatcher, or interfere with the serial control channel. B69 then makes the resulting gap acceptable. Is that the intended privacy, or must some control record stay outside the member even though the member is root?
5. Credentials. Model credentials stay on the Core host and must not enter the guest. Privacy does not move them into the habitat. Confirming that this boundary is unchanged is still open only in the sense that B68 and B69 do not state a new credential rule.
6. No network, and a broken guest. The current guest has no network adapter, so software cannot be fetched from outside. The boot image is an immutable initramfs. If the member breaks its own guest, recovery is unstated. B69 does not require an investigation of what the member did before the breakage. What Core should do next is open, and is also listed under D04/H3.

## 5. Relationship to earlier D08 packages

H7 remains the source for the first-version governance succession boundary (B67). H6 remains the source for B21. H4 remains the source for B20. H2 remains the source for B19. H8 is the current D08 entry for privacy of actions inside the member's own habitat. It does not approve H1, H3, or H5 as a whole.

## 6. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H8.md` | This confirmation. Current D08 entry for habitat privacy and evidence gaps (D08-005 / B69). |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H3.md` | Companion confirmation. The member is root inside its own QEMU (D04-001 / B68). |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H7.md` | Source for B67. |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H6.md` | Source for B21. |
| `Historical_Archive/D04_H3_Previous_Shared_Documents.zip` | Guide H97, baseline H27, register H97, and integrated design H81, byte for byte, with a digest manifest. |

H1–H7 remain in place. This package does not change `main`.
