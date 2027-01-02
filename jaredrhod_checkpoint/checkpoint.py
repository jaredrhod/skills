#!/usr/bin/env python3
"""The checkpoint: a notes ritual, not a machine audit.

WHAT A CHECKPOINT IS. Editing notes is not checkpointing. Notes get edited all day. A checkpoint
is the deliberate act of making the notes true again after a stretch of work: the daily note
written, every note touched since the last checkpoint still matching reality, and every one of
them obeying the notes' rules.

WHY IT MATTERS. A memory that drifts is worse than no memory, because a future session reads it
and believes it. The specific failure this exists to stop: a note gets updated early in a
session, the work continues, and by the end what was written has stopped being true. Nobody
goes back.
Nothing is broken, nothing errors, and the notes quietly start lying.

WHAT IT DOES NOT DO. It has no opinion on content. It will not tell you what a daily-note entry
should say or how to word a correction. It tells you WHAT is owed; the how is yours. Then, after
you have done it, it CHECKS the work. That second half is where it earns its keep: not "did you
mean to" but "is it there, and is it right."

THE RULES LIVE HERE, in `notes_rules.py` beside this program, and verify runs them scoped to
the window. A checker that borrows its rules from a second program has teeth and no rulebook
wherever that program is missing; one folder holds both, so there is one place a rule can be
wrong and no way to copy the checker anywhere without its rules.
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent

# A CHECK THAT DID NOT RUN IS NOT A CHECK THAT PASSED. An optional helper that is
# absent returns this rather than an empty result, so a report can say SKIPPED
# where it would otherwise print a green ok nobody earned.
#
# It is an EMPTY LIST rather than a bare marker, and that shape is the whole point: every
# caller that only counts or iterates keeps working untouched, and only the places that
# must tell "not installed" apart from "nothing found" ask with `is ABSENT`. A marker
# every consumer has to be taught about is one the next consumer will not be -- and it
# crashes the first time somebody calls len() on it.
class _Absent(list):
    __slots__ = ()


ABSENT = _Absent()


# A helper that EXISTS but delivered no verdict -- it crashed, or exited without a result.
# The same empty-list shape as _Absent and for the same reason: every caller that only
# counts or iterates keeps working, and only the report needs to tell "could not run" from
# "found nothing", which it asks by type. Carries the reason so the report can say it.
class _Unrunnable(list):
    __slots__ = ("why",)

    def __init__(self, why=""):
        super().__init__()
        self.why = why


def settings_path() -> Path:
    return Path(os.environ.get("SKILL_LIVE_DIR") or HERE) / "jaredrhod_checkpoint_settings.json"


def settings() -> dict:
    """This install's settings.

    A FRESH DOWNLOAD HAS ONLY THE EXAMPLE, because the live file never ships. Falling back to
    it means the first command a downloader runs WORKS -- reporting that nothing is wired yet
    -- instead of dying on a missing file before it can say anything useful. Copying the
    example to the live name is how they start customising, and nothing here ever writes to
    the example itself."""
    f = settings_path()
    if not f.exists():
        example = f.with_name("jaredrhod_checkpoint_settings.example.json")
        if example.is_file():
            f = example
        else:
            sys.exit("checkpoint: no settings at {}, and the shipped example is missing too;"
                     "\nrestore the folder from the download.".format(f))
    try:
        return json.loads(f.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        sys.exit("checkpoint: the settings file {} is not valid JSON ({}).\n"
                 "Fix it, then run this again.".format(f, e))


def val(cfg, key, default=None, required=False):
    """A settings value, treating an UNFILLED EXAMPLE PLACEHOLDER as absent.

    The example ships `REPLACE_ME` markers so a downloader can see what each key is for. A
    marker that survives into the code is not a value: used as one it becomes a path nobody
    meant, and the failure arrives as a stack trace instead of a sentence. Where the code
    has a sensible default the marker falls back to it; where nothing sane can be assumed,
    this stops and says which key, in which file, needs filling in."""
    v = cfg.get(key)
    if isinstance(v, str) and v.strip().startswith("REPLACE_ME"):
        v = None
    if (v is None or v == "") and required:
        sys.exit("checkpoint: `{}` is not filled in yet.\nOpen {} and set it, then run "
                 "this again.".format(key, settings_path()))
    return default if (v is None or v == "") else v


def notes_dir(cfg) -> Path:
    p = Path(os.path.expanduser(val(cfg, "notes_root", required=True)))
    # A NOTES FOLDER THAT IS NOT THERE MUST NOT VERIFY GREEN. Walking a missing root finds
    # nothing, and "nothing changed" plus "nothing to verify" then reads as a clean pass on
    # a machine where the setting points at nothing. Stop with a sentence instead.
    if not p.is_dir():
        sys.exit("checkpoint: `notes_root` points at {}, which is not a folder on this "
                 "machine.\nOpen {} and fix it, then run this again.".format(p, settings_path()))
    return p


def state_dir(cfg) -> Path:
    d = Path(os.path.expanduser(val(cfg, "data_dir", "~/.agent/data/checkpoint")))
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_file(cfg) -> Path:
    return state_dir(cfg) / "last-checkpoint.json"


def last_mark(cfg) -> float:
    f = state_file(cfg)
    if not f.exists():
        return 0.0
    try:
        return float(json.loads(f.read_text(encoding="utf-8-sig")).get("at", 0))
    except Exception:
        return 0.0


def skipped(cfg, rel: str) -> bool:
    # separators normalised so the nested-folder test holds on Windows too, and
    # unfilled placeholder entries are ignored rather than matched
    rel = rel.replace("\\", "/")
    dirs = [s for s in cfg.get("skip_dirs", [".git", ".trash"])
            if s and not str(s).startswith("REPLACE_ME")]
    # matched as path SEGMENTS, never raw prefixes: skipping `Dev` must not also skip
    # `Development plan.md`
    return any(rel == s or rel.startswith(s + "/") or "/{}/".format(s) in rel
               for s in dirs)


OPEN_HEADING = re.compile(
    r"^#{2,4} +(open|still open|open items?|open on|outstanding|owed|todo|waiting on)\b.*$",
    re.M | re.I)


# AN OPEN-WORK SECTION IS ONE THAT STILL ASKS FOR SOMETHING, and asking looks like a list.
# A heading matches on a word, so `## Owed and now paid` and `### Open items (all dead)` both
# trip it while being pure record -- and a section a window RESOLVED into prose is not open
# either, however it is titled.
#
# The rules' own second-board audit already draws the line here: it reports a note only
# when there are bullets under the heading. This drew it somewhere else, so the two disagreed
# and this one refused windows that audit was happy with. Same test now, one line of truth.
_ACTIONABLE = re.compile(r"^\s*[-*+] +(\[[ x]\] +)?\S", re.M)


def _asks_for_something(section: str) -> bool:
    """Does this section still carry list items, or has it become prose?"""
    return bool(_ACTIONABLE.search(section))


def open_sections(text):
    """Every open-work section that still ASKS for something. Prose-only ones are excluded."""
    out = []
    for m in OPEN_HEADING.finditer(text):
        start = m.end()
        nxt = re.search(r"^#{1,4} ", text[start:], re.M)
        body = text[start:start + (nxt.start() if nxt else len(text) - start)].strip()
        if _asks_for_something(body):
            out.append(body)
    return out


def open_sections_hash(text):
    """A fingerprint of every open-work section in a note, or None when it keeps none.

    ONLY the sections, never the whole note -- that distinction is the entire point. A note
    can be edited all day while the list of what is still owed inside it sits untouched and
    quietly goes out of date, and a whole-file clock cannot tell those apart."""
    parts = open_sections(text)
    if not parts:
        return None
    import hashlib
    return hashlib.sha256("\n".join(parts).encode("utf-8", "replace")).hexdigest()[:16]


def open_sections_size(text) -> int:
    """How MUCH the open-work sections are asking for, in characters.

    THE HASH SAYS THE LIST CHANGED; THIS SAYS WHETHER IT SHRANK, and only the second can
    tell RESOLVING from REWORDING. Counting list items was tried first and thrown away:
    a real open-work section is as often prose as bullets, and on the note that exposed
    this whole gap it counted zero. Characters have no opinion about formatting.

    Deliberately crude. It cannot be right about what a section MEANS -- it only has to be
    right about whether the ask got smaller, which is a fact rather than a judgement."""
    n = 0
    for body in open_sections(text):
        n += len(body)
    return n


def open_state_file(cfg) -> Path:
    return state_dir(cfg) / "open_sections.json"


def read_open_state(cfg) -> dict:
    try:
        return json.loads(open_state_file(cfg).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def unrevisited_open_lists(cfg, changed_rels):
    """Notes edited in THIS window whose own open-work list was not part of the edit.

    THE FAILURE, exactly. A note's open list asked for work that had been finished minutes
    earlier. Three later sessions edited that same note and not one of them re-read the
    list, so it went on asking. Nothing caught it: it carried no ticked box, its wording was
    ordinary prose, and the note itself kept changing so no staleness clock fired either.

    THE SIGNAL IS STRUCTURAL, NOT SEMANTIC, which is why it works where reading the words
    does not. It never asks whether a claim is true -- no program can. It asks whether you
    touched the note and left its open list alone, which is a fact about what changed. Three
    text-matching approaches were built and measured against a real notes folder before this
    one: hunting claim language, pairing subjects with completion words in the daily record,
    and flagging counts typed into prose. All three sat near one true finding in five, and a
    check nobody believes teaches its reader to skim.

    The baseline is set at `close`, so a note is never flagged the first time it is seen."""
    root = notes_dir(cfg)
    prev = read_open_state(cfg)
    # THE BOARD IS THE DESTINATION, NEVER A SOURCE. Its open-work section is the whole point
    # of the note, and the instruction this check enforces is "move it to the board" -- which
    # cannot be satisfied by a note that IS the board. Left in, curating the board reads as
    # rewording a stale list and the check demands the board gain an item to clear a change
    # to itself. Found the first time the grew/shrank rule ran on a real window.
    _board = board_path(cfg)
    _board_rel = None
    if _board:
        try:
            _board_rel = str(_board.relative_to(root))
        except ValueError:
            _board_rel = None
    out = []
    for rel in changed_rels:
        if _board_rel and rel == _board_rel:
            continue
        was = prev.get(rel)
        if not was:
            continue                       # no baseline yet; close will set one
        was_hash, was_size = (was, None) if isinstance(was, str) else (was[0], was[1])
        p = root / rel
        try:
            body = p.read_text(errors="replace", encoding="utf-8-sig")
        except OSError:
            continue
        now = open_sections_hash(body)
        if not now:
            continue
        if now == was_hash:
            out.append((rel, "untouched"))
        elif was_size is not None and open_sections_size(body) > was_size:
            # CHANGED, AND IT GREW. The caller decides whether that is resolution or
            # rewording, because only it knows whether the board moved.
            out.append((rel, "grew"))
    return out


def write_open_state(cfg, changed_rels):
    """Re-baseline at close: whatever the open lists say now is what the next window
    measures against."""
    root = notes_dir(cfg)
    st = read_open_state(cfg)
    for rel in changed_rels:
        try:
            body = (root / rel).read_text(errors="replace", encoding="utf-8-sig")
        except OSError:
            continue
        h = open_sections_hash(body)
        if h:
            st[rel] = [h, open_sections_size(body)]
        else:
            st.pop(rel, None)
    try:
        open_state_file(cfg).write_text(json.dumps(st, indent=2), encoding="utf-8")
    except OSError:
        pass


def touched(cfg, since: float):
    """Notes changed since the mark, newest last."""
    root = notes_dir(cfg)
    out = []
    for p in root.rglob("*.md"):
        rel = str(p.relative_to(root))
        if skipped(cfg, rel):
            continue
        try:
            m = p.stat().st_mtime
        except OSError:
            continue
        if m > since:
            out.append((m, rel))
    return sorted(out)


def links_in(text):
    """Wikilink targets, normalised to the NOTE NAME: `[[Projects/Widget]]`,
    `[[Widget.md]]` and `[[Widget|shown text]]` all reference the note `Widget`, and the
    drift list compares against note stems -- a target left path-qualified would silently
    never match, and the miss prints as a clean pass."""
    out = set()
    for m in re.finditer(r"\[\[([^\]]+)\]\]", text):
        t = m.group(1).split("|")[0].split("#")[0].strip()
        t = t.replace("\\", "/").rsplit("/", 1)[-1]
        if t.lower().endswith(".md"):
            t = t[:-3]
        if t:
            out.add(t)
    return out


def neighbourhood(cfg, changed_rels):
    """THE DRIFT LIST. A program cannot judge whether a reference went wrong, but it can put the
    short list of suspects in front of a human instead of relying on anyone's memory.

    ONE of the two drift signals: a note that REFERENCES something you changed and did not
    itself change, so it describes a thing whose truth just moved. The other signal -- a note
    touched EARLY in a long window -- is judged in `owed`, where the window's span is known."""
    root = notes_dir(cfg)
    changed_set = set(changed_rels)

    # HUB NOTES ARE EXCLUDED, and this is the whole calibration. Everything links to the tree's
    # index and its open-work note, so changing one of those flagged half the tree as possible
    # drift on the first run: 21 referrers, where the honest count was two. A link to a
    # hub is STRUCTURAL, not a claim about the hub's contents. The signal is the opposite shape:
    # if three notes reference what you changed, those three probably describe it.
    inbound = {}
    all_notes = []
    dd = val(cfg, "daily_dir")
    _daily_base = os.path.normpath(str(root / os.path.expanduser(dd))) if dd else None

    def _is_daily(rel):
        if _daily_base is None:
            return False
        cand = os.path.normpath(str(root / rel))
        return cand == _daily_base or cand.startswith(_daily_base + os.sep)

    for q in root.rglob("*.md"):
        r = str(q.relative_to(root))
        if skipped(cfg, r):
            continue
        try:
            ls = links_in(q.read_text(errors="replace", encoding="utf-8-sig"))
        except OSError:
            continue
        all_notes.append((r, ls))
        # Daily notes vote for NOTHING here: a subject mentioned in three weeks of daily
        # entries would read as a hub and lose its drift signal -- and the daily-mentioned
        # subjects are exactly the actively-worked ones the signal exists for. The same
        # frozen-history test that keeps dailies out of the referrer list keeps them out
        # of the hub count.
        if _is_daily(r):
            continue
        for name in ls:
            inbound[name] = inbound.get(name, 0) + 1

    try:
        cap = int(cfg.get("hub_link_cap", 15))
    except (TypeError, ValueError):
        cap = 15
    changed_names = {Path(r).stem for r in changed_rels if inbound.get(Path(r).stem, 0) <= cap}
    referrers = []
    for rel, ls in all_notes:
        if rel in changed_set:
            continue
        if _is_daily(rel):
            continue  # frozen history; a link there records that day, correctly
        hits = ls & changed_names
        if hits:
            referrers.append((rel, sorted(hits)))
    skipped_hubs = sorted({Path(r).stem for r in changed_rels} - changed_names)
    return referrers, skipped_hubs


def named_by(cfg, changed_rels, outside):
    """THE SECOND HALF OF THE DRIFT LIST: notes that NAME what you changed without linking it.

    `neighbourhood` above follows wikilinks, and a link is the only thing it can see. The
    notes most likely to describe a subject are tracking notes, indexes and plans -- and
    those routinely name a thing dozens of times in prose while linking it never. Such a
    note is structurally invisible to a link-following check, and it reports as a clean
    pass, which is the shape of miss this whole file exists to prevent.

    Measured on the run that added this: a tracking note named a swept skill eighteen times
    and linked it zero times, so a slot recorded as CLOSED sat on it, made false by that
    session's own work, with the drift list reporting nothing to look at.

    Deliberately the SAME calibration as the board check rather than a second one: a name
    appearing across more than `named_term_cap` notes is vocabulary, not a reference, and
    names of four characters or fewer never match at all. Daily notes are excluded for the
    reason they are excluded above -- they are frozen history, and naming a subject there
    records that day correctly."""
    root = notes_dir(cfg)
    changed_set = set(changed_rels)
    names = {Path(rel).stem.lower() for rel in changed_rels}
    for _label, unit, _p in outside:
        names |= {a.lower() for a in unit_aliases(unit, cfg)}
    names = {n for n in names if len(n) > 4}
    if not names:
        return [], 0

    dd = val(cfg, "daily_dir")
    _daily_base = os.path.normpath(str(root / os.path.expanduser(dd))) if dd else None

    def _is_daily(rel):
        if _daily_base is None:
            return False
        cand = os.path.normpath(str(root / rel))
        return cand == _daily_base or cand.startswith(_daily_base + os.sep)

    bodies = []
    for q in root.rglob("*.md"):
        rel = str(q.relative_to(root))
        if skipped(cfg, rel) or rel in changed_set or _is_daily(rel):
            continue
        try:
            bodies.append((rel, q.read_text(errors="replace", encoding="utf-8-sig").lower()))
        except OSError:
            continue

    try:
        cap = int(cfg.get("named_term_cap", 6))
    except (TypeError, ValueError):
        cap = 6
    common = {n for n in names if sum(1 for _, low in bodies if n in low) > cap}

    hits = []
    for rel, low in bodies:
        matched = sorted({n for n in names if n not in common and n in low})
        if matched:
            hits.append((rel, matched[:3]))
    return hits, len(common)


def unit_aliases(name, cfg):
    """The names a unit actually goes by in prose. Nobody writes `jaredrhod_checkpoint` in a
    daily note; they write "the checkpoint". Without aliases this check is noise on day one.

    Defaults are conservative on purpose: the full name, and the de-prefixed forms with
    underscores and spaces. The bare last word is NOT a default, because units are called things
    like `seal`, `backup`, `sync` and `relocate`, and matching a common English word anywhere in
    the window would quietly mark real misses as recorded. Add those per unit in settings, where
    a human is choosing to accept that risk knowingly."""
    out = {name}
    pre = cfg.get("unit_prefix", "")
    if pre and name.startswith(pre):
        stem = name[len(pre):]
        # Only a MULTI-WORD stem is a default alias. A single-word stem IS the bare last
        # word the docstring rules out -- "the envelope was sealed" must not mark
        # `<prefix>_seal` as recorded. Single-word units match on their full name, or on
        # an alias a human chose to accept.
        if "_" in stem.strip("_"):
            out |= {stem, stem.replace("_", " ")}
    out |= set(cfg.get("aliases", {}).get(name, []))
    return {a for a in out if a}


def git_changed(repo: Path, since: float):
    """Repos use git, not file times: it catches uncommitted edits AND committed work, and it
    ignores node_modules and .venv for free. Walking eight repos by mtime would be slow and full
    of build noise.

    Dirt is a STATE, not an event. A repo dirty since last week would otherwise nag at every
    checkpoint until someone committed, and a check that cries the same thing every time stops
    being read. A dirty repo counts only when one of its dirty files changed INSIDE this window;
    an uncommitted deletion has no mtime to test and is caught once committed."""
    try:
        dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                               capture_output=True, text=True, timeout=30).stdout
        for line in dirty.splitlines():
            rel = line[3:].split(" -> ", 1)[-1].strip().strip('"')
            try:
                if (repo / rel).stat().st_mtime > since:
                    return True
            except OSError:
                pass
        ts = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%ct"],
                            capture_output=True, text=True, timeout=30).stdout.strip()
        return bool(ts) and float(ts) > since
    except Exception:
        return False


def newest_mtime(folder: Path, skip=(".venv", "__pycache__", ".git", "node_modules")):
    newest = 0.0
    for f in folder.rglob("*"):
        if not f.is_file() or any(s in f.parts for s in skip):
            continue
        try:
            newest = max(newest, f.stat().st_mtime)
        except OSError:
            pass
    return newest


