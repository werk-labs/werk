"""Slugs, stages, runs and verdicts."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from typing import Optional

from werk import paths

STAGE_RE = r"^[0-9][0-9][_-][a-z0-9][a-z0-9_-]*$"
UNNAMED = ""
CHECK_FILE = "check.md"
VERDICTS_FILE = os.path.join("_meta", "verdicts.json")
VERDICTS_DIR = os.path.join("_meta", "verdicts")
_SAFE_VERDICT_RUN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
FAIL_PREFIX = "fail: "
NOT_WORK = (CHECK_FILE, ".gitkeep")
NOT_WORK_ANYWHERE = (".DS_Store",)


class RunError(Exception):
    pass


def slugify(text):
    # type: (str) -> str
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def branch_slug(branch):
    # type: (str) -> str
    return slugify(branch.rsplit("/", 1)[-1])


def stages(ws):
    # type: (str) -> list
    folder = os.path.join(ws, "stages")
    if not os.path.isdir(folder):
        return []
    return sorted(
        name for name in os.listdir(folder)
        if is_stage_name(name) and os.path.isdir(os.path.join(folder, name))
    )


def is_stage_name(name):
    # type: (str) -> bool
    return re.fullmatch(STAGE_RE, name) is not None


def find_stage(ws, arg):
    # type: (str, str) -> str
    found = stages(ws)
    if arg in found:
        return arg
    matches = [name for name in found if name[:2] == arg]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise RunError(paths.fail("Two stages start with %s" % arg, ", ".join(matches),
                                  paths.command(["ws", "check"], "<full stage name>")))
    raise RunError(paths.fail("No stage named %s" % arg, "stages here: %s" % ", ".join(found),
                              "ws make stage <name>"))


def runs(ws, config=None):
    # type: (str, object) -> list
    """The run names, from the first stage. config is the snapshot the caller read, if any."""
    if not (paths.load_config(ws) if config is None else config).get("run_folders", True):
        return [UNNAMED]
    found = stages(ws)
    if not found:
        return []
    output = os.path.join(ws, "stages", found[0], "output")
    if not os.path.isdir(output):
        return []
    return sorted(
        name for name in os.listdir(output)
        if not name.startswith(".") and os.path.isdir(os.path.join(output, name))
    )


def run_folder(ws, stage, run):
    # type: (str, str, str) -> str
    output = os.path.join(ws, "stages", stage, "output")
    return output if run == UNNAMED else os.path.join(output, run)


def has_files(ws, stage, run):
    # type: (str, str, str) -> bool
    """A file at any depth of the run folder, other than check.md and .gitkeep at its top and
    .DS_Store anywhere."""
    folder = run_folder(ws, stage, run)
    for here, _, names in os.walk(folder):
        if any(name not in NOT_WORK_ANYWHERE and (here != folder or name not in NOT_WORK)
               for name in names):
            return True
    return False


def _first_line(ws, stage, run):
    # type: (str, str, str) -> Optional[str]
    path = os.path.join(run_folder(ws, stage, run), CHECK_FILE)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.readline().rstrip("\r\n")
    except OSError:
        return ""  # an unreadable check.md counts as an unreadable first line


def _classify(line):
    # type: (Optional[str]) -> Optional[str]
    if line is None:
        return None
    if line == "pass":
        return "pass"
    if line.startswith(FAIL_PREFIX):
        return "fail"
    return "bad"


def verdict(ws, stage, run):
    # type: (str, str, str) -> Optional[str]
    return _classify(_first_line(ws, stage, run))


def verdict_why(ws, stage, run):
    # type: (str, str, str) -> str
    line = _first_line(ws, stage, run)
    if _classify(line) != "fail":
        return ""
    return line[len(FAIL_PREFIX):]


def verdict_key(stage, run):
    # type: (str, str) -> str
    """Normalized POSIX relative path for one check.md entry in _meta/verdicts.json."""
    if run == UNNAMED:
        return "stages/%s/output/%s" % (stage, CHECK_FILE)
    return "stages/%s/output/%s/%s" % (stage, run, CHECK_FILE)


def verdict_digest_bytes(data):
    # type: (bytes) -> str
    """SHA-256 hex digest of verdict bytes with CRLF normalized to LF."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def verdict_digest(path):
    # type: (str) -> Optional[str]
    """SHA-256 hex digest of the verdict file at path, or None if unreadable."""
    try:
        with open(path, "rb") as handle:
            return verdict_digest_bytes(handle.read())
    except OSError:
        return None


def verdict_file(ws, run):
    # type: (str, str) -> str
    """Path to the per-run digest file in _meta/verdicts/."""
    if run == UNNAMED:
        name = ".unnamed.json"
    elif _SAFE_VERDICT_RUN.fullmatch(run):
        name = run + ".json"
    else:
        name = ".run-" + hashlib.sha256(run.encode("utf-8")).hexdigest()[:16] + ".json"
    return os.path.join(ws, VERDICTS_DIR, name)


