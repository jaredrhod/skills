---
name: jaredrhod_card_gate
description: "MANDATORY before touching the card gate, any fires_on declaration, or the session card ledger. Load BEFORE you edit, install, or debug the control that refuses work when its card was never read."
gloss: "refuses work when the card was never read"
share: public
requires: [terminal]
runs_on: claude-code
windows: tested
anywhere_test: python3 card_gate.py test
---

## Harness settings

Automatic hooks are wired into Claude Code. `harness` stays `claude-code`, the shipped value. `hooks_file` names the file the hooks are written into, and the system setup fills it in. Left empty, the older `claude_settings` key is used instead, and with both empty the hooks go into Claude Code's own settings JSON.

# card-gate

**What it does:** refuses to let a skill's job begin when that skill's card was never loaded this session. Not advice, not a reminder — a **block**, returned to the agent.

## The failure it exists to stop, and why the catalog could never fix it

Measured on a 16.5-hour session: **570 skill commands, 6 cards opened.**

The obvious reading is that the agent lost its skill list. That was half of it, and `jaredrhod_skill_presence` fixed that half. **The other half is the one that matters here:** the catalog was fully present, complete, with every description, for the **five hours before the first compaction** — and the failure happened anyway.

So there are two diseases and only one of them is about delivery:

| | failure | fixed by having the catalog? |
|---|---|---|
| **F1** | not knowing the skill exists | **yes** |
| **F2** | knowing it exists, remembering the command, skipping the card | **no. 570 to 6.** |

**F2 cannot be fixed by anything the agent is merely told**, because being told is exactly what already failed. It needs a refusal.

## THE DESIGN: one rule, one ledger, two watchpoints

**The whole model in one sentence: every skill declares when it fires, and the machine refuses to let that work start without the card.**

That sentence is the entire thing a person has to learn. Everything below is plumbing.

**Two watchpoints, because work begins in exactly two ways** — and this is NOT two classes of skill, which was the design that got rejected on the way here. It is one rule with two places to stand:

- **`PreToolUse`** — the agent is about to act. A declared signature matches and the card is not in the ledger: **BLOCK**, exit 2, message to the agent, never a dialog for the owner.

  **The block message SAYS that nothing ran, rather than implying it.** "Run the command again" leaves a reader free to conclude the part the gate did not object to went through — and a chained line reads exactly that way. **It does not: the block happens before the tool does, so no part of the command executed.** Believing otherwise means working from a picture of the disk that is wrong, at the one moment attention is already broken by an interruption, which is where a message earns its keep. Two suite cases hold the sentence in place.

  **And it distinguishes NEVER READ from READ-THEN-STALE, because those are different facts wanting different reactions.** One means go and read something new; the other means you have drifted and must refresh. A stale block names how many turns ago the card was read and says the ageing is deliberate. Reporting both as "never loaded" is worse than useless: it contradicts a ledger that plainly holds the load, which sends a reader hunting a bug in the recorder instead of simply re-reading. Three suite cases hold it.
- **`UserPromptSubmit`** — the owner is about to ask. A request pattern matches: inject one line naming the skill, in the **recency slot**, which is the highest-attention position in the context.

**Why the second one is not a consolation prize.** Some skills fire no tool at all — writing a headline is the agent emitting text. Their trigger genuinely IS the request, so the prompt is the CORRECT watchpoint for them, not a weaker substitute for a real one.

**An earlier cut of this design split the skills into gated and un-gated, and that split was a mistake** — the matcher was too narrow, not the skills too abstract. Most skills with no code of their own still fire on something perfectly watchable: a `git push`, a scheduler command, a media tool, an MCP tool name. Only the pure-judgement handful genuinely need the prompt watchpoint.

## `fires_on`, and why the default means nobody writes 63 lines

A signature is `kind:value`, and there are four kinds:

| kind | fires when | example |
|---|---|---|
| `path` | a command RUNS something under that folder | the derived default |
| `cmd` | a Bash or native PowerShell command matches the regex | `cmd:\bgit\s+(commit\|push)\b` |
| `tool` | the tool name matches the glob | `tool:mcp__example__*` |
| `ask` | the owner's message matches the regex | `ask:\b(thumbnail\|subject line)\b` |

