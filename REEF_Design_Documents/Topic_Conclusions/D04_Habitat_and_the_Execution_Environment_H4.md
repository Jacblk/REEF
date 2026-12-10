# REEF Topic Conclusion Package | D04: Environment of the member's own QEMU

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H4, dated 2026-12-10.
- Status: the owner added the environment rules for credentials, a guest the member breaks, one Core-stored QEMU snapshot, a separate 10 GB important-data allocation, and loss caused by a crash of that QEMU. B68 and B69 stay in force.
- Confirmation: D04-002 adds B70. D04-003 adds B71. D04-004 adds B72. D04-005 adds B73. D04-006 adds B74. [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) remains the source for D04-001 / B68. [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) remains the source for D08-005 / B69.
- Basis: Michael's decisions on 2026-12-10 (Asia/Shanghai). At 12:06 he said, in his words: 「共享基线写着「B16 并不意味着所有私人记忆都放在 Core」。这个继续生效，但因崩溃丢失不负责（成员自己想办法）」. At 12:07 he clarified: 「我指的是qemu崩溃」. Earlier the same day he said: 「密钥放在core里，成员给自己弄坏了自己想办法（应该在环境说明里加上这一点），允许在每个人在core里保存一个qemu快照（出生时分配安装的镜像，成员可以自己改），并另外分配10gb存储重要数据（不是指个人记忆那些）」, and then 「记忆等个人数据难道不是另外存储的吗」.
- Design source: `06b04e0a2ee12759da715ddab5843593ccfeee92`, shared baseline H28, decision register H98, integrated design H82, D04/H3, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record these environment rules. Do not change runtime code, tests, or a live VM. Do not decide where the 10 GB is stored, who may restore the snapshot, or how many times it may be restored.

## 1. Confirmed decisions and their limits

### D04-002 / B70: Model credentials stay in Core

Model credentials and keys stay in Core. This answers question 2 in [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) section 4. The rule stays as it is. Being root inside the guest does not give the member those keys. They must not enter the guest image, the guest disk, or the tool channel.

### D04-003 / B71: A member who breaks its own QEMU deals with it

If a member breaks its own QEMU, the member deals with it itself. Core is not responsible for recovering a guest the member broke. This answers question 4 in D04/H3 section 4. Michael asked that this point be added to the environment description. Section 2 of this package is that description.

### D04-004 / B72: One QEMU snapshot, stored in Core

Each member may keep one QEMU snapshot stored in Core. That snapshot starts as the image assigned and installed for the member at birth. The member may change that snapshot. This package records only that allowance. It does not say who may restore the snapshot, how many restores are allowed, or whether rollback is automatic.

### D04-005 / B73: 10 GB for important data, separate from personal memory

Each member is allocated 10 GB of storage for important data. This allocation is not personal memory. Michael then pointed out that memory and other personal data are stored separately.

On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, Core keeps those stores outside the member's QEMU: member memory in `memories/memories.sqlite` (`reef/core/_impl/runtime.py` provisions `memories/`, and `reef/memories/_impl/store.py` stores `memories.sqlite`), conversations in `conversations/messages.sqlite3` (`reef/core/_impl/conversations.py`), and member private data in `members/private/<member_id>/private.sqlite` (`reef/members/_impl/registry.py` with `reef/members/_impl/runtime.py`, as named in [docs/local-decisions.md](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/local-decisions.md)). That is a fact about the current profile. It is not a design rule that all personal memory must live in Core.

The shared-baseline sentence "B16 does not imply that all private memory resides in Core" remains in force. This package does not reword it, remove it, or supersede it. Michael did not say where the 10 GB physically lives. That location stays open.

### D04-006 / B74: Loss from a crash of the member's own QEMU

If the member's own QEMU crashes and data is lost, Core is not responsible. The member deals with it itself. Michael's words at 12:06 were that loss from a crash is not Core's responsibility and the member finds its own way. At 12:07 he said he meant a QEMU crash: 「我指的是qemu崩溃」.

This ruling sits next to B71. B71 is the member breaking its own guest. B74 is data lost because that QEMU crashed. Both say the member deals with it and Core does not take on the recovery. B74 covers a crash of the member's own QEMU. It does not cover a crash of Core, and it does not cover a crash of the outer virtual machine. The baseline sentence "B16 does not imply that all private memory resides in Core" stays in force beside this ruling.

