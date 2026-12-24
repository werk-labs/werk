"""The software kit's five check scripts, each run as ws check runs it."""
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from helpers import LAYOUTS, PLUGIN, TmpCase, make_tmp

from werk import paths

CHECKS = os.path.join(PLUGIN, "kits", "software", "checks")
RUN = "add login"
URL = "https://github.com/acme/shop/pull/12"
SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
REVIEW = "Matches spec: yes\nCommit: %s\n\nRisky: none\n" % SHA
FENCE = "```"


def workspace(layout="root", mark=".git"):
    """A workspace folder; nested is named werk inside a repository holding mark. Returns its path."""
    base = os.path.realpath(make_tmp())
    if layout == "root":
        ws = os.path.join(base, "ws one")
    else:
        repo = os.path.join(base, "repo two")
        os.makedirs(repo)
        if mark == ".git":
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        else:
            put(repo, mark, "{}\n")
        ws = os.path.join(repo, "werk")
    os.makedirs(os.path.join(ws, "_shared"))
    return ws


def run_folder(ws, stage):
    folder = os.path.join(ws, "stages", stage, "output", RUN)
    os.makedirs(folder, exist_ok=True)
    return folder


def put(folder, name, text):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
        handle.write(text)


def run_check(stage, ws, folder, path=None):
    """(exit code, fact line, verdict line, all output): the last two printed lines."""
    env = None if path is None else dict(os.environ, PATH=path)
    result = subprocess.run([sys.executable, "-I", os.path.join(CHECKS, stage + ".py"), ws, folder],
                            cwd=ws, capture_output=True, text=True, env=env)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    lines = [""] * (2 - len(lines)) + lines
    return result.returncode, lines[-2], lines[-1], result.stdout + result.stderr


def load(stage):
    spec = importlib.util.spec_from_file_location("software_check_" + stage, os.path.join(CHECKS, stage + ".py"))
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "dont_write_bytecode", True):
        spec.loader.exec_module(module)
    return module


SPEC = "# Login\n\nWhy.\n\n## Acceptance criteria\n- AC1: a person can log in\n- AC2: a wrong password is refused\n"
SPEC_FACT = "spec.md: 2 list items under ## Acceptance criteria"


class SpecCheckTest(TmpCase):
    def check(self, text):
        ws = workspace()
        folder = run_folder(ws, "01_spec")
        if text is not None:
            put(folder, "spec.md", text)
        return run_check("01_spec", ws, folder)[:3]

    def test_pass(self):
        self.assertEqual(self.check(SPEC), (0, SPEC_FACT, "spec.md: 2 acceptance criteria (AC1, AC2)"))

    def test_missing(self):
        self.assertEqual(self.check(None), (1, "spec.md: not found", "spec.md is missing"))

    def test_no_section(self):
        self.assertEqual(self.check("# Login\n- AC1: x\n"),
                         (1, "spec.md: no ## Acceptance criteria heading",
                          "spec.md has no ## Acceptance criteria section"))

    def test_no_criteria(self):
        self.assertEqual(self.check("## Acceptance criteria\n\n## Next\n- AC1: x\n"),
                         (1, "spec.md: 0 list items under ## Acceptance criteria",
                          "spec.md lists no acceptance criteria"))

    def test_repeat(self):
        self.assertEqual(self.check("## Acceptance criteria\n- AC1: a\n- AC2: b\n- AC2: c\n"),
                         (1, "spec.md: 3 list items under ## Acceptance criteria", "spec.md: AC2 appears twice"))

    def test_bad_form(self):
        self.assertEqual(self.check("## Acceptance criteria\n- AC1: a\n- the page loads\n"),
                         (1, SPEC_FACT, "spec.md: a criterion is not written as - AC<n>: <text>"))

    def test_closing_fence_with_a_tab(self):
        self.assertEqual(self.check("```\n- AC9: x\n```\t\n" + SPEC),
                         (0, SPEC_FACT, "spec.md: 2 acceptance criteria (AC1, AC2)"))

    def test_long_fence_and_indented_backticks(self):
        long_fence = SPEC + "````\n```\n- AC3: an example\n```\n````\n"
        self.assertEqual(self.check(long_fence), (0, SPEC_FACT, "spec.md: 2 acceptance criteria (AC1, AC2)"))
        self.assertEqual(self.check("    ```\n" + SPEC),
                         (0, SPEC_FACT, "spec.md: 2 acceptance criteria (AC1, AC2)"))

    def test_fenced_lines_are_not_read(self):
        text = ("%s\n## Acceptance criteria\n- AC7: x\n%s\n" % (FENCE, FENCE) + SPEC
                + "~~~\n- AC3: an example\n# not a heading\n~~~\n")
        self.assertEqual(self.check(text), (0, SPEC_FACT, "spec.md: 2 acceptance criteria (AC1, AC2)"))


PLAN = ("# Plan\n\n## Steps\n1. Add the form in `src/login.py`.\n2. Route it in `app/routes.rb`.\n"
        "3. Test in `tests/test_login.py`.\n4. Note it in `README.md`.\n")


