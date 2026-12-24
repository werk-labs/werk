"""ws doctor: a read-only health report. Each finding has a tag; each problem names one fix."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

from werk import VERSION, instruction, journal, kitfile, paths, runs

STOPS, WEAKENS, NOT_ENABLED = "stops work", "weakens it", "not enabled"
TAGS = (STOPS, WEAKENS, NOT_ENABLED)
HEADINGS = ("## Inputs", "## Process", "## Outputs", "## Check")
ENTRY_FILES = ("AGENTS.md", "CLAUDE.md")
PREFERENCES = os.path.join("_shared", "preferences.md")
PREFERENCES_MAX_LINES = 40
VENDOR = os.path.join(paths.PLUGIN_ROOT, "vendor", "icm-architect")
COPIED = ("links.py", "index.py")
GUARD_HOOK = os.path.join(paths.PLUGIN_ROOT, "bin", "ws-hook")
GUARD_PROBE = "stages/x/output/y/check.md"
TIMEOUT = 10
PLACEHOLDERS = (".gitkeep", ".DS_Store")
PYTHON_FLOOR = (3, 9)
UPGRADE_FIX = "apply the section for your version in UPGRADE.md"


def python_version():
    # type: () -> tuple
    return tuple(sys.version_info[:3])


def plugin_version():
    # type: () -> str
    return VERSION


def platform():
    # type: () -> str
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    return "linux"


def _fix(text, fix):
    # type: (str, str) -> str
    return "%s. Fix: %s" % (text, fix)


def _run(args, cwd, stdin=None):
    """(exit code, stdout) or None when the program did not start or did not end in time."""
    try:
        result = subprocess.run(args, cwd=cwd, input=stdin, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode, result.stdout


def _read_lines(path):
    # type: (str) -> object
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read().splitlines()
    except OSError:
        return None


def _shown(run):
    # type: (str) -> str
    return "" if run == runs.UNNAMED else " " + run


def _config(ws):
    """The shared config checks of paths: a problem stops work, with the edit as its fix."""
    config, problem, fix = paths.config_snapshot(ws)
    if problem:
        if fix is None:
            default = dict(paths.DEFAULT_CONFIG, created_with=plugin_version())
            fix = "write _meta/workspace.json as %s" % json.dumps(default)
        return [(STOPS, _fix(problem, fix))], None
    return [], config


def _stages(ws):
    found = runs.stages(ws)
    if not found:
        return [(STOPS, _fix("No stage: stages/ holds no NN_name folder",
                             "ws make stage <name>"))]
    problems = []
    for stage in found:
        rel = "stages/%s/CONTEXT.md" % stage
        lines = _read_lines(os.path.join(ws, "stages", stage, "CONTEXT.md"))
        if lines is None:
            problems.append((STOPS, _fix("Stage %s has no CONTEXT.md" % stage,
                                         "write %s with the headings %s" % (rel, ", ".join(HEADINGS)))))
            continue
        for heading in HEADINGS:
            if heading not in (line.rstrip() for line in lines):
                problems.append((STOPS, _fix("%s has no %s heading" % (rel, heading),
                                             "add the line %s to %s" % (heading, rel))))
    return problems


def _entry_file(ws):
    if any(os.path.isfile(os.path.join(ws, name)) for name in ENTRY_FILES):
        return []
    return [(STOPS, _fix("No entry file: the workspace has neither AGENTS.md nor CLAUDE.md",
                         "write AGENTS.md in the workspace, saying what it is for and to read CONTEXT.md"))]


def _links(ws, config):
    script = os.path.join(VENDOR, "links.py")  # never the workspace copy: doctor runs no workspace code
    skips = [os.path.basename(str(entry).strip("/")) for entry in config.get("protected", [])]
    skips += [run for run in runs.runs(ws) if run != runs.UNNAMED and runs.is_finished(ws, run)]
    args = [sys.executable, "-I", "-B", script, ws]
    for name in skips:
        if name:
            args += ["--skip", name]
    result = _run(args, ws)
    if result is None:
        return [(WEAKENS, _fix("The link check did not answer within %d seconds" % TIMEOUT,
                               paths.command(["python3", "-I", script, ws])))]
    code, out = result
    broken = out.splitlines()[:-1]
    if code == 0:
        return []
    if not broken:
        return [(WEAKENS, _fix("The link check failed with exit %d" % code,
                               paths.command(["python3", "-I", script, ws])))]
    problems = []
    for line in broken:
        where, _, target = line.partition(": ")
        problems.append((STOPS, _fix("Broken link in %s: %s" % (where, target),
                                     "point %s in %s at a file that exists, or remove it" % (target, where))))
    return problems


def _verdicts(ws, config=None):
    problems = []
    config = paths.load_config(ws) if config is None else config
    digests, problem, bad_path = runs.read_verdicts_detail(ws)
    if problem is not None:
        shown = paths.one_line(bad_path)
        problems.append((STOPS, _fix(
            "%s is not usable (%s)" % (shown, problem),
            "remove %s and record each verdict again with ws check" % shlex.quote(bad_path))))
    for run in runs.runs(ws, config):
        for stage in runs.stages(ws):
            found = runs.verdict(ws, stage, run)
            if found == "bad":
                problems.append((STOPS, _fix(
                    "The verdict of %s%s has a first line that is neither \"pass\" nor \"fail: <why>\""
                    % (stage, _shown(run)), _record_again(stage, run))))
            elif found is not None and problem is None and runs.verdict_tampered(ws, stage, run, digests, config):
                problems.append((STOPS, _fix(
                    "The verdict of %s%s does not match its recorded digest"
                    % (stage, _shown(run)), _record_again(stage, run))))
    return problems


def _record_again(stage, run):
    # type: (str, str) -> str
    words = ["ws", "check", stage] + ([] if run == runs.UNNAMED else [run])
    return ("record it again with %s (or --fail \"<why>\")"
            % paths.command(words, "--pass", "\"<the owner's words>\""))


def _preferences(ws):
    lines = _read_lines(os.path.join(ws, PREFERENCES))
    if lines is None:
        return [(NOT_ENABLED, "No _shared/preferences.md: with it, each session starts with your "
                              "standing preferences")]
    if len(lines) > PREFERENCES_MAX_LINES:
        return [(WEAKENS, _fix("_shared/preferences.md has %d lines, past %d, so the brief grows long"
                               % (len(lines), PREFERENCES_MAX_LINES),
                               "cut _shared/preferences.md to %d lines or fewer" % PREFERENCES_MAX_LINES))]
    return []


def _order(ws):
    problems = []
    found = runs.stages(ws)
    for run in runs.runs(ws):
        for index, earlier in enumerate(found):
            if runs.verdict(ws, earlier, run) is not None or not runs.has_files(ws, earlier, run):
                continue
            later = [stage for stage in found[index + 1:] if runs.has_files(ws, stage, run)]
            if later:
                problems.append((WEAKENS, _fix("%s/%s has files and no verdict while %s has files"
                                               % (earlier, run or "output", later[0]),
                                               _record_again(earlier, run))))
    return problems


def _free_name(path):
    # type: (str) -> str
    """path, or path-2, path-3 and so on: the first name that nothing holds."""
    candidate, number = path, 1
    while os.path.lexists(candidate):
        number += 1
        candidate = "%s-%d" % (path, number)
    return candidate


def _script_copy(ws, name, plugin_copy, differs):
    """The finding for _tools/<name> against plugin_copy, or None; a differing copy is tagged differs.
    Each repair is no-clobber: cp -n and mv -n never replace what is at the target or at the
    backup name, also when it appears after doctor printed the fix."""
    rel = "_tools/" + name
    copy = os.path.join(ws, "_tools", name)
    copy_in = paths.command(["cp", "-n", plugin_copy, copy])

    def move_aside(what):
        backup = _free_name(copy + ".old")
        return _fix("%s %s" % (rel, what), "%s && %s" % (paths.command(["mv", "-n", copy, backup]), copy_in))

    if os.path.islink(copy):
        return WEAKENS, move_aside("is a link")
    if os.path.lexists(copy) and not os.path.isfile(copy):
        return WEAKENS, move_aside("is not a file")
    data, original = instruction.read_bytes(copy), instruction.read_bytes(plugin_copy)
    if data is None:
        return WEAKENS, _fix("%s is missing" % rel, "%s && %s" % (
            paths.command(["mkdir", "-p", os.path.dirname(copy)]), copy_in))
    if data.replace(b"\r\n", b"\n") != original.replace(b"\r\n", b"\n"):
        return differs, move_aside("differs from the plugin's copy")
    return None


def _copied_scripts(ws):
    found = [_script_copy(ws, name, os.path.join(VENDOR, name), WEAKENS) for name in COPIED]
    return [finding for finding in found if finding]


def _kit_scripts(ws, config):
    """The installed kit's tools/ scripts against their _tools/ copies. A changed copy still runs, so
    it is information only. A kit not installed or broken is _tools' finding, not this one's."""
    name = str(config.get("kit", "blank"))
    if name not in paths.kits():
        return []
    try:
        kitfile.load(name)
    except (paths.KitError, OSError):
        return []
    tools = os.path.join(kitfile.folder(name), "tools")
    found = [_script_copy(ws, script, os.path.join(tools, script), NOT_ENABLED)
             for script in kitfile.tool_scripts(name)]
    return [finding for finding in found if finding]


def _root_context(ws):
    if os.path.isfile(os.path.join(ws, "CONTEXT.md")):
        return []
    return [(WEAKENS, _fix("No CONTEXT.md at the workspace root, so the agent has no map of the stages",
                           "write CONTEXT.md in the workspace, listing each stage and its job"))]


def _guard(ws):
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": ws,
               "tool_input": {"file_path": GUARD_PROBE, "content": ""}}
    if os.name == "nt" and not GUARD_HOOK.lower().endswith((".exe", ".cmd", ".bat")):
        cmd = [sys.executable, "-I", "-B", GUARD_HOOK, "guard"]
    else:
        cmd = [GUARD_HOOK, "guard"]
    result = _run(cmd, ws, json.dumps(payload))
    try:
        answer = json.loads(result[1])["hookSpecificOutput"]["permissionDecision"]
    except (TypeError, ValueError, KeyError, IndexError):
        answer = None
    if answer == "deny":
        return []
    return [(WEAKENS, _fix("The guard did not answer: a write of %s was not refused" % GUARD_PROBE,
                           "/plugin install werk, then restart Claude Code"))]


def _loose_files(ws, config):
    if not config.get("run_folders", True):
        return [(NOT_ENABLED, "Run folders are off: with them, each piece of work gets its own folder "
                              "and its own verdicts")]
    problems = []
    for stage in runs.stages(ws):
        output = os.path.join(ws, "stages", stage, "output")
        try:
            names = sorted(os.listdir(output))
        except OSError:
            continue
        for name in names:
            if name not in PLACEHOLDERS and os.path.isfile(os.path.join(output, name)):
                rel = "stages/%s/output/%s" % (stage, name)
                problems.append((WEAKENS, _fix("%s is a loose file outside any run folder" % rel,
                                               "move %s into stages/%s/output/<run>/" % (shlex.quote(rel), stage))))
    return problems


def _python():
    version = python_version()
    if version >= PYTHON_FLOOR:
        return []
    return [(WEAKENS, _fix("python3 is %s, older than 3.9" % ".".join(str(n) for n in version),
                           "install Python 3.9 or later as python3"))]


def _nested_block(ws):
    if not paths.is_nested(ws):
        return []
    repo = os.path.dirname(ws)
    case, blocks = instruction.instruction_case(repo)
    target = blocks[0][0]
    if case not in ("neither", "agents") and instruction.has_mark(
            os.path.join(repo, *target.split("/")), instruction.BLOCK_MARK):
        return []
    what = ("the repository has no CLAUDE.md" if case in ("neither", "agents")
            else "no <!-- werk:start --> block in %s" % target)
    return [(WEAKENS, _fix("Claude Code loads no Werk block: %s" % what, _apply_command(repo, blocks)))]


def _printf_format(text):
    # type: (str) -> str
    """text as a printf format on one line: line breaks become \\n."""
    return text.replace("\\", "\\\\").replace("%", "%%").replace("\n", "\\n")


def _apply_command(repo, blocks):
    # type: (str, list) -> str
    """One shell command that appends each block the way ws new does, skipping files that hold one."""
    steps = ["cd %s" % shlex.quote(repo)]
    for rel, text in blocks:
        path = os.path.join(repo, *rel.split("/"))
        before = instruction.read_bytes(path)
        if before is not None and instruction.BLOCK_MARK in before and "werk:start" in text:
            continue
        lead = "" if not before else ("" if before.endswith(b"\n") else "\n") + "\n"
        if "/" in rel:
            steps.append("mkdir -p %s" % shlex.quote(rel.rsplit("/", 1)[0]))
        steps.append("printf %s >> %s" % (shlex.quote(_printf_format(lead + text)), shlex.quote(rel)))
    return " && ".join(steps)


def _major(version):
    # type: (str) -> object
    try:
        return int(str(version).split(".")[0])
    except ValueError:
        return None


def _created_with(config):
    made, now = _major(config.get("created_with", "")), _major(plugin_version())
    if made is None or now is None or made >= now:
        return []
    return [(WEAKENS, _fix("The workspace was created with Werk %s; the plugin is %s"
                           % (config.get("created_with"), plugin_version()), UPGRADE_FIX))]


_COMMAND_V = re.compile(r"^command -v ([A-Za-z0-9._-]+)$")


def _windows_browser_found():
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "msedge"):
        if shutil.which(name):
            return True
    roots = [os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")]
    rels = (
        os.path.join("Google", "Chrome", "Application", "chrome.exe"),
        os.path.join("Chromium", "Application", "chrome.exe"),
        os.path.join("Microsoft", "Edge", "Application", "msedge.exe"),
    )
    for root in roots:
        if root:
            for rel in rels:
                if os.path.isfile(os.path.join(root, rel)):
                    return True
    return False


def _probe_tool(ws, tool):
    """Run a kit tool's probe and return (exit code, stdout) or None."""
    probe = tool.get("probe", "false")
    if os.name != "nt":
        return _run(["sh", "-c", probe], ws)
    parts = [part.strip() for part in probe.split("&&")]
    if parts and all(_COMMAND_V.match(part) for part in parts):
        for part in parts:
            prog = _COMMAND_V.match(part).group(1)
            found = shutil.which(prog)
            if not found and prog == "python3":
                found = shutil.which("python")
            if not found:
                return 1, ""
        return 0, ""
    if tool.get("name") == "browser" and "google-chrome" in probe:
        return (0, "") if _windows_browser_found() else (1, "")
    if "installed_plugins.json" in probe and "design@knowledge-work-plugins" in probe:
        base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
        path = os.path.join(base, "plugins", "installed_plugins.json")
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                return (0, "") if '"design@knowledge-work-plugins"' in handle.read() else (1, "")
        except OSError:
            return 1, ""
    return _run(["cmd", "/c", probe], ws)


