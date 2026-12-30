#!/usr/bin/env python3
"""MANDATORY before changing what an agent is told at session start or after a compaction. Load BEFORE you edit the startup sequence or the hook that delivers it."""

import json
import re
import os
import shutil
import subprocess
import sys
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
    f = live / "jaredrhod_boot_sequence_settings.json"
    if not f.is_file():
        f = live / "jaredrhod_boot_sequence_settings.example.json"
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


def _under(cwd, d) -> bool:
    r = os.path.realpath(os.path.expanduser(d))
    if cwd == r or cwd.startswith(r + os.sep):
        return True
    # Case-insensitive filesystems (macOS, Windows) treat two spellings of a folder that
    # differ only in letter case as ONE folder; a string prefix does not. samefile answers
    # with the disk's own truth, so a case-typo'd scope entry still governs the folder it
    # names instead of silently killing -- or failing to exclude -- delivery.
    try:
        p = cwd
        while True:
            if os.path.samefile(p, r):
                return True
            parent = os.path.dirname(p)
            if parent == p:
                return False
            p = parent
    except OSError:
        return False


def _lst(cfg, key):
    """A list setting, tolerating the wrong type: a bare string becomes a one-entry list
    rather than being iterated per character -- one character of a path resolves to the
    filesystem root, which matches EVERY cwd, so a de-bracketed `never_in_dirs` would
    silently suppress the boot machine-wide. Empty entries are dropped for the same
    reason (realpath("") is the process's own cwd)."""
    v = cfg.get(key, [])
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [x for x in v if isinstance(x, str) and x.strip()]


def _in_scope(cfg, cwd) -> bool:
    """never_in_dirs wins over only_in_dirs, because the exclusions are SUBFOLDERS of the
    allowed root. Other agents live inside this one's tree and must NOT be handed this
    agent's startup sequence."""
    if not cwd:
        return True                      # cannot tell, so do not suppress
    cwd = os.path.realpath(os.path.expanduser(cwd))
    if any(_under(cwd, d) for d in _lst(cfg, "never_in_dirs")):
        return False
    dirs = _lst(cfg, "only_in_dirs")
    if not dirs:
        return True                      # empty list means fire everywhere
    return any(_under(cwd, d) for d in dirs)


def _flags(cfg, source) -> str:
    """The attention note, only when it actually has something in it.

    A line beginning with the trigger means the note carries a live block; an empty note
    leaves no marker, so the session is never charged to be told nothing is wrong."""
    try:
        if source not in cfg.get("flags_on", []):
            return ""
        p = Path(os.path.expanduser(cfg.get("flags_path") or ""))
        if not p.is_file():
            return ""
        body = p.read_text(encoding="utf-8-sig", errors="replace")
        import re as _re
        try:
            live = _re.search(cfg.get("flags_trigger") or "^<!--", body, _re.M)
        except _re.error:
            # a trigger that does not compile must not silence the one surface a human
            # is told things through; fall back to the built-in marker
            live = _re.search(r"^<!--", body, _re.M)
        if not live:
            return ""
        return body.rstrip("\n") + "\n\n"
    except Exception:
        return ""


