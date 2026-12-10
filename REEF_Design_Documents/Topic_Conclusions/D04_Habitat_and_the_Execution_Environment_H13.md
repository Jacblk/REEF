# REEF Topic Conclusion Package | D04: Assigned ranges must not overlap the host's ephemeral ports

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H13, dated 2026-12-10.
- Status: Core must not assign a member a host-port range that overlaps the host's ephemeral port range. What Core does when the next range would overlap is not chosen.
- Confirmation: D04-018 adds B87. [D04/H12](D04_Habitat_and_the_Execution_Environment_H12.md) remains the source for B86. [D04/H11](D04_Habitat_and_the_Execution_Environment_H11.md) remains the source for B85.
- Basis: Michael's decision on 2026-12-10 at 13:09 (Asia/Shanghai). In his words: 「这个限制是要写的，因为保不齐可能会有人部署在大型服务器上」. 「这个限制」 is the rule that a member's host-port range must not fall inside the host's ephemeral port range. His reason is that someone might deploy REEF on a large server.
- Design source: `135e6dfd2ab285de841a620c5ef7ab9faea3d4a3`, shared baseline H37, decision register H107, integrated design H91, D04/H12, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the allocation restriction. Do not set a numeric member cap. Do not choose refuse, skip, or shrink. Do not change B85. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-018 / B87: no assigned range inside the host's ephemeral ports

Core must not assign a member a host-port range that overlaps the host's ephemeral port range. Michael wrote 「这个限制是要写的，因为保不齐可能会有人部署在大型服务器上」. The reason is that someone might deploy REEF on a large server.

This is a rule about which ranges Core may assign. It does not restrict what the member may reach on the shared network. B85 stays. It does not place keys in the guest. B70 stays.

It does not set a numeric cap on the number of members. 「没事，10个可能都没有」 at 13:07 remains what it was: not a maximum of 10 members.

Checked fact, which is not a fixed ceiling for every host: the Linux default ephemeral range is 32768 through 60999. The kernel documents `ip_local_port_range` defaults of 32768 and 60999 ([ip-sysctl](https://www.kernel.org/doc/html/latest/networking/ip-sysctl.html)). With 1024-port blocks starting at 1024, the first 31 ranges occupy 1024 through 32767. The 32nd range would start at 32768. On a host that still uses that default, the 32nd range overlaps the ephemeral range, so B87 forbids assigning it. A host whose ephemeral range is different follows that host's range.

What Core does when the next range would overlap stays open. The open choices are to refuse the assignment, to skip to a later range, or to shrink the ephemeral range. This package does not choose among them.

B81, B82, B83, B84, and B86 stay. This package does not claim the forwarding is implemented. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, the member QEMU is still launched with `-nic none`. This package does not change the code.

## 2. Added to the environment description

[D04/H12](D04_Habitat_and_the_Execution_Environment_H12.md) section 2 says Core assigns consecutive ranges of 1024 host ports from 1024 upward. This section adds the limit on those ranges.

Core must not assign a range that overlaps the host's ephemeral port range (B87).

## 3. What stays open

| Item | Status |
| --- | --- |
| What Core does when the next range would overlap the host's ephemeral range | Still open. Refuse, skip, and shrink the ephemeral range are not chosen. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H13.md` | This confirmation. Current D04 entry for B87. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H12.md` | Source for B86. |
| `01_Shared_Baseline.md` | H37 → H38. Adds B87. |
| `02_Decision_Register.md` | H107 → H108. Counts are B87/P58/Q34/R6. |
| `03_Integrated_Design.md` | H91 → H92. Section 88 states this ruling. |
| `00_Design_Guide.md` | H107 → H108. |
| `Historical_Archive/D04_H13_Previous_Shared_Documents.zip` | Guide H107, baseline H37, register H107, and integrated design H91, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
