import contextlib
import io
import json
import os
import unittest
from unittest import mock

from helpers import PLUGIN, ROOT, TmpCase, make_tmp, run_ws, run_ws_as_owner


class CliTest(TmpCase):
    def test_version_prints_0_5_0(self):
        tmp = make_tmp()
        result = run_ws(["version"], cwd=tmp)
        self.assertEqual(result.stdout, "1.1.0\n")
        self.assertEqual(result.returncode, 0)

    def test_unknown_command_exits_2(self):
        tmp = make_tmp()
        result = run_ws(["nope"], cwd=tmp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Next: ws help", result.stderr)

    def test_help_lists_commands(self):
        tmp = make_tmp()
        result = run_ws(["help"], cwd=tmp)
        self.assertEqual(result.returncode, 0)
        self.assertIn("version", result.stdout)

    def test_main_returns_int_without_exiting(self):
        from werk.cli import main

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(["ws", "version"]), 0)
            self.assertEqual(main(["ws", "nope"]), 2)
            self.assertEqual(main(["ws", "help"]), 0)
        self.assertIn("1.1.0", out.getvalue())
        self.assertIn("Next: ws help", err.getvalue())

    def test_plan_nested_deep_is_a_message(self):
        base = make_tmp()
        plan = os.path.join(base, "plan one.json")
        with open(plan, "w") as handle:
            handle.write("[" * 100000)
        os.makedirs(os.path.join(base, "ws one"))
        result = run_ws(["new", plan, "--dir", os.path.join(base, "ws one")], cwd=base)
        # Python 3.9 raises RecursionError; newer versions read the depth and find the JSON cut short.
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)
        if result.returncode == 1:
            self.assertRegex(result.stderr,
                             r"^ws new could not finish\. Why: RecursionError: .+\. Next: ws doctor\n$")
        else:
            self.assertEqual(result.returncode, 2)
            self.assertTrue(result.stderr.startswith("The plan file was not read. Why: "), result.stderr)

    def test_person_command_errors_have_the_failure_shape(self):
        from werk import cli

        err = io.StringIO()
        with mock.patch.object(cli, "_dispatch", side_effect=UnicodeEncodeError("ascii", "é", 0, 1, "no")), \
                contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["ws", "doctor"]), 1)
        self.assertTrue(err.getvalue().startswith("ws doctor could not finish. Why: UnicodeEncodeError: "))
        self.assertTrue(err.getvalue().endswith(". Next: ws doctor\n"))

    def test_hook_paths_never_fail(self):
        from werk import cli

        for argv in (["ws", "guard"], ["ws", "journal"], ["ws", "brief", "--hook"]):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(cli, "_dispatch", side_effect=RuntimeError("boom")), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(argv), 0, argv)
            self.assertEqual((out.getvalue(), err.getvalue()), ("", ""), argv)

    def test_bare_ws_starts_again_isolated(self):
        import subprocess
        import sys

        base = os.path.realpath(make_tmp())
        shadow = os.path.join(base, "shadow")
        os.makedirs(shadow)
        marker = os.path.join(base, "shadowed")
        with open(os.path.join(shadow, "json.py"), "w") as handle:
            handle.write("open(%r, 'w').close()\nfrom json import *\n" % marker)
        env = dict(os.environ, PYTHONPATH=shadow,
                   PATH=os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
        launcher = os.path.join(PLUGIN, "bin", "ws.cmd" if os.name == "nt" else "ws")
        result = subprocess.run([launcher, "version"], cwd=shadow, env=env,
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "1.1.0\n", ""))
        self.assertFalse(os.path.exists(marker))
        if os.name == "nt":
            direct = subprocess.run([sys.executable, os.path.join(PLUGIN, "bin", "ws"), "version"],
                                    cwd=shadow, env=env, capture_output=True, text=True)
            self.assertEqual((direct.returncode, direct.stdout, direct.stderr), (0, "1.1.0\n", ""))
            self.assertFalse(os.path.exists(marker))

    def test_end_to_end_under_an_accent_and_a_space(self):
        import subprocess

        base = os.path.realpath(make_tmp())
        repo = os.path.join(base, "proyecto café")
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        plan = os.path.join(base, "plan one.json")
        with open(plan, "w", encoding="utf-8") as handle:
            json.dump({"kit": "blank", "name": "Café", "purpose": "Try every step.",
                       "stages": [{"title": "Spec"}, {"title": "Plan"}], "protected": ["material bruto/"],
                       "answers": [], "existing_docs": []}, handle)
        result = run_ws(["new", plan, "--dir", repo], cwd=base)
        self.assertEqual(result.returncode, 0, result.stderr)
        ws = os.path.join(repo, "werk")
        self.assertTrue(os.path.isfile(os.path.join(ws, "_meta", "workspace.json")))
        sub = os.path.join(repo, "src", "módulo uno")
        os.makedirs(sub)
        result = run_ws(["make", "run", "primera"], cwd=sub)
        self.assertEqual((result.returncode, result.stdout), (0, "werk/stages/01_spec/output/primera\n"),
                         result.stderr)
        run_dir = os.path.join(ws, "stages", "01_spec", "output", "primera")
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": sub,
                   "tool_input": {"file_path": os.path.join(run_dir, "notas.md"), "content": "x"}}
        result = run_ws(["guard"], cwd=sub, stdin=json.dumps(payload))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        with open(os.path.join(run_dir, "notas.md"), "w", encoding="utf-8") as handle:
            handle.write("Las notas.\n")
        result = run_ws_as_owner(["check", "01", "primera", "--pass", "está bien"], cwd=sub)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload["tool_input"]["file_path"] = os.path.join(run_dir, "otra.md")
        result = run_ws(["guard"], cwd=sub, stdin=json.dumps(payload))
        reason = json.loads(result.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("Next: ws check 01_spec primera --reopen", reason)
        payload["tool_input"]["file_path"] = os.path.join(ws, "material bruto", "a.mov")
        result = run_ws(["guard"], cwd=sub, stdin=json.dumps(payload))
        self.assertIn("material bruto/ is protected", result.stdout)
        result = run_ws(["doctor"], cwd=sub)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        self.assertEqual(result.stdout.splitlines()[0], "Healthy.")
        result = run_ws(["brief"], cwd=sub)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("primera: 02_plan | passed 1 of 2", result.stdout)

    def one_read(self, argv, setup):
        """Run argv in-process inside a fresh workspace; the reader gives run folders on the first
        read and none after. Returns (exit code, reads, the workspace)."""
        import sys

        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        from helpers import make_workspace
        from werk import cli, paths

        ws, _, _ = make_workspace("root")
        setup(ws)
        real, reads = paths._read_config, []

        def reader(folder):
            data, problem = real(folder)
            reads.append(folder)
            if len(reads) > 1 and data is not None:
                data = dict(data, run_folders=False)
            return data, problem

        here = os.getcwd()
        os.chdir(ws)
        fake_stdin = mock.Mock()
        fake_stdin.isatty.return_value = True
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX",
                              "CODEX_THREAD_ID", "CODEX_CI", "ANTIGRAVITY_AGENT",
                              "GROK_BUILD", "CURSOR_AGENT", "AI_AGENT")}
        try:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch.object(sys, "stdin", fake_stdin), \
                    mock.patch.object(paths, "_read_config", reader), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(argv)
        finally:
            os.chdir(here)
        return code, reads, ws, err.getvalue()

    def test_check_reads_the_config_once(self):
        def setup(ws):
            folder = os.path.join(ws, "stages", "01_spec", "output", "alpha")
            os.makedirs(folder)
            with open(os.path.join(folder, "a.md"), "w") as handle:
                handle.write("x\n")

        code, reads, ws, err = self.one_read(["ws", "check", "01", "alpha", "--pass", "ok"], setup)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(reads), 1)
        self.assertTrue(os.path.isfile(os.path.join(ws, "stages", "01_spec", "output", "alpha", "check.md")))

    def test_make_reads_the_config_once(self):
        code, reads, ws, err = self.one_read(["ws", "make", "run", "teaser"], lambda ws: None)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(reads), 1)
        self.assertTrue(os.path.isdir(os.path.join(ws, "stages", "01_spec", "output", "teaser")))
        code, reads, ws, err = self.one_read(["ws", "make", "stage", "Ship"], lambda ws: None)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(reads), 1)
        with open(os.path.join(ws, "stages", "03_ship", "CONTEXT.md"), encoding="utf-8") as handle:
            self.assertIn("output/<run>/", handle.read())

    def test_credits_names_vendored_commit(self):
        with open(os.path.join(PLUGIN, "vendor", "icm-architect", "COMMIT")) as f:
            commit = f.read().strip()
        self.assertEqual(len(commit), 40)
        with open(os.path.join(ROOT, "CREDITS.md")) as f:
            self.assertIn(commit, f.read())

    def test_marketplace_names_plugin_source(self):
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json")) as f:
            data = json.load(f)
        self.assertEqual(data["plugins"][0]["source"], "./plugins/werk")
        self.assertTrue(data["description"])

    def test_icon_is_a_square_png(self):
        import struct

        folder = os.path.join(PLUGIN, ".claude-plugin")
        path = os.path.join(folder, "icon.png")
        self.assertLess(os.path.getsize(path), 2 * 1024 * 1024)
        with open(path, "rb") as f:
            head = f.read(24)
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(head[12:16], b"IHDR")
        width, height = struct.unpack(">II", head[16:24])
        self.assertEqual(width, height)
        self.assertGreaterEqual(width, 512)
        self.assertLessEqual(width, 2048)
        with open(os.path.join(folder, "icon.svg"), "rb") as f:
            icon = f.read()
        with open(os.path.join(ROOT, "site", "public", "favicon.svg"), "rb") as f:
            self.assertEqual(icon, f.read())

    def test_upgrade_names_this_version(self):
        from werk import VERSION

        with open(os.path.join(ROOT, "UPGRADE.md")) as f:
            first = next(line for line in f if line.startswith("## "))
        major, minor = VERSION.split(".")[:2]
        self.assertTrue(first.strip().endswith(" to %s.%s" % (major, minor)), first)


if __name__ == "__main__":
    unittest.main()
