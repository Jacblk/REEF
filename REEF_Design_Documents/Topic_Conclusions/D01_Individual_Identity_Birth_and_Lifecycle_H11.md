# REEF | D01/H11 | Enrollment and retained assets

**Decision of 2026-12-13 (Asia/Shanghai).** Michael accepted item 19 in
the review of long-running limits. His qualification about the number of
ports is recorded in [D04/H22](D04_Habitat_and_the_Execution_Environment_H22.md).
[Main at 47121c3](https://github.com/Jacblk/REEF/tree/47121c3980e99fdf9f0a4e1eb0ae26d7aac116a4)
was the implementation reviewed. [D01/H10](D01_Individual_Identity_Birth_and_Lifecycle_H10.md)
continues to govern approved births and retained storage.

## D01-036 / B120. Count current enrollments separately from retained assets

Remove the default eight places and the cumulative ceiling of 128 from Core.
An authorized human may set or clear a limit on current enrollment. An
operator cannot force people out by reducing that number below existing
commitments. A registration in preparation counts once. A member at rest,
stopped, suspended, isolated, waiting for authorization or out of provider
allowance keeps their place. The first termination decision alone does not
free it. A local provider has no subscription quota.

Release the enrollment after authorized permanent exit is established.
Preserve the original identity, its final state and the evidence for old
operations. A new registration has a new identity. Logical retirement and
formal two-stage termination retain their separate authorities and records.
Neither can be undone by a retry, a restored disk or a configuration change.

Core may process a removal without creating or starting a guest if it can
prove the member has no guest or has never started it. A started guest
requires confirmation that its own runtime stopped. Preserve uncertain
evidence and existing obligations. A final identity decision alone cannot
serve as a process observation.

| Resource | What continues to count |
| --- | --- |
| Enrollment | Current members and reservations in preparation, once each |
| Guest and port block | Each actual assignment, including stopped or unfinished guests, until the authorized release is confirmed |
| CPU, memory and workers | The live or unresolved commitments in [D06/H16](D06_Resources_Storage_Costs_and_Recovery_H16.md) |
| Storage | Retained data and files, including the guest disk, snapshot, extra volumes and preserved evidence |

Storage follows the actual obligation. An initial growth estimate ends with
that admission. Retained assets stay charged under their own rules until
authorized release is observed. No enrollment decision permits erasure.
B64, B110 and B111 still protect previous commitments and the final admission
check for a competing approved birth.

## Implementation choices and evidence

The candidate keeps the former 1 MiB as a growth estimate for an ordinary
registration. Existing Core profiles have no marker distinguishing an
explicit enrollment limit of eight from the old default. Preserve their
saved limit until the operator changes it. A standalone bounded bootstrap
registry retains its local contract. Initial memory planning, profile file
size, the number of worker permits and backup limits are separate questions.

Offline checks include 129 Core registrations without a port claim, a
pending reservation, replay after removal, a two-stage seal and a new
identity after exit. None of these checks establishes the physical capacity
of a production host.
