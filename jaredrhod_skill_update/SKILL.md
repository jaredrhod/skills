---
name: jaredrhod_skill_update
description: "USE WHEN checking whether your installed skills have newer versions, or updating them from the repository they were downloaded from. Load BEFORE the check: it reports what changed, what is newly available, and what was withdrawn, and it removes a skill only when you name one."
gloss: "updating installed skills from their repo"
license: AGPL-3.0-or-later
metadata:
  author: jaredrhod
  version: "1.0.0"
share: public
requires: [terminal]
runs_on: claude-code
windows: tested
anywhere_test: python3 skill_update.py test
---

# skill-update

**What it does:** tells you which of your installed skills have newer versions published, shows you exactly what changed in each one, and updates the ones you say yes to.

**Why it exists:** every other piece of software on a machine updates by pulling its own repository. A skill does not: it lives in a folder the agent owns, nothing points that folder at where it came from, and so the answer to every future fix is "download it again by hand." Shipping skills somebody cannot update means telling them to re-download, repeatedly, forever.

**Run when:** you want to know if anything you installed has moved, or a fix has been published and you want it.

**Preconditions:** the address of the repository your skills came from, in settings — **and it may already be there.** A publisher stamps its own address into this skill's example when it builds the repo, so copying the example to the live name is often the whole setup. If `repo_url` still reads `REPLACE_ME`, fill it in yourself.

Git if you want the history; without git it falls back to downloading a snapshot, which still works and says plainly what it cannot tell you.

## The repository is the manifest

**This program carries no list of skills and never will.** Whatever folders are in the repository are the published skills. Publishing a new one makes it available here with no change to this file, ever.

A built-in list would have to be edited on every machine every time anything shipped, and a machine whose list was not edited silently stops seeing new work. The repository already knows what it publishes; asking it is the only answer that cannot go stale.

## The three states

Every run reports all three, including the empty ones, because "nothing withdrawn" is information and a section that disappears when it is empty teaches you to stop looking for it.

| state | means |
|---|---|
| **CHANGED** | installed here, and the published copy is newer |
| **NEW AND AVAILABLE** | published, and not installed here |
| **WITHDRAWN** | installed here, published once, and not published now |

**A withdrawal cannot be reported on the first check**, and the report says so rather than printing a confident zero. Nothing on disk distinguishes a skill that was withdrawn from one you wrote yourself, so the difference is a name this has seen published before. The first check is the one that starts that record.

## The three restrictions

All three are refusals in the code rather than intentions in this card.

1. **It touches only folders whose name matches one in the repository.** Skills you wrote yourself are invisible to it: never updated, never reported, never counted.
2. **It never overwrites a live `*_settings.json`.** Those hold your own values and are never published, so the repository cannot contain one. It refuses to write one anyway, because a boundary that depends on the sender behaving is not a boundary.
3. **It deletes only what it could have installed, and only when you name it.** A withdrawn skill is reported and left where it is. A file dropped from a published skill is reported and left where it is. **Nothing is ever removed automatically, in bulk, or by inference.** `remove <name>` is the one door, it refuses any skill the repository does not publish, and it saves your copy aside before anything goes. The reason the original rule said *never* was authorship — a program able to delete a folder YOU wrote is one you have to trust rather than check — and that reason is preserved exactly: what you wrote is still refused, and your own hand is still the only thing that can delete it.

## Git first, a download only as a fallback

**With git**, this can say which published version your copy actually is, how far behind it is, and the reason given for every change since. That is what makes "should I take this update" a question you can answer.

**Without git**, it downloads one snapshot. It can still say a skill differs, install a new one, and refuse a path or a settings file it must never write. What it cannot do is say *what* differs, or tell an old copy apart from one you edited, so on this route an edited copy is not refused: it is saved aside and replaced. It says so in its own output rather than quietly offering less.

**The mirror it keeps has no working tree**, which is correctness rather than thrift: files are read straight out of the object store, so no checkout filter ever runs on them. The line-ending conversion that is on by default on Windows would otherwise rewrite every file as it landed and leave every skill reading as modified for good.

## It updates itself, and that is safe

This program is a folder in the repository like any other, and it updates through the same path with no special handling.

**Python reads and compiles the entire file before executing a line**, so replacing it on disk under a running process is harmless: the run in progress finishes on the code it started with, and the next run is the new version.

**The Windows launcher is safe by construction, for a different reason.** `cmd.exe` goes back to a batch file by position after each command returns, so a launcher replaced while its program runs would be read from the wrong place. The launch lines in `run.cmd`, and the exit under each one, therefore sit in a block at the very top of the file that never moves and never changes from one version to the next: after an update the launcher goes back to the same position and finds the same line there. The release check compares that block byte for byte.

**Do not add a self-copy or a re-exec.** Copying a running program somewhere else so it can survive its own update is a workaround for interpreters that read a script a piece at a time while running it, and it is a pattern antivirus engines score as malicious. It buys nothing here.

## Your own edits are protected

If your copy of a skill matches no published version, you have edited it. Updating would overwrite that, so it **refuses and tells you which skill**. Look at what you changed, then `apply <name> --force`. **That check needs git.** Without it an edited copy cannot be told from an old one, so nothing is refused: your copy is saved aside and replaced, and the output says which route it took.

Either way, **the copy being replaced is saved aside first**, into this skill's own data folder rather than beside the skill, where `remove` would delete it along with the folder. The last few are kept; how many is a setting.

