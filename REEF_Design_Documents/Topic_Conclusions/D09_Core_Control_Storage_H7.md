# D09 | Control storage and durable original requests

Handoff H7 · 2026-12-12 · confirmed by Michael for discussion items 07, 08
and 15. This supplements [Laya's authority](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md)
and [birth priority and retained storage](D01_Individual_Identity_Birth_and_Lifecycle_H10.md).

## B112. Admission and urgent controls

Retire the historical cumulative 16 MiB service, 8 MiB lifecycle and
32 MiB autonomous database ceilings and the 65,536 autonomous receipt
ceiling. Core measures available space, warns early and defers routine
growth before it consumes room for stop, suspension, isolation, settlement
and original recovery. This includes routine rejection history. Laya may
coordinate feasible work under B47. It has no new grant, deletion or
lifecycle authority.

No accumulated count of activities is a reason to retire a member.
Keep useful pending work. Recheck authority, expiry, source visibility,
claimed status and available resources when space recovers. A refused
direct wake cannot become background work. See [D07/H4](D07_Communication_and_Collaboration_H4.md).

## B113. Retention and retry

| Record | Required handling |
| --- | --- |
| Settled and definitively refused service actions | Keep detailed receipts for 30 days. Compact them afterward. Keep identity, argument binding and terminal facts to prevent replay. |
| Pending, held or uncertain actions | Keep the evidence needed for settlement and recovery. Time or pressure cannot establish success or end an action. |
| Formal lifecycle history | Preserve the original events under their own custody rules. Keep a control's recorded effect separate from evidence of actual interruption or Habitat shutdown. |
| Repeated delivery failures | Aggregate each episode and back off retries. Preserve the initial failure and success evidence. No clock starts on failure. |
| Completed autonomous work | Compact without changing lookup, source consumption, policy versions or one-shot timers. |

Queued births first become eligible for mail after 24 hours. Stage A first
becomes eligible after one hour. The post-clock-stop wait is 24 hours.
Only successful sending starts the seven-day timeout. A timeout never
itself terminates a member. The mailbox may remain unconfigured.

## Validation and boundaries

Exercise large old stores, lost replies, low or unknown space, restart
during a failed delivery and recovery after source expiry. Check replay
and conflicts under the original IDs. No measurement guarantees a write
after real filesystem failure. Warning levels, write margins, compaction
batches and retry intervals are engineering choices. This decision leaves
chat budgets, member registration capacity, backups and provider limits
under their separate rules. It authorizes no deployment or deletion.
