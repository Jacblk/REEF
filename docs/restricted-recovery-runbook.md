# Restricted recovery runbook

**Stop at read-only access.** Keep `backup_operational=false` and dispatch
disabled throughout. Record old-owner isolation separately. Only an independent
authority can establish it. Even verified isolation grants no execution rights.
Off-host backup is optional. Losing the host can destroy every local copy.

## Reproduce the offline drill

Use an unprivileged Linux account, a checkout, Python 3.11 or newer and a
short, local temporary path with free space. The tool accepts no input paths,
credentials, profiles, service endpoints or isolation attestations. Run from
the repository root. Keep stdout from each run as a separate JSON document.

```sh
umask 077
git rev-parse HEAD
python -V
python -B -m tools.restricted_recovery_drill
python -B -m unittest tests.tools.test_restricted_recovery_drill
```

1. The [tool](../tools/restricted_recovery_drill.py) creates a private
   temporary Core with two synthetic identities, an inert sparse template
   and no model or guest driver capable of execution. It commits one selected
   revision and authorizes export for just that member. While the source
   still exists it verifies the exact protected body with live fixture keys.
2. It publishes through `ExternalBackup` to a sibling directory. The test
   seal reverses bytes and adds a prefix. **It provides no encryption.**
   A second synthetic write succeeds after the cut. Only its original ID and
   the occupation of its effect survive for reconciliation.
3. It retains the export receipt digest, capture time, identifiers and latest
   acknowledged sequence separately from the repository, ledger and witness.
   It removes the entire source directory, including the original plaintext
   staging area, host revision keys and Core. All directories share one
   machine and one process. This simulates unavailability only.
4. The tool reopens the repository with an empty directory for its profile
   argument. It verifies the checkpoint against the retained digest, decodes
   only the generated fixture files and checks the current ledger and witness.
   It stages a new view, verifies the authorized identity and receipt and
   checks that the protected body is inaccessible.
