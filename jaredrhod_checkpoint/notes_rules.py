"""The notes rules: what a healthy note looks like, checked by machine.

THE RULES SHIP INSIDE THE CHECKPOINT, in this file, and nowhere else. A checker that borrows
its rules from a second program has teeth and no rulebook on any machine where that program
is missing, and a second program means a second settings file holding the same notes path,
which is two places for one fact to drift. One folder, one settings file, and a checkpoint
that cannot be copied anywhere without the rules it enforces.

What is code and what is not, deliberately: membership, frontmatter values, resolving links,
index blocks, undeclared files, errata phrasing and second boards are mechanical, so a program
finds them. Whether an index DESCRIPTION still describes its note, and what a fix should SAY,
need judgement and stay with the agent and the human.

Reports only. Nothing here edits a note: every fix is a judgement about wording, and a tool
that rewrites prose unattended is how a set of notes stops being trustworthy.

Every rule reads its convention from the checkpoint's settings rather than assuming one:
`frontmatter_values` is the person's own contract (fields and their legal values), `skip_dirs`
names their frozen history, `daily_dir` their dated notes, `board` their one open-work note,
`root_index` the root's index when it is not named after the folder.
"""

import os
import re
from collections import defaultdict
from pathlib import Path

# Prose that tells the story of a change rather than stating what is true now. The daily notes
# are where that story belongs; a current note carrying it is bloat.
# KEEP THE WHY, DROP THE WAS: the reasoning that justifies a rule stays, a "deliberately NOT x"
# guardrail stays, and a line narrating what the note said before it goes.
ERRATA = [
    (r"(?i)\bit used to (say|read|open|call)\b", "narrates what the note previously said"),
    # Deliberately NOT a bare "read/said" form: that also catches prose describing what some OTHER
    # thing reported at an earlier time, which is a fact about the world rather than the note
    # narrating itself. The self-referential forms below carry the real signal.
    (r"(?i)\bthis (note|line|item|section) (used to|previously)\b", "narrates its own past"),
    (r"(?i)\*\*?was:\*\*?", "a Was: block is the old version kept beside the new one"),
    (r"(?i)\boriginal (finding|text|loops|scope|evaluation) follows\b", "keeps the superseded copy inline"),
    (r"(?i)\bsuperseded,? kept for the record\b", "keeps the superseded copy inline"),
    (r"(?i)\bkept for the record\b", "usually introduces a superseded copy"),
    (r"(?i)\bcorrected \d{4}-\d{2}-\d{2}\b", "an errata stamp; the daily note already holds it"),
    (r"(?i)\bthis item claimed\b", "narrates a past wrong claim"),
]


def _expand(value) -> Path:
    return Path(os.path.expanduser(str(value)))


def _read(p: Path) -> str:
    """Every note is read as UTF-8 with a BOM tolerated, on every operating system. The
    platform default codec is not that: on Windows it is a legacy code page, under which a
    UTF-8 note reads as mojibake, its links stop matching their filenames and its
    frontmatter values stop matching the contract."""
    return p.read_text(encoding="utf-8-sig", errors="replace")


def daily_path(cfg, root: Path):
    """Where the dated notes live. A bare name nests under the notes root; an absolute or
    `~/...` value is taken as given -- both are documented shapes of the checkpoint's own
    `daily_dir`. Empty means there is no dated-notes folder to treat specially."""
    raw = str(cfg.get("daily_dir") or "").strip()
    if not raw:
        return None
    p = _expand(raw)
    return p if p.is_absolute() else root / raw


def _under(p: Path, folder) -> bool:
    if folder is None:
        return False
    try:
        p.relative_to(folder)
        return True
    except ValueError:
        return False


def skipped(cfg, p: Path, root: Path) -> bool:
    """`skip_dirs` names the person's frozen history and anything else the rules must not read.
    A hidden folder (any path component starting with a dot) is always skipped: that is where a
    notes app, a version-control tool or a trash keeps its own files, and none of it is a note.
    An entry matches the same way the checkpoint's own walker matches it: as a folder name or a
    nested path, written with either separator, anywhere in the note's path."""
    rel = p.relative_to(root)
    if any(part.startswith(".") for part in rel.parts):
        return True
    posix = rel.as_posix()
    for s in cfg.get("skip_dirs") or []:
        s = str(s).replace("\\", "/").strip("/")
        if not s or s.startswith("REPLACE_ME"):
            continue
        if posix == s or posix.startswith(s + "/") or ("/" + s + "/") in ("/" + posix):
            return True
    return False