class PlanCheckTest(TmpCase):
    def check(self, text):
        ws = workspace()
        folder = run_folder(ws, "02_plan")
        if text is not None:
            put(folder, "plan.md", text)
        return run_check("02_plan", ws, folder)[:3]

    def test_pass(self):
        self.assertEqual(self.check(PLAN), (0, "plan.md: 4 numbered steps under ## Steps",
                                            "plan.md: 4 steps, each names a file"))

    def test_missing(self):
        self.assertEqual(self.check(None), (1, "plan.md: not found", "plan.md is missing"))

    def test_no_section(self):
        self.assertEqual(self.check("# Plan\n1. `a.py`\n"),
                         (1, "plan.md: no ## Steps heading", "plan.md has no ## Steps section"))

    def test_no_steps(self):
        self.assertEqual(self.check("## Steps\nNothing yet.\n"),
                         (1, "plan.md: 0 numbered steps under ## Steps", "plan.md lists no steps"))

    def test_step_without_file(self):
        self.assertEqual(self.check("## Steps\n1. Edit `a.py`.\n2. Run `make` and tidy up.\n"),
                         (1, "plan.md: 2 numbered steps under ## Steps", "plan.md: step 2 names no file"))

    def test_indented_continuation_belongs_to_the_step(self):
        self.assertEqual(self.check("## Steps\n1. Edit the form,\n\n   then `src/form.py`.\n"),
                         (0, "plan.md: 1 numbered steps under ## Steps", "plan.md: 1 steps, each names a file"))

    def test_later_paragraph_does_not_name_a_file_for_the_step(self):
        self.assertEqual(self.check("## Steps\n1. Tidy up.\n\nSee `src/notes.py` later.\n"),
                         (1, "plan.md: 1 numbered steps under ## Steps", "plan.md: step 1 names no file"))

    def test_one_space_after_a_blank_line_ends_the_step(self):
        self.assertEqual(self.check("## Steps\n1. Tidy up.\n\n See `src/notes.py` later.\n"),
                         (1, "plan.md: 1 numbered steps under ## Steps", "plan.md: step 1 names no file"))

    def test_line_right_after_the_step_continues_it(self):
        self.assertEqual(self.check("## Steps\n1. Edit the form\nin `src/form.py`.\n"),
                         (0, "plan.md: 1 numbered steps under ## Steps", "plan.md: 1 steps, each names a file"))

    def test_closing_fence_with_a_tab(self):
        self.assertEqual(self.check("```\n1. x\n``` \t\n" + PLAN),
                         (0, "plan.md: 4 numbered steps under ## Steps", "plan.md: 4 steps, each names a file"))

    def test_long_fence_and_indented_backticks(self):
        fact, last = "plan.md: 4 numbered steps under ## Steps", "plan.md: 4 steps, each names a file"
        self.assertEqual(self.check(PLAN + "````\n```\n5. Not a step.\n````\n"),
                         (0, fact, last))
        self.assertEqual(self.check("    ```\n" + PLAN), (0, fact, last))

    def test_fenced_block_under_a_step_counts_for_the_step(self):
        text = "## Steps\n1. Add the route:\n\n   %s\n   `src/routes.py`\n\n   ## not a heading\n   %s\n" \
               "2. Edit `a.py`.\n" % (FENCE, FENCE)
        self.assertEqual(self.check(text), (0, "plan.md: 2 numbered steps under ## Steps",
                                            "plan.md: 2 steps, each names a file"))

    def test_fenced_block_outside_a_step_is_ignored(self):
        text = "## Steps\n1. Tidy up.\n\n%s\n`src/notes.py`\n2. Not a step.\n%s\n" % (FENCE, FENCE)
        self.assertEqual(self.check(text), (1, "plan.md: 1 numbered steps under ## Steps",
                                            "plan.md: step 1 names no file"))

    def test_fenced_lines_are_not_read(self):
        text = PLAN + "\n%s\n5. Not a step.\n## Steps\n%s\n" % (FENCE, FENCE)
        self.assertEqual(self.check(text), (0, "plan.md: 4 numbered steps under ## Steps",
                                            "plan.md: 4 steps, each names a file"))


def checks_md(ws, rows):
    table = "".join("| %s | `%s` |\n" % (name, command.replace("|", "\\|")) for name, command in rows)
    put(os.path.join(ws, "_shared"), "checks.md", "# Checks\n\nRun each.\n\n| Name | Command |\n|---|---|\n" + table)


class BuildCheckTest(TmpCase):
    def check(self, ws):
        return run_check("03_build", ws, run_folder(ws, "03_build"))

    def test_pass(self):
        ws = workspace()
        checks_md(ws, [("test", "true"), ("lint", "echo 'café'")])
        code, fact, last, out = self.check(ws)
        self.assertEqual((code, fact, last), (0, "ran 2 commands in %s" % ws,
                                              "_shared/checks.md: 2 commands, none failed"), out)
        self.assertIn("test: pass", out)
        self.assertIn("café", out)

    def test_missing(self):
        self.assertEqual(self.check(workspace())[:3],
                         (1, "_shared/checks.md: not found", "_shared/checks.md is missing"))

    def test_no_commands(self):
        ws = workspace()
        checks_md(ws, [])
        self.assertEqual(self.check(ws)[:3], (1, "_shared/checks.md: no rows", "_shared/checks.md lists no commands"))

    def bad_row(self, row):
        ws = workspace()
        marker = os.path.join(ws, "ran")
        put(os.path.join(ws, "_shared"), "checks.md",
            '# Checks\n\nRun each.\n\n| Name | Command |\n|---|---|\n| first | `touch "%s"` |\n%s\n' % (marker, row))
        result = self.check(ws)[:3]
        self.assertFalse(os.path.exists(marker), row)
        return result

    def test_line_not_a_row(self):
        for row in ("test: true", "| test | `a | b` |", "| test | `a ` b` |", "| test | `  ` |", "| test | `` |",
                    "| test | true |", "| test | `true` | extra |", "|  | `true` |"):
            with self.subTest(row=row):
                self.assertEqual(self.bad_row(row), (1, "_shared/checks.md: 8 lines, none run",
                                                     "_shared/checks.md line 8 is not a table row"))

    def test_build_runs_every_command_after_a_failure(self):
        ws = workspace()
        marker = os.path.join(ws, "ran")
        checks_md(ws, [("test", "exit 3"), ("lint", "exit 1"), ("last", 'touch "%s"' % marker)])
        code, fact, last, out = self.check(ws)
        self.assertEqual((code, fact, last), (1, "ran 3 commands in %s" % ws, "test failed (exit 3)"))
        self.assertIn("lint: fail (exit 1)", out)
        self.assertTrue(os.path.isfile(marker))

    def test_build_runs_in_session_root_with_space(self):
        for layout, mark in (("root", ".git"), ("nested", ".git"), ("nested", "package.json")):
            with self.subTest(layout=layout, mark=mark):
                ws = workspace(layout, mark)
                where = os.path.join(ws, "where")
                cmd = ('"%s" -c "import os; print(os.getcwd())" > "%s"' % (sys.executable, where)
                       if os.name == "nt" else 'pwd > "%s"' % where)
                checks_md(ws, [("pwd", cmd)])
                expected = ws if layout == "root" else os.path.dirname(ws)
                self.assertEqual(self.check(ws)[:2], (0, "ran 1 commands in %s" % expected))
                with open(where, encoding="utf-8") as handle:
                    self.assertEqual(os.path.realpath(handle.read().strip()), expected)
                if layout == "nested":
                    self.assertEqual(os.path.basename(expected), "repo two")

    def test_session_root_takes_a_csproj(self):
        ws = workspace("nested", "app.csproj")
        self.assertEqual(load("03_build").session_root(ws), os.path.dirname(ws))

    def test_manifests_match_werk(self):
        self.assertEqual(load("03_build").MANIFESTS, paths.MANIFESTS)


