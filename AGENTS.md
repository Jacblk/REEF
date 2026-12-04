# REEF

REEF is a bounded research prototype of autonomous members, controlled execution habitats, capability access, resource limits, and recovery. `main` holds the runnable Python tree: core orchestration plus capabilities, members, memories, brains, and habitats. Historical experiments and a green local suite do not establish general autonomy, live provider support, or a production deployment. D01–D10 design history stays on `design`; this tree implements accepted contracts only.

## Layout

| Path | Role |
| --- | --- |
| `reef/capabilities/` | Authorized discovery, execution, and original-operation lookup |
| `reef/members/` | Durable registration and one fixed local first activity |
| `reef/memories/` | Synthetic immutable revisions, adoption, disclosure, and receipts |
| `reef/brains/` | Member-bound connections, durable turns, budgets, and preparation holds |
| `reef/habitats/` | Per-member QEMU allocation and original-runtime observation |
| `reef/core/` | OAuth ownership, orchestration, guest-tool mediation, model switching, memory repair |
| `reef/_foundation.py` | Private canonical JSON, hashing, and safe-directory helpers |
| `experiments/task_lifecycle/` | Integrated task, Habitat, messaging, and recovery experiments |
| `experiments/legacy/` | Earlier cognition, rest, private-window, Habitat-cycle, and D05 profiles still referenced |
| `experiments/support/` | Active image and Habitat helpers (`g2b/`, `g2c/`) |
| `verification/task_lifecycle/` | Independent, read-only proof auditors |
| `tests/` | `unittest` modules mirroring those trees, plus `tests/tools/` |
| `tools/` | Repository checker, test runner, and the separate Laya CPU deployment |
| `docs/` | Current architecture, contracts, development, and validation. `docs/provenance/` pins design blobs |
| `pyproject.toml` | Installs only the `reef` package, version `0.1.0` |

Public imports are `reef.capabilities`, `reef.members`, `reef.memories`, `reef.brains`, `reef.habitats`, and `reef.core`. `contracts.py` exists for capabilities, memories, brains, and habitats. Members and core publish through `__init__.py` only. `_impl` and `_foundation` are private. The old `prototypes` paths are retired; there is no compatibility package.

## Environment

Python >= 3.11 (`requires-python` in `pyproject.toml`). CI runs 3.11 and 3.14. `reef/` imports only the standard library. Do not add runtime dependencies to `reef/` or to `pyproject.toml` `dependencies`. Installing the package is optional (`python -m pip install -e .`); the commands below run from the checkout. Experiments, verification, tests, tools, and docs are not installed with the package.

`tools/laya-cpu.requirements.txt` is a separate hash-locked CPython 3.14 / Linux x86_64 deployment, including a platform-specific torch wheel. Install it with `pip install --require-hashes` into its own environment. It is not a package extra. CI does not install it.

BusyBox and QEMU are optional system tools, not Python dependencies:

- Pull-request and `main` CI do not install BusyBox. Guest-shell tests live in the archive suite. They call `sha256sum`, `base64`, and `awk`, and some scripts use `/bin/busybox`. Those tests do not skip when BusyBox is missing; they fail. The weekly archive job installs `busybox-static`. `tests/experiments/task_lifecycle/test_connector_transport.py` and `tests/verification/task_lifecycle/test_verify_connector_loss.py` skip only when `REEF_INDEX_BUSYBOX`, `bash`, and `sh` are all absent.
- CI does not install QEMU or KVM. `tests/habitats/` substitutes a driver and does not launch a VM. `LinuxQemuDriver.launch` raises `ValueError` unless the caller is non-root on Linux with `/dev/kvm` and `qemu-system-x86_64` (`mkfs.ext4` formats disks). That is a runtime refusal, not a unittest skip.
- Cases that need root, Windows, or another missing tool skip themselves. CI does not add a second skip list. A green run still leaves those cases unexercised.