def echoed_by(cfg, changed_names):
    """For each skill this window touched, who carries a COPY of its rules.

    THE CASE THIS EXISTS FOR, and it is not hypothetical. A skill can restate another's
    doctrine in its own prose while declaring no dependency on it -- it runs fine alone, so
    nothing links them and nothing warns. Change the rule and the copy silently keeps
    enforcing outdated instructions; nothing errors, every check reads green, and a human has to go
    looking. That is a discovery, not a check, and discoveries do not happen on a schedule.

    THIS IS THE SAFETY NET RATHER THAN THE PRIMARY. The standard reports it when somebody
    checks a skill they just edited, which is the right moment and depends on them running
    it. This fires at the end of every window that touched a skill, whether anyone remembers
    anything or not.

    Reported, never a refusal: reading a restatement is a judgement call about whether the
    RULE moved or only the code, and no program can tell those apart.
    """
    root = Path(os.path.expanduser(val(cfg, "skills_root") or "~/.claude/skills"))
    if not root.is_dir() or not changed_names:
        return {}
    out = {}
    for d in sorted(root.iterdir()):
        card = d / "SKILL.md"
        if not d.is_dir() or not card.is_file():
            continue
        try:
            body = card.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"^---\n(.*?)\n---", body, re.S)
        if not m:
            continue
        e = re.search(r"^echoes:[ \t]*(.*)$", m.group(1), re.M)
        if not e:
            continue
        names = [x.strip().strip('"').strip("'")
                 for x in e.group(1).strip().strip("[]").split(",") if x.strip()]
        for n in names:
            if n in changed_names and n != d.name:
                out.setdefault(n, []).append(d.name)
    return out


def outside_changes(cfg, since: float):
    """Units OUTSIDE the notes that changed in this window. One finding per unit, never per file:
    six files under one skill is one thing that happened, not six."""
    found = []
    for spec in cfg.get("outside_roots", []):
        if not isinstance(spec, dict):
            # the shape is a list of OBJECTS; a bare string gets a sentence, not a crash
            print("NOTE  outside_roots entry {!r} is not an object -- each entry is "
                  '{{"path": ..., "kind": "file"|"files"|"folders"|"repos", "label": ...}}'
                  .format(spec))
            continue
        if not spec.get("path"):
            # Path("") is the CURRENT DIRECTORY, which exists everywhere -- a path-less
            # entry would silently walk wherever the command happened to run from and
            # report findings that change with the cwd.
            print("NOTE  outside_roots entry {!r} has no `path` -- it was skipped".format(spec))
            continue
        root = Path(os.path.expanduser(spec.get("path", "")))
        kind, label = spec.get("kind", "folders"), spec.get("label", "thing")
        skip = set(spec.get("skip", []))
        if not root.exists():
            continue
        if kind not in ("file", "files", "folders", "repos"):
            # an unknown kind must never fall silent: the whole check would vanish
            print("NOTE  outside_roots entry {} has unknown kind {!r} -- use "
                  "file|files|folders|repos".format(root, kind))
            continue
        try:
            _walk_outside_spec(root, kind, label, skip, since, found)
        except OSError as e:
            # a misconfigured entry (a file where `kind` expects a folder, a dead link)
            # gets a sentence, never a traceback out of the ritual
            print("NOTE  outside_roots entry {} could not be walked ({}) -- check its "
                  "`kind` and `path`".format(root, e))
    return found


def _walk_outside_spec(root, kind, label, skip, since, found):
    if kind == "file":
        if root.stat().st_mtime > since:
            found.append((label, root.name, root))
    elif kind == "files":
        for f in sorted(root.iterdir()):
            if f.is_file() and ".bak" not in f.name and f.name not in skip \
                    and f.stat().st_mtime > since:
                found.append((label, f.name, f))
    elif kind == "folders":
        for d in sorted(root.iterdir()):
            if d.is_dir() and d.name not in skip and newest_mtime(d) > since:
                found.append((label, d.name, d))
    elif kind == "repos":
        import shutil as _sh
        if not _sh.which("git"):
            # a repos root with no git on PATH would read as eternally quiet -- and a
            # check that did not run is not a check that passed
            print("NOTE  outside_roots entry {} needs `git` on PATH, which is not there "
                  "-- its repos were NOT checked".format(root))
            return
        for d in sorted(root.iterdir()):
            # a repo that is a GENERATED MIRROR of a folder already watched above would
            # double-report every build; list mirrors in this root's `skip`
            if d.is_dir() and d.name not in skip and (d / ".git").exists() \
                    and git_changed(d, since):
                found.append((label, d.name, d))


def unrecorded(cfg, since, changed_rels, outside=None):
    """The gap this closes: work done OUTSIDE the notes that left no trace INSIDE them. The window
    is defined by note file times, so without this the checkpoint is blind to exactly the
    kind of stretch that produces the most change.

    It proves the NAME never came up, not that the note was about the change. That is a proxy for
    "you had this in view", and the failure it catches reliably is total silence."""
    root = notes_dir(cfg)
    text = ""
    for rel in changed_rels:
        try:
            text += (root / rel).read_text(errors="replace", encoding="utf-8-sig").lower()
        except OSError:
            pass
    out = []
    src = outside if outside is not None else outside_changes(cfg, since)
    for label, name, path in src:
        names = unit_aliases(name, cfg)
        if not any(a.lower() in text for a in names):
            out.append((label, name, sorted(names)))
    return out


def helper_program(cfg, key, program=None, bundled=None):
    """Where an optional helper skill's program lives, or None when none is configured.

    AN EMPTY SETTING MEANS NONE -- unless the helper ships in this same box, in which case
    empty means the bundled one (`bundled`). The seal, the skill standard and the content
    gate are optional add-ons that ship separately, so an empty name must be silence rather
    than a hunt for a folder that is not here. Name one and it is looked for; a named helper
    that is missing IS a finding, because then you asked for it. The mover ships beside this
    skill, so its empty setting means the bundled one."""
    name = cfg.get(key)
    if not isinstance(name, str) or not name.strip() or name.strip().startswith("REPLACE_ME"):
        name = bundled
    if not name:
        return None
    root = Path(os.path.expanduser(str(val(cfg, "skills_root", "~/.claude/skills"))))
    return root / name / (program or (name + ".py"))


def _seal_exe(cfg):
    """The seal's program: an explicit `seal_cmd` wins, else the named `seal_skill` folder;
    None when neither is set, which is every downloader's machine."""
    cmd = val(cfg, "seal_cmd", "")
    if cmd:
        return os.path.expanduser(str(cmd))
    p = helper_program(cfg, "seal_skill", "seal.py")
    return str(p) if p is not None else None


