[English](USER-GUIDE.md) · [简体中文](USER-GUIDE.zh-CN.md)

# Beginner's Guide (12 Steps)

Optional structured research connects QuickKV templates, Markdown records and Lindy Engine queries. Start with `structured-status --query "<topic>" --json` to find a template. Review setup and scope before capturing or querying. [Structured research guide](STRUCTURED-RESEARCH.md)

> **Core idea**: **Your knowledge and experience should belong to you and carry across AI agents.**  
> This guide is written for readers with no command-line background. Follow these 12 steps by talking to your AI assistant in plain English. All examples use fictional **gardening notes**. For exact CLI flags, see [CLI-REFERENCE.md](CLI-REFERENCE.md).

---

## Before You Start: Know the Four Environments

Lindy Assistant keeps environments strictly separate so experiments never clutter your real knowledge base:

| Environment | Purpose | When to use |
|---|---|---|
| **Demo temp dir** | Auto-created and deleted by `python scripts/demo.py` | First-time walkthrough |
| **Trial store (`--trial`)** | Isolated practice folder (`LindyAssistant-Trial`) | Trying a few real notes safely |
| **Custom store (`--data-root <DIR>`)** | Any standalone folder you choose | Dedicated experiments or comparisons |
| **Production store** | Default long-term store (e.g. `<APPDATA>/LindyAssistant`) | Ongoing personal knowledge accumulation |

> **Tip**: Don't treat the trial store as your permanent archive. Once the workflow clicks, switch to the production store (or restore curated notes from a backup).

---

## Step 1: Get the Full Repository

- **What to do**: Clone the repo with Git or extract the ZIP archive to a folder you'll remember — call it `<PROJECT_ROOT>`.
- **Common mistake**: **Don't** copy only `SKILL.md`. Without the sibling `run_lindy.py` and parent `lindy_assistant/` package, the assistant cannot store, scope, or recall knowledge.

## Step 2: Check Your Machine

- **What to do**: Confirm **Python 3.10+** is installed (`sqlite3` ships with Python). Git, Tine, Caelune, and QuickKV are all optional.
- **Say to your AI**:
  > Please check whether this machine can run Lindy Assistant at `<PROJECT_ROOT>`: check the Python version and `sqlite3`, and run `scripts/setup_check.py` (read-only). Tell me what to install if anything is missing.
- **What success looks like**: Python ≥ 3.10 and no errors (warnings about unlinked clients are expected right after extracting).
- **If `python` isn't found**: Install it from [python.org/downloads](https://www.python.org/downloads/) (check "Add Python to PATH" on Windows), then reopen your terminal or AI client.

## Step 3: Connect Your AI Client

- **What to do**: Link Codex, Gemini CLI / Antigravity, Claude Code, or another CLI-capable agent to `<PROJECT_ROOT>/LindyAssistant` (single source of truth — never duplicate the folder).
- **Say to your AI**:
  > Please read `<PROJECT_ROOT>/docs/INSTALLATION.md` and `docs/AGENT-SETUP.md`, link my current AI client to `<PROJECT_ROOT>/LindyAssistant` using `scripts/install.py` (no duplicate copies), and run `python scripts/setup_check.py` to confirm it works.
- **What success looks like**: `points_to_repo: true` for your client.
- **If you move the repo later**: Re-run `setup_check.py`, remove the stale link, and relink from the new path.

## Step 4: Run the Zero-Config Gardening Demo

- **What to do**: Verify the entire pipeline on fictional gardening notes before touching any personal files.
- **Say to your AI**:
  > Run `python scripts/demo.py` from the repo root and confirm environment checks, permission blocking, candidate saving, cross-process recall, and task checkpoints all pass. Don't touch my personal files.
- **What success looks like**: Every step passes and the temporary directory cleans itself up automatically.

## Step 5: Pick Your First 1–3 Notes

- **What to do**: Point to a note directory containing `pages/` and/or `journals/` (nested subfolders, Unicode, and spaces in filenames are supported; loose root `.md` files and arbitrary folder names are **not** scanned):

```text
<GRAPH_DIR>/
├── pages/       # Markdown notes (subfolders OK)
├── journals/    # Optional daily logs
└── assets/      # Optional images and attachments
```

- **Say to your AI**:
  > Lindy Assistant, please register `<GRAPH_DIR>` in my trial store under the name "Garden Notes" and set it as default. **Do not** scan or read any note contents yet.
- **What success looks like**: The AI confirms registration, reports whether you're in trial or production mode, and shows the `graph_id`.

