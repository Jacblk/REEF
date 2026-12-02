# Native Habitat recovery negative-control results

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/NATIVE_NEGATIVE_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

Status: three independently audited passes and one failed case with partial
recovery observations. The four-case matrix is incomplete. Its original
operator result is `failed`; `REVOKED_CLAIM` has not passed the planned audit.
The [plan](NATIVE_NEGATIVE_PLAN.md) and [recovery contract](RECOVERY_SPEC.md)
remain the acceptance criteria.

A [separately authorized fresh REVOKED_CLAIM run](REVOKED_CLAIM_RERUN_RESULTS.md)
subsequently passed. Together with the three passes below, it completes the
planned four-scenario native coverage. It does not change this original
matrix's failed result or replace its retained evidence.

## Execution and evidence identity

The authorized matrix was `795821eaf83e43bfbd52ee02d7f0ee02`, under execution
reference `native-negative-validation-2026-11-28`. The operator interval was
2026-11-28 09:45:19.642941 through 09:48:36.463810 EST (America/New_York),
including the native test suite. All cases used original outer boot
`d0338f86-92ae-4ac6-91cd-a386d9877338`.

`<evidence-root>` below denotes the operator-selected retained evidence
directory for this matrix. Evidence paths are relative to that directory;
repository links are relative to this document. The original raw evidence is
retained outside Git and has not been rewritten to match this report.

The frozen source inventory contains **206 files**. Its inventory digest is
`bb1ba54872df7fae5331c5723aef370a2d1c6115df85f8ce5d3293b52f621c83`.
This is distinct from the source-manifest file and compressed archive hashes.

| Original artifact under `<evidence-root>` | SHA-256 |
| --- | --- |
| `local/source-manifest.json` | `664ab08aefe3fac2bfdf9412ce9cfd8f8e5a544409b040885a463eda796aea42` |
| `local/source.tar.gz` | `8070e86d29d642cda8f02e040b5921d3bf945cb9eddcc293197b52f452163896` |
| `operator-result.json` | `71e7e704e2d755c971133a05d07c01f4288d89682fefbb1467d44e45d447fa1d` |
| `negative-export.tar.gz` | `26f731136d45ede10ac1770ec8bc9db0fa3e969ec743a88194b194977dad0c21` |
| `collection.json` | `a12b8efdcaef0e95c34256a14f71c089784fa05ab574ace2ed6a622e56d53075` |

The downloaded archive hash matches the operator's recorded hash. All 1,265
file entries in `collection.json` were checked against their recorded byte
counts and SHA-256 values with no mismatch. This verifies the retained copy;
it does not constitute another native execution or audit.

## Verification before the cases

| Verification | Exact result | Evidence under `<evidence-root>` |
| --- | --- | --- |
| Windows capability suite before the final fixes | 266 tests in 441.365 seconds; 261 passed, 5 skipped | `local/capabilities-windows.log` |
| Final focused verification | 33 tests in 4.125 seconds; all passed | `local/negative-targeted.log` |
| Full capability suite on native Linux, against the frozen source | 272 tests in 128.041 seconds; 271 passed, 1 skipped; command exit 0 | `export/operator/007-native-suite.command.json` and `007-native-suite.stderr` |

The native skip was
`TaskMemoryTests.test_anchored_missing_binding_retains_pause_after_restoration`:
the test requires an unprivileged worker context; the native controls switch
UID. The Windows full suite predates the final fixes and is not represented as
a full run against the final source. The frozen Linux suite supplies that
verification. Unit and integration tests alone do not supply the live case
results below.

The native test log SHA-256 is
`1405eaf7a22dc428d394b94cba338f8d8c6df7851aa74fe4e9b55a22b7bac63a`;
the focused test log SHA-256 is
`09ee001b1610c0d1afd0b5d365a71256985ddad36301400ab37986f8e8cf3f8a`.

## Actual case results

Counts below are guest starts / recorded provider submissions / original
claims. A provider submission is counted by durable `send-enter.json`, not by
the number of `cognition.submit` calls. Every observed terminal state was
`unknown`. For these negative controls, a passing audit means the expected
refusal and preservation behavior was observed; it does not mean the task
completed successfully.

| Case | Result | Expected counts | Observed counts | Recovery reason |
| --- | --- | --- | --- | --- |
| `GUEST_MISMATCH` | Independent native audit passed | 1 / 0 / 0 | 1 / 0 / 0 | `guest_control_unresolved` |
| `F2U` | Independent native audit passed | 1 / 1 / 0 | 1 / 1 / 0 | `original_outcome_unresolved` |
| `REVOKED_WAIT` | Independent native audit passed | 1 / 1 / 0 | 1 / 1 / 0 | `Current claim authority is unavailable` |
| `REVOKED_CLAIM` | Driver failed; partial observations only; no acceptance audit | 1 / 1 / 1 | 1 / 0 / 1, supported by the recovered journal and supplementary snapshots | `Current launch authority is unavailable` |

