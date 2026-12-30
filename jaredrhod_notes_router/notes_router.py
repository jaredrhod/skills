#!/usr/bin/env python3
"""USE WHEN a question is about a business, a person, a past decision, or anything the notes would already know. Load before answering from memory, because the notes are the memory and this routes you to the folder that holds it."""

import json
import os
import re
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
    f = live / "jaredrhod_notes_router_settings.json"
    if not f.is_file():
        f = live / "jaredrhod_notes_router_settings.example.json"
    SETTINGS_IN_FORCE.append(f)
    if not f.is_file():
        raise FileNotFoundError(
            "no settings file beside {} -- the shipped example is missing too; restore "
            "the folder from the download".format(live))
    s = json.loads(f.read_text(encoding="utf-8-sig"))
    # A broken edit that stays valid JSON is the likeliest user error, and the shape it
    # produces must be a sentence, never a traceback deeper in. The hook path catches
    # this like everything else and stays silent.
    if not isinstance(s, dict):
        raise ValueError("{} is valid JSON but not a JSON object".format(f.name))
    if s.get("harness") not in (None, "", "claude-code", "codex"):
        raise ValueError("harness must be claude-code")
    return s



def val(cfg, key, default=None):
    """A settings value, treating an UNFILLED EXAMPLE PLACEHOLDER as absent.

    The example ships `REPLACE_ME` markers so a downloader can see what each key is for. A
    marker that survives into the code is not a value: used as a path it points nowhere, and
    the failure surfaces as a crash or a silent miss rather than a sentence."""
    v = cfg.get(key)
    if isinstance(v, str) and v.strip().startswith("REPLACE_ME"):
        v = None
    return default if (v is None or v == "") else v


def _settings_write(p, s, tag):
    """The harness settings write, hardened four ways: onto the REAL file behind any
    symlink (a dotfiles user's settings.json is routinely a link, and os.replace onto the
    link severs it); atomic via a pid-unique sibling; the file's own mode preserved (that
    file can carry env secrets at 0600); non-ASCII kept as typed so a git-tracked file
    does not churn every accented line.

    A write that CANNOT happen stops with a sentence and leaves no litter: the original
    file is untouched either way, and every other failure in this program says what went
    wrong rather than printing a stack trace at a stranger."""
    dst = os.path.realpath(str(p))
    tmp = "{}.tmp-{}-{}".format(dst, tag, os.getpid())
    try:
        # Born private: the file being replaced can hold secrets, and a copy that only gets its
        # mode afterwards is readable by anybody for that moment.
        os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        Path(tmp).write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
        if os.path.exists(dst):
            try:
                os.chmod(tmp, os.stat(dst).st_mode & 0o7777)
            except OSError:
                pass
        os.replace(tmp, dst)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        sys.exit("could not write your harness settings file {} ({}).\nNothing was "
                 "changed. Fix that, then run this again.".format(dst, e))


def off(cfg) -> bool:
    default = os.path.join("~", "." + str(val(cfg, "agent", "agent")) + "_notes_router_off")
    return Path(os.path.expanduser(str(val(cfg, "killswitch", default)))).exists()


def _idx_names(cfg):
    """The `index_names` list, tolerating the wrong type: a bare string becomes a
    one-entry list (a user who drops the brackets still gets their pattern honoured,
    instead of a silent fall-back that then blames folders which are already correct),
    and anything else falls back to the built-ins. `doctor` names the wrong type."""
    v = val(cfg, "index_names", None)
    if isinstance(v, str) and v.strip():
        return [v]
    if isinstance(v, list) and v:
        return v
    return ["{name}.md", "{folder}.md", "index.md", "README.md"]


def _dir_list(cfg, key):
    """A scope list, tolerating the wrong type: a bare string becomes a one-entry list
    rather than being iterated per character into nonsense directories. EMPTY entries are
    dropped -- realpath("") is the hook process's own working directory, so a stray ""
    would silently make delivery depend on where the process happened to run, while the
    diagnostic reported the list as unscoped."""
    v = cfg.get(key, [])
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [x for x in v if isinstance(x, str) and x.strip()]


def in_scope(cfg, cwd) -> bool:
    cwd = os.path.realpath(cwd or os.getcwd())

    def under(d):
        if cwd == d or cwd.startswith(d + os.sep):
            return True
        # Case-insensitive filesystems (macOS, Windows) treat two spellings of a folder
        # that differ only in letter case as ONE folder; a string prefix does not.
        # samefile answers with the disk's own truth, so a case-typo'd scope entry still
        # governs the folder it names.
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

    for d in _dir_list(cfg, "never_in_dirs"):
        if under(os.path.realpath(os.path.expanduser(d))):
            return False
    only = _dir_list(cfg, "only_in_dirs")
    return True if not only else any(under(os.path.realpath(os.path.expanduser(d))) for d in only)


# ---------------------------------------------------------------- the routing

def _fold(s):
    """Case- and punctuation-free form of a filename, used ONLY by the fallback comparison
    below. `Field Notes.md`, `field-notes.md` and `field_notes.md` all fold together."""
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def index_note(cfg, folder):
    """A folder's own index note is the SECOND HOP, and it is why this routes to folders
    rather than notes. Nobody can write patterns for hundreds of notes; an index already
    maps a folder to its contents, so this points at the folder and lets the index do the
    rest. That scales to any notes-tree size because hop two is data on disk.

    WHAT COUNTS AS AN INDEX IS A SETTING, because the convention is not universal: some
    trees name it after the folder, others use `index.md` or `README.md`. `index_names`
    holds the candidates, `{folder}` being the folder's own name, `{name}` that name with
    any leading `01 - ` ordering prefix removed, and `{num}` that ordering number on its
    own (empty when the folder has none). `{num}` is what makes a convention built on the
    ORDERING NUMBER expressible at all -- without it a tree whose index notes are called
    `01 Index - Marketing.md` has no writable pattern and a permanently dead second hop.
    Hardcoding one house's convention leaves everyone else in that same position."""
    root = Path(os.path.expanduser(str(val(cfg, "notes_root", "~/notes"))))
    # THE ORDERING PREFIX IS NOT ALWAYS `01 - `. `01. `, `01_`, `01) ` and a bare `01 `
    # are all in use. A prefix this fails to recognise leaves `{name}` holding the number
    # and `{num}` empty, which silently breaks every pattern built on either.
    _ord = re.match(r"^(\d+)(?:\s*[-._)\]]\s*|\s+)", folder)
    num = _ord.group(1) if _ord else ""
    name = folder[_ord.end():].strip() if _ord else folder.strip()

    leaves = []
    for pattern in _idx_names(cfg):
        try:
            leaf = str(pattern).format(folder=folder, name=name, num=num)
        except (KeyError, IndexError, ValueError, AttributeError, TypeError):
            continue          # a typo'd pattern skips this candidate; doctor names it
        # An absolute entry can never be a folder's own index -- joined below it would
        # REPLACE the root and the relative_to would throw. A `..` walks OUT of the folder
        # the route claims to be about, so the nudge would present an outside file as that
        # folder's index. A non-string entry names nothing. Doctor names all three.
        if (not isinstance(pattern, str) or Path(leaf).is_absolute()
                or ".." in Path(leaf).parts):
            continue
        leaves.append(leaf)

    # THE FOLDER'S OWN FILE LIST IS THE AUTHORITY, never `is_file()` on a constructed name.
    # A case-insensitive filesystem answers yes to a spelling that is not on disk, so the
    # nudge then names a file the agent cannot open -- and the same tree answers no on a
    # case-sensitive one. Comparing against real entries makes every platform agree.
    try:
        entries = sorted(p.name for p in (root / folder).iterdir() if p.is_file())
    except OSError:
        entries = []
    exact = set(entries)

    def _nested(leaf):
        return "/" in leaf or os.sep in leaf

    # PASS ONE -- the name spelled exactly as the pattern produces it. This always wins,
    # so any tree that resolves today resolves to the same file after this change.
    for leaf in leaves:
        if _nested(leaf):
            cand = root / folder / leaf
            if cand.is_file():
                try:
                    # relative to the FOLDER, not just the basename, so a pattern carrying
                    # a subfolder still names a path that exists
                    return "{}/{}".format(folder, cand.relative_to(root / folder))
                except ValueError:
                    continue
        elif leaf in exact:
            return "{}/{}".format(folder, leaf)

    # PASS TWO -- reached ONLY when nothing matched, so it can rescue a dead second hop
    # and can never redirect a working one. People spell an index note in cases and
    # separators their folder name does not use: `field-notes.md` beside a `Field Notes`
    # folder, a lowercased one, a snake_cased one. No set of placeholders covers that
    # combinatorially, so the comparison folds case and punctuation instead of growing.
    folded = {}
    for e in entries:
        folded.setdefault(_fold(e), e)     # entries are sorted, so the pick is stable
    for leaf in leaves:
        if _nested(leaf):
            continue                       # a nested leaf is a path, not a filename
        real = folded.get(_fold(leaf))
        if real:
            return "{}/{}".format(folder, real)
    return folder + "/"