def _rules():
    """The rules module beside this program, loaded by path so a copy of this folder anywhere
    finds its own rules -- never from a second skill."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("checkpoint_notes_rules", str(HERE / "notes_rules.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_rules(cfg, rels):
    """The notes rules over the touched notes only. Returns the report text, or a sentence
    beginning `checkpoint: the rule checks` when they could not run, which is a NOTE and
    never a pass."""
    try:
        rules = _rules()
        _total, text = rules.render(rules.run(cfg, notes_dir(cfg), paths=rels), limit=50)
        return text
    except Exception as e:
        return "checkpoint: the rule checks did NOT run ({})".format(e)


def run_stale(cfg, paths):
    """Ask relocate whether anything this window touched now names a path that is not there.

    Scoped to the window on purpose. The question at a checkpoint is not "is the whole machine
    tidy", it is "did what you just did leave a pointer at nothing" — which is the failure a
    migration produces and the one nobody notices, because a dead path does not raise anything.
    Borrowed rather than reimplemented: the rules for what counts as stale live in relocate."""
    r = helper_program(cfg, "relocate_skill", "jaredrhod_relocate.py", bundled="jaredrhod_relocate")
    if r is None or not r.exists():
        return ABSENT
    if not paths:
        return None
    try:
        out = subprocess.run([sys.executable, str(r), "stale", "--paths"] + [str(x) for x in paths],
                             capture_output=True, text=True, timeout=180)
        if "DEAD PATH" in out.stdout:
            # the vocabulary is the sweep tool's own output contract
            return out.stdout
        if out.returncode != 0:
            # Findings are findings whatever the exit code, but a non-zero exit with none
            # means the sweep delivered NO verdict -- and that must never read as ok.
            tail = (out.stderr or out.stdout or "").strip().splitlines()
            return "it exited {}{}".format(out.returncode,
                                           " -- " + tail[-1] if tail else "")
        return None
    except Exception as e:
        return "it did not start ({})".format(e)


def flags_path(cfg):
    v = cfg.get("flags_path")
    # Same join as `board` and `daily_dir`: an absolute or `~/...` value wins, a bare name
    # nests under notes_root rather than resolving against the working directory.
    return (notes_dir(cfg) / os.path.expanduser(v)) if v else None


# ------------------------------------------------------- the human's decisions, escalating

# THE FLAGS NOTE IS THE HUMAN'S BOARD; the open-work board is the agent's. A mechanical
# finding is a lookup, not a decision, and belongs on the agent's side. A call only the owner
# can make belongs here, in words.
#
# BUT THE NOTE ONLY WORKS BECAUSE IT IS USUALLY EMPTY -- content means something is wrong,
# which is why it gets read at all. A standing list pinned to it would make it never empty,
# and a never-empty alarm gets skimmed. So decisions are authored in their own section, and
# only the ones that have WAITED are lifted into the alarm zone, getting louder with age.
DEC_MARK = "<!-- decisions: escalated -->"
DEC_END = "<!-- END decisions -->"
DEC_HEADING = "## DECISIONS WAITING"

_DEC_DATE = re.compile(r"\(raised\s+(\d{4}-\d{2}-\d{2})\)", re.I)
_DEC_BLOCKING = re.compile(r"\bblocking\b", re.I)

# Days waited before a decision speaks up, and the words it uses. Loudest first; the first
# threshold an item meets wins. A blocking one never waits for a threshold.
DEC_LADDER = [
    (14, "STILL WAITING after {n} days"),
    (7, "waiting {n} days"),
    (3, "waiting {n} days"),
]


def _section_lines(text, heading):
    """The lines under a heading, up to the next same-or-shallower heading."""
    m = re.search(r"(?m)^" + re.escape(heading) + r"\s*$", text)
    if not m:
        return []
    rest = text[m.end():]
    nxt = re.search(r"(?m)^#{1,2} ", rest)
    return (rest[:nxt.start()] if nxt else rest).splitlines()


def decisions_waiting(cfg, today=None):
    """[(days_waited, blocking, text)] authored under the flags note's decisions heading.

    A line with NO `(raised YYYY-MM-DD)` counts as raised today rather than being skipped: an
    undated decision is still somebody's real ask, and dropping it silently is the worst
    possible failure for a surface whose whole job is not losing things."""
    f = flags_path(cfg)
    if not f or not f.exists():
        return []
    try:
        text = _read_note_exact(f)
    except OSError:
        return []
    today = today or datetime.now().date()
    out = []
    for line in _section_lines(text, DEC_HEADING):
        m = re.match(r"\s*[-*+]\s+\[ \]\s*(.+?)\s*$", line)
        if not m:
            continue
        body = m.group(1)
        d = _DEC_DATE.search(body)
        days = 0
        if d:
            try:
                days = (today - datetime.strptime(d.group(1), "%Y-%m-%d").date()).days
            except ValueError:
                days = 0
        # A negative age is a typo in a date, never a decision from the future.
        out.append((max(days, 0), bool(_DEC_BLOCKING.search(body)), body))
    return out


def escalated(decisions):
    """[(why, text)] for the decisions that have earned a line in the alarm zone."""
    out = []
    for days, blocking, body in decisions:
        if blocking:
            why = "BLOCKING -- work is stopped until you rule on this"
            if days:
                why += ", and it has waited {} day(s)".format(days)
            out.append((0, days, why, body))
            continue
        for threshold, words in DEC_LADDER:
            if days >= threshold:
                out.append((1, days, words.format(n=days), body))
                break
    # Blocking first, then oldest first, so the loudest thing is the first thing read.
    out.sort(key=lambda t: (t[0], -t[1]))
    return [(why, body) for _, _, why, body in out]


def write_decisions(cfg):
    """Rewrite the escalation fence under NEEDS YOU NOW.

    REMOVED when nothing has waited, because the boot hook fires on a line starting `<!--`
    and a clean note must cost a session nothing."""
    f = flags_path(cfg)
    if not f:
        return "no flags note configured"
    if not f.exists():
        return "the flags note is not on disk at {}".format(f)
    text = _read_note_exact(f)
    if "## NEEDS YOU NOW" not in text:
        return "the flags note has no `## NEEDS YOU NOW` heading"
    rows = escalated(decisions_waiting(cfg))

    if rows:
        stamp = datetime.now().strftime("%Y-%m-%d %I:%M %p").lstrip("0")
        body = [DEC_MARK, "",
                "**{} DECISION(S) HAVE BEEN WAITING ON YOU** (checked {}). Each is a call only "
                "you can make. The full list is under DECISIONS WAITING below.".format(
                    len(rows), stamp),
                ""]
        # CAPPED, like the seal alarm. A backlog that has genuinely waited weeks escalates
        # all at once the first time this runs, and twenty lines injected at every boot is a
        # wall -- which is precisely how a surface stops being read. The loudest few, then a
        # count, keeps it scannable while still being honest about the size.
        cap = val(cfg, "dec_list_max", 5)
        try:
            cap = max(int(cap), 1)
        except (TypeError, ValueError):
            cap = 5
        # Escalate the headline and age; keep the full decision text in its own section.
        for why, txt in rows[:cap]:
            # The raised date is stripped: the age is already stated in the reason, and
            # printing both makes every line say the same thing twice.
            clean = _DEC_DATE.sub("", txt).replace("****", "").strip()
            # The headline is everything up to the first sentence end, so an item written as
            # "**[tag] The question?** the detail..." escalates as the question alone. A
            # detail-free item is already short and survives this untouched.
            m = re.match(r"^(.*?[?.!]\*\*|\*\*.*?\*\*)", clean)
            head = (m.group(1) if m else clean).strip()
            if len(head) > 120 or not head:
                head = clean[:120].rstrip() + ("..." if len(clean) > 120 else "")
            body.append("- **{}** -- {}".format(why, head))
        if len(rows) > cap:
            body.append("- ... and {} more, all under DECISIONS WAITING below."
                        .format(len(rows) - cap))
        body += ["", DEC_END]
        block = "\n".join(body)
    else:
        block = ""

    head, _sep, rest = text.partition("## NEEDS YOU NOW")
    # Replace ONLY this generator's own fence, never everything under the heading: a seal
    # alarm and a human's own line live there too, and a housekeeping run that can eat an
    # alarm is not housekeeping.
    if DEC_MARK in rest and DEC_END in rest:
        if rest.index(DEC_MARK) > rest.index(DEC_END):
            return "the decisions fence is broken (END before BEGIN); nothing was written"
        rest = rest.split(DEC_MARK, 1)[0] + block + rest.split(DEC_END, 1)[1]
    elif block:
        rest = "\n\n" + block + "\n" + rest.lstrip("\n")
    else:
        return "nothing has waited long enough to escalate"
    out = head + "## NEEDS YOU NOW" + rest
    if out != text:
        _write_atomic(f, out)
    return "{} escalated".format(len(rows)) if rows else "nothing escalated"


REVIEW_MARK = "<!-- review: standing -->"
REVIEW_END = "<!-- END review -->"


def _own_clean(text) -> bool:
    """Only the generator's OWN clean line, whole and alone, is reclaimable. An EQUALITY
    test, never a prefix: a human sentence typed under (or onto) the clean line makes the
    region theirs, and a prefix match would eat it. The clean state deliberately carries
    no fence markers (the boot hook fires on a `<!--` line, and an empty review must cost
    nothing), so recognising its own exact words is the only safe way back in."""
    t = text.strip()
    if t == "_Nothing owed. The house is clean._":
        return True
    return bool(re.fullmatch(
        r"_No findings from the checks that ran; NOT CHECKED: [^\n]*\._", t))


def write_review(cfg, rows, skipped=None):
    """The flags note's second zone: what the agent owes, as counts with a direction of travel.

    THE FRAMING IS THE POINT. **This zone is the AGENT's queue, shown so a human can see whether
    the notes are being kept, not so they have to keep it.** A mechanical finding never belongs on
    a human's desk: a `type:` set to an illegal value is a lookup, not a decision. Anything that
    genuinely needs human judgement is a line in NEEDS YOU, written by whoever found it, in
    words.

    Counts carry a delta against the last run, because on a standing backlog the absolute number
    says almost nothing and the direction says everything.

    THE BLOCK IS REMOVED WHEN EVERY COUNT IS ZERO: the boot hook injects this note only when a line
    starts with `<!--`, so an empty queue must leave no marker or every session pays to hear that
    nothing is wrong."""
    skipped = skipped or []
    f = flags_path(cfg)
    if not f:
        return "no flags note configured"
    if not f.exists():
        return "the flags note is not on disk at {} -- check `flags_path` in settings".format(f)
    # surrogateescape, because this read FEEDS A WRITE: errors="replace" would rewrite
    # a human's undecodable byte as U+FFFD forever, and everything a human wrote
    # stays untouched, always.
    text = _read_note_exact(f)
    if "## STANDING REVIEW" not in text:
        return "the flags note has no `## STANDING REVIEW` heading"
    # Replace ONLY this generator's own fenced region. Replacing everything after the heading
    # would let a housekeeping run delete a real alarm written below the fence, and an alarm a
    # housekeeping job can silently eat is not an alarm.
    #
    head, _sep, rest = text.partition("## STANDING REVIEW")
    if REVIEW_END in rest:
        if REVIEW_MARK not in rest or rest.index(REVIEW_MARK) > rest.index(REVIEW_END):
            return ("the flags note's standing-review fence is broken (`{}` without a "
                    "matching `{}` before it), so nothing was written -- repair the pair "
                    "and run `counts` again".format(REVIEW_END, REVIEW_MARK))
        between = rest.split(REVIEW_MARK, 1)[0]
        if between.strip() and not _own_clean(between):
            return ("the flags note has text between `## STANDING REVIEW` and the `{}` "
                    "marker, so nothing was written -- move that text (NEEDS YOU NOW is "
                    "the zone for alarms) and run `counts` again".format(REVIEW_MARK))
        after = rest.split(REVIEW_END, 1)[1]
    elif "\n## " in rest:
        between = rest.split("\n## ", 1)[0]
        if between.strip() and not _own_clean(between):
            # NOTHING OF THEIRS IS EVER OVERWRITTEN TO MAKE ROOM. Text under the heading
            # with no fence marker is somebody's own writing, and claiming the region up
            # to the next heading would eat it silently -- the exact failure this whole
            # surface exists to prevent.
            if REVIEW_MARK in rest:
                return ("the flags note's standing review carries `{}` without its `{}` "
                        "twin, so nothing was written -- add the END marker where the "
                        "table should stop".format(REVIEW_MARK, REVIEW_END))
            return ("the flags note has a `## STANDING REVIEW` heading with text under it "
                    "but no `{}` marker, so nothing was written -- paste that marker and "
                    "its `{}` twin where the table belongs".format(REVIEW_MARK, REVIEW_END))
        after = "\n## " + rest.split("\n## ", 1)[1]
    else:
        body_now = rest.strip()
        if body_now and not _own_clean(body_now):
            if REVIEW_MARK in rest:
                return ("the flags note's standing review carries `{}` without its `{}` "
                        "twin, so nothing was written -- add the END marker where the "
                        "table should stop".format(REVIEW_MARK, REVIEW_END))
            return ("the flags note has a `## STANDING REVIEW` heading with text under it "
                    "but no `{}` marker, so nothing was written -- paste that marker and "
                    "its `{}` twin where the table belongs".format(REVIEW_MARK, REVIEW_END))
        after = ""

    prev_f = state_dir(cfg) / "last-review.json"
    try:
        prev = json.loads(prev_f.read_text(encoding="utf-8-sig"))
    except Exception:
        prev = {}

    live, now = [], {}
    for label, count, how in rows:
        if count is None:
            continue
        # zeros are REMEMBERED (so a later rise reads "UP n", never "new") and not shown
        now[label] = str(count)
        if str(count).strip() in ("", "0"):
            continue
        was = prev.get(label)
        try:
            d = int(count) - int(was)
            trend = "same" if d == 0 else ("down {}".format(-d) if d < 0 else "UP {}".format(d))
        except (TypeError, ValueError):
            # a non-numeric state ("not checked") or a first sighting has no direction
            trend = "new" if was is None else "-"
        live.append((label, str(count), trend, how))

    if not live:
        # "clean" is only claimable when every check RAN; anything else says so instead.
        body = ("\n\n_Nothing owed. The house is clean._\n" if not skipped else
                "\n\n_No findings from the checks that ran; NOT CHECKED: {}._\n".format(
                    ", ".join(skipped)))
    else:
        body = ("\n\n" + REVIEW_MARK + "\n\n**This is the agent's queue, not yours.** Every row is "
                "mechanical and belongs to the agent; it is here so the house can be seen, not so "
                "you have to clean it. Anything needing YOUR judgement is a line under NEEDS YOU, "
                "in words.\n\n_Written by `checkpoint.py counts` {}. Counts only; run the "
                "command for the list._\n\n".format(_stamp())
                + _table(["what the house owes", "count", "since last", "see it with"], live)
                + ("\n_NOT CHECKED: {}._\n".format(", ".join(skipped)) if skipped else "")
                + "\n" + REVIEW_END + "\n")

    # One blank line is restored between this block and whatever follows: the lstrip
    # normalises the zone, and without the re-added separator every run pressed the next
    # heading up against the generated text -- eating a blank line a human keeps re-adding.
    _tail = after.lstrip("\n")
    new_text = head + "## STANDING REVIEW" + body + ("\n" + _tail if _tail else "")
    # A NO-OP RUN NEVER TOUCHES THE FILE -- judged with the write-time stamp ignored, so a
    # run that changes no COUNT writes nothing even though its clock moved. Only a real
    # change in what the house owes bumps the note.
    if not _same_but_stamp(new_text, text):
        _write_atomic(f, new_text)
    try:
        prev_f.parent.mkdir(parents=True, exist_ok=True)
        prev_f.write_text(json.dumps(now, indent=2), encoding="utf-8")
    except OSError:
        pass
    return "{} open item(s) in the agent's queue".format(len(live))


SEAL_MARK = "<!-- seals: drifted -->"
SEAL_END = "<!-- END seals -->"
SEAL_ZONE = "## NEEDS YOU NOW"

_STAMP_RE = re.compile(r"\(checked [^)]*\)|_Written by `checkpoint\.py counts` [^.]*\.")


def _same_but_stamp(a, b) -> bool:
    """Byte-equal once the write-time stamps are ignored. A rewrite whose only difference
    is its own clock must not bump the mtime: the next window would read the tool's
    bookkeeping as human work -- and, when the flags note sits inside the notes root,
    would manufacture a touched note the human is then failed for not documenting."""
    return _STAMP_RE.sub("", a) == _STAMP_RE.sub("", b)


def drifted_seals(cfg):
    """Sealed skills whose code has drifted from what was blessed.

    WHY THIS EXISTS. The seal alarms when a SCHEDULED skill runs drifted, which covers the
    overnight case perfectly and covers nothing else. A skill that is blessed but never runs on
    a ticket -- which is most of them -- can sit DRIFTED forever with nobody looking, because
    nothing is asking.

    Returns ABSENT when the seal is not installed, so silence is never mistaken for a clean
    scan. A downloader without it loses this check and nothing else.
    """
    # Composed from `skills_root` like every other helper: hardcoding the folder meant
    # pointing that setting somewhere else silently failed to move this one.
    exe = _seal_exe(cfg)
    if exe is None:
        return None                       # no seal named: nothing to check, nothing to say
    if not Path(exe).exists():
        return ABSENT
    try:
        r = subprocess.run([sys.executable, exe, "status"],
                           capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.SubprocessError) as e:
        # The seal EXISTS here; a status that did not run is not a status that read clean.
        return _Unrunnable("seal status did not start ({})".format(e))
    out = []
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "DRIFTED":
            out.append((parts[0], "code changed since it was blessed",
                        "python3 {} bless {}".format(exe, parts[0])))
        elif len(parts) >= 2 and parts[1] == "NEVER-BLESSED" and "scheduled by" in line:
            # The jobs-DOWN case: a ticket schedules it through the seal and no blessing
            # exists, so every fire refuses. Seal status enumerates it from the real tickets;
            # this row is what puts it in front of a human between fires.
            out.append((parts[0], "scheduled through the seal but never blessed -- its jobs are DOWN",
                        "python3 {} bless {}".format(exe, parts[0])))
        elif "BLESSED but no skill folder" in line and parts:
            out.append((parts[0], "blessed, but the skill folder is gone",
                        "# decide: restore the skill, or retire its seal record"))
    status_rows = len(out)

    # AND THE CASE `status` CANNOT SEE.
    # `status` with no argument enumerates the blessed root, so a skill whose RECORD went
    # missing is not listed at all -- it is only DRIFTED if you already knew to ask for it by
    # name, which nobody does. A skill blessed into some other folder therefore has no record
    # where the roster looks, and reads clean forever. A seal record belongs in exactly one
    # place, so one found anywhere else is the alarm.
    # The roots to sweep are configured; the default composes from `skills_root` like
    # every other helper. An EXPLICIT empty list means "sweep nothing" and is honoured.
    # The seal's own blessed root is where records BELONG; if the owner pinned it inside a
    # swept root, every legitimate record would read as a stray with an `rm` line under it.
    blessed = None
    try:
        _sf = Path(exe).parent
        _sj = json.loads((_sf / "{}_settings.json".format(_sf.name))
                         .read_text(encoding="utf-8-sig"))
        if _sj.get("blessed_root"):
            blessed = Path(os.path.expanduser(str(_sj["blessed_root"]))).resolve()
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    _ssr = cfg.get("seal_stray_roots")
    if not isinstance(_ssr, list):
        _ssr = None
    for root in (_ssr if _ssr is not None
                 else [str(val(cfg, "skills_root", "~/.claude/skills"))]):
        rp = Path(os.path.expanduser(root))
        if not rp.is_dir():
            continue
        try:
            for stray in rp.rglob("*.seal.json"):
                if blessed is not None and stray.parent.resolve() == blessed:
                    continue
                # The fix is DELETING the stray, not blessing. Blessing writes a good record
                # and leaves this one behind, so an alarm keyed on the bless would never clear
                # -- a permanently red line, which is the failure the flags note exists to stop.
                # With the blessed root UNKNOWN (the seal's settings unreadable or the key
                # unset), a record here might be legitimate -- so the fix line demands the
                # check first instead of handing a human an `rm` on unverified ground.
                fix = ('rm "{}"   # then bless the skill if it should be sealed'.format(stray)
                       if blessed is not None else
                       '# the seal\'s blessed root could not be read; confirm this record '
                       'is a stray, then: rm "{}"'.format(stray))
                out.append((stray.stem.replace(".seal", ""),
                            "a seal record is sitting at {}, which is not the blessed root, so "
                            "the roster cannot see it".format(stray.parent),
                            fix))
        except OSError:
            pass
    # A non-zero status that produced no findings delivered NO verdict: the drift state is
    # unknown, and unknown must not read as "every seal matches". Findings that arrive
    # beside a non-zero exit are still findings -- and stray records the sweep turns up
    # must not dress a failed status up as a complete answer.
    out = sorted(set(out))
    if r.returncode != 0 and not status_rows:
        if not out:
            return _Unrunnable("seal status exited {}".format(r.returncode))
        out.insert(0, ("seal status", "exited {} without a verdict -- drift beyond the "
                       "stray records below is UNKNOWN".format(r.returncode),
                       "# re-run the seal's own status by hand"))
    return out


def _seal_py(cfg, names):
    """The seal's own path: taken from a fix line when one carries it, else resolved from
    settings the same way the checker itself finds the seal."""
    for _n, _w, fix in names:
        parts = fix.split()
        for i, p in enumerate(parts):
            if p.endswith("seal.py"):
                return " ".join(parts[:i + 1])
    return "python3 {}".format(_seal_exe(cfg) or "seal.py")


def _seal_status_cmd(cfg, names=None):
    return (_seal_py(cfg, names or []) + " status") if names else "python3 seal.py status"


def write_seal_alarm(cfg, names):
    """Put drifted seals under NEEDS YOU NOW, and take them away again when they are fixed.

    The zone's own description names this case first: "a sealed job whose code drifted". It is
    written as a FENCED block and only ever replaces its own fence, because a generator that
    rewrites a whole zone will eventually eat a hand-written alarm.

    Never blocks a checkpoint. Blessing is the owner's hand and an agent cannot do it, so a
    drifted seal must not be able to wedge the close; it has to persist and be seen instead.
    """
    f = flags_path(cfg)
    if not f:
        return None
    if not f.exists():
        return "the flags note is not on disk at {} -- check `flags_path` in settings".format(f)
    # surrogateescape, because this read FEEDS A WRITE: errors="replace" would rewrite
    # a human's undecodable byte as U+FFFD forever, and everything a human wrote
    # stays untouched, always.
    text = _read_note_exact(f)
    if SEAL_ZONE not in text:
        return ("the flags note has no `## NEEDS YOU NOW` heading, so the seal alarm has "
                "nowhere to land -- add that heading to {}".format(f))
    head, _, rest = text.partition(SEAL_ZONE)

    # A DAMAGED pair (half a pair, or reversed) makes any splice eat or duplicate human
    # text in the one zone a human reads first. Touch nothing; say why.
    if (SEAL_MARK in rest) != (SEAL_END in rest) or \
            (SEAL_MARK in rest and rest.index(SEAL_END) < rest.index(SEAL_MARK)):
        return ("the seal-alarm fence under NEEDS YOU NOW is damaged (a lone `{}` or `{}`, "
                "or the pair reversed) -- repair it by hand; nothing was written"
                .format(SEAL_MARK, SEAL_END))
    if SEAL_MARK in rest and SEAL_END in rest:          # drop the previous copy, keep everything else
        a, b = rest.index(SEAL_MARK), rest.index(SEAL_END) + len(SEAL_END)
        rest = rest[:a].rstrip("\n") + "\n\n" + rest[b:].lstrip("\n")

    rest = rest.lstrip("\n")
    if names:
        head_line = ("**{} SEAL{} NEED{} YOUR HAND (checked {}).** A sealed skill whose code was "
                     "improved needs re-blessing; one whose record went astray needs the stray "
                     "removed. An agent can do neither, which is why this is here:").format(
                         len(names), "" if len(names) == 1 else "S",
                         "S" if len(names) == 1 else "", _stamp())
        # A SHORT LIST IS ACTIONABLE; A LONG ONE IS A WALL.
        # Under the cap, naming each skill and its own command is the fastest route to done.
        # Over it, the same thing becomes dozens of lines in the one zone a human is supposed to
        # read first -- and this note's own law is counts, never lists, because a pasted list
        # starts rotting the moment somebody fixes one item. So a big backlog states the number
        # and hands over the one command that shows it, which cannot go stale.
        try:
            cap = int(cfg.get("seal_list_max", 6) or 6)
        except (TypeError, ValueError):
            cap = 6
        if len(names) <= cap:
            # No status-command footer here: the "see every seal" pointer is PERMANENT PROSE in
            # the flags note itself, so it survives a clean fence. A copy in this generated block
            # would appear only when something needs blessing -- the exact conditionality the
            # owner asked to end -- and would duplicate the prose line the rest of the time.
            body = "\n\n{}\n\n```\n{}\n```\n\n" \
                   "Each line clears itself at the next checkpoint " \
                   "once its own fix is done.\n\n".format(
                       "\n".join("- `{}` -- {}".format(n, why) for n, why, _ in names),
                       "\n".join(fix for _n, _w, fix in names))
        else:
            # A COUNT, truly: past the cap not one name is listed -- a pasted list starts
            # rotting the moment somebody fixes one item, and a per-skill command block is
            # a list wearing a code fence. The status command shows the live detail.
            body = ("\n\nThat is too many to list here without burying everything else in this "
                    "zone. See the live list:\n\n"
                    "```\n{status}\n```\n\nBlessing means you vouch for the code, so read what "
                    "changed first, then bless one at a time -- or with your seal's own bulk "
                    "verb if it has one. The count drops on its own at the next checkpoint.\n\n"
                    ).format(status=_seal_status_cmd(cfg, names))
        block = SEAL_MARK + "\n\n" + head_line + body + SEAL_END + "\n"
        rest = block + "\n" + rest
    out = head + SEAL_ZONE + "\n\n" + rest
    # A NO-OP RUN NEVER TOUCHES THE FILE -- judged with the `(checked ...)` stamp ignored,
    # so re-verifying the same drift list writes nothing and the mtime stays a human's.
    if not _same_but_stamp(out, text):
        _write_atomic(f, out)
    return names


def daily_note_path(cfg):
    """Where today's daily note lives. `daily_subdir` is a strftime pattern for a per-month
    (or per-anything) subfolder inside daily_dir; empty means the notes sit flat, which is
    the default because a folder scheme is a house convention, not a requirement."""
    root = notes_dir(cfg)
    now = datetime.now()
    # expanduser so a `~/...` value works; an absolute value wins the join, a bare name
    # nests under notes_root -- both are documented shapes.
    d = root / os.path.expanduser(val(cfg, "daily_dir", ""))
    sub = cfg.get("daily_subdir", "")
    if sub:
        d = d / now.strftime(sub)
    # THE FILENAME IS A PATTERN, not a fixed shape. The subfolder was already configurable
    # while the name was not, so anyone whose dailies are called anything else failed the
    # daily-note check every window with no way to fix it.
    # Append .md only when the configured pattern has no extension.
    name = now.strftime(val(cfg, "daily_filename", "%Y-%m-%d"))
    if not os.path.splitext(name)[1]:
        name += ".md"
    return d / name


# The subfolder layouts a daily note found in the wrong place is compared against, flat
# first. Each is a `daily_subdir` value, with `/` between folder levels.
DAILY_SUBDIR_PATTERNS = ("", "%m - %B %Y", "%Y/%m", "%Y-%m", "%Y", "%Y/%m - %B", "%Y/%B", "%B %Y")


def _files_under(folder):
    """Every file below `folder` that can be looked at, in path order. A refusal from the
    walk ends the walk with what it has, and a name the system refuses to look at is left
    out: what cannot be read is not the note, and it is never a reason to stop."""
    paths, found = [], []
    try:
        for p in folder.rglob("*"):
            paths.append(p)
    except OSError:
        pass
    for p in sorted(paths):
        try:
            if p.is_file():
                found.append(p)
        except OSError:
            pass
    return found


def daily_note_elsewhere(cfg, dn):
    """Where today's note really is when nothing is at `dn`, the place the settings point:
    (its path, the `daily_subdir` value that leads there). The value is None when no known
    layout gives that folder. Returns None when no file of that name sits anywhere under the
    daily folder, outside hidden and skipped folders.

    The folder is compared PART BY PART with what each layout gives for today, never as a
    string with separators in it, so the answer is the same on every operating system."""
    root = notes_dir(cfg)
    base = root / os.path.expanduser(val(cfg, "daily_dir", ""))
    now = datetime.now()
    # A `daily_filename` may carry a folder of its own. That tail of a note's folder belongs
    # to the name, so only what is above it is compared with the layouts.
    inner = Path(now.strftime(val(cfg, "daily_filename", "%Y-%m-%d"))).parts[:-1]
    hits = []
    for p in _files_under(base):
        parts = p.relative_to(base).parts[:-1]
        if p.name != dn.name or any(x.startswith(".") for x in parts):
            continue
        try:
            if skipped(cfg, str(p.relative_to(root))):
                continue
        except ValueError:
            pass                          # a daily folder outside the notes root has no skip list
        outer = parts[:len(parts) - len(inner)] if parts[len(parts) - len(inner):] == inner else None
        hits.append((p, next((s for s in DAILY_SUBDIR_PATTERNS
                              if tuple(x for x in now.strftime(s).split("/") if x) == outer), None)))
    # A copy some layout explains is reported ahead of one nothing explains.
    hits.sort(key=lambda hit: hit[1] is None)
    return hits[0] if hits else None


def daily_note_misplaced(cfg, dn):
    """What to say when today's note exists, but not at `dn`: (its path, the lines that name
    the setting to change), or None when it is nowhere under the daily folder.

    THIS CASE NEVER SAYS TO CREATE THE NOTE. A note made at `dn` would begin a second set of
    daily notes beside the real one, so the lines name the real note and the setting that
    does not match it. Which of the two is in the wrong place is not decided here: when the
    other daily notes are laid out like this one the setting is wrong, and when they are
    where the settings point the note is. Saying is all this does: settings are read here
    and never written."""
    hit = daily_note_elsewhere(cfg, dn)
    if not hit:
        return None
    where, pattern = hit
    has = "`daily_subdir` is {} and does not match where this daily note lives".format(
        json.dumps(cfg.get("daily_subdir", "")))
    if pattern is None:
        lines = [has + ", and no layout this program",
                 "knows leads to that folder. If your other daily notes are laid out the same way, the",
                 "settings are what is wrong: set `daily_dir` and `daily_subdir` so they lead there, in",
                 "{}, then run this again.".format(settings_path())]
    else:
        lines = [has + "; {} does.".format(json.dumps(pattern) if pattern else "an empty value"),
                 "If your other daily notes are laid out the same way, the setting is what is wrong: set it in",
                 "{}, then run this again.".format(settings_path())]
    return where, lines + ["If they are where the settings point and this one note is the stray, move it there.",
                           "Either way do NOT make a second note for today: that begins a second set of daily",
                           "notes beside the real one."]


def daily_note_owed(cfg, dn):
    """What `owed` says about today's daily note."""
    if dn.exists():
        return "exists, add this stretch of work to it"
    moved = daily_note_misplaced(cfg, dn)
    if moved:
        return "\n      ".join(["EXISTS at {}, NOT at {} where the settings point.".format(moved[0], dn)]
                               + moved[1] + ["Add this stretch of work to the note that is there."])
    return "DOES NOT EXIST at {} -- create it from the template".format(dn)


# ------------------------------------------------------------------ the open-work board

def board_path(cfg):
    b = val(cfg, "board")
    # Same join as `daily_dir`: an absolute or `~/...` value wins, a bare name nests under
    # notes_root. A relative value must never resolve against the working directory -- the
    # board check would then find nothing and pass from every folder but one.
    return (notes_dir(cfg) / os.path.expanduser(b)) if b else None


def open_items(cfg):
    b = board_path(cfg)
    if not b or not b.exists():
        return []
    out = []
    for i, line in enumerate(b.read_text(errors="replace", encoding="utf-8-sig").splitlines(), 1):
        s = line.lstrip()
        # All THREE Markdown bullet spellings (-, *, +) and both tick cases: a board
        # written with any of them must not make the whole board phase silently no-op.
        m = re.match(r"[-*+]\s+\[ \]\s*(.*)", s)
        if m:
            out.append((i, m.group(1).strip()))
    return out


# WHAT A DEFERRAL HAS TO NAME, and why it is not a size.
#
# A duration cannot be the test: an agent estimates how long a PERSON would take, so the
# number is wrong by orders of magnitude in both directions and any rule built on it
# inherits that. A category cannot be the test either -- a fixed list of blockers is a
# menu, and picking from a menu costs nothing.
#
# The honest question is whether the work could be done RIGHT NOW, and the answer is a
# NAMED MISSING THING. Something a person still has to answer, a machine nobody has, a
# ruling nobody has made. If nothing can be named, nothing is missing, and the item is not
# a deferral at all -- it is an unstarted task, and the window that wrote it could have
# done it. An EMPTY field is therefore the failure state, and empty is detectable where a
# guessed duration never was.
_NEEDS_RE = re.compile(r"\bneeds:\s*(\S[^\n]*)", re.I)
_EMPTY_NEEDS = {"", "tbd", "todo", "none", "n/a", "na", "nothing", "unknown", "?", "-"}


