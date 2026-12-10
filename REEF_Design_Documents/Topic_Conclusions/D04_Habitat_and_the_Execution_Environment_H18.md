# REEF Topic Conclusion Package | D04: Guest-visible 20 GB, a deferred port question, an unstated 1 GB, and amd64

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H18, dated 2026-12-10.
- Status: The overlap response for host-port ranges is deferred and not answered. The 20 GB in B88 is the disk space visible inside the member QEMU. The first experiment's 1 GB is recorded without assigning it to disk or memory. The minimal Debian installation's architecture is read as amd64 (x86-64).
- Confirmation: D04-023 adds B92. D04-024 adds B93. D04-025 adds B94. D04-026 adds B95. [D04/H17](D04_Habitat_and_the_Execution_Environment_H17.md) remains the source for B91. [D04/H14](D04_Habitat_and_the_Execution_Environment_H14.md) remains the source for B88. [D04/H15](D04_Habitat_and_the_Execution_Environment_H15.md) remains the source for B89. [D04/H13](D04_Habitat_and_the_Execution_Environment_H13.md) remains the source for B87.
- Basis: Michael's decision on 2026-12-10 at 13:33 (Asia/Shanghai). In his words: 「先不管端口，20g是qemu里能看到的磁盘空间，第一次实验是每个qemu1gb（后面可能会改），用amd」.
- Design source: `0a3ef0c275e08e4afeca434b8a581423878c0c1e`, shared baseline H42, decision register H112, integrated design H96, D04/H17, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record these four readings. Do not decide the port-overlap response. Do not assign the first experiment's 1 GB to disk or memory. Do not supersede B88 or B89. Do not choose a package set beyond minimal. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decisions and their limits

### D04-023 / B92: The port-overlap response is deferred

「先不管端口」 defers the open question of what Core does when the next host-port range would overlap the host's ephemeral port range. He set that question aside. He did not answer it. Refuse, skip, and shrink the ephemeral range remain unchosen.

B87 stays: Core must not assign a member a host-port range that overlaps the host's ephemeral port range. B92 does not cancel B87. It does not choose a response for the case where the next range would overlap.

### D04-024 / B93: The 20 GB is disk space visible inside the QEMU

「20g是qemu里能看到的磁盘空间」 clarifies B88. The 20 GB is the disk space visible inside the member QEMU. It is not host-side overhead.

This does not supersede B88. B88 remains: for now, each member QEMU is allocated 20 GB, and 「先」 still means that allocation is provisional. Whether 20 GB is a maximum stays open. Whether that visible disk includes the boot image stays open. This sentence does not say the boot image is inside the 20 GB, and it does not say a separate boot image sits outside it.

### D04-025 / B94: The first experiment's 1 GB, resource unstated

「第一次实验是每个qemu1gb（后面可能会改）」 is recorded as he wrote it. For the first experiment, each QEMU is 1 GB, and this may change later.

He did not say whether this 1 GB is disk or memory. This package does not assign it to either. It does not supersede B88. It does not supersede B89. B88 remains the provisional 20 GB of guest-visible disk. B89 remains the provisional 1 GB of memory, and 「初期就三个成员」 remains the initial stage only. B94 is an additional sentence whose resource is unstated. 「后面可能会改」 means the first experiment's 1 GB may change later. It does not change B88 or B89.

### D04-026 / B95: amd64

「用amd」 is read, in the context of the open architecture of the minimal Debian 13 installation, as the amd64 (x86-64) architecture. The quote is kept. This reading names the architecture of that installation. It does not choose a package set beyond minimal.

Checked fact, which is not a change to the code. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `HabitatManager` defaults to `qemu_binary="qemu-system-x86_64"` ([manager.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/habitats/_impl/manager.py)), and `LinuxQemuDriver` uses the same default ([qemu.py](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/reef/habitats/_impl/qemu.py)). The code is unchanged.

B70 stays: model credentials stay in Core. B91 stays: for now the installation is minimal Debian 13 (trixie), and that installation replaces the initramfs guest scheme as a design requirement. The code still boots the credential-free immutable initramfs. R06 stays cancelled. There is no confirmed B73.

## 2. What this adds

The overlap response stays unanswered and is now deferred (B92). The 20 GB of B88 is guest-visible disk space (B93). The first experiment states 1 GB per QEMU without naming the resource (B94). The minimal Debian installation's architecture is amd64 (B95).

## 3. What stays open

| Item | Status |
| --- | --- |
| What Core does when the next host-port range would overlap the host's ephemeral range | Deferred by B92, not answered. Refuse, skip, and shrink the ephemeral range are not chosen. B87 stays. |
| Whether the 20 GB includes the boot image | Still open. B93 says the 20 GB is guest-visible disk space, not host-side overhead. |
| Whether 20 GB is a maximum | Still open, from B88. |
| Whether 1 GB of memory is a maximum | Still open, from B89. |
| Which resource the first experiment's 1 GB names | Unstated. Not assigned to disk or memory. B94 does not supersede B88 or B89. |
| Package set beyond minimal | Still open. |
| Runtime code | Unchanged. The guest still boots the credential-free immutable initramfs. The state disk default remains `disk_mb=128`. The memory default remains `memory_mb=512`. The QEMU binary default remains `qemu-system-x86_64`. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H18.md` | This confirmation. Current D04 entry for B92, B93, B94, and B95. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H17.md` | Source for B91. |
| `01_Shared_Baseline.md` | H42 → H43. Adds B92, B93, B94, and B95. |
| `02_Decision_Register.md` | H112 → H113. Counts are B95/P58/Q34/R6. |
| `03_Integrated_Design.md` | H96 → H97. Section 93 states these rulings. |
| `00_Design_Guide.md` | H112 → H113. |
| `Historical_Archive/D04_H18_Previous_Shared_Documents.zip` | Guide H112, baseline H42, register H112, and integrated design H96, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
