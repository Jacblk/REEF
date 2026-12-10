# REEF Topic Conclusion Package | D04: Each member QEMU is allocated 20 GB for now

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H14, dated 2026-12-10.
- Status: For now, each member QEMU is allocated 20 GB. 「先」 means this allocation is provisional. Which distribution, whether the 20 GB includes the boot image, the memory size, and whether 20 GB is a maximum are not chosen.
- Confirmation: D04-019 adds B88. [D04/H13](D04_Habitat_and_the_Execution_Environment_H13.md) remains the source for B87. [D04/H12](D04_Habitat_and_the_Execution_Environment_H12.md) remains the source for B86. [D04/H11](D04_Habitat_and_the_Execution_Environment_H11.md) remains the source for B85.
- Basis: Michael's decision on 2026-12-10 at 13:13 (Asia/Shanghai). In his words: 「先按每个qemu20g来」. At 13:11, about the current member QEMU disk, he wrote 「这怎么可能够用呢（连linux发行版都装不下）」.
- Design source: `541cecc7948c05e3825e7ddfb5d7ae8fd4ca489a`, shared baseline H38, decision register H108, integrated design H92, D04/H13, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the provisional 20 GB allocation. Do not choose a Linux distribution. Do not decide whether the 20 GB includes the boot image, what the memory size is, or whether 20 GB is a maximum. Do not revive the cancelled 10 GB important-data allocation (R06). Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-019 / B88: each member QEMU is allocated 20 GB for now

For now, each member QEMU is allocated 20 GB. Michael wrote 「先按每个qemu20g来」. 「先」 means this allocation is provisional.

Just before, at 13:11, he wrote 「这怎么可能够用呢（连linux发行版都装不下）」 about the current member QEMU disk. That sentence is why he set a larger allocation. It does not choose which Linux distribution, if any, is installed.

Checked fact about the code this package does not change. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `HabitatManager` defaults to `disk_mb=128` and `memory_mb=512` ([manager.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/habitats/_impl/manager.py)). `disk_mb` is the state disk: `disk_bytes` is `disk_mb * 1048576`. The guest image builder is documented as building a credential-free member initramfs. Only Python's standard library, required shared libraries, BusyBox, and Reef capability code enter that initramfs. The separately provisioned private ext4 disk holds state ([guest.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/core/_impl/guest.py)). The guest dispatcher is packaged into that immutable initramfs ([guest_runtime.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/core/_impl/guest_runtime.py)). The guest boots that initramfs, not a full Linux distribution. The code does not yet match B88 and is not changed.

This ruling does not choose which Linux distribution to install. It does not decide whether the 20 GB includes the boot image. It does not set the memory size. It does not decide whether 20 GB is a maximum.

The cancelled 10 GB allocation stays cancelled. That was a separate important-data allocation, recorded as R06, not a QEMU disk size. There is no confirmed B73. B88 does not revive it.

B68 stays: inside its own QEMU the member is root and may install software and modify system files. B70 stays: model credentials stay in Core and must not enter the guest image, disk, or tool channel. B85 stays. B87 stays.

## 2. Added to the environment description

[D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) section 2 is the environment description for a member's own QEMU. This section adds the provisional disk allocation.

For now, each member QEMU is allocated 20 GB (B88).

## 3. What stays open

| Item | Status |
| --- | --- |
| Which Linux distribution, if any | Still open. The 13:11 sentence does not choose one. |
| Whether the 20 GB includes the boot image | Still open. |
| Memory size | Still open. The code default `memory_mb=512` is not a decision. |
| Whether 20 GB is a maximum | Still open. 「先」 makes the allocation provisional. |
| What Core does when the next host-port range would overlap the host's ephemeral range | Still open, from B87. Refuse, skip, and shrink the ephemeral range are not chosen. |
| Runtime code | Unchanged. The state disk default remains `disk_mb=128`. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H14.md` | This confirmation. Current D04 entry for B88. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H13.md` | Source for B87. |
| `01_Shared_Baseline.md` | H38 → H39. Adds B88. |
| `02_Decision_Register.md` | H108 → H109. Counts are B88/P58/Q34/R6. |
| `03_Integrated_Design.md` | H92 → H93. Section 89 states this ruling. |
| `00_Design_Guide.md` | H108 → H109. |
| `Historical_Archive/D04_H14_Previous_Shared_Documents.zip` | Guide H108, baseline H38, register H108, and integrated design H92, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
