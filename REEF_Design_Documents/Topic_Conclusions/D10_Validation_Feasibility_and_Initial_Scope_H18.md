# REEF D10/H18 | Proving noncommit after the I1 writer is killed

**Report dated 15 November 2026 · Live SSH run on reef · 69 cases and 191 assertions passed**

**Yes, with evidence recorded before acceptance.** When H18 repeated H17’s precommit kill, a fresh recovery worker verified that `accept-I1` did not commit. It released the original Windows reservation at generation 0. A then replaced I1 with I2 exactly once. When the verification file alone was withheld, the same recovery call returned “Outcome unknown.” Windows kept the reservation, and replacement stayed blocked. A third run killed the writer after local commit and recovered the one original C1. [Guest replies, proof observations and row counts](D10_H18_Evidence/run/results.json)

## What the restarted service could verify

Each fixture started with an open I1/v1 and unrelated I9. The H18 service stored an operation-specific marker inside the invitation database. A separate private manifest bound that marker to the branch, its unique database lineage, I1/v1, `accept-I1`, the standing rule, tick 8 and C1. Its random key authenticated distinct values for “prepared” and “committed.” The generation-0 digest recorded on Windows covered both the prepared marker and the manifest’s hash. The acceptance transaction changed the marker to “committed” in the same SQLite commit that would create the signed receipt and C1. [H18 proof implementation](D10_H18_Evidence/proof_service.py)

On restart, authorized recovery acquired the same checkpoint and database write locks as the original writer. For a noncommit verdict it verified the manifest, the prepared marker, the full base state, an open I1, and zero decision receipts and commitments. It reconstructed the candidate acceptance in a SQLite savepoint and matched its receipt hash and target digest against the original attempt journal, then rolled back the savepoint. Windows accepted the release only with the matching reservation claim, generation and base digest. The service received no kill notification as evidence. [Recovery and reservation protocol](D10_H15_Evidence/pending_service.py) · [Windows witness](D10_H14_Evidence/host_witness.py)

## Kill conditions and actual replies

The controller connected by SSH as `reef-admin` to `reef-core-01`. The three independent runs took place from 21:24:48 to 21:25:00 on 14 November (America/New_York). The SSH tunnel and the Windows witness on the host’s NTFS `E:` volume stayed up. In the first two runs, the original writer had passed its final reservation check and was paused immediately before `data.commit()`. An independent reader saw zero receipts and commitments. In the third, it saw the committed marker, one signed receipt and C1 before Windows received a finish. Each writer exited on `SIGKILL` (−9) with zero reply bytes. All three guest databases passed SQLite `quick_check` in each run. [Controller observations](D10_H18_Evidence/run/run-control.json)

Before recovery, decision status, I1→I2 replacement, repeat acceptance and fresh I3 admission all returned “Outcome unknown.” Delivery still returned “Queued.” for `queue-I1`. Outsider lookup and recovery returned “No result is available to this caller.” All three original reservations were pending at generation 0, and none of the killed writers had recorded a completed rollback.

| Run and pass criterion | Actual recovery reply and Windows observation | Subsequent writes |
| --- | --- | --- |
| **Proof available.** Establish noncommit and release only the original reservation. | B received “Original acceptance did not commit.” for `accept-I1`. Event 22 finished the reservation from event 8. The base digest and generation stayed unchanged. Replay needed one read and returned the same answer. | Status returned “Open as of this check.” Retrying the original acceptance returned its noncommit result. A’s fresh replacement and its retry both returned “Replaced.” for the same I2/v2. |
| **Proof missing.** Keep replacement blocked when the marker cannot be verified. | After the kill, the observer withheld only the manifest. The marker tag, logical database digest, attempt journal bytes and Windows reservation were unchanged. B’s two recovery workers each returned “Outcome unknown.” Windows recorded one begin (event 36) and zero finishes. | Decision, repeat acceptance, replacement, and fresh I3 plus its retry returned “Outcome unknown.” No I2 or I3 appeared. |
| **Postcommit control.** Preserve an acceptance that actually committed. | The reopened marker verified as committed, and the signed receipt identified C1. B received “Original acceptance committed.” Event 76 confirmed the original reservation at generation 1. Replay returned the same C1. | Status returned “Accepted on v1.” Replacement returned “Replacement did not take effect.” A fresh I3 and its retry both returned “Queued.” for `queue-I3`. |

The controller read the Windows database after each original recovery worker exited and before permitting subsequent writes. It verified the original claim had been cleared in the first and third runs and retained in the missing-proof control. [Ordered Windows audit](D10_H18_Evidence/run/host-record.json) · [Checkpoint database](D10_H18_Evidence/run/external-checkpoint.sqlite)

## Commitments and side effects

Totals are per history and include I9. Immediately after original recovery and before the next write, all branches still had two charges, 20 permission rows and zero replacement links.

| Final observation, including retries | Decision receipts / commitments | Admission charges | Permission rows | Replacement links | Windows generation |
| --- | ---: | ---: | ---: | ---: | --- |
| Verified noncommit, then I1→I2 | 0 / 0 | 3 | 30 | 1 | 1, clear |
| Missing proof, writes held | 0 / 0 | 2 | 20 | 0 | 0, pending |
| Committed C1, then fresh I3 | 1 / 1 | 3 | 28 | 0 | 2, clear |

Only the intentional I2 and I3 admissions incurred a new charge in their respective histories. Recovery and retries added no commitment, charge, or permission row. Notifications, wakes, work starts, payments, data-grant events and retry effects stayed at zero. B stayed asleep. All 91 Windows events matched the saved SQLite database. [Guest evidence](D10_H18_Evidence/run/results.json)

## Scope and filing

The inference depends on intact storage and all acceptance writers updating the marker in the same transaction under the shared write lock. Restoring a prepared snapshot after an unconfirmed local commit could recreate that earlier marker while Windows still holds the reservation. H18 establishes recovery after process death under the tested conditions. The H17 fixture lacked this pre-recorded evidence. [H17 predecessor](D10_Validation_Feasibility_and_Initial_Scope_H17.md)

The [design guide H54](../00_Design_Guide.md), [decision register H54](../02_Decision_Register.md) and [integrated design H52 §58](../03_Integrated_Design.md) index H18 under shared baseline H18. To replay on Windows, keep the H12–H18 evidence directories together. From the H18 evidence directory run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` with working SSH authentication, a known reef host key and a new output directory outside the guest. [SSH controller](D10_H18_Evidence/run_live.py) · [Guest cases](D10_H18_Evidence/run_probe.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H18.md`
