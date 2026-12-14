# REEF | D04/H25 | Independent service supervision

Michael adopted the proposals for items 36–42 on 2026-12-14
(Asia/Shanghai). The review compared [main at 3fa75ff](https://github.com/Jacblk/REEF/tree/3fa75ff0193418ce454e331db2e3d8c6efa0999e)
with [design at 212b570](https://github.com/Jacblk/REEF/tree/212b57043ac5b3ded0d285c95272d2f7f6cb69ac).
The implementation starts from [main at d4ede0b](https://github.com/Jacblk/REEF/tree/d4ede0b2cd07fdb912d1a755ae8ee2e27e6a7ee8)
after [PR #88](https://github.com/Jacblk/REEF/pull/88).

## D04-032 / B136. Separate Core recovery from guest power

Supervise Core and each member's QEMU independently. Restart Core with
increasing delays after transient failures and emit a visible failure
alert. An intentional stop or a confirmed configuration failure calls
for operator action. A Core restart must leave independent guest
processes, member disks, assignments and authority intact. Reconnect
only to the original instance after verifying its identity. Preserve
uncertainty if that verification fails.

A normal Core startup retains the existing invitation, including for
members at rest. Repeated automatic attempts during one fault share a
single invitation per member. Persist the original number and record
the handoff before dispatch. An unsubmitted invitation may wait for
capacity. A lost handoff acknowledgement requires inspection, never a
second invitation. When a due opportunity includes that invitation,
use one consultation. An interrupted activity still follows
[B130](D09_Core_Local_Decision_Model_Resource_Allocation_H9.md).

The member chooses whether to power on its guest. A supervisor cannot
start a replacement guest, take over the original activity or assume
permission to shut down QEMU. An explicitly authorized guest operation
and a host shutdown retain their existing effects.

## Port inventory after PR #88

This is a record of the merged allocator. Michael's earlier
[B86](D04_Habitat_and_the_Execution_Environment_H12.md) states the
original ascending order. The search order and upper endpoint below
come from PR #88, independently of the seven decisions adopted here.

* New automatic claims use complete, aligned 1,024-number blocks for
  both TCP and UDP inside 1,024–49,151. Try 48,128–49,151 first, then
  descend one block at a time. There are 47 before exclusions.
* With the example ephemeral interval 32,768–60,999 there are 31
  candidates before local use. The highest starts at 31,744. Ports
  1,234 and 3,389 in use would leave 29. An exhausted pool refuses a
  new reservation. The search never spills into the high range.
* Aligned saved assignments and explicit offline migration targets
  through 64,512–65,535 remain valid subject to [B121](D04_Habitat_and_the_Execution_Environment_H22.md).
  Its earlier example of 63 blocks and 35 candidates covers the wider
  addressable range. Neither is today's automatic capacity. Preserve
  B87, host-wide exclusions and launch checks. No member moves silently.

## Rejected options and verification

A fixed burst cutoff can strand Core after a short outage. Restarting
QEMU with Core can destroy unsaved work. Reissuing invitations on every
failed start can spend additional inference. None is an acceptable
recovery strategy. The supervisor, delay schedule, alert destination and
criterion for a stable start are deployment choices.

Check repeated failures before and after handoff, a clean stop, a stale
runtime identity, unavailable supervision and an exhausted port pool.
A deployment still needs to verify the host manager, log collection,
process isolation and live guest survival. This decision provides no
authority to operate a host or to move an already running guest.
