# jaredrhod_skill_update

USE WHEN checking whether your installed skills have newer versions, or updating them from the repository they were downloaded from. Load BEFORE the check: it reports what changed, what is newly available, and what was withdrawn, and it removes a skill only when you name one.

**Runs on:** Requires **Claude Code**.

## Install

This is an internal part of Core Memory. Start with the setup guide in the package README so the components are installed and configured together.

## Settings

`jaredrhod_skill_update_settings.example.json` shows every setting. Copy it to `jaredrhod_skill_update_settings.json` to customise -- where `SKILL.md` documents an `install`, that step creates the copy for you. The live file never leaves the machine it was written on; keep it out of version control if you track this folder.

License: AGPL-3.0-or-later. See the LICENSE file in this folder.
