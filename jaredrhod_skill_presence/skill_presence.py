#!/usr/bin/env python3
"""Keeps the skill catalog in front of the agent: a permanent fenced copy in the always-loaded
config (self-refreshing at every SessionStart) and chunked compaction-restore hooks as the
backstop, sized to stay under the harness's per-hook output cap."""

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


# Row formats, longest first. A chunk that will not fit steps DOWN this ladder rather than
# being truncated, because of the cliff described in chunk_payloads().
FULL, NO_LOAD, TRIGGER, NAME = range(4)

HEADER_EST = 420          # only used for the "room left" estimate in doctor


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
    f = live / "jaredrhod_skill_presence_settings.json"
    if not f.is_file():
        f = live / "jaredrhod_skill_presence_settings.example.json"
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


# ---------------------------------------------------------------- the catalog itself

def _shorten(desc: str, level: int) -> str:
    """Step a description down the ladder. Order matters: test the shortest form first."""
    if level >= NAME:
        return ""
    if level >= TRIGGER:
        # split only before a capital, so "e.g. lowercase" does not end the sentence
        return re.split(r"(?<=[.!?])\s+(?=[A-Z])", desc)[0]        # the trigger clause alone
    if level >= NO_LOAD:
        # Only a SENTENCE-INITIAL Load-sentence is the redundant one the header repeats;
        # an unanchored match spliced "USE WHEN you Load a dataset..." into a trigger the
        # card never wrote.
        return re.sub(r"(?:^|(?<=\.)|(?<=!)|(?<=\?))\s*Load\b[^.]*\.", "", desc, count=1).strip()
    return desc


def _house_glosses(cfg):
    """{name: house_gloss} for skills whose LIVE settings carry one -- the words this
    install's owner actually uses. Settings never ship, so the words stay theirs."""
    root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
    out = {}
    if not root.is_dir():
        return out
    try:
        _children = sorted(root.iterdir())
    except OSError:
        return out
    for d in _children:
        try:
            if not (d / "SKILL.md").is_file():
                continue
            _live = sorted(d.glob("*_settings.json"))
        except OSError:
            continue
        for sf in _live:
            try:
                hg = json.loads(sf.read_text(encoding="utf-8-sig")).get("house_gloss")
                if hg:
                    out[d.name] = str(hg).strip()
            except Exception:
                pass
    return out


def rows(cfg, level: int = FULL):
    """Every skill's name and description, read off disk at call time, newest state always.

    A skill with a `house_gloss` carries it in the row at the fuller ladder levels: a
    genericized description fires on nobody's own vocabulary, and the restore lands in the
    recency slot, which is exactly where the owner's words earn their keep. The gloss
    survives to the NO_LOAD level and is shed at TRIGGER; the `Load ...` sentence is the
    first thing the ladder drops, because the header already says it once."""
    root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
    if not root.is_dir():
        return []
    house = _house_glosses(cfg) if level <= NO_LOAD else {}
    out = []
    try:
        _children = sorted(root.iterdir())
    except OSError:
        _children = []
    for d in _children:
        try:
            # One unreadable FOLDER or card must cost ONE row, never the catalog: the
            # fail-open restore would otherwise print nothing at all, deleting every
            # skill from context over a single bad folder -- the exact silent loss this
            # program ends. The stat is guarded too: is_file() raises on a folder the
            # process cannot traverse.
            card = d / "SKILL.md"
            if not card.is_file():
                continue
            head = card.read_text(encoding="utf-8-sig", errors="replace")[:4000]
        except OSError:
            continue
        # Scoped to the FRONTMATTER block: a `description:` at column 0 in the card's
        # body is prose, and shipping it as the trigger puts a sentence the author never
        # aimed at the agent into the recency slot. A card with NO frontmatter is not a
        # loadable skill, so it contributes nothing rather than its body text.
        _fm = re.match(r"---\s*\n(.*?)\n---", head, re.S)
        if not _fm:
            continue
        fm = _fm.group(1)
        # [ \t]* only -- \s* crossed the newline, so a value starting on the NEXT line
        # was captured here AND re-joined by the continuation branch, twice.
        m = re.search(r"^description:[ \t]*(.*)$", fm, re.M)
        if not m:
            continue
        raw_desc = m.group(1).strip().strip('"').strip("'")
        if re.fullmatch(r"[>|][+-]?\d*", raw_desc):
            # folded/literal YAML in ALL its spellings (>, >-, >+, |, |-, |+, with an
            # optional indent digit): the value is the following indented lines, not the
            # marker -- and a marker emitted as the description is a nonsense trigger.
            fold = re.search(r"^description:\s*[>|][+-]?\d*\s*\n((?:[ \t]+\S.*\n?)+)", fm, re.M)
            raw_desc = " ".join(l.strip() for l in fold.group(1).splitlines()) if fold else ""
        elif m.group(1).strip().startswith('"') and not m.group(1).strip().endswith('"'):
            # A QUOTED scalar that wraps: the value runs to the closing quote on a later
            # line, and cutting it at the newline shipped half a trigger. The match ends
            # ON the newline, so the first split element is always the empty string --
            # skipped, or this whole branch is dead code that breaks on iteration one.
            joined = m.group(1).strip()
            for l in fm[m.end():].splitlines()[1:]:
                if not l.strip() or l.strip() == "---" or re.match(r"[\w-]+:", l):
                    break                     # a blank, the fence, or a new key ends it
                joined += " " + l.strip()
                if l.rstrip().endswith('"'):
                    break
            raw_desc = joined.strip().strip('"')
        else:
            # A PLAIN multi-line scalar continues on more-indented lines that are not new
            # keys; YAML folds them into one string, so this does too.
            cont = re.search(r"^description:[^\n]*\n((?:[ \t]+(?![\w-]+:)\S.*\n?)+)", fm, re.M)
            if cont:
                raw_desc = " ".join(x for x in [raw_desc]
                                    + [l.strip() for l in cont.group(1).splitlines()] if x)
                # a wrapped single-quoted scalar sheds its leading quote before the join
                # and its trailing one after, or the tail quote ships in the trigger
                raw_desc = raw_desc.strip().strip('"').strip("'")
        if not raw_desc:
            continue
        desc = _shorten(raw_desc, level)
        if d.name in house and desc:
            desc = "{} [{}]".format(desc, house[d.name])
        out.append("- {}: {}".format(d.name, desc) if desc else "- {}".format(d.name))
    return out


