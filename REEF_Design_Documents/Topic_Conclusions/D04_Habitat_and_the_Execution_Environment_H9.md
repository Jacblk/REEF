# REEF Topic Conclusion Package | D04: Core assigns each member's host-port range

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H9, dated 2026-12-10.
- Status: the owner decided that Core assigns each member's fixed range of host ports. He asked whether the number of ports has a default. He did not set one.
- Confirmation: D04-014 adds B83. [D04/H8](D04_Habitat_and_the_Execution_Environment_H8.md) remains the source for B82. [D04/H7](D04_Habitat_and_the_Execution_Environment_H7.md) remains the source for B81.
- Basis: Michael's decision on 2026-12-10 at 12:45 (Asia/Shanghai). In his words: 「由core来分」. In the same sentence he asked 「但是说，端口数量难道没有默认值吗」. The question does not set a number.
- Design source: `8373f363d02036480959d6b03810bd05f0898a0a`, shared baseline H33, decision register H103, integrated design H87, D04/H8, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record who assigns the range. Do not record a default number of ports. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-014 / B83: Core assigns the host-port range

Core assigns each member's fixed range of host ports. Michael wrote 「由core来分」.

The number of ports in each member's range is not decided. He asked whether a default exists. He did not set one. This package does not turn the absence of a number into a default.

Checked facts, which are not a default:

- The design documents do not define a default port count for a member.
- On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `reef/habitats/_impl/qemu.py` launches the member QEMU with `-nic none`. That tree contains no `hostfwd`.
- QEMU's user-mode network backend redirects incoming connections when a `hostfwd` option is given. The current invocation documentation describes that option and does not set a default count of forwarded ports: [QEMU invocation](https://www.qemu.org/docs/master/system/invocation.html).

B81 stays: each member has its own fixed range, so members do not compete for the same host port. B82 stays: that inbound traffic is forwarded by QEMU's own user-mode NAT port forwarding. B76 and B77 stay. B70 stays: model credentials remain in Core, outside the guest. This package does not claim the forwarding is implemented, and it does not change the code.

## 2. Added to the environment description

[D04/H7](D04_Habitat_and_the_Execution_Environment_H7.md) section 2 adds the fixed range (B81). [D04/H8](D04_Habitat_and_the_Execution_Environment_H8.md) section 2 adds the forwarding mechanism (B82). This section adds who assigns the range (B83).

Core assigns each member's fixed range of host ports (B83).

## 3. What stays open

| Item | Status |
| --- | --- |
| The number of ports in each member's range | Not decided. No default is recorded. |
| A specific port number | Not stated. |
| What, if anything, the member may not reach on the shared network | Still open. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H9.md` | This confirmation. Current D04 entry for B83. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H8.md` | Source for B82. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H7.md` | Source for B81. |
| `01_Shared_Baseline.md` | H33 → H34. Adds B83. |
| `02_Decision_Register.md` | H103 → H104. Counts are B83/P58/Q34/R6. |
| `03_Integrated_Design.md` | H87 → H88. Section 84 states this ruling. |
| `00_Design_Guide.md` | H103 → H104. |
| `Historical_Archive/D04_H9_Previous_Shared_Documents.zip` | Guide H103, baseline H33, register H103, and integrated design H87, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