def cmd_emit(cfg) -> int:
    """The hook entry point. FAILS OPEN: a bug here must never wedge a session."""
    try:
        # EMIT NEVER RUNS OFF THE EXAMPLE. The fallback exists so a downloader's first
        # command works, but on a configured machine whose live file went missing it would
        # quietly restore example defaults: scope resets to fire-everywhere, the attention
        # note stops, and the sequence still greets -- hiding the failure behind the very
        # signal the card relies on to announce it. Silence is the honest failure here.
        if SETTINGS_IN_FORCE and SETTINGS_IN_FORCE[0].name.endswith(".example.json"):
            return 0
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
        d = json.loads(raw) if raw.strip() else {}
        source = "compact" if d.get("hook_event_name") == "PostCompact" else d.get("source") or ""
        if not _in_scope(cfg, d.get("cwd")):
            return 0
        # The attention note goes FIRST: it is the one surface a human must see before
        # anything else. It rides THIS hook rather than its own so it cannot end up
        # scoped differently -- two directory lists for one condition would drift.
        out = _flags(cfg, source)
        _sq = cfg.get("sequence")
        lines = _sq.get(source) if isinstance(_sq, dict) else None
        # A block hand-edited into a bare string must not be joined per character into
        # one-letter lines; the card documents a map of source to LINES. Any other wrong
        # shape (a dict would emit its KEY NAMES as boot text) emits nothing.
        if isinstance(lines, str):
            lines = [lines]
        if lines and isinstance(lines, list):
            out += "\n".join(str(x) for x in lines) + "\n"
        if out:
            # The UTF-8 stdout guard lives in main(), before any verb dispatch, so the
            # payload survives a Windows codepage; nothing extra is needed here.
            sys.stdout.write(native_context(cfg, d.get("hook_event_name") or "SessionStart", out))
    except Exception:
        pass
    return 0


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

    Pinning `sys.executable` is CORRECT for a real installation and that is still what
    happens. A literal `python3` is a Mac and Linux spelling; on Windows that name is usually
    absent, and where it exists it is often the Store alias, which launches a download page
    rather than an interpreter -- so a hook written with a NAME registers fine, reports
    healthy, and never fires. `sys.executable` is by construction an interpreter that works
    on this machine, because it is the one that just ran.

    IT IS WRONG FOR A UV-MANAGED INTERPRETER ON A MAC OR LINUX, and that case exists because
    these skills provide a Python rather than demanding one. Those live under uv's data
    directory and uv moves them on an upgrade, so the pinned path goes stale: the existence
    guard fails open and the hook goes quiet until somebody runs `doctor`. That is the same
    failure shape the pin was invented to prevent, arriving by the other road.

    So there, when the running interpreter is uv-managed, pin UV ITSELF. uv is an ordinary
    user installation that stays where it was put, and finding an interpreter is its entire
    job: the wired command asks it where a Python is and runs that one, and stands down
    when it has no answer. On Windows the interpreter itself is pinned either way, for the
    reason given below. Quoted because interpreter and script paths both routinely carry
    spaces on Windows."""
    exe = sys.executable
    # On Windows the interpreter itself is pinned, uv-managed or not: a hook there must never go
    # through `uv run`, whose own exit status the harness would read as the hook's.
    if _uv_managed(exe) and os.name != "nt":
        uv = shutil.which("uv")
        if uv:
            # PATHEXT hands back the extension in ITS case, so this arrives as `uv.EXE` on
            # Windows. Harmless to run -- the filesystem does not care -- but this string is
            # written into harness settings a human reads and diffs, where it looks like a
            # mistake. Lowered only when the lowered spelling is really there.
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




def hook_cmd(cfg) -> str:
    # THE MARKER RIDES THE END OF THE COMMAND, never a line of its own. A leading
    # `#` line is a comment only to a Unix shell; a Windows shell reads it as a
    # command and the hook dies before it starts. Trailing, it is a comment in the
    # Unix form and in the Windows form, the two that install writes.
    #
    # THE EXISTENCE GUARDS FAIL OPEN when this folder -- or the pinned interpreter --
    # is gone. Without them, either absence leaves a wired command that fails on every
    # session with the program that could fix it out of reach. Guarded, both absences
    # are a silent no-op until `uninstall` or a fresh `install` cleans up. Written for
    # the shell that reads it.
    script = HERE / "boot_sequence.py"
    marker = "-".join((cfg.get("hook_marker") or "boot-sequence").split()) or "boot-sequence"
    # THE GUARD AND THE RUN COMMAND ARE TWO THINGS, because the run half is not always a
    # single path: `uv run --no-project` is several words and an existence test cannot be
    # handed those.
    #
    # QUOTING THE GUARD IS LOAD-BEARING, not cosmetic. `_cmd_runnable` strips the leading
    # guards with a regex that expects a QUOTED path, then reads what is left as the
    # interpreter. Unquote this and that check reads `run` as the program and reports a
    # healthy hook as broken.
    guard, run = _launcher()
    if os.name == "nt":
        return codex_windows_command(guard, run, script, "emit", marker)
    return '[ ! -x "{g}" ] || [ ! -f "{s}" ] || {r} "{s}" emit # {m}'.format(
        g=guard, r=_posix_run(guard, run), s=script, m=marker)


def _claude(cfg):
    """A missing harness settings file is a fresh machine, not an error: install creates it.
    A present-but-broken one stops with a sentence -- these are the human verbs, and a raw
    traceback out of a diagnostic teaches its reader nothing."""
    p = Path(os.path.expanduser(hooks_path(cfg)))
    if not p.exists():
        return p, {}
    try:
        s = json.loads(p.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        sys.exit("your harness settings file {} is not valid JSON ({}).\n"
                 "Fix it, then run this again.".format(p, e))
    def _bad_shape():
        sys.exit("your harness settings file {} is not shaped right (the top level, `hooks`, "
                 "each event's list, and every entry in it must be shaped the way the "
                 "harness writes them).\nFix it, then run this again.".format(p))
    if not isinstance(s, dict):
        _bad_shape()
    if "hooks" in s:
        # Validated to the depth the code actually iterates: a guard that stops one level
        # short trades the friendly sentence for a traceback on the very next line. Keyed
        # on PRESENCE, not None-ness -- an explicit `"hooks": null` is present, wrong, and
        # must be told apart from the key simply not being there yet.
        h = s["hooks"]
        if not isinstance(h, dict):
            _bad_shape()
        for v in h.values():
            if not isinstance(v, list) or any(not isinstance(e, dict) for e in v):
                _bad_shape()
            for e in v:
                if "hooks" in e:
                    inner = e["hooks"]
                    if not isinstance(inner, list) or any(not isinstance(hk, dict)
                                                          for hk in inner):
                        _bad_shape()
    return p, s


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


def _is_ours(command, marker) -> bool:
    """Is this hook entry OURS? Matched as the trailing marker comment -- the command's last
    two tokens are `#` and the marker -- never a substring. A bare substring test means a
    marker that reads like ordinary English silently claims somebody else's hook whose
    command merely mentions the same words, and install then deletes it as a stale copy of
    itself. Tokens rather than a tail-match, because a `##`-prefixed lookalike is not ours.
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


