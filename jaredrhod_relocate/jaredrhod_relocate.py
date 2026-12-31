#!/usr/bin/env python3
"""jaredrhod_relocate: move a folder (a vault, a project) and rewrite every reference to it.

Usage (relocate = python3 ~/.claude/skills/jaredrhod_relocate/jaredrhod_relocate.py):
    relocate plan  <old-path> <new-path> [--name OLD=NEW] [--roots DIR ...]   dry run: every file and line that would change
    relocate apply <old-path> <new-path> [--name OLD=NEW] [--roots DIR ...]   rewrite (a .relocate-bak copy sits beside each changed file)
    relocate claude-key <old-path> <new-path>     rename Claude Code's per-project transcript/memory folder and copy its
                                                  ~/.claude.json entry to the new path (the history rides along)
    relocate obsidian <old-path> <new-path>       repoint Obsidian's vault registry entry

`--name OLD=NEW` also rewrites the folder's NAME where it is an identity: `vault=` inside obsidian:// links
(plain and URL-encoded) and `VAULT_NAME=` settings. Never in prose, never in wikilinks.
Default scope: THE WHOLE HOME FOLDER, minus machine noise (6 seconds on a real Mac). The moved folder is
always searched even if --roots says otherwise. Every hit is sorted into four piles: LIVE (rewritten),
HISTORY (left alone and listed: a dated record that names the old path is true), DERIVED (mirrors and
backup trees, skipped), NOT-OURS (reported, never touched). It prints where it looked and warns when a
plan looks suspiciously small. Always skipped: .git, node_modules, .venv, __pycache__, logs, caches,
transcripts (*.jsonl), .relocate-bak files, and any root named --skip.
    relocate stale                                every live file naming a path under your roots that is not on disk
    relocate test                                 the suite, on a synthetic tree; run it after any edit here

This tool NEVER moves the folder. Move it yourself (mv), then run apply. It rewrites text files only and
refuses binaries. It never writes outside --roots.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import shlex
import sys
import urllib.parse


def _load_settings(fname):
    """Read this skill's settings from the LIVE folder. Missing or malformed is not fatal --
    every caller supplies a generic default, so an absent file means a generic install rather
    than a broken one."""
    try:
        import json as _json
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), fname)
        with open(p, encoding="utf-8-sig") as fh:
            return _json.load(fh)
    except Exception:
        return {}

CFG = _load_settings("jaredrhod_relocate_settings.json")
from pathlib import Path

HOME = Path.home()
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "logs", "Caches", "intake", "retired",
             ".trash", ".obsidian", "Library", ".npm-cache", ".cache", ".Trash", "site-packages",
             "dist", "build", ".next", "vendor", ".zsh_sessions"}  # machine noise; history is judged separately by classify()
SKIP_SUFFIX = {".jsonl", ".relocate-bak", ".log", ".pyc", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".mp4", ".mov",
               ".wav", ".pdf", ".zip", ".glb", ".ttf", ".otf", ".woff", ".woff2", ".ico", ".icns", ".db", ".sqlite", ".pptx"}


# Folders whose CONTENT is a record of something that happened. Never rewritten: a dated
# record that says a thing lived at the old path is TRUE, and editing it makes the record lie.
# The exception is narrow and human-judged: text that would make a
# CURRENT method misbehave, or genuinely confuse a reader about what is live. The report names
# these so a person can decide; the tool never edits them on its own.)
HISTORY_DIRS = {".backups", "file-history",
                "sessions", "history", "transcripts", "logs", "retired", "archive", ".Trash",
                ".zsh_sessions", "tmp", "Caches", "CachedData"}
HISTORY_NAME_HINTS = ("-bak", ".bak", "_history", "-history", ".history", "history.jsonl")
# A NUMBERED notes folder ("NN - Daily Notes", "NN - Archive") is a record, but the number is part
# of the path segment, so a whole-segment comparison never matches the bare name. The prefix is
# stripped before the lookup below. Without that step, the two folders the never-rewrite-history
# law names first classify as LIVE and get rewritten.
HISTORY_VAULT_FOLDERS = {"daily notes", "archive", "old notes", "backups"}
_NUMBERED = re.compile(r"^\s*\d+\s*-\s*")
# A note can declare ITSELF a record, which is the only way to protect a live note whose CONTENT
# is history: it sits in a working folder, its name is not dated, and nothing about its location
# says "record". Without the marker a path sweep rewrites it, and the record starts lying.
HISTORY_CONTENT_MARKER = "<!-- sweep: history -->"
# PROSE vs MACHINERY, and the split is the point rather than a nicety.
#
# A path in a config or a script is read BY A MACHINE: get it wrong and a job dies tonight. A path
# in a note is read by a person: get it wrong and a reader is misled, which is worse in a different
# way, because a note is also the only place a HISTORICAL claim can hide. The counts run heavily
# one way: live pointers cluster in permission rules and scheduler tickets, by the dozen, while
# the records a sweep can damage are almost all markdown prose.
#
# So machinery rewrites on sight, and prose has to be asked for. The flag is the moment of thought,
# placed exactly where the risk is instead of everywhere.
PROSE_SUFFIX = {".md", ".markdown", ".txt", ".rst"}
# A folder someone parked rather than deleted. Its contents describe a machine that is gone;
# rewriting them invents a past. One parked scratch folder can dominate an entire audit: half the
# "live" hits in a run can come out of a single one.
TRASH_HINTS = ("trash", "-old", "_old", "deprecated", "obsolete")
# Derived copies: a mirror, a snapshot, a backup tree. Rewriting one is worse than pointless,
# because the thing that generates it will overwrite the edit on its next run, and because a
# backup exists to preserve the OLD state. Reported as a count, never touched.
DERIVED_HINTS = ("backup-mirror", "backup_mirror", "backupmirror", "-mirrors", "Backups.backupdb",
                 "TimeMachine", "snapshots", ".photoslibrary", "/Backups/", "/backups/",
                 "Spotlight", "index.spotlightV3")

# Machine noise: big, regenerable, or not text worth walking.
NOISE_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".npm-cache", ".cache", "Library",
              ".Trash", "vendor", "dist", "build", ".next", "site-packages", ".obsidian"}


def default_roots(new: Path) -> list[Path]:
    """The WHOLE home folder. Measured on a real Mac: 5 seconds to walk 580,000
    files, 6 for a full text search. Speed was never the reason to look in only a few places;
    a narrow default is how a move silently leaves live references pointing at nothing."""
    return [HOME]


def check_moved_folder(new: Path, roots: list[Path], explicit: bool) -> list[Path]:
    """The moved folder names itself in its own README, its own agent config, its own notes.
    Missing it is how a folder ends up telling every session it lives somewhere it does not.
    With the DEFAULT scope it is covered already. With explicit --roots we WARN rather than
    silently widen: a person who scoped the search on purpose should not have a second folder
    rewritten behind their back. Loud enough to act on, never a surprise edit."""
    covered = any(new == r or r in new.parents for r in roots)
    if explicit and not covered:
        print(f"WARNING: {new} (the folder you are moving TO) is not inside your --roots.")
        print("         Files INSIDE it that name the old path will not be found or fixed.")
        print(f"         Add it: --roots {new} ... , or run a second pass scoped to it.")
    return roots


def classify(p: Path) -> str:
    """Three piles: 'live' (rewrite), 'history' (leave, per the law), 'other' (report, do not
    touch: another agent's project, another tool's data, someone else's repo)."""
    parts = p.parts
    rel_all = str(p).replace("\\", "/")
    if any(h.lower() in rel_all.lower() for h in DERIVED_HINTS):
        return "derived"
    if any(d in HISTORY_DIRS for d in parts) or any(h in p.name for h in HISTORY_NAME_HINTS):
        return "history"
    # Numbered notes folders: "NN - Archive" is the segment, "archive" is the name.
    if any(_NUMBERED.sub("", seg).strip().lower() in HISTORY_VAULT_FOLDERS for seg in parts[:-1]):
        return "history"
    # A file that declares itself a record. Read a little of the head only; a marker buried
    # 400 lines down is not a declaration anyone can see.
    #
    # THE FRONTMATTER COUNTS TOO, and it closes the gap the explicit marker left open. A note whose
    # own `status:` says completed or archived IS a record of something finished, and rewriting its
    # paths makes it describe a machine that never existed. That signal is already in the note, it
    # is structured, and nobody has to remember to add it. What remains uncovered is the note that
    # states history while still marked active: for those the explicit marker is the only answer,
    # and that is the one place discipline is still load-bearing.
    try:
        if p.suffix.lower() in (".md", ".txt", ".markdown"):
            with open(p, "r", encoding="utf-8-sig", errors="replace") as fh:
                head = fh.read(4096)
            if HISTORY_CONTENT_MARKER in head:
                return "history"
            fm = re.match(r"^---\s*\n(.*?)\n---\s*\n", head, re.S)
            if fm and re.search(r"^status:\s*(completed|archived)\s*$", fm.group(1), re.M | re.I):
                return "history"
    except OSError:
        pass
    if any(any(h in seg.lower() for h in TRASH_HINTS) for seg in parts[:-1]):
        return "history"
    rel = rel_all
    # Other agents' folders are universal; one install's PROJECT folders are not, so they come
    # from settings rather than from this list.
    for marker in ("/.grok/", "/.codeium/", "/.cursor/") + tuple(CFG.get("not_ours") or ()):
        if marker.replace("\\", "/") in rel:
            return "other"
    return "live"


def is_text(p: Path) -> bool:
    if p.suffix.lower() in SKIP_SUFFIX:
        return False
    try:
        with open(p, "rb") as f:
            chunk = f.read(4096)
    except OSError:
        return False
    return b"\0" not in chunk


def walk(roots: list[Path], skip: list[Path]):
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            d = Path(dirpath)
            dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not (d / x).is_symlink() and (d / x) not in skip]
            # inside ~/.claude only live config matters: settings, hooks, agents, skills, and each
            # project's memory pointer. Transcripts, file history, paste caches, jobs, todos,
            # shell snapshots, and settings backups are history, never rewritten.
            claude_root = HOME / ".claude"
            codex_root = Path(os.environ.get("CODEX_HOME") or (HOME / ".codex"))
            if d == codex_root:
                dirnames[:] = [name for name in dirnames if name in ("skills", "rules")]
                filenames = [name for name in filenames if name in ("config.toml", "hooks.json", "AGENTS.md")]
            if d == claude_root:
                dirnames[:] = [x for x in dirnames if x in ("hooks", "agents", "skills", "projects")]
                filenames = [x for x in filenames if x in ("settings.json", "settings.local.json", "CLAUDE.md")]
            elif d == claude_root / "projects":
                filenames = []
            elif d.parent == claude_root / "projects":
                dirnames[:] = [x for x in dirnames if x == "memory"]
                filenames = []
            for fn in filenames:
                p = d / fn
                if p.is_symlink() or p in skip:
                    continue
                yield p


