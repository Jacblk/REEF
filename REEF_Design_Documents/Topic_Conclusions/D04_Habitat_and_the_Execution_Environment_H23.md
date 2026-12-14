# REEF | D04/H23 | Disk space during snapshot replacement

Michael accepted discussion item 23 on 2026-12-14 (Asia/Shanghai).
The review used [main at 3db94fe](https://github.com/Jacblk/REEF/tree/3db94feafc70e5d3c8a5bd8ae034d47580878a1c)
and [design at 8d14ae9](https://github.com/Jacblk/REEF/tree/8d14ae9c7f807d574284de902ce2812672b2e572).

## D04-030 / B124. Check the peak before stopping a guest

A member keeps the working disk and one replaceable snapshot (B72).
The guest-visible capacity decided under B93 does not include the cost of
temporary copies on the host. The template, working disk, snapshot and
replacement can all occupy space at once. Additional volumes retain the
scope established in [D04/H22](D04_Habitat_and_the_Execution_Environment_H22.md).

Check the destination volume before stopping the original guest for either
save or restore. Protect the host margin and outstanding control writes.
Count competing temporary copies on the same volume, including copies for
other members and other Core profiles. Do not spend the same free bytes
twice. Allow for a full copy when sparse copying or shared extents cannot
be guaranteed. Leave a running guest alone if the copy cannot fit. Report
the shortage, or report that available space cannot be verified.

Recheck before stopping and again before copying offline. If free space
falls after the stop, preserve the guest's stopped state and the original
files. Record a known failure when replacement has definitely not begun.
If publication might have occurred, retain the original operation for
inspection. Never repeat a disk replacement to find out what happened.
A later explicit request needs current authority. Restoring a disk grants
no rights over identity, memory, ports, credentials or current bookings.

## Verification boundary

Exercise both directions, competing profiles, loss of space before and
after stop, an interrupted publication and lookup after restart. Space
estimates cannot prevent unrelated applications from filling the volume.
The staging algorithm and safety margin are engineering choices. This
decision provides no evidence of a live VM run.
