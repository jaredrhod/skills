---
name: jaredrhod_checkpoint
description: "MANDATORY at every checkpoint and before claiming any work is documented. Load this BEFORE running checkpoint.py. Notes that drift are the cancer that destroys this agent, and skipping the card is how it starts."
gloss: "making the notes true again"
license: AGPL-3.0-or-later
metadata:
  author: jaredrhod
  version: "1.0.0"
share: public
requires: [terminal]
runs_on: claude-code
windows: tested
anywhere_test: python3 checkpoint.py test
---

# checkpoint

## What a checkpoint is

**Editing notes is not checkpointing.** Notes get edited all day. A checkpoint is the deliberate act of making the notes true again after a stretch of work: the daily note written, every note touched since the last checkpoint still matching reality, and every one of them obeying your rules for them.

It is a **notes ritual**, and nothing else. Not a machine audit, not a health check on your services. Those are different jobs with different tools.

## Why it matters, which is the part worth reading before you run it

**A memory that drifts is worse than no memory, because a future session reads it and believes it.**

The specific failure this exists to stop is quiet and extremely common: a note gets updated early in a session, the work continues for hours, and by the end what was written is no longer true. Nobody goes back. Nothing errors, nothing breaks, no alarm fires. The notes simply start lying, and the next session builds on the lie.

Everything else in a memory system is about capture. This is the only part about **staying true**, and it is the part that gets skipped, because skipping it costs nothing today and everything later.

## What it does NOT do

**It has no opinion on content.** It will not tell you what a daily-note entry should say, how to word a correction, or which note is the right home for a thing. That is judgement and it stays yours.

**It does not edit your prose.** The ONE exception is machine truth in fenced blocks: `counts` rewrites the board's counts fence and the flags note's standing-review block, and `verify` (also run by `close`) rewrites the flags note's seal block — normalising only the blank lines directly around its own fence when it does (a first run may settle the blank line under the heading once). A run that would change nothing writes nothing; the board's counts fence carries its own timestamp, so it always changes. Each generator replaces only its own fence and nothing around it. Everything a human wrote stays untouched, always.

**And that is a deliberate line, not a missing feature.** Some findings are mechanically fixable: a note's `project` value can be derived from its folder with no judgement at all. It still does not fix them. The moment a tool writes into notes unattended, you lose the property that makes a body of notes worth trusting, and **"it changed something I never saw" is a far worse failure than "it told me and I fixed it."** A report you ignore costs you one stale note. A silent writer you stopped watching costs you the whole corpus. If you are tempted to add auto-fix here, that is the reasoning you are overriding. A fenced block is the boundary: machine truth with no judgement in it, the same way the machine-state roster works.

It tells you WHAT is owed. The how is entirely up to you.

## The two phases, and why the second one is the point

**`owed`** lists what this stretch of work has left undone: the notes that changed, whether today's daily note needs writing, which other notes describe what you just changed, and **the open board items whose subject this window touched**. Obligations, not instructions.

**The board section prints on EVERY window that had any work in it, including one that touched no note at all.** It used to sit behind an early return in the have-notes path, so a stretch spent entirely in code and repos got no board prompt. That is exactly backwards: a window that moved four folders and retired a program is the one MOST likely to have made an open item false, and it was the one that went unreviewed. **A code-only window also still owes a daily note**, which that path never said either, while `verify` failed without one.

**`verify`** is where it earns its keep. After you have done the work, it checks that the work was actually done and that what you wrote obeys the rules. **Not "did you mean to" but "is it there, and is it right."** Anyone can intend to checkpoint. The verify is what makes the intention worth anything.

**What makes it FAIL, so none of it is a surprise:** today's daily note missing, or not updated in this window; a rule finding on a touched note (the rules are the section below); **a note you edited whose own open-work list you left alone** (see below); a note touched in this window that names a path no longer on disk; something changed outside your notes that no note in the window mentions; a configured board that is not on disk; and an item still sitting on the board with its box already ticked. A check that could not run (a helper absent or failing) is a NOTE, never a pass — the final verdict says how many either way.