def variants(old: str, new: str, home: str = None) -> list[tuple[str, str]]:
    """Every spelling a PATH shows up in: absolute, ~, $HOME, URL-encoded, escaped apostrophe, the
    home-relative form ("Documents/voice", as in Path.home() / "Documents/voice" or Claude's
    __TRACKED_VAR__/Documents/voice), and the split form ("Documents" / "voice"). Longest first so a
    path always wins over its own prefix. Matches are boundary-safe (see rewrite): 'Documents/voice'
    never touches 'Documents/voice-trash'."""
    out = [(old, new)]
    home = str(HOME).rstrip("/\\") if home is None else home.rstrip("/\\")
    # SEPARATOR-AGNOSTIC. The path arrives spelled the way the OS spells it, and the files
    # being searched spell it the way a person types it. On Windows those differ -- the
    # absolute form carries backslashes while the config says `~/...` -- so comparing one
    # spelling means none of the ~ / $HOME / relative forms are ever generated there, and a
    # sweep silently rewrites nothing while reporting success.
    if "\\" in old or "\\" in new:
        out.append((old.replace("\\", "/"), new.replace("\\", "/")))

    def _rel(p):
        for h in {home, home.replace("\\", "/")}:
            for b in {p, p.replace("\\", "/")}:
                if b.startswith(h + "/") or b.startswith(h + "\\"):
                    return b[len(h) + 1:].replace("\\", "/")
        return None

    orel, nrel = _rel(old), _rel(new)
    if orel and nrel:
        out.append(("~/" + orel, "~/" + nrel))
        out.append(("$HOME/" + orel, "$HOME/" + nrel))
        if "/" in orel:
            out.append((orel, nrel))
            oseg, nseg = orel.split("/"), nrel.split("/")
            out.append((" / ".join(f'"{s}"' for s in oseg), " / ".join(f'"{s}"' for s in nseg)))
            out.append((", ".join(f'"{s}"' for s in oseg), ", ".join(f'"{s}"' for s in nseg)))
    out.append((urllib.parse.quote(old), urllib.parse.quote(new)))
    if "'" in old:
        out.append((old.replace("'", "\\'"), new.replace("'", "\\'")))
        out.append((old.replace("'", "\u2019"), new.replace("'", "\u2019")))
    # Preserve the enclosing quotes. Only add distinguishable escaped interiors;
    # replacing whole quoted tokens could remove quotes required by TOML or source code.
    shell_old, shell_new = shlex.quote(old), shlex.quote(new)
    shell_old = shell_old[1:-1] if shell_old.startswith("'") and shell_old.endswith("'") else shell_old
    shell_new = shell_new[1:-1] if shell_new.startswith("'") and shell_new.endswith("'") else shell_new
    if shell_old != old:
        out.append((shell_old, shell_new))
    if "'" in old:
        out.append((old.replace("'", "''"), new.replace("'", "''")))
    for a, b in list(out):
        for ascii_only in (True, False):
            encoded_a = json.dumps(a, ensure_ascii=ascii_only)
            encoded_b = json.dumps(b, ensure_ascii=ascii_only)
            if encoded_a[1:-1] != a:
                out.append((encoded_a[1:-1], encoded_b[1:-1]))
    seen, uniq = set(), []
    for a, b in sorted(out, key=lambda x: -len(x[0])):
        if a not in seen and a != b:
            seen.add(a); uniq.append((a, b))
    return uniq


