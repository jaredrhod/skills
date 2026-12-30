---
name: jaredrhod_boot_sequence
description: "MANDATORY before changing what an agent is told at session start or after a compaction. Load BEFORE you edit the startup sequence or the hook that delivers it."
gloss: "what a session is told at start"
share: public
requires: [terminal]
runs_on: claude-code
windows: tested
---

## Harness settings

Automatic hooks are wired into Claude Code. `harness` stays `claude-code`, the shipped value. `hooks_file` names the file the hooks are written into, and the system setup fills it in. Left empty, the older `claude_settings` key is used instead, and with both empty the hooks go into Claude Code's own settings JSON.

# boot-sequence

**What it does:** delivers the do-these-things-now list at session start, and a DIFFERENT one after a compaction, because those are different situations and one text cannot serve both.

## Why it is a skill and not a loose file

It used to be `~/.claude/hooks/boot-sequence.sh`, hand-placed, with no card, no standard and no seal. **It carried a false instruction for days and nothing on the machine checked it.** Step 3 read *"Skills need no reading. Every skill's name and description is already in your system prompt, this turn and every turn."* That hook fires on `SessionStart` **including `compact`**, so at both compaction boundaries of one real day it delivered a false all-clear at the exact instant the skill catalog had been deleted (a known harness quirk: a compaction wipes the skill list).

A loose file cannot be checked against a standard, cannot be rebuilt on a fresh Mac, and cannot be integrity-checked. That is the whole argument.

## EVERY SOURCE GETS ITS OWN TEXT

One block delivered regardless of source is wrong in a specific and silent way: the same text after a compaction **instructs a mid-session agent to reply with a greeting**, as though it had just booted. Each source gets its own block, and the difference is the point:

| source | says | greets |
|---|---|---|
| `startup` | load a card before any skill's job, read nothing else until the first message says what is needed, then greet | **yes** |
| `clear` | fresh context after `/clear` — the same footing as `startup` | **yes** |
| `compact` | the skill list did not come back and every open card came back clipped: reload before skill work. The manual itself survived. Do NOT greet | no |
| `resume` | check rather than assume; an item you remember may be closed. Do NOT greet | no |
| `fork` | you are a forked copy and the work is the PARENT's; an item you remember open may already be closed there. Do NOT greet | no |

`/clear` wipes the conversation like a compaction but re-sends the boot payload like a fresh start, so its block reads like `startup`'s — and a `sequence` without a `clear` key delivers NOTHING after a `/clear`, silently.

**There are FIVE sources, and a missing key is silent for every one of them.** `fork` is the one most easily left out: a forked session inherits the transcript but not the parent's progress, and with no `fork` block it receives no sequence at all.

## THE ATTENTION NOTE RIDES THIS HOOK, and that is the point

The flags note (the one place the machine writes things a human must act on) used to be delivered by its own raw one-liner typed directly into the harness settings. It had no card, no settings and no way to say where it should ring, so **every session on the machine received it, including another agent, whose boot was being handed this agent's alarms and chores.**

It now rides this hook, **under the same scope gate and emitted FIRST**, before the sequence, because it is the surface a human must see before anything else.

**Why it was folded in rather than given its own skill: two directory lists for one condition will drift.** The owner's requirement was that only the session receiving the startup sequence sees the attention note. That is one condition, so it gets one gate, and the two cannot disagree because there is only one of them.

**The quiet rule is preserved exactly as the retired one-liner had it.** A line matching `flags_trigger` (`^<!--`) means the note carries a live block; a note with no marker emits nothing, so a session is never charged to be told that nothing is wrong.

## The text lives in SETTINGS, never in the code

`sequence` is a map of source to lines. That is what makes the mechanism shareable while the words stay yours, and it is why `.example.json` can carry a generic sequence that names nobody's notes.

**The shipped example is a REAL working sequence, not a placeholder** -- it is the author's own, with the personal parts taken out. Install it and it works as it stands. **Then edit it and make it yours:** your welcome line, the name of your own notes, whatever you want checked before you have said a word. Nothing here needs to stay as shipped, and the words are the whole point of the skill.

## The run

From this folder. **On Windows type `run.cmd <verb>` where these say `python3 boot_sequence.py <verb>`** — so `run.cmd doctor`, `run.cmd install`. That launcher exists because **`python3`, `python` and `py -3` all fail on a stock Windows machine**: Windows ships no Python, and the `python` name that IS there is the Microsoft Store execution alias, a zero-byte stub that passes every existence check and then exits 9009 without running anything. `run.cmd` makes each candidate ANSWER rather than merely locating one, and downloads the official signed Python runtime into the user profile when nothing on the machine does. **It tells you before it downloads anything.**

