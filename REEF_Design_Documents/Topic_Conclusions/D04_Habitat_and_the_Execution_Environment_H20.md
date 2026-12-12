# REEF | D04/H20 | The member QEMU for the first experiment

**2026-12-12 · Design summary and implementation check.** Each member gets a
QEMU virtual machine with an installed Debian system and root access. The
member can change that system and takes responsibility for breaking it.
Core manages the boundary outside the guest.

[Design PR #55](https://github.com/Jacblk/REEF/pull/55) recorded these decisions
at `be3cabac31ad55b55f4c21e694d74d1cf8df4315`. This handoff brings the
decisions together. It adds no rule, changes no runtime and reports no VM run.

## 1. What the member controls

| Area | Confirmed design for the first experiment | Source |
| --- | --- | --- |
| Placement | Core and the member environments share one outer VM. Each member controls its own inner QEMU guest. Root access ends at that guest's boundary. | [D04/H2](D04_Habitat_and_the_Execution_Environment_H2.md) (B16), [H3](D04_Habitat_and_the_Execution_Environment_H3.md) (B68) |
| System | Install minimal Debian 13 (trixie) for amd64 (x86-64). This replaces the immutable BusyBox/Python initramfs guest design. The minimal installation is the starting point. | [H16](D04_Habitat_and_the_Execution_Environment_H16.md), [H17](D04_Habitat_and_the_Execution_Environment_H17.md), [H18](D04_Habitat_and_the_Execution_Environment_H18.md) (B90, B91, B95) |
| Authority | The member is root and may install software and change anything in the guest, including its kernel, dispatcher, journal and guest side of the control channel. The host, Core and other members' guests remain outside this grant. | [H3](D04_Habitat_and_the_Execution_Environment_H3.md), [H5](D04_Habitat_and_the_Execution_Environment_H5.md) (B07, B68, B78) |
| Resources | Each guest sees **20 GB of disk space** and has **1 GB of memory**. Both figures are provisional. The initial stage has three members. This sets no permanent limit on membership. | [H14](D04_Habitat_and_the_Execution_Environment_H14.md), [H15](D04_Habitat_and_the_Execution_Environment_H15.md), [H18](D04_Habitat_and_the_Execution_Environment_H18.md), [H19](D04_Habitat_and_the_Execution_Environment_H19.md) (B88, B89, B93, B94, B96) |
| Network | A network adapter shares the host network through NAT. REEF imposes no firewall on that network, no bandwidth cap and no restriction on destinations reachable over the shared network. Inbound traffic is allowed where feasible. | [H4](D04_Habitat_and_the_Execution_Environment_H4.md), [H5](D04_Habitat_and_the_Execution_Environment_H5.md), [H6](D04_Habitat_and_the_Execution_Environment_H6.md), [H11](D04_Habitat_and_the_Execution_Environment_H11.md) (B75–B77, B79, B85) |

**Inbound ports.** Core assigns each member a fixed, exclusive range of 1024
consecutive host ports for QEMU user-mode NAT forwarding (`hostfwd`). The first
three ranges are 1024–2047, 2048–3071 and 3072–4095, provided they avoid the
host's ephemeral port range. Core must never assign an overlapping range.
B92 defers how to handle the next range if it would overlap. The forwarding
method, range size, starting port and exclusion remain settled.
See [H7](D04_Habitat_and_the_Execution_Environment_H7.md),
[H8](D04_Habitat_and_the_Execution_Environment_H8.md),
[H9](D04_Habitat_and_the_Execution_Environment_H9.md),
[H10](D04_Habitat_and_the_Execution_Environment_H10.md),
[H12](D04_Habitat_and_the_Execution_Environment_H12.md),
[H13](D04_Habitat_and_the_Execution_Environment_H13.md) and
[H18](D04_Habitat_and_the_Execution_Environment_H18.md) (B81–B84, B86–B87, B92).

## 2. Responsibility, privacy and recovery

**Guest failure.** A member deals with damage it causes to its guest and
data loss from a crash of its own QEMU. Core bears no recovery
responsibility in either case. B71 and B74 leave failures of Core or the outer VM outside this ruling.
[H4 §2](D04_Habitat_and_the_Execution_Environment_H4.md#2-environment-description)
records the original environment description.

**One optional snapshot.** Under B72 each member may keep one QEMU snapshot
in Core. It starts with the image assigned and installed at birth. The member
can replace the stored snapshot with one it chooses. On the member's request,
Core decides whether to restore it and performs the approved restore. B72
specifies no additional human approval step. Recovery is not guaranteed.

B25 still calls for separate checks of content, current eligibility, prior
execution and outstanding obligations. Core withholds capabilities whose
conditions remain uncertain. Restoring guest state grants no authority
to revive a terminated identity, reinstate expired permissions, undo external
effects or rewind separately held private memory. B16 does not imply that all
private memory resides in Core. The separate 10 GB allowance was cancelled
(R06). There is no confirmed B73. See the [shared baseline](../01_Shared_Baseline.md)
and [H4](D04_Habitat_and_the_Execution_Environment_H4.md).

**Credentials and evidence.** Core keeps model credentials and keys out of
guest images, disks and tool channels (B70). A member may keep actions private.
Under B19, the initial design gives no technical guarantee of confidentiality
against administrators with full privileges on the host or outer VM.
Core need not investigate every gap or wait for complete evidence to decide
or continue. A missing guest record grants no new collection rights (B21).
An unresolved effect stays `unknown` and cannot by itself justify a replay,
replacement or claim that a cancellation succeeded. Core still records the
termination decision separately from confirmed execution stop (B41). Removal on
`main` still requires host confirmation that the QEMU process stopped.
Historical audits and D10 acceptance retain their own evidence rules. See [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md)
and [D08/H9](D08_Security_Permissions_Privacy_and_Governance_H9.md) (B69, B80).

## 3. What main implements

At [main after PR #56](https://github.com/Jacblk/REEF/commit/f576209ec763929caedce12284f0143433c23946)
REEF already has a QEMU/KVM launcher and a separate state disk per member.
The table compares this implementation with the design above.

| Area | Implementation at that commit |
| --- | --- |
| Guest and access | The [image builder](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/core/_impl/guest.py#L48-L54) builds the BusyBox/Python initramfs. The [handshake](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/core/_impl/guest.py#L222-L226) requires service UID 0 and member UID 1000. |
| Network and resources | The [launcher](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/habitats/_impl/qemu.py#L145-L156) uses `-nic none`. The [`QemuManager` defaults](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/habitats/_impl/manager.py#L62-L65) are 512 MiB of RAM and a 128 MiB state disk. |
| Snapshot | [QemuManager.recovery_snapshot](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/habitats/_impl/manager.py#L29-L34) exports journal metadata. [Workspace snapshots](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/reef/brains/_impl/snapshots.py#L143-L164) track workspace history in Git. The B72 QEMU image restore path remains unimplemented. |
| Evidence | The [guest channel](https://github.com/Jacblk/REEF/blob/f576209ec763929caedce12284f0143433c23946/docs/core-habitats.md#L83-L86) still requires terminal evidence before continuing the harness. |

[PR #56](https://github.com/Jacblk/REEF/pull/56) addressed lifecycle operations.
[D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) keeps live
Habitat instances outside the B48 lifecycle acceptance bar. The local tests
and earlier KVM experiments supply no end-to-end validation of this guest.

## 4. Open questions

- Which packages accompany the minimal installation? Does the visible 20 GB
  include the boot image? Is either provisional allocation a maximum?
- What happens if the next block would overlap ephemeral ports (B92)?
  Binding addresses, transport protocols and conflicts with existing listeners
  also lack a specified handling rule.
- Which guest state does the snapshot capture, and how will Core apply B25
  during restoration? How will isolation be validated with a member-controlled
  guest? Q11 still covers placement of the cognitive runtime.

## 5. Revision record

The [previous shared documents](../Historical_Archive/D04_H20_Previous_Shared_Documents.zip)
preserve the four source files and their checksums at the design commit above.

| Document | Revision |
| --- | --- |
| [Design guide](../00_Design_Guide.md) | H114 → H115 |
| [Shared baseline](../01_Shared_Baseline.md) | H44 → H45 |
| [Decision register](../02_Decision_Register.md) | H114 → H115, §108. B96/P58/Q34/R6 unchanged. |
| [Integrated design](../03_Integrated_Design.md) | H98 → H99, §95 |
