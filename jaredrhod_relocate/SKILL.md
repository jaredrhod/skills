---
name: jaredrhod_relocate
description: "MANDATORY before moving, renaming, or retiring anything other files point at. Load BEFORE the move or you leave dead references nobody finds."
gloss: "moving anything other files point at"
entry: python3 jaredrhod_relocate.py
share: public
requires: [terminal]
runs_on: claude-code
windows: tested
anywhere_test: python3 jaredrhod_relocate.py test
---
# Relocate

**What it does:** a folder like a vault or a project gets named in dozens of places: services, hook config, launchd tickets, other notes, Obsidian's registry, Claude Code's per-project state. Moving the folder by hand means finding every one of them by eye. This tool finds them all (every spelling: plain, `~`, `$HOME`, URL-encoded, escaped apostrophes, and the bare folder name inside `obsidian://` links), shows the exact lines, and rewrites them on your say-so with a backup beside each file. It never moves the folder; `mv` does that, and the tool does everything around it.

**Run when:** a vault or project folder is moving or being renamed (for example out of a folder macOS guards with permission dialogs, so scheduled skills run with zero clicks).

This is a text-reference repair tool. Review the proposed lines, including their surrounding quotes: a destination introducing new shell or configuration punctuation can require a different quoting style. It does not parse every language or guarantee discovery of every reference.

## The run

`relocate` below stands for `python3 jaredrhod_relocate.py`.

