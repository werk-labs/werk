"""ws check: the only writer of a verdict file (check.md), from check scripts or the owner's words."""
import os
import re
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
AGENT_ENV_VARS = (
    ("CLAUDECODE", "claude-code"),
    ("CLAUDE_CODE_ENTRYPOINT", "claude-code"),
    ("CODEX_SANDBOX", "codex"),
    ("CODEX_THREAD_ID", "codex"),
    ("CODEX_CI", "codex"),
    ("ANTIGRAVITY_AGENT", "antigravity"),
    ("GROK_BUILD", "grok-build"),
    ("CURSOR_AGENT", "cursor"),
    ("AI_AGENT", "agent"),
)
LEARN = ("Reopened %s. Next: make the correction and pass the check again; "
         "then offer /werk:learn in one line so the lesson is kept.\n")


_FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SHIP_COMMIT_LINE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?commit:[ \t]*`?([0-9a-fA-F]{7,40})`?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _detect_agent():
    # type: () -> tuple
    """(env_var, agent_name) if inside an agent shell, else (None, None)."""
    for var, default_name in AGENT_ENV_VARS:
        value = os.environ.get(var, "").strip()
        if value and value.lower() not in ("0", "false"):
            if var == "AI_AGENT" and paths.is_valid_proxy_name(value):
                return var, value
            return var, default_name
    return None, None


def _actor_for_mode(config, mode):
    # type: (dict, str) -> tuple
    """(actor_name or None, refusal_message or None) for --pass/--fail/--skip/--reopen."""
    if mode not in OWNER_MODES:
        return "owner", None
    agent_var, agent_name = _detect_agent()
    if sys.stdin.isatty() and agent_var is None:
        return "owner", None
    proxy = config.get("owner_proxy", False)
    if proxy is False or proxy is None:
        why = ("running inside an agent shell (%s)" % agent_var
               if agent_var is not None else "stdin is not a terminal")
        nxt = ('ask the owner to run it in their terminal, '
               'or set "owner_proxy" in _meta/workspace.json')
        return None, paths.fail("Refused to act as owner", why, nxt)
    if isinstance(proxy, str):
        if not paths.is_valid_proxy_name(proxy):
            return None, paths.fail(
                "Refused to act as owner",
                '"owner_proxy" in _meta/workspace.json is not a valid agent name',
                'set "owner_proxy" in _meta/workspace.json to false, true, or a valid agent name (not "owner")',
            )
        return proxy, None
    return agent_name or "agent", None


def _is_software_review_stage(config, stage):
    # type: (dict, str) -> bool
    if config.get("kit") != "software":
        return False
    try:
        review_stage = kitfile.load("software").get("review_stage", "05_ship")
    except (paths.KitError, OSError):
        review_stage = "05_ship"
    return stage == review_stage


def _git_rev_parse(folder, rev):
    # type: (str, str) -> object
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", rev],
            cwd=folder, capture_output=True, text=True, errors="replace", timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    sha = result.stdout.strip().lower()
    return sha if _FULL_SHA_RE.match(sha) else None


