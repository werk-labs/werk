import os
import subprocess
import unittest
from unittest import mock

from helpers import LAYOUTS, TmpCase, make_workspace

from werk import runs


def _git(args, cwd):
    subprocess.run(["git"] + list(args), cwd=cwd, check=True, capture_output=True)


def _commit(root):
    _git(["commit", "--allow-empty", "-q", "-m", "init"], root)


def _add_run(ws, run, stages=("01_spec", "02_plan")):
    for stage in stages:
        os.makedirs(os.path.join(ws, "stages", stage, "output", run), exist_ok=True)


def _check(ws, stage, run, text):
    folder = runs.run_folder(ws, stage, run)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "check.md"), "w") as handle:
        handle.write(text)


def _finish(ws, run):
    _check(ws, "01_spec", run, "pass\n")
    _check(ws, "02_plan", run, "pass\n")


class SlugTest(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(runs.slugify("feat/Add_Login"), "feat-add-login")

    def test_branch_slug(self):
        self.assertEqual(runs.branch_slug("feat/Add_Login"), "add-login")

    def test_slugify_only_punctuation_is_empty(self):
        self.assertEqual(runs.slugify("---"), "")

    def test_slugify_non_ascii(self):
        self.assertEqual(runs.branch_slug("feat/ÄÖ"), "")


class StageTest(TmpCase):
    def test_stages_finds_01_spec_and_ignores_notes(self):
        ws, _, _ = make_workspace("root", stages=("01_spec", "02-plan", "notes"))
        self.assertEqual(runs.stages(ws), ["01_spec", "02-plan"])

    def test_find_stage_full_name_and_digits(self):
        ws, _, _ = make_workspace("root")
        self.assertEqual(runs.find_stage(ws, "02_plan"), "02_plan")
        self.assertEqual(runs.find_stage(ws, "01"), "01_spec")

    def test_find_stage_unknown_raises(self):
        ws, _, _ = make_workspace("root")
        with self.assertRaises(runs.RunError) as caught:
            runs.find_stage(ws, "09")
        self.assertEqual(str(caught.exception), "No stage named 09. Why: stages here: 01_spec, 02_plan. "
                                                "Next: ws make stage <name>")


class EdgeTest(TmpCase):
    def test_current_stage_without_stages_is_empty(self):
        ws, _, _ = make_workspace("root", stages=())
        self.assertEqual(runs.current_stage(ws, "r"), "")

    def test_resolve_run_no_unfinished_run_raises(self):
        ws, _, _ = make_workspace("root")
        _add_run(ws, "done")
        _finish(ws, "done")
        with self.assertRaises(runs.RunError) as caught:
            runs.resolve_run(ws, None)
        self.assertEqual(str(caught.exception),
                         "No run chosen. Why: there is no unfinished run; finished runs: done. "
                         "Next: ws make run <slug>")

    def test_resolve_run_lists_every_finished_run(self):
        ws, _, _ = make_workspace("root")
        for name in ("b-two", "a-one"):
            _add_run(ws, name)
            _finish(ws, name)
        with self.assertRaises(runs.RunError) as caught:
            runs.resolve_run(ws, None)
        self.assertIn("Why: there is no unfinished run; finished runs: a-one, b-two. ", str(caught.exception))

    def test_resolve_run_without_any_run_lists_none(self):
        ws, _, _ = make_workspace("root")
        with self.assertRaises(runs.RunError) as caught:
            runs.resolve_run(ws, None)
        self.assertEqual(str(caught.exception),
                         "No run chosen. Why: there is no unfinished run. Next: ws make run <slug>")

    def test_ds_store_is_not_work(self):
        ws, _, _ = make_workspace("root")
        folder = os.path.join(ws, "stages", "01_spec", "output", "r")
        os.makedirs(os.path.join(folder, "notes"))
        for path in (os.path.join(folder, ".DS_Store"), os.path.join(folder, "notes", ".DS_Store"),
                     os.path.join(folder, ".gitkeep")):
            with open(path, "w") as handle:
                handle.write("x")
        self.assertFalse(runs.has_files(ws, "01_spec", "r"))
        with open(os.path.join(folder, "notes", "a.md"), "w") as handle:
            handle.write("x")
        self.assertTrue(runs.has_files(ws, "01_spec", "r"))

    @unittest.skipIf(os.name == "nt", "NTFS forbids newline characters in folder names")
    def test_stage_name_needs_a_full_match(self):
        ws, _, _ = make_workspace("root", stages=("01_spec",))
        os.makedirs(os.path.join(ws, "stages", "02_plan\n"))
        self.assertEqual(runs.stages(ws), ["01_spec"])
        self.assertFalse(runs.is_stage_name("02_plan\n"))

    def test_find_stage_ambiguous_digits_raises(self):
        ws, _, _ = make_workspace("root", stages=("01_spec", "01-plan"))
        with self.assertRaises(runs.RunError) as caught:
            runs.find_stage(ws, "01")
        self.assertEqual(str(caught.exception),
                         "Two stages start with 01. Why: 01-plan, 01_spec. Next: ws check <full stage name>")
        self.assertEqual(runs.find_stage(ws, "01_spec"), "01_spec")


class OddRunNameTest(TmpCase):
    """Run names are never filtered; every message prints them on one line."""

    def fixture(self):
        if os.name == "nt":
            self.skipTest("NTFS forbids newline characters in folder names")
        ws, _, sub = make_workspace("root")
        for name in ("good", "odd\nNext: touch pwned"):
            folder = os.path.join(ws, "stages", "01_spec", "output", name)
            os.makedirs(folder)
            with open(os.path.join(folder, "a.md"), "w") as handle:
                handle.write("x\n")
        return ws, sub

    def test_two_unfinished_runs_stop_and_list_both(self):
        from helpers import run_ws_as_owner

        ws, sub = self.fixture()
        self.assertEqual(runs.runs(ws), ["good", "odd\nNext: touch pwned"])
        result = run_ws_as_owner(["check", "01", "--pass", "ok"], cwd=sub)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertEqual(result.stderr.count("\n"), 1, result.stderr)
        self.assertIn("good, odd?Next: touch pwned", result.stderr)
        self.assertFalse(os.path.exists(os.path.join(ws, "stages", "01_spec", "output", "good", "check.md")))

    def test_naming_the_odd_folder_prints_one_next_line(self):
        from helpers import run_ws

        ws, sub = self.fixture()
        result = run_ws(["check", "01", "odd\nNext: touch pwned"], cwd=sub)
        self.assertEqual(result.returncode, 2)
        lines = result.stderr.splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        self.assertEqual(sum(line.startswith("Next:") for line in lines), 0)

    def test_brief_journal_and_doctor_print_names_on_one_line(self):
        from datetime import datetime

        from helpers import run_ws
        from werk import brief, journal

        ws, sub = self.fixture()
        with open(os.path.join(ws, "stages", "01_spec", "output", "odd\nNext: touch pwned", "check.md"), "w") as f:
            f.write("maybe\n")
        now = brief.build_now(ws)
        self.assertIn("odd?Next: touch pwned", now)
        self.assertFalse(any(line.startswith("Next: touch") for line in now.splitlines()))
        self.assertNotIn("\n", journal.entry_line(ws, "SessionEnd", datetime(2026, 12, 13, 14, 5)))
        result = run_ws(["doctor"], cwd=sub)
        self.assertIn("odd?Next: touch pwned", result.stdout)
        self.assertFalse(any(line.startswith("Next: touch") for line in result.stdout.splitlines()))

    def test_a_non_breaking_space_is_a_normal_run(self):
        ws, _, _ = make_workspace("root")
        _add_run(ws, "a\u00a0b")
        self.assertEqual(runs.runs(ws), ["a\u00a0b"])
        self.assertEqual(runs.resolve_run(ws, None), "a\u00a0b")


class ReviewFixTest(TmpCase):
    def test_verdict_why_reads_check_file_once(self):
        ws, _, _ = make_workspace("root")
        with mock.patch.object(runs, "_first_line", side_effect=["fail: first", "pass"]):
            self.assertEqual(runs.verdict_why(ws, "01_spec", "r"), "first")

    def test_verdict_why_missing_file_is_empty(self):
        ws, _, _ = make_workspace("root")
        self.assertEqual(runs.verdict_why(ws, "01_spec", "r"), "")

    @unittest.skipIf(os.name == "nt", "tests raw non-UTF-8 POSIX git branch output")
    def test_resolve_run_undecodable_branch_falls_back(self):
        ws, _, _ = make_workspace("nested")
        bin_dir = os.path.join(os.path.dirname(ws), "fake bin")
        os.makedirs(bin_dir)
        fake = os.path.join(bin_dir, "git")
        with open(fake, "w") as handle:
            handle.write("#!/bin/sh\nprintf '\\377\\n'\nexit 0\n")
        os.chmod(fake, 0o755)
        _add_run(ws, "open")
        path = bin_dir + os.pathsep + os.environ.get("PATH", "")
        with mock.patch.dict(os.environ, {"PATH": path}):
            self.assertEqual(runs.resolve_run(ws, None), "open")


class UnreadableCheckTest(TmpCase):
    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "requires POSIX non-root chmod")
    def test_unreadable_check_is_bad(self):
        ws = make_workspace("root")[0]
        _add_run(ws, "r")
        _check(ws, "01_spec", "r", "pass\n")
        path = os.path.join(runs.run_folder(ws, "01_spec", "r"), runs.CHECK_FILE)
        os.chmod(path, 0)
        try:
            self.assertEqual(runs.verdict(ws, "01_spec", "r"), "bad")
            self.assertEqual(runs.verdict_why(ws, "01_spec", "r"), "")
        finally:
            os.chmod(path, 0o644)