def _split(items, n):
    """n groups, as even as the arithmetic allows."""
    k, m = divmod(len(items), n)
    out, i = [], 0
    for j in range(n):
        size = k + (1 if j < m else 0)
        out.append(items[i:i + size])
        i += size
    return out


def _load_words(cfg):
    """How this agent loads a skill's card and what the list is called, in the agent's own terms."""
    if harness(cfg) == "codex":
        return ("read a skill's COMPLETE card with the instruction gate's reader",
                "Skills installed for this agent")
    return ("call the Skill tool and LOAD THE CARD", "Skills available to the Skill tool")


def _hook_header(cfg, part: int, total: int) -> str:
    where = "" if total == 1 else " (part {} of {})".format(part, total)
    how, title = _load_words(cfg)
    return (
        "=== SKILL CATALOG RESTORED{} ===\n"
        "The skill listing does not survive a context compaction, and nothing else puts "
        "it back.\n"
        "Every job you do is a skill: {} before you run "
        "any skill's code. Knowing the command is not knowing the procedure.\n\n"
        "{}:\n\n".format(where, how, title)
    )


def chunk_payloads(cfg, force_n=None):
    """Split the catalog into hook-sized pieces.

    THE CLIFF this exists to stay off: the harness caps EACH hook output string at 10,000
    characters (code.claude.com/docs/en/hooks). Going over does NOT cost you the overflow --
    per issue #44086, closed as not planned, you get 2,000 characters, not 10,000. One
    character over and four fifths of the payload is gone. Nothing reports the loss, so staying
    under the ceiling is the only defence.

    With force_n, produce that many pieces (or fewer, when there are fewer skills than
    pieces), stepping descriptions down the ladder as needed. That is deliberate: the
    installed number of hook entries can lag the real skill count, and a slice that stops
    fitting must DEGRADE, never vanish -- a missing chunk has no hook entry to emit it and
    would go silent, which is the failure class this whole skill exists to end.
    """
    # Clamped to the harness cap: a `chunk_ceiling` set above `hook_output_limit` would
    # size chunks the harness then cuts to 2,000 chars -- the exact loss this exists to end.
    ceiling = min(int(cfg.get("chunk_ceiling", 9000)),
                  int(cfg.get("hook_output_limit", 10000)))
    built = []
    for level in (FULL, NO_LOAD, TRIGGER, NAME):
        r = rows(cfg, level)
        if not r:
            return []
        candidates = [force_n] if force_n else range(1, len(r) + 1)
        for n in candidates:
            n = max(1, min(int(n), len(r)))
            built = [_hook_header(cfg, i + 1, n) + "\n".join(g) + "\n"
                     for i, g in enumerate(_split(r, n))]
            if all(len(b) <= ceiling for b in built):
                return built
    return built            # even names-only overflows: emit rather than go silent


def glosses(cfg):
    """{name: short gloss}. Three or four words saying WHAT a thing is.

    A skill's own settings may carry `house_gloss`: the words THIS install's owner actually
    uses for the job (a genericized card can stop saying them, and then nothing routes). The
    catalog is house-side and never ships, and neither do real settings, so the override wins
    here while the shipped card stays generic."""
    root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
    out = {}
    if not root.is_dir():
        return out
    try:
        _children = sorted(root.iterdir())
    except OSError:
        return out
    for d in _children:
        try:
            # One unreadable FOLDER or card must cost ONE gloss, never the verb: rows()
            # holds the same line, and an unguarded read here took down write, install,
            # doctor AND the silent auto-refresh over a single chmod-000 card.
            card = d / "SKILL.md"
            if not card.is_file():
                continue
            head = card.read_text(encoding="utf-8-sig", errors="replace")[:4000]
        except OSError:
            continue
        _fm = re.match(r"---\s*\n(.*?)\n---", head, re.S)
        if not _fm:
            continue                  # no frontmatter, no loadable skill, no gloss
        m = re.search(r"^gloss:[ \t]*(.*?)[ \t]*$", _fm.group(1), re.M)
        if m:
            out[d.name] = m.group(1).strip().strip('"').strip("'")
    out.update(_house_glosses(cfg))
    return out


def note_block(cfg) -> str:
    """The PERMANENT copy, for a file that is re-sent every turn and survives a compaction.

    No cap applies here, which is the whole point: the 10,000-character cliff is a property of
    hook output, not of the boot config. This copy is the authoritative one; the hook is the
    safety net for when this block is stale or missing.
    """
    g = glosses(cfg)
    root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
    if not root.is_dir():
        return ""
    names = [d.name for d in sorted(root.iterdir()) if (d / "SKILL.md").is_file()]
    if not names:
        return ""
    body = ["- {}{}".format(n, " -- " + g[n] if n in g else "") for n in names]
    return ("_Generated by the skill_presence `write` verb and self-refreshed at session "
            "start. Do not hand-edit; edit the skill's own `gloss` -- or its settings' "
            "`house_gloss`, which wins -- instead._\n\n"
            "**{} ({}).** This list says WHAT EXISTS; the "
            "card says what it does -- load a skill's card before running its code. Never "
            "work from memory of a path.\n\n".format(
                "Skills installed for this agent" if harness(cfg) == "codex"
                else "Skills available to the `Skill` tool", len(names)) + "\n".join(body) + "\n")


# ---------------------------------------------------------------- the verbs

