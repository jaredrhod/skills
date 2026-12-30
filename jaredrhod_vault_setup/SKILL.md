---
name: jaredrhod_vault_setup
description: "USE WHEN building, upgrading, or repairing a person's AI memory vault: a fresh install, migrating an existing system, adding a project, or fixing a broken icon, boot file, or vault registration. Load FIRST and run the survey before touching anything; the survey decides fresh-vs-migrate, never the person."
gloss: "the memory vault installer and mechanic"
share: public
requires: [terminal]
depends_on: [jaredrhod_skill_update]
runs_on: claude-code
windows: tested
license: AGPL-3.0-or-later
echoes: [jaredrhod_checkpoint]
---

# Vault Setup

This skill requires Obsidian.

**What it does:** builds a person's AI memory vault (the fresh install), upgrades an existing one in place (the migrate branch), and repairs either one for the rest of its life (the mechanic). One skill, three jobs, one survey deciding which is happening.

**Run when:** someone asks to set up their memory vault, upgrade or migrate an existing one, add a project to it, or fix anything about it: a dead icon, a lost vault registration, an agent that "forgot everything," a mangled boot file.

## The run

Pass `--harness claude-code` with every command. On Windows the flag follows `run.cmd`. It selects the skills folder, the boot filename, the hook schema and the launcher.


**A repair, or a project added to a finished install, is not a run of the driver.** Read `PROGRAM.md` and follow THE MECHANIC there: `ops survey`, then `ops verify-boot <agent folder>`, then the one fix they point at. `ops next` is for building a memory or upgrading an older one.

**THE DRIVER DRIVES; THE AGENT IS THE COURIER.** Read `PROGRAM.md` first (the model, the laws, the judgment rules) — its opening instruction is to get the person's STRONGEST available model into the chair, at xhigh effort, before anything is written — then run **`ops next`** (`ops` = `sh run.sh --harness claude-code` in this skill's directory; on Windows use `run.cmd` with the same flag) and do exactly what it prints, one instruction at a time, until DONE. The driver surveys, picks the branch, emits every say-line verbatim, stops at the consent gate, refuses out-of-order work, verifies the marks it can against the disk, and resumes an interrupted run from its own state. **The sequence never lives in anyone's memory — `ops next` is the only sequence authority.** `ops answer <key> "<value>"` records what the person said; `ops mark <step>` declares a commanded step done; `ops reset-run` starts over.

The mechanical verbs the driver invokes at the moments it names:

- **`ops survey`** read the machine and print facts. Read-only (the driver runs it itself on first `next`).
- **`ops vault-create <path>`** make the vault folder (refuses non-empty targets and OS-guarded locations).
- **`ops register <path>`** add the vault to Obsidian's registry: any existing registry backed up first, merged and never replaced, verified by re-read. It refuses while this account's Obsidian is open, on a Mac or a PC.
- **`ops state <agent_dir> get|set <step>`** the install receipt. Started in the agent folder at the helper step, finished at the verify step, and kept forever as the proof a v4 install happened. (How an interrupted run resumes is the run state, a separate record: see Gotchas.)
- **`ops icon <agent_dir> <name>`** the desktop launcher, with the PATH line that stops the silent flash-and-die, written to the Desktop the person actually sees (on Windows that can be a cloud-backed folder inside their profile). It grants the native session access to the notes and the checkpoint/updater's actual state folders, including customized locations. It creates those state folders through their owning skills. On Claude Code it also lists the same folders in the agent folder's own settings, merged into whatever is already there (a copy of those settings as they were is kept beside them), so a session opened in that folder by hand is not locked out of the notes. Other locations still use ordinary native permission checks.
- **`ops verify-boot <agent_dir>`** prove the boot file exists, is fully filled, and has its receipt and launcher. It also names any installed memory helper that is not wired into the agent, and a skill list in the boot file that is missing an installed helper.
- **`ops backup`** protects the actual existing boot/index files and records their byte hashes. `mark backup` refuses missing, changed, or unrecorded copies. A RUN/TASK cannot bypass its disk checks through `answer`.
- **`ops copy-skill <source> <destination>`** copies shipped files using the updater's existing path-checked writer, preserving private settings and backing up an existing destination.
- **`ops configure-core <agent_dir> <notes_dir>`** configures common native paths and fresh defaults while preserving existing custom routes, wording, marker locations and work-note patterns.
- **`ops test`** the suite. Every case runs with a FAKE HOME in a throwaway folder, which is not tidiness: this program creates folders, writes a desktop launcher and edits a notes application's registry, and a suite running against the real home would do all three to whoever ran it. It aims at the REFUSALS, because on somebody else's machine the things this must never do matter more than the things it does -- an OS-guarded location, a folder that already has something in it, a boot file with slots still unfilled.

