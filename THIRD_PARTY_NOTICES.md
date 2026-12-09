# Third-Party Notices

This repository incorporates adapted standard-library modules derived from the
following third-party open-source project.

## microsoft/FreeHand

- Source: <https://github.com/microsoft/FreeHand>
- License: MIT License
- Copyright: Copyright (c) Microsoft Corporation.
- Adapted modules under `reef/brains/_impl/`:
  - `abortable_http.py` (adapted from `src/freehand/runtime/providers.py`)
  - `anthropic_messages.py` (wire format and cache-point selection adapted from `src/freehand/runtime/providers.py`)
  - `calltrace.py` (adapted from `src/freehand/runtime/calltrace.py`)
  - `chat_tools_model.py` (SSE delta merging and wire translation adapted from `src/freehand/runtime/providers.py`)
  - `harness_helpers.py` (adapted from `src/freehand/runtime/agent.py` and `src/freehand/runtime/providers.py`)
  - `model_metadata.py` (adapted from `src/freehand/modelmetadata.py` and `src/freehand/runtime/agent.py`)
  - `progress.py` (adapted from `src/freehand/runtime/progress.py`)
  - `protocol_convert.py` (adapted from `src/freehand/runtime/providers.py`)
  - `shellenv.py` (adapted from `src/freehand/runtime/shellenv.py`)
  - `snapshots.py` (adapted from `src/freehand/snapshots.py`)
  - `working_context.py` (adapted from `src/freehand/runtime/agent.py`)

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