def matches(cfg, text):
    """Folders whose subject this question is about.

    TWO conditions, and the second is the whole design. A folder pattern alone fires on
    "run the numbers for today", which is a DO request -- the skill that owns that job owns
    the moment, and a notes nudge there is noise. Noise is how a gate gets switched off. So
    a KNOW marker must also be present: the question has to be asking what is TRUE rather
    than asking for something to HAPPEN.
    """
    if not text:
        return []
    try:
        know = re.search(val(cfg, "know_marker", r"\b(what|why|who|when|which)\b"), text, re.I)
    except (re.error, TypeError):
        return []          # a malformed marker silences the nudge; it never crashes a turn
    if not know:
        return []
    routes = val(cfg, "routes", {})
    if not isinstance(routes, dict):
        return []          # a wrong-typed routes value is dead config; doctor names it
    out = []
    for folder, pattern in routes.items():
        try:
            if re.search(pattern, text, re.I):
                out.append(folder)
        except (re.error, TypeError):
            continue       # a wrong-typed pattern is a dead route; doctor names it
    return out


# ---------------------------------------------------------------- the verbs

def cmd_prompt(cfg) -> int:
    """UserPromptSubmit entry. FAILS OPEN and emits NOTHING unless a route matches, so the
    overwhelming majority of turns cost zero tokens."""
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
        d = json.loads(raw) if raw.strip() else {}
        if off(cfg) or not in_scope(cfg, d.get("cwd")):
            return 0
        hits = matches(cfg, d.get("prompt") or "")
        # A route whose folder is not on disk names nothing a reader can open; nudging at
        # it would put a false statement in the highest-attention slot. `doctor` reports
        # the missing folder loudly -- the hook just declines to lie about it.
        root = Path(os.path.expanduser(str(val(cfg, "notes_root", "~/notes"))))
        hits = [h for h in hits if (root / h).is_dir()]
        if not hits:
            return 0
        # The nudge names ABSOLUTE paths: a relative one only resolves from the notes
        # root, and the session reading the nudge can be anywhere. A route with no index
        # note yet is named as the FOLDER it is, never dressed as a note.
        def _disp(h):
            ix = index_note(cfg, h)
            if ix.endswith("/"):
                return "the folder `{}/` (no index note yet)".format(root.resolve() / h)
            return "`{}`".format(root.resolve() / ix)
        _top = [_disp(h) for h in hits[:3]]
        where = _top[0] if len(_top) == 1 else ", ".join(_top[:-1]) + " and " + _top[-1]
        # The nudge's WORDS are one install's (the `nudge_template` setting, {where}
        # placeholder); the default names only the shape -- and its tail must not praise
        # an index note when every named hit is a bare folder that has none yet.
        _has_ix = any(not index_note(cfg, h).endswith("/") for h in hits[:3])
        _builtin = ("[notes] Your notes already cover this. Read {where} before answering "
                    "from memory -- the folder index is the map to the note." if _has_ix else
                    "[notes] Your notes already cover this. Read {where} before answering "
                    "from memory -- give the folder an index note and this pointer sharpens.")
        template = val(cfg, "nudge_template", _builtin)
        try:
            line = template.format(where=where)
        except (KeyError, IndexError, ValueError, AttributeError, TypeError):
            # A typo'd template (a stray brace, a wrong placeholder) must not mute the
            # router; the built-in line still carries the nudge, and `doctor` names the
            # malformed template.
            line = _builtin.replace("{where}", where)
        # Windows pipes encode with the console codepage, not UTF-8: one em dash in a
        # folder name or template would raise, the fail-open catch would eat it, and the
        # nudge would silently vanish. The same defense the stdin side carries.
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        sys.stdout.write(native_context(cfg, "UserPromptSubmit", line + "\n"))
    except Exception:
        pass
    return 0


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


def _account(cfg, path, verb):
    rec = os.path.expanduser(cfg.get("audit_recorder") or "")
    if not rec or not os.path.isfile(rec):
        return
    try:
        subprocess.run([sys.executable, rec, "record", "--path", str(path),
                        "--tool", "jaredrhod_notes_router", "--verb", verb],
                       capture_output=True, timeout=20)
    except Exception:
        pass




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



def _is_ours(command, marker) -> bool:
    """Is this hook entry OURS? Matched as the trailing marker comment -- the command's
    last two tokens are `#` and the marker -- never a substring. A bare substring test
    means a marker that reads like ordinary English silently claims somebody else's hook
    whose command merely mentions the same words, and install then deletes it as a stale
    copy of itself. The marker is NORMALISED to a single token (whitespace becomes `-`) on
    both the writing and the matching side, because a multi-word marker would otherwise
    never equal its own trailing tokens."""
    marker = "-".join(str(marker or "").split())
    if not marker:
        return False
    for line in str(command).splitlines():
        if line.strip().split()[-2:] == ["#", marker]:
            return True
    return False


def hook_cmd(cfg) -> str:
    # THE MARKER RIDES THE END OF THE COMMAND, never a line of its own. A leading
    # `#` line is a comment only to a Unix shell; a Windows shell reads it as a
    # command and the hook dies before it starts. Trailing, it is a comment in the
    # Unix form and in the Windows form, the two that install writes.
    #
    # THE EXISTENCE GUARDS FAIL OPEN when this folder -- or the pinned interpreter -- is
    # gone. Without them, either absence leaves a failing UserPromptSubmit hook that can
    # block and erase the person's own messages, with the program that could fix it gone.
    # Guarded, both absences are a silent no-op until `uninstall` or a fresh `install`
    # cleans up.
    script = HERE / "notes_router.py"
    # THE GUARD AND THE RUN COMMAND ARE TWO THINGS, and QUOTING THE GUARD IS LOAD-BEARING.
    # `_cmd_runnable` strips the leading guards with a regex that expects a QUOTED path and
    # reads what is left as the interpreter; unquote this and a healthy hook reports broken.
    guard, run = _launcher()
    marker = "-".join(str(val(cfg, "hook_marker", "notes-router") or "").split()) or "notes-router"
    if os.name == "nt":
        return codex_windows_command(guard, run, script, "prompt", marker)
    return '[ ! -x "{g}" ] || [ ! -f "{s}" ] || {r} "{s}" prompt # {m}'.format(
        g=guard, r=_posix_run(guard, run), s=script, m=marker)