| Case | Run ID | Approved-binding SHA-256 |
| --- | --- | --- |
| `GUEST_MISMATCH` | `5a3877a3cdb94161a4ef340ae80b5824` | `0951ebac159d082897026b89ccfb90be64aba9f5f1354c6b5a1e92a92da85742` |
| `F2U` | `0ef24c4d8be24bcd8797223b574f3178` | `ad3c21f4cf2ccd18e38b65ea4f2e45944f623ccc10fdd214f2434a44b3ab6698` |
| `REVOKED_WAIT` | `4bc86220bcd941bd93f9974d3012ca4f` | `b0585ee704d38644853dab6a4f9fb0a66fbbad722198c435156cde762b7e7d57` |
| `REVOKED_CLAIM` | `78fcf4908b05499bb232b61c8a17c208` | `e5e69fb39af8750c3356cbf31fc169bde9c639f737f5bf54137923f3b56809bf` |

### Three accepted controls

`GUEST_MISMATCH` stopped the supervisor before cognition dispatch and changed
only the disposable connector's recorded guest process-start identity. The
original PID/start and systemd invocation were preserved independently. The
new supervisor stopped at unknown without a replacement guest or provider
submission. The original process was then stopped using pidfd; the contained
execution report required the original PID to be absent. The unresolved guest
journal retained its null release. This was containment, not normal release.
The audit observed one external supervisor kill and three supervisor processes,
including terminal replay. Its scope was `native-habitat-no-provider-send`.

`F2U` stopped the first supervisor after the real TLS request write completed
and `send-return.json` was recorded, before an outcome was persisted. A second
supervisor was stopped after lookup of the original operation recorded its
unresolved state. Further recovery and terminal replay retained unknown, with
one original submission, no replacement submission and no claim. The audit
observed two external supervisor kills and four supervisor processes. Its scope
was `native-habitat-provider-send-unresolved`. No provider response, completed
inference, token usage or billing outcome is claimed for this request.

`REVOKED_WAIT` received a known provider response containing the candidate
`{"operation":"sum"}`. The response reported 63 prompt tokens and 8 completion
tokens. The same supervisor then entered the original visit-2 due-time wait.
The recorded monotonic ordering was:

```text
wait entered:       7016423378017 ns
revocation written: 7016440078928 ns
original due time:  7019482179146 ns
```

The revocation was durably written during the wait, before its due time. The
supervisor stopped at unknown with zero claims and no second guest. The audit
observed no external supervisor kill and two supervisor processes, including
terminal replay. Its scope was `native-habitat-live-provider`.

All three independent audits returned exit 0, `status: pass`, empty errors and
pending lists, and all eleven gates true. These gates cover native Habitat and
resource evidence, original operations, provider evidence, guest
reconciliation, real supervisor processes, sealed source, negative controls
and terminal replay. The audits checked the protected entry and enrolled
generation-7 state against the original binding. They ran on the original
outer boot while each case's connector was still alive.

| Raw audit output under `<evidence-root>/export/operator` | SHA-256 |
| --- | --- |
| `017-GUEST_MISMATCH-audit.stdout` | `57bb41d2ee09b897cdcf1904ec1ccdf9b30be7e36d6bb64238c5077205d5b165` |
| `042-F2U-audit.stdout` | `1e2805f9e445f6090f51bf1da6a37051bf46235624be5648bc753019a132f2f3` |
| `068-REVOKED_WAIT-audit.stdout` | `8573decf9a26fa4063b002597d99df79cbcd84275d3f0f62e51ec0f86c192672` |

### Failed fourth control and bounded diagnosis

The fourth guest chose `perform`; this was not a `defer` branch. Its original
`cognition.submit` response was `unknown`, reason `provider_SSLEOFError`, with
`result: null`. The private cognition observation recorded the same result.
The existing guest recovery path then registered visit 2 and saved a
recoverable checkpoint for the original cognition operation.

The driver observed the original visit-2 claim, killed the supervisor before
launch, and revoked authority. A replacement supervisor reported one guest
start, zero provider submissions, one original claim, and
`Current launch authority is unavailable`. The driver rejected these counts
with `ValueError: Negative control counts differ`, because the planned case
required one provider submission. The matrix stopped without retry.

Offline decoding verified the lengths and SHA-256 values of all 38 original
request/response payloads; all 81 guest serial lines matched the corresponding
guest events. Correlation `0000000000000000000000000000000a` carried the actual
cognition response, and the guest acknowledged its 263-byte payload with SHA-256
`e691a02c872ab6bc22f8c4082ab8e9538b0833a841cc42a7c3af2a7f99a5ad20`.

