# Third-Party Notices

This repository incorporates adapted standard-library modules derived from the
following third-party open-source project.

## microsoft/FreeHand

- Source: <https://github.com/microsoft/FreeHand>
- License: MIT License
- Copyright: Copyright (c) Microsoft Corporation.
- The optional operator-installed Copilot adapter uses the
  [FreeHand bridge protocol](https://github.com/microsoft/FreeHand/blob/a5e3ebefb17393649549ff855551e4fd74bccadc/src/freehand/copilot_bridge.py)
  in an external environment. REEF does not bundle the bridge or SDK.
- Adapted modules under `reef/brains/_impl/` and `reef/core/_impl/`:
  - `reef/brains/_impl/abortable_http.py` (adapted from `src/freehand/runtime/providers.py`)
  - `reef/brains/_impl/anthropic_messages.py` (wire format and cache-point selection adapted from `src/freehand/runtime/providers.py`)
  - `reef/brains/_impl/calltrace.py` (adapted from `src/freehand/runtime/calltrace.py`)
  - `reef/brains/_impl/chat_tools_model.py` (SSE delta merging, loopback no-auth mode, and wire translation adapted from `src/freehand/runtime/providers.py`)
  - `reef/brains/_impl/harness_helpers.py` (adapted from `src/freehand/runtime/agent.py` and `src/freehand/runtime/providers.py`)
  - `reef/brains/_impl/model_metadata.py` (adapted from `src/freehand/modelmetadata.py` and `src/freehand/runtime/agent.py`)
  - `reef/brains/_impl/openai_oauth.py` (`logout` token revocation adapted from `src/freehand/runtime/auth.py`)
  - `reef/brains/_impl/progress.py` (adapted from `src/freehand/runtime/progress.py`)
  - `reef/brains/_impl/protocol_convert.py` (adapted from `src/freehand/runtime/providers.py`)
  - `reef/brains/_impl/responses_model.py` (API-key mode and `/v1/models` `data` listing adapted from `src/freehand/runtime/auth.py`)
  - `reef/brains/_impl/shellenv.py` (adapted from `src/freehand/runtime/shellenv.py`)
  - `reef/brains/_impl/snapshots.py` (adapted from `src/freehand/snapshots.py`)
  - `reef/brains/_impl/working_context.py` (adapted from `src/freehand/runtime/agent.py`)
  - `reef/core/_impl/api_providers.py`, `reef/core/_impl/api_keys.py`, `reef/core/_impl/runtime.py`, and `reef/core/__main__.py` (multi-provider preset catalog, credential readiness metadata, and unified `login`/`logout` flow adapted from `src/freehand/session.py`, `src/freehand/connections.py`, `src/freehand/runtime/auth.py`, and `src/freehand/cli.py`)

```text
MIT License

Copyright (c) Microsoft Corporation.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Debian guest in the Linux desktop packages

The packaged guest contains Debian 13 (trixie) amd64 software. Each
component retains its own license. The main upstream notices include

- Linux kernel, Copyright 1991–2012 Linus Torvalds and many others,
  GNU General Public License version 2.
- GNU GRUB, Copyright 1999–2009 Free Software Foundation, Inc.,
  GNU General Public License version 3 or later.

The Linux build appends the per-package notices, exceptions and shared
license texts from `/usr/share/doc/*/copyright` and `/usr/share/common-licenses/`
in the guest to the installed `resources/THIRD_PARTY_NOTICES.md`. The build
checks that each installed Debian package provides a copyright file.

The corresponding Debian source packages and version list accompany the
installers in `Reef-Debian-sources.tar` on the same release page.
REEF's guest overlay and disk assembly instructions are in
`tools/build_debian_guest.py`, `tools/package_desktop_guest.py` and
`desktop/scripts/` in the linked REEF source revision.
