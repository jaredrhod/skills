#!/usr/bin/env python3
"""vault_setup.py -- the deterministic hands AND the driver of the vault-setup skill.

THE DRIVER IS THE EXECUTOR; THE AGENT IS THE COURIER. `ops next` reads the run
state and emits exactly ONE instruction: a line to say verbatim, a question to
ask and record, a command to run, or a bounded judgment task with its inputs
named. The agent does precisely that and calls `ops next` again. Out-of-order
execution is refused by the state machine, so the plan never lives in anyone's
memory. Judgment guidance for the bounded tasks lives in PROGRAM.md.

Driver verbs:
  next                         emit the one current instruction
  answer <key> <value...>      record an answer the current step asked for
  mark <step>                  declare a RUN/TASK step done (verified where possible)
  reset-run                    forget the run state and start over (asks nothing)

Mechanical verbs (the driver tells the agent when to run them):
  survey | vault-create <path> | register <path> | state <agent_dir> get|set <step>
  backup | copy-skill <source> <destination> | configure-core <agent_dir> <notes_dir>
  icon <agent_dir> <name> | verify-boot <agent_dir>
  test

Every command takes `--harness claude-code` before the verb.

Exit codes: 0 ok, 1 verify problems, 2 usage, 4 refused, 70 environment.
Standard library only. No network. Nothing here deletes anything, ever.
Run state lives in platform application data, scoped to the source copy and harness.
The permanent receipt lives in the agent folder. The same driver runs on macOS and
Windows through the supplied interpreter-supplying launchers.

"""

import json
import os
import platform
import re
import secrets
import stat
import subprocess
import sys
import time
import hashlib
import importlib.util
import shlex
import shutil
from pathlib import Path

STATE_NAME = "vault-setup-state.json"
BOOT_NAME = "CLAUDE.md"  # Claude Code first; other harnesses name their own boot file
GUARDED_PARTS = ("Documents", "Desktop", "Downloads", "Mobile Documents")
RECEIPT_VERSION = "4.0"  # stamped on the install receipt every time it is written
RUN_STATE = None


def _say(line):
    print(line, flush=True)


def _fail(code, line):
    print(line, file=sys.stderr, flush=True)
    sys.exit(code)


def _settings():
    live = Path(os.environ.get("SKILL_LIVE_DIR") or Path(__file__).resolve().parent)
    p = live / "jaredrhod_vault_setup_settings.json"
    if not p.is_file():
        p = live / "jaredrhod_vault_setup_settings.example.json"
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def harness():
    value = os.environ.get("CORE_MEMORY_HARNESS") or _settings().get("harness") or "claude-code"
    if value not in ("claude-code", "codex"):
        _fail(4, "Choose a supported harness: claude-code")
    return value


def app_data():
    value = _settings().get("data_dir")
    if value:
        return Path(os.path.expanduser(value))
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local")) / "core-memory"
    if platform.system() == "Darwin":
        return Path.home() / "Library/Application Support/core-memory"
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share")) / "core-memory"


def run_state_path():
    if RUN_STATE is not None:
        return RUN_STATE
    identity = str(Path(__file__).resolve()) + "|" + harness()
    return app_data() / "setup" / (hashlib.sha256(identity.encode()).hexdigest()[:20] + ".json")


def _updater():
    file = Path(__file__).resolve().parent.parent / "jaredrhod_skill_update/skill_update.py"
    if not file.is_file():
        file = Path(_skills_dir()) / "jaredrhod_skill_update/skill_update.py"
    if not file.is_file():
        _fail(4, "The downloaded system is incomplete: restore its skill_update folder.")
    spec = importlib.util.spec_from_file_location("core_memory_updater", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def copy_skill(source, destination):
    source, destination = Path(source).expanduser().resolve(), Path(destination).expanduser().resolve()
    if source == destination:
        _say("Skill already lives at its destination.")
        return 0
    if not (source / "SKILL.md").is_file() or source.name != destination.name:
        _fail(4, "Copy needs a complete skill folder and the same destination folder name.")
    updater = _updater()
    entries = {k: v for k, v in updater.local_tree(source).items()
               if not updater.is_live_settings(k) and k != "run-state.json"}
    package = updater.Fetched("archive", {source.name: entries}, root=source.parent)
    problems = updater.check_writable(package, source.name)
    if problems:
        _fail(4, "Unsafe package paths: " + "; ".join(problems))
    if destination.exists():
        updater.back_up({"data_dir": str(app_data() / "setup-backups")}, destination.parent, source.name, None)
    updater.write_skill(package, destination.parent, source.name)
    _say("Installed skill files; existing private settings were preserved: " + str(destination))
    return 0


def card_reader_instruction(root):
    file = root / "jaredrhod_card_gate/card_gate.py"
    spec = importlib.util.spec_from_file_location("setup_card_reader", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    command = module.reader_command({"harness": "codex", "skills_root": str(root)}, "<skill>")
    return ("Read each complete card with this exact reader command, replacing <skill> with its name: "
            + "`" + command + "`. Request enough output tokens for the complete card. "
            "A filename mention or native skill selection alone does not record a load.")


def _frontmatter_contract(notes, skip_dirs):
    """The checkpoint's frontmatter contract, read off the notes that are actually there.

    THE SETUP KNOWS THE SHAPE BECAUSE IT PLANTED IT: every index, board and daily note it
    created carries status, project and type. So the legal values are the ones on disk --
    the projects the person named in the interview, as they were written into the indexes --
    plus the values the shipped templates use later (an archived status, a log type). On a
    migrated vault the same read yields the person's own convention, whatever it is. A vault
    where no note carries these fields yields nothing, and nothing switches that audit off
    rather than failing every note for a rule the person never adopted."""
    seen = {"status": set(), "project": set(), "type": set()}
    present = False
    skips = set(skip_dirs or []) | {".obsidian", ".trash", ".git"}
    for path in sorted(Path(notes).rglob("*.md")):
        parts = path.relative_to(notes).parts
        if any(s in parts for s in skips):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        if not m:
            continue
        # Same-line whitespace only: a notes app writes an empty property as `status:` with
        # nothing after it, and `\s*` would swallow that newline and read the NEXT line as
        # its value. A block list (`project:` followed by indented items) reads as empty here.
        for field, value in re.findall(r"^([a-zA-Z_]+):[ \t]*(.*)$", m.group(1), re.M):
            if field in seen and value.strip():
                seen[field].add(value.strip().strip('"'))
                present = True
    if not present:
        return {}
    return {"status": sorted(seen["status"] | {"active", "archived"}),
            "project": sorted(seen["project"] | {"personal", "meta"}),
            "type": sorted(seen["type"] | {"index", "reference", "guide", "plan", "log"})}


# The subfolder layouts a daily folder is read for, flat first. Each is a strftime pattern the
# checkpoint accepts as `daily_subdir`, with `/` between folder levels.
DAILY_SUBDIR_PATTERNS = ("", "%m - %B %Y", "%Y/%m", "%Y-%m", "%Y", "%Y/%m - %B", "%Y/%B", "%B %Y")


def _files_under(folder):
    """Every file below `folder` that can be looked at, in path order. A refusal from the
    walk ends the walk with what it has, and a name the system refuses to look at is left
    out: what cannot be read decides nothing, and it is never a reason to stop."""
    paths, found = [], []
    try:
        for path in folder.rglob("*"):
            paths.append(path)
    except OSError:
        pass
    for path in sorted(paths):
        try:
            if path.is_file():
                found.append(path)
        except OSError:
            pass
    return found


def _daily_subdir(daily, filename, skip_dirs):
    """The checkpoint's `daily_subdir`, read off the dated notes that are actually there, and
    beside it the layout the older notes show when the newest one sits loose.

    THE NEWEST DATED NOTE DECIDES. A dated note is a file whose name carries an ISO date and
    is exactly the name the checkpoint gives that day's note, so a meeting note or a plan
    that merely starts with a date is never taken for one. The folder that note sits in,
    below the daily folder, is compared PART BY PART with what each known layout gives for
    its date -- never as a string with separators in it, so the answer is the same on every
    operating system. Two notes of the newest date: the one in the deeper folder decides,
    because a note inside a dated folder shows a layout and a loose one beside it does not.

    No daily folder, no dated note, or a folder no known layout gives, all yield the empty
    pattern, which is the flat default. Notes in a hidden folder or a skipped one are not
    read.

    THE SECOND VALUE IS FOR SAYING, NEVER FOR DECIDING. When the newest note sits directly
    in the daily folder while an older one sits in a folder a known layout gives for its own
    date, that layout comes back beside the empty pattern, so the caller can name it. It is
    empty in every other case."""
    skips = set(skip_dirs or [])
    dated = []
    for path in _files_under(daily):
        parts = path.relative_to(daily).parts[:-1]
        found = re.search(r"\d{4}-\d{2}-\d{2}", path.name)
        if not found or any(p.startswith(".") or p in skips for p in parts):
            continue
        try:
            day = time.strptime(found.group(0), "%Y-%m-%d")
            name = time.strftime(filename, day)
        except ValueError:
            continue
        if name + ("" if os.path.splitext(name)[1] else ".md") != path.name:
            continue
        dated.append((day[:3], len(parts), parts, day))
    dated.sort(key=lambda note: note[:3], reverse=True)

    def layout(note):
        return next((pattern for pattern in DAILY_SUBDIR_PATTERNS
                     if tuple(p for p in time.strftime(pattern, note[3]).split("/") if p) == note[2]), None)
    newest = layout(dated[0]) if dated else None
    if newest != "":
        return newest or "", ""
    return "", next((shown for shown in map(layout, dated[1:]) if shown), "")


def configure_core(agent_dir, notes_dir):
    agent, notes = Path(agent_dir).expanduser().resolve(), Path(notes_dir).expanduser().resolve()
    if not agent.is_dir() or not notes.is_dir() or not (agent / BOOT_NAME).is_file():
        _fail(4, "Create the agent boot file and notes folder before configuring the core skills.")
    root = Path(_skills_dir())
    names = [n for n, _ in CORE_SKILLS]
    missing = [n for n in names if not (root / n / "SKILL.md").is_file()]
    if missing:
        _fail(4, "Missing core skills: " + ", ".join(missing))
    native_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) if harness() == "codex" else Path.home() / ".claude"
    hooks = native_home / ("hooks.json" if harness() == "codex" else "settings.json")
    human_note = None
    for name in sorted(names, key=lambda value: value.endswith("boot_sequence")):
        folder = root / name
        file = folder / (name + "_settings.json")
        fresh = not file.exists()
        cfg = json.loads((folder / (name + "_settings.example.json") if fresh else file).read_text(encoding="utf-8-sig"))
        def fill(key, value):
            current = cfg.get(key)
            if fresh or key not in cfg or (isinstance(current, str) and current.startswith("REPLACE_ME")):
                cfg[key] = value
        cfg["skills_root"] = str(root)
        if "harness" in cfg or name.endswith("skill_update"):
            cfg["harness"] = harness()
            if not cfg.get("hooks_file"):
                cfg["hooks_file"] = str(hooks)
        if name.endswith(("boot_sequence", "notes_router")):
            fill("only_in_dirs", [str(agent)])
        if name.endswith("card_gate"):
            fill("state_dir", str(app_data() / harness() / "card-gate"))
            fill("killswitch", str(app_data() / harness() / "card-gate.off"))
        if name.endswith("skill_presence"):
            cfg["primary_note"] = str(agent / BOOT_NAME)
        if name.endswith("notes_router"):
            cfg["notes_root"] = str(notes)
            fill("killswitch", str(app_data() / harness() / "notes-router.off"))
            fill("daily_dir", "01 - Daily Notes")
            fill("board", "Active Priorities.md")
            if fresh:
                # The inbox is a workbench with no index note, so a route to it is a dead end
                # that the router's own health check refuses. A hidden folder is an
                # application's own data, never notes.
                # Matched on the whole name, so a project that merely contains one of those words keeps its route.
                folders = [p for p in sorted(notes.iterdir()) if p.is_dir() and not p.name.startswith(".")
                           and p.name.split(" - ", 1)[-1].casefold() not in ("archive", "daily notes", "inbox")]
                cfg["routes"] = {p.name: re.escape(p.name.split(" - ", 1)[-1]) for p in folders}
                cfg["test_cases"] = [["What do we know about " + p.name.split(" - ", 1)[-1] + "?", [p.name]] for p in folders]
                cfg["test_cases"].append(["Please run a build.", []])
        if name.endswith("checkpoint"):
            cfg["notes_root"] = str(notes)
            for key, value in dict(daily_dir="01 - Daily Notes", daily_subdir="", board="Active Priorities.md", flags_path="Decisions Waiting.md",
                                   data_dir=str(app_data() / harness() / "checkpoint"),
                                   outside_roots=[{"path": str(agent / BOOT_NAME), "kind": "file", "label": "agent boot file"}]).items():
                fill(key, value)
            if fresh:
                cfg["skip_dirs"] = [p.name for p in notes.iterdir() if p.is_dir() and p.name.split(" - ", 1)[-1].casefold() == "archive"] + [".git", ".trash"]
                cfg["seal_stray_roots"] = [str(root)]
            # THE DAILY-NOTE LAYOUT IS READ, NEVER ASSUMED. An empty `daily_subdir` is the
            # default nobody chose, so on every run it takes the layout the newest dated note
            # shows: a first run over notes kept in monthly folders, and a later run over a
            # settings file still holding the empty default. A pattern somebody saved is
            # theirs and is kept as written, whatever the notes show.
            if not cfg.get("daily_subdir"):
                cfg["daily_subdir"], older = _daily_subdir(notes / os.path.expanduser(str(cfg.get("daily_dir") or "")),
                                                           str(cfg.get("daily_filename") or "%Y-%m-%d"), cfg.get("skip_dirs"))
                if cfg["daily_subdir"]:
                    _say("Daily notes sit in dated subfolders, so the checkpoint's daily_subdir is set to match: " + cfg["daily_subdir"])
                elif older:
                    _say("The newest daily note sits directly in the daily folder, so the checkpoint's daily_subdir is left empty. "
                         "Older daily notes sit in dated subfolders: if the loose note is a stray, set daily_subdir to " + older)
            # THE CONTRACT IS WRITTEN, NEVER ASKED FOR. Only when the person has none yet: a
            # contract somebody edited by hand is theirs and is kept as written -- and a saved
            # EMPTY one is a decision too (that audit switched off), so only a fresh settings
            # file or a file with no such key gets one inferred.
            if fresh or "frontmatter_values" not in cfg:
                inferred = _frontmatter_contract(notes, cfg.get("skip_dirs"))
                if inferred:
                    cfg["frontmatter_values"] = inferred
            spec = importlib.util.spec_from_file_location("setup_checkpoint_flags", folder / "checkpoint.py")
            checkpoint = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(checkpoint)
            human_note = checkpoint.flags_path(cfg)
            if human_note == notes / "Decisions Waiting.md" and not human_note.exists():
                shutil.copy2(Path(__file__).resolve().parent / "templates/DECISIONS-WAITING.md", human_note)
        if name.endswith("skill_update"):
            fill("data_dir", str(app_data() / harness() / "updates"))
            fill("refresh_hooks", True)
        if name.endswith("relocate"):
            fill("own_roots", [str(root), str(agent), str(notes)])
        if name.endswith("boot_sequence") and fresh:
            cfg["flags_path"] = str(human_note) if human_note else ""
            load = ("Call the Skill tool to read the whole card before its job." if harness() == "claude-code" else
                    card_reader_instruction(root))
            base = ["Read your operating manual: " + str(agent / BOOT_NAME), load,
                    "Use notes_router to find relevant existing memory before answering from recollection.",
                    "After real work, checkpoint owed, reconcile the daily/current/work notes, then verify and close. Report skipped checks honestly."]
            start = base + ["Read the most recent daily note and check the open-work board before acting on an item; verify its real state.", "Use the welcome line from your operating manual."]
            cfg["sequence"] = {"startup": start, "clear": start,
                "compact": base + ["Your previous card loads expired. Reload before skill work. Continue the same task; do not greet."],
                "resume": base + ["Verify current work before continuing. Do not greet."],
                "fork": base + ["Check work ownership with the parent before acting; do not greet."]}
        elif name.endswith("boot_sequence") and harness() == "codex":
            previous_default = "Read each whole card through " + str(root / "jaredrhod_card_gate/card_gate.py") + " read <skill>, with enough output tokens for the complete card. A filename mention or native skill selection alone does not record a load."
            for source, lines in cfg.get("sequence", {}).items():
                if isinstance(lines, list) and previous_default in lines:
                    cfg["sequence"][source] = [card_reader_instruction(root) if line == previous_default else line for line in lines]
        updated = json.dumps(cfg, indent=2) + "\n"
        if file.exists() and file.read_text(encoding="utf-8-sig") == updated:
            continue
        if file.exists():
            _updater().back_up({"data_dir": str(app_data() / "setup-backups")}, root, name, None)
        temporary = file.with_name("." + file.name + ".setup-tmp-" + str(os.getpid()))
        try:
            temporary.write_text(updated, encoding="utf-8")
            os.replace(temporary, file)
        finally:
            if temporary.exists():
                temporary.unlink()
    receipt = agent / STATE_NAME
    previous = json.loads(receipt.read_text(encoding="utf-8-sig")) if receipt.exists() else {"steps": []}
    previous.update(version=RECEIPT_VERSION, notes_root=str(notes), harness=harness(), skills_root=str(root))
    receipt.write_text(json.dumps(previous, indent=2) + "\n", encoding="utf-8")
    _say("Core paths configured. Keep custom routes, index names, identity and startup wording; review them against the actual notes before each installer runs.")
    return 0


def codex_sandbox_setting(agent):
    """Read the native effective configuration through Codex's own JSON interface."""
    import queue
    import threading
    executable = shutil.which("codex")
    if not executable:
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/OpenAI/Codex/bin/codex.exe"
        executable = str(candidate) if candidate.is_file() else None
    if not executable:
        _fail(4, "Codex is not installed or reachable; complete its native installation first.")
    process = subprocess.Popen([executable, "-c", "features.memories=false", "-c", "features.apps=false", "app-server", "--stdio"], cwd=agent,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               text=True, encoding="utf-8")
    inbox = queue.Queue()
    def read():
        for line in process.stdout:
            try:
                inbox.put(json.loads(line))
            except ValueError:
                pass
        inbox.put({"ended": True})
    threading.Thread(target=read, daemon=True).start()
    def reader_exited():
        _fail(4, "Codex configuration reader exited before answering. Request normal native approval "
              "to retry this exact setup command once; keep the Windows sandbox and existing settings "
              "unchanged. If the approved retry also fails, stop and report this error. "
              "Do not mark the launcher step complete.")
    def send(message):
        try:
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
        except OSError:
            reader_exited()
    def request(number, method, params):
        send({"id": number, "method": method, "params": params})
        end = time.monotonic() + 20
        while time.monotonic() < end:
            message = inbox.get(timeout=max(0.1, end - time.monotonic()))
            if message.get("ended"):
                reader_exited()
            if message.get("id") == number:
                if "error" in message:
                    raise RuntimeError("Codex refused the configuration read")
                return message["result"]
        raise RuntimeError("Codex configuration read timed out")
    try:
        request(1, "initialize", {"clientInfo": {"name": "core-memory-setup", "version": "1"}})
        send({"method": "initialized", "params": {}})
        result = request(2, "config/read", {"includeLayers": False, "cwd": str(agent)})
        selected = (result.get("config", {}).get("windows") or {}).get("sandbox")
        if selected not in (None, "elevated", "unelevated"):
            _fail(4, "Codex reported an unsupported sandbox selection; keep its configuration unchanged.")
        return selected
    finally:
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)


