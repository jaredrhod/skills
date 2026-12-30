# skills

**Runs on:** Claude Code, on Mac and Windows. The $20 Pro plan is enough.

These are the skills my own AI runs on. The same ones, pulled out of my setup and cleaned up so they work on your computer.

A skill is a folder with instructions and a small program inside it. Your AI reads the instructions, runs the program, and does one job the same way every time. This repo is where I publish them. Eight are here now, and together they are **Core Memory**, the memory system from my videos. More land here as I finish them.

## Why you want them

Claude already keeps a few facts about you between chats. It picks those up by itself, and that kind of memory was never meant to hold how your whole business runs.

Core Memory gives your AI a folder of plain notes on your own computer, called a vault, and teaches it to work out of that folder: your projects, your decisions, your customers, how you like things done. There is no size limit. Every note is a file you can open and read. All of it is yours.

I ran an earlier version of this for a long time. It was a vault plus a list of rules my AI was supposed to follow, and it worked right up until the AI forgot a rule. On a long day it always forgot one. So I turned each rule into a program that runs whether the AI remembers or not. That is what these skills are, and this is what each one fixes:

- **Your AI starts every conversation cold.** With these, it opens every session already knowing who you are, how you work and where everything lives.
- **A long conversation gets summarized, and your AI loses track of which tools it has.** One skill puts the list back every time.
- **It does a job from memory instead of reading the instructions.** I measured it on my own machine: 570 skill commands in one long session, and the instructions were opened 6 times. One skill now refuses to let a job start until its instructions have been read.
- **It answers from memory while the real answer sits in your notes.** One skill catches the question and points your AI at the right folder first.
- **Notes go stale.** Something gets written down at noon, the work changes by five, and tomorrow's session believes the old version. One skill checks the notes against the work before you call it done.
- **A skill can't update itself.** One skill checks this repo for new versions, shows you what changed, and updates the ones you approve.
- **You move a folder and everything that pointed at it breaks.** One skill finds every pointer and repairs it.

## How it works

Two parts.

**The vault** is an ordinary folder of notes. It gets a folder for each project or business you name, a note for each day, a list of what is still open, and a list of decisions waiting on you. You browse it with Obsidian, a free notes app, and setup installs that for you if you don't have it.

**The skills** make your AI use the vault. Setup builds the vault, writes your AI's rulebook (a file named `CLAUDE.md`, which Claude Code reads on every turn), and wires the skills in so they run by themselves. You never start one. They fire when a session opens, when you ask a question, when your AI is about to run a job, and when a long conversation gets summarized.

When it is done there is a shortcut on your Desktop. Open it, say hi, and your AI greets you by name and already knows where things are.

## The eight skills in Core Memory

- **[vault_setup](jaredrhod_vault_setup/)** builds the whole thing from a short conversation: what to call your AI, what personality it gets (you can take mine, Jarvis, who curses like a sailor, or build your own), what your projects are, and where your notes should live. It upgrades an older vault where it sits. It stays installed afterward as the mechanic, so when a shortcut dies or your AI "forgot everything", you ask your AI to fix it and this is what it uses.
- **[boot_sequence](jaredrhod_boot_sequence/)** hands your AI its instructions at the start of every session. It hands over a different set after a long conversation has been summarized, because an AI that just lost half its context needs different instructions than one that just woke up.
- **[skill_presence](jaredrhod_skill_presence/)** keeps the list of your skills inside your AI's rulebook and refreshes it every session, so your AI always knows what it has.
- **[card_gate](jaredrhod_card_gate/)** blocks your AI from running a skill's program until it has read that skill's instructions in the current session. Knowing the command is not the same as knowing the procedure.
- **[notes_router](jaredrhod_notes_router/)** watches your questions. When you ask about something your notes already cover, it points your AI at the right folder before it answers. It can also rebuild the full history of any subject from your daily notes, and write a catch-up for a fresh session.
- **[checkpoint](jaredrhod_checkpoint/)** is the end-of-work routine. It lists what the last stretch of work owes your notes, then checks that it was actually written down and that nothing you touched now says something false.
- **[skill_update](jaredrhod_skill_update/)** tells you which of your skills have newer versions here, shows you exactly what changed, and updates the ones you say yes to. It is also how you add a new skill from this repo later.
- **[relocate](jaredrhod_relocate/)** is for the day you move or rename a folder. It finds everything on your computer that pointed at the old place, shows you each line, and repairs them with a backup of every file it touches.

Each folder has its own instructions if you want the detail.

## Install

