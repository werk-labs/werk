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
SHA = "@SHA@"  # check() puts the commit it made in its place, and main with the commit below it in the next
BASE = "@BASE@"
REVIEW = "Matches spec: yes\n\nReviewed commit: @SHA@\nReviewed base: @BASE@\nRisky: none\n"
RISKY = REVIEW.replace("none", "2 items")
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
MAIN = [["branch", "main", "HEAD~1"]]  # the default branch, one commit behind
COMMIT = ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "more"]
ASIDE = COMMIT[:-1] + ["aside"]  # another message: the same commit twice in one second is one commit
GH_ARGS = ('if [ "$#" -ne 5 ] || [ "$1" != pr ] || [ "$2" != view ] || [ "$3" != "%s" ] \\\n'
           '   || [ "$4" != --json ] || [ "$5" != state,comments,headRefName,headRefOid,baseRefName ]; then\n'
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
                    "want = ['pr', 'view', %r, '--json', 'state,comments,headRefName,headRefOid,baseRefName']\n"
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

    def gh_prints(self, state, bodies, head=BRANCH, sha=SHA, ours=True, base="main"):
        return self.gh_answers({"state": state, "comments": [{"body": body, "viewerDidAuthor": ours} for body in bodies],
                                "headRefName": head, "headRefOid": sha, "baseRefName": base})

    def check(self, path, ship="Pull request: %s\n" % URL, layout="root", detached=False, then=(), origin=URL[:-8]):
        """Run the check in a workspace whose repository has three commits on BRANCH, after the git commands of then.
        An origin on a host is reached as a bare repository whose main is one commit behind."""
        ws = workspace(layout)
        root = ws if layout == "root" else os.path.dirname(ws)
        for args in (["init", "-q"], ["symbolic-ref", "HEAD", "refs/heads/" + BRANCH],
                     COMMIT, COMMIT, COMMIT) + ((["checkout", "-q", "--detach"],) if detached else ()):
            subprocess.run(["git"] + args, cwd=root, check=True, capture_output=True)
        first = [["remote", "add", "origin", origin]] if origin else []
        if origin and "@" in origin + "@" * ("://" in origin):
            bare = os.path.join(make_tmp(), "bare.git")
            first += [["init", "-q", "--bare", "-b", "main", bare], ["config", "url.%s.insteadOf" % bare, origin],
                      ["push", "-q", "origin", "HEAD~1:refs/heads/main"]]
        base = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=root, check=True, capture_output=True,
                              text=True).stdout.strip()
        for args in first + list(then):
            subprocess.run(["git"] + args, cwd=root, check=True, capture_output=True)
        self.sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                                  text=True).stdout.strip()
        for name in ("gh", "fake_gh.py"):
            fake = os.path.join(path.split(os.pathsep)[0], name)
            if os.path.isfile(fake):
                with open(fake, encoding="utf-8") as handle:
                    text = handle.read()
                with open(fake, "w", encoding="utf-8") as handle:
                    handle.write(text.replace(SHA, self.sha).replace(BASE, "main " + base))
        folder = run_folder(ws, "05_ship")
        if ship is not None:
            put(folder, "ship.md", ship.replace(SHA, self.sha).replace(BASE, "main " + base))
        self.base = "main " + base
        return run_check("05_ship", ws, folder, path)[:3]

    def test_ship_is_for_this_branch_in_both_layouts(self):
        fact = URL + ": OPEN, 1 comments, 1 review comments"
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW]), layout=layout),
                                 (0, fact, "pull request open, review comment found"))
                self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW], head="other"), layout=layout),
                                 (4, fact, "the pull request is for branch other, this is branch %s" % BRANCH))

    def test_ship_on_a_detached_head_is_a_person_check(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW]), layout=layout, detached=True)[2],
                                 "the pull request is for branch %s, this is branch HEAD" % BRANCH)

    def test_ship_without_head_ref_name_is_a_person_check(self):
        for data in ({"state": "OPEN", "comments": [{"body": REVIEW}], "headRefOid": SHA, "baseRefName": "main"},
                     {"state": "OPEN", "comments": [{"body": REVIEW}], "headRefName": "", "headRefOid": SHA, "baseRefName": "main"},
                     {"state": "OPEN", "comments": [{"body": REVIEW}], "headRefName": 7, "headRefOid": SHA, "baseRefName": "main"}):
            with self.subTest(data=data):
                self.assertEqual(self.check(self.gh_answers(data)),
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
                                 (1, fact, "ship.md names no pull request link and no commit"))

    def test_link_at_sentence_end_is_read(self):
        for ship in ("Opened (%s).\n" % URL, "Opened %s." % URL, "Opened %s. Done.\n" % URL, "[%s]" % URL,
                     "<%s>" % URL, "`%s`" % URL, '"%s"' % URL, "'%s'" % URL, "%s, then %s;" % (URL, URL), URL):
            with self.subTest(ship=ship):
                self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW]), ship)[0], 0)

    def test_ship_merged_is_a_person_check(self):
        self.assertEqual(self.check(self.gh_prints("MERGED", ["lgtm", REVIEW])),
                         (4, URL + ": MERGED, 2 comments, 1 review comments",
                          "git cannot read what the pull request lands on: open %s and decide" % URL))

    def test_ship_open_with_review_passes(self):
        self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW])),
                         (0, URL + ": OPEN, 1 comments, 1 review comments", "pull request open, review comment found"))

    def test_ship_passes_only_on_a_clean_review_of_ours_that_names_the_commit(self):
        old = "Reviewed commit: %s\nRisky: none" % ("0" * 40)
        bare = "Matches spec: yes\n\nRisky: none"
        none = "no review of ours ends with Reviewed commit: %s, Reviewed base: %s and Risky: none"
        risky = "the review of commit %.7s reports risky items: fix them and review the new commit, or the owner decides"
        for name, bodies, ours, want in (
                ("clean", [REVIEW + "\n  \n"], True, None),
                ("an older risky commit", [RISKY.replace(SHA, "0" * 40), REVIEW], True, None),
                ("no comment", [], True, none),
                ("not the last line", [REVIEW + "I think"], True, none),
                ("indented", [REVIEW.replace("Risky", "    Risky")], True, none),
                ("no commit", [bare], True, none),
                ("the short commit", [bare.replace("Risky", "Reviewed commit: 1234567\nRisky")], True, none),
                ("another commit", [old], True, none),
                ("no base", [REVIEW.replace("Reviewed base: %s\n" % BASE, "")], True, none),
                ("somebody else's", [REVIEW], False, none),
                ("risky", [RISKY], True, risky),
                ("risky, no commit", ["Review of an older commit\n\nRisky: 5 items"], True, risky),
                ("a clean one after a risky one", [RISKY, REVIEW], True, risky),
                ("somebody else's risky one", [RISKY], False, risky)):
            with self.subTest(name=name):
                code, _, line = self.check(self.gh_prints("OPEN", bodies, ours=ours))
                if want is None:
                    self.assertEqual((code, line), (0, "pull request open, review comment found"))
                else:
                    self.assertEqual((code, line), (1, want % ((self.sha, self.base) if want is none else self.sha)))

    def test_ship_of_a_commit_that_is_not_here_fails(self):
        self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW], sha="1" * 40))[::2],
                         (1, "the pull request ships commit 1111111, which is not the commit here"))

    def test_every_other_or_second_place_is_a_person_check(self):
        commit = "Commit: %s\n\n%s" % (SHA, REVIEW)
        for link in ("https://gitlab.com/acme/shop/-/merge_requests/12", "https://github.example.com/a/b/pull/1",
                     "https://github.com.example.com/a/b/pull/1", "http://review.example.com/c/shop/+/42"):
            for ship in ("Merge request: %s\n" % link, "**Review:** [CL 42](%s)\n%s" % (link, commit),
                         "Review: [CL 42][cl]\n\n[cl]: %s\n\n%s" % (link, commit),
                         "Merge request: %s\nRelated: %s\n" % (link, URL)):
                with self.subTest(ship=ship):
                    code, fact, line = self.check(self.gh_prints("OPEN", [REVIEW]), ship)
                    self.assertEqual((code, fact), (4, "ship.md: " + link))
                    self.assertIn("open %s and decide" % link, line)
        for ship in ("%s\n%s3\n" % (URL, URL), "%s\n%s" % (URL, commit)):
            with self.subTest(ship=ship):
                self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW]), ship)[0], 4)

    def test_pull_request_must_be_in_the_remote(self):
        for origin in ("git@github.com:acme/shop.git", "ssh://git@github.com/Acme/Shop", "https://t@github.com/acme/shop/",
                       "ssh://git@ssh.github.com:443/acme/shop.git"):
            with self.subTest(origin=origin):
                self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW]), origin=origin)[0], 0)
        for origin in ("https://github.com/fork/shop.git", "https://gitlab.com/acme/shop.git",
                       "https://example.com/github.com/acme/shop", None):
            with self.subTest(origin=origin):
                code, _, line = self.check(self.gh_prints("OPEN", [REVIEW]), origin=origin)
                self.assertEqual((code, line), (4, "the pull request is not in this repository's remote: "
                                                   "open %s and decide" % URL))

    def test_review_holds_only_for_the_base_it_read(self):
        again = "no review of ours ends with Reviewed commit: %s, Reviewed base: %s %s and Risky: none"
        older = ["push", "-q", "-f", "origin", "HEAD~2:refs/heads/main"]
        ship = "Commit: %s\n\n%s" % (SHA, REVIEW)
        remote = [["push", "-q", "origin", "HEAD~1:refs/heads/main"]]
        bare = os.path.join(make_tmp(), "bare.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True, capture_output=True)
        for name, base, text, then, origin in (
                ("retargeted", "release", None, [["push", "-q", "origin", "HEAD~1:refs/heads/release"]], URL[:-8]),
                ("retargeted to an older branch", "release", None, [["push", "-q", "origin", "HEAD~2:refs/heads/release"]],
                 URL[:-8]),
                ("rewound", "main", None, [older], URL[:-8]),
                ("plain, rewound", "main", ship, remote + [older], bare),
                ("plain, rewound without a remote", "main", ship, [["branch", "main", "HEAD~2"]], None)):
            with self.subTest(name=name):
                code, _, line = self.check(self.gh_prints("OPEN", [REVIEW], base=base), text or "Pull request: %s\n" % URL,
                                           then=then, origin=origin)
                self.assertEqual(code, 1, line)
                self.assertRegex(line, again % (self.sha, base, "[0-9a-f]{40}"))
        on = [["checkout", "-q", "-b", "ahead", "HEAD~1"], ASIDE, ["push", "-q", "origin", "HEAD:refs/heads/main"],
              ["checkout", "-q", BRANCH]]
        self.assertEqual(self.check(self.gh_prints("OPEN", [REVIEW]), then=on)[0], 0)  # the same merge base, the same diff

    def test_plain_commit(self):
        ship = "# Ship\n\nCommit: %s\n\n%s" % (SHA, REVIEW)
        path = os.environ.get("PATH", "")
        aside = [["checkout", "-q", "-b", "main", "HEAD~1"], ASIDE, ["checkout", "-q", BRANCH]]
        unread = "git cannot read what commit %.7s lands on: look at the default branch and decide"
        none = "no review of ours ends with Reviewed commit: {} and Risky: none"
        risky = ("the review of commit %.7s reports risky items: fix them and review the new commit, "
                 "or the owner decides")
        for name, text, then, want in (
                ("lands", ship, MAIN, (0, "commit %.7s is reviewed and lands without a merge")),
                ("landed", ship, [["branch", "main"]], (4, unread)),
                ("moved", ship, aside, (1, "the default branch has moved: bring it in and review the new commit")),
                ("no default branch", ship, [], (4, unread)),
                ("another commit", ship.replace("Commit: " + SHA, "Commit: " + "1" * 40, 1), MAIN,
                 (1, "commit 1111111 is not the commit here")),
                ("two commits", "Commit: %s\n%s" % ("1" * 40, ship), MAIN, (1, "ship.md names more than one commit")),
                ("no review", "Commit: %s\n" % SHA, MAIN, (1, none)),
                ("review of an older commit", ship.replace("Reviewed commit: " + SHA, "Reviewed commit: " + "1" * 40),
                 MAIN, (1, none)),
                ("risky", ship.replace("none", "1 item"), MAIN, (1, risky))):
            with self.subTest(name=name):
                code, _, line = self.check(path, text, then=then, origin=None)
                line = line.replace("%s, Reviewed base: %s" % (self.sha, self.base), "{}")
                self.assertEqual((code, line), (want[0], want[1] % self.sha if "%" in want[1] else want[1]))

    def test_plain_commit_reads_the_default_branch_from_the_remote(self):
        ship = "Commit: %s\n\n%s" % (SHA, REVIEW)
        path = os.environ.get("PATH", "")
        stale = [["update-ref", "refs/remotes/origin/main", "HEAD~1"],
                 ["symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"]]
        code, _, line = self.check(path, ship, then=stale, origin=os.path.join(make_tmp(), "gone"))
        self.assertEqual((code, line), (4, "git cannot read what commit %s lands on: look at the default branch and decide"
                                        % self.sha[:7]))
        bare = os.path.join(make_tmp(), "bare.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True, capture_output=True)
        moved = [["checkout", "-q", "-b", "other", "HEAD~1"], ASIDE, ["push", "-q", "origin", "HEAD:refs/heads/main"],
                 ["checkout", "-q", BRANCH]]
        self.assertEqual(self.check(path, ship, then=moved + stale, origin=bare)[::2],
                         (1, "the default branch has moved: bring it in and review the new commit"))
        self.assertEqual(self.check(path, ship, then=[["push", "-q", "-f", "origin", "HEAD~1:refs/heads/main"]],
                                    origin=bare)[::2],
                         (0, "commit %s is reviewed and lands without a merge" % self.sha[:7]))

    def test_ship_closed_fails(self):
        self.assertEqual(self.check(self.gh_prints("CLOSED", [REVIEW])),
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
                     {"state": "OPEN", "comments": [{"body": 3}]}, {"state": "OPEN", "comments": [], "headRefOid": 3}):
            with self.subTest(data=data):
                self.assertEqual(self.check(self.gh_answers(data)),
                                 (4, "ship.md: %s; gh: no answer" % URL,
                                  "gh could not read %s: unexpected answer" % URL))


if __name__ == "__main__":
    unittest.main()