- **`python3 boot_sequence.py install`** wires it into the harness settings **in place of any legacy entry, at the same position**. Position is preserved rather than appended because a startup block can reference what comes after it: if your sequence says another hook prints something below, moving this one makes that sentence false. On a fresh copy it first creates the live settings file from the example — `emit` refuses to run off the example, so installing without a live file would wire a hook that never fires. An entry where this hook sat beside a foreign one keeps the foreign hooks and loses only ours; the fresh entry takes the first fully-replaced slot, or the end when there is none.
- **`python3 boot_sequence.py doctor`** which settings file is in force (FAILING when it is the example, off which the wired hook cannot fire), whether it is wired and where, whether a legacy entry is still wired beside it, whether the wired command can actually run, what directories it is scoped to, whether the attention note exists and has anything in it, and per source the line count, token cost, and whether that block greets.
- **`python3 boot_sequence.py uninstall`** removes it, and says plainly that nothing then delivers the sequence.
- **`python3 boot_sequence.py test`** the suite. Fixture-driven: every case builds its own settings file and its own attention note in a throwaway folder, so it proves the SKILL rather than the machine and passes identically anywhere. It aims at the laws above -- each source getting its own text, a missing key staying silent, the note riding first and staying quiet when it has nothing, exclusions beating inclusions, and `emit` failing open on garbage input, a broken settings file and the shipped example.
- **`python3 boot_sequence.py emit`** is the hook entry point. Not for a human to run.

## The laws in the code

**`emit` FAILS OPEN.** Any exception, any malformed input, any missing source: it prints nothing and exits 0. A SessionStart hook that crashes damages every session on the machine, and nothing this hook says is worth that.

**`only_in_dirs` is empty by default, which fires everywhere.** A user-level hook runs in EVERY session on the machine, including other projects with their own agents and their own instructions. An unset list is deliberately the old behaviour, so installing this changes nothing about who receives it until someone narrows it on purpose.

**`never_in_dirs` is checked FIRST, and it exists because the exclusions are SUBFOLDERS of the allowed root.** (One stated exception: a session whose working directory the harness does not report cannot be scoped, and delivery fails OPEN there rather than silently suppressing the boot.) A worked example: `only_in_dirs: ["~/agent"]` with `never_in_dirs: ["~/agent/show"]`, where a second agent with its own face runs from the subfolder. A prefix-matching allowlist alone would hand that agent this one's startup sequence — and when that second agent is one other people interact with, that is not untidy, **it is a leak**: the sequence names the real operating manual and the real open-work board, which are exactly what the separation exists to keep private.

**Scope by measurement, never by guess.** A folder can hold everything an agent cares about and still host zero sessions — the harness's own per-project folders (`~/.claude/projects/`) are the measurement, and it takes one listing to check. Every entry in either list should be a place sessions actually start, and `doctor` flags any entry that is not a folder on disk at all.

**The cost of narrowing, stated because it is real: a session started outside the allowed roots gets NO sequence at all** — no manual, no board, no greeting. **The tell is the missing greeting**, which is why this failure announces itself instead of hiding.

## Gotchas

