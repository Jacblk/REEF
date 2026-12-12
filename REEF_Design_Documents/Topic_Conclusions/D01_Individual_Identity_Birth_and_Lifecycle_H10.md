# REEF | D01/H10 | Birth priority and retained storage

**2026-12-12 (Asia/Shanghai).** Michael accepted items 04 and 05 together
in the review of long-running operation. His reply was 「嗯，采纳」.
These decisions refine [B62 and B64 in D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md).
They preserve the [birth approval process](D01_Individual_Identity_Birth_and_Lifecycle_H7.md)
and [member continuity](D01_Individual_Identity_Birth_and_Lifecycle_H9.md).

## 1. Confirmed decisions

### D01-034 / B110. Give a birth priority only over competing work

After the named human approves a birth, Core must prioritize its final
review and admission when another request competes for the same remaining
capacity. Preserve the request and approval history when review is deferred.
Let other members use available resources. Never take back an existing
commitment to make room for a birth.

Core serializes the final check and commit. It checks current authority,
capacity and the original operation again. A stale decision cannot commit.
A deferred request cannot approve itself, and the existing withdrawal,
expiry and recovery rules still apply.

For example, a birth may need the last place in the registry. A competing
direct registration must yield. A member with an eligible model route can
still use a spare worker or resume an earlier activity. Both registrations
can proceed through their own checks if there is space for both.

### D01-035 / B111. Limit the response to the storage at risk

| Condition | Response |
| --- | --- |
| Warning | Notify the human without disclosing private data. Laya may coordinate feasible work under its existing authority. |
| Insufficient storage | Restrict new births and additional storage that would exceed available capacity. Keep unrelated work eligible, including resumption and subsequent model or tool calls. |
| Threat to host survival | Core applies B49 containment. It can freeze admission and stop, suspend or isolate work. Resume general admission only after observing safe headroom under B64. |

No condition authorizes automatic deletion or identity termination.
Sealed data and retained birth records stay charged until the named human
authorizes deletion and release is observed. Preserve the ability to stop,
settle and recover work. Independent access, account, worker, disk and
journal checks still apply across model providers.

## 2. Implementation choices and evidence

At [main e6a2f84](https://github.com/Jacblk/REEF/commit/e6a2f84e75a9bfd9c7c281a478de6dde249089af)
a [pending approval](https://github.com/Jacblk/REEF/blob/e6a2f84e75a9bfd9c7c281a478de6dde249089af/reef/core/_impl/resources.py#L437-L469)
could exclude every worker candidate. A
[retained storage warning](https://github.com/Jacblk/REEF/blob/e6a2f84e75a9bfd9c7c281a478de6dde249089af/reef/core/_impl/resources.py#L227-L234)
could also prevent the next dispatch when the ledger had room.

The following details describe the local implementation. Michael did not
choose a new quota, a warning percentage or a delivery channel.

- Compare available registration places and registry bytes with the
  outstanding approved requests. Each current birth checks 1 MiB of
  initial storage. A place already reserved counts once. A registered
  result remains readable during host containment. A partially prepared
  registration must wait for host clearance to finish.
- Use the operator's configured margin as a warning. Check positive growth
  against the remaining authorized bytes. An individual request can be too
  large before the store is full. A warning does not reserve the margin.
  Core records alert transitions and exposes the current state in the
  operator snapshot and desktop. Laya sees only the two storage flags when
  choosing among worker candidates.
- Mandatory sealing and lifecycle evidence remain chargeable. An obligation
  may exceed the configured ceiling. Never drop evidence to fit it. No
  change to the [resource ledger history rules](D06_Resources_Storage_Costs_and_Recovery_H14.md)
  or [journal policy](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H7.md)
  follows.

Offline checks on Python 3.11 and 3.14 reopened ledgers written by the
earlier implementation. Each run recovered the held activity and retained
the original refusal receipt. With a birth still pending and retained
capacity full, each run admitted 100 new activities and checked 300
dispatches across ten reopens. Host containment then blocked new dispatch
while stop and settlement remained available. These checks used simulated
effects. Deployment of continuous host monitoring remains a separate review
under item 12.
