# REEF Topic Conclusion Package | D04: Debian 13 (trixie) is installed inside the member QEMU

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H16, dated 2026-12-10.
- Status: The member QEMU has Debian 13 (trixie) installed inside it. Desktop or minimal, architecture, package set, and how this replaces the current initramfs are not chosen.
- Confirmation: D04-021 adds B90. [D04/H15](D04_Habitat_and_the_Execution_Environment_H15.md) remains the source for B89. [D04/H14](D04_Habitat_and_the_Execution_Environment_H14.md) remains the source for B88.
- Basis: Michael's decision on 2026-12-10 at 13:21 (Asia/Shanghai). In his words: 「里面装debian13trixie」. 「里面」 is the member QEMU.
- Design source: `6bc557af794725a266090a60706f5dda9aa65860`, shared baseline H40, decision register H110, integrated design H94, D04/H15, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record Debian 13 (trixie) inside the member QEMU. Do not choose desktop or minimal, architecture, or a package set. Do not decide how this replaces the current immutable initramfs. Do not change the provisional 20 GB disk (B88) or the provisional 1 GB memory (B89). Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-021 / B90: Debian 13 (trixie) inside the member QEMU

The member QEMU has Debian 13 (trixie) installed inside it. Michael wrote 「里面装debian13trixie」. 「里面」 is the member QEMU.

This names the system installed inside that QEMU. It does not choose a desktop install or a minimal install. It does not choose an architecture. It does not choose a package set. It does not decide how Debian replaces the current immutable initramfs.

Checked fact about the code this package does not change. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, the guest image builder builds a credential-free member initramfs. Only Python's standard library, required shared libraries, BusyBox, and Reef capability code enter that initramfs. The separately provisioned private ext4 disk holds state ([guest.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/core/_impl/guest.py)). The guest dispatcher is packaged into that immutable initramfs ([guest_runtime.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/core/_impl/guest_runtime.py)). `HabitatManager` defaults to `disk_mb=128` for that state disk ([manager.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/habitats/_impl/manager.py)). The guest boots that initramfs, not Debian. The code does not yet match B90 and is not changed.

B88 stays: for now, each member QEMU is allocated 20 GB. Whether that 20 GB includes the boot image, and whether 20 GB is a maximum, stay open. B89 stays: for now, each member QEMU is allocated 1 GB of memory. Whether 1 GB is a maximum stays open. 「初期就三个成员」 remains the initial stage only, not a permanent maximum number of members. B70 stays: model credentials stay in Core and must not enter the guest image, disk, or tool channel. B68, B85, and B87 stay.

The cancelled 10 GB important-data allocation stays cancelled (R06). There is no confirmed B73. B90 does not revive it.

## 2. Added to the environment description

[D04/H14](D04_Habitat_and_the_Execution_Environment_H14.md) section 2 adds the provisional 20 GB disk. [D04/H15](D04_Habitat_and_the_Execution_Environment_H15.md) section 2 adds the provisional 1 GB of memory. This section names the system installed in that QEMU.

Debian 13 (trixie) is installed inside the member QEMU (B90).

## 3. What stays open

| Item | Status |
| --- | --- |
| Desktop or minimal | Still open. |
| Architecture | Still open. |
| Package set | Still open. |
| How Debian replaces the current immutable initramfs | Still open. |
| Whether the 20 GB includes the boot image | Still open, from B88. |
| Whether 20 GB is a maximum | Still open, from B88. |
| Whether 1 GB is a maximum | Still open, from B89. |
| What Core does when the next host-port range would overlap the host's ephemeral range | Still open, from B87. Refuse, skip, and shrink the ephemeral range are not chosen. |
| Runtime code | Unchanged. The guest still boots a credential-free immutable initramfs. The state disk default remains `disk_mb=128`. The memory default remains `memory_mb=512`. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H16.md` | This confirmation. Current D04 entry for B90. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H15.md` | Source for B89. |
| `01_Shared_Baseline.md` | H40 → H41. Adds B90. |
| `02_Decision_Register.md` | H110 → H111. Counts are B90/P58/Q34/R6. |
| `03_Integrated_Design.md` | H94 → H95. Section 91 states this ruling. |
| `00_Design_Guide.md` | H110 → H111. |
| `Historical_Archive/D04_H16_Previous_Shared_Documents.zip` | Guide H110, baseline H40, register H110, and integrated design H94, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