**A daily note that EXISTS, but not where the settings point, is told apart from one that is missing.** When a file with today's name sits anywhere else under the daily folder, outside hidden folders and the folders `skip_dirs` names, `owed` and `verify` name where it really is, say that `daily_subdir` does not match it, and name the value that would when it is one of the layouts this knows (flat, `%m - %B %Y`, `%Y/%m`, `%Y-%m`, `%Y`, `%Y/%m - %B`, `%Y/%B`, `%B %Y`). **They never say to create the note in that case**, because a note made where the settings point begins a second set of daily notes beside the real one. It is still a FAIL, and the setting is still yours to change: this program reads its settings and never writes them.

**`close`** writes the marker so the next checkpoint measures from here. **It refuses to close a checkpoint that did not verify, and there is no override.**

## The run

From this folder. **On Windows type `run.cmd <verb>` where these say `python3 checkpoint.py <verb>`** — so `run.cmd owed`, `run.cmd verify`. That launcher exists because **`python3`, `python` and `py -3` all fail on a stock Windows machine**: Windows ships no Python, and the `python` name that IS there is the Microsoft Store execution alias, a zero-byte stub that passes every existence check and then exits 9009 without running anything. `run.cmd` makes each candidate ANSWER rather than merely locating one, and downloads the official signed Python runtime into the user profile when nothing on the machine does. **It announces before it downloads anything.**

- **`python3 checkpoint.py owed`** what this window owes you.
- **`python3 checkpoint.py verify`** did you do it, and is it right. Exit 1 if not.
- **`python3 checkpoint.py close`** verifies, then marks the window closed. A refusal has no way past it: see below.
- **`python3 checkpoint.py counts`** refresh the board's counts fence from live numbers, and lift any decision that has waited into the flags note's alarm zone.
- **`python3 checkpoint.py status`** when the last checkpoint was, and how much has changed since.
- **`python3 checkpoint.py sweep [--audit <key>] [--limit N]`** every audit over the whole notes folder, not just the window. **`sweep --scheduled`** is the nightly shape: SILENT unless a count went UP since the last scheduled run, because hundreds of standing findings raised every night would train the reader to ignore them. When one rose it writes one line on the board and exits 20; when the rise stops the line clears. Schedule it with your own scheduler, through the seal if you have one. Nothing here installs a schedule.
- **`python3 checkpoint.py test`** the suite. Fixture-driven: every case builds its own board in a throwaway folder, so it proves the SKILL rather than this machine. **The pass total is COUNTED from the cases that actually ran, never declared** — it used to be a hand-summed constant, and adding a ten-case suite without remembering to bump it printed a clean score with the whole new suite invisible. The old constant was already one too high. **A suite that can quietly under-report is worse than no suite, because the number is the only part anyone reads.**

A bare `python3 checkpoint.py` runs `owed`; `-h` prints the overview.

## How it finds drift

A program cannot judge whether a note went out of date. It can put the short list of suspects in front of you, which is far better than either of us remembering. Three signals:

- **Notes that LINK to what you changed and did not themselves change.** They describe a thing whose truth just moved.
- **Notes that NAME what you changed without linking it.** A link is not the only way a note describes something, and the notes most likely to describe a subject are the worst offenders here: tracking notes, indexes and plans routinely name a thing dozens of times in prose and link it never. Those are structurally invisible to a link-following check, and the miss prints as a clean pass. **Measured on the run that added this: a tracking note named a swept unit eighteen times and linked it zero times, so a slot recorded as CLOSED sat there, made false by that session's own work, with the drift list reporting nothing to look at.**
- **Notes written early in a long window.** What you wrote at the start is the most likely thing to have been overtaken by what came after.

**The name signal reuses the board check's calibration rather than inventing a second one:** a name appearing across more than `named_term_cap` notes is vocabulary rather than a reference, names of four characters or fewer never match, and daily notes are excluded for the same reason they are excluded below — they are frozen history, and naming a subject there records that day correctly. Measured on a real folder of ~370 notes, a run that changed one note and one outside unit flagged four, all four genuinely about it.

**Hub notes are excluded, and that calibration is the whole difference between a useful list and noise.** Everything links to a tree's index and its open-work note, so changing one of those flagged half the tree on the first run: 21 suspects where the honest number was two. A link to a hub is structural, not a claim about the hub's contents. The signal runs the other way: if three notes reference what you changed, those three probably describe it. Tune with `hub_link_cap`.

