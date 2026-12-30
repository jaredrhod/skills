#!/usr/bin/env python3
"""The card gate: refuses to let a skill's job begin when that skill's card was never loaded
this session, and nudges when the owner's request is a skill's job. Four hook entry points
(pretool, posttool, precompact, prompt), a per-session ledger with turn-based ageing, and a
suite that gates its own install."""

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

def harness(cfg):
    value = cfg.get("harness") or "claude-code"
    if value not in ("claude-code", "codex"):
        raise ValueError("harness must be claude-code")
    return value


def hooks_path(cfg):
    if cfg.get("hooks_file"):
        return str(cfg["hooks_file"])
    if harness(cfg) == "codex":
        return str(Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) / "hooks.json")
    return cfg.get("claude_settings") or "~/.claude/settings.json"


def _posix_run(guard, run):
    """How a Unix hook starts the script.

    Under uv the interpreter is ASKED FOR and then run directly, never started through
    `uv run`: a hook's exit status must only ever be the script's own, because the harness
    reads exit 2 as BLOCK and uv exits 2 for troubles of its own. Whatever uv cannot answer
    runs `true` instead, so the hook stands down and `doctor` names it."""
    if " run --no-project" in run:
        # --no-project and --no-config: a project file or a uv setting in the folder the session
        # is standing in must not be able to leave this without an answer (a project's own
        # Python requirement once switched the hook off there). A working virtual environment
        # in that folder is still preferred, which is fine: any Python runs this hook.
        return '"$("{}" python find --no-project --no-config 2>/dev/null || echo true)"'.format(guard)
    return run


def codex_windows_command(guard, run, script, args, marker):
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    suffix = run[run.find('"', 1) + 1:].strip()
    call = "& " + quote(guard) + (" " + suffix if suffix else "")
    call += " " + quote(script) + " " + args
    return ("if (!(Test-Path -LiteralPath " + quote(guard) + ") -or "
            "!(Test-Path -LiteralPath " + quote(script) + ")) { exit 0 }; "
            + call + "; exit $LASTEXITCODE # " + marker)


def native_handler(cfg, command):
    handler = {"type": "command", "command": command}
    if harness(cfg) == "codex":
        handler["additionalContextLimit"] = 0
    elif os.name == "nt":
        handler["shell"] = "powershell"
    return handler


def native_context(cfg, event, text):
    if harness(cfg) == "codex":
        return json.dumps({"hookSpecificOutput": {"hookEventName": event,
                           "additionalContext": text}}, ensure_ascii=False) + "\n"
    return text

KINDS = ("path", "cmd", "tool", "ask")

# A `path:` signature fires only on EXECUTING something under the folder, never on reading it.
# That distinction is load-bearing: `cat <folder>/SKILL.md` is the agent doing the right thing,
# and a gate that blocked it would make the only cure look like the disease.
# These extensions are what the bare-path and relative-name arms recognise as "code being
# run"; an entry point outside them still fires through its interpreter word (INTERP below).
#
# `.cmd` and `.bat` ARE code, and leaving them out gates nothing on Windows. A Windows entry
# point is a batch launcher invoked by NAME with no interpreter word in front of it, so
# neither the interpreter arm nor a bare-path arm without these extensions can see it: the
# derived default never fires, every check reads green, and a skill's job starts on that OS
# with its card unread. That is this gate's own failure mode, on one platform only.
RUNNABLE = (".py", ".sh", ".js", ".rb", ".pl", ".cmd", ".bat")

# Programs that READ what they are handed. Used only to judge what sits after an `xargs` or
# a `-exec`, where the path is passed along rather than executed.
READERS = ("cat", "grep", "egrep", "rg", "wc", "head", "tail", "less", "more", "file", "stat",
           "sed", "awk", "sort", "uniq", "cut", "tr", "diff", "strings", "md5", "md5sum",
           "shasum", "ls", "du", "nl", "od", "xxd", "hexdump", "jq", "cmp", "comm", "cksum",
           "sha1sum", "sha256sum", "basename", "dirname", "realpath", "readlink")

# Interpreter MODULES that only read (or reformat) the files they are handed.
# `python3 -m json.tool <a skill's settings file>` is pretty-printing that file, not running the
# skill. Modules that EXECUTE what they are given (pytest, unittest, pdb, runpy, cProfile) are
# deliberately absent.
READER_MODULES = ("json.tool", "tokenize", "py_compile", "compileall", "ast", "pyflakes",
                  "pycodestyle", "flake8", "pylint", "mypy", "black", "isort", "ruff", "bandit",
                  "pygments", "zipfile", "tarfile", "base64")


# WHICH settings file is in force, recorded at read time. The fallback to the
# example is deliberate, but a live file that gets renamed or moved would then
# demote to example defaults in silence -- right answer, wrong reason, and no
# way to tell. `doctor` names the file it actually read.
SETTINGS_IN_FORCE = []


def settings() -> dict:
    """This install's settings.

    A FRESH DOWNLOAD HAS ONLY THE EXAMPLE, because the live file never ships. Falling back
    to it means the first command a downloader runs works instead of dying on a missing
    file; copying the example to the live name is how they start customising, and nothing
    here ever writes to the example itself."""
    live = Path(os.environ.get("SKILL_LIVE_DIR") or HERE)
    f = live / "jaredrhod_card_gate_settings.json"
    if not f.is_file():
        f = live / "jaredrhod_card_gate_settings.example.json"
    SETTINGS_IN_FORCE.append(f)
    if not f.is_file():
        raise FileNotFoundError(
            "no settings file beside {} -- the shipped example is missing too; restore "
            "the folder from the download".format(live))
    s = json.loads(f.read_text(encoding="utf-8-sig"))
    # A broken edit that stays valid JSON is the likeliest user error, and the shape it
    # produces must be a sentence, never a traceback deeper in.
    if not isinstance(s, dict):
        raise ValueError("{} is valid JSON but not a JSON object".format(f.name))
    if s.get("harness") not in (None, "", "claude-code", "codex"):
        raise ValueError("harness must be claude-code")
    return s


