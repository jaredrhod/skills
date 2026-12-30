---
name: jaredrhod_skill_presence
description: "MANDATORY before changing how skills reach the agent, or touching the generated skill catalog in the boot config. Load BEFORE you edit hooks, settings, or that fenced block."
gloss: "keeping the skill catalog in context"
share: public
requires: [terminal]
runs_on: claude-code
windows: tested
---

## Harness settings

Automatic hooks are wired into Claude Code. `harness` stays `claude-code`, the shipped value. `hooks_file` names the file the hooks are written into, and the system setup fills it in. Left empty, the older `claude_settings` key is used instead, and with both empty the hooks go into Claude Code's own settings JSON.

# skill-presence

**What it does:** keeps the skill catalog in front of the agent at all times, using two copies with different jobs. The **permanent** copy is generated into the boot config, which is re-sent every turn and survives a compaction. The **hook** copy re-prints it on the compact event, as the backstop for when the permanent one is stale or missing.

## The failure it exists to stop (measured from the user end)

The report was an all-day session where skills went almost entirely uncalled, and a request to hard-code the fix. The measurement said the skills were never ignored:

| | |
|---|---|
| skill code run via Bash | 570 calls across 39 of 69 skills |
| skill CARDS opened | 6 |
| between the two compactions | 185 calls, **zero** cards |

**The skill listing is the ONE startup element the harness does not reload after a compact.** Everything else in the startup payload comes back. That one does not, so after a compaction the agent does not know what it owns.

**Nothing errors when this happens.** The commands still work, because the agent remembers the paths out of the transcript. Only the procedures around them are gone, so it presents as an agent ignoring its own tools rather than one that was never handed them. The only thing that caught it was a human noticing.

**Cards are a different story and the difference matters.** A compaction DOES re-attach the most recent invocation of each skill, keeping the first 5,000 tokens of each inside a combined 25,000-token budget. So cards come back CLIPPED, from the last call only, and once that budget is spent the rest are dropped with nothing saying which. That is still a reason to reload a card; it is not the same as the card being deleted.

## Why the permanent copy is the primary and the hook is the backup

Context arrives in two layers with completely different survival properties. The boot config is re-sent every turn and survives a compaction. The conversation, including the harness's skill listing, does not.

So the catalog belongs in the layer that survives:

| approach | cost per turn | survives a compact | cap |
|---|---|---|---|
| `SessionStart` hook alone | nothing except at a compaction | it restores it afterwards | **10,000 chars, hard cliff** |
| `UserPromptSubmit` hook | the whole payload, **uncached**, every message | n/a, re-fires | 10,000 chars |
| **fenced block in the boot config** | **near nothing; it sits in the cached prefix** | **yes, natively** | **none** |

`UserPromptSubmit` is the only event that fires every turn, and it was rejected on cost: its output lands at the end of context, which changes every message, so it is never prompt-cached. The fenced block rides the stable prefix instead and is effectively free after the first turn.

**The one honest tradeoff:** the fenced block is a snapshot written by `write`, where the hook reads descriptions off disk at fire time. Add a skill mid-session and the block is stale until it is regenerated. `doctor` reports STALE for exactly this reason, and the hook covers the gap.

## THE CLIFF, which is why chunking exists

The harness caps **each** hook output string at **10,000 characters** (`code.claude.com/docs/en/hooks`). Per issue #44086, closed as not planned, **going over does not cost you the overflow: you get 2,000 characters, not 10,000.** One character over and four fifths of the payload is gone.

That is exactly what happened on 2026-08-24. The catalog came to 12,592 characters, so **65 of 74 skills went to a file instead of into context**, and nothing reported it. The old `doctor` printed `payload: 12592 bytes` the whole time, as a neutral fact, with no idea it was a number that mattered.

**The cap is PER hook output, not aggregate**, and multiple hooks on one event run in parallel. So the fix is more entries rather than shorter descriptions: `install` measures the catalog, divides by the local ceiling, and writes however many `--chunk=K/N` entries it takes. Nothing is trimmed to fit a container when a bigger container is one settings entry away.

**A slice that still will not fit DEGRADES rather than vanishing.** `restore` produces the N it was installed with (or fewer, when there are fewer skills than chunks), stepping descriptions down a ladder (full, then dropping the redundant `Load ...` sentence, then the trigger clause alone, then names only) until every piece fits. **That direction is deliberate:** a chunk the installer never wrote has no hook entry to emit it, so it would go silent, which is the entire failure class this skill exists to end. Shorter is survivable; missing is not.