## ADDING TO THE BOARD DOES NOT SATISFY THE BOARD CHECK

**This is the reversal that matters most, and it was earned.** The board check used to accept any touch, and its own wording offered four ways to satisfy it -- complete, leave, delete or **ADD**. Adding is by far the cheapest. So a window that had done real work, closed nothing, and written one new line satisfied a check whose entire purpose is diligence. **The tool paid out for the exact behaviour the rules exist to stop**, which is why writing the rule down harder had never worked.

**Now a window that only GREW the board has to answer for it, per item rather than as a mood: every item it added must NAME WHAT IT NEEDS.**

### What a deferral has to name, and why it is not a size

**A duration cannot be the test.** An agent estimates how long a PERSON would take, so the number is wrong by orders of magnitude in both directions, and any rule built on it inherits that. **A category cannot be the test either** -- a fixed list of blockers is a menu, and picking from a menu costs nothing.

The honest question is whether the work could be done RIGHT NOW, and the answer is a **named missing thing**: something a person still has to answer, a machine nobody has, a ruling nobody has made.

    - [ ] re-read the parser end to end. needs: a reader who did not write the fixes

**If nothing can be named, nothing is missing** -- and the item is not a deferral at all, it is an unstarted task that this window could have done. **An empty field is therefore the failure state, and empty is detectable where a guessed duration never was.**

**AND A `needs:` THAT NAMES A DECISION MEANS THE ITEM IS ON THE WRONG BOARD.** The field was built to stop work being deferred that could just be done. It opened a second hole nobody was looking for: *"needs: your call on X"* reads as diligence, passes every check, and parks the OWNER'S DECISION on the agent's board — the one surface they are specifically not asked to read. **Measured when it was found: two decisions had sat that way for 53 and 51 days.**

**The discrimination is between a decision and ACCESS, and it has to be**, because real agent work legitimately waits on the owner's hardware or credentials. `needs: your Windows PC` is access and stays put. `needs: your call on the third engine` is a decision and moves to their board, dated from when it was really raised rather than from today. `decision_words` in settings adds the phrasings a particular house uses.

**AN ITEM IS ITS BULLET *AND* ITS INDENTED DETAIL, and reading only the bullet punched a hole through both checks above.** A rich item is a headline with its detail indented beneath it, which is where a human actually reads — so `needs:` written in the natural place was invisible to the program, and the field could only satisfy the check by being crammed onto the bullet itself. That half merely punished readable writing. **The dangerous half is that `needs: your call` one line down evaded the wrong-board guard completely**, reading as diligence to a person and as nothing at all to the machine, which is the exact shape that let two decisions sit for 53 and 51 days.

So content questions read the whole block and IDENTITY questions still read the headline alone — an item is the same item however much prose hangs off it, so reworded detail never registers as a brand-new entry.

**`needs:` is a ONE-LINE field, and the line ends are load-bearing.** Its pattern stops where the line does, so a block flattened into one string makes the field swallow every remaining word of the item. Measured the moment it was built: an item whose need was a genuine blocker got refused as an owner's decision, because prose four lines further down happened to say *his call*.

**The honest limit: a named need can be a lie.** Nothing here can tell a real blocker from an invented one. But a lie somebody has to TYPE is a far higher bar than a silence they are allowed to leave, and it is visible to a reader afterwards in a way that "owed" never was.

**And the baseline advances at `close`, never at `verify`.** Advancing on every verify meant a FAILING run still moved the mark, so the item it had just refused became part of the baseline and the very next run passed with that item untouched -- a check that fires exactly once and then blesses whatever it caught. That is the same defeat the open-list check documents; it was rebuilt by accident and caught by testing the second run rather than the first. **Test a refusal TWICE.**

## THERE IS NO OVERRIDE, AND REMOVING IT WAS THE FIX

There used to be a `--anyway` that skipped the verify. **Measured across one real day, every single use of it was covering a DEFECT IN A CHECK rather than an exception to a rule** — and two of those defects were only repaired later, *because the override had already relieved the pressure that would have forced the repair*. A pressure valve on an uncalibrated check is what keeps it uncalibrated.

