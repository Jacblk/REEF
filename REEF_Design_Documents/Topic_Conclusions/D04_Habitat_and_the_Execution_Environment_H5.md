# REEF Topic Conclusion Package | D04: No firewall, inbound traffic if it can be done, and nothing inside the QEMU kept from the member

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H5, dated 2026-12-10.
- Status: the owner decided the member QEMU network has no firewall, that the member QEMU may directly accept external traffic provided it can be done, and that inside its own QEMU the member may touch anything. B70 stays: model credentials remain in Core, outside that guest.
- Confirmation: D04-008 adds B76. D04-009 adds B77. D04-010 adds B78. [D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) remains the source for B70, B71, B72, B74, and B75. [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) remains the source for B68. [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) remains the source for B69.
- Basis: Michael's decision on 2026-12-10 at 12:32 (Asia/Shanghai). In his words: 「不要防火墙，允许直接接受外部流量（前提是能做到），qemu里成员可以碰任何东西」.
- Design source: `29aa6644161dddadfc7c3bd5e5efd27725240b84`, shared baseline H29, decision register H99, integrated design H83, D04/H4, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record these three rulings. Do not change runtime code, tests, or a live VM. Do not state a port-forwarding mechanism or a bandwidth limit.

## 1. Confirmed decisions and their limits

### D04-008 / B76: No firewall on the member QEMU network

There is no firewall on the member QEMU network. Michael said 「不要防火墙」. This closes the firewall question left open by B75. It does not add another filter under another name.

### D04-009 / B77: The member QEMU may directly accept external traffic, if that can be done

The member QEMU is allowed to directly accept external traffic. External traffic here is inbound traffic. Michael's condition stays in his words: 「前提是能做到」. The allowance holds provided it can be done.

This package does not claim that inbound traffic is implemented. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `LinuxQemuDriver.command` in `reef/habitats/_impl/qemu.py` still launches the member QEMU with `-nic none`. That code does not yet match B75 or B77. This package does not change the code.

He allowed inbound traffic if it can be done. He did not specify a port-forwarding mechanism. Whether a specific port-forwarding mechanism is used stays open. A bandwidth limit stays open.

### D04-010 / B78: Inside its own QEMU, the member may touch anything

Inside its own QEMU, the member may touch anything. Nothing inside that QEMU is required to stay out of the member's reach. Michael said 「qemu里成员可以碰任何东西」.

This answers question 1 in [D04/H3](D04_Habitat_and_the_Execution_Environment_H3.md) section 4. The in-guest dispatcher is also root. The member may touch that dispatcher, its journal, and the control channel inside the guest. No object inside the QEMU is held back from the member.

Model credentials stay in Core (B70). Core is outside the member's QEMU. B78 is about what is inside the QEMU. It does not move those keys into the guest image, the guest disk, or the tool channel. B70 is unchanged.

## 2. Added to the environment description

[D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) section 2 remains the environment description for B70, B71, B72, B74, and B75. This section adds the 12:32 rulings to that description.

The member QEMU network has no firewall (B76).

The member QEMU is allowed to directly accept external traffic, provided it can be done (B77). That allowance is not a claim that the current launch does it. The launch on `main` still uses `-nic none`. No port-forwarding mechanism is stated.

Inside its own QEMU the member may touch anything (B78). Nothing inside that QEMU must stay out of the member's reach. Model credentials stay in Core, outside the guest (B70).

## 3. Questions from D04/H3 section 4, and what B75 left open

| Question | Status after this package |
| --- | --- |
| 1. The in-guest dispatcher is also root. What, if anything, must stay out of the member's reach? | Answered by B78. Nothing inside that QEMU is required to stay out of the member's reach. B70 still keeps model credentials in Core, outside the guest. |
| 2. Do model credentials stay on the Core host, out of the guest? | Already answered by B70. Unchanged. |
| 3. Does "may install software" include a network path? | Already answered by B75. Unchanged. The code on `main` still uses `-nic none`. |
| 4. If the member breaks the guest, who recovers it? | Already answered by B71. Unchanged. |
| 5. Privacy of in-habitat evidence (B69) against checks that want a complete guest record. | Still open. [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) remains the source. |

B75 left these network consequences unstated. This package decides two of them and leaves the others open:

| Consequence | Status |
| --- | --- |
| Whether a firewall applies | Answered by B76. There is no firewall. |
| Whether the guest accepts inbound connections | Answered by B77, with the condition that it can be done. Not claimed as implemented. |
| Whether a specific port-forwarding mechanism is used | Still open. B77 allows inbound traffic if it can be done, and does not name a mechanism. |
| Whether a bandwidth limit applies | Still open. |
| What, if anything, the member may not reach while sharing the host's network | Still open. B78 is about objects inside the QEMU, not about destinations on the shared network. |

## 4. What this package does not change

| Item | Status |
| --- | --- |
| Model credentials stay in Core | B70. Unchanged. Outside the guest. Not moved by B78. |
| "B16 does not imply that all private memory resides in Core" | Remains in force, word for word. |
| Member is root inside its own QEMU | B68. Source remains D04/H3. B78 states the reach consequence inside that guest. |
| One QEMU snapshot, its replacement, and restore | B72. Unchanged. |
| The cancelled 10 GB allocation | Not in force. R06. There is no confirmed B73. |
| Runtime code, tests, and VM state | Unchanged. The launch on `main` still uses `-nic none`. |
| Historical experiment verdicts and source digests | Unchanged. |

## 5. Relationship to earlier D04 packages

H4 remains the source for the environment description of credentials, a guest the member breaks, the one snapshot, loss from a QEMU crash, and the NAT adapter (B70, B71, B72, B74, B75). H3 remains the source for the member being root (B68). H2 remains the source for the single outer virtual machine. H5 is the current D04 entry for B76, B77, and B78.

## 6. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H5.md` | This confirmation. Current D04 entry for B76, B77, and B78. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H4.md` | Source for B70, B71, B72, B74, and B75. Section 2 remains that environment description. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H3.md` | Source for B68. Section 4 question 1 is answered here by B78. Questions 2, 3, and 4 were already answered by H4. Question 5 stays open. |
| `01_Shared_Baseline.md` | H29 → H30. Adds B76, B77, and B78. The B16 memory sentence stays. There is no confirmed B73. |
| `02_Decision_Register.md` | H99 → H100. Records B76, B77, and B78. Counts are B78/P58/Q34/R6. |
| `03_Integrated_Design.md` | H83 → H84. Section 80 states these rulings. |
| `00_Design_Guide.md` | H99 → H100. Points the current D04 entry for these rulings to H5. |
| `Historical_Archive/D04_H5_Previous_Shared_Documents.zip` | Guide H99, baseline H29, register H99, and integrated design H83, byte for byte, with a digest manifest. |

H1 through H4 remain in place. This package does not change `main` and does not change a running VM.