**The derived default is always present and declarations are ADDITIVE.** Every skill implicitly owns "running my own code," so the large majority need no line at all; a skill only declares when its job also starts somewhere else. **An early cut REPLACED the default instead of adding to it**, which silently un-gated every skill that declared anything — the exact class of bug where the fix looks like it is working. What the default recognises as "my own code": `.py`, `.sh`, `.js`, `.rb`, `.pl`, `.cmd` and `.bat` files, plus anything run through an interpreter word (`python3`, `py`, `bash`, `node`, `ruby`, `uv`, `cmd`, `powershell` and their kin) — **named by a bare word, by a full path, or with a `.exe` on it**, since a virtualenv python, a system32 `cmd.exe` and a plain `bash` are all the same thing doing the same job. An extensionless entry point fires only through its interpreter. **`.cmd` and `.bat` are in that list because a Windows entry point is a batch launcher invoked by NAME**, with no interpreter word in front of it: leave them out and neither arm sees it, the derived default never fires, and a skill's job starts on that OS with its card unread while every check reads green.

**How to write a declaration in the frontmatter — single quotes, always:** `fires_on: ['cmd:\bgit\s+(commit|push)\b', 'tool:mcp__example__*']`. In YAML single quotes a backslash stays literal; a double-quoted `"\s"` is not legal YAML, and one such value can cost the card its whole frontmatter — name, description and all.

**`path:` fires on execution, never on reading.** `python3 <folder>/x.py` fires; `cat <folder>/SKILL.md` does not. That distinction is load-bearing: a gate that blocked reading a card would make the only cure look like the disease.

**Declared, never derived**, by the same test `depends_on` and `requires` pass: only the author can know that a `git push` means "this is my job." A machine cannot infer intent from prose.

**`house_fires_on` — the owner's own trigger words, in LIVE settings, never the card.** A card ships, so its frontmatter cannot carry the words the owner actually uses (a business name, a shorthand) without leaking them — and a genericized card stops firing on exactly those words. Any skill's `*_settings.json` may carry `house_fires_on`, the same `kind:value` format, read additively beside the card's declarations; the `.example` twin is never read. The same split as the catalog's `house_gloss`: generic sentences where strangers read, the owner's words where the owner's machine listens.

## Three matching rules that are easy to get wrong

- **`~` and the absolute path are the same folder.** The COMMAND is expanded, not just the signature, or `bash ~/.claude/skills/x/x.sh` matches nothing — and commands are written with `~` constantly.
- **Quoted text is DATA, not a command.** Quoted spans are blanked before a `cmd:` match, so `echo "remember to git push later"` does not demand the publishing card. The same trap bites any command matcher: a password gate on destructive commands will demand a password for a pure read whose grep pattern happens to contain `rm`. **The cost, stated rather than hidden: `bash -c "git push"` no longer fires.** For a gate whose miss is one unloaded card and whose false positive is a blocked tool call, that trade runs the right way.
- **The PreToolUse matcher is DERIVED**, never hand-written. Hand-written it is wrong in both directions at once: too narrow and a declared `tool:` signature never fires, too broad and every tool call on the machine pays a subprocess to learn nothing. `install` computes it from what skills actually declare.

## Scope: a user-level hook fires in EVERY session on this machine

`only_in_dirs` and `never_in_dirs`, with **`never` checked FIRST** because the exclusions are subfolders of the allowed root. Another agent's tree can sit inside this one, and a prefix-matching allowlist alone would hand it a block naming a skill it does not have.

**A worked example:** `only_in_dirs: ["~/agent"]` with `never_in_dirs: ["~/agent/show", "~/agent/second-persona"]`. Prove it the only way that counts: fire one identical blocked command from three directories and confirm it blocks in the agent's own root and stays clean in each excluded subtree.

**An empty `only_in_dirs` fires everywhere**, deliberately, so installing this changes nothing about who receives it until someone narrows it on purpose.

## The two laws in the code

**Every hook FAILS OPEN.** Any exception, any malformed input, any unreadable card: exit 0 and let the tool call through. The wired command is held to the same law: a missing folder, a missing interpreter, or a Python finder with no answer all stand the hook down, so the only thing that can ever return a block is this program deciding to. This sits in front of every tool call in the session, so a bug here costs far more than a miss. Proven against garbage stdin and empty stdin.

**`PreCompact` WIPES the ledger, and the reason got sharper rather than weaker.** A compaction does not delete a card — it re-attaches the most recent invocation of each, clipped to the **first 5,000 tokens** inside a **combined 25,000-token budget**, dropping the rest with nothing naming which. So afterwards the agent holds a partial card that **reads as complete**, which is worse than holding none, and a surviving "loaded" record would wave it straight through.

## A CARD DECAYS WITH NO EVENT TO ANNOUNCE IT

`PreCompact` covers the case where something *fires*. **A long session is the same decay by a different road, and nothing fires at all.** A card read hundreds of thousands of tokens ago is not meaningfully in front of the agent; the ledger still says loaded, and no compaction, error or signal says otherwise.