**The reasoning, which is short:** a refusal is either the check being wrong (fix the check) or the rule being wrong (fix the rule). There is no third case, because there is no emergency here — **not closing costs almost nothing.** The window stays open and the next one measures from further back. That is a tiny price for a check that actually binds.

**The counter-argument, and why it lost.** Without an escape, a session under pressure might stop running checkpoints at all, trading an override you can count for a discipline nobody follows. That is a real risk and still the wrong trade: it argues for keeping a broken thing because somebody might misuse the alternative, which is the same shape as keeping the override because a check is wrong.

**So a refusal is a bug report**, and the only ways past one are doing the work or fixing what is wrong about the demand.

## A REFUSAL IS OWED TO THE HUMAN, IN WORDS, IN THE CONVERSATION

**The failure this addresses is not a missing check. It is an agent reading a refusal and moving on** — so a window goes unclosed, and nobody is ever told. This is the one control here that is discipline-shaped rather than gate-shaped: a card gate BLOCKS a tool call, an action gate DEMANDS a password, a seal REFUSES to run the code, and this prints a message that can be walked past.

**Blocking is the wrong instrument, because there is nothing to block.** The failure is an agent NOT acting, and nothing can force a session to speak. What a refusal can do is leave no room to believe silence was acceptable: it says outright that the human must be told what refused, whether it is work still owed or a check that is wrong, and that the turn does not end until it is said.

