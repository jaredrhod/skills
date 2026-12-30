@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "SCRIPT=%~dp0jaredrhod_relocate.py"
set "RUNTIME=%USERPROFILE%\.local\share\core-memory\python\python.exe"
goto :begin
:use_python
python "%SCRIPT%" %*
exit /b %errorlevel%
:use_python3
python3 "%SCRIPT%" %*
exit /b %errorlevel%
:use_py
py -3 "%SCRIPT%" %*
exit /b %errorlevel%
:launch_runtime
"%RUNTIME%" "%SCRIPT%" %*
exit /b %errorlevel%
:begin
REM ---------------------------------------------------------------------------
REM  The Windows way into this skill. `run.cmd <verb>` instead of `python3 x.py <verb>`.
REM
REM  WHY THIS FILE EXISTS. Windows ships no Python, and where a `python` name DOES
REM  resolve it is usually the Microsoft Store execution alias: a zero-byte stub that
REM  passes every existence check -- `where python` succeeds, so does `which` -- and
REM  then exits 9009 without running anything. So a launcher that LOOKS for an
REM  interpreter finds one and is wrong. This one makes each candidate ANSWER.
REM
REM  It has no behaviour of its own beyond that, deliberately. It resolves an
REM  interpreter and forwards every argument untouched, so it never needs editing
REM  when the program it launches changes.
REM
REM  FOUR THINGS HERE ARE CORRECTNESS REQUIREMENTS RATHER THAN STYLE, and each one
REM  is a silent wrong answer if it is "tidied" away:
REM
REM  1. NO `enabledelayedexpansion`, ANYWHERE. With it on, cmd strips the exclamation
REM     character out of every forwarded argument silently -- an argument carrying one
REM     arrives without it, no error, no warning. That is why errorlevels below are
REM     read on plain lines with goto labels instead of inside parenthesised blocks:
REM     cmd parses each line as it reaches it, so plain %errorlevel% is current there
REM     and needs no delayed expansion. Fold one of these branches back into an
REM     `if (...)` block and the argument-mangling returns with no test to catch it.
REM     The first `setlocal` in this file switches it OFF outright, and command
REM     extensions ON, whatever the calling shell had. Both were measured: on a
REM     machine whose shell has delayed expansion on by default, a bare `setlocal`
REM     mangles the download line below and the first run fails; under a caller
REM     that switched extensions off, `%~dp0` is a syntax error.
REM
REM  2. `equ 0`, NEVER `if not errorlevel 1`. `if errorlevel 1` is a RANGE test, true at
REM     or above the number, so its `not` form is true for everything BELOW it --
REM     NEGATIVE values included. An interpreter that CRASHES on the probe (an access
REM     violation returns a large negative) would read as a healthy Python and be
REM     selected for everything after.
REM
REM  3. `call` ON THE PROBES. If `python` resolves to a .cmd or .bat -- conda wrappers,
REM     pyenv-win, corporate shims, and PATHEXT lists both -- then invoking it without
REM     `call` transfers control permanently and never comes back, so this file simply
REM     ends: no fallback, no warning, no output. The launch lines at the top deliberately
REM     do NOT use `call`, because it performs an extra expansion pass that doubles
REM     carets in forwarded arguments; there the cost is only that this file's own
REM     `exit /b` is not reached, while the program still runs. Measured, that costs
REM     nothing: the shim's own termination carries the exit code out, and no case
REM     could be built where a code was lost. Do not "fix" this by adding `call`.
REM
REM  4. THE BLOCK ABOVE THIS COMMENT NEVER MOVES AND NEVER CHANGES. An update replaces this
REM     file while its program is still running, and cmd.exe goes back to a batch file by
REM     BYTE POSITION when a command returns. The launch lines, and the exit under each one,
REM     sit at the very top so that they are at the same position in every version. Edit
REM     anything below this comment freely and nothing above it: a line added up there
REM     shifts the exits, and the next update of this skill then reads the middle of some
REM     other line as a command. The release check compares that block byte for byte.
REM ---------------------------------------------------------------------------

if not exist "%SCRIPT%" (
  echo run.cmd: cannot find "%SCRIPT%" -- run this from inside the skill folder.
  exit /b 1
)

REM  THE PROBE ASKS TWO QUESTIONS AT ONCE: does this name RUN, and is it NEW ENOUGH.
REM  Running alone is not sufficient -- a Python 2.7 or 3.6 still on PATH answers an
REM  empty program perfectly, gets chosen here, and then every script dies on syntax
REM  it cannot parse, having skipped the runtime path that would have worked.
REM  `range` rather than a comparison: the angle brackets of `>=` are redirection
REM  characters to cmd, and this file should not depend on how they survive quoting.
REM  `a==3` REJECTS a future Python 4 and falls through to the signed runtime. That is a decision:
REM  an untested major version is not something to hand a stranger's install to.
set "VCHECK=import sys;a,b=sys.version_info[:2];raise SystemExit(0 if a==3 and b in range(8,90) else 1)"