def _check_shipping_commit_binding(ws, folder, stage, run, words):
    # type: (str, str, str, str, str) -> object
    """Return a refusal message when words do not bind to the full shipping SHA, else None."""
    root = paths.session_root(ws)
    head_sha = _git_rev_parse(root, "HEAD")
    ship_sha = None
    ship_path = os.path.join(folder, "ship.md")
    if os.path.isfile(ship_path):
        try:
            with open(ship_path, encoding="utf-8", errors="replace") as handle:
                content = handle.read()
        except OSError:
            content = ""
        found = [m.group(1).lower() for m in _SHIP_COMMIT_LINE.finditer(content)]
        if len(set(found)) > 1:
            return paths.fail(
                "Refused to pass %s" % stage,
                "ship.md names conflicting commits",
                "keep one Commit line in ship.md, then approve its full SHA",
            )
        if found:
            ship_sha = _git_rev_parse(root, found[0] + "^{commit}")
            if ship_sha is None:
                return paths.fail(
                    "Refused to pass %s" % stage,
                    "ship.md commit %s was not found in git" % found[0],
                    "update ship.md to the shipping commit SHA",
                )
    if head_sha is not None and ship_sha is not None and head_sha != ship_sha:
        return paths.fail(
            "Refused to pass %s" % stage,
            "ship.md commit %s does not match HEAD %s" % (ship_sha[:7], head_sha[:7]),
            "update ship.md or check out the shipping commit before approving",
        )
    shipping_sha = head_sha or ship_sha
    if shipping_sha is None:
        return paths.fail(
            "Refused to pass %s" % stage,
            "cannot determine the shipping commit SHA",
            "run inside the git repository with a commit before passing %s" % stage,
        )
    token_re = re.compile(r"(?<![0-9a-fA-F])" + re.escape(shipping_sha) + r"(?![0-9a-fA-F])", re.IGNORECASE)
    if not token_re.search(words):
        return paths.fail(
            "Refused to pass %s" % stage,
            "approval words must include the full 40-character shipping SHA (%s)" % shipping_sha[:7],
            _command(stage, run, "--pass", '"<reason> %s"' % shipping_sha),
        )
    return None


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
    """A [stops work] message when a digest file is unusable or a verdict fails digest
    verification, or None. Owner --pass/--fail/--skip may repair the targeted stage and run."""
    tampered, problem, bad_path = runs.tampered_verdicts_detail(ws, config)
    if problem is not None:
        shown = paths.one_line(bad_path)
        return ("[stops work] %s is not usable (%s). "
                "Fix: remove %s and record each verdict again with ws check"
                % (shown, problem, shlex.quote(bad_path)))
    for bad_stage, bad_run in tampered:
        if mode in ("pass", "fail", "skip") and bad_stage == stage and bad_run == run:
            continue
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
    digests, _ = runs.read_verdicts(ws)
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
        actor, refusal = _actor_for_mode(config, mode)
        if refusal is not None:
            sys.stderr.write(refusal + "\n")
            return 2
    if mode == "reopen":
        code = _settle(ws, stage, run, 'fail: reopened\n%s | %s | "%s"\n' % (actor, day, words), True, again, mode)
        if code == 0:
            where = stage if run == runs.UNNAMED else "%s of %s" % (stage, _escaped(run))
            sys.stdout.write(LEARN % where)
        return code
    digests, _ = runs.read_verdicts(ws)
    tampered = runs.verdict_tampered(ws, stage, run, digests, config)
    if runs.verdict(ws, stage, run) == "pass" and not tampered:
        return _refuse("This stage has passed", "a passed stage is locked",
                       _command(stage, run, "--reopen", WORDS))
    folder = runs.run_folder(ws, stage, run)
    if mode in ("pass", "skip") and _is_software_review_stage(config, stage):
        if actor != "owner":
            sys.stderr.write(paths.fail(
                "Refused to %s %s" % (mode, stage),
                "an owner proxy cannot bypass %s; the owner must approve in their own terminal" % stage,
                "ask the owner to run %s in their terminal" % _command(stage, run, "--" + mode, WORDS),
            ) + "\n")
            return 2
        if mode == "pass":
            binding_refusal = _check_shipping_commit_binding(ws, folder, stage, run, words)
            if binding_refusal is not None:
                sys.stderr.write(binding_refusal + "\n")
                return 2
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
        if person is not None and line1 == "pass":
            return _refuse("%s needs a person" % stage, person, _command(stage, run, "--pass", WORDS))
    else:
        line1 = runs.FAIL_PREFIX + words if mode == "fail" else "pass"
        if mode == "skip":
            who = "skipped by the owner" if actor == "owner" else "skipped by " + actor
        else:
            who = actor
        line2 = '%s | %s | "%s"' % (who, day, words)
    refused = _settle(ws, stage, run, "%s\n%s\n" % (line1, line2), False, again, mode)
    if refused:
        return refused
    return 1 if line1.startswith(runs.FAIL_PREFIX) else 0