**Deliberately NOT written to any attention note (the owner's ruling).** A refused checkpoint is a conversation to have NOW, not an item to file — and filing it would make that note non-empty on any night a window ran long, which is the one thing that stops such a note being read.

## IS THE BOARD TRUE? -- not "did the board move"

**The check this replaced asked the wrong question, and was wrong in both directions at once.** It FAILED a window that genuinely owed nothing — a session whose product was a ruling, or a one-word fix — and it PASSED any window that touched the board for any reason at all, including one that touched it and still left something real unrecorded. **Two independent sessions hit it the same night and BOTH read "neither board moved" as "you must close an item"**, which it never demanded. A refusal readers cannot parse is one they argue with instead of acting on.

**The shape that replaced it, in the owner's words:** if something came up that the AGENT owes, it belongs on the agent's board. If something came up that the HUMAN owes, it belongs on theirs. **If nothing came up, there is nothing to add and nothing is wrong.** And if this window FINISHED something already listed, that item comes off.

**NO PROGRAM CAN VERIFY THE FIRST THREE.** "Something came up" is not on the disk — it lives in what the session did and decided, which is exactly the class this card's own law says a machine must never pretend to judge. **So it ASKS, by name, and requires the answer be given to the human rather than concluded quietly.**

**What it still does mechanically, because those parts genuinely are checkable:** it lists the open items that NAME what this window touched, so a finished one cannot hide; a ticked box left sitting on the board is a FAIL; and an added item that names no `needs:` is a FAIL. **An untouched board is no longer a failure by itself** — it is only wrong if something came up that belonged there, and that is the question, not the timestamp.

## Did this window CLOSE more than it OPENED?

**It counts your open-work board before and after, and says so when the board grew.** Not a blocker — sometimes real work genuinely opens more than it shuts, and that is the owner's call to make knowingly rather than a thing a tool decides. But it is reported as a defect rather than a neutral outcome, because **the opposite failure is invisible while it happens**: every new entry looks like diligence, each one is individually reasonable, and the board grows until nobody can carry it.

**Why a count and not a rule.** "Fix it, don't file it" was already written down and still lost a whole session, one reasonable-sounding entry at a time. Intention cannot be checked. A number can.

## The open list you edited around

**If a note keeps its own list of what is still owed, and you edit that note without touching the list, the checkpoint fails.** It fingerprints only the open-work sections, never the whole note, and re-baselines at `close` — so a list you did revisit stops being flagged, and one you left alone is flagged again the next time you edit around it. A note that keeps no such list is never involved.

**AND REWORDING IS NOT RESOLVING, which is the half a fingerprint alone cannot see.** The instruction is *move what is still real onto the board, or delete what is done* — and retyping the list satisfies neither while changing the fingerprint, so it passes. That is not an exotic case: **editing that note is exactly what you are doing when the check fires**, so the most natural response to it was also the one that defeated it.

So a list that **GREW** clears only when the **board gained an item** — the fact that "something moved to where decisions get made" leaves behind. A list that **SHRANK** clears on its own, because deleting what is done is the other legitimate answer and it touches no board.

**Your board itself is exempt from this check entirely, because the board is the DESTINATION and never a source.** "Move it onto the board" cannot be satisfied by the note that IS the board, so a board gain is something no edit of that note can supply. Curating your board — growing or reordering its open section — is never flagged, and neither is editing it while leaving that section alone. **The exemption is exactly one note**, the one `board` names; every other note is unaffected. The board checks still reject a ticked item left on the board and a newly added item with no named need.

**The size test is CHARACTERS, not list items.** Counting items was built first and thrown away: a real open-work section is as often prose as bullets, and the counter returned zero on the very note that exposed this gap.

**TWO THINGS IT CANNOT DO, stated so nobody reads more into it than it does.**

**It cannot tell whether what reached the board is what LEFT the note.** The board check is a bare count, so one item arriving clears every grown list in that window.

**And it cannot tell TIGHTENING from RESOLVING.** The size test is strictly-greater, so a list reworded to the same length or SHORTER clears with nothing resolved and nothing on the board — one character is enough. **A terse reword and a real deletion are indistinguishable to it**, which means the shrink rule's stated reason ("deleting what is done is the other legitimate answer") describes only one of the two ways a list can shrink. This is the mirror of the failure the whole check was rebuilt for: the original defeat was rewording LONGER, and rewording SHORTER still works.

**Both stay unfixed on purpose.** Separating them needs semantics, and this check's first law is that it never asks whether a claim is TRUE, because no program can — the three text-matching designs that tried are the measured evidence. A miss is the direction this design chooses every time; a false alarm is the one it will not pay for.

**One transient, worth knowing for exactly one window after an upgrade:** a baseline written before the size was recorded reads as "size unknown", so a GROWN list is not detected for that note until the next `close` re-baselines it. The untouched arm keeps working throughout.

**The failure it exists for.** A note's open list asked for work that had been finished minutes earlier. Three later sessions edited that same note and not one re-read the list, so it kept asking. Nothing caught it: no ticked box, ordinary prose, and the note itself kept changing so no staleness clock fired either.

**Why the signal is structural rather than semantic, which is the part worth keeping.** It never asks whether a claim is TRUE — no program can. It asks whether you touched the note and left its open list alone, which is a fact about what changed. **Three text-matching designs were built and measured against a real notes folder first**: hunting claim language, pairing subjects against completion words in the daily record, and flagging counts typed into prose. All three landed near one true finding in five. **A false-positive machine is worse than no machine**, so all three were thrown away rather than shipped, and the structural question — which is cheap, exact, and has no opinion about English — replaced them.

## The rules live here

`notes_rules.py` beside this program holds what a healthy note looks like, and `verify` runs it over the notes this window touched. **They used to live in a separate janitor skill that this one borrowed from**, and that split shipped a checkpoint with teeth and no rulebook: on any machine but the author's, the rule checks silently did not exist, and the checkpoint told its owner to install a program that was never in the box. One folder holds both now (the owner's ruling, 2026-08-30), so the checker cannot ship without its rules and there is still exactly one place a rule can be wrong.

**The nine audits, all mechanical, all report-only:**

1. **Index matches folder.** A folder with an index note named after it must name every note beside it.
2. **Frontmatter obeys your contract.** Every note carries the fields in `frontmatter_values` with a legal value. **No contract, no audit:** an empty setting switches this one off rather than failing every note for a rule you never adopted. The setup that ships with this skill writes the contract from the notes it plants.
3. **Links resolve.** Every `[[wikilink]]` outside frozen history reaches a note, case-insensitively, the way the notes app resolves them.
4. **Daily notes keep their index block**, one bullet per session, and a session heading does not drop its clock time when the rest of the note carries one.
5. **Undeclared files.** A non-markdown file is invisible in a notes app's explorer unless an index names it or its folder. Reported by folder, not by file.
6. **Errata prose: keep the WHY, drop the WAS.** A note narrating what it used to say. The scar that justifies a rule stays; "corrected on DATE" goes, because the daily note already holds that story.
7. **Second boards.** A ticked box under an open-work heading is a defect, the exact shape the board refuses.
8. **Open lists.** A note merely keeping its own list of open work is COUNTED, under `lists`, and never fails a verify: plenty of build notes legitimately describe what is still open, and whether such a list was revisited is the open-list check below. The count is there to be driven down.
9. **Status lies.** A plan marked active whose own heading says DONE. A path sweep reads `status`, so the lie is load-bearing.