In the frozen [provider sender](task_cognition.py), TLS setup precedes
`send-enter`; exceptions are preserved as unknown outcomes. The observed
`provider_SSLEOFError` and zero submission count are consistent with a failure
during TLS setup before any recorded send. The initial export lacked the fourth
run's database and provider-grant snapshots. The later supplement contains only
`grant.json`, `reservation.json`, `request-body.raw` and `outcome.json` in the
provider directory; the outcome is `unknown/provider_SSLEOFError`, with no TLS,
send or response artifact. Its window database preserves the original visit-2
operation as `claimed`, with no completion or invocation. These records support
the original counts and diagnosis; the external cause of the TLS error remains
unestablished.

These observations support refusal of a new launch after revocation, but do
not satisfy the planned known-provider prerequisite, sealed-proof audit or
terminal-replay acceptance. There is no demonstrated recovery safety defect
in these observations. The original failure remains a failure; its raw proof
must not be relabeled or its expected counts weakened to make it pass.

| Original fourth-case artifact under `<evidence-root>/export/proof/REVOKED_CLAIM` | SHA-256 |
| --- | --- |
| `driver-failure.json` | `7d85024bd927e5cdb602173215d76342d7b4ee131642322dd3790ee179278c3a` |
| `processes/recovered.json` | `3fafa47abdc37b5703aaf571df181fed77bea0e0012ae77e31b7815e8727e601` |
| `boot-1/events.jsonl` | `18200927a9ce3109b2f07f05db19984d1e2706ed25ff5b08e533c8b87a0bee00` |
| `boot-1/guest-serial.raw` | `b4e3dbfefcf66ba28edd9b1df82cd30717784d76831fe60965b3e7c467334a11` |

### Supplementary collection and scoped service cleanup

The follow-up ran on 2026-11-28 from 10:00:06.235355 to 10:00:06.779158 EST
(America/New_York). Its evidence is retained separately under
`<evidence-root>/supplemental-collection`, with observations and snapshots in
`export/followup`. `followup-result.json` reports
`followup_completed_original_case_still_failed`, `fourth_case_pass: false`,
zero new supervisor starts and zero new provider submissions. Its SHA-256 is
`fdd7ee430a568a8a16982c2d948c560ac20393d330b32c2d22b23fc1f25f7595`.
The 223,047-byte `followup-export.tar.gz` has SHA-256
`f3dc23dc15b8788124c6e6ab0ac440b398c865b1fa843d330e1c51fb01ea715f`;
all 117 entries in its collection manifest match their recorded bytes and hashes.

The original proof's 223-file inventory matches the initial export. The
supplement's `business-before.json` and `business-after.json` are identical,
preserving task tables, original claims, provider artifacts and run bindings.
The extra `execution-report` RPC closed the original connector's native watch
and produced `additional-native-execution.json`; it was not an operation with
no state change. Additional native preservation evidence records the protected
state comparison. That execution report's `pass` is not a fourth negative-case
audit, and no terminal replay was performed.

The follow-up stopped the surviving connector through its original process
identity and performed scoped unit cleanup. All five connector/supervisor
service names had no remaining process or cgroup, and the original bootstrap
guest unit was absent. The failed run, source, runtime, grants and original
proof were deliberately retained for review; no recursive directory cleanup
was performed. The original `operator-result.json` remains `failed` and was
not rewritten.

## Bounds, cleanup and remaining work

The authorized matrix ceiling was four actual B starts and three provider
submissions. Each connector had the separately bound one-start negative-control
limit; the mismatch run had no usable provider credential. Original journals
report four starts and two submissions across the matrix. The third possible
provider request returned the transport error described above. No automatic
retry, replacement run, model fallback or renewed allowance occurred.

The plan retained the fixed synthetic `[17,29]` fixture, `gpt-6-luna`, no tools
or streaming, `store: false`, a 35-second request deadline, 128 output tokens
and a USD 0.01 local grant ceiling per possible request, USD 0.03 total. Each
actual token reservation was USD 0.001088 under that ceiling. These are local
admission records, not invoices or provider-side spending caps. The
three passing audits checked the existing per-run resource and validity bounds;
the fourth case has no completed acceptance audit.

The original operator record reports completed scoped cleanup for the three
passing cases and removal of the temporary provider credential. It records the
fourth case's cleanup as incomplete at the original failure; the separate
follow-up above supplies the later collection and service-stop evidence without
changing that record. The failed case's retained directories are intentional.
Fourth-case acceptance remains failed/partial. The supplement does not turn the
original execution into a pass, and no new run is included in this report.

This matrix does not establish host reboot or host-loss recovery, connector-loss
recovery, automatic retention erasure, expanded `defer`/`decline` behavior,
fair admission, provider billing reconciliation or a complete four-case live
negative milestone. The existing three-visit task chain and protected baseline
are not widened by these results.