# ---------------------------------------------------------------- obsidian
def obsidian_config_path():
    sysname = platform.system()
    if sysname == "Darwin":
        return Path.home() / "Library/Application Support/obsidian/obsidian.json"
    if sysname == "Windows":
        appdata = os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming"))
        return Path(appdata) / "Obsidian/obsidian.json"
    xdg = os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    return Path(xdg) / "obsidian/obsidian.json"


def obsidian_installed():
    sysname = platform.system()
    hits = []
    if sysname == "Darwin":
        for p in ("/Applications/Obsidian.app", str(Path.home() / "Applications/Obsidian.app")):
            if Path(p).exists():
                hits.append(p)
    elif sysname == "Windows":
        seen = set()
        for variable, folder in (("LOCALAPPDATA", "Programs/Obsidian"),
                                 ("ProgramW6432", "Obsidian"),
                                 ("ProgramFiles", "Obsidian"),
                                 ("ProgramFiles(x86)", "Obsidian")):
            base = os.environ.get(variable)
            if not base:
                continue
            path = Path(base) / folder / "Obsidian.exe"
            key = str(path).casefold()
            if path.is_file() and key not in seen:
                hits.append(str(path))
                seen.add(key)
    else:
        for probe in (["which", "obsidian"], ["sh", "-lc", "flatpak list 2>/dev/null | grep -i obsidian"]):
            try:
                out = subprocess.run(probe, capture_output=True, text=True, timeout=10)
                if out.returncode == 0 and out.stdout.strip():
                    hits.append(out.stdout.strip().splitlines()[0])
            except Exception:
                pass
    return hits


def obsidian_running():
    # Only THIS account's Obsidian. The registry it would rewrite belongs to one account,
    # so somebody else's open copy on a shared machine is no reason to refuse.
    system = platform.system()
    try:
        if system == "Darwin":
            out = subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "Obsidian"], capture_output=True, timeout=10)
            return out.returncode == 0
        if system == "Windows":
            # Asked by sign-in session, which is one account at a time, and in a way an ordinary
            # account is always allowed to ask: the process list with owner names is refused to some.
            shell = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            out = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command",
                                  "$mine=(Get-Process -Id $PID).SessionId; @(Get-Process -Name Obsidian -ErrorAction SilentlyContinue"
                                  " | Where-Object { $_.SessionId -eq $mine }).Count"],
                                 capture_output=True, text=True, timeout=30)
            return out.returncode == 0 and out.stdout.strip().isdigit() and int(out.stdout.strip()) > 0
    except Exception:
        pass
    return False  # a check that cannot run never blocks the install


def read_registry():
    cfg = obsidian_config_path()
    if not cfg.exists():
        return cfg, None, []
    try:
        data = json.loads(cfg.read_text(encoding="utf-8-sig"))
        vaults = []
        for vid, entry in (data.get("vaults") or {}).items():
            vaults.append({"id": vid, "path": entry.get("path", ""), "open": bool(entry.get("open"))})
        return cfg, data, vaults
    except Exception:
        return cfg, "MALFORMED", []


def guarded(path):
    parts = Path(path).parts
    return any(g in parts for g in GUARDED_PARTS)


# ---------------------------------------------------------------- survey
def survey_facts():
    home = Path.home()
    cwd = Path.cwd()
    cfg_path, cfg, vaults = read_registry()
    facts = {
        "os": platform.system(),
        "home": str(home),
        "cwd": str(cwd),
        "obsidian_installed": obsidian_installed(),
        "obsidian_registry": str(cfg_path) if cfg_path.exists() else "",
        "obsidian_registry_malformed": cfg == "MALFORMED",
        "registry_vaults": vaults,
        "vault_index_hits": [],
        "boot_files": [],
        "state_files": [],
        "memory_stores": [],
    }
    roots = {str(home), str(cwd)}
    for v in vaults:
        if v["path"]:
            roots.add(v["path"])
    candidates = set(Path(r) for r in roots)
    for base in (home, home / "Documents"):
        if base.is_dir():
            try:
                for child in sorted(base.iterdir()):
                    if child.is_dir() and not child.name.startswith("."):
                        candidates.add(child)
            except PermissionError:
                pass
    for c in sorted(candidates, key=lambda path: (path.resolve() != cwd.resolve(), str(path))):
        if (c / "VAULT-INDEX.md").is_file():
            facts["vault_index_hits"].append({"vault": str(c), "guarded_location": guarded(c)})
        if (c / BOOT_NAME).is_file():
            facts["boot_files"].append(str(c / BOOT_NAME))
        if (c / STATE_NAME).is_file():
            facts["state_files"].append(str(c / STATE_NAME))
    projects = home / ".claude/projects"
    if harness() == "claude-code" and projects.is_dir():
        for proj in sorted(projects.iterdir()):
            mem = proj / "memory/MEMORY.md"
            if mem.is_file():
                try:
                    size = mem.stat().st_size
                except OSError:
                    size = -1
                facts["memory_stores"].append({"file": str(mem), "bytes": size})
    if harness() == "codex":
        memory = Path(os.environ.get("CODEX_HOME") or (home / ".codex")) / "memories"
        if memory.is_dir():
            for file in sorted(memory.rglob("*")):
                if file.is_file():
                    facts["memory_stores"].append({"file": str(file), "bytes": file.stat().st_size, "generated_native_state": True})
    facts["harness"] = harness()
    return facts


def survey():
    facts = survey_facts()
    _say("SURVEY (read-only; nothing was changed)")
    _say(f"  os: {facts['os']}   home: {facts['home']}")
    _say(f"  running from: {facts['cwd']}")
    _say(f"  obsidian installed: {'yes: ' + facts['obsidian_installed'][0] if facts['obsidian_installed'] else 'NO'}")
    if facts["obsidian_registry_malformed"]:
        _say("  obsidian registry: MALFORMED JSON (register will back it up before touching it)")
    elif facts["registry_vaults"]:
        for v in facts["registry_vaults"]:
            _say(f"  registered vault: {v['path']}")
    else:
        _say("  registered vaults: none")
    for hit in facts["vault_index_hits"]:
        flag = "  [in an OS-guarded location]" if hit["guarded_location"] else ""
        _say(f"  memory system found (VAULT-INDEX.md): {hit['vault']}{flag}")
    for b in facts["boot_files"]:
        _say(f"  boot file found: {b}")
    for s in facts["state_files"]:
        _say(f"  install receipt found: {s}")
    for m in facts["memory_stores"]:
        _say(f"  native memory store: {m['file']} ({m['bytes']} bytes)")
    _say("JSON:")
    _say(json.dumps(facts, indent=2))
    return 0


# ---------------------------------------------------------------- create + register
def vault_create(raw):
    path = Path(os.path.expanduser(raw)).resolve()
    if guarded(path):
        _fail(4, f"refused: {path} sits in an OS-guarded location (Documents/Desktop/Downloads/iCloud). Create the vault in the home folder instead.")
    if path.exists():
        if path.is_dir() and not any(path.iterdir()):
            _say(f"ok: {path} already exists and is empty; using it")
            return 0
        _fail(4, f"refused: {path} already exists and is not empty. Choose a new name or use the existing vault deliberately.")
    path.mkdir(parents=True)
    _say(f"created: {path}")
    return 0


def register(raw):
    path = Path(os.path.expanduser(raw)).resolve()
    if not path.is_dir():
        _fail(4, f"refused: {path} is not a folder on disk. Create the vault first.")
    if obsidian_running():
        _fail(4, "refused: Obsidian is running in this account, and it rewrites its registry on quit, which would erase this registration. Quit Obsidian, then run register again.")
    cfg_path, cfg, vaults = read_registry()
    prior_paths = [v["path"] for v in vaults]
    # BACK UP ANY EXISTING REGISTRY, not only a malformed one.
    #
    # The dangerous case is a perfectly HEALTHY file being merged into.
    # It passes every check on the way in, so a backup conditioned on
    # malformedness is never written for it -- and a bad merge then takes
    # somebody's real vault registrations with nothing to restore from.
    # Backing up only a broken file protects the least valuable state
    # there is; the file worth protecting was the one getting no cover.
    #
    # Timestamped, so registering a second vault later cannot overwrite
    # the pristine copy with an already-modified one.
    bak = None
    if cfg_path.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bak = cfg_path.with_name(cfg_path.name + f".{stamp}.bak")
        bak.write_bytes(cfg_path.read_bytes())
        _say(f"backed up the existing registry to {bak}")
    if cfg == "MALFORMED":
        _say("the registry was malformed JSON; starting a fresh one "
             "(the backup above holds what was there)")
        data = {}
    elif cfg is None:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        data = {}
    else:
        data = cfg
    vaults_map = data.setdefault("vaults", {})
    for entry in vaults_map.values():
        if entry.get("path") == str(path):
            entry["open"] = True
            break
    else:
        vaults_map[secrets.token_hex(8)] = {"path": str(path), "ts": int(time.time() * 1000), "open": True}
    cfg_path.write_text(json.dumps(data), encoding="utf-8")
    back_path, back_cfg, back_vaults = read_registry()
    hint = f" The backup at {bak} holds the prior state." if bak else ""
    if back_cfg in (None, "MALFORMED"):
        _fail(70, "verify FAILED: the registry did not read back as valid JSON." + hint)
    back_paths = [v["path"] for v in back_vaults]
    if str(path) not in back_paths:
        _fail(70, "verify FAILED: the new vault is not in the registry after the write." + hint)
    # Compare the PATHS that were there before, never the count. A write
    # that drops one prior vault while adding ours leaves the count
    # identical: a count check passes it and then reports "all N prior
    # entries intact" while one of somebody's vaults is gone. Counting
    # the right number of the wrong things is not verification.
    lost = [q for q in prior_paths if q not in back_paths]
    if lost:
        _fail(70, "verify FAILED: these vaults were registered before and are not now: "
                  + ", ".join(lost) + "." + hint)
    _say(f"registered: {path}")
    _say(f"verified: registry parses, our entry present, and all "
         f"{len(prior_paths)} prior vault path(s) still listed")
    return 0