The default checker does not read `design`. A shallow clone of `main` can run it as written in [Verify](#verify). Design-blob hashing is the `--provenance` flag. That run needs the preservation branch:

```sh
git fetch origin refs/heads/design:refs/remotes/origin/design
python -I -B tools/verify_repository.py --provenance
```

`--provenance` also runs the experiment source-layout seal. `experiments/source-layout.json` stays as recorded. A product edit under `reef/` or `tests/` does not rewrite that marker. Do not point a `docs/provenance/design-sources.json` entry at a newer design commit just to make the provenance check pass. Baseline `3f675ba3b66ee49dee3c00269505ad67c2400ca8` must stay an ancestor of `design`.

## Verify

From the repository root, the pull-request and `main` jobs in `.github/workflows/ci.yml` run:

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

The checker default is structural: required files, retired trees, Markdown links, and import direction. It does not hash design blobs.

`tools/run_tests.py` takes no test-file argument. The default suite is `product` (tests for the `reef` packages plus `tests/tools`). `--suite archive` runs `tests/experiments/legacy`, `tests/experiments/task_lifecycle`, and `tests/verification`. `--suite all` runs every test. Existing names still select their trees: `core`, `experiments`, `verification`, and `repository`. `--list` prints ids, `--verbose` raises runner verbosity, and `--report PATH` writes JSON.

The Monday 07:00 UTC archive job, and a manual `workflow_dispatch`, run the full gate:

```sh
python -I -B tools/verify_repository.py --provenance
python -B tools/run_tests.py --suite all
```

One module, from the same root:

```sh
python -B -m unittest tests.core.test_runtime
python -B -m unittest discover -s tests/capabilities -t .
```

`core` is an offline group (capabilities, members, memories, brains, habitats, core). It does not boot a VM or call a provider. Local success is not permission for a native run or provider spend.

## Branches

`main` is the integration branch. `design` is the D01–D10 archive (discussions, manifests, historical evidence). Never merge or rebase `design` onto `main` or onto an implementation branch, and do not merge main's archive removal into `design`. The checker rejects a restored `REEF_Design_Documents/` or `prototypes/` tree. Move one accepted conclusion onto a small branch from current `main`, and record the exact design commit. Send findings back on a branch from `design` that links a fixed main commit.

`capabilities`, `members`, `brains`, `experiments`, and `verification` are ownership branches of the full tree, not partial checkouts. Documented rule: sync them with `main` before new work, integrate with ancestry-preserving merges, then merge `main` back. Do not squash or repeatedly cherry-pick between these long-lived branches. When this file was added, `capabilities`, `members`, `brains`, and `verification` all pointed at `7bab2d5` (`main` before `pyproject.toml`) and had no commits `main` lacked. `experiments` was that base plus `experiments/subscription_allowance/PLAN.md` (`b261469`) and a merge of the previous `main`. Resync before using one of those tips as a base.

## Workflow

Create a new branch from current `main`. Open a pull request. Merge only after CI is green on Python 3.11 and 3.14 (both commands above). Do not push directly to `main`. Do not force-push.

## Conventions and invariants

- Modules and tests use snake_case. Tests live in `tests/<area>/test_*.py` as `unittest.TestCase` methods named `test_*`. Helpers that must stay out of discovery use a leading underscore (`tests/brains/_acp_fixture.py`). A focused test may import the `_impl` of the module it tests. Other code uses the public package.
- State directories are created with `mode=0o700` (member registry and `private/`, memory store, brain harness, habitat manager, core profile, OAuth). Private files are `0o600`, created with `O_EXCL` or `open("xb")`. `reef._foundation.safe_directory` rejects symlinks and non-canonical paths.
- Mutating capability commands require a 32-character lowercase hex `operation_id` (`reef/capabilities/_impl/session.py`). Status is `known`, `unknown`, or `rejected`. `unknown` does not authorize a replacement operation.
- `tools/verify_repository.py` enforces import direction: capabilities stay on the stdlib and their own package; members do not import brains; modules other than core do not import core; `reef` does not import `experiments`, `verification`, or `tests`; auditors use the stdlib and other auditors only; experiments do not import `verification` or `tests`. Do not import another module's `_impl`, and do not import `reef._foundation` from outside `reef` and `tests`.
- Do not rewrite historical manifests, verdicts, or source digests. Keep credentials, `.env`, and the ignored stores (`.reef-members-local/`, `.reef-brains-local/`, `.reef-core-local/`, `.reef-legacy-cache/`) out of git. OAuth material stays on the core host and must not enter a guest image, disk, or tool channel.
- Synthetic member memory stays disabled unless a profile is explicitly provisioned. A fixture PASS does not widen that run's fault model.

Operator CLIs: `python -B -m reef.members`, `python -B -m reef.brains`, `python -B -m reef.brains.agent`, `python -B -m reef.core`.
