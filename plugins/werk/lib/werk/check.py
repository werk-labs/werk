"""ws check: the only writer of a verdict file (check.md), from check scripts or the owner's words."""
import os
import shlex
import subprocess
import sys
import tempfile

from werk import kitfile, paths, runs

CHECKS = os.path.join("_tools", "checks")
KIT_SCRIPT = "kit.py"
PARTIAL = 3
PERSON = 4
CRASHED = "check script crashed"
WORDS = "\"<the owner's words>\""
OWNER_MODES = ("pass", "skip", "reopen")
SHIP = ("software", "05_ship")  # the kit and the stage no proxy decides
# One of these set means an agent runs the shell. Which agent it is, nobody guesses.
AGENT_VARS = ("AI_AGENT", "ANTIGRAVITY_AGENT", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PLUGIN_ROOT",
              "CODEX_CI", "CODEX_PLUGIN_ROOT", "CODEX_SANDBOX", "CODEX_THREAD_ID", "CURSOR_AGENT",
              "GROK_BUILD", "GROK_PLUGIN_ROOT", "PLUGIN_ROOT", "WERK_HARNESS")
LEARN = ("Reopened %s. Next: make the correction and pass the check again; "
         "then offer /werk:learn in one line so the lesson is kept.\n")


def _actor(config, stage):
    # type: (dict, str) -> tuple
    """(who an owner flag is recorded as, None), or (None, why it is refused)."""
    agent = next((name for name in AGENT_VARS if os.environ.get(name)), None)
    if agent is None and sys.stdin is not None and sys.stdin.isatty():
        return "owner", None
    proxy = config.get("owner_proxy")
    if proxy and (config.get("kit"), stage) != SHIP:
        return proxy, None
    return None, "%s is set, so an agent runs this shell" % agent if agent else "there is no terminal"


def scripts_for(ws, stage):
    # type: (str, str) -> list
    """The kit script (or the workspace's kit.py in its place), then the other *.py in name order."""
    folder = os.path.join(ws, CHECKS, stage)
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    found = []
    if KIT_SCRIPT in names:
        found.append(os.path.join(folder, KIT_SCRIPT))
    else:
        kit = paths.load_config(ws).get("kit", "")
        if kit in paths.kits():  # only an installed kit's scripts, never a path built from config
            kit_script = os.path.join(kitfile.folder(kit), "checks", stage + ".py")
            if os.path.isfile(kit_script):
                found.append(kit_script)
    found += [os.path.join(folder, name) for name in names
              if name.endswith(".py") and name != KIT_SCRIPT and os.path.isfile(os.path.join(folder, name))]
    return found


def has_script_check(ws, stage):
    # type: (str, str) -> bool
    """A check folder that cannot be listed counts as no script check."""
    try:
        return bool(scripts_for(ws, stage))
    except OSError:
        return False


def _escaped(name):
    # type: (str) -> str
    """name for one line of a message: every control character (below 0x20, and 0x7f) as an escape."""
    return "".join(repr(char)[1:-1] if ord(char) < 0x20 or ord(char) == 0x7f else char for char in name)


def _command(stage, run, *placeholders):
    # type: (str, str, *str) -> str
    words = ["ws", "check", stage] + ([] if run == runs.UNNAMED else [run])
    return paths.command(words, *placeholders)


