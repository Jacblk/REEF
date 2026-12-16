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

[CI](../.github/workflows/ci.yml) runs both commands on pull requests and
pushes to `main` on unprivileged Linux with Python 3.11 and 3.14. The default
checker is structural. The default `product` suite covers the packages and tools.
The desktop job runs `npm ci`, type checking, tests and a build with Node 22 in
`desktop/`. See [Linux packaging](desktop-release.md) for a local installer build.

The Monday 07:00 UTC and manual archive job fetches `design`, installs
`busybox-static` and runs the additional full gate.

```sh
git fetch --no-tags origin refs/heads/design:refs/remotes/origin/design
python -I -B tools/verify_repository.py --provenance
python -B tools/run_tests.py --suite all
```

The jobs omit QEMU, KVM and the optional CPU inference packages. Tests that need
root, Windows or other unavailable tools can skip. The runner also accepts
`--suite archive`, `core`, `experiments`, `verification` and `repository`. Use
`--list` to see test IDs and `--report <OUTPUT_PATH>` to write a JSON report.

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

The local member CLI is `python -B -m reef.members`. Working `init`, `create`,
`activate`, and `lookup` commands, including the `request.json` fields, are in
the repository README. The old `prototypes` module paths are removed. Historical
documents still print those commands; do not run them.

Core habitats, documented in [core and habitats](core-habitats.md) and
[model connections and authentication](model-authentication.md), are the
core-managed path with multi-provider API-key presets, local loopback servers
(`auth_method="none"`), and optional client-managed subscriptions.

`python -B -m reef.brains.agent --help` remains a separate filesystem-only
operator CLI for the Reef-owned loop, member capability sessions and durable
local harness. See the [agent guide](reef-agent.md) for configuration,
delegated tools and recovery. External runtimes connect via `ACPBackend`.
The Codex CLI supplies individual model steps inside the Reef-owned loop.

The [core/habitat architecture](core-habitats.md) assigns credential ownership
and model execution to core and tool execution to independent member QEMU guests.
The filesystem-only agent operator remains a separate local profile; it does not
silently gain VM isolation when the core modules are installed.

## Installing the reef package

[`pyproject.toml`](../pyproject.toml) at the repository root is the install
description for the `reef` package. It records the project name, version
`0.2.2`, a short description, and `requires-python` of 3.11 or later. The only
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
checker with `--provenance` reads Git objects without checking out or executing historical code.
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

## Branches

`main` is the integration branch. `design` is a read-only archive of the D01–D10 discussions and historical evidence. Never merge `design` into `main`.

Every change starts as a short-lived branch from `main`, then a pull request, then a merge after CI is green on Python 3.11 and 3.14. Do not push directly to `main`. Do not force-push.

The branches `capabilities`, `members`, `brains`, `verification`, and `experiments` are deleted. Their tips are the annotated tags `archive/capabilities`, `archive/members`, `archive/brains`, `archive/verification`, and `archive/experiments`. `experiments/subscription_allowance/PLAN.md` lives at tag `archive/experiments`.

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
