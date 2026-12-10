# REEF Topic Conclusion Package | D04: Each member is allocated 1024 host ports

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H10, dated 2026-12-10.
- Status: the owner set the size of each member's host-port range at 1024 ports. The starting port is not chosen.
- Confirmation: D04-015 adds B84. [D04/H9](D04_Habitat_and_the_Execution_Environment_H9.md) remains the source for B83. [D04/H8](D04_Habitat_and_the_Execution_Environment_H8.md) remains the source for B82. [D04/H7](D04_Habitat_and_the_Execution_Environment_H7.md) remains the source for B81.
- Basis: Michael's decision on 2026-12-10 at 12:51 (Asia/Shanghai). In his words: 「每个成员分1024个端口（成员数应该达不到47）」. The parenthetical is his reason: the number of members should not reach 47.
- Design source: `01598d6f38d54719b8d49d6097ac69702a2875d9`, shared baseline H34, decision register H104, integrated design H88, D04/H9, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the size of each range. Do not record 1024 as a starting port. Do not record which band the ports come from. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-015 / B84: 1024 host ports for each member

Each member is allocated 1024 host ports. Michael wrote 「每个成员分1024个端口（成员数应该达不到47）」. The words in parentheses are his reason. They are not a separate quota.

This sets how many ports are in each member's range (B81), which Core assigns (B83), and which QEMU user-mode NAT port forwarding carries (B82). It does not set the starting port. It does not choose which band those ports come from.

Checked arithmetic, which is not a choice of band: the registered-port numbers from 1024 through 49151 inclusive are 48128 ports, and 48128 / 1024 = 47 exactly. If the ranges were taken only from that band, at most 47 members would fit. He did not say the ranges come from that band. He did not say that 1024 is the first port.

B76, B77, and B70 stay. This package does not claim the forwarding is implemented. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, the member QEMU is still launched with `-nic none`. This package does not change the code.

## 2. Added to the environment description

[D04/H9](D04_Habitat_and_the_Execution_Environment_H9.md) section 2 says Core assigns each range. This section adds the size.

Each member's range contains 1024 host ports (B84).

## 3. What stays open

| Item | Status |
| --- | --- |
| The starting port of each range | Still open. 1024 here is the count, not the first port. |
| Which band the ports come from | Not chosen. The 1024–49151 arithmetic is a checked fact about that band, not a selection of it. |
| What, if anything, the member may not reach on the shared network | Still open. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H10.md` | This confirmation. Current D04 entry for B84. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H9.md` | Source for B83. |
| `01_Shared_Baseline.md` | H34 → H35. Adds B84. |
| `02_Decision_Register.md` | H104 → H105. Counts are B84/P58/Q34/R6. |
| `03_Integrated_Design.md` | H88 → H89. Section 85 states this ruling. |
| `00_Design_Guide.md` | H104 → H105. |
| `Historical_Archive/D04_H10_Previous_Shared_Documents.zip` | Guide H104, baseline H34, register H104, and integrated design H88, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