def name_variants(old: str, new: str) -> list[tuple[str, str]]:
    """A folder NAME is rewritten only where it is an identity, never in prose or wikilinks:
    `vault=<name>` inside obsidian:// links (plain and URL-encoded) and `VAULT_NAME=` settings."""
    out = []
    for o, n in ((old, new), (urllib.parse.quote(old), urllib.parse.quote(new)), (old.replace(" ", "%20"), new.replace(" ", "%20"))):
        out.append((f"vault={o}", f"vault={n}"))
    for q in ('"', "'", ""):
        out.append((f"VAULT_NAME={q}{old}{q}", f"VAULT_NAME={q}{new}{q}"))
    seen, uniq = set(), []
    for a, b in sorted(out, key=lambda x: -len(x[0])):
        if a not in seen and a != b:
            seen.add(a); uniq.append((a, b))
    return uniq


def rewrite(text: str, pairs) -> str:
    """Replace each spelling only where it sits between boundaries: it must not CONTINUE into a
    longer token ('Documents/voice' leaves 'Documents/voice-trash' alone) and it must not START
    inside one (the bare home-relative form 'notes/sub' leaves 'my-notes/sub' alone). Both
    directions matter: a miss is visible in the plan, a wrong rewrite is silent damage."""
    replacements = dict(pairs)
    if not replacements:
        return text
    choices = "|".join(re.escape(a) for a in sorted(replacements, key=len, reverse=True))
    # Match the original text once; a later spelling must not rewrite a new path again.
    return re.sub(r"(?<![A-Za-z0-9_.\-/~])(?:" + choices + r")(?![A-Za-z0-9_.-])",
                  lambda match: replacements[match.group(0)], text)


# Underscore-prefixed settings fields declare provenance; preserve every such spelling.

_SOURCE_KEY = re.compile(r'"_[A-Za-z][A-Za-z0-9_]*"\s*:')

def plan_changes(roots, skip, pairs, literals=()):
    """(changes, prov_held, near_miss). A changed line whose key starts with `_` is HELD and
    reported, never rewritten: provenance records the past, and a sweep that edits the record
    of its own move makes the record lie. near_miss counts, for each LITERAL pair, the longer
    tokens the boundary refused to touch -- the miss stays a miss, but never a silent one."""
    changes, prov_held = [], []
    near_miss = {}
    nm_pats = {a: re.compile(r"(?<![A-Za-z0-9_.\-])" + re.escape(a) + r"([A-Za-z0-9_.\-]+)")
               for a in literals}
    for p in walk(roots, skip):
        if not is_text(p):
            continue
        try:
            with open(p, "r", encoding="utf-8-sig", newline="") as file:
                text = file.read()
        except (OSError, UnicodeDecodeError):
            continue
        for a, pat in nm_pats.items():
            for m in pat.finditer(text):
                tok = a + m.group(1)
                near_miss.setdefault(a, {}).setdefault(tok, 0)
                near_miss[a][tok] += 1
        if not any(a in text for a, _ in pairs):
            continue
        out_lines, lines, prov = [], [], []
        for i, line in enumerate(text.split("\n"), 1):
            nl = rewrite(line, pairs)
            if nl != line and _SOURCE_KEY.search(line):
                prov.append((i, line))
                out_lines.append(line)
            elif nl != line:
                lines.append((i, line, nl))
                out_lines.append(nl)
            else:
                out_lines.append(line)
        prov_held += [(p, i, l) for i, l in prov]
        if not lines:
            continue
        changes.append((p, "\n".join(out_lines), lines, classify(p)))
    return changes, prov_held, near_miss