class RunsTest(TmpCase):
    def test_runs_lists_first_stage_folders(self):
        for layout in LAYOUTS:
            ws, _, _ = make_workspace(layout)
            _add_run(ws, "b-run", stages=("01_spec",))
            _add_run(ws, "a-run", stages=("01_spec",))
            _add_run(ws, ".hidden", stages=("01_spec",))
            with open(os.path.join(ws, "stages", "01_spec", "output", "loose.md"), "w") as handle:
                handle.write("x")
            self.assertEqual(runs.runs(ws), ["a-run", "b-run"])

    def test_runs_off_gives_unnamed(self):
        ws, _, _ = make_workspace("root", run_folders=False)
        self.assertEqual(runs.runs(ws), [runs.UNNAMED])

    def test_run_folder(self):
        ws, _, _ = make_workspace("root")
        self.assertEqual(runs.run_folder(ws, "01_spec", "x"), os.path.join(ws, "stages", "01_spec", "output", "x"))
        self.assertEqual(runs.run_folder(ws, "01_spec", runs.UNNAMED), os.path.join(ws, "stages", "01_spec", "output"))


class VerdictTest(TmpCase):
    def setUp(self):
        self.ws, _, _ = make_workspace("root")
        _add_run(self.ws, "r")

    def test_verdict_pass(self):
        _check(self.ws, "01_spec", "r", "pass\nmore\n")
        self.assertEqual(runs.verdict(self.ws, "01_spec", "r"), "pass")

    def test_verdict_fail_and_why(self):
        _check(self.ws, "01_spec", "r", "fail: no tests\n")
        self.assertEqual(runs.verdict(self.ws, "01_spec", "r"), "fail")
        self.assertEqual(runs.verdict_why(self.ws, "01_spec", "r"), "no tests")

    def test_verdict_bad_first_line(self):
        _check(self.ws, "01_spec", "r", "passed\n")
        self.assertEqual(runs.verdict(self.ws, "01_spec", "r"), "bad")
        self.assertEqual(runs.verdict_why(self.ws, "01_spec", "r"), "")

    def test_verdict_none_without_file(self):
        self.assertIsNone(runs.verdict(self.ws, "01_spec", "r"))

    def test_current_stage_is_earliest_not_pass(self):
        _check(self.ws, "01_spec", "r", "pass\n")
        self.assertEqual(runs.current_stage(self.ws, "r"), "02_plan")
        self.assertFalse(runs.is_finished(self.ws, "r"))

    def test_current_stage_after_all_pass_is_last(self):
        _finish(self.ws, "r")
        self.assertEqual(runs.current_stage(self.ws, "r"), "02_plan")
        self.assertTrue(runs.is_finished(self.ws, "r"))


