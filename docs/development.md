# Development and branch workflow

Commands below run from the repository root with Python 3.11 or later. The local
implementation uses the standard library. Native Linux/KVM experiments and real
provider runs have separate dependencies, environment bindings and authorization;
local test success does not supply them.

## Current commands

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

GitHub Actions runs both commands on every pull request and on every push to
`main`. The workflow is [`.github/workflows/ci.yml`](../.github/workflows/ci.yml).
It uses Python 3.11, the oldest version these commands require, and Python 3.14,
the version family named in the current validation notes. The runner is an
unprivileged Linux account. It fetches the `design` branch so the repository
checker can read pinned source objects, and it installs BusyBox because the
guest-shell tests call that executable. It does not install QEMU, KVM, or the
optional CPU inference packages in `tools/laya-cpu.requirements.txt`. Tests that
already require root, Windows, or a missing tool skip themselves; the workflow
does not add a second skip list. A green check means both commands passed on
both Python versions.

The offline runner also supports `--suite core`, `experiments`, `verification`,
or `repository`; `all` is the default. `--list` lists discovered test IDs without
running them. `--report <OUTPUT_PATH>` writes a JSON result to a task-owned output
path. It does not start remote acceptance runs. For example:

```sh
python -B tools/run_tests.py --suite core
python -B tools/run_tests.py --suite repository
```

The `core` test group includes capabilities, members, memories, brains, habitats and core
orchestration. It is an offline runtime test group, not permission to boot a real
VM, contact a model provider or use a remote host.

Focused discovery commands use the same root:

```sh
python -B -m unittest discover -s tests/capabilities -t .
python -B -m unittest discover -s tests/members -t .
python -B -m unittest discover -s tests/memories -t .
python -B -m unittest discover -s tests/brains -t .
python -B -m unittest discover -s tests/habitats -t .
python -B -m unittest discover -s tests/core -t .
python -B -m unittest discover -s tests/experiments/task_lifecycle -t .
python -B -m unittest discover -s tests/verification/task_lifecycle -t .
python -B -m unittest discover -s tests/tools -t .
```

The local member CLI is `python -B -m reef.members --help`. It exposes only the
bounded member lifecycle. Real initialization, creation and activation require
an explicit task-owned store and valid operation IDs. The old `prototypes` module
paths are removed. Historical documents keep their original commands for provenance;
use this page and the current module interfaces when working on this tree.

The Codex brain operator CLI is `python -B -m reef.brains --help`. It initializes
an isolated runtime profile, guides explicit OAuth login, and executes existing
brain capability commands against an authorized member registry. Follow the
[Codex app-server guide](codex-app-server.md) for setup and evidence limits.

The Reef-owned loop has a separate operator CLI,
`python -B -m reef.brains.agent --help`. It uses Reef's direct OAuth registration,
member capability sessions and a durable local harness. See the
[agent guide](reef-agent.md) for configuration, delegated tools and recovery.

The [core/habitat architecture](core-habitats.md) assigns authentication ownership
and model execution to core and tool execution to independent member QEMU guests.
The earlier local operators remain supported profiles; they do not silently gain
VM isolation when the core modules are installed.

## Installing the reef package

[`pyproject.toml`](../pyproject.toml) at the repository root is the install
description for the `reef` package. It records the project name, version
`0.1.0`, a short description, and `requires-python` of 3.11 or later. The only
packages included are those under `reef/`. There are no required runtime
dependencies. Experiments, verification, tests, tools, and docs stay in the
checkout and are not installed with the package.

```sh
python -m venv .venv
.venv/bin/python -m pip install .
```