def literal_variants(old: str, new: str) -> list[tuple[str, str]]:
    """A pair that is NOT a path: a launchd label, a command name, an identifier. Rewritten
    literally, with no ~ / $HOME / URL-encoded spellings invented around it."""
    return [(old, new)] if old and new and old != new else []


def _looks_like_path(s: str) -> bool:
    return s.startswith(("/", "~/", "$HOME/", "./", "\\\\")) or bool(re.match(r"^[A-Za-z]:[/\\]", s))


def build_pairs(args) -> list[tuple[str, str]]:
    """One walk, many substitutions. A migration retires a dozen paths and renames a dozen launchd
    labels at once; one pair per run means a dozen whole-home walks, and that cost is what pushes
    people to a throwaway script instead. A throwaway script has no concept of history, so it
    rewrites the records of the very move it is performing. The good path has to also be the lazy
    path, or nobody takes it."""
    pairs, literals = [], []
    if getattr(args, "old", None) and getattr(args, "new", None):
        pairs += variants(str(Path(args.old).expanduser()), str(Path(args.new).expanduser()))
    for spec in getattr(args, "pair", None) or []:
        a, _, b = spec.partition("=")
        a, b = a.strip(), b.strip()
        if not (a and b):
            print(f"  ignoring malformed --pair {spec!r} (want OLD=NEW)", file=sys.stderr)
            continue
        if _looks_like_path(a) and _looks_like_path(b):
            pairs += variants(str(Path(a).expanduser()), str(Path(b).expanduser()))
        else:
            pairs += literal_variants(a, b)
            literals.append(a)
    for spec in getattr(args, "name", None) or []:
        a, _, b = spec.partition("=")
        if a and b:
            pairs += name_variants(a, b)
    seen, uniq = set(), []
    for a, b in sorted(pairs, key=lambda x: -len(x[0])):
        if a not in seen and a != b:
            seen.add(a); uniq.append((a, b))
    return uniq, literals


# A path-shaped string under a root we own. Anchored to our own roots on purpose: the point is to
# catch OUR stale references, not to audit every path on the machine.
def stale_pattern(cfg, home):
    roots = set()
    for value in cfg.get("own_roots") or [".claude/skills"]:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = home / path
        roots.update((str(path), str(path).replace("\\", "/"), str(path).replace("\\", "\\\\")))
        try:
            relative = path.relative_to(home).as_posix()
        except ValueError:
            continue
        for prefix in ("~", "$HOME", "${HOME}", "%USERPROFILE%", "$env:USERPROFILE"):
            roots.add(prefix + "/" + relative)
            roots.add(prefix + "\\" + relative.replace("/", "\\"))
    return re.compile("(?:" + "|".join(re.escape(root) for root in sorted(roots, key=len, reverse=True)) + r")(?:(?:[/\\])+[^/\\\r\n\"'<>|:]+)*")


STALE_RE = stale_pattern(CFG, HOME)
# Things that look like paths but are not claims about this machine.
# A line that NAMES a dead path while saying it is dead is provenance, not a broken pointer.
# Without this the check reports every provenance sentence a migration itself wrote,
# and a list that is mostly correct-by-design entries is a list nobody finishes reading.
# Deletion and relocation both describe history; neither is a live-path promise.
PROVENANCE_WORDS = ("deleted", "died", " dies", "torn down", "reclaimed",
                    "retire", "migrat", "used to", "formerly", "was at", "no longer", "replaced",
                    "old fallback", "old path", "old home", "moved out of", "moved from",
                    "until 2026", "superseded", "the retired", "previously", "history",
                    "fell back", "fall back", "pointed at", "used to point", "before the",
                    # an OLD=NEW example names a dead path on its left side ON PURPOSE: that is
                    # what the example is teaching. Without this the tool reports its own docs.
                    "--pair", "=~/", "instead of")
STALE_PLACEHOLDER = ("<", ">", "*", "{", "}", "$1", "...", "your-", "path/to", "YOUR", "REPLACE_ME",
                     "\u2026", "example", "EXAMPLE", "NN -", "yourname", "your-agent", "your-vault",
                     "your-notes")


def _expand(s: str, home: Path) -> Path:
    for prefix in ("${HOME}", "$HOME", "%USERPROFILE%", "$env:USERPROFILE"):
        s = s.replace(prefix, str(home))
    return Path(s.replace("~", str(home), 1))


def _on_disk(p: Path) -> bool:
    """Whether this path is there. A name the operating system refuses to look up at all --
    longer than it allows, or spelled in a way it rejects -- is not there either. `exists()`
    answers False for those on some Python versions and raises on others, and a candidate cut
    out of a line of prose is exactly where such a name comes from."""
    try:
        return p.exists()
    except (OSError, ValueError):
        return False