def cmd_install(cfg) -> int:
    # A FRESH COPY HAS ONLY THE EXAMPLE. Installing off it wires a hook with only the
    # example route to work with, so install creates the live settings from the example
    # and says what to do next -- writing YOUR routes is what makes the router worth
    # having, and `doctor` names everything still missing.
    live = Path(os.environ.get("SKILL_LIVE_DIR") or HERE) / "jaredrhod_notes_router_settings.json"
    if not live.is_file():
        ex = live.with_name("jaredrhod_notes_router_settings.example.json")
        if ex.is_file():
            shutil.copy2(ex, live)
            print("created live settings from the example: {}".format(live))
            print("point `notes_root` at your notes and write your own `routes` and "
                  "`test_cases` there; `doctor` shows what is missing.")
    if cmd_test(cfg) != 0:
        print("\nREFUSED: the suite does not pass. If the failing cases are the built-in "
              "ones, write `test_cases` for YOUR routes (see the notice above), then "
              "install again.")
        return 1
    p, s = _load_claude(cfg)
    marker = "-".join(str(val(cfg, "hook_marker", "notes-router") or "").split()) or "notes-router"
    entries = s.setdefault("hooks", {}).setdefault("UserPromptSubmit", [])
    kept = []
    for e in entries:
        had = e.get("hooks", [])
        hks = [h for h in had if not _is_ours(h.get("command", ""), marker)]
        if len(hks) != len(had):
            e = dict(e)
            e["hooks"] = hks
        if e.get("hooks") or not had:
            kept.append(e)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        backed_up = p.is_file()      # nothing to back up on a fresh machine
        if backed_up:
            shutil.copy2(p, str(p) + ".bak-notes-router")
    except OSError as e:
        sys.exit("could not prepare {} for writing ({}).\nNothing was changed. Fix that, "
                 "then run this again.".format(p, e))
    s["hooks"]["UserPromptSubmit"] = kept + [{"hooks": [native_handler(cfg, hook_cmd(cfg))]}]
    _settings_write(p, s, "notes-router")
    _account(cfg, p, "install")
    if os.environ.get("SKILL_LIVE_DIR"):
        print("NOTE: SKILL_LIVE_DIR is set for this install; the WIRED hook reads its "
              "settings beside the script ({}) unless the variable is exported for every "
              "session too.".format(HERE))
    print("installed: UserPromptSubmit hook added to {}".format(p))
    print("the wired command carries this folder's path; if you move the folder, run "
          "`install` again from its new home")
    print("backup: {}".format("{}.bak-notes-router".format(p) if backed_up
                              else "none -- there was no earlier settings file"))
    print("run `doctor` for the full picture -- it names anything still missing.")
    return 0


def cmd_uninstall(cfg) -> int:
    p, s = _load_claude(cfg)
    marker = "-".join(str(val(cfg, "hook_marker", "notes-router") or "").split()) or "notes-router"
    entries = s.get("hooks", {}).get("UserPromptSubmit", [])
    kept, removed = [], 0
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
        try:
            shutil.copy2(p, str(p) + ".bak-notes-router-uninstall")
        except OSError as e:
            sys.exit("could not back up {} ({}).\nNothing was changed -- this refuses to "
                     "edit your settings without one.".format(p, e))
        print("backup: {}.bak-notes-router-uninstall".format(p))
    s["hooks"]["UserPromptSubmit"] = kept
    _settings_write(p, s, "notes-router")
    _account(cfg, p, "uninstall")
    print("uninstalled. NOTHING now reminds the agent that the notes hold the answer.")
    return 0


# The suite's cases live in SETTINGS (`test_cases`: [message, [folders]] pairs) because
# they must test THIS install's routes -- fixtures wired to one house's folders would
# fail every downloader's suite, and install refuses on a failing suite. The defaults
# below only prove the mechanics against the example route.
_DEFAULT_CASES = [
    ["what do we know about the example subject", ["01 - Example Folder"]],
    # A DO request must stay SILENT: it belongs to whatever owns that job, and a
    # notes nudge there is noise.
    ["run the example job for today", []],
    ["what time is it", []],
]


# The second hop gets FIXTURE cases, not settings ones, and that difference is deliberate.
# Routing cases must test this install's own routes; index resolution must test the RESOLVER,
# so its cases build their own tree in a temp folder and pass or fail identically on every
# machine. Each line below is a real convention someone keeps their index notes in.
_INDEX_CASES = [
    ("01 - Marketing", "Marketing.md",        "the ordering prefix stripped"),
    ("02 - Sales",     "02 Index - Sales.md", "a literal number in the filename"),
    ("03 - Ops",       "03 - Ops.md",         "the folder name verbatim"),
    ("04 - Legal",     "index.md",            "a fixed filename"),
    ("05 - Docs",      "README.md",           "a fixed filename"),
    ("Field Notes",    "field-notes.md",      "kebab-case, folder is spaced and capitalised"),
    ("Shared Drive",   "shared_drive.md",     "snake_case"),
    ("07 - Money",     "money.md",            "lowercased"),
    ("08. Travel",     "Travel.md",           "a DOT after the ordering number"),
    ("09_Health",      "Health.md",           "an UNDERSCORE after the ordering number"),
    ("10 - Loud",      "LOUD.md",             "uppercased"),
]


def _index_suite() -> int:
    """Prove the second hop against a synthetic tree. Returns the number of failures."""
    import tempfile
    bad = 0
    root = Path(tempfile.mkdtemp()) / "notes"
    try:
        for folder, leaf, _ in _INDEX_CASES:
            (root / folder).mkdir(parents=True)
            (root / folder / leaf).write_text("# index\n", encoding="utf-8")
        # A folder holding an unrelated note must NOT have one claimed as its index.
        (root / "11 - Empty").mkdir(parents=True)
        (root / "11 - Empty" / "some other note.md").write_text("x\n", encoding="utf-8")

        cfg = {"notes_root": str(root),
               "index_names": ["{name}.md", "{folder}.md", "{num} Index - {name}.md",
                               "index.md", "README.md"]}
        for folder, leaf, why in _INDEX_CASES:
            got = index_note(cfg, folder)
            want = "{}/{}".format(folder, leaf)
            if got != want:
                bad += 1
                print("  FAIL  second hop, {}: wanted {!r}, got {!r}".format(why, want, got))
            else:
                print("  ok    second hop, {}".format(why))
        got = index_note(cfg, "11 - Empty")
        if got != "11 - Empty/":
            bad += 1
            print("  FAIL  second hop must claim NOTHING when no index is there, got {!r}".format(got))
        else:
            print("  ok    second hop claims nothing when no index note is there")
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)
    return bad


def cmd_test(cfg) -> int:
    # The second hop is proven first, on fixtures, so a failure there is never confused
    # with a routing case of yours. Both halves count toward one total.
    bad = _index_suite()
    bad += _history_suite()
    bad += _catchup_suite()
    n_index = len(_INDEX_CASES) + 1
    n_hist = 18
    n_catch = 6
    raw_cases = val(cfg, "test_cases", None)
    cases = raw_cases if isinstance(raw_cases, list) and raw_cases else _DEFAULT_CASES
    if cases is _DEFAULT_CASES:
        # A failing built-in case must never read as the user's own: say whose suite runs.
        print("  (no usable `test_cases` of your own -- running the 3 built-in mechanics "
              "cases against the example route; write cases for YOUR routes before install)")
        if raw_cases is not None and not isinstance(raw_cases, list):
            print("  (your `test_cases` value is not a list of [message, [folders]] pairs, "
                  "so it was not used)")
    for case in cases:
        if not (isinstance(case, (list, tuple)) and len(case) == 2
                and isinstance(case[0], str) and isinstance(case[1], list)):
            bad += 1
            print("  FAIL  malformed test case {!r} -- each case is [message, [folders]]".format(case))
            continue
        text, want = case
        got = matches(cfg, text)
        ok = (sorted(got) == sorted(want)) if want else (not got)
        if not ok:
            bad += 1
            print("  FAIL  {!r}\n          wanted {}, got {}".format(text, want or "silence", got or "silence"))
        else:
            print("  ok    {!r}".format(text[:56]))
    total = n_index + n_hist + n_catch + len(cases)
    print("{}/{} passed  ({} second-hop, {} history, {} catch-up fixtures, {} routing cases)"
          .format(total - bad, total, n_index, n_hist, n_catch, len(cases)))
    return 1 if bad else 0



# ---------------------------------------------------------------- the history