call python -c "%VCHECK%" >nul 2>&1
if %errorlevel% equ 0 goto :use_python

call python3 -c "%VCHECK%" >nul 2>&1
if %errorlevel% equ 0 goto :use_python3

call py -3 -c "%VCHECK%" >nul 2>&1
if %errorlevel% equ 0 goto :use_py

goto :use_runtime

:use_runtime
REM The official signed runtime works with native Windows application control.
REM Keep it in the user profile; no registry, global PATH, or system Python install.
if exist "%RUNTIME%" goto :check_runtime
if exist "%USERPROFILE%\.local\share\core-memory\python" goto :runtime_incomplete
echo No working Python found. Downloading a signed Python runtime from https://www.python.org/ -- Ctrl-C now to stop.
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; $target=Join-Path $env:USERPROFILE '.local\share\core-memory\python'; $parent=Split-Path $target; New-Item -ItemType Directory -Force -Path $parent | Out-Null; $temp=Join-Path $parent ('python-download-'+[Guid]::NewGuid().ToString()); New-Item -ItemType Directory -Path $temp | Out-Null; try { $arch=$env:PROCESSOR_ARCHITEW6432; if (!$arch) { $arch=$env:PROCESSOR_ARCHITECTURE }; $suffix=switch ($arch.ToUpper()) { 'AMD64' { '64' } 'ARM64' { 'arm64' } 'X86' { '32' } default { throw 'This Windows processor is not supported by the runtime download' } }; $index=Invoke-RestMethod 'https://www.python.org/ftp/python/index-windows.json'; $entry=$index.versions | Where-Object { $_.company -eq 'PythonEmbed' -and $_.id -match ('^pythonembed-3\.\d+-'+$suffix+'$') -and $_.'sort-version' -match '^3\.\d+\.\d+$' -and $_.url -match '^https://www\.python\.org/ftp/python/3\.\d+\.\d+/python-3\.\d+\.\d+-embed(?:dable)?-(amd64|arm64|win32)\.zip$' -and $_.hash.sha256 -match '^[0-9a-fA-F]{64}$' } | Sort-Object { [version]$_.'sort-version' } -Descending | Select-Object -First 1; if (!$entry -or $entry.url -notmatch '^https://www\.python\.org/ftp/python/3\.\d+\.\d+/python-3\.\d+\.\d+-embed(?:dable)?-(amd64|arm64|win32)\.zip$' -or $entry.hash.sha256 -notmatch '^[0-9a-fA-F]{64}$') { throw 'The official Python index did not supply a supported runtime and checksum' }; $zip=Join-Path $temp 'python.zip'; Invoke-WebRequest -UseBasicParsing $entry.url -OutFile $zip; if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $entry.hash.sha256) { throw 'Python archive checksum mismatch' }; $unpacked=Join-Path $temp 'unpacked'; Expand-Archive $zip $unpacked; $signature=Get-AuthenticodeSignature (Join-Path $unpacked 'python.exe'); if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(?:^|,\s*)O=Python Software Foundation(?:,|$)') { throw 'The Python Software Foundation signature did not verify' }; New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null; if (!(Test-Path -LiteralPath $target)) { try { [IO.Directory]::Move($unpacked,$target) } catch [IO.IOException] { if (!(Test-Path -LiteralPath (Join-Path $target 'python.exe'))) { throw } } }; if (!(Test-Path -LiteralPath (Join-Path $target 'python.exe'))) { throw ('Runtime folder is incomplete: '+$target+'. Preserve it and ask your agent to repair it.') }; Write-Host 'Signed Python runtime is available in your user profile.' } catch { Write-Error $_; exit 1 } finally { Remove-Item -LiteralPath $temp -Recurse -Force }"
if %errorlevel% neq 0 goto :runtime_failed

:check_runtime
"%RUNTIME%" -c "%VCHECK%" >nul 2>&1
if %errorlevel% neq 0 goto :runtime_failed
goto :launch_runtime

:runtime_incomplete
echo run.cmd: this runtime folder is incomplete: "%USERPROFILE%\.local\share\core-memory\python". Preserve it and ask your agent to repair it.
exit /b 9009

:runtime_failed
echo run.cmd: the signed runtime could not be downloaded or run. Keep Windows security enabled and report the error to your agent.
exit /b 9009