- **`resume` is not `compact`.** A resume reloads a transcript, so the manual may still be visible; a compaction guarantees it is not. The two blocks differ for that reason, and collapsing them would put a false certainty in one of them.
- **`legacy_markers` exists so an older delivery gets REPLACED rather than doubled.** Any hook whose command carries one of those markers is removed and this one takes its place — hook by hook, so a foreign hook sharing an entry with a legacy one survives — and a surface that used to be delivered some other way is never announced twice. Empty is fine and means nothing to replace. **The match is a substring on purpose** (old deliveries predate the marker convention), so a broad value can claim a third-party hook — which is why install NAMES every removed hook and backs the settings up first.
- **A fresh machine is not an error.** `install` creates the harness settings file when it does not exist, and the fail-open law covers the settings read itself: a malformed settings file costs a silent boot, never a crashed session.
- **In the example, both scope lists ship EMPTY on purpose.** Empty fires everywhere, which is the safe default; a leftover placeholder string in `only_in_dirs` would match no directory and the hook would silently never fire — the exact failure whose tell is the missing greeting.
- **Editing the sequence is a settings change, not a code change** — any code-integrity check you run over this folder stays satisfied. Editing `boot_sequence.py` is a code change and should read as one.
- **`hook_marker` is normalised to a single token and is install-time-sticky.** Whitespace in the value becomes `-` on both sides of the match, so a multi-word marker cannot orphan its own entries — but CHANGING the marker after install does: run `uninstall` BEFORE renaming it, or list the old value in `legacy_markers` so the next `install` replaces the old entry.
- **Deleting or moving this folder without `uninstall` does not break your sessions.** The wired command opens with an existence guard, so a missing script is a silent no-op rather than a failing hook — but the dead entry stays in your settings until `uninstall` (or a fresh `install` from the new home) cleans it up.
- **Re-running `install` overwrites the previous `.bak-boot-sequence`** with the already-installed state; `uninstall` writes its own `-uninstall` backup, so the two never clobber each other.
- **`install` pins the interpreter that ran it into the wired command.** Run it with the python you will still have next month, not a throwaway virtualenv — the wired guard makes a vanished interpreter a silent no-op rather than a failing hook, and `doctor` names it as a dead command until a re-install.
- **On a Mac, an install running under a UV-MANAGED interpreter pins `uv` instead of that interpreter, and it has to.** uv keeps its Pythons under its own data directory in a folder named for the exact build, and a `uv python upgrade` moves them — so a pinned path goes stale, the guard fails open, and the hook goes quiet until somebody runs `doctor`, which names it. **That is the same failure the pin was invented to prevent, arriving by the other road.** uv itself is an ordinary user installation that stays put, and finding an interpreter is its whole job, so it is the stable thing to pin. The wired command asks uv where a Python is, with `--no-project` and `--no-config` so a project file in the folder the session started in cannot leave it without an answer, and then runs that interpreter directly: the hook's exit status is only ever the script's own, and when uv has no answer the hook stands down. On Windows the interpreter itself is pinned; a `uv python upgrade` there can retire it, the guard then fails open, and `doctor` names it until `install` is run again. **And it deliberately names NO Python version.** Pinning the running version looks more deterministic and is worse: a `uv python upgrade` retires that build, and uv answers a demand for a missing version by downloading it — over the network, inside a session-start hook, as an unexplained pause at every boot. Letting uv resolve means it uses whatever it has.
- **`emit` refuses to run off the shipped example.** The settings fallback exists so a downloader's first command works, but a configured machine whose live file goes missing would otherwise revert to example defaults — firing in every session and still greeting, so the missing greeting stops being the tell. It stays silent instead; `install` creates the live file from the example on a fresh copy, and `doctor` FAILS while the example is the file in force.

## Settings

`sequence` (the map of session source to the lines delivered; the harness reports `startup`, `clear`, `compact`, `resume` and `fork`) · `claude_settings` (the harness settings file) · `hook_marker` (how it recognises its own entry) · `legacy_markers` (older entries to replace rather than sit beside) · `only_in_dirs` / `never_in_dirs` (which sessions receive it; never wins) · `flags_path` (an attention note delivered ahead of the sequence) · `flags_on` (which sources carry that note) · `flags_trigger` (the pattern that says the note has something live in it; an empty note emits nothing, and a blank or broken pattern falls back to the built-in `^<!--`) · `greeting_marker` (the regex that says a block greets, used when `doctor` reports which blocks do; the example ships a plain phrase, which is a fine regex) · `audit_recorder` (a Python script to notify when this writes to harness settings, called as `record --path <file> --tool <name> --verb <verb>`; empty means nothing is called, and empty is the shipped default) · `house_gloss` / `house_fires_on` (slots for the words YOU use for this job, read by the catalog and gate skills when installed; empty is fine) · `record_notes` (where YOUR record of this install lives; read by no code here, and empty is correct on day one). `SKILL_LIVE_DIR` overrides where settings are read from, for testing — an install run under it does not carry the override into the wired hook, and `install` says so.

## Updating and removing

**Update:** replace this folder's shipped files with the newer copy — your `jaredrhod_boot_sequence_settings.json` lives only on your machine and survives — then run `install` again. Install replaces its own marker-tagged entry in place, so re-running it IS the update.

**Remove:** run `uninstall` (it backs up the harness settings and strips only this skill's hook), then delete the folder. Deleting the folder first is survivable — the wired command fails open when the script is gone — but the dead entry waits in your settings until it is cleaned up.

## Sharing it

Write your own `sequence` and run `install`; the hook goes into Claude Code's own settings unless `hooks_file` names another file. The program itself uses no network, no credentials and no scheduled job, and seeds nothing; the launcher may fetch a Python runtime once, and says so first. The compaction problem it addresses is in the harness, not in any one install, so anyone running Claude Code with skills has it.

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
