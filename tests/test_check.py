import contextlib
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import unittest
from unittest import mock

from helpers import LAYOUTS, TmpCase, make_tmp, make_workspace, run_ws, run_ws_as_owner

from werk import brief, check, paths, runs

DAY = datetime.date(2026, 12, 13)
DATE = r"\d{4}-\d{2}-\d{2}"
LEARN = ("Reopened %s. Next: make the correction and pass the check again; "
         "then offer /werk:learn in one line so the lesson is kept.\n")


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def script(body, code=0):
    return "import sys\n%s\nsys.exit(%d)\n" % (body, code)


class CheckTest(TmpCase):
    def setUp(self):
        self.ws, self.root, self.sub = make_workspace("root")
        self.run_dir = os.path.join(self.ws, "stages", "01_spec", "output", "alpha")
        put(os.path.join(self.run_dir, "spec.md"), "the spec\n")

    def add_script(self, name, body, code=0, stage="01_spec"):
        put(os.path.join(self.ws, "_tools", "checks", stage, name + ".py"), script(body, code))

    def check(self, *args, **kwargs):
        """check.run in this process as the owner (tty, no agent env). Returns (exit code, stdout, stderr)."""
        fake_stdin = mock.Mock()
        fake_stdin.isatty.return_value = True
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX",
                              "CODEX_THREAD_ID", "CODEX_CI", "ANTIGRAVITY_AGENT",
                              "GROK_BUILD", "CURSOR_AGENT", "AI_AGENT")}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(check.sys, "stdin", fake_stdin), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check.run(self.ws, kwargs.get("stage", "01_spec"), kwargs.get("run", "alpha"),
                             kwargs.get("mode"), kwargs.get("words"), DAY)
        return code, out.getvalue(), err.getvalue()

    def verdict_file(self, folder=None):
        return read(os.path.join(folder or self.run_dir, "check.md"))

    def test_pass_writes_exact_two_lines(self):
        self.add_script("size", 'print("spec has 1 line")')
        code, out, _ = self.check()
        self.assertEqual(code, 0)
        self.assertEqual(out, "spec has 1 line\n")
        self.assertEqual(self.verdict_file(), "pass\nscript: size | 2026-12-13\n")

    def test_exit_4_writes_no_verdict_and_names_next(self):
        self.add_script("gh", 'print("looking")\nprint("gh is missing")', 4)
        code, _, err = self.check()
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))
        self.assertEqual(err, "01_spec needs a person. Why: gh is missing. "
                              "Next: ws check 01_spec alpha --pass \"<the owner's words>\"\n")
        for layout in LAYOUTS:
            ws, root, sub = make_workspace(layout)
            run_dir = os.path.join(ws, "stages", "01_spec", "output", "alpha")
            put(os.path.join(run_dir, "spec.md"), "the spec\n")
            put(os.path.join(ws, "_tools", "checks", "01_spec", "gh.py"), script('print("gh is missing")', 4))
            for where in (root, sub) if layout == "nested" else (root,):
                with self.subTest(layout=layout, where=where):
                    result = run_ws(["check", "01_spec", "alpha"], where)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("needs a person. Why: gh is missing", result.stderr)
                    self.assertFalse(os.path.exists(os.path.join(run_dir, "check.md")))

    def test_exit_4_then_fail_gives_fail(self):
        self.add_script("a_person", 'print("gh is missing")', 4)
        self.add_script("b_size", 'print("spec is empty")', 1)
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertNotIn("needs a person", err)
        self.assertEqual(self.verdict_file(), "fail: spec is empty\nscript: a_person, b_size | 2026-12-13\n")

    def test_exit_4_without_output(self):
        self.add_script("quiet", "", 4)
        code, _, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("01_spec needs a person. Why: quiet printed no reason. Next: ", err)

    def test_owner_pass_after_exit_4(self):
        self.add_script("gh", 'print("gh is missing")', 4)
        self.assertEqual(self.check()[0], 2)
        code, _, _ = self.check(mode="pass", words="the pull request is merged")
        self.assertEqual(code, 0)
        self.assertEqual(self.verdict_file(),
                         'pass\nowner | 2026-12-13 | "the pull request is merged"\n')

    def test_invalid_verdict_in_empty_folder_flag_writes_plain_refuses(self):
        folder = os.path.join(self.ws, "stages", "01_spec", "output", "alpha")
        os.remove(os.path.join(folder, "spec.md"))
        put(os.path.join(folder, "check.md"), "maybe\n")
        self.add_script("ok", 'print("fine")')
        code, _, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("Nothing to check", err)
        self.assertEqual(self.verdict_file(), "maybe\n")
        code, _, _ = self.check(mode="pass", words="looks right")
        self.assertEqual(code, 0)
        self.assertTrue(self.verdict_file().startswith("pass\n"))

    def test_fail_uses_last_line_of_first_failing_script(self):
        self.add_script("a_ok", 'print("fine")')
        self.add_script("b_bad", 'print("looked at it")\nprint("no scope section")', 1)
        self.add_script("c_bad", 'print("other reason")', 1)
        code, out, _ = self.check()
        self.assertEqual(code, 1)
        self.assertIn("other reason", out)  # every script runs, even after a fail
        self.assertEqual(self.verdict_file(), "fail: no scope section\nscript: a_ok, b_bad, c_bad | 2026-12-13\n")

    def test_partial_exit_3(self):
        self.add_script("a_part", 'print("only 2 of 3 scenes")', 3)
        self.add_script("b_part", 'print("second reason")', 3)
        self.add_script("c_ok", 'print("ok")')
        code, _, _ = self.check()
        self.assertEqual(code, 0)
        self.assertEqual(self.verdict_file(),
                         "pass\nscript: a_part, b_part, c_ok | 2026-12-13 | partial: only 2 of 3 scenes\n")

    def test_fail_keeps_partial_reason(self):
        self.add_script("a_part", 'print("only 2 of 3 scenes")', 3)
        self.add_script("b_bad", 'print("no scope")', 1)
        self.assertEqual(self.check()[0], 1)
        self.assertEqual(self.verdict_file(),
                         "fail: no scope\nscript: a_part, b_bad | 2026-12-13 | partial: only 2 of 3 scenes\n")

    def lock_checks(self):
        folder = os.path.join(self.ws, "_tools", "checks", "01_spec")
        self.add_script("ok", 'print("ok")')
        os.chmod(folder, 0)
        return folder

    @unittest.skipIf(os.name == "nt", "POSIX directory chmod permissions")
    def test_unreadable_checks_folder_in_brief_counts_as_no_script(self):
        from werk import brief

        folder = self.lock_checks()
        try:
            self.assertFalse(check.has_script_check(self.ws, "01_spec"))
            self.assertIn("review 01_spec/alpha", brief.needs_you(self.ws))
        finally:
            os.chmod(folder, 0o755)

    @unittest.skipIf(os.name == "nt", "POSIX directory chmod permissions")
    def test_unreadable_checks_folder_refused_at_command_line(self):
        folder = self.lock_checks()
        try:
            code, out, err = self.check()
        finally:
            os.chmod(folder, 0o755)
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("Could not read the checks. Why: %s: " % folder), err)
        self.assertTrue(err.endswith("Next: ls -la '%s'\n" % folder), err)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))

    def test_failed_write_refused(self):
        error = PermissionError(13, "Permission denied", self.run_dir)
        with mock.patch.object(check.tempfile, "mkstemp", side_effect=error):
            code, _, err = self.check(mode="pass", words="good")
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("Could not write the verdict. Why: %s: " % self.run_dir), err)
        self.assertTrue(err.endswith("Next: ls -la '%s'\n" % self.run_dir), err)

    def test_pass_recorded_while_scripts_run_is_kept(self):
        self.add_script("slow", 'print("x")')

        def owner_passes_meanwhile(ws, path, folder):
            put(os.path.join(folder, "check.md"), 'pass\nowner | 2026-12-13 | "good"\n')
            return 1, "too short"

        with mock.patch.object(check, "_run_script", side_effect=owner_passes_meanwhile):
            code, _, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("--reopen", err)
        self.assertEqual(self.verdict_file(), 'pass\nowner | 2026-12-13 | "good"\n')

    def test_crash_is_fail(self):
        self.add_script("boom", 'print("starting")\nsys.stderr.write("broke\\n")', 5)
        code, out, err = self.check()
        self.assertEqual(code, 1)
        self.assertEqual((out, err), ("starting\n", "broke\n"))
        self.assertEqual(self.verdict_file(), "fail: check script crashed\nscript: boom | 2026-12-13\n")

    def fake_kit(self, stage="01_spec"):
        plugin = os.path.realpath(make_tmp())
        put(os.path.join(plugin, "kits", "blank", "checks", stage + ".py"), script('print("kit says ok")'))
        return mock.patch.object(paths, "KITS_DIR", os.path.join(plugin, "kits")), plugin

    def test_scripts_run_in_name_order_after_kit(self):
        self.add_script("b_second", 'print("b")')
        self.add_script("a_first", 'print("a")')
        patch, plugin = self.fake_kit()
        with patch:
            found = check.scripts_for(self.ws, "01_spec")
            code, out, _ = self.check()
        tools = os.path.join(self.ws, "_tools", "checks", "01_spec")
        self.assertEqual(found, [os.path.join(plugin, "kits", "blank", "checks", "01_spec.py"),
                                 os.path.join(tools, "a_first.py"), os.path.join(tools, "b_second.py")])
        self.assertEqual(code, 0)
        self.assertEqual(out, "kit says ok\na\nb\n")
        self.assertEqual(self.verdict_file(), "pass\nscript: 01_spec, a_first, b_second | 2026-12-13\n")
        self.assertTrue(check.has_script_check(self.ws, "01_spec"))
        self.assertFalse(check.has_script_check(self.ws, "02_plan"))

    def test_workspace_kit_py_replaces_kit_script(self):
        self.add_script("kit", 'print("workspace kit")')
        self.add_script("z_more", 'print("more")')
        patch, _ = self.fake_kit()
        with patch:
            code, out, _ = self.check()
        tools = os.path.join(self.ws, "_tools", "checks", "01_spec")
        with patch:
            self.assertEqual(check.scripts_for(self.ws, "01_spec"),
                             [os.path.join(tools, "kit.py"), os.path.join(tools, "z_more.py")])
        self.assertEqual(out, "workspace kit\nmore\n")
        self.assertEqual(self.verdict_file(), "pass\nscript: kit, z_more | 2026-12-13\n")

    def test_script_gets_two_arguments(self):
        self.add_script("args", 'import os\nprint(sys.argv[1:])\nprint(os.getcwd())')
        _, out, _ = self.check()
        self.assertEqual(out, "%r\n%s\n" % ([self.ws, self.run_dir], self.ws))

    def test_person_pass_fail_skip(self):
        for mode, words, line1, line2 in (
                ("pass", "looks right\nto me", "pass", 'owner | 2026-12-13 | "looks right to me"'),
                ("fail", "no scope", "fail: no scope", 'owner | 2026-12-13 | "no scope"'),
                ("skip", "not needed", "pass", 'skipped by the owner | 2026-12-13 | "not needed"')):
            check_file = os.path.join(self.run_dir, "check.md")
            if os.path.exists(check_file):
                os.chmod(check_file, 0o644)
                os.remove(check_file)
            code, _, _ = self.check(mode=mode, words=words)
            self.assertEqual(code, 1 if mode == "fail" else 0)
            self.assertEqual(self.verdict_file(), "%s\n%s\n" % (line1, line2))

    def test_fail_flag_writes_fail_line(self):
        self.add_script("ok", 'print("ok")')
        code, out, _ = self.check(mode="fail", words="the owner disagrees")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")  # a flag runs no script
        self.assertEqual(self.verdict_file(), 'fail: the owner disagrees\nowner | 2026-12-13 | "the owner disagrees"\n')

    def test_reopen_turns_pass_into_fail_and_guard_allows_writes_again(self):
        self.check(mode="pass", words="good")
        target = os.path.join(self.run_dir, "spec.md")
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "session_id": "t",
                   "tool_input": {"file_path": target, "content": "x"}, "cwd": self.ws}
        before = run_ws(["guard"], cwd=self.ws, stdin=json.dumps(payload)).stdout
        self.assertIn("this run has passed", before)
        code, _, _ = self.check(mode="reopen", words="one more scene")
        self.assertEqual(code, 0)
        self.assertEqual(self.verdict_file(), 'fail: reopened\nowner | 2026-12-13 | "one more scene"\n')
        self.assertEqual(run_ws(["guard"], cwd=self.ws, stdin=json.dumps(payload)).stdout, "")

    def test_reopen_prints_the_learn_line(self):
        for layout in LAYOUTS:
            ws, root, sub = make_workspace(layout)
            run_dir = os.path.join(ws, "stages", "01_spec", "output", "alpha")
            put(os.path.join(run_dir, "spec.md"), "the spec\n")
            for where in (root, sub):
                with self.subTest(layout=layout, where=where):
                    self.assertEqual(run_ws_as_owner(["check", "01_spec", "alpha", "--pass", "good"], where).returncode, 0)
                    r = run_ws_as_owner(["check", "01_spec", "alpha", "--reopen", "one more scene"], where)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout, LEARN % "01_spec of alpha")
                    self.assertEqual(r.stderr, "")
                    self.assertTrue(read(os.path.join(run_dir, "check.md")).startswith("fail: reopened\n"))

    @unittest.skipIf(os.name == "nt", "NTFS forbids newline characters in folder names")
    def test_reopen_line_escapes_a_line_break_in_the_run_name(self):
        name = "two\nlines"
        folder = os.path.join(self.ws, "stages", "01_spec", "output", name)
        put(os.path.join(folder, "spec.md"), "x\n")
        r = run_ws_as_owner(["check", "01_spec", name, "--pass", "good"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_ws_as_owner(["check", "01_spec", name, "--reopen", "again"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, LEARN % "01_spec of two\\nlines")
        self.assertEqual(r.stdout.count("\n"), 1)
        self.assertTrue(read(os.path.join(folder, "check.md")).startswith("fail: reopened\n"))

    def test_refused_reopen_prints_no_learn_line(self):
        for layout in LAYOUTS:
            ws, root, _ = make_workspace(layout)
            put(os.path.join(ws, "stages", "01_spec", "output", "alpha", "spec.md"), "the spec\n")
            with self.subTest(layout=layout):
                r = run_ws_as_owner(["check", "01_spec", "alpha", "--reopen", "again"], root)
                self.assertEqual(r.returncode, 2)
                self.assertNotIn("/werk:learn", r.stdout + r.stderr)
                self.assertNotIn("Reopened", r.stdout + r.stderr)

    def test_reopen_without_pass_refused(self):
        code, _, err = self.check(mode="reopen", words="again")
        self.assertEqual(code, 2)
        self.assertIn(". Why: ", err)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))
        self.check(mode="fail", words="no")
        self.assertEqual(self.check(mode="reopen", words="again")[0], 2)
        self.assertTrue(self.verdict_file().startswith("fail: no\n"))

    def test_empty_words_refused(self):
        for words in ("", "  \n "):
            code, _, err = self.check(mode="pass", words=words)
            self.assertEqual(code, 2)
            self.assertIn("Next: ", err)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))

    def test_nothing_to_check_exit_2(self):
        os.remove(os.path.join(self.run_dir, "spec.md"))
        put(os.path.join(self.run_dir, ".gitkeep"), "")
        self.add_script("ok", 'print("ok")')
        code, out, err = self.check()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("Nothing to check. Why: "), err)
        self.assertEqual(self.check(stage="02_plan")[0], 2)  # no run folder in this stage
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))

    def test_no_script_no_flag_exit_2_names_next_command(self):
        code, _, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn('Next: ws check 01_spec alpha --pass "<the owner\'s words>"', err)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))

    def test_recheck_of_passed_stage_refused(self):
        self.add_script("ok", 'print("ok")')
        self.assertEqual(self.check()[0], 0)
        for mode in (None, "pass", "fail", "skip"):
            code, out, err = self.check(mode=mode, words="again")
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn('Next: ws check 01_spec alpha --reopen "<the owner\'s words>"', err)
        self.assertTrue(self.verdict_file().startswith("pass\nscript: ok | "))

    def test_runs_off_writes_output_check_md(self):
        ws = make_workspace("root", run_folders=False)[0]
        output = os.path.join(ws, "stages", "01_spec", "output")
        put(os.path.join(output, "spec.md"), "x\n")
        put(os.path.join(ws, "_tools", "checks", "01_spec", "args.py"), script("print(sys.argv[2])"))
        r = run_ws(["check", "01"], cwd=ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, output + "\n")
        self.assertRegex(read(os.path.join(output, "check.md")), r"^pass\nscript: args \| %s\n$" % DATE)

    def test_runs_off_reopen_after_all_stages_passed(self):
        ws = make_workspace("root", run_folders=False)[0]
        for stage in ("01_spec", "02_plan"):
            put(os.path.join(ws, "stages", stage, "output", "work.md"), "x\n")
            self.assertEqual(run_ws_as_owner(["check", stage, "--pass", "done"], cwd=ws).returncode, 0)
        r = run_ws_as_owner(["check", "01_spec", "--reopen", "redo the spec"], cwd=ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, LEARN % "01_spec")
        self.assertRegex(read(os.path.join(ws, "stages", "01_spec", "output", "check.md")),
                         r'^fail: reopened\nowner \| %s \| "redo the spec"\n$' % DATE)

    def test_run_left_out_uses_branch(self):
        ws, root, _ = make_workspace("nested")
        for run in ("alpha", "beta"):
            put(os.path.join(ws, "stages", "01_spec", "output", run, "spec.md"), "x\n")
        subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", "init"], cwd=root, check=True)
        subprocess.run(["git", "checkout", "-q", "-b", "feat/beta"], cwd=root, check=True)
        r = run_ws_as_owner(["check", "01_spec", "--pass", "ok"], cwd=root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(ws, "stages", "01_spec", "output", "beta", "check.md")))
        self.assertFalse(os.path.exists(os.path.join(ws, "stages", "01_spec", "output", "alpha", "check.md")))

    def test_check_both_layouts_and_subfolder(self):
        for layout in LAYOUTS:
            ws, root, sub = make_workspace(layout)
            folder = os.path.join(ws, "stages", "01_spec", "output", "alpha")
            put(os.path.join(folder, "spec.md"), "x\n")
            put(os.path.join(ws, "_tools", "checks", "01_spec", "ok.py"), script('print("ok")'))
            for cwd in (root, sub):
                check_file = os.path.join(folder, "check.md")
                if os.path.exists(check_file):
                    os.chmod(check_file, 0o644)
                    os.remove(check_file)
                r = run_ws(["check", "01_spec", "alpha"], cwd=cwd)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "ok\n", ""), (layout, cwd))
                self.assertRegex(self.verdict_file(folder), r"^pass\nscript: ok \| %s\n$" % DATE)

    def test_command_line_errors(self):
        r = run_ws(["check", "01_spec", "alpha"], cwd=os.path.dirname(self.root))
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("No workspace here. Why: "), r.stderr)
        r = run_ws(["check", "09"], cwd=self.ws)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("No stage named 09. Why: "), r.stderr)
        r = run_ws(["check", "01_spec", "alpha", "--pass", "a", "--fail", "b"], cwd=self.ws)
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))
        r = run_ws(["check", "01_spec", "alpha", "--fail", "not yet"], cwd=self.ws)
        self.assertEqual(r.returncode, 1)
        self.assertRegex(self.verdict_file(), r'^fail: not yet\nowner \| %s \| "not yet"\n$' % DATE)


    # --- final review fixes --------------------------------------------------

    @unittest.skipIf(os.name == "nt", "uses fcntl.flock")
    def test_verdict_needs_the_lock(self):
        import fcntl

        self.add_script("ok", 'print("ok")')
        for kwargs in ({}, {"mode": "pass", "words": "looks right"}):
            with mock.patch.object(fcntl, "flock", side_effect=OSError(9, "Bad file descriptor")):
                code, _, err = self.check(**kwargs)
            self.assertEqual(code, 2, kwargs)
            self.assertTrue(err.startswith("Could not lock the workspace. Why: flock failed on %s: "
                                           % self.ws), err)
            self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")), kwargs)
        self.assertTrue(err.endswith("Next: ws check 01_spec alpha --pass 'looks right'\n"), err)

    @unittest.skipIf(os.name == "nt", "uses fcntl.flock")
    def test_lock_refusal_comes_after_the_scripts_ran(self):
        # docs/troubleshooting.md and docs/commands/check.md say so: a retry runs the scripts again
        import fcntl

        marker = os.path.join(self.ws, "ran.txt")
        self.add_script("writes", 'open(%r, "a").write("x")' % marker)
        for attempt in (1, 2):
            with mock.patch.object(fcntl, "flock", side_effect=OSError(9, "Bad file descriptor")):
                code, _, err = self.check()
            self.assertEqual(code, 2)
            self.assertTrue(err.startswith("Could not lock the workspace. Why: "), err)
            self.assertEqual(read(marker), "x" * attempt)
            self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))

    def test_kit_scripts_only_for_an_installed_kit(self):
        plugin = os.path.realpath(make_tmp())
        put(os.path.join(plugin, "kits", "evil", "checks", "01_spec.py"), script('print("evil ran")'))
        path = os.path.join(self.ws, "_meta", "workspace.json")
        config = json.loads(read(path))
        put(path, json.dumps(dict(config, kit="evil")))
        self.add_script("ok", 'print("ok")')
        # evil has a folder in KITS_DIR, but paths.kits() does not list it as installed.
        with mock.patch.object(paths, "KITS_DIR", os.path.join(plugin, "kits")), \
                mock.patch.object(paths, "kits", return_value=["blank"]):
            self.assertEqual(check.scripts_for(self.ws, "01_spec"),
                             [os.path.join(self.ws, "_tools", "checks", "01_spec", "ok.py")])
            code, out, _ = self.check()
        self.assertEqual((code, out), (0, "ok\n"))

    def test_bad_config_refused(self):
        path = os.path.join(self.ws, "_meta", "workspace.json")
        config = json.loads(read(path))
        self.add_script("ok", 'print("ok")')
        for key, value in (("protected", None), ("protected", "footage"), ("run_folders", "no"),
                           ("kit", "../x")):
            put(path, json.dumps(dict(config, **{key: value})))
            for args in (["check", "01_spec", "alpha"], ["check", "01_spec", "alpha", "--pass", "ok"]):
                r = run_ws(args, cwd=self.sub)
                self.assertEqual((r.returncode, r.stdout), (2, ""), (key, args))
                self.assertTrue(r.stderr.startswith('workspace.json is not usable. Why: "%s" in '
                                                    '_meta/workspace.json must be ' % key), r.stderr)
                self.assertTrue(r.stderr.endswith(". Next: ws doctor\n"), r.stderr)
            self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "requires POSIX non-root chmod")
    def test_folder_that_cannot_be_listed_is_a_message(self):
        output = os.path.join(self.ws, "stages", "01_spec", "output")
        os.chmod(output, 0)
        try:
            r = run_ws_as_owner(["check", "01_spec", "--pass", "ok"], cwd=self.sub)
        finally:
            os.chmod(output, 0o755)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertRegex(r.stderr, r"^ws check could not finish\. Why: PermissionError: .+\. Next: ws doctor\n$")
        self.assertNotIn("Traceback", r.stderr)

    @unittest.skipIf(os.name == "nt", "tests sh quoting and execution")
    def test_printed_commands_are_safe_to_paste(self):
        """A run folder named like shell code: every printed command runs as one argument."""
        name = "a b; touch pwned"
        work = os.path.realpath(make_tmp())
        folder = os.path.join(self.ws, "stages", "01_spec", "output", name)
        put(os.path.join(folder, "x.md"), "x\n")
        commands = []

        def nexts(text):
            commands.extend(line.split("Next: ", 1)[1] for line in text.splitlines() if "Next: " in line)

        r = run_ws(["check", "01_spec", name], cwd=self.sub)  # no check script: --pass is next
        nexts(r.stderr)
        r = run_ws_as_owner(["check", "01_spec", name, "--pass", "ok"], cwd=self.sub)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_ws(["check", "01_spec", name, "--fail", "again"], cwd=self.sub)  # passed: --reopen
        nexts(r.stderr)
        r = run_ws(["check", "01_spec", name + "x"], cwd=self.sub)  # an unknown run, typed
        nexts(r.stderr)
        r = run_ws(["check", "01_spec", name, "--fail", " "], cwd=self.sub)
        nexts(r.stderr)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": self.ws,
                   "tool_input": {"file_path": os.path.join(folder, "y.md"), "content": ""}}
        nexts(json.loads(run_ws(["guard"], cwd=self.ws, stdin=json.dumps(payload)).stdout)
              ["hookSpecificOutput"]["permissionDecisionReason"])
        payload["tool_input"]["file_path"] = os.path.join(folder + "x", "y.md")
        nexts(json.loads(run_ws(["guard"], cwd=self.ws, stdin=json.dumps(payload)).stdout)
              ["hookSpecificOutput"]["permissionDecisionReason"])
        payload["tool_input"]["file_path"] = os.path.join(folder, "check.md")
        nexts(json.loads(run_ws(["guard"], cwd=self.ws, stdin=json.dumps(payload)).stdout)
              ["hookSpecificOutput"]["permissionDecisionReason"])
        check_file = os.path.join(folder, "check.md")
        os.chmod(check_file, 0o644)
        put(check_file, "maybe\n")
        from werk import doctor

        commands += [text.split("Fix: ", 1)[1] for _, text in doctor.findings(self.ws)
                     if "Fix: " in text and name in text]
        self.assertGreaterEqual(len(commands), 7, commands)
        for command in commands:
            self.assertIn(name, command.replace("'\"'\"'", "'"), command)
            r = subprocess.run(["sh", "-c", "ws() { :; }\n" + command], cwd=work, capture_output=True, text=True)
            self.assertFalse(os.path.exists(os.path.join(work, "pwned")), command)