def _lst(cfg, key):
    """A list setting, tolerating the wrong type: a bare string becomes a one-entry list
    rather than being iterated per character into nonsense entries -- a hand-edit that
    drops the brackets must not silently un-gate the machine (or un-scope it) while
    `doctor` reads green."""
    v = cfg.get(key, [])
    if isinstance(v, str):
        return [v] if v else []
    return [x for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []


def ks_path(cfg) -> Path:
    """The RESOLVED killswitch path -- every surface that names the killswitch prints this,
    because printing the raw setting shows a blank to anyone riding the default."""
    ks = cfg.get("killswitch")
    return Path(os.path.expanduser(ks)) if ks else \
        Path.home() / ".{}_card_gate_off".format(cfg.get("agent") or "agent")


def off(cfg) -> bool:
    return ks_path(cfg).exists()


def in_scope(cfg, cwd) -> bool:
    """A user-level hook fires in EVERY session on the machine, including other agents' with
    their own instructions and their own skills. `never_in_dirs` is checked FIRST because the
    exclusions are SUBFOLDERS of the allowed root -- other agents' trees can sit inside this
    one, and a prefix-matching allowlist alone would hand them a block naming a skill they do
    not have.

    An empty `only_in_dirs` fires everywhere, deliberately: installing this changes nothing
    about WHO receives it until someone narrows it on purpose."""
    cwd = os.path.realpath(cwd or os.getcwd())

    def under(d):
        if cwd == d or cwd.startswith(d + os.sep):
            return True
        # Case-insensitive filesystems (macOS, Windows) treat two spellings of a folder
        # that differ only in letter case as ONE folder; a string prefix does not.
        # samefile answers with the disk's own truth, so a case-typo'd scope entry still
        # governs the folder it names -- an allowlist typo must not silently un-gate the
        # machine, and an exclusion typo must not hand another agent our blocks.
        try:
            p = cwd
            while True:
                if os.path.samefile(p, d):
                    return True
                parent = os.path.dirname(p)
                if parent == p:
                    return False
                p = parent
        except OSError:
            return False

    for d in _lst(cfg, "never_in_dirs"):
        if under(os.path.realpath(os.path.expanduser(d))):
            return False
    only = _lst(cfg, "only_in_dirs")
    if not only:
        return True
    return any(under(os.path.realpath(os.path.expanduser(d))) for d in only)


# ---------------------------------------------------------------- declarations

def _parse_list(raw: str, field: str):
    m = re.search(r"^{}:\s*\[(.*?)\]\s*$".format(field), raw, re.M | re.S)
    if m:
        inner = m.group(1)
        # Quoted entries split on the QUOTES, never on commas: a comma is a legal regex
        # character ('cmd:\bfoo{1,2}\b'), and a naive comma split would break such a value
        # into fragments that silently un-gate the skill -- the fix-looks-like-working
        # class of bug. Unquoted entries (no commas possible inside) keep the comma split.
        q = re.findall(r"'([^']*)'|\"([^\"]*)\"", inner)
        if q:
            return [a or b for a, b in q if (a or b).strip()]
        return [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()]
    m = re.search(r"^{}:\s*$\n((?:\s*-\s*.+\n?)+)".format(field), raw, re.M)
    if m:
        return [l.strip().lstrip("-").strip().strip('"').strip("'")
                for l in m.group(1).splitlines() if l.strip()]
    m = re.search(r"^{}:\s*(\S.*?)\s*$".format(field), raw, re.M)
    if m and m.group(1) not in ("[]", "~", "null"):
        return [m.group(1).strip().strip('"').strip("'")]
    return []


_DECL_CACHE = {}


def declarations(cfg):
    """{skill_name: [(kind, value), ...]}.

    A skill that declares nothing gets the DERIVED default -- running its own code -- so most
    skills never need a line written by hand. A skill whose job starts somewhere else (a
    `git push`, an MCP tool, a request about headlines) says so, because only its author can
    know that.

    Memoized per process, like the module map: one pretool event asks this more than once,
    each hook invocation is a fresh process, and the walk reads every card on disk.
    """
    root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
    key = str(root)
    if key in _DECL_CACHE:
        return _DECL_CACHE[key]
    out = {}
    if not root.is_dir():
        _DECL_CACHE[key] = out
        return out
    for d in sorted(root.iterdir()):
        card = d / "SKILL.md"
        if not card.is_file():
            continue
        try:
            # One unreadable card must cost ONE skill's declarations, never the verb --
            # the same OSError tolerance the module walk already carries.
            raw = card.read_text(encoding="utf-8-sig", errors="replace")[:20000]
        except OSError:
            continue
        # ONLY THE FRONTMATTER DECLARES. A `fires_on:` line in the card BODY -- prose, a
        # worked example, a code fence -- must not become a live signature.
        m_fm = re.match(r"\s*---\r?\n(.*?)\r?\n---", raw, re.S)
        raw = m_fm.group(1) if m_fm else ""
        # The derived default is ALWAYS present and declarations are ADDITIVE. A skill that
        # declares `cmd:ffmpeg` still owns its own code. Replacing the default instead of
        # adding to it silently un-gates every skill that declares anything.
        sigs = [("path", str(d))]
        # A symlinked skills_root has TWO true spellings for every folder; a command can
        # be typed with either, so the derived default carries both when they differ.
        _real = os.path.realpath(str(d))
        if _real != str(d):
            sigs.append(("path", _real))
        for item in _parse_list(raw, "fires_on"):
            m = re.match(r"^(\w+):(.+)$", item)
            if m and m.group(1) in KINDS:
                sigs.append((m.group(1), m.group(2).strip()))
        # HOUSE SIGNATURES, from the skill's LIVE settings, never its card. A card ships, so
        # the owner's own trigger words (a business name, a shorthand) cannot live in its
        # frontmatter without leaking -- and a genericized card stops firing on the words the
        # owner actually uses. `house_fires_on` is the same `kind:value` format, read from
        # `*_settings.json` (never the `.example` twin, which ships).
        # The glob is the authority: `*_settings.json` cannot match an `.example.json`
        # name, so the example twin is excluded by construction rather than by a filter.
        for sf in sorted(d.glob("*_settings.json")):
            try:
                _hf = json.loads(sf.read_text(encoding="utf-8-sig")).get("house_fires_on")
                # tolerate a bare string the way every other list setting is tolerated --
                # iterated per character, the owner's trigger words silently never fire
                _hf = [_hf] if isinstance(_hf, str) and _hf else (_hf if isinstance(_hf, list) else [])
                for item in _hf:
                    m = re.match(r"^(\w+):(.+)$", str(item))
                    if m and m.group(1) in KINDS:
                        sigs.append((m.group(1), m.group(2).strip()))
            except Exception:
                pass
        out[d.name] = sigs
    _DECL_CACHE[key] = out
    return out


# ---------------------------------------------------------------- matching

# A single-quoted span may carry a DOUBLED apostrophe, which is how PowerShell writes one inside
# single quotes: `'C:\Users\O''Brien\x.cmd'` is one path, not two strings side by side.
_QUOTED = re.compile(r'"[^"]*"|\'(?:[^\']|\'\')*\'')
HOME = os.path.expanduser("~")


def _spellings(v, home=None):
    """A path is written many ways in real commands and all of them mean the same folder.

    SEPARATOR-AGNOSTIC, because the signature is stored the way the OS spells a path while
    commands are typed the way a person spells one. On Windows the stored form is a
    drive letter with backslashes and the command is typed with a tilde and forward
    slashes: matching only the stored spelling means a `path:` signature never fires
    there, so the gate protects nothing on that OS while every check still reads green.
    A drive-letter path also gets the spellings only Windows shells use: the profile
    variable in PowerShell's, cmd's and Git Bash's form, and the `/c/...` form."""
    home = (HOME if home is None else home).rstrip("/\\")
    full = os.path.expanduser(v).rstrip("/\\")
    windows = re.match(r"^([A-Za-z]):[/\\](.*)$", full)
    out = set()
    for base in {full, full.replace("\\", "/")}:
        out.add(base)
        for h in {home, home.replace("\\", "/")}:
            if not (base.startswith(h + "/") or base.startswith(h + "\\")):
                continue
            frag = base[len(h) + 1:]
            for f in {frag, frag.replace("\\", "/")}:
                out |= {"~/" + f, "~\\" + f, "$HOME/" + f, "${HOME}/" + f}
            if windows:
                # The profile folder as PowerShell, cmd and Git Bash name it by variable.
                back, fwd = frag.replace("/", "\\"), frag.replace("\\", "/")
                out |= {"$env:USERPROFILE\\" + back, "%USERPROFILE%\\" + back,
                        "$USERPROFILE/" + fwd, "${USERPROFILE}/" + fwd}
    if windows:
        # A drive-letter path as Git Bash and WSL spell it: `/c/Users/...`, `/mnt/c/Users/...`.
        # That is what `pwd` prints there, so it is what gets typed.
        letter, tail = windows.group(1), windows.group(2).replace("\\", "/")
        out |= {"/" + letter.lower() + "/" + tail, "/" + letter.upper() + "/" + tail,
                "/mnt/" + letter.lower() + "/" + tail}
    # A folder with an apostrophe in its name is written with the apostrophe doubled inside
    # PowerShell's single quotes.
    out |= {spelling.replace("'", "''") for spelling in out if "'" in spelling}
    return out


def _unquoted(text):
    """Blank quoted spans before matching a COMMAND pattern: text inside quotes is DATA -- an
    echo string, a grep pattern, a commit message -- not a command. A pattern allowed to match
    inside quotes turns a harmless mention of a command into a block.

    The cost, stated: `bash -c "git push"` does not fire. For a gate whose miss is one
    unloaded card and whose false positive is a blocked tool call, that trade runs right."""
    return _QUOTED.sub(lambda m: " " * len(m.group(0)), text)


_ASSIGN = re.compile(r"""(?:^|[;&|\n]|\bexport\s+)\s*([A-Za-z_]\w*)="""
                     r"""(?:"([^"]*)"|'([^']*)'|([^\s;&|]*))""")


def _expand_vars(cmd):
    """Resolve VAR=value assigned in the SAME command. Shell variables do not survive between
    tool calls, so any $VAR used here was set here and can be read. Command substitution is
    left alone, so it stays unresolvable rather than being guessed at."""
    assigns = {}
    for m in _ASSIGN.finditer(cmd):
        val = m.group(2) or m.group(3) or m.group(4) or ""
        if "$(" not in val and "`" not in val:
            assigns[m.group(1)] = os.path.expanduser(val)
    if not assigns:
        return cmd
    return re.sub(r"\$\{(\w+)\}|\$(\w+)",
                  lambda m: assigns.get(m.group(1) or m.group(2), m.group(0)), cmd)


# THE WINDOWS SHELLS BELONG HERE TOO. `cmd /c "<folder>\\run.cmd"` is how an agent on
# Windows runs a batch launcher from a Bash tool at all, and `powershell -File`,
# `Start-Process` and `Invoke-Expression` are the native spellings. Leaving them out
# left the .cmd work protecting only the shapes nobody types on that OS.
# AND `.exe` IS PART OF THE NAME ON WINDOWS. `cmd.exe /c` is the ordinary spelling there,
# and without the suffix it is a different word to every arm that reads this -- including
# the heredoc test, where `bash.exe <<EOF` would fail the interpreter check, blank a body
# that genuinely executes, and make a running script invisible. A half-state where `cmd`
# is seen and `cmd.exe` is not is worse than neither.
# `py` IS THE WINDOWS PYTHON LAUNCHER AND IT IS NOT OPTIONAL HERE: the shipped `run.cmd`
# runs `py -3 "%SCRIPT%"` on any machine where that launcher answers, which is every machine
# where someone installed Python from python.org. Leaving it out meant a skill starting
# through its own launcher, by one of its own four branches, with nothing watching.
# `.` is `source` by another name and runs in the CURRENT shell, which is strictly more
# than a subshell does.
INTERP = (r"(?:(?:python(?:\d+(?:\.\d+)*)?|py|bash|sh|zsh|uv|node|deno|ruby|perl|source|eval|exec"
          r"|cmd|powershell|pwsh|Start-Process|Invoke-Expression|Invoke-Item|iex)"
          r"(?:\.exe)?|\.(?=\s))")

# AN INTERPRETER NAMED BY ITS FULL PATH IS STILL AN INTERPRETER. `/usr/bin/python3 x.py`
# and `C:\Windows\System32\cmd.exe /c ...` are ordinary spellings -- a virtualenv, a
# system32 path, anything a launcher writes -- and matching only the bare word left every
# one of them running a skill's code with nothing watching. The prefix must end in a
# separator, so `notbash` cannot reach the word.
INTERP_CMD = r"(?:(?<![\w.\-])(?:\S*[\\/])?" + INTERP + r")"
_RUNNABLE_RE = "|".join(re.escape(e) for e in RUNNABLE)

# Words that RUN whatever follows them; an interpreter after one is still an invocation.
# `start` is how cmd launches a program, and `wsl` hands the rest of the line to a
# Linux shell -- both RUN what follows them, which is what this list is for.
RUNNERS = r"(?:nohup|sudo|env|time|command|caffeinate|xargs|start|wsl)"


# Existence guards a hook line can open with, in a POSIX shell's spelling and in cmd's.
# Stripped before judging what the line RUNS, or the interpreter behind them is unreachable
# -- the POSIX form gets there by accident (its `||` is a separator the matcher already
# anchors on) and the cmd form does not, which is the kind of asymmetry that reads as a
# platform bug.
_WIRED_GUARDS = re.compile(
    r'^\s*(?:\[\s+!\s+-[fx]\s+"[^"]*"\s+\]\s+\|\|\s+|if\s+exist\s+"[^"]*"\s+)+')


_UV_RUN = re.compile(r"(?:^|[|&;])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:" + RUNNERS +
                     r"\s+(?:-\S+\s+)*)*(?:\S*[\\/])?uv(?:\.exe)?\s+run\b")


def _invokes(plain, raw=None) -> bool:
    """Does this command RUN something, as opposed to reading or naming it?

    This is the half that keeps `cat <folder>/SKILL.md` and `grep foo <folder>/x.py` free.
    Reading a skill's code is how you understand it; a gate that blocked that would make the
    only cure look like the disease.

    AN INTERPRETER WORD ONLY COUNTS AT COMMAND POSITION -- the start of a segment, after a
    pipe or `&`, or after variable assignments and runner words. In ARGUMENT position it is
    data: `grep -rn exec <folder>` is someone reading code that mentions `exec`, and
    blocking that search is blocking the cure again, one word at a time. A BARE runnable
    path at command position (`<folder>/x.sh run`, no interpreter word at all) is an
    invocation too -- skill scripts ship executable, and the derived default must cover
    the way they are actually launched."""
    # The interpreter word is bounded by whitespace OR end-of-line: `cat x.sh | bash`
    # ends the command with a bare interpreter that runs its stdin, and demanding a
    # trailing space made exactly that shape a silent miss.
    # Assignments are legal BOTH before a runner (FOO=1 nohup ...) and after one
    # (`env FOO=1 python3 ...` -- the assignment IS why anyone types env at all).
    pos = (r"(?:^|[|&])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:" + RUNNERS +
           r"\s+(?:-\S+\s+)*(?:[A-Za-z_]\w*=\S*\s+)*)*"
           r"(?:\./|" + INTERP_CMD + r"(?:\s|$)|\S+(?:" + _RUNNABLE_RE + r")(?=\s|$))")
    if re.search(pos, plain):
        return True
    # `uv run [flags] ...` runs whatever it is handed -- AT COMMAND POSITION, the same
    # discipline every arm around this one already has. Matched anywhere on the line it
    # read `grep -n uv run.cmd` as an invocation: the pattern word and the filename put
    # `uv` and `run` adjacent, and a BLOCKED READ is the more expensive error by this
    # gate's own rule. Auditing a launcher for `uv` is exactly that command.
    if _UV_RUN.search(plain):
        return True
    # A QUOTED runnable path AT COMMAND POSITION is an invocation, and it is invisible in
    # `plain` because quoted spans are blanked there. That blanking is what keeps an echo
    # free, so it stays -- and this arm reads the ORIGINAL text instead, demanding command
    # position and a runnable extension. Windows quotes paths as a matter of course, and a
    # batch launcher has no interpreter word in front of it, so without this the commonest
    # spelling on that OS runs a skill's code with nothing watching.
    if raw is not None:
        for body in _command_position_quotes(_WIRED_GUARDS.sub("", raw)):
            if body.endswith(RUNNABLE):
                return True
            # A QUOTED INTERPRETER is an invocation too, and the runnable-extension test
            # cannot see it: that quoted content is a PROGRAM path, and `.exe` is not a
            # script extension. A hook command has this shape -- `"<python>" "<script>"
            # <verb>` -- and so does `"<uv.exe>" run --no-project "<script>"`, so without it
            # the gate could not read a command of the kind it installs.
            if re.fullmatch(INTERP, re.split(r"[\\/]", body)[-1]):
                return True
    # `xargs` and `-exec` hand the files to whatever follows, so WHAT FOLLOWS decides.
    # Handing them to `cat`, `grep`, `wc` or `head` is reading, and reading a skill's card
    # and source is the one thing this gate must never block.
    # Flags between xargs/-exec and the program (`xargs -n1 cat`, `xargs -I{} cat {}`)
    # are skipped, or the flag itself would be judged and every flagged read would block.
    m = re.search(r"(?:\bxargs\b|-exec\b)\s+(?:-\S+\s+)*(\S+)", plain)
    if m:
        return m.group(1).rsplit("/", 1)[-1] not in READERS
    return bool(re.search(r"\bxargs\b|-exec\b", plain))


_INTERP_SCRIPT = re.compile(r"(?:^|[|&;])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:" + RUNNERS +
                            r"\s+(?:-\S+\s+)*(?:[A-Za-z_]\w*=\S*\s+)*)*(" + INTERP_CMD +
                            r")\s+((?:-\S+\s+)*)(\S+)")

_BARE_INVOKE = re.compile(r"(?:^|[|&;])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:" + RUNNERS +
                          r"\s+(?:-\S+\s+)*(?:[A-Za-z_]\w*=\S*\s+)*)*((?:\./\S+)|(?:\S+(?:"
                          + _RUNNABLE_RE + r")))(?=\s|$)")


def _rooted_command_path(value):
    """Shell roots use either separator, independently of the host Python's isabs rules."""
    value = os.path.expanduser(value)
    return value.startswith(("/", "\\")) or bool(re.match(r"^[A-Za-z]:[/\\]", value))


def _cut_at_a_space(value) -> bool:
    r"""True when this is only the first piece of a longer path that has a space in it.

    A script token is captured up to the first space, so under `C:\Users\Jane Doe` every
    path arrives as `C:\Users\Jane`. The folder it would sit in gives it away: it holds an
    entry whose name goes on after that space."""
    try:
        parent, leaf = os.path.split(str(value).rstrip("/\\"))
        if not leaf or not os.path.isdir(parent):
            return False
        head = os.path.normcase(leaf) + " "
        return any(os.path.normcase(entry).startswith(head) for entry in os.listdir(parent))
    except OSError:
        return False


def _spoken_for(cfg, name, sig, unq, carried=False) -> bool:
    r"""Every invocation in this segment is an interpreter busy running its OWN, non-skill
    script: `cat <folder>/SKILL.md | python3 /tmp/fmt.py` pipes the card as DATA into a
    formatter, and `python3 /tmp/other.py <folder>/notes.md` hands a skill file as an
    ARGUMENT. Neither runs the skill's code, and blocking either blocks reading -- the one
    thing this gate must never do.

    A bare interpreter with no script token (`cat x.sh | bash`) is NOT spoken for: it runs
    its stdin, which is exactly the skill's code. And only a token that plausibly IS a
    whole script (a runnable extension, or a file that exists) can speak for its
    interpreter: `\S+` cannot span a space, so on a home path CARRYING one the capture is
    a prefix of the real path -- blanking on that fragment un-gated true invocations on
    every spaced Windows home. A bare relative name after a cd into the folder is the
    skill's own code, so it keeps its claim.

    Rescued spans are filled with a NEUTRAL WORD, never spaces: space-fill made whatever
    followed read as command position, so a skill file handed to the blanked script as an
    ARGUMENT was re-found as a bare invocation and blocked -- a false positive on a read."""
    out = unq
    changed = False
    # AN INLINE PROGRAM IS NEVER THE SKILL'S CODE. `python3 -c "..."`, `node -e "..."`,
    # `bash -lc "..."` carry their source on the command line, so there is no script token
    # to recognise and nothing here to rescue -- and a carried `cd` then claimed them.
    # Standing in a skill's folder is where anyone working on it stands, so this blocked
    # `python3 -c "print(1)"` for the whole time somebody was working on that skill.
    # ONLY THE INLINE PROGRAM ITSELF IS WAVED THROUGH. Answering yes for the whole segment
    # also waved through a skill's own script standing in the same pipeline:
    # `python3 <folder>/x.py status | python3 -c "..."` runs the skill and merely filters
    # what it prints.
    for m in _INLINE_CODE.finditer(unq):
        out = out.replace(m.group(0), "x" * len(m.group(0)), 1)
        changed = True
    for m in _INTERP_SCRIPT.finditer(unq):
        script = m.group(3)
        # AN INTERPRETER RUNNING A READER MODULE IS BUSY WITH THAT MODULE. The token after
        # `-m` is a module name, never a path, so nothing below can recognise it.
        if m.group(2).split()[-1:] == ["-m"] and script in READER_MODULES:
            out = out.replace(m.group(0), "x" * len(m.group(0)), 1)
            changed = True
            continue
        pathy = (_rooted_command_path(script) or script.startswith("~")
                 or "/" in script or "\\" in script)
        # AN ABSOLUTE PATH OUTSIDE THE SKILL IS THE INTERPRETER'S OWN TOOL, extension or
        # not. The tools people actually run this way -- prettier, black, eslint, ruff --
        # carry none, so demanding one meant a formatter pointed at a skill file was read
        # as the skill running, and inside the folder the carried context claimed it.
        # An absolute path counts only with a REAL directory component: `/c` is cmd's
        # switch, not a program, and reading it as one rescued `cmd /c "<launcher>"` into
        # invisibility -- the suite caught that within a minute of the change.
        _sx = os.path.expanduser(script)
        # A PIECE OF A SPACED PATH IS NEVER A WHOLE SCRIPT, whichever way it would otherwise
        # qualify: it can exist (two profiles, `Jane` and `Jane Doe`) and it always has
        # directory components. Counting it blanked the real invocation behind it, so on a
        # home folder with a space in its name skill code run through an interpreter went
        # ungated.
        whole = (script.endswith(RUNNABLE)
                 or ((os.path.exists(_sx) or (_rooted_command_path(_sx) and len(Path(_sx).parts) > 2))
                     and not _cut_at_a_space(_sx)))
        # THE CARRIED RESCUE REACHES THIS ARM TOO. Inside the folder, `python3 ./x.py` is
        # the skill's own code -- arguably the commonest way anyone runs a script they just
        # cd'd to, and more common than the unprefixed form beside it. The `./` prefix
        # defeats the skill-file recognition, so without this the interpreter is read as
        # busy with an unrelated local tool. An ABSOLUTE path still gets the rescue.
        if carried and not _rooted_command_path(script):
            continue
        if pathy and whole and not _references(cfg, name, sig, script):
            out = out.replace(m.group(0), "x" * len(m.group(0)), 1)
            changed = True
    # The same rescue for a `./tool` or a bare runnable PATH at command position: a local
    # script handed a skill file as an argument (`./deploy.sh --config <folder>/x.json`)
    # is running ITSELF, not the skill.
    for m in _BARE_INVOKE.finditer(out):
        script = m.group(1)
        pathy = (script.startswith("./") or _rooted_command_path(script) or script.startswith("~")
                 or "/" in script or "\\" in script)
        # INSIDE THE FOLDER, A RELATIVE SCRIPT IS THE SKILL'S OWN. After a `cd` into it,
        # `./run.cmd` names the skill's entry point, not an unrelated local tool -- and
        # `./x.sh` after a cd is the most ordinary way a shipped executable script is run.
        # Waiving it made the commonest POSIX spelling free while the bare-name form beside
        # it was caught. An ABSOLUTE path still gets the rescue: it names somewhere else,
        # whatever directory the shell happens to be standing in.
        if carried and not _rooted_command_path(script):
            continue
        # AN INTERPRETER IS NOT "THE INTERPRETER'S OWN SCRIPT". `./bin/uv run <skill file>`
        # reaches uv by a project-relative path, and rescuing that token blanked the very
        # word that made the line an invocation.
        if re.fullmatch(INTERP, re.split(r"[\\/]", script)[-1]):
            continue
        if pathy and not _references(cfg, name, sig, script):
            out = out.replace(m.group(0), "x" * len(m.group(0)), 1)
            changed = True
    return changed and not _invokes(out)


# An interpreter handed its source ON THE COMMAND LINE rather than in a file.
_INLINE_CODE = re.compile(r"(?:^|[|&;])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:" + RUNNERS +
                          r"\s+(?:-\S+\s+)*)*(?:\S*[\\/])?" + INTERP +
                          r"\s+(?:-\S+\s+)*(?:-c|-e|-lc|-ic|--command|--eval)\b")


_MODULE_OWNER_CACHE = {}


def _module_owner(cfg):
    """{module name: skill}. DERIVED, because a `python3 -m toolkit.cli` invocation names no
    path at all, and skills are routinely invoked exactly that way. A package dir (one with
    an __init__.py) inside a skill folder is that skill's module; a loose top-level .py is
    not mapped -- `-m` on one only works with the folder on sys.path, and a miss here fails
    toward free, never toward blocking.

    Memoized per process: a single pretool event asks this once per declared skill, and each
    hook invocation is a fresh process, so the cache can never go stale across events."""
    root = str(Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills")))
    if root in _MODULE_OWNER_CACHE:
        return _MODULE_OWNER_CACHE[root]
    out = {}
    if not Path(root).is_dir():
        _MODULE_OWNER_CACHE[root] = out
        return out
    for d in sorted(Path(root).iterdir()):
        if not (d / "SKILL.md").is_file():
            continue
        try:
            for child in d.iterdir():
                if child.is_dir() and (child / "__init__.py").is_file():
                    out[child.name] = d.name
        except OSError:
            continue
    _MODULE_OWNER_CACHE[root] = out
    return out


def _references(cfg, name, v, plain) -> bool:
    """Does this command point AT this skill, by any spelling a real command uses?

    BOTH SIDES ARE SEPARATOR-NORMALISED, not just the stored one. On Windows
    `expanduser` on a tilde spelling returns a MIXED path -- a backslash home
    joined to a forward-slash tail -- so a command that expands a tilde carries a spelling that is
    neither all-backslash nor all-forward, and generating variants of the signature alone
    matched none of it. That left `path:` signatures silently dead for the commonest
    Windows shape while every check still read green."""
    plain_fwd = plain.replace("\\", "/")
    for s in _spellings(v):
        for hay, needle in ((plain, s), (plain_fwd, s.replace("\\", "/"))):
            e = re.escape(needle)
            # the folder path itself, anywhere
            if re.search(e + r"(?![\w.\-])", hay):
                return True
            # cd or pushd into it, then work relatively
            if re.search(r"\b(?:cd|pushd)\s+[\"']?" + e + r"[\"']?(?:\s|;|&|$)", hay):
                return True
    # a RELATIVE reference to the folder by name (`cd ~/.claude/skills && python3 x/y.sh`).
    # The lookbehind keeps ANOTHER install's absolute path from firing this one, and it has
    # to exclude the backslash too or the same protection is missing on Windows. It also
    # rejects the `.` and `/` of a leading `./`, so a `./<folder>/x.sh` spelling is a MISS
    # -- the free direction, and the bare-path arm still catches the unprefixed form.
    if re.search(r"(?<![\w.\-/\\])" + re.escape(name) + r"[/\\]\S*(?:" + _RUNNABLE_RE + r")\b", plain):
        return True
    # `python -m <module>` where the module belongs to this skill
    for mod, owner in _module_owner(cfg).items():
        if owner == name and re.search(r"-m\s+" + re.escape(mod) + r"(?:[.\s]|$)", plain):
            return True
    return False


# `&&`, `||`, `;` and a newline start a NEW command. A PIPE does not: `ls x | xargs
# bash` is one logical command with data flowing through it, and splitting there
# would lose the shapes that pipe a path into an executor.
_SEGMENT = re.compile(r"&&|\|\||[;\n]")


# A heredoc opener, and whether the command receiving the body is an INTERPRETER.
# `cat > notes.md <<EOF` writes the body to a file; `bash <<EOF` RUNS it. Those are opposite
# answers, so the distinction is made here rather than treating every body the same.
_HEREDOC = re.compile(r"<<-?\s*([\"\']?)([A-Za-z_][\w-]*)\1")


def _blank_heredocs(text):
    """Every heredoc BODY replaced with spaces, unless an interpreter is what receives it.

    A HEREDOC BODY IS DATA BEING WRITTEN, NOT A COMMAND LINE. Segments are split on raw
    newlines, so without this every line of a body becomes its own "segment" and anything at
    the start of it reads as command position -- which makes writing documentation that
    QUOTES a command indistinguishable from running it. This project's whole activity is
    writing documentation about these skills, so that is not a corner case.

    Length is PRESERVED (spaces, not deletion) because `_segments` finds separators on one
    view and slices another by offset.

    THREE THINGS HERE ARE LOAD-BEARING, and each one is a hole if it is dropped:

    AN OPENER INSIDE QUOTES IS NOT AN OPENER. A `<<EOF` inside a quoted string is text,
    not an opener -- and taken as one it has no terminator, so everything after it is
    blanked and any real invocation below goes INVISIBLE. That is the expensive direction,
    and it is a one-line bypass of the whole gate if the guard is missing.

    AN UNTERMINATED OPENER BLANKS NOTHING, for the same reason: blanking too much hides an
    invocation, blanking too little costs at worst one blocked call.

    THE INTERPRETER TEST SKIPS RUNNERS. `bash <<EOF` executes its body and keeps its claim;
    so does `sudo bash <<EOF`, and reading only the first word makes that execution
    invisible."""
    # OPENERS ARE FOUND IN THE RAW TEXT and then judged by POSITION against the blanked
    # view. Searching the blanked view directly loses `<<'EOF'` -- a quoted terminator is
    # ordinary shell, and blanking eats the word while leaving the `<<`. Asking instead
    # whether the `<<` ITSELF sits inside a quoted span answers the real question.
    view = _unquoted(text)
    lines = text.split("\n")
    out = list(lines)
    touched = False
    blanked = []                    # (start, end) character spans already claimed as bodies
    for m in _HEREDOC.finditer(text):
        if view[m.start()] != text[m.start()]:
            continue                # the `<<` is inside quotes: it is text, not an opener
        # AND AN OPENER INSIDE AN EARLIER BODY IS DATA TOO -- the exact symmetry of the
        # quote guard above, one layer in. A card or README that SHOWS a heredoc example,
        # written through a heredoc, otherwise has its inner `<<WORD` taken as real: the
        # search runs past the outer terminator to a stray match below and blanks a live
        # invocation on the way there.
        if any(a <= m.start() < b for a, b in blanked):
            continue
        head = view[:m.start()]
        line_start = head.rfind("\n") + 1
        # RUNNERS and variable assignments come off first, the way every other arm here
        # does it, or `sudo bash <<EOF` reads as a writer and its executed body vanishes.
        lead = head[line_start:].strip()
        lead = re.sub(r"^(?:(?:[A-Za-z_]\w*=\S*|" + RUNNERS + r")\s+)*", "", lead)
        first = lead.split()
        # SPLIT ON BOTH SEPARATORS: `C:\\Windows\\System32\\cmd.exe` keeps its whole path
        # when only `/` is stripped, and then matches nothing.
        if first and re.fullmatch(INTERP, re.split(r"[\\/]", first[0])[-1]):
            continue                # an interpreter EATS the body; it keeps its claim
        word = m.group(2)
        opener_line = text[:m.end()].count("\n")
        closing = None
        for i in range(opener_line + 1, len(lines)):
            if lines[i].strip() == word:
                closing = i
                break
        if closing is None:
            continue                # unterminated: blank nothing rather than hide something
        for i in range(opener_line + 1, closing):
            out[i] = " " * len(lines[i])
        body_start = sum(len(x) + 1 for x in lines[:opener_line + 1])
        blanked.append((body_start, sum(len(x) + 1 for x in lines[:closing])))
        touched = True
    return "\n".join(out) if touched else text


_CONTINUED = re.compile(r"\\\r?\n")


def _segments(text):
    """A command line split into the pieces a shell would run separately.

    REFERENCE AND INVOCATION MUST MEET IN THE SAME SEGMENT. Matched across a whole line,
    `bash -lc 'echo hi' && cat <folder>/SKILL.md` fires: one half finds an interpreter,
    the other finds the folder, and the gate blocks a person for READING a card. That is
    the failure this whole design exists not to cause, so the two halves are asked of one
    segment at a time.

    Separators are found on the QUOTE-BLANKED view and applied to the original by offset
    (_unquoted preserves length, so offsets line up): a `&&` INSIDE a quoted string is
    data, and splitting on it severed the quote so neither half could be blanked -- an
    echo of a command then blocked, which quoted text exists to prevent."""
    text = _blank_heredocs(text)
    # A LINE THAT ENDS IN A BACKSLASH GOES ON WITH THE NEXT ONE: to a shell the two are one
    # command. Read as two, the second line stood at command position and a file named there
    # was taken for a program being run. Joined HERE, after the heredoc bodies are blanked: a
    # note written through a heredoc may end its last line in a backslash, and joining that
    # line to the terminator hides the terminator, so the whole note is judged as commands.
    # Only the backslash: a backtick before a newline closes a code fence or a command
    # substitution far more often than it continues a PowerShell line.
    text = _CONTINUED.sub(lambda m: " " * len(m.group(0)), text)
    view = _unquoted(text)
    out, last = [], 0
    for m in _SEGMENT.finditer(view):
        out.append(text[last:m.start()])
        last = m.end()
    out.append(text[last:])
    return [s for s in out if s.strip()]


# A quoted span sitting at COMMAND POSITION: the thing being RUN is itself quoted, with no
# interpreter word in front of it. That is the ordinary spelling on Windows, where paths carry
# spaces and get quoted as a matter of course -- and it is what a PowerShell call operator (`&`)
# or a cmd `call` produces. Runners and variable assignments may sit in front; `echo "..."` may
# not, because there the quote is an ARGUMENT and echo is not at command position.
# An INTERPRETER AND ITS FLAGS may sit in front of the quote too, which is how a Windows
# shell is handed a launcher: `cmd /c "...\run.cmd"`, `powershell -File "...\run.cmd"`.
# That is safe here ONLY because every caller also demands that the quoted content end in a
# RUNNABLE extension or be an interpreter's own name -- `python3 -c "x = 'a/b.cmd'"` is an
# inline program whose text merely names a path, and its content is neither, so it stays free.
_CMDPOS_QUOTE = re.compile(
    r'(?:^|[|&;])\s*(?:[A-Za-z_]\w*=\S*\s+)*'
    # `start "" "<path>"` is cmd's own idiom -- the first quoted argument is the WINDOW
    # TITLE, not the program, and an empty one is the documented way to skip it. Without
    # allowing a quoted token after a runner, the launcher behind it is invisible.
    r'(?:' + RUNNERS + r'\s+(?:-\S+\s+)*(?:"[^"]*"\s+)*)*'
    # A SLASH FLAG IS SHORT AND HAS NO SECOND SLASH -- `/c`, `/k`, `/q`. Allowing any
    # `/...` token swallowed `/usr/local/bin/prettier` as though it were a switch, so an
    # interpreter running its own EXTENSIONLESS tool (prettier, black, eslint, ruff) claimed
    # the skill file handed to it as an argument. That is linting a skill's source getting
    # blocked, which is the one thing this gate must never do.
    r'(?:' + INTERP_CMD + r'\s+(?:(?:-\S+|/[A-Za-z]\w{0,2}(?=\s))\s+)*)?'
    r'(?:call\s+|&\s*)?(?:"([^"]+)"|\'((?:[^\']|\'\')+)\')')


def _quoted_body(match):
    "The text between the quotes, whichever kind they were."
    return match.group(1) if match.group(1) is not None else match.group(2)


def _command_position_quotes(text, _inner=False):
    r"""The quoted text of every quoted program found at command position.

    TWO THINGS ARE CHECKED AGAINST THE QUOTES AS A SHELL PAIRS THEM, left to right:

    A SEPARATOR INSIDE A QUOTED STRING IS TEXT, not a command boundary. The `&` in
    `grep '&&' "<file>"`, the `|` inside a jq filter and the `&` in `echo "use: & '<path>'"`
    start nothing, and read as boundaries they turned a search, a filter and an echo into
    "running" whatever path stood next to them.

    THE QUOTE HAS TO BE ONE THAT OPENS. Scanning raw text, the closing quote of one argument
    can be taken for the opening quote of a string that is really the gap up to the next
    quote of its kind.

    A quoted string can itself be a command line handed to another shell:
    `powershell -Command "& '<folder>\run.cmd' verb"`. A double-quoted string may hold
    apostrophes, so that whole outer string is one match; what it holds is searched the same
    way, one level down, or the launcher inside it would go unseen."""
    spans = [(q.start(), q.end()) for q in _QUOTED.finditer(text)]
    opens = {start for start, _end in spans}
    inside = bytearray(len(text) + 1)
    for start, end in spans:
        for i in range(start + 1, end - 1):
            inside[i] = 1
    seen = set()
    for at in [0] + [i for i, ch in enumerate(text) if ch in "|&;" and not inside[i]]:
        match = _CMDPOS_QUOTE.match(text, at)
        if not match:
            continue
        opening = (match.start(1) if match.group(1) is not None else match.start(2)) - 1
        if opening not in opens or opening in seen:
            continue
        seen.add(opening)
        body = _quoted_body(match)
        yield body
        if not _inner and ("'" in body or '"' in body) and not body.endswith(RUNNABLE):
            for found in _command_position_quotes(body, True):
                yield found


def _quoted_target(cfg, name, v, seg) -> bool:
    """A quoted path counts as a REFERENCE only when something stands ready to run or enter it.

    TWO SHAPES, and the second is the one Windows produces. First: an interpreter, a `cd`, or a
    `./` ahead of the opening quote -- with its own flags and subcommands allowed in between, so
    `uv run --no-project "<folder>/x.py"` counts the way `python3 "<folder>/x.py"` does. Second:
    the quoted path IS the command, which is how a batch launcher is invoked and how PowerShell's
    `&` and cmd's `call` spell it; that arm demands a RUNNABLE extension, so a quoted folder name
    at command position claims nothing.

    `echo "see <folder>/x.py" | python3 filter.py` stays free under both: echo is not an
    interpreter, and the quote after it is an argument rather than command position."""
    # The interpreter lead stays TIGHT -- a quote immediately after the word. Widening it to
    # any text swept in `python3 -c "<program that merely names the path>"`, which runs an
    # inline program rather than the skill, and this gate resolves every ambiguity toward
    # missing rather than blocking. `uv run` earns its own lead instead, because its flags
    # sit between the word and the path it is handed.
    # The uv lead carries the SAME path prefix and `.exe` tolerance as every other
    # interpreter here, or `uv.exe run "<path>"` is an interpreter the gate half-knows.
    lead = (r'(?:(?:' + INTERP_CMD + r'|cd|pushd|\./)\s*'
            r'|(?:\S*[\\/])?uv(?:\.exe)?\s+run(?:\s+-{1,2}\S+)*\s+)["\']')
    for s in _spellings(v):
        if re.search(lead + r'[^"\']*' + re.escape(s), seg):
            return True
    if re.search(lead + r'[^"\']*(?<![\w.\-/\\])' + re.escape(name) + r'[/\\]', seg):
        return True
    for body in _command_position_quotes(seg):
        if not body.endswith(RUNNABLE):
            continue
        if _references(cfg, name, v, body):
            return True
    # A QUOTED INTERPRETER AT COMMAND POSITION MAKES EVERY QUOTED PATH AFTER IT AN
    # ARGUMENT TO A REAL INVOCATION. `"<python>" "<script>" <verb>` is the shape a hook
    # command has, and `"<uv.exe>" run --no-project "<script>"` is another: BOTH halves are quoted, so the interpreter
    # leads above find nothing to stand on and the runnable-extension arm never reaches the
    # second quote, which is not at command position. The first token being an interpreter
    # is what settles it -- an `echo` in that slot proves nothing and claims nothing.
    # SUCH A LINE CAN OPEN WITH EXISTENCE GUARDS -- `[ ! -x "..." ] ||` in a POSIX shell,
    # `if exist "..."` in cmd -- which is what stands between the start of the line and
    # the interpreter. The same strip `_cmd_runnable` uses, for the same reason.
    _lead = _WIRED_GUARDS.sub("", seg)
    lead_q = re.match(r'\s*(?:&\s*)?(?:"([^"]+)"|\'((?:[^\']|\'\')+)\')', _lead)
    if lead_q and re.fullmatch(INTERP, re.split(r"[\\/]", _quoted_body(lead_q))[-1]):
        # AND ONLY UNTIL SOMETHING ELSE BECOMES THE TARGET. A PATH-SHAPED token between the
        # interpreter and the quoted file is the interpreter's OWN tool -- `"node.exe"
        # "C:\tools\prettier" "<skill file>"` is a formatter reading that file, and
        # vouching past it blocks the read. Bare words and flags are subcommands and
        # switches (`uv run --no-project`) and do not take the target away.
        rest = _lead[lead_q.end():]
        for tok in re.finditer(r'"[^"]*"|\'(?:[^\']|\'\')*\'|\S+', rest):
            raw_tok = tok.group(0)
            body = raw_tok[1:-1] if raw_tok[:1] in "\"'" else raw_tok
            if _references(cfg, name, v, body):
                return True
            if raw_tok.startswith(("-", "/")) and not re.search(r"[\\/].*[\\/]", raw_tok):
                continue                      # a switch, not a path
            if re.search(r"[\\/]", body):
                break                         # the interpreter's own tool takes the target
    return False


def fires(sigs, kind, text, cfg=None, name=None) -> bool:
    plain = text
    if kind == "cmd" and text:
        # cmd is the only arm that reads `plain`; the path arm builds its own views per
        # segment, so computing this for path too was pure waste on the hottest path.
        plain = _expand_vars(_unquoted(text))
    for k, v in sigs:
        if k != kind or not text:
            continue
        try:
            if kind == "path":
                # REFERENCE + INVOCATION, both required. A narrower "runs a .py under this
                # folder" rule misses the shapes real commands are typed in: pushd, cd to the
                # skills root, an assembled shell variable, `uv run --directory`, a bare
                # `-m module`, find -exec, xargs.
                # A QUOTED PATH IS STILL A PATH -- routinely quoted in a real command, and
                # always on Windows where paths carry spaces -- so the reference half reads
                # quotes stripped. The INVOCATION half still reads them BLANKED, so an echo
                # of a command never counts as running it. Both must land in one segment.
                # Variables are expanded over the WHOLE line first, because the assignment
                # and the use live in different segments by construction.
                whole = _expand_vars(text)
                carried = False
                for seg in _segments(whole):
                    # Balanced quote PAIRS are unwrapped (their content is a real path);
                    # a LONE quote character stays, because a home path can legitimately
                    # carry an apostrophe -- stripping every quote made such a signature
                    # unmatchable and left the path watchpoint protecting nothing.
                    ref_view = _QUOTED.sub(lambda q: " " + q.group(0)[1:-1] + " ", seg)
                    here = _references(cfg, name, v, ref_view)
                    if here and not _references(cfg, name, v, _unquoted(seg)):
                        # The only mention of the folder sits INSIDE quotes. Quoted-and-RUN
                        # is still a path -- `python3 "<folder>/x.py"`, the norm wherever
                        # paths carry spaces -- but quoted-and-merely-mentioned is data: an
                        # echo, a grep pattern, a message piped through anything.
                        here = _quoted_target(cfg, name, v, seg)
                    # A segment that moves INTO the folder hands its context to the ones
                    # after it: `cd <folder> && python3 x.sh` is running the skill's code.
                    # A later segment that cds ELSEWHERE takes that context away again.
                    # At COMMAND POSITION only: a grep whose pattern is the word `cd`
                    # mentions the word without entering anything, and promoting that
                    # mention poisoned every later segment on the line.
                    if re.search(r"(?:^|[|&;])\s*(?:cd|pushd|popd)\b", _unquoted(seg)):
                        carried = here
                    if here or carried:
                        _unq = _unquoted(seg)
                        if _invokes(_unq, seg) and not _spoken_for(
                                cfg, name, v, _unq, carried=carried and not here):
                            return True
            elif kind == "cmd":
                if re.search(v, plain):
                    return True
            elif kind == "tool":
                if fnmatch.fnmatch(text, v):
                    return True
            elif kind == "ask":
                if re.search(v, text, re.I):
                    return True
        except re.error:
            continue                  # a malformed pattern must never wedge a tool call
    return False


def owners(cfg, kind, text):
    """Which skills claim this moment as the start of their job."""
    return [n for n, s in declarations(cfg).items() if fires(s, kind, text, cfg, n)]


# ---------------------------------------------------------------- the ledger

def ledger_path(cfg, session="", create=True) -> Path:
    # CARD_GATE_STATE_DIR exists so a HAND TEST cannot clobber the live ledger. `posttool`
    # writes unconditionally, so probing the gate by hand with a made-up session id evicts the
    # real session's loaded cards and makes it block skills whose cards WERE read.
    # The `agent` setting is an AGENT NAME, not a convention: another install's agent is called
    # something else, so the real value stays in settings and this fallback is generic.
    v = os.environ.get("CARD_GATE_STATE_DIR") or cfg.get("state_dir")
    p = Path(os.path.expanduser(v)) if v else \
        Path.home() / ".{}".format(cfg.get("agent") or "agent") / "data" / "card-gate"
    # CREATION IS THE CALLER'S CHOICE, and `doctor` is the reason. A diagnostic that BUILDS
    # the thing it is diagnosing is not read-only: creating the state tree on a machine that
    # has never run the gate, then reporting "ledger writable: yes", describes a directory
    # this call just made. Writers pass the default; `doctor` does not.
    if create:
        p.mkdir(parents=True, exist_ok=True)
    # ONE FILE PER SESSION, because this is a user-level hook and several sessions run at
    # once on a real machine -- two terminal windows, plus a headless one. A single
    # shared file meant every session's write EVICTED every other session's loads, so the
    # gate blocked cards that genuinely had been read minutes earlier. Keying the file by
    # session id makes eviction impossible by construction instead of unlikely by luck.
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session or "")[:64]
    return p / ("ledger-{}.json".format(safe) if safe else "ledger.json")


def _read(cfg, session):
    """(turn, {name: turn_it_was_loaded}) for THIS session. A different session id reads empty
    rather than inheriting, so a fresh session never starts out believing it has read anything."""
    try:
        d = json.loads(ledger_path(cfg, session).read_text(encoding="utf-8-sig"))
        if d.get("session") != session:
            return 0, {}
        loaded = d.get("loaded")
        # The pre-expiry format was a flat list with no stamps. An unstamped entry cannot be
        # judged fresh, and claiming it is would carry the exact staleness this exists to end.
        if not isinstance(loaded, dict):
            return int(d.get("turn") or 0), {}
        return int(d.get("turn") or 0), {k: int(v) for k, v in loaded.items()}
    except Exception:
        return 0, {}


def _write(cfg, session, turn, loaded) -> None:
    try:
        f = ledger_path(cfg, session)
        # Atomic, with a pid-unique temp name: several hooks write this file concurrently
        # (three cards loaded in one message fire three recorders at once), and a shared
        # truncate-and-write tears the JSON so the next read sees garbage and the gate
        # forgets every load. os.replace means a reader only ever sees a whole document;
        # the last concurrent writer still wins, which costs one re-block, never a wave-through.
        _tmp = "{}.tmp-{}".format(f, os.getpid())
        with open(_tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"session": session, "turn": turn, "loaded": loaded}))
        os.replace(_tmp, str(f))
        # Old sessions leave files behind; a week-old ledger belongs to a session that is
        # long gone. A .tmp-<pid> orphan is a writer killed mid-replace. Best effort,
        # never load-bearing.
        for sib in list(f.parent.glob("ledger-*.json")) + list(f.parent.glob("*.tmp-*")):
            try:
                if sib != f and time.time() - sib.stat().st_mtime > 7 * 86400:
                    sib.unlink()
            except OSError:
                pass
    except Exception:
        pass