VERIFY = "| test | pass |\n\n## Evidence\n- AC1: logged in by hand\n- AC2: test_wrong_password passes\n"
BOTH = "spec criteria: AC1, AC2; evidence: AC1, AC2"


class VerifyCheckTest(TmpCase):
    def check(self, spec, verify):
        ws = workspace()
        if spec is not None:
            put(run_folder(ws, "01_spec"), "spec.md", spec)
        folder = run_folder(ws, "04_verify")
        if verify is not None:
            put(folder, "verify.md", verify)
        return run_check("04_verify", ws, folder)[:3]

    def test_pass(self):
        self.assertEqual(self.check(SPEC, VERIFY), (0, BOTH, "verify.md: evidence for 2 of 2 criteria"))

    def test_spec_missing(self):
        self.assertEqual(self.check(None, VERIFY), (1, "01_spec/%s/spec.md: not found" % RUN,
                                                    "the spec of %s is missing" % RUN))

    def test_spec_without_criteria(self):
        self.assertEqual(self.check("# Login\n", VERIFY), (1, "spec criteria: none",
                                                          "the spec of %s lists no acceptance criteria" % RUN))

    def test_missing(self):
        self.assertEqual(self.check(SPEC, None), (1, "spec criteria: AC1, AC2; verify.md: not found",
                                                  "verify.md is missing"))

    def test_no_section(self):
        self.assertEqual(self.check(SPEC, "- AC1: x\n- AC2: y\n"),
                         (1, "spec criteria: AC1, AC2; verify.md: no ## Evidence heading",
                          "verify.md has no ## Evidence section"))

    def test_criterion_without_evidence(self):
        self.assertEqual(self.check(SPEC, "## Evidence\n- AC1: x\n"),
                         (1, "spec criteria: AC1, AC2; evidence: AC1", "verify.md: AC2 has no evidence"))

    def test_criterion_not_in_spec(self):
        self.assertEqual(self.check(SPEC, VERIFY + "- AC9: extra\n"),
                         (1, BOTH + ", AC9", "verify.md: AC9 is not in the spec"))

    def test_closing_fence_with_a_tab(self):
        self.assertEqual(self.check(SPEC, "```\n- AC9: x\n```\t\n" + VERIFY),
                         (0, BOTH, "verify.md: evidence for 2 of 2 criteria"))

    def test_long_fence_and_indented_backticks(self):
        verify = "## Evidence\n- AC1: x\n````\n```\n- AC2: only an example\n````\n"
        self.assertEqual(self.check(SPEC, verify),
                         (1, "spec criteria: AC1, AC2; evidence: AC1", "verify.md: AC2 has no evidence"))
        self.assertEqual(self.check(SPEC, "    ```\n" + VERIFY),
                         (0, BOTH, "verify.md: evidence for 2 of 2 criteria"))

    def test_fenced_lines_are_not_read(self):
        verify = "## Evidence\n- AC1: x\n~~~\n- AC2: only an example\n~~~\n"
        self.assertEqual(self.check(SPEC, verify),
                         (1, "spec criteria: AC1, AC2; evidence: AC1", "verify.md: AC2 has no evidence"))


BRANCH = "feat/login"
GH_ARGS = ('if [ "$#" -ne 5 ] || [ "$1" != pr ] || [ "$2" != view ] || [ "$3" != "%s" ] \\\n'
           '   || [ "$4" != --json ] || [ "$5" != state,comments,headRefName,headRefOid,url ]; then\n'
           '  echo "fake gh: unexpected arguments: $*" >&2\n  exit 97\nfi\n' % URL)


