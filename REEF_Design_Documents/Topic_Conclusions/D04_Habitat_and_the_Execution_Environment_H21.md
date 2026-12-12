# REEF | D04/H21 | Member QEMU implementation and offline checks

**2026-12-12.** [PR #58](https://github.com/Jacblk/REEF/pull/58) implements
the member QEMU profile at [`3086c77`](https://github.com/Jacblk/REEF/commit/3086c77fb4ce6ae84e6323f1b0cdbd388c100873).
This report covers that revision. [D04/H20](D04_Habitat_and_the_Execution_Environment_H20.md)
remains the source for the agreed profile and the comparison with `main` after
PR #56. No new rule was confirmed. Native acceptance remains open.

## 1. What members can do

The member starts with root access inside its own minimal Debian 13 (trixie)
amd64 guest. It can replace the kernel, install packages, run services or
change the guest dispatcher and its journal. The member bears the consequences
of its changes and of data lost in a guest crash (B68, B71, B74, B78).
This does not assign responsibility for a failure of Core or the outer VM.

Core keeps the model credentials, harness and admission records outside the
guest. The guest receives its member binding at boot. There is no host
filesystem share. Root access in one guest grants no authority over Core or
another member. B19's limits on confidentiality against host administrators
remain in force.

A member can use [Core's Habitat tools][tools] even if it has broken its guest
dispatcher. Core binds all four requests to the calling member.

| Request | Result when admitted |
| --- | --- |
| `habitat.read` | Report the member's VM state, resources and host ports. |
| `habitat.snapshot` | Replace the one saved disk, initially a copy of the installed birth disk. |
| `habitat.restore` | Overwrite the working disk from the saved disk. Core decides and carries out the request without an extra human approval step. |
| `habitat.start` | Start the assigned disk. A fresh session connects to the guest tools. |

Saving and restoring both stop a running QEMU and leave it off. The member
should flush applications first. RAM and buffered writes can be lost. Core
does not automatically repair, restore or restart a damaged guest.

## 2. Choices in this revision

These choices answer practical questions in H20 §4 for this implementation.
They remain open to revision without changing the confirmed profile.

| Area | Behavior at `3086c77` |
| --- | --- |
| Installation | A trusted builder prepares a [Debian minbase disk][image] with a kernel, GRUB, APT, systemd, networking, Python and the guest dispatcher. A fresh Core profile pins its digest. Existing kernel-only profiles can observe and stop their VM. There is no automatic migration. |
| Resources | Defaults are one vCPU, 1024 MiB of RAM and a 20 GiB boot disk including Debian. The guest sees less free space. The template and snapshot occupy separate host storage. These are configurable defaults, and three members describe the initial experiment only. |
| Ports | Within one Core profile, the [allocator][network] reserves whole 1024-port blocks starting at 1024. It skips any block intersecting the Linux ephemeral range and refuses allocation if the range is unreadable or all eligible blocks are taken. B87 requires exclusion. B92 still defers the general response to overlap. |
| Exposure | QEMU forwards TCP and UDP from all host IPv4 interfaces to the same guest port. A later overlap or local port conflict blocks startup and preserves the assignment. Independent Core profiles do not coordinate. REEF adds no destination filter, firewall or bandwidth cap. Host services reachable from a guest need their own authentication. |
| Snapshot | PR #58 implements B72 with a disk-only copy. Restoring it leaves Core journals, separate memory, current permissions, identity and external effects in place. Workspace Git history and the metadata recovery export are separate. |

## 3. Recovery with incomplete guest evidence

[Core and the Habitat manager][manager] check the four B25 conditions independently.

| Condition | What Core checks |
| --- | --- |
| Content | The saved disk belongs to this allocation and matches its expected size and SHA-256 digest. A damaged or unconfirmed slot cannot be restored. The member can explicitly save a new one. |
| Current eligibility | Core rechecks current member authority and lifecycle holds. A saved guest cannot reinstate an expired grant or a terminated identity. |
| Prior execution | The original operation ID and host dispatch record survive guest rollback. Core must confirm that the original QEMU stopped before replacing a disk. Unreadable process evidence cannot establish a stop. |
| Outstanding obligations | An active serial operation, pending stop or other unsettled host dispatch can prevent disk replacement. The member's own restore request does not block itself. |

If a guest write loses its reply, Core can finish the host dispatch and let
the harness continue. The guest effect remains `unknown`. Core neither
resends it automatically nor gains authority to search private guest data.
B69 and B80 preserve this distinction even if the member removes the guest
journal. See [D08/H9](D08_Security_Permissions_Privacy_and_Governance_H9.md).

## 4. Evidence and limits

On Linux, the product suite ran **1,321 tests per interpreter** on Python
3.11.18, 3.12.14 and 3.14.10. Each run had 1,292 passes, 29 skips and zero
failures or errors. All 95 tests in the focused QEMU set ran on each version.
Repository and provenance checks passed. [PR #58 CI](https://github.com/Jacblk/REEF/actions/runs/48935047716)
passed on Python 3.11 and 3.14. These commands repeat the local checks
at the implementation commit with the design branch available. The last
command runs the focused subset separately.

```sh
python -I -B tools/verify_repository.py --provenance
python -B tools/run_tests.py
python -B -m unittest \
  tests.habitats.test_manager tests.habitats.test_network \
  tests.habitats.test_recovery_snapshot tests.habitats.test_snapshots \
  tests.core.test_guest tests.core.test_guest_evidence \
  tests.core.test_habitat_commands tests.core.test_member_habitat \
  tests.brains.test_guest_evidence tests.tools.test_build_debian_guest
```

- The [network tests][ports] check the generated QEMU arguments and port
  conflicts. Three offline allocations with sparse test disks received
  1024–2047, 2048–3071 and 3072–4095. The fixtures contained no installed OS.
- The [disk tests][disks] cover corrupted snapshots, interrupted publication,
  uncertain stops and concurrent operations. The [member tests][members]
  cover a failed dispatcher, termination holds and rollback after a guest write.
- A [lost-reply test][reply] lets the guest substitute complete a write, then
  drops its reply. The model sees `unknown`. Reopening Core and resuming the
  same turn sends no second write.

The [Linux acceptance checklist][native] remains **Not run** for this guest.
Image construction, KVM boot, actual root access, service persistence,
inbound and outbound traffic, isolation and recovery under real guest failure
still require native evidence. Earlier D10 runs and B48 lifecycle tests
cannot establish those results. Q11 and long-term production isolation remain open.

## 5. Revision record

The [previous shared documents](../Historical_Archive/D04_H21_Previous_Shared_Documents.zip)
preserve the four files from [design PR #57](https://github.com/Jacblk/REEF/pull/57)
at `7b492041259d9dbf08293357421afa32ced37715` with byte counts and SHA-256 digests.

| Document | Revision |
| --- | --- |
| [Design guide](../00_Design_Guide.md) | H115 → H116 |
| [Shared baseline](../01_Shared_Baseline.md) | H45 → H46, implementation references only |
| [Decision register](../02_Decision_Register.md) | H115 → H116, §109. B96/P58/Q34/R6 unchanged. |
| [Integrated design](../03_Integrated_Design.md) | H99 → H100, §96 |

[tools]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/reef/core/_impl/member_habitat.py
[image]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/docs/debian-guest.md
[network]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/reef/habitats/_impl/network.py
[manager]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/reef/habitats/_impl/manager.py
[ports]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/tests/habitats/test_network.py
[disks]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/tests/habitats/test_snapshots.py
[members]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/tests/core/test_member_habitat.py
[reply]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/tests/core/test_guest_evidence.py
[native]: https://github.com/Jacblk/REEF/blob/3086c77fb4ce6ae84e6323f1b0cdbd388c100873/docs/linux-acceptance.md