def ledger(cfg, session) -> set:
    """Cards loaded in this session AND STILL FRESH.

    A CARD DECAYS WITH NO EVENT TO ANNOUNCE IT. `PreCompact` wipes this because a compaction
    clips cards: the record says loaded while the card is gone. A LONG SESSION has the identical
    decay by a different road -- a card read hundreds of thousands of tokens ago is not
    meaningfully in front of the agent, and nothing fires to say so. Without an age, this
    answers "did a load happen this session" when the question is "is the card still there",
    and those two agree only in a short session.

    Measured in turns, not wall clock: an idle session does not decay and a busy one does.
    `card_ttl_turns: 0` disables ageing and restores the original once-per-session behaviour.
    """
    turn, loaded = _read(cfg, session)
    raw_ttl = cfg.get("card_ttl_turns")
    if raw_ttl is None or (isinstance(raw_ttl, str) and not raw_ttl.strip()):
        # absent or BLANK rides the default -- a blank is the likeliest hand-edit, since
        # every other optional string in the example ships empty, and it must not quietly
        # disable ageing. Only an explicit 0 does that.
        ttl = 15
    else:
        try:
            ttl = int(raw_ttl)
        except (TypeError, ValueError):
            ttl = 15          # a malformed value falls back rather than disabling the gate
    if ttl <= 0:
        return set(loaded)
    return {n for n, t in loaded.items() if turn - t < ttl}