def _tools(ws, config):
    name = str(config.get("kit", "blank"))
    if name not in paths.kits():
        return [(WEAKENS, _fix("Kit %s is not installed in this plugin" % name,
                               "update the werk plugin, then run ws doctor"))]
    try:
        kit = kitfile.load(name)
    except paths.KitError as error:
        what_why, _, fix = str(error).rpartition(". Next: ")
        return [(STOPS, _fix(what_why, fix))]
    except OSError as error:
        return [(STOPS, _fix("kits/%s/kit.json cannot be read (%s)" % (name, error.strerror or error),
                             "update the werk plugin, then run ws doctor"))]
    problems = []
    for tool in kit.get("tools", []):
        result = _probe_tool(ws, tool)
        if result is not None and result[0] == 0:
            continue
        text = "%s is missing: %s" % (tool.get("name"), tool.get("reason", "the kit uses it"))
        install = (tool.get("install") or {}).get(platform())
        if tool.get("required"):
            problems.append((WEAKENS, _fix(text, install or "install %s, then run %s to confirm"
                                           % (tool.get("name"), tool.get("probe")))))
        else:
            problems.append((NOT_ENABLED, text + (". Install with: %s" % install if install else "")))
    return problems


def _not_enabled(ws):
    found = []
    if not journal.last_entry(ws) and not journal.last_next(ws):
        found.append((NOT_ENABLED, "No journal yet: ws journal records each session and where the "
                                   "next one starts"))
    if not os.path.isfile(os.path.join(ws, "_shared", "werk.md")):
        found.append((NOT_ENABLED, "No _shared/werk.md: it tells the agent how stages, runs and "
                                   "checks work"))
    return found