class ShipCheckTest(TmpCase):
    def _write_gh(self, stdout_text="", stderr_text="", code=0):
        """A PATH whose first folder holds a fake gh that validates args and prints stdout/stderr."""
        folder = make_tmp()
        if os.name == "nt":
            py = os.path.join(folder, "fake_gh.py")
            with open(py, "w", encoding="utf-8") as handle:
                handle.write(
                    "import sys\n"
                    "want = ['pr', 'view', %r, '--json', 'state,comments,headRefName,headRefOid,url']\n"
                    "if sys.argv[1:] != want:\n"
                    "    sys.stderr.write('fake gh: unexpected arguments: ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                    "    sys.exit(97)\n"
                    "sys.stdout.write(%r)\n"
                    "sys.stderr.write(%r)\n"
                    "sys.exit(%d)\n" % (URL, stdout_text, stderr_text, code)
                )
            gh = os.path.join(folder, "gh.cmd")
            with open(gh, "w", encoding="utf-8", newline="\r\n") as handle:
                handle.write('@echo off\n"%s" -I "%s" %%*\n' % (sys.executable, py))
            return folder + os.pathsep + os.environ.get("PATH", "")
        os.symlink("/bin/sh", os.path.join(folder, "sh"))
        gh = os.path.join(folder, "gh")
        script = ""
        if stdout_text:
            script += "cat <<'EOF'\n%s\nEOF\n" % stdout_text.rstrip("\n")
        if stderr_text:
            for line in stderr_text.splitlines():
                script += "echo '%s' >&2\n" % line.replace("'", "'\\''")
        if code:
            script += "exit %d\n" % code
        with open(gh, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\n" + GH_ARGS + script)
        os.chmod(gh, 0o755)
        return folder + os.pathsep + os.environ.get("PATH", "")

    def gh_answers(self, data):
        return self._write_gh(stdout_text=json.dumps(data) + "\n")

    def gh_prints(self, state, bodies, head=BRANCH, sha=SHA, url=URL):
        data = {"state": state, "comments": [{"body": body} for body in bodies],
                "headRefName": head, "url": url}
        if sha is not None:
            data["headRefOid"] = sha
        return self.gh_answers(data)

    def _init_repo(self, layout="root", detached=False, remote="https://github.com/acme/shop.git"):
        ws = workspace(layout)
        root = ws if layout == "root" else os.path.dirname(ws)
        for args in (["init", "-q"], ["symbolic-ref", "HEAD", "refs/heads/" + BRANCH],
                     ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty",
                      "-m", "start"]) + ((["checkout", "-q", "--detach"],) if detached else ()):
            subprocess.run(["git"] + args, cwd=root, check=True, capture_output=True)
        if remote:
            subprocess.run(["git", "remote", "add", "origin", remote], cwd=root, check=True, capture_output=True)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                             text=True).stdout.strip()
        return ws, root, sha

    def _run_ship(self, ws, path, ship="Pull request: %s\n" % URL):
        folder = run_folder(ws, "05_ship")
        if ship is not None:
            put(folder, "ship.md", ship)
        return run_check("05_ship", ws, folder, path)[:3]

    def check(self, path, ship="Pull request: %s\n" % URL, layout="root", detached=False):
        """Run the check in a workspace whose repository has one commit on BRANCH."""
        ws, _, _ = self._init_repo(layout, detached)
        return self._run_ship(ws, path, ship)

    def _review(self, sha, label="Reviewed commit", risky="Risky: none"):
        return "Matches spec: yes\n%s: %s\n\n%s\n" % (label, sha, risky)

    def test_ship_is_for_this_branch_in_both_layouts(self):
        fact = URL + ": OPEN, 1 comments, 1 review comments"
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _, sha = self._init_repo(layout)
                self.assertEqual(self._run_ship(ws, self.gh_prints("OPEN", [self._review(sha)], sha=sha)),
                                 (0, fact, "pull request open, review comment found"))
                self.assertEqual(self._run_ship(ws, self.gh_prints("OPEN", [self._review(sha)], head="other", sha=sha)),
                                 (4, fact, "the pull request is for branch other, this is branch %s" % BRANCH))

    def test_ship_on_a_detached_head_is_a_person_check(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _, sha = self._init_repo(layout, detached=True)
                self.assertEqual(self._run_ship(ws, self.gh_prints("OPEN", [self._review(sha)], sha=sha))[2],
                                 "the pull request is for branch %s, this is branch HEAD" % BRANCH)

    def test_ship_without_head_ref_name_is_a_person_check(self):
        ws, _, sha = self._init_repo()
        review = self._review(sha)
        for data in ({"state": "OPEN", "comments": [{"body": review}], "headRefOid": sha, "url": URL},
                     {"state": "OPEN", "comments": [{"body": review}], "headRefName": "", "headRefOid": sha, "url": URL},
                     {"state": "OPEN", "comments": [{"body": review}], "headRefName": 7, "headRefOid": sha, "url": URL}):
            with self.subTest(data=data):
                self.assertEqual(self._run_ship(ws, self.gh_answers(data)),
                                 (4, URL + ": OPEN, 1 comments, 1 review comments",
                                  "the pull request is for branch unknown, this is branch %s" % BRANCH))

    def test_no_link_fails(self):
        for ship, fact in (("Opened it.\n", "ship.md: no pull request link"),
                           ("See %sabc\n" % URL, "ship.md: no pull request link"),
                           ("See %s/files\n" % URL, "ship.md: no pull request link"),
                           ("See %s.34\n" % URL, "ship.md: no pull request link"),
                           ("See %s.\n" % URL[:-2] + "12x", "ship.md: no pull request link"),
                           (None, "ship.md: not found")):
            with self.subTest(ship=ship):
                self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW]), ship),
                                 (1, fact, "ship.md names no pull request link"))

    def test_link_at_sentence_end_is_read(self):
        for ship in ("Opened (%s).\n" % URL, "Opened %s." % URL, "Opened %s. Done.\n" % URL, "[%s]" % URL,
                     "<%s>" % URL, "`%s`" % URL, '"%s"' % URL, "'%s'" % URL, "%s, then %s;" % (URL, URL), URL):
            with self.subTest(ship=ship):
                ws, _, sha = self._init_repo()
                self.assertEqual(self._run_ship(ws, self.gh_prints("OPEN", [self._review(sha)], sha=sha), ship)[0], 0)

    def test_ship_merged_with_review_passes(self):
        ws, _, sha = self._init_repo()
        self.assertEqual(self._run_ship(ws, self.gh_prints("MERGED", ["lgtm", self._review(sha)], sha=sha)),
                         (0, URL + ": MERGED, 2 comments, 1 review comments",
                          "pull request merged, review comment found"))

    def test_ship_open_with_review_passes(self):
        ws, _, sha = self._init_repo()
        self.assertEqual(self._run_ship(ws, self.gh_prints("OPEN", [self._review(sha)], sha=sha)),
                         (0, URL + ": OPEN, 1 comments, 1 review comments", "pull request open, review comment found"))

    def test_ship_risky_two_items_fails(self):
        ws, _, sha = self._init_repo()
        self.assertEqual(self._run_ship(ws, self.gh_prints("OPEN", ["Commit: %s\n\nRisky: 2 items  \n\n" % sha], sha=sha)),
                         (1, URL + ": OPEN, 1 comments, 1 review comments",
                          "the review reports risky items; an owner pass is needed"))

    def test_ship_open_without_review_fails(self):
        ws, _, sha = self._init_repo()
        for body in ("Risky: none, I think", "Matches\n    Risky: none\n"):
            with self.subTest(body=body):
                self.assertEqual(self._run_ship(ws, self.gh_prints("OPEN", [body], sha=sha)),
                                 (1, URL + ": OPEN, 1 comments, 0 review comments",
                                  "the pull request has no review comment"))

    def test_ship_merged_without_review_fails(self):
        ws, _, sha = self._init_repo()
        self.assertEqual(self._run_ship(ws, self.gh_prints("MERGED", [], sha=sha)),
                         (1, URL + ": MERGED, 0 comments, 0 review comments", "the pull request has no review comment"))

    def test_ship_closed_fails(self):
        ws, _, sha = self._init_repo()
        self.assertEqual(self._run_ship(ws, self.gh_prints("CLOSED", [self._review(sha)], sha=sha)),
                         (1, URL + ": CLOSED, 1 comments, 1 review comments",
                          "the pull request was closed without a merge"))

    def test_ship_without_gh_is_a_person_check(self):
        folder = make_tmp()
        if os.name != "nt":
            os.symlink("/bin/sh", os.path.join(folder, "sh"))
        self.assertEqual(self.check(folder), (4, "ship.md: %s; gh: not on PATH" % URL,
                                              "gh is missing: open %s and decide" % URL))

    def test_ship_gh_fails_is_a_person_check(self):
        path = self._write_gh(stderr_text="not logged in\nrun gh auth login\n", code=1)
        self.assertEqual(self.check(path), (4, "ship.md: %s; gh: no answer" % URL,
                                            "gh could not read %s: not logged in" % URL))

    def test_ship_gh_prints_non_json_is_a_person_check(self):
        self.assertEqual(self.check(self._write_gh(stdout_text="<html>oops\n")),
                         (4, "ship.md: %s; gh: no answer" % URL, "gh could not read %s: unexpected answer" % URL))

    def test_ship_gh_answer_of_wrong_shape_is_a_person_check(self):
        for data in ({"state": "OPEN"}, {"state": "OPEN", "comments": [{}]}, {"state": "OPEN", "comments": [""]},
                     {"state": "OPEN", "comments": {}}, {"state": "DRAFT", "comments": []}, [],
                     {"state": "OPEN", "comments": [{"body": 3}]}, {"state": [], "comments": []}):
            with self.subTest(data=data):
                self.assertEqual(self.check(self.gh_answers(data)),
                                 (4, "ship.md: %s; gh: no answer" % URL,
                                  "gh could not read %s: unexpected answer" % URL))