## The run

From this skill's folder (`run.cmd <verb>` on Windows):

- **`python3 skill_update.py check`** what is changed, what is new, what was withdrawn. Reads the repository; changes nothing.
- **`python3 skill_update.py changes <name>`** everything that changed in one skill since your copy, reason by reason.
- **`python3 skill_update.py apply [<name>...]`** update the changed skills, all of them or the ones you name. `--force` for a skill you have edited.
- **`python3 skill_update.py add <name>...`** install a skill that is published but not installed here. Named explicitly, one at a time, never automatically: what you have installed is your choice, not the repository's.
- **`python3 skill_update.py remove <name>...`** take a published skill back off this machine: it runs that skill's OWN `uninstall` first, proves it worked, then deletes the folder. Named explicitly, never in bulk.
- **`python3 skill_update.py status`** what the last check found, without going to the network.
- **`python3 skill_update.py doctor`** is this wired up. Deliberately offline; `check` is the test that reaches out.
- **`python3 skill_update.py test`** proves the program against repositories it builds itself, with no network and nothing installed.

## REMOVING A SKILL: undo first, delete second

**The folder holds the only program that knows how to undo the skill's own installation**, so deleting it first destroys the cure. A skill that wired a hook leaves that hook behind, firing on every session, pointing at a script that no longer exists — and the program that could have removed the hook went with the folder.

So `remove` runs the skill's own `uninstall` first, and **a failed undo STOPS the removal.** Leaving the folder in place is recoverable; deleting it after a half-finished undo leaves the mess and takes away the tool. `--force` overrides that, on your word, and says so.

**It never works out for itself what a skill installed.** A skill with an `uninstall` verb supplies the procedure for undoing its connections. Without that verb, removal deletes only the skill folder after backing it up. Notes, launchers, runtime data, and other files it may have created outside the folder remain as documented by that skill.

## Settings

`harness`, `hooks_file`, and `refresh_hooks` connect named additions and updates to their own installers. With refresh enabled, an update re-runs the installer of each updated skill whose hooks are wired on this machine, from that skill's preserved settings; a skill you uninstalled, or never wired, is left that way. `add` wires the skill you name. A failed refresh is reported as a failure with the saved backup retained. An unrelated or unconfigured skill is never installed by inference.

`repo_url` (the repository your skills came from, often already filled in by whoever published it) · `branch` (which branch is published; `main` by default) · `skills_root` (the folder your agent loads skills from) · `data_dir` (where the mirror, the backups and the record live; empty uses the standard application-data folder for your system) · `archive_url` (only needed when git is absent AND the repository is not on GitHub, where the address is worked out for you) · `timeout` (seconds before a fetch is given up on) · `history_window` (how far back to look when working out which published version your copy is) · `backups_kept` (how many previous copies of each skill to keep) · `record_notes` (where YOUR record of this install lives; read by no code here, and empty is correct on day one).

Values live in `jaredrhod_skill_update_settings.json`; the `.example.json` beside it is the same shape with none of the private values. Two environment variables override paths for testing: `SKILL_LIVE_DIR` (where settings are read from) and `SKILL_UPDATE_DATA_DIR` (where the mirror and backups are written).

## The files in this folder

- `skill_update.py` the whole program, including its own suite.
- `run.sh` the macOS way in. It finds a working Python, or brings a managed one, and forwards everything to the program.
- `run.cmd` the Windows way in. It resolves a working interpreter and forwards everything to the program.
- `jaredrhod_skill_update_settings.json` this install's particulars. `.example.json` is the same shape with none of the private values.

## Gotchas

- **Run this on a machine that DOWNLOADED the skills, not on the one that publishes them.** A published copy carries a generated README and licence that the source folder it was built from never has, so on the publishing machine every skill reads as changed forever and none of it means anything.
- **The first check cannot report a withdrawal.** It is the run that starts the record; withdrawals show up from the next one on.
- **A withdrawal keeps being reported until you delete the folder yourself.** That is deliberate. A note that clears itself after one showing is a note nobody reads in time.
- **A private repository cannot be downloaded as a snapshot.** That route has no way to authenticate, so it fails with a plain message pointing at git, which does.
- **An update replaces every file the repository publishes, and only those.** Your settings file is never published, so it stays, and so does a file of your own beside the published ones. A published file you edited does not survive: with git an edited skill is refused until you add `--force`, and on either route your copy is saved aside first. `remove` is the one command that deletes the folder whole.

## Rebuilding it, and handing it to someone else

**If this machine dies.** Nothing to rebuild. This has no installer or scheduled job of its own. It writes its mirror, backups, and history in its data folder; `apply` and `add` write selected skill folders and can refresh their hooks through those skills' own installers. `remove` runs the selected skill's uninstaller before deleting its folder. A fresh copy rebuilds the updater's data on the first `check`.

**If someone else downloads it.** They set `repo_url` and nothing else. Every other value has a working default, git is used if it is there and a download is used if it is not, and the first thing they type tells them which of those happened.

## Runtime launchers

Use `sh run.sh <verb>` on macOS or `run.cmd <verb>` on Windows when calling the program. They check for a working Python. When none is available, macOS brings uv and a managed interpreter; Windows downloads the official signed Python runtime into the user profile and verifies its published checksum and signing identity. Downloads are announced first. No developer-tool installation, execution-policy change, or permission bypass is needed. The shared runtime remains available if you later remove a skill.
