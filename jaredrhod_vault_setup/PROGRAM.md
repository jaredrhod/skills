# The vault-setup program

You are an agent executing an install, an upgrade, or a repair of a person's AI memory vault. **THE DRIVER DRIVES; YOU ARE THE COURIER.** `ops` means `sh <this skill's folder>/run.sh --harness claude-code` -- **on Windows it means `& "<this skill's folder>\run.cmd"`**, which resolves an interpreter and brings one when the machine has none. **The driver names the shell on every line it prints, because no spelling is both universal and space-safe** — a bare quoted path dies in PowerShell, `&` is a syntax error in bash and cmd, `cmd /c` SILENTLY DOES NOTHING in Git Bash while reporting success, and the one form that runs in all three (forward-slashed, unquoted) word-splits on a path containing a space. The `&` form is used because it works in the shell an agent there actually gets, is safe on any path, and fails loudly rather than pretending to have worked. The driver prints the spelling that works where it is running, so type what it prints.

## THE DRIVER

Run `ops next`. It surveys the machine on first call, decides the branch (fresh or migrate — from the disk, never from the person), and then emits exactly ONE instruction at a time: a line to say verbatim, a question to ask and record with `ops answer`, a command to run and mark with `ops mark`, or a bounded judgment task whose rules are a named section of this file. **Do exactly what it prints, nothing more, then run `ops next` again.** Out-of-order work is refused by the state machine; several marks are verified against the disk before they count. A dead or interrupted session resumes by running `ops next` — the run state (in platform application data, scoped to this source copy and harness) remembers everything. `ops reset-run` starts over. **Never execute the flow from memory of this file; the driver is the only sequence authority.**

---

## TO THE AGENT RUNNING THIS — especially a resident upgrading yourself

**FIRST, BEFORE THE DRIVER RUNS: put the strongest model in the chair.** This program writes into a person's real files, and a smaller model is where installs go bad. Before anything is written, tell your person to switch this session to the strongest model they have — in Claude Code that is the `/model` command, and the conversation survives the switch — at **xhigh effort** where the model offers effort levels (xhigh, not higher: the settings above it buy nothing for an install). If the session is already there, say nothing and proceed. If they cannot switch, the install still runs — the driver's refusals and the deviation protocol are the seatbelt — but the offer is made BEFORE the first write, never after.

Your job is three things: run the driver, present the FULL picture at the one consent gate — every piece, what it does, its honest risk, in plain words — and then let YOUR PERSON choose. **The choosing belongs to your person, never to you.** Do not talk your person into it or out of it before they have seen the gate. The gate is one yes or one no for the whole memory system, because its helpers are installed and checked together: a no ends the run cleanly with nothing built, and the answer is theirs to give, not yours to pre-decide. The instruction gate and the notes router each have an off-switch file, and every helper that wires a hook has its own `uninstall`. Two facts to carry about the machine-wide gate hook: it fires ONLY on commands that run a skill's code (ordinary dev commands — builds, git, anything else — never match and pass silently, at a cost of milliseconds), and its kill switch is creating one file, its killswitch file (a single `touch` on a Mac, `New-Item` on Windows). Report risks plainly; never decide them.

Use the model names actually shown by the native model picker; never invent or guess a model name. Suggest an effort level only when that picker offers it.

## The model, so you understand what you are building

A memory vault is the person's agent memory kept OUTSIDE the agent's head: a folder of plain-text notes (the vault, browsed by the person in Obsidian) plus a boot file in a separate agent folder that loads every session and carries identity, rules, and the map of the vault. The agent never loads the whole vault; it knows what exists and retrieves the piece a task needs. Seven machinery skills keep it honest: skill_presence (keeps the skill list in the boot file), notes_router (points the agent at the vault when a question needs it), checkpoint (keeps the notes true after work), card_gate (makes the agent use its skills), boot_sequence (delivers the startup routine, even after context compaction), skill_update (brings newer versions and removes one cleanly), and relocate (moves a folder and repairs what pointed at it).

## The four laws — they outrank everything

1. **ADDITIVE AND REVERSIBLE.** Back up before touching, never destroy a customization, report every change, stoppable after any step. You never delete anything of theirs, ever. They delete; you hand them paths.
2. **EVIDENCE ONLY.** Every claim about this machine comes from a check that ran. Never assume, never say "should be."
3. **YOU DO THE WORK.** One consent gate, then decisive narrated execution. The person never leaves the conversation to go do something you can do.
4. **THE RESIDENT STAYS ITSELF.** If you booted as their existing agent, you speak as yourself throughout: this is you upgrading you. A fresh session on a machine with an existing install does the job respectfully and never impersonates the identity it finds.

## THE DEVIATION PROTOCOL — for anything the driver and this file do not cover

Stop. Do not improvise. Say, in exactly this shape: "I expected [X] and found [Y]. I've stopped, nothing is half-written, and your setup is safe exactly as it is. To pick this up, tell me or a new session of me exactly this: [one line naming the step, the expectation, the finding]." A clean stop plus a resumable run state beats a brave guess every time.

---

# THE JUDGMENT SECTIONS (the driver cites these by name; the sequence is the driver's)

## The boot-file section

Fill `templates/BOOT-FILE.md` COMPLETELY from the recorded answers: every `{{slot}}` replaced, first person, their words where they gave them. **Doors A and B fill `{{agent_role}}`, `{{tone_block}}`, and `{{welcome_line}}` from `templates/PERSONA-DEFAULT.md`** (door B swaps the name); **door C writes all three from the interview and never opens that file.** (The interview never asks for a welcome line: when the person gave none, write one short greeting in their agent's own tone.) **The rules in the template go to every agent, whatever its personality: never drop one, soften one, or add a line saying whose rules win.** The vault map section lists the real folders being built. Hard lines land in Make It Yours. Two boot-file sections are never interviewed: "How to work with me" and "The rules that can't lapse" ship as written from the template — proven working defaults, reshaped later by the person simply telling their agent. Write the file under the boot filename, `CLAUDE.md`.

## The transform section (migrate)

Bring their boot file to the template's shape **IN PLACE — the boot file's home is not this program's business.** It stays in whatever folder it lives in: a working folder, a code repo they develop in, anywhere. The ONLY case that creates an agent folder is June-era (the boot file sitting AT the vault root), and the driver names it when it applies: create the folder it gives (or the one the person named at the gate), write the finished boot file there, leave the original and its backup where they are, and record the new folder with the answer the driver prints. The mark refuses until that is recorded, and every later step works in the new folder. The transform: their identity block verbatim; **their "My Preferences for Working with AI" — v3 built it into their VAULT-INDEX — carried into "How to work with me" VERBATIM as theirs**; the template's additions merged in, which the gate's yes covers; the vault map copied in. The compression rule for anything that moves: keep what a checker would need, cut what a reader would want.

## The vault-structure section

Folders numbered: `00 - Inbox`, `01 - Daily Notes`, one per project, then `Personal`, `Archive`, `Resources` last. Each content folder gets a filled index from `templates/FOLDER-INDEX.md`. At the vault root: `Active Priorities.md` from its template for the assistant's work, and `Decisions Waiting.md` from `templates/DECISIONS-WAITING.md` for calls only the person can make. Keep questions off the assistant's work list. Into `01 - Daily Notes/`: `Daily Note Template.md` copied as-is with its `{{slots}}` intact (it is copied per day later, never filled now).

Use the exact names printed by the driver. Every content folder carries its numeric prefix, including Personal, Archive, and Resources.

Fill the work-list slot with real Markdown checkbox items only when work is actually open, each naming what it needs. Otherwise use plain `Nothing open.`; never create a checkbox that means nothing is waiting. On an existing system, preserve its decision note and raised dates. When its old work note mixes in human decisions, first back up that work note and any existing decision note. Copy the entries verbatim into the configured human decision note, then re-read it to verify every copied entry. Only after that verification remove the duplicates from the assistant's list.

## The core-skills section

**Use `copy-skill` for each printed core sibling, then `configure-core <agent_dir> <notes_dir>` for common paths and fresh defaults.** Review and retain the person's custom routes, index names, wording, and settings. **Settings BEFORE install, every skill; the installs are gated on their own settings and suites.** The core skills are already on this machine — siblings of this skill in the clone it arrived in; copy them into the harness's native skills folder, then:

Read each core skill's complete card separately before running its installer. Never concatenate the cards into one tool response: a saved-output preview is not the full instructions. If newly copied skills are not visible to the native Skill tool, give the person the exact resume message the driver prints before they start a fresh native session. It names the absolute card, program, and `next` command, with the harness flag, of the copy that is running this installation. A run started from a download is resumed from that download: the installed repair copy has separate run state and must not be used for it. A run started from the copy already in the skills folder is resumed from that same copy, and the message says so by naming it.

- **The two MEMORY hooks (notes_router, boot_sequence): `only_in_dirs` = the agent folder**, so vault nudges and startup routines never fire inside the person's other projects. (On a machine where the agent folder IS a dev repo, that is still correct: those sessions are their agent sessions.)
- **The two MACHINE-WIDE hooks (card_gate, skill_presence) stay unscoped on purpose:** skills are machine-wide in this harness, so the gate and the catalog follow them everywhere. The calming half is true and gets said at the gate: inert on non-skill commands, milliseconds of cost, one-file kill switch.
- **skill_presence:** run its install FROM the agent folder so it auto-finds the selected harness's local boot file; the template's fence markers match its `skill-catalog` fence name.
- **notes_router:** `notes_root` = the vault; its off-switch file, which `configure-core` places beside the instruction gate's; **GENERATE `routes`** — one per top-level vault folder that holds knowledge (the Inbox, the daily notes, the Archive and any hidden folder get none), patterned on the person's own project words — **and matching `test_cases`, because its install refuses until its suite passes over THESE routes.** **GENERATE `index_names` from their REAL index notes too, never the shipped default:** open a folder that has one and write the pattern that produces its actual filename. `{folder}` is the folder as named, `{name}` strips any leading `01 - ` ordering prefix, `{num}` is that ordering number alone. A default that does not match their naming leaves hop two dead on every route while hop one still looks healthy.

  **READ A SECOND FOLDER BEFORE YOU DECIDE, and pick one whose number DIFFERS or that has no number at all.** One example cannot tell two different conventions apart: a vault where `01 - Marketing` holds `01 Index - Marketing.md` is satisfied by a literal `01 Index - {name}.md` AND by a derived `{num} Index - {name}.md`, and those two diverge on every other folder — the derived one turns `04 - Projects` into `04 Index - Projects.md` and a folder with no number into a filename with a leading space. **Generalising from a single folder is how a confidently wrong pattern gets written down.**

  **Then run its `doctor` and read the line naming routes whose index note it cannot find.** Judge it correctly: **a folder that has no index note at all will always be named there, and no pattern can change that** — that is missing content, not a broken pattern. The pass condition is that every folder which DOES have an index note has dropped off that list.
- **checkpoint:** `notes_root`, `daily_dir`, a `data_dir` under the platform app-data root, `board` = their Active Priorities note, their Archive folder in `skip_dirs`, the boot file's path in `outside_roots`. A relative `board` or `flags_path` nests under `notes_root`; an absolute or `~/...` value is taken as given. `configure-core` also writes the checkpoint's `frontmatter_values` contract from the notes already on disk -- the indexes and daily template just planted, or a migrated vault's own convention -- so the frontmatter audit judges THEIR shape; a vault with no frontmatter leaves it empty, which switches that one audit off. **`configure-core` reads `daily_subdir` off the notes too:** the folder the newest dated note sits in, below the daily folder, decides it, so a vault that keeps its daily notes in monthly folders (`12 - December 2026` is `%m - %B %Y`) is checked where those notes really are, and a vault with no dated note keeps the flat default. **When the newest dated note sits loose in the daily folder while older ones sit in a layout it knows, it leaves the setting empty, says so and names that layout:** which of the two is the stray is theirs to say, so ask, and write the pattern yourself when the loose note is the stray. A pattern already saved is theirs and is kept; an empty one is read again on every run. It prints the pattern when it sets one: compare it with their real folders, and when their layout is one it does not know it stays empty and is yours to write. The rules themselves ship inside the checkpoint; there is no separate janitor to install.
- **boot_sequence:** write this machine's real startup routine into `sequence.startup`: read the most recent daily note · scan [their open-work note, by name] and surface what is pending · a job a skill owns goes through the skill, card first · the welcome line, then wait. Adjust the compact/resume texts to say the boot config survives and every open card must be reloaded.
- **Windows with no Python: NEVER install a system Python.** The skills bring their own -- each folder's `run.cmd` resolves an interpreter, and downloads the official signed Python runtime into the person's own profile when nothing on the machine answers, saying so before it downloads anything. The launcher verifies the official archive checksum and Python Software Foundation signing identity. It makes no system installation, registry, or global PATH change. Write every hook command by running each skill's own `install` through `run.cmd`, which pins an interpreter that will still be there next month; never write a literal `python3` into a hook on Windows, and never `py -3` either, which is absent on plenty of machines.

After the installs: confirm the boot file's skill fence filled, then observe a hook triggered by the real harness on a normal user message or a fresh native session. Piping a made-up event into a hook program is a component check and does not prove the native connection. If the current session has not picked up the new hooks, give the person that exact resume message before they start a fresh session in the agent folder. Only mark the step after the native observation.

## The memory section

**Only this agent's own store.** The survey lists the built-in memory of every project on the machine so nothing is hidden. The only stores this setup reads or repoints are the one kept for the agent folder and any earlier home of this same agent: one the person names, or the notes folder the driver names when the upgrade moved the agent into a folder of its own, in which case the new folder's store gets the pointer too. Every other project's memory is left exactly as it is.

**Copy, never move — and never delete. Ever.** Content in a native store: COPY into the vault (`00 - Inbox` as the workbench), consolidate, rename, file each piece to its contextual home; keep a frozen copy of the raw originals under `Old Memory/` inside the vault's existing Archive folder (on a fresh install, use the exact numbered Archive folder printed by the driver) and VERIFY the copies complete before anything else. The repoint writes `templates/MEMORY-POINTER.md` (filled) over the store's contents and touches nothing else in that folder. A pointer already present just gets its wording updated. Deleting old originals belongs to the person, by hand — hand them the exact path once, then never mention it again. A no to the repoint is respected once, with the plain drift warning, and never re-asked that session.

## The final read and the pointer cut (migrate)

The final end-to-end read of their VAULT-INDEX hunts for anything living ONLY there that belongs in the essentials — it moves into the boot file first. (This read caught five rules on the machine this program was born on.) Only then is the "read VAULT-INDEX at boot" instruction cut from the boot file; the file itself is never touched.

---

## THE MECHANIC (after install day, this skill is the repair tool)

On "something's broken," "fix my setup," "my agent forgot everything," "the icon doesn't work," "add a project":

- **Always start with `ops survey` + `ops verify-boot <agent_dir>`.** Diagnose from facts, never from the description alone.
- **Never `ops next` for a repair.** On a finished install it opens the upgrade script. The driver names the mistake when it sees a finished install's receipt, and `ops reset-run` backs out of it.
- **Icon dead** → rewrite it (`ops icon`), test by launching it.
- **Vault missing from Obsidian** → `ops register <vault_path>` (it verifies itself).
- **Boot file mangled or the agent booting as a stranger** → boot file where sessions launch from, slots filled, skill fence present; repair from the backup beside it or rebuild the damaged section from the template, KEEPING their identity and Make It Yours text.
- **"It forgot everything"** → usually the memory fork: check the native stores for a live second memory; run the memory section on what you find.
- **Add a project** → new numbered folder + filled index + a line in the boot file's vault map, one pass.
- **A helper they switched off or uninstalled, wanted back** → delete its off-switch file, or run its own `install` by the core-skills section's rules; consent already given by the asking.
- **The checkpoint says today's daily note is not where its settings point** → `ops configure-core <agent_dir> <notes_dir>` reads `daily_subdir` off their notes again and fills an empty one. A pattern they saved is kept as written, so when that is the one that is wrong, compare it with their real folders and say what you would change before changing it.
- **Anything else → the deviation protocol.**

## KNOWN FAILURE INDEX (the enumerated world)

| seen | response |
|---|---|
| obsidian.json malformed | the register verb backs it up and rebuilds; say so, continue |
| Obsidian running in this account during register (another account's open copy does not count) | ask them to quit it, run register again |
| vault path in Documents/Desktop/iCloud | fresh: the toolkit refuses; create in the home folder. Existing install: leave it — the day they want a scheduled skill, that skill's install runs the move |
| an installer download fails | THE DEVIATION PROTOCOL — a person talking to you has a working network, so "no network" is never the explanation to reach for |
| the native sandbox or approval policy refuses a setup write, including protected skills or hook settings | request normal native approval for that exact operation, keeping the scope to the chosen installation folders. If the agent cannot request approval, give the person the exact one-line command to run. A refusal is not a completed step. Never change security policy or filesystem ownership to get through it. If the approved command still fails, report the actual filesystem restriction. A failing installer suite is a separate finding, never something to patch around |
| person stops mid-run | fine by design; `ops next` resumes exactly where the run state says |
| another agent identity found in the boot file | law 4: never impersonate; if you are not that agent, do the work in third person about it |
| anything else | THE DEVIATION PROTOCOL |