## The permanent copy UPDATES ITSELF, which is the difference between a fix and a chore

**Chunk 1 rewrites the block on every `SessionStart`, on every source, silently, before it decides whether to print anything.** So a skill added, renamed, or re-described since the last session is picked up at the next session boundary with nobody running a command.

**Why that had to be built rather than documented.** A generated block that only refreshes when someone remembers `write` is a stale map waiting to happen, and a stale map is worse than no map because the next session believes it. It was proven the hour it shipped: one description was edited and the block went stale instantly. `doctor` caught it, but only because somebody ran `doctor`.

**Proven both directions:** the block was deliberately corrupted to zero skills, a `startup` hook was fired, and it came back at 74 with **zero bytes printed to context** — `startup` is not a `fire_on` source, so the refresh happened and the catalog did not print.

**The refresh will never CREATE a fence, only fill one.** Unattended fence creation is a placement decision, and those belong to `install`, where a human is watching.

## The run

From this folder:

**On Windows type `run.cmd <verb>` where these say `python3 skill_presence.py <verb>`** — so `run.cmd install`, `run.cmd doctor`. That launcher exists because **`python3`, `python` and `py -3` all fail on a stock Windows machine**: Windows ships no Python, and the `python` name that IS there is the Microsoft Store execution alias, a zero-byte stub that passes every existence check and then exits 9009 without running anything. `run.cmd` makes each candidate ANSWER rather than merely locating one, and downloads the official signed Python runtime into the user profile when nothing on the machine does. **It announces before it downloads anything.**

- **`python3 skill_presence.py install`** — fence first (created if the file has none, refused if damaged or not UTF-8), then the live settings file is created from the example when missing and the resolved config path is PINNED into it, then it measures and wires that many `SessionStart` chunks, then writes the permanent copy. Re-runnable: it replaces its own entries wholesale, so a changed chunk count self-corrects.
- **`python3 skill_presence.py write`** rewrites the fenced block only. Rarely needed by hand now that the block refreshes itself; useful to see the result immediately.
- **`python3 skill_presence.py doctor`** prints every number as a **verdict** against the cap: per-chunk size and headroom, how many more skills fit before another chunk is needed, whether the wired chunk count still covers the catalog, and whether the permanent copy is current. Exit 1 on any finding.
- **`python3 skill_presence.py uninstall`** removes the hook entries and says plainly that the fenced block is left behind.
- **`python3 skill_presence.py test`** the suite. Fixture-driven: every case builds its own skills folder and its own config file in a throwaway directory, so it proves the SKILL rather than the machine. It aims at the two laws and the cliff -- `restore` failing open on anything, `write` refusing a missing, duplicated or reversed fence rather than guessing, no chunk ever exceeding the harness cap, and a slice that will not fit degrading instead of going silent.
- **`python3 skill_presence.py restore --chunk=K/N`** is the hook entry point. Not for a human to run.

## The two laws in the code

**`restore` FAILS OPEN, always.** Any exception, any malformed input, any unreadable skill folder: it prints nothing and exits 0. A SessionStart hook that crashes or blocks would damage every session on the machine, and the thing it protects is not worth that.

**`write` only ever substitutes BETWEEN one healthy fence pair.** A missing fence is reported, never invented — and a DAMAGED one (a duplicated marker, a reversed pair, half a pair) is refused with the repair named, because guessing at a damaged fence is how a generator eats what a human wrote beside it. A generator that decides its own placement will eventually place something where a human did not want it.

## Gotchas

- **It fires only on `compact`.** The harness re-injects the listing itself on `startup` and `resume`, so firing there would pay for something already said. Proven in the transcript: `SessionStart:resume` at 02:26:17, a full catalog at 02:26:31.
- **The payload is only as good as the descriptions.** This restores names and descriptions, not cards. A description written as a definition restores a list the agent reads past, which is why descriptions written as TRIGGERS are the other half of this fix and not a separate concern.
- **It cannot catch the other failure.** If the agent remembers a skill exists and runs its code without loading the card, nothing here fires. That is the job of the card-gate skill that ships alongside this one, and it is a different mechanism.
- **`doctor` exits 1 when the block is stale**, which is normal immediately after any skill edit; the fix is `write`, not an investigation. A BROKEN fence (duplicated, reversed, or half a pair) is named outright instead, and its fix is repairing the markers by hand — `write` refuses to guess at one.
- **Deleting or moving this folder without `uninstall` does not break your sessions.** Every wired command opens with an existence guard, so a missing script is a silent no-op rather than a failing hook — but the dead entries stay in your settings until `uninstall` (or a fresh `install` from the new home) cleans them up.
- **`hook_marker` is normalised to a single token and is install-time-sticky.** Whitespace in the value becomes `-` on both sides of the match, so a multi-word marker cannot orphan its own entries — but CHANGING the marker after install does: run `uninstall` BEFORE renaming it.
- **`fence_name` is install-time-sticky too.** Renaming it after install orphans the OLD block in your config — the next `install` appends a fresh pair and nothing ever rewrites or removes the frozen one, which is exactly the stale map this skill exists to end. Delete the old block by hand when you rename the fence.
- **`install` pins the interpreter that ran it into every wired command.** Run it with the python you will still have next month, not a throwaway virtualenv — a vanished interpreter shows up in `doctor` as a dead command.

