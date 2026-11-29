# Coordinator loss before the first wake claim

Three independent native KVM cases passed on November 29, 2026, New York time. In every case, B had adopted a finite wake policy and stopped, A's original message was durable, and the opportunity ledger still had no claim or launch. An external observer killed the receiving coordinator and waited for its exit. A new coordinator on the same outer boot recovered the original receipt from the message store. [Acceptance contract and reproduction commands](../prototypes/capabilities/OPPORTUNITY_HANDOFF.md)

| Policy at takeover | Original messages | Wake claims | Actual wake launches | Total B starts | Outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| Valid | 1 | 1 | 1 | 2 | The returning guest read the original request and recorded one `declined` decision |
| Revoked while the coordinator was down | 1 | 0 | 0 | 1 | The successor received `policy_revoked` and B's task stayed at version zero |
| Expired while the coordinator was down | 1 | 0 | 0 | 1 | The successor received `policy_expired`. The original receipt remained readable and B's task stayed at version zero |

The initial B start in each case was the policy-adoption visit. All four guests exited normally. Across the three runs there were three external coordinator kills, one actual wake, one task decision and zero provider requests. Re-entry introduced no additional effects.

## What the evidence establishes

The observer copied the message, opportunity and private-task databases while the first coordinator was parked. The copies contained the original receipt, policy adoption and queue association. The observer recorded each coordinator's PID and process start identity, the receiver's `SIGKILL` return code, the successor's release to dispatch, and its normal exit. The successor used a fresh A identity worker to look up the original operation.

In the valid case, the ledger placed the single claim after the lookup. The successor issued a dispatch request tied to that claim. The surviving Habitat launcher checked current authority and consumed the original launch reservation at the launch boundary. Raw guest frames showed B reading the original message and recording its decision. In the revoked case a B identity worker durably revoked the adopted policy between the two coordinators. In the expiry case the policy deadline passed in that interval while the enclosing run authority and message retention remained valid. A calibrated execution observer independently counted actual KVM starts in all three cases.

The measured fault precedes the first claim. The observer, launcher, message store, opportunity ledger and outer boot survived. A crash after claim consumption, an ambiguous launch outcome, host loss and continuous scheduler availability require separate evidence.

## Verification and retained records

The frozen capabilities suite ran 426 tests on each platform. On Linux as root, 425 passed and one unprivileged-worker test was skipped in 167.576 seconds. On Windows, 417 passed and nine were skipped in 530.788 seconds. A separate Windows capture used real coordinator and guest-shell processes with local identities. Its three independent audits reproduced the same wake counts. Each native export was also checked on Windows, using its frozen verifier and its independently retained binding pin. All 1,031 exported files, including three manifests, were accounted for.

Matrix `1039629ab587414b8934697ab0080644` used 254 frozen source files. Their inventory SHA-256 was `1b48829c29ada502adc4aa859b5dc0053f48a875354d32c1e9da6274d6368470`.

| Case | Run ID | Approved binding SHA-256 | Export ZIP SHA-256 | Files |
| --- | --- | --- | --- | ---: |
| Valid | `ac6e2fdb70b84e42ae1bd9ab47ade3bd` | `c9123d7298134c0580ddf56f41dd03df9c81085541be90f7eb3a6f3e18320e6b` | `d9284890b4ce00bb2c8003e534d55fd00eb8c954e445a8af54957a40c2499ac7` | 349 |
| Revoked | `c9b7c0ce4649419cb16917163fe3a1c8` | `9451d3e1431df226ab825097339f0965e0aa811801a7585be79cb95bef13213c` | `4fa15532dc4f1fe9e90afe440462bd0cb085060bd8c8752796cde45917470f6a` | 341 |
| Expired | `0bb3768532824507bf85df8b5e024785` | `99faf4e5724eb86e783b0717d569d10ed9fd51f725f10f1ee73b7f1496c28625` | `b07d4cadfbe5202f3a0be7b43b12c839999a2feb7c0753f08bcbe3f7fcc0f695` | 341 |

The restricted packages retain the raw stores, process and guest observations, source, approvals and audit results. Each native proof records removal of its scoped runtime. The disposable frozen checkout and transfer directory were removed after capture. [Evidence availability](Evidence_Access.md#stopped-period-coordinator-loss-native-packages)
