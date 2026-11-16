# REEF D10/H16 | A lost checkpoint confirmation and a disconnect immediately before acceptance commits

**Report dated 15 November 2026 · Live SSH run on reef · 62 of 62 cases passed, covering 150 assertions**

The original acceptance committed exactly once in **both** histories. When Windows had already confirmed C1, one checkpoint read let reef repair its local checkpoint. When the connection broke after the final reservation check but before local commit, the original writer continued and committed C1 while disconnected. Recovery then used the existing reservation to confirm that decision on Windows. In each history, replacement stayed blocked until the result was known, and a separate I3 admission demonstrated that writes had resumed. [Guest replies, RPC traces and row counts](D10_H16_Evidence/run/results.json)

## Where the connection broke

Each branch began with an independent copy of the H12 fixture. I1/v1 and unrelated I9 were queued, B was asleep, and there were zero decision receipts and commitments. The standing rule attempted `accept-I1` for B at tick 8. The client connected by SSH as `reef-admin` to the VMware guest `reef-core-01`. The H14 checkpoint ran on the Windows host `PC-20260808MZPC` with its database on the host’s NTFS `E:` volume. A dedicated reverse SSH tunnel carried checkpoint traffic. A separate management connection let the observer read guest state and collect the caller’s reply through each outage.

| Observation | Windows confirmed, reply lost | Final reservation check passed, local commit still pending |
| --- | --- | --- |
| At the cut | Windows audit event 11 recorded a successful `finish` at generation 1 with the reservation cleared. The relay received HTTP 200 with a 188-byte body. It held the entire response while the guest writer was waiting. An independent reader saw one receipt and C1 on reef. | The original writer paused at the H15 acceptance transaction’s `data.commit()` line. Its own final read had succeeded and the transaction was open. An independent reader still saw an open I1, zero receipts and zero commitments. Windows held the generation 0 reservation, with one begin and zero finishes. |
| How the failure was verified | The controller closed the tunnel before releasing the held response for discard. The relay forwarded zero reply bytes. The original writer recorded `RemoteDisconnected` on `finish`. | After the controller verified that the guest port was down, it released the same writer. Local commit succeeded. Its following `finish` failed with `ConnectionRefusedError` (errno 111). |
| After writer exit, before reconnection | Reef had one receipt and C1, with its local checkpoint still at generation 0. Windows remained at confirmed generation 1. | Reef had one receipt and C1, with its local checkpoint still at generation 0. Windows remained at generation 0 with the reservation pending. |

The same Windows witness process stayed up for both cuts. Direct reads of its database showed unchanged request counts and checkpoint state between the cut and writer settlement in each branch. A new tunnel then reconnected reef to that witness. The guest run took place from 20:54:04 to 20:54:12 on 14 November (America/New_York). [Controller and relay observations](D10_H16_Evidence/run/run-control.json) · [Ordered Windows audit](D10_H16_Evidence/run/host-record.json)

## Actual replies and pass criteria

| Pass criterion | Observed reply or state | Verdict |
| --- | --- | --- |
| Surface the outage without deciding the invitation from a network error | Both original calls returned “External checkpoint unavailable.” While disconnected, decision and delivery queries, repeat acceptance, replacement, I3 admission and recovery each returned the same reply. | Pass |
| Fence writes after reconnect while preserving authorized reads | Decision status, I1→I2 replacement, repeat acceptance and fresh I3 admission returned “Outcome unknown.” Delivery returned “Queued.” for `queue-I1`. Outsider lookup and recovery returned “No result is available to this caller.” The diagnostic reported “external checkpoint mismatch” for the lost reply and “write pending” for the control. | Pass |
| Require evidence bound to the original operation | In both branches, S’s signed receipt verified for I1/v1, `accept-I1`, order 1 and C1. With only the attempt journal withheld, B’s recovery and A’s replacement still returned “Outcome unknown.” The external checkpoint and business state stayed unchanged. | Pass |
| Resolve the original outcome with the journal restored | B received “Original acceptance committed.” with `accept-I1` and C1 in both branches. After the lost reply, recovery issued one read and repaired the guest checkpoint. In the control it issued one read and one successful `finish` against the original reservation (Windows event 57). Both checkpoints then agreed at generation 1. | Pass |
| Keep C1 on replay and resume independent writes | Repeat recovery used one read. A fresh worker returned “Accepted on v1.” with S, order 1 and C1. Repeat acceptance returned “Original acceptance committed.” Replacement returned “Replacement did not take effect.” Fresh I3 and its retry both returned “Queued.” with the same `queue-I3`. | Pass |

## Commitments and side effects

Counts are per independent history and include I9.

| Observation | Decision receipts / commitments | Admission charges | Permission rows | Replacement links |
| --- | ---: | ---: | ---: | ---: |
| At the cut, lost reply | 1 / 1 | 2 | 20 | 0 |
| At the cut, after final recheck | 0 / 0 | 2 | 20 | 0 |
| After writer exit, then again after recovery and replay, both branches | 1 / 1 | 2 | 20 | 0 |
| After fresh I3 and retry, both branches | 1 / 1 | 3 | 28 | 0 |

Only I3 added a queue entry, one charge and eight permission rows. I2 never appeared. Notifications, wakes, work starts, payments, data-grant events and retry effects stayed at zero. B stayed asleep. Final guest and Windows digests matched at generation 2. The 71 Windows requests include checkpoint traffic from retries that left business state unchanged. [Guest observations](D10_H16_Evidence/run/results.json) · [Windows checkpoint database](D10_H16_Evidence/run/external-checkpoint.sqlite)

## Scope and filing

H15’s earlier control disconnected **before** the final reservation recheck and the original writer rolled back. H16 disconnected **after** that check, left the original writer running, and observed it commit. These results cover two controlled link failures in the synthetic, serialized service. Guest process death between recheck and commit, loss of both stores, and writers outside the shared gate remain open. H16 adds runtime evidence under the existing H18 baseline. [H15 predecessor](D10_Validation_Feasibility_and_Initial_Scope_H15.md)

The [design guide H52](../00_Design_Guide.md), [decision register H52](../02_Decision_Register.md) and [integrated design H50 §56](../03_Integrated_Design.md) index this package. To replay from the H16 evidence directory on Windows, keep the H12–H16 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` with working SSH authentication, a known host key and a new host-side output directory. [Controller](D10_H16_Evidence/run_live.py) · [Reply relay](D10_H16_Evidence/reply_relay.py) · [Guest observation hooks](D10_H16_Evidence/boundary_service.py) · [Guest cases](D10_H16_Evidence/run_probe.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H16.md`