**Without an age, this gate answers "did a load happen this session?" when the question is "is the card still there?"** Those two agree in a short session and drift badly apart in a long one -- which is the same silent shape as the 570-to-6 it was built to stop.

So an entry **ages out after `card_ttl_turns` user turns** (default 15). **Turns, not wall clock:** an idle session does not decay and a busy one does, and the `UserPromptSubmit` hook is already wired, so counting context distance costs nothing that was not already being paid. `card_ttl_turns: 0` disables ageing and restores the original once-per-session behaviour.

**An unstamped entry is never fresh.** The pre-ageing ledger was a flat list with no turn on it, and an entry whose age cannot be judged must not be waved through -- that is precisely the staleness this exists to end. The practical effect is that the upgrade expires every card in whatever session is running when it lands, once, which is the correct answer rather than an inconvenience.

## The run

- **`python3 card_gate.py read <skill>`** prints that skill's complete instructions, and only prints: on Claude Code the gate is satisfied by loading the card with the Skill tool, never by reading it this way.

**On Windows type `run.cmd <verb>` where these say `python3 card_gate.py <verb>`** — so `run.cmd install`, `run.cmd doctor`. That launcher exists because **`python3`, `python` and `py -3` all fail on a stock Windows machine**: Windows ships no Python, and the `python` name that IS there is the Microsoft Store execution alias, a zero-byte stub that passes every existence check and then exits 9009 without running anything. `run.cmd` makes each candidate ANSWER rather than merely locating one, and downloads the official signed Python runtime into the user profile when nothing on the machine does. **It announces before it downloads anything.**

- **`python3 card_gate.py test`** the suite. Run it after any change to the code or to a signature. It is fixture-driven — synthetic skills built in a temp root, torn down after — so it passes or fails identically on every machine; nothing in it depends on which skills this install actually has.
- **`python3 card_gate.py doctor`** what is wired, the matcher, how many skills are on the derived default versus hand-declared, the scope, the killswitch, then the suite.
- **`python3 card_gate.py install`** first creates the live settings file from the example when missing, then wires all four events: `PreToolUse` blocks, `UserPromptSubmit` nudges and counts the turn, **`PostToolUse` is what RECORDS a card load into the ledger**, and `PreCompact` wipes it. **REFUSES if the suite does not pass**, so a gate nobody has proven never goes in front of a tool call.
- **`python3 card_gate.py uninstall`** removes it, and says out loud that nothing then stops a skill's code running without its card.
- **`pretool`, `posttool`, `precompact` and `prompt` are the four hook entry points.** They appear in the usage line because the harness calls them; they are not for a human to run.
- **The killswitch is one command:** `touch ~/.<agent>_card_gate_off` (on Windows, `New-Item` with that path), where the exact path is the `killswitch` setting and `doctor` prints it. The two watchpoints that ACT on you check it first, so nothing is blocked and nothing is injected; the bookkeeping — the turn counter, the card-load recorder, the compaction wipe — keeps running, which costs you nothing while the gate is off and means ageing stays honest when it comes back on.

## Gotchas