def notes(cfg, root: Path, include_daily=True):
    daily = daily_path(cfg, root)
    for p in sorted(root.rglob("*.md")):
        if skipped(cfg, p, root):
            continue
        if not include_daily and _under(p, daily):
            continue
        yield p


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None
    # Same-line whitespace only: an empty property (`status:` with nothing after it, the way
    # a notes app writes one) must read as empty, never as the next line's text.
    return dict(re.findall(r"^([a-zA-Z_]+):[ \t]*(.*)$", m.group(1), re.M))


def _blank_quoted(text):
    """Fenced blocks, code spans and quoted spans blanked, line numbers preserved. A note
    QUOTING a phrase is teaching a rule, not breaking it. BLANK, NEVER DELETE: shortening the
    text moves every offset past the span, and the reported line number moves with it."""
    blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))
    text = re.sub(r"```.*?```", blank, text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", blank, text)
    text = re.sub(r"\"[^\"\n]{0,200}\"", blank, text)
    text = re.sub(r"\*[^*\n]{0,200}\*", blank, text)
    return text


# --------------------------------------------------------------------------- the audits

def audit_errata(cfg, root):
    """The bloat audit. Not a sweep: a list, so notes get cleaned as they are touched for other
    reasons rather than in one doomed pass."""
    hits = []
    for p in notes(cfg, root, include_daily=False):
        text = _blank_quoted(_read(p))
        for pat, why in ERRATA:
            for m in re.finditer(pat, text):
                line = text[:m.start()].count("\n") + 1
                hits.append((p.relative_to(root), line, m.group(0)[:40], why))
                break
    return hits


def contract(cfg):
    """The person's frontmatter contract, or None when they have not declared one.

    NONE MEANS OFF, NOT EMPTY. A downloader whose notes carry no frontmatter has not broken a
    rule they never adopted, and a wall of "no frontmatter block" on day one is the finding
    nobody actions -- which teaches its reader to skim, and skimming is what makes the real
    findings invisible. The setup writes the contract from the notes it planted; a person can
    edit it, empty it, or add fields at any time."""
    allowed = cfg.get("frontmatter_values")
    if not isinstance(allowed, dict) or not allowed:
        return None
    return allowed


def audit_frontmatter(cfg, root):
    allowed = contract(cfg)
    if allowed is None:
        return None                      # the runner reports the audit as off
    bad = []
    for p in notes(cfg, root):
        fm = frontmatter(_read(p))
        rel = p.relative_to(root)
        if fm is None:
            bad.append((rel, "no frontmatter block"))
            continue
        for field, values in allowed.items():
            got = (fm.get(field) or "").strip().strip('"')
            if not got:
                bad.append((rel, "missing '{}'".format(field)))
            elif values and got not in values:
                bad.append((rel, "{} = '{}' is not an allowed value".format(field, got)))
    return bad


def audit_links(cfg, root):
    # Daily notes are excluded on purpose: they are frozen history, so a link that pointed at a
    # note which has since been renamed or archived is an accurate record of that day, not a
    # defect. Including them buries the few actionable findings under hundreds that are not.
    names = {p.stem for p in notes(cfg, root)}
    # An archived note is still a legitimate link target, and so is any file the notes app
    # can embed or link by name: an image, a PDF, a note written with its extension.
    daily = daily_path(cfg, root)
    scan = [root] + ([daily] if daily is not None and daily.is_dir() and not _under(daily, root) else [])
    for top in scan:
        for p in top.rglob("*"):
            if p.is_file():
                names.add(p.name)
                if p.suffix == ".md":
                    names.add(p.stem)
    names_lower = {n.lower() for n in names}
    dangling = []
    for p in notes(cfg, root, include_daily=False):
        text = _read(p)
        # A wikilink inside a code span or fenced block is an EXAMPLE, not a link.
        blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))
        text = re.sub(r"```.*?```", blank, text, flags=re.S)
        text = re.sub(r"`[^`\n]*`", blank, text)
        for m in re.finditer(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]", text):
            target = m.group(1).strip()
            # An ESCAPED pipe is correct syntax inside a markdown table (`[[Note\|alias]]`),
            # and the capture keeps the trailing backslash. No real note name ends in one.
            if target.endswith("\\"):
                target = target[:-1].strip()
            base = target.split("/")[-1].lower()
            if base.endswith(".md"):
                base = base[:-3]
            # CASE-INSENSITIVE, because the notes app is. A checker stricter than the tool it
            # audits does not find defects, it invents them.
            if base and base not in names_lower:
                line = text[:m.start()].count("\n") + 1
                dangling.append((p.relative_to(root), line, target))
    return dangling


