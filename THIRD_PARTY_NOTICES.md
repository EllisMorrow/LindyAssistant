# Third-Party Notices & Asset Attribution

Lindy Assistant (`EllisMorrow/LindyAssistant`) is licensed under **`GPL-3.0-only`** (`SPDX-License-Identifier: GPL-3.0-only`). See [LICENSE](LICENSE) for the full official GNU General Public License version 3 text.

## Core Program & Bundled Assets

- **Core Python runtime (`lindy_assistant/`, `LindyAssistant/`, `scripts/`)**: Copyright (C) 2026 EllisMorrow. Uses **Python 3.10+ standard library** (including built-in `sqlite3`) with **zero bundled third-party runtime packages**.
- **Repository artwork (`docs/assets/`)**: `expert-en.jpg`, `expert-zh-CN.jpg`, `case-en.jpg`, `case-zh-CN.jpg`, `social-preview.jpg`, and archived `banner.jpg` were created/provided for this repository by project owner `EllisMorrow` using fictional scenes only; optimized to JPEG with zero EXIF/GPS/C2PA metadata and zero real personal notes.
- **Synthetic examples & tests (`examples/`, `tests/`)**: Fictional domain fixtures (e.g., gardening, software operations) created for verification; zero real personal records.

## Optional Offline Semantic Dependencies (NOT Bundled)

None of the following models or libraries are included in this repository, nor are they relicensed under `GPL-3.0-only`. If a user explicitly chooses to install optional offline semantic enhancement into an out-of-repo isolated virtual environment, each component remains governed by its own upstream license:

| Component | Purpose | Upstream License | Distribution |
|---|---|---|---|
| `Xenova/bge-m3` (INT8 ONNX) | Optional offline dense embedding model (default recommendation) | MIT | Downloaded separately only after explicit user approval (or offline import) |
| `Xenova/multilingual-e5-base` (INT8 ONNX) | Alternative optional embedding model | Upstream `intfloat/multilingual-e5-base` is MIT (`Xenova` `cardData.license` unset) | Downloaded separately only after explicit user approval |
| `onnxruntime` (CPU) | Local ONNX inference | MIT | Installed in user's isolated `.venv` |
| `tokenizers` | Fast tokenization | Apache-2.0 | Installed in user's isolated `.venv` |
| `numpy` | Vector math | BSD-3-Clause | Installed in user's isolated `.venv` |

## Optional External Tools (NOT Bundled)

External tools optionally orchestrated by a host AI agent (such as Tine, Caelune, QuickKV, or any user-provided MCP server or CLI) are independent external software products. They are not bundled in this repository and remain subject to their respective licenses and terms.

## User Data & Privacy Notice

Using Lindy Assistant does **not** license, publish, or share your personal notes, attachments, knowledge SQLite databases, checkpoints, derived vector indexes, or configurations. All user assets remain strictly outside the repository under your sole control.