## Step 6: Set Your Permission Boundaries (Most Important Step)

- **What to do**: Explicitly tell the AI what it may read and what is strictly off-limits. See [PERMISSIONS.md](PERMISSIONS.md) for the full 5-scope model; most beginners only need three:
  - **Allow full reading (`core` / `progressive`)**: Can read body text and distill knowledge.
  - **Catalog only (`catalog_only`)**: May see the page exists; **cannot** read its body.
  - **Exclude (`exclude`)**: Never read, stored, sent to the model, or echoed back.
- **Say to your AI**:
  > Set permission rules so you can only read `Tomato Watering` and `Raised Bed Soil`. Exclude `Private Diary` and my personal journal prefix. Show me the saved rules before running an incremental scan.
- **What success looks like**: `rules-show` matches your list and no excluded page is scanned.
- **Heads-up**: Rules govern **operations executed through Lindy Assistant**. If your AI also has direct filesystem access or external tools (Tine/Caelune), tell it to stay within the same scope before querying.

## Step 7: Learn Your First Note (Including Images)

- **What to do**: Have the AI read your approved 1–3 notes. For pages with photos or diagrams, make sure your current AI has vision support.
- **Say to your AI**:
  > Read `Tomato Watering` within my approved scope (check the outline first if it's long). If it includes approved images, inspect them and clearly separate what's visible in the photo, image labels, my note text, and your own inference. If you can't view images, say so instead of guessing.
- **What success looks like**: A clear summary listing what was read, any unexpanded cross-page references, and any attachments not yet inspected.
- **If you see `ambiguous`**: Two subfolders contain notes with the exact same name. Rename one and rescan.

## Step 8: Save Your First Candidate Insight and Verify It

- **What to do**: Save durable takeaways — along with conditions, exceptions, and concrete examples — as **`candidate`** knowledge (AI-distilled items never auto-promote themselves to user-confirmed formal knowledge).
- **Say to your AI**:
  > Save the key takeaways from `Tomato Watering` as candidate knowledge, preserving conditions, exceptions, and source block location, tagged with your client name. Then recall what you just saved so I can see its title, source, status, and knowledge ID.
- **What success looks like**: You see the stored record with `status: candidate`, accurate source metadata, and (when images were bound) the image SHA-256 hash.
- **If warned that the file changed on disk**: You edited the note after reading it. Rescan, re-read, and save again.

## Step 9: Test Inheritance in a Fresh Window

- **What to do**: Open a brand-new chat window (or a second connected AI client) with **no** chat history.
- **Say to your AI**:
  > Lindy Assistant, run a read-only check of my status, task progress, and saved knowledge (including candidates). Tell me what judgments, exceptions, and next steps you already know, and clearly distinguish formal items from candidates.
- **What success looks like**: The new window recovers your insight, conditions, exceptions, and source without seeing the old chat.
- **If it says "nothing found"**: Check whether it omitted `--include-candidates` or queried the wrong store (production vs `--trial`).

## Step 10: Record a Manual Correction

- **What to do**: When an AI gets a nuance wrong, correct it in plain English. Manual corrections are protected so other agents can't overwrite them silently.
- **Say to your AI**:
  > Remember this manual correction: `<your corrected rule>`. It applies when `<condition>`, with exception `<exception>`, sourced from `Tomato Watering`. Prefer this over earlier notes.
- **What success looks like**: The AI confirms saving a `manual_correction` entry, which appears in the protected formal section on future recalls.

## Step 11: Save a Task Checkpoint for Handoff

- **What to do**: At the end of a session, save a lightweight checkpoint recording progress, open questions, and next steps.
- **Say to your AI**:
  > Save a task checkpoint named `spring-soil-prep`: list completed pages, saved knowledge IDs, open questions, and the exact next step.
- **What success looks like**: `task-show` returns the saved checkpoint with an incremented revision. Next time, just say "Continue `spring-soil-prep`."

## Step 12: Back Up and Restore Periodically

- **What to do**: Export a backup ZIP outside the repository before big reorganizations (and **back up your raw Markdown notes and images separately**).
- **Say to your AI**:
  - Back up: *"Export a backup of my current knowledge store to `<BACKUP_PATH.zip>` and verify it."*
  - Restore on a new machine/folder: *"Verify `<BACKUP_PATH.zip>`, restore it to `<NEW_EMPTY_DIR>` with `backup-restore`, and help me verify and rebind my notes folder `<NEW_GRAPH_DIR>` without using `--force`."*
- **What success looks like**: `backup-verify` returns `verified`, and the restored store preserves your knowledge, corrections, rules, and checkpoints. **Never** upload backup ZIPs to public Git repos.

---

## Growing Your Assistant Over Time

You don't need to feed hundreds of notes in at once. Build gradually:

| Scope | Hard code boundary | Workflow role |
|---|---|---|
| **`core`** | Catalog, read body, distill knowledge | 2–3 starter backbone notes you pick first |
| **`progressive`** | **Same hard boundary as `core`** | Related notes you approve later, batch by batch |
| **`reference` / `catalog_only` / `exclude`** | Temporary ref / no body / completely invisible | Strict boundaries; `exclude` always wins |

### Handy Prompts for Ongoing Work

| Goal | What to say |
|---|---|
| Pick starter notes | "Pick 2–3 notes that best represent my gardening approach as `core`, and leave the rest `catalog_only`." |
| Find the next batch | "Based on those core notes, suggest the next 3–5 related notes to learn, with reasons and rough lengths." |
| Answer a real question | "Before reading more notes, recall existing candidates and corrections on `<topic>`. Only read raw files where evidence is missing." |
| Spot contradictions | "Check my stored judgments, cases, and manual corrections (watch for budget truncation) for conflicts or missing exceptions." |
| Update after edits | "I updated `Raised Bed Soil` (and swapped a photo). Run an incremental scan with image hashes and tell me which old entries are affected." |
| Switch AI clients | "Without reading old chats, inspect my latest checkpoint, candidates, cases, and corrections, then pick up where we left off." |
| Check what's saved | "List what you just added or updated with title, source page, status, knowledge ID, revision, and image binding status." |

---

## Active Memory & Checking Progress

- **Active memory during a loaded session**: Once Lindy Assistant is loaded in a conversation, the AI watches for durable experiences, stable preferences, key decisions, failure cases, and corrections, saving them with native dialogue provenance (`__dialogue__` — never fake note links, never full chat transcripts, and secrets are filtered out).
- **Stay in control**: Say **"don't save this session / read-only"** to pause saving, **"list my dialogue memories"** to inspect them, or **"retract that memory"** to mark it `withdrawn` (hidden from recall; note that older backup ZIPs may still contain pre-retraction snapshots).
- **Honest capability boundary**: Code enforces storage, deduplication, retraction, provenance, and secret filtering. Remembering to trigger proactively on later turns depends on the host AI following `SKILL.md` — there is no background listener.
- **Asking "what have you learned?"**: Program counters accurately report cataloged pages, active/candidate/correction/withdrawn entries, image status, and `stale_sources`. Deeper understanding is judged qualitatively by the AI — never trust fake completion percentages.

---

## Everyday Quick Commands (Plain English)

| Want to… | Say… |
|---|---|
| Turn it on | "Use Lindy Assistant" |
| Resume last session | "Continue where we left off" |
| Save an insight | "Remember this lesson" |
| Pause saving | "Don't save anything in this chat" |
| Correct a mistake | "Correct that last entry" |
| Forget something | "Retract that memory" |
| Think fresh | "Analyze this independently without my historical knowledge" |
| Formal only | "Use only formally confirmed knowledge (`--formal-only`)" |
| Check progress | "Show what you've learned so far" |
| Check recall | "Recall related judgments, dialogue memories, and cases (include candidates and corrections, check budget truncation)." |
| Back up | "Export and verify a backup of my knowledge store" |
| Move notes folder | "I moved my notes to `<NEW_PATH>`; verify identity and rebind without `--force`." |
| Full health check | "Run `doctor --deep`" |

---

## Further Reading

- All **48 CLI commands** (including optional `v0.5.x` relation index commands `index-auth` / `index-build` / `index-status` / `index-query` / `index-prefer`): [CLI-REFERENCE.md](CLI-REFERENCE.md)
- Optional external tools (Tine, Caelune, QuickKV, custom MCP/CLI): [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md) · [EXTENDING-TOOLS.md](EXTENDING-TOOLS.md)
- Multi-machine migration & multi-agent workflows: [MULTI-AGENT-AND-MIGRATION.md](MULTI-AGENT-AND-MIGRATION.md)
- Optional offline semantic search: [SEMANTIC-MODELS.md](SEMANTIC-MODELS.md)
- Permissions, privacy, and troubleshooting: [PERMISSIONS.md](PERMISSIONS.md) · [PRIVACY-AND-SECURITY.md](PRIVACY-AND-SECURITY.md) · [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