class ResolveTest(TmpCase):
    def test_resolve_run_runs_off_is_unnamed_even_when_finished(self):
        ws, _, _ = make_workspace("root", run_folders=False)
        _check(ws, "01_spec", runs.UNNAMED, "pass\n")
        _check(ws, "02_plan", runs.UNNAMED, "pass\n")
        self.assertEqual(runs.resolve_run(ws, None), runs.UNNAMED)
        self.assertEqual(runs.resolve_run(ws, "anything"), runs.UNNAMED)

    def test_resolve_run_by_name(self):
        ws, _, _ = make_workspace("root")
        _add_run(ws, "a")
        _add_run(ws, "b")
        self.assertEqual(runs.resolve_run(ws, "b"), "b")

    def test_resolve_run_unknown_name_raises_and_lists_runs(self):
        ws, _, _ = make_workspace("root")
        _add_run(ws, "a")
        _add_run(ws, "b")
        with self.assertRaises(runs.RunError) as caught:
            runs.resolve_run(ws, "c")
        self.assertEqual(str(caught.exception), "No run named c. Why: runs here: a, b. Next: ws make run c")

    def test_resolve_run_matches_branch(self):
        ws, root, _ = make_workspace("nested")
        _commit(root)
        _git(["checkout", "-q", "-b", "feat/Add_Login"], root)
        _add_run(ws, "add-login")
        _add_run(ws, "other")
        self.assertEqual(runs.resolve_run(ws, None), "add-login")

    def test_resolve_run_only_unfinished_run(self):
        for layout in LAYOUTS:
            ws, _, _ = make_workspace(layout)
            _add_run(ws, "done")
            _finish(ws, "done")
            _add_run(ws, "open")
            self.assertEqual(runs.resolve_run(ws, None), "open")

    def test_resolve_run_on_main_with_two_runs_raises_with_list(self):
        ws, root, _ = make_workspace("nested")
        _commit(root)
        _git(["checkout", "-q", "-B", "main"], root)
        _add_run(ws, "a")
        _add_run(ws, "b")
        with self.assertRaises(runs.RunError) as caught:
            runs.resolve_run(ws, None)
        self.assertEqual(str(caught.exception),
                         "No run chosen. Why: 2 unfinished runs: a, b. Next: ws check <stage> <run>")

    def test_resolve_run_detached_head_uses_only_unfinished_run(self):
        ws, root, _ = make_workspace("nested")
        _commit(root)
        _git(["checkout", "-q", "--detach"], root)
        _add_run(ws, "head")
        _add_run(ws, "open")
        _finish(ws, "head")
        self.assertEqual(runs.resolve_run(ws, None), "open")


