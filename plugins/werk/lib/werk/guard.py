"""The PreToolUse guard: refuses a few kinds of writes inside a workspace."""
import json
import os
import re
from typing import Optional

from werk import kitfile, paths, runs, shell

PREFIX = "WERK-GUARD: "
_CLUSTER = re.compile(r"-[A-Za-z]+")
_SPACE = re.compile(r"\s")


def _cluster(rule, word):
    # type: (dict, shell.Word) -> tuple
    """(refused, takes the next word) for a single-dash cluster: the -abc at the start of the
    resolved word, however it is quoted, read left to right up to the first short value option
    of the rule; whatever follows in the word is that option's value. A word with white space
    before that point is not an option."""
    start = _CLUSTER.match(word)
    if start is None:
        return False, False
    letters = start.group()[1:]
    values = [position for position, letter in enumerate(letters, 1) if "-" + letter in rule["value_options"]]
    if _SPACE.search(word[:values[0] + 1] if values else word):
        return False, False
    for position, letter in enumerate(letters, 1):
        if "-" + letter in rule["value_options"]:
            return False, position == len(word) - 1  # -am x: x is the value
        if letter in rule["letters"]:
            return True, False
    return False, False


def _refuse(what, why, nxt):
    # type: (str, str, str) -> str
    return PREFIX + paths.fail(what, why, nxt)


def _inside(full, folder):
    # type: (str, str) -> bool
    """full is folder or below it; folder may be the root, / or C:\\."""
    norm_full = os.path.normcase(os.path.normpath(full))
    norm_folder = os.path.normcase(os.path.normpath(folder))
    return norm_full == norm_folder or norm_full.startswith(
        norm_folder if norm_folder.endswith(os.sep) else norm_folder + os.sep
    )


def _ancestors(path):
    # type: (str) -> list
    """path and every folder above it, nearest first."""
    found = [path]
    while os.path.dirname(found[-1]) != found[-1]:
        found.append(os.path.dirname(found[-1]))
    return found


def _same(one, other):
    # type: (str, str) -> bool
    try:
        return os.path.samefile(one, other)
    except (OSError, ValueError):
        return False


def _within(full, folder):
    # type: (str, str) -> bool
    """full is folder or below it: by spelling, or by file identity for the part of full that
    exists (a volume that ignores case reaches one folder by several spellings)."""
    if _inside(full, folder):
        return True
    if not os.path.isdir(folder):
        return False
    return any(_same(up, folder) for up in _ancestors(full) if os.path.exists(up))


def _respell(full, ws):
    # type: (str, str) -> str
    """full with its workspace part spelled as ws, when an existing folder above full is the
    workspace by identity; else full unchanged."""
    if _inside(full, ws):
        return full
    for up in _ancestors(full):
        if os.path.exists(up) and _same(up, ws):
            return os.path.join(ws, os.path.relpath(full, up))
    return full


def _protected_refusal(ws, config, full):
    # type: (str, dict, str) -> Optional[str]
    for entry in config.get("protected", []):
        name = str(entry).replace("\\", "/").strip("/")
        if name and _within(full, os.path.realpath(os.path.join(ws, *name.split("/")))):
            return _refuse("%s/ is protected" % name, "it is on the protected list of this workspace",
                           "write somewhere else, or ask the owner to change _meta/workspace.json")
    return None