**What stays judgement, on purpose:** whether an index DESCRIPTION still describes its note, and what any fix should say. **Calibrate before you believe it:** the links audit skips frozen history because a stale link inside an old daily note is an accurate record of that day, not a defect, and `skip_dirs` is the one setting nobody can set for you.

## The files in this folder

- `checkpoint.py` the whole program.
- `notes_rules.py` the rules: what a healthy note looks like, checked by machine.
- `jaredrhod_checkpoint_settings.json` your notes folder, your daily-notes folder, where the marker lives, and your frontmatter contract. `.example.json` is the same shape with none of the private values.
- `README.md` and `LICENSE` ride along in a downloaded copy; the repo build generates them.

## TWO BOARDS: the human's and the agent's

**The flags note is the HUMAN's board. The open-work board is the AGENT's.** A mechanical finding — an illegal frontmatter value, a dead path, an unswept file — is a lookup, not a decision, and putting it on a human's surface is what makes that surface permanently non-empty. **A never-empty alarm is one nobody reads**, and then it cannot report anything.

So the agent's counts go to the board's own fence — the marker pair `<!-- BEGIN checkpoint: counts -->` / `<!-- END checkpoint: counts -->`, placed once in your open-work note so its prose never quotes a stale figure. `agent_review` can send a second, friendlier rendering to a `## STANDING REVIEW` heading elsewhere; **empty is the recommended value**, because two renderings of one dataset is a duplicate looking for a chance to disagree.

### Decisions escalate, because a queue nobody is nagged about is a queue nobody clears

Calls only the owner can make are authored under `## DECISIONS WAITING` on the flags note, each carrying `**(raised YYYY-MM-DD)**`. `counts` reads them and lifts the ones that have WAITED into `## NEEDS YOU NOW`, in its own self-removing fence:

| waited | what it says |
|---|---|
| marked `blocking` | escalates immediately at zero days — work is stopped |
| 14 days or more | STILL WAITING after N days |
| 3 to 13 days | waiting N days |
| under 3 days | nothing; it sits quietly in its own section |

**Blocking first, then oldest**, so the loudest thing is the first thing read. **Capped at `dec_list_max`** (5 by default) with a count for the rest: a real backlog escalates all at once the first time this runs, and twenty lines injected at every boot is a wall — which is exactly how a surface stops being read.

**An UNDATED decision counts as raised today rather than being skipped.** Dropping somebody's ask silently is the worst possible failure for a surface whose entire job is not losing things.

**The list lives in its own section and only the escalated few are repeated upstairs**, which is the same reason the counts are a table and not a list: a list pasted where people look starts rotting the moment somebody fixes one item.

**THE ESCALATION IS A POINTER, NOT A SECOND COPY.** It names the question and its age and stops. It used to repeat the item's whole text, which came out 90% identical to the entry a few lines below — the owner read the same paragraph twice on one screen and asked why his own note was duplicating itself. **An alarm's job is to make something LOUDER, and a headline plus an age does that for a fifth of the words** while the detail stays in the one place that owns it.

**Counts only, never the lists.** A list pasted into a note starts rotting the moment somebody fixes one item. Each row carries the command that shows its detail, runnable from the owning skill's folder.

**The generated blocks are last-write-wins between parallel sessions**, deliberately: each run regenerates them from live truth, so a clobbered block is re-derived at the next `counts` (the seal block at the next `verify`) rather than lost.

**The block is REMOVED when every count is zero**, and that is load-bearing rather than tidy: the hook fires on a `<!--` at the start of a line, so an empty review must leave no marker or every session pays to be told nothing is wrong. Proven both directions.

## The ripple: who carries a COPY of the rules you just changed