def cmd_restore(cfg, argv) -> int:
    """The hook entry point. FAILS OPEN, always: a bug here must never wedge a session."""
    try:
        part, total = 1, 1
        for a in argv:
            m = re.match(r"^--chunk=?(\d+)/(\d+)$", a)
            if m and int(m.group(1)) >= 1:
                part, total = int(m.group(1)), int(m.group(2))
        # Chunk 1 keeps the permanent copy current, on EVERY source and before any decision
        # about printing -- and BEFORE the payload parse, so malformed stdin can never cost
        # the refresh. A skill added or re-described since the last session is picked up
        # here, so the block can never quietly rot into a stale map.
        if part == 1:
            refresh(cfg)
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
        event = json.loads(raw) if raw.strip() else {}
        source = "compact" if event.get("hook_event_name") == "PostCompact" else event.get("source") or ""
        if source not in cfg.get("fire_on", ["compact"]):
            return 0
        built = chunk_payloads(cfg, force_n=total)
        if built and part <= len(built):
            # Windows pipes encode with the console codepage, not UTF-8: one em dash in a
            # description would raise, the fail-open catch would eat it, and the whole
            # catalog would silently vanish -- at the exact moment it exists to survive.
            try:
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
            sys.stdout.write(native_context(cfg, event.get("hook_event_name") or "SessionStart", built[part - 1]))
    except Exception:
        pass                      # silence is the safe failure for a SessionStart hook
    return 0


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


def note_guesses(cfg):
    return ("./AGENTS.md", str(Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) / "AGENTS.md")) if harness(cfg) == "codex" else ("./CLAUDE.md", "~/.claude/CLAUDE.md")


def note_path(cfg):
    """Where the permanent copy lives. Configured wins; otherwise FIND it, because asking a
    beginner to name their always-loaded config file is a decision they cannot make."""
    want = (cfg.get("primary_note") or "").strip()
    if want:
        return Path(os.path.expanduser(want))
    guesses = note_guesses(cfg)
    for guess in guesses:
        p = Path(os.path.expanduser(guess)).resolve()
        if p.is_file():
            return p
    return None


def _fences(cfg):
    name = cfg.get("fence_name") or "skill-catalog"
    return "<!-- BEGIN {} -->".format(name), "<!-- END {} -->".format(name)


class _NotUtf8(Exception):
    """The config file is not UTF-8. A file that cannot be read byte-exactly must be
    REFUSED, never rewritten: a lossy decode written back would silently corrupt the one
    file this program rewrites unattended forever."""


def _read_config(p):
    """The config file's text with its bytes preserved: no universal-newline translation,
    no BOM loss, and a STRICT decode -- a non-UTF-8 file (a UTF-16 save, a legacy
    codepage) raises rather than round-tripping through replacement characters."""
    data = p.read_bytes()
    bom = data.startswith(b"\xef\xbb\xbf")
    try:
        return (data[3:] if bom else data).decode("utf-8"), bom
    except UnicodeDecodeError as e:
        raise _NotUtf8("{} is not UTF-8 ({}); nothing was written. Re-save it as UTF-8, "
                       "then run this again.".format(p, e))


def _write_config(p, text, bom):
    """Atomic byte-exact write via a process-unique sibling temp file and rename: a kill
    or a full disk mid-write can never truncate the boot config, and two sessions writing
    at once cannot truncate each other's temp file."""
    # Onto the REAL file behind any symlink -- a dotfiles user's boot config is routinely
    # a link, and os.replace onto the link severs it while the tracked target silently
    # stops updating. The same law _settings_write states for the harness settings.
    dst = os.path.realpath(str(p))
    tmp = Path(dst + ".tmp-skill-presence.{}".format(os.getpid()))
    tmp.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    if os.path.exists(dst):
        try:
            # the file's own mode survives the rewrite -- the unattended refresh must not
            # quietly widen a 0600 config, forever, at every session start
            os.chmod(str(tmp), os.stat(dst).st_mode & 0o7777)
        except OSError:
            pass
    os.replace(str(tmp), dst)


class _BrokenFence(Exception):
    """A fence that cannot be safely written to: half a pair, a duplicated marker, or a
    reversed pair. Carries the sentence that says which."""


def _locate(text, begin, end):
    """((before, after), None) around exactly one healthy fence pair, or (None, why-not).

    ONE implementation for write, refresh, doctor and ensure_fence, so the four cannot disagree. Each
    check exists because its miss eats someone's file: a DUPLICATED marker makes a naive
    split claim everything between the copies, a REVERSED pair crashes the unpack, and a
    HALF pair invites a second pair whose writer then spans them both."""
    nb, ne = text.count(begin), text.count(end)
    if nb == 0 or ne == 0:
        return None, "missing"
    if nb > 1 or ne > 1:
        bad, cnt = (begin, nb) if nb > 1 else (end, ne)
        return None, ("the marker `{}` appears {} times; remove the extras so exactly one "
                      "pair remains".format(bad, cnt))
    b, e = text.index(begin), text.index(end)
    if e < b:
        return None, "the END marker sits before the BEGIN marker; swap them"
    return (text[:b], text[e + len(end):]), None


def ensure_fence(cfg, p) -> bool:
    """Append the fence pair if the file has none. Returns True when it added one.

    It APPENDS and never relocates: creating a fence is the difference between a stranger being
    up and running and a stranger being stuck, but MOVING one is a placement decision that
    belongs to whoever wrote the file.
    """
    begin, end = _fences(cfg)
    # _NotUtf8 propagates as itself: dressing an encoding problem as fence damage hands
    # the caller marker-repair advice for a file whose markers are fine.
    text, bom = _read_config(p)
    if begin not in text and end not in text:
        # An EMPTY file (the one install itself tells a user to create) gets the heading
        # at the top, not under two orphaned blank lines.
        lead = text.rstrip("\n") + "\n\n" if text.strip() else ""
        _write_config(
            p,
            lead
            + "## Skill catalog\n\nGenerated by `jaredrhod_skill_presence`. Everything between "
              "the fences is rewritten; edit a skill's own `gloss` instead.\n\n"
            + begin + "\n" + end + "\n",
            bom)
        return True
    # A DAMAGED FENCE IS NOT NO FENCE. One marker without its twin, a duplicated marker, or
    # a reversed pair would each let a later writer take text a human wrote -- so nothing is
    # appended and nothing is written until a human repairs the pair. The whole safety story
    # of this program is that it only ever writes between its own healthy markers.
    span, why = _locate(text, begin, end)
    if span is None:
        raise _BrokenFence("{} carries a broken `{}` fence ({}), so nothing was written "
                           "there.".format(p, cfg.get("fence_name", "skill-catalog"),
                                           "one marker is missing its twin"
                                           if why == "missing" else why))
    return False