- **A false positive costs a blocked tool call; a false negative costs what we already had.** Every ambiguous call in here is resolved toward missing rather than blocking, on purpose — an interpreter word only counts at command position (so searching a folder for `exec` is reading), a quoted mention of a path only counts when something stands ready to run it, a `cd` (or `popd`) away from a skill folder ends that folder's claim on the rest of the line, and an interpreter that is busy running its own non-skill script does not claim a skill file piped to it or handed to it as an argument — `cat <folder>/SKILL.md | python3 fmt.py` is reading, while piping skill code into a BARE interpreter still fires.
- **Deleting or moving this folder without `uninstall` does not brick your sessions.** Every wired command opens with an existence guard that exits 0 when the script is gone, so the gate stands down instead of blocking every Bash call and prompt on the machine with the killswitch out of reach. After a MOVE, a fresh `install` from the new home adopts and replaces the old entries; after a DELETE the program is no longer there to clean up, so remove the marker-tagged entries from your harness settings by hand.
- **A skill folder with a very generic name (`tools`, `scripts`, `bin`) will claim relative invocations of same-named folders elsewhere** — `python3 tools/build.py` in an unrelated repo reads as running the `tools` skill. Distinctively named skill folders avoid it, and the block is always satisfiable (load the card) or killswitchable.
- **If the ledger cannot be written, the gate stands down** — nothing recordable means nothing demandable, or the block would repeat forever with no way out. `doctor` reports that state and fails on it.
- **`ask:` patterns are keyword-shaped and will miss phrasings nobody anticipated.** That is why a plain list of your skills in your own always-loaded config is still worth keeping: it fails INDEPENDENTLY of the matcher, so a missed pattern is not a silent hole.
- **The ledger records loads made through the Skill TOOL.** A card that reaches context some other way (a harness that reports a typed `/slash` command differently, a hand-pasted card) may not be recorded — and the cure in every block message, calling the Skill tool, always is.
- **Editing a signature changes behaviour without touching code**, because signatures live in each skill's own frontmatter. Run `test` after any edit anyway; the suite asserts real phrasings. **After a `tool:` edit, run `doctor` too** — the PreToolUse matcher is derived at install time, `test` cannot see the wiring, and `doctor` is the check that reports a stale matcher (then `install` refreshes it).
- **`install` pins the interpreter that ran it into the wired commands.** Run it with the python you will still have next month, not a throwaway virtualenv — a vanished interpreter shows up in `doctor` as a dead command, and the hooks stay silent (never blocking) until a re-install.
- **A skill whose folder name and frontmatter `name` disagree produces a block the Skill tool cannot satisfy** — the ledger records what the Skill tool was called with, the block demands the folder name. Keep them equal; the skill standard already enforces it.
- **Re-running `install` overwrites the previous `.bak-card-gate`** with the already-installed state; `uninstall` writes its own `-uninstall` backup, so the two never clobber each other.
- **The ledger is ONE FILE PER SESSION**, so a second window starts empty rather than inheriting -- and, because several sessions routinely run at once on a real machine, no session can evict another's loads. The first design shared one file keyed by a single session id, and every concurrent session stomped the rest: the gate then blocked cards that had truly been read minutes earlier. Stale session files prune themselves after a week. Each session pays its own card loads, and, per the ageing rule above, pays again for anything held too long. One residue inside a single session, stated: loading several cards in ONE message fires their recorders concurrently, and the last writer can drop a sibling's record — the write is atomic so the file never tears, and the cost is one repeat block on a card that then records cleanly when loaded again, never a wave-through.

## Settings

`skills_root` (the folder of skills whose declarations it reads) · `claude_settings` (the harness settings file it wires into) · `hook_marker` (how it recognises its own entries) · `card_ttl_turns` (how many turns a loaded card stays fresh; 15 by default, an explicit 0 disables ageing, and a blank rides the default) · `state_dir` (where the per-session ledgers live; empty uses a hidden folder in your home directory) · `killswitch` (touch that file and every watchpoint stands down) · `only_in_dirs` / `never_in_dirs` (which sessions the gate acts in; never wins — the Scope section has the worked example) · `agent` (names the default killswitch and state paths) · `never_gate_tools` (tool names that are never gated, so loading a card can never be blocked by the gate) · `audit_recorder` (a Python script to notify when this writes to harness settings, called as `record --path <file> --tool <name> --verb <verb>`; empty means nothing is called, and empty is the shipped default) · `house_fires_on` (extra signatures in YOUR words; the example ships the empty slot) · `record_notes` (where YOUR record of this install lives; read by no code here, and empty is correct on day one). Two environment variables override paths for testing: `SKILL_LIVE_DIR` (where settings are read from) and `CARD_GATE_STATE_DIR` (where ledgers are written).

## Updating and removing

**Update:** replace this folder's shipped files with the newer copy — your `jaredrhod_card_gate_settings.json` lives only on your machine and survives — then run `install` again. Install replaces its own marker-tagged hook entries wholesale, so re-running it IS the update: nothing stacks, and none of your hooks are touched (the settings file itself is rewritten with standard two-space formatting).

**Remove:** run `uninstall` (it backs up the harness settings and strips only this skill's hooks), then delete the folder. Deleting the folder first is survivable — every wired command fails open when the script is gone — but the dead entries wait in your settings until a fresh `install` from somewhere replaces them or you remove the marker-tagged entries by hand.

## Sharing it

Run `install` (Python 3.8 or newer; on Windows `run.cmd install`, which brings its own interpreter when the machine has none) — the shipped example already points `claude_settings` and `skills_root` at the standard locations, so there is nothing to edit unless yours live elsewhere. It computes its own matcher, refuses to install unless its suite passes, and backs the settings up first. **A downloader never leaves the terminal:** one command, no configuration, no OS permission, no credential, no scheduled job, no network use by the program itself (the launcher may fetch a Python runtime once, and says so first), and a killswitch that is a single `touch` if it ever gets in the way. Leaving `only_in_dirs` empty is the safe default and needs no decision at all. Cost, stated: every gated tool call pays one short Python process that reads the skill cards — roughly 30 ms for a simple call against a 74-skill root on a recent Mac, growing with the size of the skills root and the length of a Bash command (a many-segment line can reach ~170 ms).

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