def remember(cfg, session, name) -> None:
    turn, loaded = _read(cfg, session)
    loaded[name] = turn
    _write(cfg, session, turn, loaded)


def bump_turn(cfg, session) -> None:
    """One user message, one turn. The UserPromptSubmit hook is already wired for the `ask`
    watchpoint, so counting context distance costs nothing that was not already being paid."""
    turn, loaded = _read(cfg, session)
    _write(cfg, session, turn + 1, loaded)


def forget(cfg, session="") -> None:
    """Wipe. Called at PreCompact, and this is the part that makes the gate honest.

    A compaction does NOT delete a card -- it re-attaches the most recent invocation of each,
    clipped to the first 5,000 tokens inside a combined 25,000-token budget, dropping the rest
    with nothing naming which. So after a compact the agent holds a partial card that READS as
    complete, which is worse than holding none. A surviving 'loaded' record would wave that
    straight through.
    """
    try:
        if session:
            ledger_path(cfg, session).unlink(missing_ok=True)
        else:
            # No session id in the hook input: wipe every session's file. Failing toward a
            # re-load is the gate's safe direction; failing toward a stale wave-through is not.
            # create=False: a wipe of EVERY session must never build the thing it is clearing. On a machine
            # that has recorded nothing there is nothing to remove, and the glob of a
            # missing directory is empty rather than an error.
            for f in ledger_path(cfg, create=False).parent.glob("ledger*.json"):
                f.unlink(missing_ok=True)
    except Exception:
        pass


def reader_command(cfg, name):
    guard, run = _launcher()
    script = str(HERE / "card_gate.py")
    args = [guard]
    if " run --no-project" in run:
        args += ["run", "--no-project", "--no-config", "--no-cache"]
    args += [script, "read", name]
    if os.name == "nt":
        return "& " + " ".join("'" + a.replace("'", "''") + "'" for a in args)
    return shlex.join(args)


def _reader_words(command, windows=None):
    """Decode one literal argv, never substitutions, pipelines or additional jobs."""
    windows = os.name == "nt" if windows is None else windows
    text = command.strip()
    if windows:
        text = re.sub(r"\s*;\s*exit\s+\$LASTEXITCODE\s*$", "", text, flags=re.I)
        if text.startswith("&"):
            text = text[1:].lstrip(" \t")
    words, i = [], 0
    while i < len(text):
        if text[i] in " \t":
            i += 1
            continue
        value, pieces = [], 0
        while i < len(text) and text[i] not in " \t":
            char = text[i]
            if windows and pieces:
                return None
            pieces += 1
            if char in "'\"":
                quote = char
                i += 1
                body = []
                while i < len(text):
                    if text[i] == quote:
                        if windows and quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                            body.append("'")
                            i += 2
                            continue
                        i += 1
                        break
                    body.append(text[i])
                    i += 1
                else:
                    return None
                body = "".join(body)
                if quote == '"' and (any(c in body for c in "$`") or (not windows and any(c in body for c in "\\!"))):
                    return None
                value.append(body)
            else:
                start = i
                while i < len(text) and text[i] not in " \t'\"":
                    char = text[i]
                    if char in ";&|<>$`()\r\n#*?[]{}~" or (not windows and char == "!"):
                        return None
                    if char == "\\" and not windows:
                        if i + 1 >= len(text) or text[i + 1] in "\r\n":
                            return None
                        value.append(text[start:i] + text[i + 1])
                        i += 2
                        start = i
                        continue
                    i += 1
                value.append(text[start:i])
        words.append("".join(value))
    return words or None


def reader_name(cfg, command):
    # Equivalent literal quoting is safe. Other shell work must pass the ordinary matcher.
    words = _reader_words(command)
    for name in declarations(cfg):
        expected = reader_command(cfg, name)
        if command.strip() == expected or (words is not None and words == _reader_words(expected)):
            return name
    return None


def instruction_text(cfg, name):
    if name not in declarations(cfg):
        raise ValueError("unknown skill: " + name)
    root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
    return (root / name / "SKILL.md").read_text(encoding="utf-8-sig")


def cmd_read(cfg, args):
    if len(args) != 1:
        print("usage: card_gate.py read <skill>", file=sys.stderr)
        return 2
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    try:
        sys.stdout.write(instruction_text(cfg, args[0]))
    except (OSError, UnicodeError, ValueError) as exc:
        print("Cannot read the complete skill instructions: " + str(exc), file=sys.stderr)
        return 1
    return 0


# ---------------------------------------------------------------- hook entries

def _hook_in():
    try:
        # THE PAYLOAD IS READ AS BYTES AND DECODED UTF-8, never left to the platform.
        # Text-mode stdin decodes with the LOCALE codec, so on Windows a UTF-8 payload
        # arrives mangled and a leading BOM arrives as three stray characters rather than
        # one -- the parser then rejects it, and because every hook here fails open, the
        # hook silently does nothing, reports healthy, and leaves no trace of why.
        # `utf-8-sig` consumes a BOM when present and is plain UTF-8 when it is not.
        if sys.stdin.isatty():
            raw = ""
        else:
            _buf = getattr(sys.stdin, "buffer", None)
            raw = (_buf.read().decode("utf-8-sig", errors="replace") if _buf is not None
                   else sys.stdin.read())
        raw = raw.lstrip("\ufeff\ufffe \t\r\n")
        return json.loads(raw) if raw.strip() else {}
    except Exception:
        return {}


def _ledger_writable(cfg, session, create=True) -> bool:
    """Can a card load actually be RECORDED? If not, the gate must stand down.

    Blocking depends on a ledger that can be written: with an unwritable ledger nothing is
    ever recorded, so every card reads unloaded and the block repeats forever -- the agent
    is told to load the card, does exactly that, and is refused again, with no diagnostic
    anywhere. A gate that cannot be satisfied is worse than an absent one, so this is the
    fail-open law applied to the one condition the law could not see.

    It probes THE FILE a load would write, never just the directory: a writable directory
    holding an unwritable ledger (a root-owned file from a sudo'd run, a quota) records
    nothing all the same. Append-mode, so the probe never truncates a live ledger and never
    races a concurrent session.

    `create=False` asks the question WITHOUT building the state directory, which is what a
    diagnostic needs: where the gate has never recorded anything the honest answer is "the
    directory is not there yet", never a freshly-made directory and a confident yes."""
    try:
        path = ledger_path(cfg, session, create=create)
    except OSError:
        return False
    if not create and not path.parent.is_dir():
        return False
    try:
        with open(path, "a", encoding="utf-8"):
            pass
        return True
    except Exception:
        return False


def cmd_pretool(cfg) -> int:
    """Block a tool call that starts a skill's job when that skill's card was never loaded.

    FAILS OPEN on anything unexpected. This sits in front of every tool call on the machine,
    so a bug here is far more expensive than a miss."""
    try:
        d = _hook_in()
        if off(cfg) or not in_scope(cfg, d.get("cwd")):
            return 0
        tool = d.get("tool_name") or ""
        inp = d.get("tool_input") or {}
        session = d.get("session_id") or ""
        if tool in ("Bash", "PowerShell") and reader_name(cfg, inp.get("command", "")):
            return 0
        if not _ledger_writable(cfg, session):
            return 0          # nothing can be recorded, so nothing may be demanded
        if tool in ("Skill",) or tool in _lst(cfg, "never_gate_tools"):
            return 0
        # The tool NAME is asked for every tool -- a declared `tool:Bash`
        # must not be the one glob that never fires. Command tools also get the command asked
        # against cmd: and path: signatures.
        hits = owners(cfg, "tool", tool)
        if tool in ("Bash", "PowerShell"):
            cmdtext = inp.get("command", "")
            hits += owners(cfg, "cmd", cmdtext) + owners(cfg, "path", cmdtext)
        missing = [h for h in dict.fromkeys(hits) if h not in ledger(cfg, session)]
        if not missing:
            return 0
        # NEVER-READ and READ-THEN-STALE are different facts and want different reactions:
        # one means go and read something new, the other means you have drifted and must
        # refresh. Reporting both as "never loaded" sends a reader hunting for a bug in the
        # recorder while the ledger plainly holds the load -- which cost a real session an
        # hour. The raw ledger is what tells them apart; the fresh set cannot.
        turn, seen = _read(cfg, session)
        stale = [m for m in missing if m in seen]
        never = [m for m in missing if m not in seen]
        # Windows pipes encode with the console codepage, not UTF-8; a non-ASCII skill
        # name would raise, fail open, and turn the block into a silent wave-through.
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        def _ago(n):
            return turn - seen.get(n, turn)

        if stale and not never:
            one = len(stale) == 1
            verdict = ("{} loaded {}, and {} gone STALE. Cards age out on purpose: one read "
                       "that long ago is no longer in front of you, and nothing fires to say "
                       "so. This is the gate working, not a fault -- read it again"
                       .format("its card was" if one else "their cards were",
                               "{} turns ago".format(_ago(stale[0])) if one
                               else ", ".join("{} {} turns ago".format(n, _ago(n)) for n in stale),
                               "has" if one else "have"))
        elif never and not stale:
            verdict = ("its card was" if len(never) == 1 else "their cards were") + \
                      " never loaded this session"
        else:
            verdict = ("never loaded: {}; loaded but gone STALE: {}"
                       .format(", ".join(never),
                               ", ".join("{} ({} turns ago)".format(n, _ago(n)) for n in stale)))
        message = (
            "BLOCKED by the card gate: this is {}'s job and {}.\n\nNOTHING IN THAT COMMAND "
            "RAN. The block happens before the tool does, so no part of it executed -- not "
            "an earlier piece of a chained line, not the half the gate did not object to. "
            "Whatever you expected it to change is unchanged.\n\nCall the Skill tool first "
            "-- {} -- read the card{}, then run the command again. Knowing the command is "
            "not knowing the procedure.\n"
            .format(" + ".join(missing), verdict,
                    " and ".join("Skill({})".format(m) for m in missing),
                    "" if len(missing) == 1 else "s"))
        if harness(cfg) == "codex":
            message = message.split("Call the Skill tool first")[0]
            root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
            capacity = max((root / name / "SKILL.md").stat().st_size for name in missing) + 1024
            message += "Read the COMPLETE instructions, allowing at least {} output tokens:\n".format(capacity)
            message += "\n".join(reader_command(cfg, name) for name in missing) + "\nThen retry the job.\n"
        sys.stderr.write(message)
        return 2
    except Exception:
        return 0


def cmd_posttool(cfg) -> int:
    """Record a card load. PostToolUse on the Skill tool."""
    try:
        d = _hook_in()
        if harness(cfg) == "codex":
            if not in_scope(cfg, d.get("cwd")) or d.get("tool_name") != "Bash":
                return 0
            name = reader_name(cfg, (d.get("tool_input") or {}).get("command", ""))
            if not name:
                return 0
            response = d.get("tool_response")
            if isinstance(response, dict):
                if response.get("exit_code") not in (None, 0):
                    return 0
                response = response.get("output", "")
            card = instruction_text(cfg, name)
            if isinstance(response, str) and "Warning: truncated output" not in response and card in response.replace("\r\n", "\n"):
                remember(cfg, d.get("session_id") or "", name)
            return 0
        if (d.get("tool_name") or "") != "Skill" or not in_scope(cfg, d.get("cwd")):
            return 0
        name = (d.get("tool_input") or {}).get("skill") or ""
        if name:
            remember(cfg, d.get("session_id") or "", name)
    except Exception:
        pass
    return 0


def cmd_precompact(cfg) -> int:
    try:
        d = _hook_in()
        forget(cfg, d.get("session_id") or "")
    except Exception:
        pass          # the fail-open law holds here in its own right, not by inheritance
    return 0


def cmd_prompt(cfg) -> int:
    """UserPromptSubmit: the only watchpoint that can see a job whose trigger is the REQUEST.

    It nudges rather than blocks, because a human's message is not a tool call to refuse, and
    it emits NOTHING unless something matches -- so the overwhelming majority of turns cost
    zero tokens. That is the whole reason it is affordable at every turn."""
    try:
        d = _hook_in()
        if not in_scope(cfg, d.get("cwd")):
            return 0
        session = d.get("session_id") or ""
        bump_turn(cfg, session)          # context distance is measured even while the gate is off
        if off(cfg):
            return 0                     # ...but an off gate injects nothing
        text = d.get("prompt") or ""
        hits = [h for h in owners(cfg, "ask", text) if h not in ledger(cfg, session)]
        if not hits:
            return 0
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        message = (
            "[card gate] This request is {} job. Load the card before you produce anything: {}\n"
            .format("these skills'" if len(hits) > 1 else "this skill's",
                    ", ".join("Skill({})".format(h) for h in hits[:4])
                    + ("" if len(hits) <= 4 else " (+{} more)".format(len(hits) - 4))))
        if harness(cfg) == "codex":
            message = "[card gate] Read the complete instructions before this job:\n" + "\n".join(reader_command(cfg, n) for n in hits[:4])
        sys.stdout.write(native_context(cfg, "UserPromptSubmit", message))
    except Exception:
        pass
    return 0


# ---------------------------------------------------------------- wiring

def _claude_shape_ok(s) -> bool:
    """Validated to the depth the code actually iterates: a guard that stops one level
    short trades the friendly sentence for a traceback on the very next line."""
    if not isinstance(s, dict):
        return False
    if "hooks" not in s:
        return True
    # Keyed on PRESENCE, not None-ness -- an explicit `"hooks": null` is present, wrong,
    # and must be told apart from the key simply not being there yet.
    h = s["hooks"]
    if not isinstance(h, dict):
        return False
    for v in h.values():
        if not isinstance(v, list) or any(not isinstance(e, dict) for e in v):
            return False
        for e in v:
            if "hooks" in e:
                inner = e["hooks"]
                if not isinstance(inner, list) or any(not isinstance(hk, dict)
                                                      for hk in inner):
                    return False
    return True


