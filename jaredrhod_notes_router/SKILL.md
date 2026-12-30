---
name: jaredrhod_notes_router
description: "USE WHEN a question is about a business, a person, a past decision, or anything the notes would already know. Load before answering from memory, because the notes are the memory and this routes you to the folder that holds it."
gloss: "routes a question to the notes folder"
entry: python3 notes_router.py doctor
share: public
requires: [terminal]
runs_on: claude-code
windows: tested
anywhere_test: python3 notes_router.py test
---

## Harness settings

Automatic hooks are wired into Claude Code. `harness` stays `claude-code`, the shipped value. `hooks_file` names the file the hooks are written into, and the system setup fills it in. Left empty, the older `claude_settings` key is used instead, and with both empty the hooks go into Claude Code's own settings JSON.

# notes-router

**What it does:** when a question is about something the notes already know, it says so before the agent answers from memory. One line, in the highest-attention position in the context, naming the folder and its index.

## THE ASYMMETRY IT EXISTS TO FIX

**Note systems are full of machinery that enforces WRITING and almost none that enforces READING.** Checkpoints, index discipline, a daily-note habit, structure audits: every one of them makes sure things get written down. Nothing makes sure they get looked up. So the notes end up faithfully maintained and only incidentally consulted, and the agent answers from memory beside a folder that already holds the answer.

This is the piece on the other side of that ledger: it makes reaching for the notes a reflex rather than a habit somebody has to keep.

## DO versus KNOW, which is the whole design

| request shape | ends in | what can see it | example |
|---|---|---|---|
| **DO** | a tool call | a `PreToolUse` hook | *"run the weekly report"* |
| **KNOW** | the agent just talking | `UserPromptSubmit` only | *"why does the weekly report exclude refunds?"* |

**A KNOW request never touches a tool**, so no tool hook exists to catch it — and answering from memory instead of checking is exactly what happens there. That is the half this covers.

**It stays SILENT on DO requests, and that is enforced by a second condition rather than hoped for.** A folder pattern alone fires on *"run the weekly report"*, which belongs to whatever skill owns that job. So a **KNOW marker must also match**: the message has to be asking what is TRUE rather than asking for something to HAPPEN. **A nudge on a DO request is noise, and noise is how a gate gets switched off.** Write your own suite with DO-shaped requests asserting silence — a good half of it should be that direction, and the shipped defaults only prove the mechanics.

## It routes to FOLDERS, never notes

**Nobody can write patterns for hundreds of notes, and it should not try.** A handful of top-level patterns; **the folder's own index note is the second hop**, and what counts as one is the `index_names` setting (the folder's own name, `index.md`, `README.md`, or whatever you use).

That is not a workaround -- it is what an index note is for, and it **scales to any notes-tree size** because hop two is data on disk rather than patterns in a config.

**NAMING CONVENTIONS ARE ENDLESS, SO THE MATCH STOPS TRYING TO BE EXACT WHEN EXACT FAILS.** Two passes, and the order is the whole safety property:

1. **The name exactly as your pattern spells it.** This always wins, so a tree that resolves today keeps resolving to the same file.
2. **Only when nothing matched at all:** the same candidates compared with case and punctuation folded away, so `Field Notes.md`, `field-notes.md`, `field_notes.md` and `FIELD NOTES.md` all find each other. **It can rescue a dead second hop and can never redirect a working one**, because a working one never reaches it.

**The ordering prefix is read loosely too:** `01 - Name`, `01. Name`, `01_Name`, `01) Name` and `01 Name` all yield `01` for `{num}` and `Name` for `{name}`.

**And the folder's real file list is the authority, never a constructed filename.** A case-insensitive filesystem will happily confirm a spelling that is not on disk, which used to make the nudge name a file the agent could not open -- and the identical tree answered differently on a case-sensitive one. Matching against real entries makes every platform agree, and the name handed to the agent is always the one actually there. `doctor` reports — and fails on — any route whose folder or index note is missing, because a route with no second hop is a dead end, and the hook itself declines to nudge at a folder that is not on disk.

## HISTORY IS DERIVED, NEVER STORED

**A note that accumulates what happened turns into a diary nobody can read**, and the summary it keeps starts disagreeing with the record. The usual fix is to write the history somewhere better, which just moves the diary.

**The fix is not to keep it at all.** Dated notes are append-only and nobody edits them after the fact, so they are the one record that cannot drift — and a subject's timeline can be rebuilt from them on demand, in a second, complete. `history` is that rebuild. **It costs nothing to maintain because it is derived rather than copied**, and it can never disagree with its source because it has none of its own.

**What makes the output meaning rather than grep hits:** it reports the SECTION HEADING each match sits under, and in a dated note that heading is already a written summary of a real sitting of work. So a subject comes back as a list of outcomes in order, not a list of lines.

**And where a heading names nothing, the matching LINE is shown instead.** `Index`, `Notes`, a bare `Session 2`: real headings that carry no information, and reporting them verbatim hands back a line that says nothing. For an index block the substitute is the very bullet somebody wrote as that day's summary, which is the best sentence available.

