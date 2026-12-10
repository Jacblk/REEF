# REEF Topic Conclusion Package | D04: The first experiment's 1 GB is memory

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H19, dated 2026-12-10.
- Status: The 13:33 sentence 「第一次实验是每个qemu1gb（后面可能会改）」 refers to memory. For the first experiment, each member QEMU has 1 GB of memory, and this may change later.
- Confirmation: D04-027 adds B96. [D04/H18](D04_Habitat_and_the_Execution_Environment_H18.md) remains the source for B92, B93, B94, and B95. [D04/H15](D04_Habitat_and_the_Execution_Environment_H15.md) remains the source for B89. [D04/H14](D04_Habitat_and_the_Execution_Environment_H14.md) remains the source for B88.
- Basis: Michael's clarification on 2026-12-10 at 13:36 (Asia/Shanghai). In his words: 「在说内存条」. It answers his 13:33 sentence 「第一次实验是每个qemu1gb（后面可能会改）」.
- Design source: `a71ed512d6cb2bf8ac7d0235fe65b7b224764aec`, shared baseline H43, decision register H113, integrated design H97, D04/H18, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record that the first experiment's 1 GB is memory. Do not supersede B89. Do not change B88. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-027 / B96: The first experiment's 1 GB is memory

「在说内存条」 means he was talking about memory. The 13:33 sentence 「第一次实验是每个qemu1gb（后面可能会改）」 refers to memory. For the first experiment, each member QEMU has 1 GB of memory, and this may change later.

This agrees with B89: for now, each member QEMU is allocated 1 GB of memory. B96 does not supersede B89. 「后面可能会改」 and B89's 「先」 both leave room for a later change. Whether 1 GB of memory is a maximum stays open.

B88 stays: for now, each member QEMU is allocated 20 GB, and that 20 GB is the disk space visible inside the member QEMU (B93). B96 does not change B88. The 1 GB is not disk.

Checked fact about the code this package does not change. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `HabitatManager` defaults to `memory_mb=512` ([manager.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/habitats/_impl/manager.py)). The code does not yet match and is not changed.

B70 stays. B92, B93, and B95 stay. R06 stays cancelled. There is no confirmed B73.

## 2. What this adds

The first experiment's 1 GB is memory (B96). It agrees with the provisional 1 GB of memory in B89. The guest-visible 20 GB disk in B88 stays.

## 3. What stays open

| Item | Status |
| --- | --- |
| What Core does when the next host-port range would overlap the host's ephemeral range | Deferred by B92, not answered. |
| Whether the 20 GB includes the boot image | Still open. B93 says the 20 GB is guest-visible disk space. |
| Whether 20 GB is a maximum | Still open, from B88. |
| Whether 1 GB of memory is a maximum | Still open, from B89. |
| Package set beyond minimal | Still open. |
| Runtime code | Unchanged. The memory default remains `memory_mb=512`. The state disk default remains `disk_mb=128`. The guest still boots the credential-free immutable initramfs. The QEMU binary default remains `qemu-system-x86_64`. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H19.md` | This confirmation. Current D04 entry for B96. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H18.md` | Source for B92, B93, B94, and B95. |
| `01_Shared_Baseline.md` | H43 → H44. Adds B96. |
| `02_Decision_Register.md` | H113 → H114. Counts are B96/P58/Q34/R6. |
| `03_Integrated_Design.md` | H97 → H98. Section 94 states this ruling. |
| `00_Design_Guide.md` | H113 → H114. |
| `Historical_Archive/D04_H19_Previous_Shared_Documents.zip` | Guide H113, baseline H43, register H113, and integrated design H97, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
