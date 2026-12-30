# Set up Core Memory

Core Memory gives your agent a folder of notes it can return to across conversations. You answer a short interview; your agent sets up the system.

## Before you start

Use **Claude Code on your Mac or Windows PC**, installed and signed in. Start with [Claude Code setup](https://code.claude.com/docs/en/setup). Complete sign-in yourself in its login window. A normal chat on a website cannot install this package on your computer.

You need an internet connection and an account that can use Claude Code. Core Memory does not supply an account. Obsidian is the app you will use to browse your notes; the agent offers to install it if it is missing. The included launchers can download a small runtime into your user profile, so you do not need to install Python or developer tools.

## Start the setup

1. Extract the **complete ZIP**. On Windows, right-click it and choose **Extract All**. On Mac, double-click it. Keep all the included folders together.
2. Move the extracted folder into your home folder. On Mac, open Finder and press **Shift–Command–H**. On Windows, enter `%USERPROFILE%` in File Explorer's address bar and press Enter. Avoid leaving the package in Downloads, Desktop, Documents, or a cloud-synced folder during setup.
3. Open Terminal on Mac or PowerShell on Windows. Type `cd ` with a space after it, drag the extracted folder containing the package README into the window, and press Enter. If Windows inserts a bare path containing spaces, enclose that path in double quotes.
4. Type `claude`, then press Enter. Review the folder-trust prompt for this downloaded folder.
5. Send this message:

> Set up my memory. Read jaredrhod_vault_setup/SKILL.md and its PROGRAM.md completely, then follow the setup driver for this agent.

The agent asks about its personality, your projects, and where your notes should live. It shows the proposed changes before installing the memory system. If you already have a setup, it surveys what exists and preserves your personal settings and notes.

## Prompts you may see

- **Model choice:** setup may suggest your strongest available model. You can still proceed with the model you have.
- **File or command permission:** the agent explains the specific change. Approve the intended setup action using the normal prompt.
- **Obsidian:** allow installation if you want to continue and it is missing. If it is already open, save your work and quit it when asked so its notes-folder registration can be updated.
- **Existing built-in memory:** the agent asks separately before redirecting or importing it. Declining preserves it; the agent explains the two memory locations.
- **Claude Code's auto mode:** use the normal permission mode for setup. Auto mode's safety check refuses the steps that install the memory helpers into Claude's own settings, calling them self-modification. Press Shift+Tab until the mode is normal, run setup, then switch back if you use auto mode.

If a command is refused, let the agent explain the refusal and the exact next step. Do not turn off security protections to get through setup.

If Smart App Control blocks Obsidian or part of its installer, pause here with Windows security enabled. Core Memory needs a working Obsidian installation to finish setup; the agent must report the blocked prerequisite rather than mark it installed. Use [Obsidian's installation help](https://obsidian.md/help/install) for that app.

## Check your new memory

Open the new **Chat with …** desktop launcher. Type `hi`; the agent should greet you using the identity you chose. Obsidian should show your new notes folder.

Tell the agent a small fact you want it to remember and ask it to save it. Open a new conversation using the launcher and ask about that fact. The answer should come from the saved note. Setup is complete only after the new session works.

## After setup

Use the desktop launcher for your memory sessions. Tell the agent when a preference or project changes. Ask it to check for Core Memory updates, repair your setup, move your notes, or remove named components when needed. It previews updates and preserves private settings; removing the components keeps your notes.

Your notes are ordinary Markdown files. The instruction gate covers recognized skill commands, and hooks deliberately leave normal agent use available if they cannot run. The agent still uses judgment to decide what to remember and where to file it.