def _entry_legacy(entry, needles) -> bool:
    """Legacy detection stays a SUBSTRING match on purpose: `legacy_markers` names older
    deliveries to REPLACE, and their commands predate the trailing-marker convention."""
    needles = [n for n in needles if n]
    return any(n in h.get("command", "") for h in entry.get("hooks", []) for n in needles)


def _account(cfg, path, verb):
    """Declare a privileged write to the harness settings, so any change-auditor this
    install runs does not read ordinary work as an unexplained change. The recorder is a
    Python script, called as `record --path <file> --tool <name> --verb <verb>`; empty or
    absent means nothing is called."""
    rec = cfg.get("audit_recorder")
    if not rec:
        return
    rec = os.path.expanduser(rec)
    if not os.path.isfile(rec):
        return
    try:
        subprocess.run([sys.executable, rec, "record", "--path", str(path),
                        "--tool", 'jaredrhod_boot_sequence', "--verb", verb],
                       capture_output=True, timeout=20)
    except Exception:
        pass



def codex_compact_wiring(cfg, settings, install=False):
    if harness(cfg) != "codex":
        return 0
    marker = "-".join((cfg.get("hook_marker") or "boot-sequence").split()) or "boot-sequence"
    hooks = settings.get("hooks", {})
    previous = hooks.get("PostCompact", [])
    kept, removed = [], 0
    for entry in previous:
        existing = entry.get("hooks", [])
        remaining = [h for h in existing if not _is_ours(h.get("command", ""), marker)]
        removed += len(existing) - len(remaining)
        if remaining or not existing:
            kept.append(dict(entry, hooks=remaining) if "hooks" in entry else entry)
    if install:
        for entry in hooks.get("SessionStart", []):
            owned = [h for h in entry.get("hooks", []) if _is_ours(h.get("command", ""), marker)]
            if owned:
                entry["matcher"] = "^(startup|resume|clear|compact)$"
    if previous or kept:
        hooks["PostCompact"] = kept
    return removed

