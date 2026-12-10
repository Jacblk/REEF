# REEF Topic Conclusion Package | D04: Member host-port ranges start at 1024

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H12, dated 2026-12-10.
- Status: the owner accepted 1024 as the starting port. Core assigns consecutive ranges of 1024 ports from 1024 upward.
- Confirmation: D04-017 adds B86. [D04/H11](D04_Habitat_and_the_Execution_Environment_H11.md) remains the source for B85. [D04/H10](D04_Habitat_and_the_Execution_Environment_H10.md) remains the source for B84. [D04/H9](D04_Habitat_and_the_Execution_Environment_H9.md) remains the source for B83.
- Basis: Michael's decision on 2026-12-10 at 13:07 (Asia/Shanghai). In his words: 「没事，10个可能都没有」. This replies to the suggestion that each range start at 1024, and to the note that the Linux default ephemeral range is 32768–60999, so later ranges would overlap it. He accepted 1024 as the starting port. Those words are his reason that the overlap is not a concern. They do not set a maximum number of members. He said there may not even be 10. He did not set a maximum of 10.
- Design source: `dbdf596d68ca9aeba01e9e7e14c1ce31142c007a`, shared baseline H36, decision register H106, integrated design H90, D04/H11, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the starting port and the consecutive assignment. Do not record a member cap. Do not confine the ranges to one port band. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-017 / B86: the ranges start at 1024

The starting port of the member host-port ranges is 1024. Core assigns consecutive ranges of 1024 ports from 1024 upward. The first range is 1024 through 2047. Each following range begins at the next port. This uses B83, Core assigns each range, and B84, each range contains 1024 ports.

Michael wrote 「没事，10个可能都没有」. That is his reason that overlap with the Linux ephemeral-port range is not a concern. It is not a cap on the number of members.

Checked fact: taken in order, the first 31 ranges occupy 1024 through 32767. That span does not overlap the Linux default ephemeral range. The kernel documents `ip_local_port_range` defaults of 32768 and 60999 ([ip-sysctl](https://www.kernel.org/doc/html/latest/networking/ip-sysctl.html)). The 32nd range would start at 32768. He did not say the ranges must stop before that. He did not confine them to the registered-port numbers 1024 through 49151. The B84 arithmetic, that those numbers hold 47 such ranges, stays a fact about that band. It is not a ceiling.

B70 and B85 stay. This package does not claim the forwarding is implemented. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, the member QEMU is still launched with `-nic none`. This package does not change the code.

## 2. Added to the environment description

[D04/H9](D04_Habitat_and_the_Execution_Environment_H9.md) section 2 says Core assigns each range. [D04/H10](D04_Habitat_and_the_Execution_Environment_H10.md) section 2 says each range contains 1024 ports. This section adds the start.

Core assigns consecutive ranges of 1024 host ports from 1024 upward (B86).

## 3. What stays open

| Item | Status |
| --- | --- |
| An upper bound on how far the ranges continue | Not stated. 「没事，10个可能都没有」 does not set one, and does not set a maximum of 10 members. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H12.md` | This confirmation. Current D04 entry for B86. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H11.md` | Source for B85. |
| `01_Shared_Baseline.md` | H36 → H37. Adds B86. |
| `02_Decision_Register.md` | H106 → H107. Counts are B86/P58/Q34/R6. |
| `03_Integrated_Design.md` | H90 → H91. Section 87 states this ruling. |
| `00_Design_Guide.md` | H106 → H107. |
| `Historical_Archive/D04_H12_Previous_Shared_Documents.zip` | Guide H106, baseline H36, register H106, and integrated design H90, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