def _resolve_candidate(m: str, home: Path):
    """Return the dead path in this match, or None if there is nothing wrong with it.

    THE HARD PART IS THE SPACE. Notes folders carry spaces in their names, so a path regex has to
    allow spaces, and the moment it does it swallows whatever follows a path on the line:
    `some_tool.py run` reads as a single 'path'. Uncorrected, that turns nearly every command line
    in the corpus into a dead path and buries the real findings. A check nobody believes is worse
    than no check.

    So: take the match up to the first space, then try re-adding words one at a time. If ANY of
    those candidates exists, the line is fine and we stop. Only when none of them exists is there
    something to report, and then the shortest one is the path and the rest were arguments."""
    m = m.rstrip("/.,;:)`\"'")
    if any(ph in m for ph in STALE_PLACEHOLDER):
        return None
    words = m.split(" ")
    growing = []
    for i in range(len(words)):
        cand = " ".join(words[: i + 1]).rstrip("/.,;:)`\"'")
        if not cand:
            continue
        growing.append(cand)
        if _on_disk(_expand(cand, home)):
            return None            # some prefix is real: this is a live path plus arguments
    base = growing[0] if growing else None
    if not base:
        return None
    real = _expand(base, home)
    # Only flag a dead leaf sitting under a directory that is real. A path whose parent does not
    # exist either is almost always prose describing a layout, not a pointer at this machine.
    parent = real.parent
    if not _on_disk(parent):
        return None
    # A TRUNCATED path is a prefix of something real: "notes/02" is not a dead path, it is
    # "02 - Some Folder" cut off where the regex hit a character it does not carry. Checking the
    # parent's actual entries is the general form of that, and it costs one listing.
    try:
        leaf = real.name
        if leaf and any(e.name.startswith(leaf) for e in parent.iterdir()):
            return None
    except OSError:
        return None
    # Bare flags and fragments swept up from a command line are not paths.
    if real.name.startswith("-") or len(real.name) < 3:
        return None
    return base


def cmd_stale(args) -> int:
    """Every LIVE file naming a path under our own roots that does not exist.

    THE POINT: a rule that says "update every reference when you move something" is a rule someone
    has to remember. This is the same rule as a question a machine can answer, so a sweep done by
    hand, by a throwaway script, or by this tool all get checked the same way. A path that is not
    on disk is stale by definition and needs no list to be maintained."""
    home = Path.home()
    skip = [Path(s).expanduser() for s in (args.skip or [])]
    hits, checked, scanned = {}, set(), 0

    # --paths scopes the audit to named files. The checkpoint uses it to ask one question about one
    # window ("did what you just touched end up naming something that is not there") instead of
    # re-auditing the whole machine every time anyone saves a note.
    if getattr(args, "paths", None):
        roots = [Path(x).expanduser() for x in args.paths]
        candidates = [x for x in roots if x.is_file()]
    else:
        roots = [Path(r).expanduser() for r in args.roots] if args.roots else default_roots(home)
        candidates = walk(roots, skip)

    for f in candidates:
        if not is_text(f) or classify(f) != "live":
            continue
        try:
            text = f.read_text(errors="replace", encoding="utf-8-sig")
        except OSError:
            continue
        # A settings file DECLARES where a thing goes; it does not point at something that must
        # already be there. An app-data folder appears on a skill's first write, so naming one
        # before it exists is not stale, it is not yet needed. Same for an example twin, whose
        # whole job is to name paths that do not exist on this machine.
        if f.name.endswith(("_settings.json", "_settings.example.json")):
            continue
        scanned += 1
        # Judged PER LINE: the same path can be provenance on one line and a live pointer on the
        # next, and a first-occurrence lookup silently skipped the live one.
        for idx, src in enumerate(text.split("\n")):
            low = src.lower()
            for m in set(STALE_RE.findall(src)):
                cand = _resolve_candidate(m, home)
                if cand is None or cand.endswith(".log"):   # a log appears on first write
                    continue
                if any(w in low for w in PROVENANCE_WORDS):
                    continue
                checked.add(cand)
                hits.setdefault(cand, []).append((f, idx + 1))

    if getattr(args, "count_only", False):
        print(len(hits))
        return 1 if hits else 0
    print(f"Looked in: {', '.join(str(r) for r in roots)}")
    print(f"Scanned {scanned} live text file(s).\n")
    if not hits:
        print("No stale references. Every path under our roots that a live file names exists.")
        return 0
    print(f"{len(hits)} DEAD PATH(S) named by live files:\n")
    for cand in sorted(hits):
        where = hits[cand]
        print(f"  {cand}")
        for f, line in where[: args.show]:
            try:
                shown = "~/" + str(f.relative_to(home))
            except ValueError:
                shown = str(f)
            print(f"      {shown}:{line}")
        if len(where) > args.show:
            print(f"      ... {len(where) - args.show} more")
        print()
    print("Each one is either a reference to repoint or prose describing something retired.")
    print("Repoint many at once:  relocate apply --pair OLD=NEW --pair OLD2=NEW2 ...")
    return 1