# A DATED NOTE IS ONE WHOSE FILENAME CARRIES AN ISO DATE. That is what makes a timeline
# orderable without opening a single file, and it is the one convention this verb requires.
# A dated note named some other way is invisible here, and `history` says how many notes it
# found so a zero is legible as "wrong folder" rather than "nothing happened".
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# SECTIONS SPLIT AT LEVEL-TWO HEADINGS, never at the deeper ones. A dated note's `##` is
# the unit of work someone actually did -- a sitting, a session, an entry -- and its own
# heading is already a written summary of it, which is the whole reason this verb can
# report meaning instead of grep hits. Splitting deeper would report a paragraph; not
# splitting at all would report a day.
_H2_RE = re.compile(r"^##(?!#)\s*(.+?)\s*$")


# A CLOCK TIME IN A HEADING ORDERS THE DAY. Sections are found in document order, and
# document order is NOT time order: entries get appended to a day out of sequence all the
# time, and a "timeline" that lists the evening above the morning is worse than no
# timeline, because it reads as authoritative. Where a heading carries a time this sorts
# by it; where it does not, document order is kept, which is the honest fallback.
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\b"
                     r"|\b(\d{1,2}):(\d{2})\b"
                     r"|\b(\d{1,2})\s*([AaPp])\.?[Mm]\b")


def _heading_minutes(heading):
    """Minutes past midnight from a clock time in the heading, or None when there is none."""
    m = _TIME_RE.search(heading or "")
    if not m:
        return None
    if m.group(1) is not None:          # H:MM with AM/PM
        h, mins, ap = int(m.group(1)), int(m.group(2)), m.group(3).lower()
    elif m.group(4) is not None:        # H:MM, 24-hour
        h, mins, ap = int(m.group(4)), int(m.group(5)), ""
    else:                               # a bare hour with AM/PM -- "2 AM"
        h, mins, ap = int(m.group(6)), 0, m.group(7).lower()
    if mins > 59:
        return None
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "p" else 0)
    elif h > 23:
        return None
    return h * 60 + mins


# A HEADING THAT NAMES NOTHING. `Index`, `Notes`, a bare `Session 2`: real headings that
# carry no information, so reporting them verbatim hands the reader a line that says
# nothing. Where one of these matches, the matching LINE is shown instead, which for an
# index block is the very bullet somebody wrote as the summary.
_BARE_HEADING_RE = re.compile(
    r"^(?:index|contents|summary|notes|log|entry|session|part|round)?"
    r"[\s#:.,\-\u2014]*\d*[\s#:.,\-\u2014]*$", re.I)


def _uninformative(heading):
    return not (heading or "").strip() or bool(_BARE_HEADING_RE.match(heading.strip()))


def _daily_notes(cfg):
    """Every dated note, oldest first: [(YYYY-MM-DD, Path)]."""
    root = Path(os.path.expanduser(str(val(cfg, "notes_root", "~/notes"))))
    sub = val(cfg, "daily_dir", "")
    base = (root / str(sub)) if sub else root
    out = []
    if not base.is_dir():
        return out
    for p in sorted(base.rglob("*.md")):
        m = _DATE_RE.search(p.name)
        if m:
            out.append((m.group(0), p))
    out.sort(key=lambda t: (t[0], t[1].name))
    return out


def _sections(text):
    """[(heading or None, [lines])] -- a note cut at its own level-two headings.

    The lines BEFORE the first heading are their own entry with no heading, so a note
    written as one block still reports rather than vanishing."""
    out, heading, buf = [], None, []
    for line in text.splitlines():
        m = _H2_RE.match(line)
        if m:
            if heading is not None or any(x.strip() for x in buf):
                out.append((heading, buf))
            heading, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    if heading is not None or any(x.strip() for x in buf):
        out.append((heading, buf))
    return out


def _history_terms(cfg, subject, extra):
    """Every spelling to search for, the subject first.

    A THING THAT WAS RENAMED HAS TWO NAMES AND ONE LIFE. Searching only the current name
    returns half its history and looks complete, which is the worst shape a result can
    take. `history_aliases` maps a subject to its other spellings; `--also` adds one for
    a single run. The verb PRINTS what it searched for, so a short answer can be judged."""
    terms = [subject]
    aliases = val(cfg, "history_aliases", {})
    if isinstance(aliases, dict):
        for k, v in aliases.items():
            if not isinstance(k, str) or k.strip().lower() != subject.strip().lower():
                continue
            if isinstance(v, str):
                v = [v]
            if isinstance(v, list):
                terms += [x for x in v if isinstance(x, str) and x.strip()]
    terms += list(extra)
    seen, out = set(), []
    for t in terms:
        k = t.strip().lower()
        if k and k not in seen:
            seen.add(k)
            out.append(t.strip())
    return out


def _history_re(terms):
    """One case-insensitive pattern over every spelling.

    Terms are matched LITERALLY, never as regex, so a subject like `update.bat` or a name
    holding a bracket searches for itself instead of throwing or matching wildly. A term
    that starts and ends alphanumeric gets word boundaries, so `get` cannot match `gadget`
    -- the noise that would otherwise make a long timeline useless."""
    parts = []
    for t in terms:
        e = re.escape(t)
        if t[:1].isalnum() and t[-1:].isalnum():
            e = r"\b" + e + r"\b"
        parts.append(e)
    return re.compile("|".join(parts), re.I) if parts else None


def _history_hits(cfg, terms, since=None):
    """[(date, heading, [matching lines], note_name)] oldest first."""
    rx = _history_re(terms)
    if rx is None:
        return [], 0
    found, scanned = [], 0
    for date, path in _daily_notes(cfg):
        if since and date < since:
            continue
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        day = []
        for heading, lines in _sections(text):
            body = "\n".join(lines)
            if rx.search(heading or "") or rx.search(body):
                matched = [l.strip() for l in lines if rx.search(l)]
                day.append((date, heading, matched, path.name))
        # Stable, so entries with no time keep the order the note put them in, and only
        # the timed ones move. Untimed entries sort to the top of their day rather than
        # being scattered through it.
        day.sort(key=lambda h: (_heading_minutes(h[1]) is not None,
                                _heading_minutes(h[1]) or 0))
        found += day
    return found, scanned


def cmd_history(cfg, argv) -> int:
    """A subject's whole story, assembled from the dated notes rather than kept in a note.

    THIS EXISTS SO NOTES CAN STOP CARRYING THEIR OWN HISTORY. A note that accumulates what
    happened becomes a diary nobody can read, and the summary it holds can disagree with
    the record. The dated notes are append-only and never edited after the fact, so the
    timeline built from them cannot drift -- and it costs nothing to maintain, because it
    is derived rather than stored."""
    subject, extra, full, since, limit = None, [], False, None, 0
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--also", "--since", "--limit"):
            if i + 1 >= len(argv):
                print("{} needs a value".format(a))
                return 2
            v = argv[i + 1]
            if a == "--also":
                extra.append(v)
            elif a == "--since":
                if not _DATE_RE.fullmatch(v):
                    print("--since takes a date shaped YYYY-MM-DD")
                    return 2
                since = v
            else:
                try:
                    limit = int(v)
                except ValueError:
                    print("--limit takes a number")
                    return 2
            i += 2
            continue
        if a == "--full":
            full = True
            i += 1
            continue
        if a.startswith("--"):
            print("unknown option {}".format(a))
            return 2
        subject = a if subject is None else subject + " " + a
        i += 1

    if not subject:
        print("usage: notes_router.py history <subject> [--also TERM] [--since YYYY-MM-DD] "
              "[--limit N] [--full]")
        return 2

    terms = _history_terms(cfg, subject, extra)
    root = Path(os.path.expanduser(str(val(cfg, "notes_root", "~/notes"))))
    sub = val(cfg, "daily_dir", "")
    where = (root / str(sub)) if sub else root

    hits, scanned = _history_hits(cfg, terms, since)

    print('what the dated notes hold about "{}"'.format(subject))
    # SAYING WHAT IT SEARCHED IS NOT DECORATION. A timeline is judged by whether it looks
    # complete, and the reader cannot tell a real silence from a missed spelling unless the
    # spellings are on screen.
    print("  searched for: {}".format(", ".join(terms)))
    print("  looked in:    {}  ({} dated note(s){})".format(
        where, scanned, " since " + since if since else ""))
    if not where.is_dir():
        print("  that folder is not on disk -- check `notes_root` and `daily_dir`.")
        return 1
    print("")

    if not hits:
        print("  nothing. Either it never reached the dated notes, or it is spelled "
              "differently there -- try --also with another name for it.")
        return 0

    shown = hits[-limit:] if limit and limit > 0 else hits
    if len(shown) < len(hits):
        print("  ... {} earlier entr(y/ies) not shown; raise --limit for all".format(
            len(hits) - len(shown)))
    for date, heading, matched, name in shown:
        label = heading or "(" + name + ")"
        # A heading that names nothing is replaced by the line that actually matched, so an
        # index hit reads as the bullet somebody wrote rather than the word "Index".
        if _uninformative(heading) and matched:
            label = "{} - {}".format(label, matched[0].lstrip("-*# ").strip()[:110])
        print("  {}  {}".format(date, label))
        if full:
            for line in matched[:6]:
                print("        {}".format(line[:160]))
    days = len({h[0] for h in hits})
    print("")
    print("  {} entr(y/ies) across {} day(s).".format(len(hits), days))
    return 0