# A `needs:` THAT NAMES A DECISION MEANS THE ITEM IS ON THE WRONG BOARD.
#
# The needs field was built to stop work being deferred that could just be done. It also
# opened a second hole nobody looked for: "needs: your call on X" reads as diligence, passes
# every check, and parks the owner's DECISION on the agent's board -- the one surface they
# are specifically not asked to read. Measured when it was found: two decisions had been
# sitting inside a note that way for 53 and 51 days.
#
# The discrimination is between a decision and ACCESS, and it has to be, because plenty of
# real agent work legitimately waits on the owner's hardware or credentials. `needs: your
# Windows PC` is access and stays on the agent's board. `needs: your call on the third voice
# engine` is a decision and belongs on theirs.
_DECISION_NEED = re.compile(
    r"\byour (call|pick|choice|ruling|decision|answer|yes|go|sign-?off|ok|okay|approval|"
    r"blessing|verdict|say-?so|word|steer|preference)\b"
    r"|\byou to (decide|choose|rule|pick|approve|answer|confirm|say)\b"
    r"|\bwhich .{0,40}\byou\b.{0,20}\bwant\b", re.I)


def item_needs_a_decision(text, extra=None):
    """Is what this item waits on a DECISION the owner must make, rather than access?"""
    m = _NEEDS_RE.search(re.sub(r"[*_`~]", " ", str(text)))
    if not m:
        return False
    body = m.group(1)
    if _DECISION_NEED.search(body):
        return True
    for w in (extra or []):
        if isinstance(w, str) and w.strip() and re.search(re.escape(w.strip()), body, re.I):
            return True
    return False


def _norm_item(text):
    """A stable identity for a board item: emphasis stripped, clipped to its opening."""
    return re.sub(r"[*_`~\s]+", " ", str(text)).strip()[:120]


# AN ITEM IS ITS BULLET *AND* ITS CONTINUATION LINES.
#
# open_items() returns the `- [ ]` headline alone, which is the right unit for IDENTITY --
# an item is the same item however much prose hangs off it, so the baseline compares
# headlines and a reworded sub-bullet never reads as a brand-new entry.
#
# It is the WRONG unit for reading the item's CONTENT. A board that writes rich items --
# a headline with indented detail beneath it, which is the natural shape and the one this
# board actually uses -- puts `needs:` where a human will read it, one line down. Scanning
# the headline alone then means the field can only satisfy the check by being crammed into
# the bullet itself, so the check quietly punishes the more readable writing and rewards a
# thin item that says nothing.
#
# The dangerous half is the DECISION guard, not the needs guard. `needs: your call on X`
# written on a continuation line evaded the wrong-board check completely: it read as
# diligence to a human and as nothing at all to the program, which is exactly the failure
# that left two decisions sitting for 53 and 51 days. A guard with a blind spot in the
# shape of ordinary formatting is not a guard.
#
# So content questions read the BLOCK and identity questions keep reading the headline.
def item_blocks(cfg):
    """{line number: the item's full text, its indented continuation lines included}."""
    b = board_path(cfg)
    if not b or not b.exists():
        return {}
    lines = b.read_text(errors="replace", encoding="utf-8-sig").splitlines()
    out, cur, cur_ln, cur_indent = {}, None, None, 0

    def flush():
        if cur_ln is not None:
            # NEWLINES, never spaces. `needs:` is a ONE-LINE field -- its pattern stops at
            # the line end -- so flattening the block with spaces makes the field swallow
            # every remaining word of the item. Measured immediately: an item whose needs
            # was a real blocker was refused as an owner's decision, because prose four
            # lines further down happened to say "his call".
            out[cur_ln] = "\n".join(cur)

    for i, line in enumerate(lines, 1):
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        m = re.match(r"[-*+]\s+\[ \]\s*(.*)", stripped)
        if m:
            flush()
            cur, cur_ln, cur_indent = [m.group(1).strip()], i, indent
            continue
        if cur_ln is None:
            continue
        # A blank line does not end the block: a long item breathes. A line indented
        # PAST the bullet is this item's own detail; anything at or left of it is not.
        if not stripped:
            cur.append("")
        elif indent > cur_indent:
            cur.append(stripped)
        else:
            flush()
            cur, cur_ln, cur_indent = None, None, 0
    flush()
    return out


def item_names_need(text):
    """Does this item say what it is waiting for, specifically?"""
    m = _NEEDS_RE.search(re.sub(r"[*_`~]", " ", str(text)))
    if not m:
        return False
    body = m.group(1).strip().strip(".:;- ").lower()
    return len(body) >= 3 and body not in _EMPTY_NEEDS


def board_baseline(cfg):
    """(open count, the item identities) as of the last close; (None, None) with no baseline."""
    f = state_dir(cfg) / "board-open-count.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, None
    items = d.get("items")
    return d.get("open"), (set(items) if isinstance(items, list) else None)


def decisions_baseline(cfg):
    """How many decisions were waiting at the last close, or None with no baseline.

    THERE ARE TWO BOARDS AND THE WINDOW CHECK HAS TO SEE BOTH. Work that clears the HUMAN's
    queue records nothing on the agent's, so a window spent answering their decisions looked
    identical to a window that recorded nothing at all -- and the check's own message already
    names "recorded no decision" as the failure, which is exactly what had happened."""
    f = state_dir(cfg) / "board-open-count.json"
    try:
        return json.loads(f.read_text(encoding="utf-8-sig")).get("decisions")
    except (OSError, ValueError):
        return None


def added_items(cfg, before_items):
    """Open items on the board now that were not there at the last close.

    None when there is no item baseline yet -- one transient window after an upgrade, the
    same shape the open-list size check carries, and honest about not knowing."""
    if before_items is None:
        return None
    return [(ln, t) for ln, t in open_items(cfg) if _norm_item(t) not in before_items]


def record_board_baseline(cfg):
    """Advance the board baseline. CLOSE ONLY -- see the note in verify for why."""
    try:
        f = state_dir(cfg) / "board-open-count.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        items = open_items(cfg)
        # THE ITEM IDENTITIES, not only the count: a count says the board grew, it cannot
        # say WHICH line is new, and the per-item question is the whole check.
        f.write_text(json.dumps({"open": len(items),
                                 "items": sorted({_norm_item(t) for _, t in items}),
                                 "decisions": len(decisions_waiting(cfg))},
                                indent=2), encoding="utf-8")
    except OSError:
        pass


def finished_items(cfg):
    """Ticked boxes still sitting on the board.

    A COMPLETED ITEM LEAVES THE BOARD ENTIRELY. It is not ticked and parked in a Completed
    section: the daily note already holds the detail, and a board that accumulates its own
    history stops being scannable. An unscannable board gets skimmed, and skimming is how a
    fresh session reads long-dead claims aloud as current."""
    b = board_path(cfg)
    if not b or not b.exists():
        return []
    out = []
    for i, line in enumerate(b.read_text(errors="replace", encoding="utf-8-sig").splitlines(), 1):
        s = line.lstrip()
        m = re.match(r"[-*+]\s+\[[xX]\]\s*(.*)", s)
        if m:
            out.append((i, m.group(1).strip()[:88]))
    return out


def board_matches(cfg, changed_rels, outside):
    """Open items that NAME something this window touched.

    THE FOUR ACTIONS. At a checkpoint every relevant item is either
    marked COMPLETE, LEFT OPEN, DELETED, or a new one is ADDED. The fourth is the one that gets
    forgotten and the one that costs most: work surfaces something real, the session ends, and it
    exists nowhere. A board that only ever loses items is a board that stops describing the work.
    """
    names = set()
    for rel in changed_rels:
        names.add(Path(rel).stem.lower())
    for _label, unit, _p in outside:
        names |= {a.lower() for a in unit_aliases(unit, cfg)}
    items = [(ln, text, text.lower()) for ln, text in open_items(cfg)]

    # A TERM THAT APPEARS ACROSS MANY ITEMS IS VOCABULARY, NOT A REFERENCE. This is the hub-note
    # calibration one level down, applied to words. On the first run "checkpoint" and "flags"
    # matched items about neither, because these notes talk about checkpoints and flags
    # constantly. If a word shows up in a third of the board, it identifies nothing.
    try:
        cap = int(cfg.get("board_term_cap", 3))
    except (TypeError, ValueError):
        cap = 3
    common = {n for n in names
              if sum(1 for _, _, low in items if len(n) > 4 and n in low) > cap}

    hits = []
    for ln, text, low in items:
        matched = sorted({n for n in names
                          if len(n) > 4 and n not in common and n in low})
        if matched:
            hits.append((ln, text[:92], matched[:3]))
    return hits


COUNTS_FENCE = "<!-- BEGIN checkpoint: counts -->(.*?)<!-- END checkpoint: counts -->"


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out) + "\n"


def _read_note_exact(path):
    with open(path, "r", encoding="utf-8-sig", errors="surrogateescape", newline="") as file:
        return file.read()


def _write_atomic(path, text):
    """Write via a sibling temp file and rename, so a kill or a full disk mid-write can
    never truncate a human's note. The note's own permissions survive the rename, and a
    write that fails stops with a sentence, never a traceback."""
    dst = os.path.realpath(str(path))     # behind any symlink, so a linked note keeps its link
    from uuid import uuid4
    tmp = Path("{}.tmp-checkpoint-{}-{}".format(dst, os.getpid(), uuid4().hex))
    try:
        bom = b""
        if os.path.exists(dst):
            with open(dst, "rb") as fh:
                bom = fh.read(3)
        # A note that carried a BOM keeps it: the generators read with utf-8-sig, and
        # writing back plain would strip a byte the human's editor put there.
        with open(tmp, "w", encoding="utf-8-sig" if bom == b"\xef\xbb\xbf" else "utf-8",
                  errors="surrogateescape", newline="") as file:
            file.write(text)
        if os.path.exists(dst):
            os.chmod(str(tmp), os.stat(dst).st_mode & 0o7777)
        os.replace(str(tmp), dst)
    except OSError as e:
        sys.exit("checkpoint: could not write {} ({}). Nothing was truncated; a "
                 ".tmp-checkpoint sibling may remain and is safe to delete.".format(path, e))


def _stamp():
    # Hand-rolled 12-hour form: strftime's no-padding flag is platform-specific.
    n = datetime.now()
    return "{} {}:{:02d} {}".format(n.strftime("%Y-%m-%d"), n.hour % 12 or 12,
                                    n.minute, "AM" if n.hour < 12 else "PM")


def cmd_counts(cfg):
    """Write the live numbers into the board, because hand-typed ones rot.

    Three counts written by hand went stale inside a day: the ticket roster, the migration's
    size, and the errata backlog. A fresh session then read them aloud as current. A number is
    true when written; only a generated one is true when READ."""
    notes_dir(cfg)       # the one verb that WRITES honors the same root guard as the readers
    b = board_path(cfg)
    skills_root = Path(os.path.expanduser(str(val(cfg, "skills_root", "~/.claude/skills"))))
    rows = []
    checks = {}          # helper -> "ran", or the reason it delivered no verdict
    try:
        rules = _rules()
        for key, n in rules.counts(cfg, notes_dir(cfg)).items():
            rows.append(("notes: " + key, str(n)))
        checks["notes rules"] = "ran"
    except Exception as e:
        checks["notes rules"] = "did not run ({})".format(e)
    c = helper_program(cfg, "standard_skill", "create_skill.py")
    if c is None:
        pass                              # not named: house machinery a downloader never has
    elif c.exists():
        try:
            r = subprocess.run([sys.executable, str(c), "check", "--all"],
                               capture_output=True, text=True, timeout=300)
            m = re.search(r"(\d+) skills checked: (\d+) clean, (\d+) FAIL, (\d+) WARN",
                          r.stdout or "")
            if m:
                rows += [("skills: total", m.group(1)), ("skills: FAIL", m.group(3)),
                         ("skills: WARN", m.group(4))]
                checks["skill standard"] = "ran"
            else:
                checks["skill standard"] = \
                    "produced no readable output (exit {})".format(r.returncode)
        except Exception as e:
            checks["skill standard"] = "did not run ({})".format(e)
    else:
        checks["skill standard"] = "is not installed"
    if b and b.exists():
        rows.append(("board: open items", str(len(open_items(cfg)))))

    # Dead paths: live files naming something that is not on disk. Counted here so the number is
    # true when read, like every other row.
    rel = helper_program(cfg, "relocate_skill", "jaredrhod_relocate.py", bundled="jaredrhod_relocate")
    dead = None
    if rel is not None and rel.exists():
        try:
            roots = [os.path.expanduser(x) for x in
                     (cfg.get("stale_roots") or [val(cfg, "notes_root", "~"),
                                                 str(val(cfg, "skills_root", "~/.claude/skills"))])]
            out = subprocess.run([sys.executable, str(rel), "stale", "--count-only", "--roots"] + roots,
                                 capture_output=True, text=True, timeout=600).stdout.strip()
            if out.isdigit():
                dead = out
                rows.append(("paths: dead", dead))
                checks["path sweep"] = "ran"
            else:
                checks["path sweep"] = "produced no readable count"
        except Exception as e:
            checks["path sweep"] = "did not run ({})".format(e)
    else:
        checks["path sweep"] = "is not installed"

    # THE CONTENT GATE, over every skill rather than only the public ones.
    # It had only ever run at build time, and with no skill marked public it had therefore never
    # run at all -- so a leak would first be seen on the day it was already being copied. Asking
    # it here means the number is current at every checkpoint instead of discovered on ship day.
    gate = helper_program(cfg, "content_gate")
    leaks = None
    if gate is None:
        pass                              # not named: see helper_program
    elif gate.exists():
        try:
            out = subprocess.run([sys.executable, str(gate), "audit", "--counts"],
                                 capture_output=True, text=True, timeout=600).stdout.strip()
            m2 = re.search(r"findings (\d+)", out)
            if m2:
                leaks = m2.group(1)
                rows.append(("skills: content findings", leaks))
                checks["content gate"] = "ran"
            else:
                checks["content gate"] = "produced no readable count"
        except Exception as e:
            checks["content gate"] = "did not run ({})".format(e)
    else:
        checks["content gate"] = "is not installed"

    skipped = sorted(k for k, v in checks.items() if v != "ran")
    for k in skipped:
        print("NOTE  the {} helper {} -- its counts are reported as not checked".format(k, checks[k]))

    if not b:
        print("no board configured, so no counts fence was written")
    elif not b.exists():
        print("the board is not on disk at {} -- check `board` in settings; no counts "
              "fence was written".format(b))
    else:
        body = "\n\n_Written by `checkpoint.py counts` {}. Quote these, never a number typed into the prose below._\n\n".format(_stamp()) + _table(["count", "now"], rows)
        # surrogateescape ROUND-TRIPS undecodable bytes exactly: one smart quote from a
        # Windows editor must neither crash counts (taking the flags note down with it)
        # nor be replaced -- this text feeds a write, and a human's byte stays theirs.
        text = _read_note_exact(b)
        pat = re.compile(COUNTS_FENCE, re.S)
        if not pat.search(text):
            # SAY IT AND CARRY ON. Exiting here left the OTHER surface unwritten too, so a
            # board missing one fence took the attention note down with it -- the two
            # surfaces disagreeing, which is the exact thing writing them together prevents.
            print("NOTE  the board has no `<!-- BEGIN checkpoint: counts -->` fence, so its\n"
                  "      counts were not written. Paste that marker and its `END` twin where\n"
                  "      you want them. The attention note below is still written.")
        else:
            pre_mtime = b.stat().st_mtime
            try:
                _pm = json.loads((state_dir(cfg) / "counts-board-mtime.json")
                                 .read_text(encoding="utf-8-sig"))
                # An unbroken chain of fence refreshes keeps the ORIGINAL pre-write mtime:
                # a second `counts` in the same window must not promote its own first write
                # into "a human touched the board", or the discount dies on the second run.
                if _pm.get("path") == str(b) and _pm.get("mtime") == pre_mtime:
                    pre_mtime = float(_pm.get("pre") or pre_mtime)
            except (OSError, ValueError, TypeError, AttributeError):
                pass
            _write_atomic(b, pat.sub(lambda m: "<!-- BEGIN checkpoint: counts -->{}<!-- END checkpoint: counts -->".format(body), text, count=1))
            # Remember the mtime THIS write produced AND the one before it, so verify can
            # tell "only the fence refresh happened" from "a human curated the board and
            # then ran counts" -- discounting the second would be a false FAIL.
            try:
                (state_dir(cfg) / "counts-board-mtime.json").write_text(
                    json.dumps({"path": str(b), "mtime": b.stat().st_mtime,
                                "pre": pre_mtime}),
                    encoding="utf-8")
            except OSError:
                pass
            print("wrote {} live counts into {}".format(len(rows), b.name))

    # The same numbers, on the surface a boot actually reads. One generator, two surfaces, so they
    # cannot disagree: the board's fence stops its own prose quoting a stale figure, and the flags
    # note is where a human is told there is something waiting.
    def _cnt(value, owner):
        # a count is only a count when its check RAN; a skipped check contributes NO row
        # (the fence footer and the terminal say which checks were skipped and why), so a
        # helper-less machine is never charged a permanent all-"not checked" table at
        # every boot
        return value if checks.get(owner) == "ran" else None

    me = Path(__file__).name
    review = [
        ("things in a skill a stranger should not read", _cnt(leaks, "content gate"),
         "`python3 {} audit`".format(gate.name if gate is not None else "<content gate>")),
        ("dead paths in live files", _cnt(dead, "path sweep"),
         "`python3 {} stale`".format(rel.name if rel is not None else "jaredrhod_relocate.py")),
        ("plans marked active that read as finished",
         _cnt(dict(rows).get("notes: status"), "notes rules"),
         "`python3 {} sweep --audit status`".format(me)),
        ("notes carrying their own errata", _cnt(dict(rows).get("notes: errata"), "notes rules"),
         "`python3 {} sweep --audit errata`".format(me)),
        ("notes with bad frontmatter",
         _cnt(dict(rows).get("notes: frontmatter"), "notes rules"),
         "`python3 {} sweep --audit frontmatter`".format(me)),
        ("wikilinks pointing at nothing", _cnt(dict(rows).get("notes: links"), "notes rules"),
         "`python3 {} sweep --audit links`".format(me)),
        ("notes no folder index names", _cnt(dict(rows).get("notes: index"), "notes rules"),
         "`python3 {} sweep --audit index`".format(me)),
        ("files no index declares", _cnt(dict(rows).get("notes: files"), "notes rules"),
         "`python3 {} sweep --audit files`".format(me)),
        ("daily notes with a broken index", _cnt(dict(rows).get("notes: daily"), "notes rules"),
         "`python3 {} sweep --audit daily`".format(me)),
        ("skills failing the standard", _cnt(dict(rows).get("skills: FAIL"), "skill standard"),
         "`python3 {} check --all`".format(c.name if c is not None else "create_skill.py")),
        ("skills below the standard", _cnt(dict(rows).get("skills: WARN"), "skill standard"),
         "`python3 {} check --all`".format(c.name if c is not None else "create_skill.py")),
    ]
    # THE AGENT'S QUEUE AND THE HUMAN'S ARE DIFFERENT SURFACES. `agent_review` names where
    # the mechanical counts go; empty means they go to the board's own fence only, which is
    # the right answer when the flags note has been given over to the human entirely. A
    # mechanical finding is a lookup, never a decision, so putting it on a human's board
    # makes that board never-empty -- and a never-empty alarm is one nobody reads.
    if val(cfg, "agent_review", ""):
        print("agent review: {}".format(write_review(cfg, review, skipped)))
    else:
        print("agent review: on the board's own counts fence (the flags note is the human's)")
    # The human's side: lift any decision that has WAITED into the alarm zone.
    print("decisions: {}".format(write_decisions(cfg)))
    return 0


# --------------------------------------------------------------------------- the two phases

