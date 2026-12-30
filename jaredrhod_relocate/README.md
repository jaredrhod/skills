# jaredrhod_relocate

MANDATORY before moving, renaming, or retiring anything other files point at. Load BEFORE the move or you leave dead references nobody finds.

**Runs on:** Requires **Claude Code**.

## Install

This is an internal part of Core Memory. Start with the setup guide in the package README so the components are installed and configured together.

## Settings

`jaredrhod_relocate_settings.example.json` shows every setting. Copy it to `jaredrhod_relocate_settings.json` to customise -- where `SKILL.md` documents an `install`, that step creates the copy for you. The live file never leaves the machine it was written on; keep it out of version control if you track this folder.

## Run

From this folder: `python3 jaredrhod_relocate.py`

License: AGPL-3.0-or-later. See the LICENSE file in this folder.
