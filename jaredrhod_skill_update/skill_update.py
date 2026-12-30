#!/usr/bin/env python3
"""Update installed skills from the repository they were published to.

THE REPOSITORY IS THE MANIFEST. This program carries no list of skills and never will.
Whatever folders are in the repo are the published skills, so publishing a new one makes it
available here with no change to this file, ever. A list would have to be edited on every
machine every time anything shipped, which is the failure this exists to remove.

THREE STATES, and every run reports all three:

  CHANGED             installed here, and the published copy is newer
  NEW AND AVAILABLE   published, not installed here
  WITHDRAWN           installed here, was published once, and is not published now

THREE RESTRICTIONS, and all three are refusals rather than intentions:

  1. It touches only folders whose name matches one in the repo. Skills you wrote yourself
     are invisible to it -- never updated, never reported, never counted.
  2. It never overwrites a live `*_settings.json`. Those hold your own values and are not
     published, so the repo cannot contain one; the guard below refuses to write one anyway,
     because a boundary that depends on the sender behaving is not a boundary.
  3. It removes only the published skills you explicitly name, after their own uninstall succeeds (or you explicitly override a failed undo with --force). Withdrawn skills stay where they are. A file dropped
     from a published skill is reported and left where it is. Removal is explicit through the remove verb.

GIT FIRST, ARCHIVE ONLY AS A FALLBACK. A fetch carries the history, so this can tell you
which published version you are on and exactly what changed before you apply anything. An
archive is a single snapshot: it can still say a skill differs, but it cannot say what
differs or tell an old copy apart from one you edited. Both work; only one can explain
itself.

IT UPDATES ITSELF WITH NO SPECIAL HANDLING, deliberately. Python reads and compiles this
entire file before executing a line, so replacing it on disk under a running process is
harmless -- the run in progress finishes on the code it started with, and the next run is
the new version. Do not add a self-copy or a re-exec to "protect" it: copying a running
program somewhere else to survive its own update is a pattern antivirus engines score as
malicious, and it buys nothing a compiled-first language has not already given.

THE MIRROR HAS NO WORKING TREE, which is a correctness requirement rather than a saving.
Files are read straight out of the object store, so no checkout filter ever runs on them --
notably the line-ending conversion that is on by default on Windows, which would rewrite
every file as it landed and make every skill read as modified forever after.
"""

import hashlib
import ast
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
SETTINGS_NAME = "jaredrhod_skill_update_settings.json"
EXAMPLE_NAME = "jaredrhod_skill_update_settings.example.json"

# Folders and files that are never part of a skill's published surface, so they are neither
# compared nor reported as leftovers. Caches and editor droppings are noise; `.git` is here
# because a downloader may keep their own skills folder under version control.
NOISE_DIRS = {".git", "__pycache__", ".venv", "node_modules", ".pytest_cache", ".mypy_cache"}
NOISE_FILES = {".DS_Store", "Thumbs.db"}

# Names Windows refuses to create, whatever extension follows them. A repo carrying one
# would install fine everywhere else and fail on exactly one operating system.
WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} \
    | {"lpt%d" % i for i in range(1, 10)}

EXIT_OK, EXIT_FAILED, EXIT_UNWIRED, EXIT_REFUSED = 0, 1, 2, 3


# --------------------------------------------------------------------------- settings

def settings_path():
    return Path(os.environ.get("SKILL_LIVE_DIR") or HERE) / SETTINGS_NAME