def audit_index_membership(cfg, root):
    """A folder with an index note must name every note beside it. Membership is mechanical;
    whether the DESCRIPTION is still accurate is not, and stays a human's job."""
    missing = []
    for folder in sorted({p.parent for p in notes(cfg, root, include_daily=False)}):
        idx = folder / (folder.name + ".md")
        if not idx.exists():
            continue
        text = _read(idx)
        for p in sorted(folder.glob("*.md")):
            if p == idx or skipped(cfg, p, root):
                continue
            if p.stem not in text:
                missing.append((idx.relative_to(root), p.stem))
    return missing


def audit_undeclared_files(cfg, root):
    """A non-markdown file is invisible in the notes app's explorer, so it exists to a reader
    only if an index names it. Reported BY FOLDER, not by file: a pure-data subfolder earns one
    entry in the nearest parent index, so per-file reporting turns 8 real findings into 946."""
    by_folder = defaultdict(list)
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix == ".md" or skipped(cfg, p, root):
            continue
        if p.name == ".DS_Store" or p.name.startswith("."):
            continue
        by_folder[p.parent].append(p.name)

    out = []
    for folder, files in sorted(by_folder.items()):
        # Declared if ANY index from here up to the notes root names this folder or a file in it.
        declared = False
        cur = folder
        while cur >= root and not declared:
            idx = cur / (cur.name + ".md")
            if cur == root:
                # The root's index, when it is not named after the folder like every other index.
                idx = root / (cfg.get("root_index") or (root.name + ".md"))
            if idx.exists():
                text = _read(idx)
                if folder.name in text or any(f in text for f in files):
                    declared = True
            if cur == root:
                break
            cur = cur.parent
        if not declared:
            out.append((folder.relative_to(root), "{} file(s)".format(len(files))))
    return out


# A CLOCK TIME IN A SESSION HEADING, matched loosely on purpose: 12- and 24-hour, bare-hour
# (`2 AM`) as well as `9:57 AM`, with or without a zone after it.
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*[AaPp]\.?[Mm]\b")

# A CONTINUATION IS NOT A NEW SESSION: it gets no index bullet of its own and is not a duplicate.
_CONTINUATION = re.compile(r"\(continued|\bcont\.|\bcontinuation\b", re.I)


def audit_daily_notes(cfg, root):
    """Every dated note opens with an index block, one bullet per session."""
    daily = daily_path(cfg, root)
    bad = []
    if daily is None or not daily.is_dir():
        return bad
    for p in sorted(daily.rglob("*.md")):
        if not re.match(r"^\d{4}-\d{2}-\d{2}\.md$", p.name):
            continue
        text = _read(p)
        # The dated folder may sit outside the notes root (an absolute `daily_dir`); a
        # finding then names the note by its own path rather than one it has no relation to.
        rel = p.relative_to(root) if _under(p, root) else p
        if "## Index" not in text:
            bad.append((rel, "no '## Index' block"))
            continue
        idx = text.split("## Index", 1)[1].split("\n## ", 1)[0]
        bullets = len(re.findall(r"^- ", idx, re.M))
        heads = [h for h in re.findall(r"^## (Session [^\n]*)$", text, re.M)
                 if not _CONTINUATION.search(h)]
        sessions = len(heads)
        if sessions and bullets < sessions:
            bad.append((rel, "{} session headings but {} index bullets".format(sessions, bullets)))
        nums = [re.match(r"Session (\d+)", h).group(1) for h in heads if re.match(r"Session (\d+)", h)]
        dupes = ["Session " + n for n in set(nums) if nums.count(n) > 1]
        if dupes:
            bad.append((rel, "duplicate session headings: {}".format(", ".join(sorted(set(dupes))))))
        # A SESSION HEADING WITH NO CLOCK TIME, and ONLY where the note's other sessions carry
        # one. Self-calibrating rather than imposed: a note where nothing is timed is an older
        # format, not a defect, and the check fires only when a note CONTRADICTS ITS OWN PATTERN.
        timed = [h for h in heads if _CLOCK.search(h)]
        if timed and len(timed) < len(heads):
            missing = [h for h in heads if not _CLOCK.search(h)]
            bad.append((rel, "{} session heading(s) carry no time while {} do: {}".format(
                len(missing), len(timed),
                "; ".join(m[:44] for m in missing[:3]))))
    return bad


