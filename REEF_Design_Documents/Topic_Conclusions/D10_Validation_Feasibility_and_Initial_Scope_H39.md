# REEF | D10/H39 | B adopts the deferral rule but Visit 1 fails before the invitation

**Failed live attempt.** One normal B Habitat opened the H38 generation-4 state by identity, retrieved the original index, source and fern records, read the authored rule offer and published generation 5 with the rule receipt. Before B could register the two future opportunities, the operator-side inbox namespace failed to start: the evaluator account could not traverse the 0700 retained directory. The driver stopped the Habitat during cleanup. There was no normal guest release, no opportunity, no invitation, no deferral and no recall. [Acceptance terms](../../prototypes/g4_cognition/BINDINGS.md#b-defers-an-ordinary-invitation-under-a-saved-private-rule) · [H38 starting state](D10_Validation_Feasibility_and_Initial_Scope_H38.md) · [Repaired continuation H40](D10_Validation_Feasibility_and_Initial_Scope_H40.md)

A repaired continuation (H40) started from this preserved generation-5 state, registered two opportunities, deferred the invitation at generation 6 and recalled it read-only. It did not repeat the generation-4 rule adoption.

Run `6e3b08e8d9940f8cb11ab04b23a5a894` took place on November 18, 2026 from 04:06:46.683829 to 04:06:49.020997 EST (America/New_York) on Reef boot `ea719d56-b2ab-4b5c-b720-f01dd13b1d12`. The bootstrap authority was consumed. Paths in the table start at `operator/attempt-1/` inside the restricted `g4-private-return-evidence.zip` unless another file is named.

| Check | Observed result | Original evidence |
| --- | --- | --- |
| Starting point | The committed H38 head, database, plan and note editions, index edition, sealed source and H37 ledger matched their archived SHA-256 values. The installed entry matched the frozen modules. The live preference answered `allow: true`. | `reef-run-1.zip` → `origin.json`, `binding.json`, `guest-controls.json`, `before/` |
| Offline controls before the grant | The stock BusyBox guest control completed the rule, deferral and recall paths over the same init and protocol. Different invitation text selected `DECLINE`; an unknown generation was refused. Private publication controls rejected a wrong head, a stale generation and changed terms; the inbox control deduplicated an identical retry and rejected changed terms. | `guest-controls.json`, `failure.json` |
| Identity-only open and retained history | The guest issued bare `OPEN`, read the three-page index, the sealed source and the fern record, and requested the rule offer. The original index, plan and note operations were unchanged. | `boot-1/guest-serial.raw`, `boot-1/exchange.jsonl`, `private-workers.jsonl` |
| Rule adoption, generation 4 → 5 | B read the 357-byte offer with SHA-256 `5d6220284370a9ea5af374b18f6683178baae73a222bc89d2349f97c49102a85`, adopted it with its own operation `451df584bf1b49ee9a771342b48ee6f1` and a contact handle. The first save and the identical retry returned the same head `2fa6e213749f56c7befb965e7f3a7a594aa05e214b9924c3b0cdfb9ce9cf4715`; lookup agreed. Exactly one generation-5 edition exists. | `boot-1/exchange.jsonl`, `publications.jsonl`, `failure.json` |
| Failure before the opportunities | B requested `CONTACT`. The driver created the inbox directory under a root-owned 0700 retained directory and started the evaluator. That process failed with `PermissionError` on the inbox directory because its parent was not traversable. The driver aborted the exchange; no `REGISTER` request was sent. | `boot-1/events.jsonl`, `inbox-stop.json`, `failure.json` (root cause) |
| Release and retained state | The driver closed the Habitat. The bootstrap QEMU no longer runs, the transient unit is gone and no cgroup remains, but the guest did not send `CLOSE`/`POWEROFF`; this is not a normal release. The head remains at generation 5 with one rule edition. | `boot-1/unit-journal.raw`, `execution-watch.json`, `failure.json` |
| Invitation, deferral and recall | Not run. Zero opportunities were registered, zero invitations were delivered, zero deferrals were saved, C1 is zero and the private generation stayed at 5 after the rule. | `failure.json`, `windows.sqlite` (empty), `post-attempt.json` |
| Model use | No model authority was exercised and no provider call was made. The nine historical provider-ledger files kept their SHA-256 values. | `sources-before.json`, `post-attempt.json` |

### Why the attempt ended

The failure was an operator-side permission defect in the new inbox namespace, not a guest decision. The 0700 retained directory prevented the evaluator account (UID 994) from reaching its own 0700 inbox directory. The correct fix is to make the retained parent traversable (0711) while keeping the inbox directory private. The bootstrap grant had already been consumed and B had published generation 5, so the attempt is preserved as a failed live result instead of being replayed.

The guest's own action sequence was coherent and within the frozen rule: it opened by identity, checked the retained records, adopted the offered rule with its own operation and retried the identical save. The two future opportunities, the ordinary invitation, the deferral record and the read-only recall remain unverified.

### Scope and limits

The choice came from a bounded authored local rule; the private arrangement was created during this attempt. Deferral was never reached, so no invitation remained unanswered and no commitment was accepted. The measured path contains zero model requests. The SSH management connection stayed open for the attempt and the evidence collection; the scored Habitat interval lasted 2.337 seconds and the whole attempt less than three seconds. The guest boot was `9dd4c59e-8352-4e8e-ba43-af5da15d288e` under QEMU PID 9184.

The source package is frozen at SHA-256 `5567d58e69d6359d2a1ba094f1e4a48c9adf3dff54d4ebb0e9130c7fe887d11e`; the pre-run terms copy is `33cb5d1882c39e7d23c9a9c2fd6dd81ece5ec0df7483dc56711ad5aceab1c1f0`. H39 is recorded as a failed attempt, not as acceptance. A later attempt requires a new trial ID, a new invitation, fresh operation IDs and fresh grants; the current generation-5 head and rule cannot be reused as a generation-4 starting point.

### Archive and readback

The restricted package includes the attempt evidence, the frozen source, the Windows identity gates, the pre-run terms and the post-attempt state. The attempt evidence manifest lists 33 files; the package manifest verifies 7 outer members and 243 nested members (34 evidence, 209 source). The package was reopened and every member and nested member recomputed.

| Artifact | SHA-256 |
| --- | --- |
| Restricted `g4-private-return-evidence.zip`, 794,965 bytes | `58a78ad34548ec2e1ebe286b6fa20379e20c0ab5bfb72c984e0f51cf21e461a7` |
| `archive-manifest.json` | `af93880d5d086ca47f3401eb4146f439a995e802edd086f689a8cd6a3df958d0` |
| Attempt evidence `operator/attempt-1/reef-run-1.zip`, 39,523 bytes | `9f7bbcc1bbf0835d5468d6245d81ff7b3a6b23d4cacb1836bdeccf753255ef0e` |
| Attempt `evidence-manifest.json` inside that packet | `096885619ef110863c7fa680a76f01acacf0e0749949e6eb3ef0462f791aa144` |
| Frozen source `operator/source-1.tar.gz`, 729,306 bytes | `5567d58e69d6359d2a1ba094f1e4a48c9adf3dff54d4ebb0e9130c7fe887d11e` |
| Generation-5 rule edition | `2fa6e213749f56c7befb965e7f3a7a594aa05e214b9924c3b0cdfb9ce9cf4715` |
| Original generation-4 head, unchanged before the visit | `5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39` |
