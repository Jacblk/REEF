# Member-memory local acceptance

This record covers the sixth milestone of the accepted member-memory continuity
plan. The implementation baseline is
`329f4351e4af9cdd3fcc23c96687768d16e89824`; historical results remain unchanged.
All records and credentials are synthetic. Provider transports and QEMU execution
are replaced by local fixtures. Child-process fault tests use real process exits
and reopen the retained local stores in a new process or the parent process.

## Acceptance matrix

| Boundary | Evidence | Observation |
| --- | --- | --- |
| Complete Core flow | [Integrated acceptance](../tests/core/test_memory_acceptance.py) | Separate save, adoption and selection; completed turn; Core reopen; provider switch; on-demand read; compaction; source invalidation; hold; independent repair; explicit resume |
| Memory write and lost reply | [Core process failures](../tests/core/test_memory_process.py) | Exit before commit or after commit without a caller reply; original receipt and current head observed separately, including a later adopted revision |
| Normal binding and lost reply | [Core process failures](../tests/core/test_memory_process.py) | Exit at the public BrainManager's final authorization before mutation, or after Core binding commits before the caller receives its reply; original receipt recovery never repeats a transition or restores an obsolete route |
| Saved summary and invalidation | [Harness process failures](../tests/brains/test_memory_process.py) | Exit with a saved or installed summary, then change eligibility before recovery; retained evidence cannot re-enter actual model input |
| Pending effect and hold | [Harness process failures](../tests/brains/test_memory_process.py) | Recover the original effect before holding; unavailable original proof remains unknown without replacement dispatch |
| Held model repair | [Harness process failures](../tests/brains/test_memory_process.py) | Exit around repair preparation and committed reply loss; preserve original task, cumulative limits and explicit resume |
| Source changes versus admission | [Actual request admission](../tests/core/test_memory_admission.py) | Readability and recipient revocation before final admission prevent the old payload; changes after admission do not cancel an admitted request |
| Old-generation writes versus binding | [Generation ordering](../tests/core/test_memory_generation.py) | Both lock orders preserve the authoritative generation; an old writer cannot commit after a new binding is admitted |

The integration fixture inspects actual OpenAI and DeepSeek serialized request
bodies through substituted transports. Harness process tests inspect admitted
fixture inputs and public journal observations. These are distinct observation
boundaries; neither constitutes a live provider run. Original receipts describe
their original effects, while separate reads establish current adoption, head,
route and task state. Retained old journals remain evidence, not a fallback source
for eligible model context.

## Observed checks

The integrated run used Python 3.14.7 on Windows. No runtime implementation
change was required by this milestone; it adds four test/fixture files and
updates four documentation files.

| Check | Observed result | Scope |
| --- | --- | --- |
| New combined acceptance tests | PASS: 10 tests, 10.639 seconds, no skips | Includes 13 real child-process exits across the listed boundaries |
| Core discovery | 572 unique test IDs; all 10 new tests included | Discovery only |
| Full discovery | 1,266 unique test IDs; all 10 new tests included | Discovery only |
| Complete local suite | PASS: 1,266 run; 1,230 passed; 36 skipped; zero failures, errors or expected failures | Four disjoint shards; exact union equals the full discovery list, with no duplicate IDs |
| Repository validation | PASS: 17 required files; 312 source blobs; 285 migration targets; 50 Markdown files; 416 links; 351 Python files | Structure, provenance, links and module boundaries |
| Frozen verification inputs | 412 files unchanged before and after the full run | Exact inventory identity below |
| Standards review | No actionable findings | Documented standards and maintainability |
| Spec review | No actionable findings | Accepted sixth-milestone requirements and evidence limits |

The full run partitions the actual discovered unittest cases, sorted by test ID,
by index modulo four. Each shard uses the existing `tools/run_tests.py` result
runner and keeps module-skip cases. Shards ran 317, 317, 316 and 316 tests in
404.760, 420.426, 424.815 and 324.304 seconds respectively. These concurrent
durations are not summed into a wall-clock claim. The reproduction command below
runs the same complete suite without partitioning.

All 36 skips retain their platform boundaries:

| Requirement reported by the skipped tests | Count |
| --- | --- |
| POSIX ancestor replacement protection | 1 |
| POSIX ownership and mode protection | 1 |
| Unix file ownership and a distinct unprivileged reader | 3 |
| Real Unix ownership and fresh unprivileged workers | 3 |
| Unix root provisioner and a separate unprivileged account | 1 |
| POSIX guest shell | 10 |
| Linux clone ownership | 3 |
| Linux root and actual unprivileged UID/GID workers | 4 |
| Linux root and actual unprivileged storage accounts | 3 |
| Linux root and actual unprivileged rule readers | 2 |
| Linux root and actual unprivileged policy peers | 1 |
| Linux Habitat runtime imports (one module-skip case) | 1 |
| Linux AF_UNIX peer credentials and a dropped service identity | 1 |
| UNIX peer credential observations | 1 |
| Actual native POSIX worker identity | 1 |

## Verified input identity

The executable-source and fixture inventory contains 412 files. Its SHA-256 is
`f573ce912e9f79d84a94c25240768225effbd35d0e40e05eead60736a088b6b8`.
The inventory covers existing files reported by
`git ls-files --cached --others --exclude-standard -z` under `reef`, `experiments`,
`verification`, `tests` and `tools`. Each repository-relative path maps to the
SHA-256 of its exact bytes. The aggregate hashes that mapping serialized as
UTF-8 JSON with sorted keys and compact separators (`(',', ':')`). Documentation
outside those input roots is validated separately after recording the results.

## Reproduction

Run from the repository root:

```sh
python -B -m unittest tests.core.test_memory_acceptance tests.core.test_memory_process tests.brains.test_memory_process
python -B tools/run_tests.py --suite core --list
python -B tools/run_tests.py --suite all --list
python -I -B tools/verify_repository.py
python -B tools/run_tests.py --report <OUTPUT_PATH>
```

GitHub Actions also runs the repository checker and the full test runner on
pull requests and pushes to `main`. See
[development](development.md#current-commands).

Use a task-owned report path. Discovery proves inclusion, not passing behavior.
Focused checks are part of the full suite and must not be added to its totals.

## Evidence limits

Local process exit is not host reboot, power loss or storage failure. The tests do
not establish native QEMU isolation, real-provider authentication or compatibility,
independent verification of real source material, complete information-flow
tracking, migration of old journals or physical erasure. Windows skips retain
their Linux/POSIX requirements. Ordinary member memory remains disabled by default;
this acceptance does not provision live profiles or expand synthetic-data limits.