def _guarded(ws, name, check):
    """The check's findings, or one "stops work" finding for an error it did not expect."""
    try:
        return check()
    except (OSError, TypeError, ValueError, UnicodeDecodeError) as error:
        where = getattr(error, "filename", None) or ws
        return [(STOPS, _fix("The %s check failed: %s: %s" % (name, type(error).__name__, error),
                             "ws doctor, after you repair %s" % where))]


def findings(ws):
    # type: (str) -> list
    """Every finding as (tag, text), sorted by tag. Reads only; writes nothing."""
    found, config = _config(ws)
    checks = [("stage", lambda: _stages(ws)), ("entry file", lambda: _entry_file(ws)),
              ("preferences", lambda: _preferences(ws)), ("copied scripts", lambda: _copied_scripts(ws)),
              ("root CONTEXT.md", lambda: _root_context(ws)), ("python3", _python),
              ("instruction file", lambda: _nested_block(ws)), ("journal and werk.md", lambda: _not_enabled(ws))]
    if config is not None:
        checks += [("link", lambda: _links(ws, config)), ("verdict", lambda: _verdicts(ws, config)),
                   ("stage order", lambda: _order(ws)), ("guard", lambda: _guard(ws)),
                   ("run folder", lambda: _loose_files(ws, config)),
                   ("version", lambda: _created_with(config)), ("kit tool", lambda: _tools(ws, config)),
                   ("kit scripts", lambda: _kit_scripts(ws, config))]
    for name, check in checks:
        found += _guarded(ws, name, check)
    return sorted(found, key=lambda item: TAGS.index(item[0]))


def run(ws):
    # type: (str) -> int
    found = findings(ws)
    counts = [sum(1 for tag, _ in found if tag == wanted) for wanted in TAGS]
    if not counts[0] and not counts[1]:
        print("Healthy.")
    for tag, text in found:
        print("[%s] %s" % (tag, paths.one_line(text)))  # names in findings stay on one line
    print("%d stop work, %d weaken it, %d not enabled" % tuple(counts))
    return 1 if counts[0] else 0