**Two conventions it needs, both stated rather than assumed.** A dated note is one whose FILENAME carries an ISO date — that is what orders the timeline without opening anything. And sections are cut at level-two headings, because that is the unit of work someone actually did; deeper would report a paragraph, shallower would report a day.

**Within a day it orders by a clock time in the heading when there is one**, because entries get appended to a day out of sequence constantly, and a timeline that lists the evening above the morning reads as authoritative while being wrong. Headings with no time keep the order the note put them in.

**IT PRINTS WHAT IT SEARCHED FOR, and that is not decoration.** A timeline is judged by whether it looks complete, and a reader cannot tell a real silence from a missed spelling unless the spellings are on screen. **A thing that was renamed has two names and one life:** `history_aliases` maps a subject to its other spellings so the whole life comes back, and `--also` adds one for a single run.

## A HANDOFF NOTE IS A CACHE, WHICH IS WHY THEY ROT

A brief written for the next session holds three things: what happened, where it stands, and what is left. **All three already live somewhere** — the dated notes, the subject note, the open-work board. A handoff copies them into a fourth place, and a copy has no reason to stay true and nothing ever kills it. **Measured on one real notes tree: three of them, all still marked active, every one describing work that had been finished for days.** A session that picked any of them up would have rebuilt something that already worked.

**So `catchup` assembles the brief instead of storing it.** It cannot go stale because it does not persist, and it cannot disagree with the record because it IS the record. Four sections, each derived: where it stopped, what happened, what is open, and where the knowledge lives.

**With no subject it needs no stored state at all** — "what were we just doing" is answered by the newest dated note, which is a fact on disk rather than a thread name somebody has to remember to write down.

**Subject notes are RANKED, and that is not a detail.** Walking a notes tree is alphabetical, so a cap applied in walk order fills on whatever folder sorts first — drafts, scraps, an inbox — while the note actually ABOUT the subject never appears. A note NAMED for the subject outranks everything; after that, the one that says it most. **And a note named for the subject lists ALL its sections**, because a well-written note says its subject in the title and then stops repeating it, so matching-only would hide the section a reader most needs.

**It reports WHERE to read, never an extracted ruling.** Pulling decisions out of prose needs a machine that can tell a decision from a mention, and none can — the same reason the nudge routes to a folder instead of quoting a note.

## The run

**On Windows type `run.cmd <verb>` where these say `python3 notes_router.py <verb>`** — so `run.cmd install`, `run.cmd doctor`. That launcher exists because **`python3`, `python` and `py -3` all fail on a stock Windows machine**: Windows ships no Python, and the `python` name that IS there is the Microsoft Store execution alias, a zero-byte stub that passes every existence check and then exits 9009 without running anything. `run.cmd` makes each candidate ANSWER rather than merely locating one, and downloads the official signed Python runtime into the user profile when nothing on the machine does. **It announces before it downloads anything.**

- **`python3 notes_router.py test`** the suite: the `test_cases` setting, [message, [folders]] pairs written against YOUR OWN routes -- fixtures wired to somebody else's folders would fail on every other machine, and install gates on the suite -- with a good half of them proving silence. With no cases of your own it falls back to three that exercise the mechanics against the example route.
- **`doctor`** which settings and harness files are in force, what is wired (and the exact script the hook runs) and whether the wired command can run, whether `notes_root` is a real folder, which routed folders do not exist, which routes have no index note, which route patterns (or `know_marker`, or `index_names` entries) will not compile or format, whether any scoped directory is missing on disk, whether a custom nudge template is malformed, the killswitch, then the suite — ending in a plain verdict, and exit 1 while anything is unhealthy (a present killswitch included).
- **`install`** wires the `UserPromptSubmit` hook. **REFUSES unless the suite passes.** On a fresh copy it first creates the live settings file from the example, so your routes have a file to live in.
- **`prompt`** is the hook entry point. Not for a human to run: it reads the message on standard input, and prints nothing unless a route matches.
- **`history <subject>`** a subject's whole story, assembled from the dated notes instead of kept in a note. `--also TERM` adds another spelling for one run, `--since YYYY-MM-DD` starts later, `--limit N` shows the last N, `--full` prints the matching lines under each entry. Read-only: it writes nothing.
- **`catchup [<subject>]`** the whole brief a fresh session needs, assembled rather than stored. With no argument: the most recent day on record — what the last sitting was doing, in full, and the day's other sittings in order. With a subject: where it stopped, the whole timeline, what is still open on the board, and which notes hold the knowledge. `--full` prints more of the stopping point. Read-only.
- **`uninstall`** removes it, and says out loud that nothing then reminds the agent the notes hold the answer.
- **Killswitch: `touch` the file named by the `killswitch` setting (on Windows, `New-Item` it).** Empty, or left as the shipped `REPLACE_ME`, it defaults to `~/.<agent>_notes_router_off`.

## Gotchas