5. It calls [the existing deployment drill](restricted-recovery.md#pre-deployment-recovery-drill)
   without an isolation attestation. It then checks execution denials,
   changed authority, time limits and corruption using disposable copies.
   Normal return and handled errors clean up the temporary tree. After a
   crash, isolate any residual `reef-synthetic-*` directory and confirm its
   origin before removing it. Cleanup proves no physical erasure.

### Decide whether a run passed

Exit 0 requires `offline_result=pass` and all checks below. Expect
`isolated_drill_state=incomplete`, `old_instance_isolation=unverified`,
`repository_durability=local_directory_only`, `recovery_readiness=not_established`
and both operational targets `not_claimed`. A successful offline run cannot
fill the [Linux deployment record](linux-acceptance.md#isolated-read-only-restore-and-old-instance-isolation).

| Evidence in the JSON | Required observation |
| --- | --- |
| Source and trust | Source directory removed. Digest, profile, capture time and independently acknowledged ledger sequence agree. |
| Covered reads | One identity and its exact original memory operation are `known`. The selected revision is ciphertext. Pre-loss read succeeds and post-loss read returns `live_memory_key_required`. |
| Scope | Without current authority, the view denies identity, memory and lookup. Even a valid ledger and witness placed inside the archive are refused. Another captured member and an ungranted operation are denied. Exact withdrawal blocks the receipt while the permitted identity stays readable with the new sequence. |
| Authority changes | Revocation, termination, missing records or witness, stale acknowledgement, older witness and a jointly rolled-back pair deny access. A new ledger reader must compare against the newer independent acknowledgement. |
| Integrity and time | Reads preserve the staged file inventory and hashes. Missing or wrong digest, unavailable unseal, changed sealed object, manifest, payload, part and post-open corruption all fail. A clock before capture, a separate 30-minute policy deadline and age exactly 30 days deny reads. With continuing rights, just over one hour still permits a read. |
| Unknown work | Repeated original lookup remains `unknown` with `not_in_checkpoint_not_proof_of_nonexecution`. A replacement occupation conflicts. The same original still owns the effect. |
| Execution | The archive cannot open as Core. Neither previous nor current generation can dispatch. There is no activation, task execution or resume interface. |

Exit 1 indicates a failed rehearsal. Read `failed_phase` when present,
`failure_reason`, completed `checks` and phase durations. A failed invariant
uses a fixed code. Unexpected exceptions expose only their type. Missing or
partial output also means no pass. Investigate the failed boundary and repeat
with fresh fixtures. Never repair a result by editing evidence. To compare
runs, compare the format, checks, coverage and safety flags first. Keep the
revision, Python version and timings separately. No IDs, bodies, paths, keys
or raw exception messages belong in the report.

### Read the clocks

| Measure | Definition and interpretation |
| --- | --- |
| One-hour checkpoint age goal | Age of the latest complete externally verified point for the required profile and scope, measured from capture. Alert above 3,600 seconds. Uploads and repeated verification cannot reset it. A missed target does not extend or close read rights. |
| Four-hour restricted recovery goal | From availability of infrastructure, keys and a complete bundle to usable management and authorized read-only critical data. Record incident time, provisioning, key retrieval, transfer and verification individually. Include all work after the start boundary. Report total outage separately. No runtime or guest recovery is implied. |
| Local observation | Divide nanoseconds by 1,000,000,000 for seconds. `checkpoint_age_ns` is wall-clock `read_at_ns - captured_at_ns`. `restore_elapsed_ns` uses a monotonic clock from local repository verification through fixture retrieval, control checks, staging and read checks. `phase_elapsed_ns` separates preparation, export, publication, evidence retention, recovery and later probes. `total_elapsed_ns` includes cleanup. Only the real local interval enters the report. Simulated time offsets test policy separately. |

The two over-target flags describe this run only. The deployment drill's
own timer starts with files already retrieved. Do not add overlapping
intervals or substitute a small fixture measurement for operational evidence.

## Verify an encrypted repository

Use the opt-in [restic adapter](../tools/restic_recovery.py) on an independent
POSIX custody host. Use a stable restic release with JSON integrity reports
(0.18.0 or newer). The adapter checks the version before upload. The archive
job pins 0.20.0. Run the adapter from a trusted checkout.
It accepts an existing repository at a local or mounted absolute path. Use a
separate failure domain for deployment. The adapter serializes cooperating
writers on that filesystem. Choose one writer and storage with working file
locks. Reserve enough space for a verified input copy and full restored copy.
Protect and inventory scratch storage as plaintext, including after a crash.

A custodian prepares the repository and independently records its **full**
ID. Provide `RESTIC_PASSWORD_FILE` through the custodian's environment. Keep
the regular password file at mode `0600`, never as a command-line value.
Use separate owner-only directories at mode `0700` for the repository,
scratch and authorized input. Obtain the exact REEF digest independently.
Check current rights and disposal records before every publication or
recovery. Authorization to retain the snapshot must still be valid.

```sh
python -B -m tools.restic_recovery --repository "$REPOSITORY" \
  --repository-id "$PINNED_REPOSITORY_ID" --scratch "$SCRATCH" \
  --digest "$TRUSTED_MANIFEST_SHA256" publish --bundle "$RECOVERY_BUNDLE"
```

The adapter verifies the authorized REEF projection, stages a private copy
and supplies an explicit file list to restic. The original export ID tags
the snapshot. A repeated publication checks an existing unique snapshot.
Conflicting, partial or ambiguous evidence cannot establish success.
The adapter runs `restic check --read-data`, materializes the exact snapshot
with `restore --verify` and checks its REEF manifest and every part again.
Keep the resulting JSON in an independently authenticated append-only
inventory. Record the repository and snapshot IDs, profile and scope,
original operation ID, capture time, REEF digest, verification time
(`verified_at_ns`) and the observed `restic_version`.

On an isolated recovery host, use the independent record and an unused
private view location. Keep the same staging ID for a repeat check.

```sh
python -B -m tools.restic_recovery --repository "$REPOSITORY" \
  --repository-id "$PINNED_REPOSITORY_ID" --scratch "$SCRATCH" \
  --digest "$TRUSTED_MANIFEST_SHA256" restore --snapshot "$SNAPSHOT_ID" \
  --destination "$RECOVERY_VIEW" --operation-id "$RESTORE_OPERATION_ID"
```

A failed command reports `unknown` and exits nonzero. Check for partial
publication before taking any further action. A successful command proves
one integrity check. It cannot authorize a read or certify the former
owner has stopped. Apply the independent controls and fencing procedure
below. Never activate the staged view as a Core profile.

For an opted-in deployment, the independent operator owns the schedule.
Run often enough that the most recent **verified** capture stays within
one hour, including transfer and readback. Alarm on missing inventory,
failed checks or stale age per profile and scope. Record the separate
four-hour management and read-only recovery objective from availability of
prerequisites. Track all 24 hourly, seven daily and four weekly retention
slots, earlier rights deadlines, key custody, replicas and authorized
disposal. The tool never initializes, schedules, rotates or deletes
snapshots. The archive CI job tests it with synthetic data and a temporary
repository on one machine.

## If the original host is lost

This procedure defines a **restricted** recovery decision for an opted-in
deployment. If evidence is absent, keep access closed and escalate to the
named custodian. Never point the synthetic tool at incident data.

1. **Contain.** Record the incident time. Stop automatic restart and dispatch
   at the infrastructure boundary. Keep the recovery host isolated, with
   Core, providers and guests stopped. Request independent proof that the old
   execution owner cannot write or issue effects. Silence is insufficient.
2. **Inventory.** Obtain current custody terms, the operator's read scope,
   a trusted clock, a complete repository inventory and independently retained
   manifest digests. Check profile, scope and original IDs. Refuse missing,
   future, partial or changed evidence. Quarantine suspect copies. Preserve
   prior receipts and journals. Document any decision to use an older verified
   point and the resulting gap.
3. **Retrieve.** Have the custodian obtain authorized keys separately. Record
   when each prerequisite became available. Check repository integrity and
   restore to a new canonical private directory outside any live profile.
   Use directories with mode 0700 and files with mode 0600. Keep repository,
   bundle, current controls, witness, independent acknowledgement and scratch
   separate. Never derive trust from a digest shipped with the copy.
4. **Establish current rights.** Reconcile every change since capture,
   including earlier deadlines, withdrawals, revocations and terminations.
   Require the exact current profile, generation, sequence and witness. Never
   lower the expected sequence to match restored files. Withhold reads on
   missing, pending, divergent or stale evidence. A fresh reader can accept
   an older consistent pair if the independent acknowledgement also rolls back.
5. **Stage and test.** Follow the [isolated drill command and attestation contract](restricted-recovery.md#pre-deployment-recovery-drill).
   Bind isolation to the selected digest and current authority. Stop on
   incomplete or failed verification. For approved ongoing queries use
   [restricted staging](restricted-recovery.md#restricted-staging-and-reads)
   and a trusted reader supplying current controls and acknowledgement on
   every request. Verify both an allowed and a denied query. Never use a
   permissive callback as a substitute. Missing live revision authority or
   keys leaves protected bodies unavailable even with a valid archive.
6. **Reconcile and close.** Look up the original member and operation only.
   A missing, pending or uncertain outcome can represent a delivered effect.
   Preserve its occupation, generation and receipts. Seek original provider
   or guest journal evidence under separate authority. Do not replay, issue
   a replacement ID, release occupancy or start an executor. Record the last
   verified point, read time, failures, unresolved work and exclusions. Revoke
   temporary access and inventory all scratch copies for authorized disposal.

## Remaining gaps and acceptance plan

Everything below is **unverified**. Obtain separate authorization and use
dedicated test infrastructure for each exercise. Keep an evidence record per
scope with the revision, approver, environment, timestamps, result and residual
risks. Reference confidential custody records separately. Never store secrets
or private content in that record.

| Step | Proposed implementation | Evidence required for acceptance |
| --- | --- | --- |
| 1. Off-host repository | Schedule scoped exports outside Core. Use an independently administered encrypted repository such as restic on another failure domain. Separate append and retention privileges. Preserve an independent authenticated inventory with the export ID, digest, profile, scope and capture time. | With the source inaccessible, perform a full repository data check and restore. Match every part and digest. Show wrong-key, corruption, partial-upload and missed-schedule alarms. Track age continuously per scope, allowing verification time within the one-hour budget. |
| 2. Keys and custody | Keep storage access and repository unlock material outside the source, guest and bundle. Use audited human approval, rotation and recovery escrow. Design a separate revocable service for per-revision keys and current memory authorization. | A replacement custodian restores without the old host. Lost or revoked keys deny reads. A still-authorized revision reads exactly. Withdrawal, sealing, termination and permanent forgetting remain effective against **older** copies. The current live-Core key dependency blocks this claim. |
| 3. Independent controls | Replicate the control history and witness into independent fault domains. Authenticate an append-only latest sequence **and tip hash** per profile and generation. Persist restrictions before reporting success. | Restart a clean reader after loss. A gap, split history, stale pair, equal-sequence fork, pending restriction or unreachable authority denies access. Fresh evidence permits only the named action and reference. |
| 4. Old executor isolation | Require infrastructure fencing of old storage writes, outbound provider access and guest control. Bind expiring independently authenticated isolation evidence to the recovered point and generation. Enforce generation checks at effect destinations. | Demonstrate that the previous owner cannot issue effects after partition and reconnect. Reject old leases and mismatched or expired attestations. Reopening an archive never starts a task. |
| 5. Guest storage and private files | Negotiate coverage separately. Quiesce writers at a recorded cut. Inventory the Debian template, boot and added disks, saved snapshots and member files with per-object hashes, owners and retention terms. | Restore offline to isolated storage, verify every dependency, size, owner and hash, and detect an omitted or mixed-generation volume. Habitat metadata alone supplies none of these bytes. |
| 6. Operation journals | Persist guest effect receipts and provider dispatch evidence outside the lost host. Link original operation, member, generation, request digest and terminal evidence to the storage cut. | Inject a crash between delivery and acknowledgement. Reconcile a terminal operation once by lookup. Missing, conflicting and later evidence keeps work occupied across restarts with zero automatic resubmissions. |
| 7. Retention and disposal | Track 24 hourly, seven daily and four weekly points per scope with a 30-day maximum read window and earlier rights enforced. Inventory replicas, scratch and key copies. Require preservation checks and authorized disposal. | Show surviving obligations on readable copies, a record for each removal and independent physical disposal or key-destruction evidence. Expiry or local unlink alone cannot close custody. |
| 8. Real off-host recovery | On a clean second host, repeat the incident steps using representative volumes, an approved repository, independent keys, current controls and externally verified isolation. | Retain the independent inventory, stage timings and allowed and denied query outcomes. Demonstrate the one-hour age and four-hour restricted restore goals over repeated exercises including an interrupted retrieval. Track omissions and downtime separately. |

### Separate deployment checks

All are **not run**. Keep these outside the restricted view and its timing.
Follow [Linux acceptance](linux-acceptance.md) on a separately authorized
system. None of these checks can turn the archive into a running profile.

- **Live provider.** Obtain a fresh operator-approved binding. Confirm the
  linked identity before one bounded request. Compare original dispatch and
  provider usage evidence. A quota refusal ends that request only. Stop on
  ambiguity or a possible paid fallback.
- **KVM.** Use a non-root Linux host with KVM access, approved QEMU and a
  verified disposable image. Follow the boot, root, network and snapshot
  checks. Verify correct member binding, added volumes and isolation across
  a stop and restart. Never boot the restricted archive.
- **Mail.** Use a dedicated authorized [reminder mailbox](reminder-mailbox.md)
  and consenting recipient. Verify delivery, reply correlation across batches
  and restart, and rejection of unrelated or duplicate replies. Hold uncertain
  delivery and confirm that automatic retry sends no duplicate.
- **Native desktop and IME.** On the target Linux session verify launch,
  focus, Chinese input composition, candidate selection, cancellation and
  one committed message. Check logout and reopen without duplicate submission.
  Record local and remote sessions separately where supported.

Keep operational status false pending independent review of the applicable
evidence. Executable recovery would also need a separately designed Core
reconstruction and admission procedure, fresh provider authorization and a
verified ownership transfer. This runbook grants none of those permissions.
