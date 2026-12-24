"""Workspace lookup, layout and config."""
import contextlib
import errno
import glob
import hashlib
import json
import os
import re
import shlex
import tempfile
import time
import unicodedata
from typing import Optional

CONFIG = os.path.join("_meta", "workspace.json")
DEFAULT_CONFIG = {
    "werk_schema": 1,
    "kit": "blank",
    "created_with": "",
    "run_folders": True,
    "protected": [],
    "owner_proxy": False,
    "merge": "owner",
}
MERGE_POLICIES = ("owner", "agent-after-green")
MANIFESTS = (
    "package.json",
    "composer.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "Gemfile",
    "pom.xml",
    "build.gradle",
    "Package.swift",
    "mix.exs",
)
PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
KITS_DIR = os.path.join(PLUGIN_ROOT, "kits")


PROXY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RESERVED_PROXY_NAMES = frozenset(("owner", "the-owner", "the_owner", "the.owner", "human", "self", "user"))


def is_valid_proxy_name(value):
    # type: (object) -> bool
    """True when value is a safe, non-reserved agent proxy identifier."""
    if not isinstance(value, str):
        return False
    return (PROXY_NAME_RE.fullmatch(value) is not None
            and value.lower() not in RESERVED_PROXY_NAMES)


def _valid_owner_proxy(value):
    # type: (object) -> bool
    if isinstance(value, bool):
        return True
    return is_valid_proxy_name(value)


KIT_RE = r"[a-z0-9-]+"
# What each key must hold, as the edit an owner makes: (key, test, the value to set).
CONFIG_RULES = (
    ("werk_schema", lambda v: isinstance(v, int) and not isinstance(v, bool), "a whole number, such as 1"),
    ("kit", lambda v: isinstance(v, str) and re.fullmatch(KIT_RE, v) is not None,
     'a kit name of lower-case letters, digits and dashes, such as "blank"'),
    ("created_with", lambda v: isinstance(v, str), 'text, such as "0.1.0"'),
    ("run_folders", lambda v: isinstance(v, bool), "true or false"),
    ("protected", lambda v: isinstance(v, list) and all(is_relative_path(e) for e in v),
     "a list of folder names, or []"),
    ("owner_proxy", _valid_owner_proxy,
     'false, true, or an agent name (letters, digits, dot, dash, underscore; not "owner")'),
    ("merge", lambda v: isinstance(v, str) and v in MERGE_POLICIES, '"owner" or "agent-after-green"'),
)


class KitError(Exception):
    pass


class LockError(Exception):
    """The workspace lock was demanded and could not be taken."""


class DuplicateKeyError(ValueError):
    """A JSON object contained the same key more than once."""