**A skill can restate another's doctrine in its own prose while declaring no dependency on it.** It runs perfectly well alone, so nothing links them and nothing warns. Change the rule and the copy silently keeps enforcing the old one — nothing errors, every check reads green, and a human has to go looking. **That is a discovery, and discoveries do not happen on a schedule.**

So `verify` reads the `echoes` declarations across your skills and, for every skill this window touched, names who restates it. **Reported, never a refusal:** whether the RULE moved or only the code is a judgement no program can make.

**This is the safety net, not the primary.** The skill standard says it too, when somebody checks a skill they just edited — the right moment, and it depends on them running it. This one fires at the end of every window that touched a skill, whether anybody remembers anything or not.

## The path sweep runs on what the window touched

`verify` asks the relocation helper (the `relocate_skill` setting) whether anything touched in this window now names a path that is not on disk, and FAILS if so.

**Why at the checkpoint.** A pointer left aimed at something that moved raises nothing and breaks nothing today; it surfaces weeks later as a job that cannot find its own code. The checkpoint that follows the move is the last moment anyone still remembers what moved. Scoped to the window on purpose: the question is not whether the machine is tidy, it is whether *this work* left something dangling.

**To clear a finding:** repoint it, or say in the line that the thing is retired. Retirement vocabulary marks a line as provenance, which is how a sentence is allowed to name a dead path on purpose.

## The seals are checked, and a drifted one never blocks the close

`verify` asks the seal whether every blessed skill still matches what was blessed, and raises what it finds under **NEEDS YOU NOW** as its own fenced block that removes itself once the condition is gone. The flags note must carry that `## NEEDS YOU NOW` heading for the alarm to have somewhere to land; without one, `verify` says the finding out loud and tells you the heading is missing.

**It deliberately does NOT fail the verify.** Blessing is the owner's hand and an agent cannot do it, so a drifted seal that blocked the close would wedge every checkpoint after any skill edit. It persists on the flags note instead, where a boot says it out loud until it is dealt with.

**Two different findings, two different fixes, so each finding carries its own.** A blessed skill whose code was improved needs re-blessing. A skill whose seal record is sitting somewhere other than the blessed root needs that stray file removed, **and blessing would not fix it** — the good record would be written and the stray would remain, so an alarm keyed on the bless would stay red forever.

**Why the second check exists at all:** `seal.py status` with no argument enumerates the blessed root, so a skill whose record went missing is not listed. It reads DRIFTED only if you already knew to ask for it by name, which nobody does. A skill blessed into the wrong folder is silently unsealed from that moment on, with nothing reporting it, because nothing is asking.

## Gotchas

- **A refusal survives a re-run.** The board baseline moves only when a checkpoint actually closes, so an item the check refused stays refused until somebody deals with it. Nothing goes green by being run again.
- **The marker is the memory.** The window is "since the last close", not "today" and not "this session". Never closing means the window grows forever; closing without doing the work means the next checkpoint cannot see what you skipped.
- **And the marker is ONE shared file across sessions, deliberately.** On a machine running parallel sessions, a second session's `close` moves the window everyone measures from: cooperative by design, never corrupting — work recorded in the notes is never lost; only the owed-list boundary moves, and the later closer measures from the earlier close. If two sessions checkpoint the same day, the one closing second re-runs `owed` first rather than trusting a list gathered before the other session's close.
- **`verify` reports; it does not repair.** Every fix is a wording judgement.
- It reads file modification times, so a note rewritten with identical content still counts as touched. That is deliberate: a rewrite you made and then reverted is still worth a look.

## What it needs: wikilinks, and no particular application

**One signal wants `[[wikilinks]]`, and it is one signal of one phase.** The drift list finds the notes that reference what you changed, so it reads links; the hub calibration that keeps that list short assumes a linked corpus. On a folder with no links at all, the drift list comes back empty and everything else still works — the touched-notes list, the daily-note check, the rule checks, the path sweep, the seal check, the counts fences.

**Wikilinks are a convention, not a product.** Any editor that speaks them qualifies, and plain markdown in a plain folder runs every other phase. Point `notes_root` at whatever folder holds your notes.

## Settings