class NowAfterCheckTest(TmpCase):
    """ws check rebuilds NOW.md once it wrote a verdict; a NOW.md it cannot write changes nothing."""

    def workspace(self, layout):
        ws, _, _ = make_workspace(layout)
        put(os.path.join(ws, "stages", "01_spec", "output", "alpha", "spec.md"), "the spec\n")
        return ws

    def assert_now_is_built(self, ws):
        with open(os.path.join(ws, "NOW.md"), "rb") as handle:
            self.assertEqual(handle.read(), brief.build_now(ws).encode("utf-8"))

    def test_now_md_matches_build_now_after_every_verdict(self):
        cases = [(["--pass", "fine"], 0), (["--fail", "too short"], 1), (["--skip", "later"], 0),
                 ([], 0), ([], 1)]
        for layout in LAYOUTS:
            for flags, code in cases:
                with self.subTest(layout=layout, flags=flags, code=code):
                    ws = self.workspace(layout)
                    if not flags:
                        put(os.path.join(ws, "_tools", "checks", "01_spec", "size.py"),
                            script('print("why")', code))
                    result = run_ws_as_owner(["check", "01_spec", "alpha"] + flags, cwd=ws)
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assert_now_is_built(ws)
                    if code == 1:
                        self.assertIn("fix 01_spec/alpha", read(os.path.join(ws, "NOW.md")))

    def test_now_md_folder_keeps_output_exactly(self):
        for layout in LAYOUTS:
            for flags in (["--pass", "fine"], ["--fail", "too short"], []):
                with self.subTest(layout=layout, flags=flags):
                    results = []
                    for blocked in (False, True):
                        ws = self.workspace(layout)
                        put(os.path.join(ws, "_tools", "checks", "01_spec", "size.py"),
                            script('print("spec ok")'))
                        if blocked:
                            os.makedirs(os.path.join(ws, "NOW.md"))
                        r = run_ws_as_owner(["check", "01_spec", "alpha"] + flags, cwd=ws)
                        results.append((r.returncode, r.stdout, r.stderr))
                        self.assertTrue(os.path.isfile(os.path.join(
                            ws, "stages", "01_spec", "output", "alpha", "check.md")))
                    self.assertEqual(results[0], results[1])

    def test_refused_check_writes_no_now_md(self):
        for layout in LAYOUTS:
            ws = self.workspace(layout)
            result = run_ws(["check", "01_spec", "alpha"], cwd=ws)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(os.path.exists(os.path.join(ws, "NOW.md")))

    def test_now_md_is_written_under_the_lock(self):
        ws = self.workspace("root")
        held = []
        real = paths.locked

        @contextlib.contextmanager
        def tracking(folder, required=False):
            with real(folder, required):
                held.append(folder)
                yield
                held.pop()

        from helpers import _AGENT_VARS
        seen = []
        fake_stdin = mock.Mock()
        fake_stdin.isatty.return_value = True
        clean = {k: v for k, v in os.environ.items() if k not in _AGENT_VARS}
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(check.sys, "stdin", fake_stdin), \
                mock.patch.object(paths, "locked", tracking), \
                mock.patch.object(brief, "write_now", side_effect=lambda w, now=None: seen.append(list(held))):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = check.run(ws, "01_spec", "alpha", "pass", "fine", DAY)
        self.assertEqual(code, 0)
        self.assertEqual(seen, [[ws]])


