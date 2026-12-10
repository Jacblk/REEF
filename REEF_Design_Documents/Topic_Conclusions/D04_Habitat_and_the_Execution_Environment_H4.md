# REEF Topic Conclusion Package | D04: Environment of the member's own QEMU

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H4, dated 2026-12-10.
- Status: the owner added the environment rules for credentials, a guest the member breaks, one Core-stored QEMU snapshot and its restore, loss caused by a crash of that QEMU, and a network adapter on that QEMU using NAT. The 10 GB allocation stated earlier the same day is cancelled and is not in force. B68 and B69 stay in force.
- Confirmation: D04-002 adds B70. D04-003 adds B71. D04-004 adds B72. D04-006 adds B74. D04-007 adds B75. D04-005 does not add a baseline principle. [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) remains the source for D04-001 / B68. [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) remains the source for D08-005 / B69.
- Basis: Michael's decisions on 2026-12-10 (Asia/Shanghai). At 12:25 he said, in his words: 「成员qemu分配网卡，网络使用NAT（和宿主机共用网络）」. At 12:21 he said: 「成员改快照是用成员自己现在想保存的快照去替换先前存储的快照」. At 12:15 he said: 「算了取消10gb这个规则。那个快照可由成员申请，core（core自己决策）恢复」. At 12:06 he said: 「共享基线写着「B16 并不意味着所有私人记忆都放在 Core」。这个继续生效，但因崩溃丢失不负责（成员自己想办法）」. At 12:07 he clarified: 「我指的是qemu崩溃」. Earlier the same day he said: 「密钥放在core里，成员给自己弄坏了自己想办法（应该在环境说明里加上这一点），允许在每个人在core里保存一个qemu快照（出生时分配安装的镜像，成员可以自己改），并另外分配10gb存储重要数据（不是指个人记忆那些）」, and then 「记忆等个人数据难道不是另外存储的吗」.
- Design source: `06b04e0a2ee12759da715ddab5843593ccfeee92`, shared baseline H28, decision register H98, integrated design H82, D04/H3, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record these environment rules and the cancellation. Do not change runtime code, tests, or a live VM. Do not add a limit on snapshot requests or extra conditions for Core's decision.

## 1. Confirmed decisions and their limits

### D04-002 / B70: Model credentials stay in Core

Model credentials and keys stay in Core. This answers question 2 in [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) section 4. The rule stays as it is. Being root inside the guest does not give the member those keys. They must not enter the guest image, the guest disk, or the tool channel.

### D04-003 / B71: A member who breaks its own QEMU deals with it

If a member breaks its own QEMU, the member deals with it itself. Core is not responsible for recovering a guest the member broke. This answers question 4 in D04/H3 section 4. Michael asked that this point be added to the environment description. Section 2 of this package is that description.

### D04-004 / B72: One QEMU snapshot, stored in Core, restored by Core on the member's request

Each member may keep one QEMU snapshot stored in Core. That snapshot starts as the image assigned and installed for the member at birth. When the member changes that snapshot, the member replaces the previously stored snapshot with the snapshot the member now wants to save. At 12:21 Michael said 「成员改快照是用成员自己现在想保存的快照去替换先前存储的快照」. There is still one stored snapshot per member. The new one replaces the old one.

The member may request that this snapshot be restored. Core decides that request itself and restores the snapshot. Michael's words at 12:15 were 「那个快照可由成员申请，core（core自己决策）恢复」. No separate human approval is stated. This package does not add a limit on the number of requests, or other conditions on Core's decision.

### D04-006 / B74: Loss from a crash of the member's own QEMU

If the member's own QEMU crashes and data is lost, Core is not responsible. The member deals with it itself. Michael's words at 12:06 were that loss from a crash is not Core's responsibility and the member finds its own way. At 12:07 he said he meant a QEMU crash: 「我指的是qemu崩溃」.

This ruling sits next to B71. B71 is the member breaking its own guest. B74 is data lost because that QEMU crashed. Both say the member deals with it and Core does not take on the recovery. B74 covers a crash of the member's own QEMU. It does not cover a crash of Core, and it does not cover a crash of the outer virtual machine. The baseline sentence "B16 does not imply that all private memory resides in Core" stays in force beside this ruling.

### D04-007 / B75: The member's QEMU is given a network adapter, and the network uses NAT

The member's QEMU is given a network adapter. Its network uses NAT and shares the host's network. At 12:25 Michael said 「成员qemu分配网卡，网络使用NAT（和宿主机共用网络）」. This answers question 3 in [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) section 4. "May install software" includes this network path.

On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `LinuxQemuDriver.command` in `reef/habitats/_impl/qemu.py` launches the member QEMU with `-nic none`. The code does not yet match this decision. This package does not change the code.

This decision does not state a firewall, inbound access, port forwarding, a bandwidth limit, or a restriction on what the member may reach. Those remain open in section 4.

## 2. Environment description

This section is the environment description for a member's own QEMU habitat. Michael asked on 2026-12-10 that the point about a member who breaks its own QEMU be written into the environment description (环境说明). There is no separate file by that name. This section is that place in the design documents.

Inside its own QEMU the member is root and may install software and modify system files (B68, recorded in D04/H3). The QEMU boundary still isolates that guest from the host. The member is not root on the outer machine named by B16.

The member's QEMU is given a network adapter. Its network uses NAT and shares the host's network (B75). Michael's words at 12:25 were 「成员qemu分配网卡，网络使用NAT（和宿主机共用网络）」. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `reef/habitats/_impl/qemu.py` still launches that QEMU with `-nic none`. The code does not yet match B75. This description does not change the code. It does not state a firewall, inbound access, port forwarding, a bandwidth limit, or a restriction on what the member may reach.