`notes_root` (the folder your notes live in) · `daily_dir` (where daily notes live — relative to `notes_root`, or an absolute/`~` path) and `daily_subdir` and `daily_filename` (strftime patterns, so any naming scheme works — **the extension is optional: give it one and it is used, leave it off and `.md` is added**, so `%Y-%m-%d`, `%Y-%m-%d.md` and `%Y-%m-%d.txt` all do what they look like) · `data_dir` (where the window marker lives; empty uses a hidden folder in your home directory) · `board` (your open-work note) · `skip_dirs` (folders never walked) · `hub_link_cap` (how many inbound links make a note a hub and drop it from the drift list) · `board_term_cap` (in how many board items a word may appear before it stops identifying anything; names of 4 characters or fewer never match at all, deliberately) · `named_term_cap` (the same idea for the name-without-a-link drift signal: in how many NOTES a name may appear before it is vocabulary rather than a reference) · `outside_roots` (work outside your notes that a window should still account for — a list of objects, each `{"path": ..., "kind": "file"|"files"|"folders"|"repos", "label": ..., "skip": [...]}`) · `stale_roots` (roots the path sweep's machine-wide count checks) · `flags_path` (the human's board — where decisions are authored and alarms land) · `agent_review` (where the friendlier counts rendering goes; EMPTY means the board's own fence only, which is the recommended value) · `dec_list_max` (how many escalated decisions are named before the block switches to a count; 5 by default) · `decision_words` (extra phrasings that mean the owner must decide, so an item waiting on one is refused from the agent's board) · `seal_stray_roots` (where stray seal records are swept for) and `seal_list_max` (how many drifted seals are named before the alarm switches to a count; 6 by default) · `unit_prefix` and `aliases` (how units are named in prose) · `skills_root` (the folder the helper skills are looked up under) · `frontmatter_values` (your notes' frontmatter contract: each field with its legal values, an empty list allowing any; empty switches that audit off) · `root_index` (the root's index note when it is not named after the folder) · `relocate_skill` (the mover; empty means the one that ships beside this skill) · `seal_skill` / `seal_cmd`, `standard_skill`, `content_gate` (optional house helpers that ship nowhere: **empty means none, and none means silence** — name one and it is looked for, and a named helper that is missing is reported as a check that did NOT run, never as a pass; `content_gate`'s program is named after its folder, and `seal_cmd` may point at any Python script) · `ok_exit_codes` (read by a seal runner when you have one: 20 from `sweep --scheduled` is a clean exit that already raised its own alarm) · `record_notes` (where YOUR record of this install lives; read by no code here, and empty is correct on day one). `SKILL_LIVE_DIR` overrides where settings are read from, for testing.

## Updating and removing

**Update:** replace this folder's shipped files with the newer copy; your `jaredrhod_checkpoint_settings.json` lives only on your machine and survives. Nothing is wired into the harness, so there is nothing to re-run.

**Remove:** delete the folder. Nothing else references it; the data files in `data_dir` (`last-checkpoint.json`, `open_sections.json`, `board-open-count.json`, `last-review.json`, `counts-board-mtime.json`, and the scheduled sweep's `sweep-last-run.json` and append-only `sweep.log`) are yours to delete or keep. Delete the sweep's two if you mean to start its comparison fresh; a reinstall that keeps them compares its first run against the old counts.

## Install

Copy this folder, copy `jaredrhod_checkpoint_settings.example.json` to `jaredrhod_checkpoint_settings.json`, point `notes_root` at your notes and `daily_dir` at your daily notes, and run it. The setup that ships beside this skill also writes `frontmatter_values` from the notes it plants, and `daily_subdir` from the folder your newest dated note sits in; by hand, copy your own field values in, or leave it empty and that audit stays off, and set `daily_subdir` yourself when your daily notes sit in dated subfolders. **The first run measures from the beginning of time** — the first `close` sets the baseline, and the real window starts there. Nothing is wired into your machine — no scheduled job, no hooks, no permissions, no keys, no network; the runtime files outside your notes live in `data_dir`: `last-checkpoint.json`, `open_sections.json`, `board-open-count.json`, `last-review.json`, `counts-board-mtime.json`, and, once `sweep --scheduled` has run, `sweep-last-run.json` and `sweep.log`.

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