## 2. Environment description

This section is the environment description for a member's own QEMU habitat. Michael asked on 2026-12-10 that the point about a member who breaks its own QEMU be written into the environment description (环境说明). There is no separate file by that name. This section is that place in the design documents.

Inside its own QEMU the member is root and may install software and modify system files (B68, recorded in D04/H3). The QEMU boundary still isolates that guest from the host. The member is not root on the outer machine named by B16.

If the member breaks that QEMU, the member deals with it itself. Core does not recover the guest the member broke (B71).

If that QEMU crashes and data is lost, Core is not responsible. The member deals with it itself (B74). The crash in this sentence is a crash of the member's own QEMU. It is not a crash of Core and not a crash of the outer virtual machine.

Model credentials stay in Core. Root in the guest does not hand the member those keys (B70).

Each member may keep one QEMU snapshot in Core. It begins as the image assigned and installed at birth, and the member may change it (B72). This description does not add a restore procedure.

Each member also has 10 GB for important data. That 10 GB is not personal memory (B73). Memory and other personal data are a separate store. On the current `main` profile they sit outside the QEMU, in the paths named in section 1. The sentence "B16 does not imply that all private memory resides in Core" remains in force. Where the 10 GB itself is placed is not decided here.

## 3. Questions from D04/H3 section 4

| Question in D04/H3 section 4 | Status after this package |
| --- | --- |
| 1. The in-guest dispatcher is also root. What, if anything, must stay out of the member's reach? | Still open. |
| 2. Do model credentials stay on the Core host, out of the guest? | Answered by B70. They stay in Core. The rule is unchanged. |
| 3. The guest has no network adapter. Does "may install software" include a network path? | Still open. |
| 4. If the member breaks the guest, who recovers it? | Answered by B71. The member deals with it. Core does not recover that guest. |
| 5. Privacy of in-habitat evidence (B69) against checks that want a complete guest record. | Still open. [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) remains the source. |

Two further points are not decided, and this package does not decide them:

- Where the 10 GB of important data physically lives.
- Who may restore the one QEMU snapshot, how many restores are allowed, and whether any rollback is automatic.

## 4. What this package does not change

| Item | Status |
| --- | --- |
| "B16 does not imply that all private memory resides in Core" | Remains in force, word for word, in the shared baseline. Not reworded and not superseded. |
| Member is root inside its own QEMU | B68. Source remains D04/H3. |
| Gaps in in-habitat evidence need not be investigated | B69. Source remains D08/H8. |
| One outer virtual machine | B16. Unchanged, including the sentence named above. |
| Runtime code, tests, and VM state | Unchanged by this package. |
| Historical experiment verdicts and source digests | Unchanged. |

## 5. Relationship to earlier D04 packages

H2 remains the source for the single outer virtual machine. H2's own label D04-001 refers to B16. H3's label D04-001 refers to B68. Those two packages keep the labels they were published with. H4 uses D04-002 through D04-006 for the decisions in section 1 so this round does not add another D04-001. H3 remains the current source for the member's root privilege. H4 is the current D04 entry for the environment description and for B70–B74.

## 6. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H4.md` | This confirmation. Current D04 entry for the environment description and for B70–B74. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H3.md` | Source for B68. Its section 4 questions 2 and 4 are answered here. Questions 1, 3, and 5 stay open. |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H8.md` | Source for B69. Unchanged. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md` | Source for the single outer VM (B16). |
| `01_Shared_Baseline.md` | H28 → H29. Adds B70–B74. The B16 memory sentence stays. |
| `02_Decision_Register.md` | H98 → H99. Records B70–B74. Counts become B74/P58/Q34/R5. |
| `03_Integrated_Design.md` | H82 → H83. Section 79 states these rulings. |
| `00_Design_Guide.md` | H98 → H99. Points the current D04 environment entry to H4. |
| `Historical_Archive/D04_H4_Previous_Shared_Documents.zip` | Guide H98, baseline H28, register H98, and integrated design H82, byte for byte, with a digest manifest. |

H1, H2, and H3 remain in place. This package does not change `main` and does not change a running VM.