# Fixture notes for the history suite: two subjects, three days, one of them a day the
# subject never appears on, so a passing run proves the filter as well as the finder.
_HISTORY_FIXTURES = [
    ("2026-01-02.md", "# Day one\n\n## Index\n\n- the widget work\n\n"
                      "## Session 1 - the widget lands\n\nWe shipped the widget.\n"),
    ("2026-01-05.md", "# Day two\n\n## Session 1 - unrelated\n\nNothing to see.\n\n"
                      "## Session 2 - it breaks\n\nThe widget broke on Windows.\n"),
    ("2026-01-09.md", "# Day three\n\n## Session 1 - gadget only\n\nA gadget, nothing else.\n"),
    ("not-a-daily.md", "# Stray\n\n## Session 1 - widget\n\nUndated, must be invisible.\n"),
]


def _history_suite() -> int:
    """Prove the timeline against a synthetic tree. Returns the number of failures."""
    import tempfile
    bad = 0
    root = Path(tempfile.mkdtemp()) / "notes"
    daily = root / "daily"
    try:
        daily.mkdir(parents=True)
        for name, body in _HISTORY_FIXTURES:
            (daily / name).write_text(body, encoding="utf-8")
        cfg = {"notes_root": str(root), "daily_dir": "daily",
               "history_aliases": {"widget": ["doohickey"]}}

        checks = [
            ("widget", None, 3, 2, "every section that names it, across two days"),
            ("gadget", None, 1, 1, "a subject on one day only"),
            ("nothing-like-this", None, 0, 0, "a subject that never appears"),
            ("get", None, 0, 0, "word boundaries: `get` must not match `gadget`"),
        ]
        for term, since, want_hits, want_days, why in checks:
            hits, _ = _history_hits(cfg, _history_terms(cfg, term, []), since)
            days = len({h[0] for h in hits})
            if len(hits) != want_hits or days != want_days:
                bad += 1
                print("  FAIL  history, {}: wanted {} entr(y/ies) on {} day(s), got {} on {}"
                      .format(why, want_hits, want_days, len(hits), days))
            else:
                print("  ok    history, {}".format(why))

        hits, _ = _history_hits(cfg, _history_terms(cfg, "widget", []), "2026-01-03")
        if len(hits) != 1:
            bad += 1
            print("  FAIL  history, --since must drop earlier days: wanted 1, got {}".format(len(hits)))
        else:
            print("  ok    history, --since drops earlier days")

        # WITHIN a day, a clock time in the heading must win over document order.
        (daily / "2026-01-15.md").write_text(
            "# Day five\n\n## Session 9 - widget, late (6:07 PM EDT)\n\nEvening.\n\n"
            "## Session 3 - widget, early (9:10 AM EDT)\n\nMorning.\n",
            encoding="utf-8")
        hits, _ = _history_hits(cfg, _history_terms(cfg, "widget", []), "2026-01-15")
        if [h[1] for h in hits] != ["Session 3 - widget, early (9:10 AM EDT)",
                                    "Session 9 - widget, late (6:07 PM EDT)"]:
            bad += 1
            print("  FAIL  history must order a day by the clock time in the heading, got {}"
                  .format([h[1] for h in hits]))
        else:
            print("  ok    history orders a day by the clock time in the heading")
        (daily / "2026-01-15.md").unlink()

        hits, _ = _history_hits(cfg, _history_terms(cfg, "widget", []), None)
        if [h[0] for h in hits] != sorted(h[0] for h in hits):
            bad += 1
            print("  FAIL  history must read oldest first")
        else:
            print("  ok    history reads oldest first")

        # An UNDATED note in the daily folder must not appear: the date in the filename is
        # what orders the timeline, and a note without one has no place on it.
        if any(h[3] == "not-a-daily.md" for h in hits):
            bad += 1
            print("  FAIL  history must ignore an undated note in the daily folder")
        else:
            print("  ok    history ignores an undated note in the daily folder")

        # THREE TIME SPELLINGS, all in real use. A colon-only pattern reads a bare-hour
        # time as absent, and a checker built on one then blames headings that are
        # correct -- the shape that makes a check untrustworthy rather than merely wrong.
        for text, want, why in [
            ("Session 1 - a thing (9:57 AM EDT)", 9 * 60 + 57, "H:MM with AM"),
            ("Session 2 - a thing (6:07 PM EDT)", 18 * 60 + 7, "H:MM with PM"),
            ("Session 3 late - 2 AM: a thing", 2 * 60, "a bare hour with AM"),
            ("Session 4 - a thing (14:30)", 14 * 60 + 30, "24-hour"),
            ("Session 5 - no time at all", None, "no time is None"),
        ]:
            got = _heading_minutes(text)
            if got != want:
                bad += 1
                print("  FAIL  history, {}: wanted {}, got {}".format(why, want, got))
            else:
                print("  ok    history, clock time, {}".format(why))

        # A heading that names nothing must be recognised, so the matching line can be
        # shown instead of a label that tells the reader nothing.
        for text, want, why in [
            ("Index", True, "an index block"),
            ("Session 2", True, "a bare session number"),
            ("Session 29 - the story closed (12:35 PM)", False, "a real heading"),
            ("", True, "no heading at all"),
        ]:
            got = _uninformative(text)
            if got != want:
                bad += 1
                print("  FAIL  history, uninformative {}: wanted {}, got {}".format(why, want, got))
            else:
                print("  ok    history, uninformative heading, {}".format(why))

        # An alias must find a spelling the subject itself never matches.
        (daily / "2026-01-11.md").write_text(
            "# Day four\n\n## Session 1 - the doohickey returns\n\nRenamed, same thing.\n",
            encoding="utf-8")
        hits, _ = _history_hits(cfg, _history_terms(cfg, "widget", []), None)
        if not any("doohickey" in (h[1] or "") for h in hits):
            bad += 1
            print("  FAIL  history, an alias must find the renamed spelling")
        else:
            print("  ok    history, an alias finds the renamed spelling")
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)
    return bad


# ------------------------------------------------------------------ the catch-up

# A HANDOFF NOTE IS A HAND-TYPED CACHE OF THINGS ALREADY WRITTEN DOWN, which is why they rot:
# a copy has no reason to stay true and nothing ever kills it. Everything a fresh session needs
# already exists across the dated notes, the open-work board and the subject notes. So the brief
# is ASSEMBLED on demand instead of stored, and it cannot go stale because it does not persist.