HISTORY_SELF_MARK = "<!-- sweep: history -->"


def audit_status_lies(cfg, root):
    """A note whose body says the work is finished while its frontmatter still says `active`.
    `status:` is the cheapest signal that a note is a RECORD rather than a live pointer, and a
    path sweep reads it: `completed` or `archived` means leave the note alone. Deliberately
    narrow: only `type: plan`, only a DONE-shaped HEADING, never body prose."""
    done = re.compile(r"^#{1,3} .*\b(DONE|SHIPPED|COMPLETE|COMPLETED|CLOSED|FINISHED)\b", re.M)
    bad = []
    for p in notes(cfg, root, include_daily=False):
        text = _read(p)
        fm = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
        if not fm:
            continue
        head = fm.group(1)
        if not re.search(r"^type:\s*plan\s*$", head, re.M):
            continue
        if not re.search(r"^status:\s*active\s*$", head, re.M):
            continue
        if HISTORY_SELF_MARK in text[:4096]:
            continue                      # it already declares itself a record
        m = done.search(text)
        if m:
            line = text[: m.start()].count("\n") + 1
            bad.append((p.relative_to(root), line, m.group(0).strip()[:60],
                        "a plan marked active with a finished heading; a sweep reads it as live"))
    return bad


OPEN_HEADING = re.compile(
    r"^#{2,4} +(open|still open|open items?|open on|outstanding|owed|todo|waiting on)\b.*$",
    re.M | re.I)


def _blank_fences(text):
    """The same text with every fenced code block blanked, line numbers preserved. A tutorial
    showing a template inside a fence is teaching a format, not keeping a board."""
    out, fenced = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            out.append("")
            continue
        out.append("" if fenced else line)
    return "\n".join(out)


def _board_path(cfg, root):
    raw = str(cfg.get("board") or "").strip()
    if not raw:
        return None
    p = _expand(raw)
    p = p if p.is_absolute() else root / raw
    try:
        return p.resolve()
    except OSError:
        return p


def audit_second_boards(cfg, root):
    """A note keeping its OWN list of open work: a second board with nobody maintaining it.
    The real board has a remove-when-done rule and a checkpoint that refuses a ticked box left
    behind; a list inside some other note has neither. Two findings of different weight: a
    TICKED BOX under an open-work heading is a defect; the section merely existing is reported
    without being called one, because plenty of build notes legitimately describe what is open.
    THE LIMIT, stated: a bullet with no checkbox, claiming a condition an event outside the note
    has falsified, is unreachable by any text rule."""
    return [row for row, ticked in _open_sections(cfg, root) if ticked]


def audit_open_lists(cfg, root):
    """The lighter weight: a note that merely keeps a list of open work. Counted so the number
    is visible and drivable, never a failure on its own -- plenty of build notes legitimately
    describe what is still open, and whether such a list was revisited is the checkpoint's own
    open-list check to judge. Only the ticked box above is the defect."""
    return [row for row, ticked in _open_sections(cfg, root) if not ticked]


def _open_sections(cfg, root):
    board = _board_path(cfg, root)
    rows = []
    for p in notes(cfg, root, include_daily=False):
        rel = p.relative_to(root)
        if board is not None:
            try:
                if p.resolve() == board:
                    continue               # the real board is allowed to be the board
            except OSError:
                pass
        text = _blank_fences(_read(p))
        for m in OPEN_HEADING.finditer(text):
            start = m.end()
            nxt = re.search(r"^#{1,4} ", text[start:], re.M)
            body = text[start:start + (nxt.start() if nxt else len(text) - start)]
            line = text[: m.start()].count("\n") + 1
            ticked = re.findall(r"^\s*[-*] +\[x\] +(.{0,50})", body, re.M | re.I)
            if ticked:
                rows.append(((rel, line, m.group(0).strip()[:44],
                              "a TICKED box under an open-work heading -- the board refuses "
                              "exactly this; move it to the record or delete it"), True))
            elif re.search(r"^\s*[-*] +\S", body, re.M):
                rows.append(((rel, line, m.group(0).strip()[:44],
                              "keeps its own open-work list; open work belongs on the board, "
                              "where finished items are removed and a checkpoint enforces it"), False))
    return rows


# `lists` is the one audit that never fails a verify: it is a count to drive down, not a
# defect, and the checkpoint's own open-list check judges whether a list was revisited.
INFORMATIONAL = ("lists",)