def no_duplicate_keys(pairs):
    # type: (list) -> dict
    """json object_pairs_hook that rejects duplicate keys inside a single JSON object."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError("duplicate key %s" % ascii(key))
        result[key] = value
    return result


_AGENT_ENV_VARS = (
    ("CODEX_SANDBOX", "codex"),
    ("CODEX_THREAD_ID", "codex"),
    ("CODEX_CI", "codex"),
    ("CODEX_PLUGIN_ROOT", "codex"),
    ("ANTIGRAVITY_AGENT", "antigravity"),
    ("GROK_BUILD", "grok-build"),
    ("GROK_PLUGIN_ROOT", "grok-build"),
    ("CURSOR_AGENT", "cursor"),
    ("CLAUDECODE", "claude-code"),
    ("CLAUDE_CODE_ENTRYPOINT", "claude-code"),
    ("CLAUDE_PLUGIN_ROOT", "claude-code"),
    ("AI_AGENT", "agent"),
)


def _truthy_env(name):
    # type: (str) -> str
    value = os.environ.get(name, "").strip()
    return value if value and value.lower() not in ("0", "false") else ""


def is_antigravity_env():
    # type: () -> bool
    """True when environment markers identify an Antigravity session."""
    if os.environ.get("WERK_HARNESS", "").strip().lower() == "antigravity":
        return True
    return bool(os.environ.get("PLUGIN_ROOT", "").strip()
                and not os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip())


def detect_agent_env():
    # type: () -> tuple
    """(env_var_desc, agent_name) if inside an agent shell, else (None, None).

    Explicit WERK_HARNESS wins over inherited markers. When multiple distinct agent
    families are present without WERK_HARNESS, reports "agent" instead of guessing.
    """
    explicit = _truthy_env("WERK_HARNESS")
    if explicit:
        normalized = explicit.lower().replace("_", "-")
        name = normalized if is_valid_proxy_name(normalized) else "agent"
        return "WERK_HARNESS", name
    matches = []
    if os.environ.get("PLUGIN_ROOT", "").strip() and not os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip():
        matches.append(("PLUGIN_ROOT", "antigravity"))
    for var, default_name in _AGENT_ENV_VARS:
        value = _truthy_env(var)
        if not value:
            continue
        if var == "AI_AGENT" and is_valid_proxy_name(value):
            matches.append((var, value))
        else:
            matches.append((var, default_name))
    if not matches:
        return None, None
    families = []
    for _, name in matches:
        if name not in families:
            families.append(name)
    if len(families) > 1:
        return ", ".join(var for var, _ in matches), "agent"
    return matches[0]


def is_relative_path(entry):
    # type: (object) -> bool
    """A non-empty relative path as a string, with no empty or ".." part (one trailing / allowed)."""
    if not isinstance(entry, str) or not entry or entry.startswith(("/", "\\")) or one_line(entry) != entry:
        return False  # a Cc, Zl or Zp character could split one ignore rule into several
    if len(entry) >= 2 and entry[1] == ":":
        return False
    normalized = entry.replace("\\", "/")
    parts = (normalized[:-1] if normalized.endswith("/") else normalized).split("/")
    return all(part not in ("", "..") for part in parts)


def command(words, *placeholders):
    # type: (list, *str) -> str
    """A command a person can paste: every word shell-quoted, then the placeholders as they are."""
    return " ".join([shlex.quote(str(word)) for word in words] + list(placeholders))


LINE_BREAKING = ("Cc", "Zl", "Zp")


def one_line(text):
    # type: (str) -> str
    """text with every control character and line or paragraph separator (Unicode Cc, Zl, Zp)
    replaced by "?", so a name cannot break a message into lines or fake a line of its own."""
    return "".join("?" if unicodedata.category(char) in LINE_BREAKING else char for char in str(text))


def fail(what, why, nxt):
    # type: (str, str, str) -> str
    return "%s. Why: %s. Next: %s" % (one_line(what), one_line(why), one_line(nxt))


def find_workspace(start):
    # type: (str) -> Optional[str]
    """The nearest workspace at start or above, checking <d> then <d>/werk."""
    folder = os.path.realpath(start)
    while True:
        for candidate in (folder, os.path.join(folder, "werk")):
            if os.path.isfile(os.path.join(candidate, CONFIG)):
                return os.path.realpath(candidate)
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def is_code_repository(folder):
    # type: (str) -> bool
    if os.path.exists(os.path.join(folder, ".git")):
        return True
    if any(os.path.exists(os.path.join(folder, name)) for name in MANIFESTS):
        return True
    return any(os.path.isfile(p) for p in glob.glob(os.path.join(glob.escape(folder), "*.csproj")))


def is_nested(ws):
    # type: (str) -> bool
    return os.path.basename(ws) == "werk" and is_code_repository(os.path.dirname(ws))


def session_root(ws):
    # type: (str) -> str
    return os.path.dirname(ws) if is_nested(ws) else ws


def _read_config(ws):
    """(the parsed object or None, the problem or None)."""
    try:
        with open(os.path.join(ws, CONFIG), encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as error:
        return None, "_meta/workspace.json cannot be read (%s)" % type(error).__name__
    if not text.strip():
        return None, "_meta/workspace.json is empty"
    try:
        data = json.loads(text, object_pairs_hook=no_duplicate_keys)
    except json.JSONDecodeError as error:
        return None, "_meta/workspace.json is not valid JSON (line %d)" % error.lineno
    except DuplicateKeyError as error:
        return None, "_meta/workspace.json is not usable (%s)" % error
    except (ValueError, RecursionError) as error:
        return None, "_meta/workspace.json cannot be parsed (%s)" % type(error).__name__
    if not isinstance(data, dict):
        return None, "_meta/workspace.json is not a JSON object"
    return data, None


def _defaults():
    # type: () -> dict
    return dict(DEFAULT_CONFIG, protected=[])


_PINNED = {}


@contextlib.contextmanager
def pinned(ws, config):
    """For one command: every config read of ws returns this validated snapshot, so the file is
    read once and a change to it during the command cannot change the layout."""
    _PINNED[ws] = config
    try:
        yield
    finally:
        _PINNED.pop(ws, None)


def config_snapshot(ws):
    # type: (str) -> tuple
    """(config, problem, fix) from one read (or the snapshot pinned for this command). Missing keys take their defaults. With a problem,
    config is the defaults and fix is the edit that repairs a wrong value (None when the file
    itself is unusable)."""
    if ws in _PINNED:
        return dict(_PINNED[ws], protected=list(_PINNED[ws]["protected"])), None, None
    data, problem = _read_config(ws)
    if problem is not None:
        return _defaults(), problem, None
    for key, valid, wanted in CONFIG_RULES:
        if key in data and not valid(data[key]):
            return (_defaults(), '"%s" in _meta/workspace.json must be %s' % (key, wanted),
                    'set "%s" in _meta/workspace.json to %s' % (key, wanted))
    config = _defaults()
    config.update(data)
    return config, None, None


def read_config(ws):
    # type: (str) -> tuple
    """(config, problem) from one read of _meta/workspace.json: the one config reader."""
    config, problem, _ = config_snapshot(ws)
    return config, problem


def load_config(ws):
    # type: (str) -> dict
    return read_config(ws)[0]


def config_problem(ws):
    # type: (str) -> Optional[str]
    return read_config(ws)[1]


def kits():
    # type: () -> list
    if not os.path.isdir(KITS_DIR):
        return []
    return sorted(
        name for name in os.listdir(KITS_DIR) if os.path.isdir(os.path.join(KITS_DIR, name))
    )


def load_kit(name):
    # type: (str) -> dict
    path = os.path.join(KITS_DIR, name, "kit.json")
    if name not in kits() or not os.path.isfile(path):
        raise KitError(
            fail("No kit named %s" % name, "kits here: %s" % ", ".join(kits()),
                 'ws new <plan file>, after you set "kit" to one of them')
        )
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _msvcrt_lock(fd):
    # type: (int) -> None
    import msvcrt

    while True:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            return
        except OSError as error:
            if error.errno in (errno.EDEADLK, errno.EACCES):
                time.sleep(0.05)
                continue
            raise


def _msvcrt_unlock(fd):
    # type: (int) -> None
    import msvcrt

    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


def _windows_lock_path(folder):
    # type: (str) -> str
    key = hashlib.sha256(os.path.normcase(os.path.realpath(folder)).encode("utf-8")).hexdigest()
    return os.path.join(tempfile.gettempdir(), "werk-lock-%s.lock" % key)


@contextlib.contextmanager
def locked(folder, required=False):
    """Hold an exclusive lock on folder, so a second writer waits, then sees this one's work.
    Uses fcntl.flock on POSIX and msvcrt.locking on Windows. Without a lock primitive, when the
    folder cannot be opened, or when locking fails: go on unlocked, or, when required, raise
    LockError with the reason before anything runs under the lock."""
    try:
        import fcntl
    except ImportError:
        fcntl = None
    msvcrt = None
    if fcntl is None:
        try:
            import msvcrt as _msvcrt
            msvcrt = _msvcrt
        except ImportError:
            msvcrt = None
    if fcntl is None and msvcrt is None:
        if required:
            raise LockError("this system has no file locks (fcntl)")
        yield
        return
    if fcntl is not None:
        try:
            handle = os.open(folder, os.O_RDONLY)
        except OSError as error:
            if required:
                raise LockError("%s cannot be opened: %s" % (folder, error.strerror or error))
            handle = None
        try:
            if handle is not None:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX)
                except OSError as error:
                    if required:
                        raise LockError("flock failed on %s: %s" % (folder, error.strerror or error))
                    # otherwise go on without the lock
            yield
        finally:
            if handle is not None:
                os.close(handle)
        return
    if not os.path.isdir(folder):
        if required:
            raise LockError("%s cannot be opened: not a directory" % folder)
        yield
        return
    lock_path = _windows_lock_path(folder)
    handle = None
    held = False
    try:
        handle = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        if os.fstat(handle).st_size == 0:
            os.write(handle, b"0")
    except OSError as error:
        if handle is not None:
            os.close(handle)
            handle = None
        if required:
            raise LockError("%s cannot be opened: %s" % (lock_path, error.strerror or error))
    try:
        if handle is not None:
            try:
                _msvcrt_lock(handle)
                held = True
            except OSError as error:
                if required:
                    raise LockError("locking failed on %s: %s" % (folder, error.strerror or error))
        yield
    finally:
        if handle is not None:
            if held:
                _msvcrt_unlock(handle)
            os.close(handle)
