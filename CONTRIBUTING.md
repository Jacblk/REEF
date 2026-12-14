# Contributing to REEF

Thank you for your interest in contributing to REEF! This guide explains how to report issues, make code or documentation changes, and run the required local checks before opening a pull request.

By participating in this project, you agree to abide by our [Code of Conduct](CODE_OF_CONDUCT.md).

## Reporting Bugs and Suggesting Changes

- **Security issues:** Do **not** open a public issue. Follow the private reporting process in [SECURITY.md](SECURITY.md).
- **Bugs:** Open an issue on [GitHub Issues](https://github.com/Jacblk/REEF/issues) with your OS, Python/Node version, reproduction steps, and expected vs. actual behavior. Never include API keys, OAuth tokens, or local browser sign-in links in issue reports.
- **Feature proposals or design questions:** Open an issue first to discuss scope and alignment with [current contracts](docs/contracts.md) and [architecture](docs/architecture.md).

## Development Environment

- **Python 3.11 or later** (CI runs Python 3.11 and 3.14).
  - The `reef/` package uses **only the Python standard library**. Do not add third-party runtime dependencies to `reef/` or `pyproject.toml`.
  - Installing the package (`pip install -e .`) is optional; all repository tools run directly from the checkout root.
- **Node.js 22.12+** (only needed when working on `desktop/`).

## Branch and Pull Request Workflow

1. Fork the repository (or create a short-lived branch from current `main`).
2. Keep changes focused on a single topic.
3. Never merge the read-only `design` archive branch into `main`.
4. Use relative paths from the project root in Markdown links (no machine-local absolute paths).
5. Run the local checks listed below before opening a pull request.
6. Open a pull request against `main` with a clear description of what changed and how it was verified. CI must pass on Python 3.11, Python 3.14, and Desktop (Node 22) before merge.

## Required Local Checks

Run these from the repository root:

```sh
# 1. Repository structure, Markdown link, and import-direction check
python3 -I -B tools/verify_repository.py

# 2. Default offline product test suite
python3 -B tools/run_tests.py
```

If you modified files under `desktop/`:

```sh
cd desktop
npm ci
npm run typecheck
npm test
npm run build
```

You can also run a single test module or package while iterating:

```sh
python3 -B -m unittest tests.core.test_runtime
python3 -B -m unittest discover -s tests/capabilities -t .
```

See [docs/development.md](docs/development.md) for the full list of test suites (`product`, `archive`, `all`, `core`, `repository`, etc.) and provenance checks.

## Key Architectural Invariants

Please keep these rules in mind when contributing:

- **Import direction:** Enforced statically by `tools/verify_repository.py`.
  - `reef/capabilities` may import only the Python standard library and its own package.
  - `reef/members` must not import `reef/brains`.
  - Modules other than `reef/core` must not import `reef/core`.
  - Do not import another module's private `_impl` package, and do not import `reef._foundation` from outside `reef/` and `tests/`.
  - `reef/` must never import `experiments/`, `verification/`, or `tests/`.
- **Private state & credentials:** State directories use `0o700` permissions and private files use `0o600`. Credentials must remain strictly on the Core host and never enter guest images, guest disks, snapshots, receipts, or tool channels.
- **Idempotent mutations:** Mutating capability operations require a 32-character lowercase hex `operation_id`; an `unknown` status never authorizes automatically retrying a replacement operation.
- **Historical provenance:** Do not rewrite historical manifests, verdicts, `experiments/source-layout.json`, or `docs/provenance/design-sources.json` digests during ordinary product changes.
- **No secrets or local stores in git:** Keep `.env`, credentials, and local state directories (`.reef-*-local/`) untracked.

## Third-Party Code and Licensing

- All contributions to this repository are licensed under the [MIT License](LICENSE).
- If your change adapts or bundles third-party open-source code, document its license and copyright notice in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and ensure license compatibility.
