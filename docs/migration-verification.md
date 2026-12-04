# Migration verification record

The migration baseline is `3f675ba3b66ee49dee3c00269505ad67c2400ca8`. Historical validation records are
linked from [validation scope](validation.md); their counts and source digests
are unchanged and do not certify this source layout.

## Observed checks

| Check | Observed result | Scope |
| --- | --- | --- |
| Original publication preservation | PASS | Original files were compared with the pinned Git baseline before removal from the implementation working tree; the original publication verifier also passed from the preserved baseline |
| Baseline full test discovery on Windows | 746 run; 16 errors; 23 skipped; 0 assertion failures; 569.641 seconds | The original layout has bare-module import collisions and Windows-incompatible POSIX imports/shell cases; it is not a passing baseline suite |
| Initial migrated full suite | 795 run; 6 failures; 23 errors; 34 skipped; 1083.191 seconds | Exposed isolated CLI imports, inherited environment damage from an ACP test, and repeated source-parsing overhead; this attempt failed |
| Final migrated full suite | PASS: 797 run; 763 passed; 34 skipped; 0 failures; 0 errors; 829.690 seconds | Python 3.14.7 on Windows; all local suites ran together after the fixes below |
| Migrated core tests | 110 passed | 71 brains, 27 members and 12 capability session tests; local behavior only |
| Core followed by repository checks | 132 passed in 15.702 seconds | Confirms the ACP test no longer damages the environment inherited by later Git fixtures |
| Recovery process tests | 21 passed in 329.488 seconds | Original 30-second fault-gate waits and production limits are unchanged; these tests also passed in the final full suite |
| Source layout checks | 8 passed in 3.872 seconds | Covers complete captures, source changes, missing dependencies, and public imports plus a real local worker from the frozen bundle |
| Standalone auditor entry points | 11 commands passed | Real subprocesses launched with `-I -B` from an unrelated directory; the original recovery-proof JSON and exit-code test also passed in the final full suite |
| Repository checker | PASS: 312 source blobs; 285 migration targets; 45 Markdown files; 337 links; 264 Python files | Checks pinned provenance, design ancestry, links, retired paths, public module boundaries and auditor independence |
| Original test retention | 83 files; 778 original test methods retained; none missing | Method inventory compared through the migration map against the original baseline |
| Shell syntax | 17 scripts passed `bash -n` | Syntax only; no guest script was executed by this check |
| Frozen verification input | 325 files unchanged during the final full suite | SHA-256 comparison across `reef`, `experiments`, `verification`, `tests` and `tools`, excluding bytecode caches |
| Diff whitespace | PASS for tracked edits, 285 mapped files and 47 additional files | Untracked migration targets were checked explicitly, rather than relying only on the tracked Git diff |

The complete publication preservation check covered the original 598-file
manifest, its 287 Markdown snapshots and 311 non-Markdown files, plus the H27
archive dependencies and historical links. The current check of 312 pinned
source blobs is a separate check of referenced sources, not a replacement for
that complete publication verification. The `design` reference still identifies
the exact baseline above.

## Corrections validated by the final run

- Standalone auditors establish the `verification.task_lifecycle` package context before importing sibling auditors. This preserves their isolated command-line entry points without importing runtime verdict logic.
- The ACP credential-filter test substitutes a Python environment mapping instead of clearing and rebuilding the native process environment. This preserves inherited empty Git configuration values on the observed Windows host while retaining the real child-process credential assertions.
- Source import parsing uses a bounded cache keyed by the filename and exact source bytes. Each inventory still reads current bytes, checks membership and dependencies, and computes hashes. Negative controls change content while preserving size and modification time, and remove a previously imported dependency. Both changes are still rejected. No authorization limit, recovery state machine or fault-gate timeout was relaxed.

The migration and the final corrections were reviewed for documented standards
and agreement with the approved restructuring scope. No actionable findings
remained after correction. All original business tests remain present; new
tests cover the new module, source-capture and command-entry boundaries.

## Reproduction and limits

From the repository root:

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py --report <OUTPUT_PATH>
```

GitHub Actions also runs the repository checker and the full test runner on
pull requests and pushes to `main`. That automated run is separate from the
migration results recorded above. See
[development](development.md#current-commands).

Use a task-owned output location. The final full suite includes the targeted
checks above; their counts must not be added together as independent coverage.
The 34 skips explicitly preserve platform requirements such as Linux identities,
POSIX guest execution, peer credentials and ownership. Source relocation does
not erase the failed attempts or imply that skipped behavior was exercised.

No Linux subsystem is available in this environment. No new native Habitat,
live provider, host-reboot or host-loss run was performed for the migration.
Python versions other than 3.14.7 were not exercised in this verification run.