def check_path(ws, config, full):
    # type: (str, dict, str) -> Optional[str]
    """full is a real path inside the workspace ws (a real path). Returns a refusal reason or None."""
    reason = _protected_refusal(ws, config, full)
    if reason:
        return reason
    if config.get("run_folders", True):
        # a passed run folder reached by another spelling of the same folder
        locked = [found for found in _passed_runs(ws, ws)
                  if _within(full, runs.run_folder(ws, *found)) and not _inside(full, runs.run_folder(ws, *found))]
        if locked:
            return _passed_refusal(locked)
    parts = os.path.relpath(full, ws).split(os.sep)
    if parts[0] == "_archive" and os.path.isfile(full):
        return _refuse("_archive files are not edited", "the archive is a record",
                       "copy the file out of _archive and edit the copy")
    if parts[0] != "stages":
        return None
    stage = parts[1] if len(parts) >= 3 else "<stage>"
    in_run = len(parts) >= 5 and parts[2] == "output"
    run = parts[3] if in_run else "<run>"
    if parts[-1] == runs.CHECK_FILE:
        words = ["ws", "check"] + [parts[1]] * (len(parts) >= 3) + [run] * in_run
        return _refuse("only ws check writes check.md", "a verdict comes from a check",
                       paths.command(words, *["<stage>"] * (len(parts) < 3) + ["<run>"] * (not in_run)))
    if not config.get("run_folders", True):
        return None
    if in_run and run not in _known_runs(ws, config, run):
        return _refuse("no run named %s" % run, "a run starts in the first stage",
                       paths.command(["ws", "make", "run", run]))
    if len(parts) >= 4 and parts[2] == "output":
        if len(parts) == 4 and not os.path.isdir(full):
            return None  # a loose file directly in output/
        found = [(parts[1], parts[3])] if _passed(ws, parts[1], parts[3]) else []
    else:
        found = _passed_runs(ws, full)
    return _passed_refusal(found)


def linked_refusal(ws, config, full):
    # type: (str, dict, str) -> Optional[str]
    """full is a real path outside the workspace ws. Refused, as check_path refuses it, when it
    is inside the real path of a protected entry that links outside the workspace."""
    for entry in config.get("protected", []):
        name = str(entry).replace("\\", "/").strip("/")
        target = os.path.realpath(os.path.join(ws, *name.split("/"))) if name else ""
        if name and not _inside(target, ws) and _within(full, target):
            return _protected_refusal(ws, config, full)
    return None


def _passed_refusal(found):
    # type: (list) -> Optional[str]
    if not found:
        return None
    return _refuse("this run has passed", "a passed stage is locked",
                   paths.command(["ws", "check", found[0][0], found[0][1]], "--reopen",
                                 "\"<the owner's words>\""))


def _known_runs(ws, config, run):
    # type: (str, dict, str) -> list
    """The runs of the workspace; when the first stage cannot be listed, run is taken as known."""
    try:
        return runs.runs(ws, config)
    except OSError:
        return [run]


def _passed(ws, stage, name):
    # type: (str, str, str) -> bool
    """Read one run's verdict from its path; a verdict that cannot be read counts as not passed."""
    try:
        return runs.verdict(ws, stage, name) == "pass"
    except OSError:
        return False


def _passed_runs(ws, folder):
    # type: (str, str) -> list
    """(stage, run) for every passed run below folder, a folder above the run level.

    A stages/ or output/ folder that cannot be listed is skipped.
    """
    found = []
    for stage in _subfolders(os.path.join(ws, "stages")):
        for name in _subfolders(os.path.join(ws, "stages", stage, "output")):
            if _inside(runs.run_folder(ws, stage, name), folder) and _passed(ws, stage, name):
                found.append((stage, name))
    return found


def _subfolders(folder):
    # type: (str) -> list
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(n for n in names if os.path.isdir(os.path.join(folder, n)))


class _Words(object):
    """The words of a command for one rule, read once, with the value of an option skipped."""

    def __init__(self, rule, words):
        self.rule, self.words, self.i = rule, words, 0

    def __iter__(self):
        return self

    def __next__(self):
        if self.i >= len(self.words):
            raise StopIteration
        self.i += 1
        return self.words[self.i - 1]

    def skip_value(self):
        """Skip the next word as an option's value, unless it is an unquoted blocked word."""
        if self.i < len(self.words):
            word = self.words[self.i]
            if word.quoted or word not in self.rule["words"]:
                self.i += 1


def _program_name(word):
    # type: (str) -> str
    """Program basename across POSIX and Windows paths, case-insensitive, without .exe."""
    name = re.split(r"[/\\]", str(word))[-1].lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name