class VerdictDigestPerRunTest(TmpCase):
    def test_two_branches_merge_verdict_digests_without_conflict(self):
        ws, root, _ = make_workspace("nested")
        _git(["switch", "-q", "-c", "main"], root)
        _git(["add", "werk"], root)
        _git(["commit", "-q", "-m", "base"], root)

        _git(["switch", "-q", "-c", "branch-a", "main"], root)
        _add_run(ws, "alpha")
        _check(ws, "01_spec", "alpha", "pass\n")
        runs.write_verdict_digest(ws, "01_spec", "alpha", runs.verdict_digest(
            os.path.join(runs.run_folder(ws, "01_spec", "alpha"), runs.CHECK_FILE)))
        _git(["add", "werk"], root)
        _git(["commit", "-q", "-m", "pass alpha"], root)

        _git(["switch", "-q", "-c", "branch-b", "main"], root)
        _add_run(ws, "beta")
        _check(ws, "01_spec", "beta", "pass\n")
        runs.write_verdict_digest(ws, "01_spec", "beta", runs.verdict_digest(
            os.path.join(runs.run_folder(ws, "01_spec", "beta"), runs.CHECK_FILE)))
        _git(["add", "werk"], root)
        _git(["commit", "-q", "-m", "pass beta"], root)

        merged = subprocess.run(["git", "merge", "--no-edit", "branch-a"], cwd=root,
                                capture_output=True, text=True)
        self.assertEqual(merged.returncode, 0, merged.stdout + merged.stderr)
        digests, problem = runs.read_verdicts(ws)
        self.assertIsNone(problem)
        self.assertIn("stages/01_spec/output/alpha/check.md", digests)
        self.assertIn("stages/01_spec/output/beta/check.md", digests)

    def test_legacy_verdicts_json_still_read_and_untouched_on_new_write(self):
        import json

        ws, _, _ = make_workspace("root")
        _add_run(ws, "alpha")
        _check(ws, "01_spec", "alpha", "pass\n")
        legacy_digest = runs.verdict_digest(os.path.join(runs.run_folder(ws, "01_spec", "alpha"), runs.CHECK_FILE))
        legacy_path = os.path.join(ws, "_meta", "verdicts.json")
        legacy_content = json.dumps({"stages/01_spec/output/alpha/check.md": legacy_digest}, indent=2) + "\n"
        with open(legacy_path, "w", encoding="utf-8") as handle:
            handle.write(legacy_content)

        _check(ws, "02_plan", "alpha", "pass\n")
        plan_digest = runs.verdict_digest(os.path.join(runs.run_folder(ws, "02_plan", "alpha"), runs.CHECK_FILE))
        runs.write_verdict_digest(ws, "02_plan", "alpha", plan_digest)

        digests, problem = runs.read_verdicts(ws)
        self.assertIsNone(problem)
        self.assertEqual(digests["stages/01_spec/output/alpha/check.md"], legacy_digest)
        self.assertEqual(digests["stages/02_plan/output/alpha/check.md"], plan_digest)
        with open(legacy_path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), legacy_content)

    def test_per_run_file_rejects_foreign_run_entry(self):
        import json

        ws, _, _ = make_workspace("root")
        vdir = os.path.join(ws, "_meta", "verdicts")
        os.makedirs(vdir, exist_ok=True)
        with open(os.path.join(vdir, "beta.json"), "w", encoding="utf-8") as handle:
            json.dump({"stages/01_spec/output/alpha/check.md": "deadbeef"}, handle)
        digests, problem = runs.read_verdicts(ws)
        self.assertIsNone(digests)
        self.assertIsNotNone(problem)
        self.assertIn("beta.json", problem)

    def test_per_run_file_rejects_invalid_key_shape(self):
        import json

        ws, _, _ = make_workspace("root")
        vdir = os.path.join(ws, "_meta", "verdicts")
        os.makedirs(vdir, exist_ok=True)
        with open(os.path.join(vdir, "beta.json"), "w", encoding="utf-8") as handle:
            json.dump({"not-a-verdict-key": "deadbeef"}, handle)
        digests, problem = runs.read_verdicts(ws)
        self.assertIsNone(digests)
        self.assertIsNotNone(problem)
        self.assertIn("beta.json", problem)

    def test_per_run_file_rejects_conflicting_duplicate_entry(self):
        ws, _, _ = make_workspace("root")
        vdir = os.path.join(ws, "_meta", "verdicts")
        os.makedirs(vdir, exist_ok=True)
        key = "stages/01_spec/output/alpha/check.md"
        with open(os.path.join(vdir, "alpha.json"), "w", encoding="utf-8") as handle:
            handle.write('{"%s": "1111", "%s": "2222"}\n' % (key, key))
        digests, problem = runs.read_verdicts(ws)
        self.assertIsNone(digests)
        self.assertIsNotNone(problem)
        self.assertIn("duplicate", problem.lower())

        os.remove(os.path.join(vdir, "alpha.json"))
        legacy = os.path.join(ws, "_meta", "verdicts.json")
        with open(legacy, "w", encoding="utf-8") as handle:
            handle.write('{"%s": "1111", "%s": "2222"}\n' % (key, key))
        digests, problem = runs.read_verdicts(ws)
        self.assertIsNone(digests)
        self.assertIsNotNone(problem)
        self.assertIn("duplicate", problem.lower())

    def test_digest_file_rejects_lone_surrogate_key_without_crashing(self):
        ws, _, _ = make_workspace("root")
        vdir = os.path.join(ws, "_meta", "verdicts")
        os.makedirs(vdir, exist_ok=True)
        with open(os.path.join(vdir, "alpha.json"), "w", encoding="utf-8") as handle:
            handle.write('{"stages/01_spec/output/\\ud800/check.md": "deadbeef"}\n')
        digests, problem, bad_path = runs.read_verdicts_detail(ws)
        self.assertIsNone(digests)
        self.assertIsNotNone(problem)
        self.assertEqual(bad_path, "_meta/verdicts/alpha.json")

    def test_long_valid_run_name_uses_hashed_verdict_file(self):
        ws, _, _ = make_workspace("root")
        long_run = "a" * 251
        path = runs.verdict_file(ws, long_run)
        self.assertLessEqual(len(os.path.basename(path)), 255)
        self.assertTrue(os.path.basename(path).startswith(".run-"))
        self.assertTrue(os.path.basename(path).endswith(".json"))
        _add_run(ws, long_run)
        _check(ws, "01_spec", long_run, "pass\n")
        digest = runs.verdict_digest(os.path.join(runs.run_folder(ws, "01_spec", long_run), runs.CHECK_FILE))
        runs.write_verdict_digest(ws, "01_spec", long_run, digest)
        digests, problem = runs.read_verdicts(ws)
        self.assertIsNone(problem)
        self.assertEqual(digests["stages/01_spec/output/%s/check.md" % long_run], digest)


if __name__ == "__main__":
    unittest.main()