def settings():
    """This install's settings.

    A FRESH DOWNLOAD HAS ONLY THE EXAMPLE, because the live file is never published. Falling
    back to it means the first command anyone types WORKS -- reporting that nothing is wired
    yet -- instead of dying on a missing file before it can say so. Copying the example to
    the live name is how you start; nothing here ever writes to the example itself."""
    f = settings_path()
    if not f.is_file():
        example = f.with_name(EXAMPLE_NAME)
        if example.is_file():
            f = example
        else:
            print("skill-update: no settings at {}, and the example is missing too.\n"
                  "Restore the folder from the download.".format(f), file=sys.stderr)
            return {}
    try:
        return json.loads(f.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        print("skill-update: the settings file {} is not valid JSON ({}).\n"
              "Fix it, then run this again.".format(f, e), file=sys.stderr)
        return {}


def val(cfg, key, default=None):
    v = cfg.get(key, default)
    if isinstance(v, str) and v.strip().upper().startswith("REPLACE_ME"):
        return default
    if isinstance(v, str):
        v = v.strip()
    return default if v in (None, "") else v


def expand(p):
    return Path(os.path.expanduser(str(p))).resolve() if p else None


def data_dir(cfg):
    """Where the mirror, the backups and the record of what was published live.

    Never inside the skill folder: a skill folder holds the skill, and `remove` deletes that
    folder whole."""
    env = os.environ.get("SKILL_UPDATE_DATA_DIR")
    if env:
        d = Path(os.path.expanduser(env))
    elif val(cfg, "data_dir"):
        d = Path(os.path.expanduser(val(cfg, "data_dir")))
    else:
        sysname = platform.system()
        if sysname == "Darwin":
            base = Path.home() / "Library" / "Application Support"
        elif sysname == "Windows":
            base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        else:
            base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        d = base / "skill-update"
    d.mkdir(parents=True, exist_ok=True)
    return d


def skills_root(cfg):
    default = "~/.agents/skills" if cfg.get("harness") == "codex" else "~/.claude/skills"
    return Path(os.path.expanduser(val(cfg, "skills_root", default)))


# --------------------------------------------------------------------------- identity of a file

def blob_sha(data):
    """The identity git itself gives this content.

    Using git's own hash rather than a hash of our own is what lets a local file be compared
    against a published one without ever unpacking the published one: the repository already
    lists these, so a whole skill can be checked with one listing and no file reads."""
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def is_noise(rel):
    parts = PurePosixPath(rel).parts
    return any(p in NOISE_DIRS for p in parts[:-1]) or parts[-1] in NOISE_FILES


def is_live_settings(rel):
    """A settings file holding somebody's own values, as opposed to the published template."""
    name = PurePosixPath(rel).name
    return name.endswith("_settings.json") and not name.endswith("_settings.example.json")


def safe_relpath(rel):
    """Is this a path a repository may write inside a skill folder?

    Remote content decides these names, so every one of them is checked rather than trusted.
    A traversal, an absolute path, or a Windows drive or stream marker is refused here, and
    the caller confirms the resolved destination is still inside the folder afterwards --
    two checks, because one string test has never been enough."""
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    p = PurePosixPath(rel)
    if p.is_absolute():
        return False
    for part in p.parts:
        if part in ("", ".", ".."):
            return False
        if ":" in part:
            return False
        if part.split(".")[0].lower() in WINDOWS_RESERVED:
            return False
    return True


def local_tree(folder):
    """Every real file in an installed skill, as {relative path: (executable, blob sha)}."""
    out = {}
    if not folder.is_dir():
        return out
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(folder).as_posix()
        if is_noise(rel):
            continue
        try:
            data = p.read_bytes()
        except OSError:
            continue
        ex = bool(p.stat().st_mode & stat.S_IXUSR)
        out[rel] = (ex, blob_sha(data))
    return out


# --------------------------------------------------------------------------- git

def git_env():
    """A git that fails instead of waiting.

    Without this, a repository needing credentials stops on a username prompt nobody is
    there to answer, and the command hangs until something kills it."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    # A credential helper with a window of its own ignores the terminal setting above and
    # opens a dialog instead, which on an unattended run is a box nobody is there to close.
    env["GCM_INTERACTIVE"] = "never"
    return env


# Asking for credentials in any form is refused rather than waited on: a fetch that cannot
# authenticate should fail in seconds with something to read, not hang until it is killed.
GIT_QUIET_CREDS = ["-c", "credential.interactive=false"]
# Paths are printed as they are. Left to its default, git wraps any name outside plain ASCII in
# quotes and octal escapes, and a quoted path reads here as a file of some other skill.
GIT_PLAIN_PATHS = ["-c", "core.quotePath=false"]


def have_git():
    try:
        if sys.platform == "darwin" and shutil.which("git") == "/usr/bin/git":
            # Apple's placeholder: with no developer tools installed, running it opens a dialog
            # offering to install them, on every single check. Ask the system first.
            if subprocess.run(["xcode-select", "-p"], capture_output=True, timeout=20).returncode != 0:
                return False
        r = subprocess.run(["git", "--version"], capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def git(args, cwd=None, timeout=120, text=True):
    # git writes paths and commit subjects in UTF-8 whatever this machine's own code page is, so
    # its output is read as UTF-8. Read with the platform default, one accented capital in a
    # commit subject ends the read on Windows and the command dies half-way through its report.
    how = {"encoding": "utf-8", "errors": "replace"} if text else {}
    try:
        return subprocess.run(["git"] + GIT_QUIET_CREDS + GIT_PLAIN_PATHS + list(args),
                              cwd=str(cwd) if cwd else None,
                              env=git_env(), capture_output=True, timeout=timeout, **how)
    except subprocess.TimeoutExpired:
        raise Fetched.Error("git {} took longer than {}s and was stopped".format(args[0], timeout))
    except OSError as e:
        raise Fetched.Error("git could not be run: {}".format(e))


# --------------------------------------------------------------------------- what is published

class Fetched(object):
    """What the repository currently publishes, and what it can tell you about history.

    Two backends answer the same questions. The git one can also say which published version
    a local copy is, and what changed since; the archive one says plainly that it cannot."""

    class Error(Exception):
        pass

    def __init__(self, kind, entries, head="", mirror=None, root=None, note=""):
        self.kind = kind                 # "git" or "archive"
        self.entries = entries           # {skill: {relpath: (executable, sha)}}
        self.head = head
        self.mirror = mirror             # bare repository, git backend
        self.root = root                 # extracted folder, archive backend
        self.note = note

    @property
    def names(self):
        return sorted(self.entries)

    def read(self, skill, rel):
        if self.kind == "git":
            sha = self.entries[skill][rel][1]
            r = git(["cat-file", "blob", sha], cwd=self.mirror, text=False)
            if r.returncode != 0:
                raise Fetched.Error("could not read {}/{} out of the mirror".format(skill, rel))
            return r.stdout
        return (self.root / skill / rel).read_bytes()

    # ---- history, which only the git backend has

    def version_of(self, skill, local, window):
        """Which published version this installed copy IS, as (sha, how many behind).

        A version matches when every file it publishes is present locally and byte for byte
        identical. Extra local files are ignored on purpose: your own settings file lives in
        that folder and is nobody else's business.

        None means no published version matches -- the copy has been edited, or it is older
        than the window searched. Those two are not distinguished, and the caller says so."""
        if self.kind != "git" or skill not in self.entries:
            return None
        r = git(["log", "--format=%H", "-n", str(window), self.head, "--", skill + "/"],
                cwd=self.mirror)
        if r.returncode != 0:
            return None
        shas = [s.strip() for s in r.stdout.splitlines() if s.strip()]
        for i, sha in enumerate(shas):
            tree = self._tree_at(sha, skill)
            if tree is None:
                continue
            # An empty tree is the commit that withdrew the skill: it matches nothing, never everything.
            if tree and all(rel in local and local[rel][1] == s for rel, (_, s) in tree.items()):
                return sha, i
        return None

    def _tree_at(self, sha, skill):
        r = git(["ls-tree", "-r", sha, "--", skill + "/"], cwd=self.mirror)
        if r.returncode != 0:
            return None
        out = {}
        for mode, kind, blob, rel in _ls_tree_lines(r.stdout):
            if kind != "blob":
                return None                       # a submodule; not comparable
            out[rel[len(skill) + 1:]] = (mode == "100755", blob)
        return out

    def changelog(self, skill, since, limit=20):
        if self.kind != "git" or not since:
            return []
        r = git(["log", "--format=%h  %s", "-n", str(limit),
                 "{}..{}".format(since, self.head), "--", skill + "/"], cwd=self.mirror)
        if r.returncode != 0:
            return []
        return [l.rstrip() for l in r.stdout.splitlines() if l.strip()]


def _ls_tree_lines(out):
    for line in out.splitlines():
        if not line.strip():
            continue
        meta, _, rel = line.partition("\t")
        bits = meta.split()
        if len(bits) < 3 or not rel:
            continue
        yield bits[0], bits[1], bits[2], rel


def _group(pairs):
    """Flat repository paths into {top-level folder: {path inside it: value}}.

    Files at the repository root belong to no skill and are dropped: an index page or a
    licence beside the folders is not something anybody installs."""
    out = {}
    for rel, value in pairs:
        p = PurePosixPath(rel)
        if len(p.parts) < 2:
            continue
        out.setdefault(p.parts[0], {})["/".join(p.parts[1:])] = value
    return out


def fetch_git(cfg, url, branch, timeout):
    """Bring the mirror up to date and read what it holds."""
    mirror = data_dir(cfg) / "mirror.git"
    if mirror.is_dir():
        r = git(["remote", "get-url", "origin"], cwd=mirror)
        if r.returncode != 0 or r.stdout.strip() != url:
            rmtree(mirror)                        # pointed somewhere else now; start clean
    if not mirror.is_dir():
        r = git(["clone", "--mirror", "--quiet", url, str(mirror)], timeout=timeout)
        if r.returncode != 0:
            raise Fetched.Error("could not clone {}:\n  {}".format(url, _tail(r)))
    else:
        r = git(["fetch", "--prune", "--quiet", "origin"], cwd=mirror, timeout=timeout)
        if r.returncode != 0:
            raise Fetched.Error("could not fetch from {}:\n  {}".format(url, _tail(r)))

    ref = "refs/heads/" + branch
    r = git(["rev-parse", "--verify", "--quiet", ref], cwd=mirror)
    if r.returncode != 0 or not r.stdout.strip():
        avail = git(["for-each-ref", "--format=%(refname:short)", "refs/heads"], cwd=mirror)
        names = ", ".join(avail.stdout.split()) or "none"
        raise Fetched.Error("the repository has no branch called '{}' (it has: {})"
                            .format(branch, names))
    head = r.stdout.strip()

    r = git(["ls-tree", "-r", head], cwd=mirror)
    if r.returncode != 0:
        raise Fetched.Error("could not list the repository contents:\n  " + _tail(r))
    pairs = []
    for mode, kind, blob, rel in _ls_tree_lines(r.stdout):
        if kind != "blob":
            continue                              # submodule; nothing to install
        pairs.append((rel, (mode == "100755", blob)))
    return Fetched("git", _group(pairs), head=head, mirror=mirror)


def fetch_archive(cfg, url, timeout):
    """The fallback for a machine with no git: one snapshot, no history."""
    snapshot = tempfile.TemporaryDirectory(prefix="archive-", dir=str(data_dir(cfg)))
    d = Path(snapshot.name)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "skill-update"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read()
    except urllib.error.HTTPError as e:
        extra = ("\n  A private repository cannot be downloaded this way. Install git, "
                 "which can authenticate." if e.code in (401, 403, 404) else "")
        raise Fetched.Error("the download failed: HTTP {} from {}{}".format(e.code, url, extra))
    except Exception as e:
        raise Fetched.Error("the download failed: {}".format(e))

    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tf:
            safe_extract(tf, d)
    except tarfile.TarError as e:
        raise Fetched.Error("the download is not a readable archive: {}".format(e))

    # A source archive wraps everything in one folder named for the commit. Step through it
    # when that is what is there, and work in place when it is not.
    inner = [p for p in d.iterdir() if p.is_dir()]
    root = inner[0] if len(inner) == 1 and not any(p.is_file() for p in d.iterdir()) else d

    pairs = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(root).as_posix()
        if is_noise(rel):
            continue
        data = p.read_bytes()
        pairs.append((rel, (bool(p.stat().st_mode & stat.S_IXUSR), blob_sha(data))))
    result = Fetched("archive", _group(pairs), root=root,
                   note="git is not installed, so this is a snapshot with no history: it can "
                        "say a skill differs, but not what changed, and not whether your copy "
                        "is an older one or one you edited.")
    # A loaded snapshot stays private to its reader until that reader releases it.
    result._snapshot = snapshot
    return result


def safe_extract(tf, dest):
    """Unpack an archive that came off the network, refusing anything that aims outside.

    An archive can name any path it likes, including one climbing out of the folder it is
    being unpacked into. Every member is checked, and the resolved destination is confirmed
    to still be inside -- the string test and the resolved test both, because a symlink
    planted first can turn an innocent-looking second path into an escape."""
    dest = dest.resolve()
    for m in tf.getmembers():
        if m.issym() or m.islnk() or m.isdev() or m.isfifo():
            continue                              # nothing installable, and a known escape
        if not (m.isfile() or m.isdir()):
            continue
        rel = m.name
        while rel.startswith("./"):
            rel = rel[2:]                     # a leading `./` is decoration, not a step
        # THE SAME PATH LAW BOTH ROUTES ANSWER TO, and it is one function on purpose: a
        # second copy of this rule is a second place for it to be subtly weaker, and the
        # weaker one is whichever nobody is looking at.
        if not safe_relpath(rel):
            raise Fetched.Error("the archive contains an unsafe path: {}".format(m.name))
        target = (dest / rel).resolve()
        if target != dest and dest not in target.parents:
            raise Fetched.Error("the archive contains a path aiming outside: {}".format(m.name))
        if m.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        src = tf.extractfile(m)
        if src is None:
            continue
        with open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        if m.mode & 0o111:
            target.chmod(target.stat().st_mode | 0o755)


def derive_archive_url(repo_url, branch):
    """The download address for a repository, where that can be worked out from its address.

    Only the one hosting shape is derived, because guessing at others produces a confident
    wrong address and a download that fails for a reason nobody can read. Anything else sets
    `archive_url` by hand."""
    # Both address forms in one pass, with the host named once. Splitting the user prefix
    # from the host also keeps this from reading as an email address to anything scanning
    # source for them, which the ssh form otherwise does.
    m = re.match(r"^(?:https://|git@)github\.com[/:]([^/]+)/([^/]+?)(?:\.git)?/?$",
                 (repo_url or "").strip())
    if not m:
        return ""
    return "https://codeload.github.com/{}/{}/tar.gz/refs/heads/{}".format(
        m.group(1), m.group(2), branch)


def _tail(r, n=4):
    blob = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
    return "\n  ".join(blob.splitlines()[-n:]) or "no output"


def rmtree(p):
    """Remove a folder, including the read-only files a git object store is full of.

    Windows refuses to delete a read-only file, and a mirror is almost entirely read-only
    files, so the plain call fails there on every single attempt."""
    def clear(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(str(p), onexc=clear)      # the older name warns from this version on
    else:
        shutil.rmtree(str(p), onerror=clear)


# --------------------------------------------------------------------------- the record

def state_file(cfg):
    return data_dir(cfg) / "state.json"


def load_state(cfg):
    try:
        return json.loads(state_file(cfg).read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(cfg, url, published, head, kind):
    """Remember every name this repository has ever published.

    THIS IS WHAT MAKES "WITHDRAWN" HONEST, and what keeps your own skills invisible. A skill
    installed here that the repository does not publish is either something withdrawn or
    something you wrote, and nothing on disk tells those apart. A name that was seen here
    once is the difference.

    The list only ever grows, so a withdrawal keeps being reported until you act on it. A
    note that clears itself after one showing is a note nobody reads in time."""
    st = load_state(cfg)
    known = set(st.get("known") or []) if st.get("repo") == url else set()
    known |= set(published)
    st = {"repo": url, "head": head, "source": kind,
          "known": sorted(known), "published": sorted(published),
          "checked": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    state_file(cfg).write_text(json.dumps(st, indent=2) + "\n", encoding="utf-8")
    return st


# --------------------------------------------------------------------------- comparing

class Report(object):
    def __init__(self):
        self.changed = []       # (name, detail dict)
        self.current = []
        self.new = []
        self.withdrawn = []


def compare(pub, root, name):
    """One skill, published against installed."""
    published = pub.entries[name]
    local = local_tree(root / name)
    missing = [r for r in sorted(published) if r not in local]
    differs = [r for r in sorted(published) if r in local and local[r][1] != published[r][1]]
    # The executable bit is a real difference on systems that have one and meaningless on
    # the one that does not, where every file reads as not executable and every shell script
    # would otherwise report a change that no update could ever clear.
    modes = [] if os.name == "nt" else \
        [r for r in sorted(published) if r in local and local[r][0] != published[r][0]
         and r not in differs]
    dropped = [r for r in sorted(local)
               if r not in published and not is_live_settings(r)]
    return {"missing": missing, "differs": differs, "modes": modes, "dropped": dropped}


def survey(cfg, pub, root, known):
    rep = Report()
    installed = {p.name for p in root.iterdir() if p.is_dir()} if root.is_dir() else set()
    for name in pub.names:
        if name in installed:
            d = compare(pub, root, name)
            if d["missing"] or d["differs"] or d["modes"]:
                rep.changed.append((name, d))
            else:
                rep.current.append(name)
        else:
            rep.new.append(name)
    for name in sorted(installed):
        if name not in pub.entries and name in known:
            rep.withdrawn.append(name)
    return rep


# --------------------------------------------------------------------------- writing

def check_writable(pub, name):
    """Everything that would stop this skill being written, before anything is written.

    All of it is a refusal of the whole skill rather than of one file: half an update is
    worse than none, and a repository producing any of these is not one to take a partial
    delivery from."""
    bad = []
    if not safe_relpath(name) or "/" in name:
        bad.append("refuses the skill name `{}` -- it cannot be one folder inside the skills folder "
                   "on every system".format(name))
    for rel in sorted(pub.entries[name]):
        if not safe_relpath(rel):
            bad.append("refuses the path `{}` -- it aims outside the skill folder or cannot "
                       "exist on every system".format(rel))
        if is_live_settings(rel):
            bad.append("the repository carries `{}`, which is a live settings file. Those "
                       "hold your own values and are never overwritten.".format(rel))
    return bad


def write_skill(pub, root, name, dry=False):
    """Put the published files in place, atomically one at a time. Deletes nothing."""
    folder = (root / name)
    folder_r = folder.resolve() if folder.exists() else folder.parent.resolve() / name
    written = []
    for rel in sorted(pub.entries[name]):
        target = (folder / rel)
        # The second half of the path check: where the name actually resolves to, not just
        # what it looks like. A folder somebody replaced with a link is caught here.
        resolved = target.parent.resolve() / target.name if target.parent.exists() else \
            (folder_r / rel)
        if folder_r != resolved and folder_r not in resolved.parents:
            raise Fetched.Error("{}/{} resolves outside the skill folder; nothing written"
                                .format(name, rel))
        if dry:
            written.append(rel)
            continue
        data = pub.read(name, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / (target.name + ".skill-update-tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        if pub.entries[name][rel][0] or rel.endswith(".sh"):
            os.chmod(tmp, os.stat(tmp).st_mode | 0o755)
        os.replace(tmp, target)
        written.append(rel)
    return written


def back_up(cfg, root, name, keep):
    """Copy an installed skill aside before it is overwritten.

    Into this program's own data folder, never beside the skill: `remove` deletes the skill
    folder whole, which would make the backup a casualty of the very act it exists to
    survive."""
    src = root / name
    if not src.is_dir():
        return None
    base = data_dir(cfg) / "backups" / name
    base.mkdir(parents=True, exist_ok=True)
    dest = base / time.strftime("%Y%m%d-%H%M%S")
    n = 0
    while dest.exists():
        n += 1
        dest = base / (time.strftime("%Y%m%d-%H%M%S") + "-%d" % n)
    shutil.copytree(str(src), str(dest),
                    ignore=shutil.ignore_patterns(*NOISE_DIRS, *NOISE_FILES))
    olds = sorted([p for p in base.iterdir() if p.is_dir()])
    for p in (olds[:max(0, len(olds) - max(1, keep))] if keep is not None else []):
        rmtree(p)
    return dest


# --------------------------------------------------------------------------- the commands

def open_repo(cfg):
    """Read what the repository publishes, by whichever route this machine has."""
    url = val(cfg, "repo_url")
    if not url:
        print("Nothing to update from yet.\n"
              "  Put the address of your skills repository in `repo_url` in {}\n"
              "  (copy {} to that name first if you have not).".format(
                  settings_path().name, EXAMPLE_NAME))
        return None
    branch = val(cfg, "branch", "main")
    timeout = int(val(cfg, "timeout", 120) or 120)
    if have_git():
        return fetch_git(cfg, url, branch, timeout)
    arc = val(cfg, "archive_url") or derive_archive_url(url, branch)
    if not arc:
        raise Fetched.Error(
            "git is not installed, and there is no download address to fall back on.\n"
            "  Install git -- it also gives you the list of what changed -- or put a\n"
            "  direct download address for the repository in `archive_url`.")
    return fetch_archive(cfg, arc, timeout)


def cmd_check(cfg, args):
    pub = open_repo(cfg)
    if pub is None:
        return EXIT_UNWIRED
    root = skills_root(cfg)
    st = load_state(cfg)
    known = set(st.get("known") or []) if st.get("repo") == val(cfg, "repo_url") else set()
    rep = survey(cfg, pub, root, known)
    first_run = not known
    save_state(cfg, val(cfg, "repo_url"), pub.names, pub.head, pub.kind)

    print("Skills published at {}".format(val(cfg, "repo_url")))
    print("Installed here: {}".format(root))
    if pub.note:
        print("\n  " + pub.note)
    print("\n{} published, {} of them installed here.".format(
        len(pub.names), len(rep.changed) + len(rep.current)))

    window = int(val(cfg, "history_window", 200) or 200)
    print("\nCHANGED ({})".format(len(rep.changed)))
    if not rep.changed:
        print("  nothing -- every skill you have is the published version.")
    for name, d in rep.changed:
        at = pub.version_of(name, local_tree(root / name), window)
        if at:
            sha, behind = at
            print("  {}\n      you are {} behind".format(
                name, "one version" if behind == 1 else "%d versions" % behind))
            for line in pub.changelog(name, sha)[:6]:
                print("        " + line)
        elif pub.kind == "git":
            print("  {}\n      your copy does not match any published version -- you have "
                  "edited it,\n      or it is older than the last {} changes."
                  .format(name, window))
        else:
            print("  {}\n      differs from the published copy".format(name))
        bits = []
        if d["differs"]:
            bits.append("{} file(s) changed".format(len(d["differs"])))
        if d["missing"]:
            bits.append("{} new file(s)".format(len(d["missing"])))
        if d["modes"]:
            bits.append("{} file(s) need the run permission".format(len(d["modes"])))
        if bits:
            print("      " + ", ".join(bits))
        if d["dropped"]:
            print("      no longer published, and left alone: " + ", ".join(d["dropped"]))

    print("\nNEW AND AVAILABLE ({})".format(len(rep.new)))
    if not rep.new:
        print("  nothing -- you have every published skill.")
    for name in rep.new:
        print("  {}".format(name))

    print("\nWITHDRAWN ({})".format(len(rep.withdrawn)))
    if first_run:
        print("  this is the first check against this repository, so there is nothing to\n"
              "  compare against yet. A withdrawal shows up from the next check on.")
    elif not rep.withdrawn:
        print("  nothing.")
    for name in rep.withdrawn:
        print("  {}\n      no longer published. It is still installed and untouched; "
              "delete it yourself if you want it gone.".format(name))

    print("\nUp to date: {}".format(len(rep.current)))
    if rep.changed:
        print("\nTo see everything that changed in one:   {} changes <name>".format(_me()))
        print("To update them all:                      {} apply".format(_me()))
    if rep.new:
        print("To install a new one:                    {} add <name>".format(_me()))
    return EXIT_OK


def cmd_changes(cfg, args):
    if not args:
        print("Which skill? {} changes <name>".format(_me()))
        return EXIT_UNWIRED
    pub = open_repo(cfg)
    if pub is None:
        return EXIT_UNWIRED
    name = args[0]
    if name not in pub.entries:
        print("{} is not published at that repository.".format(name))
        return EXIT_FAILED
    root = skills_root(cfg)
    if not (root / name).is_dir():
        print("{} is not installed here. It is published, so `{} add {}` would install it."
              .format(name, _me(), name))
        return EXIT_OK
    if pub.kind != "git":
        print("git is not installed, so there is no history to show -- only whether the "
              "files differ.")
        d = compare(pub, root, name)
        print("  changed: {}\n  new: {}".format(", ".join(d["differs"]) or "none",
                                                ", ".join(d["missing"]) or "none"))
        return EXIT_OK
    window = int(val(cfg, "history_window", 200) or 200)
    at = pub.version_of(name, local_tree(root / name), window)
    if not at:
        print("Your copy of {} does not match any published version, so there is nothing to\n"
              "compare it against. You have edited it, or it is older than the last {} "
              "changes.".format(name, window))
        return EXIT_OK
    sha, behind = at
    if behind == 0:
        print("{} is the published version. Nothing has changed.".format(name))
        return EXIT_OK
    print("{}: {} change(s) since your copy\n".format(name, behind))
    for line in pub.changelog(name, sha, limit=50):
        print("  " + line)
    d = compare(pub, root, name)
    print("\nFiles: {} changed, {} new".format(len(d["differs"]), len(d["missing"])))
    for rel in d["differs"]:
        print("  changed  " + rel)
    for rel in d["missing"]:
        print("  new      " + rel)
    for rel in d["dropped"]:
        print("  dropped from the published copy, and left alone: " + rel)
    return EXIT_OK


def cmd_apply(cfg, args):
    force = "--force" in args
    wanted = [a for a in args if not a.startswith("-")]
    pub = open_repo(cfg)
    if pub is None:
        return EXIT_UNWIRED
    root = skills_root(cfg)
    st = load_state(cfg)
    known = set(st.get("known") or []) if st.get("repo") == val(cfg, "repo_url") else set()
    rep = survey(cfg, pub, root, known)
    save_state(cfg, val(cfg, "repo_url"), pub.names, pub.head, pub.kind)

    todo = [n for n, _ in rep.changed]
    if wanted:
        unknown = [n for n in wanted if n not in pub.entries]
        for n in unknown:
            print("{} is not published at that repository -- skipped.".format(n))
        notyet = [n for n in wanted if n in pub.entries and not (root / n).is_dir()]
        for n in notyet:
            print("{} is not installed here. Use `{} add {}` to install it."
                  .format(n, _me(), n))
        todo = [n for n in wanted if n in todo]
    if not todo:
        print("Nothing to update.")
        return EXIT_OK

    window = int(val(cfg, "history_window", 200) or 200)
    keep = int(val(cfg, "backups_kept", 3) or 3)
    done = failed = 0
    for name in todo:
        bad = check_writable(pub, name)
        if bad:
            print("REFUSED {}:".format(name))
            for b in bad:
                print("    " + b)
            failed += 1
            continue
        if pub.kind == "git" and not force:
            if pub.version_of(name, local_tree(root / name), window) is None:
                print("REFUSED {}: your copy does not match any published version, so "
                      "updating it\n    would overwrite changes you made. Look at them first, "
                      "then run\n    `{} apply {} --force` -- your copy is saved aside before "
                      "anything is written.".format(name, _me(), name))
                failed += 1
                continue
        try:
            saved = back_up(cfg, root, name, keep)
            written = write_skill(pub, root, name)
        except (Fetched.Error, OSError) as e:
            print("FAILED  {}: {}".format(name, e))
            failed += 1
            continue
        d = compare(pub, root, name)
        print("updated {}  ({} file(s) written)".format(name, len(written)))
        if saved:
            print("    your previous copy: {}".format(saved))
        if pub.kind != "git":
            print("    without git this cannot tell an old copy from one you edited, so nothing was refused; "
                  "the copy it replaced is the one saved aside.")
        if d["dropped"]:
            print("    no longer published, and left alone: " + ", ".join(d["dropped"]))
        if cfg.get("refresh_hooks", True) and not refresh_install(cfg, root / name, only_if_wired=True):
            failed += 1
            continue
        done += 1
    print("\n{} updated, {} refused or failed.".format(done, failed))
    if rep.withdrawn:
        print("Still installed but no longer published, and untouched: {}"
              .format(", ".join(rep.withdrawn)))
    return EXIT_REFUSED if failed else EXIT_OK


def cmd_add(cfg, args):
    wanted = [a for a in args if not a.startswith("-")]
    if not wanted:
        print("Which skill? {} add <name>".format(_me()))
        return EXIT_UNWIRED
    pub = open_repo(cfg)
    if pub is None:
        return EXIT_UNWIRED
    root = skills_root(cfg)
    save_state(cfg, val(cfg, "repo_url"), pub.names, pub.head, pub.kind)
    done = failed = 0
    for name in wanted:
        if name not in pub.entries:
            print("{} is not published at that repository -- skipped.".format(name))
            failed += 1
            continue
        if (root / name).is_dir():
            print("{} is already installed. `{} apply {}` updates it."
                  .format(name, _me(), name))
            failed += 1
            continue
        bad = check_writable(pub, name)
        if bad:
            print("REFUSED {}:".format(name))
            for b in bad:
                print("    " + b)
            failed += 1
            continue
        try:
            root.mkdir(parents=True, exist_ok=True)
            written = write_skill(pub, root, name)
        except (Fetched.Error, OSError) as e:
            print("FAILED  {}: {}".format(name, e))
            failed += 1
            continue
        print("installed {}  ({} file(s))".format(name, len(written)))
        ex = sorted((root / name).glob("*_settings.example.json"))
        if ex and not cfg.get("refresh_hooks", True):
            print("    it has settings: copy {} to {} and fill it in."
                  .format(ex[0].name, ex[0].name.replace(".example.json", ".json")))
        if cfg.get("refresh_hooks", True):
            for example in ex:
                target = example.with_name(example.name.replace(".example.json", ".json"))
                if target.exists():
                    continue
                values = json.loads(example.read_text(encoding="utf-8-sig"))
                if "harness" in values:
                    values["harness"] = cfg.get("harness") or "claude-code"
                    values["hooks_file"] = cfg.get("hooks_file") or ""
                if "skills_root" in values:
                    values["skills_root"] = str(root)
                target.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
                print("    its settings were created from the example, with this machine's paths filled in: {}"
                      .format(target.name))
            if not refresh_install(cfg, root / name):
                failed += 1
                continue
        done += 1
    print("\n{} installed, {} skipped.".format(done, failed))
    return EXIT_REFUSED if failed else EXIT_OK


def cmd_status(cfg, args):
    """What the last check found, without going anywhere near the network."""
    st = load_state(cfg)
    if not st:
        print("No check has run yet. `{} check` reads the repository and reports."
              .format(_me()))
        return EXIT_OK
    print("Repository: {}".format(st.get("repo") or "not set"))
    print("Last checked: {} (by {})".format(st.get("checked") or "unknown",
                                            st.get("source") or "unknown"))
    if st.get("head"):
        print("At: {}".format(st["head"][:12]))
    print("Published then: {} skill(s)".format(len(st.get("published") or [])))
    root = skills_root(cfg)
    installed = {p.name for p in root.iterdir() if p.is_dir()} if root.is_dir() else set()
    known = set(st.get("known") or [])
    gone = sorted(installed & known - set(st.get("published") or []))
    if gone:
        print("No longer published, still installed: {}".format(", ".join(gone)))
    print("\nThis is the last answer, not a fresh one. `{} check` goes and looks."
          .format(_me()))
    return EXIT_OK


def cmd_doctor(cfg, args):
    """Is this wired up? Deliberately offline -- `check` is the test that reaches out."""
    ok = True
    live = settings_path()
    if live.is_file():
        print("  settings      {}".format(live))
    else:
        print("  settings      NOT SET UP -- copy {} to {} and fill it in"
              .format(EXAMPLE_NAME, SETTINGS_NAME))
        ok = False
    url = val(cfg, "repo_url")
    print("  repository    {}".format(url or "NOT SET -- `repo_url` is empty"))
    ok = ok and bool(url)
    print("  branch        {}".format(val(cfg, "branch", "main")))
    root = skills_root(cfg)
    print("  skills folder {}{}".format(root, "" if root.is_dir() else "  -- does not exist"))
    try:
        d = data_dir(cfg)
        probe = d / ".writable"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        print("  its own data  {}".format(d))
    except OSError as e:
        print("  its own data  CANNOT BE WRITTEN: {}".format(e))
        ok = False
    if have_git():
        r = subprocess.run(["git", "--version"], capture_output=True, text=True)
        print("  git           {}".format(r.stdout.strip() or "present"))
    else:
        arc = val(cfg, "archive_url") or derive_archive_url(url or "", val(cfg, "branch", "main"))
        print("  git           NOT INSTALLED -- {}".format(
            "falling back to downloading a snapshot, which has no history"
            if arc else "and no `archive_url` to fall back on, so nothing can be fetched"))
        ok = ok and bool(arc)
    st = load_state(cfg)
    print("  last check    {}".format(st.get("checked") or "never"))
    print("\n{}".format("Wired. `{} check` goes and looks.".format(_me()) if ok
                        else "Not ready -- fix the lines above, then `{} check`.".format(_me())))
    return EXIT_OK if ok else EXIT_UNWIRED


def _me():
    """The launcher that reaches this program from its own folder: it finds an interpreter
    on a machine where the bare program name would not."""
    return "run.cmd" if os.name == "nt" else "sh run.sh"


USAGE = """skill-update -- update your installed skills from the repository they came from.

  {me} check              what is changed, what is new, what was withdrawn
  {me} changes <name>     everything that changed in one skill since your copy
  {me} apply [<name>...]  update the changed skills (all of them, or the ones you name)
  {me} add <name>...      install a skill that is published but not installed here
  {me} remove <name>...   uninstall named published skills, preserving a backup
  {me} status             what the last check found, without going to the network
  {me} doctor             is this wired up
  {me} test               prove this program still works

It only ever touches folders whose name matches one in the repository, so skills you wrote
yourself are invisible to it. It never overwrites a settings file holding your own values,
and removes only the published skills you explicitly name. Withdrawn skills remain untouched.
"""


def _module_command(nodes, wanted):
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == wanted:
                return True
            continue
        if isinstance(node, ast.ClassDef):
            continue
        for field in ("body", "orelse", "finalbody"):
            if _module_command(getattr(node, field, []) or [], wanted):
                return True
        for handler in getattr(node, "handlers", []) or []:
            if _module_command(handler.body, wanted):
                return True
        for case in getattr(node, "cases", []) or []:
            if _module_command(case.body, wanted):
                return True
    return False


def _lifecycle_verb(folder, verb):
    for file in sorted(folder.glob("*.py")):
        if "test" in file.name:
            continue
        try:
            tree = ast.parse(file.read_text(encoding="utf-8-sig"))
        except (OSError, SyntaxError, UnicodeError, ValueError, RecursionError) as exc:
            raise Fetched.Error("cannot inspect lifecycle commands in {}: {}".format(file, exc))
        if _module_command(tree.body, "cmd_" + verb):
            return file
    return None


def wired(cfg, folder):
    """Whether this skill's hooks are in the harness's settings right now.

    An update refreshes what is installed. A helper somebody uninstalled, or never wired, is
    left that way: putting it back is a decision, and an update is not one."""
    name = folder.name
    own = {}
    try:
        own = json.loads((folder / (name + "_settings.json")).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        pass
    if not isinstance(own, dict):
        own = {}
    other = (own.get("harness") or cfg.get("harness") or "claude-code") == "codex"
    chosen = own.get("hooks_file") or cfg.get("hooks_file") or ("" if other else own.get("claude_settings")) or ""
    if not isinstance(chosen, str) or not chosen.strip() or chosen.startswith("REPLACE_ME"):
        home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) if other else Path.home() / ".claude"
        chosen = str(home / ("hooks.json" if other else "settings.json"))
    try:
        text = Path(os.path.expanduser(chosen)).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return False
    # The name has to stand as a whole folder in a path: a hook that belongs to a skill whose
    # folder name merely begins or ends with this one is that other skill's.
    whole = re.compile(r"[\\/]" + re.escape(name) + r"[\\/]")
    try:
        data = json.loads(text)
    except ValueError:
        return bool(whole.search(text))
    # Only the hooks themselves count: a saved permission rule that names the skill's path is not a hook,
    # and a settings file with no hooks section has nothing wired in it.
    if isinstance(data, dict):
        return bool(whole.search(json.dumps(data.get("hooks") or {}, ensure_ascii=False)))
    return bool(whole.search(json.dumps(data, ensure_ascii=False)))


def refresh_install(cfg, folder, only_if_wired=False):
    try:
        program = _lifecycle_verb(folder, "install")
    except Fetched.Error as exc:
        print("Files updated, but installation refresh refused: " + str(exc))
        return False
    if program is None:
        return True
    if only_if_wired and not wired(cfg, folder):
        print("    it is not wired into this machine's hooks, and an update leaves that as it is. "
              "To wire it, run its own `install`.")
        return True
    # Each skill reads its own preserved settings, never the updater's settings.
    env = dict(os.environ)
    env.pop("SKILL_LIVE_DIR", None)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run([sys.executable, str(program), "install"], cwd=folder,
                                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print("Files updated, but installation refresh failed: " + str(exc))
        return False
    if result.returncode:
        print("Files updated, but its installer refused; keep the backup and resolve this before using the skill.")
        print(result.stdout)
        print(result.stderr)
        return False
    print("    refreshed its installed hooks"
          + ("; native trust may need review if their definitions changed" if cfg.get("harness") == "codex" else ""))
    return True


def _uninstall_verb(folder):
    """The skill's own uninstall program, or None.

    A skill that changes nothing outside its own folder has nothing to undo, and for it
    deleting the folder IS the removal. A skill that wires a hook, writes a scheduled
    ticket or edits the harness's settings declares that by having an `uninstall`, and
    that program is the only thing that knows what to take back -- which is why this
    never tries to work it out itself. Guessing wrong about a hook breaks every session
    on the machine.
    """
    return _lifecycle_verb(folder, "uninstall")


def cmd_remove(cfg, args):
    """Take a published skill back off this machine, undo first and delete second.

    THE ORDER IS THE WHOLE POINT. The folder is what holds the program that knows how to
    undo the skill's own installation, so deleting first destroys the only thing that
    could clean up after it -- and a wired hook whose script is gone fires on every
    session with no way left to remove it. Undo, prove the undo worked, then delete.

    A FAILED UNDO STOPS THE REMOVAL. Leaving the folder is recoverable; deleting it after
    a half-finished undo leaves the leftover and takes away the cure.
    """
    force = "--force" in args
    wanted = [a for a in args if not a.startswith("-")]
    if not wanted:
        print("Name the skill(s) to remove. This never removes anything you did not name.")
        return EXIT_REFUSED
    pub = open_repo(cfg)
    if pub is None:
        return EXIT_UNWIRED
    root = skills_root(cfg)
    keep = int(val(cfg, "backups_kept", 3) or 3)
    done = failed = 0
    for name in wanted:
        folder = root / name
        # THE PROTECTION THAT LETS THIS EXIST AT ALL. This program's standing rule is that
        # it never deletes, and the reason is that a program able to delete a folder YOU
        # wrote is one you have to trust rather than check. That reason is about authorship,
        # so the rule holds exactly where it should: only a folder this repository published
        # can be removed here. Anything you wrote is refused, and your own hand is the only
        # thing that can delete it.
        if name not in pub.entries:
            print("REFUSED {}: not published at that repository, so this did not install it "
                  "and\n    will not remove it. Delete it yourself if you mean to."
                  .format(name))
            failed += 1
            continue
        if not safe_relpath(name) or "/" in name:
            print("REFUSED {}: that is not a folder name this can act on safely.".format(name))
            failed += 1
            continue
        if not folder.is_dir():
            print("{} is not installed here.".format(name))
            continue
        try:
            prog = _uninstall_verb(folder)
        except Fetched.Error as exc:
            print("REFUSED {}: {}".format(name, exc))
            failed += 1
            continue
        if prog is not None:
            child_env = dict(os.environ)
            child_env.pop("SKILL_LIVE_DIR", None)
            child_env["PYTHONIOENCODING"] = "utf-8"
            try:
                r = subprocess.run([sys.executable, str(prog), "uninstall"],
                                   cwd=str(folder), env=child_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
            except (OSError, subprocess.TimeoutExpired) as exc:
                print("REFUSED {}: its uninstaller could not complete ({}); the folder remains.".format(name, exc))
                failed += 1
                continue
            for line in (r.stdout or "").strip().splitlines():
                print("    " + line)
            if r.returncode != 0:
                last = ((r.stderr or "").strip().splitlines() or [""])[-1]
                if not force:
                    print("REFUSED {}: its own `uninstall` failed (exit {}), so the folder is "
                          "LEFT IN PLACE.\n    Deleting it now would strip the only program that "
                          "can undo what it installed.\n    {}".format(name, r.returncode, last))
                    failed += 1
                    continue
                print("    {}'s own `uninstall` failed (exit {}): {}\n    --force given: removing the folder anyway, on "
                      "your word. What it installed outside its folder may remain.".format(name, r.returncode, last))
        else:
            print("    {} supplies no uninstall procedure, so only its folder is removed; "
                  "anything it created outside that folder remains.".format(name))
        try:
            saved = back_up(cfg, root, name, keep)
            if os.name == "nt":
                rmtree(folder)      # read-only files are ordinary there, and the plain call stops at the first
            else:
                shutil.rmtree(str(folder))
            if folder.exists():
                raise OSError("its folder could not be removed completely: {}".format(folder))
        except OSError as e:
            print("FAILED  {}: {}".format(name, e))
            failed += 1
            continue
        print("removed {}".format(name))
        if saved:
            print("    your copy was saved aside first: {}".format(saved))
        done += 1
    print("\n{} removed, {} refused or failed.".format(done, failed))
    return EXIT_REFUSED if failed else EXIT_OK


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    args = argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(USAGE.format(me=_me()))
        return EXIT_OK
    verb, rest = args[0], args[1:]
    if verb == "test":
        return run_tests()
    cfg = settings()
    table = {"check": cmd_check, "changes": cmd_changes, "apply": cmd_apply,
             "add": cmd_add, "status": cmd_status, "doctor": cmd_doctor,
             "remove": cmd_remove}
    if verb not in table:
        print("skill-update: no such command '{}'.\n".format(verb))
        print(USAGE.format(me=_me()))
        return EXIT_UNWIRED
    try:
        return table[verb](cfg, rest)
    except Fetched.Error as e:
        print("skill-update: {}".format(e), file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        print("\nstopped.")
        return EXIT_FAILED


# --------------------------------------------------------------------------- the suite
#
# EVERY CASE RUNS OFFLINE, against repositories this builds itself. That is what lets it
# prove the program rather than the machine it is running on: a suite that needs a network,
# a credential or a particular folder proves only that this machine has those things.

def _t_git(cwd, *args):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false"] + GIT_QUIET_CREDS + list(args),
                       cwd=str(cwd), env=git_env(), capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise AssertionError("git {} failed: {}".format(args[0], r.stderr.strip()))
    return r.stdout


def _t_commit(repo, msg):
    _t_git(repo, "add", "-A")
    _t_git(repo, "commit", "-q", "-m", msg)


def _t_write(base, rel, text, mode=None):
    p = Path(base) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    if mode:
        p.chmod(mode)
    return p


def _t_cfg(home, repo_url, extra=None):
    cfg = {"repo_url": repo_url, "branch": "main",
           "skills_root": str(Path(home) / "skills"),
           "data_dir": str(Path(home) / "data"),
           "history_window": 50, "backups_kept": 2, "timeout": 60}
    cfg.update(extra or {})
    return cfg


def _t_run(cfg, verb, *args):
    """Run one command with output captured, the way a person would see it."""
    import contextlib
    buf = io.StringIO()
    table = {"check": cmd_check, "changes": cmd_changes, "apply": cmd_apply,
             "add": cmd_add, "status": cmd_status, "doctor": cmd_doctor,
             "remove": cmd_remove}
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = table[verb](cfg, list(args))
        except Fetched.Error as e:
            buf.write("ERROR: {}\n".format(e))
            code = EXIT_FAILED
    return code, buf.getvalue()


def _t_make_repo(root):
    """A published repository with two skills, one of them carrying a shell script."""
    repo = Path(root) / "repo"
    repo.mkdir(parents=True)
    _t_git(repo, "init", "-q")
    # The practice repository must store exactly the bytes on disk. A machine whose git converts line endings on
    # the way in (the default on Windows) would otherwise give every file a different identity from its own copy.
    _t_git(repo, "config", "core.autocrlf", "false")
    _t_git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _t_write(repo, "README.md", "index\n")
    _t_write(repo, "alpha/SKILL.md", "---\nname: alpha\n---\nv1\n")
    _t_write(repo, "alpha/alpha.py", "print('one')\n")
    _t_write(repo, "alpha/alpha_settings.example.json", '{"k": "REPLACE_ME"}\n')
    _t_write(repo, "beta/SKILL.md", "---\nname: beta\n---\nv1\n")
    _t_write(repo, "beta/go.sh", "#!/bin/sh\necho hi\n", mode=0o755)
    _t_commit(repo, "first")
    return repo


def _t_install(home, repo, name):
    """Install a skill the way a fresh download leaves it: published files, no live settings."""
    src, dest = Path(repo) / name, Path(home) / "skills" / name
    dest.mkdir(parents=True, exist_ok=True)
    for p in sorted(src.rglob("*")):
        if p.is_file():
            t = dest / p.relative_to(src)
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, t)
    return dest


def run_tests():
    cases, failures = [], []

    def case(name):
        def deco(fn):
            cases.append((name, fn))
            return fn
        return deco

    gitless = not have_git()

    @case("a local file's identity matches the one git gives it")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        out = _t_git(repo, "hash-object", "alpha/alpha.py").strip()
        mine = blob_sha((Path(repo) / "alpha" / "alpha.py").read_bytes())
        assert out == mine, "{} != {}".format(out, mine)

    @case("remove REFUSES a skill the repository does not publish")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        mine = Path(box) / "skills" / "my_own_thing"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("---\nname: my_own_thing\n---\nmine\n")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "remove", "my_own_thing")
        assert code == EXIT_REFUSED, out
        assert "not published" in out, out
        assert mine.is_dir(), "it deleted a skill the person wrote"

    @case("remove runs the skill's OWN uninstall before deleting the folder")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_install(box, repo, "alpha")
        folder = Path(box) / "skills" / "alpha"
        proof = Path(box) / "undo-ran.txt"
        (folder / "alpha.py").write_text(
            "import sys\n"
            "def cmd_uninstall():\n    pass\n"
            "if len(sys.argv) > 1 and sys.argv[1] == 'uninstall':\n"
            "    open(%r, 'w').write('undone')\n" % str(proof))
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "remove", "alpha")
        assert proof.is_file(), "the skill's own uninstall never ran: " + out
        assert not folder.exists(), out
        assert code == EXIT_OK, out

    @case("a FAILED uninstall stops the removal and leaves the folder")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_install(box, repo, "alpha")
        folder = Path(box) / "skills" / "alpha"
        (folder / "alpha.py").write_text(
            "import sys\n"
            "def cmd_uninstall():\n    pass\n"
            "if len(sys.argv) > 1 and sys.argv[1] == 'uninstall':\n"
            "    sys.exit(3)\n")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "remove", "alpha")
        assert code == EXIT_REFUSED, out
        assert folder.is_dir(), "it deleted the folder after the undo failed"
        assert "LEFT IN PLACE" in out, out

    @case("nothing installed: both skills read as new and available")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "check")
        assert code == EXIT_OK, out
        assert "NEW AND AVAILABLE (2)" in out, out
        assert "CHANGED (0)" in out, out

    @case("installed and identical: up to date, nothing changed")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_install(box, repo, "alpha")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "check")
        assert "CHANGED (0)" in out, out
        assert "Up to date: 1" in out, out

    @case("a published change is reported, with the reason it was made")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_install(box, repo, "alpha")
        _t_write(repo, "alpha/alpha.py", "print('two')\n")
        _t_commit(repo, "say two instead of one")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "check")
        assert "CHANGED (1)" in out, out
        assert "one version behind" in out, out
        assert "say two instead of one" in out, out

    @case("apply writes the new version and leaves a live settings file alone")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        d = _t_install(box, repo, "alpha")
        (d / "alpha_settings.json").write_text('{"k": "mine"}\n', encoding="utf-8")
        _t_write(repo, "alpha/alpha.py", "print('two')\n")
        _t_commit(repo, "second")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "apply")
        assert code == EXIT_OK, out
        assert (d / "alpha.py").read_text() == "print('two')\n", out
        assert (d / "alpha_settings.json").read_text() == '{"k": "mine"}\n', "settings clobbered"
        code, out = _t_run(cfg, "check")
        assert "CHANGED (0)" in out, out

    @case("a repository carrying a live settings file is refused, and nothing is written")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        d = _t_install(box, repo, "alpha")
        (d / "alpha_settings.json").write_text('{"k": "mine"}\n', encoding="utf-8")
        _t_write(repo, "alpha/alpha_settings.json", '{"k": "theirs"}\n')
        _t_write(repo, "alpha/alpha.py", "print('two')\n")
        _t_commit(repo, "a settings file slipped in")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "apply")
        assert code == EXIT_REFUSED, out
        assert "live settings file" in out, out
        assert (d / "alpha_settings.json").read_text() == '{"k": "mine"}\n', "settings clobbered"
        assert (d / "alpha.py").read_text() == "print('one')\n", "wrote a partial update"

    @case("a path climbing out of the skill folder is refused")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_install(box, repo, "alpha")
        cfg = _t_cfg(box, str(repo))
        pub = fetch_git(cfg, str(repo), "main", 60)
        pub.entries["alpha"]["../../escaped.py"] = (False, "0" * 40)
        bad = check_writable(pub, "alpha")
        assert bad and "aims outside" in bad[0], bad
        for evil in ("/etc/passwd", "a/../../b", "C:/x", "nul.py", "sub/con.txt"):
            assert not safe_relpath(evil), evil
        for good in ("SKILL.md", "a/b/c.py", "run.cmd"):
            assert safe_relpath(good), good

    @case("a skill you wrote yourself is invisible")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_install(box, repo, "alpha")
        mine = Path(box) / "skills" / "my_own_thing"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("mine\n", encoding="utf-8")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "check")
        assert "my_own_thing" not in out, out
        code, out = _t_run(cfg, "apply")
        assert "my_own_thing" not in out, out
        assert (mine / "SKILL.md").read_text() == "mine\n"

    @case("a withdrawn skill is reported, kept, and reported again")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        d = _t_install(box, repo, "beta")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "check")
        assert "WITHDRAWN (0)" in out, out
        assert "first check" in out, out
        rmtree(Path(repo) / "beta")
        _t_commit(repo, "withdraw beta")
        code, out = _t_run(cfg, "check")
        assert "WITHDRAWN (1)" in out and "beta" in out, out
        assert d.is_dir(), "it was deleted"
        code, out = _t_run(cfg, "check")
        assert "WITHDRAWN (1)" in out, "a withdrawal must keep being reported\n" + out

    @case("an edited copy is refused, and --force keeps the old one aside")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        d = _t_install(box, repo, "alpha")
        (d / "alpha.py").write_text("print('mine')\n", encoding="utf-8")
        _t_write(repo, "alpha/alpha.py", "print('two')\n")
        _t_commit(repo, "second")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "apply")
        assert code == EXIT_REFUSED and "does not match any published version" in out, out
        assert (d / "alpha.py").read_text() == "print('mine')\n", "overwrote an edit"
        code, out = _t_run(cfg, "apply", "alpha", "--force")
        assert code == EXIT_OK, out
        assert (d / "alpha.py").read_text() == "print('two')\n", out
        saved = sorted((Path(box) / "data" / "backups" / "alpha").iterdir())
        assert saved, "no backup was kept"
        assert (saved[-1] / "alpha.py").read_text() == "print('mine')\n", "backup is wrong"

    @case("a file dropped from a published skill is reported and left alone")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        d = _t_install(box, repo, "alpha")
        (Path(repo) / "alpha" / "alpha.py").unlink()
        _t_write(repo, "alpha/SKILL.md", "---\nname: alpha\n---\nv2\n")
        _t_commit(repo, "drop the program")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "apply")
        assert code == EXIT_OK, out
        assert (d / "alpha.py").is_file(), "it deleted a file"
        assert "left alone" in out and "alpha.py" in out, out

    @case("add installs a published skill that is not installed here")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "add", "beta")
        assert code == EXIT_OK, out
        assert (Path(box) / "skills" / "beta" / "go.sh").is_file(), out
        code, out = _t_run(cfg, "add", "beta")
        assert "already installed" in out, out
        code, out = _t_run(cfg, "add", "nope")
        assert "not published" in out, out

    @case("the run permission survives the trip")
    def _(box):
        if gitless or os.name == "nt":
            return "skipped -- no run permission here"
        repo = _t_make_repo(box)
        cfg = _t_cfg(box, str(repo))
        _t_run(cfg, "add", "beta")
        p = Path(box) / "skills" / "beta" / "go.sh"
        assert p.stat().st_mode & stat.S_IXUSR, "the shell script came out not runnable"

    @case("it updates itself with no special handling")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_write(repo, "updater/skill_update.py", "print('v1')\n")
        _t_commit(repo, "publish the updater")
        d = _t_install(box, repo, "updater")
        _t_write(repo, "updater/skill_update.py", "print('v2')\n")
        _t_commit(repo, "new updater")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "apply", "updater")
        assert code == EXIT_OK, out
        assert (d / "skill_update.py").read_text() == "print('v2')\n", out

    @case("an update refreshes a helper that is wired, and leaves an unwired one unwired")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        helper = ("import sys, pathlib\n"
                  "def cmd_install():\n    pathlib.Path(__file__).with_name('installed.marker').write_text('ran')\n    return 0\n"
                  "if __name__ == '__main__' and sys.argv[1:] == ['install']:\n    raise SystemExit(cmd_install())\n")
        _t_write(repo, "hooky/SKILL.md", "---\nname: hooky\n---\nv1\n")
        _t_write(repo, "hooky/hooky.py", helper)
        _t_commit(repo, "publish a helper with an installer")
        d = _t_install(box, repo, "hooky")
        hooks = Path(box) / "harness-settings.json"
        hooks.write_text("{}", encoding="utf-8")
        cfg = _t_cfg(box, str(repo), {"hooks_file": str(hooks)})
        _t_write(repo, "hooky/SKILL.md", "---\nname: hooky\n---\nv2\n")
        _t_commit(repo, "second version")
        code, out = _t_run(cfg, "apply", "hooky")
        assert code == EXIT_OK and not (d / "installed.marker").exists(), "an update must not wire a helper nobody wired: " + out
        assert "not wired into this machine" in out, out
        hooks.write_text(json.dumps({"permissions": {"allow": ["Bash(python3 " + str(d / "hooky.py") + ":*)"]}, "hooks": {}}), encoding="utf-8")
        _t_write(repo, "hooky/SKILL.md", "---\nname: hooky\n---\nv2b\n")
        _t_commit(repo, "another version")
        code, out = _t_run(cfg, "apply", "hooky")
        assert code == EXIT_OK and not (d / "installed.marker").exists(), "a permission rule naming the skill is not a hook: " + out
        hooks.write_text(json.dumps({"permissions": {"allow": ["Bash(python3 " + str(d / "hooky.py") + ":*)"]}}), encoding="utf-8")
        _t_write(repo, "hooky/SKILL.md", "---\nname: hooky\n---\nv2c\n")
        _t_commit(repo, "one more version")
        code, out = _t_run(cfg, "apply", "hooky")
        assert code == EXIT_OK and not (d / "installed.marker").exists(), "nor is it one in a settings file with no hooks section at all: " + out
        hooks.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [{"command": "python3 " + str(d.parent / "hooky_extra" / "x.py") + " emit"}]}]}}), encoding="utf-8")
        _t_write(repo, "hooky/SKILL.md", "---\nname: hooky\n---\nv2d\n")
        _t_commit(repo, "yet another version")
        code, out = _t_run(cfg, "apply", "hooky")
        assert code == EXIT_OK and not (d / "installed.marker").exists(), "a hook belonging to a longer-named skill is not this skill's: " + out
        hooks.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [{"command": "python3 " + str(d / "hooky.py") + " emit # hooky"}]}]}}), encoding="utf-8")
        _t_write(repo, "hooky/SKILL.md", "---\nname: hooky\n---\nv3\n")
        _t_commit(repo, "third version")
        code, out = _t_run(cfg, "apply", "hooky")
        assert code == EXIT_OK and (d / "installed.marker").exists(), "a wired helper is refreshed: " + out

    @case("changes names every commit since your copy")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_install(box, repo, "alpha")
        _t_write(repo, "alpha/alpha.py", "print('two')\n")
        _t_commit(repo, "the first reason")
        _t_write(repo, "alpha/alpha.py", "print('three')\n")
        _t_commit(repo, "the second reason")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "changes", "alpha")
        assert "2 change(s)" in out, out
        assert "the first reason" in out and "the second reason" in out, out

    @case("a commit subject outside plain ASCII is read whole, whatever this machine's own encoding")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        subject = "fix the \u201cquoted\u201d caf\u00e9 \u00c1 \u2014 \U0001F41B"
        _t_write(repo, "alpha/alpha.py", "print('two')\n")
        _t_commit(repo, subject)
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); import skill_update as u; "
                 "r = u.git(['log', '--format=%s', '-n', '1'], cwd=sys.argv[2]); "
                 "sys.stdout.buffer.write((r.stdout or '<nothing was read>').encode('utf-8'))")
        # A child with the encoding an ordinary Windows Python has, and a bare C locale elsewhere.
        env = dict(os.environ, PYTHONUTF8="0", PYTHONCOERCECLOCALE="0", LC_ALL="C", LANG="C")
        r = subprocess.run([sys.executable, "-c", probe, str(Path(__file__).resolve().parent), str(repo)],
                           env=env, capture_output=True, timeout=120)
        said = r.stdout.decode("utf-8", "replace").strip()
        assert r.returncode == 0 and said == subject, "read as {!r}, exit {}: {}".format(
            said, r.returncode, r.stderr.decode("utf-8", "replace")[-300:])

    @case("a published file whose name is outside plain ASCII belongs to its skill")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        _t_write(repo, "alpha/caf\u00e9.md", "notes\n")
        _t_commit(repo, "a file with an accent in its name")
        cfg = _t_cfg(box, str(repo))
        code, out = _t_run(cfg, "check")
        assert code == EXIT_OK and "NEW AND AVAILABLE (2)" in out, "no skill of its own is invented for the file: " + out
        _t_install(box, repo, "alpha")
        code, out = _t_run(cfg, "check")
        assert code == EXIT_OK and "CHANGED (0)" in out, "the installed copy reads as current: " + out

    @case("a branch that is not there is named, not guessed at")
    def _(box):
        if gitless:
            return "skipped -- no git"
        repo = _t_make_repo(box)
        cfg = _t_cfg(box, str(repo), {"branch": "trunk"})
        code, out = _t_run(cfg, "check")
        assert code == EXIT_FAILED and "no branch called 'trunk'" in out, out

    @case("with no repository set, it says so instead of failing")
    def _(box):
        cfg = _t_cfg(box, "")
        code, out = _t_run(cfg, "check")
        assert code == EXIT_UNWIRED and "Nothing to update from yet" in out, out
        code, out = _t_run(cfg, "status")
        assert code == EXIT_OK and "No check has run yet" in out, out

    @case("the download fallback works, and says what it cannot tell you")
    def _(box):
        arc = Path(box) / "snap"
        arc.mkdir(parents=True)
        payload = arc / "pack"
        _t_write(payload, "wrapper/alpha/SKILL.md", "---\nname: alpha\n---\nv2\n")
        _t_write(payload, "wrapper/alpha/alpha.py", "print('two')\n")
        tgz = arc / "snap.tar.gz"
        with tarfile.open(str(tgz), "w:gz") as tf:
            tf.add(str(payload / "wrapper"), arcname="wrapper")
        d = Path(box) / "skills" / "alpha"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: alpha\n---\nv1\n", encoding="utf-8")
        (d / "alpha.py").write_text("print('one')\n", encoding="utf-8")
        cfg = _t_cfg(box, "https://example.invalid/x.git",
                     {"archive_url": tgz.as_uri()})
        pub = fetch_archive(cfg, tgz.as_uri(), 60)
        assert pub.names == ["alpha"], pub.names
        assert "no history" in pub.note
        rep = survey(cfg, pub, Path(box) / "skills", set())
        assert [n for n, _ in rep.changed] == ["alpha"], rep.changed
        written = write_skill(pub, Path(box) / "skills", "alpha")
        assert (d / "alpha.py").read_text() == "print('two')\n", written

    @case("an archive aiming outside the folder is refused")
    def _(box):
        arc = Path(box) / "evil"
        arc.mkdir(parents=True)
        src = _t_write(arc, "ok.txt", "fine\n")
        tgz = arc / "evil.tar.gz"
        with tarfile.open(str(tgz), "w:gz") as tf:
            tf.add(str(src), arcname="../../escaped.txt")
        dest = Path(box) / "unpacked"
        dest.mkdir()
        try:
            with tarfile.open(str(tgz), "r:gz") as tf:
                safe_extract(tf, dest)
            raise AssertionError("it unpacked a path aiming outside")
        except Fetched.Error as e:
            assert "unsafe path" in str(e) or "outside" in str(e), str(e)
        assert not (Path(box) / "escaped.txt").exists()

    @case("the address for downloading a snapshot is worked out, or honestly not")
    def _(box):
        # One repository written both of the ways it is normally handed out -- the browser
        # address and the ssh one -- built from a single host and path so the two cases
        # cannot drift apart, and asserted to agree rather than merely to work.
        host, path = "github.com", "someone/their-skills.git"
        web = derive_archive_url("https://{}/{}".format(host, path), "main")
        assert web.endswith("/someone/their-skills/tar.gz/refs/heads/main"), web
        ssh = derive_archive_url("git@{}:{}".format(host, path), "main")
        assert ssh == web, "the two ways of writing one repository disagree: {} / {}".format(ssh, web)
        assert derive_archive_url("https://git.example.com/x/y.git", "main") == ""

    @case("doctor and status run on a machine with nothing set up")
    def _(box):
        cfg = _t_cfg(box, "")
        code, out = _t_run(cfg, "doctor")
        assert "NOT SET" in out, out
        code, out = _t_run(cfg, "status")
        assert code == EXIT_OK, out

    print("skill-update: {} case(s)\n".format(len(cases)))
    for name, fn in cases:
        box = Path(tempfile.mkdtemp(prefix="skill-update-test-"))
        try:
            note = fn(box)
            print("  ok    {}{}".format(name, "  [{}]".format(note) if note else ""))
        except AssertionError as e:
            failures.append((name, str(e)))
            print("  FAIL  {}\n          {}".format(name, str(e).strip().splitlines()[0]))
        except Exception as e:
            failures.append((name, "{}: {}".format(type(e).__name__, e)))
            print("  ERROR {}\n          {}: {}".format(name, type(e).__name__, e))
        finally:
            rmtree(box)
    if gitless:
        print("\n  git is not installed here, so the cases that need a repository were "
              "skipped.")
    print("\n{} passed, {} failed.".format(len(cases) - len(failures), len(failures)))
    return EXIT_FAILED if failures else EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
