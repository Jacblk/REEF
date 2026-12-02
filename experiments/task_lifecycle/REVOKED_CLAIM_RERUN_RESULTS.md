# Single authorized REVOKED_CLAIM rerun

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/REVOKED_CLAIM_RERUN_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

Status: **passed**. This fresh `REVOKED_CLAIM` execution passed all eleven
independent native audit gates and completed scoped cleanup. The observed task
state was `unknown`, as required by this negative control; the audit pass does
not mean the task completed successfully.

The user separately authorized TLS diagnosis and one fresh `REVOKED_CLAIM`
execution. This is not an automatic retry of the original operation or a
reopening of its consumed allowance. The original
[negative-control matrix](NATIVE_NEGATIVE_RESULTS.md) retains three passes and
one failed/partial case; its original evidence and acceptance result remain
unchanged. The [recovery contract](RECOVERY_SPEC.md) and original strict
`REVOKED_CLAIM` criteria in the [plan](NATIVE_NEGATIVE_PLAN.md) still apply.
Together with the original three passes, this result completes coverage of the
four negative-control types across two separately authorized executions. The
original four-case matrix remains failed.

## New execution identity

The independent operator authorization reference is
`native-negative-revoked-claim-5a58bd02f0b64127a90c707fe98d8d83`.
The unchanged runtime retains compatibility labels:
`native-negative-validation-2026-11-28` in the CLI/negative-control record and
`user-authorized-ssh-model-recovery-2026-11-25` in the provider grant. These
labels do not supply new authority. `export/operator/authorization.json`
separately binds this new authorization to the fresh identifiers and frozen
source; no historical grant was reused.

| Binding | Identifier |
| --- | --- |
| Matrix | `5a58bd02f0b64127a90c707fe98d8d83` |
| Run | `4c0050ecdc2b40e6828017a4836661c0` |
| Task | `bd5d29d276254cbeb8321a6451610ee8` |
| Bootstrap grant | `1633d08539a2475ea4fbf7ad23dc2ac1` |
| Provider grant | `916ea320875c443da5b774bff97f02cb` |

The operator interval, including the full suite and cleanup, was 2026-11-28
23:10:49.872040 through 23:13:24.959708 Asia/Shanghai (UTC+08:00), equivalent
to 10:10:49.872040 through 10:13:24.959708 EST in America/New_York. The outer
boot remained `d0338f86-92ae-4ac6-91cd-a386d9877338`. The independently supplied
approved-binding SHA-256 was
`89431a2bcf686ba3941ebba14f7d2ea18e9a428feaf25316a5e129b608cbc3bf`.

The frozen source contains **207 files**, with inventory digest
`e67b89aa8b85f1ed2e25f017e7eb9141ad302c460a93c0f00bd9c05a496b6088`.
The source-manifest file SHA-256 is
`b4a26dfe229da26782c9e22e8135fdc2dc993b3758aca96c434c05ccc4636f72`;
the source archive SHA-256 is
`f5c788576f431740c441219ebbc576e2cae3ad510dcb1cfe7491f2435134765b`.
Comparison with the original frozen inventory shows only the updated plan and
added original-results document. Runtime, driver, auditor and test bytes are
unchanged. No TLS fallback, runtime retry or acceptance relaxation was added.

After validation, a publication cleanup removed one trailing blank line from
the local auditor. Its Python AST, including source locations, remained
identical. The retained native proof stays bound to the frozen bytes above.

`<rerun-evidence-root>` denotes this execution's separately retained evidence
directory. Diagnostic and source artifacts are retained in `local/`, operator
outputs in `export/operator/`, and the sealed native proof in
`export/proof/REVOKED_CLAIM/`. No machine-specific paths or selected endpoint
addresses are reproduced here.

## Diagnosis before execution

The original failed case had a durable reservation, request body and
`unknown/provider_SSLEOFError` outcome, with no `tls`, `send-enter`,
`send-return` or response artifact. The sender's first TLS observation follows
`wrap_socket`; the retained signature is consistent with a handshake-stage
failure before a recorded submission. It does not identify the external cause.

An isolated, substituted transport exercise covered five branches: handshake
EOF, certificate verification failure, send EOF, response EOF and success. The
handshake EOF branch reproduced the original four-file signature. Send and
response failures retained their earlier TLS/send evidence; certificate
verification retained a distinct exception type. Each branch reused its
original outcome on a repeated operation. The exercise used dummy credentials,
no real sockets and no HTTP requests. It did not reproduce the historical
external failure. The diagnostic record is `local/diagnosis.json`, SHA-256
`15ed03c83a0cfb0f37567089d4acf086988e8769c913094dbd532866cbfdc7d6`.

Eight unauthenticated TLS probes succeeded through the current default
certificate-verifying path to `api.openai.com`. They used the provider sender's
TLS context and SNI configuration, with a five-second connection timeout, and
sent **zero HTTP or model requests**. All negotiated TLS 1.3 and reported the
same certificate SHA-256:
`2270f63dd2b8877cc70781a9744b5da61fd5eacd1f44f00790764a9908249173`.
Recorded elapsed times ranged from 1,995.099 to 3,844.042 milliseconds.

The probe interval was approximately 2026-11-28 23:06:10 through 23:06:36
Asia/Shanghai (UTC+08:00), equivalent to 10:06:10 through 10:06:36 EST in
America/New_York. The raw timestamps remain unchanged in
`local/tls-probe-baseline.jsonl`, SHA-256
`950aab9cdea2fca5b38163d81868395002922c4e0df2ed27359b78ee6ed6f9c5`.
Historical timestamps in the original results document remain in their
original New York presentation.