def _skip_dirs(cfg):
    """Extra folders to skip. HIDDEN FOLDERS ARE ALWAYS SKIPPED and are not listed here:
    naming a particular application's folder would ship that application's name in a
    settings file, which reads to a downloader as a dependency this skill does not have."""
    v = val(cfg, "skip_dirs", None)
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [str(x) for x in v if isinstance(x, str) and x.strip()]


def _board_hits(cfg, rx):
    """Open board items naming the subject: [(line, text)], or None when no board is set."""
    b = val(cfg, "board", "")
    if not b:
        return None
    root = Path(os.path.expanduser(str(val(cfg, "notes_root", "~/notes"))))
    p = Path(os.path.expanduser(str(b)))
    if not p.is_absolute():
        p = root / str(b)
    if not p.is_file():
        return None
    out = []
    for i, line in enumerate(p.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
        # All three bullet spellings, unticked only: a finished item is not open work.
        m = re.match(r"[-*+]\s+\[ \]\s*(.*)", line.lstrip())
        if m and rx.search(m.group(1)):
            out.append((i, m.group(1).strip()))
    return out


def _note_hits(cfg, rx, limit=8):
    """Subject notes that name it: [(relative path, [headings that name it])].

    POINTERS, NOT EXTRACTS. Pulling the rulings out of prose would need to tell a decision from
    a mention, and no pattern does that -- the honest product is a short list of WHERE to read,
    which is the same reason the nudge routes to a folder rather than quoting a note."""
    root = Path(os.path.expanduser(str(val(cfg, "notes_root", "~/notes"))))
    daily = str(val(cfg, "daily_dir", ""))
    skips = set(_skip_dirs(cfg))
    # THE BOARD IS NOT A SUBJECT NOTE. It has its own section in the brief, and listing it
    # twice pads every catch-up with the one file the reader is already being shown.
    board_name = None
    _b = val(cfg, "board", "")
    if _b:
        board_name = Path(os.path.expanduser(str(_b))).name
    out = []
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*.md")):
        try:
            parts = p.relative_to(root).parts
        except ValueError:
            continue
        # Any hidden folder is an application's own state, never a note.
        if any(x.startswith(".") for x in parts):
            continue
        if any(s in parts for s in skips) or (daily and parts and parts[0] == daily):
            continue
        if board_name and p.name == board_name:
            continue
        try:
            text = p.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if not rx.search(text):
            continue
        # A NOTE NAMED FOR THE SUBJECT IS ENTIRELY ABOUT IT, so listing only the sections
        # that happen to repeat the word under-reports the one note most worth opening --
        # a well-written note says its subject in the title and then stops repeating it.
        # Any other note gets only the sections that actually name it.
        own = bool(rx.search(p.stem))
        heads = [h for h, lines in _sections(text)
                 if h and (own or rx.search(h) or rx.search("\n".join(lines)))]
        # RANKED, NOT THE FIRST FEW FOUND. Walking a notes tree is alphabetical, so a cap
        # applied in walk order fills up on whatever folder sorts first -- drafts and inbox
        # scraps -- while the note actually ABOUT the subject never appears. A note NAMED for
        # the subject outranks everything; after that, the one that says it most.
        out.append((p.relative_to(root), heads, (1 if own else 0, len(rx.findall(text)))))
    out.sort(key=lambda t: t[2], reverse=True)
    return [(rel, heads) for rel, heads, _ in out[:limit]]


def _print_entry(date, heading, body_lines, cap):
    print("  {}  {}".format(date, heading or "(no heading)"))
    body = "\n".join(body_lines).strip()
    if not body:
        return
    if len(body) > cap:
        body = body[:cap].rstrip() + " ..."
    for line in body.splitlines():
        print("      {}".format(line))


def cmd_catchup(cfg, argv) -> int:
    """Everything a fresh session needs to continue, assembled from what is already true."""
    subject, full = None, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--full":
            full = True
            i += 1
            continue
        if a.startswith("--"):
            print("unknown option {}".format(a))
            return 2
        subject = a if subject is None else subject + " " + a
        i += 1

    notes = _daily_notes(cfg)
    if not notes:
        print("no dated notes found -- check `notes_root` and `daily_dir`.")
        return 1

    # NO SUBJECT IS THE COMMONEST CASE, and it needs no stored state: "what were we just
    # doing" is answered by the newest dated note, which is a fact on disk rather than a
    # thread name somebody has to remember to write down.
    if not subject:
        date, path = notes[-1]
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        # A heading that names nothing -- an index block, a bare label -- is not a sitting of
        # work, and listing it as one pads the day with a line that says nothing.
        secs = [(h, b) for h, b in _sections(text) if h and not _uninformative(h)]
        secs.sort(key=lambda hb: (_heading_minutes(hb[0]) is not None,
                                  _heading_minutes(hb[0]) or 0))
        print("CATCH UP -- the most recent day on record, {}".format(date))
        print("")
        if not secs:
            print("  that note has no sections yet.")
            return 0
        print("WHERE IT STOPPED")
        _print_entry(date, secs[-1][0], secs[-1][1], 4000 if full else 1800)
        if len(secs) > 1:
            print("")
            print("EARLIER THE SAME DAY, oldest first")
            for h, _ in secs[:-1]:
                print("  {}  {}".format(date, h))
        print("")
        print("Name a subject for its full history, what is open on it, and where it is written:")
        print("  notes_router.py catchup \"<subject>\"")
        return 0

    terms = _history_terms(cfg, subject, [])
    rx = _history_re(terms)
    hits, scanned = _history_hits(cfg, terms, None)

    print('CATCH UP ON: "{}"'.format(subject))
    print("  searched for: {}".format(", ".join(terms)))
    print("  across {} dated note(s)".format(scanned))
    print("")

    if hits:
        print("WHERE IT STOPPED")
        d, h, matched, name = hits[-1]
        # The last entry's own body IS the handoff: it is what the session that stopped wrote
        # about stopping, in the record that is never edited afterwards.
        for date, path in _daily_notes(cfg):
            if date != d:
                continue
            for hh, lines in _sections(path.read_text(encoding="utf-8-sig", errors="replace")):
                if hh == h:
                    _print_entry(d, hh, lines, 4000 if full else 1800)
                    break
        print("")
        print("WHAT HAPPENED, oldest first")
        for date, heading, matched, name in hits:
            label = heading or "(" + name + ")"
            if _uninformative(heading) and matched:
                label = "{} - {}".format(label, matched[0].lstrip("-*# ").strip()[:100])
            print("  {}  {}".format(date, label))
    else:
        print("WHAT HAPPENED")
        print("  nothing in the dated notes names it -- try another spelling with --also on"
              " `history`, or check the subject.")
    print("")

    board = _board_hits(cfg, rx)
    print("WHAT IS STILL OPEN")
    if board is None:
        print("  (no open-work board configured -- set `board` in this skill's settings)")
    elif not board:
        print("  nothing on the board names it.")
    else:
        for ln, t in board[:10]:
            print("  line {:<5} {}".format(ln, re.sub(r"[*_`]", "", t)[:120]))
        if len(board) > 10:
            print("  ... and {} more".format(len(board) - 10))
    print("")

    print("WHERE THE KNOWLEDGE LIVES")
    notes_found = _note_hits(cfg, rx)
    if not notes_found:
        print("  no subject note names it yet.")
    for rel, heads in notes_found:
        print("  {}".format(rel))
        for h in heads[:4]:
            print("      {}".format(h[:110]))
    return 0


def _catchup_suite() -> int:
    """Prove the assembly against a synthetic tree. Returns the number of failures."""
    import tempfile
    bad = 0
    root = Path(tempfile.mkdtemp()) / "notes"
    daily = root / "daily"
    try:
        daily.mkdir(parents=True)
        (daily / "2026-01-02.md").write_text(
            "# One\n\n## Session 1 - the widget lands (9:00 AM)\n\nShipped it.\n", encoding="utf-8")
        (daily / "2026-01-05.md").write_text(
            "# Two\n\n## Session 2 - the widget breaks (2:00 PM)\n\nBroke on Windows.\n"
            "\n## Session 1 - unrelated (9:00 AM)\n\nNothing.\n", encoding="utf-8")
        (root / "Board.md").write_text(
            "# Board\n\n- [ ] fix the widget on Windows\n- [ ] something unrelated\n"
            "- [x] a finished widget thing\n", encoding="utf-8")
        (root / "Widget.md").write_text(
            "# Widget\n\n## What it is\n\nThe widget.\n\n## Rulings\n\nIt ships last.\n",
            encoding="utf-8")
        # A skipped folder and a HIDDEN one, both holding a note that would otherwise match:
        # the configured skip and the always-on hidden rule each need proving.
        (root / "scratch").mkdir()
        (root / "scratch" / "Widget scratch.md").write_text("# scratch\n\nwidget\n",
                                                            encoding="utf-8")
        (root / ".appstate").mkdir()
        (root / ".appstate" / "Widget cache.md").write_text("# cache\n\nwidget\n",
                                                            encoding="utf-8")
        cfg = {"notes_root": str(root), "daily_dir": "daily", "board": "Board.md",
               "skip_dirs": ["scratch"]}
        rx = _history_re(_history_terms(cfg, "widget", []))

        seen = {a.name for a, _ in _note_hits(cfg, rx)}
        if "Widget scratch.md" in seen or "Widget cache.md" in seen:
            bad += 1
            print("  FAIL  catchup, a skipped folder and a hidden one must both be invisible,"
                  " got {}".format(sorted(seen)))
        else:
            print("  ok    catchup, skipped folders and hidden folders are both invisible")

        board = _board_hits(cfg, rx)
        # A TICKED ITEM IS NOT OPEN WORK and must never reach a brief as if it were.
        if board is None or len(board) != 1 or "Windows" not in board[0][1]:
            bad += 1
            print("  FAIL  catchup, the board hit must be the one OPEN item, got {}".format(board))
        else:
            print("  ok    catchup, the board contributes only open items")

        if _board_hits({"notes_root": str(root)}, rx) is not None:
            bad += 1
            print("  FAIL  catchup, no board configured must answer None, not an empty list")
        else:
            print("  ok    catchup, an unconfigured board says so rather than reading as empty")

        # RANKING: a note NAMED for the subject must outrank a note that merely mentions it
        # more often, or the brief opens with whatever scrap says the word most.
        (root / "Zzz Mentions.md").write_text(
            "# Zzz Mentions\n\n## Aside\n\nwidget widget widget widget widget\n",
            encoding="utf-8")
        ranked = _note_hits(cfg, rx)
        if not ranked or ranked[0][0].name != "Widget.md":
            bad += 1
            print("  FAIL  catchup, the note NAMED for the subject must rank first, got {}"
                  .format([str(a) for a, _ in ranked]))
        else:
            print("  ok    catchup, the note named for the subject ranks first")
        (root / "Zzz Mentions.md").unlink()

        nh = _note_hits(cfg, rx)
        # The daily folder must NOT appear here: it is the timeline, printed separately, and
        # repeating it as a subject note would double every brief.
        if len(nh) != 1 or nh[0][0].name != "Widget.md":
            bad += 1
            print("  FAIL  catchup, subject notes must exclude the dated notes, got {}"
                  .format([str(a) for a, _ in nh]))
        else:
            print("  ok    catchup, subject notes exclude the dated notes")

        # The note is NAMED Widget, so every section counts -- including `Rulings`, which
        # never repeats the word and is exactly the section a fresh session needs.
        if sorted(nh[0][1] if nh else []) != ["Rulings", "What it is"]:
            bad += 1
            print("  FAIL  catchup, a note named for the subject must report ALL its sections,"
                  " got {}".format(nh[0][1] if nh else []))
        else:
            print("  ok    catchup, a note named for the subject reports all its sections")
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)
    return bad


