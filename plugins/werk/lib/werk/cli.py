import argparse
import datetime
import json
import os
import sys

from werk import VERSION, paths


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(
            "ws could not read the command. Why: %s. Next: ws help\n" % message
        )
        raise SystemExit(2)


def build_parser():
    parser = _Parser(prog="ws", description="Build and run agent workspaces.")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    sub.add_parser("version", help="print the Werk version")
    sub.add_parser("help", help="show this help")
    sub.add_parser("guard", help="PreToolUse hook: refuse a few kinds of writes")
    journal = sub.add_parser("journal", help="append a line to the journal")
    journal.add_argument("--next", metavar="TEXT", help="note where the next session starts")
    brief = sub.add_parser("brief", help="write NOW.md and print the status")
    brief.add_argument("--hook", action="store_true", help="print SessionStart hook JSON")
    new = sub.add_parser("new", help="build a workspace from a plan file, or adopt one")
    new.add_argument("plan", nargs="?", help="the plan file the new skill wrote")
    new.add_argument("--dir", default=".", metavar="FOLDER", help="where to build (default: here)")
    new.add_argument("--dry-run", action="store_true", help="show what would be written")
    new.add_argument("--adopt", action="store_true", help="adopt an icm-architect workspace")
    make = sub.add_parser("make", help="make a stage, run, check, decision or skill")
    kinds = make.add_subparsers(dest="kind", parser_class=_Parser)
    kinds.required = True
    kinds.add_parser("stage", help="a new last stage").add_argument("name")
    kinds.add_parser("run", help="a run folder in the first stage").add_argument("slug")
    check = kinds.add_parser("check", help="a check script for a stage")
    check.add_argument("stage")
    check.add_argument("name")
    kinds.add_parser("decision", help="a numbered decision record").add_argument("title")
    kinds.add_parser("skill", help="a project skill").add_argument("name")
    sub.add_parser("doctor", help="report what stops or weakens this workspace")
    check = sub.add_parser("check", help="write the verdict of a stage for a run")
    check.add_argument("stage")
    check.add_argument("run", nargs="?")
    flags = check.add_mutually_exclusive_group()
    for flag, text in (("pass", "the owner passes it"), ("fail", "the owner fails it"),
                       ("skip", "the owner skips it"), ("reopen", "the owner reopens a pass")):
        flags.add_argument("--" + flag, metavar="WORDS", help=text)
    return parser


def _workspace_here():
    """The workspace at or above the current folder, or None."""
    return paths.find_workspace(os.getcwd())


def _read_hook_payload(stdin):
    """Read optional JSON hook payload from stdin when it is not a tty; returns a dict or None."""
    try:
        if stdin.isatty():
            return None
        raw = stdin.read()
        if not raw or not raw.strip():
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _is_antigravity_payload(payload):
    if os.environ.get("WERK_HARNESS") == "antigravity":
        return True
    if os.environ.get("PLUGIN_ROOT") and not os.environ.get("CLAUDE_PLUGIN_ROOT"):
        return True
    return isinstance(payload, dict) and ("hookEventName" in payload or "workspacePaths" in payload)


def _workspace_from_payload(payload):
    if isinstance(payload, dict):
        cwd = payload.get("cwd")
        if isinstance(cwd, str) and cwd:
            ws = paths.find_workspace(cwd)
            if ws is not None:
                return ws
        workspaces = payload.get("workspacePaths")
        if isinstance(workspaces, list):
            for entry in workspaces:
                if isinstance(entry, str) and entry:
                    ws = paths.find_workspace(entry)
                    if ws is not None:
                        return ws
    return _workspace_here()


def _no_workspace():
    sys.stderr.write(paths.fail("No workspace here",
                                "no _meta/workspace.json at or above %s" % os.getcwd(),
                                "/werk:new") + "\n")
    return 2


def _is_hook(args):
    """The hook paths: the guard, the journal entry and brief --hook."""
    return (args.command == "guard" or (args.command == "journal" and args.next is None)
            or (args.command == "brief" and args.hook))


def _unusable_config(ws):
    """(the validated config, None), or (None, the exit code) after refusing a workspace whose
    layout cannot be known."""
    config, problem = paths.read_config(ws)
    if problem is None:
        return config, None
    sys.stderr.write(paths.fail("workspace.json is not usable", problem, "ws doctor") + "\n")
    return None, 2


def main(argv):
    """Run ws. argv is the full argument list, program name first. Returns an int."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv[1:])
    except SystemExit as exit_:
        return exit_.code if isinstance(exit_.code, int) else 0
    # The one error boundary: a hook never fails, a person's command fails in the failure shape.
    try:
        return _dispatch(parser, args)
    except Exception as error:
        if _is_hook(args):
            return 0
        if not isinstance(error, (OSError, UnicodeError, RecursionError, ValueError)):
            raise
        sys.stderr.write(paths.fail("ws %s could not finish" % args.command,
                                    "%s: %s" % (type(error).__name__, error), "ws doctor") + "\n")
        return 1


def _dispatch(parser, args):
    if args.command == "version":
        print(VERSION)
        return 0
    if args.command == "guard":
        from werk import guard

        return guard.run(sys.stdin)
    if args.command == "journal":
        from werk import journal

        if args.next is not None:
            ws = _workspace_here()
            if ws is None:
                return _no_workspace()
            return journal.run(ws, sys.stdin, args.next, datetime.datetime.now())
        payload = _read_hook_payload(sys.stdin)
        antigravity = _is_antigravity_payload(payload)
        ws = _workspace_from_payload(payload)
        if ws is None:
            if antigravity:
                sys.stdout.write("{}\n")
            return 0
        return journal.run(ws, sys.stdin, None, datetime.datetime.now(), payload=payload, antigravity=antigravity)
    if args.command == "brief":
        from werk import brief

        if args.hook:
            payload = _read_hook_payload(sys.stdin)
            antigravity = _is_antigravity_payload(payload)
            ws = _workspace_from_payload(payload)
            return brief.run(ws, True, antigravity=antigravity)
        ws = _workspace_here()
        if ws is None:
            return _no_workspace()
        return brief.run(ws, False)
    if args.command == "new":
        from werk import scaffold

        return scaffold.run(args.plan, args.dir, args.dry_run, args.adopt)
    if args.command == "make":
        from werk import make

        ws = _workspace_here()
        if ws is None:
            return _no_workspace()
        config, refused = _unusable_config(ws)
        if refused:
            return refused
        values = [args.stage, args.name] if args.kind == "check" else [
            args.slug if args.kind == "run" else args.title if args.kind == "decision" else args.name]
        with paths.pinned(ws, config):  # one read of workspace.json for the whole command
            return make.run(ws, args.kind, values)
    if args.command == "check":
        from werk import check

        ws = _workspace_here()
        if ws is None:
            return _no_workspace()
        config, refused = _unusable_config(ws)
        if refused:
            return refused
        mode = next((flag for flag in ("pass", "fail", "skip", "reopen")
                     if getattr(args, flag) is not None), None)
        with paths.pinned(ws, config):  # one read of workspace.json for the whole command
            return check.run(ws, args.stage, args.run, mode, getattr(args, mode) if mode else None,
                             datetime.date.today())
    if args.command == "doctor":
        from werk import doctor

        ws = _workspace_here()
        if ws is None:
            return _no_workspace()
        return doctor.run(ws)
    parser.print_help()
    return 0