def rule_refusal(rule, words):
    # type: (dict, list) -> Optional[str]
    """The refusal reason when the command words match the kit guard rule, or None.

    The program is the basename of the first word; the subcommand is its first word that is
    not an option, the word after a value option skipped unless it is an unquoted entry of
    "words" (git rebase -m --no-verify). After it, a word refuses when it is in "words",
    starts with one of "prefixes", or starts with a cluster -abc holding one of "letters"
    before its first short value option. Words are judged by their resolved text, however
    quoted; a word holding white space is not an option. After a bare --, only "prefixes"
    apply. An unresolved word never matches.
    """
    if not words or words[0].unresolved or _program_name(words[0]) != rule["program"].lower():
        return None
    rest = _Words(rule, words[1:])
    for word in rest:
        if word in rule["value_options"]:
            rest.skip_value()
        elif not word.startswith("-"):
            if word.unresolved or (rule["subcommand"] and word != rule["subcommand"]):
                return None
            break
    else:
        return None
    for word in rest:
        if word == "--":
            return _after_dashes(rule, rest)
        if word.unresolved:
            continue
        if word in rule["value_options"]:
            rest.skip_value()
        elif word in rule["words"] or word.startswith(tuple(rule["prefixes"])):
            return _refuse(rule["what"], rule["why"], rule["next"])
        else:
            refused, takes_value = _cluster(rule, word)
            if refused:
                return _refuse(rule["what"], rule["why"], rule["next"])
            if takes_value:
                rest.skip_value()
    return None


def _after_dashes(rule, rest):
    # type: (dict, _Words) -> Optional[str]
    """After --, no word is an option, but a word that starts with one of "prefixes" (a forced
    refspec +main) still refuses."""
    for word in rest:
        if not word.unresolved and word.startswith(tuple(rule["prefixes"])):
            return _refuse(rule["what"], rule["why"], rule["next"])
    return None


def _kit_rules(config):
    # type: (dict) -> list
    """The guard rules of the workspace's kit; a kit that fails to load gives none."""
    try:
        return kitfile.load(config.get("kit"))["guard"]
    except Exception:
        return []


def _command_refusal(config, cmd):
    # type: (dict, str) -> Optional[str]
    commands = shell.command_words(cmd)
    rules = _kit_rules(config) if commands else []
    for words in commands:
        for rule in rules:
            reason = rule_refusal(rule, words)
            if reason:
                return reason
    return None


def _target_refusal(ws, config, path):
    # type: (str, dict, str) -> Optional[str]
    """Judge a write target twice: by its fully resolved path, and by its parent folder resolved
    with its last name kept (rm of a link stored in a protected folder removes that entry)."""
    full = os.path.realpath(path)
    name = os.path.basename(path)
    judged = [full]
    if name not in ("", ".", ".."):  # "..", like "footage/", names no entry of its own
        judged.append(os.path.join(os.path.realpath(os.path.dirname(path)), name))
    for candidate in judged:
        candidate = _respell(candidate, ws)
        if _inside(candidate, ws) and candidate != ws:
            reason = check_path(ws, config, candidate)
        elif _inside(ws, candidate) and config.get("run_folders", True):
            # the workspace root or a folder above it: refused when it holds a passed run
            reason = _passed_refusal(_passed_runs(ws, candidate))
        else:
            reason = linked_refusal(ws, config, candidate)
        if reason:
            return reason
    return None


def _removal_refusal(ws, config, path):
    # type: (str, dict, str) -> Optional[str]
    """rm with a recursive flag on path: refused when path, by identity, is the workspace entry of
    a protected folder (a real folder or a link) or a folder above it; for a link, also where it
    points or a folder above that, inside the workspace or not (by spelling when gone)."""
    full = os.path.realpath(path)
    name = os.path.basename(path)
    judged = [full]
    if name not in ("", ".", ".."):
        judged.append(os.path.join(os.path.realpath(os.path.dirname(path)), name))
    for entry in config.get("protected", []):
        entry_name = str(entry).replace("\\", "/").strip("/")
        place = os.path.join(ws, *entry_name.split("/")) if entry_name else ""
        if not entry_name or not os.path.lexists(place):
            continue
        ups = _ancestors(place) + _ancestors(os.path.realpath(place))
        for candidate in judged:
            if any(up == candidate or (os.path.exists(up) and _same(up, candidate)) for up in ups):
                return _refuse("%s/ is protected" % entry_name, "it is on the protected list of this workspace",
                               "write somewhere else, or ask the owner to change _meta/workspace.json")
    return None