def cmd_install(cfg) -> int:
    # A FRESH COPY HAS ONLY THE EXAMPLE, and `emit` refuses to run off it -- so installing
    # without a live settings file would wire a hook that never fires while everything
    # reports wired. Install creates the live file from the example and says so; editing
    # that copy is how customising starts, and nothing ever writes to the example itself.
    live = Path(os.environ.get("SKILL_LIVE_DIR") or HERE) / "jaredrhod_boot_sequence_settings.json"
    if not live.is_file():
        ex = live.with_name("jaredrhod_boot_sequence_settings.example.json")
        if ex.is_file():
            try:
                shutil.copy2(ex, live)
                print("created live settings from the example: {}".format(live))
                print("edit that file to make the sequence yours; sequence changes need "
                      "no reinstall.")
            except OSError as e:
                print("NOTE: could not create the live settings file ({}); the example's "
                      "defaults stay in force.".format(e))
    p, s = _claude(cfg)
    entries = s.setdefault("hooks", {}).setdefault("SessionStart", [])
    marker = "-".join((cfg.get("hook_marker") or "boot-sequence").split()) or "boot-sequence"
    mine = {"hooks": [native_handler(cfg, hook_cmd(cfg))]}
    legacy = [n for n in _lst(cfg, "legacy_markers") if n]

    backed_up = p.exists()
    if backed_up:
        shutil.copy2(p, str(p) + ".bak-boot-sequence")
        # named BEFORE the risky write, so a failure mid-write still told the user
        # where their recovery copy is
        print("backup: {}.bak-boot-sequence".format(p))
    else:
        print("backup: none -- there was no earlier settings file")
    # Replace IN PLACE so hook ORDER survives: this block references what a later hook prints.
    # A whole entry is replaced only when EVERY hook in it is ours or a declared legacy
    # delivery; an entry where one of those sits BESIDE somebody else's hook keeps theirs
    # and loses only ours -- co-tenants are never collateral.
    def hook_gone(h):
        c = h.get("command", "")
        return _is_ours(c, marker) or any(n in c for n in legacy)

    replaceable = lambda e: bool(e.get("hooks")) and all(hook_gone(h) for h in e.get("hooks", []))
    at, kept, removed, removed_cmds = None, [], 0, []
    for e in entries:
        if replaceable(e):
            removed += 1
            removed_cmds += [h.get("command", "") for h in e.get("hooks", [])]
            if at is None:
                at = len(kept)
            continue
        had = e.get("hooks", [])
        hks = [h for h in had if not hook_gone(h)]
        if len(hks) != len(had):
            removed_cmds += [h.get("command", "") for h in had if hook_gone(h)]
            removed += 1          # this entry was touched, even though it survives
            e = dict(e)
            e["hooks"] = hks
        if e.get("hooks") or not had:
            kept.append(e)
    removed_hooks = len(removed_cmds)
    kept.insert(at if at is not None else len(kept), mine)
    s["hooks"]["SessionStart"] = kept

    p.parent.mkdir(parents=True, exist_ok=True)
    codex_compact_wiring(cfg, s, install=True)
    _settings_write(p, s, "boot-sequence")
    _account(cfg, p, "install")
    if os.environ.get("SKILL_LIVE_DIR"):
        print("NOTE: SKILL_LIVE_DIR is set for this install; the WIRED hook reads its "
              "settings beside the script ({}) unless the variable is exported for every "
              "session too.".format(HERE))
    print("installed at SessionStart position {} of {}".format(
        (at if at is not None else len(kept) - 1) + 1, len(kept)))
    if removed_hooks:
        # No legacy-marker parenthetical here: a routine re-install replaces only its own
        # hook, and naming uninvolved markers reads as if they claimed something. The
        # removed: lines below name every command that actually went.
        print("replaced {} earlier hook(s) across {} entry/entries".format(
            removed_hooks, removed))
        # NAME what was removed: a broad legacy marker can claim a third-party hook, and
        # a count alone would hide whose it was.
        for c in removed_cmds:
            print("  removed: {}".format(c[:70] + ("..." if len(c) > 70 else "")))
    print("the wired command carries this folder's path; if you move the folder, run "
          "`install` again from its new home")
    return 0


def cmd_uninstall(cfg) -> int:
    p, s = _claude(cfg)
    marker = "-".join((cfg.get("hook_marker") or "boot-sequence").split()) or "boot-sequence"
    entries = s.get("hooks", {}).get("SessionStart", [])
    kept, removed = [], codex_compact_wiring(cfg, s)
    for e in entries:
        had = e.get("hooks", [])
        hks = [h for h in had if not _is_ours(h.get("command", ""), marker)]
        removed += len(had) - len(hks)
        if len(hks) != len(had):
            e = dict(e)
            e["hooks"] = hks
        if e.get("hooks") or not had:
            kept.append(e)
    if not removed:
        print("not installed; nothing changed")
        return 0
    if p.is_file():
        shutil.copy2(p, str(p) + ".bak-boot-sequence-uninstall")
        print("backup: {}.bak-boot-sequence-uninstall".format(p))
    s["hooks"]["SessionStart"] = kept
    _settings_write(p, s, "boot-sequence")
    _account(cfg, p, "uninstall")
    print("uninstalled. NOTE: the startup sequence is now delivered by nothing.")
    return 0



def _cmd_runnable(command: str):
    """None when the wired hook command can actually run here, else what is wrong.

    Checks the two halves a registered-but-dead hook fails on: the interpreter has to
    resolve (a bare name on PATH, or an absolute file that exists) and the script it is
    handed has to be on disk. Nothing else in this program ever says so -- a hook whose
    interpreter is missing is registered, reported wired, and silently never fires."""
    if command.startswith("if (!(Test-Path -LiteralPath "):
        paths = re.findall(r"Test-Path -LiteralPath '((?:[^']|'')*)'", command)
        return None if len(paths) == 2 and all(Path(p.replace("''", "'")).is_file() for p in paths) else "native hook interpreter or script is missing"
    import re as _re
    import shlex as _shlex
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
    head = _re.sub(r'^\s*(?:\[\s+!\s+-[fx]\s+"[^"]*"\s+\]\s+\|\|\s+|if\s+exist\s+"[^"]*"\s+)+',
                   "", line[0])
    # The marker is ONE trailing token, so strip only that -- an unanchored ` # ` also
    # fires inside a quoted script path (a folder named with space-hash-space), which
    # leaves the quote unbalanced and condemns a hook that runs perfectly well.
    head = _re.sub(r"\s#\s\S+\s*$", "", head)
    try:
        parts = _shlex.split(head, posix=(os.name != "nt"))
    except ValueError as e:
        return "the command does not parse ({})".format(e)
    if not parts:
        return "empty command"
    interp = parts[0].strip('"')
    if os.sep in interp or (os.altsep and os.altsep in interp):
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


