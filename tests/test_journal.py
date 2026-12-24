import contextlib
import io
import json
import os
import re
import subprocess
import sys
import unittest
from datetime import datetime
from unittest import mock

from helpers import LAYOUTS, PLUGIN, TmpCase, make_tmp, make_workspace, run_ws, run_ws_as_owner

from werk import brief, journal

NOW = datetime(2026, 12, 13, 14, 5)
TODAY = "2026-12-13.md"
YESTERDAY = "2026-12-12.md"


def make_run(ws, stage, run, check=None):
    folder = os.path.join(ws, "stages", stage, "output", run)
    os.makedirs(folder, exist_ok=True)
    if check is not None:
        with open(os.path.join(folder, "check.md"), "w") as handle:
            handle.write(check + "\n")
    return folder


def journal_path(ws, name=TODAY):
    return os.path.join(ws, "_meta", "journal", name)


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def write_journal(ws, name, text, mtime):
    path = journal_path(ws, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
    os.utime(path, (mtime, mtime))
    return path


def entries(ws):
    """The lines after the heading of every journal file, oldest day first: a run of the real
    command that crosses midnight writes two files, so tests never pick one by date."""
    folder = os.path.join(ws, "_meta", "journal")
    lines = []
    for name in sorted(os.listdir(folder)):
        if re.fullmatch(r"\d{4}-\d\d-\d\d\.md", name):
            text = read(os.path.join(folder, name)).splitlines()
            assert re.fullmatch(r"# Journal \d{4}-\d\d-\d\d", text[0]) and text[1] == "", text[:2]
            lines += text[2:]
    return lines


def set_mtime(path, mtime):
    os.utime(path, (mtime, mtime))


class JournalTest(TmpCase):
    def fixture(self, layout="root"):
        ws, root, sub = make_workspace(layout)
        make_run(ws, "01_spec", "add-login", "pass")
        make_run(ws, "01_spec", "rate-limit")
        return ws, root, sub

    def test_entry_line_exact(self):
        for layout in LAYOUTS:
            ws, _, _ = self.fixture(layout)
            line = journal.entry_line(ws, "SessionEnd", NOW)
            want = ("- 14:05 SessionEnd | runs: add-login@02_plan, rate-limit@01_spec"
                    " | verdicts: 01_spec/add-login pass")
            if layout == "nested":
                self.assertRegex(line, "^" + re.escape(want) + r" \| changed: \d+$")
            else:
                self.assertEqual(line, want)

    def test_changed_count_in_git(self):
        ws, root, _ = self.fixture("nested")
        subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True, capture_output=True)
        self.assertTrue(journal.entry_line(ws, "x", NOW).endswith(" | changed: 0"))
        for name in ("a.txt", "b.txt"):
            with open(os.path.join(root, name), "w") as handle:
                handle.write("x\n")
        line = journal.entry_line(ws, "SessionEnd", NOW)
        self.assertTrue(line.endswith(" | changed: 2"), line)

    def test_changed_left_out_outside_git(self):
        ws, _, _ = self.fixture("root")
        self.assertNotIn("changed:", journal.entry_line(ws, "SessionEnd", NOW))

    def test_new_file_has_heading(self):
        for layout in LAYOUTS:
            ws, _, _ = self.fixture(layout)
            path = journal.append(ws, "- 14:05 manual", NOW)
            self.assertEqual(path, journal_path(ws))
            self.assertEqual(read(path), "# Journal 2026-12-13\n\n- 14:05 manual\n")

    def test_second_append_keeps_first_entry_bytes(self):
        for layout in LAYOUTS:
            ws, _, _ = self.fixture(layout)
            path = journal.append(ws, "- 14:05 first", NOW)
            with open(path, "rb") as handle:
                before = handle.read()
            journal.append(ws, "- 14:06 second", NOW)
            with open(path, "rb") as handle:
                after = handle.read()
            self.assertTrue(after.startswith(before))
            self.assertEqual(after[len(before):], b"- 14:06 second\n")

    def test_concurrent_appends_to_a_fresh_day(self):
        ws, _, _ = self.fixture()
        command = [sys.executable, "-I", os.path.join(PLUGIN, "bin", "ws"), "journal", "--next"]
        processes = [subprocess.Popen(command + ["entry %d" % i], cwd=ws,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                     for i in range(20)]
        for process in processes:
            self.assertEqual(process.wait(timeout=30), 0)
        self.assertEqual(sorted(entries(ws)), sorted("  next: entry %d" % i for i in range(20)))

    def test_short_write_raises(self):
        ws, _, _ = self.fixture()
        with mock.patch.object(journal.os, "write", return_value=1):
            with self.assertRaises(OSError):
                journal.append(ws, "- 14:05 manual", NOW)

    def test_write_failure_on_next_and_hook_paths(self):
        for layout in LAYOUTS:
            ws, _, sub = self.fixture(layout)
            with open(os.path.join(ws, "_meta", "journal"), "w") as handle:
                handle.write("not a folder\n")
            for cwd in (ws, sub):
                result = run_ws(["journal", "--next", "x"], cwd=cwd)
                self.assertEqual((result.returncode, result.stdout), (1, ""), layout)
                self.assertRegex(result.stderr,
                                 r"^The journal was not written\. Why: .+\. Next: ws doctor\n$")
                result = run_ws(["journal"], cwd=cwd, stdin='{"hook_event_name": "SessionEnd"}')
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_invalid_event_names_become_manual(self):
        ws, _, _ = self.fixture()
        names = ("Session\nEnd", "Session\rEnd", "Session" + chr(0x2028) + "End", chr(0xDC80), "", 5,
                 "SessionEnd" + chr(0x2028), "SessionEnd" + chr(0x85), "SessionEnd" + chr(0x0B),
                 "Session End", "A" * 41)
        for name in names:
            result = run_ws(["journal"], cwd=ws,
                            stdin=json.dumps({"hook_event_name": name}))
            self.assertEqual((result.returncode, result.stderr), (0, ""), repr(name))
            self.assertRegex(entries(ws)[-1], r"^- \d\d:\d\d manual \| runs: ", repr(name))
        self.assertEqual(len(entries(ws)), len(names))

    def test_identifier_event_names_are_kept(self):
        ws, _, _ = self.fixture()
        for name in ("SessionEnd", "PreCompact", "A" * 40):
            result = run_ws(["journal"], cwd=ws, stdin=json.dumps({"hook_event_name": name}))
            self.assertEqual((result.returncode, result.stderr), (0, ""), name)
            self.assertIn(" %s | runs: " % name, entries(ws)[-1])

    def test_next_does_not_read_stdin(self):
        ws, _, _ = self.fixture()
        process = subprocess.Popen(
            [sys.executable, "-I", os.path.join(PLUGIN, "bin", "ws"), "journal", "--next",
             "write\nthe plan"],
            cwd=ws, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            process.wait(timeout=5)
            err = process.stderr.read()
        finally:
            process.stdin.close()
            process.stdout.close()
            process.stderr.close()
            if process.poll() is None:
                process.kill()
                process.wait()
        self.assertEqual(process.returncode, 0, err)
        self.assertEqual(entries(ws)[-1], "  next: write the plan")

    def test_event_from_stdin_json(self):
        ws, _, _ = self.fixture()
        result = run_ws(["journal"], cwd=ws, stdin='{"hook_event_name": "PreCompact"}')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertRegex(entries(ws)[-1], r"^- \d\d:\d\d PreCompact \| runs: ")

    def test_manual_without_json(self):
        ws, _, _ = self.fixture()
        for stdin in ("", "not json"):
            result = run_ws(["journal"], cwd=ws, stdin=stdin)
            self.assertEqual(result.returncode, 0)
            self.assertRegex(entries(ws)[-1], r"^- \d\d:\d\d manual \| runs: ")

    def test_last_entry_and_last_next(self):
        ws, _, _ = self.fixture()
        self.assertEqual((journal.last_entry(ws), journal.last_next(ws)), ([], ""))
        write_journal(ws, YESTERDAY, "# Journal 2026-12-12\n\n- 09:00 SessionEnd\n"
                      "  next: old plan\n", 1000)
        write_journal(ws, TODAY, "# Journal 2026-12-13\n\n- 10:00 SessionEnd\n"
                      "  next: write the plan\n- 11:00 PreCompact\n", 2000)
        self.assertEqual(journal.last_entry(ws), ["- 11:00 PreCompact"])
        self.assertEqual(journal.last_next(ws), "write the plan")
        journal.append(ws, "  next: ship it", NOW)
        self.assertEqual(journal.last_entry(ws), ["- 11:00 PreCompact", "  next: ship it"])
        self.assertEqual(journal.last_next(ws), "ship it")

    def test_paths_in_entry_are_not_markdown_links(self):
        ws, _, _ = self.fixture()
        line = journal.entry_line(ws, "SessionEnd", NOW)
        for mark in ("[", "](", "<", os.sep + "stages"):
            self.assertNotIn(mark, line)

    def test_entry_lists_only_verdicts_since_the_last_summary(self):
        ws, _, _ = self.fixture()
        old = os.path.join(make_run(ws, "01_spec", "add-login"), "check.md")
        set_mtime(old, 1000)
        write_journal(ws, YESTERDAY, "# Journal 2026-12-12\n\n- 09:00 SessionEnd\n", 2000)
        set_mtime(write_journal(ws, journal.MARKER, "", 2000), 2000)
        new = os.path.join(make_run(ws, "01_spec", "rate-limit", "fail: too vague"), "check.md")
        set_mtime(new, 3000)
        write_journal(ws, TODAY, "# Journal 2026-12-13\n\n  next: later\n", 4000)  # a --next note
        line = journal.entry_line(ws, "SessionEnd", NOW)
        self.assertIn(" | verdicts: 01_spec/rate-limit fail", line)
        self.assertNotIn("add-login pass", line)

    def test_next_note_does_not_hide_the_sessions_verdicts(self):
        for layout in LAYOUTS:
            ws, _, sub = make_workspace(layout)
            make_run(ws, "01_spec", "teaser")
            with open(os.path.join(ws, "stages", "01_spec", "output", "teaser", "a.md"), "w") as handle:
                handle.write("work\n")
            self.assertEqual(run_ws(["journal"], cwd=sub, stdin='{"hook_event_name": "SessionEnd"}')
                             .returncode, 0)  # an earlier session: sets the cut-off
            result = run_ws_as_owner(["check", "01", "teaser", "--pass", "looks right"], cwd=sub)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(run_ws(["journal", "--next", "x"], cwd=sub).returncode, 0)
            result = run_ws(["journal"], cwd=sub, stdin='{"hook_event_name": "SessionEnd"}')
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
            self.assertIn(" | verdicts: 01_spec/teaser pass", entries(ws)[-1], layout)
            again = run_ws(["journal"], cwd=sub, stdin='{"hook_event_name": "SessionEnd"}')
            self.assertEqual(again.returncode, 0)
            self.assertIn(" | verdicts: none", entries(ws)[-1], layout)

    def test_readers_take_only_day_files(self):
        ws, _, _ = self.fixture()
        write_journal(ws, TODAY, "# Journal 2026-12-13\n\n- 10:00 SessionEnd\n  next: the plan\n", 2000)
        write_journal(ws, "notes.md", "# Notes\n\n- 23:00 not an entry\n  next: not this\n", 3000)
        write_journal(ws, "2026-12-14.md.bak", "- 23:30 nor this\n  next: nor this\n", 3000)
        self.assertEqual(journal.last_entry(ws), ["- 10:00 SessionEnd", "  next: the plan"])
        self.assertEqual(journal.last_next(ws), "the plan")

    def test_run_takes_the_time_it_is_given(self):
        import io

        ws, _, _ = self.fixture()
        self.assertEqual(journal.run(ws, io.StringIO(""), "later", NOW), 0)
        self.assertEqual(read(journal_path(ws)), "# Journal 2026-12-13\n\n  next: later\n")

    def test_deeply_nested_hook_input_is_silent(self):
        ws, _, sub = self.fixture()
        result = run_ws(["journal"], cwd=sub, stdin="[" * 100000)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_first_entry_ever_lists_every_verdict(self):
        ws, _, _ = self.fixture()
        make_run(ws, "01_spec", "rate-limit", "fail: too vague")
        make_run(ws, "02_plan", "add-login", "pass")
        line = journal.entry_line(ws, "SessionEnd", NOW)
        self.assertIn(" | runs: rate-limit@01_spec | verdicts: 01_spec/add-login pass,"
                      " 01_spec/rate-limit fail, 02_plan/add-login pass", line)

    def test_unnamed_run_prints_as_dash(self):
        ws, _, _ = make_workspace("root", run_folders=False)
        output = os.path.join(ws, "stages", "01_spec", "output")
        os.makedirs(output)
        with open(os.path.join(output, "check.md"), "w") as handle:
            handle.write("pass\n")
        self.assertEqual(journal.entry_line(ws, "manual", NOW),
                         "- 14:05 manual | runs: -@02_plan | verdicts: 01_spec/- pass")

    def test_empty_parts_say_none(self):
        ws, _, _ = make_workspace("root")
        self.assertEqual(journal.entry_line(ws, "manual", NOW),
                         "- 14:05 manual | runs: none | verdicts: none")

    def test_broken_config_still_journals(self):
        ws, _, sub = self.fixture()
        with open(os.path.join(ws, "_meta", "workspace.json"), "w") as handle:
            handle.write("{broken")
        result = run_ws(["journal"], cwd=sub)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(entries(ws)), 1)

    def test_journal_both_layouts_and_subfolder(self):
        for layout in LAYOUTS:
            for where in ("ws", "sub"):
                ws, _, sub = self.fixture(layout)
                cwd = ws if where == "ws" else sub
                result = run_ws(["journal"], cwd=cwd, stdin='{"hook_event_name": "SessionEnd"}')
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""),
                                 (layout, where))
                result = run_ws(["journal", "--next", "write the plan"], cwd=cwd)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""),
                                 (layout, where))
                lines = entries(ws)
                self.assertEqual(len(lines), 2, (layout, where))
                self.assertRegex(lines[0], r"^- \d\d:\d\d SessionEnd \| ", (layout, where))
                self.assertEqual(lines[1], "  next: write the plan", (layout, where))

    def test_hook_wrapper_appends_session_end(self):
        hook = os.path.join(PLUGIN, "bin", "ws-hook")
        cmd = [sys.executable, "-I", "-B", hook] if os.name == "nt" else [hook]
        env = dict(os.environ, PATH=os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
        for layout, where in [(l, w) for l in LAYOUTS for w in ("ws", "sub")]:
            ws, _, sub = self.fixture(layout)
            r = subprocess.run(cmd + ["journal"], cwd=ws if where == "ws" else sub, capture_output=True, text=True, env=env,
                               input='{"hook_event_name": "SessionEnd"}')
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""), layout)
            found = [l for l in entries(ws) if l.startswith("- ")]
            self.assertEqual(len(found), 1, layout)
            self.assertIn(" SessionEnd | ", found[0])

    def test_outside_a_workspace(self):
        tmp = make_tmp()
        result = run_ws(["journal"], cwd=tmp, stdin='{"hook_event_name": "SessionEnd"}')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        result = run_ws(["journal", "--next", "x"], cwd=tmp)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("No workspace here. Why: no _meta/workspace.json at or above ", result.stderr)
        self.assertTrue(result.stderr.endswith(". Next: /werk:new\n"))



