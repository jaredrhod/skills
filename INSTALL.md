# Set up Core Memory

Install and sign in to [Claude Code](https://code.claude.com/docs/en/setup) first. Core Memory uses that account; it does not create one.

Open Terminal on Mac or PowerShell on Windows, then paste the command for your computer. The command verifies and opens the complete package, and supplies the setup message to your agent.

## Mac

```sh
(set -e; coreMemoryInstaller=$(mktemp); trap 'rm -f "$coreMemoryInstaller"' EXIT; curl --fail --location --proto '=https' --proto-redir '=https' https://github.com/jaredrhod/skills/releases/download/core-memory-be6b54e0dd68/install.sh -o "$coreMemoryInstaller"; [ "$(shasum -a 256 "$coreMemoryInstaller" | awk '{print $1}')" = 4868f78828cfdd9c2e2a5c511728a6d310d108c1779cbbc41469038f31832753 ] || { echo "Installer checksum mismatch; nothing was run." >&2; exit 1; }; /bin/sh "$coreMemoryInstaller")
```

## Windows

```powershell
& { $coreMemoryInstaller = Join-Path ([IO.Path]::GetTempPath()) ("core-memory-" + [Guid]::NewGuid().ToString("N") + ".cmd"); try { Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/jaredrhod/skills/releases/download/core-memory-be6b54e0dd68/install.cmd' -OutFile $coreMemoryInstaller -ErrorAction Stop; if ((Get-FileHash -LiteralPath $coreMemoryInstaller -Algorithm SHA256).Hash -ne '4ed2480a5362a1433a89bb55158482e992e9aa25d51e96d5b7c34963cd3d081d') { throw "Installer checksum mismatch; nothing was run." }; & $coreMemoryInstaller; if ($LASTEXITCODE -ne 0) { throw "The helper or agent session exited with code $LASTEXITCODE. Review any message above." } } finally { Remove-Item -LiteralPath $coreMemoryInstaller -Force -ErrorAction SilentlyContinue } }
```

Review the normal folder-trust prompt. Your agent will ask about your identity, projects and notes, explain the changes, and guide the installation. It can supply the required runtime and offer to install Obsidian. Normal permission prompts still apply.

## Prefer a ZIP?

[Download the complete ZIP](https://github.com/jaredrhod/skills/releases/download/core-memory-be6b54e0dd68/core-memory.zip). Extract it, keep its folders together, and follow the README inside. The commands above download the same files.

## Resume

Rerun the same command to reuse an unchanged download and resume the existing setup driver. If the download was edited or is unrecognized, the helper preserves it and explains where it stopped. It does not overwrite personal notes or settings.

`CORE_MEMORY_DOWNLOAD_ROOT` can select a regular download directory inside your home folder. `CORE_MEMORY_DOWNLOAD_URL` can point at an HTTPS mirror of this exact ZIP; the expected checksum remains fixed. HTTP is accepted only for a local `127.0.0.1` test mirror.

The helpers prepare downloads under `.local/share/core-memory/downloads` in your home folder. A preparation lock prevents concurrent writes to the same download. Normal exits clear temporary data; a forcibly stopped Mac preparation can leave an empty lock directory, which the refusal message identifies. The Windows lock file may remain, but its lock is released when the process exits.

Use the new desktop launcher after setup. Ask your agent to check for updates; private settings and notes stay separate from the replaceable components.

[Verification scope](core-memory-verification.md).