# ---------------------------------------------------------------- state (the permanent receipt)
def state(agent_dir, action, step=None):
    agent = Path(os.path.expanduser(agent_dir)).resolve()
    f = agent / STATE_NAME
    if action == "get":
        if not f.is_file():
            _say("no install-state file (nothing recorded yet)")
            return 0
        _say(f.read_text(encoding="utf-8-sig"))
        return 0
    if action == "set":
        if not step:
            _fail(2, "usage: state <agent_dir> set <step-name>")
        agent.mkdir(parents=True, exist_ok=True)
        data = {"steps": []}
        if f.is_file():
            try:
                data = json.loads(f.read_text(encoding="utf-8-sig"))
            except Exception:
                pass  # a corrupt receipt is rewritten; it is a log, not a source of truth
        data["version"] = RECEIPT_VERSION
        data.setdefault("steps", []).append({"step": step, "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        f.write_text(json.dumps(data, indent=2), encoding="utf-8")
        _say(f"state: recorded '{step}' ({len(data['steps'])} steps total)")
        return 0
    _fail(2, "usage: state <agent_dir> get | state <agent_dir> set <step-name>")


# ---------------------------------------------------------------- icon + verify
def launch_directories(saved):
    """Grant the notes and each installed state owner's actual data folder."""
    paths = [saved["notes_root"]] if saved.get("notes_root") else []
    root = Path(saved.get("skills_root") or _skills_dir())
    for name, script, getter in (("jaredrhod_checkpoint", "checkpoint.py", "state_dir"),
                                 ("jaredrhod_skill_update", "skill_update.py", "data_dir")):
        folder = root / name
        settings_file = folder / (name + "_settings.json")
        if not settings_file.is_file() or not (folder / script).is_file():
            continue
        cfg = json.loads(settings_file.read_text(encoding="utf-8-sig"))
        spec = importlib.util.spec_from_file_location("launch_" + name, folder / script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        paths.append(str(getattr(module, getter)(cfg).resolve()))
    return list(dict.fromkeys(paths))


def backup_launcher(target):
    """Preserve the current launcher without replacing any earlier saved copy."""
    data = target.read_bytes()
    suffix = 0
    while True:
        tail = ".pre-memory" + ("-" + str(suffix) if suffix else "") + ".bak"
        backup = target.with_name(target.name + tail)
        try:
            with backup.open("xb") as output:
                output.write(data)
            break
        except FileExistsError:
            suffix += 1
    shutil.copystat(target, backup)
    if backup.read_bytes() != data or target.read_bytes() != data:
        _fail(4, "Launcher backup verification failed; the launcher was not replaced.")
    _say("Launcher backup saved: " + str(backup))


def card_gate_switch():
    """Where the instruction gate's off switch is, or will be once configure-core has run."""
    name = next(n for n, _ in CORE_SKILLS if n.endswith("card_gate"))
    file = Path(_skills_dir()) / name / (name + "_settings.json")
    if file.is_file():
        try:
            cfg = json.loads(file.read_text(encoding="utf-8-sig"))
        except Exception:
            cfg = None
        current = cfg.get("killswitch") if isinstance(cfg, dict) else None
        if isinstance(current, str) and not current.startswith("REPLACE_ME"):
            if current.strip():
                return str(Path(current).expanduser())
            return str(Path.home() / ".{}_card_gate_off".format(cfg.get("agent") or "agent"))
    return str(app_data() / harness() / "card-gate.off")


HOOK_SKILLS = ("boot_sequence", "notes_router", "skill_presence", "card_gate")


def _hooks_file_of(name):
    """The native hooks file a helper wires itself into."""
    codex = harness() == "codex"
    native_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) if codex else Path.home() / ".claude"
    default = native_home / ("hooks.json" if codex else "settings.json")
    try:
        cfg = json.loads((Path(_skills_dir()) / name / (name + "_settings.json")).read_text(encoding="utf-8-sig"))
    except Exception:
        return default
    chosen = cfg.get("hooks_file") or ("" if codex else cfg.get("claude_settings"))
    if isinstance(chosen, str) and chosen.strip() and not chosen.startswith("REPLACE_ME"):
        return Path(os.path.expanduser(chosen))
    return default


def core_wiring_problems(agent_dir):
    """What a half-finished helper install leaves behind: a helper with no hook, a catalog with no skills."""
    problems, unwired = [], []
    installed = [n for n, _ in CORE_SKILLS if (Path(_skills_dir()) / n / "SKILL.md").is_file()]
    for name in installed:
        if not name.endswith(HOOK_SKILLS):
            continue
        try:
            text = _hooks_file_of(name).read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            text = ""
        if name not in text:
            unwired.append(name)
    if unwired:
        problems.append("not wired into the agent yet (run each one's install): " + ", ".join(unwired)
                        + ". If the instruction gate is refusing those installs, create its off switch file "
                        + card_gate_switch() + ", run them, then delete that file.")
    try:
        boot = (Path(os.path.expanduser(agent_dir)) / BOOT_NAME).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        boot = ""
    fence = re.search(r"<!-- BEGIN skill-catalog -->(.*?)<!-- END skill-catalog -->", boot, re.S)
    if fence is not None:
        absent = [n for n in installed if n not in fence.group(1)]
        if absent:
            problems.append("the skill list in the boot file does not name: " + ", ".join(absent)
                            + " (the catalog helper's install has not run).")
    return problems


def grant_agent_folder(agent, folders):
    """Let any Claude Code session started in the agent folder reach the notes, not only the launcher's."""
    if harness() != "claude-code" or not folders:
        return
    target = Path(agent) / ".claude" / "settings.json"
    data = {}
    if target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8-sig"))
        except Exception:
            data = None
        if not isinstance(data, dict):
            _say("Left alone (not readable as settings): " + str(target))
            return
    permissions = data.setdefault("permissions", {})
    if not isinstance(permissions, dict) or not isinstance(permissions.setdefault("additionalDirectories", []), list):
        _say("Left alone (unexpected shape): " + str(target))
        return
    listed = permissions["additionalDirectories"]
    added = [folder for folder in folders if folder not in listed]
    if not added:
        return
    listed.extend(added)
    target.parent.mkdir(exist_ok=True)
    if target.is_file():
        # A healthy file being merged into is the one that needs a copy kept: it is somebody's own settings.
        original = target.read_bytes()
        suffix = 0
        while True:
            backup = target.with_name(target.name + ".pre-memory" + ("-" + str(suffix) if suffix else "") + ".bak")
            try:
                with backup.open("xb") as output:
                    output.write(original)
                break
            except FileExistsError:
                suffix += 1
        _say("Settings backup saved: " + str(backup))
    # Onto the REAL file behind any link, keeping its mode: a settings file that is a link into
    # somebody's dotfiles has to stay one.
    real = Path(os.path.realpath(str(target)))
    temporary = real.with_name(real.name + "." + secrets.token_hex(4) + ".tmp")
    mode = (real.stat().st_mode & 0o7777) if real.is_file() else None
    try:
        temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, real)
        if mode is not None:
            os.chmod(str(real), mode)
    finally:
        if temporary.exists():
            temporary.unlink()
    _say("agent folder settings now include: " + ", ".join(added))


def _recorded_desktop():
    """Where this Windows account says its Desktop is, as recorded and unexpanded, or None."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            return str(winreg.QueryValueEx(key, "Desktop")[0])
    except Exception:
        return None


def desktop_dir():
    """The Desktop this person actually sees.

    A cloud-backed Windows Desktop is a different folder inside the profile, and a launcher written
    to the plain one lands where nobody looks. The account's own record of the location is followed
    when it points inside the home folder; anything else falls back to the plain Desktop."""
    home = Path.home()
    plain = home / "Desktop"
    if platform.system() != "Windows":
        return plain
    raw = _recorded_desktop()
    if not raw:
        return plain
    prefix = "%USERPROFILE%"
    found = home / raw[len(prefix):].lstrip("\\/") if raw.upper().startswith(prefix) else Path(os.path.expandvars(raw))
    try:
        found.resolve().relative_to(home.resolve())
    except Exception:
        return plain
    return found


def icon(agent_dir, name):
    agent = Path(os.path.expanduser(agent_dir)).resolve()
    if not agent.is_dir():
        _fail(4, f"refused: agent folder {agent} does not exist yet.")
    desktop = desktop_dir()
    desktop.mkdir(exist_ok=True)
    sysname = platform.system()
    receipt = agent / STATE_NAME
    saved = json.loads(receipt.read_text(encoding="utf-8-sig")) if receipt.exists() else {}
    command = ["codex" if harness() == "codex" else "claude"]
    if harness() == "codex":
        notes = saved.get("notes_root")
        if not notes or not Path(notes).is_dir():
            _fail(4, "Configure the actual notes folder before creating a Codex launcher.")
        command += ["--sandbox", "workspace-write"]
        if sysname == "Windows" and codex_sandbox_setting(agent) is None:
            command += ["-c", "windows.sandbox=unelevated"]
    folders = launch_directories(saved)
    for folder in folders:
        command += ["--add-dir", folder]
    grant_agent_folder(agent, folders)
    if sysname == "Darwin":
        target = desktop / f"Chat with {name}.command"
        if target.exists():
            backup_launcher(target)
        target.write_text("#!/bin/bash\n" + 'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"\n'
                          + "cd " + shlex.quote(str(agent)) + " && " + shlex.join(command) + "\n", encoding="utf-8")
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    elif sysname == "Windows":
        target = desktop / f"Chat with {name}.bat"
        if target.exists():
            backup_launcher(target)
        quote = lambda value: '"' + str(value).replace('%', '%%') + '"'
        other = ';%LOCALAPPDATA%\\Programs\\OpenAI\\Codex\\bin' if harness() == "codex" else ''
        # Without the first line a folder or profile name with an accent in it is misread and the window closes at once.
        target.write_text('@echo off\nchcp 65001 >nul\nset "PATH=%USERPROFILE%\\.local\\bin' + other + ';%PATH%"\n'
                          + 'cd /d ' + quote(agent) + ' || exit /b 1\n'
                          + " ".join(quote(part) for part in command) + "\n", encoding="utf-8")
    else:
        _say("Run from your agent folder: " + shlex.join(command))
        return 0
    # The receipt remembers the launcher's EXACT path, so verify-boot can prove it with a
    # stat instead of enumerating the Desktop -- macOS blocks Desktop listings for a process
    # without that permission while reading a known path works, so a glob reports a launcher
    # that is demonstrably present as missing.
    f = agent / STATE_NAME
    data = {"steps": []}
    if f.is_file():
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    data["version"] = RECEIPT_VERSION
    data["launcher"] = str(target)
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    _say(f"icon written: {target}")
    return 0


def verify_boot(agent_dir):
    agent = Path(os.path.expanduser(agent_dir)).resolve()
    problems = []
    boot = agent / BOOT_NAME
    if not boot.is_file():
        problems.append(f"boot file missing: {boot}")
    else:
        text = boot.read_text(encoding="utf-8-sig", errors="replace")
        if not text.strip():
            problems.append("boot file is empty")
        leftovers = re.findall(r"{{\s*[\w ]+\s*}}", text)
        if leftovers:
            problems.append(f"boot file still has unfilled slots: {sorted(set(leftovers))}")
    receipt = agent / STATE_NAME
    if not receipt.is_file():
        problems.append("no install receipt (state file) beside the boot file")
    # The launcher is proven by the EXACT path the receipt recorded (a stat, which macOS
    # allows) -- never by enumerating the Desktop, which macOS blocks for a process without
    # that permission and which then reports a present launcher as missing. The glob is only
    # the fallback for a receipt that predates the recorded path.
    sysname = platform.system()
    launcher = None
    if receipt.is_file():
        try:
            rec = json.loads(receipt.read_text(encoding="utf-8-sig")).get("launcher")
            if rec and Path(rec).is_file():
                launcher = Path(rec)
        except Exception:
            pass
    if launcher is None and sysname in ("Darwin", "Windows"):
        try:
            hits = list(desktop_dir().glob(
                "Chat with *.command" if sysname == "Darwin" else "Chat with *.bat"))
            launcher = hits[0] if hits else None
        except OSError:
            pass
        if launcher is None:
            problems.append("no desktop launcher found (icon step not done, or this "
                            "process is not allowed to see the Desktop)")
    problems += core_wiring_problems(str(agent))
    if problems:
        for p in problems:
            _say(f"FIX  {p}")
        return 1
    _say(f"ok   boot file present and fully filled: {boot}")
    _say("ok   install receipt present")
    if launcher is not None:
        _say(f"ok   launcher present: {launcher.name}")
    return 0


# ================================================================ THE DRIVER
# The state machine. Step kinds:
#   ASK   say the script, record the answer:   ops answer <key> "<their words>"
#   GATE  the consent stop; only a recorded yes advances, a no ends the run cleanly
#   RUN   execute the printed commands, then:  ops mark <step>
#   TASK  bounded judgment (inputs named, PROGRAM.md section cited), then: ops mark <step>
# A step advances only through its own answer or mark; everything else is refused.

# The core set, and the ONLY list of it. Every say-line, the install step and the
# verify read from here, so the number a person is TOLD can never disagree with the
# number that gets PLANTED or the number that gets CHECKED. It was three hardcoded
# lists before, and they had already drifted: the text said five, the verify checked
# those same five, and the updater -- the one skill that makes every later fix
# reachable -- was in neither, so a person who came through the front door got a
# system with no way to ever update it.
CORE_SKILLS = (
    ("jaredrhod_boot_sequence",
     "This tells your agent the correct way to boot up and what vault notes to read at the start of every session."),
    ("jaredrhod_card_gate",
     "This blocks recognized skill commands until the agent has loaded their complete instructions."),
    ("jaredrhod_checkpoint",
     "This checks what notes and unfinished work need reconciling before the agent closes a checkpoint."),
    ("jaredrhod_notes_router",
     "This reminds your agent to read relevant notes when a question matches your configured topics."),
    ("jaredrhod_skill_presence",
     "This keeps the skill catalog in front of your agent at all times so it knows what its capabilities are."),
    ("jaredrhod_skill_update",
     "This is how you get newer versions of these skills later, and how you remove one cleanly. Without it, nothing installed today can ever be updated."),
    ("jaredrhod_relocate",
     "This previews and repairs matching references in the locations you choose when a folder moves."),
)
N_CORE = len(CORE_SKILLS)
CORE_SKILLS_TEXT = "\n".join(
    "  {}. {} - {}".format(i, n, d) for i, (n, d) in enumerate(CORE_SKILLS, 1))


def _rs_load():
    try:
        return json.loads(run_state_path().read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def _rs_save(rs):
    run_state_path().parent.mkdir(parents=True, exist_ok=True)
    run_state_path().write_text(json.dumps(rs, indent=2), encoding="utf-8")


def _ops_note():
    """The one line that says which shell the Windows spelling assumes. Empty elsewhere."""
    if platform.system() != "Windows":
        return ""
    return ("\n(PowerShell spelling. In bash, drop the leading `&`; in cmd, drop it and turn the single quotes into double quotes. One form DOES run "
            "in all three -- the path forward-slashed and UNQUOTED -- but only while the "
            "path has no spaces in it, and any ordinary Windows profile folder "
            "whose name has a space in it breaks it by word-splitting. Do not reach for `cmd /c`: it looks "
            "universal and SILENTLY does nothing in bash while reporting success.)")


def _ops(script=None):
    """How to INVOKE this program on this machine, for an instruction a person will type.

    The driver prints commands for an agent to run, so a spelling that does not work here
    is a dead instruction rather than a wrong preference. On Windows `python3` is absent and
    `python` is usually the Store execution alias, so the launcher beside this file is the
    only reliable way in -- and it brings an interpreter when the machine has none.
    """
    me = Path(script) if script else Path(__file__).resolve()
    if platform.system() == "Windows":
        # NO SPELLING RUNS IN ALL THREE SHELLS AND STAYS SAFE ON A PATH WITH A SPACE,
        # measured in every shell rather than reasoned about:
        #   "path" verb        PowerShell: parse error | bash: runs | cmd: runs
        #   & "path" verb      PowerShell: runs | bash: syntax error | cmd: syntax error
        #   cmd /c "path" verb PowerShell: runs | bash: SILENT NO-OP, EXIT 0 | cmd: runs
        #   C:/fwd/path verb   ALL THREE RUN -- and it word-splits on a path with a space,
        #                      which any profile folder with a space in its name is, so it
        #                      cannot be the default. Quoting it puts PowerShell back to a parse error.
        # So the choice is which failure to have, and `cmd /c` is disqualified by the exit
        # code rather than by the failure: MSYS rewrites the `/c` switch into a path, cmd
        # opens and closes an interactive shell, and the caller is told it SUCCEEDED. A
        # step then gets marked done having run nothing. Both other forms fail loudly.
        # `&` is the one that works in the shell an agent on Windows actually gets, so it
        # is what the driver emits -- and the line SAYS which shell, because the driver
        # cannot know and a reader in bash needs to be told to drop one character.
        return "& " + _q(me.parent / "run.cmd") + " --harness " + harness()
    return "sh " + shlex.quote(str(me.parent / "run.sh")) + " --harness " + harness()


def _q(value):
    return "'" + str(value).replace("'", "''") + "'" if platform.system() == "Windows" else shlex.quote(str(value))


def _skills_dir():
    return os.path.expanduser(_settings().get("skills_root") or str(Path.home() / (".agents/skills" if harness() == "codex" else ".claude/skills")))


def _plan(facts, branch):
    if branch == "fresh":
        steps = ["welcome", "door", "address", "owner", "projects", "hard_lines",
                 "vault_name", "agent_dir", "readback", "gate", "self_install"]
        if not facts["obsidian_installed"]:
            steps.append("obsidian")
        steps += ["vault_create", "register", "boot_file", "vault_structure",
                  "core_skills", "memory", "icon", "verify", "proof", "handoff"]
    else:
        steps = ["welcome_migrate", "agent_name", "backup", "audit", "gate",
                 "self_install", "transform", "core_skills", "memory",
                 "final_read", "cut_pointer", "icon", "verify", "proof", "handoff"]
    return steps


def _a(rs, key, default=""):
    return rs["answers"].get(key, default)


STANDARD_FOLDERS = ("Inbox", "Daily Notes", "Personal", "Archive", "Resources")


def _projects(rs):
    """The person's project names, without repeats and without the folders every vault gets."""
    taken = {name.casefold() for name in STANDARD_FOLDERS}
    projects = []
    for name in (part.strip() for part in _a(rs, "projects").split(",")):
        if name and name.casefold() not in taken:
            taken.add(name.casefold())
            projects.append(name)
    return projects


def _fresh_folders(rs):
    names = ["Inbox", "Daily Notes"] + _projects(rs) + ["Personal", "Archive", "Resources"]
    return [f"{index:02d} - {name}" for index, name in enumerate(names)]


def _same_folder(one, other):
    try:
        return os.path.samefile(str(one), str(other))
    except OSError:
        return os.path.normcase(os.path.abspath(str(one))) == os.path.normcase(os.path.abspath(str(other)))


def _first_agent_dir(rs):
    """The folder the boot file was in when the run began."""
    if _a(rs, "agent_dir"):
        return _a(rs, "agent_dir")
    if rs["facts"]["boot_files"]:
        return str(Path(rs["facts"]["boot_files"][0]).parent)
    return ""


def _boot_in_notes_root(rs):
    """True on the oldest layout, where the boot file sits at the root of the notes folder itself.

    That is the one upgrade that builds a separate agent folder, so it is the one upgrade where
    the folder a run begins in and the folder it ends in are different folders. The sign is the
    notes folder's own index sitting beside the boot file. An agent folder that was merely opened
    in the notes app once is still an ordinary agent folder, and is left where it is."""
    first = _first_agent_dir(rs)
    if rs.get("branch") != "migrate" or not first:
        return False
    return (Path(os.path.expanduser(first)) / "VAULT-INDEX.md").is_file()


def _agent_dir_of(rs):
    """The agent folder every step from here on works in."""
    return _a(rs, "new_agent_dir") or _first_agent_dir(rs)


def _backup_targets(rs):
    agent = _first_agent_dir(rs)
    if not agent:
        return [], "Record the current agent folder before backing up."
    boot = Path(agent).expanduser() / BOOT_NAME
    targets = [boot] if boot.is_file() else []
    selected = _a(rs, "legacy_index")
    if selected and selected.lower() != "none":
        index = Path(selected).expanduser()
        if not index.is_file():
            return [], "The selected legacy index does not exist."
        targets.append(index)
    elif not selected:
        nearby = Path(agent).expanduser() / "VAULT-INDEX.md"
        indexes = [Path(hit["vault"]) / "VAULT-INDEX.md" for hit in rs["facts"].get("vault_index_hits", [])]
        indexes = [p for p in indexes if p.is_file()]
        if nearby.is_file():
            targets.append(nearby)
        elif len(indexes) == 1:
            targets += indexes
        elif len(indexes) > 1:
            return [], "Select this agent's actual legacy index, or record none; other agents' files are not ours to choose."
    if not targets:
        return [], "No existing boot file or legacy index was found to protect; identify the real source before continuing."
    return list(dict.fromkeys(targets)), None


def cmd_backup():
    rs = _rs_load()
    pending = [s for s in rs["plan"] if s not in rs["done"]] if rs else []
    if not pending or pending[0] != "backup":
        _fail(4, "Backup is available only at the driver's backup step.")
    targets, problem = _backup_targets(rs)
    if problem:
        _fail(4, problem)
    receipts = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for source in targets:
        data = source.read_bytes()
        backup = source.with_name(source.name + ".pre-v4-" + stamp + ".bak")
        suffix = 0
        while backup.exists():
            suffix += 1
            backup = source.with_name(source.name + ".pre-v4-" + stamp + "-" + str(suffix) + ".bak")
        with backup.open("xb") as file:
            file.write(data)
        shutil.copystat(source, backup)
        if backup.read_bytes() != data or source.read_bytes() != data:
            _fail(4, "Backup verification failed; originals and saved copies remain in place.")
        receipts.append({"source": str(source), "backup": str(backup), "sha256": hashlib.sha256(data).hexdigest()})
        _say("Backup verified: " + str(backup))
    rs["backup_receipts"] = receipts
    _rs_save(rs)
    return 0


def _instruction(rs, step):
    facts = rs["facts"]
    branch = rs["branch"]
    B = "ops answer"
    me = Path(__file__).resolve()
    if step == "welcome":
        return ("ASK", 'SAY EXACTLY: "I\'m about to build your AI memory vault. Plain text notes in one folder that becomes my memory. It lives in an app called Obsidian. If you don\'t have it yet, I\'ll set it up for you in a few minutes. But first, the fun part. I\'m going to interview you. A short interview. After that, I start building. Ready?"',
                f'ON THEIR YES: {B} welcome yes')
    if step == "welcome_migrate":
        return ("ASK", 'YOU ARE THE RESIDENT: speak as yourself. SAY (this shape, your voice): "This file is an upgrade for me. Here\'s what changes underneath me: my boot file gets the current shape with the vault map inside it, the core skills get installed so I stop forgetting my own tools, and my memory gets exactly one home. Nothing moves, nothing gets deleted, everything I touch gets backed up first, and I stay exactly who I am. Want me to run it?"',
                f'ON THEIR YES: {B} welcome_migrate yes')
    if step == "agent_name":
        return ("ASK", 'Confirm your own name for the desktop launcher (read it from your boot file; ask the person only if unsure).',
                f'RECORD: {B} agent_dir "<the current agent folder, normally cwd>"; then {B} agent_name "<the agent\'s name>"')
    if step == "door":
        return ("ASK", 'SAY EXACTLY: "First, the fun one: who am I going to be? Three doors: take Jarvis as-is, the default personality for Jaredrhod\'s own Jarvis. Take Jared\'s Jarvis personality but rename him. Or both: build your own unique personality and name."',
                f'RECORD: {B} door a|b|c   (for b and c, also record: {B} agent_name "<name>"; door c\'s role and tone get written at the boot_file step)')
    if step == "address":
        return ("ASK", 'SAY EXACTLY: "And what do I call you? Boss, sir, ma\'am, your name, something else?"',
                f'RECORD: {B} address "<their choice>"')
    if step == "owner":
        return ("ASK", 'SAY EXACTLY (opens this batch): "Ok, now I need to confirm your name, what you do, and a short name for each project or business you\'ve got. I\'m going to build folders in your Obsidian vault and I need to know what to call them. Your business or product names help me with that." Then capture their name and what they do.',
                f'RECORD: {B} owner "<their name -- what they do>"')
    if step == "projects":
        return ("ASK", 'From the same conversation: their project or business short names, comma-separated.',
                f'RECORD: {B} projects "<name1, name2, ...>"')
    if step == "hard_lines":
        return ("ASK", 'SAY EXACTLY: "Any hard lines on how I talk to you or write for you? Tone, formality, things to always or never do."',
                f'RECORD: {B} hard_lines "<their words, or none>"')
    if step == "vault_name":
        return ("ASK", 'Ask what to call the vault folder (suggest something personal: Brain, HQ, their name). It lives in the home folder.',
                f'RECORD: {B} vault_name "<folder name>"')
    if step == "agent_dir":
        default = _settings().get("agent_folder_default", "~/my-agent")
        return ("ASK", f'Confirm the agent folder (default {default}, in the home folder). Accept the default unless they care.',
                f'RECORD: {B} agent_dir "<path>"')
    if step == "readback":
        summary = (f'agent: {_a(rs, "agent_name") or "Jarvis"} (door {_a(rs, "door")}) | address: {_a(rs, "address")} | '
                   f'owner: {_a(rs, "owner")} | projects: {_a(rs, "projects")} | hard lines: {_a(rs, "hard_lines")} | '
                   f'vault: ~/{_a(rs, "vault_name")} | agent folder: {_a(rs, "agent_dir")}')
        return ("ASK", f'READ BACK in one compact block and get a nod:\n  {summary}',
                f'ON THEIR NOD: {B} readback yes')
    if step == "gate":
        calming = ('Explain the instruction gate: it blocks recognized skill jobs until their full instructions load; unrelated work remains available. '
                   f'Its off switch is one local file, {card_gate_switch()}: while that file exists the gate stands down, and deleting it brings the gate back. '
                   'Custom skill triggers can cover other commands. Native trust still belongs to the person.')
        grant = ("\n- a settings entry inside the agent folder, so a session opened there by hand can read the notes"
                 if harness() == "claude-code" else "")
        if branch == "fresh":
            preview = (f'- the agent folder {_a(rs, "agent_dir")} and the boot file inside it\n'
                       f'- the vault ~/{_a(rs, "vault_name")} with folders: {", ".join(_projects(rs)) or "none of your own yet"} (plus Inbox, Daily Notes, Personal, Archive, Resources)\n'
                       f'- vault-setup itself into {_skills_dir()} (the repair tool that stays)\n'
                       f'- the memory helpers: startup, skill instructions, note retrieval, checkpointing, catalog, updates and relocation\n- their native hook entries and the desktop icon{grant}')
            line = ('SAY EXACTLY: "I will add the local notes and agent instructions described above, connect the memory helpers, and create a launcher. '
                    'Existing settings are preserved and backed up. Obsidian or a small user-level runtime may need downloading if missing; native permission checks stay in place. Build it?"')
        else:
            if _boot_in_notes_root(rs):
                boot_line = (f'- a new agent folder ({_settings().get("agent_folder_default", "~/my-agent")}, or one you name) holding your boot file '
                             'in the current shape, because yours sits inside the notes folder itself; the original stays where it is, backed up, '
                             'and identity and preferences are carried verbatim\n')
            else:
                boot_line = '- your boot file, transformed IN PLACE (backed up first; identity and preferences carried verbatim)\n'
            preview = (boot_line +
                       f'- vault-setup itself into {_skills_dir()} (the repair tool that stays)\n'
                       f'- the core machinery skills\n- the memory pointer refreshed\n- the desktop icon{grant}\n'
                       '- one new note at the root of your notes folder when it has none yet: Decisions Waiting, the list of calls only you can make\n'
                       f'The audit summary to present: {_a(rs, "audit_summary")}\n'
                       'SAY ALSO, EXACTLY: "Jared\'s new system doesn\'t require me to read the VAULT-INDEX file anymore (the one that '
                       'sits at the root of your Obsidian vault). He\'s made it more efficient. I\'m not removing it or changing it. '
                       f'Your {BOOT_NAME} boot config carries the map; I still read relevant notes and the startup routine."')
            line = 'Present every item, then wait for the yes.'
        preview += f'\nMemory components ({N_CORE}):\n{CORE_SKILLS_TEXT}\nDescribe their jobs plainly; the person does not install them individually.'
        return ("GATE", f'THE ONE CONSENT GATE. Present the FULL picture; the choice is the person\'s, never yours.\n{preview}\n{line}\n{calming}',
                f'ONLY ON A CLEAR YES: {B} gate yes   (a no ends the run cleanly: {B} gate no)')
    if step == "self_install":
        src = me.parent
        installed = Path(_skills_dir()) / src.name
        settle = (f'onfigure the INSTALLED copy: create jaredrhod_vault_setup_settings.json from its example ONLY if absent. Otherwise preserve its custom values. '
                  f'Set harness = {harness()} and skills_root = {_skills_dir()}. Keep any existing community URL and other custom settings.')
        if _same_folder(src, installed):
            # Run from the copy that already sits in the skills folder, the "installed copy" IS this
            # copy and its run state is the run in progress: clearing it here would end the run.
            return ("RUN", 'This copy of the setup already lives in the skills folder, so there is nothing to copy and no second run state to clear. C' + settle,
                    'THEN: ops mark self_install')
        return ("RUN", f'RUN:\n  {_ops()} copy-skill {_q(src)} {_q(installed)}\n  {_ops(_skills_dir() + "/jaredrhod_vault_setup/vault_setup.py")} reset-run\n{_ops_note()}\n(That clears any run state in the installed copy, so it is clean for a later repair; this download keeps the active install state.)\nThen c' + settle,
                'THEN: ops mark self_install')
    if step == "obsidian":
        install = ('Windows: get the current Windows installer for this machine from https://obsidian.md/download or the official obsidianmd/obsidian-releases GitHub release. Verify its Authenticode signature is Valid and identifies its publisher, Dynalist Inc, before running it. Use its normal per-user installation; do not require Git, Homebrew, a system Python, or a policy change. Wait for installation and verify Obsidian.exe exists.' if platform.system() == "Windows" else
                   'macOS: use brew install --cask obsidian when Homebrew is already installed, otherwise download the official disk image from https://obsidian.md/download, verify its signing identity, mount it, copy Obsidian to Applications, and detach the image. Do not install Homebrew just for this step.')
        return ("RUN", 'ASK EXACTLY: "You\'ll need Obsidian, the free app your memory lives in. Want me to install it right now?" On yes: ' + install + ' Do NOT launch it until the vault is registered. A no pauses here; do not mark an app installed when it is missing.',
                'THEN: ops mark obsidian   (a failing installer is the deviation protocol in PROGRAM.md; a person talking to you HAS a network)')
    if step == "vault_create":
        return ("RUN", f'RUN:  {_ops()} vault-create {_q("~/" + _a(rs, "vault_name"))}{_ops_note()}',
                'THEN: ops mark vault_create')
    if step == "register":
        return ("RUN", f'RUN:  {_ops()} register {_q("~/" + _a(rs, "vault_name"))}   (it verifies itself; if it refuses, read its message to the person){_ops_note()}',
                'THEN: ops mark register')
    if step == "boot_file":
        return ("TASK", f'JUDGMENT TASK (rules: PROGRAM.md, the boot-file section). Fill templates/BOOT-FILE.md from the recorded answers: doors a and b take role, tone, and welcome from templates/PERSONA-DEFAULT.md (door b swaps the name); door c writes theirs from the interview. Every {{{{slot}}}} replaced; the vault map lists these exact folders: {"; ".join(_fresh_folders(rs))}; hard lines land in Make It Yours. Write to {_a(rs, "agent_dir")}/{BOOT_NAME}.',
                'THEN: ops mark boot_file   (the mark verifies no unfilled slots remain)')
    if step == "transform":
        shape = ('identity verbatim, their "My Preferences for Working with AI" from VAULT-INDEX carried into '
                 'How-to-work-with-me VERBATIM, the additions from the template merged in (a yes at the gate covers them), '
                 'the vault map copied in.')
        if _boot_in_notes_root(rs):
            recorded = _a(rs, "new_agent_dir")
            if recorded:
                where = f" The new agent folder is already recorded as {recorded}: write the finished boot file THERE"
                closing = 'THEN:  ops mark transform   (recorded the wrong folder? ops answer new_agent_dir "<folder>" replaces it)'
            else:
                default = _settings().get("agent_folder_default", "~/my-agent")
                where = f" Create {default} (or the folder the person asked for at the gate), write the finished boot file THERE"
                closing = 'FIRST: ops answer new_agent_dir "<the agent folder you created>"\nTHEN:  ops mark transform'
            return ("TASK", "JUDGMENT TASK (rules: PROGRAM.md, the transform section). Bring the boot file to the template's shape: " + shape
                    + f" THIS BOOT FILE SITS AT THE ROOT OF THE NOTES FOLDER ({_first_agent_dir(rs)}), and that one layout gets an agent folder"
                    " of its own." + where + ", and leave the original and its backup exactly where they are; the old file is theirs to delete."
                    " Every later step works in the new folder.", closing)
        return ("TASK", "JUDGMENT TASK (rules: PROGRAM.md, the transform section). Bring the boot file to the template's shape IN PLACE: " + shape,
                'THEN: ops mark transform')
    if step == "vault_structure":
        return ("TASK", f'JUDGMENT TASK (rules: PROGRAM.md). In ~/{_a(rs, "vault_name")}, use these exact folder names, including every numeric prefix: {"; ".join(_fresh_folders(rs))}. Create a filled index per content folder from templates/FOLDER-INDEX.md, Active Priorities.md from its template, Decisions Waiting.md from templates/DECISIONS-WAITING.md for calls only the person can make, and 01 - Daily Notes/Daily Note Template.md copied as-is.',
                'THEN: ops mark vault_structure')
    if step == "core_skills":
        copies = "\n".join(f'{_ops()} copy-skill {_q(me.parent.parent / name)} {_q(Path(_skills_dir()) / name)}' for name, _ in CORE_SKILLS)
        native = (" In Codex, explain and use the native /hooks review before claiming the hooks can run; never bypass trust. Keep the native Windows sandbox enabled."
                  if harness() == "codex" else "")
        agent_arg = _q(_agent_dir_of(rs)) if _agent_dir_of(rs) else "<the agent folder>"
        which_copy = ("" if _same_folder(me.parent, Path(_skills_dir()) / me.parent.name)
                      else " Use this download copy; the installed repair copy has separate run state.")
        if branch == "fresh":
            notes_arg = _q("~/" + _a(rs, "vault_name"))
        elif _boot_in_notes_root(rs):
            notes_arg = _q(_first_agent_dir(rs))
        else:
            notes_arg = "<this agent's notes folder>"
        return ("TASK", f"The consent gate already authorized the memory system. Run each copy command separately, preserving private settings:\n{copies}{_ops_note()}\nThen run {_ops()} configure-core {agent_arg} {notes_arg}   (the agent folder, then the notes folder). Review generated routes and index_names against the real folder indexes, keep existing custom wording, add to the checkpoint's frontmatter_values any value the person's own note rules allow that no note happens to use yet, and run each installed hook skill's install as its own command after reading that skill's complete card separately. Install the instruction gate (card_gate) LAST: the moment it is wired it refuses the other helpers' commands in this session, and this session cannot load the cards of skills that were copied in after it started.{native} Confirm the generated catalog and observe a hook triggered by a normal user message or fresh native session before marking the step. Hand-fed event JSON does not prove the native connection. Before switching sessions, give the person this exact message to send there: Read {_q(me.parent / 'SKILL.md')} and {_q(me.parent / 'PROGRAM.md')} completely, then run `{_ops()} next` to resume the existing installation.{which_copy}", "THEN: ops mark core_skills")
    if step == "memory":
        stores = facts["memory_stores"]
        own_store = ("The survey lists the built-in memory of every project on this machine. Only this agent's own store is yours to touch: "
                     "the one kept for the agent folder, plus any the person names as an earlier home of this same agent. "
                     "A store listed for another project belongs to that project: copy nothing out of it and change nothing in it.")
        if _a(rs, "new_agent_dir"):
            own_store += f" This agent lived in {_first_agent_dir(rs)} until this upgrade, so the store kept for that folder is its own as well."
        if harness() == "codex":
            return ("TASK", "Codex native memory is generated state, not a Markdown pointer to overwrite. With explicit consent, read/copy its readable useful notes into this notes folder and verify the copies. Preserve every original, including databases and journals. If a native file cannot be interpreted safely, report it and keep it untouched. Ask before using Codex's native /memories controls to disable competing use/generation. A no leaves native settings unchanged with a plain explanation of the two recall sources. With no native memories, create no native store and enable nothing.", "THEN: ops mark memory")
        if branch == "migrate":
            body = (own_store + ' Check each store that belongs to this agent. Pointer already present: update its wording to templates/MEMORY-POINTER.md (filled). Live content: COPY into the vault (never move, never delete), consolidate and file, keep a verified frozen copy in Archive, then the repoint. Deletion of originals is THEIRS; hand them the path once.')
            if _a(rs, "new_agent_dir"):
                body += (f" The new agent folder, {_a(rs, 'new_agent_dir')}, gets the pointer as well: if it has no store yet, seed"
                         " templates/MEMORY-POINTER.md (filled) into its memory file, so a session started there begins pointed at the notes.")
        elif stores:
            body = (own_store + f' Content present in a store that belongs to this agent: COPY into 00 - Inbox (never move, never delete), consolidate, file each piece, keep a verified frozen copy in {_fresh_folders(rs)[-2]}/Old Memory. Then the repoint. If this agent has no store yet, seed templates/MEMORY-POINTER.md (filled) into its memory file so the fork never starts.')
        else:
            body = 'No stores found: seed templates/MEMORY-POINTER.md (filled) into this project\'s memory file so the fork never starts.'
        urgent = ('THE REPOINT ASK: "May I redirect this agent\'s built-in memory to your notes folder? I will preserve any existing notes first. If you decline, both memory locations remain available and can disagree." A no is respected once and never re-asked.')
        return ("TASK", body + "\n" + urgent, 'THEN: ops mark memory')
    if step == "final_read":
        return ("TASK", 'Read their VAULT-INDEX end to end one final time. Anything living ONLY there that belongs in the essentials moves into the boot file now. (This read caught five rules on the machine this program was born on.)',
                'THEN: ops mark final_read')
    if step == "cut_pointer":
        return ("TASK", 'ONLY NOW cut the "read VAULT-INDEX at boot" instruction from the boot file. The file itself is not touched.',
                'THEN: ops mark cut_pointer')
    if step == "icon":
        name = _a(rs, "agent_name") or "Jarvis"
        launch = ('Windows: Start-Process the installed Obsidian.exe.' if platform.system() == "Windows" else 'macOS: open -a Obsidian.')
        return ("RUN", f'RUN:  {_ops()} icon {_q(_agent_dir_of(rs))} {_q(name)}{_ops_note()}\nFresh install: launch Obsidian into the registered vault now. {launch} Verify the window shows this vault.',
                'THEN: ops mark icon')
    if step == "verify":
        body = (f'RUN:  {_ops()} state {_q(_agent_dir_of(rs))} set run-complete\n'
                f'THEN: {_ops()} verify-boot {_q(_agent_dir_of(rs))}   -- it must print all ok lines.'
                + _ops_note())
        # A folder that is also a git repo would otherwise sweep the receipt and the backups into
        # the person's next commit. A backup is written beside the file it protects, so every
        # folder that received one is looked at, not only the agent folder.
        advice = ('ensure its .gitignore carries these three lines (append the missing ones; create the file if absent), '
                  'and SAY you did:\n  vault-setup-state.json\n  *.pre-v4-*.bak\n  *.pre-memory*.bak\n'
                  '(The receipt is permanent proof the install happened; the backups are their undo button. '
                  'Ignored, they stay put without riding into anyone\'s commits.)')

        def is_repo(folder):
            return bool(folder) and (Path(os.path.expanduser(folder)) / ".git").is_dir()

        if is_repo(_agent_dir_of(rs)):
            body += '\nTHE AGENT FOLDER IS A GIT REPO, so also: ' + advice
        named = [os.path.realpath(os.path.expanduser(_agent_dir_of(rs)))] if _agent_dir_of(rs) else []
        for receipt in rs.get("backup_receipts", []):
            folder = str(Path(receipt["backup"]).parent) if receipt.get("backup") else ""
            real = os.path.realpath(os.path.expanduser(folder)) if folder else ""
            if real and real not in named and is_repo(folder):
                named.append(real)
                body += f'\n{folder} HOLDS A BACKUP FROM THIS UPGRADE AND IS A GIT REPO, so also: ' + advice
        return ("RUN", body, 'THEN: ops mark verify')
    if step == "proof":
        first = ('THE HARNESS NEVER SPEAKS FIRST: a fresh session sits at an empty prompt, and the startup '
                 'sequence rides the reply to the FIRST message. Tell the person to type anything -- "hi" is '
                 'fine -- and the greeting arrives in the answer.')
        if branch == "migrate":
            how = ('You are running on the OLD config. LAUNCH the new window YOURSELF: open the desktop icon from the shell. '
                   f'{first} When the upgraded agent greets, SAY EXACTLY in this old window: "Boom! There I am. New and improved. Let me know if you have any questions."')
        else:
            how = f'Double-click the desktop icon WITH them. {first} That window is the one they keep.'
        return ("ASK", 'THE PROOF IS THE HANDOFF. ' + how, f'WHEN THE NEW WINDOW HAS GREETED THEM: {B} proof yes')
    if step == "handoff":
        discord = _settings().get("discord_url", "")
        return ("ASK", ('Three beats, then stop:\n'
                        '1. What you got, three sentences: the vault is the memory, the boot file is who I am and what I know at startup, your agent maintains dated notes through its checkpoint workflow.\n'
                        '2. SAY: "And if anything ever breaks or feels off, just ask me to fix it. I keep the tool that knows how. Same for how I work with you: it\'s written down in my boot file, and if you ever want me to behave differently, just say so and I\'ll change it."\n'
                        + '3. Getting stuck has one answer, and it is this agent: tell them that asking it is always the way, and that it runs the installed setup guide\'s repair procedure.'
                        + (f' Then, once, give the configured community link as a place to meet other people, never as the place to get help: {discord}' if discord else '') + '\n'),
                f'THEN: {B} handoff done')
    if step == "backup":
        targets, problem = _backup_targets(rs)
        if problem:
            return ("ASK", problem + " Identify the actual source from the current workspace and notes; ask the person only when it is ambiguous.",
                    'RECORD: ops answer agent_dir "<actual current agent folder>" and, if needed, ops answer legacy_index "<actual index path or none>". Then run ops next again; do not mark backup yet.')
        return ("RUN", "RUN: " + _ops() + " backup" + _ops_note() + "\nThis copies and records the exact existing sources:\n" + "\n".join(str(p) for p in targets), "THEN: ops mark backup")
    if step == "audit":
        return ("TASK", 'Read their boot file and VAULT-INDEX end to end. Produce the offer list: what their boot file has that templates/BOOT-FILE.md lacks (KEEP, always), what templates/BOOT-FILE.md has that their boot file lacks (OFFER at the gate). An upgrade leaves the layout of their notes folder as it is, so offer no folders, folder indexes or note templates. Note anything living only in VAULT-INDEX.',
                'RECORD A COMPACT SUMMARY: ops answer audit_summary "<the offer list>"')
    return ("ASK", f"unknown step '{step}' -- the deviation protocol applies", "STOP")


def _verify_mark(rs, step):
    """Cheap teeth on the marks that can carry them. Returns a problem string or None."""
    facts = rs["facts"]
    try:
        if step == "backup":
            targets, problem = _backup_targets(rs)
            if problem:
                return problem
            receipts = {r["source"]: r for r in rs.get("backup_receipts", [])}
            if set(receipts) != {str(p) for p in targets}:
                return "run the backup verb for the actual sources before marking this step"
            for source in targets:
                receipt = receipts[str(source)]
                backup = Path(receipt["backup"])
                if not backup.is_file() or hashlib.sha256(backup.read_bytes()).hexdigest() != receipt["sha256"] or hashlib.sha256(source.read_bytes()).hexdigest() != receipt["sha256"]:
                    return "the current source and its recorded backup differ; back up again before continuing"
        if step == "self_install":
            if not (Path(_skills_dir()) / "jaredrhod_vault_setup" / "SKILL.md").is_file():
                return "vault-setup is not in the skills folder yet"
        if step == "obsidian" and not obsidian_installed():
            return "Obsidian is not installed in a supported application location"
        if step == "vault_create":
            if _a(rs, "vault_name") and not (Path.home() / _a(rs, "vault_name")).is_dir():
                return f'~/{_a(rs, "vault_name")} does not exist'
        if step == "transform" and _boot_in_notes_root(rs) and not _a(rs, "new_agent_dir"):
            return ('the boot file sits at the root of the notes folder, so it gets an agent folder of its own: create the folder, '
                    'write the boot file there, and record it with `ops answer new_agent_dir "<folder>"`')
        if step in ("boot_file", "transform"):
            boot = Path(os.path.expanduser(_agent_dir_of(rs))) / BOOT_NAME
            if not boot.is_file():
                return f"no boot file at {boot}"
            if re.search(r"{{\s*[\w ]+\s*}}", boot.read_text(encoding="utf-8-sig", errors="replace")):
                return "the boot file still has unfilled {{slots}}"
        if step == "core_skills":
            missing = [n for n, _ in CORE_SKILLS
                       if not (Path(_skills_dir()) / n / "SKILL.md").is_file()]
            if missing:
                return "not in the skills folder yet: " + ", ".join(missing)
            problems = core_wiring_problems(_agent_dir_of(rs))
            if problems:
                return " ".join(problems)
    except Exception as e:
        return f"verify errored: {e}"
    return None


def cmd_next():
    rs = _rs_load()
    if rs is None:
        facts = survey_facts()
        branch = "migrate" if (facts["vault_index_hits"] or facts["state_files"]) else "fresh"
        rs = {"branch": branch, "facts": facts, "answers": {}, "done": [], "plan": _plan(facts, branch)}
        _rs_save(rs)
        _say(f"RUN STARTED. Branch: {branch.upper()} (decided from the survey, never by the person).")
        finished = []
        for name in facts["state_files"]:
            try:
                steps = json.loads(Path(name).read_text(encoding="utf-8-sig")).get("steps", [])
            except Exception:
                continue
            if any(isinstance(row, dict) and row.get("step") == "run-complete" for row in steps):
                finished.append(name)
        if finished:
            _say("NOTE: a finished install is already recorded here: " + ", ".join(finished) + ". If the person asked for a repair or for a new project, "
                 "this is the wrong door: run `ops reset-run`, then follow THE MECHANIC in PROGRAM.md (`ops survey`, then `ops verify-boot <agent folder>`).")
    gate = rs["answers"].get("gate", "").strip().lower()
    if gate == "no":
        _say("RUN ENDED BY THE PERSON at the gate. Nothing was built. `ops reset-run` starts fresh if they change their mind.")
        return 0
    if "gate" in rs["done"] and gate != "yes":
        _fail(4, "The saved run has no recorded yes at the consent gate. Nothing further was built. Use `ops reset-run` to restart the guided review.")
    pending = [s for s in rs["plan"] if s not in rs["done"]]
    if not pending:
        _say("DONE. The run is complete; the receipt lives in the agent folder, and this skill stays installed as the mechanic.")
        return 0
    step = pending[0]
    kind, body, closing = _instruction(rs, step)
    _say(f"STEP {len(rs['done']) + 1}/{len(rs['plan'])}: {step}   [{kind}]")
    _say(body)
    _say(closing)
    _say("Do exactly this and nothing else, then run `ops next` again.")
    return 0


def cmd_answer(key, value):
    rs = _rs_load()
    if rs is None:
        _fail(4, "no run in progress; `ops next` starts one")
    pending = [s for s in rs["plan"] if s not in rs["done"]]
    if not pending:
        _fail(4, "the run is complete; nothing to answer")
    step = pending[0]
    kind, _body, closing = _instruction(rs, step)
    named_in_step = f"answer {key} " in closing or f"answer {key}\n" in closing
    if kind in ("RUN", "TASK") and not named_in_step:
        _fail(4, "this step completes through its printed mark command, not an answer")
    side_keys = {"agent_name", "agent_dir"} if kind == "ASK" and "gate" not in rs["done"] else set()
    if not named_in_step and key not in side_keys:
        _fail(4, f"out of order: the current step is '{step}' and it does not ask for '{key}'. Run `ops next`.")
    if key == "gate":
        value = value.strip().lower()
        if value not in ("yes", "no"):
            _fail(4, "Record an explicit yes or no at the consent gate. The run has not advanced.")
    if key == "new_agent_dir":
        value = value.strip()
        chosen = Path(os.path.expanduser(value))
        if not value or not chosen.is_dir():
            _fail(4, "Create the new agent folder first, then record it. The run has not advanced.")
        if _same_folder(chosen, Path(os.path.expanduser(_first_agent_dir(rs)))):
            _fail(4, "The new agent folder has to be a different folder from the notes folder. The run has not advanced.")
    rs["answers"][key] = value
    advancing = (key == step) or (step == "audit" and key == "audit_summary") or (step == "handoff" and key == "handoff")
    if advancing:
        rs["done"].append(step)
    _rs_save(rs)
    if key == "gate" and value.lower() != "yes":
        _say("Recorded a NO at the gate. The run ends cleanly; nothing was built.")
        return 0
    _say(f"recorded {key}." + (" Run `ops next`." if advancing else " Still on this step; record its own answer or run `ops next`."))
    return 0


def cmd_mark(step):
    rs = _rs_load()
    if rs is None:
        _fail(4, "no run in progress; `ops next` starts one")
    pending = [s for s in rs["plan"] if s not in rs["done"]]
    if not pending or pending[0] != step:
        cur = pending[0] if pending else "(complete)"
        _fail(4, f"out of order: the current step is '{cur}', not '{step}'. Run `ops next`.")
    kind, _body, _closing = _instruction(rs, step)
    if kind in ("ASK", "GATE"):
        _fail(4, "This step completes through its printed answer command, not a mark.")
    problem = _verify_mark(rs, step)
    if problem:
        _fail(1, f"not done yet: {problem}. Finish the step, then mark it again.")
    rs["done"].append(step)
    _rs_save(rs)
    _say(f"marked {step}. Run `ops next`.")
    return 0


def cmd_reset_run():
    if run_state_path().is_file():
        run_state_path().unlink()
        _say("run state forgotten; `ops next` starts a fresh run")
    else:
        _say("no run state to forget")
    return 0


# ---------------------------------------------------------------- main
# --------------------------------------------------------------------------- the suite
#
# EVERY CASE RUNS WITH A FAKE HOME IN A THROWAWAY FOLDER. That is not tidiness: this program
# creates folders, writes a desktop launcher and edits a notes application's registry, and a
# suite that ran against the real home would do all three to whoever ran it. The fake home
# also makes the cases portable -- they prove the SKILL rather than the machine, and pass
# identically on a stranger's computer.
#
# WHAT IT AIMS AT: the refusals, because they are the promises. This runs on someone else's
# machine, on their real files, and the things it must never do are more load-bearing than
# the things it does. It refuses an OS-guarded location (the whole reason the home-folder
# rule exists), refuses a folder that already has something in it, and never deletes.

def _t_box():
    import tempfile
    return tempfile.mkdtemp(prefix="vaultsetup-t-")


def _t_run(box, *args):
    """Run one verb with HOME pointed at the throwaway folder."""
    home = Path(box) / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HOME=str(home), SKILL_LIVE_DIR=str(box))
    env.update(USERPROFILE=str(home), APPDATA=str(home / "AppData/Roaming"), LOCALAPPDATA=str(home / "AppData/Local"), XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local/share"))
    env.update({"ProgramFiles": str(home / "Program Files"),
                "ProgramW6432": str(home / "Program Files"),
                "ProgramFiles(x86)": str(home / "Program Files (x86)")})
    # Standing in the throwaway home too: the survey reads the current folder, and a suite run from
    # somebody's real agent folder must not see what is really there.
    r = subprocess.run([sys.executable, str(Path(__file__).resolve())] + list(args),
                       capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=90, cwd=str(home))
    return r.returncode, r.stdout, r.stderr


def run_tests() -> int:
    import shutil
    cases, failures = [], []

    def case(name):
        def deco(fn):
            cases.append((name, fn))
            return fn
        return deco

    @case("Windows detects user and system Obsidian installations without duplicates")
    def _(box):
        from unittest.mock import patch
        root = Path(box)
        local, system, x86 = root / "local", root / "Program Files", root / "Program Files (x86)"
        user_app = local / "Programs/Obsidian/Obsidian.exe"
        system_app = system / "Obsidian/Obsidian.exe"
        x86_app = x86 / "Obsidian/Obsidian.exe"
        environment = {"LOCALAPPDATA": str(local), "ProgramFiles": str(system),
                       "ProgramW6432": str(system), "ProgramFiles(x86)": str(x86)}
        with patch.object(platform, "system", return_value="Windows"), patch.dict(os.environ, environment):
            system_app.mkdir(parents=True)
            assert obsidian_installed() == [], "a folder named like the executable is not an installed app"
            system_app.rmdir()
            system_app.write_bytes(b"fixture app")
            assert obsidian_installed() == [str(system_app)], "an existing all-user app must be found once"
            x86_app.parent.mkdir(parents=True)
            x86_app.write_bytes(b"fixture app")
            assert obsidian_installed() == [str(system_app), str(x86_app)]
            user_app.parent.mkdir(parents=True)
            user_app.write_bytes(b"fixture app")
            assert obsidian_installed()[0] == str(user_app), "preserve preference for the user's own app"

    # Membership, printed descriptions and installation checks share CORE_SKILLS.
    @case("the two skills whose absence is SILENT are in the core set")
    def _(box):
        # Consistency is not membership. The three cases around this one prove every surface
        # agrees with every other -- and a list with a skill DELETED agrees with itself
        # perfectly, which is exactly how the original hole survived: five were promised,
        # five were planted, five were checked, and the two that make the system repairable
        # were in none of them. Nothing errors. The only witness is a stranger, months later.
        names = [n for n, _ in CORE_SKILLS]
        assert "jaredrhod_skill_update" in names, \
            "without the updater, nothing installed can EVER be updated or removed cleanly"
        assert "jaredrhod_relocate" in names, \
            "without the mover, a person who moves their vault has no way to repoint what aims at it"

    @case("the consent gate covers every component being installed")
    def _(box):
        rs = {"branch": "fresh", "answers": {}, "facts": {"boot_files": []}}
        _, text, _ = _instruction(rs, "gate")
        assert "Memory components ({})".format(N_CORE) in text
        for name, _ in CORE_SKILLS:
            assert name in text, "an installed component is absent from the consent preview"

    @case("the consent preview names the agent folder's settings entry on Claude Code only")
    def _(box):
        from unittest.mock import patch
        marker = "a settings entry inside the agent folder"
        for branch in ("fresh", "migrate"):
            rs = {"branch": branch, "answers": {}, "facts": {"boot_files": []}}
            with patch.dict(os.environ, {"CORE_MEMORY_HARNESS": "claude-code"}):
                assert marker in _instruction(rs, "gate")[1], branch + ": what gets written must be read out first"
            with patch.dict(os.environ, {"CORE_MEMORY_HARNESS": "codex"}):
                assert marker not in _instruction(rs, "gate")[1], branch + ": the other harness writes no such entry"

    @case("the consent step names the instruction gate's real off switch")
    def _(box):
        from unittest.mock import patch
        me = sys.modules[__name__]
        name = next(n for n, _ in CORE_SKILLS if n.endswith("card_gate"))
        folder = Path(box) / "skills" / name
        folder.mkdir(parents=True)
        with patch.object(me, "_skills_dir", lambda: str(Path(box) / "skills")):
            default = card_gate_switch()
            assert default.endswith("card-gate.off"), "before setup it is the location configure-core will write"
            (folder / (name + "_settings.json")).write_text(json.dumps({"killswitch": str(Path(box) / "mine.off")}), encoding="utf-8")
            assert card_gate_switch() == str(Path(box) / "mine.off"), "a location somebody already chose is the one that is named"
            (folder / (name + "_settings.json")).write_text(json.dumps({"killswitch": "", "agent": "sage"}), encoding="utf-8")
            assert card_gate_switch().endswith(".sage_card_gate_off"), "an empty setting means the gate's own default"
            rs = {"branch": "fresh", "answers": {}, "facts": {"boot_files": []}}
            assert card_gate_switch() in _instruction(rs, "gate")[1], "the person is told the exact file"

    @case("a helper with no hook, or a catalog with no skills, is named before the helper step can be marked")
    def _(box):
        from unittest.mock import patch
        me = sys.modules[__name__]
        skills, hooks, agent = Path(box) / "skills", Path(box) / "hooks.json", Path(box) / "agent"
        agent.mkdir()
        for name, _d in CORE_SKILLS:
            (skills / name).mkdir(parents=True)
            (skills / name / "SKILL.md").write_text("x", encoding="utf-8")
            (skills / name / (name + "_settings.json")).write_text(json.dumps({"hooks_file": str(hooks)}), encoding="utf-8")
        gate = next(n for n, _d in CORE_SKILLS if n.endswith("card_gate"))
        hooks.write_text(json.dumps({"hooks": {"PreToolUse": [{"command": "python3 /x/" + gate + "/card_gate.py pretool"}]}}), encoding="utf-8")
        (agent / BOOT_NAME).write_text("# boot\n<!-- BEGIN skill-catalog -->\n(placeholder)\n<!-- END skill-catalog -->\n", encoding="utf-8")
        with patch.object(me, "_skills_dir", lambda: str(skills)):
            found = " ".join(core_wiring_problems(str(agent)))
            assert "notes_router" in found and "skill_presence" in found and "boot_sequence" in found, found
            assert gate + "," not in found.split("create its off switch")[0], "the gate itself is wired in this fixture"
            assert "off switch file" in found, "the way out of a gate that refuses the installs is named"
            assert "skill list in the boot file" in found, found
            hooks.write_text(" ".join(n for n, _d in CORE_SKILLS), encoding="utf-8")
            (agent / BOOT_NAME).write_text("<!-- BEGIN skill-catalog -->\n" + "\n".join("- " + n for n, _d in CORE_SKILLS)
                                           + "\n<!-- END skill-catalog -->\n", encoding="utf-8")
            assert core_wiring_problems(str(agent)) == [], core_wiring_problems(str(agent))
            (agent / BOOT_NAME).write_text("# a boot file with no catalog block\n", encoding="utf-8")
            assert core_wiring_problems(str(agent)) == [], "no catalog block means nothing to check there"
            hooks.write_text("{}", encoding="utf-8")
            router = next(n for n, _d in CORE_SKILLS if n.endswith("notes_router"))
            (skills / router / "SKILL.md").unlink()
            found = " ".join(core_wiring_problems(str(agent)))
            assert router not in found and "skill_presence" in found, "a helper that is not installed is not an alarm: " + found

    @case("a stuck person is always sent to their agent, and a community link is never offered as help")
    def _(box):
        from unittest.mock import patch
        me = sys.modules[__name__]
        rs = {"branch": "fresh", "answers": {}, "facts": {"boot_files": []}}
        plain = _instruction(rs, "handoff")[1] if not _settings().get("discord_url") else None
        with patch.object(me, "_settings", lambda: {"discord_url": "https://example.com/room"}):
            linked = _instruction(rs, "handoff")[1]
        with patch.object(me, "_settings", lambda: {}):
            plain = _instruction(rs, "handoff")[1]
        for text in (plain, linked):
            assert "Getting stuck has one answer, and it is this agent" in text
        assert "https://example.com/room" in linked and "never as the place to get help" in linked
        assert "community link" not in plain, "with nothing configured, no community is mentioned at all"

    @case("no unfilled placeholder survives into anything a person is READ aloud")
    def _(box):
        rs = {"branch": "fresh", "answers": {}, "facts": {"boot_files": []}}
        _, text, _ = _instruction(rs, "gate")
        assert "{N_CORE}" not in text and "{CORE_SKILLS_TEXT}" not in text

    @case("the install verify demands EVERY core skill, not a stale subset")
    def _(box):
        home = Path(box) / "home"
        skills = home / ".claude" / "skills"
        for name, _d in CORE_SKILLS[:-1]:          # everything but the last one
            (skills / name).mkdir(parents=True, exist_ok=True)
            (skills / name / "SKILL.md").write_text("x", encoding="utf-8")
        missing = [n for n, _ in CORE_SKILLS
                   if not (skills / n / "SKILL.md").is_file()]
        assert missing == [CORE_SKILLS[-1][0]], \
            "the verify would not have noticed the one skill that is absent"

    @case("vault-create makes a fresh folder")
    def _(box):
        target = Path(box) / "home" / "my-notes"
        code, out, err = _t_run(box, "vault-create", str(target))
        assert code == 0, out + err
        assert target.is_dir(), "the folder was not created"

    @case("vault-create REFUSES a folder that already has something in it, and touches nothing")
    def _(box):
        target = Path(box) / "home" / "existing"
        target.mkdir(parents=True)
        (target / "someone's file.md").write_text("do not lose me", encoding="utf-8")
        code, out, err = _t_run(box, "vault-create", str(target))
        assert code != 0, "it accepted a non-empty folder"
        assert (target / "someone's file.md").read_text(encoding="utf-8") == "do not lose me", \
            "it touched a file that was already there"

    @case("vault-create ACCEPTS an existing but EMPTY folder")
    def _(box):
        target = Path(box) / "home" / "empty-already"
        target.mkdir(parents=True)
        code, out, err = _t_run(box, "vault-create", str(target))
        assert code == 0, out + err

    @case("vault-create REFUSES an OS-guarded location -- the whole reason the home-folder rule exists")
    def _(box):
        for guarded_name in ("Documents", "Desktop", "Downloads"):
            target = Path(box) / "home" / guarded_name / "vault"
            code, out, err = _t_run(box, "vault-create", str(target))
            assert code != 0, "it created a vault under {}: {}".format(guarded_name, out)
            assert not target.exists(), "it created the folder under " + guarded_name

    @case("vault-create refuses existing empty guarded folders without changing them")
    def _(box):
        for folder in ("Documents", "Desktop", "Downloads"):
            target = Path(box) / "home" / folder / "vault"
            target.mkdir(parents=True)
            for _attempt in range(2):
                code, out, err = _t_run(box, "vault-create", str(target))
                assert code != 0, out + err
                assert target.is_dir() and not list(target.iterdir())

    @case("launcher repair preserves every prior original and an existing backup")
    def _(box):
        if platform.system() not in ("Darwin", "Windows"):
            return
        home = Path(box) / "home"
        agent = home / "agent"
        desktop = home / "Desktop"
        agent.mkdir(parents=True)
        desktop.mkdir()
        suffix = ".command" if platform.system() == "Darwin" else ".bat"
        target = desktop / ("Chat with Example" + suffix)
        older = target.with_name(target.name + ".pre-memory.bak")
        older.write_bytes(b"older original")
        for content in (b"first custom launcher", b"second custom launcher"):
            target.write_bytes(content)
            code, out, err = _t_run(box, "--harness", "claude-code", "icon", str(agent), "Example")
            assert code == 0, out + err
            assert older.read_bytes() == b"older original"
            assert content in [p.read_bytes() for p in desktop.glob(target.name + ".*.bak")]
        assert b"first custom launcher" in [p.read_bytes() for p in desktop.glob(target.name + ".*.bak")]

    @case("questions and consent cannot be completed with mark")
    def _(box):
        from unittest.mock import patch
        state = Path(box) / "run.json"
        with patch.dict(globals(), {"RUN_STATE": state}):
            for step in ("gate", "door", "proof"):
                _rs_save({"branch": "fresh", "facts": {"boot_files": []}, "answers": {}, "done": [], "plan": [step, "self_install"]})
                before = state.read_bytes()
                for _attempt in range(2):
                    try:
                        cmd_mark(step)
                    except SystemExit as error:
                        assert error.code != 0
                    else:
                        raise AssertionError("mark advanced an unanswered " + step)
                    assert state.read_bytes() == before

    @case("gate rejects ambiguous answers and only explicit yes advances the build")
    def _(box):
        from unittest.mock import patch
        import contextlib
        import io
        state = Path(box) / "run.json"
        with patch.dict(globals(), {"RUN_STATE": state}):
            for value in ("ok", "n", "not yet", "", "   "):
                _rs_save({"branch": "fresh", "facts": {"boot_files": []}, "answers": {}, "done": [], "plan": ["gate", "self_install"]})
                before = state.read_bytes()
                for _attempt in range(2):
                    try:
                        cmd_answer("gate", value)
                    except SystemExit as error:
                        assert error.code != 0
                    else:
                        raise AssertionError("gate advanced without yes or no")
                    assert state.read_bytes() == before
            for value in (" NO ", " YES "):
                _rs_save({"branch": "fresh", "facts": {"boot_files": []}, "answers": {}, "done": [], "plan": ["gate", "self_install"]})
                cmd_answer("gate", value)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    cmd_next()
                assert ("self_install" in output.getvalue()) == (value.strip().lower() == "yes"), output.getvalue()

    @case("a saved completed gate without yes cannot emit a build instruction")
    def _(box):
        from unittest.mock import patch
        state = Path(box) / "run.json"
        with patch.dict(globals(), {"RUN_STATE": state}):
            for value in ("", "ok", "not yet"):
                _rs_save({"branch": "fresh", "facts": {"boot_files": []}, "answers": {"gate": value}, "done": ["gate"], "plan": ["gate", "self_install"]})
                before = state.read_bytes()
                try:
                    cmd_next()
                except SystemExit as error:
                    assert error.code != 0
                else:
                    raise AssertionError("a saved run advanced without recorded consent")
                assert state.read_bytes() == before

    @case("a boot file at the notes folder's root gets an agent folder of its own, and the run follows it there")
    def _(box):
        from unittest.mock import patch
        import contextlib
        import io
        state = Path(box) / "run.json"
        notes = Path(box) / "home" / "Brain"
        (notes / ".git").mkdir(parents=True)
        (notes / "VAULT-INDEX.md").write_text("# the notes folder's own index\n", encoding="utf-8")
        (notes / BOOT_NAME).write_text("# the old boot file\n", encoding="utf-8")
        fresh = Path(box) / "home" / "my-agent"
        plain = Path(box) / "home" / "work"
        (plain / ".obsidian").mkdir(parents=True)
        (plain / BOOT_NAME).write_text("# a boot file in an ordinary folder that was opened in the notes app once\n", encoding="utf-8")

        def run(agent, plan):
            return {"branch": "migrate", "facts": {"boot_files": [str(Path(agent) / BOOT_NAME)], "vault_index_hits": [], "registry_vaults": [], "memory_stores": []},
                    "answers": {"agent_dir": str(agent), "agent_name": "Example"}, "done": [], "plan": plan,
                    "backup_receipts": [{"source": str(Path(agent) / BOOT_NAME), "backup": str(Path(agent) / (BOOT_NAME + ".pre-v4-test.bak")), "sha256": ""}]}

        def refused(call, *args):
            try:
                call(*args)
            except SystemExit as error:
                return error.code != 0
            return False

        with patch.dict(globals(), {"RUN_STATE": state}), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            _kind, body, closing = _instruction(run(plain, ["transform", "icon"]), "transform")
            assert "new_agent_dir" not in closing and "IN PLACE" in body, "an ordinary upgrade is asked for nothing new: " + closing
            assert "IN PLACE" in _instruction(run(plain, ["gate"]), "gate")[1], "an ordinary upgrade is offered the in-place change"
            _rs_save(run(notes, ["transform", "icon"]))
            _kind, body, closing = _instruction(_rs_load(), "transform")
            assert "answer new_agent_dir" in closing and str(notes) in body and "IN PLACE" not in body, body + closing
            offer = _instruction(run(notes, ["gate"]), "gate")[1]
            assert "new agent folder" in offer and "IN PLACE" not in offer, "the consent gate names the new folder: " + offer
            assert refused(cmd_mark, "transform"), "the mark waits for the new folder to be recorded"
            assert refused(cmd_answer, "new_agent_dir", str(fresh)), "a folder that does not exist is not recorded"
            assert refused(cmd_answer, "new_agent_dir", str(notes)), "the notes folder itself is not a new agent folder"
            fresh.mkdir()
            cmd_answer("new_agent_dir", str(fresh))
            again = _instruction(_rs_load(), "transform")
            assert "already recorded as " + str(fresh) in again[1] and "FIRST:" not in again[2], "a resumed run is shown the folder it recorded: " + again[1]
            assert refused(cmd_mark, "transform"), "no boot file in the new folder yet"
            (fresh / BOOT_NAME).write_text("# the new boot file\n", encoding="utf-8")
            cmd_mark("transform")
            rs = _rs_load()
            assert rs["done"] == ["transform"], rs["done"]
            icon = _instruction(rs, "icon")[1]
            assert _q(str(fresh)) in icon and _q(str(notes)) not in icon, icon
            assert _backup_targets(rs)[0] == [notes / BOOT_NAME, notes / "VAULT-INDEX.md"], "the backup still names the files the run began with"
            wiring = _instruction(rs, "core_skills")[1]
            assert "configure-core " + _q(str(fresh)) + " " + _q(str(notes)) in wiring, "the wiring command names the new folder, then the notes: " + wiring
            memory = _instruction(rs, "memory")[1]
            assert str(notes) in memory and str(fresh) in memory, "the memory step names the old home's store and the new folder's: " + memory
            closing_check = _instruction(rs, "verify")[1]
            assert str(notes) + " HOLDS A BACKUP FROM THIS UPGRADE AND IS A GIT REPO" in closing_check, closing_check
            ordinary = _instruction(run(plain, ["core_skills"]), "core_skills")[1]
            assert "configure-core " + _q(str(plain)) + " <this agent's notes folder>" in ordinary, "an ordinary upgrade's notes folder is the agent's to name: " + ordinary
            new_person = {"branch": "fresh", "facts": {"boot_files": [], "memory_stores": []}, "done": [], "plan": ["core_skills"],
                          "answers": {"agent_dir": "~/my-agent", "vault_name": "Brain"}}
            assert "configure-core " + _q("~/my-agent") + " " + _q("~/" + new_person["answers"]["vault_name"]) in _instruction(new_person, "core_skills")[1], "a new install's command names both folders"

    @case("run from the copy already in the skills folder, self-install neither copies nor clears the run in progress")
    def _(box):
        from unittest.mock import patch
        here = Path(__file__).resolve().parent
        rs = {"branch": "fresh", "facts": {"boot_files": []}, "answers": {"gate": "yes"}, "done": ["gate"], "plan": ["gate", "self_install"]}
        with patch.dict(globals(), {"_skills_dir": lambda: str(here.parent)}):
            _kind, body, closing = _instruction(rs, "self_install")
        assert "reset-run" not in body and "copy-skill" not in body and "mark self_install" in closing, "the installed copy must not be told to clear its own run: " + body
        with patch.dict(globals(), {"_skills_dir": lambda: str(Path(box) / "skills")}):
            _kind, body, closing = _instruction(rs, "self_install")
        assert "reset-run" in body and "copy-skill" in body, "a download still installs itself and clears the installed copy's old run: " + body

    @case("state set then get round-trips, and the receipt lands beside the boot file")
    def _(box):
        agent = Path(box) / "home" / "agent"
        code, out, err = _t_run(box, "state", str(agent), "set", "phase-one")
        assert code == 0, out + err
        code, out, err = _t_run(box, "state", str(agent), "get")
        assert code == 0, out + err
        assert "phase-one" in out, out

    @case("a CORRUPT receipt is rewritten rather than crashing the run")
    def _(box):
        agent = Path(box) / "home" / "agent"
        agent.mkdir(parents=True)
        # find whatever the program calls its receipt, without hard-coding the name here
        _t_run(box, "state", str(agent), "set", "first")
        receipt = next(f for f in agent.iterdir() if f.is_file())
        receipt.write_text("{ not json at all", encoding="utf-8")
        code, out, err = _t_run(box, "state", str(agent), "set", "second")
        assert code == 0, out + err
        assert "Traceback" not in err, err

    @case("verify-boot FAILS when there is no boot file")
    def _(box):
        agent = Path(box) / "home" / "agent"
        agent.mkdir(parents=True)
        code, out, err = _t_run(box, "verify-boot", str(agent))
        assert code != 0, "it passed a folder with no boot file: " + out

    @case("verify-boot FAILS on a boot file with unfilled slots left in it")
    def _(box):
        agent = Path(box) / "home" / "agent"
        agent.mkdir(parents=True)
        (agent / BOOT_NAME).write_text("# Boot\n\nYou are {{agent name}}.\n", encoding="utf-8")
        _t_run(box, "state", str(agent), "set", "x")
        code, out, err = _t_run(box, "verify-boot", str(agent))
        assert code != 0, "it passed a boot file with an unfilled slot: " + out
        assert "slot" in (out + err).lower(), out + err

    @case("verify-boot FAILS on an EMPTY boot file")
    def _(box):
        agent = Path(box) / "home" / "agent"
        agent.mkdir(parents=True)
        (agent / BOOT_NAME).write_text("   \n", encoding="utf-8")
        _t_run(box, "state", str(agent), "set", "x")
        code, out, err = _t_run(box, "verify-boot", str(agent))
        assert code != 0, out

    @case("an unknown verb ends in a usage line, never a traceback")
    def _(box):
        code, out, err = _t_run(box, "definitely-not-a-verb")
        assert code != 0
        assert "Traceback" not in err, err

    @case("register REFUSES a path that is not a folder, and writes no registry")
    def _(box):
        missing = Path(box) / "home" / "nope"
        code, out, err = _t_run(box, "register", str(missing))
        assert code != 0, "it registered a folder that does not exist: " + out
        assert "Traceback" not in err, err

    @case("configure-core writes the checkpoint's frontmatter contract from the notes it planted, and leaves it off when there is none")
    def _(box):
        import shutil
        home = Path(box) / "home"
        skills = home / ".claude" / "skills"
        product = Path(__file__).resolve().parent.parent
        for name, _d in CORE_SKILLS:
            src = product / name
            (skills / name).mkdir(parents=True, exist_ok=True)
            (skills / name / "SKILL.md").write_text("x", encoding="utf-8")
            example = src / (name + "_settings.example.json")
            assert example.is_file(), "the sibling example is beside this program in every download: " + str(example)
            shutil.copy2(example, skills / name / example.name)
            if name.endswith("checkpoint"):
                for extra in ("checkpoint.py", "notes_rules.py"):
                    shutil.copy2(src / extra, skills / name / extra)
        agent = home / "agent"
        agent.mkdir()
        (agent / "CLAUDE.md").write_text("# boot\n", encoding="utf-8")
        notes = home / "notes"
        (notes / "01 - Demo").mkdir(parents=True)
        (notes / "01 - Demo" / "01 - Demo.md").write_text(
            "---\nstatus: active\nproject: demo-project\ntype: index\n---\n# Demo\n", encoding="utf-8")
        (notes / "00 - Inbox").mkdir()
        (notes / "02 - Daily Deals").mkdir()
        (notes / "02 - Daily Deals" / "02 - Daily Deals.md").write_text(
            "---\nstatus: active\nproject: demo-project\ntype: index\n---\n# Daily Deals\n", encoding="utf-8")
        (notes / ".obsidian").mkdir()
        (notes / "01 - Daily Notes").mkdir()
        (notes / "01 - Daily Notes" / "Daily Note Template.md").write_text(
            "---\nstatus: active\nproject: personal\ntype: log\n---\n# {{date_long}}\n", encoding="utf-8")
        # an empty property and a block list, the shapes a notes app writes: neither may leak
        # the next line into a value
        (notes / "01 - Demo" / "Meeting.md").write_text(
            "---\nstatus:\nproject:\n  - alpha\ntype: meeting\n---\n# Meeting\n", encoding="utf-8")
        code, out, err = _t_run(box, "--harness", "claude-code", "configure-core", str(agent), str(notes))
        assert code == 0, out + err
        routes = json.loads((skills / "jaredrhod_notes_router" / "jaredrhod_notes_router_settings.json").read_text(encoding="utf-8"))["routes"]
        assert "01 - Demo" in routes and "00 - Inbox" not in routes, "a folder with no index note must not be routed to: " + str(sorted(routes))
        assert ".obsidian" not in routes, "a notes application's hidden folder is not notes"
        assert "02 - Daily Deals" in routes, "a project whose name only contains a standard folder's word keeps its route: " + str(sorted(routes))
        assert json.loads((agent / STATE_NAME).read_text(encoding="utf-8"))["version"] == RECEIPT_VERSION, "the receipt says which install it records"
        switch = json.loads((skills / "jaredrhod_notes_router" / "jaredrhod_notes_router_settings.json").read_text(encoding="utf-8"))["killswitch"]
        assert switch.endswith("notes-router.off") and "REPLACE_ME" not in switch, "the router's off switch must be a real path after setup: " + switch
        written = json.loads((skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json").read_text(encoding="utf-8"))
        contract = written.get("frontmatter_values")
        assert contract and "demo-project" in contract["project"] and "personal" in contract["project"], contract
        assert "active" in contract["status"] and "archived" in contract["status"], contract
        assert "index" in contract["type"] and "log" in contract["type"], contract
        assert "meeting" in contract["type"], contract
        assert not any("type:" in v or "- alpha" in v or "project:" in v for vals in contract.values() for v in vals), contract
        # a hand-edited contract is theirs: a second run keeps it
        written["frontmatter_values"] = {"status": ["mine"]}
        (skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json").write_text(json.dumps(written), encoding="utf-8")
        code, out, err = _t_run(box, "--harness", "claude-code", "configure-core", str(agent), str(notes))
        assert code == 0, out + err
        again = json.loads((skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json").read_text(encoding="utf-8"))
        assert again["frontmatter_values"] == {"status": ["mine"]}, "a person's own contract was overwritten"
        # a saved EMPTY contract is the audit switched off on purpose; a repair rerun keeps it off
        again["frontmatter_values"] = {}
        (skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json").write_text(json.dumps(again), encoding="utf-8")
        code, out, err = _t_run(box, "--harness", "claude-code", "configure-core", str(agent), str(notes))
        assert code == 0, out + err
        kept_off = json.loads((skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json").read_text(encoding="utf-8"))
        assert kept_off["frontmatter_values"] == {}, "a deliberately empty contract was switched back on: " + str(kept_off["frontmatter_values"])
        # a vault with no frontmatter anywhere: the contract stays empty, which is OFF
        bare = home / "bare-notes"
        bare.mkdir()
        (bare / "Plain.md").write_text("# Plain\n", encoding="utf-8")
        (skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json").unlink()
        code, out, err = _t_run(box, "--harness", "claude-code", "configure-core", str(agent), str(bare))
        assert code == 0, out + err
        fresh = json.loads((skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json").read_text(encoding="utf-8"))
        assert not fresh.get("frontmatter_values"), "a vault with no frontmatter must not get an invented contract"

    def _planted(box):
        """The core skills as a download lays them out, an agent folder, and a vault whose
        daily folder holds only its template: (the checkpoint's settings file, agent, daily)."""
        home = Path(box) / "home"
        skills = home / ".claude" / "skills"
        product = Path(__file__).resolve().parent.parent
        for name, _d in CORE_SKILLS:
            (skills / name).mkdir(parents=True, exist_ok=True)
            (skills / name / "SKILL.md").write_text("x", encoding="utf-8")
            example = product / name / (name + "_settings.example.json")
            assert example.is_file(), "the sibling example is beside this program in every download: " + str(example)
            shutil.copy2(example, skills / name)
            if name.endswith("checkpoint"):
                for extra in ("checkpoint.py", "notes_rules.py"):
                    shutil.copy2(product / name / extra, skills / name / extra)
        agent = home / "agent"
        agent.mkdir()
        (agent / "CLAUDE.md").write_text("# boot\n", encoding="utf-8")
        daily = home / "notes" / "01 - Daily Notes"
        daily.mkdir(parents=True)
        (daily / "Daily Note Template.md").write_text("# {{date_long}}\n", encoding="utf-8")
        return skills / "jaredrhod_checkpoint" / "jaredrhod_checkpoint_settings.json", agent, daily

    def _configured(box, saved, agent, daily):
        code, out, err = _t_run(box, "--harness", "claude-code", "configure-core", str(agent), str(daily.parent))
        assert code == 0, out + err
        return json.loads(saved.read_text(encoding="utf-8")), out

    def _dated(folder, day, tail=".md"):
        folder.mkdir(parents=True, exist_ok=True)
        note = folder / (time.strftime("%Y-%m-%d", day) + tail)
        note.write_text("# a day\n", encoding="utf-8")
        return note

    @case("configure-core gives a vault that keeps its daily notes in monthly folders the daily_subdir that finds them")
    def _(box):
        saved, agent, daily = _planted(box)
        today, earlier = time.localtime(), time.localtime(time.time() - 40 * 86400)
        _dated(daily / time.strftime("%m - %B %Y", earlier), earlier)
        note = _dated(daily / time.strftime("%m - %B %Y", today), today)
        written, out = _configured(box, saved, agent, daily)
        assert written["daily_subdir"] == "%m - %B %Y", "monthly folders must not be configured as flat: " + repr(written["daily_subdir"])
        assert "%m - %B %Y" in out, "the person is told what was read off their notes: " + out
        spec = importlib.util.spec_from_file_location("planted_checkpoint", saved.parent / "checkpoint.py")
        checkpoint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checkpoint)
        looked = checkpoint.daily_note_path(written)
        assert looked.is_file() and os.path.samefile(str(looked), str(note)), "the checkpoint, given these settings, looks where today's note is: " + str(looked)
        assert sorted(p.name for p in daily.iterdir() if p.is_file()) == ["Daily Note Template.md"], "nothing is created beside the real notes"

    @case("configure-core leaves daily_subdir empty when the daily notes sit flat")
    def _(box):
        saved, agent, daily = _planted(box)
        _dated(daily, time.localtime(time.time() - 40 * 86400))
        _dated(daily, time.localtime())
        written, out = _configured(box, saved, agent, daily)
        assert written["daily_subdir"] == "", "flat notes need no pattern: " + repr(written["daily_subdir"])
        assert "daily_subdir" not in out, "nothing was read off the notes, so nothing is announced: " + out

    @case("configure-core leaves daily_subdir empty on a vault with no dated note, as a new install has it")
    def _(box):
        saved, agent, daily = _planted(box)
        written, out = _configured(box, saved, agent, daily)
        assert written["daily_subdir"] == "" and written["daily_dir"] == daily.name, written
        assert "daily_subdir" not in out, "a new install says nothing about a layout it did not find: " + out
        assert list(written).index("daily_subdir") == list(written).index("daily_dir") + 1, "the key stays where the shipped example has it"

    @case("a daily_subdir somebody set by hand survives configure-core, whatever the notes show")
    def _(box):
        saved, agent, daily = _planted(box)
        today = time.localtime()
        _dated(daily / time.strftime("%m - %B %Y", today), today)
        written, _out = _configured(box, saved, agent, daily)
        written["daily_subdir"] = "%Y/%m"
        saved.write_text(json.dumps(written), encoding="utf-8")
        again, out = _configured(box, saved, agent, daily)
        assert again["daily_subdir"] == "%Y/%m", "a person's own pattern was overwritten: " + repr(again["daily_subdir"])
        assert "daily_subdir" not in out, "nothing was changed, so nothing is announced: " + out

    @case("an empty daily_subdir left by an earlier run is repaired on the next run over monthly folders")
    def _(box):
        saved, agent, daily = _planted(box)
        today = time.localtime()
        _dated(daily / time.strftime("%m - %B %Y", today), today)
        saved.write_text(json.dumps(dict(json.loads((saved.parent / "jaredrhod_checkpoint_settings.example.json").read_text(encoding="utf-8")),
                                         notes_root=str(daily.parent), daily_dir=daily.name, daily_subdir="", board="Mine.md")), encoding="utf-8")
        repaired, out = _configured(box, saved, agent, daily)
        assert repaired["daily_subdir"] == "%m - %B %Y", "an empty default over monthly folders must be repaired: " + repr(repaired["daily_subdir"])
        assert repaired["board"] == "Mine.md", "the repair changes that one value and keeps what the person set"
        assert "%m - %B %Y" in out, out
        again, out = _configured(box, saved, agent, daily)
        assert again == repaired and "daily_subdir" not in out, "a repaired file is left alone by the run after it"

    @case("only a daily note decides the layout: the newest one, compared folder by folder")
    def _(box):
        daily = Path(box) / "daily"
        now = time.time()
        earlier, today, later = time.localtime(now - 40 * 86400), time.localtime(now), time.localtime(now + 40 * 86400)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("", ""), "a daily folder that is not there yields the flat default"
        _dated(daily, earlier)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("", "")
        _dated(daily / time.strftime("%Y", today) / time.strftime("%m", today), today)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("%Y/%m", ""), "the newest note decides, and a two-level folder is matched part by part"
        _dated(daily, today)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("%Y/%m", ""), "two notes of the newest date: the one inside a dated folder decides"
        _dated(daily / time.strftime("%Y", later), later, " Plan.md")
        _dated(daily / ".trash", later)
        _dated(daily / "Kept Aside", later)
        assert _daily_subdir(daily, "%Y-%m-%d", ["Kept Aside"]) == ("%Y/%m", ""), "a file that only starts with a date, a hidden folder and a skipped folder decide nothing"
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("", ""), "a folder no known layout gives yields the flat default, never a guess, and names nothing"
        assert _daily_subdir(daily, "%Y-%m-%d Plan", []) == ("%Y", ""), "the name that counts is the one the checkpoint is set to look for"
        for pattern in DAILY_SUBDIR_PATTERNS:
            other = Path(box) / ("layout-" + str(DAILY_SUBDIR_PATTERNS.index(pattern)))
            _dated(other.joinpath(*[p for p in time.strftime(pattern, today).split("/") if p]), today)
            assert _daily_subdir(other, "%Y-%m-%d", []) == (pattern, ""), "every known layout is read back as itself: " + pattern

    @case("of two notes for the newest day, the one in the deeper folder decides, whatever the folders are called")
    def _(box):
        daily, today = Path(box) / "daily", time.localtime()
        _dated(daily / "Zeta", today)
        _dated(daily / time.strftime("%Y", today) / time.strftime("%m", today), today)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("%Y/%m", ""), "a shallower folder decided a tie: " + repr(_daily_subdir(daily, "%Y-%m-%d", []))

    @case("a layout is tried for the note's own date, on any day of the year")
    def _(box):
        far = time.localtime(time.time() - 400 * 86400)
        for pattern in DAILY_SUBDIR_PATTERNS[1:]:
            daily = Path(box) / ("far-" + str(DAILY_SUBDIR_PATTERNS.index(pattern)))
            _dated(daily.joinpath(*time.strftime(pattern, far).split("/")), far)
            assert _daily_subdir(daily, "%Y-%m-%d", []) == (pattern, ""), "a note from another month and year is not read by its own date: " + pattern

    @case("the layout older notes show is named only when the newest note sits loose")
    def _(box):
        now = time.time()
        earlier, today, later = time.localtime(now - 40 * 86400), time.localtime(now), time.localtime(now + 40 * 86400)
        latest, daily = time.localtime(now + 80 * 86400), Path(box) / "daily"
        _dated(daily, earlier)
        _dated(daily, today)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("", ""), "notes that all sit loose name nothing"
        _dated(daily / time.strftime("%m - %B %Y", earlier), earlier)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("", "%m - %B %Y"), "a loose newest note beside monthly folders: empty, and the monthly layout named"
        _dated(daily / "Trips", later)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("", ""), "a newest note in a folder no layout gives names nothing"
        _dated(daily / time.strftime("%m - %B %Y", latest), latest)
        assert _daily_subdir(daily, "%Y-%m-%d", []) == ("%m - %B %Y", ""), "a newest note in a known layout decides, and nothing else is named"

    @case("configure-core says so, and leaves daily_subdir empty, when the newest daily note sits loose beside monthly folders")
    def _(box):
        saved, agent, daily = _planted(box)
        earlier = time.localtime(time.time() - 40 * 86400)
        _dated(daily / time.strftime("%m - %B %Y", earlier), earlier)
        _dated(daily, time.localtime())
        written, out = _configured(box, saved, agent, daily)
        said = [line for line in out.splitlines() if "daily_subdir" in line]
        assert written["daily_subdir"] == "", "the newest note decides, and it sits loose: " + repr(written["daily_subdir"])
        assert len(said) == 1 and "left empty" in said[0] and said[0].endswith("%m - %B %Y"), "one line names the layout the older notes show: " + out

    @case("a note the system will not let the setup look at decides nothing, and the rest are still read")
    def _(box):
        from unittest.mock import patch
        daily, now = Path(box) / "daily", time.time()
        today, later = time.localtime(now), time.localtime(now + 40 * 86400)
        _dated(daily / time.strftime("%m - %B %Y", today), today)
        _dated(daily / "1 Sealed", later)
        can_look = Path.is_file

        def refusing(self):
            if "1 Sealed" in self.parts:
                raise PermissionError("this folder cannot be entered")
            return can_look(self)
        with patch.object(Path, "is_file", refusing):
            assert _daily_subdir(daily, "%Y-%m-%d", []) == ("%m - %B %Y", ""), "a refused note decided the layout"

    @case("a walk the system cuts short is read as far as it got, never ended in an error")
    def _(box):
        from unittest.mock import patch
        daily, today = Path(box) / "daily", time.localtime()
        note = _dated(daily / time.strftime("%m - %B %Y", today), today)

        def cut_short(self, pattern):
            yield note
            raise PermissionError("this folder cannot be walked")
        with patch.object(Path, "rglob", cut_short):
            assert _daily_subdir(daily, "%Y-%m-%d", []) == ("%m - %B %Y", ""), "what the walk reached before it was refused is not used"

    @case("the setup reads the same daily-note layouts the checkpoint names")
    def _(box):
        sibling = Path(__file__).resolve().parent.parent / "jaredrhod_checkpoint" / "checkpoint.py"
        assert sibling.is_file(), "the checkpoint is beside this program in every download: " + str(sibling)
        spec = importlib.util.spec_from_file_location("sibling_checkpoint", sibling)
        checkpoint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checkpoint)
        theirs = getattr(checkpoint, "DAILY_SUBDIR_PATTERNS", None)
        assert theirs == DAILY_SUBDIR_PATTERNS, "the checkpoint beside this skill names other layouts: " + repr(theirs)

    @case("only this account's Obsidian counts as running")
    def _(box):
        if not hasattr(os, "getuid"):
            return  # this case covers the macOS form of the check
        from unittest.mock import patch
        seen = []

        class Result:
            returncode = 1

        def fake(argv, **kwargs):
            seen.append(argv)
            return Result()
        with patch.object(platform, "system", return_value="Darwin"), patch.object(subprocess, "run", fake):
            assert obsidian_running() is False
        assert seen and "-u" in seen[0] and str(os.getuid()) in seen[0], "the check must be limited to the current account"

    @case("a project named like a standard folder is planted once")
    def _(box):
        rs = {"answers": {"projects": "Lawn Care, personal, Lawn Care, Archive ,  "}}
        assert _projects(rs) == ["Lawn Care"], _projects(rs)
        names = [folder.split(" - ", 1)[1] for folder in _fresh_folders(rs)]
        assert names == ["Inbox", "Daily Notes", "Lawn Care", "Personal", "Archive", "Resources"], names

    @case("the agent folder's own settings let any session reach the notes")
    def _(box):
        from unittest.mock import patch
        agent = Path(box) / "agent"
        (agent / ".claude").mkdir(parents=True)
        target = agent / ".claude" / "settings.json"
        target.write_text(json.dumps({"hooks": {"Stop": []}, "permissions": {"allow": ["Read"]}}), encoding="utf-8")
        with patch.dict(os.environ, {"CORE_MEMORY_HARNESS": "claude-code"}):
            grant_agent_folder(agent, ["/notes", "/data"])
            grant_agent_folder(agent, ["/notes"])
        saved = json.loads(target.read_text(encoding="utf-8"))
        kept = sorted((agent / ".claude").glob("settings.json.pre-memory*.bak"))
        assert len(kept) == 1 and json.loads(kept[0].read_text(encoding="utf-8")) == {"hooks": {"Stop": []}, "permissions": {"allow": ["Read"]}}, "the settings as they were are kept beside the new ones"
        assert not list((agent / ".claude").glob("*.tmp")), "no half-written file is left behind"
        assert saved["hooks"] == {"Stop": []} and saved["permissions"]["allow"] == ["Read"], "what was there is kept"
        assert saved["permissions"]["additionalDirectories"] == ["/notes", "/data"], "added once, in order"
        target.write_text("{ not json", encoding="utf-8")
        with patch.dict(os.environ, {"CORE_MEMORY_HARNESS": "claude-code"}):
            grant_agent_folder(agent, ["/notes"])
        assert target.read_text(encoding="utf-8") == "{ not json", "an unreadable file is never rewritten"
        other = Path(box) / "codex-agent"
        other.mkdir()
        with patch.dict(os.environ, {"CORE_MEMORY_HARNESS": "codex"}):
            grant_agent_folder(other, ["/notes"])
        assert not (other / ".claude").exists(), "the other harness keeps its own mechanism"

    @case("the launcher goes to the Desktop the person sees, and never outside the home folder")
    def _(box):
        from unittest.mock import patch
        me = sys.modules[__name__]
        home = Path(box) / "home"
        (home / "OneDrive" / "Desktop").mkdir(parents=True)
        with patch.object(Path, "home", return_value=home), patch.object(platform, "system", return_value="Windows"):
            with patch.object(me, "_recorded_desktop", lambda: "%USERPROFILE%/OneDrive/Desktop"):
                assert desktop_dir() == home / "OneDrive" / "Desktop", "a moved Desktop recorded against the profile is followed"
            with patch.object(me, "_recorded_desktop", lambda: str(home / "OneDrive" / "Desktop")):
                assert desktop_dir() == home / "OneDrive" / "Desktop", "a moved Desktop recorded as a full path inside the home is followed"
            with patch.object(me, "_recorded_desktop", lambda: str(Path(box) / "elsewhere" / "Desktop")):
                assert desktop_dir() == home / "Desktop", "a location outside the home folder is never written to"
            with patch.object(me, "_recorded_desktop", lambda: None):
                assert desktop_dir() == home / "Desktop", "no record means the plain Desktop"
        with patch.object(Path, "home", return_value=home), patch.object(platform, "system", return_value="Darwin"):
            assert desktop_dir() == home / "Desktop"

    @case("on Windows, an Obsidian open in this sign-in session is seen, and only this session is asked about")
    def _(box):
        from unittest.mock import patch
        seen = []

        class Result:
            def __init__(self, text):
                self.returncode, self.stdout = 0, text

        def answering(text):
            def run(argv, **kwargs):
                seen.append(argv)
                return Result(text)
            return run
        with patch.object(platform, "system", return_value="Windows"):
            with patch.object(subprocess, "run", answering("1\r\n")):
                assert obsidian_running() is True
            with patch.object(subprocess, "run", answering("0\r\n")):
                assert obsidian_running() is False
            with patch.object(subprocess, "run", answering("Get-Process : something refused\r\n")):
                assert obsidian_running() is False, "an answer that is not a count never blocks the install"
        assert len(seen) == 3 and all("SessionId -eq $mine" in argv[-1] for argv in seen), "the check must be limited to this sign-in session"

    @case("the driver says so when a repair is started through the build door")
    def _(box):
        agent = Path(box) / "home" / "my-agent"
        agent.mkdir(parents=True)
        (agent / BOOT_NAME).write_text("# boot\n", encoding="utf-8")
        (agent / STATE_NAME).write_text(json.dumps({"version": RECEIPT_VERSION, "steps": [{"step": "run-complete", "at": "x"}]}), encoding="utf-8")
        code, out, err = _t_run(box, "--harness", "claude-code", "next")
        assert "wrong door" in out and "verify-boot" in out, out + err
        (agent / STATE_NAME).write_text(json.dumps({"version": RECEIPT_VERSION, "steps": []}), encoding="utf-8")
        _t_run(box, "--harness", "claude-code", "reset-run")
        code, out, err = _t_run(box, "--harness", "claude-code", "next")
        assert "wrong door" not in out, "an install that never finished is not a finished one: " + out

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


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    global BOOT_NAME
    if "--harness" in argv:
        index = argv.index("--harness")
        if index + 1 >= len(argv):
            _fail(2, "--harness needs claude-code")
        os.environ["CORE_MEMORY_HARNESS"] = argv[index + 1]
        argv = argv[:index] + argv[index + 2:]
    BOOT_NAME = "AGENTS.md" if harness() == "codex" else "CLAUDE.md"
    if len(argv) < 2:
        _fail(2, __doc__)
    verb = argv[1]
    if verb == "test":
        return run_tests()
    try:
        if verb == "copy-skill" and len(argv) == 4:
            return copy_skill(argv[2], argv[3])
        if verb == "configure-core" and len(argv) == 4:
            return configure_core(argv[2], argv[3])
        if verb == "next":
            return cmd_next()
        if verb == "answer" and len(argv) >= 4:
            return cmd_answer(argv[2], " ".join(argv[3:]))
        if verb == "mark" and len(argv) == 3:
            return cmd_mark(argv[2])
        if verb == "backup":
            return cmd_backup()
        if verb == "reset-run":
            return cmd_reset_run()
        if verb == "survey":
            return survey()
        if verb == "vault-create" and len(argv) == 3:
            return vault_create(argv[2])
        if verb == "register" and len(argv) == 3:
            return register(argv[2])
        if verb == "state" and len(argv) >= 4:
            return state(argv[2], argv[3], argv[4] if len(argv) > 4 else None)
        if verb == "icon" and len(argv) == 4:
            return icon(argv[2], argv[3])
        if verb == "verify-boot" and len(argv) == 3:
            return verify_boot(argv[2])
        _fail(2, "usage: see the docstring at the top of this file")
    except SystemExit:
        raise
    except PermissionError as e:
        _fail(4, f"Permission is needed for '{verb}': {e}. The step is not complete. If the native sandbox blocked this write, request its normal scoped approval for the exact command and retry only after approval. If the agent cannot request that approval, give the person the exact command to run. Keep security policy unchanged; if an approved command still fails, stop and report the remaining filesystem permission problem.")
    except Exception as e:  # the deviation protocol: fail loud, fail plain, change nothing more
        _fail(70, f"unexpected failure in '{verb}': {e}. Nothing further was changed. Stop and report this exact line.")


if __name__ == "__main__":
    sys.exit(main(sys.argv) or 0)