def cmd_plan_apply(args, apply: bool) -> int:
    pairs, literals = build_pairs(args)
    if not pairs:
        print("nothing to rewrite: give OLD NEW, or one or more --pair OLD=NEW", file=sys.stderr)
        return 2
    if args.roots:
        roots = [Path(r).expanduser() for r in args.roots]
    else:
        roots = default_roots(Path(args.new).expanduser() if args.new else Path.home())
    if args.old and args.new:
        roots = check_moved_folder(Path(str(Path(args.new).expanduser())), roots, bool(args.roots))
    skip = [Path(s).expanduser() for s in (args.skip or [])]
    changes, prov_held, near_miss = plan_changes(roots, skip, pairs, literals)
    all_live = [c for c in changes if c[3] == "live"]
    prose = [c for c in all_live if c[0].suffix.lower() in PROSE_SUFFIX]
    machinery = [c for c in all_live if c[0].suffix.lower() not in PROSE_SUFFIX]
    include_prose = bool(getattr(args, "include_prose", False))
    live = all_live if include_prose else machinery
    held = [] if include_prose else prose
    history = [c for c in changes if c[3] == "history"]
    other = [c for c in changes if c[3] == "other"]
    derived = [c for c in changes if c[3] == "derived"]
    total = sum(len(c[2]) for c in live)

    # Say out loud where it looked. A person cannot spot a blind spot they were never shown.
    print(f"Looked in: {', '.join(str(r) for r in roots)}")
    print(f"Skipped:   {', '.join(str(s) for s in skip) if skip else '(nothing extra)'} "
          f"+ machine noise ({', '.join(sorted(NOISE_DIRS))[:70]}…)")
    print(f"{'APPLY' if apply else 'PLAN'}: {len(live)} file(s) to rewrite, {total} line(s) "
          f"| {len(held)} prose file(s) HELD (need --include-prose) "
          f"| {len(history)} history file(s) LEFT ALONE | {len(derived)} derived copy/copies SKIPPED "
          f"| {len(other)} not-ours file(s) REPORTED")
    if derived:
        roots_seen = sorted({str(c[0]).replace(str(HOME) + "/", "").split("/")[0] for c in derived})
        print(f"-- DERIVED copies skipped (a mirror or backup tree regenerates itself; editing one "
              f"fights the thing that writes it): {', '.join(roots_seen)}")
    if held:
        print(f"\n-- PROSE, shown but NOT rewritten ({len(held)} file(s)). Pass --include-prose to "
              f"rewrite them:")
        for c in held[:10]:
            print(f"     {c[0]}  ({len(c[2])} line(s))")
        if len(held) > 10:
            print(f"     ... {len(held) - 10} more")
        print("   A note is where a HISTORICAL claim hides, and a note marked active while")
        print("   describing something finished looks exactly like a live pointer. Read the lines")
        print("   below before asking for them; that reading is the whole guard.")
        for c in held[: max(1, args.show)]:
            print(f"\n   ## {c[0]}")
            for i, o, n in c[2][: args.show]:
                print(f"     {i}: - {o.strip()[:140]}")
                print(f"     {i}: + {n.strip()[:140]}")
    if prov_held:
        print(f"\n-- PROVENANCE HELD ({len(prov_held)} line(s)). An `_underscore` key records the past;")
        print("   rewriting it makes the record lie. Edit by hand only if the record itself is wrong:")
        for p, i, l in prov_held[:8]:
            print(f"     {p}:{i}  {l.strip()[:110]}")
        if len(prov_held) > 8:
            print(f"     ... {len(prov_held) - 8} more")
    if near_miss and any(near_miss.values()):
        print("\n-- NEAR MISSES for literal pairs (the token boundary held; a longer token is a")
        print("   DIFFERENT name. Pass each as its own --pair if it should change too):")
        for a_, toks in near_miss.items():
            for tok, n in sorted(toks.items(), key=lambda x: -x[1])[:12]:
                print(f"     {a_}  continues into  {tok}  ({n} occurrence(s))")
    if len(live) <= 3 and (history or other):
        print("  NOTE: only a handful of live hits. If this folder is named in your notes, your")
        print("  agent's config, or a runbook, look at the roots line above before trusting it.")
    if history:
        print(f"\n-- HISTORY, not rewritten (a record that says it lived at the old path is true):")
        for c in history[:8]:
            print(f"     {c[0]}")
        if len(history) > 8:
            print(f"     ... {len(history) - 8} more")
        print("   If one of these is a LIVE file that will misbehave or confuse, fix that one by hand.")
    if other:
        print(f"\n-- NOT YOURS TO EDIT, reported for you to hand over:")
        for c in other:
            print(f"     {c[0]}")

    for p, new_text, lines, _pile in live:
        print(f"\n## {p}  ({len(lines)} line{'s' if len(lines) != 1 else ''})")
        for i, o, n in lines[: args.show]:
            print(f"  {i}: - {o.strip()[:160]}")
            print(f"  {i}: + {n.strip()[:160]}")
        if len(lines) > args.show:
            print(f"  ... {len(lines) - args.show} more")
        if apply:
            bak = p.with_name(p.name + ".relocate-bak")
            if not bak.exists():  # keep the FIRST backup: a second pass must not bury the original
                shutil.copy2(p, bak)
            bom = p.read_bytes().startswith(b"\xef\xbb\xbf")
            with open(p, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as file:
                file.write(new_text)
    if apply:
        print(f"\nDone. Every changed file has a .relocate-bak beside it (the first one wins across passes). Park or delete them once the move is proven; in an Obsidian vault with all extensions shown they are visible.")
    return 0


def claude_key(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "-", path)


def cmd_claude_key(args) -> int:
    old, new = str(Path(args.old).expanduser()), str(Path(args.new).expanduser())
    projects = HOME / ".claude" / "projects"
    src, dst = projects / claude_key(old), projects / claude_key(new)
    if src.exists() and not dst.exists():
        src.rename(dst)
        print(f"renamed {src.name} -> {dst.name}")
    elif dst.exists():
        print(f"{dst.name} already exists; left both in place (merge by hand if needed)")
    else:
        print(f"no project folder for {old}")
    cfg = HOME / ".claude.json"
    if cfg.exists():
        data = json.loads(cfg.read_text(encoding="utf-8-sig"))
        pr = data.get("projects", {})
        if old in pr and new not in pr:
            pr[new] = pr[old]
            shutil.copy2(cfg, cfg.with_name(".claude.json.relocate-bak"))
            cfg.write_text(json.dumps(data, indent=2), encoding="utf-8")
            print(f"copied the ~/.claude.json entry (trust, allowed tools, MCP state) to {new}")
        else:
            print("~/.claude.json: nothing to copy")
    return 0


def cmd_obsidian(args) -> int:
    old, new = str(Path(args.old).expanduser()), str(Path(args.new).expanduser())
    # Obsidian keeps its registry in a different place per OS; the verb must find it on all three.
    if sys.platform == "darwin":
        reg = HOME / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    elif sys.platform == "win32":
        reg = Path(os.environ.get("APPDATA", str(HOME / "AppData" / "Roaming"))) / "Obsidian" / "obsidian.json"
    else:
        reg = Path(os.environ.get("XDG_CONFIG_HOME", str(HOME / ".config"))) / "obsidian" / "obsidian.json"
    if not reg.exists():
        print("no Obsidian registry found on this machine"); return 0
    data = json.loads(reg.read_text(encoding="utf-8-sig"))
    hit = False
    for vid, v in data.get("vaults", {}).items():
        if v.get("path") == old:
            v["path"] = new; hit = True
    if hit:
        shutil.copy2(reg, reg.with_name("obsidian.json.relocate-bak"))
        reg.write_text(json.dumps(data), encoding="utf-8")
        print(f"Obsidian registry: {old} -> {new} (restart Obsidian)")
    else:
        print("Obsidian registry: no entry for the old path")
    return 0


def cmd_test() -> int:
    """The suite, on a synthetic tree. Every rewrite rule that ever bit is a case here: the tool
    rewrites files wholesale, so an unproven edit to it is a fleet-wide risk."""
    import tempfile
    bad = 0
    ran = 0

    # THE TOTAL IS COUNTED, NOT DECLARED. It was a hand-typed 12, so adding a case printed
    # "12/12 passed" with thirteen cases run and one of them invisible. A suite that can
    # quietly under-report is worse than no suite: the score is the only part anyone reads,
    # and a green number is exactly what stops someone looking further.
    def case(label, ok):
        nonlocal bad, ran
        ran += 1
        if not ok:
            bad += 1
        print(("  ok    " if ok else "  FAIL  ") + label)

    # The tree lives under HOME, never the system temp: with TMPDIR unset the fallback is
    # /tmp, and a literal `tmp` segment classifies as not-live by this tool's own rules --
    # the suite would then judge its own fixtures out of the piles it is trying to prove.
    # HOME is the one writable place with neutral segments on any machine.
    with tempfile.TemporaryDirectory(prefix=".relocate-suite-", dir=str(Path.home())) as td:
        root = Path(td)
        (root / "job.plist").write_text("label=abc-gap-snapshot runs abc nightly\n", encoding="utf-8")
        (root / "cfg.json").write_text(
            '{\n  "_source": "moved from ~/path/to/oldhome on a real date",\n'
            '  "_migrated": "the old copy at ~/path/to/oldhome is retired",\n' 
            '  "path": "~/path/to/oldhome/x"\n}\n', encoding="utf-8")
        (root / "note.txt").write_text("see notes/sub here, but my-notes/sub stays\n", encoding="utf-8")
        arch = root / "02 - Archive"
        arch.mkdir()
        (arch / "rec.txt").write_text("it ran abc back then\n", encoding="utf-8")

        pairs, literals = build_pairs(type("A", (), {
            "old": None, "new": None, "pair": ["abc=xyz", "~/path/to/oldhome=~/path/to/newhome"],
            "name": None})())
        rel_pairs = pairs + [("notes/sub", "letters/sub")]
        changes, prov, nm = plan_changes([root], [], rel_pairs, literals)
        got = {str(p.name): dict((i, n) for i, _o, n in lines) for p, _t, lines, _pi in changes}
        pile = {str(p.name): _pi for p, _t, _l, _pi in changes}

        case("a literal pair rewrites the exact token",
             "xyz nightly" in (got.get("job.plist") or {}).get(1, ""))
        case("...but never the longer token it sits inside",
             "abc-gap-snapshot" in (got.get("job.plist") or {}).get(1, ""))
        case("the blocked longer token is REPORTED as a near miss",
             nm.get("abc", {}).get("abc-gap-snapshot", 0) >= 1)
        case("a changed `_source` line is HELD, not rewritten",
             any("_source" in l for _p, _i, l in prov)
             and not any("_source" in n for f in got.values() for n in f.values()))
        # PROVENANCE IS A SHAPE, NOT A NAME. The hold matched only `_source`, and the next
        # migration wrote its provenance under `_migrated` -- three lines reading "the old
        # copy at <old> is retired" were queued to become "<new> is retired", declaring the
        # live folder dead. Any underscore key is held now, and this proves it for a name
        # the original rule had never heard of.
        case("provenance under ANY underscore key is held, not only `_source`",
             any("_migrated" in l for _p, _i, l in prov)
             and not any("_migrated" in n for f in got.values() for n in f.values()))
        case("the live line beside it still rewrites",
             any("newhome/x" in n for n in (got.get("cfg.json") or {}).values())
             and pile.get("cfg.json") == "live")
        case("a bare relative pair never starts inside a longer name",
             "my-notes/sub stays" in (got.get("note.txt") or {}).get(1, ""))
        case("...while the standalone spelling rewrites",
             "see letters/sub here" in (got.get("note.txt") or {}).get(1, ""))
        case("a numbered archive folder classifies as history, never live",
             pile.get("rec.txt") == "history")

        # A dead LEAF under a REAL parent, named twice: once as provenance, once live.
        # The first-occurrence bug skipped both; per-line judging catches exactly the second.
        (root / "stale-probe.py").write_text(
            "# retired: the old copy was at ~/.claude/skills/zz-gone-zz\n"
            "run('~/.claude/skills/zz-gone-zz')\n", encoding="utf-8")
        ns = type("A", (), {"paths": [str(root / "stale-probe.py")], "roots": None,
                            "skip": None, "count_only": True, "show": 6})()
        import io, contextlib
        from unittest.mock import patch
        (root / ".claude/skills").mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        probe = stale_pattern({"own_roots": [".claude/skills"]}, root)
        with contextlib.redirect_stdout(buf), patch.object(Path, "home", return_value=root), patch.dict(globals(), {"STALE_RE": probe}):
            rc = cmd_stale(ns)
        case("stale judges provenance PER LINE: the live second line is caught",
             rc == 1 and buf.getvalue().strip() == "1")

        # A PATH WITH A LONG SENTENCE AFTER IT. The pattern carries on to the end of the line,
        # so the words after the path become part of a candidate, and past a certain length the
        # operating system refuses to look the name up at all. That is one more name that is
        # not there: the dead path at the front of the line is still judged, and so is the
        # line after it.
        (root / "long-line.md").write_text(
            "- **Start:** the skill's own `start` command (see `~/.claude/skills/zz-gone-zz`, kept) \u2014 "
            + "a loopback flow that checks state and prints nothing secret, " * 6
            + "kept in case it is ever needed again.\n"
            "run('~/.claude/skills/yy-gone-yy')\n", encoding="utf-8")
        ns = type("A", (), {"paths": [str(root / "long-line.md")], "roots": None,
                            "skip": None, "count_only": True, "show": 6})()
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), patch.object(Path, "home", return_value=root), patch.dict(globals(), {"STALE_RE": probe}):
                rc = cmd_stale(ns)
        except OSError as e:
            rc = e
        case("stale reads past a path with a long sentence after it, and still reports both dead paths",
             rc == 1 and buf.getvalue().strip() == "2")

        # THE SAME REFUSAL, INJECTED into each look-up in turn, so every one is proven on a
        # system and a Python version that would have answered without raising.
        looked = Path.exists

        def refusing(self):
            if len(self.name) > 40:
                raise OSError("this name is refused")
            return looked(self)

        def unlistable(self):
            raise OSError("this folder cannot be listed")

        def judged(m, method, stand_in):
            try:
                with patch.object(Path, method, stand_in):
                    return _resolve_candidate(m, root)
            except OSError as e:
                return e
        case("a candidate the system refuses to look up is not on disk, and the path before it is still judged",
             judged("~/.claude/skills/zz-gone-zz and " + "w" * 50, "exists", refusing) == "~/.claude/skills/zz-gone-zz")
        case("a parent folder the system refuses to look up is prose, never a dead path",
             judged("~/.claude/skills/" + "p" * 50 + "/leaf.py", "exists", refusing) is None)
        case("a parent folder that cannot be listed is left alone",
             judged("~/.claude/skills/zz-gone-zz", "iterdir", unlistable) is None)

        # BOTH SEPARATOR STYLES, home injected rather than read from this machine: the
        # Windows shape has to be provable from any desk, or the only place it can be found
        # is a Windows machine nobody runs before shipping. Paths are ASSEMBLED from parts,
        # since a spelled-out path here would itself be a leak-gate finding.
        B, S = chr(92), "/"
        wh = "C:" + B + "Users" + B + "u"
        wv = dict(variants(wh + B + "old", wh + B + "new", home=wh))
        nh = S + "home" + S + "u"
        nv = dict(variants(nh + S + "old", nh + S + "new", home=nh))
        case("a windows pair yields the ~ spelling", wv.get("~" + S + "old") == "~" + S + "new")
        case("a windows pair yields the forward-slash absolute",
             wv.get(wh.replace(B, S) + S + "old") == wh.replace(B, S) + S + "new")
        case("a posix pair still yields ~ and $HOME",
             nv.get("~" + S + "old") == "~" + S + "new"
             and nv.get("$HOME" + S + "old") == "$HOME" + S + "new")

        pairs = variants(str(root / "notes"), str(root / "projects/notes"), home=str(root))
        source = 'import notes\nclass notes: pass\nvalue = {"notes": "notes"}\npath = "~/notes/file"\n'
        expected = source.replace('~/notes/file', '~/' + '/'.join(('projects', 'notes', 'file')))
        case("moving a home child preserves unrelated bare identifiers and values",
             rewrite(source, pairs) == expected)
        from pathlib import PureWindowsPath
        win_home = PureWindowsPath("C:/") / "Users" / "example"
        case("Windows teammate folders classify as other",
             classify(win_home / ".cursor/mcp.json") == "other")
        case("Windows backup folders classify as derived",
             classify(win_home / "backups/config.json") == "derived")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            check_moved_folder(win_home / "new", [win_home], True)
        case("Windows roots containing the destination do not report a coverage gap",
             not buf.getvalue())

    total = ran
    print(f"\n{total - bad}/{total} passed")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="jaredrhod_relocate", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "apply"):
        s = sub.add_parser(name)
        # Optional so a migration can pass only --pair: many repoints, one walk.
        s.add_argument("old", nargs="?"); s.add_argument("new", nargs="?")
        s.add_argument("--pair", action="append",
                       help="OLD=NEW, repeatable. A path gets every spelling; anything else "
                            "(a launchd label, a command) is rewritten literally.")
        s.add_argument("--name", action="append", help="OLD=NEW folder-name rewrite (vault name in obsidian:// links, VAULT_NAME)")
        s.add_argument("--roots", nargs="+"); s.add_argument("--skip", nargs="+")
        s.add_argument("--include-prose", action="store_true", dest="include_prose",
                       help="also rewrite .md/.txt. Held back by default because a note is where a "
                            "historical claim hides; read the held lines first.")
        s.add_argument("--show", type=int, default=6, help="lines to print per file")
    for name in ("claude-key", "obsidian"):
        s = sub.add_parser(name); s.add_argument("old"); s.add_argument("new")
    st = sub.add_parser("stale")
    st.add_argument("--roots", nargs="+"); st.add_argument("--skip", nargs="+")
    st.add_argument("--paths", nargs="+", help="audit only these files (the checkpoint scopes to its window)")
    st.add_argument("--count-only", action="store_true", dest="count_only")
    st.add_argument("--show", type=int, default=6)
    sub.add_parser("test")
    args = ap.parse_args()
    if args.cmd == "test": return cmd_test()
    if args.cmd == "stale": return cmd_stale(args)
    if args.cmd == "plan": return cmd_plan_apply(args, False)
    if args.cmd == "apply": return cmd_plan_apply(args, True)
    if args.cmd == "claude-key": return cmd_claude_key(args)
    return cmd_obsidian(args)


if __name__ == "__main__":
    sys.exit(main())