_WRITE_TOOLS = frozenset((
    "Write", "Edit",
    "write", "edit",
    "write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content",
))
_SHELL_TOOLS = frozenset(("Bash", "bash", "shell", "exec_command", "run_command"))
_PATCH_TOOLS = frozenset(("apply_patch",))
_PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete|Move to) File:\s*(.+?)\s*$", re.M)


def _is_antigravity(payload):
    # type: (dict) -> bool
    if os.environ.get("WERK_HARNESS") == "antigravity":
        return True
    return isinstance(payload.get("toolCall"), dict) or "hookEventName" in payload


def _payload_cwd(payload):
    # type: (dict) -> str
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        return cwd
    workspaces = payload.get("workspacePaths")
    if isinstance(workspaces, list) and workspaces and isinstance(workspaces[0], str) and workspaces[0]:
        return workspaces[0]
    return os.getcwd()


def _extract_tool(payload):
    # type: (dict) -> tuple
    """(tool_name, tool_input dict) from Claude Code, Codex, Grok Build or Antigravity payloads."""
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        name = tool_call.get("name") or ""
        args = tool_call.get("args")
        return name if isinstance(name, str) else "", args if isinstance(args, dict) else {}
    name = payload.get("tool_name") or ""
    args = payload.get("tool_input")
    return name if isinstance(name, str) else "", args if isinstance(args, dict) else {}


def _file_targets(tool_input, cwd):
    # type: (dict, str) -> list
    for key in ("file_path", "Path", "TargetFile", "path", "target_file"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return [(value, cwd)]
    return []


def _shell_command(tool_input):
    # type: (dict) -> str
    for key in ("command", "CommandLine", "cmd"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _patch_targets(tool_input, cwd):
    # type: (dict, str) -> list
    for key in ("input", "patch"):
        text = tool_input.get(key)
        if isinstance(text, str) and text:
            return [(match.group(1), cwd) for match in _PATCH_FILE.finditer(text)]
    return []


def decide(payload):
    # type: (dict) -> Optional[str]
    """The refusal reason for a PreToolUse payload, or None."""
    cwd = _payload_cwd(payload)
    ws = paths.find_workspace(cwd)
    if ws is None:
        return None
    config, problem = paths.read_config(ws)  # one read: the snapshot every check below uses
    if problem is not None:
        return None
    tool, tool_input = _extract_tool(payload)
    targets = []
    cmd = ""
    if tool in _WRITE_TOOLS:
        targets += _file_targets(tool_input, cwd)
    elif tool in _PATCH_TOOLS:
        targets += _patch_targets(tool_input, cwd)
    elif tool in _SHELL_TOOLS:
        cmd = _shell_command(tool_input)
        targets += shell.bash_targets(cmd, cwd)
    for target, base in targets:
        try:
            reason = _target_refusal(ws, config, os.path.join(base, os.path.expanduser(target)))
        except (OSError, ValueError):
            continue
        if reason:
            return reason
    if tool in _SHELL_TOOLS:
        for target, base in shell.recursive_removals(cmd, cwd):
            try:
                reason = _removal_refusal(ws, config, os.path.join(base, os.path.expanduser(target)))
            except (OSError, ValueError):
                continue
            if reason:
                return reason
        return _command_refusal(config, cmd)
    return None


def run(stdin):
    # type: (object) -> int
    """ws guard: read the payload from stdin, print a deny or nothing. Always 0."""
    payload = None
    try:
        payload = json.loads(stdin.read())
        reason = decide(payload) if isinstance(payload, dict) else None
    except Exception:
        return 0
    antigravity = isinstance(payload, dict) and _is_antigravity(payload)
    if reason:
        if antigravity:
            print(json.dumps({"decision": "deny", "reason": reason}))
        else:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                     "permissionDecision": "deny",
                                                     "permissionDecisionReason": reason}}))
    elif antigravity:
        print("{}")
    return 0