def cmd_write(cfg) -> int:
    """Rewrite the fenced block in the boot config. Only ever substitutes BETWEEN the fences:
    a generator that decides its own placement eventually places something a human did not want."""
    p = note_path(cfg)
    if p is None or not p.is_file():
        configured = (cfg.get("primary_note") or "").strip()
        if configured:
            print("`primary_note` points at {}, which is not on disk. Fix that setting, "
                  "then run this again.".format(p))
        else:
            print("no config file found. Set `primary_note` in settings to your "
                  "always-loaded file -- and if you do not have one yet, create "
                  "{} (an empty file is fine) and run `install` again.".format(note_guesses(cfg)[-1]))
        return 1
    begin, end = _fences(cfg)
    try:
        text, bom = _read_config(p)
    except _NotUtf8 as e:
        print(str(e))
        return 1
    # WRITE NEVER INVENTS A FENCE. Placing a generated block is a decision about someone
    # else's file, and it belongs to `install`, where a human is watching. Here a missing
    # fence is reported and nothing is touched.
    if begin not in text and end not in text:
        print("no `{}` fence in {}.\nRun `install`, which places one with your consent, "
              "or add the two marker lines yourself where you want the block.".format(
                  cfg.get("fence_name", "skill-catalog"), p))
        return 1
    span, why = _locate(text, begin, end)
    if span is None:
        print("the `{}` fence in {} is broken: {}. Nothing was written; repair the "
              "markers, then run `write` again.".format(
                  cfg.get("fence_name", "skill-catalog"), p,
                  "one marker is missing its twin" if why == "missing" else why))
        return 1
    body = note_block(cfg)
    if not body:
        print("no skills found under `skills_root` ({}); nothing was written."
              .format(cfg.get("skills_root") or "~/.claude/skills"))
        return 1
    pre, post = span
    sep = "\r\n" if "\r\n" in text else "\n"  # a CRLF config keeps ONE line-ending style
    new = pre + begin + sep + body.replace("\n", sep) + end + post
    if new == text:
        print("permanent copy already current in {}".format(p))
        return 0
    _write_config(p, new, bom)
    _n = body.count("\n- ")
    print("wrote {} skill{} into {}".format(_n, "" if _n == 1 else "s", p))
    return 0