AUDITS = [
    ("errata", "notes carrying their own change history (keep the why, drop the was)", audit_errata),
    ("boards", "ticked boxes under an open-work heading (the board refuses exactly this)", audit_second_boards),
    ("lists", "notes keeping their own open-work list (counted, never failed; the board is where it belongs)", audit_open_lists),
    ("frontmatter", "missing or invalid frontmatter", audit_frontmatter),
    ("links", "wikilinks with no matching note", audit_links),
    ("index", "notes their folder index does not name", audit_index_membership),
    ("files", "non-markdown files no index declares", audit_undeclared_files),
    ("daily", "daily notes with a broken index block", audit_daily_notes),
    ("status", "plans marked active that read as finished (a sweep will rewrite them)", audit_status_lies),
]

OFF = "off (no `frontmatter_values` contract in settings; the setup writes one, or add your own)"


def run(cfg, root: Path, only=None, paths=None):
    """Every audit (or one), optionally restricted to `paths` (root-relative or absolute) --
    which is how the checkpoint asks about the window since its last marker. Returns a list of
    (key, label, rows) where rows is None for an audit that is switched off."""
    root = Path(root)
    results = []
    keys = [k for k, _l, _f in AUDITS]
    if only and only not in keys:
        raise ValueError("no audit named '{}'; the audits are: {}".format(only, ", ".join(keys)))
    want = None
    if paths:
        # Compared as root-relative POSIX text on every operating system, so a path handed
        # in with either separator, absolute or relative, matches the finding it names.
        want = set()
        for x in paths:
            p = _expand(x)
            if p.is_absolute():
                try:
                    p = p.relative_to(root)
                except ValueError:
                    pass
            want.add(Path(str(p).replace("\\", "/")).as_posix())
    for key, label, fn in AUDITS:
        if only and only != key:
            continue
        rows = fn(cfg, root)
        if rows is not None and want is not None:
            rows = [r for r in rows if _names(key, r) & want]
        results.append((key, label, rows))
    return results


def _names(key, row):
    """Every path a finding is ABOUT, as root-relative POSIX text. An index finding is about
    two notes: the index that omits, and the note omitted -- the one a window most often
    touched, since creating a note is the usual way this rule gets broken."""
    first = row[0] if isinstance(row, tuple) else row
    out = {Path(str(first)).as_posix()}
    if key == "index" and isinstance(row, tuple) and len(row) >= 2:
        out.add((Path(str(first)).parent / (str(row[1]) + ".md")).as_posix())
    return out


def failed(text) -> bool:
    """Does a rendered report carry a finding that fails a verify? Every audit but the
    informational ones counts."""
    for m in re.finditer(r"^=== (\w+): ([1-9]\d*)", text, re.M):
        if m.group(1) not in INFORMATIONAL:
            return True
    return False


def counts(cfg, root: Path):
    """key -> count over the whole notes folder; an audit that is off is left out."""
    return {key: len(rows) for key, _label, rows in run(cfg, root) if rows is not None}


def render(results, limit=25):
    """The report, in the format the checkpoint's verify has always parsed: one `=== key: N`
    line per audit and the findings beneath it. Returns (total, text)."""
    total, lines = 0, []
    for key, label, rows in results:
        if rows is None:
            lines.append("\n=== {}: {}".format(key, OFF))
            continue
        total += len(rows)
        lines.append("\n=== {}: {} ({})".format(key, len(rows), label))
        for r in rows[:limit]:
            lines.append("   " + "  ".join(str(x) for x in (r if isinstance(r, tuple) else (r,))))
        if len(rows) > limit:
            lines.append("   ... and {} more (raise --limit to see them)".format(len(rows) - limit))
    # THE SENTENCE MUST MATCH THE BEHAVIOUR. It used to say "this reports only" unconditionally,
    # while every audit outside INFORMATIONAL sets ok=False and blocks the close. A reader who
    # believes the line goes looking for the real blocker somewhere else -- and the printed
    # message is the only part most people read, so a message that lies costs more than a
    # missing one.
    blocking = sorted({key for key, _label, rows in results
                       if rows and key not in INFORMATIONAL})
    if blocking:
        lines.append("\n{} findings. Every fix is a wording judgement and stays a human's -- but"
                     "\n{} BLOCKS the close until it reads zero."
                     .format(total, ", ".join(blocking)))
    else:
        lines.append("\n{} findings. This reports only; every fix is a wording judgement and "
                     "stays a human's.".format(total))
    return total, "\n".join(lines)