If the member breaks that QEMU, the member deals with it itself. Core does not recover the guest the member broke (B71).

If that QEMU crashes and data is lost, Core is not responsible. The member deals with it itself (B74). The crash in this sentence is a crash of the member's own QEMU. It is not a crash of Core and not a crash of the outer virtual machine.

Model credentials stay in Core. Root in the guest does not hand the member those keys (B70).

Each member may keep one QEMU snapshot in Core. It begins as the image assigned and installed at birth (B72). When the member changes it, the member replaces the previously stored snapshot with the snapshot the member now wants to save. Michael's words at 12:21 were 「成员改快照是用成员自己现在想保存的快照去替换先前存储的快照」. There is still one stored snapshot. The new one replaces the old one. The member may request that this snapshot be restored. Core decides that request itself and restores the snapshot. No separate human approval is stated.

There is no 10 GB allocation. Michael cancelled that rule at 12:15. See section 3. The sentence "B16 does not imply that all private memory resides in Core" remains in force.

## 3. Withdrawn the same day: the 10 GB allocation

Earlier on 2026-12-10 Michael said each member would also have 10 GB for important data, and that this was not personal memory. At 12:15 he cancelled that rule: 「算了取消10gb这个规则」. The 10 GB allocation is not in force. It is not a baseline principle and it has no B number. The decision register records the cancellation as R06. This package does not decide a replacement quota.

His question the same morning, 「记忆等个人数据难道不是另外存储的吗」, is unchanged by the cancellation. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, Core keeps member memory in `memories/memories.sqlite`, conversations in `conversations/messages.sqlite3`, and member private data in `members/private/<member_id>/private.sqlite`, outside the member's QEMU. That is a fact about the current profile. It is not a rule that all personal memory must live in Core. The sentence "B16 does not imply that all private memory resides in Core" remains in force and is not reworded.

## 4. Questions from D04/H3 section 4

| Question in D04/H3 section 4 | Status after this package |
| --- | --- |
| 1. The in-guest dispatcher is also root. What, if anything, must stay out of the member's reach? | Still open. |
| 2. Do model credentials stay on the Core host, out of the guest? | Answered by B70. They stay in Core. The rule is unchanged. |
| 3. The guest has no network adapter. Does "may install software" include a network path? | Answered by B75. The member's QEMU is given a network adapter. The network uses NAT and shares the host's network. On `main` the launch still uses `-nic none` and does not yet match. |
| 4. If the member breaks the guest, who recovers it? | Answered by B71. The member deals with it. Core does not recover that guest. |
| 5. Privacy of in-habitat evidence (B69) against checks that want a complete guest record. | Still open. [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) remains the source. |

Who restores the one QEMU snapshot is answered by B72: the member requests, and Core decides and restores.

B75 does not decide these consequences of the NAT path. They stay open:

- Whether a firewall applies.
- Whether the guest accepts inbound connections.
- Whether any port is forwarded.
- Whether a bandwidth limit applies.
- What, if anything, the member may not reach while sharing the host's network.

## 5. What this package does not change

| Item | Status |
| --- | --- |
| "B16 does not imply that all private memory resides in Core" | Remains in force, word for word, in the shared baseline. Not reworded and not superseded. |
| Member is root inside its own QEMU | B68. Source remains D04/H3. |
| Gaps in in-habitat evidence need not be investigated | B69. Source remains D08/H8. |
| One outer virtual machine | B16. Unchanged, including the sentence named above. |
| The cancelled 10 GB allocation | Not in force. R06. Not a baseline principle. |
| Runtime code, tests, and VM state | Unchanged by this package. |
| Historical experiment verdicts and source digests | Unchanged. |

## 6. Relationship to earlier D04 packages

H2 remains the source for the single outer virtual machine. H2's own label D04-001 refers to B16. H3's label D04-001 refers to B68. Those two packages keep the labels they were published with. H4 uses D04-002, D04-003, D04-004, D04-006, and D04-007 for the decisions in section 1. D04-005 is the withdrawn 10 GB note in section 3 and is not a second D04-001. H3 remains the current source for the member's root privilege. H4 is the current D04 entry for the environment description and for B70, B71, B72, B74, and B75.

## 7. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H4.md` | This confirmation. Current D04 entry for the environment description and for B70, B71, B72, B74, and B75. Section 3 records the cancelled 10 GB allocation. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H3.md` | Source for B68. Its section 4 questions 2, 3, and 4 are answered here. Questions 1 and 5 stay open. |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H8.md` | Source for B69. Unchanged. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md` | Source for the single outer VM (B16). |
| `01_Shared_Baseline.md` | H28 → H29. Adds B70, B71, B72, B74, and B75. Does not add a 10 GB principle. The B16 memory sentence stays. |
| `02_Decision_Register.md` | H98 → H99. Records B70, B71, B72, B74, and B75, and R06 for the cancelled 10 GB allocation. Counts are B75/P58/Q34/R6. There is no confirmed B73. |
| `03_Integrated_Design.md` | H82 → H83. Section 79 states these rulings. |
| `00_Design_Guide.md` | H98 → H99. Points the current D04 environment entry to H4. |
| `Historical_Archive/D04_H4_Previous_Shared_Documents.zip` | Guide H98, baseline H28, register H98, and integrated design H82, byte for byte, with a digest manifest. Not rewritten by the cancellation. |

H1, H2, and H3 remain in place. This package does not change `main` and does not change a running VM.