def refresh(cfg) -> None:
    """Rewrite the block with no output and no exceptions. THIS is what makes the permanent copy
    auto-updating rather than a chore someone has to remember: chunk 1 calls it on every
    SessionStart, so a description edited in any way at all is picked up at the next session
    boundary without anybody running a command."""
    try:
        p = note_path(cfg)
        if p is None or not p.is_file():
            return
        begin, end = _fences(cfg)
        try:
            text, bom = _read_config(p)
        except _NotUtf8:
            return       # unreadable byte-exactly: refuse unattended; doctor names it
        span, why = _locate(text, begin, end)
        if span is None:
            return       # missing or damaged: never create or repair a fence unattended
        body = note_block(cfg)
        if not body:
            return
        pre, post = span
        sep = "\r\n" if "\r\n" in text else "\n"  # a CRLF config keeps ONE style
        new = pre + begin + sep + body.replace("\n", sep) + end + post
        if new != text:
            _write_config(p, new, bom)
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
    copy of itself. Tokens rather than a tail-match, because a `##`-prefixed lookalike
    is not ours, and a stray space in the setting must not blind install to its own
    entries. The marker is NORMALISED to a single token (whitespace becomes `-`) on both
    the writing and the matching side, because a multi-word marker would otherwise never
    equal its own trailing tokens -- every install would stack another copy and uninstall
    would find nothing."""
    marker = "-".join(str(marker or "").split())
    if not marker:
        return False
    for line in str(command).splitlines():
        if line.strip().split()[-2:] == ["#", marker]:
            return True
    return False


def hook_cmd(cfg, part: int = 1, total: int = 1) -> str:
    # THE MARKER RIDES THE END OF THE COMMAND, never a line of its own. A leading
    # `#` line is a comment only to a Unix shell; a Windows shell reads it as a
    # command and the hook dies before it starts. Trailing, it is a comment in the
    # Unix form and in the Windows form, the two that install writes.
    #
    # THE EXISTENCE GUARD FAILS OPEN when this folder is gone. Without it, deleting or
    # moving the folder leaves wired commands whose interpreter exits 2 on the missing
    # script -- failing hooks in every session, with the program that could fix them gone.
    # Guarded, a missing script is a silent no-op until `uninstall` or a fresh `install`
    # cleans up. Written for the shell that will read it.
    script = HERE / "skill_presence.py"
    # THE GUARD AND THE RUN COMMAND ARE TWO THINGS, and QUOTING THE GUARD IS LOAD-BEARING.
    # `_cmd_runnable` strips the leading guards with a regex that expects a QUOTED path and
    # reads what is left as the interpreter; unquote this and a healthy hook reports broken.
    guard, run = _launcher()
    marker = "-".join((cfg.get("hook_marker") or "skill-presence").split()) or "skill-presence"
    if os.name == "nt":
        return codex_windows_command(guard, run, script, "restore --chunk={}/{}".format(part, total), marker)
    return '[ ! -x "{g}" ] || [ ! -f "{s}" ] || {r} "{s}" restore --chunk={p}/{t} # {m}'.format(
        g=guard, r=_posix_run(guard, run), s=script, p=part, t=total, m=marker)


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
                        "--tool", 'jaredrhod_skill_presence', "--verb", verb],
                       capture_output=True, timeout=20)
    except Exception:
        pass



def codex_compact_wiring(cfg, settings, install=False):
    if harness(cfg) != "codex":
        return 0
    marker = "-".join((cfg.get("hook_marker") or "skill-presence").split()) or "skill-presence"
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
    """Wire however many hook chunks the catalog currently needs, then write the permanent copy.
    Re-runnable: it replaces its own entries wholesale, so a changed chunk count self-corrects."""
    marker = "-".join((cfg.get("hook_marker") or "skill-presence").split()) or "skill-presence"
    # THE FENCE COMES FIRST. Wiring hooks and then failing on a broken fence would leave
    # them live with no permanent copy behind them; a BROKEN fence therefore stops the
    # install before anything is wired. (A machine with no config file at all still gets
    # its hooks -- the restore reads from disk and works without the block -- and `write`
    # then says what to set.) INSTALL IS WHERE A FENCE IS PLACED, and it is the only
    # place -- `write` refuses to invent one because unattended placement is a decision
    # about someone else's file, and here a human ran the installer, which is the consent
    # that decision needs.
    note = note_path(cfg)
    if note is not None and note.is_file():
        try:
            if ensure_fence(cfg, note):
                print("no fence found, so one was added at the end of {}".format(note))
        except _NotUtf8 as e:
            print(str(e))
            return 1
        except _BrokenFence as e:
            print("{}\nRepair the markers, then run `install` again.".format(e.args[0]))
            return 1
    # A FRESH COPY HAS ONLY THE EXAMPLE. The code runs off it, but customising (a
    # house_gloss, the fence name) needs a live file to edit -- so install creates it.
    live = (Path(os.environ.get("SKILL_LIVE_DIR") or HERE)
            / "jaredrhod_skill_presence_settings.json")
    if not live.is_file():
        ex = live.with_name("jaredrhod_skill_presence_settings.example.json")
        if ex.is_file():
            try:
                shutil.copy2(ex, live)
                print("created live settings from the example: {}".format(live))
            except OSError as e:
                print("NOTE: could not create the live settings file ({}); the example's "
                      "defaults stay in force.".format(e))
    # THE RESOLVED NOTE IS PINNED into live settings. `./CLAUDE.md` resolves against the
    # session's cwd at hook time, so an unpinned guess would refresh whichever project file
    # a session happens to sit in -- silently skipping the real one. Install is the moment
    # a human confirmed the target, so the answer is written down.
    if note is not None and not (cfg.get("primary_note") or "").strip():
        try:
            data = json.loads(live.read_text(encoding="utf-8-sig"))
            data["primary_note"] = str(note)
            live.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
            cfg["primary_note"] = str(note)
            print("pinned primary_note to {} so the hook's refresh cannot follow a "
                  "session's cwd into some other config file".format(note))
            if note != Path(os.path.expanduser(note_guesses(cfg)[-1])).resolve():
                print("NOTE: that is the config in the CURRENT folder -- if your "
                      "always-loaded file lives elsewhere, set `primary_note` yourself "
                      "and run `install` again.")
        except Exception as e:
            print("NOTE: could not pin primary_note into settings ({}); the hook refresh "
                  "may miss when sessions start in folders carrying their own config file."
                  .format(e))
    p, s = _load_claude(cfg)
    entries = s.setdefault("hooks", {}).setdefault("SessionStart", [])
    n = max(1, len(chunk_payloads(cfg)))
    kept = []
    for e in entries:
        _all = e.get("hooks", [])
        hks = [h for h in _all if not _is_ours(h.get("command", ""), marker)]
        # An entry emptied by removing OUR hooks goes; a foreign entry that was already
        # hookless is the user's to keep, exactly as they wrote it.
        if hks or not _all:
            e2 = dict(e)
            if "hooks" in e or hks:
                e2["hooks"] = hks
            kept.append(e2)
    fresh = [{"hooks": [native_handler(cfg, hook_cmd(cfg, i + 1, n))]}
             for i in range(n)]
    if kept + fresh == entries:
        print("hook already installed as {} chunk(s); nothing changed".format(n))
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        backed_up = p.is_file()  # nothing to back up on a fresh machine
        if backed_up:
            shutil.copy2(p, str(p) + ".bak-skill-presence")
        s["hooks"]["SessionStart"] = kept + fresh
        codex_compact_wiring(cfg, s, install=True)
        _settings_write(p, s, "skill-presence-settings")
        _account(cfg, p, "install")
        # The backup line only when a backup exists: a fresh machine has nothing to copy,
        # and promising one anyway is a false safety claim about the highest-stakes file
        # this program touches.
        print("installed: {} SessionStart chunk(s){}".format(
            n, " (backup at {}.bak-skill-presence)".format(p) if backed_up
               else " (no earlier settings file to back up)"))
        print("the wired commands carry this folder's path; if you move the folder, run "
              "`install` again from its new home")
    if os.environ.get("SKILL_LIVE_DIR"):
        print("NOTE: SKILL_LIVE_DIR is set for this install; the WIRED hooks read their "
              "settings beside the script ({}) unless the variable is exported for every "
              "session too.".format(HERE))
    return cmd_write(cfg)


def cmd_uninstall(cfg) -> int:
    p, s = _load_claude(cfg)
    marker = "-".join((cfg.get("hook_marker") or "skill-presence").split()) or "skill-presence"
    entries = s.get("hooks", {}).get("SessionStart", [])
    kept, removed = [], codex_compact_wiring(cfg, s)
    for e in entries:
        had = e.get("hooks", [])
        hks = [h for h in had if not _is_ours(h.get("command", ""), marker)]
        removed += len(had) - len(hks)
        if hks or not had:
            e2 = dict(e)
            if "hooks" in e or hks:
                e2["hooks"] = hks
            kept.append(e2)
    if not removed:
        print("not installed; nothing changed")
        return 0
    if p.is_file():
        # ITS OWN BACKUP NAME, never install's. Sharing one name means uninstalling
        # DESTROYS the pre-install copy -- the only record of what the settings looked
        # like before this skill ever touched them, and the one a person reaches for when
        # an uninstall goes wrong.
        shutil.copy2(p, str(p) + ".bak-skill-presence-uninstall")
    s["hooks"]["SessionStart"] = kept
    _settings_write(p, s, "skill-presence-settings")
    _account(cfg, p, "uninstall")
    print("uninstalled: {} SessionStart chunk(s) removed. The fenced block in {} is left "
          "alone; delete it by hand if you want it gone."
          .format(removed, note_path(cfg) or "your config file"))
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
    # leaves the quote unbalanced and condemns a hook that runs perfectly well.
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
    """Every number here is rendered as a VERDICT against the cap, never as a neutral fact.
    A byte count printed without the cap beside it hides a payload already being truncated."""
    p, s = _load_claude(cfg)
    marker = "-".join((cfg.get("hook_marker") or "skill-presence").split()) or "skill-presence"
    installed = [h.get("command", "")
                 for e in s.get("hooks", {}).get("SessionStart", [])
                 for h in e.get("hooks", []) if _is_ours(h.get("command", ""), marker)]
    limit = int(cfg.get("hook_output_limit", 10000))
    on_example = bool(SETTINGS_IN_FORCE) and SETTINGS_IN_FORCE[0].name.endswith(".example.json")
    if SETTINGS_IN_FORCE:
        _f = SETTINGS_IN_FORCE[0]
        print("settings in force : {}{}".format(
            _f.name, "  <- THE EXAMPLE, not your live file (install creates the live one)"
            if on_example else ""))
    root = Path(os.path.expanduser(cfg.get("skills_root") or "~/.claude/skills"))
    print("skills root       : {}{}".format(
        root, "" if root.is_dir() else
        ("  <- NOT A FOLDER (a file sits at that path)" if root.exists()
         else "  <- DOES NOT EXIST")))
    ceiling = int(cfg.get("chunk_ceiling", 9000))
    ok = bool(installed) and root.is_dir()
    if not codex_compact_ok(cfg, s, marker):
        print("SessionStart compact delivery is missing or stale; run install again.")
        ok = False
    # EVERY wired chunk is judged, not just the first: chunks 2..N can go dead alone
    # (a moved folder after a partial re-install), and a check that samples one command
    # vouches for the rest on no evidence.
    probs = [x for x in (_cmd_runnable(c) for c in installed) if x]
    print("wired command     : {}".format(
        ("{} ({} of {} chunks fail)".format(probs[0], len(probs), len(installed)) if probs
         else "runnable ({} checked)".format(len(installed)))
        if installed else "(not wired)"))
    ok = ok and not probs

    # Compare each installed chunk with the command currently generated for that chunk.
    if installed:
        want = sorted(hook_cmd(cfg, i, len(installed)) for i in range(1, len(installed) + 1))
        stale = sorted(c.strip() for c in installed) != [w.strip() for w in want]
        print("wired is CURRENT  : {}".format(
            "no -- re-run `install`; the wired commands are not what install writes today"
            if stale else "yes"))
        ok = ok and not stale

    print("hook chunks wired : {}".format(len(installed) if installed else "NONE"))
    print("harness cap       : {} chars per hook output; local ceiling {}".format(limit, ceiling))
    if ceiling > limit:
        print("  -> `chunk_ceiling` ({}) is ABOVE the harness cap ({}); the code clamps to "
              "the cap, so the extra headroom is imaginary".format(ceiling, limit))
        ceiling = limit
    if not installed:
        print("  -> run `install`")

    # The natural chunking is what the catalog NEEDS today; the forced one is what the
    # wired entries can DELIVER. When need outgrows wired, restore steps descriptions down
    # the ladder to fit -- survivable by design, but never silently healthy.
    natural = chunk_payloads(cfg)
    built = chunk_payloads(cfg, force_n=len(installed) or None)
    if installed and len(natural) > len(installed):
        print("  -> the catalog now needs {} chunk(s) but {} are wired: descriptions are "
              "being SHORTENED to fit. Run `install`.".format(len(natural), len(installed)))
        ok = False
    for i, b in enumerate(built, 1):
        if len(b) <= ceiling:
            verdict = "OK"
        elif len(b) <= limit:
            verdict = "OVER LOCAL CEILING"
            ok = False
        else:
            verdict = "*** OVER HARNESS CAP: would be cut to 2,000 chars ***"
            ok = False
        print("  {:<16}: {} chars, headroom {}  {}".format(
            "chunk {}/{}".format(i, len(built)), len(b), ceiling - len(b), verdict))

    r = rows(cfg)
    # The block lists every folder with a card; the hook payload only carries the ones
    # whose description parsed. A gap between the two is a skill silently absent from
    # the restore, which is the failure class this whole program exists to end.
    row_names = {x[2:].split(":", 1)[0].strip() for x in r}
    all_names = ([d.name for d in sorted(root.iterdir()) if (d / "SKILL.md").is_file()]
                 if root.is_dir() else [])
    unlisted = [n for n in all_names if n not in row_names]
    if unlisted:
        print("skills with NO readable description (absent from the HOOK payload): {}"
              "  -> fix that card's `description:` line".format(", ".join(unlisted)))
        ok = False
    if on_example:
        ok = False
    if r:
        per = sum(len(x) for x in r) // len(r)
        capacity = (ceiling - HEADER_EST) * max(1, len(installed) or len(built))
        print("skills            : {} (~{} chars each)".format(len(r), per))
        print("room left         : ~{} more skills before another chunk is needed".format(
            max(0, capacity // max(1, per) - len(r))))
    else:
        print("skills            : 0")
        print("room left         : (nothing to size until the skills root holds a skill)")

    note = note_path(cfg)
    begin, end = _fences(cfg)
    if note is None or not note.is_file():
        # Two different problems, two different fixes: an unset setting needs SETTING, a
        # set one pointing at nothing needs the path fixed -- telling someone to set a
        # setting they already set sends them in a circle.
        if (cfg.get("primary_note") or "").strip() and note is not None:
            print("permanent copy    : `primary_note` points at {}, which is not on disk "
                  "-> fix that setting".format(note))
        else:
            print("permanent copy    : NO CONFIG FILE FOUND -> set `primary_note` in settings")
        ok = False
    else:
        try:
            text, _bom = _read_config(note)
        except _NotUtf8 as e:
            print("permanent copy    : UNREADABLE -- {}".format(e))
            text = ""
            ok = False
        if not text:
            pass
        elif begin not in text and end not in text:
            print("permanent copy    : NO FENCE in {} -> run `install`".format(note))
            ok = False
        else:
            span, why = _locate(text, begin, end)
            if span is None:
                print("permanent copy    : BROKEN FENCE in {} ({}) -> repair the markers "
                      "by hand".format(note, "one marker is missing its twin"
                                       if why == "missing" else why))
                ok = False
            else:
                body = note_block(cfg)
                # An empty block would pass a bare `in` test against ANY text, so a missing
                # or empty skills root must refuse to judge rather than print CURRENT over
                # a stale map -- a stale map believed is the failure this program ends.
                if not body:
                    print("permanent copy    : CANNOT JUDGE -- no skills under {}, so there "
                          "is nothing to compare the block against".format(root))
                    ok = False
                elif body not in text and body.replace("\n", "\r\n") not in text:
                    # the CRLF form counts as current too, or a Windows-edited config
                    # would read STALE forever against the LF-built block
                    print("permanent copy    : STALE in {} -> run `write`".format(note))
                    ok = False
                else:
                    print("permanent copy    : CURRENT in {}".format(note))

    # The only question a stranger actually has before installing something, answered plainly
    # rather than left to be discovered. Derived from the machine, never from a hand-set field.
    print("what install puts on your machine:")
    print("  - {} SessionStart hook entr{} in {}".format(
        len(installed) or len(built), "y" if (len(installed) or len(built)) == 1 else "ies", p))
    print("  - one fenced block in {}".format(note if note else "your config file"))
    print("  - a live settings file beside the script (created by install when you had none)")
    # Named individually, because install and uninstall write DIFFERENT files and a reader
    # deciding what is safe to delete needs to know which one is which.
    for _suffix, _when in ((".bak-skill-presence", "the last install"),
                           (".bak-skill-presence-uninstall", "the last uninstall")):
        if Path(str(p) + _suffix).is_file():
            print("  - {}{} -- a backup of your harness settings from {}"
                  .format(p.name, _suffix, _when))
    if cfg.get("audit_recorder"):
        print("  - calls your configured audit_recorder on install/uninstall")
    print("  - no scheduled job, no daemon, no credential, no OS permission, and no network use by this program")
    return 0 if ok else 1


HOOK_VERBS = ("restore",)


# --------------------------------------------------------------------------- the suite
#
# EVERY CASE BUILDS ITS OWN SKILLS FOLDER AND ITS OWN CONFIG FILE IN A TEMP DIRECTORY.
# Nothing here reads this machine's real skills, real settings or real boot config -- a suite
# that did would prove the machine rather than the skill, and would fail on every other one.
#
# WHAT IT AIMS AT: the two laws in the code and the cliff that produced this skill. `restore`
# fails open on anything; `write` only ever substitutes between ONE HEALTHY fence pair and
# refuses a damaged one rather than guessing; the catalog is chunked so no piece exceeds the
# harness cap, because one character over costs four fifths of the payload rather than the
# overflow; and a slice that still will not fit DEGRADES rather than going silent.

def _t_box():
    import tempfile
    return tempfile.mkdtemp(prefix="presence-t-")


def _t_skill(root, name, desc):
    d = Path(root) / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        "---\nname: {}\ndescription: {}\n---\n# {}\n".format(name, desc, name),
        encoding="utf-8")


def _t_cfg(box, note_text=None, n_skills=3, desc=None, **over):
    skills = Path(box) / "skills"
    skills.mkdir(parents=True, exist_ok=True)
    for i in range(n_skills):
        _t_skill(skills, "t_skill_%02d" % i, desc or "USE WHEN you need thing %d. Load first." % i)
    note = Path(box) / "BOOT.md"
    if note_text is None:
        note_text = "# Boot\n\nhand written above\n\n<!-- BEGIN t-cat -->\nold\n<!-- END t-cat -->\n\nhand written below\n"
    note.write_text(note_text, encoding="utf-8")
    cfg = {"skills_root": str(skills), "primary_note": str(note), "fence_name": "t-cat",
           "claude_settings": str(Path(box) / "settings.json"), "hook_marker": "t-presence",
           "fire_on": ["compact"], "hook_output_limit": 10000, "chunk_ceiling": 9000}
    cfg.update(over)
    (Path(box) / "jaredrhod_skill_presence_settings.json").write_text(
        json.dumps(cfg), encoding="utf-8")
    return cfg, note


def _t_run(box, args, payload=""):
    env = dict(os.environ, SKILL_LIVE_DIR=str(box))
    r = subprocess.run([sys.executable, str(HERE / "skill_presence.py")] + args,
                       input=payload, capture_output=True, text=True, env=env, timeout=90)
    return r.returncode, r.stdout, r.stderr


def run_tests() -> int:
    import shutil
    cases, failures = [], []

    def case(name):
        def deco(fn):
            cases.append((name, fn))
            return fn
        return deco

    @case("an empty gloss cannot copy the next frontmatter key into the catalog")
    def _(box):
        cfg, note = _t_cfg(box, n_skills=1)
        card = Path(cfg["skills_root"]) / "t_skill_00/SKILL.md"
        card.write_text("---\nname: t_skill_00\ngloss:   \nshare: testing\ndescription: USE WHEN needed\n---\n", encoding="utf-8")
        code, out, err = _t_run(box, ["write"])
        assert code == 0, out + err
        body = note.read_text(encoding="utf-8")
        assert "- t_skill_00" in body, body
        assert "share: testing" not in body

    @case("restore prints the catalog on the source it is configured to fire on")
    def _(box):
        _t_cfg(box)
        code, out, err = _t_run(box, ["restore", "--chunk=1/1"], '{"source":"compact"}')
        assert code == 0, err
        assert "t_skill_00" in out, out

    @case("restore stays SILENT on a source it is not configured for")
    def _(box):
        _t_cfg(box)
        code, out, err = _t_run(box, ["restore", "--chunk=1/1"], '{"source":"startup"}')
        assert code == 0, err
        assert "t_skill_00" not in out, "it printed on a source it should ignore: " + out

    @case("restore FAILS OPEN on garbage stdin")
    def _(box):
        _t_cfg(box)
        code, out, err = _t_run(box, ["restore", "--chunk=1/1"], "not json {{{")
        assert code == 0, err
        assert "Traceback" not in err, err

    @case("restore FAILS OPEN when the skills folder does not exist at all")
    def _(box):
        _t_cfg(box, skills_root=str(Path(box) / "nope"))
        code, out, err = _t_run(box, ["restore", "--chunk=1/1"], '{"source":"compact"}')
        assert code == 0, err
        assert "Traceback" not in err, err

    @case("write substitutes BETWEEN the fence and leaves what a human wrote alone")
    def _(box):
        _, note = _t_cfg(box)
        code, out, err = _t_run(box, ["write"])
        body = note.read_text(encoding="utf-8")
        assert "hand written above" in body, "it ate text above the fence"
        assert "hand written below" in body, "it ate text below the fence"
        assert "t_skill_00" in body, body[:300]
        assert "old" not in body, "the previous block survived"

    @case("write REFUSES a note with no fence rather than inventing one")
    def _(box):
        _, note = _t_cfg(box, note_text="# Boot\n\nno fence here at all\n")
        code, out, err = _t_run(box, ["write"])
        body = note.read_text(encoding="utf-8")
        assert "t_skill_00" not in body, "it invented a fence and wrote into the file"
        assert code != 0 or "fence" in (out + err).lower(), out + err

    @case("write REFUSES a DUPLICATED marker instead of claiming everything between the copies")
    def _(box):
        txt = ("# Boot\n<!-- BEGIN t-cat -->\na\n<!-- END t-cat -->\nKEEP ME\n"
               "<!-- BEGIN t-cat -->\nb\n<!-- END t-cat -->\n")
        _, note = _t_cfg(box, note_text=txt)
        code, out, err = _t_run(box, ["write"])
        body = note.read_text(encoding="utf-8")
        assert "KEEP ME" in body, "it swallowed the text between two fence pairs"

    @case("write REFUSES a REVERSED pair rather than crashing on the unpack")
    def _(box):
        txt = "# Boot\n<!-- END t-cat -->\nMIDDLE\n<!-- BEGIN t-cat -->\n"
        _, note = _t_cfg(box, note_text=txt)
        code, out, err = _t_run(box, ["write"])
        assert "Traceback" not in err, err
        assert "MIDDLE" in note.read_text(encoding="utf-8")

    @case("no chunk ever exceeds the harness cap -- the cliff that produced this skill")
    def _(box):
        cfg, _n = _t_cfg(box, n_skills=60,
                         desc="USE WHEN " + ("a fairly wordy trigger sentence " * 6) + "Load the card first.")
        import importlib, sys as _s
        _s.path.insert(0, str(HERE))
        m = importlib.import_module("skill_presence")
        built = m.chunk_payloads(cfg)
        assert built, "nothing was built"
        for i, p in enumerate(built, 1):
            assert len(p) <= cfg["hook_output_limit"], \
                "chunk {} is {} chars, over the {} cap".format(i, len(p), cfg["hook_output_limit"])

    @case("a catalog too big for one chunk is SPLIT, not trimmed to fit")
    def _(box):
        cfg, _n = _t_cfg(box, n_skills=80,
                         desc="USE WHEN " + ("a fairly wordy trigger sentence " * 6) + "Load the card first.")
        import importlib, sys as _s
        _s.path.insert(0, str(HERE))
        m = importlib.import_module("skill_presence")
        built = m.chunk_payloads(cfg)
        assert len(built) > 1, "80 wordy skills fitted in one chunk; the split never happened"
        joined = "".join(built)
        for i in range(80):
            assert "t_skill_%02d" % i in joined, "skill %d vanished instead of being split" % i

    @case("a slice that still will not fit DEGRADES rather than going silent")
    def _(box):
        cfg, _n = _t_cfg(box, n_skills=40,
                         desc="USE WHEN " + ("wordy " * 40) + "Load the card first.",
                         hook_output_limit=1200, chunk_ceiling=1200)
        import importlib, sys as _s
        _s.path.insert(0, str(HERE))
        m = importlib.import_module("skill_presence")
        built = m.chunk_payloads(cfg, force_n=1)
        assert built, "it went silent instead of degrading"
        assert "t_skill" in "".join(built), "the names themselves vanished"

    for name, fn in cases:
        box = _t_box()
        try:
            fn(box)
            print("  ok    {}".format(name))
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
    verb = sys.argv[1] if len(sys.argv) > 1 else ""
    # THE FAIL-OPEN LAW COVERS THE SETTINGS READ TOO. These verbs are wired as hooks, so
    # they sit in front of real work: with no readable settings a hook must pass silently,
    # never spend a traceback on every session start. The human-run verbs still say what is wrong.
    try:
        cfg = settings()
    except Exception as e:
        if verb in HOOK_VERBS:
            return 0
        f = SETTINGS_IN_FORCE[0] if SETTINGS_IN_FORCE else "the settings file"
        if isinstance(e, FileNotFoundError):
            # both files gone: the raise already says to restore the download, and
            # advising a copy of the example -- the file just reported missing -- is
            # sending the reader in a circle
            print(str(e))
        else:
            print("cannot read this skill's settings ({}): {}\nFix that file -- or copy "
                  "the shipped `*_settings.example.json` to the live name if none exists "
                  "yet -- then run this again.".format(f, e))
        return 2
    args = sys.argv[1:]
    usage = "usage: skill_presence.py restore|write|install|uninstall|doctor|test"
    if not args:
        print(usage)
        return 2
    if args[0] == "restore":
        return cmd_restore(cfg, args[1:])
    if args[0] == "test":
        return run_tests()
    verbs = {"write": cmd_write, "install": cmd_install,
             "uninstall": cmd_uninstall, "doctor": cmd_doctor}
    if args[0] not in verbs:
        print(usage)
        return 2
    return verbs[args[0]](cfg)


if __name__ == "__main__":
    sys.exit(main())