class NowAfterJournalTest(TmpCase):
    """ws journal rebuilds NOW.md after its entry; NOW.md never counts as a change."""

    def assert_now_is_built(self, ws):
        with open(os.path.join(ws, "NOW.md"), "rb") as handle:
            self.assertEqual(handle.read(), brief.build_now(ws).encode("utf-8"))

    def test_now_md_after_next_and_hook_entry(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _, sub = make_workspace(layout)
                make_run(ws, "01_spec", "add-login", "fail: too short")
                result = run_ws(["journal", "--next", "write the plan"], cwd=sub)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                self.assert_now_is_built(ws)
                self.assertIn("write the plan", read(os.path.join(ws, "NOW.md")))
                make_run(ws, "02_plan", "add-login")
                result = run_ws(["journal"], cwd=sub, stdin='{"hook_event_name": "SessionEnd"}')
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                self.assert_now_is_built(ws)

    def test_hook_wrapper_rebuilds_now_md(self):
        hook = os.path.join(PLUGIN, "bin", "ws-hook")
        cmd = [sys.executable, "-I", "-B", hook] if os.name == "nt" else [hook]
        env = dict(os.environ, PATH=os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
        for layout in LAYOUTS:
            for blocked in (False, True):
                with self.subTest(layout=layout, blocked=blocked):
                    ws, _, sub = make_workspace(layout)
                    make_run(ws, "01_spec", "add-login", "fail: too short")
                    if blocked:
                        os.makedirs(os.path.join(ws, "NOW.md"))
                    r = subprocess.run(cmd + ["journal"], cwd=sub, capture_output=True, text=True,
                                       env=env, input='{"hook_event_name": "SessionEnd"}')
                    self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
                    self.assertEqual(len([l for l in entries(ws) if l.startswith("- ")]), 1)
                    if not blocked:
                        self.assert_now_is_built(ws)

    def test_now_md_folder_keeps_output_exactly(self):
        for layout in LAYOUTS:
            for args, stdin in ((["--next", "x"], ""), ([], '{"hook_event_name": "SessionEnd"}')):
                with self.subTest(layout=layout, args=args):
                    ws, _, _ = make_workspace(layout)
                    os.makedirs(os.path.join(ws, "NOW.md"))
                    result = run_ws(["journal"] + args, cwd=ws, stdin=stdin)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                    self.assertEqual(len(entries(ws)), 1)

    def test_now_md_is_never_a_change(self):
        # nested, the workspace tracked and only the journal ignored: NOW.md would show in git status
        ws, root, _ = make_workspace("nested")
        make_run(ws, "01_spec", "add-login", "pass")
        with open(os.path.join(root, ".gitignore"), "w") as handle:
            handle.write("/werk/_meta/journal/\n")
        subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "ws"], cwd=root,
                       check=True, capture_output=True)
        before = run_ws(["brief"], cwd=ws).stdout
        os.remove(os.path.join(ws, "NOW.md"))
        changed = []
        for _ in range(2):
            result = run_ws(["journal"], cwd=ws, stdin='{"hook_event_name": "SessionEnd"}')
            self.assertEqual(result.returncode, 0)
            self.assertTrue(os.path.isfile(os.path.join(ws, "NOW.md")))
            changed.append(re.search(r"changed: (\d+)", entries(ws)[-1]).group(1))
        self.assertEqual(changed, ["0", "0"])
        after = run_ws(["brief"], cwd=ws).stdout
        self.assertEqual(before.split("## Last session")[0], after.split("## Last session")[0])
        self.assertEqual(journal._changed_count(ws), 0)

    def test_failed_append_leaves_now_md_alone(self):
        ws, _, _ = make_workspace("root")
        with mock.patch.object(journal, "append", side_effect=OSError("disk full")), \
                mock.patch("werk.brief.refresh_now") as refresh:
            self.assertEqual(journal.run(ws, io.StringIO('{"hook_event_name": "SessionEnd"}'), None, NOW), 0)
        refresh.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(ws, "NOW.md")))

    def test_failed_mark_summary_still_refreshes(self):
        ws, _, _ = make_workspace("root")
        with mock.patch.object(journal, "mark_summary", side_effect=OSError("read-only")):
            self.assertEqual(journal.run(ws, io.StringIO('{"hook_event_name": "SessionEnd"}'), None, NOW), 0)
        self.assert_now_is_built(ws)

    def test_changed_count_covers_the_whole_repository(self):
        # the workspace is a subfolder of a larger repository: a sibling change still counts
        ws, _, _ = make_workspace("root")
        repo = os.path.dirname(ws)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        with open(os.path.join(repo, "sibling.txt"), "w") as handle:
            handle.write("x\n")
        with open(os.path.join(ws, "NOW.md"), "w") as handle:
            handle.write("# NOW\n")
        status = subprocess.run(["git", "status", "--short"], cwd=ws, capture_output=True, text=True).stdout
        self.assertIn("sibling.txt", status)
        self.assertEqual(journal._changed_count(ws), len(status.splitlines()))

    def test_refresh_runs_under_the_workspace_lock(self):
        ws, _, _ = make_workspace("root")
        held = []
        real = journal.paths.locked

        @contextlib.contextmanager
        def tracking(folder, required=False):
            with real(folder, required):
                held.append(folder)
                yield
                held.pop()

        seen = []
        with mock.patch.object(journal.paths, "locked", tracking), \
                mock.patch("werk.brief.write_now", side_effect=lambda w, now=None: seen.append(list(held))):
            journal.run(ws, io.StringIO(""), "next thing", NOW)
        self.assertEqual(seen, [[ws]])


if __name__ == "__main__":
    unittest.main()
