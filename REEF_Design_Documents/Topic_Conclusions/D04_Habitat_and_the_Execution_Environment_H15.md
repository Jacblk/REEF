# REEF Topic Conclusion Package | D04: Each member QEMU is allocated 1 GB of memory for now

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H15, dated 2026-12-10.
- Status: For now, each member QEMU is allocated 1 GB of memory. 「先」 means this allocation is provisional. The parenthetical names three members for the initial stage only.
- Confirmation: D04-020 adds B89. [D04/H14](D04_Habitat_and_the_Execution_Environment_H14.md) remains the source for B88. [D04/H13](D04_Habitat_and_the_Execution_Environment_H13.md) remains the source for B87.
- Basis: Michael's decision on 2026-12-10 at 13:15 (Asia/Shanghai). In his words: 「内存先给每个成员分1g（初期就三个成员）」.
- Design source: `9f35e1a23fe853f2c6bbc50cca89156b6288e2ed`, shared baseline H39, decision register H109, integrated design H93, D04/H14, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the provisional 1 GB memory allocation. Do not record three as a permanent maximum number of members. Do not decide whether 1 GB is a maximum. Do not change the provisional 20 GB disk (B88). Do not revive the cancelled 10 GB important-data allocation (R06). Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-020 / B89: each member QEMU is allocated 1 GB of memory for now

For now, each member QEMU is allocated 1 GB of memory. Michael wrote 「内存先给每个成员分1g（初期就三个成员）」. 「先」 means this allocation is provisional.

The parenthetical, 「初期就三个成员」, says the initial stage has three members. That is the initial stage only. It is not a permanent maximum number of members. At 13:09 he wrote 「这个限制是要写的，因为保不齐可能会有人部署在大型服务器上」 (B87): a restriction on assigned host-port ranges must be written because someone might deploy REEF on a large server. Three members at the start does not replace that.

Checked fact about the code this package does not change. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `HabitatManager` defaults to `memory_mb=512` ([manager.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/habitats/_impl/manager.py)). The code does not yet match B89 and is not changed.

This ruling does not decide whether 1 GB is a maximum. It does not change the provisional 20 GB disk allocation (B88). It does not choose a Linux distribution, whether that 20 GB includes the boot image, or whether 20 GB is a maximum.

The cancelled 10 GB allocation stays cancelled. That was a separate important-data allocation, recorded as R06. There is no confirmed B73. B89 does not revive it.

B68, B70, B85, and B87 stay.

## 2. Added to the environment description

[D04/H14](D04_Habitat_and_the_Execution_Environment_H14.md) section 2 adds the provisional 20 GB disk. This section adds the provisional memory allocation.

For now, each member QEMU is allocated 1 GB of memory (B89).

## 3. What stays open

| Item | Status |
| --- | --- |
| Whether 1 GB is a maximum | Still open. 「先」 makes the allocation provisional. |
| Three members | Initial stage only. Not a permanent maximum number of members. |
| Which Linux distribution, if any | Still open, from B88. |
| Whether the 20 GB includes the boot image | Still open, from B88. |
| Whether 20 GB is a maximum | Still open, from B88. |
| What Core does when the next host-port range would overlap the host's ephemeral range | Still open, from B87. Refuse, skip, and shrink the ephemeral range are not chosen. |
| Runtime code | Unchanged. The memory default remains `memory_mb=512`. The state disk default remains `disk_mb=128`. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H15.md` | This confirmation. Current D04 entry for B89. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H14.md` | Source for B88. |
| `01_Shared_Baseline.md` | H39 → H40. Adds B89. |
| `02_Decision_Register.md` | H109 → H110. Counts are B89/P58/Q34/R6. |
| `03_Integrated_Design.md` | H93 → H94. Section 90 states this ruling. |
| `00_Design_Guide.md` | H109 → H110. |
| `Historical_Archive/D04_H15_Previous_Shared_Documents.zip` | Guide H109, baseline H39, register H109, and integrated design H93, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