def print_board(cfg, changed_rels, out_ch):
    """THE BOARD section, printed on EVERY window that had any work in it.

    Deliberately NOT behind the have-notes path: a window spent entirely in code and repos is
    the one MOST likely to have made an open item false, so it is the one that most needs the
    prompt. A window that touched no note at all still gets this section."""
    bp = board_path(cfg)
    print("\n-- THE BOARD --")
    # A clean verdict about a board that is not there would be a green ok nobody
    # earned -- the same law the ABSENT helpers follow. A CONFIGURED board that is
    # missing from disk is a different fact and gets said as one.
    if not bp:
        print(" (no open-work board is configured, so nothing here was checked)")
        return
    if not bp.exists():
        print(" (the open-work board is not on disk at {} -- check `board` in settings)"
              .format(bp))
        return
    hits = board_matches(cfg, changed_rels, out_ch)
    if hits:
        print(" Open items this window touched. Each one: COMPLETE, LEAVE OPEN, or DELETE.")
        for ln, text, why in hits:
            print("      line {:<5} {}{}".format(
                ln, text, "   (matched: {})".format(", ".join(why)) if why else ""))
    else:
        print(" No open item names anything you touched.")
    fin_o = finished_items(cfg)
    if fin_o:
        print(" {} finished item(s) are still on the board. A completed item LEAVES; the daily"
              " note is the record.".format(len(fin_o)))
    print(" AND ADD what this window surfaced that is not on it yet. That is the action that gets")
    print(" forgotten, and the only one whose cost is invisible: work found something real, the")
    print(" session ended, and it exists nowhere.")


def cmd_owed(cfg):
    """PHASE ONE: what is owed. Obligations, never instructions."""
    since = last_mark(cfg)
    rows = touched(cfg, since)
    when = datetime.fromtimestamp(since).strftime("%Y-%m-%d %H:%M") if since else "never"
    print("Last checkpoint: {}".format(when))
    print("Notes touched since: {}\n".format(len(rows)))
    # An empty NOTES window does not mean nothing happened. The whole point of the outside roots
    # is that a night can be spent rewriting skills and touching no note at all, which is exactly
    # the silence this is here to break. The outside tree is walked ONCE and shared -- on a
    # `repos` root every walk is a full git sweep.
    out_ch = outside_changes(cfg, since)
    un_early = unrecorded(cfg, since, [r for _, r in rows], outside=out_ch)
    if not rows and not un_early:
        print("Nothing has changed. There is nothing to checkpoint.")
        return 0
    if not rows:
        print("NO NOTES CHANGED, but work happened outside them:\n")
        for label, name, _ in un_early:
            print("      {:<12} {}".format(label, name))
        print("\nThat is the silence this checks for. Record what matters, then verify.")
        # NOT a short circuit. A code-only stretch still owes a daily note (verify FAILS
        # without one) and is the likeliest kind of window to have made a board item false.
        dn_e = daily_note_path(cfg)
        print("\n-- OWED --")
        seals_early = drifted_seals(cfg)
        if seals_early is None:
            pass                          # no seal named, nothing to say
        elif seals_early is ABSENT:
            print(" 0. THE SEAL NAMED IN SETTINGS IS NOT ON DISK, so nothing checked whether blessed code drifted.")
        elif isinstance(seals_early, _Unrunnable):
            print(" 0. THE SEAL CHECK COULD NOT RUN ({}), so seal drift is UNKNOWN."
                  .format(seals_early.why))
        elif seals_early:
            print(" 0. {} SEAL(S) NEED THE OWNER'S BLESS: {}".format(
                len(seals_early), ", ".join(n for n, _w, _f in seals_early)))
        print(" 1. TODAY'S DAILY NOTE: {}".format(daily_note_owed(cfg, dn_e)))
        print_board(cfg, [], out_ch)
        return 0

    for m, rel in rows[:40]:
        print("   {}  {}".format(datetime.fromtimestamp(m).strftime("%H:%M"), rel))
    if len(rows) > 40:
        print("   ... and {} more".format(len(rows) - 40))
    if not since:
        # Said on EVERY first run, not only the over-40 case: a small folder's first
        # `owed` still lists everything ever written, and without this line that reads
        # as debt instead of an unset baseline.
        print("   (a first run measures from the beginning of time; the first `close`"
              " sets the baseline, and the real window starts there)")

    dn = daily_note_path(cfg)
    drifted_early = drifted_seals(cfg)
    print("\n-- OWED --")
    if drifted_early is None:
        pass                              # no seal named, nothing to say
    elif drifted_early is ABSENT:
        print(" 0. THE SEAL NAMED IN SETTINGS IS NOT ON DISK, so nothing checked whether blessed code drifted.")
    elif isinstance(drifted_early, _Unrunnable):
        print(" 0. THE SEAL CHECK COULD NOT RUN ({}), so seal drift is UNKNOWN."
              .format(drifted_early.why))
    elif drifted_early:
        print(" 0. {} SEAL(S) NEED THE OWNER'S BLESS: {}".format(
            len(drifted_early), ", ".join(n for n, _w, _f in drifted_early)))
    print(" 1. TODAY'S DAILY NOTE: {}".format(daily_note_owed(cfg, dn)))
    print(" 2. Every note above: does it still match reality after everything that followed it?")

    ref, hubs = neighbourhood(cfg, [r for _, r in rows])
    if ref:
        print(" 3. THESE REFERENCE WHAT YOU CHANGED AND DID NOT THEMSELVES CHANGE."
              " Read each and decide:")
        for rel, hits in ref[:25]:
            print("      {}  ->  {}".format(rel, ", ".join(hits)))
        if len(ref) > 25:
            print("      ... and {} more".format(len(ref) - 25))
    else:
        print(" 3. Nothing else in your notes references what you changed.")
    if hubs:
        print("      (hub notes excluded, too widely linked for the signal to mean anything: {})"
              .format(", ".join(hubs)))

    # A LINK IS NOT THE ONLY WAY A NOTE DESCRIBES SOMETHING. Tracking notes, indexes and
    # plans name a subject in prose and link it never, so the check above cannot see them
    # and reports a clean pass -- which is how a slot recorded as CLOSED survived the
    # session that proved it false.
    named, vocab = named_by(cfg, [r for _, r in rows], out_ch)
    if named:
        print("    THESE NAME WHAT YOU CHANGED WITHOUT LINKING IT -- the link check above is"
              " blind to these. Read each and decide:")
        for rel, hits in named[:15]:
            print("      {}  ->  {}".format(rel, ", ".join(hits)))
        if len(named) > 15:
            print("      ... and {} more".format(len(named) - 15))
    if vocab:
        print("      ({} name(s) dropped as vocabulary, too common across notes to identify"
              " anything; tune with named_term_cap)".format(vocab))

    nxt = 4
    if len(rows) > 2:
        early = rows[0][1]
        span = (rows[-1][0] - rows[0][0]) / 60
        if span > 30:
            print(" {}. `{}` was written {:.0f} minutes before the last change in this window."
                  " What you wrote at the start is the most likely thing to have been overtaken."
                  .format(nxt, early, span))
            nxt += 1

    un = un_early
    if un:
        print(" {}. CHANGED OUTSIDE YOUR NOTES, AND NO NOTE IN THIS WINDOW NAMES IT."
              " Record it, or say why not:".format(nxt))
        for label, name, names in un:
            print("      {:<12} {}".format(label, name))

    print_board(cfg, [r for _, r in rows], out_ch)

    print("\nDo them however you see fit. This has no opinion on what you write.")
    print("Then run `verify` -- that is the half that earns its keep.")
    return 0


def cmd_verify(cfg):
    """PHASE TWO: was it actually done, and is it right."""
    since = last_mark(cfg)
    rows = touched(cfg, since)
    # THE SEAL ALARM UPDATES ON EVERY VERIFY, before any short-circuit. A quiet window
    # says nothing about the seals: skills drift from CODE edits, which touch no note, and an
    # early return here once left a rename's whole bless debt invisible on the flags note for
    # forty minutes while every close in the stretch was forced past the writer.
    drifted = drifted_seals(cfg)
    # A seal check that DELIVERED NO VERDICT must not touch the alarm fence: clearing it on
    # a crash -- or on the seal itself having been removed -- would erase a possibly-true
    # standing alarm. Only a real answer (findings, or a clean scan) rewrites the fence.
    alarm = None
    if drifted is not None and not isinstance(drifted, _Unrunnable) and drifted is not ABSENT:
        alarm = write_seal_alarm(cfg, drifted)
    rels = [r for _, r in rows]
    # The board's own mtime memory, read EARLY so the fence-refresh discount can apply to
    # the touched list itself: a board whose only change is our counts write is not a note
    # this window curated, and counting it (or rule-checking it) says otherwise.
    bp = board_path(cfg)
    counts_mtime = None
    try:
        _cm = json.loads((state_dir(cfg) / "counts-board-mtime.json")
                         .read_text(encoding="utf-8-sig"))
        # the fence refresh is discounted ONLY when the board was untouched before it --
        # a human edit followed by `counts` is real work, not bookkeeping
        if bp and _cm.get("path") == str(bp) and float(_cm.get("pre") or 0) <= since:
            counts_mtime = _cm.get("mtime")
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if bp and counts_mtime is not None and bp.exists() and bp.stat().st_mtime == counts_mtime:
        try:
            _brel = str(bp.relative_to(notes_dir(cfg)))
            if _brel in rels:
                rels.remove(_brel)
                rows = [(m, r) for m, r in rows if r != _brel]
        except ValueError:
            pass
    un = unrecorded(cfg, since, rels)
    # A window with no touched notes and nothing changed outside them has nothing to verify.
    # A CODE-ONLY window is not that: work happened outside the notes, so it still owes a
    # daily note and an account -- the early return here once waved exactly that through,
    # which is the single window most likely to hide unrecorded work.
    if not rows and not un:
        print("Nothing changed since the last checkpoint; nothing to verify.")
        if drifted is None:
            pass
        elif drifted is ABSENT:
            print("(the seal is not installed, so that check was SKIPPED)")
        elif isinstance(drifted, _Unrunnable):
            print("(the seal check could not run ({}), so it was SKIPPED -- not passed)"
                  .format(drifted.why))
        elif drifted:
            print("(seal alarm: {} item(s) -- {})".format(
                len(drifted),
                "refreshed on the flags note" if alarm is not None and not isinstance(alarm, str)
                else (alarm if isinstance(alarm, str)
                      else "NOT persisted; no flags note is configured")))
        elif isinstance(alarm, str):
            print("({})".format(alarm))
        return 0
    if rows:
        print("Verifying {} note(s) touched since the last checkpoint.\n".format(len(rels)))
    else:
        print("No notes changed in this window, but work happened outside them; "
              "verifying the window anyway.\n")

    dn = daily_note_path(cfg)
    ok = True
    soft = 0          # checks that could not run: never a pass, never a wedge
    if not dn.exists():
        moved = daily_note_misplaced(cfg, dn)
        if moved:
            print("FAIL  today's daily note is not where the settings point: {}".format(dn))
            print("      It exists at {}".format(moved[0]))
            for line in moved[1]:
                print("      " + line)
        else:
            print("FAIL  today's daily note does not exist: {}".format(dn))
            if not val(cfg, "daily_dir"):
                print("      (`daily_dir` is not set, so the note is expected at the notes "
                      "root -- set it if your dailies live elsewhere)")
        ok = False
    elif dn.stat().st_mtime <= since:
        print("FAIL  today's daily note was NOT updated in this window. A checkpoint that does not"
              "\n      record the work is not a checkpoint.")
        ok = False
    else:
        print("ok    today's daily note was written in this window")

    # `un` was computed at the top of the verify, on the same rels, and shared with the
    # nothing-to-verify decision -- one walk, one answer.
    if un:
        print("\nFAIL  {} thing(s) changed outside the notes with no note naming them:"
              .format(len(un)))
        for label, name, _ in un:
            print("        {:<12} {}".format(label, name))
        print("      A skill card is not your notes. If a change is deliberate and needs no"
              "\n      note, say so in the daily note and it stops being flagged.")
        ok = False

    # Every unit this window touched, not only the ones missing a note: a skill you DID write
    # up still has copies of its rules elsewhere, and writing the note does nothing about them.
    # EVERY unit the window touched, not the UNNAMED subset. `un` is only the ones missing a
    # note -- and a skill you DID write up still has copies of its rules elsewhere, which
    # writing the note does nothing about. Reading `un` here would have made the report vanish
    # exactly when the work was documented properly, which is backwards.
    _touched = {n for _lbl, n, _p in outside_changes(cfg, since)}
    _ripple = echoed_by(cfg, _touched)
    if _ripple:
        print("\nNOTE  a skill you touched has its rules RESTATED elsewhere:")
        for src, who in sorted(_ripple.items()):
            print("        {} -> restated by {}".format(src, ", ".join(sorted(who))))
        print("      If you changed a RULE and not just code, those copies are now stale and"
              "\n      nothing else will say so. This never blocks the close.")

    fin = finished_items(cfg)
    if fin:
        print("FAIL  {} finished item(s) are still sitting on the board. A completed item LEAVES;"
              "\n      the daily note is the record. Remove them:".format(len(fin)))
        for ln, text in fin[:8]:
            print("        line {:<5} {}".format(ln, text))
        ok = False

    # bp and counts_mtime were read at the top of the verify, where the fence-refresh
    # discount also prunes the board from the touched list itself.
    if bp and bp.exists() and (bp.stat().st_mtime <= since
                               or bp.stat().st_mtime == counts_mtime):
        # THE OTHER BOARD COUNTS. Clearing the human's decisions IS recording decisions,
        # and it leaves no mark on the agent's board by design.
        _d_before = decisions_baseline(cfg)
        _d_now = len(decisions_waiting(cfg))
        if _d_before is not None and _d_now < _d_before:
            print("ok    the board was untouched, but {} decision(s) were cleared off the"
                  "\n      human's board this window ({} -> {})".format(
                      _d_before - _d_now, _d_before, _d_now))
        else:
            # An unchanged board is not itself a failure; the agent must judge what is owed.
            print("ok    the board was not touched this window -- see the question below")

    elif bp and bp.exists():
        # ADDING TO THE BOARD DOES NOT SATISFY THIS CHECK. Offering ADD as one way to
        # satisfy a check about diligence makes it the cheapest way, so a window that
        # closed nothing clears it with one new line, and the tool pays out for the
        # behaviour the rule exists to stop.
        #
        # A window that only GREW the board now has to answer for it, and the answer is
        # per-item rather than a mood: every item it added must NAME WHAT IT NEEDS. An
        # item that can name nothing is one the window could have done.
        _b_count, _b_items = board_baseline(cfg)
        _added = added_items(cfg, _b_items)
        _after = len(open_items(cfg))
        _only_grew = _b_count is not None and _after > _b_count
        # Read the whole block, never the bullet alone -- see item_blocks() for why.
        _blocks = item_blocks(cfg)
        _full = lambda ln, t: _blocks.get(ln, t)
        _unjustified = [(ln, t) for ln, t in (_added or [])
                        if not item_names_need(_full(ln, t))]
        # Wrong-board items are checked whether the board grew or not: an item waiting on a
        # decision is misfiled the moment it is written, not only in a window that grew.
        _dec_words = val(cfg, "decision_words", []) or []
        _owners_call = [(ln, t) for ln, t in (_added or [])
                        if item_needs_a_decision(_full(ln, t), _dec_words)]
        if _added is None:
            print("ok    the open-work board was updated in this window")
            # EVERY soft site must print a NOTE, because the verdict line tells the reader to
            # go and find one. This branch used to print only the parenthetical above, so a
            # first run ended with "see the NOTEs above" pointing at nothing -- sending the
            # reader hunting a missing message at the exact moment they are already puzzled
            # about why a clean-looking run refused.
            print("NOTE  no item baseline yet, so added items were not checked for a named"
                  "\n      need -- the next `close` records one. Nothing is wrong; this check"
                  "\n      simply has nothing to measure against on a first run.")
            soft += 1
        elif _owners_call:
            print("FAIL  {} item(s) added to the AGENT's board are waiting on a DECISION only the"
                  "\n      owner can make. That is their board's job, and this one is the surface"
                  "\n      they are not asked to read -- which is how a decision sits for weeks."
                  "\n      Move these to the human's board with the date they were really"
                  "\n      raised:".format(len(_owners_call)))
            for ln, t in _owners_call[:6]:
                print("        line {:<5} {}".format(ln, _norm_item(t)[:86]))
            ok = False
        elif _only_grew and _unjustified:
            print("FAIL  this window only GREW the board, and {} added item(s) do not say what"
                  "\n      they are waiting for. An item that can name nothing missing is one"
                  "\n      this window could have DONE. Do it, or add `needs: <the specific"
                  "\n      thing you do not have>`:".format(len(_unjustified)))
            for ln, t in _unjustified[:6]:
                print("        line {:<5} {}".format(ln, _norm_item(t)[:88]))
            ok = False
        elif _only_grew:
            print("ok    the board grew, and every added item names what it needs")
        else:
            print("ok    the open-work board was updated in this window")
    elif bp:
        print("FAIL  the open-work board is not on disk at {} -- check `board` in settings."
              .format(bp))
        ok = False
    else:
        print("NOTE  no open-work board is configured, so the board checks were SKIPPED.")
        soft += 1

    # Ask whether the board reflects the work; a timestamp cannot answer that question.
    if bp and bp.exists():
        _hits = []
        try:
            _hits = board_matches(cfg, rels or [], outside_changes(cfg, since))
        except Exception:
            pass
        print("\n-- IS THE BOARD STILL TRUE? ({} note(s), {} thing(s) outside them) --".format(
            len(rels or []), len(outside_changes(cfg, since))))
        if _hits:
            print("   Open items that NAME what this window touched. Each: COMPLETE, or stays open?")
            for _ln, _text, _m in _hits[:8]:
                print("      line {:<5} {}".format(_ln, _text))
            if len(_hits) > 8:
                print("      ... and {} more".format(len(_hits) - 8))
        else:
            print("   No open item names anything this window touched.")
        print("   ANSWER THESE TO THE HUMAN, OUT LOUD, BEFORE CLOSING:")
        print("     1. Did anything come up that YOU still owe? It goes on the board naming")
        print("        what it NEEDS -- if it can name nothing, it is not a deferral, it is")
        print("        work you could have done.")
        print("     2. Did anything come up that THEY owe -- a call only they can make? That")
        print("        goes on their note, dated, and never onto the agent's board.")
        print("     3. Did this window FINISH anything already listed on either? It comes off.")
        print("   If all three are honestly no, say so and close. Silence is not an answer.")

    # A code-only window has no touched notes to check rules or paths ON; saying so plainly
    # beats invoking the helpers over an empty list and printing headers about nothing.
    if not rels:
        print("\n(no touched notes, so the rule checks and the path sweep have nothing to run on)")
        out = ""
    else:
        out = run_rules(cfg, rels)
    if not rels:
        pass
    elif out.startswith("checkpoint: the rule checks"):
        print("\nNOTE  {}".format(out))
        soft += 1
    else:
        print("\n-- THE RULES, on the touched notes only --")
        print(out.rstrip())
        # THE FIRST RUN HAS NO WINDOW, SO ITS FINDINGS CANNOT BE THIS WINDOW'S WORK.
        # With no baseline, `since` is 0 and the "window" is the entire history of the notes,
        # so every note ever written is judged as though this stretch of work produced it.
        # On a MIGRATED vault that wedges the close outright: a years-old daily note whose
        # session headings never recorded a clock time is a finding nobody can clear honestly
        # -- the times are not recoverable, so the only ways to satisfy it are to invent
        # timestamps or to delete the one real timestamp that exists. And the window only
        # narrows AFTER a close, which is the thing being refused. Findings are still printed
        # in full, and the very next run -- measuring a real window -- enforces them normally.
        if _rules().failed(out):
            if since <= 0:
                print("\nNOTE  this is the first run, so the window is the whole history of your"
                      "\n      notes rather than a stretch of work. The findings above are"
                      "\n      reported but do not block this close: they are pre-existing, not"
                      "\n      something this window did. The next run measures a real window"
                      "\n      and they block normally from then on.")
                soft += 1
            else:
                ok = False

    # DID THIS WINDOW CLOSE MORE THAN IT OPENED? It exists because the opposite failure is
    # invisible while it happens: every new entry looks like diligence, each one is
    # individually reasonable, and the board grows until nobody can carry it. Intention
    # cannot be checked; a count can. A window that leaves the board LONGER is reported as
    # the defect it is, and it does not block a close -- sometimes real work genuinely
    # opens more than it shuts, and that is a decision to make knowingly rather than one a
    # tool makes for you.
    bcount_f = state_dir(cfg) / "board-open-count.json"
    try:
        before = json.loads(bcount_f.read_text(encoding="utf-8-sig")).get("open")
    except (OSError, ValueError):
        before = None
    after = len(open_items(cfg))
    if before is not None and after != before:
        d = after - before
        if d > 0:
            print("\n-- THE BOARD GREW --")
            print("   {} open item(s) -> {}: this window ADDED {} more than it closed."
                  .format(before, after, d))
            print("      Every entry looked reasonable when it was written; that is exactly how\n"
                  "      a backlog is built. Fix what can be fixed now, or say out loud\n"
                  "      that deferring it was a decision. Not a blocker -- a number to\n"
                  "      answer for.")
        else:
            print("\nok    the board SHRANK this window ({} -> {})".format(before, after))
    # THE BASELINE IS NOT ADVANCED HERE, and that is load-bearing. `verify` reports; only
    # `close` says a window is finished. Advancing on every verify meant a FAILING run still
    # moved the mark, so the item it had just refused became part of the baseline and the
    # very next run passed with that item untouched -- a check that fires exactly once and
    # then blesses whatever it caught. Same defeat the open-list check documents, rebuilt by
    # accident. See record_board_baseline, called from close.

    # THE OPEN LISTS YOU EDITED AROUND. Structural, never semantic: it says only that you
    # touched the note and left its own list of what is still owed untouched.
    # REWORDING IS NOT RESOLVING, and a fingerprint alone cannot tell them apart: ANY edit
    # changes it, and editing that note is exactly what you are doing when this fires. The
    # instruction is "move what is still real onto the board or delete what is done", and
    # retyping the list satisfies neither while going green.
    #
    # So a GROWN list clears only when the BOARD gained an item -- something actually moved
    # to where decisions get made. A list that SHRANK clears on its own, because deleting
    # what is done is the other legitimate answer and it touches no board.
    unrevisited = unrevisited_open_lists(cfg, [r for _, r in rows])
    if unrevisited:
        _board_now = len(open_items(cfg))
        _board_gained = before is not None and _board_now > before
        untouched = [r for r, why in unrevisited if why == "untouched"]
        grew = [] if _board_gained else [r for r, why in unrevisited if why == "grew"]
        if untouched:
            print("\n-- OPEN LISTS NOT REVISITED --")
            for rel in untouched[:10]:
                print("   {}".format(rel))
            if len(untouched) > 10:
                print("   ... and {} more".format(len(untouched) - 10))
            print("      You edited these and left their own open-work list alone. Read each list\n"
                  "      and either move what is still real onto the board or delete what is done.\n"
                  "      This is the exact shape that asked for work already finished.")
            ok = False
        if grew:
            print("\n-- OPEN LISTS REWORDED, NOT RESOLVED --")
            for rel in grew[:10]:
                print("   {}".format(rel))
            if len(grew) > 10:
                print("   ... and {} more".format(len(grew) - 10))
            print("      You rewrote these lists and they got LONGER, and nothing reached the\n"
                  "      board this window. Editing a list is not clearing it. Move what is still\n"
                  "      real onto the board -- that is where a decision gets made -- or delete\n"
                  "      what is done. A list that only ever gets rephrased keeps asking forever.")
            ok = False

    # THE PATH SWEEP, on this window's files only. A migration's real failure mode is a pointer
    # left aimed at something that moved: it raises nothing, breaks nothing today, and surfaces
    # weeks later as a job that cannot find its own code. Asking the question at the checkpoint
    # that follows the move is the only moment anyone still remembers what moved.
    stale = run_stale(cfg, [notes_dir(cfg) / r for r in rels]) if rels else None
    if not rels:
        pass                          # already said above: nothing touched, nothing to sweep
    elif stale is ABSENT:
        print("\nNOTE  the path sweep is not installed, so that check was SKIPPED.")
        soft += 1
    elif stale and "DEAD PATH" in stale:
        print("\n-- PATHS, on the touched notes only --")
        print(stale.rstrip())
        print("\n      Something you touched names a path that is not on disk. Repoint it, or say\n"
              "      in the line that the thing is retired, which is what marks it as history.")
        ok = False
    elif stale:
        # The sweep itself failed. Saying "a path is dead" here would be a lie about what
        # happened; saying nothing would hide that the check did not run. So it is a notice.
        print("\nNOTE  the path sweep could not run: {}".format(stale.strip()))
        soft += 1
    elif rels:
        print("\nok    nothing you touched names a path that is missing")

    # THE SEALS, written at the top of this verify. Deliberately does NOT set ok=False:
    # blessing is the owner's hand and an agent cannot do it, so a drifted seal must never
    # wedge a close. It persists on the flags note instead, where a boot says it out loud.
    if drifted is None:
        pass                              # no seal named: not a check that was skipped
    elif drifted is ABSENT:
        print("\nNOTE  the seal named in settings is not on disk, so that check was SKIPPED.")
        soft += 1
    elif isinstance(drifted, _Unrunnable):
        print("\nNOTE  the seal check could not run ({}), so it was SKIPPED -- not passed."
              .format(drifted.why))
        soft += 1
    elif drifted:
        print("\n-- SEALS --")
        for n, why, _fix in drifted:
            print("   {:<34} {}".format(n, why))
        if alarm is None:
            print("      NOTE: no flags note is configured, so this has nowhere to persist --\n"
                  "      it is only said here. Set `flags_path` to make it stick.")
            soft += 1
        elif isinstance(alarm, str):
            print("      NOTE: {}".format(alarm))
            soft += 1
        else:
            print("      Raised under NEEDS YOU NOW. This does not block the close -- an agent\n"
                  "      cannot bless -- but it will keep saying so at every boot until it is done.")
    else:
        print("\nok    every sealed skill still matches what was blessed")
        if isinstance(alarm, str):
            print("NOTE  {}".format(alarm))
            soft += 1

    extra = (" ({} check(s) could not run -- see the NOTEs above)".format(soft)
             if soft else "")
    if ok:
        print("\nVERIFIED{}. Close it with `close`.".format(extra))
    else:
        print("\nNOT CLEAN{}. Fix the above, then `verify` again.".format(extra))
    return 0 if ok else 1