## The four laws (the program opens with them; they outrank everything)

Additive and reversible. Evidence only. You do the work: one consent gate, then decisive narrated execution. The resident stays itself: an existing agent runs its own upgrade in its own voice, and a fresh session never impersonates an identity it finds.

## The files in this folder

- `PROGRAM.md` the program: phases, failure paths, the mechanic, the deviation protocol.
- `vault_setup.py` the deterministic verbs and setup driver on both supported operating systems.
- `START-HERE.md` the downloader's prerequisites, opening message, permission prompts, and first-session check.
- `run.sh` the macOS way in. It finds a working Python, or brings a managed one, and forwards every argument untouched.
- `run.cmd` the Windows way in. It resolves an interpreter and forwards every argument untouched, so it has no behaviour of its own and never needs editing when this program changes.
- `templates/BOOT-FILE.md` the boot config template, `{{slot}}`-filled at build time and written under the harness's boot filename.
- `templates/MEMORY-POINTER.md` the one-memory redirect written over a native memory store, with consent.
- `templates/DAILY-NOTE.md` · `templates/ACTIVE-PRIORITIES.md` · `templates/DECISIONS-WAITING.md` · `templates/FOLDER-INDEX.md` the vault starters. Human decisions have their own note so the checkpoint does not mistake them for unfinished assistant work.
- `templates/PERSONA-DEFAULT.md` the shipped personality for identity doors A and B; door C never reads it.
- `jaredrhod_vault_setup_settings.json` this install's values; `.example.json` is the same shape for a downloader.

## Settings

`discord_url` (an optional community link, mentioned once at handoff as a place to meet people and never as the place to get help — **empty in the shipped example on purpose, so a downloader never hands their people somebody else's community**), `record_notes` (where YOUR record of this install lives; read by no code here, and empty is correct on day one), `agent_folder_default` (where the boot file lives when the person has no preference), `harness` (the native agent), `skills_root` (an optional custom skill location), and `data_dir` (optional setup-state location).

## Obsidian is required, by design

The vault this builds is two things at once: the agent's memory and the person's window into that memory. **Obsidian is the window, and this skill treats it as part of the system, not an accessory** — the survey checks for it, the program installs it (with consent) when it is missing, and the build registers the vault so Obsidian opens straight into it. The notes themselves are plain markdown any tool can read; it is the person's view that Obsidian provides.

On Windows, the survey checks the standard per-user and all-user installation folders before offering to install the app. An existing installation in either location is recognized.

## Gotchas

- **The deviation protocol is the answer to everything the program does not enumerate:** stop, change nothing more, state expected-versus-found plainly, and hand the person the one line that lets this agent or a new session pick it up. A clean stop plus the receipt beats improvisation on a stranger's machine, every time.
- **The survey is never skipped, including for repairs.** Diagnosis comes from facts the machine printed, not from the person's description of the problem.
- **Nothing in this skill deletes anything, ever.** Originals are backed up beside themselves; old memory stores are copied, never moved; deletion belongs to the person, by hand.
- **Run state lives in the platform application-data folder** — scoped to the source copy and harness, one writer, forgotten by `ops reset-run`. It never travels inside replaceable skill code. The permanent receipt is a separate file in the agent folder: started at the helper step, finished at the verify step.
- **On Windows, `ops` means `& "<this folder>\run.cmd"`** — so `& "...\run.cmd" next`, and **the driver names the shell on every line it prints.** **No spelling runs in all three shells AND survives a path with a space in it**, measured in each: a bare quoted path is a string in PowerShell and dies before running; `&` runs there and is a syntax error in bash and cmd; `cmd /c` looks universal but **silently does nothing in Git Bash while reporting success**, because MSYS rewrites the `/c` switch into a path. **One form does run in all three — forward-slashed and unquoted — and it word-splits the moment the path contains a space**, which any profile folder with a space in its name does. `&` is chosen because it works in the shell an agent on Windows actually gets, it is safe on any path, and its failures are LOUD — a step that reports success having run nothing is the worst outcome of the set. That launcher brings its own interpreter: **`python3`, `python` and `py -3` all fail on a stock Windows machine**, because Windows ships no Python and the `python` name that IS there is the Microsoft Store execution alias, a zero-byte stub that passes every existence check and then exits 9009. `run.cmd` makes each candidate ANSWER rather than merely locating one, and downloads an official signed Python runtime when nothing answers, announcing before it downloads anything. **Both operating systems run the same Python driver through the supplied launchers.**

## Sharing it

Point `discord_url` at your own community, and every flow works unchanged. Nothing here is seeded, scheduled, or hooked; the core skills it installs carry their own installers. A fresh machine gets this skill back by copying the folder. Resumable run state lives in application data; permanent install receipts live in the agent folders it builds.

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