## Settings

`skills_root` (the folder of skills to catalog) · `primary_note` (the always-loaded config file holding the permanent block; empty means `install` finds it — `./CLAUDE.md` then `~/.claude/CLAUDE.md` — and PINS the resolved path back into the live settings, so the hook's refresh cannot follow a session's cwd into some other config file) · `fence_name` (the marker pair it writes between) · `claude_settings` (the harness settings file) · `hook_marker` (how it recognises its own entries) · `fire_on` (which session sources print the catalog; `compact` by default, because the harness re-sends the listing itself on the others) · `hook_output_limit` (the harness's per-hook character cap) · `chunk_ceiling` (the size it targets per chunk; the code clamps it to that cap, and `doctor` flags a value set above it) · `audit_recorder` (a Python script to notify when this writes to harness settings, called as `record --path <file> --tool <name> --verb <verb>`; empty means nothing is called, and empty is the shipped default) · `house_gloss` (a short label in YOUR OWN words for this skill's catalog row; empty is fine) · `record_notes` (where YOUR record of this install lives; read by no code here, and empty is correct on day one). `SKILL_LIVE_DIR` overrides where settings are read from — and where `install` creates and pins the live file — for testing.

**One thing worth knowing before you install it:** building the catalog means opening every skill folder under `skills_root` and reading each one's `SKILL.md`, and it also reads any live `*_settings.json` beside them for an optional `house_gloss` — a short label in your own words that rides in the catalog row. Nothing is written to those files and nothing leaves the machine, but it does mean this program reads its neighbours' settings, so it is said here rather than discovered.

## Updating and removing

**Update:** replace this folder's shipped files with the newer copy — your `jaredrhod_skill_presence_settings.json` lives only on your machine and survives — then run `install` again. Install replaces its own marker-tagged chunks wholesale, so re-running it IS the update.

**Remove:** run `uninstall` (it strips only this skill's hooks and says the fenced block stays for you to delete), then delete the folder. Deleting the folder first is survivable — every wired command fails open when the script is gone — but the dead entries wait in your settings until they are cleaned up. Two backups of your harness settings survive both steps and are yours to delete by hand: `.bak-skill-presence` from the last install, and `.bak-skill-presence-uninstall` from the removal. **They carry deliberately different names** — one file for both would mean uninstalling destroyed the pre-install copy, which is the only record of what your settings looked like before this skill ever touched them.

## Sharing it

**One command, zero decisions, zero files opened by hand:** `python3 skill_presence.py install`. Leave `primary_note` empty and it finds the config file itself (`./CLAUDE.md`, then `~/.claude/CLAUDE.md`) and says which one it picked; it creates the fence if there is none, appending it under its own heading and leaving every word a human wrote untouched; it measures the catalog and wires however many chunks that takes. Nothing to name, nothing to place, nothing to size. The one machine that still gets asked for something: no `CLAUDE.md` exists anywhere — install wires the hooks and asks you to create the file (an empty one is fine), because creating a file in your home is a placement decision that stays yours.

**`doctor` ends by stating what installing this actually put on the machine** — the hook entries, the one fenced block, the live settings file, any backup, and the standing facts: *no scheduled job, no daemon, no credential, no OS permission, and no network use by this program*. That is the only question a stranger really has before running someone else's installer, so it is answered out loud rather than left to be discovered; the counts and paths are derived from the machine, and the standing facts are what the code contains.

**A non-technical user never leaves their terminal**, never sees a system dialog, and is never in a spot where the safe move and the obvious move differ. The failure it fixes is in the harness, not in any one install, so anyone running Claude Code with skills has it.

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