def cmd_close(cfg):
    """Close the window. THERE IS NO OVERRIDE, and that is the point.

    An escape that skips the verify covers a DEFECT IN A CHECK far more often than it covers
    a real exception, and every use of it relieves the pressure that would otherwise force
    the check to be repaired. A pressure valve on an uncalibrated check is what keeps it
    uncalibrated.

    The reasoning that removed it: a refusal is either the check being wrong, in which case
    fix the check, or the rule being wrong, in which case fix the rule. There is no third
    case, because there is no emergency here -- **not closing costs almost nothing.** The
    window simply stays open and the next one measures from further back, which is a tiny
    price for a check that actually binds.

    So a refusal is a bug report now, and the only ways past it are doing the work or fixing
    the thing that is wrong about the demand."""
    rc = cmd_verify(cfg)
    if rc != 0:
        # A checkpoint refusal must be reported in the conversation, not silently ignored.
        print("\nNOT CLOSED. Every finding above is either work still owed or a defect in the"
              "\ncheck itself -- there is no third possibility and no way to wave it through."
              "\nFix the work, or fix the check. Leaving the window open costs almost nothing:"
              "\nthe next checkpoint simply measures from further back."
              "\n\nBEFORE YOU DO ANYTHING ELSE: TELL THE HUMAN, IN PLAIN WORDS, WHY THIS"
              "\nWILL NOT CLOSE. Name what refused, say whether you think it is work you"
              "\nstill owe or a check that is wrong, and let them rule. Do not retry it"
              "\nquietly, do not carry on with other work, and do not end your turn without"
              "\nsaying it. A refusal nobody hears is a window that goes unclosed every"
              "\nnight with nobody ever told, which is the whole failure this exists to stop.")
        return rc
    print()
    # RE-BASELINE THE OPEN LISTS. Whatever they say at the close is what the next window
    # measures against, so a list you did revisit stops being flagged and one you left alone
    # is flagged again the next time you edit around it.
    write_open_state(cfg, [r for _, r in touched(cfg, last_mark(cfg))])
    # The board baseline advances HERE and nowhere else, so a refused item stays refused
    # until somebody deals with it rather than aging quietly into the baseline.
    record_board_baseline(cfg)
    state_file(cfg).write_text(json.dumps(
        {"at": time.time(), "closed": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, indent=2), encoding="utf-8")
    print("Checkpoint closed. The next one measures from here.")
    return 0


SWEEP_MARK = "<!-- checkpoint: sweep -->"


def _sweep_note(cfg):
    """Where the scheduled sweep's one drift line lands: the AGENT's board, and ONLY the board.
    A drift count is a LOOKUP, not a decision -- a dangling link or a bad frontmatter value is
    work an agent does, and writing it where a human is shown it at every session start makes
    that surface permanently non-empty, which teaches its reader to skim. So the human's
    attention note is never a fallback: with no board configured the line has nowhere to go
    and says so on stderr."""
    return board_path(cfg)


def _sweep_write(cfg, fp, body):
    """Write the board and record the write the way `counts` records its fence refresh, so
    the next verify can tell "the sweep wrote its line" from "a human curated the board"
    and does not charge a quiet day with a touched note it never touched."""
    pre = fp.stat().st_mtime
    try:
        _pm = json.loads((state_dir(cfg) / "counts-board-mtime.json").read_text(encoding="utf-8-sig"))
        if _pm.get("path") == str(fp) and _pm.get("mtime") == pre:
            pre = float(_pm.get("pre") or pre)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    _write_atomic(fp, body)
    try:
        (state_dir(cfg) / "counts-board-mtime.json").write_text(
            json.dumps({"path": str(fp), "mtime": fp.stat().st_mtime, "pre": pre}), encoding="utf-8")
    except OSError:
        pass


def _sweep_holler(cfg, text):
    """At most one sweep line on the board at a time, added byte-exactly: the board keeps its
    own line endings and every byte a human wrote. Failure costs one stderr line and nothing
    else: bookkeeping never breaks a run."""
    try:
        fp = _sweep_note(cfg)
        if fp is None or not fp.exists():
            print("checkpoint: no board is on disk, so the drift line has nowhere to land "
                  "(set `board` in settings)", file=sys.stderr)
            return
        current = _read_note_exact(fp)
        nl = "\r\n" if "\r\n" in current else "\n"
        body = "".join(l for l in current.splitlines(keepends=True) if SWEEP_MARK not in l)
        if body and not body.endswith("\n"):
            body += nl
        body += "{} - **sweep {}:** {}{}".format(SWEEP_MARK, _stamp(), text, nl)
        _sweep_write(cfg, fp, body)
    except Exception as e:
        print("checkpoint: could not write the drift line ({})".format(e), file=sys.stderr)


def _sweep_clear(cfg):
    try:
        fp = _sweep_note(cfg)
        if fp is None or not fp.exists():
            return
        current = _read_note_exact(fp)
        if SWEEP_MARK not in current:
            return
        _sweep_write(cfg, fp, "".join(l for l in current.splitlines(keepends=True) if SWEEP_MARK not in l))
    except Exception:
        pass


def cmd_sweep(cfg, args):
    """The whole notes folder against the rules. `--audit <key>` for one audit, `--limit N` to
    see more of each.

    `--scheduled` is the nightly shape, and it is SILENT WHEN THE NOTES ARE NOT GETTING WORSE:
    hundreds of standing findings raised every night would train the reader to ignore them,
    and then the sweep can report nothing. It compares against the last scheduled run and
    speaks only when a count went UP -- one line on the board, exit 20 -- and clears that
    line when the counts stop rising. Schedule it with your own scheduler, through the seal
    if you have one (20 is a clean exit for that runner: it means drift was found and already
    raised). Nothing here installs a schedule; that stays a human's choice."""
    only = args[args.index("--audit") + 1] if "--audit" in args else None
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 25
    rules = _rules()
    root = notes_dir(cfg)
    if "--scheduled" not in args:
        try:
            results = rules.run(cfg, root, only=only)
        except ValueError as e:
            print("checkpoint: {}".format(e), file=sys.stderr)
            return 2
        _total, text = rules.render(results, limit=limit)
        print(text.lstrip("\n"))
        return 0
    counts = rules.counts(cfg, root)
    state = state_dir(cfg) / "sweep-last-run.json"
    prev = {}
    try:
        prev = json.loads(state.read_text(encoding="utf-8-sig")).get("counts", {}) or {}
    except (OSError, ValueError, AttributeError):
        prev = {}
    worse = {k: (prev.get(k), v) for k, v in counts.items() if prev and v > prev.get(k, 0)}
    stamp = _stamp()
    try:
        with (state_dir(cfg) / "sweep.log").open("a", encoding="utf-8") as f:
            f.write("{}  {}\n".format(stamp, json.dumps(counts)))
    except OSError:
        pass
    state.write_text(json.dumps({"counts": counts, "at": stamp}, indent=2), encoding="utf-8")
    if worse:
        parts = ["{} {} -> {}".format(k, a, b) for k, (a, b) in sorted(worse.items())]
        _sweep_holler(cfg, "the notes drifted since the last sweep: " + "; ".join(parts) +
                      ". Run `checkpoint.py sweep` to see what appeared.")
        print("WORSE:", ", ".join(parts))
        return 20
    _sweep_clear(cfg)
    print("no new drift. counts:", json.dumps(counts))
    return 0


def cmd_status(cfg):
    since = last_mark(cfg)
    print("last checkpoint : {}".format(
        datetime.fromtimestamp(since).strftime("%Y-%m-%d %H:%M") if since else "never"))
    # status is the verb you run BECAUSE something is off, so it reports a broken
    # notes_root as a line instead of dying mid-output on the shared guard.
    root = Path(os.path.expanduser(val(cfg, "notes_root", required=True)))
    if not root.is_dir():
        print("notes           : {}  <- NOT A FOLDER on this machine; fix `notes_root` in {}"
              .format(root, settings_path()))
        return 1
    print("notes since     : {}".format(len(touched(cfg, since))))
    print("notes           : {}".format(root))
    print("rule checks     : built in ({}){}".format(
        HERE / "notes_rules.py",
        "" if (HERE / "notes_rules.py").exists() else "  <- MISSING; this folder is incomplete"))
    ctr = cfg.get("frontmatter_values")
    print("frontmatter     : {}".format(
        "contract with {} field(s)".format(len(ctr)) if isinstance(ctr, dict) and ctr
        else "off (no contract in settings)"))
    return 0



# ------------------------------------------------------------------------------ the suite

# FIXTURE-DRIVEN, so it proves the SKILL rather than this machine: every case builds its own
# board in a throwaway folder. That is what lets `anywhere_test` vouch for it on a machine
# that has none of these notes.
_NEEDS_CASES = [
    ("waiting on the contributor's rebase, needs: their patch on real hardware", True,
     "a named missing thing"),
    ("needs: a ruling on whether the third engine ships", True, "a ruling nobody has made"),
    ("**needs:** a Windows box with no Python on it", True, "emphasis does not hide it"),
    ("NEEDS: the 5pm export", True, "the word is matched case-insensitively"),
    ("read the janitor front to back before marking it", False, "no needs at all"),
    ("needs:", False, "an empty field is the failure state"),
    ("needs: TBD", False, "a placeholder names nothing"),
    ("needs: none", False, "so does an explicit nothing"),
    ("needs: ??", False, "and so does punctuation"),
]


# Every suite prints exactly one line per case. Counting those lines is the only total
# that cannot drift from what actually ran.
_RAN = [0]
_real_print = print


def print(*a, **k):  # noqa: A001 -- deliberate, module-local
    if a and isinstance(a[0], str) and a[0].lstrip().startswith(("ok ", "FAIL ")):
        _RAN[0] += 1
    return _real_print(*a, **k)


def _suite_needs():
    bad = 0
    for text, want, why in _NEEDS_CASES:
        got = item_names_need(text)
        if got != want:
            bad += 1
            print("  FAIL  needs, {}: wanted {}, got {}".format(why, want, got))
        else:
            print("  ok    needs, {}".format(why))
    return bad


def _suite_blocks():
    """An item is its bullet AND its indented detail -- the shape a real board is written in.

    The hole this locks shut: `needs:` and `your call` both sat one line below the bullet,
    where a human reads them and the program saw nothing. The needs half punished readable
    writing; the DECISION half silently waved a human decision onto the wrong board, which
    is the failure that cost 53 days."""
    import shutil
    import tempfile
    bad = 0
    root = Path(tempfile.mkdtemp())
    try:
        board = root / "Board.md"
        board.write_text(
            "# Board\n\n"
            "- [ ] **a rich item** with detail below it\n"
            "  the sub-bullet a human actually reads.\n"
            "  needs: the other machine\n"
            "\n"
            "  still the same item after a blank line.\n"
            "- [ ] **a misfiled item**\n"
            "  needs: your call on which one ships\n"
            "- [ ] a thin item that names nothing\n"
            "\n"
            "Plain prose at the left margin, belonging to no item.\n",
            encoding="utf-8")
        cfg = {"notes_root": str(root), "board": "Board.md",
               "data_dir": str(root / "state")}
        blocks = item_blocks(cfg)
        items = open_items(cfg)

        cases = [
            (len(blocks) == 3, "every open item gets a block"),
            (all(ln in blocks for ln, _ in items),
             "blocks are keyed by the same line numbers open_items reports"),
            (item_names_need(blocks[3]),
             "a needs: on a continuation line is SEEN (the bug this fixes)"),
            (not item_names_need(items[0][1]),
             "and the bullet alone still does not carry it -- proving the fixture is honest"),
            (item_needs_a_decision(blocks[8]),
             "a decision on a continuation line is CAUGHT (the dangerous half)"),
            (not item_needs_a_decision(blocks[3]),
             "a real blocker on a continuation line is not mistaken for a decision"),
            (not item_needs_a_decision(
                "- [ ] a thing\n  needs: the other machine\n  and your call is already made",
             ),
             "needs: stops at its own line end -- later prose cannot leak into the field"),
            (item_names_need(
                "- [ ] a thing\n  needs: the other machine\n  more detail after it"),
             "and the field still reads on the line it was written on"),
            (not item_names_need(blocks[10]),
             "a thin item still names nothing and is still refused"),
            ("still the same item" in blocks[3],
             "a blank line does not end an item -- a long item is allowed to breathe"),
            ("Plain prose" not in blocks[10],
             "unindented prose after an item is NOT swallowed into it"),
            ("misfiled" not in blocks[3],
             "one item never absorbs the next"),
        ]
        for ok, why in cases:
            if ok:
                print("  ok    blocks, {}".format(why))
            else:
                bad += 1
                print("  FAIL  blocks, {}".format(why))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return bad


def _suite_added():
    """The added-item diff, against a real board file in a throwaway folder."""
    import shutil
    import tempfile
    bad = 0
    root = Path(tempfile.mkdtemp())
    try:
        board = root / "Board.md"
        board.write_text("# Board\n\n- [ ] **the first thing**\n- [ ] the second thing\n",
                         encoding="utf-8")
        cfg = {"notes_root": str(root), "board": "Board.md",
               "data_dir": str(root / "state")}

        baseline = {_norm_item(t) for _, t in open_items(cfg)}
        checks = []

        # Nothing added yet.
        checks.append((added_items(cfg, baseline), 0, "an unchanged board adds nothing"))

        # A third item appears.
        board.write_text(board.read_text(encoding="utf-8") + "- [ ] a third thing\n",
                         encoding="utf-8")
        checks.append((added_items(cfg, baseline), 1, "a new item is seen as added"))

        # EMPHASIS CHANGING MUST NOT LOOK LIKE A NEW ITEM: identity is the text with
        # emphasis and whitespace normalised away, or every reformat reads as an addition
        # and the check cries wolf on tidying.
        board.write_text("# Board\n\n- [ ] the first thing\n- [ ] **the second thing**\n"
                         "- [ ] a third thing\n", encoding="utf-8")
        checks.append((added_items(cfg, baseline), 1, "re-emphasising an item is not an addition"))

        for got, want, why in checks:
            if got is None or len(got) != want:
                bad += 1
                print("  FAIL  added, {}: wanted {}, got {}".format(
                    why, want, "None" if got is None else len(got)))
            else:
                print("  ok    added, {}".format(why))

        # NO BASELINE MUST ANSWER "I DO NOT KNOW", never "nothing was added" -- a silent
        # zero there would wave through the first window after an upgrade.
        if added_items(cfg, None) is not None:
            bad += 1
            print("  FAIL  added, no baseline must return None rather than an empty list")
        else:
            print("  ok    added, no baseline answers 'unknown' rather than 'none'")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return bad


def _suite_decisions():
    """The escalation ladder and the parse, on synthetic rows."""
    import shutil
    import tempfile
    bad = 0
    checks = [
        ([(0, False, "just asked")], 0, "a decision raised today stays quiet"),
        ([(2, False, "two days")], 0, "two days is still quiet"),
        ([(3, False, "three days")], 1, "three days speaks up"),
        ([(9, False, "nine days")], 1, "a week and a bit speaks up"),
        ([(0, True, "blocking, brand new")], 1, "BLOCKING escalates immediately, at zero days"),
    ]
    for rows, want, why in checks:
        got = len(escalated(rows))
        if got != want:
            bad += 1
            print("  FAIL  decisions, {}: wanted {} escalated, got {}".format(why, want, got))
        else:
            print("  ok    decisions, {}".format(why))

    # ORDER IS THE WHOLE POINT OF AN ALARM: blocking first, then oldest, so the loudest
    # thing is the first thing read.
    order = escalated([(4, False, "mild"), (30, False, "ancient"), (1, True, "stopped")])
    if [t[1] for t in order] != ["stopped", "ancient", "mild"]:
        bad += 1
        print("  FAIL  decisions, order must be blocking then oldest, got {}"
              .format([t[1] for t in order]))
    else:
        print("  ok    decisions, blocking first then oldest")

    if "STILL WAITING" not in escalated([(20, False, "x")])[0][0]:
        bad += 1
        print("  FAIL  decisions, a fortnight-old item must get the loudest wording")
    else:
        print("  ok    decisions, a fortnight-old item gets the loudest wording")

    # The parse, against a real flags note in a throwaway folder.
    root = Path(tempfile.mkdtemp())
    try:
        (root / "Flags.md").write_text(
            "# Flags\n\n## NEEDS YOU NOW\n\n## DECISIONS WAITING\n\n"
            "- [ ] **(raised 2026-08-01)** an old one\n"
            "- [ ] no date at all\n"
            "- [x] a decided one, already ticked\n"
            "\n## SOMETHING ELSE\n\n- [ ] not a decision\n", encoding="utf-8")
        cfg = {"notes_root": str(root), "flags_path": "Flags.md"}
        got = decisions_waiting(cfg, today=datetime(2026, 8, 30).date())
        # A ticked box is decided, and a bullet under a DIFFERENT heading is not a decision.
        if len(got) != 2:
            bad += 1
            print("  FAIL  decisions, the parse must take only unticked lines under its own"
                  " heading, got {}".format(got))
        else:
            print("  ok    decisions, the parse ignores ticked items and other sections")
        if got and got[0][0] != 29:
            bad += 1
            print("  FAIL  decisions, the age must come from the raised date, got {}".format(got[0][0]))
        else:
            print("  ok    decisions, the age comes from the raised date")
        # An UNDATED decision must survive as new, never be dropped: losing somebody's ask
        # is the worst failure a surface like this can have.
        if len(got) > 1 and got[1][0] != 0:
            bad += 1
            print("  FAIL  decisions, an undated item must read as raised today")
        else:
            print("  ok    decisions, an undated item survives as raised today")
        # THE BASELINE READER: absent means "unknown", never zero. A silent zero would make
        # the first window after an upgrade look like the decisions had all been cleared.
        st = root / "state"; st.mkdir(exist_ok=True)
        cfg2 = {"notes_root": str(root), "flags_path": "Flags.md", "data_dir": str(st)}
        if decisions_baseline(cfg2) is not None:
            bad += 1
            print("  FAIL  decisions, a missing baseline must read as unknown, not zero")
        else:
            print("  ok    decisions, a missing baseline reads as unknown rather than zero")
        (st / "board-open-count.json").write_text('{"open": 3, "decisions": 7}', encoding="utf-8")
        if decisions_baseline(cfg2) != 7:
            bad += 1
            print("  FAIL  decisions, the baseline must come back as recorded")
        else:
            print("  ok    decisions, the baseline comes back as recorded")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return bad


def _suite_open_lists():
    """What counts as a section that still ASKS for something."""
    bad = 0
    cases = [
        ("## Open work\n\n- [ ] a real thing\n", True, "unticked boxes ask"),
        ("## Open items\n\n- [x] a done thing\n", True,
         "a TICKED box still asks -- to be cleaned up, which the board refuses"),
        ("## Owed\n\n- a plain bullet\n", True, "plain bullets ask"),
        ("## Owed and now paid\n\nEverything here shipped. Nothing is open.\n", False,
         "a RECORD whose heading merely contains a trigger word does not ask"),
        ("## Open questions\n\nResolved: the answer is X, and here is why.\n", False,
         "a list RESOLVED into prose does not ask, however it is titled"),
        ("## Notes\n\n- [ ] something\n", False, "a heading that is not open-work shaped"),
    ]
    for text, want, why in cases:
        got = bool(open_sections(text))
        if got != want:
            bad += 1
            print("  FAIL  open list, {}: wanted {}, got {}".format(why, want, got))
        else:
            print("  ok    open list, {}".format(why))

    # THE WEDGE THIS FIXES: a window that resolves a list into prose must not be refused for
    # having made it LONGER. Before, only shrinking or a board gain could clear it, so an
    # honest resolution that added words had no way to pass at all.
    before = "## Open work\n\n- [ ] do the thing\n"
    after = ("## Open work\n\nDone. The thing was finished and the reasoning is kept here so "
             "nobody re-derives it, which takes rather more words than the original line did.\n")
    if open_sections_size(after) != 0 or open_sections_hash(after) is not None:
        bad += 1
        print("  FAIL  open list, a resolved section must register as no list at all")
    else:
        print("  ok    open list, resolving into prose clears it even though it grew")
    if open_sections_size(before) <= 0:
        bad += 1
        print("  FAIL  open list, an unresolved section must still register")
    else:
        print("  ok    open list, an unresolved section still registers")
    return bad


_WRONG_BOARD_CASES = [
    ("waiting. needs: your call on which drafts publish", True, "a call is a decision"),
    ("waiting. needs: your pick of the next lane", True, "a pick is a decision"),
    ("needs: your ruling on whether it ships", True, "a ruling is a decision"),
    ("needs: you to decide whether the stack stays single-vendor", True, "you-to-decide"),
    ("needs: your sign-off on the wording", True, "sign-off is a decision"),
    # ACCESS is not a decision. Plenty of real agent work waits on the owner's machine or
    # credentials and belongs exactly where it is; a check that cannot tell these apart
    # would push half the board onto the human and make their surface useless.
    ("needs: your Windows PC, which is the only box without a system Python", False,
     "hardware is access, not a decision"),
    ("needs: the API key seeded into the safe", False, "a credential is access"),
    ("needs: the contributor to rebase with LF", False, "waiting on a third party"),
    ("needs: the next campaign window to open", False, "waiting on an event"),
    ("read the parser front to back", False, "no needs at all is a different finding"),
]


def _suite_wrong_board():
    bad = 0
    for text, want, why in _WRONG_BOARD_CASES:
        got = item_needs_a_decision(text)
        if got != want:
            bad += 1
            print("  FAIL  wrong board, {}: wanted {}, got {}".format(why, want, got))
        else:
            print("  ok    wrong board, {}".format(why))
    # The configured extra words are honoured, so an install can name its owner.
    if not item_needs_a_decision("needs: the owner to weigh in", ["the owner to weigh in"]):
        bad += 1
        print("  FAIL  wrong board, a configured decision word must be honoured")
    else:
        print("  ok    wrong board, a configured decision word is honoured")
    return bad


def _suite_daily_name():
    """Prove extension-free patterns and explicitly supplied file extensions."""
    import tempfile, shutil
    from datetime import datetime as _dt
    bad = 0
    box = tempfile.mkdtemp(prefix="ckpt-name-")
    try:
        stamp = _dt.now().strftime("%Y-%m-%d")
        for pattern, want, why in (("%Y-%m-%d", stamp + ".md", "bare pattern gets .md"),
                                   ("%Y-%m-%d.md", stamp + ".md", "a pattern ALREADY carrying .md is not doubled"),
                                   ("%Y-%m-%d.txt", stamp + ".txt", "a non-markdown notes folder is not locked out")):
            # NO EXPLICIT COUNTER BUMP. The module's print wrapper counts every line that
            # starts with `ok ` or `FAIL `, which is the only total that cannot drift from
            # what actually ran -- incrementing here as well double-counts the case and makes
            # the suite over-report, which is the same lie as under-reporting.
            cfg = {"notes_root": box, "daily_dir": "", "daily_subdir": "", "daily_filename": pattern}
            got = daily_note_path(cfg).name
            if got != want:
                bad += 1
                print("  FAIL  daily name, {}: wanted {}, got {}".format(why, want, got))
            else:
                print("  ok    daily name, {}".format(why))
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return bad


def _suite_daily_layout():
    """A daily note that exists where the settings do not point is NAMED, with the setting
    that would find it, and is never answered with advice to create one. The real verbs are
    run as a downloader runs them: the check still refuses, the settings file is left byte
    for byte as it was, and a note that is nowhere keeps the wording it has without this."""
    import shutil
    import subprocess as _sp
    import tempfile
    from unittest.mock import patch
    bad = 0
    box = Path(tempfile.mkdtemp(prefix="ckpt-layout-"))
    try:
        notes, live = box / "notes", box / "live"
        daily = notes / "daily"
        daily.mkdir(parents=True)
        live.mkdir()
        (notes / "One.md").write_text("---\nstatus: active\n---\n# One\n", encoding="utf-8")
        now = datetime.now()
        name = now.strftime("%Y-%m-%d") + ".md"
        monthly = daily / now.strftime("%m - %B %Y") / name
        base = {"notes_root": str(notes), "skills_root": str(box / "skills"),
                "data_dir": str(box / "state"), "daily_dir": "daily", "daily_subdir": "",
                "board": "", "flags_path": "", "seal_skill": "", "seal_cmd": "",
                "standard_skill": "", "content_gate": "", "relocate_skill": "", "outside_roots": []}
        saved = live / "jaredrhod_checkpoint_settings.json"
        env = dict(os.environ, SKILL_LIVE_DIR=str(live), PYTHONDONTWRITEBYTECODE="1")
        untouched = [True]

        def run(verb, **change):
            saved.write_text(json.dumps(dict(base, **change)), encoding="utf-8")
            before = saved.read_bytes()
            # The program writes UTF-8 whatever the machine's own encoding is, and these cases
            # look for paths in what it wrote, so it is read back as UTF-8.
            r = _sp.run([sys.executable, str(HERE / "checkpoint.py"), verb], env=env,
                        capture_output=True, encoding="utf-8", errors="replace", timeout=120)
            untouched[0] = untouched[0] and saved.read_bytes() == before
            return r.returncode, (r.stdout or "") + (r.stderr or "")

        def put(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# today\n\n## Index\n- one\n\n## Session 1 - 9:00 AM: work\n\nDone.\n",
                            encoding="utf-8")
            return path

        flat = daily / name
        folder = daily / "0 Folder" / name
        folder.mkdir(parents=True)
        as_folder = daily_note_elsewhere(base, flat)
        folder.rmdir()
        _rc, owed_none = run("owed")
        rc_none, verify_none = run("verify")
        put(daily / ".attic" / name)
        _rc, owed_hidden = run("owed")
        put(monthly)
        _rc, owed_month = run("owed")
        rc_month, verify_month = run("verify")
        made = flat.exists()
        rc_set, verify_set = run("verify", daily_subdir="%m - %B %Y")
        elsewhere = daily_note_elsewhere(base, flat)
        # THE REFUSAL IS INJECTED, so it is proven on a system where no folder can be made
        # unreadable: one stand-in refuses to look at anything inside a folder, the other
        # walks as far as the monthly note and is then refused.
        sealed = put(daily / "1 Sealed" / name)
        can_look = Path.is_file

        def refusing(self):
            if "1 Sealed" in self.parts:
                raise PermissionError("this folder cannot be entered")
            return can_look(self)

        def cut_short(self, pattern):
            yield monthly
            raise PermissionError("this folder cannot be walked")

        def looked(method, stand_in):
            try:
                with patch.object(Path, method, stand_in):
                    return daily_note_elsewhere(base, flat)
            except OSError as e:
                return e
        past_refused, past_walk = looked("is_file", refusing), looked("rglob", cut_short)
        only_refused = looked("is_file", lambda self: refusing(self) if self != monthly else False)
        sealed.unlink()
        deep = put(daily / now.strftime("%Y") / now.strftime("%m") / name)
        monthly.unlink()
        two_level = daily_note_elsewhere(base, flat)
        odd = put(daily / "0 Journal" / name)
        both = daily_note_elsewhere(base, flat)
        deep.unlink()
        rc_odd, verify_odd = run("verify")
        kept_aside = daily_note_elsewhere(dict(base, skip_dirs=["0 Journal"]), flat)
        odd.unlink()
        put(flat)
        _rc, verify_flat = run("verify", daily_subdir="%Y/%m")
        own_folder = dict(base, daily_filename="%Y/%Y-%m-%d")
        named = daily_note_misplaced(own_folder, daily_note_path(own_folder))
        # A window in which no note changed and work happened outside the notes: the notes are
        # dated before the mark, and one watched file after it.
        flat.unlink()
        put(monthly)
        outside = put(box / "watched.txt")
        mark = time.time() - 1800
        for p in notes.rglob("*.md"):
            os.utime(str(p), (mark - 1800, mark - 1800))
        (box / "state-quiet").mkdir()
        (box / "state-quiet" / "last-checkpoint.json").write_text(json.dumps({"at": mark}), encoding="utf-8")
        _rc, owed_quiet = run("owed", data_dir=str(box / "state-quiet"),
                              outside_roots=[{"path": str(outside), "kind": "file", "label": "file"}])
        wanted = json.dumps("%m - %B %Y") + " does"
        cases = [
            (" 1. TODAY'S DAILY NOTE: DOES NOT EXIST at {} -- create it from the template".format(flat) in owed_none,
             "a note that is nowhere keeps `owed`'s wording, word for word"),
            (rc_none == 1 and "FAIL  today's daily note does not exist: {}".format(flat) in verify_none
             and "where the settings point" not in verify_none,
             "a note that is nowhere keeps `verify`'s wording, word for word"),
            ("DOES NOT EXIST at {} -- create it from the template".format(flat) in owed_hidden,
             "a copy inside a hidden folder is not the note"),
            (str(monthly) in owed_month and wanted in owed_month and "`daily_subdir`" in owed_month,
             "`owed` names where the note really is and the `daily_subdir` that finds it"),
            ("from the template" not in owed_month and "DOES NOT EXIST" not in owed_month
             and "do NOT make a second note" in owed_month,
             "`owed` does not say to create a note that already exists"),
            (rc_month == 1 and "FAIL  today's daily note is not where the settings point: {}".format(flat) in verify_month
             and "VERIFIED" not in verify_month,
             "`verify` still refuses: a note in the wrong place is a finding, never a pass"),
            (str(monthly) in verify_month and wanted in verify_month and "`daily_subdir`" in verify_month,
             "`verify` names where the note really is and the `daily_subdir` that finds it"),
            ("from the template" not in verify_month and "does not exist" not in verify_month,
             "`verify` does not call a note that exists missing"),
            (not made and untouched[0],
             "no verb creates a note or writes the settings file"),
            (rc_set == 0 and "ok    today's daily note was written in this window" in verify_set
             and "VERIFIED" in verify_set,
             "the value it names, once set by a person, is the one that finds the note, and the window verifies"),
            (elsewhere == (monthly, "%m - %B %Y"), "the monthly layout is recognised"),
            (two_level == (deep, "%Y/%m"), "a two-level layout is matched part by part"),
            (both == (deep, "%Y/%m"),
             "a copy some layout explains is reported ahead of one nothing explains"),
            (rc_odd == 1 and str(odd) in verify_odd and "no layout this program" in verify_odd
             and "`daily_dir` and `daily_subdir`" in verify_odd and '" does.' not in verify_odd
             and "an empty value does" not in verify_odd and "from the template" not in verify_odd,
             "a folder no known layout gives is still named, with no value invented for it"),
            (kept_aside is None, "a copy inside a skipped folder is not the note"),
            (as_folder is None, "a folder carrying today's file name is not the note"),
            (past_refused == (monthly, "%m - %B %Y") and only_refused is None,
             "a file the system will not let it look at is not the note, and the rest are still read"),
            (past_walk == (monthly, "%m - %B %Y"),
             "a walk the system cuts short ends with what it has, never in an error"),
            (bool(named) and named[0] == flat and "no layout this program" in " ".join(named[1])
             and "an empty value does" not in " ".join(named[1]),
             "a file name that carries a folder is never told an empty `daily_subdir` would match"),
            (str(flat) in verify_flat and "an empty value does" in verify_flat,
             "a note sitting flat under a pattern that expects a subfolder is told so"),
            ("NO NOTES CHANGED" in owed_quiet and str(monthly) in owed_quiet and wanted in owed_quiet
             and "from the template" not in owed_quiet,
             "a window with no changed note gets the same answer from `owed`"),
        ]
        for ok, why in cases:
            if ok:
                print("  ok    daily layout, " + why)
            else:
                bad += 1
                print("  FAIL  daily layout, " + why)
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return bad


def _suite_atomic_writers():
    import tempfile
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch
    with tempfile.TemporaryDirectory(prefix="checkpoint-writers-") as box:
        target = Path(box) / "note.md"
        target.write_bytes(b"\xef\xbb\xbfOriginal human note\r\n")
        target.chmod(0o640)
        mode = target.stat().st_mode & 0o7777
        barrier = threading.Barrier(2)
        replace = os.replace
        def finish(source, destination):
            barrier.wait(timeout=10)
            return replace(source, destination)
        values = ["First complete note\r\n" * 20, "Second complete note\r\n" * 40]
        errors = []
        with patch.object(os, "replace", side_effect=finish), ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [(value, pool.submit(_write_atomic, target, value)) for value in values]
            for value, job in jobs:
                try:
                    job.result(timeout=15)
                except (SystemExit, OSError, threading.BrokenBarrierError) as error:
                    errors.append((value, str(error)))
        retained = [p.read_bytes() for p in Path(box).glob("*.tmp-checkpoint*")]
        # Windows can refuse simultaneous replacements. A refused writer must keep
        # its complete recoverable copy, while the destination stays one whole note.
        ok = (target.read_bytes() in [value.encode("utf-8-sig") for value in values]
              and target.stat().st_mode & 0o7777 == mode
              and sorted(retained) == sorted(value.encode("utf-8-sig") for value, _error in errors))
        print(("  ok    " if ok else "  FAIL  ") + "overlapping writers preserve whole notes and any refused save")
        if errors:
            print("          " + "; ".join(error for _value, error in errors))
        return 0 if ok else 1


def _suite_rules():
    """The rules run from THIS folder with no other skill anywhere on the machine -- the hole
    the merge closed -- and a missing contract switches one audit OFF rather than failing
    every note for a rule it never adopted."""
    import shutil
    import tempfile
    bad = 0
    box = Path(tempfile.mkdtemp(prefix="ckpt-rules-"))
    try:
        notes = box / "notes"
        (notes / "Area").mkdir(parents=True)
        (notes / "Area" / "Area.md").write_text(
            "---\nstatus: active\nproject: demo\ntype: index\n---\n# Area\n\n- [[Listed]] -- x\n- [[Empty]] -- y\n- [[Embeds]] -- z\n- pic.png\n",
            encoding="utf-8")
        (notes / "Area" / "Listed.md").write_text(
            "---\nstatus: active\nproject: demo\ntype: reference\n---\n# Listed\n\nSee [[Nowhere]].\n",
            encoding="utf-8")
        (notes / "Area" / "Unlisted.md").write_text(
            "---\nstatus: bogus\nproject: demo\ntype: reference\n---\n# Unlisted\n", encoding="utf-8")
        (notes / "Plain.md").write_text("# Plain\n\nno frontmatter here\n", encoding="utf-8")
        (notes / "Area" / "pic.png").write_bytes(b"\x89PNG fixture")
        (notes / "Area" / "Embeds.md").write_text(
            "---\nstatus: active\nproject: demo\ntype: reference\n---\n# Embeds\n\n![[pic.png]] and [[Listed.md]] and [[LISTED]]\n",
            encoding="utf-8")
        (notes / "Area" / "Empty.md").write_text(
            "---\nstatus:\nproject: demo\ntype: reference\n---\n# Empty\n", encoding="utf-8")
        base = {"notes_root": str(notes), "daily_dir": "", "data_dir": str(box / "state"),
                "skills_root": str(box / "no-skills")}
        rules = _rules()
        contract = dict(base, frontmatter_values={"status": ["active", "archived"], "project": [],
                                                  "type": ["index", "reference"]})
        res = {k: rows for k, _l, rows in rules.run(contract, notes)}
        off = {k: rows for k, _l, rows in rules.run(base, notes)}
        _t, text = rules.render(rules.run(base, notes))
        window = run_rules(base, ["Area/Listed.md"])
        cases = [
            (any(Path(str(r[0])).as_posix() == "Area/Area.md" and r[1] == "Unlisted" for r in res["index"]),
             "rules: the index audit names the note its folder index omits"),
            (any(r[2] == "Nowhere" for r in res["links"]), "rules: the links audit names the dangling target"),
            (not any(Path(str(r[0])).as_posix() == "Area/Embeds.md" for r in res["links"]),
             "rules: an embedded attachment, a link with its extension and a differently cased link all resolve"),
            (any("bogus" in str(r) for r in res["frontmatter"]),
             "rules: the frontmatter audit rejects a value outside the contract"),
            (any(Path(str(r[0])).as_posix() == "Plain.md" for r in res["frontmatter"]),
             "rules: under a contract a note with no block is a finding"),
            (any(Path(str(r[0])).as_posix() == "Area/Empty.md" and r[1] == "missing 'status'" for r in res["frontmatter"])
             and not any("project: demo" in str(r) for r in res["frontmatter"]),
             "rules: an EMPTY property reads as missing, never as the next line's text"),
            (off["frontmatter"] is None, "rules: with no contract the frontmatter audit is OFF, not zero"),
            ("=== frontmatter: off" in text and "=== index: 1" in text,
             "rules: the report says off for that audit and counts the rest"),
            ("frontmatter" not in rules.counts(base, notes) and rules.counts(base, notes).get("index") == 1,
             "rules: counts leave an off audit out"),
            ("=== links: 1" in window and "=== index: 0" in window,
             "rules: the window scoping keeps only the touched note's findings"),
            (rules.frontmatter("---\nstatus:\ntype: meeting\n---\nbody\n") == {"status": "", "type": "meeting"},
             "rules: the frontmatter reader keeps fields on their own lines"),
            ("=== index: 1" in run_rules(base, ["Area/Unlisted.md"]),
             "rules: a NEW note its index omits is caught when the new note is the one touched"),
            # THE SENTENCE MUST MATCH THE BEHAVIOUR: it used to promise "reports only" over a
            # finding that sets ok=False, sending the reader to look for the blocker elsewhere.
            ("BLOCKS the close" in text and "index" in text.rsplit("findings.", 1)[-1],
             "rules: the report NAMES the audit that blocks rather than claiming it only reports"),
            ("This reports only" in rules.render([("lists", "informational", ["a note"])])[1],
             "rules: a findings set that really is informational still says so"),
        ]
        # a dated folder OUTSIDE the notes root, and the two weights of a second board
        daily = box / "daily"
        daily.mkdir()
        (daily / "2026-01-01.md").write_text("# Day\n\nno index block\n", encoding="utf-8")
        (notes / "Area" / "Links.md").write_text(
            "---\nstatus: active\nproject: demo\ntype: reference\n---\n# Links\n\nSee [[2026-01-01]].\n\n## Open\n\n- still to do\n", encoding="utf-8")
        (notes / "Area" / "Ticked.md").write_text(
            "---\nstatus: active\nproject: demo\ntype: reference\n---\n# Ticked\n\n## Open\n\n- [x] done but left here\n", encoding="utf-8")
        outside = dict(base, daily_dir=str(daily))
        try:
            res2 = {k: rows for k, _l, rows in rules.run(outside, notes)}
            crashed = False
        except Exception:
            res2, crashed = {}, True
        _t2, text2 = rules.render(rules.run(outside, notes))
        bad_key = None
        try:
            rules.run(base, notes, only="link")
        except ValueError as e:
            bad_key = str(e)
        cases += [
            (not crashed and any(str(r[0]).endswith("2026-01-01.md") for r in res2.get("daily", [])),
             "rules: a dated folder outside the notes root is audited, not a crash"),
            (not crashed and not any(Path(str(r[0])).as_posix() == "Area/Links.md" for r in res2.get("links", [])),
             "rules: a link to a dated note outside the root resolves"),
            (any(Path(str(r[0])).as_posix() == "Area/Links.md" for r in res2.get("lists", []))
             and not any(Path(str(r[0])).as_posix() == "Area/Links.md" for r in res2.get("boards", [])),
             "rules: a plain open-work list is counted under lists, not boards"),
            (any(Path(str(r[0])).as_posix() == "Area/Ticked.md" for r in res2.get("boards", [])),
             "rules: a ticked box under an open-work heading is the boards defect"),
            (not rules.failed("\n=== lists: 3 (x)\n=== boards: 0 (y)\n") and rules.failed("\n=== lists: 0 (x)\n=== boards: 1 (y)\n"),
             "rules: lists never fail a verify; boards does"),
            (bad_key is not None and "links" in bad_key, "rules: an unknown audit name is refused by name, never a clean empty report"),
        ]
        # a nested skip entry, written with either separator, keeps frozen history out of every audit
        (notes / "Archive" / "2023").mkdir(parents=True)
        (notes / "Archive" / "2023" / "Old.md").write_text("# Old\n\nSee [[LongGone]].\n\n## Open\n\n- [x] ancient\n", encoding="utf-8")
        nested = dict(base, skip_dirs=["Archive/2023"])
        nested_win = dict(base, skip_dirs=["Archive\\2023"])
        res_n = {k: rows for k, _l, rows in rules.run(nested, notes)}
        res_w = {k: rows for k, _l, rows in rules.run(nested_win, notes)}
        res_open = {k: rows for k, _l, rows in rules.run(base, notes)}
        cases += [
            (not any("Old.md" in str(r[0]) for r in res_n["links"] + res_n["boards"]) and any("Old.md" in str(r[0]) for r in res_open["links"]),
             "rules: a nested skip entry excludes that folder the way the checkpoint's own walker does"),
            (not any("Old.md" in str(r[0]) for r in res_w["links"] + res_w["boards"]),
             "rules: a skip entry written with a backslash is the same entry"),
        ]
        for ok, why in cases:
            if ok:
                print("  ok    " + why)
            else:
                bad += 1
                print("  FAIL  " + why)
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return bad


def _suite_helpers():
    """An UNNAMED helper is silence, a NAMED one that is missing is a finding, and the bundled
    mover is the default. Then the real verbs, run as a downloader runs them, with nothing
    named: not one line about a seal or a janitor."""
    import shutil
    import subprocess as _sp
    import tempfile
    bad = 0
    box = Path(tempfile.mkdtemp(prefix="ckpt-helpers-"))
    try:
        notes = box / "notes"
        notes.mkdir()
        base = {"notes_root": str(notes), "skills_root": str(box / "skills"),
                "data_dir": str(box / "state")}
        mover = box / "skills" / "jaredrhod_relocate" / "jaredrhod_relocate.py"
        cases = [
            (drifted_seals(dict(base, seal_skill="", seal_cmd="")) is None,
             "helpers: no seal named means the seal check is OFF, not skipped"),
            (drifted_seals(dict(base, seal_skill="some_seal")) is ABSENT,
             "helpers: a seal named but missing on disk reads ABSENT"),
            (drifted_seals(dict(base, seal_cmd=str(box / "nowhere" / "seal.py"))) is ABSENT,
             "helpers: an explicit seal command that is missing reads ABSENT"),
            (helper_program(base, "standard_skill", "create_skill.py") is None,
             "helpers: an unnamed skill standard is None"),
            (helper_program(dict(base, standard_skill="REPLACE_ME: x"), "standard_skill") is None,
             "helpers: an unfilled placeholder is None"),
            (helper_program(base, "relocate_skill", "jaredrhod_relocate.py",
                            bundled="jaredrhod_relocate") == mover,
             "helpers: the bundled mover is the default for an empty setting"),
            (helper_program(base, "content_gate") is None, "helpers: an unnamed content gate is None"),
        ]
        live = box / "live"
        live.mkdir()
        (notes / "One.md").write_text("---\nstatus: active\n---\n# One\n", encoding="utf-8")
        (live / "jaredrhod_checkpoint_settings.json").write_text(json.dumps(dict(
            base, daily_dir="", board="", flags_path="", seal_skill="", seal_cmd="",
            standard_skill="", content_gate="", relocate_skill="", outside_roots=[])), encoding="utf-8")
        env = dict(os.environ, SKILL_LIVE_DIR=str(live), PYTHONDONTWRITEBYTECODE="1")
        outs = ""
        crashed, codes = False, {}
        for verb in ("owed", "verify", "counts", "status"):
            r = _sp.run([sys.executable, str(HERE / "checkpoint.py"), verb], env=env,
                        capture_output=True, text=True, timeout=120)
            outs += (r.stdout or "") + (r.stderr or "")
            codes[verb] = r.returncode
            crashed = crashed or "Traceback" in (r.stderr or "")
        low = outs.lower()
        cases += [
            (not crashed and codes["owed"] == 0 and codes["counts"] == 0 and codes["status"] == 0,
             "helpers: owed, counts and status run to the end with nothing named (verify may refuse, never crash)"),
            ("seal" not in low, "helpers: with no seal named, no verb mentions a seal"),
            ("janitor" not in low and "install it" not in low,
             "helpers: no verb tells a downloader to install a janitor"),
            ("path sweep" in low and "skipped" in low,
             "helpers: the BUNDLED mover being absent is still reported, because it should be there"),
        ]
        for ok, why in cases:
            if ok:
                print("  ok    " + why)
            else:
                bad += 1
                print("  FAIL  " + why)
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return bad


def _suite_sweep():
    """The scheduled sweep speaks only when a count rises, writes one line on the board, and
    takes it back when the rise stops."""
    import contextlib
    import io
    import shutil
    import tempfile
    bad = 0
    box = Path(tempfile.mkdtemp(prefix="ckpt-sweep-"))
    try:
        notes = box / "notes"
        notes.mkdir()
        (notes / "Board.md").write_text("# Board\n\n- [ ] one thing\n", encoding="utf-8")
        note = notes / "A.md"
        note.write_text("---\nstatus: active\n---\n# A\n", encoding="utf-8")
        cfg = {"notes_root": str(notes), "daily_dir": "", "data_dir": str(box / "state"),
               "board": "Board.md", "skills_root": str(box / "none")}
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet):
            rc1 = cmd_sweep(cfg, ["--scheduled"])
            note.write_text("---\nstatus: active\n---\n# A\n\nSee [[Gone]].\n", encoding="utf-8")
            rc2 = cmd_sweep(cfg, ["--scheduled"])
            after_rise = (notes / "Board.md").read_text(encoding="utf-8")
            rc2b = cmd_sweep(cfg, ["--scheduled"])
            note.write_text("---\nstatus: active\n---\n# A\n", encoding="utf-8")
            rc3 = cmd_sweep(cfg, ["--scheduled"])
            after_fix = (notes / "Board.md").read_text(encoding="utf-8")
            rc4 = cmd_sweep(cfg, [])
        crlf = notes / "Crlf.md"
        original = b"# Board\r\n\r\n- [ ] one thing\r\n"
        crlf.write_bytes(original)
        cfg_crlf = dict(cfg, board="Crlf.md", data_dir=str(box / "state-crlf"))
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_sweep(cfg_crlf, ["--scheduled"])
            note.write_text("---\nstatus: active\n---\n# A\n\nSee [[Gone]].\n", encoding="utf-8")
            cmd_sweep(cfg_crlf, ["--scheduled"])
            risen = crlf.read_bytes()
            note.write_text("---\nstatus: active\n---\n# A\n", encoding="utf-8")
            cmd_sweep(cfg_crlf, ["--scheduled"])
            cleared = crlf.read_bytes()
        discount = json.loads((box / "state-crlf" / "counts-board-mtime.json").read_text(encoding="utf-8"))
        flags = notes / "Flags.md"
        flags.write_text("# Flags\n", encoding="utf-8")
        cfg_noboard = dict(cfg, board="", flags_path="Flags.md", data_dir=str(box / "state-noboard"))
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            cmd_sweep(cfg_noboard, ["--scheduled"])
            note.write_text("---\nstatus: active\n---\n# A\n\nSee [[Gone]].\n", encoding="utf-8")
            rc_noboard = cmd_sweep(cfg_noboard, ["--scheduled"])
        cases = [
            (risen.startswith(original) and risen.endswith(b"\r\n") and b"\r\n" in risen[len(original):]
             and b"\n" not in risen.replace(b"\r\n", b""),
             "sweep: a CRLF board keeps every byte and gains its line with the board's own endings"),
            (cleared == original, "sweep: clearing the line returns the board byte for byte"),
            (discount["path"] == str(board_path(cfg_crlf)), "sweep: its write is recorded so verify does not read it as a human's edit"),
            (rc_noboard == 20 and flags.read_text(encoding="utf-8") == "# Flags\n" and "nowhere to land" in err.getvalue(),
             "sweep: with no board the human's attention note is never used as a fallback"),
            (rc1 == 0, "sweep: a first scheduled run has nothing to compare and stays quiet"),
            (rc2 == 20 and SWEEP_MARK in after_rise and "links" in after_rise,
             "sweep: a count that rose exits 20 and puts one line on the board"),
            (rc2b == 0, "sweep: the same standing count does not fire again"),
            (rc3 == 0 and SWEEP_MARK not in after_fix and "- [ ] one thing" in after_fix,
             "sweep: the line clears when the rise stops, and the human's items stay"),
            (rc4 == 0 and "=== links" in quiet.getvalue(), "sweep: the plain verb prints the report"),
        ]
        err2 = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err2):
            rc5 = cmd_sweep(cfg, ["--audit", "link"])
        cases.append((rc5 == 2 and "links" in err2.getvalue(), "sweep: a typo'd audit name exits non-zero and names the real ones"))
        for ok, why in cases:
            if ok:
                print("  ok    " + why)
            else:
                bad += 1
                print("  FAIL  " + why)
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return bad