You need [Claude Code](https://code.claude.com/docs/en/setup), signed in on a paid plan. That is the whole list. Setup brings its own runtime, installs Obsidian if it is missing, and asks before it changes anything.

### If you want the voice, the face and the hands too

Install [fullstack-agent](https://github.com/jaredrhod/fullstack-agent). It installs these skills as its memory, and you pick which other pieces you want.

### If you only want the skills

Open Terminal on a Mac, or PowerShell on Windows, and paste the command for your computer.

Mac:

```sh
(set -e; coreMemoryInstaller=$(mktemp); trap 'rm -f "$coreMemoryInstaller"' EXIT; curl --fail --location --proto '=https' --proto-redir '=https' https://github.com/jaredrhod/skills/releases/download/core-memory-be6b54e0dd68/install.sh -o "$coreMemoryInstaller"; [ "$(shasum -a 256 "$coreMemoryInstaller" | awk '{print $1}')" = 4868f78828cfdd9c2e2a5c511728a6d310d108c1779cbbc41469038f31832753 ] || { echo "Installer checksum mismatch; nothing was run." >&2; exit 1; }; /bin/sh "$coreMemoryInstaller")
```

Windows:

```powershell
& { $coreMemoryInstaller = Join-Path ([IO.Path]::GetTempPath()) ("core-memory-" + [Guid]::NewGuid().ToString("N") + ".cmd"); try { Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/jaredrhod/skills/releases/download/core-memory-be6b54e0dd68/install.cmd' -OutFile $coreMemoryInstaller -ErrorAction Stop; if ((Get-FileHash -LiteralPath $coreMemoryInstaller -Algorithm SHA256).Hash -ne '4ed2480a5362a1433a89bb55158482e992e9aa25d51e96d5b7c34963cd3d081d') { throw "Installer checksum mismatch; nothing was run." }; & $coreMemoryInstaller; if ($LASTEXITCODE -ne 0) { throw "The helper or agent session exited with code $LASTEXITCODE. Review any message above." } } finally { Remove-Item -LiteralPath $coreMemoryInstaller -Force -ErrorAction SilentlyContinue } }
```

The command downloads one package, checks that it is the exact one I tested, and opens Claude Code with setup already started. Your AI asks you a few questions, shows you what it is about to change, and builds it. If you close the window halfway, paste the same command again and it picks up where it stopped.

One thing to know: run setup in Claude Code's normal permission mode. In auto mode, Claude refuses the steps that wire the skills in.

### If you already have my system

Maybe you built the memory vault from my videos or an old prompt, or you installed fullstack-agent a while back. Paste the same command. Setup looks at what you already have before it touches anything. Your AI keeps its name, its personality and every rule you wrote. Your notes stay where they are. Anything it replaces is backed up beside the original first, and nothing is deleted.

### Getting new skills later

Once Core Memory is installed, ask your AI: "check for skill updates." It tells you what changed, what is new in this repo, and installs what you approve. Updates never touch your notes or your settings.

## What it puts on your computer

- A vault folder for your notes, wherever you tell it.
- A folder for your AI, with its rulebook in it.
- The skill folders, in Claude Code's own skills folder.
- A few entries in Claude Code's settings, so the skills run by themselves. Some of those apply to every Claude Code session on your account. Any of them can be turned off or removed; ask your AI.
- A shortcut on your Desktop.
- Obsidian, if you did not have it and you said yes.

To take a skill back off, ask your AI to remove it. Your notes are never removed.

## Tested on

[The verification record](core-memory-verification.md) says exactly what I ran this on, and what I did not.

## If you get stuck

This is free and it comes as-is. If you have a question, ask your AI. Every skill ships with instructions written for your AI to read, and fixing this setup is its job.

## The rest of it

- **The videos:** https://youtube.com/@jaredrhod
- **Everything else I make,** free and open: https://jaredrhod.com

## Support

Free to use, and always will be. If this helped you out, you can buy me a coffee:

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/jaredrhod)

## License

Copyright (c) 2026 Jared Rhodenizer.

Licensed under the GNU Affero General Public License, version 3 or later (AGPL-3.0-or-later). **Use it in your business, commercially, for free.** Run it, change it, build your workflow on top of it, and charge for the work you do with it. The one rule is that it stays open: if you hand it to someone else, or run a modified version as a service other people use, your version ships under this same license with its source available. Credit me when you build on it. Want it inside a closed-source commercial product? Email license@jaredrhod.com. Full terms are in the LICENSE file and at https://www.gnu.org/licenses/agpl-3.0.html