def _greets(cfg, body) -> bool:
    """Does this block ASK FOR a greeting anywhere in its text?

    A SETTING, because the words are the owner's: matching one hardcoded phrase tells
    every downloader who greets differently that their sequence does not greet, which is
    a verdict the card promises and the code would not actually be making.

    The default stays a PRECISE phrase rather than a loose one: matching the bare
    word "greet" reads a block that says DO NOT greet as a greeting."""
    import re as _re
    pat = cfg.get("greeting_marker") or r"welcome line"
    try:
        return bool(_re.search(pat, body, _re.I))
    except _re.error:
        # a marker that does not compile must not silently zero the whole column;
        # fall back to the built-in phrase
        return bool(_re.search(r"welcome line", body, _re.I))


def codex_compact_ok(cfg, settings, marker):
    if harness(cfg) != "codex":
        return True
    hooks = settings.get("hooks", {})
    starts = [entry for entry in hooks.get("SessionStart", [])
              if any(_is_ours(h.get("command", ""), marker) for h in entry.get("hooks", []))]
    obsolete = any(_is_ours(h.get("command", ""), marker)
                   for entry in hooks.get("PostCompact", []) for h in entry.get("hooks", []))
    return bool(starts) and not obsolete and all(
        entry.get("matcher") == "^(startup|resume|clear|compact)$" for entry in starts)


