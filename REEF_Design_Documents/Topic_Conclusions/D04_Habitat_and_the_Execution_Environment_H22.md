# REEF | D04/H22 | Host port capacity and deployment changes

**Decisions of 2026-12-13 (Asia/Shanghai).** Michael accepted items 19–22
and specifically called out the finite number of ports. This revision
records items 20 and 22. [D04/H20](D04_Habitat_and_the_Execution_Environment_H20.md)
describes the guest. [D04/H21](D04_Habitat_and_the_Execution_Environment_H21.md)
records earlier implementation choices. The review compared
[main at 47121c3](https://github.com/Jacblk/REEF/tree/47121c3980e99fdf9f0a4e1eb0ae26d7aac116a4)
with [design at 24562be](https://github.com/Jacblk/REEF/tree/24562befb7b5b450b6cfcdbce15374b74f4b8320).

## D04-028 / B121. Allocate only a whole, exclusive block

Keep B81–B87. Core assigns each member's QEMU a fixed contiguous block
of **1,024 port numbers** from 1,024 upward. QEMU forwards each number
to the same number in the guest. Control allocations across all Core
profiles sharing the host network. An incomplete installation holds its
block. Powering down, resting, losing a credential or changing the
deployment defaults has no effect on the reservation.

B121 resolves the response deferred in B92. Exclude the host's actual
inclusive ephemeral range. Skip a whole block when even one number
overlaps, is bound locally or belongs to an existing reservation. Check
descriptor capacity before allocation and again before launch. Recheck
the host and original ownership at launch. If any check fails, identify
the constraint. Refuse a new assignment when the host cannot supply a
complete block. Never lend part of an assignment, shrink the ephemeral
range, overbook the host or move a member silently.

A changed host range or a newly occupied port can prevent launch.
Preserve the original assignment. A human can authorize an offline
move to a specified free block after Core confirms the guest is stopped
or has never started. Commit both sides together or retain the prior
mapping. After permanent exit, a separate authorized release requires
the same runtime evidence. It preserves the disks and original receipts.

### Worked example

There are 63 aligned blocks from 1,024 through 65,535 before exclusions.
With an ephemeral interval of 32,768–60,999, 31 blocks fit below it and
four fit above it. The first upper block starts at 61,440. A binding at
1,234 and another at 3,389 cut the 35 candidates to 33 before other
reservations. Count a block only once even when several protocols are busy.
[D01/H11](D01_Individual_Identity_Birth_and_Lifecycle_H11.md) separates the
ability to enroll from the ability to provision or start a guest. The
example sets no population limit.

## D04-029 / B123. Keep an environment on its own deployment version

Apply new defaults to new allocations. Preserve the version and effective
hardware of each existing guest. Before changing defaults, show the
affected members, compatibility evidence and extra disk requirement.
Handle each requested move under separate human authority. Confirm the
original runtime is offline, verify the storage and target and switch
one guest at a time. Keep the previous binding available for rollback.
If compatibility is unclear, leave the affected move pending human
review. Failure must preserve the old configuration and data.

A deployment change cannot reinstall the operating system, resize the
member's working disk, restore or replace the sole chosen snapshot, detach
volumes, reassign ports or revive revoked authority. Authorized hardware
edits remain separate. A member retains responsibility for changes inside
the guest. [D06/H16](D06_Resources_Storage_Costs_and_Recovery_H16.md)
covers incomplete Core installations and current workload admission.

## Engineering choices and limits of evidence

The candidate retains IPv4 forwarding on all interfaces for both TCP and
UDP. That uses 2,048 forwarding rules per guest. The descriptor preflight
uses 2,176 plus the number of extra disks. These figures, the socket
tables, host catalog location, deployment format and hash algorithm are
implementation choices. A competing service can bind a port after the
check. Actual QEMU binding remains decisive.

For the current disk format only configuration metadata moves. Extra
guest storage is zero. Metadata, journal and rollback writes still need
host space. Preserve the old executable separately when changing a host
runtime. A saved digest cannot restore a missing binary. Operator
verification of a new executable requires independent evidence.

Offline tests cover concurrent profiles, 35 whole blocks and a refused
36th allocation under the example range, a separately authorized release,
a failed move, changes to all five deployment inputs and rollback with
the working disk, saved slot and data volumes intact. Native KVM,
network reachability, production upgrades and long-duration operation
remain unverified.
