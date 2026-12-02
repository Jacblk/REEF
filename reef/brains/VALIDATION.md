# Unified brain connection validation

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/brains/VALIDATION.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

## Recorded scope and result

The unified brain implementation was validated on Windows with Python 3.14.7,
on top of repository baseline `94c4d5194d2806edc056e3dcbc8290aca54adff9`.
The existing regression result below was observed during the implementation
session. Publication removed an extra blank line at the end of the new package
initializer and reran the brain suite on the final source identified below.
No executable behavior or existing regression source changed; the 453-test suite
was not repeated for documentation synchronization.

| Check | Observed result |
| --- | --- |
| `prototypes/brains` discovery | 71 tests, 71 passed, no skips; 5.963 seconds on the final publication source |
| Combined `prototypes/members` and `prototypes/capabilities` discovery | 453 tests, 444 passed, 9 skipped; 546.969 seconds |
| Total of the named suites | 524 tests, 515 passed, 9 skipped |
| Python syntax and trailing-whitespace inspection | 14 new Python files passed |
| `git diff --check` | Passed |
| `tools/verify_publication.py` | Passed, with no preservation or document-link failures |
| Standards and specification reviews | Reported defects were repaired and regression-checked; no remaining actionable findings at implementation completion |

The nine skips belong to the existing regression suites; they do not establish
their skipped platform/native behaviors on Windows. These counts cover the named
suites, not every historical fixture in the repository. Raw unittest output was
observed in the development session, not retained as an independently sealed
native evidence bundle.

## What the checks establish

- Public `Session` calls cover member creation, connection binding, session
  opening, asynchronous turns, original-operation lookup and event pagination.
  API credentials and OAuth use the same protocol contract. Provider labels do
  not choose lifecycle logic.
- Real local HTTP servers exercise the Chat Completions adapter, including two
  provider configurations, explicitly local unauthenticated access, injected
  OAuth credentials, conversation history, usage, limits and uncertain outcomes.
- Real fixture subprocesses exercise ACP initialization, session creation,
  streamed output, permission exchange, cancellation and negotiated session
  loading, including a full Session-to-manager-to-ACP path.
- Credential checks cover explicit login/refresh callbacks, account-subject
  binding, serialized refresh, uncertain-exchange retention, selected-token
  process injection and reflected-token redaction.
- SQLite and external coordinator-kill checks cover reserved replay, dispatch
  ambiguity, lost completion, durable output and refusal to replace an unknown
  original operation. Concurrency, revoked authority, stale approvals, generation
  fencing, Unicode pagination and preservation of old turn results are covered.

The supported implementation is a trusted local prototype. No real vendor login,
commercial subscription entitlement, live model-provider request, local model
weights, native Habitat isolation, host-loss recovery or general autonomous tool
loop was validated by these tests. The model adapter is a bounded text-only
conversation path; the ACP adapter depends on an operator-provided runtime and
sandbox. The existing historical cognition experiments remain separate evidence.

## Source identification

The following SHA-256 identifies the 14 Python files in this change: every direct
`*.py` file in this directory plus `prototypes/capabilities/brains.py`. Documentation,
credentials, caches and local state are excluded. Each source digest normalizes
CRLF to LF; the outer digest covers the canonical manifest generated below.

```text
d99b1682e055cd6e41ec56689c5b24a54e51aa876b669d78e4734841b7c9b9e0
```

Run this Python snippet from the repository root to reproduce the source digest:

```python
from pathlib import Path
import hashlib
import json

paths = sorted(
    list(Path("prototypes/brains").glob("*.py"))
    + [Path("prototypes/capabilities/brains.py")],
    key=lambda path: path.as_posix(),
)
manifest = [
    {"path": path.as_posix(), "sha256": hashlib.sha256(
        path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()}
    for path in paths
]
encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
print(len(paths), hashlib.sha256(encoded).hexdigest())
```

## Reproduction

Run from the repository root with the prerequisites in the
[connection contract](README.md#verification):

```sh
python -B -m unittest discover -s prototypes/brains -t . -v
python -B -m unittest discover -s prototypes/members -t . -v
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
```

The 453-test combined result used the following equivalent Python runner, also
from the repository root:

```python
import sys
import unittest

suite = unittest.TestSuite()
for folder in ("prototypes/members", "prototypes/capabilities"):
    suite.addTests(unittest.TestLoader().discover(folder, top_level_dir="."))
result = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(not result.wasSuccessful())
```

These commands execute the bounded tests and publication verifier. They do not
start a real provider login, install a runtime, or authorize a live Reef run.
