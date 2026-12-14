# REEF | D03/H2 | Ordinary wake opportunities

Michael adopted the proposals for items 36–42 on 2026-12-14
(Asia/Shanghai). The review compared [main at 3fa75ff](https://github.com/Jacblk/REEF/tree/3fa75ff0193418ce454e331db2e3d8c6efa0999e)
with [design at 212b570](https://github.com/Jacblk/REEF/tree/212b57043ac5b3ded0d285c95272d2f7f6cb69ac).
The implementation starts from [main at d4ede0b](https://github.com/Jacblk/REEF/tree/d4ede0b2cd07fdb912d1a755ae8ee2e27e6a7ee8)
after [PR #88](https://github.com/Jacblk/REEF/pull/88).

## D03-024 / B137. Preserve a member's place in the queue

A member decides when to rest, which ordinary events matter and
whether to set a one-time timer. Keep the policy, its version, pending
source and the consumption record across restarts. Admit new rules by
available storage. Retire the cumulative 4,096-identity cutoff. Current
enrollment and the number of live guests have separate meanings.

Consider a due timer and the member's selected message, invitation and
resource signals in the order they became ready. A newer event of the
same kind may replace the payload of a still-live signal. Preserve the
waiting time of that signal. The earlier signal cannot also run.
Consumption, expiry or a new rule ends the old claim. A timer that has
already been consumed cannot reappear on restart.

For example, a message arrives at 09:00, a timer is due at 09:01 and
another ordinary message arrives at 09:02. The combined message signal
keeps its 09:00 place and carries the newer evidence. Once it is
handled, later messages cannot continually jump the timer. The member
can still decline to act.

Defer only the affected opportunities or the users of an unavailable
shared resource. Preserve the reason and expose the next planned check
when one is scheduled. A newly eligible member on another route can
proceed immediately. Keep final resource and authority checks under
[B138](D09_Core_Local_Decision_Model_Resource_Allocation_H10.md).
A due opportunity may carry the existing [startup invitation](D04_Habitat_and_the_Execution_Environment_H25.md).

## Conflicts and rejected options

Continuous polling must not consume an opportunity. A global delay
after one deferral would hold unrelated members. Always preferring new
events would starve a timer. The polling period and deferral duration
are engineering settings. Neither grants a right to dispatch.

[B114–B115](D07_Communication_and_Collaboration_H4.md) still require a
single immediate attempt for a private message or structured mention.
An unsuccessful directed attempt cannot return through the ordinary
queue. Coalescing an invitation signal leaves both group membership
invitations and formal collaboration offers in their respective stores.
Keep B113 and B130 for original evidence and restart decisions.

Verify sustained event traffic, a due timer, rule changes during
selection, expired sources, a shared busy account and a new eligible
member during another member's deferral. Measuring the useful polling
cadence and load on an actual deployment remains open under Q33.
