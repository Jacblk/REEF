# REEF Topic Conclusion Package | D04: The Debian 13 minimal installation replaces the initramfs guest scheme

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H17, dated 2026-12-10.
- Status: For now, the Debian 13 (trixie) inside the member QEMU is the minimal installation. That minimal installation replaces the original guest scheme as a design requirement. Architecture and the package set beyond minimal are not chosen.
- Confirmation: D04-022 adds B91. [D04/H16](D04_Habitat_and_the_Execution_Environment_H16.md) remains the source for B90.
- Basis: Michael's decision on 2026-12-10 at 13:26 (Asia/Shanghai). In his words: 「先装最小版（成员是root可以自己改的），直接覆盖原方案」.
- Design source: `229535c27b00b18f7cdf28c293bd068d26367f88`, shared baseline H41, decision register H111, integrated design H95, D04/H16, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the minimal installation for now, and record that it replaces the initramfs guest scheme as a design requirement. Do not choose an architecture. Do not choose a package set beyond minimal. Do not decide whether the 20 GB includes the boot image. Do not move model credentials. Do not delete historical text. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-022 / B91: Minimal Debian 13, replacing the initramfs guest scheme

For now, the Debian 13 (trixie) installed inside the member QEMU is the minimal installation. Michael wrote 「先装最小版（成员是root可以自己改的），直接覆盖原方案」. 「先」 means this choice is provisional.

The parenthetical 「成员是root可以自己改的」 is his reason. The member is root and can change the installation themselves. That matches B68: a member is root inside its own QEMU and may install software and modify system files there.

「直接覆盖原方案」 is read as a replacement of the original guest scheme. That scheme is the credential-free immutable initramfs the member guest boots on `main`: BusyBox, Python's standard library and the required shared libraries, and the Reef dispatcher. The Debian 13 minimal installation replaces that scheme as a design requirement. Earlier sections that describe the initramfs stay as historical text. The code is not changed.

This reading of 「原方案」 is the guest image scheme. It is not read as cancelling the network rulings (B75–B87), the provisional 20 GB disk (B88), the provisional 1 GB of memory (B89), the credential boundary (B70), or the cancelled 10 GB important-data allocation (R06).

Checked fact about the code this package does not change. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, the guest image builder builds a credential-free member initramfs. Only Python's standard library, required shared libraries, BusyBox, and Reef capability code enter that initramfs ([guest.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/core/_impl/guest.py)). The dispatcher is packaged into that immutable initramfs ([guest_runtime.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/core/_impl/guest_runtime.py)). `HabitatManager` defaults to `disk_mb=128` for the state disk and `memory_mb=512` for memory ([manager.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/habitats/_impl/manager.py)). The code still boots that initramfs. It does not yet match B91 and is not changed.

Architecture stays open. The package set beyond the minimal installation stays open. Whether the 20 GB includes the boot image stays open. Whether 20 GB is a maximum, and whether 1 GB is a maximum, stay open. B70 stays: model credentials stay in Core and must not enter the guest image, disk, or tool channel. B88 and B89 stay. R06 stays cancelled. There is no confirmed B73.

## 2. Added to the environment description

[D04/H16](D04_Habitat_and_the_Execution_Environment_H16.md) names Debian 13 (trixie) as the system inside the member QEMU and leaves desktop or minimal open. This section chooses the minimal installation for now and replaces the initramfs guest scheme as a design requirement.

For now, that Debian 13 (trixie) is the minimal installation (B91). The member is root and can change it (B68). The credential-free immutable initramfs is no longer the guest scheme in the design. The code still builds it.

## 3. What stays open

| Item | Status |
| --- | --- |
| Architecture | Still open. |
| Package set beyond minimal | Still open. |
| Whether the 20 GB includes the boot image | Still open, from B88. |
| Whether 20 GB is a maximum | Still open, from B88. |
| Whether 1 GB is a maximum | Still open, from B89. |
| What Core does when the next host-port range would overlap the host's ephemeral range | Still open, from B87. Refuse, skip, and shrink the ephemeral range are not chosen. |
| Runtime code | Unchanged. The guest still boots the credential-free immutable initramfs. The state disk default remains `disk_mb=128`. The memory default remains `memory_mb=512`. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H17.md` | This confirmation. Current D04 entry for B91. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H16.md` | Source for B90. |
| `01_Shared_Baseline.md` | H41 → H42. Adds B91. |
| `02_Decision_Register.md` | H111 → H112. Counts are B91/P58/Q34/R6. |
| `03_Integrated_Design.md` | H95 → H96. Section 92 states this ruling. |
| `00_Design_Guide.md` | H111 → H112. |
| `Historical_Archive/D04_H17_Previous_Shared_Documents.zip` | Guide H111, baseline H41, register H111, and integrated design H95, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