def _suite_first_close():
    """THE FIRST RUN HAS NO WINDOW, so its rule findings are pre-existing history rather than
    this window's work, and they must not wedge the close. Tested in BOTH directions, because
    the defect this fixes is a check that fires once and then cannot be satisfied: with no
    baseline the findings are printed and reported but do not block, and with a baseline the
    very same findings block normally."""
    import shutil
    import subprocess as _sp
    import tempfile
    bad = 0
    box = Path(tempfile.mkdtemp(prefix="ckpt-first-"))
    try:
        notes, live = box / "notes", box / "live"
        daily = notes / "daily"
        daily.mkdir(parents=True)
        live.mkdir()
        now = datetime.now()
        # Today's daily note, so the daily-note check itself passes and the only findings
        # left are rule findings -- which is the exact shape of the real refusal.
        (daily / (now.strftime("%Y-%m-%d") + ".md")).write_text(
            "---\nstatus: active\ntype: log\n---\n# today\n\n## Index\n- one\n\n"
            "## Session 1 - 9:00 AM: work\n\nDone.\n", encoding="utf-8")
        # A pre-existing note that violates the contract. On a migrated vault this is a
        # years-old note nobody can fix honestly; here it just has to be a finding.
        (notes / "Old.md").write_text("# Old\n\nno frontmatter, written long ago\n",
                                      encoding="utf-8")
        base = {"notes_root": str(notes), "skills_root": str(box / "skills"),
                "data_dir": str(box / "state"), "daily_dir": "daily", "daily_subdir": "",
                "board": "", "flags_path": "", "seal_skill": "", "seal_cmd": "",
                "standard_skill": "", "content_gate": "", "relocate_skill": "",
                "outside_roots": [], "frontmatter_values": {"status": ["active"],
                                                            "type": ["log", "reference"]}}
        saved = live / "jaredrhod_checkpoint_settings.json"
        env = dict(os.environ, SKILL_LIVE_DIR=str(live), PYTHONDONTWRITEBYTECODE="1")

        def run(verb):
            saved.write_text(json.dumps(base), encoding="utf-8")
            r = _sp.run([sys.executable, str(HERE / "checkpoint.py"), verb], env=env,
                        capture_output=True, encoding="utf-8", errors="replace", timeout=120)
            return r.returncode, (r.stdout or "") + (r.stderr or "")

        rc_first, out_first = run("verify")
        # Now a real baseline, with every note inside the window it measures.
        mark = time.time() - 600
        (box / "state").mkdir(parents=True, exist_ok=True)
        (box / "state" / "last-checkpoint.json").write_text(
            json.dumps({"at": mark}), encoding="utf-8")
        rc_second, out_second = run("verify")

        cases = [
            (rc_first == 0 and "VERIFIED" in out_first,
             "first close: with no baseline the rule findings do not block the close"),
            ("=== frontmatter: 1" in out_first,
             "first close: the findings are still reported in full, never hidden"),
            ("this is the first run" in out_first,
             "first close: the run says WHY those findings did not block"),
            ("see the NOTEs above" in out_first and "NOTE  " in out_first,
             "first close: a verdict naming NOTEs actually printed one"),
            (rc_second == 1 and "NOT CLEAN" in out_second,
             "first close: with a baseline the same findings block normally"),
        ]
        for good, why in cases:
            if good:
                print("  ok    {}".format(why))
            else:
                bad += 1
                print("  FAIL  {}".format(why))
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return bad