An editable install, `.venv/bin/python -m pip install -e .`, uses the same
metadata and leaves imports pointed at this checkout. Either install is
optional. The commands in [Current commands](#current-commands) run from the
checkout and do not require the package to be installed.

The optional CPU inference lock in `tools/laya-cpu.requirements.txt` is not a
package extra. That file is a hash-locked deployment for CPython 3.14 on Linux
x86_64, including a platform-specific torch wheel, and it is installed with
`pip install --require-hashes`. A package extra cannot carry those hashes or
that wheel, and other Python versions and platforms need their own lock. The
architecture also keeps those third-party packages outside the `reef` runtime.
Install the lock into its own environment as described in
[local decisions](local-decisions.md).

The repository checker requires named files and rejects the retired
`prototypes` and `REEF_Design_Documents` trees. It does not keep an exclusive
list of root files, so `pyproject.toml` does not need a checker change. The
provenance register and the migration map pin historical design sources. This
file is new packaging metadata, not a migrated source, so those registers stay
unchanged. The experiment source seal in
[`experiments/source-layout.json`](../experiments/source-layout.json) covers
`reef`, `experiments`, `verification`, and `tests` only.

## Source objects and preservation checks

`docs/provenance/design-sources.json` pins every referenced source to a complete
Git commit and blob identity, with its SHA-256 and byte count. The repository
checker reads Git objects without checking out or executing historical code.
A shallow checkout may omit those objects. Fetch the maintained source branch
before verification if necessary:

```sh
git fetch origin refs/heads/design:refs/remotes/origin/design
```

If the pinned commit is still absent because history is shallow, deepen the fetch
until that exact object is available. Missing objects fail verification; no
network fallback or silent skip occurs in the checker. Do not replace a pinned
commit with the latest design revision simply to make a check pass.
The checker accepts the local `design` branch or the fetched `origin/design`
reference and requires the preservation baseline to remain its ancestor.

The complete historical publication check remains `python -I -B tools/verify_publication.py`
from a separate checkout of the pinned design revision. That check verifies the
original 598-file manifest and H27 evidence dependencies at their original paths.
It is distinct from the current repository checker and does not rerun experiments.

## Long-lived branches

| Branch | Maintained scope | Integration rule |
| --- | --- | --- |
| `main` | Current runnable integration, contracts and validation | Accept independently reviewed, verified changes |
| `design` | Complete D01-D10 discussions, baseline and historical evidence | Never merge the whole branch into an implementation branch |
| `capabilities` | Capability dispatch and its tests/contracts | Start each work item from synchronized main; integrate its specific change |
| `members` | Member lifecycle and its tests/contracts | Coordinate shared capability changes before merging |
| `brains` | Connections, protocols and durable turns | Depend only on public peer interfaces |
| `experiments` | Integrated scenarios, legacy profiles and runtime support | Preserve acceptance scopes and record new source identities |
| `verification` | Independent auditors and repository verification | Keep verdict logic independent from runtime controllers |

The temporary `restructure` branch contains this migration. It is integrated
only after the relocation, dependency, source-provenance and relevant test checks
pass. It is not an additional permanent integration branch.

These branches represent ownership of work, not partial copies of the project.
The five implementation work branches retain the complete implementation tree.
Synchronize them with `main` before new work. Avoid unrelated changes on another
work branch and resolve shared contract changes on a small, explicit integration
change first. A component change includes its tests and current documentation;
it is not split into a separate long-lived documentation branch.

Integrate complete verified change sets with ancestry-preserving merges, then
merge the updated `main` back into the implementation work branches. Do not
squash or repeatedly cherry-pick between these long-lived branches. Changes that
must update several module contracts together use a temporary integration branch
and pass the combined checks before entering `main`.

`design` is different: it retains the complete archive. Do not merge or rebase
`design` onto `main`, or merge main's archive removal into design. Transfer an
accepted design conclusion through a small branch based on current main, updating
only the affected contract, provenance and implementation. Record the exact design
commit and original status. Send implementation findings back through a change
based on design, using a fixed main commit link. Unaccepted proposals stay on design.

A new source reference uses a complete commit SHA in both the GitHub link and the
source register. Verify that commit's original bytes before updating the register.
Do not rewrite historical manifests, verdicts or source digests to match current code.
The main repository checker rejects a restored design tree or compatibility
`prototypes` tree. The design publication checker rejects missing or altered
protected original evidence.

## Local hygiene

Keep credentials, private stores, machine configuration and caches ignored.
`.reef-core-local/` is reserved for ignored core profiles and task-owned live
evidence; protected authentication material must not enter guest build inputs.
Generated evidence belongs in an explicitly selected run directory, not in the
source tree by accident. Before integrating a change, review the diff, remove
only task-created temporary files and report actual checks plus platform skips.
Commits, pushes, native execution and provider spending need their applicable
explicit authorization; the branch structure does not grant it.