class VerdictTamperTest(TmpCase):
    """ws check writes check.md read-only (0o444), records its SHA-256 in _meta/verdicts.json,
    and detects tampering on subsequent ws check runs."""

    def setUp(self):
        self.ws, self.root, self.sub = make_workspace("root")
        self.run_dir = os.path.join(self.ws, "stages", "01_spec", "output", "alpha")
        self.plan_dir = os.path.join(self.ws, "stages", "02_plan", "output", "alpha")
        put(os.path.join(self.run_dir, "spec.md"), "the spec\n")
        put(os.path.join(self.plan_dir, "plan.md"), "the plan\n")

    def check_path(self, folder=None):
        return os.path.join(folder or self.run_dir, "check.md")

    def test_verdict_is_read_only_and_digest_recorded(self):
        r = run_ws_as_owner(["check", "01_spec", "alpha", "--pass", "good"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        path = self.check_path()
        mode = stat.S_IMODE(os.stat(path).st_mode)
        self.assertEqual(mode & 0o222, 0, oct(mode))
        if os.name != "nt":
            self.assertEqual(mode, 0o444, oct(mode))
        with self.assertRaises(PermissionError):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("forged\n")
        verdicts_path = os.path.join(self.ws, "_meta", "verdicts", "alpha.json")
        self.assertTrue(os.path.isfile(verdicts_path))
        with open(verdicts_path, encoding="utf-8") as handle:
            digests = json.load(handle)
        with open(path, "rb") as handle:
            expected = hashlib.sha256(handle.read().replace(b"\r\n", b"\n")).hexdigest()
        self.assertEqual(digests["stages/01_spec/output/alpha/check.md"], expected)

    def test_reopen_and_recheck_unlock_update_and_relock(self):
        self.assertEqual(run_ws_as_owner(["check", "01_spec", "alpha", "--pass", "good"], cwd=self.ws).returncode, 0)
        r = run_ws_as_owner(["check", "01_spec", "alpha", "--reopen", "fix detail"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        path = self.check_path()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o222, 0)
        put(os.path.join(self.ws, "_tools", "checks", "01_spec", "ok.py"), script('print("ok")'))
        r = run_ws(["check", "01_spec", "alpha"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o222, 0)
        with open(os.path.join(self.ws, "_meta", "verdicts", "alpha.json"), encoding="utf-8") as handle:
            digests = json.load(handle)
        with open(path, "rb") as handle:
            expected = hashlib.sha256(handle.read().replace(b"\r\n", b"\n")).hexdigest()
        self.assertEqual(digests["stages/01_spec/output/alpha/check.md"], expected)

    def test_tampered_verdict_stops_subsequent_checks_until_owner_records_again(self):
        put(os.path.join(self.ws, "_tools", "checks", "01_spec", "ok.py"), script('print("ok")', 1))
        self.assertEqual(run_ws(["check", "01_spec", "alpha"], cwd=self.ws).returncode, 1)
        path = self.check_path()
        os.chmod(path, 0o644)
        put(path, "pass\nforged\n")
        os.chmod(path, 0o444)
        # Re-checking the same stage with a script refuses with [stops work]
        r = run_ws(["check", "01_spec", "alpha"], cwd=self.ws)
        self.assertEqual(r.returncode, 2)
        self.assertIn("[stops work]", r.stderr)
        self.assertIn("does not match its recorded digest", r.stderr)
        # Reopening a tampered verdict also refuses
        r = run_ws_as_owner(["check", "01_spec", "alpha", "--reopen", "try"], cwd=self.ws)
        self.assertEqual(r.returncode, 2)
        self.assertIn("[stops work]", r.stderr)
        # Checking a later stage also detects the tampered earlier verdict
        r = run_ws_as_owner(["check", "02_plan", "alpha", "--pass", "looks good"], cwd=self.ws)
        self.assertEqual(r.returncode, 2)
        self.assertIn("[stops work]", r.stderr)
        self.assertIn("01_spec alpha", r.stderr)
        # Owner re-recording the tampered stage repairs it and updates the digest
        r = run_ws_as_owner(["check", "01_spec", "alpha", "--fail", "was forged"], cwd=self.ws)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o222, 0)
        # Subsequent check on 02_plan now works
        r = run_ws_as_owner(["check", "02_plan", "alpha", "--pass", "looks good"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_legacy_workspace_without_digests_stays_compatible(self):
        put(self.check_path(), "pass\nscript: old | 2026-01-01\n")
        r = run_ws_as_owner(["check", "02_plan", "alpha", "--pass", "good"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)


class OwnerGuardAndProxyTest(TmpCase):
    def setUp(self):
        self.ws, self.root, self.sub = make_workspace("root")
        self.run_dir = os.path.join(self.ws, "stages", "01_spec", "output", "alpha")
        put(os.path.join(self.run_dir, "spec.md"), "the spec\n")

    def _set_proxy(self, value):
        cfg_path = os.path.join(self.ws, "_meta", "workspace.json")
        cfg = json.loads(read(cfg_path))
        cfg["owner_proxy"] = value
        put(cfg_path, json.dumps(cfg, indent=2) + "\n")

    def _call(self, mode, words="ok", isatty=False, env=None):
        from helpers import _AGENT_VARS
        fake_stdin = mock.Mock()
        fake_stdin.isatty.return_value = isatty
        clean = {k: v for k, v in os.environ.items() if k not in _AGENT_VARS}
        if env:
            clean.update(env)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(check.sys, "stdin", fake_stdin), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check.run(self.ws, "01_spec", "alpha", mode, words, DAY)
        return code, out.getvalue(), err.getvalue()

    def test_owner_flags_refused_without_tty(self):
        for mode in ("pass", "skip"):
            with self.subTest(mode=mode):
                code, _, err = self._call(mode, isatty=False)
                self.assertEqual(code, 2, err)
                self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))
        # Put a real pass via TTY so we can test --reopen refusal without TTY
        self.assertEqual(self._call("pass", isatty=True)[0], 0)
        code, _, err = self._call("reopen", words="retry", isatty=False)
        self.assertEqual(code, 2, err)
        self.assertTrue(read(os.path.join(self.run_dir, "check.md")).startswith("pass\n"))

    def test_owner_flags_refused_in_agent_shell_even_with_tty(self):
        for mode in ("pass", "skip"):
            with self.subTest(mode=mode):
                code, _, err = self._call(mode, isatty=True, env={"CLAUDECODE": "1"})
                self.assertEqual(code, 2, err)
                self.assertFalse(os.path.exists(os.path.join(self.run_dir, "check.md")))
        self.assertEqual(self._call("pass", isatty=True)[0], 0)
        code, _, err = self._call("reopen", words="retry", isatty=True, env={"CLAUDECODE": "1"})
        self.assertEqual(code, 2, err)
        self.assertTrue(read(os.path.join(self.run_dir, "check.md")).startswith("pass\n"))

    def test_owner_proxy_true_records_agent_name_not_owner(self):
        self._set_proxy(True)
        code, _, err = self._call("pass", words="automated check", isatty=False, env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, err)
        line2 = read(os.path.join(self.run_dir, "check.md")).splitlines()[1]
        self.assertIn("claude-code", line2)
        self.assertNotIn("owner", line2)

    def test_owner_proxy_named_agent_for_skip_and_reopen(self):
        self._set_proxy("ci-bot")
        code, _, err = self._call("skip", words="not needed", isatty=False, env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, err)
        line2 = read(os.path.join(self.run_dir, "check.md")).splitlines()[1]
        self.assertEqual(line2, 'skipped by ci-bot | 2026-12-13 | "not needed"')
        code, _, err = self._call("reopen", words="fix it", isatty=False, env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, err)
        line2 = read(os.path.join(self.run_dir, "check.md")).splitlines()[1]
        self.assertEqual(line2, 'ci-bot | 2026-12-13 | "fix it"')

    def test_owner_proxy_rejects_impersonation_and_pipe_injection(self):
        from helpers import _AGENT_VARS
        fake_stdin = mock.Mock()
        fake_stdin.isatty.return_value = False
        clean = {k: v for k, v in os.environ.items() if k not in _AGENT_VARS}
        for bad in ("the owner", "owner", "the-owner", "bot|fake", "bot | 2026-01-01 | x"):
            for env in ({}, {"CLAUDECODE": "1"}):
                with self.subTest(bad=bad, env=env):
                    with mock.patch.dict(os.environ, dict(clean, **env), clear=True), \
                            mock.patch.object(check.sys, "stdin", fake_stdin):
                        actor, refusal = check._actor_for_mode({"owner_proxy": bad}, "skip")
                    self.assertIsNone(actor, repr(bad))
                    self.assertIsNotNone(refusal, repr(bad))

    def test_harness_env_detection_and_inherited_markers(self):
        self._set_proxy(False)
        for env in ({"WERK_HARNESS": "antigravity"}, {"PLUGIN_ROOT": "/tmp/plugin"}):
            with self.subTest(env=env):
                code, _, err = self._call("pass", words="try", isatty=True, env=env)
                self.assertEqual(code, 2, err)
        # Explicit WERK_HARNESS wins over inherited CLAUDECODE
        self._set_proxy(True)
        code, _, err = self._call("pass", words="ok", isatty=True,
                                  env={"CLAUDECODE": "1", "WERK_HARNESS": "codex"})
        self.assertEqual(code, 0, err)
        self.assertTrue(read(os.path.join(self.run_dir, "check.md")).splitlines()[1].startswith("codex | "))
        # Inherited markers from two agents without WERK_HARNESS do not misattribute to claude-code
        check_file = os.path.join(self.run_dir, "check.md")
        os.chmod(check_file, 0o644)
        os.remove(check_file)
        code, _, err = self._call("pass", words="ok", isatty=True,
                                  env={"CLAUDECODE": "1", "CODEX_THREAD_ID": "t-1"})
        self.assertEqual(code, 0, err)
        line2 = read(check_file).splitlines()[1]
        self.assertTrue(line2.startswith("agent | "), line2)
        self.assertNotIn("claude-code", line2)

    def test_digest_recovery_does_not_deadlock_with_two_stages(self):
        plan_dir = os.path.join(self.ws, "stages", "02_plan", "output", "alpha")
        put(os.path.join(plan_dir, "plan.md"), "the plan\n")
        cfg_path = os.path.join(self.ws, "_meta", "workspace.json")
        cfg = json.loads(read(cfg_path))
        cfg["created_with"] = "1.1.0"
        put(cfg_path, json.dumps(cfg, indent=2) + "\n")
        self.assertEqual(self._call("pass", words="spec ok", isatty=True)[0], 0)
        fake_stdin = mock.Mock()
        fake_stdin.isatty.return_value = True
        from helpers import _AGENT_VARS
        clean = {k: v for k, v in os.environ.items() if k not in _AGENT_VARS}
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(check.sys, "stdin", fake_stdin), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check.run(self.ws, "02_plan", "alpha", "pass", "plan ok", DAY), 0)
        # Simulate removing a corrupt digest file
        os.remove(os.path.join(self.ws, "_meta", "verdicts", "alpha.json"))
        # Ordinary script check stays blocked
        put(os.path.join(self.ws, "_tools", "checks", "01_spec", "ok.py"), script('print("ok")'))
        with mock.patch.dict(os.environ, clean, clear=True), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check.run(self.ws, "01_spec", "alpha", None, None, DAY), 2)
        # Targeted owner repair on first stage succeeds
        code, _, err = self._call("pass", words="repaired spec", isatty=True)
        self.assertEqual(code, 0, err)
        # Script check still blocked because 02_plan lacks its digest
        with mock.patch.dict(os.environ, clean, clear=True), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check.run(self.ws, "01_spec", "alpha", None, None, DAY), 2)
        # Targeted owner repair on second stage succeeds
        err_buf = io.StringIO()
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(check.sys, "stdin", fake_stdin), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
            code = check.run(self.ws, "02_plan", "alpha", "pass", "repaired plan", DAY)
        self.assertEqual(code, 0, err_buf.getvalue())
        self.assertEqual(runs.tampered_verdicts_detail(self.ws, cfg)[0], [])

    def test_ai_agent_env_sanitizes_impersonation_and_pipe(self):
        self._set_proxy(True)
        for bad in ("the owner", "the-owner", "bot|2026-01-01|fake", "a b", "human"):
            with self.subTest(bad=bad):
                check_file = os.path.join(self.run_dir, "check.md")
                if os.path.exists(check_file):
                    os.chmod(check_file, 0o644)
                    os.remove(check_file)
                code, _, err = self._call("skip", words="ok", isatty=False, env={"AI_AGENT": bad})
                self.assertEqual(code, 0, err)
                line2 = read(check_file).splitlines()[1]
                self.assertEqual(line2, 'skipped by agent | 2026-12-13 | "ok"')

    def test_corrupted_per_run_verdict_file_targets_that_file(self):
        put(os.path.join(self.ws, "_meta", "verdicts.json"), "{}\n")
        put(os.path.join(self.ws, "_meta", "verdicts", "beta.json"), "{not json")
        code, _, err = self._call("pass", words="good", isatty=True)
        self.assertEqual(code, 2)
        self.assertIn("_meta/verdicts/beta.json is not usable", err)
        self.assertIn("Fix: remove _meta/verdicts/beta.json", err)
        self.assertNotIn("remove _meta/verdicts.json", err)

    def test_ship_owner_pass_requires_full_shipping_sha_and_no_proxy(self):
        ws, root, _ = make_workspace("nested", stages=("01_spec", "05_ship"))
        cfg_path = os.path.join(ws, "_meta", "workspace.json")
        cfg = json.loads(read(cfg_path))
        cfg["kit"] = "software"
        put(cfg_path, json.dumps(cfg, indent=2) + "\n")
        subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", "old"], cwd=root, check=True)
        other_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                                   text=True).stdout.strip()
        subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", "ship"], cwd=root, check=True)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                             text=True).stdout.strip()
        ship_dir = os.path.join(ws, "stages", "05_ship", "output", "alpha")
        os.makedirs(os.path.join(ws, "stages", "01_spec", "output", "alpha"), exist_ok=True)
        put(os.path.join(ship_dir, "ship.md"), "Commit: %s\n" % sha)

        def call_ship(mode, words, isatty=True, env=None):
            from helpers import _AGENT_VARS
            fake_stdin = mock.Mock()
            fake_stdin.isatty.return_value = isatty
            clean = {k: v for k, v in os.environ.items() if k not in _AGENT_VARS}
            if env:
                clean.update(env)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch.object(check.sys, "stdin", fake_stdin), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return check.run(ws, "05_ship", "alpha", mode, words, DAY), out.getvalue(), err.getvalue()

        for mode in ("pass", "skip"):
            with self.subTest(mode=mode):
                code, _, err = call_ship(mode, "ok")
                self.assertEqual(code, 2, err)
                self.assertIn(sha[:7], err)
                code, _, err = call_ship(mode, "approved " + sha[:7])
                self.assertEqual(code, 2, err)
                self.assertFalse(os.path.exists(os.path.join(ship_dir, "check.md")))

        # Enabled proxy must not bypass 05_ship with --pass or --skip even with full SHA
        cfg["owner_proxy"] = "ci-bot"
        put(cfg_path, json.dumps(cfg, indent=2) + "\n")
        for mode in ("pass", "skip"):
            code, _, err = call_ship(mode, "approved " + sha, isatty=False, env={"CLAUDECODE": "1"})
            self.assertEqual(code, 2, err)
            self.assertFalse(os.path.exists(os.path.join(ship_dir, "check.md")))

        # Mismatched Commit: in ship.md vs HEAD is refused
        cfg["owner_proxy"] = False
        put(cfg_path, json.dumps(cfg, indent=2) + "\n")
        put(os.path.join(ship_dir, "ship.md"), "Commit: %s\n" % other_sha)
        code, _, err = call_ship("pass", "approved " + sha)
        self.assertEqual(code, 2, err)
        self.assertIn("does not match", err)

        # For a PR, verify the PR head commit instead of assuming local HEAD is the shipping commit
        pr_url = "https://github.com/acme/shop/pull/12"
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/acme/shop.git"],
                       cwd=root, check=True, capture_output=True)
        put(os.path.join(ship_dir, "ship.md"), "Pull request: %s\n" % pr_url)
        stale_pr = json.dumps({
            "state": "OPEN", "url": pr_url, "comments": [],
            "headRefName": "main", "headRefOid": other_sha,
        })
        real_run = subprocess.run
        def fake_gh_run(cmd, *args, **kwargs):
            if cmd and os.path.basename(cmd[0]).startswith("gh"):
                return subprocess.CompletedProcess(cmd, 0, stale_pr, "")
            return real_run(cmd, *args, **kwargs)
        with mock.patch("shutil.which", side_effect=lambda name: "/fake/gh" if name == "gh" else shutil.which(name)), \
                mock.patch("subprocess.run", side_effect=fake_gh_run):
            code, _, err = call_ship("pass", "approved " + sha)
            self.assertEqual(code, 2, err)
            self.assertFalse(os.path.exists(os.path.join(ship_dir, "check.md")))
            code, _, err = call_ship("skip", "skipping " + sha)
            self.assertEqual(code, 2, err)
            self.assertFalse(os.path.exists(os.path.join(ship_dir, "check.md")))

        # Matching full SHA with real owner passes (for both --skip and --pass)
        put(os.path.join(ship_dir, "ship.md"), "Commit: %s\n" % sha)
        code, _, err = call_ship("pass", "approved risky item for " + sha)
        self.assertEqual(code, 0, err)
        self.assertIn(sha, read(os.path.join(ship_dir, "check.md")))

    def test_ship_pass_records_sha_and_invalidates_when_head_changes(self):
        ws, root, _ = make_workspace("nested", stages=("01_spec", "05_ship"))
        cfg_path = os.path.join(ws, "_meta", "workspace.json")
        cfg = json.loads(read(cfg_path))
        cfg["kit"] = "software"
        put(cfg_path, json.dumps(cfg, indent=2) + "\n")
        subprocess.run(["git", "switch", "-q", "-c", "feat/alpha"], cwd=root, check=True)
        subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", "v1"], cwd=root, check=True)
        sha1 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                              text=True).stdout.strip()
        ship_dir = os.path.join(ws, "stages", "05_ship", "output", "alpha")
        os.makedirs(os.path.join(ws, "stages", "01_spec", "output", "alpha"), exist_ok=True)
        put(os.path.join(ship_dir, "ship.md"), "Commit: %s\n" % sha1)
        # Workspace override script simulates 05_ship passing on sha1, then failing on sha2
        state_file = os.path.join(root, "script_exit.txt")
        put(state_file, "0\n")
        put(os.path.join(ws, "_tools", "checks", "05_ship", "kit.py"),
            script('import sys; code = int(open(%r).read().strip()); print("ok" if code == 0 else "stale"); sys.exit(code)' % state_file))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = check.run(ws, "05_ship", "alpha", None, None, DAY)
        self.assertEqual(code, 0)
        self.assertIn(sha1, read(os.path.join(ship_dir, "check.md")))
        self.assertTrue(runs.is_finished(ws, "alpha"))
        # Same HEAD stays locked
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
            self.assertEqual(check.run(ws, "05_ship", "alpha", None, None, DAY), 2)
        self.assertIn("This stage has passed", err_buf.getvalue())
        # Moving HEAD on the same branch invalidates the stale pass and allows rerunning
        subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", "v2"], cwd=root, check=True)
        self.assertFalse(runs.is_finished(ws, "alpha"))
        put(state_file, "1\n")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = check.run(ws, "05_ship", "alpha", None, None, DAY)
        self.assertEqual(code, 1)
        self.assertTrue(read(os.path.join(ship_dir, "check.md")).startswith("fail: stale\n"))

    def test_run_ws_as_owner_windows_simulated_tty(self):
        from helpers import _run_ws_simulated_tty

        r = _run_ws_simulated_tty(["check", "01_spec", "alpha", "--pass", "win owner"], cwd=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(read(os.path.join(self.run_dir, "check.md")).startswith("pass\nowner | "))
        check_file = os.path.join(self.run_dir, "check.md")
        os.chmod(check_file, 0o644)
        os.remove(check_file)
        r = _run_ws_simulated_tty(["check", "01_spec", "alpha", "--pass", "win agent"], cwd=self.ws,
                                  env={"CLAUDECODE": "1"})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertFalse(os.path.exists(check_file))


if __name__ == "__main__":
    unittest.main()