OLD_SHA = "deadbeef00112233445566778899aabbccddeeff"
GL_URL = "https://gitlab.com/acme/shop/-/merge_requests/12"


class ShipW1W2Test(TmpCase):
    def _repo(self, branch=BRANCH, commit_on_default=True, remote=None, with_origin_head=False):
        ws = workspace("nested")
        root = os.path.dirname(ws)
        for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@example.com"],
                     ["switch", "-q", "-c", "main"], ["commit", "-q", "--allow-empty", "-m", "base"]):
            subprocess.run(["git"] + args, cwd=root, check=True, capture_output=True)
        if branch != "main":
            subprocess.run(["git", "switch", "-q", "-c", branch], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "feature"], cwd=root, check=True,
                       capture_output=True)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                             text=True).stdout.strip()
        if commit_on_default and branch != "main":
            subprocess.run(["git", "switch", "-q", "main"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "merge", "-q", "--ff-only", branch], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "switch", "-q", branch], cwd=root, check=True, capture_output=True)
        if remote is not None:
            subprocess.run(["git", "remote", "add", "origin", remote], cwd=root, check=True, capture_output=True)
            if with_origin_head:
                subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "refs/heads/main"],
                               cwd=root, check=True, capture_output=True)
                subprocess.run(["git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"],
                               cwd=root, check=True, capture_output=True)
        return ws, root, sha

    def _review(self, sha, label="Reviewed commit", risky="Risky: none"):
        return "Matches spec: yes\n%s: %s\n\n%s\n" % (label, sha, risky)

    def _fake_cli(self, name, script_body):
        folder = make_tmp()
        if os.name == "nt":
            py = os.path.join(folder, "fake_%s.py" % name)
            with open(py, "w", encoding="utf-8") as handle:
                handle.write(script_body)
            cmd = os.path.join(folder, name + ".cmd")
            with open(cmd, "w", encoding="utf-8", newline="\r\n") as handle:
                handle.write('@echo off\n"%s" -I "%s" %%*\n' % (sys.executable, py))
        else:
            os.symlink("/bin/sh", os.path.join(folder, "sh"))
            path = os.path.join(folder, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("#!%s -I\n%s" % (sys.executable, script_body))
            os.chmod(path, 0o755)
        return folder + os.pathsep + os.environ.get("PATH", "")

    def _fake_gh(self, data):
        return self._fake_cli("gh", (
            "import json, sys\n"
            "print(json.dumps(%r))\n" % data
        ))

    def _fake_glab(self, mr, notes_pages):
        if notes_pages and isinstance(notes_pages[0], dict):
            pages = {1: notes_pages}
        elif isinstance(notes_pages, list):
            pages = {i + 1: page for i, page in enumerate(notes_pages)}
        else:
            pages = notes_pages
        return self._fake_cli("glab", (
            "import json, re, sys\n"
            "args = sys.argv[1:]\n"
            "mr = %r\n"
            "pages = %r\n"
            "if args[:3] == ['api', '--hostname', 'gitlab.com'] and len(args) == 4:\n"
            "    endpoint = args[3]\n"
            "    if endpoint.endswith('/merge_requests/12'):\n"
            "        print(json.dumps(mr)); sys.exit(0)\n"
            "    if '/merge_requests/12/notes' in endpoint:\n"
            "        m = re.search(r'[?&]page=([0-9]+)', endpoint)\n"
            "        page = int(m.group(1)) if m else 1\n"
            "        print(json.dumps(pages.get(page, []))); sys.exit(0)\n"
            "sys.stderr.write('unexpected args: ' + ' '.join(args) + '\\n')\n"
            "sys.exit(97)\n" % (mr, pages)
        ))

    def _run_ship_mocked(self, ws, ship, cli_name, handler):
        import contextlib
        import importlib.util
        import io
        import shutil as _shutil

        folder = run_folder(ws, "05_ship")
        put(folder, "ship.md", ship)
        script_path = os.path.join(PLUGIN, "kits", "software", "checks", "05_ship.py")
        spec = importlib.util.spec_from_file_location("ship_check_mocked", script_path)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(module)
        real_run = subprocess.run
        real_which = _shutil.which

        def fake_which(name, *args, **kwargs):
            if name == cli_name:
                return "/fake/" + cli_name
            return real_which(name, *args, **kwargs)

        def fake_run(cmd, *args, **kwargs):
            if cmd and cmd[0] == "/fake/" + cli_name:
                rc, stdout, stderr = handler(cmd[1:])
                return subprocess.CompletedProcess(cmd, rc, stdout, stderr)
            return real_run(cmd, *args, **kwargs)

        out = io.StringIO()
        with mock.patch.object(_shutil, "which", side_effect=fake_which), \
                mock.patch.object(subprocess, "run", side_effect=fake_run), \
                mock.patch.object(sys, "argv", [script_path, ws, folder]), \
                contextlib.redirect_stdout(out):
            code = module.main()
        lines = [line.strip() for line in out.getvalue().splitlines() if line.strip()]
        return code, (lines[0] if lines else ""), (lines[-1] if lines else "")

    def _glab_handler(self, mr, notes_pages):
        import json
        import re

        if notes_pages and isinstance(notes_pages[0], dict):
            pages = {1: notes_pages}
        elif isinstance(notes_pages, list):
            pages = {i + 1: page for i, page in enumerate(notes_pages)}
        else:
            pages = notes_pages

        def handle(args):
            if args[:3] == ["api", "--hostname", "gitlab.com"] and len(args) == 4:
                endpoint = args[3]
                if endpoint.endswith("/merge_requests/12"):
                    return 0, json.dumps(mr), ""
                if "/merge_requests/12/notes" in endpoint:
                    m = re.search(r"[?&]page=([0-9]+)", endpoint)
                    page = int(m.group(1)) if m else 1
                    return 0, json.dumps(pages.get(page, [])), ""
            return 97, "", "unexpected args: " + " ".join(args)

        return handle

    def _run_ship(self, ws, ship, path=None):
        folder = run_folder(ws, "05_ship")
        put(folder, "ship.md", ship)
        return run_check("05_ship", ws, folder, path)[:3]

    def test_gitlab_mr_passes_with_matching_review(self):
        ws, _, sha = self._repo(remote="https://gitlab.com/acme/shop.git")
        mr = {"state": "opened", "source_branch": BRANCH, "sha": sha, "web_url": GL_URL}
        notes = [{"id": 1, "body": self._review(sha), "system": False}]
        code, fact, msg = self._run_ship_mocked(ws, "Merge request: %s\n" % GL_URL, "glab",
                                                self._glab_handler(mr, notes))
        self.assertEqual(code, 0, fact + " / " + msg)
        self.assertIn(GL_URL, fact)

    def test_gitlab_mr_without_glab_is_person_check(self):
        ws, _, _ = self._repo(remote="https://gitlab.com/acme/shop.git")
        folder = make_tmp()
        if os.name != "nt":
            os.symlink("/bin/sh", os.path.join(folder, "sh"))
        code, _, msg = self._run_ship(ws, "Merge request: %s\n" % GL_URL, folder)
        self.assertEqual(code, 4, msg)
        self.assertIn("glab", msg)

    def test_gitlab_review_on_second_page_passes(self):
        ws, _, sha = self._repo(remote="https://gitlab.com/acme/shop.git")
        mr = {"state": "opened", "source_branch": BRANCH, "sha": sha, "web_url": GL_URL}
        page1 = [{"id": i, "body": "comment %d" % i, "system": False} for i in range(1, 101)]
        page2 = [{"id": 101, "body": self._review(sha), "system": False}]
        code, fact, msg = self._run_ship_mocked(ws, "Merge request: %s\n" % GL_URL, "glab",
                                                self._glab_handler(mr, [page1, page2]))
        self.assertEqual(code, 0, fact + " / " + msg)

    def test_gitlab_risky_review_on_second_page_overrides_clean_on_first(self):
        ws, _, sha = self._repo(remote="https://gitlab.com/acme/shop.git")
        mr = {"state": "opened", "source_branch": BRANCH, "sha": sha, "web_url": GL_URL}
        page1 = ([{"id": 1, "body": self._review(sha), "system": False}]
                 + [{"id": i, "body": "note %d" % i, "system": False} for i in range(2, 101)])
        page2 = [{"id": 101, "body": self._review(sha, risky="Risky: 1 item"), "system": False}]
        code, fact, msg = self._run_ship_mocked(ws, "Merge request: %s\n" % GL_URL, "glab",
                                                self._glab_handler(mr, [page1, page2]))
        self.assertEqual(code, 1, fact + " / " + msg)

    def test_gitlab_malformed_state_and_notes_is_person_check(self):
        import json

        ws, _, sha = self._repo(remote="https://gitlab.com/acme/shop.git")
        for bad_mr in ({"state": [], "source_branch": BRANCH, "sha": sha},
                       {"state": {}, "source_branch": BRANCH, "sha": sha},
                       {"state": None, "source_branch": BRANCH, "sha": sha},
                       {"state": 123, "source_branch": BRANCH, "sha": sha}):
            with self.subTest(bad_mr=bad_mr):
                code, _, msg = self._run_ship_mocked(ws, "Merge request: %s\n" % GL_URL, "glab",
                                                     self._glab_handler(bad_mr, []))
                self.assertEqual(code, 4, msg)
                self.assertIn("unexpected answer", msg)
        good_mr = {"state": "opened", "source_branch": BRANCH, "sha": sha, "web_url": GL_URL}
        for bad_notes in ([{"id": [], "body": self._review(sha), "system": False}],):
            with self.subTest(bad_notes=bad_notes):
                code, _, msg = self._run_ship_mocked(ws, "Merge request: %s\n" % GL_URL, "glab",
                                                     self._glab_handler(good_mr, bad_notes))
                self.assertEqual(code, 0, msg)

        def bad_notes_handler(args):
            if "notes" in args[3]:
                return 0, json.dumps("not-a-list"), ""
            return 0, json.dumps(good_mr), ""

        code, _, msg = self._run_ship_mocked(ws, "Merge request: %s\n" % GL_URL, "glab", bad_notes_handler)
        self.assertEqual(code, 4, msg)
        self.assertIn("unexpected answer", msg)

    def test_gitlab_mr_wrong_repository_and_stale_head(self):
        ws, _, sha = self._repo(remote="https://gitlab.com/acme/other.git")
        mr = {"state": "opened", "source_branch": BRANCH, "sha": sha, "web_url": GL_URL}
        notes = [{"id": 1, "body": self._review(sha), "system": False}]
        code, _, msg = self._run_ship_mocked(ws, "Merge request: %s\n" % GL_URL, "glab",
                                             self._glab_handler(mr, notes))
        self.assertEqual(code, 4, msg)

        ws2, _, _ = self._repo(remote="https://gitlab.com/acme/shop.git")
        mr_stale = {"state": "opened", "source_branch": BRANCH, "sha": OLD_SHA, "web_url": GL_URL}
        code, _, msg = self._run_ship_mocked(ws2, "Merge request: %s\n" % GL_URL, "glab",
                                             self._glab_handler(mr_stale, notes))
        self.assertEqual(code, 1, msg)

        mr_bad_url = {"state": "opened", "source_branch": BRANCH, "sha": sha,
                      "web_url": "https://gitlab.com/acme/evil/-/merge_requests/12"}
        code, _, msg = self._run_ship_mocked(ws2, "Merge request: %s\n" % GL_URL, "glab",
                                             self._glab_handler(mr_bad_url, notes))
        self.assertEqual(code, 4, msg)

    def test_stale_pr_head_and_unrelated_repo_rejected(self):
        ws, _, sha = self._repo(remote="https://github.com/acme/shop.git")
        stale = {"state": "OPEN", "comments": [{"body": self._review(OLD_SHA)}],
                 "headRefName": BRANCH, "headRefOid": OLD_SHA, "url": URL}
        code, _, msg = self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(stale))
        self.assertEqual(code, 1, msg)
        self.assertIn("does not match", msg)

        wrong_url = {"state": "OPEN", "comments": [{"body": self._review(sha)}],
                     "headRefName": BRANCH, "headRefOid": sha, "url": "https://github.com/acme/other/pull/99"}
        code, _, msg = self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(wrong_url))
        self.assertEqual(code, 4, msg)

        ws_other, _, sha_other = self._repo(remote="https://github.com/acme/other.git")
        data_other = {"state": "OPEN", "comments": [{"body": self._review(sha_other)}],
                      "headRefName": BRANCH, "headRefOid": sha_other, "url": URL}
        code, _, msg = self._run_ship(ws_other, "Pull request: %s\n" % URL, self._fake_gh(data_other))
        self.assertEqual(code, 4, msg)

        ws_no_remote, _, sha_none = self._repo(remote=None)
        data_none = {"state": "OPEN", "comments": [{"body": self._review(sha_none)}],
                     "headRefName": BRANCH, "headRefOid": sha_none, "url": URL}
        code, _, msg = self._run_ship(ws_no_remote, "Pull request: %s\n" % URL, self._fake_gh(data_none))
        self.assertEqual(code, 4, msg)

    def test_unknown_host_is_person_check(self):
        ws, _, sha = self._repo()
        for ship in (
            "Review: https://bitbucket.org/acme/shop/pull-requests/12\n",
            "Review: https://git.example.com/acme/shop/pull/12\n",
            "Review: https://unknown.example/acme/shop/-/merge_requests/12\n",
            "Review: https://dev.azure.com/acme/proj/_git/shop/pullrequest/12\n",
            "Pull request: https://forge.example/acme/shop/reviews/12\n",
            "See https://evil.github.com/acme/shop/pull/12\n",
            "See https://github.com.evil.com/acme/shop/pull/12\n",
            "See https://github.com:8443/acme/shop/pull/12\n",
            "See http://github.com/acme/shop/pull/12\n",
            ("See https://unknown.example/acme/shop/pull/12?tab=overview\n\n"
             "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (sha, sha)),
            ("Review: [CL 42](https://review.example.com/c/shop/+/42)\n\n"
             "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (sha, sha)),
        ):
            with self.subTest(ship=ship):
                code, _, msg = self._run_ship(ws, ship, make_tmp())
                self.assertEqual(code, 4, msg)

    def test_plain_commit_on_default_branch_passes(self):
        ws, _, sha = self._repo(branch="main", commit_on_default=True)
        ship = "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (sha, sha)
        code, fact, msg = self._run_ship(ws, ship)
        self.assertEqual(code, 0, fact + " / " + msg)
        # CRLF line endings must also parse cleanly
        folder = run_folder(ws, "05_ship")
        with open(os.path.join(folder, "ship.md"), "wb") as handle:
            handle.write(ship.replace("\n", "\r\n").encode("utf-8"))
        code, fact, msg = run_check("05_ship", ws, folder)[:3]
        self.assertEqual(code, 0, fact + " / " + msg)

    def test_plain_commit_must_match_local_head(self):
        ws, root, old_landed = self._repo(branch="main", commit_on_default=True,
                                          remote="https://github.com/acme/shop.git", with_origin_head=True)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "newer"], cwd=root, check=True)
        ship = "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (old_landed, old_landed)
        code, fact, msg = self._run_ship(ws, ship)
        self.assertEqual(code, 1, fact + " / " + msg)
        self.assertIn("HEAD", msg)

    def test_plain_commit_does_not_fall_back_to_other_remote(self):
        ws, root, sha = self._repo(branch="main", commit_on_default=True,
                                   remote="https://github.com/acme/shop.git", with_origin_head=False)
        subprocess.run(["git", "remote", "add", "upstream", "https://github.com/acme/upstream.git"],
                       cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "update-ref", "refs/remotes/upstream/main", "refs/heads/main"],
                       cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "symbolic-ref", "refs/remotes/upstream/HEAD", "refs/remotes/upstream/main"],
                       cwd=root, check=True, capture_output=True)
        ship = "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (sha, sha)
        code, fact, msg = self._run_ship(ws, ship)
        self.assertEqual(code, 4, fact + " / " + msg)

    def test_plain_commit_requires_separate_full_reviewed_commit(self):
        ws, _, sha = self._repo(branch="main", commit_on_default=True)
        for ship in (
            "Commit: %s\n\nMatches spec: yes\n\nRisky: none\n" % sha,
            "Commit: %s\n\nNot reviewed: %s\n\nRisky: none\n" % (sha, sha),
            "Commit: %s\n\nReviewed commit: %s\n\nRisky: none\n" % (sha, sha[:7]),
            "Commit: %s\n\nReviewed commit: %s\n\nRisky: none\n" % (sha, OLD_SHA),
            "Commit: %s\n\nReviewed %s\n\nRisky: none\n" % (sha, sha),
        ):
            with self.subTest(ship=ship):
                code, fact, msg = self._run_ship(ws, ship)
                self.assertEqual(code, 1, fact + " / " + msg)

    def test_plain_commit_local_only_and_unknown_remote_default(self):
        ws, root, _ = self._repo(branch="main", commit_on_default=True,
                                 remote="https://github.com/acme/shop.git", with_origin_head=True)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "unlanded"], cwd=root, check=True)
        local_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                                   text=True).stdout.strip()
        ship = "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (local_sha, local_sha)
        code, fact, msg = self._run_ship(ws, ship)
        self.assertEqual(code, 1, fact + " / " + msg)
        self.assertIn("default branch", msg)

        ws2, _, sha2 = self._repo(branch="main", commit_on_default=True,
                                  remote="https://github.com/acme/shop.git", with_origin_head=False)
        ship2 = "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (sha2, sha2)
        code, fact, msg = self._run_ship(ws2, ship2)
        self.assertEqual(code, 4, fact + " / " + msg)

    def test_plain_commit_not_on_default_branch_fails(self):
        ws, _, sha = self._repo(branch=BRANCH, commit_on_default=False)
        ship = "Commit: %s\n\nMatches spec: yes\nReviewed commit: %s\n\nRisky: none\n" % (sha, sha)
        code, fact, msg = self._run_ship(ws, ship)
        self.assertEqual(code, 1, fact + " / " + msg)
        self.assertIn("default branch", msg)

    def test_review_commit_field_and_chronological_order(self):
        ws, _, sha = self._repo(remote="https://github.com/acme/shop.git")
        for bad_body in (
            "Commit: %s\nNot reviewed: %s\n\nRisky: none\n" % (OLD_SHA, sha),
            "Commit: %s\nNot reviewed: %s\n\nRisky: none\n" % (sha, sha),
            "Commit: %s\n\nRisky: none\n" % sha[:7],
            "Reviewed %s earlier.\n\nRisky: none\n" % sha,
            "Commit: %s\nCommit: %s\n\nRisky: none\n" % (OLD_SHA, sha),
            "Matches spec: yes\n\nRisky: none\n",
            "Commit: %s\n\nRisky: none\n" % OLD_SHA,
        ):
            with self.subTest(bad_body=bad_body):
                data = {"state": "OPEN", "comments": [{"body": bad_body}],
                        "headRefName": BRANCH, "headRefOid": sha, "url": URL}
                code, _, msg = self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))
                self.assertEqual(code, 1, msg)

        # Clean then risky on same SHA -> fails
        clean = self._review(sha)
        risky = self._review(sha, risky="Risky: 2 items")
        data = {"state": "OPEN", "comments": [{"body": clean}, {"body": risky}],
                "headRefName": BRANCH, "headRefOid": sha, "url": URL}
        self.assertEqual(self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))[0], 1)

        # Risky then clean on same SHA -> passes
        data = {"state": "OPEN", "comments": [{"body": risky}, {"body": clean}],
                "headRefName": BRANCH, "headRefOid": sha, "url": URL}
        self.assertEqual(self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))[0], 0)

        # Out-of-order timestamps: risky is newer chronologically -> fails
        data = {"state": "OPEN", "comments": [
            {"body": risky, "createdAt": "2026-12-20T12:00:00Z"},
            {"body": clean, "createdAt": "2026-12-20T11:00:00Z"},
        ], "headRefName": BRANCH, "headRefOid": sha, "url": URL}
        self.assertEqual(self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))[0], 1)

        # Clean with CRLF endings passes
        crlf_clean = "Matches spec: yes\r\nReviewed commit: %s\r\n\r\nRisky: none\r\n" % sha
        data = {"state": "OPEN", "comments": [{"body": crlf_clean}],
                "headRefName": BRANCH, "headRefOid": sha, "url": URL}
        self.assertEqual(self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))[0], 0)

        # Clean followed by risky without SHA -> fails
        data = {"state": "OPEN", "comments": [{"body": clean}, {"body": "Risky: 2 items\n"}],
                "headRefName": BRANCH, "headRefOid": sha, "url": URL}
        self.assertEqual(self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))[0], 1)

        # Clean followed by clean on old SHA -> fails
        data = {"state": "OPEN", "comments": [{"body": clean}, {"body": self._review(OLD_SHA)}],
                "headRefName": BRANCH, "headRefOid": sha, "url": URL}
        self.assertEqual(self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))[0], 1)

    def test_ship_risky_items_fails(self):
        ws, _, sha = self._repo(remote="https://github.com/acme/shop.git")
        for body in ("Commit: %s\n\nRisky: 5 items\n" % sha,
                     "Commit: %s\n\nRisky: 2 items\n" % sha,
                     "Commit: %s\n\nRisky: 1 item\n" % sha):
            with self.subTest(body=body):
                data = {"state": "OPEN", "comments": [{"body": body}],
                        "headRefName": BRANCH, "headRefOid": sha, "url": URL}
                code, _, msg = self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))
                self.assertEqual(code, 1, msg)

    def test_ship_without_head_sha_is_person_check(self):
        ws, _, sha = self._repo(remote="https://github.com/acme/shop.git")
        data = {"state": "OPEN", "comments": [{"body": self._review(sha)}],
                "headRefName": BRANCH, "url": URL}
        code, _, msg = self._run_ship(ws, "Pull request: %s\n" % URL, self._fake_gh(data))
        self.assertEqual(code, 4, msg)


if __name__ == "__main__":
    unittest.main()