def _cmd_runnable(command: str):
    """None when the wired hook command can actually run here, else what is wrong.

    Checks the two halves a registered-but-dead hook fails on: the interpreter has to
    resolve (a bare name on PATH, or an absolute file that exists) and the script it is
    handed has to be on disk. Nothing else in this program ever says so -- a hook whose
    interpreter is missing is registered, reported wired, and silently never fires."""
    if command.startswith("if (!(Test-Path -LiteralPath "):
        paths = re.findall(r"Test-Path -LiteralPath '((?:[^']|'')*)'", command)
        return None if len(paths) == 2 and all(Path(p.replace("''", "'")).is_file() for p in paths) else "native hook interpreter or script is missing"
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
    head = re.sub(r'^\s*(?:\[\s+!\s+-[fx]\s+"[^"]*"\s+\]\s+\|\|\s+|if\s+exist\s+"[^"]*"\s+)+',
                  "", line[0])
    # The marker is ONE trailing token, so strip only that -- an unanchored ` # ` also
    # fires inside a quoted script path (a folder named with space-hash-space), which
    # left the quote unbalanced and condemned a hook that runs perfectly well.
    head = re.sub(r"\s#\s\S+\s*$", "", head)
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


def _compiles(pat) -> bool:
    try:
        re.compile(pat)
        return True
    except (re.error, TypeError):
        # a wrong TYPE (a list where a regex string belongs) is as dead as a bad regex,
        # and the diagnostic must report it, never traceback on it
        return False


def _formats(pat) -> bool:
    try:
        pat.format(folder="x", name="x", num="x")
        return True
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return False


