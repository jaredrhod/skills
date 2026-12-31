# Core Memory verification record

December 2026 release, second package. This says what was run on this exact package before it was published. It makes no promise about machines, versions or setups that were not tested.

Package: `core-memory.zip`  
SHA-256: `d17bbf9c17340ca3fa043ae3497d5a91e24b550a1436fef0bece36414b099831`

Core Memory runs on Claude Code, on macOS and on Windows.

| Machine | Claude Code | Run from this exact package |
|---|---|---|
| Mac, macOS 27.0.1, a standard account that starts with nothing installed | 2.1.358 | Every skill's own suite. An upgrade, with a live agent, of a memory set up by the system before this one, through to the first checkpoint afterwards closing. |
| Windows 11 Pro 26H2, a standard account with no administrator rights | 2.1.358 | Every skill's own suite. The same upgrade, with a live agent, through to the first checkpoint afterwards closing. |

## What changed in this package

Three programs and two manuals differ from the first December package.

- The setup reads where the daily notes sit off the notes that are there. A vault that keeps them in monthly folders gets a checkpoint that looks in those folders. Before, an upgraded vault's first checkpoint could not find the day's note.
- The checkpoint tells a daily note that sits somewhere other than where its settings point from one that is missing. It names where the note is and the setting that does not match, and it does not say to make a second note.
- The mover's check for dead paths treats a name the system refuses to look up as not on disk. Before, a long line in a note could stop that check.

Every changed file was read whole by a reader who did not write the change, and read again at its final version after that reader's findings were answered. Every finding has a recorded answer.

## How the upgrades were run

Each ran with nobody at the keyboard. The starting point was a memory set up by the system before Core Memory, with daily notes in monthly folders, a customer note, a to-do, and a rule the person had added to their agent's file. A live agent followed the upgrade exactly as written and answered its questions from a fixed sheet of made-up answers. Afterwards every note the person had was still in its place, the agent had the same name and way of talking, and the person's own rule was there word for word. A new session then ran a checkpoint: it found the day's note in its monthly folder, wrote the session into it, verified and closed, with no question about the checkpoint and no second note made. The people and notes were invented for the test.

The package was not yet published, so it was placed on each machine where the installer looks for one that is already there. The installer's own download and fingerprint check ran on the first December package.

## Checked on the first December package

The first December package differs from this one only in the changes described above. The setup step that writes the skills' settings was run on a new vault with both packages, and what it prints and every file it writes are the same. These ran on that package, or, where marked earlier, on files that differed from it only in license text and three passages of wording.

- A new person's guided setup with a live agent on each machine, through to a fresh session that greeted them. On Windows the account began with no Python and no Obsidian: the launcher fetched the Python runtime, and the agent installed Obsidian without administrator rights.
- The same setup again on each machine through the public download, after that package was published.
- On the Mac, an upgrade, with a live agent, of the oldest layout, where the agent's boot file sits inside the notes folder.
- Earlier: every file that changed since the September candidate was read whole, as it stood, by a reader who did not write the change, and every finding has a recorded answer. Four more readers read every file in the package for personal or proprietary content.
- Earlier, on Windows: every suite under three profile-folder names (plain, one with a space, one with an apostrophe); a first run with no Python under a profile name with an accent in it; a Desktop that Windows records somewhere else inside the profile; the launcher's file changed while its program was running; twelve awkward arguments compared with a direct start; a shell with delayed expansion switched on, and one with command extensions switched off; and a skill folder spelled the eight ways a Windows command spells one.
- Earlier, on a Mac: every suite under four home-folder names, and about 130 commands, reads and runs, put through the instruction gate.
- Earlier, on a Mac with no Python of its own, where the hooks find a managed interpreter: an ordinary folder, a project that demands a Python nobody has, and a folder beside a virtual environment.

## Known limits

- The instruction gate judges a command from its text alone. It is known to misjudge a few uncommon shapes. A wrong refusal costs one refused command, and loading the skill's instructions clears it. A miss costs one skill job started without its instructions. Known today: a run inside a one-line loop, or behind a wrapper the gate does not know; a read through `xargs` with a flag and its value written apart; a note written through a heredoc that spells out another skill's trigger command; and a program fed on standard input straight after changing into a skill's folder.
- The setup takes the layout of the daily notes from the newest dated note. When that note sits loose in the daily folder while older ones sit in dated folders, it leaves the setting empty and says so in one line that names the dated layout. It does not choose it.
- Someone who upgraded with the first December package and then only updates their skills keeps the setting that package wrote. Their checkpoint names where the day's note is and the value to set.
- Month folders named in a language other than English are not recognised, and are left for the person to set.
- A Windows session signed in at the screen was not part of these runs, and neither was winget.
- The built-in memory stores found in these runs were empty or held only a pointer, so moving existing content out of one was not exercised.
- The desktop shortcut was created and checked on disk. Nobody double-clicked it.
- Updating an installed copy to this package from the public address could not be tested before publication.
