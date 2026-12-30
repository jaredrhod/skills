# jaredrhod_notes_router

USE WHEN a question is about a business, a person, a past decision, or anything the notes would already know. Load before answering from memory, because the notes are the memory and this routes you to the folder that holds it.

**Runs on:** Requires **Claude Code**.

## Install

This is an internal part of Core Memory. Start with the setup guide in the package README so the components are installed and configured together.

## Settings

`jaredrhod_notes_router_settings.example.json` shows every setting. Copy it to `jaredrhod_notes_router_settings.json` to customise -- where `SKILL.md` documents an `install`, that step creates the copy for you. The live file never leaves the machine it was written on; keep it out of version control if you track this folder.

## Run

From this folder: `python3 notes_router.py doctor`

License: AGPL-3.0-or-later. See the LICENSE file in this folder.