def _run_script(ws, path, folder):
    """Run one script. Returns (exit code or None when it could not start, last printed line)."""
    try:
        result = subprocess.run([sys.executable, "-I", "-B", path, ws, folder], cwd=ws,
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as error:
        sys.stderr.write("%s: %s\n" % (os.path.basename(path), error))
        return None, ""
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return result.returncode, lines[-1] if lines else ""


def _from_scripts(ws, scripts, folder, day):
    # type: (str, list, str, str) -> tuple
    """(line 1, line 2, person) from running every script in order. person is the last line of
    the first script that exited PERSON, or None."""
    why = partial = person = None
    for path in scripts:
        code, last = _run_script(ws, path, folder)
        name = os.path.basename(path)[:-len(".py")]
        if code in (1, PARTIAL, PERSON) and not last:
            last = "%s printed no reason" % name
        if code == PARTIAL:
            partial = partial or last
        elif code == PERSON:
            person = person or last
        elif code != 0 and why is None:
            why = last if code == 1 else CRASHED
    names = ", ".join(os.path.basename(path)[:-len(".py")] for path in scripts)
    line2 = "script: %s | %s" % (names, day)
    if partial:
        line2 += " | partial: %s" % partial
    return ("pass" if why is None else runs.FAIL_PREFIX + why), line2, person


def _write(folder, text):
    # type: (str, str) -> str
    """Write check.md atomically, unlocking any existing read-only verdict briefly and locking
    the written file read-only (0o444). Returns its SHA-256 hex digest."""
    fd, tmp = tempfile.mkstemp(prefix=".check.", suffix=".tmp", dir=folder)
    dest = os.path.join(folder, runs.CHECK_FILE)
    unlocked = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        if os.path.lexists(dest) and not os.path.islink(dest):
            os.chmod(dest, 0o644)
            unlocked = True
        os.replace(tmp, dest)
        unlocked = False
        os.chmod(dest, 0o444)
        return runs.verdict_digest_bytes(text.encode("utf-8"))
    except BaseException:
        if unlocked:
            try:
                os.chmod(dest, 0o444)
            except OSError:
                pass
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _tamper_finding(ws, config, stage, run, mode):
    # type: (str, dict, str, str, object) -> object
    """A [stops work] message when a digest file is unusable or a verdict fails digest verification,
    or None. Owner --pass/--fail/--skip may repair the targeted stage and run, whatever else is bad."""
    tampered, unusable = runs.tampered_verdicts(ws, config)
    if mode in ("pass", "fail", "skip") and (stage, run) in tampered:
        return None
    for name, why in unusable:
        return ("[stops work] %s is not usable (%s). "
                "Fix: remove %s and record each verdict it held again with ws check" % (name, why, name))
    for bad_stage, bad_run in tampered:
        shown = "" if bad_run == runs.UNNAMED else " " + bad_run
        words = ["ws", "check", bad_stage] + ([] if bad_run == runs.UNNAMED else [bad_run])
        fix = "record it again with %s (or --fail \"<why>\")" % paths.command(words, "--pass", WORDS)
        return "[stops work] The verdict of %s%s does not match its recorded digest. Fix: %s" % (
            bad_stage, shown, fix)
    return None


def _refuse(what, why, nxt):
    # type: (str, str, str) -> int
    sys.stderr.write(paths.fail(what, why, nxt) + "\n")
    return 2


def _file_error(what, path, error):
    # type: (str, str, OSError) -> int
    """Refuse with the error and an ls of the nearest folder that exists."""
    path = error.filename or path
    near = path
    while not os.path.isdir(near) and os.path.dirname(near) != near:
        near = os.path.dirname(near)
    return _refuse(what, "%s: %s" % (path, error.strerror or error), "ls -la %s" % shlex.quote(near))


def _settle(ws, stage, run, text, reopen, again, mode=None):
    # type: (str, str, str, str, bool, str, object) -> int
    """Under the workspace lock, read the verdict again and write text only when it still may be.
    Returns 0 when written, 2 when refused. Without the lock nothing is written. A written
    verdict rebuilds NOW.md under the same lock."""
    from werk import brief  # brief imports this module
    try:
        with paths.locked(ws, required=True):
            code = _settle_locked(ws, stage, run, text, reopen, mode)
            if code == 0:  # still under the lock, so a later verdict's NOW.md is written last
                brief.refresh_now(ws)
            return code
    except paths.LockError as error:
        return _refuse("Could not lock the workspace", str(error), again)


def _settle_locked(ws, stage, run, text, reopen, mode=None):
    # type: (str, str, str, str, bool, object) -> int
    config = paths.load_config(ws)
    finding = _tamper_finding(ws, config, stage, run, mode)
    if finding is not None:
        sys.stderr.write(finding + "\n")
        return 2
    folder = runs.run_folder(ws, stage, run)
    digests, _ = runs.read_verdicts(ws, run)
    tampered = runs.verdict_tampered(ws, stage, run, digests, config)
    passed = runs.verdict(ws, stage, run) == "pass" and not tampered
    if reopen and not passed:
        return _refuse("Nothing to reopen", "%s has no pass for this run" % stage,
                       _command(stage, run))
    if not reopen and passed:
        return _refuse("This stage has passed", "a passed stage is locked",
                       _command(stage, run, "--reopen", WORDS))
    try:
        digest = _write(folder, text)
        runs.write_verdict_digest(ws, stage, run, digest)
    except OSError as error:
        return _file_error("Could not write the verdict", folder, error)
    return 0


def run(ws, stage_arg, run_arg, mode, words, today):
    # type: (str, str, object, object, object, object) -> int
    """ws check. mode is None, "pass", "fail", "skip" or "reopen"; today is a date. Exit 0, 1 or 2."""
    try:
        stage = runs.find_stage(ws, stage_arg)
        run = runs.resolve_run(ws, run_arg)
    except runs.RunError as error:
        sys.stderr.write("%s\n" % error)
        return 2
    config = paths.load_config(ws)
    finding = _tamper_finding(ws, config, stage, run, mode)
    if finding is not None:
        sys.stderr.write(finding + "\n")
        return 2
    day = today.isoformat()
    again = paths.command(["ws", "check", stage_arg] + ([] if run_arg is None else [run_arg])
                          + ([] if mode is None else ["--" + mode, str(words)]))
    actor = "owner"
    if mode is not None:
        words = " ".join(str(words).split())
        if not words:
            return _refuse("No words given", "--%s needs the owner's words" % mode,
                           _command(stage, run, "--" + mode, WORDS))
    if mode in OWNER_MODES:
        actor, why = _actor(config, stage)
        if actor is None:
            return _refuse("Only the owner may --%s" % mode, why,
                           "the owner runs this in their own terminal: %s" % _command(stage, run, "--" + mode, WORDS))
    if mode == "reopen":
        code = _settle(ws, stage, run, 'fail: reopened\n%s | %s | "%s"\n' % (actor, day, words), True, again, mode)
        if code == 0:
            where = stage if run == runs.UNNAMED else "%s of %s" % (stage, _escaped(run))
            sys.stdout.write(LEARN % where)
        return code
    digests, _ = runs.read_verdicts(ws, run)
    tampered = runs.verdict_tampered(ws, stage, run, digests, config)
    passed = runs.verdict(ws, stage, run) == "pass" and not tampered
    landing = passed and mode is None and (config.get("kit"), stage) == SHIP
    if landing and config.get("merge") != "agent-after-green" and _actor(config, stage)[0] is None:
        return _refuse("Only the owner lands this", '"merge" in _meta/workspace.json is "owner"',
                       "the owner runs this in their own terminal, then lands it: %s" % _command(stage, run))
    if passed and not landing:
        return _refuse("This stage has passed", "a passed stage is locked",
                       _command(stage, run, "--reopen", WORDS))
    folder = runs.run_folder(ws, stage, run)
    # An invalid or tampered verdict is not a pass: the owner's flag may record it again even with
    # no other file. A script check still needs work to check.
    rewrite = mode is not None and (runs.verdict(ws, stage, run) == "bad" or tampered)
    if not rewrite and (not os.path.isdir(folder) or not runs.has_files(ws, stage, run)):
        return _refuse("Nothing to check", "%s holds no work" % os.path.relpath(folder, ws),
                       "put the stage's work in %s" % shlex.quote(os.path.relpath(folder, ws)))
    if mode is None:
        try:
            scripts = scripts_for(ws, stage)
        except OSError as error:
            return _file_error("Could not read the checks", os.path.join(ws, CHECKS, stage), error)
        if not scripts:
            return _refuse("No check script for %s" % stage, "a person decides this stage",
                           _command(stage, run, "--pass", WORDS))
        line1, line2, person = _from_scripts(ws, scripts, folder, day)
        if landing:  # the verdict stays as it is: this only says whether it still holds right now
            if person is None and line1 == "pass":
                return 0
            return _refuse("Nothing may land now", person if line1 == "pass" else line1[len(runs.FAIL_PREFIX):],
                           _command(stage, run, "--reopen", WORDS))
        if person is not None and line1 == "pass":
            return _refuse("%s needs a person" % stage, person, _command(stage, run, "--pass", WORDS))
    else:
        line1 = runs.FAIL_PREFIX + words if mode == "fail" else "pass"
        who = "skipped by %s" % ("the owner" if actor == "owner" else actor) if mode == "skip" else actor
        line2 = '%s | %s | "%s"' % (who, day, words)
    refused = _settle(ws, stage, run, "%s\n%s\n" % (line1, line2), False, again, mode)
    if refused:
        return refused
    return 1 if line1.startswith(runs.FAIL_PREFIX) else 0