def _read_verdict_file(path):
    # type: (str) -> tuple
    """(dict or None, problem or None) from one digest JSON file."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as error:
        return None, type(error).__name__
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        return None, "not valid JSON (line %d)" % error.lineno
    except (ValueError, RecursionError) as error:
        return None, type(error).__name__
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        return None, "must be a JSON object of strings"
    return data, None


def read_verdicts(ws):
    # type: (str) -> tuple
    """(dict or None, problem or None) from legacy _meta/verdicts.json and _meta/verdicts/*.json.

    Per-run entries override legacy entries for the same key. Returns (None, None) when neither exists.
    """
    merged = {}
    found_any = False
    legacy_path = os.path.join(ws, VERDICTS_FILE)
    if os.path.lexists(legacy_path):
        found_any = True
        legacy, problem = _read_verdict_file(legacy_path)
        if problem is not None:
            return None, problem
        merged.update(legacy)
    vdir = os.path.join(ws, VERDICTS_DIR)
    if os.path.lexists(vdir):
        if not os.path.isdir(vdir):
            return None, "_meta/verdicts is not a directory"
        try:
            names = sorted(name for name in os.listdir(vdir) if name.endswith(".json"))
        except OSError as error:
            return None, "_meta/verdicts: %s" % type(error).__name__
        for name in names:
            found_any = True
            data, problem = _read_verdict_file(os.path.join(vdir, name))
            if problem is not None:
                return None, "%s: %s" % (name, problem)
            merged.update(data)
    if not found_any:
        return None, None
    return merged, None


def write_verdict_digest(ws, stage, run, digest):
    # type: (str, str, str, str) -> None
    """Record digest for (stage, run) in its per-run file _meta/verdicts/<run>.json atomically."""
    dest = verdict_file(ws, run)
    updated = {}
    if os.path.lexists(dest):
        existing, problem = _read_verdict_file(dest)
        if problem is not None:
            raise OSError("%s is not usable (%s)" % (os.path.relpath(dest, ws), problem))
        updated.update(existing)
    updated[verdict_key(stage, run)] = digest
    vdir = os.path.join(ws, VERDICTS_DIR)
    os.makedirs(vdir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".verdicts.", suffix=".tmp", dir=vdir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(updated, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _requires_digest(config):
    # type: (Optional[dict]) -> bool
    """True when the workspace was created with Werk 1.1 or newer."""
    if not config:
        return False
    raw = str(config.get("created_with", "")).split(".")
    if len(raw) < 2:
        return False
    try:
        return (int(raw[0]), int(raw[1])) >= (1, 1)
    except ValueError:
        return False


def verdict_tampered(ws, stage, run, digests=None, config=None):
    # type: (str, str, str, Optional[dict], Optional[dict]) -> bool
    """True when check.md exists and does not match its recorded digest in _meta/verdicts.json.

    Pre-1.1 workspaces without an entry for a legacy check.md stay compatible; workspaces created
    with Werk 1.1 or newer require every check.md to have a matching recorded digest.
    """
    path = os.path.join(run_folder(ws, stage, run), CHECK_FILE)
    if not os.path.isfile(path):
        return False
    key = verdict_key(stage, run)
    expected = digests.get(key) if isinstance(digests, dict) else None
    if expected is None:
        return _requires_digest(config)
    actual = verdict_digest(path)
    return actual != expected


def tampered_verdicts(ws, config=None):
    # type: (str, Optional[dict]) -> tuple
    """([(stage, run), ...], problem or None) for every check.md that fails digest verification."""
    config = paths.load_config(ws) if config is None else config
    digests, problem = read_verdicts(ws)
    if problem is not None:
        return [], problem
    found = []
    for run in runs(ws, config):
        for stage in stages(ws):
            if verdict(ws, stage, run) not in (None, "bad") and verdict_tampered(ws, stage, run, digests, config):
                found.append((stage, run))
    return found, None


def current_stage(ws, run):
    # type: (str, str) -> str
    found = stages(ws)
    for name in found:
        if verdict(ws, name, run) != "pass":
            return name
    return found[-1] if found else ""


def out_of_order(ws, run):
    # type: (str, str) -> list
    """(later stage, the first earlier stage without a pass) for each stage of run that has work
    (files or a verdict) while an earlier stage has no pass."""
    found = stages(ws)
    problems = []
    for index, later in enumerate(found):
        if not has_files(ws, later, run) and verdict(ws, later, run) is None:
            continue
        open_before = [stage for stage in found[:index] if verdict(ws, stage, run) != "pass"]
        if open_before:
            problems.append((later, open_before[0]))
    return problems


def is_finished(ws, run):
    # type: (str, str) -> bool
    found = stages(ws)
    return bool(found) and verdict(ws, found[-1], run) == "pass"


def _branch(folder):
    # type: (str) -> Optional[str]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=folder, capture_output=True,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    name = os.fsdecode(result.stdout).strip()
    if not name or name == "HEAD":
        return None
    return name


def resolve_run(ws, name, config=None):
    # type: (str, Optional[str], object) -> str
    config = paths.load_config(ws) if config is None else config
    if not config.get("run_folders", True):
        return UNNAMED
    found = runs(ws, config)
    if name is not None:
        if name in found:
            return name
        raise RunError(paths.fail("No run named %s" % name, "runs here: %s" % ", ".join(found),
                                  paths.command(["ws", "make", "run", name])))
    branch = _branch(paths.session_root(ws))
    if branch is not None:
        slug = branch_slug(branch)
        if slug and slug in found:
            return slug
    unfinished = [run for run in found if not is_finished(ws, run)]
    if len(unfinished) == 1:
        return unfinished[0]
    if not unfinished:
        why = "there is no unfinished run"
        if found:
            why += "; finished runs: %s" % ", ".join(found)
        raise RunError(paths.fail("No run chosen", why, paths.command(["ws", "make", "run"], "<slug>")))
    raise RunError(paths.fail("No run chosen", "%d unfinished runs: %s" % (len(unfinished), ", ".join(unfinished)),
                              "ws check <stage> <run>"))