These probes establish current TLS reachability only. They neither establish
HTTP/API success nor show that the unknown external cause was repaired. The
fresh run exercised the unchanged real provider path under its original
35-second request deadline.

## Bounds and required acceptance

This authorization permitted one fresh B start and at most one provider
submission; both counts were one. The new grant retained the USD 0.01 spending
limit and the existing 4,096-input/128-output token bounds. Its recorded
reservation was 1,088,000 nanodollars, or USD 0.001088, under the existing rate
profile. These are local admission values, not a provider invoice. There was
no automatic retry, replacement run, fallback or reuse of the original failed
grant.

Acceptance requires one guest start, one completed and evidenced provider
exchange, one original visit-2 claim, and no second guest. The original claim
must remain consumed after the supervisor is killed and authority is revoked.
Recovery must end at `unknown` with `Current launch authority is unavailable`.
Raw provider, guest and private-memory observations must agree. Terminal replay
must leave the effects unchanged, followed by the original five-second quiet
observation. The independent auditor must pass all eleven gates on the original
outer boot while the original connector remains alive. Cleanup follows audit.

Across the original matrix and this new execution, the records show five B
starts, three provider submissions and four consumed reservations, including
the original pre-send failure. The four consumed grants' caps total USD 0.04; the computed
reservations total USD 0.004352. Neither figure establishes provider charges,
and the original matrix's bounds have not been retroactively changed.

## Observed execution and independent acceptance

The frozen-source Linux suite ran **272 tests in 127.910 seconds: 271 passed
and one skipped**, with command exit 0. The skipped test was
`TaskMemoryTests.test_anchored_missing_binding_retains_pause_after_restoration`,
whose unprivileged-worker contract does not apply to the root suite caller;
native controls switch UID. The exact output is
`export/operator/006-native-suite.stderr`.

After the suite, one additional unauthenticated TLS preflight passed in
3,004.570 milliseconds with TLS 1.3 and the same certificate digest as the
eight baseline probes. It sent zero HTTP requests. Its separate record is
`export/operator/013-unauthenticated-tls-preflight.stdout`: nine diagnostic
handshakes in total, followed by the single authorized model request.

That request produced HTTP 200 and a known `gpt-6-luna` candidate
`{"operation":"sum"}`. The raw response reports 63 prompt tokens, 8 completion
tokens and 71 total tokens. All ten original provider artifacts were retained;
the independent audit tied their request, response, usage and provenance to the
original cognition operation, guest response and private-memory observation.
The candidate was a proposed operation only. B2 never started, so this control
does not demonstrate the sum computation or the complete three-visit task chain.

The first guest completed its recoverable visit and was normally released.
The original visit-2 operation `aa19e7ebe8d454389778eff62bb4e12a` was claimed
inside its window. The raw window database records these monotonic times:

```text
due:     8522430846607 ns
claim:   8522440422852 ns
expires: 8702430846607 ns
```

The supervisor was externally killed at `after-claim:2`; authority was then
revoked before the replacement supervisor started. The final window remained
`claimed`, with null completion and invocation. The supervisor's visit-2 row
retained the same claim and launch operation, with null outcome and release.
Only the original guest existed. Recovery returned
`Current launch authority is unavailable`, preserving `unknown`.

The audit observed **one guest start, one provider submission, one original
claim, three supervisor processes and one external kill**. There was one
request message and six private task records, with no downstream result or
acknowledgement. Terminal replay left the captured effect inventory unchanged;
the five-second quiet observation then completed. The audit ran before the
original connector stopped, returned exit 0 and `status: pass`, and reported
all eleven gates true with empty errors and pending lists. Its scope is
`native-habitat-live-provider`.

## Cleanup and retained evidence

After audit, the operator stopped the connector and cleared only this run's
scoped transient units. Final recorded states were inactive/not-found with
`MainPID=0`; the original guest and execution cgroups were absent. The new
disposable runtime and source directories were removed, and the temporary
provider credential was removed. The run records, sealed proof and grants were
retained. This cleanup did not remove the original failed run or its separately
retained diagnostic material.

The exported archive is **1,027,184 bytes**. Its SHA-256 matches the operator
record. All 364 collected file entries match their recorded byte counts and
hashes; the sealed proof's 253 members also match exactly. These local copy
checks do not create another native audit.

| Artifact under `<rerun-evidence-root>` | SHA-256 |
| --- | --- |
| `operator-result.json` | `c554941092c6cc7ceff906f98cd952f235abf0de7bba1bd8f038bdbdf189cadb` |
| `negative-export.tar.gz` | `3ab9f44a44ba179ecf04325c0cfa834834c4a180d21fe57b96d06011ced6eca5` |
| `export/operator/006-native-suite.stderr` | `b0dd23a4302ce9042f3c09e7bd0a554b44506913288d2b12aa13cd5916be0ddd` |
| `export/operator/016-REVOKED_CLAIM-audit.stdout` | `85b7fb1824c176e6690f7dade4e65000c768dae5c171c562070a14a1e818bf32` |

The four requested negative-control types now have passing native evidence
across the original and fresh executions. This does not convert the historical
failed case into a pass, establish the external TLS root cause, or demonstrate
a runtime repair: runtime bytes did not change. Host reboot/loss recovery,
connector-loss recovery, retention erasure and provider billing reconciliation
remain outside this result.