def _settings_write(p, s, tag):
    """The harness settings write, hardened four ways: onto the REAL file behind any
    symlink (a dotfiles user's settings.json is routinely a link, and os.replace onto the
    link severs it); atomic via a pid-unique sibling; the file's own mode preserved (that
    file can carry env secrets at 0600); non-ASCII kept as typed so a git-tracked file
    does not churn every accented line."""
    dst = os.path.realpath(str(p))
    tmp = "{}.tmp-{}-{}".format(dst, tag, os.getpid())
    try:
        # Born private: the file being replaced can hold secrets, and a copy that only gets its
        # mode afterwards is readable by anybody for that moment.
        os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        Path(tmp).write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if os.path.exists(dst):
            try:
                os.chmod(tmp, os.stat(dst).st_mode & 0o7777)
            except OSError:
                pass
        os.replace(tmp, dst)
    except OSError:
        # Whatever stopped the write, no copy of the settings is left lying beside them.
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_claude(cfg):
    """The harness settings file, and an empty one when it does not exist yet.

    A MISSING FILE IS A FRESH MACHINE, NOT AN ERROR. Someone who installed the agent
    today has no settings file until something writes one, and reading it as a hard
    requirement met them with a stack trace on the first command they ran."""
    p = Path(os.path.expanduser(hooks_path(cfg)))
    if not p.is_file():
        return p, {}
    try:
        s = json.loads(p.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as e:
        sys.exit("your harness settings file {} could not be read ({}).\n"
                 "Fix it, then run this again.".format(p, e))
    if not _claude_shape_ok(s):
        sys.exit("your harness settings file {} is not shaped right (the top level, `hooks`, "
                 "each event's list, and every entry in it must be shaped the way the "
                 "harness writes them).\nFix it, then run this again.".format(p))
    return p, s


def _account(cfg, path, verb):
    rec = os.path.expanduser(cfg.get("audit_recorder") or "")
    if not rec or not os.path.isfile(rec):
        return
    try:
        subprocess.run([sys.executable, rec, "record", "--path", str(path),
                        "--tool", "jaredrhod_card_gate", "--verb", verb],
                       capture_output=True, timeout=20)
    except Exception:
        pass


def _set_end(pattern: str, start: int) -> int:
    """Where the set opened at `start` closes, read the way fnmatch reads one: a `!` and then
    a `]` straight after the opening bracket belong to the set. -1 when it never closes."""
    j = start + 1
    if j < len(pattern) and pattern[j] == "!":
        j += 1
    if j < len(pattern) and pattern[j] == "]":
        j += 1
    return pattern.find("]", j)


def _js_glob(pattern: str) -> str:
    """A tool-name glob as a pattern the harness can read."""
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        elif ch == "[" and _set_end(pattern, i) != -1:
            # A set becomes "any one character". The matcher only decides whether this hook is
            # CALLED; the live check then judges the name with fnmatch itself. Wider is safe,
            # and a set copied through as written can be a pattern the harness cannot compile.
            out.append(".")
            i = _set_end(pattern, i)
        elif ch in ".^$+{}[]|()\\/":
            out.append("\\" + ch)
        else:
            out.append(ch)
        i += 1
    return "^" + "".join(out) + "$"


def tool_matcher(cfg) -> str:
    """DERIVED from what skills actually declare, never hand-written.

    A hand-written matcher is wrong in both directions at once: too narrow and a declared
    `tool:` signature silently never fires, too broad and every tool call on the machine pays
    a subprocess to learn nothing. Computing it means the wiring cannot disagree with the
    declarations."""
    # anchored, so `Bash` cannot also fire on `BashOutput` -- an unanchored alternation
    # costs a wasted subprocess on every near-named tool
    pats = {"^Bash$", "^PowerShell$"}    # cmd: and path: signatures live in both command tools
    for sigs in declarations(cfg).values():
        for k, v in sigs:
            if k == "tool":
                # Never narrower than fnmatch's own answer (`*`, `?`, and a set read as any one
                # character), so a declared trigger always reaches the live check -- and written
                # in the HARNESS'S pattern dialect.
                # fnmatch's own translation ends in Python's end-of-text marker, which the
                # harness reads as a plain letter, so a matcher built from it never fires.
                pats.add(_js_glob(v))
    return "|".join(sorted(pats))


def wiring(cfg):
    if harness(cfg) == "codex":
        return (("PreToolUse", tool_matcher(cfg), "pretool"),
                ("PostToolUse", "^Bash$", "posttool"),
                ("PreCompact", None, "precompact"),
                ("SessionStart", "^(startup|clear|compact)$", "precompact"),
                ("UserPromptSubmit", None, "prompt"))
    return (("PreToolUse", tool_matcher(cfg), "pretool"),
            ("PostToolUse", "^Skill$", "posttool"),
            ("PreCompact", None, "precompact"),
            ("UserPromptSubmit", None, "prompt"))




def _uv_managed(exe: str) -> bool:
    """Is this interpreter one uv downloaded and MANAGES, rather than a real installation?

    uv keeps its interpreters under its own data directory, in a folder named for the exact
    build (`cpython-3.12-windows-x86_64-none`). That path is uv's to move: a `uv python
    upgrade` replaces the build and the old directory goes away."""
    try:
        parts = [p.lower() for p in Path(exe).resolve().parts]
    except OSError:
        return False
    configured = os.environ.get("UV_PYTHON_INSTALL_DIR")
    if configured:
        try:
            Path(exe).resolve().relative_to(Path(configured).expanduser().resolve())
            return True
        except ValueError:
            pass
    return "uv" in parts and any(p.startswith("cpython-") or p == "python" for p in parts)


def _launcher() -> tuple:
    """(the file whose existence guards the hook, the command that runs a script with it).

    Two values rather than one because the run half is not always a single path:
    `uv run --no-project` is several words and an existence test cannot be handed those."""
    exe = sys.executable
    # On Windows the interpreter itself is pinned, uv-managed or not: a hook there must never go
    # through `uv run`, whose own exit status the harness would read as the hook's.
    if _uv_managed(exe) and os.name != "nt":
        uv = shutil.which("uv")
        if uv:
            # PATHEXT hands back the extension in ITS case, so this arrives as `uv.EXE` on
            # Windows. Harmless to run, but this string is written into harness settings a
            # human reads and diffs, where it looks like a mistake.
            low = Path(uv).with_suffix(Path(uv).suffix.lower())
            if Path(uv).suffix and low.exists():
                uv = str(low)
            # --no-project, or the command means different things in different folders: uv
            # would look for a pyproject.toml where the caller happens to be standing and
            # try to sync that unrelated project. A hook runs from wherever the session is.
            #
            # AND NO `--python <version>`. Pinning the running version looks more
            # deterministic and is worse: a `uv python upgrade` retires that build, and uv
            # answers a demand for a missing version by DOWNLOADING it -- over the network,
            # inside a session-start hook, as an unexplained pause at every boot. Letting uv
            # resolve means it uses whatever it has.
            #
            # AND --no-config, so a version file or a settings file in whatever folder the
            # session is standing in cannot send uv after a Python it does not have.
            return uv, '"{}" run --no-project --no-config --no-cache'.format(uv)
    return exe, '"{}"'.format(exe)


def _cmd_runnable(command: str):
    """None when the wired hook command can actually run here, else what is wrong.

    Checks the two halves a registered-but-dead hook fails on: the interpreter has to
    resolve (a bare name on PATH, or an absolute file that exists) and the script it is
    handed has to be on disk."""
    if command.startswith("if (!(Test-Path -LiteralPath "):
        paths = re.findall(r"Test-Path -LiteralPath '((?:[^']|'')*)'", command)
        return None if len(paths) == 2 and all(Path(p.replace("''", "'")).is_file() for p in paths) else "native hook interpreter or script is missing"
    resolver = re.search(r'"\$\("([^"]+)" python find --no-project --no-config 2>/dev/null \|\| echo true\)" "([^"]+)"', command)
    if resolver:
        # The form written when the interpreter is uv's: uv is asked where a Python is, and
        # the hook stands down when it has no answer. Healthy means it has one now.
        finder, script = resolver.groups()
        if not Path(finder).is_file():
            return "the interpreter finder does not exist: {}".format(finder)
        if not Path(script).is_file():
            return "script does not exist: {}".format(script)
        try:
            found = subprocess.run([finder, "python", "find", "--no-project", "--no-config"], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            return "the interpreter finder could not run ({})".format(e)
        where = [l.strip() for l in (found.stdout or "").splitlines() if l.strip()]
        if found.returncode != 0 or not where or not Path(where[-1]).is_file():
            return "uv finds no Python here, so this hook is standing down"
        return None
    line = [l for l in command.splitlines() if l.strip() and not l.strip().startswith("#")]
    if not line:
        return "no command line"
    # The wired command opens with existence guards; strip them (and the trailing marker
    # comment, whose text is not shell) so the interpreter and script are what get judged.
    head = re.sub(r'^\s*(?:\[\s+!\s+-[fx]\s+"[^"]*"\s+\]\s+\|\|\s+|if\s+exist\s+"[^"]*"\s+)+',
                  "", line[0])
    # The marker is ONE trailing token, so strip only that -- an unanchored ` # ` also
    # fires inside a quoted script path (a folder named with space-hash-space), which
    # leaves the quote unbalanced and condemns a hook that runs perfectly well.
    head = re.sub(r"\s#\s\S+\s*$", "", head)
    try:
        parts = shlex.split(head, posix=(os.name != "nt"))
    except ValueError as e:
        return "the command does not parse ({})".format(e)
    if not parts:
        return "empty command"
    interp = parts[0].strip('"')
    if (os.sep in interp or (os.altsep and os.altsep in interp)):
        if not Path(interp).is_file():
            return "interpreter does not exist: {}".format(interp)
        # The wired guard stands down on `-x`, so a present-but-unexecutable interpreter
        # is a silent no-op; report the condition the guard actually acts on.
        if os.name != "nt" and not os.access(interp, os.X_OK):
            return "interpreter is not executable: {}".format(interp)
    elif not shutil.which(interp):
        return "interpreter not on PATH: {}".format(interp)
    script = next((a.strip('"') for a in parts[1:] if a.strip('"').endswith(".py")), None)
    if script and not Path(script).is_file():
        return "script does not exist: {}".format(script)
    return None



def _is_ours(command, marker) -> bool:
    """Is this hook entry OURS? Matched as the trailing marker comment -- the command's
    last two tokens are `#` and the marker -- never a substring. A bare substring test
    means a marker that reads like ordinary English silently claims somebody else's hook
    whose command merely mentions the same words, and install then deletes it as a stale
    copy of itself. Tokens rather than a tail-match, because a `##`-prefixed lookalike is
    not ours, and a stray space in the setting must not blind install to its own entries.
    The marker is NORMALISED to a single token (whitespace becomes `-`) on both the writing
    and the matching side, because a multi-word marker would otherwise never equal its own
    trailing tokens -- every install would stack another copy and uninstall would find
    nothing."""
    marker = "-".join(str(marker or "").split())
    if not marker:
        return False
    for line in str(command).splitlines():
        if line.strip().split()[-2:] == ["#", marker]:
            return True
    return False


def _entry(cfg, matcher, verb):
    # THE MARKER RIDES THE END OF THE COMMAND, never a line of its own. A leading
    # `#` line is a comment only to a Unix shell; a Windows shell reads it as a
    # command and the hook dies before it starts. Trailing, it is a comment in the
    # Unix form and in the Windows form, the two that install writes.
    #
    # THE EXISTENCE GUARDS FAIL OPEN when this folder -- or the pinned interpreter -- is
    # gone. Without them, either absence leaves four wired commands that fail on every
    # tool call and prompt, and exit 2 from PreToolUse or UserPromptSubmit BLOCKS, with
    # the killswitch itself out of reach because it is read by the script that is gone.
    # Guarded, either absence exits 0 and the gate stands down until `uninstall` or a
    # fresh `install` cleans up.
    script = HERE / "card_gate.py"
    # THE GUARD AND THE RUN COMMAND ARE TWO THINGS, and QUOTING THE GUARD IS LOAD-BEARING.
    # `_cmd_runnable` strips the leading guards with a regex that expects a QUOTED path and
    # reads what is left as the interpreter; unquote this and a healthy hook reports broken.
    guard, run = _launcher()
    marker = "-".join((cfg.get("hook_marker") or "card-gate").split()) or "card-gate"
    if os.name == "nt":
        cmd = codex_windows_command(guard, run, script, verb, marker)
    else:
        cmd = '[ ! -x "{g}" ] || [ ! -f "{s}" ] || {r} "{s}" {v} # {m}'.format(
            g=guard, r=_posix_run(guard, run), s=script, v=verb, m=marker)
    handler = native_handler(cfg, cmd)
    if verb == "precompact":
        handler.pop("additionalContextLimit", None)
    e = {"hooks": [handler]}
    if matcher:
        e["matcher"] = matcher
    return e


def cmd_install(cfg) -> int:
    # A FRESH COPY HAS ONLY THE EXAMPLE. The code runs off it happily, but customising
    # (house_fires_on, scope, the killswitch path) needs a live file to edit -- so install
    # creates it, and the README's promise that install does so stays true here.
    live = Path(os.environ.get("SKILL_LIVE_DIR") or HERE) / "jaredrhod_card_gate_settings.json"
    if not live.is_file():
        ex = live.with_name("jaredrhod_card_gate_settings.example.json")
        if ex.is_file():
            try:
                shutil.copy2(ex, live)
                print("created live settings from the example: {}".format(live))
            except OSError as e:
                print("NOTE: could not create the live settings file ({}); the example's "
                      "defaults stay in force.".format(e))
    if cmd_test(cfg) != 0:
        print("\nREFUSED: the suite does not pass, so this gate does not go in front of your "
              "tool calls. Fix it, then install.")
        return 1
    p, s = _load_claude(cfg)
    hooks = s.setdefault("hooks", {})
    marker = "-".join((cfg.get("hook_marker") or "card-gate").split()) or "card-gate"
    p.parent.mkdir(parents=True, exist_ok=True)
    backed_up = p.is_file()          # nothing to back up on a fresh machine
    if backed_up:
        shutil.copy2(p, str(p) + ".bak-card-gate")
    for event, matcher, verb in wiring(cfg):
        # Our HOOKS are replaced, not whole entries: an entry where our hook sits beside
        # somebody else's keeps theirs.
        kept = []
        for e in hooks.get(event, []):
            _all = e.get("hooks", [])
            hks = [h for h in _all if not _is_ours(h.get("command", ""), marker)]
            # An entry emptied by removing OUR hooks goes; a foreign entry that was
            # already empty is the user's to keep -- "none of your hooks are touched"
            # has to cover the hookless ones too.
            if hks or not _all:
                e2 = dict(e)
                if "hooks" in e or hks:
                    # never ADD a hooks key to a foreign entry that had none
                    e2["hooks"] = hks
                kept.append(e2)
        kept.append(_entry(cfg, matcher, verb))
        hooks[event] = kept
    _settings_write(p, s, "card-gate")
    _account(cfg, p, "install")
    if os.environ.get("SKILL_LIVE_DIR"):
        print("NOTE: SKILL_LIVE_DIR is set for this install; the WIRED hooks read their "
              "settings beside the script ({}) unless the variable is exported for every "
              "session too.".format(HERE))
    print("installed: {} hook events wired{}".format(
        len(wiring(cfg)), " (backup at {}.bak-card-gate)".format(p) if backed_up
        else " (no earlier settings file to back up)"))
    print("the wired commands carry this folder's path; if you move the folder, run "
          "`install` again from its new home")
    print("killswitch: {} \"{}\"".format("New-Item" if os.name == "nt" else "touch", ks_path(cfg)))
    return 0


def cmd_uninstall(cfg) -> int:
    p, s = _load_claude(cfg)
    marker = "-".join((cfg.get("hook_marker") or "card-gate").split()) or "card-gate"
    n = 0
    for event, _, _ in wiring(cfg):
        entries = s.get("hooks", {}).get(event, [])
        kept = []
        for e in entries:
            _all = e.get("hooks", [])
            hks = [h for h in _all if not _is_ours(h.get("command", ""), marker)]
            n += len(_all) - len(hks)
            if hks or not _all:
                e2 = dict(e)
                if "hooks" in e or hks:
                    # never ADD a hooks key to a foreign entry that had none
                    e2["hooks"] = hks
                kept.append(e2)
        if entries:
            if kept:
                s["hooks"][event] = kept
            else:
                # A key emptied entirely was OURS to create at install; leaving `[]`
                # behind is residue in a file the card promises to strip cleanly.
                s["hooks"].pop(event, None)
    if not n:
        print("not installed; nothing changed")
        return 0
    if p.is_file():
        shutil.copy2(p, str(p) + ".bak-card-gate-uninstall")
    if "hooks" in s and not s["hooks"]:
        # a hooks map emptied entirely was ours to create at install; `{}` is residue
        s.pop("hooks")
    _settings_write(p, s, "card-gate")
    _account(cfg, p, "uninstall")
    print("uninstalled: {} hook(s) removed. NOTHING now stops a skill's code running "
          "without its card.".format(n))
    return 0


# ---------------------------------------------------------------- the suite

def _matcher_cases(cfg) -> list:
    """The matcher cases run against SYNTHETIC skills in a temp root -- the same technique as
    the house-signature cases below -- so the suite proves the gate on ANY machine. Cases
    pinned to one install's real skills fail on every machine that lacks them, and because
    `install` gates on this suite, pinned cases make the gate uninstallable everywhere except
    the machine they were written on. The root sits under HOME on purpose: signatures are
    stored absolute and real commands are typed with ~, and that spelling gap is only
    exercisable when the fixture folder can be named both ways."""
    import tempfile
    root = Path(tempfile.mkdtemp(prefix=".card-gate-suite-", dir=str(Path.home())))
    try:
        def skill(name, fires=(), files=(), pkg=None):
            d = root / name
            d.mkdir()
            fm = "---\nname: {}\ndescription: x\n".format(name)
            if fires:
                # The single-quoted inline form, because it is the form a REAL card can
                # carry: in YAML single quotes a backslash stays literal, where a
                # double-quoted "\s" is not legal YAML and can cost the whole frontmatter.
                fm += "fires_on: [{}]\n".format(
                    ", ".join("'{}'".format(f.replace("'", "''")) for f in fires))
            (d / "SKILL.md").write_text(fm + "---\n", encoding="utf-8")
            for fn in files:
                (d / fn).write_text("#!/bin/sh\n", encoding="utf-8")
            if pkg:
                (d / pkg).mkdir()
                (d / pkg / "__init__.py").write_text("", encoding="utf-8")

        skill("fixture_backup", files=("fixture_backup.sh", "run.cmd"))
        skill("fixture_queue", pkg="queuekit")
        skill("fixture_dream", pkg="dreamkit")
        skill("fixture_tube", pkg="tubekit")
        skill("fixture_ship", fires=(r"cmd:\bgit\s+(commit|push)\b",))
        skill("fixture_sched", fires=(r"cmd:\blaunchctl\b",))
        skill("fixture_pages", fires=("tool:mcp__example__*",))
        skill("fixture_ask", fires=(r"ask:\b(headline|title|hook)\b",))
        # A card whose BODY carries a fires_on-shaped line (prose, a worked example): only
        # the frontmatter declares, so this must produce no signature at all.
        skill("fixture_bodytrap")
        (root / "fixture_bodytrap" / "SKILL.md").write_text(
            "---\nname: fixture_bodytrap\ndescription: x\n---\n\nA worked example of a "
            "declaration, which must NOT be live:\n\nfires_on:\n  - \"cmd:\\\\bnevermatch\\\\b\"\n",
            encoding="utf-8")

        t = "~/" + root.name        # the ~ spelling; the stored signature is absolute
        b = t + "/fixture_backup"
        cases = [
            # (label, kind, text, skill that should be named or None)
            ("own code, card not loaded", "bash",
             "python3 " + b + "/fixture_backup.sh run", "fixture_backup"),
            ("a versioned Python interpreter still owns its skill job", "bash",
             "python3.12 " + b + "/fixture_backup.sh run", "fixture_backup"),
            ("a quoted versioned Python interpreter still owns its skill job", "bash",
             "'/opt/python/bin/python3.14' '" + b + "/fixture_backup.sh' run", "fixture_backup"),
            ("PowerShell call operator with quoted interpreter and skill", "bash",
             "& 'C:\\Program Files\\Python\\python.exe' '" + str(root / "fixture_backup" / "fixture_backup.sh").replace("'", "''") + "' run", "fixture_backup"),
            ("a launcher inside a command line handed to PowerShell is still seen", "bash",
             'powershell -Command "& \'' + str(root / "fixture_backup").replace("'", "''") + '/run.cmd\' doctor"', "fixture_backup"),
            ("a separator inside a quoted search pattern is not a command boundary", "bash",
             "grep -n '&&' \"" + str(root / "fixture_backup") + "/run.cmd\" | grep -v '^#'", None),
            ("...nor is one inside an echoed sentence that quotes a command", "bash",
             'echo "use: & \'' + str(root / "fixture_backup").replace("'", "''") + '/run.cmd\' doctor"', None),
            ("...nor the pipe inside a filter handed to another program", "bash",
             'cat "' + str(root / "fixture_backup") + '/SKILL.md" | jq -r \'.[] | "\\(.name).py"\'', None),
            ("...and a real boundary after a quoted search pattern still starts a command", "bash",
             "grep -c '&&' notes.txt ; \"" + str(root / "fixture_backup") + "/run.cmd\" doctor", "fixture_backup"),
            ("...while an inline program that merely names such a path stays free", "bash",
             'python3 -c "x = \'' + str(root / "fixture_backup").replace("'", "''") + '/run.cmd\'"', None),
            ("PowerShell call operator with double quoted interpreter and skill", "bash",
             '& "C:\\Program Files\\Python\\python.exe" "' + str(root / "fixture_backup" / "fixture_backup.sh") + '" run', "fixture_backup"),
            ("PowerShell quoted interpreter running another script still owns its arguments", "bash",
             "& 'C:\\Program Files\\Python\\python.exe' 'C:\\tools\\other.py' '" + str(root / "fixture_backup" / "fixture_backup.sh") + "'", None),
            ("READING a card is never blocked", "bash",
             "cat " + b + "/SKILL.md", None),
            ("grepping a skill folder is never blocked", "bash",
             "grep -rn foo " + b + "/", None),
            ("READING a skill's source code is never blocked", "bash",
             "grep -c index " + b + "/fixture_backup.sh", None),
            ("cd into the folder then run it relatively", "bash",
             "cd " + b + " && python3 fixture_backup.sh run", "fixture_backup"),
            ("cd into the folder and merely LOOK is still free", "bash",
             "cd " + b + " && grep -c foo fixture_backup.sh", None),
            ("cd somewhere unrelated then run a script", "bash",
             "cd /private/tmp && python3 probe.py", None),
            # --- the shapes a narrower rule misses. Every one is how a real command actually
            # --- gets typed. PROBE the matcher with real phrasings; reasoning misses these.
            ("pushd instead of cd", "bash",
             "pushd " + b + " && python3 fixture_backup.sh", "fixture_backup"),
            ("cd to the skills ROOT then run relatively", "bash",
             "cd " + t + " && python3 fixture_backup/fixture_backup.sh", "fixture_backup"),
            ("a shell variable assembles the path", "bash",
             "D=" + b + "; python3 $D/fixture_backup.sh", "fixture_backup"),
            ("uv run --directory with a module", "bash",
             "uv run --directory " + t + "/fixture_queue python -m queuekit.cli",
             "fixture_queue"),
            ("bare python -m module, no path at all", "bash",
             "python3 -m dreamkit.cli run", "fixture_dream"),
            ("bare -m through uv", "bash", "uv run python -m tubekit.cli", "fixture_tube"),
            ("find -exec", "bash",
             "find " + b + " -name '*.sh' -exec bash {} ;", "fixture_backup"),
            ("xargs", "bash",
             "ls " + b + "/*.sh | xargs bash", "fixture_backup"),
            ("nohup and a trailing &", "bash",
             "nohup python3 " + b + "/fixture_backup.sh &", "fixture_backup"),
            ("sed -n on the source is still free", "bash",
             "sed -n 1,20p " + b + "/fixture_backup.sh", None),
            ("ls the folder is still free", "bash", "ls -la " + b + "/", None),
            ("but uv run still fires", "bash",
             "uv run python " + b + "/fixture_backup.sh", "fixture_backup"),
            ("an unrelated command", "bash", "ls -la ~/Downloads", None),
            ("declared cmd signature: git push", "bash",
             "git push origin main", "fixture_ship"),
            ("declared cmd signature: launchctl", "bash",
             "launchctl load -w ~/Library/LaunchAgents/com.example.plist", "fixture_sched"),
            ("a git word inside a quoted string is not a git push", "bash",
             "echo \"remember to git push later\"", None),
            ("declared tool signature: an MCP tool glob", "tool",
             "mcp__example__create_page", "fixture_pages"),
            ("an ungated tool", "tool", "mcp__other__do_thing", None),
            ("declared ask signature: a headline request", "ask",
             "write me three title options for the new video", "fixture_ask"),
            ("an ask that owns nothing", "ask", "what time is it", None),
            # Assembled from parts: another install's absolute path must not fire, and
            # spelling one out literally would itself be a path finding.
            ("someone else's install by ABSOLUTE path", "bash",
             "python3 " + "/" + "Users/x" + "/.claude/skills/fixture_backup/fixture_backup.sh run",
             None),
            ("a mundane commit message does not hide the commit: still claimed", "bash",
             'git commit -m "tidy up"', "fixture_ship"),
            # HANDING FILES TO A READER IS READING, however they get handed over.
            ("reading through xargs is free", "bash",
             "ls " + b + "/*.sh | xargs cat", None),
            ("reading through xargs WITH FLAGS is free", "bash",
             "ls " + b + "/*.sh | xargs -n1 cat", None),
            ("handing files to sed is reading", "bash",
             "ls " + b + "/*.sh | xargs sed -n 1,20p", None),
            # PIPING A CARD INTO AN INTERPRETER'S OWN SCRIPT IS READING: the card is data
            # on stdin, the interpreter is busy running the script it was handed. A BARE
            # interpreter after the pipe runs the piped bytes, which IS the skill's code.
            ("piping a card into a formatter script is free", "bash",
             "cat " + b + "/SKILL.md | python3 /tmp/fmt.py", None),
            ("piping skill code into a BARE interpreter still fires", "bash",
             "cat " + b + "/fixture_backup.sh | bash", "fixture_backup"),
            ("a skill file handed as an ARGUMENT to an unrelated script is free", "bash",
             "python3 /tmp/other.py " + b + "/SKILL.md", None),
            ("popd ends the folder's claim like cd away does", "bash",
             "pushd " + b + " && cat SKILL.md && popd && python3 /tmp/x.py", None),
            # A `&&` INSIDE quotes is data: splitting on it severed the quote and both
            # halves stopped being blankable, so an echo of a command blocked.
            ("an echo whose quoted text contains && is still just an echo", "bash",
             'echo "cd ' + b + ' && python3 x.py"', None),
            ("grep whose PATTERN is the word cd does not enter anywhere", "bash",
             "grep -rn cd " + b + " && ./build.sh", None),
            ("a local script handed a skill file as an argument is running itself", "bash",
             "./deploy.sh --config " + b + "/conf.json", None),
            ("reading through find -exec is free", "bash",
             "find " + b + " -name '*.sh' -exec cat {} ;", None),
            ("...but handing them to an interpreter still fires", "bash",
             "ls " + b + "/*.sh | xargs bash", "fixture_backup"),
            # READING IS FREE EVEN BESIDE AN UNRELATED COMMAND. Matched across a whole
            # line, any interpreter word anywhere made reading a card a block -- the gate
            # punishing the only cure for the disease it exists to treat.
            ("reading a card beside an unrelated command is free", "bash",
             "bash -lc 'echo hi' && cat " + b + "/SKILL.md", None),
            ("grepping a source beside an unrelated command is free", "bash",
             'python3 /tmp/y.py; grep -n foo ' + b + "/fixture_backup.sh", None),
            ("listing the folder after running something else is free", "bash",
             "python3 /tmp/y.py && ls -la " + b + "/", None),
            ("an ECHO mentioning a path beside a real command is free", "bash",
             'echo "see ' + b + '/fixture_backup.sh for details" && python3 /tmp/x.py', None),
            # A QUOTED path is how a real command is typed wherever paths carry spaces,
            # which on Windows is everywhere. The invocation is still outside the quotes.
            ("a QUOTED path still fires", "bash",
             'python3 "' + b + '/fixture_backup.sh" run', "fixture_backup"),
            ("...but an echo of the same text does not", "bash",
             'echo "python3 ' + b + '/fixture_backup.sh run"', None),
            # Carried cd-context ENDS where the shell leaves the folder: without that, one
            # visit to a skill folder taxed every later command on the line.
            ("cd into the folder, AWAY again, then run something else", "bash",
             "cd " + b + " && cat SKILL.md; cd /private/tmp && python3 build.py", None),
            # Interpreter words in ARGUMENT position are data. Searching a skill's code for
            # `exec` or `python3` is reading, and reading is the one thing never blocked.
            ("grep for an interpreter word in the folder is reading", "bash",
             "grep -rn exec " + b + "/", None),
            ("grep for python3 in the folder is reading too", "bash",
             "grep -rn python3 " + b + "/", None),
            ("an env-var prefix does not hide an invocation", "bash",
             "PYTHONPATH=/tmp python3 " + b + "/fixture_backup.sh", "fixture_backup"),
            # A quoted MENTION piped into an interpreter is not running the folder: the
            # interpreter's own target is elsewhere, however the mention travels.
            ("a quoted mention piped into an interpreter is free", "bash",
             'echo "see ' + b + '/fixture_backup.sh" | python3 /tmp/filter.py', None),
            ("a fires_on in the card BODY is not a declaration", "bash",
             "run nevermatch now", None),
            ("direct execution by bare path fires, no interpreter word needed", "bash",
             b + "/fixture_backup.sh run", "fixture_backup"),
            # THE WINDOWS ENTRY POINT, end to end through the real matcher. A batch launcher
            # is invoked by NAME with no interpreter word, so a runnable-extension list
            # without `.cmd` leaves the derived default unable to see a skill's own entry
            # point on that OS -- the gate reads green and protects nothing there.
            ("a batch launcher run by path fires", "bash",
             b + "/run.cmd doctor", "fixture_backup"),
            ("...and after a cd, by bare name", "bash",
             "cd " + b + " && run.cmd doctor", "fixture_backup"),
            ("...but READING one is still free", "bash",
             "cat " + b + "/run.cmd", None),
            # A QUOTED launcher at command position, which is the ordinary spelling wherever
            # paths carry spaces -- and the one a sibling skill's own driver emits. The
            # bare-path arm cannot see it, because quoted spans are blanked before the
            # invocation test; without a command-position arm reading the raw text, the
            # commonest Windows shape runs a skill's code with the gate watching nothing.
            ("a QUOTED launcher at command position fires", "bash",
             '"' + b + '/run.cmd" doctor', "fixture_backup"),
            ("...through PowerShell's call operator too", "bash",
             '& "' + b + '/run.cmd" doctor', "fixture_backup"),
            ("...and through cmd's call", "bash",
             'call "' + b + '/run.cmd" doctor', "fixture_backup"),
            ("a quoted script handed to uv run fires", "bash",
             'uv run --no-project "' + b + '/fixture_backup.sh"', "fixture_backup"),
            ("...but an ECHO of a quoted launcher command does not", "bash",
             'echo "' + b + '/run.cmd doctor"', None),
            ("...nor an inline program that merely names the path", "bash",
             'python3 -c "x = \'' + b + '/run.cmd\'"', None),
            ("...nor a quoted FOLDER at command position (nothing runnable)", "bash",
             '"' + b + '" doctor', None),
            # THE WINDOWS SHELLS. `cmd /c "<folder>\run.cmd"` is how an agent runs a batch
            # launcher from a Bash tool on that OS, and it is the one spelling that runs in
            # PowerShell, bash AND cmd -- so it is what a sibling skill's installer's driver emits.
            ("cmd /c with a quoted launcher fires", "bash",
             'cmd /c "' + b + '/run.cmd" doctor', "fixture_backup"),
            ("...unquoted too", "bash", "cmd /c " + b + "/run.cmd doctor", "fixture_backup"),
            ("...and with a call in between", "bash",
             'cmd /c call "' + b + '/run.cmd" doctor', "fixture_backup"),
            ("powershell -File fires", "bash",
             'powershell -File "' + b + '/run.cmd"', "fixture_backup"),
            ("Start-Process fires", "bash",
             'Start-Process "' + b + '/run.cmd"', "fixture_backup"),
            # A HEREDOC BODY IS DATA BEING WRITTEN, and this project's whole activity is
            # writing documentation that shows people these commands. Segments split on raw
            # newlines, so without the heredoc blanking every line of a body reads as
            # command position and documenting the command becomes indistinguishable from
            # running it.
            ("a heredoc that DOCUMENTS the command is free", "bash",
             'cat > notes.md <<EOF\n"' + b + '/run.cmd" doctor\nEOF', None),
            ("...unquoted in a heredoc is free too", "bash",
             "cat > notes.md <<EOF\npython3 " + b + "/fixture_backup.sh\nEOF", None),
            ("...but a heredoc an INTERPRETER eats still fires", "bash",
             "bash <<EOF\npython3 " + b + "/fixture_backup.sh\nEOF", "fixture_backup"),
            ("...and a RUNNER in front of that interpreter does not hide it", "bash",
             "sudo bash <<EOF\npython3 " + b + "/fixture_backup.sh\nEOF", "fixture_backup"),
            ("EVERY heredoc body is data, not just the first", "bash",
             'cat > a.md <<EOF\nhello\nEOF\ncat > b.md <<EOF\n"' + b + '/run.cmd" doctor\nEOF',
             None),
            ("a quoted terminator is still a real heredoc", "bash",
             "cat > n.md <<'EOF'\n" + b + "/run.cmd doctor\nEOF", None),
            # THE EXPENSIVE DIRECTION. A `<<WORD` inside a quoted string is text; taken as an
            # opener it has no terminator, everything after it is blanked, and any real
            # invocation below goes INVISIBLE -- a one-line bypass of the whole gate.
            ("a heredoc opener INSIDE a quote hides nothing after it", "bash",
             'echo "see <<EOF"\npython3 ' + b + '/fixture_backup.sh', "fixture_backup"),
            ("an UNTERMINATED opener blanks nothing either", "bash",
             "cat > n.md <<EOF\npython3 " + b + "/fixture_backup.sh", "fixture_backup"),
            # An interpreter running its OWN extensionless tool is reading, and the tools
            # people actually run this way (prettier, black, eslint, ruff) carry no
            # extension -- so nothing marks them as the interpreter's target.
            ("an interpreter running an EXTENSIONLESS tool does not claim its argument",
             "bash", 'node /usr/local/bin/prettier "' + b + '/run.cmd"', None),
            # `.exe` IS PART OF THE NAME ON WINDOWS, and an interpreter named by its FULL
            # PATH is still an interpreter -- a virtualenv, a system32 path, whatever a
            # launcher writes. Matching only the bare word left every one of those running
            # a skill's code unwatched, on both platforms.
            ("cmd.exe fires the way cmd does", "bash",
             'cmd.exe /c "' + b + '/run.cmd" doctor', "fixture_backup"),
            ("powershell.exe too", "bash",
             'powershell.exe -File "' + b + '/run.cmd"', "fixture_backup"),
            ("an interpreter named by its FULL PATH still fires", "bash",
             "/usr/bin/python3 " + b + "/fixture_backup.sh", "fixture_backup"),
            ("...and a heredoc that bash.exe EXECUTES is not blanked", "bash",
             "bash.exe <<EOF\npython3 " + b + "/fixture_backup.sh\nEOF", "fixture_backup"),
            ("...but a program merely ENDING in an interpreter word does not", "bash",
             "/tmp/notbash " + b + "/run.cmd", None),
            ("...nor a non-interpreter named by full path", "bash",
             "/usr/bin/wc -l " + b + "/fixture_backup.sh", None),
            # The symmetry of the quote guard, one layer in: an opener sitting inside a body
            # an earlier opener already claimed is data, and treating it as real runs the
            # search past the outer terminator and blanks a live invocation on the way.
            ("an opener INSIDE a heredoc body hides nothing", "bash",
             "cat > d.md <<OUTER\nexample: cat f <<EOF\nOUTER\npython3 " + b
             + "/fixture_backup.sh\nEOF", "fixture_backup"),
            # `py` IS THE WINDOWS PYTHON LAUNCHER AND THE SHIPPED `run.cmd` RUNS IT. One of
            # the four branches every one of these skills starts through on Windows spelled
            # its interpreter a way this gate could not read.
            ("py -3 fires the way python3 does", "bash",
             'py -3 "' + b + '/fixture_backup.sh"', "fixture_backup"),
            ("...and py.exe too", "bash",
             'py.exe -3 "' + b + '/fixture_backup.sh"', "fixture_backup"),
            ("...but prose naming py claims nothing", "bash",
             "echo py -3 is the launcher", None),
            ("...and copy is not py", "bash", "copy /Y a.txt b.txt", None),
            # INSIDE the folder, a RELATIVE script is the skill's own. `./x.sh` after a cd
            # is the most ordinary way a shipped executable script is run, and the waiver
            # for an interpreter busy with its own tool was swallowing it.
            ("./run.cmd after a cd INTO the folder fires", "bash",
             'cd "' + b + '" && ./run.cmd doctor', "fixture_backup"),
            ("...its backslash spelling too", "bash",
             'cd "' + b + '" && .\\run.cmd doctor', "fixture_backup"),
            ("...but a ./ script somewhere else is still free", "bash",
             "cd /private/tmp && ./build.sh", None),
            ("...and cd AWAY first still frees it", "bash",
             'cd "' + b + '" && cd /private/tmp && ./build.sh', None),
            # The remaining native launchers. `.` is `source` by another name and runs in
            # the CURRENT shell, which is strictly more than a subshell does.
            ("cmd's start idiom fires, empty title and all", "bash",
             'start "" "' + b + '/run.cmd" doctor', "fixture_backup"),
            ("dot-sourcing fires", "bash", '. "' + b + '/run.cmd"', "fixture_backup"),
            ("...but `cd ..` is not dot-sourcing", "bash", "cd .. && ls", None),
            # `uv run` NEEDS COMMAND POSITION like every arm around it. Matched anywhere on
            # the line, a grep whose PATTERN is `uv` and whose FILE is `run.cmd` put the two
            # words adjacent and BLOCKED THE READ -- and auditing a launcher for `uv` is
            # exactly that command. A blocked read is the more expensive error here.
            ("grepping a launcher FOR `uv` is not `uv run`", "bash",
             "cd " + b + " && grep -n uv run.cmd", None),
            ("...nor is prose about it", "bash", "echo uv run is the command", None),
            ("...but a real uv run still fires", "bash",
             'uv run --no-project "' + b + '/fixture_backup.sh"', "fixture_backup"),
            ("...and so does uv.exe run", "bash",
             'uv.exe run "' + b + '/fixture_backup.sh"', "fixture_backup"),
            # The carried rescue has to reach the INTERPRETER arm too: `python3 ./x.py`
            # after a cd is the commonest way anyone runs a script in the folder they just
            # entered, and the `./` prefix defeated the skill-file recognition one call deeper.
            ("python3 ./x after a cd INTO the folder fires", "bash",
             "cd " + b + " && python3 ./fixture_backup.sh", "fixture_backup"),
            ("...and `. ./x` too", "bash",
             "cd " + b + " && . ./fixture_backup.sh", "fixture_backup"),
            ("...but an ABSOLUTE tool after that cd is still free", "bash",
             "cd " + b + " && python3 /tmp/lint.py fixture_backup.sh", None),
            # STANDING IN A SKILL'S FOLDER IS WHERE ANYONE WORKING ON IT STANDS, and these
            # two were blocked there for as long as the carried-cd rule has existed. An
            # inline program carries its source on the command line, so there is no script
            # to be the skill's; an absolute tool names somewhere else whatever extension
            # it does or does not have.
            ("an INLINE program after a cd is not the skill", "bash",
             'cd ' + b + ' && python3 -c "print(1)"', None),
            ("...nor node -e", "bash", 'cd ' + b + ' && node -e "1"', None),
            ("a read written across a continued line is still a read", "bash",
             "grep -n main \\\n  " + b + "/fixture_backup.sh", None),
            ("...quoted, and across two continuations", "bash",
             'wc -l \\\n  "' + b + '/fixture_backup.sh" \\\n  "' + b + '/run.cmd"', None),
            ("...while an interpreter and its script across a continued line still fire", "bash",
             "python3 \\\n  " + b + "/fixture_backup.sh run", "fixture_backup"),
            ("a note written through a heredoc may end in a code fence", "bash",
             "cat > notes.md <<'EOF'\n```bash\npython3 " + b + "/fixture_backup.sh run\n```\nEOF", None),
            ("...or in a backslash, and its terminator is still found", "bash",
             "cat > notes.md <<EOF\npython3 " + b + "/fixture_backup.sh run \\\nEOF", None),
            ("a skill's script piped into an inline program still fires", "bash",
             "python3 " + b + "/fixture_backup.sh status | python3 -c \"import sys; print(sys.stdin.read())\"", "fixture_backup"),
            ("...while a file piped into an inline program is being read", "bash",
             "cat \"" + b + "/SKILL.md\" | python3 -c \"import sys; print(sys.stdin.read())\"", None),
            ("...and so is one written without quotes", "bash",
             "cat " + b + "/SKILL.md | python3 -c \"import sys; print(sys.stdin.read())\"", None),
            ("an interpreter running a reader module is reading", "bash",
             "python3 -m json.tool " + b + "/SKILL.md", None),
            ("...piped onward too", "bash",
             "python3 -m tokenize " + b + "/fixture_backup.sh | head -5", None),
            ("...while a module that executes what it is handed still fires", "bash",
             "python3 -m pdb " + b + "/fixture_backup.sh", "fixture_backup"),
            ("files handed by find to a lister are being listed", "bash",
             "find " + b + " -name '*.sh' | xargs ls -la", None),
            ("...and through -exec as well", "bash",
             "find " + b + " -name '*.sh' -exec ls -la {} \\;", None),
            ("an EXTENSIONLESS tool after a cd is not the skill either", "bash",
             "cd " + b + " && node /usr/local/bin/prettier ./run.cmd", None),
            ("...but a cmd SWITCH is not a program path", "bash",
             'cmd /c "' + b + '/run.cmd" doctor', "fixture_backup"),
            # A GUARDED LINE WITH A QUOTED INTERPRETER AND A QUOTED SCRIPT, in two spellings.
            # Both halves are quoted, so the interpreter leads find nothing to stand on and
            # the runnable-extension arm never reaches the second quote.
            ("a guarded line with a quoted interpreter and script fires (cmd spelling)", "bash",
             'if exist "/opt/uv/uv.exe" if exist "' + b + '/fixture_backup.sh" '
             '"/opt/uv/uv.exe" run --no-project "' + b + '/fixture_backup.sh" emit # x',
             "fixture_backup"),
            ("...and the posix spelling", "bash",
             '[ ! -x "/opt/uv/uv.exe" ] || [ ! -f "' + b + '/fixture_backup.sh" ] || '
             '"/opt/uv/uv.exe" run --no-project "' + b + '/fixture_backup.sh" emit # x',
             "fixture_backup"),
            ("uv reached by a RELATIVE path fires", "bash",
             './bin/uv run "' + b + '/fixture_backup.sh"', "fixture_backup"),
            # A quoted interpreter vouches for the file after it ONLY until something else
            # becomes the target: a path-shaped token in between is the interpreter's own
            # tool, and vouching past it blocks a formatter from reading a skill file.
            ("...but a TOOL between the interpreter and the file takes the target", "bash",
             '"/usr/bin/node" "/opt/tools/prettier" "' + b + '/run.cmd"', None),
            ("...and so does an unquoted one", "bash",
             '"/usr/bin/node" /opt/tools/prettier "' + b + '/run.cmd"', None),
            ("...while a SUBCOMMAND and a flag do not", "bash",
             '"/opt/uv/uv.exe" run --no-project "' + b + '/fixture_backup.sh"',
             "fixture_backup"),
        ]
        c = dict(cfg)
        c["skills_root"] = str(root)
        out = []
        for label, kind, text, want in cases:
            if kind == "bash":
                got = owners(c, "cmd", text) + owners(c, "path", text)
            else:
                got = owners(c, {"tool": "tool", "ask": "ask"}[kind], text)
            got = list(dict.fromkeys(got))
            ok = (want in got) if want else (not got)
            out.append((label, ok, "" if ok else
                        "wanted {}, got {}".format(want or "no owner", got or "none")))
        # THE SAME GATE UNDER A PATH WITH A SPACE IN IT, AND UNDER ONE WITH AN APOSTROPHE, built
        # here so that every machine runs them. A test box whose own home is plainly named
        # never shows what a profile folder called `Jane Doe` or `O'Brien` does to these
        # paths, and `install` gates on this suite.
        sp = root / "Jane Doe" / "skills"
        (sp / "fixture_space").mkdir(parents=True)
        (sp / "fixture_space" / "SKILL.md").write_text("---\nname: fixture_space\ndescription: x\n---\n", encoding="utf-8")
        for fn in ("job.py", "run.cmd"):
            (sp / "fixture_space" / fn).write_text("#!/bin/sh\n", encoding="utf-8")
        f = str(sp / "fixture_space")
        cs = dict(cfg)
        cs["skills_root"] = str(sp)
        for label, text, want in [
                ("a path with a space in it, run through an interpreter, still fires",
                 "python3 " + f + "/job.py", "fixture_space"),
                ("...quoted the way a shell needs it", 'python3 "' + f + '/job.py" owed', "fixture_space"),
                ("...its launcher by name, quoted", '"' + f + '/run.cmd" owed', "fixture_space"),
                ("...the PowerShell call form", "& '" + f.replace("'", "''") + "/run.cmd' owed", "fixture_space"),
                ("...and reading a file there is still reading", 'cat "' + f + '/SKILL.md"', None),
                ("...and a formatter handed a file there is still the formatter",
                 'python3 /opt/tools/prettier "' + f + '/SKILL.md"', None)]:
            got = list(dict.fromkeys(owners(cs, "cmd", text) + owners(cs, "path", text)))
            ok = (want in got) if want else (not got)
            out.append((label, ok, "" if ok else
                        "wanted {}, got {}".format(want or "no owner", got or "none")))
        ap = root / "O'Brien" / "skills"
        (ap / "fixture_apos").mkdir(parents=True)
        (ap / "fixture_apos" / "SKILL.md").write_text("---\nname: fixture_apos\ndescription: x\n---\n", encoding="utf-8")
        for fn in ("job.py", "run.cmd"):
            (ap / "fixture_apos" / fn).write_text("#!/bin/sh\n", encoding="utf-8")
        g = str(ap / "fixture_apos")
        ca = dict(cfg)
        ca["skills_root"] = str(ap)
        for label, text, want in [
                ("a path with an apostrophe in it, double-quoted and run through an interpreter, fires",
                 'python3 "' + g + '/job.py" owed', "fixture_apos"),
                ("...its launcher by name, double-quoted", '"' + g + '/run.cmd" owed', "fixture_apos"),
                ("...the PowerShell call form, the apostrophe doubled", "& '" + g.replace("'", "''") + "/run.cmd' owed", "fixture_apos"),
                ("...a PowerShell interpreter and script, both single-quoted",
                 "& 'C:\\Program Files\\Python\\python.exe' '" + g.replace("'", "''") + "/job.py' owed", "fixture_apos"),
                ("...and reading a file there is still reading", 'cat "' + g + '/SKILL.md"', None)]:
            got = list(dict.fromkeys(owners(ca, "cmd", text) + owners(ca, "path", text)))
            ok = (want in got) if want else (not got)
            out.append((label, ok, "" if ok else
                        "wanted {}, got {}".format(want or "no owner", got or "none")))
        return out
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _ledger_cases(cfg) -> list:
    """The ledger's own lifecycle: does a card go stale, and does it go stale at the right turn.

    Separate from the matcher cases because these exercise STATE rather than a pattern, and they
    run against a throwaway state dir so a suite run can never touch the live ledger."""
    import tempfile
    out, prev = [], os.environ.get("CARD_GATE_STATE_DIR")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["CARD_GATE_STATE_DIR"] = tmp
        try:
            c = dict(cfg); c["card_ttl_turns"] = 5
            S = "session-A"
            remember(c, S, "skill_x")
            out.append(("a card just loaded is fresh", "skill_x" in ledger(c, S)))
            for _ in range(4):
                bump_turn(c, S)
            out.append(("still fresh one turn inside the ttl", "skill_x" in ledger(c, S)))
            bump_turn(c, S)
            out.append(("STALE on the turn it reaches the ttl", "skill_x" not in ledger(c, S)))
            remember(c, S, "skill_x")
            out.append(("re-loading makes it fresh again", "skill_x" in ledger(c, S)))
            out.append(("a different session reads empty", ledger(c, "session-B") == set()))
            z = dict(c); z["card_ttl_turns"] = 0
            for _ in range(50):
                bump_turn(z, S)
            out.append(("ttl 0 disables ageing entirely", "skill_x" in ledger(z, S)))
            # A BLANK ttl is the likeliest hand-edit (every other optional string in the
            # example ships empty) and must ride the default, never silently disable ageing.
            blank = dict(c); blank["card_ttl_turns"] = ""
            SB = "session-blank"
            remember(blank, SB, "skill_q")
            for _ in range(20):
                bump_turn(blank, SB)
            out.append(("a BLANK ttl rides the default and still ages out",
                        "skill_q" not in ledger(blank, SB)))
            malformed = dict(c); malformed["card_ttl_turns"] = "not-a-number"
            out.append(("a malformed ttl falls back to the default",
                        "skill_q" not in ledger(malformed, SB)))
            if os.name != "nt" and getattr(os, "geteuid", lambda: 1)() != 0:
                # An unwritable LEDGER FILE in a writable directory must stand the gate
                # down, not wedge it: nothing recordable means nothing demandable.
                # Skipped as root, whom chmod 0 does not stop -- a root shell must still
                # be able to install.
                locked = ledger_path(c, "locked-session")
                locked.write_text("{}", encoding="utf-8")
                os.chmod(locked, 0)
                try:
                    # some filesystems ignore chmod (FAT, some network mounts,
                    # privileged containers); the case only holds where the lock took
                    if os.stat(locked).st_mode & 0o777 == 0:
                        out.append(("an unwritable ledger file stands the gate DOWN",
                                    not _ledger_writable(c, "locked-session")))
                finally:
                    os.chmod(locked, 0o600)
            ledger_path(c, S).write_text(json.dumps({"session": S, "loaded": ["skill_y"]}), encoding="utf-8")
            out.append(("an unstamped legacy entry is never fresh", ledger(c, S) == set()))
            remember(c, S, "skill_z")
            forget(c, S)
            out.append(("PreCompact still wipes everything", ledger(c, S) == set()))
            # CONCURRENT SESSIONS: several run at once on a real machine, and the bug this
            # asserts against was live -- a shared file meant each session evicted the rest.
            remember(c, S, "skill_x")
            remember(c, "session-B", "skill_b")
            out.append(("a second live session does not evict the first",
                        "skill_x" in ledger(c, S)))
            out.append(("and keeps its own loads", "skill_b" in ledger(c, "session-B")))
            forget(c, "session-B")
            out.append(("its compaction wipes only itself", "skill_x" in ledger(c, S)))
            forget(c)
            out.append(("an unattributed wipe clears every session",
                        ledger(c, S) == set() and ledger(c, "session-B") == set()))
        finally:
            if prev is None:
                os.environ.pop("CARD_GATE_STATE_DIR", None)
            else:
                os.environ["CARD_GATE_STATE_DIR"] = prev
    return out


def _wiring_cases(cfg) -> list:
    """What a SHELL receives, which is a different question from what the installer wrote.

    A hook command is handed to whatever shell the harness uses, and the two disagree about
    comments: a leading `#` line is a comment to a Unix shell and a broken command to a
    Windows one. So the command must be a single line carrying its marker at the end, where
    both of the forms install writes read it as a comment."""
    out = []
    marker = "-".join((cfg.get("hook_marker") or "card-gate").split()) or "card-gate"
    for verb in ("pretool", "prompt"):
        cmd = _entry(cfg, None, verb)["hooks"][0]["command"]
        out.append(("the {} command is ONE line".format(verb), len(cmd.splitlines()) == 1))
        out.append(("...and never opens with a comment character",
                    not cmd.lstrip().startswith("#")))
        out.append(("...and still carries the marker that identifies it",
                    _is_ours(cmd, marker)))
        out.append(("...and the interpreter and script are quoted",
                    cmd.count("'" if os.name == "nt" else '"') >= 4))
        out.append(("...and opens with the existence guards that fail open",
                    cmd.lstrip().startswith('[ ! -x ' if os.name != "nt" else 'if (!(Test-Path ')))
    # THE GUARD IS EXECUTED, not just read: the whole point of the line is what a shell
    # does with it when the script is gone, and only a shell can answer that. The state
    # dir is redirected so the probe leaves nothing behind on the real machine.
    import tempfile
    with tempfile.TemporaryDirectory() as _td:
        env2 = dict(os.environ, CARD_GATE_STATE_DIR=_td)
        real = _entry(cfg, None, "pretool")["hooks"][0]["command"]
        gone = real.replace(str(HERE / "card_gate.py"), str(HERE / "no-such-card_gate.py"))
        import base64
        shell_command = lambda value: ["powershell.exe", "-NoProfile", "-EncodedCommand", base64.b64encode(value.encode("utf-16-le")).decode()] if os.name == "nt" else value
        rc_gone = subprocess.run(shell_command(gone), shell=os.name != "nt", input=b"", capture_output=True,
                                 env=env2).returncode
        out.append(("the guard EXECUTED with the script gone exits 0 (fail-open)", rc_gone == 0))
        rc_here = subprocess.run(shell_command(real), shell=os.name != "nt", input=b"{}", capture_output=True,
                                 env=env2).returncode
        out.append(("...and with the script present runs it clean", rc_here == 0))
    # A multi-word marker must still round-trip through its own identity check.
    c2 = dict(cfg)
    c2["hook_marker"] = "two words"
    cmd2 = _entry(c2, None, "pretool")["hooks"][0]["command"]
    out.append(("a multi-word marker still matches its own entry",
                _is_ours(cmd2, "two words")))
    return out


def _payload_cases(cfg) -> list:
    """What the hook actually receives on stdin, run through the real entry point in a
    subprocess -- the one thing a unit test of the matcher can never prove.

    Every hook here FAILS OPEN, so a payload the parser rejects becomes a hook that silently
    does nothing while every other check reads green. A leading BOM does exactly that, and
    Windows tooling writes one by default."""
    import tempfile
    root = Path(tempfile.mkdtemp(prefix=".card-gate-payload-", dir=str(Path.home())))
    try:
        d = root / "fixture_probe"
        d.mkdir()
        (d / "SKILL.md").write_text("---\nname: fixture_probe\ndescription: x\n---\n",
                                    encoding="utf-8")
        (d / "probe.py").write_text("print(1)\n", encoding="utf-8")
        cfg2 = dict(cfg)
        cfg2["skills_root"] = str(root)
        # An engaged killswitch would make every payload case pass through and
        # fail the suite, which then refuses the install with no hint why -- and so
        # would a live `never_gate_tools` carrying Bash, so the suite pins its own.
        cfg2["killswitch"] = str(root / "never-touched")
        cfg2["only_in_dirs"] = []
        cfg2["never_in_dirs"] = []
        cfg2["never_gate_tools"] = ["Skill"]
        # And its own ageing: a live setting that switches ageing off, or stretches it, would
        # make the stale-card cases below read as fresh and refuse the install.
        cfg2["card_ttl_turns"] = 15
        sf = root / "jaredrhod_card_gate_settings.json"
        sf.write_text(json.dumps(cfg2), encoding="utf-8")
        payload = json.dumps({"tool_name": "Bash",
                              "tool_input": {"command": 'python3 "{}/probe.py"'.format(d)},
                              "cwd": str(root), "session_id": "payload-suite"})
        env = dict(os.environ, SKILL_LIVE_DIR=str(root), CARD_GATE_STATE_DIR=str(root / "st"))

        def fire(text, io_encoding=None, verb="pretool", want_err=False):
            e = dict(env, PYTHONIOENCODING=io_encoding) if io_encoding else env
            r = subprocess.run([sys.executable, str(HERE / "card_gate.py"), verb],
                               input=text.encode("utf-8"), capture_output=True, env=e)
            return (r.stderr or b"").decode("utf-8", "replace") if want_err else r.returncode

        def _stale_payload(root_, dir_):
            """A ledger holding a load from long ago: the card WAS read and has aged out.
            Written by hand because reaching this state through the real recorder would
            mean firing 99 turns of hook."""
            st = root_ / "st"
            st.mkdir(parents=True, exist_ok=True)
            (st / "ledger-payload-stale.json").write_text(
                json.dumps({"session": "payload-stale", "turn": 99,
                            "loaded": {"fixture_probe": 1}}), encoding="utf-8")
            return json.dumps({"tool_name": "Bash",
                               "tool_input": {"command": 'python3 "{}/probe.py"'.format(dir_)},
                               "cwd": str(root_), "session_id": "payload-stale"})

        # THE SATISFYING HALF gets end-to-end coverage too: a recorded load must lift
        # the block, or the gate's own cure is a lie told through its real entry points.
        load = json.dumps({"tool_name": "Skill", "tool_input": {"skill": "fixture_probe"},
                           "cwd": str(root), "session_id": "payload-suite-2"})
        run2 = json.dumps({"tool_name": "Bash",
                           "tool_input": {"command": 'python3 "{}/probe.py"'.format(d)},
                           "cwd": str(root), "session_id": "payload-suite-2"})
        powershell = json.loads(payload)
        powershell["tool_name"] = "PowerShell"
        powershell["session_id"] = "powershell-suite"
        powershell_load = json.loads(load)
        powershell_load["session_id"] = "powershell-suite"
        return [
            ("native PowerShell is included in the hook matcher",
             re.search(tool_matcher(cfg2), "PowerShell") is not None),
            ("a Windows folder is also known by the spellings Windows shells use",
             {"/c/Users/jane/.claude/skills/fx", "/mnt/c/Users/jane/.claude/skills/fx",
              "$env:USERPROFILE\\.claude\\skills\\fx", "%USERPROFILE%\\.claude\\skills\\fx",
              "$USERPROFILE/.claude/skills/fx", "~/.claude/skills/fx"}
             <= _spellings("C:\\Users\\jane\\.claude\\skills\\fx", home="C:\\Users\\jane")),
            ("...and a folder with no drive letter gains none of them",
             not any("USERPROFILE" in spelling or spelling.startswith(("/c/", "/mnt/"))
                     for spelling in _spellings("/opt/people/jane/.claude/skills/fx", home="/opt/people/jane"))),
            ("a tool-name trigger is written in the pattern dialect the harness reads",
             _js_glob("mcp__example__*") == "^mcp__example__.*$" and _js_glob("a?[!bc].x") == "^a..\\.x$" and _js_glob("x[z-a]") == "^x.$"
             and _js_glob("a[!]x]b") == "^a.b$" and _js_glob("a[]x]b") == "^a.b$" and _js_glob("a[]b") == "^a\\[\\]b$"
             and re.search(_js_glob("mcp__example__*"), "mcp__example__create_page") is not None
             and "\\Z" not in tool_matcher(cfg2) and "(?s" not in tool_matcher(cfg2)),
            ("under uv the hook asks for an interpreter, so the only status it can return is the script's own",
             _posix_run("/opt/uv/uv", '"/opt/uv/uv" run --no-project --no-config --no-cache')
             == '"$("/opt/uv/uv" python find --no-project --no-config 2>/dev/null || echo true)"'
             and _posix_run("/usr/bin/python3", '"/usr/bin/python3"') == '"/usr/bin/python3"'),
            ("native PowerShell blocks before Skill loading and allows afterward",
             fire(json.dumps(powershell)) == 2 and fire(json.dumps(powershell_load), verb="posttool") == 0 and fire(json.dumps(powershell)) == 0),
            ("a recorded card load SATISFIES the gate, through the real entry points",
             fire(load, verb="posttool") == 0 and fire(run2) == 0),
            ("a plain payload BLOCKS an unloaded card", fire(payload) == 2),
            # THE BLOCK MESSAGE SAYS NOTHING RAN, and it has to SAY it rather than imply
            # it. "Run the command again" leaves a reader free to conclude the part the
            # gate did not object to went through -- and a chained line reads exactly that
            # way. Acting on that belief means acting on a file you think you changed.
            ("the block says plainly that NOTHING in the command ran",
             "NOTHING IN THAT COMMAND RAN" in fire(payload, want_err=True)),
            ("...and still names the cure",
             "Skill(fixture_probe)" in fire(payload, want_err=True)),
            # Distinguish missing instructions from a recorded load that expired.
            ("a card never read says exactly that",
             "never loaded this session" in fire(payload, want_err=True)),
            ("a card read then AGED OUT says STALE, never 'never loaded'",
             (lambda msg: "STALE" in msg and "never loaded" not in msg)(
                 fire(_stale_payload(root, d), want_err=True))),
            ("...and the stale block says how long ago it was read",
             "98 turns ago" in fire(_stale_payload(root, d), want_err=True)),
            ("a BOM ahead of the payload still blocks", fire("﻿" + payload) == 2),
            ("leading whitespace still blocks", fire("\r\n  " + payload) == 2),
            # WINDOWS, PROVED FROM ANY DESK: text-mode stdin decodes with the LOCALE codec,
            # so forcing a Windows codepage here reproduces exactly what that OS does to a
            # UTF-8 payload -- a BOM arrives as three stray characters, the parse fails, and
            # a fail-open hook goes silently dead. Reading stdin as BYTES is what fixes it.
            ("a BOM under a Windows codepage still blocks",
             fire("﻿" + payload, io_encoding="cp1252") == 2),
            ("a non-ASCII payload under a Windows codepage still blocks",
             fire(json.dumps({"tool_name": "Bash",
                              "tool_input": {"command": 'python3 "{}/probe.py"  # café'.format(d)},
                              "cwd": str(root), "session_id": "payload-suite"}),
                  io_encoding="cp1252") == 2),
            ("empty stdin passes through, never crashes", fire("") == 0),
            ("garbage stdin fails OPEN", fire("not json at all") == 0),
        ]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _spelling_cases(cfg) -> list:
    """Path spellings on BOTH separator styles, with the home folder INJECTED rather than
    read from this machine -- the Windows shape has to be provable from any desk, or the
    only place it can be found is a Windows machine nobody runs before shipping.

    Fixtures are ASSEMBLED from parts, never written as literals: a path spelled out here
    would itself be a path finding, and a dictionary cannot be judged by its own rule."""
    B, S = chr(92), "/"                       # backslash, forward slash
    tail = ["work", "demo"]
    win_home = "C:" + B + "Users" + B + "u"
    nix_home = S + "home" + S + "u"
    win = _spellings(win_home + B + B.join(tail), home=win_home)
    nix = _spellings(nix_home + S + S.join(tail), home=nix_home)
    frag = S.join(tail)
    # THE MIXED SHAPE, which cost a real lab run: on Windows `expanduser` on a tilde returns
    # a backslash home joined to a forward-slash tail, so a tilde-spelled invocation is
    # neither of the two spellings above and matched NOTHING -- `path:` signatures were
    # dead for the commonest Windows shape while this suite read green on the Mac.
    win_sig = win_home + B + B.join(tail)
    mixed = win_home + S + frag
    return [
        ("a windows MIXED-separator path still names the skill",
         _references(cfg, "demo", win_sig, "python3 " + mixed + S + "run.sh")),
        ("its all-backslash spelling still names it",
         _references(cfg, "demo", win_sig, "python3 " + win_sig + B + "run.sh")),
        ("an unrelated windows folder is still NOT this skill",
         not _references(cfg, "demo", win_sig,
                         "python3 " + win_home + S + "work" + S + "other" + S + "run.sh")),
        ("a windows path yields its ~ spelling", "~" + S + frag in win),
        ("a windows path yields its forward-slash spelling",
         win_home.replace(B, S) + S + frag in win),
        ("a windows path keeps its native backslash spelling",
         win_home + B + B.join(tail) in win),
        ("a posix path still yields ~ and $HOME",
         "~" + S + frag in nix and "$HOME" + S + frag in nix),
        ("a path outside home yields no ~ spelling",
         not any(s.startswith("~") for s in
                 _spellings(S + "opt" + S + S.join(tail), home=nix_home))),
        # A WINDOWS ENTRY POINT IS A BATCH LAUNCHER INVOKED BY NAME, with no interpreter
        # word in front of it. Without `.cmd` among the runnable extensions nothing here
        # reads it as an invocation, so the derived default never fires and the gate
        # protects nothing on that OS while every other case in this suite passes.
        ("a batch launcher invoked by name RUNS something",
         _invokes(_unquoted(win_sig + B + "run.cmd doctor"))),
        ("so does its .bat spelling",
         _invokes(_unquoted(win_sig + B + "run.bat doctor"))),
        ("and it still names the skill it belongs to",
         _references(cfg, "demo", win_sig, win_sig + B + "run.cmd doctor")),
        ("READING a batch launcher is still free",
         not _invokes(_unquoted("cat " + win_sig + B + "run.cmd"))),
    ]


def _house_sig_cases(cfg) -> list:
    """house_fires_on: the owner's own trigger words live in LIVE settings, never the shipped
    card and never the `.example` twin (both ship). Synthetic skills in a temp root, so these
    hold on any machine regardless of what this install's settings say."""
    import tempfile
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "example_skill"
        d.mkdir()
        (d / "SKILL.md").write_text("---\nname: example_skill\ndescription: x\n---\n", encoding="utf-8")
        (d / "example_skill_settings.json").write_text(json.dumps(
            {"house_fires_on": ["ask:\\bmy secret venue\\b"]}), encoding="utf-8")
        (d / "example_skill_settings.example.json").write_text(json.dumps(
            {"house_fires_on": ["ask:\\bexample only\\b"]}), encoding="utf-8")
        c = dict(cfg)
        c["skills_root"] = tmp
        out.append(("an ask matching LIVE house_fires_on fires",
                    owners(c, "ask", "book my secret venue for friday") == ["example_skill"]))
        out.append(("the example twin's patterns never fire",
                    owners(c, "ask", "this is example only text") == []))
        out.append(("an unrelated ask stays silent",
                    owners(c, "ask", "what time is it") == []))
    return out


def _codex_cases(cfg):
    import tempfile
    import contextlib
    import io
    from unittest.mock import patch
    with tempfile.TemporaryDirectory(prefix="codex-card-test-") as temp:
        root = Path(temp)
        skill = root / "fixture"
        skill.mkdir()
        card = "---\nname: fixture\ndescription: Synthetic instructions\n---\nRead this whole card.\n"
        (skill / "SKILL.md").write_text(card, encoding="utf-8")
        c = dict(cfg, harness="codex", skills_root=str(root), state_dir=str(root / "state"),
                 killswitch=str(root / "off"), only_in_dirs=[], never_in_dirs=[],
                 never_gate_tools=["Skill"], card_ttl_turns=15)
        event = {"session_id": "codex-fixture", "cwd": str(root), "tool_name": "Bash",
                 "tool_input": {"command": "python3 " + str(skill / "job.py")}}
        def call(function, value):
            with patch(__name__ + "._hook_in", return_value=value), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                return function(c)
        out = [("Reader path: unread job blocks", call(cmd_pretool, event) == 2)]
        load = dict(event, tool_input={"command": reader_command(c, "fixture")}, tool_response=card[:20])
        call(cmd_posttool, load)
        out.append(("Reader path: partial card cannot authorize", call(cmd_pretool, event) == 2))
        load["tool_response"] = card.replace("\n", "\r\n")
        call(cmd_posttool, load)
        out.append(("Reader path: complete card authorizes", call(cmd_pretool, event) == 0))
        out.append(("Reader path: another session stays unread", call(cmd_pretool, dict(event, session_id="other")) == 2))
        call(cmd_precompact, event)
        out.append(("Reader path: compaction requires reload", call(cmd_pretool, event) == 2))
        out.append(("Reader suffix does not borrow the read exemption", reader_name(c, reader_command(c, "fixture") + " ; echo extra") is None))
        return out


def cmd_test(cfg) -> int:
    bad = 0
    mc = _matcher_cases(cfg)
    print("card gate suite: {} matcher cases against synthetic fixtures; "
          "{} skills declared live on this machine".format(len(mc), len(declarations(cfg))))
    for label, ok, detail in mc:
        if not ok:
            bad += 1
            print("  FAIL  {}\n          {}".format(label, detail))
        else:
            print("  ok    {}".format(label))
    lc = _ledger_cases(cfg)
    print("-- ledger ageing --")
    for label, ok in lc:
        if not ok:
            bad += 1
            print("  FAIL  {}".format(label))
        else:
            print("  ok    {}".format(label))
    pc = _payload_cases(dict(cfg, harness="claude-code"))
    print("-- hook payloads (what actually arrives on stdin) --")
    for label, ok in pc:
        if not ok:
            bad += 1
            print("  FAIL  {}".format(label))
        else:
            print("  ok    {}".format(label))
    wc = _wiring_cases(dict(cfg, harness="claude-code"))
    print("-- the wired command (what a shell actually receives) --")
    for label, ok in wc:
        if not ok:
            bad += 1
            print("  FAIL  {}".format(label))
        else:
            print("  ok    {}".format(label))
    sc = _spelling_cases(cfg)
    print("-- path spellings (both separator styles) --")
    for label, ok in sc:
        if not ok:
            bad += 1
            print("  FAIL  {}".format(label))
        else:
            print("  ok    {}".format(label))
    hc = _house_sig_cases(cfg)
    print("-- house signatures --")
    for label, ok in hc:
        if not ok:
            bad += 1
            print("  FAIL  {}".format(label))
        else:
            print("  ok    {}".format(label))
    native = _codex_cases(cfg)
    for label, ok in native:
        print("  {}  {}".format("ok" if ok else "FAIL", label))
        bad += not ok
    total = len(mc) + len(lc) + len(wc) + len(pc) + len(sc) + len(hc) + len(native)
    print("{}/{} passed".format(total - bad, total))
    return 1 if bad else 0


def cmd_doctor(cfg) -> int:
    _, s = _load_claude(cfg)
    marker = "-".join((cfg.get("hook_marker") or "card-gate").split()) or "card-gate"
    if SETTINGS_IN_FORCE:
        _f = SETTINGS_IN_FORCE[0]
        print("settings in force  : {}{}".format(
            _f.name, "  <- THE EXAMPLE, not your live file"
            if _f.name.endswith(".example.json") else ""))
    decl = declarations(cfg)
    ok = True
    for event, _, _ in wiring(cfg):
        wired = any(_is_ours(h.get("command", ""), marker)
                    for e in s.get("hooks", {}).get(event, []) for h in e.get("hooks", []))
        print("{:<18}: {}".format(event, "wired" if wired else "NOT WIRED"))
        ok = ok and wired
    # A `tool:` signature added after install is invisible until install runs again -- the
    # matcher is derived at install time, so the declaration and the wiring can silently part.
    live = tool_matcher(cfg)
    wired_m = [e.get("matcher") for e in s.get("hooks", {}).get("PreToolUse", [])
               if any(_is_ours(h.get("command", ""), marker) for h in e.get("hooks", []))]
    if wired_m and wired_m[0] != live:
        print("MATCHER IS STALE  : a declared tool: signature is not wired. Run `install`.")
        print("  wired : {}".format(wired_m[0]))
        print("  needs : {}".format(live))
        ok = False
    # THE WIRED COMMAND HAS TO BE RUNNABLE, and nothing else ever says so: a hook whose
    # interpreter is not on this machine is registered, reported wired, and silently never
    # fires -- which for this skill means every tool call passes ungated.
    for line in [h.get("command", "") for e in s.get("hooks", {}).get("PreToolUse", [])
                 for h in e.get("hooks", []) if _is_ours(h.get("command", ""), marker)]:
        prob = _cmd_runnable(line)
        print("wired command     : {}".format(prob or "runnable"))
        if prob:
            ok = False
        break
    # Compare each wired event with the current installer; partial rewiring can stale one event.
    stale_ev = []
    for event, matcher, verb in wiring(cfg):
        want = _entry(cfg, matcher, verb)["hooks"][0]["command"].strip()
        for e in s.get("hooks", {}).get(event, []):
            for h in e.get("hooks", []):
                c = h.get("command", "")
                if _is_ours(c, marker) and c.strip() != want:
                    stale_ev.append(event)
    if stale_ev:
        print("wired is CURRENT  : no -- {} not what install writes today. Run `install`."
              .format(", ".join(sorted(set(stale_ev)))))
        ok = False
    else:
        print("wired is CURRENT  : yes")
    # A gate whose ledger cannot be written STANDS DOWN by design -- and a standing-down
    # gate that doctor calls healthy is a check reporting success about nothing. Honest
    # scope: this probes a fresh file, so it proves the ledger DIRECTORY and a new
    # session's file; one live session's own root-owned ledger could still differ.
    # READ-ONLY, and that costs one branch rather than being free. The directory is only
    # probed when it ALREADY exists; where it does not, `doctor` says so and creates nothing.
    fresh = not ledger_path(cfg, "doctor-probe", create=False).parent.is_dir()
    led = False if fresh else _ledger_writable(cfg, "doctor-probe", create=False)
    if not fresh:
        try:
            ledger_path(cfg, "doctor-probe", create=False).unlink(missing_ok=True)
        except OSError:
            pass
    print("ledger writable   : {}".format(
        "not yet -- the state dir does not exist (the first hook with something to record creates it)" if fresh
        else "yes (a fresh session's file)" if led
        else "NO -- the gate STANDS DOWN (nothing recorded, nothing blocked)"))
    try:
        print("ledger dir        : {}".format(ledger_path(cfg, "doctor-probe", create=False).parent))
    except OSError as e:
        print("ledger dir        : (unavailable: {})".format(e))
    # A STATE DIR THAT DOES NOT EXIST YET IS HEALTHY, not a finding. Failing on it would
    # hand every fresh downloader a red doctor for the correct state of a gate that has
    # simply never recorded anything, and a check nobody can action teaches its reader to
    # skim past the ones that matter. Only a ledger that genuinely cannot be written fails.
    if not led and not fresh:
        ok = False
    print("matcher           : {}".format(live))

    kinds = {k: 0 for k in KINDS}
    derived = 0
    for n, sigs in decl.items():
        if len(sigs) == 1:
            derived += 1
        for k, _ in sigs:
            kinds[k] += 1
    print()
    print("skills declared    : {} ({} on the derived default, {} hand-declared)"
          .format(len(decl), derived, len(decl) - derived))
    print("signatures by kind : " + ", ".join("{} {}".format(v, k) for k, v in kinds.items()))
    # through _lst, the same read the gate itself uses -- a bare-string hand edit WORKS
    # at match time, and the diagnostic must not spell it out per character
    print("scoped to          : {}".format(
        ", ".join(_lst(cfg, "only_in_dirs")) or "EVERY session on this machine"))
    print("never fires in     : {}".format(", ".join(_lst(cfg, "never_in_dirs")) or "-"))
    print("killswitch         : {} ({})".format(
        ks_path(cfg), "PRESENT -- THE GATE IS OFF" if off(cfg) else "absent; the gate is live"))
    print()
    if cmd_test(cfg) != 0:
        ok = False
    return 0 if ok else 1


HOOK_VERBS = ("pretool", "posttool", "precompact", "prompt")


def main():
    # Windows pipes encode with the console codepage, not UTF-8; replacement beats a
    # traceback at a stranger. The terminal case is unaffected.
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    verb = sys.argv[1] if len(sys.argv) > 1 else ""
    # THE FAIL-OPEN LAW COVERS THE SETTINGS READ TOO. These verbs are wired as hooks, so
    # they sit in front of real work: with no readable settings a hook must pass silently,
    # never spend a traceback on every tool call. The human-run verbs still say what is wrong.
    try:
        cfg = settings()
    except Exception as e:
        if verb in HOOK_VERBS:
            return 0
        print("cannot read this skill's settings: {}\nFix that file -- or copy the "
              "shipped `*_settings.example.json` to the live name if none exists yet -- "
              "then run this again.".format(e))
        return 2
    verbs = {"pretool": cmd_pretool, "posttool": cmd_posttool, "precompact": cmd_precompact,
             "prompt": cmd_prompt, "install": cmd_install, "uninstall": cmd_uninstall,
             "doctor": cmd_doctor, "test": cmd_test}
    a = sys.argv[1:]
    if a and a[0] == "read":
        return cmd_read(cfg, a[1:])
    if not a or a[0] not in verbs:
        print("usage: card_gate.py read <skill>|pretool|posttool|precompact|prompt|install|uninstall|doctor|test")
        return 2
    return verbs[a[0]](cfg)


if __name__ == "__main__":
    sys.exit(main())