def cmd_test(cfg) -> int:
    _RAN[0] = 0
    bad = (_suite_needs() + _suite_blocks() + _suite_added() + _suite_decisions() + _suite_open_lists()
           + _suite_wrong_board() + _suite_daily_name() + _suite_daily_layout() + _suite_atomic_writers()
           + _suite_rules() + _suite_helpers() + _suite_sweep() + _suite_first_close())
    # Derive the total from the cases that ran.
    total = _RAN[0]
    print("{}/{} passed".format(total - bad, total))
    return 1 if bad else 0


def main():
    # Windows pipes encode with the console codepage, not UTF-8, so a note title carrying
    # one curly quote would otherwise kill the run with a UnicodeEncodeError. Replacement
    # beats a traceback; the terminal case is unaffected.
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    a = sys.argv[1:]
    if a and a[0] in ("-h", "--help"):
        print(__doc__)
        print("usage: checkpoint.py owed | verify | close | counts | status | sweep [--scheduled] | test")
        return 0
    cfg = settings()
    v = a[0] if a else "owed"
    if v == "owed":
        return cmd_owed(cfg)
    if v == "verify":
        return cmd_verify(cfg)
    if v == "counts":
        return cmd_counts(cfg)
    if v == "close":
        return cmd_close(cfg)
    if v == "status":
        return cmd_status(cfg)
    if v == "sweep":
        return cmd_sweep(cfg, a[1:])
    if v == "test":
        return cmd_test(cfg)
    sys.exit("checkpoint: unknown command '{}' "
             "(owed | verify | close | counts | status | sweep | test)".format(v))


if __name__ == "__main__":
    sys.exit(main())