- **`history` only knows what your dated notes actually say.** A sitting that did real work and wrote a vague heading returns a vague line. That makes those headings the product rather than decoration, which is worth knowing before you rely on them.
- **`history` matches literally, never as a regex**, so a subject holding a dot or a bracket searches for itself. A term that starts and ends alphanumeric gets word boundaries, so `get` cannot match `gadget`.
- **Patterns are keyword-shaped and WILL miss phrasings nobody anticipated.** *"What did we decide about the thing with the pricing?"* matches nothing. **So this is a nudge on top of whatever map of your notes the agent already carries** -- the two fail for different reasons, and a missed pattern is not a silent hole when something else still names the folders.
- **A false positive costs one line; a false negative costs what we already had.** Every ambiguous call resolves toward silence.
- **It nudges, it never blocks.** A human's message is not a tool call to refuse.
- **Adding a route means adding a pattern AND checking the folder has an index note.** `doctor` reports the second half.
- **`hook_marker` is normalised to a single token and is install-time-sticky.** Whitespace in the value becomes `-` on both sides of the match, so a multi-word marker cannot orphan its own entries — but CHANGING the marker after install does: run `uninstall` BEFORE renaming it.
- **The nudge's words come from the `nudge_template` setting** ({where} = the folder index as an absolute path; when several routes match, the first three are named; a route whose folder exists but has no index note yet is named honestly as "the folder … (no index note yet)"), so the line the agent reads is your phrasing. Leave it empty and a plain built-in line is used instead — and a malformed template (a stray brace, a wrong placeholder) falls back to that same built-in line rather than muting the router, with `doctor` naming the problem.
- **Deleting or moving this folder without `uninstall` does not break your sessions.** The wired command opens with an existence guard, so a missing script is a silent no-op rather than a failing hook — but the dead entry stays in your settings until `uninstall` (or a fresh `install` from the new home) cleans it up.
- **`install` pins the interpreter that ran it into the wired command.** Run it with the python you will still have next month, not a throwaway virtualenv — a vanished interpreter shows up in `doctor` as a dead command.
- **Re-running `install` overwrites the previous `.bak-notes-router`** with the already-installed state; `uninstall` writes its own `-uninstall` backup, so the two never clobber each other.

## Updating and removing

**Update:** replace this folder's shipped files with the newer copy — your `jaredrhod_notes_router_settings.json` lives only on your machine and survives — then run `install` again. Install replaces its own marker-tagged hook wholesale, so re-running it IS the update.

**Remove:** run `uninstall` (it backs up the harness settings and strips only this skill's hook), then delete the folder. Deleting the folder first is survivable — the wired command fails open when the script is gone — but the dead entry waits in your settings until it is cleaned up.

## Settings

`notes_root` (the folder your notes live in) · `board` (your open-work note, which `catchup` reads for what is still open on a subject; empty skips that section) · `skip_dirs` (folders `catchup` never reads for subject notes) · `daily_dir` (the folder holding your dated notes, which `history` reads; empty searches the whole tree) · `history_aliases` (a subject mapped to its other spellings, so a renamed thing returns its whole life) · `routes` (one pattern per top-level folder) · `test_cases` (the suite's own cases, written against YOUR routes) · `know_marker` (the regex that says a message is asking what is true) · `nudge_template` (the words of the line the agent reads; `{where}` is the index it names) · `index_names` (what counts as a folder's index note, tried in order; `{folder}` is the folder's own name, `{name}` is that name with any leading ordering prefix removed, and `{num}` is that ordering number on its own, empty when the folder has none — and the match falls back to a case- and punctuation-insensitive comparison when nothing matches exactly, so most conventions need only `{name}.md`) · `claude_settings` (the harness settings file the hook is wired into) · `hook_marker` (how this skill recognises its own entry) · `only_in_dirs` / `never_in_dirs` (which sessions receive it; never wins) · `killswitch` (touch that file to silence it) · `agent` (names the default killswitch path) · `audit_recorder` (a Python script to notify when this writes to harness settings, called as `record --path <file> --tool <name> --verb <verb>`; empty means nothing is called, and empty is the shipped default) · `house_gloss` / `house_fires_on` (slots for the words YOU use for this job, read by the catalog and card-gate skills that ship alongside this one, when installed; empty is fine) · `record_notes` (where YOUR record of this install lives; read by no code here, and empty is correct on day one). `SKILL_LIVE_DIR` overrides where settings are read from, for testing — an install run under it does not carry the override into the wired hook, and `install` says so.

## Sharing it

Point `notes_root` at your notes, write your own `routes` and `test_cases`, run `install`. It refuses to install unless its suite passes and backs the settings up first (when one exists to back up). **A non-technical user never leaves the terminal:** one command, no OS permission, no credential, no scheduled job, no network use by the program itself (the launcher may fetch a Python runtime once, and says so first), and a killswitch that is a single `touch`. Leaving `only_in_dirs` empty is the safe default — but a user-level hook fires in EVERY session on the machine, so if this machine also runs other projects (code you develop, a second agent), set `only_in_dirs` to the folder your notes-reading agent runs from, or every project gets nudged toward notes that are not its business.

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
