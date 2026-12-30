# Core Memory verification record

December 2026 release. This says what was run on this exact package before it was published. It makes no promise about machines, versions or setups that were not tested.

Package: `core-memory.zip`  
SHA-256: `67f908a0e29d8549d4d977bb4f525c842e22cd24781b190dcd0e1b3dcff9c94b`

Core Memory runs on Claude Code, on macOS and on Windows.

| Machine | Claude Code | Run from this exact package |
|---|---|---|
| Mac, macOS 27.0, a standard account that starts with nothing installed | 2.1.358 | Every skill's own suite. A new person's guided setup with a live agent, through to a fresh session that greeted them. An upgrade, with a live agent, of the oldest layout, where the agent's boot file sits inside the notes folder. |
| Windows 11 Pro 26H2, a standard account with no administrator rights | 2.1.358 | Every skill's own suite. A new person's guided setup with a live agent, through to a fresh session that greeted them. |

## How the guided setups were run

Each ran with nobody at the keyboard. A live agent followed the setup exactly as written and answered its questions from a fixed sheet of made-up answers. On Windows the account began with no Python and no Obsidian: the launcher fetched the Python runtime, and the agent installed Obsidian without administrator rights. On both machines the install finished, the setup's own final check passed, and a new session started in the new agent's folder greeted the person by name. In the upgrade, the agent was given a folder of its own, its launcher opens there, the person's preferences were carried over word for word, and the original file was left in place with a backup beside it. The people and notes were invented for the test.

## Checked earlier the same day

These ran on files that differ from this package only in its license text and in three passages of wording: two in the startup text of an example settings file, one clause in a card and the comment that repeats it, and one sentence in a card. No program logic changed between those files and this package.

- Every file that changed since the September candidate was read whole, as it now stands, by a reader who did not write the change, the three reworded passages included. Every finding has a recorded answer.
- Four more readers read every file in the package for personal or proprietary content before publication.
- On Windows: every suite under three profile-folder names (plain, one with a space, one with an apostrophe); a first run with no Python under a profile name with an accent in it; a Desktop that Windows records somewhere else inside the profile; the launcher's file changed while its program was running; twelve awkward arguments compared with a direct start; a shell with delayed expansion switched on, and one with command extensions switched off; and a skill folder spelled the eight ways a Windows command spells one.
- On a Mac: every suite under four home-folder names, and about 130 commands, reads and runs, put through the instruction gate.
- On a Mac with no Python of its own, where the hooks find a managed interpreter: an ordinary folder, a project that demands a Python nobody has, and a folder beside a virtual environment.

## Known limits

- The instruction gate judges a command from its text alone. It is known to misjudge a few uncommon shapes. A wrong refusal costs one refused command, and loading the skill's instructions clears it. A miss costs one skill job started without its instructions. Known today: a run inside a one-line loop, or behind a wrapper the gate does not know; a read through `xargs` with a flag and its value written apart; a note written through a heredoc that spells out another skill's trigger command; and a program fed on standard input straight after changing into a skill's folder.
- A Windows session signed in at the screen was not part of these runs, and neither was winget.
- The built-in memory stores found in these runs were empty, so moving existing content out of one was not exercised.
- The desktop shortcut was created and checked on disk. Nobody double-clicked it.
- Updating from the public address could not be tested before publication.