def cmd_doctor(cfg) -> int:
    hp, s = _load_claude(cfg)
    marker = "-".join(str(val(cfg, "hook_marker", "notes-router") or "").split()) or "notes-router"
    problems = []
    print("harness settings   : {}{}".format(hp, "" if hp.is_file() else "  <- not on disk yet"))
    wired = any(_is_ours(h.get("command", ""), marker)
                for e in s.get("hooks", {}).get("UserPromptSubmit", []) for h in e.get("hooks", []))
    print("UserPromptSubmit   : {}".format("wired" if wired else "NOT WIRED"))
    if not wired:
        problems.append("not wired (run `install`)")
    if SETTINGS_IN_FORCE:
        _f = SETTINGS_IN_FORCE[0]
        print("settings in force  : {}{}".format(
            _f.name, "  <- THE EXAMPLE, not your live file"
            if _f.name.endswith(".example.json") else ""))
    cmds = [h.get("command", "") for e in s.get("hooks", {}).get("UserPromptSubmit", [])
            for h in e.get("hooks", []) if _is_ours(h.get("command", ""), marker)]
    prob = _cmd_runnable(cmds[0]) if cmds else None
    print("wired command      : {}".format((prob or "runnable") if cmds else "(not wired)"))
    # A runnable command may predate the current guard or entry point. Compare both.
    if cmds:
        want = hook_cmd(cfg)
        stale = [c for c in cmds if c.strip() != want.strip()]
        print("wired is CURRENT   : {}".format(
            "no -- re-run `install`; the wired command is not what install writes today"
            if stale else "yes"))
        if stale:
            problems.append("the wired command is not what install writes today (run `install` again)")

    if cmds:
        # Double-quoted as the Unix form writes it, or single-quoted with a doubled apostrophe as
        # the Windows form does.
        _m = re.search(r'''"([^"]+?\.py)"|'((?:[^']|'')+?\.py)'(?!')''', cmds[0])
        if _m:
            # Two copies of this folder can exist (the download and the installed one);
            # naming the script the HOOK actually runs is what tells them apart.
            print("wired script       : {}".format(_m.group(1) or _m.group(2).replace("''", "'")))
    if prob:
        problems.append("the wired command cannot run ({})".format(prob))
    root = Path(os.path.expanduser(str(val(cfg, "notes_root", "~/notes"))))
    _raw_root = cfg.get("notes_root")
    # val()'s EXACT rule, mirrored (None, the empty string, or a REPLACE_ME-prefixed
    # value read as unfilled) -- a looser test here would annotate "unfilled" for a value
    # the code actually used, blaming the wrong cause.
    _unfilled = "  <- the DEFAULT; `notes_root` is unfilled in settings" \
        if (_raw_root is None or _raw_root == ""
            or (isinstance(_raw_root, str)
                and _raw_root.strip().startswith("REPLACE_ME"))) else ""
    print("notes root         : {}{}{}".format(
        root, "" if root.is_dir() else "  <- NOT A FOLDER", _unfilled))
    if not root.is_dir():
        problems.append("notes_root is not a folder on this machine")
    routes = val(cfg, "routes", {}) or {}
    if not isinstance(routes, dict):
        print("routes             : WRONG TYPE ({}) -- `routes` is a JSON object of "
              "folder-to-pattern pairs".format(type(routes).__name__))
        problems.append("`routes` is not a JSON object")
        routes = {}
    else:
        print("routes             : {} folder{}".format(
            len(routes), "" if len(routes) == 1 else "s"))
    missing = [f for f in routes if not (root / f).is_dir()]
    print("folders that do not exist: {}".format(", ".join(missing) or "none"))
    if missing:
        problems.append("route folder(s) missing: {}".format(", ".join(missing)))
    # Disjoint from `missing` on purpose: a folder that is not there is already reported
    # above, and counting it twice buries the distinct finding (folder present, no index).
    noindex = [f for f in routes if (root / f).is_dir() and index_note(cfg, f).endswith("/")]
    print("routes with NO index note (hop two missing): {}".format(", ".join(noindex) or "none"))
    if noindex:
        problems.append("route(s) with no index note: {}".format(", ".join(noindex)))
    # Read through _dir_list like the hook itself does: a bare-string scope value WORKS at
    # match time, so the diagnostic must not iterate it per character into a fabricated
    # failure for a config that is fine.
    print("scoped to          : {}{}".format(
        ", ".join(_dir_list(cfg, "only_in_dirs")) or "EVERY session",
        "  (never in: {})".format(", ".join(_dir_list(cfg, "never_in_dirs")))
        if _dir_list(cfg, "never_in_dirs") else ""))
    # A missing dir in only_in_dirs can silently kill delivery, so it is a problem; one
    # in never_in_dirs excludes nothing and harms nothing, so it is a warning only.
    bad_only = [d for d in _dir_list(cfg, "only_in_dirs")
                if d and not Path(os.path.expanduser(d)).is_dir()]
    bad_never = [d for d in _dir_list(cfg, "never_in_dirs")
                 if d and not Path(os.path.expanduser(d)).is_dir()]
    if bad_only:
        print("scope dirs MISSING : {}".format(", ".join(bad_only)))
        problems.append("only_in_dirs dir(s) do not exist: {}".format(", ".join(bad_only)))
    if bad_never:
        print("never-dirs absent  : {} (warning only -- a missing never-dir excludes "
              "nothing)".format(", ".join(bad_never)))
    tmpl = val(cfg, "nudge_template", "")
    if tmpl:
        try:
            tmpl.format(where="x")
        except (KeyError, IndexError, ValueError, AttributeError, TypeError) as e:
            print("nudge_template     : MALFORMED ({}) -- the built-in line is used instead".format(e))
            problems.append("nudge_template is malformed ({})".format(e))
    # A route pattern or know_marker that will not compile is a route that can never fire,
    # and the hook swallows the error by design -- so doctor is where it must be said.
    bad_pat = [f for f, pat in routes.items()
               if not _compiles(pat)]
    if bad_pat:
        print("routes that do not COMPILE: {}".format(", ".join(bad_pat)))
        problems.append("route pattern(s) do not compile: {}".format(", ".join(bad_pat)))
    km = val(cfg, "know_marker", "")
    if km and not _compiles(km):
        print("know_marker        : DOES NOT COMPILE -- the built-in marker is used at match "
              "time only if the value is unfilled; a broken custom one silences every nudge")
        problems.append("know_marker does not compile")
    _raw_idx = val(cfg, "index_names", None)
    if _raw_idx is not None and not isinstance(_raw_idx, (list, str)):
        print("index_names        : WRONG TYPE ({}) -- a list of filename patterns; the "
              "built-ins are used instead".format(type(_raw_idx).__name__))
        problems.append("`index_names` is not a list")
    bad_idx = [str(pat) for pat in _idx_names(cfg)
               if not _formats(str(pat))]
    if bad_idx:
        print("index_names that do not FORMAT: {}".format(", ".join(bad_idx)))
        problems.append("index_names pattern(s) are malformed: {}".format(", ".join(bad_idx)))
    abs_idx = [str(pat) for pat in _idx_names(cfg)
               if isinstance(pat, str) and _formats(str(pat))
               and Path(str(pat).format(folder="x", name="x", num="x")).is_absolute()]
    if abs_idx:
        print("index_names that are ABSOLUTE paths: {} (an index note lives inside its "
              "folder, so these can never match)".format(", ".join(abs_idx)))
        problems.append("index_names entr(y/ies) are absolute paths: {}".format(", ".join(abs_idx)))
    esc_idx = [str(pat) for pat in _idx_names(cfg)
               if isinstance(pat, str) and _formats(str(pat))
               and ".." in Path(str(pat).format(folder="x", name="x", num="x")).parts]
    if esc_idx:
        print("index_names that walk OUT of the folder (`..`): {} -- an index note lives "
              "inside its folder, so these are skipped".format(", ".join(esc_idx)))
        problems.append("index_names entr(y/ies) escape the folder: {}".format(", ".join(esc_idx)))
    nonstr_idx = [repr(pat) for pat in _idx_names(cfg) if not isinstance(pat, str)]
    if nonstr_idx:
        print("index_names entries that are not text: {} -- skipped at match time"
              .format(", ".join(nonstr_idx)))
        problems.append("index_names entr(y/ies) are not strings: {}".format(", ".join(nonstr_idx)))
    _kill_default = os.path.join("~", "." + str(val(cfg, "agent", "agent")) + "_notes_router_off")
    _kill = os.path.expanduser(str(val(cfg, "killswitch", _kill_default)))
    if off(cfg):
        print("killswitch present : YES at {} -- ROUTER IS OFF".format(_kill))
        problems.append("the killswitch file is present, so the router is OFF")
    else:
        print("killswitch present : no  ({} \"{}\" to silence the router)".format(
            "New-Item" if os.name == "nt" else "touch", _kill))
    print()
    # EVERY CHECK RUNS, THEN THE VERDICT IS ASSEMBLED. Short-circuiting an `and` chain
    # means a failure early on hides the checks after it -- the suite is the one that
    # gets skipped, and its finding is the one the reader most needs to see.
    if cmd_test(cfg) != 0:
        problems.append("the suite does not pass")
    print()
    if problems:
        print("NOT HEALTHY:")
        for x in problems:
            print("  - {}".format(x))
    else:
        print("healthy")
    return 1 if problems else 0


HOOK_VERBS = ("prompt",)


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
    # never spend a traceback on every message. The human-run verbs still say what is wrong.
    try:
        cfg = settings()
    except Exception as e:
        if verb in HOOK_VERBS:
            return 0
        print("cannot read this skill's settings: {}\nFix that file -- or copy the "
              "shipped `*_settings.example.json` to the live name if none exists yet -- "
              "then run this again.".format(e))
        return 2
    verbs = {"prompt": cmd_prompt, "install": cmd_install, "uninstall": cmd_uninstall,
             "doctor": cmd_doctor, "test": cmd_test}
    a = sys.argv[1:]
    # `history` and `catchup` take arguments, so they are dispatched apart rather than
    # widening every other verb's signature for the sake of two.
    if a and a[0] == "history":
        return cmd_history(cfg, a[1:])
    if a and a[0] == "catchup":
        return cmd_catchup(cfg, a[1:])
    if not a or a[0] not in verbs:
        print("usage: notes_router.py prompt|install|uninstall|doctor|test|"
              "history <subject>|catchup [<subject>]")
        return 2
    return verbs[a[0]](cfg)


if __name__ == "__main__":
    sys.exit(main())