def cmd_doctor(cfg) -> int:
    p, s = _claude(cfg)
    # Named because `claude_settings` is configurable: a wired:NO with no filename leaves
    # the reader guessing WHICH file was searched.
    print("harness settings : {}".format(p))
    marker = "-".join((cfg.get("hook_marker") or "boot-sequence").split()) or "boot-sequence"
    entries = s.get("hooks", {}).get("SessionStart", [])
    has_ours = lambda e: any(_is_ours(h.get("command", ""), marker) for h in e.get("hooks", []))
    pos = next((i + 1 for i, e in enumerate(entries) if has_ours(e)), None)
    # A legacy value that happens to be a substring of OUR OWN command must not report
    # this hook as its own stale predecessor forever.
    legacy_wired = [i + 1 for i, e in enumerate(entries)
                    if _entry_legacy(e, _lst(cfg, "legacy_markers")) and not has_ours(e)]
    print("wired            : {}".format("YES, SessionStart position {} of {}".format(pos, len(entries))
                                         if pos else "NO"))
    print("legacy wired     : {}".format(legacy_wired or "none"))
    on_example = bool(SETTINGS_IN_FORCE) and SETTINGS_IN_FORCE[0].name.endswith(".example.json")
    if SETTINGS_IN_FORCE:
        _f = SETTINGS_IN_FORCE[0]
        print("settings in force: {}{}".format(
            _f.name, "  <- THE EXAMPLE, not your live file" if on_example else ""))
    if on_example:
        print("                   `emit` REFUSES to run off the example, so the wired hook")
        print("                   cannot fire. Run `install` -- it creates the live file.")
    cmds = [h.get("command", "") for e in entries for h in e.get("hooks", [])
            if _is_ours(h.get("command", ""), marker)]
    prob = _cmd_runnable(cmds[0]) if cmds else None
    print("wired command    : {}".format((prob or "runnable") if cmds else "(not wired)"))
    # A runnable command can still be stale. Compare it with what install writes now.
    stale = []
    if cmds:
        want = hook_cmd(cfg)
        stale = [c for c in cmds if c.strip() != want.strip()]
        print("wired is CURRENT : {}".format(
            "no -- re-run `install`; the wired command is not what install writes today"
            if stale else "yes"))

    if cmds:
        import re as _re
        # Double-quoted as the Unix form writes it, or single-quoted with a doubled apostrophe as
        # the Windows form does.
        _m = _re.search(r'''"([^"]+?\.py)"|'((?:[^']|'')+?\.py)'(?!')''', cmds[0])
        if _m:
            _wired = _m.group(1) or _m.group(2).replace("''", "'")
            # Two copies of this folder can exist (the download and the installed one);
            # naming the script the HOOK actually runs is what tells them apart.
            print("wired script     : {}".format(_wired))
            _own = str(Path(HERE) / "boot_sequence.py")
            if os.path.realpath(_wired) != os.path.realpath(_own):
                print("                   -> a DIFFERENT copy than the one running this "
                      "doctor ({}) -- every setting shown here is this copy's; the hook "
                      "reads its own".format(_own))
    # A SessionStart hook that runs THIS script under a marker that is not ours is a
    # renamed hook_marker's orphan: it fires (doubling the delivery) while reading as
    # foreign. The remedy is the card's -- uninstall under the old marker, or list it
    # in legacy_markers so the next install replaces it.
    orphan = [h.get("command", "") for e in entries for h in e.get("hooks", [])
              if "boot_sequence.py" in h.get("command", "")
              and not _is_ours(h.get("command", ""), marker)]
    if orphan:
        print("ORPHANED entry    : {} hook(s) run this script under a DIFFERENT marker "
              "(a renamed hook_marker?) -- the delivery is doubled until it is removed"
              .format(len(orphan)))
    # through _lst, the same read the delivery gate uses -- a bare-string hand edit is
    # tolerated at fire time, so the diagnostic must neither spell it per character nor
    # traceback concatenating it
    print("fires in         : {}".format(_lst(cfg, "only_in_dirs")
                                         or "everywhere (every session on this machine)"))
    print("NEVER fires in   : {}".format(_lst(cfg, "never_in_dirs") or "nothing excluded"))
    # A scoped directory that does not exist can never match a session's cwd, so a typo in
    # either list silently kills (or fails to exclude) delivery with nothing saying so.
    bad_scope = [d for d in _lst(cfg, "only_in_dirs") + _lst(cfg, "never_in_dirs")
                 if d and not Path(os.path.expanduser(d)).is_dir()]
    if bad_scope:
        print("scope dirs absent: {}".format(", ".join(bad_scope)))
    fp = Path(os.path.expanduser(cfg.get("flags_path"))) if cfg.get("flags_path") else None
    _fon = cfg.get("flags_on") or []
    _fsrc = ", ".join(_fon) if _fon else "(no sources configured)"
    # The PROBE is one real source; the joined display string is never a member of
    # flags_on, and probing with it hardwired `now=` to False on every multi-source
    # config -- the shipped default included.
    _fprobe = _fon[0] if _fon else ""
    print("attention note   : {}".format(
        "{}  exists={}  delivers on {} now={}".format(fp, fp.is_file(), _fsrc,
                                                      bool(_flags(cfg, _fprobe)))
        if fp else "(none configured)"))
    _seq = cfg.get("sequence") or {}
    if not isinstance(_seq, dict):
        # the likeliest broken edit stays a sentence, never a traceback out of the
        # diagnostic -- the same law the settings reader states
        print("sequence         : WRONG TYPE ({}) -- a map of source to lines"
              .format(type(_seq).__name__))
        _seq = {}
    print("sequence blocks  :")
    for k, v in sorted(_seq.items()):
        # judged the way `emit` delivers it: a bare string is one line, never a
        # per-character join that miscounts and inverts the greets column
        if isinstance(v, str):
            v = [v]
        if not isinstance(v, list):
            print("  {:8s} WRONG TYPE ({}) -- a list of lines".format(k, type(v).__name__))
            continue
        body = "\n".join(str(x) for x in v)
        print("  {:8s} {:3d} lines  ~{:4d} tokens  greets={}".format(
            k, len(v), len(body) // 4, "YES" if _greets(cfg, body) else "no"))
    # A source with no block delivers NOTHING, silently -- the one failure the card
    # warns about, so the diagnostic says it out loud. `fork` is real: the harness's own
    # hook schema lists five SessionStart sources, and --fork-session ships in the CLI.
    missing_src = sorted({"startup", "clear", "compact", "resume", "fork"}
                         - set(_seq.keys()))
    if missing_src:
        print("sources with NO block (nothing delivered there): {}".format(
            ", ".join(missing_src)))
    if not on_example:
        try:
            ex_f = (Path(os.environ.get("SKILL_LIVE_DIR") or HERE)
                    / "jaredrhod_boot_sequence_settings.example.json")
            ex = json.loads(ex_f.read_text(encoding="utf-8-sig"))
            if cfg.get("sequence") == ex.get("sequence"):
                print("NOTE             : the sequence is still the example's generic text --")
                print("                   edit your live settings to make it yours.")
        except Exception:
            pass
    post_ok = codex_compact_ok(cfg, s, marker)
    if not post_ok:
        print("SessionStart compact delivery is missing or stale; run install again.")
    return 0 if post_ok and pos and not on_example and not (cmds and prob) and not bad_scope \
        and not stale and not legacy_wired and not orphan else 1


# --------------------------------------------------------------------------- the suite
#
# EVERY CASE RUNS AGAINST A THROWAWAY SETTINGS FILE IN A TEMP FOLDER, never this machine's.
# That is what makes it prove the SKILL: a suite needing a particular settings file, a real
# attention note or a particular directory proves only that the machine it ran on has those
# things, and it fails on every other one. `SKILL_LIVE_DIR` is the seam that allows it.
#
# WHAT IT AIMS AT: the laws on the card, because those are the promises. Each source gets
# its own text; a missing key is silent; the attention note rides FIRST and stays quiet when
# it has nothing; scope excludes before it includes; and emit FAILS OPEN on everything --
# garbage input, a broken settings file, a missing key -- because a SessionStart hook that
# crashes damages every session on the machine.

def _t_box():
    import tempfile
    return tempfile.mkdtemp(prefix="bootseq-t-")


def _t_cfg(box, **over):
    cfg = {"sequence": {"startup": ["START HERE"], "compact": ["PICK IT UP"]},
           "claude_settings": str(Path(box) / "settings.json"),
           "hook_marker": "t-boot", "legacy_markers": [],
           "only_in_dirs": [], "never_in_dirs": [],
           "flags_path": "", "flags_on": ["startup"], "flags_trigger": "^<!--",
           "greeting_marker": "welcome"}
    cfg.update(over)
    (Path(box) / "jaredrhod_boot_sequence_settings.json").write_text(
        json.dumps(cfg), encoding="utf-8")
    return cfg


def _t_emit(box, payload):
    """Run `emit` the way the harness does: a JSON payload on stdin, output captured."""
    env = dict(os.environ, SKILL_LIVE_DIR=str(box))
    r = subprocess.run([sys.executable, str(HERE / "boot_sequence.py"), "emit"],
                       input=payload, capture_output=True, text=True, env=env, timeout=60)
    return r.returncode, r.stdout, r.stderr


def run_tests() -> int:
    import shutil
    cases, failures = [], []

    def case(name):
        def deco(fn):
            cases.append((name, fn))
            return fn
        return deco

    @case("each source gets its OWN text, and they differ")
    def _(box):
        _t_cfg(box)
        _, a, _e = _t_emit(box, '{"source":"startup"}')
        _, b, _e = _t_emit(box, '{"source":"compact"}')
        assert "START HERE" in a, a
        assert "PICK IT UP" in b, b
        assert a != b, "startup and compact delivered the same block"

    @case("a source with NO key in the sequence is silent, not a crash")
    def _(box):
        _t_cfg(box)
        code, out, err = _t_emit(box, '{"source":"resume"}')
        assert code == 0, err
        assert out == "", out

    @case("emit FAILS OPEN on garbage stdin")
    def _(box):
        _t_cfg(box)
        code, out, err = _t_emit(box, "not json at all {{{")
        assert code == 0, err
        assert "Traceback" not in err, err

    @case("emit FAILS OPEN on empty stdin")
    def _(box):
        _t_cfg(box)
        code, out, err = _t_emit(box, "")
        assert code == 0, err
        assert "Traceback" not in err, err

    @case("a MALFORMED settings file costs a silent boot, never a crashed one")
    def _(box):
        (Path(box) / "jaredrhod_boot_sequence_settings.json").write_text(
            "{ this is not json", encoding="utf-8")
        code, out, err = _t_emit(box, '{"source":"startup"}')
        assert code == 0, err
        assert "Traceback" not in err, err

    @case("emit REFUSES to run off the shipped example")
    def _(box):
        # only an example present, exactly as a fresh download leaves it
        (Path(box) / "jaredrhod_boot_sequence_settings.example.json").write_text(
            json.dumps({"sequence": {"startup": ["FROM THE EXAMPLE"]}}), encoding="utf-8")
        code, out, err = _t_emit(box, '{"source":"startup"}')
        assert code == 0, err
        assert out == "", "it emitted off the example: " + out

    @case("never_in_dirs BEATS only_in_dirs, because the exclusions sit inside the root")
    def _(box):
        root = Path(box) / "agent"
        (root / "show").mkdir(parents=True)
        _t_cfg(box, only_in_dirs=[str(root)], never_in_dirs=[str(root / "show")])
        _, inside, _e = _t_emit(box, json.dumps({"source": "startup", "cwd": str(root)}))
        _, excl, _e = _t_emit(box, json.dumps({"source": "startup", "cwd": str(root / "show")}))
        assert "START HERE" in inside, inside
        assert excl == "", "an excluded subfolder still received the sequence: " + excl

    @case("a session outside only_in_dirs gets NOTHING, and that missing greeting is the tell")
    def _(box):
        root = Path(box) / "agent"
        root.mkdir(parents=True)
        other = Path(box) / "elsewhere"
        other.mkdir()
        _t_cfg(box, only_in_dirs=[str(root)])
        _, out, _e = _t_emit(box, json.dumps({"source": "startup", "cwd": str(other)}))
        assert out == "", out

    @case("the attention note rides FIRST, ahead of the sequence")
    def _(box):
        note = Path(box) / "flags.md"
        note.write_text("<!-- live -->\nSOMETHING NEEDS YOU\n", encoding="utf-8")
        _t_cfg(box, flags_path=str(note))
        _, out, _e = _t_emit(box, '{"source":"startup"}')
        assert "SOMETHING NEEDS YOU" in out, out
        assert out.index("SOMETHING NEEDS YOU") < out.index("START HERE"), \
            "the sequence came before the attention note"

    @case("a note with NO trigger marker is silent -- nobody is charged to be told all is well")
    def _(box):
        note = Path(box) / "flags.md"
        note.write_text("# Flags\n\nnothing live here\n", encoding="utf-8")
        _t_cfg(box, flags_path=str(note))
        _, out, _e = _t_emit(box, '{"source":"startup"}')
        assert "nothing live here" not in out, out
        assert "START HERE" in out, "the sequence itself went missing"

    @case("a source not in flags_on never carries the note")
    def _(box):
        note = Path(box) / "flags.md"
        note.write_text("<!-- live -->\nSOMETHING NEEDS YOU\n", encoding="utf-8")
        _t_cfg(box, flags_path=str(note), flags_on=["startup"])
        _, out, _e = _t_emit(box, '{"source":"compact"}')
        assert "SOMETHING NEEDS YOU" not in out, out

    @case("a BROKEN trigger pattern falls back rather than silencing the note")
    def _(box):
        note = Path(box) / "flags.md"
        note.write_text("<!-- live -->\nSOMETHING NEEDS YOU\n", encoding="utf-8")
        _t_cfg(box, flags_path=str(note), flags_trigger="[unclosed")
        _, out, _e = _t_emit(box, '{"source":"startup"}')
        assert "SOMETHING NEEDS YOU" in out, "a bad pattern silenced the human's one surface"

    @case("a sequence hand-edited to a bare STRING is one line, never one letter per line")
    def _(box):
        _t_cfg(box, sequence={"startup": "A WHOLE LINE"})
        _, out, _e = _t_emit(box, '{"source":"startup"}')
        assert "A WHOLE LINE" in out, out
        assert "\nA\n" not in out, "the string was split per character"

    @case("a sequence of the WRONG SHAPE emits nothing rather than its own key names")
    def _(box):
        _t_cfg(box, sequence={"startup": {"a": "b"}})
        code, out, _e = _t_emit(box, '{"source":"startup"}')
        assert code == 0
        assert "a" not in out and "b" not in out, out

    for name, fn in cases:
        box = _t_box()
        try:
            note = fn(box)
            print("  ok    {}{}".format(name, "" if not note else "  -- " + note))
        except AssertionError as e:
            failures.append((name, str(e)))
            print("  FAIL  {}\n          {}".format(name, e))
        except Exception as e:
            failures.append((name, repr(e)))
            print("  ERROR {}\n          {!r}".format(name, e))
        finally:
            shutil.rmtree(box, ignore_errors=True)

    print("\n{}/{} passed".format(len(cases) - len(failures), len(cases)))
    return 1 if failures else 0


def main():
    # Windows pipes encode with the console codepage, not UTF-8; replacement beats a
    # traceback at a stranger. The terminal case is unaffected.
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = sys.argv[1:]
    verbs = {"emit": cmd_emit, "install": cmd_install, "uninstall": cmd_uninstall,
             "doctor": cmd_doctor, "test": None}
    if not args or args[0] not in verbs:
        print("usage: boot_sequence.py emit|install|uninstall|doctor|test")
        return 2
    if args[0] == "test":
        return run_tests()
    # The fail-open law covers EVERYTHING on the hook path, the settings read included:
    # a malformed settings file must cost a silent boot, never a crashed one. The human
    # verbs stop with a sentence instead -- a diagnostic that dies in a traceback on the
    # likeliest user error (a broken edit to the live settings) diagnoses nothing.
    try:
        cfg = settings()
    except Exception as e:
        if args[0] == "emit":
            return 0
        f = SETTINGS_IN_FORCE[0] if SETTINGS_IN_FORCE else "the settings file"
        print("cannot read this skill's settings ({}): {}\nFix that file -- or, if it is "
              "the live `jaredrhod_boot_sequence_settings.json`, deleting it falls back to "
              "the example -- then run this again.".format(f, e))
        return 2
    return verbs[args[0]](cfg)


if __name__ == "__main__":
    sys.exit(main())