1. **Dry run:** `relocate plan "<old path>" "<new path>" [--pair OLD=NEW ...] [--name "Old Name=new-name"]`. **Searches your whole home folder by default** (6 seconds on a real Mac), prints where it looked, and sorts every hit into four piles: **LIVE** (what it will rewrite), **HISTORY** (left alone and listed), **DERIVED** (mirrors and backup trees, skipped), **NOT-OURS** (another agent's or tool's files, reported for you to hand over). `--roots` narrows it to exactly what you name (and warns if the destination folder is not among them); `--skip` fences off anything else.
2. **Move the folder:** `mv "<old path>" "<new path>"` (the human's or the agent's call; the tool stays out of it on purpose).
3. **Rewrite:** `relocate apply ...` with the same arguments. Each changed file gets a `.relocate-bak` beside it.
4. **Carry the histories:** `relocate claude-key "<old>" "<new>"` (renames Claude Code's transcript + memory folder for the project and copies its trust / allowed-tools entry), `relocate obsidian "<old>" "<new>"` (repoints the vault registry; restart Obsidian).
5. Restart anything that held the old path in memory; sessions started in the old path end and restart in the new one.

## The files in this folder

- `jaredrhod_relocate.py` — the whole tool, its suite included: **`relocate test`** proves every rewrite rule on a synthetic tree. Run it after any edit here — this tool rewrites files wholesale, so an unproven change to it is a fleet-wide risk.

## Many repoints, one walk: `--pair`

`--pair OLD=NEW` is repeatable and can be used with or without the positional old/new. A value that looks like a path gets every spelling (`~`, `$HOME`, URL-encoded, the split form); anything else, a launchd label or a command name, is rewritten literally.

```
relocate plan --pair ~/.agent/services/report-job=~/.claude/skills/acme_report_job \
              --pair com.local.report-job=com.example.report-job
```

**Why this exists.** A migration retires a dozen paths and renames a dozen tickets at once. One pair per run means a dozen whole-home walks, so past migrations reached for a throwaway script instead — and a throwaway script has no idea what history is. That is how a record of a completed move got rewritten twice in one morning. **The good path has to also be the lazy path or nobody takes it.**

**A literal pair matches whole tokens, and the plan now REPORTS what the boundary blocked.** `--pair abc=xyz` never touches `abc-gap-snapshot` — a longer token is a different name, and half-rewriting it would corrupt an identifier. A rename that missed the long forms used to be a silent hole; the plan's NEAR MISSES section now names every longer token each literal continues into, with counts, so the decision to add `--pair abc-gap-snapshot=...` is made looking at the list instead of remembered.

**A changed `_source` line is HELD, never rewritten.** Provenance records the past — a settings file's `_source` saying where a thing came from stays true in its old spelling, and a sweep that edits the record of its own move makes the record lie. The plan's PROVENANCE HELD section lists them; edit one by hand only when the record itself is wrong. (`operator_notes` prose is multi-line and cannot be held mechanically — read the plan's diff for those.)

## Prose is held back by default

The LIVE pile is split by what reads the file:

- **Machinery** (`.json`, `.plist`, `.sh`, `.py`, `.yaml`, config) is rewritten on sight. A wrong path there kills a job tonight.
- **Prose** (`.md`, `.txt`) is shown with its exact lines and **not rewritten** unless you pass `--include-prose`.

**Why the line sits there.** Measured when the split was made: 30 permission rules and 17 scheduler tickets held live pointers, while both sweeps that wrongly rewrote a record wrote into markdown prose. A note is also the only place a HISTORICAL claim can hide, and a note describing something finished while still marked `status: active` looks exactly like a live pointer. So the flag becomes the moment of thought, placed where the risk actually is rather than everywhere.

**It caught its own documentation on the first run.** A `--pair OLD=NEW` example in a build note would have been rewritten into `--pair NEW=NEW`, destroying the example that teaches the tool. Held.

**Reading the held lines is the guard.** The flag without the reading buys nothing, and that is the one place in this tool where discipline is still doing the work. Its companion is the `status` audit in the checkpoint skill that ships beside this one (`checkpoint.py sweep --audit status`), which flags a plan marked active that reads as finished, so the frontmatter signal stays honest.

## `stale`: the backstop

`relocate stale` reports every LIVE file naming a path under your own roots that **does not exist on disk**. A path that is not there is stale by definition, so there is no list to keep current.

It is deliberately a separate check rather than part of `apply`, because its whole value is catching sweeps that did **not** go through this tool: a throwaway script, a hand edit, a half-finished migration. It cannot know how the damage happened, only that a live file points at nothing.

**Calibration is most of this check**, and it was earned rather than guessed. The first honest run reported 219 dead paths; four rule fixes took it to 24, and every fix was to the rule, never to the data:

- **A path with arguments after it.** Vault folders have spaces in their names, so the pattern must allow spaces, and then it swallows whatever follows on the line. Fixed by trying the match up to the first space and re-adding words: if any prefix exists, the line is fine.
- **A truncated path is a prefix of something real.** `notes/02` is `02 - Some Folder` cut off. Checking whether the parent holds an entry starting with that leaf costs one listing and kills the whole class.
- **A settings file DECLARES where something goes**, it does not point at what must already exist. App-data folders appear on first write. Settings and their example twins are skipped.
- **Provenance is not a broken pointer.** A line saying "migrated out of X" names a dead path on purpose. Lines carrying retirement vocabulary are skipped.

**When to run it:** after any migration wave, and any time a folder moved. Exit code is 1 when it finds something, so it can gate.

## What counts as HISTORY, and how to declare it

Three ways a file lands in the HISTORY pile and is left alone:

- **Its folder says so** — a `logs`, `transcripts`, `retired`, `archive` or `.backups` segment.
- **A NUMBERED notes folder says so** — `NN - Daily Notes`, `NN - Archive`. These are matched by stripping the `NN - ` prefix, because a whole-segment comparison never sees them. **Without that step both of the folders the never-rewrite-history law names first classify as LIVE**, which calling `classify()` on them directly proves. The law had been written; the tool had never been taught it.
- **Its frontmatter says so** — `status: completed` or `status: archived`. A note that declares itself finished IS a record, and that signal is already structured and already there, so nobody has to remember it.
- **The file declares itself** — a line reading `<!-- sweep: history -->` in the first 4 KB of a `.md` or `.txt`. This is the only way to protect a **live note whose CONTENT is a record**: it sits in a working folder, its name is not dated, and nothing about its location gives it away. The case that forced it was a build note describing a completed move, which two sweeps rewrote in one morning before a human caught them both times.

**If you write a note that records what a system used to look like, put the marker in it.** A reader can see it, and so can every future sweep.

**The one gap left, stated rather than papered over:** a note that makes a historical claim while still marked `status: active` and carrying no marker. Nothing structural distinguishes it from a live pointer, so a sweep will rewrite it. That is the case the marker exists for, and the only place in this tool where discipline is still doing the work. `apply` prints every line it will change for exactly this reason: read them.

## Gotchas

- The backups: one `.relocate-bak` per changed file, the first one kept across passes. **If you keep a code-integrity check over a skill folder, a bak left beside the code is part of what it hashes**, and the later cleanup then reads as a change: sweep the baks out of skill folders before any such check is renewed. In an Obsidian vault with "Detect all file extensions" on they show in the explorer; park them outside the vault with their paths (a `find ... -name '*.relocate-bak'` + `mv` loop) until the move has survived a full day, then delete.
- `plan` before `apply`, always; read the diff. Lines inside transcripts, logs, caches, git history, and binaries are skipped on purpose (they are history, not configuration).
- **Passing `--roots` REPLACES the defaults, including the moved folder itself.** That is how a real vault move missed the moved folder's own `CLAUDE.md`, which still told every session it lived at the old path: a live tripwire naming a folder that had ceased to exist. Always include the new folder in your roots, or fix the tool so it is never optional.
- **Read the plan before every apply, including the pile counts.** The four piles are the whole design: the tool rewrites LIVE and never touches the rest, but only a human can tell a live runbook from a dated record. A line of prose that DESCRIBES the move ("we moved X to Y") looks exactly like config to a machine; it is history and it stays.
- **Skip history, always** (the never-rewrite-history law): pass `--skip` for daily-note folders, archives, and `.backups/` directories. A dated record that says a thing lived at the old path is TRUE, and rewriting it makes the record lie. Say in your write-up which history you left alone.
- A `--name` rewrite touches the bare folder name wherever it appears; give it only when the folder name is also an identity (an Obsidian vault name, a `VAULT_NAME`), and read that part of the plan closely.
- Other people's project folders (another agent's, a teammate's) are not yours to rewrite: `--skip` them and hand the list over.
- Renaming a vault folder renames the Obsidian vault; `obsidian://` links carry the name, which is what `--name` is for.

**Five behaviours earned by a near-miss and a real one:** whole-home default scope (measured, not assumed: 5 seconds to walk 580k files, 6 to search); a warning when explicit `--roots` excludes the destination folder (a narrower version silently missed a moved vault's own tripwire, which kept telling every session it lived at a dead path); the four-pile sort; history/trash/derived classified out by default per the never-rewrite-history law; and a loud report of where it looked plus a nudge when the live count looks suspiciously small.

**Why + history:** the decision record lives in the owner's notes (`record_notes` in settings points at it). The tool was born for a real move of a real vault out of a permission-guarded folder — the owner: "could you not write a script to find any path on my computer that hits anything and just rewrite it?" — and was proven first on disposable copies, never on the real folders.

## The Obsidian verb is specific to Obsidian; the rest of the tool does not care

`relocate obsidian` is specific to Obsidian — moving a vault is half the reason this tool exists — and `--name` exists partly because `obsidian://` links carry the vault name. **Both are opt-in.** Everything else -- the four-pile sort, the rewrite, `stale` -- works on plain files and assumes no notes application at all, so "vault" in this card means the thing Obsidian calls one.

## Settings

`own_roots` accepts home-relative or absolute folders. The stale check recognizes native Windows separators, forward-slash spellings, and standard home-directory prefixes.

Values live in `jaredrhod_relocate_settings.json` beside this card; `jaredrhod_relocate_settings.example.json` is the same shape with the private values removed.

---

## RETIRING SOMETHING? GREP FOR THE WORD, NOT JUST THE IDENTIFIER

**The identifier finds the CALLS. Only the word finds the TEACHING.**

A path, a label, or a function name turns up every place a machine invokes the thing. It does NOT turn up the prose that sends a future reader at a program that no longer exists -- a runbook step, a card's gotcha, a note explaining how it used to work. That prose is the part that costs someone an hour.

**Grep both, every retirement**, and where it matters make the pointer machinery rather than a rule somebody has to remember. `stale` exists for exactly the half a grep cannot judge.

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
